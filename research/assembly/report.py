"""环境采集、按序执行全部步骤、汇总，以及 Markdown 呈现。

报告分三段：
- `deterministic`：第二个人必须逐字节复现的内容，附 `deterministic_sha256`；不含时间、路径、主机信息。
- `build_dependent`：三个二进制的散列。随编译环境变化，只有双方用同一份二进制时才比较。
- `local`：本机路径、耗时、操作系统与 Python 版本、测试跳过与报错的原文。不参与对齐。

`report_sha256` 覆盖 `role`、`deterministic_sha256` 与 `build_dependent`。两个摘要都只防误改和截断，
不防伪造：报告没有签名，改完重算摘要即可。报告是否出自第二个人，只能由维护者确认。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from . import TOOL_VERSION, catalog, gate_scan
from .common import (BINARY_ENVS, DEFAULT_GIT_BASE, FROZEN_CANDIDATES, KIT_DIR, SLOT_JSON, digest, environment_summary, host_needles,
                     load_json, scrub, sha256_file)
from .steps import (IMPORT_PATH_ENVS, INT1_UNMET_FIELDS, INT3_UNMET_FIELDS, ROOT_PACKAGE, Context, build_steps, child_import_roots, execute,
                    gated_catalogue)

REPORT_SCHEMA = "pm725.assembly.report/v1"
STATEMENT = [
    "passed 只表示命令执行完成且与清单里的固定值一致，不表示数学结论已验证。",
    "skipped 与 not_available 的步骤没有执行，不计为通过；执行数与未执行数并列给出。",
    "本工具自己不调用任何模型，也不产生用量数字。步骤输出里出现的 token 字段是被调用模块自己的输出，原样转录："
    "replay.real_atlas 的 tokens_used_actual 是离线回放的值，int3.run 的 billed_tokens_total 来自 INT-3 的合成样例，都不是真实用量。",
    "INT-1/2/3 合入同一 dev SHA 之前的运行不是验收运行；git.head_on_base 为 false 的报告不在基线分支上，"
    "git.base_ref 不是 origin/dev 的报告没有对着 dev 核对。独立复跑须由第二个人完成。",
]
_HEX40 = re.compile(r"^[0-9a-f]{40}$")


def _git(ctx: Context) -> dict[str, Any]:
    """HEAD、工作树状态，以及 HEAD 与基线引用（默认 origin/dev）的关系。全部取自本地仓库，不联网。"""
    base_ref = ctx.vars["git_base"]
    blank = {"head_sha": None, "dirty": None, "dirty_paths": [], "dirty_path_count": None,
             "base_ref": base_ref, "base_sha": None, "head_is_base": None, "head_on_base": None}
    head = ctx.run(["git", "rev-parse", "HEAD"])
    state = ctx.run(["git", "status", "--porcelain"])
    if head.exit_code != 0 or state.exit_code != 0 or not _HEX40.match(head.stdout.strip()):
        return blank
    paths = sorted(line[3:] for line in state.stdout.splitlines() if line.strip())
    out = {**blank, "head_sha": head.stdout.strip(), "dirty": bool(paths), "dirty_paths": paths[:50], "dirty_path_count": len(paths)}
    base = ctx.run(["git", "rev-parse", "--verify", "--quiet", base_ref + "^{commit}"])
    if base.exit_code == 0 and _HEX40.match(base.stdout.strip()):
        out["base_sha"] = base.stdout.strip()
        out["head_is_base"] = out["base_sha"] == out["head_sha"]
        ancestor = ctx.run(["git", "merge-base", "--is-ancestor", "HEAD", out["base_sha"]])
        out["head_on_base"] = {0: True, 1: False}.get(ancestor.exit_code)  # 其它退出码：判断不了，记 None
    return out


def _source(root: Path) -> dict[str, Any]:
    slot = load_json(root / SLOT_JSON)
    modules = []
    for m in slot["modules"]:
        path = root / m["path"]
        actual = sha256_file(path) if path.is_file() else None
        modules.append({"module": m["module"], "path": m["path"], "sha256_declared": m["sha256"], "sha256_actual": actual,
                        "ok": actual == m["sha256"]})
    kit = root / KIT_DIR
    frozen = load_json(root / FROZEN_CANDIDATES)
    return {
        "slot": {"slot_id": slot["slot_id"], "lean_toolchain": slot["lean_toolchain"], "lean_version": slot["lean_version"],
                 "lean_githash": slot["lean_githash"], "mathlib_loaded": slot["mathlib_loaded"],
                 "slot_json_sha256": sha256_file(root / SLOT_JSON), "modules": modules, "sources_ok": all(m["ok"] for m in modules)},
        "kit_dir": KIT_DIR,
        "kit_files": {p.relative_to(kit).as_posix(): sha256_file(p) for p in sorted(kit.rglob("*")) if p.is_file()},
        "frozen_candidates": {"path": FROZEN_CANDIDATES, "file_sha256": sha256_file(root / FROZEN_CANDIDATES),
                              "candidates_sha256": frozen["candidates_sha256"], "totals": frozen["totals"],
                              "amplifier_commit": frozen["amplifier_commit"]},
    }


def capture_environment(ctx: Context) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    # 最先做，不通过就抛错：子进程会从检出之外导入 `research` 时，下面的 HEAD、`modules_present` 和各步结果说的就不是同一份代码。
    import_roots = child_import_roots(ctx)
    lean_ok, lean_message = ctx.lean_probe()
    binaries = {name: ctx.binary(name) for name in BINARY_ENVS}
    det = {
        "git": _git(ctx),
        "source": _source(ctx.repo_root),
        "lean": {"available": lean_ok, "reason_code": None if lean_ok else "lean_unavailable"},
        "binaries_present": {name: path is not None for name, path in binaries.items()},
        "symlinks_permitted": bool(ctx.symlink_probe(ctx.out_dir)),
        "modules_present": {m: ctx.module_available(m) for m in (catalog.INT1, catalog.INT2, catalog.INT3)},
        # 到这里一定是 True（不是的话上面已经抛错、不出报告）。写出来是为了让读报告的人不用翻代码就知道核对过。
        "child_imports": {"package": ROOT_PACKAGE, "only_from_checkout": True},
    }
    build = {
        "note": "二进制散列随编译器与平台变化，不属于确定性字段；只有双方使用同一份二进制时才比较（compare --same-binaries）。"
                "三个二进制都没有 --version，版本证据是 atlas.index 步骤记录的 generator。",
        "binaries": {name: None if path is None else {"file_name": path.name, "size_bytes": path.stat().st_size, "sha256": sha256_file(path)}
                     for name, path in binaries.items()},
    }
    local = {"environment": environment_summary(), "python_executable": sys.executable, "repo_root": str(ctx.repo_root),
             "out_dir": str(ctx.out_dir), "binaries": {name: None if path is None else str(path) for name, path in binaries.items()},
             "lean_message": lean_message,
             "child_imports": {"locations": import_roots, "import_path_env_set": sorted(n for n in IMPORT_PATH_ENVS if ctx.env.get(n))}}
    return det, build, local


_ID_DIGEST_CHARS = 16


def _content_tag(entry: Any) -> str:
    """条目规范 JSON 的 SHA-256 前 16 位，写进编号：内容不同的两条编号就不同，签认也就只对这一条的内容有效。"""
    return digest(entry)[:_ID_DIGEST_CHARS]


def module_unmet_items(ctx: Context) -> tuple[list[dict[str, Any]], list[str]]:
    """各模块在自己的输出里明说的未过项，原样收集，不解释其它字段。返回（条目，读不出的清单）。

    判定时逐条成为阻塞项，除非维护者在门禁文件里点名签认。编号里带条目内容的摘要（INT-1 的 `unmet_items` 例外：
    它的条目就是一个代码，代码本身即内容），所以同一个代码下内容不同的几条、或同一位置上后来换了内容的一条，编号各不相同。
    对应步骤留下了输出、而报未过项的字段不是列表（缺失、`null`、改了名字）时，读不出它报了几条：
    记进第二个返回值（`<模块>:<字段>`），判定时算缺项，绝不当成“没有未过项”。步骤没有留下输出时两边都不记，由步骤自己的状态说明。
    """
    items: list[dict[str, Any]] = []
    unreadable: list[str] = []
    for module, step_id, fields in (("int1", "int1.run", INT1_UNMET_FIELDS), ("int3", "int3.run", INT3_UNMET_FIELDS)):
        out = ctx.outputs(step_id)
        for field in fields if out else ():
            entries = out.get(field)
            if not isinstance(entries, list):
                unreadable.append(f"{module}:{field}")
                continue
            for number, entry in enumerate(entries, 1):
                text = entry if isinstance(entry, str) else json.dumps(entry, ensure_ascii=False, sort_keys=True)
                if field == "unmet_items":
                    code = entry if isinstance(entry, str) else _content_tag(entry)
                    items.append({"id": f"int1:unmet:{code}", "module": module, "kind": "unmet_item", "detail": text})
                elif field == "issue_acceptance":
                    status = entry.get("status") if isinstance(entry, dict) else None
                    if status == "met":
                        continue
                    detail = str(entry.get("item")) if isinstance(entry, dict) else text  # 状态读不出的条目按没有全过记
                    items.append({"id": f"int1:issue_acceptance:{number}:{status}:{_content_tag(entry)}", "module": module,
                                  "kind": "issue_acceptance_not_met", "detail": detail})
                else:
                    code = entry.get("code") if isinstance(entry, dict) else entry
                    items.append({"id": f"int3:{field}:{code}:{_content_tag(entry)}", "module": module, "kind": field, "detail": text})
    return items, unreadable


RECHECK_STEP = "int1.recheck"


def recheck_receipt_item(step: dict[str, Any] | None) -> dict[str, Any] | None:
    """固定源复核回执不是整体通过时，判定要逐条挡住的那一项；回执整体通过、或第 14 步没有通过时返回 None。

    第 14 步 `passed` 而回执状态不是 `passed`，说明回执里还有没执行或不适用的子项（报告里写的是“不是整体通过”）。
    INT-1（dev 上 `3afc29f`）会为此在自己的 `unmet_items` 里报一条，但那是它另一条命令的另一个字段；判定若只看那份清单，
    清单是空的而回执照旧时就会放行。所以这一项直接取自报告里第 14 步转录的回执状态，不看那份清单说没说。
    只读报告里已有的字段，不重做任何核对；编号带回执摘要、状态与逐项读到的未过子项的摘要，换一份回执就要重新签认。
    第 14 步没有通过（`failed`、`not_available`、`skipped`）时不产生这一项：那时已有步骤自己的阻塞项，而且签认不了。
    """
    if not step or step.get("status") != "passed":
        return None
    out = step.get("outputs") or {}
    status = out.get("receipt_status")
    if status == catalog.INT1_RECEIPT_STATUS["all_executed"]:
        return None
    got = out.get("receipt_checks") if isinstance(out.get("receipt_checks"), dict) else {}
    not_passed = got.get("not_passed") or []
    seen = {"receipt_sha256": out.get("receipt_sha256"), "receipt_status": status, "not_passed": not_passed,
            "unreadable": got.get("unreadable") or []}
    parts = "、".join(f"{x.get('check')} = {x.get('status')}" for x in not_passed if isinstance(x, dict)) or "报告里没有列出"
    return {"id": f"int1:recheck_receipt:{status}:{_content_tag(seen)}", "module": "int1", "kind": "recheck_receipt_not_fully_passed",
            "detail": f"固定源复核回执（{RECHECK_STEP}）的状态是 {status}，不是整体通过；逐项读到不是 passed 的子项：{parts}"}


def totals(ctx: Context, steps: list[dict[str, Any]]) -> dict[str, Any]:
    count = {s: sum(x["status"] == s for x in steps) for s in ("passed", "failed", "skipped", "not_available")}
    full, gated, matrix = ctx.outputs("selfcheck.unittest"), ctx.outputs("tests.gated"), ctx.outputs("matrix.public_cases")
    catalogued = [t["id"] for t in gated_catalogue()["tests"]]
    uncatalogued = None
    if "skipped_tests" in full:  # 按编号，不按次数；类级、模块级夹具里的跳过同样要有清单里的条目管着
        skipped_ids = set(full["skipped_tests"]) | set(full.get("skipped_fixtures", []))
        uncatalogued = sorted(t for t in skipped_ids if not any(t == c or t.startswith(c + ".") for c in catalogued))
    groups = gated.get("by_group", {})
    scan = gated.get("catalogue_scan")
    unmet, unmet_unreadable = module_unmet_items(ctx)
    return {
        "steps": {"total": len(steps), **count, "executed": count["passed"] + count["failed"],
                  "not_executed": count["skipped"] + count["not_available"],
                  "not_passed": [{"id": x["id"], "status": x["status"], "reason_code": x["reason_code"]} for x in steps if x["status"] != "passed"]},
        # `skipped` 是跳过次数（unittest 汇总行的口径），`skipped_methods` 是被跳过的测试方法数，`executed` 是一次都没跳过的方法数。
        "unittest_full": {k: full[k] for k in ("ran", "executed", "skipped", "skipped_methods", "skip_events_listed", "failures", "errors",
                                               "skip_list_complete")} if "ran" in full else None,
        "gated_tests": gated.get("counts"),
        "issue62_inferred_6_plus_1": {"pm_atlas_6": groups.get("issue62_pm_atlas_6"), "symlink_1": groups.get("issue62_symlink_1"),
                                      "note": "6 + 1 的对应关系是推断，待维护者确认"},
        "uncatalogued_skips": uncatalogued,
        # 门控清单完整性扫描的几个数（逐条在第 11 步的 outputs.catalogue_scan）；第 11 步没有执行时是 None，不是“完整”。
        "gated_catalogue_scan": gate_scan.summarize_scan(scan) if scan else None,
        "matrix": matrix.get("counts"),
        "module_unmet_items": unmet,
        "module_unmet_items_unreadable": unmet_unreadable,
    }


def run_all(ctx: Context, *, role: str) -> dict[str, Any]:
    env, build, local = capture_environment(ctx)
    ctx.environment = env
    ctx.vars["head"] = env["git"]["head_sha"] or ""
    specs = build_steps()
    known = {s.id for s in specs}
    unknown = sorted(set(ctx.only or []) - known)
    if unknown:
        raise ValueError(f"unknown step id(s): {unknown}")
    for order, spec in enumerate(specs, 1):
        execute(ctx, spec, order)
    steps = [ctx.done[s.id] for s in specs]
    end = _git(ctx)
    env["git"]["dirty_at_end"] = end["dirty"]
    env["git"]["head_sha_at_end"] = end["head_sha"]
    det = {
        "schema": "pm725.assembly.deterministic/v1", "tool_version": TOOL_VERSION, "statement": STATEMENT,
        **env,
        "selection": {"only": sorted(ctx.only) if ctx.only is not None else None, "complete_run": ctx.only is None,
                      "git_base": ctx.vars["git_base"], "nested": ctx.nested},
        "steps": steps,
        "totals": totals(ctx, steps),
    }
    needles = host_needles(ctx.repo_root, ctx.out_dir, sys.executable, *(p for p in local["binaries"].values() if p))
    det, redactions = scrub(det, needles)
    det["redactions"] = redactions
    local["steps"] = ctx.local
    local["total_duration_ms"] = sum(v.get("duration_ms") or 0 for v in ctx.local.values())
    report = {"schema": REPORT_SCHEMA, "role": role, "deterministic": det, "deterministic_sha256": digest(det),
              "build_dependent": build, "local": local}
    report["report_sha256"] = envelope_digest(report)
    return report


def envelope_digest(report: dict[str, Any]) -> str:
    """覆盖角色、确定性段摘要与二进制散列。防误改，不防伪造。"""
    return digest({"schema": report.get("schema"), "role": report.get("role"),
                   "deterministic_sha256": report.get("deterministic_sha256"), "build_dependent": report.get("build_dependent")})


def exit_code_for(report: dict[str, Any]) -> int:
    count = report["deterministic"]["totals"]["steps"]
    return 1 if count["failed"] else 3 if count["not_executed"] else 0


# ---------------------------------------------------------------- Markdown


def _cell(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _table(header: list[str], rows: list[list[Any]]) -> list[str]:
    out = ["| " + " | ".join(header) + " |", "| " + " | ".join(":---" for _ in header) + " |"]
    return out + ["| " + " | ".join(_cell(c) for c in row) + " |" for row in rows] + [""]


def _short(value: Any) -> str:
    return f"`{value[:12]}…`" if isinstance(value, str) and len(value) == 64 else f"`{value}`"


def _digest_or_dash(value: Any) -> str:
    return _short(value) if value else "—"


def _on_base_text(git: dict[str, Any]) -> str:
    if git.get("head_is_base"):
        return "就是这个提交"
    return {True: "是它的祖先提交", False: "**不在这条基线上**"}.get(git.get("head_on_base"), "**与基线的关系无法判断**")


def _names(values: Any) -> str:
    return "、".join(f"`{v}`" for v in values or []) or "无"


def _unexecuted(items: Any) -> str:
    return "；".join(f"`{u.get('id')}` = `{u.get('status')}`（{u.get('reason') or '没有给原因'}）" for u in items or []) or "无"


def _receipt_lines(recheck: dict[str, Any]) -> list[str]:
    """固定源复核回执：状态、INT-1 自己列的已执行与未执行项、工具逐项读到的数，以及本次运行另外执行了什么。"""
    o = recheck["outputs"]
    got, coverage = o.get("receipt_checks"), o.get("receipt_coverage")
    if not got or not coverage:
        return []
    status = o.get("receipt_status")
    unreadable, duplicated = got.get("unreadable") or [], got.get("duplicated") or []
    # “每一项都执行并通过”这句话只在工具逐项读到的确实如此时才写；回执自己写 `passed` 不够。
    # 同一个编号读到两次（`checks` 里一份、顶层单列一份）时也不写：哪一份算数，工具不替回执挑。
    every = ("回执里每一项都执行并通过" if not got["not_passed"] and not unreadable and not duplicated
             else "**回执自己这样写，但工具逐项读到的不是每一项都执行并通过**")
    meaning = {catalog.INT1_RECEIPT_STATUS["required_only"]: "只说必过项全过，**不是整体通过**",
               catalog.INT1_RECEIPT_STATUS["all_executed"]: every}.get(status, "**不是可以支持晋升的状态**")
    lines = [f"固定源复核回执（`int1.recheck`，{recheck['status']}）：回执状态 `{status}`（{meaning}）。",
             "",
             f"- INT-1 在回执里列出的已执行项 {len(coverage['executed_checks'])} 个：{_names(coverage['executed_checks'])}",
             f"- INT-1 在回执里列出的未执行项 {len(coverage['unexecuted_checks'])} 个：{_unexecuted(coverage['unexecuted_checks'])}",
             f"- 不适用项 {len(coverage['not_applicable_checks'])} 个：{_names(coverage['not_applicable_checks'])}",
             f"- 工具逐项读到：列出的检查 {got['listed']} 项，通过 {got['passed']} 项；状态不是 `passed` 的子项 {len(got['not_passed'])} 个"
             + ("：" + "；".join(f"`{x['check']}` = `{x['status']}`" for x in got["not_passed"]) if got["not_passed"] else "")]
    if unreadable:
        lines.append(f"- **点了名却读不出状态的子项 {len(unreadable)} 个**（回执里没有、不是对象，或状态不是字符串）：{_names(unreadable)}")
    if duplicated:
        lines.append(f"- **读到不止一次的编号 {len(duplicated)} 个**（`checks` 里写了两遍，或 `checks` 里一份、顶层又单列一份；"
                     f"两处的状态都算进去了）：{_names(duplicated)}")
    scope = o.get("fixed_source_recheck")
    if isinstance(scope, dict):
        atlas = scope.get("atlas_entries_binding_this_run") or {}
        lines.append(f"- 本次运行（INT-1 输出的 `fixed_source_recheck`，不写进回执，随有没有 pm-atlas 而变）：`atlas_entries_binding` 现场核对 "
                     f"`{atlas.get('status')}`；本次运行仍未执行：{_unexecuted(scope.get('unexecuted_this_run'))}；"
                     f"`every_check_executed_this_run = {scope.get('every_check_executed_this_run')}`")
    pending = recheck_receipt_item(recheck)
    if pending:
        lines.append(f"- 判定时：这份回执不是整体通过，`decide` 另记一条待签认项 `{pending['id']}`；"
                     "它不取决于 INT-1 自己的未过项清单里有没有对应的一条，维护者不点名签认就一直是阻塞项（清单第 13 节）。")
    lines.append("- 以上原样转录，总装不改判；没有执行的项不读成通过。回执里 `atlas_entries_binding` 对应的核对另由 `int1.atlas_check` 一步执行。")
    return lines + [""]


def _record_remarks(o: dict[str, Any]) -> str:
    """把环境记录里与 `run` 报出的标签对不上的地方、以及没有记到 INT-2 校验调用的地方点出来。

    只是给读报告的人的提示：环境记录是自报内容，任何一步的状态都不因此改变。
    `int3.run` 留下了输出才会走到这里，那时 INT-2 一定在本 SHA 上（它不在时这一步不执行）。
    """
    label, key = o.get("int2_validator"), catalog.INT3_CHECK_CALLS_KEY
    records = o.get("environment_record_files") or {}
    remarks = []
    for rel, record in sorted(records.items()):
        content = record.get("content")
        if not isinstance(content, dict):
            remarks.append(f"`{rel}` 没有读到")
            continue
        if content.get("int2_validator") != label:
            remarks.append(f"`{rel}` 写的标签是 `{content.get('int2_validator')}`，与 `run` 报出的 `{label}` 不一致")
        calls = content.get("int2_structural_check_calls")
        count = calls.get(key) if isinstance(calls, dict) else None
        if not (isinstance(count, int) and not isinstance(count, bool) and count > 0):
            remarks.append(f"`{rel}` 没有记到 INT-2 结构校验的调用（`{key}` = `{count}`）")
    if not records:
        remarks.append("没有可转录的环境记录")
    if not remarks:
        return ""
    return "**留意（不改变任何一步的状态）：" + "；".join(remarks) + "。**"


def _freeze_lines(steps: dict[str, dict[str, Any]]) -> list[str]:
    """“排名先冻结”一节：INT-2 的 K、F 与拒绝，INT-3 的锚、结构校验与保管端复算的执行数和跳过数。"""
    def state(step_id: str) -> str:
        step = steps[step_id]
        return step["status"] + (f"（`{step['reason_code']}`）" if step["reason_code"] else "")

    lines = ["## 排名先冻结（INT-2）与三臂旁路（INT-3）", ""]
    prep, frz, neg, scr, ver = (steps[i] for i in ("int2.prepare", "int2.freeze", "int2.score_without_freeze_pin", "int2.score", "int2.verify"))
    lines.append(f"- `int2.prepare` {state('int2.prepare')}：K {_digest_or_dash(prep['outputs'].get('printed_sha256'))}；"
                 f"`int2.freeze` {state('int2.freeze')}：F {_digest_or_dash(frz['outputs'].get('printed_sha256'))}")
    refused = neg["outputs"].get("refused")
    lines.append(f"- `int2.score_without_freeze_pin` {state('int2.score_without_freeze_pin')}："
                 + ("没有执行" if refused is None else "被 INT-2 以既定方式拒绝，没有写出报告" if refused else "**没有按既定方式被拒绝**"))
    primary = scr["outputs"].get("primary") or {}
    lines.append(f"- `int2.score` {state('int2.score')}：" + ("没有执行" if not primary else
                 f"首轮固定分母 {primary.get('denominator')}，Top-1 命中 {primary.get('top_1_hits')}，Top-k 命中 {primary.get('top_k_hits')}，"
                 f"假接受 {primary.get('false_accepts')}（公开合成题）")
                 + f"；`int2.verify` {state('int2.verify')}：报告摘要 {_digest_or_dash(ver['outputs'].get('report_sha256'))}")
    pinned = {e["field"]: e["ok"] for e in ver["expectations"] if e["field"] in catalog.INT2_PINNED}
    if len(pinned) == len(catalog.INT2_PINNED):
        drifted = [name for name in catalog.INT2_PINNED if not pinned[name]]
        lines.append("  - K、F、报告摘要与清单钉住的三个值（INT-2 的 README 公布的，`catalog.INT2_PINNED`）："
                     + ("逐个相同" if not drifted else "**对不上的有 " + "、".join(f"`{name}`" for name in drifted)
                        + "；INT-2 或它的版本摘要覆盖的源文件变了，先以单独提交重新钉住并复核**"))
    else:
        lines.append("  - K、F、报告摘要与清单钉住的三个值：没有核对（`int2.verify` 没有走到这一项）")
    run, cust = steps["int3.run"], steps["int3.verify_custody"]
    o = run["outputs"]
    # INT-3 直接调用 INT-2 的 freeze：INT-2 不在本 SHA 上时第 23、24 步不执行。那是缺前置模块，不是 INT-3 的通过或失败。
    needs_int2 = f"module_not_on_this_sha:{catalog.INT2}"
    no_int2 = ("（INT-3 直接调用 INT-2 的 `research.ranked_replay.freeze`，没有自带的第二套校验；INT-2 不在本 SHA 上，这一步没有启动。"
               "**这不是通过，也不是 INT-3 在这个 SHA 上的失败**）")
    if o:
        lines.append(f"- `int3.run` {state('int3.run')}：`status = {o.get('status')}`；发布 {_digest_or_dash(o.get('release_sha256'))}，"
                     f"冻结回执 {_digest_or_dash(o.get('freeze_receipt_sha256'))}，报告 {_digest_or_dash(o.get('report_sha256'))}，目录树 {_digest_or_dash(o.get('tree_sha256'))}"
                     f"（{o.get('file_count')} 个文件）；与已提交样例{'一致' if o.get('matches_committed_sample') else '**不一致**'}")
        lines.append(f"  - INT-2 结构校验：`{o.get('int2_validator')}`（INT-3 输出的 `int2_validator`；"
                     f"清单钉住的值是 `{catalog.INT3_VALIDATOR}`，INT-3 只有这一套，直接调用 INT-2）")
        records = o.get("environment_record_files")
        if records:
            shown = []
            for rel, record in sorted(records.items()):
                content = record.get("content")
                if not isinstance(content, dict):
                    shown.append(f"`{rel}`：没有读到（`{record.get('not_read')}`）")
                    continue
                calls = content.get("int2_structural_check_calls")
                counts = "、".join(f"{k} {v} 次" for k, v in sorted(calls.items())) if isinstance(calls, dict) else "没有给调用次数"
                shown.append(f"`{rel}`：`{content.get('int2_validator')}`，{counts}")
            lines.append("  - 环境记录（INT-3 写在运行目录里的自报文件，不进任何摘要、没有摘要保护，**不是证据**；这里只转录，任何一步的结论都不看它）："
                         + "；".join(shown))
        else:
            lines.append("  - 环境记录：INT-3 的输出没有点名已写成的环境记录，没有转录")
        lines.append("  - 这个标签是 INT-3 自己报的，**不是 INT-2 的校验真的被调用过的证明**；"
                     "调用次数只写在环境记录里，而环境记录不是证据。" + _record_remarks(o))
        lines.append(f"  - `run` 内部复算的锚：`verify_anchored = {o.get('verify_anchored')}`，来源 `{o.get('verify_anchor_origin')}`"
                     f"（同一进程刚算出的值，只说明核对这条线是通的），结论 `{o.get('verify_conclusion')}`")
    else:
        lines.append(f"- `int3.run` {state('int3.run')}：没有执行" + (no_int2 if run["reason_code"] == needs_int2 else ""))
    c = cust["outputs"]
    if c:
        skipped = c.get("checks_skipped")
        reasons: dict[str, list[str]] = {}
        for item in skipped or []:
            reasons.setdefault(str(item.get("reason")), []).append(str(item.get("check")))
        text = "；".join(f"`{reason}`：" + "、".join(f"`{n}`" for n in names) for reason, names in sorted(reasons.items()))
        counts = ("INT-3 的输出没有给出检查的执行数与跳过数" if skipped is None or c.get("checks_executed") is None else
                  f"执行检查 {c.get('checks_executed')} 项，跳过 {len(skipped)} 项" + (f"（{text}）" if text else ""))
        lines.append(f"- `int3.verify_custody` {state('int3.verify_custody')}：范围 `{c.get('scope')}`，`ok = {c.get('ok')}`，"
                     f"`anchored = {c.get('anchored')}`，结论 `{c.get('conclusion')}`；{counts}")
        record, missing = c.get("environment_record") or {}, "INT-3 的输出没有给出"
        lines.append("  - 这次复算报出的 INT-2 结构校验：" + (f"`{c['int2_validator']}`" if c.get("int2_validator") else missing) + "；环境记录："
                     + ("已写" if record.get("written") else f"没有写（`{record.get('reason')}`）" if record else missing))
        lines.append("  - 两个外部摘要取自第 23 步的输出，由总装工具保存后传入；单机上这只证明摘要绑定，不证明冻结当时另有人留存。")
    else:
        lines.append(f"- `int3.verify_custody` {state('int3.verify_custody')}：没有执行" + (no_int2 if cust["reason_code"] == needs_int2 else ""))
    return lines + [""]


def _catalogue_scan_lines(scan: Any) -> list[str]:
    """门控清单完整性扫描的逐条结果：清单外的用例、没有声明的门控、文件里找不到的编号、读不了的文件、对不上的例外。"""
    if not isinstance(scan, dict):
        return []
    lines = [f"清单完整性扫描（`{scan['scanned']}`，按清单不扫描：{_names(scan['files_excluded'])}）："
             + ("完整。" if scan["complete"] else f"**不完整，共 {gate_scan.gap_count(scan)} 处；补进 `research/assembly/gated_tests.json` 之后重新总装。**"), ""]
    lines += [f"- **清单外的带门控用例** `{x['id']}`：扫描看到 {_names(x['signs'])}" for x in scan["uncatalogued"]]
    lines += [f"- **清单没有声明的门控** `{x['id']}`：碰到 {_names(x['signs'])}，清单声明的是 {_names(x['declared'])}" for x in scan["undeclared_signs"]]
    lines += [f"- **文件里找不到的清单编号** `{name}`：测试文件在，里面没有这个类名或方法名" for name in scan["ids_not_found"]]
    lines += [f"- **读不了的测试文件** `{name}`：里面有没有带门控的用例不知道" for name in scan["unreadable_files"]]
    lines += [f"- 例外清单里对不上的条目（只提示，不改状态）`{x['id']}`（`{x['list']}`）：{gate_scan.stale_text(x['problem'])}" for x in scan["stale_exceptions"]]
    # 0.10.0 之前的报告没有这一项。它不改“完整”与否：这样的用例在上面的表里逐条是 `test_not_on_this_sha`，这一步因此不会通过。
    lines += [f"- 清单里的编号所在的测试文件不在本检出（不改上面的结论；逐条见上表的 `test_not_on_this_sha`）`{name}`"
              for name in scan.get("ids_without_test_file", [])]
    return lines + ([""] if len(lines) > 2 else [])


def _full_suite_line(full: dict[str, Any], bare_lines: Any = None) -> str:
    """合计里全量单测的一行。跳过的次数与被跳过的用例数分开写；`executed` 是一次都没跳过的用例数，清单不可信时没有这个数。

    `bare_lines` 是本机段里的 `skips_on_bare_lines`：3.10 及以前的解释器把同一条用例第二次及以后的跳过打成光秃秃的一行，
    类级、模块级夹具里的跳过也是同样的一行，分不开；有这样的行时在这里提一句。
    """
    methods, executed = full.get("skipped_methods"), full.get("executed")
    skipped = f"跳过 {full['skipped']} 次" + ("" if methods is None else f"（涉及 {methods} 条用例）")
    bare = sum(bare_lines.values()) if isinstance(bare_lines, dict) else 0
    return (f"- 全量单测：共 {full['ran']} 条，一次都没有跳过的 {'数不出来' if executed is None else f'{executed} 条'}，{skipped}，"
            f"失败 {full['failures']}，报错 {full['errors']}"
            + ("" if full["skip_list_complete"] else "（逐行读到的跳过与汇总行对不上，跳过清单不可信）")
            + (f"（其中 {bare} 次读自这个解释器不带用例名的跳过行，记在前一条用例名下；它们也可能是类级或模块级夹具里的跳过）" if bare else ""))


def _skip_count_text(test: dict[str, Any]) -> str:
    """门控测试表里“unittest 结论”一栏的后缀：一条用例跳过不止一次时写明次数（各次的原文在“原文”一栏，用 ` | ` 隔开）。"""
    events = test.get("skip_events")
    return f"（{events} 次）" if isinstance(events, int) and events > 1 else ""


def render_markdown(report: dict[str, Any]) -> str:
    det, local = report["deterministic"], report["local"]
    git, tot = det["git"], det["totals"]
    steps = {s["id"]: s for s in det["steps"]}
    lines = [f"# INT-4 总装报告（{report['role']}）", "",
             f"- HEAD：`{git['head_sha']}`；工作树{'**有未提交改动**' if git['dirty'] else '干净' if git['dirty'] is False else '状态未知'}",
             f"- 基线引用 `{git['base_ref']}`：`{git['base_sha']}`；HEAD {_on_base_text(git)}",
             f"- `deterministic_sha256`：`{report['deterministic_sha256']}`", f"- `report_sha256`：`{report['report_sha256']}`",
             f"- 工具：`{det['tool_version']}`", ""]
    lines += [f"> {s}" for s in det["statement"]] + [""]
    warnings = []
    if not det["selection"]["complete_run"]:
        warnings.append("本次带了 `--only`，不是完整运行，不能用于判定。")
    if git["dirty"] or git.get("dirty_at_end"):
        warnings.append("工作树不干净，本报告不对应单一的 dev SHA。")
    if git.get("head_on_base") is not True:
        warnings.append(f"HEAD 不是基线引用 `{git['base_ref']}` 上的提交（合入前的分支、临时合并，或基线解析不到）。本报告不是验收运行。")
    if git.get("base_ref") != DEFAULT_GIT_BASE:
        warnings.append(f"基线引用是 `{git.get('base_ref')}`，不是默认的 `{DEFAULT_GIT_BASE}`（`--git-base` 被改过）："
                        "HEAD 是否在 dev 上没有核对，KB 的 append-only 检查也不是对着 dev 做的。本报告不是验收运行。")
    missing = [m for m, ok in det["modules_present"].items() if not ok]
    if missing:
        warnings.append("以下模块不在当前 SHA 上（尚未合入），相关步骤记为 not_available：" + "、".join(f"`{m}`" for m in missing) + "。")
    if det["redactions"]:
        warnings.append(f"确定性段有 {len(det['redactions'])} 处含本机路径的字符串已被替换：{det['redactions']}。")
    lines += [f"**注意：{w}**" for w in warnings] + ([""] if warnings else [])

    c = tot["steps"]
    lines += ["## 合计", "",
              f"- 步骤：共 {c['total']}，执行 {c['executed']}（通过 {c['passed']}，失败 {c['failed']}），"
              f"未执行 {c['not_executed']}（跳过 {c['skipped']}，不可用 {c['not_available']}）"]
    full = tot["unittest_full"]
    lines.append("- 全量单测：未运行" if full is None else
                 _full_suite_line(full, local["steps"].get("selfcheck.unittest", {}).get("skips_on_bare_lines")))
    gated = tot["gated_tests"]
    lines.append("- 门控测试：未运行" if gated is None else
                 f"- 门控测试（按用例数，一条用例跳过几次都只算一条）：共 {gated['total']}，执行 {gated['executed']}"
                 f"（通过 {gated['passed']}，失败 {gated['failed']}），跳过 {gated['skipped']}，不可用 {gated['not_available']}")
    six, one = tot["issue62_inferred_6_plus_1"]["pm_atlas_6"], tot["issue62_inferred_6_plus_1"]["symlink_1"]
    if six and one:
        lines.append(f"- 推断的 6 + 1（待维护者确认）：pm-atlas 6 条通过 {six['passed']}/{six['total']}；符号链接 1 条通过 {one['passed']}/{one['total']}")
    if tot["uncatalogued_skips"]:
        lines.append(f"- 全量单测里有 {len(tot['uncatalogued_skips'])} 条被跳过的用例不在门控清单内：" + "、".join(f"`{t}`" for t in tot["uncatalogued_skips"]))
    scanned = tot.get("gated_catalogue_scan")
    gated_step = steps["tests.gated"]
    if scanned is None and gated_step["status"] in ("passed", "failed"):
        # 第 11 步执行了，报告里却没有扫描结果：扫描自己没做成（清单的例外写坏了、测试目录不在）。不能写成“没有执行”。
        lines.append(f"- 门控清单完整性扫描：**没有做成**（第 11 步执行了，状态 {gated_step['status']}，`{gated_step['reason_code']}`；"
                     "扫描在读清单或测试目录时出错，原文在本机段 `local.steps[tests.gated].parse_error`）；清单是否完整没有核对")
    elif scanned is None:
        lines.append("- 门控清单完整性扫描：未运行（第 11 步没有执行）；清单是否完整没有核对")
    else:
        verdict = ("完整" if scanned["complete"] else
                   f"**不完整**：清单外的带门控用例 {scanned['uncatalogued']} 条，清单没有声明的门控 {scanned['undeclared_signs']} 条，"
                   f"文件里找不到的清单编号 {scanned['ids_not_found']} 条，读不了的测试文件 {scanned['unreadable_files']} 个（逐条见“门控测试”一节）")
        stale = f"；例外清单里对不上的条目 {scanned['stale_exceptions']} 条（只提示）" if scanned["stale_exceptions"] else ""
        empty = "（一个测试文件都没有扫描到：没有东西可对，这个“完整”是空的）" if scanned["complete"] and not scanned["files_scanned"] else ""
        lines.append(f"- 门控清单完整性扫描（静态读 `tests/test_*.py`，不执行测试）：扫描 {scanned['files_scanned']} 个文件，"
                     f"看到带门控迹象的用例 {scanned['gated_tests_seen']} 条；{verdict}{empty}{stale}")
    m = tot["matrix"]
    if m:
        lines.append(f"- 矩阵：共 {m['rows']} 行，符合预期 {m['as_expected']}，偏离 {m['deviates']}，取不到实际值 {m['not_available']}")
    if tot["module_unmet_items"]:
        lines.append(f"- 模块自报的未过项 {len(tot['module_unmet_items'])} 条（判定时逐条成为阻塞项，除非维护者点名签认）：")
        lines += [f"  - `{x['id']}`：{x['detail']}" for x in tot["module_unmet_items"]]
    if tot["module_unmet_items_unreadable"]:
        lines.append("- **模块报未过项的字段读不出（不是列表）：" + _names(tot["module_unmet_items_unreadable"])
                     + "。读不出不等于没有未过项；判定时算缺项。**")
    lines.append("")

    lines += ["## 步骤", ""]
    lines += _table(["序", "步骤", "状态", "原因代码", "说明", "退出码", "耗时 ms"],
                    [[s["order"], f"`{s['id']}`", s["status"], f"`{s['reason_code']}`" if s["reason_code"] else "", s["reason"] or "",
                      "" if s["exit_code"] is None else s["exit_code"], local["steps"].get(s["id"], {}).get("duration_ms") or ""]
                     for s in det["steps"]])
    bad = [(s["id"], e) for s in det["steps"] for e in s["expectations"] if not e["ok"]]
    if bad:
        lines += ["### 与固定值不符", ""]
        lines += _table(["步骤", "字段", "期望", "实际"], [[f"`{i}`", f"`{e['field']}`", f"`{e['expected']}`", f"`{e['actual']}`"] for i, e in bad])

    lines += ["## 命令", "", "`{python}` 是当前解释器，`{out}` 是输出目录，`{PM_ATLAS_BIN}` 是同名环境变量指向的二进制。", ""]
    lines += [f"{s['order']}. `{s['id']}`：" + ("（无命令，由前面步骤的输出推出）" if not s["argv"] else "`" + " ".join(s["argv"]) + "`")
              for s in det["steps"]] + [""]

    lines += ["## 环境与版本", ""]
    slot = det["source"]["slot"]
    lines += [f"- 槽位 `{slot['slot_id']}`，`{slot['lean_toolchain']}`，githash `{slot['lean_githash']}`，Mathlib {'加载' if slot['mathlib_loaded'] else '不加载'}",
              f"- 槽位 Lean：{'可用' if det['lean']['available'] else '不可用（lean_unavailable）'}；固定源文件散列{'一致' if slot['sources_ok'] else '**不一致**'}",
              "- 冻结候选集：`{sha}`，{cases} 例 {candidates} 候选".format(
                  sha=det["source"]["frozen_candidates"]["candidates_sha256"], **det["source"]["frozen_candidates"]["totals"])]
    for name in BINARY_ENVS:
        info = report["build_dependent"]["binaries"][name]
        lines.append(f"- `{name}`：未提供" if info is None else f"- `{name}`：`{info['file_name']}`，{info['size_bytes']} 字节，sha256 `{info['sha256']}`（随构建变化）")
    env = local["environment"]
    imports, imports_local = det.get("child_imports") or {}, local.get("child_imports") or {}
    lines.append(f"- 子进程导入 `{imports.get('package')}` 的位置：" + ("只有本检出（所有步骤之前核对过；不是这样时 `run` 不执行、不出报告）"
                                                              if imports.get("only_from_checkout") is True else "**报告里没有这项核对的记录**")
                 + "；本机设置了的导入路径环境变量（只记名字，不参与对齐）：" + _names(imports_local.get("import_path_env_set")))
    lines += [f"- 本机能否创建符号链接：{'能' if det['symlinks_permitted'] else '不能'}",
              f"- 本机（不参与对齐）：{env['os_family']} {env['os_release']} {env['machine']}，{env['python_implementation']} {env['python_version']}", ""]

    e1 = steps["replay.real_atlas"]
    lines += ["## 原始 23 例 115 候选", ""]
    if e1["outputs"]:
        o = e1["outputs"]
        lines += [f"- `measurement_status = {o['measurement_status']}`（`{o['not_measured_reason']}`）：不可测，不是 0 分",
                  f"- 用例 {o['total_cases']}（可评 {o['evaluable_cases']}），候选 {o['bridge_candidates_total']}，被拦截 {o['bridge_candidates_blocked']}，"
                  f"可计分 {o['bridge_candidates_scorable']}，完整重建 {o['full_reconstruction_candidates']}",
                  f"- `graph_sha256` {_short(o['graph_sha256'])}，`report_sha256` {_short(o['report_sha256'])}，seed `{o['seed']}`"]
    else:
        lines.append(f"- 未执行：{e1['status']}，{e1['reason']}")
    cmp_ = steps["candidates.compare"]
    if "identical_to_frozen" in cmp_["outputs"]:
        o = cmp_["outputs"]
        lines.append(f"- 重新导出的候选集与冻结集{'逐条相同' if o['identical_to_frozen'] else '**不同**'}；共同样本 {o['common_sample']['cases']} 例 "
                     f"{o['common_sample']['candidates']} 候选；只在冻结集 {len(o['only_in_frozen'])}，只在新集 {len(o['only_in_regenerated'])}，"
                     f"内容变化 {len(o['changed_candidates'])}")
    else:
        lines.append(f"- 候选集比较未执行：{cmp_['status']}，{cmp_['reason']}")
    lines.append("")

    tests = steps["tests.gated"]["outputs"].get("tests")
    lines += ["## 门控测试", ""]
    if tests:
        messages = local["steps"].get("tests.gated", {}).get("messages", {})
        lines += _table(["分组", "测试", "unittest 结论", "状态", "原因代码", "原文"],
                        [[t["group"], f"`{t['id']}`", t["unittest_outcome"] + _skip_count_text(t), t["status"],
                          f"`{t['reason_code']}`" if t["reason_code"] else "",
                          messages.get(t["id"], "") if t["unittest_outcome"] != "ok" else ""] for t in tests])
    elif gated_step["status"] in ("passed", "failed"):
        lines += [f"没有逐条结果：这一步执行了，状态 {gated_step['status']}，{gated_step['reason']}", ""]
    else:
        lines += [f"未执行：{gated_step['status']}，{gated_step['reason']}", ""]
    lines += _catalogue_scan_lines(gated_step["outputs"].get("catalogue_scan"))

    chain = steps["chain.candidate"]
    lines += ["## 候选 ID 证据链", ""]
    if chain["outputs"].get("hops"):
        lines.append(f"候选 `{chain['outputs']['candidate_id']}`（预置阳性，`counts_as_search_success = {chain['outputs']['counts_as_search_success']}`）：")
        lines.append("")
        lines += _table(["跳", "相接", "摘要"], [[h["hop"], "是" if h["ok"] else "**否**",
                                             "；".join(f"{k} {_short(v)}" for k, v in h["digests"].items())] for h in chain["outputs"]["hops"]])
    else:
        lines += [f"未完成：{chain['status']}，{chain['reason']}", ""]
    lines += _receipt_lines(steps["int1.recheck"]) + _freeze_lines(steps)

    rows = steps["matrix.public_cases"]["outputs"].get("rows", [])
    lines += ["## 公开样例矩阵", ""]
    lines += _table(["类", "行", "极性", "预期", "实际", "结论", "退回 / 原因"],
                    [[r["kind_title"], f"`{r['row']}`", "正" if r["polarity"] == "positive" else "负",
                      "；".join(f"{k}={v}" for k, v in r["expected"].items()),
                      "—" if r["actual"] is None else "；".join(f"{k}={v}" for k, v in r["actual"].items()),
                      r["outcome"] + (f"（{r['deviation']}）" if r["deviation"] else ""),
                      r["return_to"] or " ← ".join(f"`{c}`" for c in (r["reason_code"], r["supplier_reason_code"]) if c)] for r in rows])
    lines += ["矩阵读出的是各模块自己的结论；INT-2、INT-3、#36 的行来自公开合成题，INT-1 的正例是预置阳性，均不是真实题成绩。", ""]
    return "\n".join(lines)
