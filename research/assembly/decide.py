"""四个场次（离线单轮、付费三组、两轮、公网）的开测判定建议。

只读三样东西：总装报告、独立复跑者的报告（对齐在这里现做，不接受事先算好的对齐结果）、人工维护的门禁文件。
不联网，不调用模型。结论是建议，不是授权；本工具不开正式题、不部署、不启动任何付费调用。

- no_go：至少有一条负面事实（步骤失败、矩阵偏离、复跑不一致、所需门禁未满足）。
- conditional：没有负面事实，但证据不全（步骤没跑、没有复跑报告、报告不在确认过的 dev SHA 上、基线引用不是默认值、报告出自别的工具版本、
  模块自报的未过项没有签认或读不出、固定源复核回执不是整体通过而没有签认、报告里读不出门控清单的完整性扫描、门禁快照未确认或过期等）。
- go：没有任何阻塞项。

工具核对不了的事有两件，都只能靠门禁文件里的人工确认：两份报告是否出自两个人（`independent_rerunner`），
以及 GitHub 上各项门禁的真实状态。为了让人工确认落到具体对象上，门禁文件要写明确认的 dev SHA 和复跑报告的摘要。
"""

from __future__ import annotations

import datetime as _dt
import re
from typing import Any

from . import TOOL_VERSION, gate_scan
from .common import DEFAULT_GIT_BASE, AssemblyError, digest, is_sha256
from .compare import check_report, compare_reports
from .report import RECHECK_STEP, recheck_receipt_item
from .steps import build_steps

GATES_SCHEMA = "pm725.assembly.gates/v1"
DECISION_SCHEMA = "pm725.assembly.decision/v2"
NEGATIVE, MISSING = "negative", "missing"
MAX_AGE_DAYS_LIMIT = 7
# 最低要求：门禁文件可以给场次加门禁，不能少于这里列的。要删减得改这份代码并经过复核。
REQUIRED_COMMON = ("int_modules_merged_same_sha", "issue35_semantic_export_merged", "independent_rerunner")
REQUIRED_BY_SESSION = {
    "offline_single_round": ("issue36_independent_sealing",),
    "paid_three_arm": ("issue36_independent_sealing", "issue40_budget"),
    "two_round": ("issue36_independent_sealing", "issue37_recovery"),
    "public_network": ("issue36_independent_sealing", "issue38_dual_identity_receipts"),
}
_HEX40 = re.compile(r"^[0-9a-f]{40}$")
INDEPENDENCE_NOTE = ("独立性只由人工门禁 independent_rerunner 担保：角色标记是运行者自己给的，报告没有签名，"
                     "工具无法证明两份报告出自两个人。")


def _date(text: Any, what: str) -> _dt.date:
    try:
        return _dt.date.fromisoformat(text)
    except (TypeError, ValueError):
        raise AssemblyError(f"{what} must be a YYYY-MM-DD date, got {text!r}") from None


def _need(condition: bool, message: str) -> None:
    if not condition:
        raise AssemblyError(f"gates file: {message}")


def _str_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(x, str) for x in value)


def check_gates(gates: Any) -> dict[str, Any]:
    if not isinstance(gates, dict) or gates.get("schema") != GATES_SCHEMA:
        raise AssemblyError(f"gates file is not a {GATES_SCHEMA} document")
    for key, kind in (("snapshot", dict), ("gates", dict), ("common_required_gates", list), ("sessions", dict)):
        _need(isinstance(gates.get(key), kind), f"{key!r} must be a JSON {kind.__name__}")
    snap = gates["snapshot"]
    checked = _date(snap.get("checked_on"), "snapshot.checked_on")
    _need(isinstance(snap.get("confirmed"), bool), "snapshot.confirmed must be true or false")
    age = snap.get("max_age_days", 0)
    _need(isinstance(age, int) and not isinstance(age, bool) and 0 <= age <= MAX_AGE_DAYS_LIMIT,
          f"snapshot.max_age_days must be an integer from 0 to {MAX_AGE_DAYS_LIMIT}")
    if snap["confirmed"]:
        _need(_date(snap.get("confirmed_on"), "snapshot.confirmed_on") >= checked, "snapshot.confirmed_on is earlier than snapshot.checked_on")
    for name, gate in gates["gates"].items():
        _need(isinstance(gate, dict), f"gate {name} must be an object")
        _need(gate.get("status") in ("met", "not_met"), f"gate {name}: status must be met or not_met")
        _need(isinstance(gate.get("issue"), int) and all(isinstance(gate.get(k), str) and gate[k] for k in ("title", "needed_for_met")),
              f"gate {name}: issue, title and needed_for_met are required")
    _need(_str_list(gates["common_required_gates"]), "common_required_gates must be a list of gate names")
    lacking = sorted(set(REQUIRED_COMMON) - set(gates["common_required_gates"]))
    _need(not lacking, f"common_required_gates lacks {lacking}")
    _need(set(gates["sessions"]) == set(REQUIRED_BY_SESSION), f"sessions must be exactly {sorted(REQUIRED_BY_SESSION)}")
    for name, session in gates["sessions"].items():
        _need(isinstance(session, dict) and isinstance(session.get("title"), str) and _str_list(session.get("required_gates")),
              f"session {name} needs a title and a required_gates list")
        lacking = sorted(set(REQUIRED_BY_SESSION[name]) - set(session["required_gates"]))
        _need(not lacking, f"session {name} lacks required gates {lacking}")
    needed = set(gates["common_required_gates"]) | {g for s in gates["sessions"].values() for g in s["required_gates"]}
    unknown = sorted(needed - set(gates["gates"]))
    _need(not unknown, f"sessions refer to undefined gates: {unknown}")
    _need(_str_list(gates.get("acknowledged_module_unmet_items", [])), "acknowledged_module_unmet_items must be a list of item ids")
    merged, rerunner = gates["gates"]["int_modules_merged_same_sha"], gates["gates"]["independent_rerunner"]
    if merged["status"] == "met":
        _need(isinstance(merged.get("dev_sha"), str) and bool(_HEX40.match(merged["dev_sha"])),
              "gate int_modules_merged_same_sha is met but dev_sha is not a full 40-hex commit id")
    if rerunner["status"] == "met":
        _need(is_sha256(rerunner.get("rerun_report_sha256")),
              "gate independent_rerunner is met but rerun_report_sha256 (the confirmed re-run report) is not recorded")
    return gates


def _blocker(code: str, kind: str, detail: str) -> dict[str, str]:
    return {"code": code, "class": kind, "detail": detail}


def unmet_items(report: dict[str, Any], gates: dict[str, Any]) -> list[dict[str, Any]]:
    """要维护者逐条签认的未过项，各带是否已签认：报告里的模块自报未过项，加上回执不是整体通过时的那一项。

    前者取自报告的 `totals.module_unmet_items`；它不是列表时这一部分为空，由 `unmet_item_blockers` 记成缺项。
    后者取自报告里第 14 步转录的回执状态（`report.recheck_receipt_item`），与模块自己的清单里有没有对应的一条无关：
    模块把清单清空、或以后的版本不再报那一条，回执只要还不是整体通过，这一项就在。
    """
    acknowledged = set(gates.get("acknowledged_module_unmet_items", []))
    listed = report["deterministic"]["totals"].get("module_unmet_items")
    items = list(listed) if isinstance(listed, list) else []
    receipt = recheck_receipt_item(next((s for s in report["deterministic"]["steps"] if s["id"] == RECHECK_STEP), None))
    return [{**item, "acknowledged": item["id"] in acknowledged} for item in items + ([receipt] if receipt else [])]


def unmet_item_blockers(report: dict[str, Any], gates: dict[str, Any]) -> list[dict[str, str]]:
    """未过项这一条线上的阻塞项：没签认的逐条阻塞；读不出的、编号重复的，整条线不可信，同样阻塞。

    “报告里一条未过项都没有”只有在报告明说每个字段都读到了列表时才成立：`module_unmet_items` 必须是列表，
    `module_unmet_items_unreadable` 必须是空列表。缺了这两项中的任何一项（例如旧版本工具出的报告）都算读不出。
    """
    totals = report["deterministic"]["totals"]
    out = []
    unreadable = totals.get("module_unmet_items_unreadable")
    if not isinstance(totals.get("module_unmet_items"), list) or not isinstance(unreadable, list):
        out.append(_blocker("module_unmet_items_unreadable:report", MISSING,
                            "报告的 totals 里没有成形的 module_unmet_items 与 module_unmet_items_unreadable，读不出模块报了哪些未过项"))
    for name in unreadable if isinstance(unreadable, list) else []:
        out.append(_blocker(f"module_unmet_items_unreadable:{name}", MISSING,
                            "模块输出里报未过项的这个字段不是列表（缺失、为空值或改了形状），读不出它报了几条；这不等于没有未过项"))
    items = unmet_items(report, gates)
    ids = [item["id"] for item in items]
    repeated = sorted({i for i in ids if ids.count(i) > 1})
    if repeated:
        out.append(_blocker("module_unmet_item_ids_not_unique", MISSING,
                            f"报告里有编号相同的未过项，一次签认会盖住不止一条：{repeated}"))
    for item in items:
        if not item["acknowledged"]:
            what = "回执不是整体通过" if item.get("kind") == "recheck_receipt_not_fully_passed" else "模块自报的未过项"
            out.append(_blocker(f"module_unmet_item:{item['id']}", MISSING,
                                f"{what}，尚未由维护者在门禁文件的 acknowledged_module_unmet_items 里签认：{item['detail']}"))
    return out


GATED_STEP = "tests.gated"


def catalogue_scan_blockers(step: dict[str, Any] | None) -> list[dict[str, str]]:
    """门控清单完整性扫描这一条线上的阻塞项，读自报告里第 11 步的 `outputs.catalogue_scan`。

    清单不完整时第 11 步自己是 `failed`（负面事实，已有 `step_failed:tests.gated`）；这里把不完整的每一条另外点名。
    第 11 步执行了、报告里却没有成形的扫描结果（`0.8.0` 之前的工具出的报告，或这一块被拿掉）时记一条缺项：
    读不出不等于清单完整。第 11 步没有执行时不记，那时已有步骤自己的阻塞项。例外清单里对不上的条目不是阻塞项。
    """
    if not step or step.get("status") not in ("passed", "failed"):
        return []
    gaps = gate_scan.scan_gaps((step.get("outputs") or {}).get("catalogue_scan"))
    if gaps is None:
        return [_blocker("gated_catalogue_scan_unreadable", MISSING,
                         "报告的第 11 步里没有成形的门控清单完整性扫描结果（旧版本工具出的报告，或这一块被改过）；清单是否完整没有核对")]
    return [_blocker(code, MISSING, detail) for code, detail in gaps]


def report_blockers(report: dict[str, Any], gates: dict[str, Any]) -> list[dict[str, str]]:
    det = report["deterministic"]
    git = det["git"]
    out = []
    if report.get("role") != "assembler":
        out.append(_blocker("report_not_from_assembler", MISSING, f"报告的角色是 {report.get('role')!r}，判定须基于总装负责人的报告"))
    if det.get("tool_version") != TOOL_VERSION:
        # 判定用的是这一版的规则（步骤清单、期望值、门控清单）。别的版本写的报告，这些可能不是同一套：算缺项，用这一版重跑。
        out.append(_blocker("report_tool_version_differs", MISSING,
                            f"报告由 {det.get('tool_version')!r} 写出，做判定的工具是 {TOOL_VERSION!r}：两个版本的步骤、期望值与门控清单可能不同，"
                            "这份报告没有按这一版的规则核对过"))
    if not det["selection"]["complete_run"]:
        out.append(_blocker("partial_run", MISSING, "报告带了 --only，不是完整运行"))
    if det["selection"].get("nested"):
        out.append(_blocker("nested_run", MISSING, "报告产生于嵌套运行，测试步骤被跳过"))
    if git["head_sha"] is None:
        out.append(_blocker("no_git_head", MISSING, "报告没有 HEAD SHA"))
    if git["dirty"] is not False or git.get("dirty_at_end") is not False:
        out.append(_blocker("worktree_dirty", MISSING, "工作树不干净或状态未知，报告不对应单一的 dev SHA"))
    if git.get("head_sha_at_end") != git["head_sha"]:
        out.append(_blocker("head_moved_during_run", MISSING, f"运行结束时 HEAD 是 {git.get('head_sha_at_end')}，与开始时不同"))
    if git.get("base_sha") is None:
        out.append(_blocker("git_base_unresolved", MISSING, f"基线引用 {git.get('base_ref')!r} 在本地解析不到，无法确认 HEAD 在 dev 上"))
    elif git.get("head_on_base") is not True:
        out.append(_blocker("head_not_on_git_base", MISSING,
                            f"HEAD {git['head_sha']} 不是 {git.get('base_ref')}（{git['base_sha']}）上的提交：合入前的分支或临时合并，不是验收运行"))
    if git.get("base_ref") != DEFAULT_GIT_BASE:
        # 基线引用由运行者经 --git-base 给出：给 HEAD 时“HEAD 在基线上”恒为真，合入前的提交也读成在基线上。
        out.append(_blocker("git_base_not_default", MISSING,
                            f"报告的基线引用是 {git.get('base_ref')!r}，不是默认的 {DEFAULT_GIT_BASE!r}：HEAD 是否在 dev 上没有核对，不是验收运行"))
    merged = gates["gates"]["int_modules_merged_same_sha"]
    if merged["status"] == "met":
        if git["head_sha"] != merged["dev_sha"]:
            out.append(_blocker("head_differs_from_confirmed_dev_sha", MISSING,
                                f"报告的 HEAD 是 {git['head_sha']}，门禁文件确认的 dev SHA 是 {merged['dev_sha']}"))
        if git.get("base_sha") is not None and git["base_sha"] != merged["dev_sha"]:
            out.append(_blocker("git_base_differs_from_confirmed_dev_sha", MISSING,
                                f"KB 校验的基线 {git.get('base_ref')} 解析为 {git['base_sha']}，不是确认的 dev SHA {merged['dev_sha']}"))
    if det.get("redactions"):
        out.append(_blocker("deterministic_section_redacted", MISSING, f"确定性段有 {len(det['redactions'])} 处被替换的本机路径"))
    steps = {s["id"]: s for s in det["steps"]}
    for spec in build_steps():
        step = steps.get(spec.id)
        if step is None:
            out.append(_blocker(f"step_missing:{spec.id}", MISSING, "报告里没有这一步（清单与报告的版本不一致）"))
        elif step["status"] == "failed":
            out.append(_blocker(f"step_failed:{spec.id}", NEGATIVE, f"{step['reason_code']}：{step['reason']}"))
        elif step["status"] != "passed":
            out.append(_blocker(f"step_{step['status']}:{spec.id}", MISSING, f"{step['reason_code']}：{step['reason']}"))
    for row in steps.get("matrix.public_cases", {}).get("outputs", {}).get("rows", []):
        if row["outcome"] == "deviates":
            out.append(_blocker(f"matrix_row_deviates:{row['row']}", NEGATIVE,
                                f"{row['kind_title']}：{row['deviation']}，预期 {row['expected']}，实际 {row['actual']}；退回 {row['return_to']}"))
        elif row["outcome"] != "as_expected":
            out.append(_blocker(f"matrix_row_not_available:{row['row']}", MISSING, f"{row['kind_title']}：{row['reason_code']}"))
    for test in det["totals"].get("uncatalogued_skips") or []:
        out.append(_blocker(f"uncatalogued_skip:{test}", MISSING, "全量单测里被跳过，但不在门控测试清单内"))
    return out + catalogue_scan_blockers(steps.get(GATED_STEP)) + unmet_item_blockers(report, gates)


def rerun_blockers(report: dict[str, Any], comparison: dict[str, Any] | None, gates: dict[str, Any]) -> list[dict[str, str]]:
    if comparison is None:
        return [_blocker("no_independent_rerun_report", MISSING, "没有提供独立复跑者的报告（--rerun-report）")]
    out = []
    if comparison["same_run_suspected"]:
        out.append(_blocker("rerun_is_a_copy_of_the_same_run", MISSING, "复跑报告与总装报告的逐步耗时完全相同，是同一次运行的副本"))
    elif not comparison["independent_pair_claimed"]:
        out.append(_blocker("rerun_not_an_independent_pair", MISSING, "两份报告不是一份 assembler、一份 rerunner"))
    confirmed = gates["gates"]["independent_rerunner"]
    if confirmed["status"] == "met" and comparison["b"]["report_sha256"] != confirmed["rerun_report_sha256"]:
        out.append(_blocker("rerun_report_not_the_confirmed_one", MISSING,
                            f"复跑报告的 report_sha256 是 {comparison['b']['report_sha256']}，维护者确认的是 {confirmed['rerun_report_sha256']}"))
    if comparison["verdict"] == "mismatch":
        out.append(_blocker("rerun_comparison_mismatch", NEGATIVE, f"独立复跑有 {len(comparison['mismatches'])} 处确定性字段不一致"))
    elif comparison["verdict"] != "match":
        out.append(_blocker("rerun_comparison_has_gaps", MISSING, f"独立复跑一致，但有 {len(comparison['gaps'])} 个步骤两边都没有通过"))
    return out


def snapshot_blockers(gates: dict[str, Any], decision_date: _dt.date, today: _dt.date | None) -> list[dict[str, str]]:
    snap = gates["snapshot"]
    out = []
    if today is not None and decision_date != today:
        out.append(_blocker("decision_date_not_today", MISSING, f"判定日期 {decision_date} 不是本机今天的日期 {today}：快照是否过期按人工填的日期算，不可信"))
    if snap["confirmed"] is not True:
        return out + [_blocker("gate_snapshot_unconfirmed", MISSING,
                               f"门禁快照（{snap['checked_on']}）未经人工在判定时确认：需逐条核对 GitHub 上的状态并把 confirmed 设为 true")]
    confirmed = _date(snap.get("confirmed_on"), "snapshot.confirmed_on")
    age = (decision_date - confirmed).days
    if age < 0 or age > snap.get("max_age_days", 0):
        out.append(_blocker("gate_snapshot_stale", MISSING,
                            f"门禁快照确认于 {confirmed}，判定日期 {decision_date}，超出允许的 {snap.get('max_age_days', 0)} 天"))
    return out


def decide(report: dict[str, Any], gates: dict[str, Any], rerun: dict[str, Any] | None, decision_date: str, *,
           same_binaries: bool = False, today: str | None = None) -> dict[str, Any]:
    """`rerun` 是独立复跑者的报告本身。`today` 由命令行按系统时钟给出；纯函数调用可以不给，此时不核对判定日期。"""
    check_report(report, "report")
    check_gates(gates)
    day = _date(decision_date, "--decision-date")
    comparison = None if rerun is None else compare_reports(report, rerun, same_binaries=same_binaries)
    shared = (report_blockers(report, gates) + rerun_blockers(report, comparison, gates)
              + snapshot_blockers(gates, day, None if today is None else _date(today, "today")))
    sessions = {}
    for name in REQUIRED_BY_SESSION:
        session = gates["sessions"][name]
        blockers = list(shared)
        required = list(dict.fromkeys(list(gates["common_required_gates"]) + list(session["required_gates"])))
        for gate_id in required:
            gate = gates["gates"][gate_id]
            if gate["status"] != "met":
                blockers.append(_blocker(f"gate_not_met:{gate_id}", NEGATIVE, f"#{gate['issue']} {gate['title']}：{gate['needed_for_met']}"))
        kinds = {b["class"] for b in blockers}
        decision = "no_go" if NEGATIVE in kinds else "conditional" if blockers else "go"
        sessions[name] = {"title": session["title"], "decision": decision, "required_gates": required, "blockers": blockers,
                          "blocker_counts": {NEGATIVE: sum(b["class"] == NEGATIVE for b in blockers), MISSING: sum(b["class"] == MISSING for b in blockers)}}
    git = report["deterministic"]["git"]
    body = {
        "schema": DECISION_SCHEMA,
        "statement": "判定建议，不是授权。本工具只读报告与门禁文件，不联网、不开正式题、不部署、不启动付费调用。",
        "independence_note": INDEPENDENCE_NOTE,
        "decision_date": day.isoformat(),
        "report": {"role": report.get("role"), "deterministic_sha256": report["deterministic_sha256"], "report_sha256": report["report_sha256"],
                   "head_sha": git["head_sha"], "base_ref": git.get("base_ref"), "base_sha": git.get("base_sha"), "head_on_base": git.get("head_on_base")},
        "rerun": None if comparison is None else {
            "report_sha256": comparison["b"]["report_sha256"], "role": comparison["b"]["role"], "head_sha": comparison["b"]["head_sha"],
            "comparison_sha256": comparison["comparison_sha256"], "verdict": comparison["verdict"],
            "mismatches": len(comparison["mismatches"]), "gaps": len(comparison["gaps"]),
            "same_run_suspected": comparison["same_run_suspected"], "binaries_compared": same_binaries},
        "gates": {"gates_sha256": digest(gates), "checked_on": gates["snapshot"]["checked_on"],
                  "confirmed": gates["snapshot"].get("confirmed"), "confirmed_on": gates["snapshot"].get("confirmed_on"),
                  "confirmed_dev_sha": gates["gates"]["int_modules_merged_same_sha"].get("dev_sha"),
                  "confirmed_rerun_report_sha256": gates["gates"]["independent_rerunner"].get("rerun_report_sha256"),
                  "status": {k: v["status"] for k, v in gates["gates"].items()}},
        "module_reported_unmet_items": unmet_items(report, gates),
        "sessions": sessions,
    }
    return {**body, "decision_sha256": digest(body)}


def render_markdown(result: dict[str, Any]) -> str:
    rerun, gates, rep = result["rerun"], result["gates"], result["report"]
    on_base = {True: "在基线上", False: "**不在基线上**"}.get(rep["head_on_base"], "**与基线的关系未知**")
    lines = ["# INT-4 四个场次的开测判定建议", "", f"> {result['statement']}", "", f"> {result['independence_note']}", "",
             f"- 判定日期：{result['decision_date']}",
             f"- 报告：`{rep['report_sha256']}`，HEAD `{rep['head_sha']}`，基线 `{rep['base_ref']}` = `{rep['base_sha']}`（{on_base}）",
             "- 门禁文件确认的 dev SHA：" + (f"`{gates['confirmed_dev_sha']}`" if gates["confirmed_dev_sha"] else "未填写"),
             "- 复跑对齐：未提供复跑报告" if rerun is None else
             f"- 复跑对齐：{rerun['verdict']}（不一致 {rerun['mismatches']} 处，缺口 {rerun['gaps']} 个）；复跑报告 `{rerun['report_sha256']}`，"
             "门禁文件确认的复跑报告" + (f" `{gates['confirmed_rerun_report_sha256']}`" if gates["confirmed_rerun_report_sha256"] else "未填写"),
             f"- 门禁快照：核对于 {gates['checked_on']}，" + (f"确认于 {gates['confirmed_on']}" if gates["confirmed"] else "**未经人工确认**"),
             "", "| 场次 | 结论 | 负面事实 | 证据缺口 |", "| :--- | :--- | :--- | :--- |"]
    for name, s in result["sessions"].items():
        lines.append(f"| {s['title']} `{name}` | **{s['decision']}** | {s['blocker_counts'][NEGATIVE]} | {s['blocker_counts'][MISSING]} |")
    lines += ["", "## 模块自报未过项", ""]
    items = result["module_reported_unmet_items"]
    shared = next(iter(result["sessions"].values()))["blockers"]  # 报告一侧的阻塞项各场次相同
    unreadable = [b for b in shared if b["code"].startswith(("module_unmet_items_unreadable:", "module_unmet_item_ids_not_unique"))]
    lines += [f"- `{i['id']}`（{'已由维护者签认' if i['acknowledged'] else '**未签认，阻塞**'}）：{i['detail']}" for i in items]
    lines += [f"- **`{b['code']}`**：{b['detail']}" for b in unreadable]
    if not items and not unreadable:
        lines.append("- 报告里没有。对应模块的步骤没有通过时，这不代表模块没有未过项。")
    lines.append("")
    for name, s in result["sessions"].items():
        lines += [f"## {s['title']}：{s['decision']}", ""]
        lines += [f"- `{b['code']}`（{'负面事实' if b['class'] == NEGATIVE else '证据缺口'}）：{b['detail']}" for b in s["blockers"]] or ["- 没有阻塞项"]
        lines.append("")
    return "\n".join(lines)
