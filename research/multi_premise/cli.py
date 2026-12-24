"""命令行入口。全程离线，不需要密钥，不调用任何模型。

    python3 -m research.multi_premise.cli run --out-dir <目录>      # 全部复现：校准矩阵、配对追踪、遮蔽正例
    python3 -m research.multi_premise.cli evidence --out-dir <目录> # 只重跑内核取证（需要槽位 Lean）
    python3 -m research.multi_premise.cli recheck                   # 对公开样例做固定源复核
    python3 -m research.multi_premise.cli atlas-check               # 用 pm-atlas 重新索引，核对样例声称的图谱摘要
    python3 -m research.multi_premise.cli export-inputs --out-dir <目录> [--candidate-id ID]  # 写出逐候选的评分输入
    python3 -m research.multi_premise.cli score --hidden H --candidate C [--evidence E] [--recheck R] [--certificate K]
                                                [--trajectory-audit T]

退出码按子命令分别约定。2 一律表示输入不符合契约（含已提交证据包被拒用）。

- `run`：0 现场内核重跑、校准自检全过且与已提交产物逐字节一致；1 校准自检未过、与已提交产物不一致，
  或本次用 pm-atlas 重新索引得到的摘要与记录不一致（此时本次构造的回执全部为 `failed`，没有候选晋升）；
  3 未现场运行（没有槽位 Lean），此时仍用证据包文件完成评分并写出同样的报告，但不算现场核验。
  **0 不表示 issue 的验收全过**：未过项写在报告的 `unmet_items` 里，每次运行都打印到标准错误。
- `evidence`：0 现场重跑且与已提交证据包一致；1 不一致；3 没有槽位 Lean。
- `recheck`：0 内核导出为现场所得，回执 `required_checks_passed` 或 `passed`；1 回执 `failed`
  （含 pm-atlas 重新索引与记录不一致）；3 回执 `not_run`，或内核三项的对照对象取自证据包文件
  （回执内容照常打印，但不算现场复核）。
- `atlas-check`：0 一致；1 不一致；3 没有 pm-atlas。
- `export-inputs`：0 已写出；1 已写出，但本次用 pm-atlas 重新索引得到的摘要与记录不一致（导出的回执全部为 `failed`，
  清单里没有 `accepted` 的预期，与同一环境里的 `run` 结论相同）。只读 `--bundle` 指向的证据包文件，从不调用 Lean。
- `score`：0 已完成计分（结论见输出的 `final_class`，三种都可能）；输入文件读不到或畸形为 2。
  它只读给它的文件，不调用 Lean 也不调用 pm-atlas；交来的回执里没执行的项逐条打印到标准错误。

此外，Lean 进程出错（不是“不可用”）或写输出文件失败时，各子命令以 1 结束并在标准错误说明。

**`run` 与 `recheck` 的 0 也不表示固定源复核的每一项都执行了。** 回执状态 `required_checks_passed` 只说必过项全过；
哪些项执行了、哪些没有，写在输出的 `fixed_source_recheck` 里，没执行的项每次都逐条打印到标准错误
（`NOT EXECUTED (fixed-source recheck…): …`）。`atlas_entries_binding` 在有 pm-atlas（`--pm-atlas-bin` 或
`PM_ATLAS_BIN`）时由 `run` / `recheck` / `export-inputs` 现场执行；`upstream_recheck_from_source` 在 `dev` 上执行不了。
有 pm-atlas 但重新索引没有跑成（进程出错、不可执行、输出读不了）时该项记 `not_run` 并写明原因，退出码不变。

`fixed_source_recheck` 说的是哪一份回执，由它的 `describes` 写明：`run` 与 `export-inputs` 的是公开样例的回执
（`public_sample_receipt`，标准错误的前缀相应为 `NOT EXECUTED (fixed-source recheck, public sample receipt)`），
`recheck` 的是它打印的那一份（`receipt_in_this_output`）。别的候选可能用另一份回执或没有回执：
`export-inputs` 在清单的每条候选里写它自己那份的编号、状态与没执行的项，带 `--candidate-id` 时另在
`exported_candidate_recheck` 与标准错误里说这条候选自己的回执。

证据包文件的标注：`evidence_mode` / `kernel_card_source` 为 `committed_artifact` 仅当读入的文件与仓库目录里的
`data/kernel-evidence.json` 内容相同，**并且**这个摘要等于仓库目录里 `data/int1-report.json` 记下的证据包摘要；
否则标 `supplied_bundle_file`（`--bundle` 指向内容不同的文件，或仓库目录里那两个文件彼此对不上）。
“已提交”在这里指仓库目录里的文件，**没有对照 git 历史**（输出里写 `checked_against_git: not_run`）：
把两个文件一起改掉并各自重算自摘要，这个标注发现不了，要靠 `git status` / `git diff`。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from research.relation_evidence.lean_slot import LeanFailure, LeanSlot, LeanUnavailable

from . import calibration, evidence
from .common import PKG, REPO_ROOT, ContractError, HopError, load_json, sealed, utf8_console, write_json, write_text
from .recheck import recheck_fixed_source
from .render import markdown
from .scoring import score_candidate
from .semantic_intake import HEATH_BROWN_SAMPLE, load_pr58_sample

REPORT = PKG / "data" / "int1-report.json"
SUMMARY = PKG / "data" / "int1-report.md"
EXIT_OK, EXIT_FAILED, EXIT_CONTRACT, EXIT_NOT_RUN = 0, 1, 2, 3


def _live(args: argparse.Namespace) -> tuple[dict[str, Any], str, dict[str, Any], dict[str, float]]:
    return evidence.produce_bundle(args.slot, timeout=args.timeout)


def _committed_match(bundle: dict[str, Any], replay: str) -> dict[str, Any]:
    """现场结果与已提交证据包、复核源码是否逐字节一致。文件不存在时记为 None（首次生成）。"""
    committed = load_json(evidence.BUNDLE)["bundle_sha256"] if evidence.BUNDLE.is_file() else None
    replay_same = evidence.REPLAY.read_text(encoding="utf-8") == replay if evidence.REPLAY.is_file() else None
    return {"committed_bundle_sha256": committed, "bundle_matches_committed": None if committed is None else committed == bundle["bundle_sha256"],
            "replay_matches_committed": replay_same}


_BUNDLE_WORDING = {"committed_artifact": "已提交的内核证据包",
                   "supplied_bundle_file": "读入的证据包文件（未能确认它与已提交的那一份内容相同）"}


def _sealed_in_tree(path: Path, key: str) -> dict[str, Any] | None:
    """仓库目录里的一份产物；读不到、不是对象或自摘要不符时为 None（无从引用）。"""
    try:
        doc = load_json(path) if path.is_file() else None
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) and sealed(doc, key) else None


def _committed_reference() -> dict[str, Any]:
    """“已提交的证据包”的摘要，取自仓库目录里两个各自入库的文件，两者一致才算数。

    只拿 `data/kernel-evidence.json` 自己的摘要作参照不行：缺省的 `--bundle` 就是这个文件，读入的文件同它比较
    等于自己比自己，文件被改过也照样“相同”。所以另取 `data/int1-report.json` 记下的证据包摘要
    （`inputs.kernel_evidence.bundle_sha256`）对照：两个文件对不上时参照为 None，调用方不得标 `committed_artifact`。
    两个文件都只是仓库目录里的文件，这里不对照 git 历史，如实记 `checked_against_git: not_run`。
    """
    in_tree = _sealed_in_tree(evidence.BUNDLE, "bundle_sha256")
    report = _sealed_in_tree(REPORT, "report_sha256")
    bundle_digest = in_tree["bundle_sha256"] if in_tree is not None else None
    try:
        recorded = report["inputs"]["kernel_evidence"]["bundle_sha256"] if report is not None else None
    except (KeyError, TypeError):
        recorded = None
    agreed = bundle_digest if bundle_digest is not None and bundle_digest == recorded else None
    return {"committed_bundle_sha256": agreed,
            "committed_reference": {"in_tree_bundle_sha256": bundle_digest, "in_tree_report_records_bundle_sha256": recorded,
                                    "in_tree_files_agree": None if None in (bundle_digest, recorded) else bundle_digest == recorded,
                                    "checked_against_git": "not_run"}}


def _bundle_file_origin(bundle: dict[str, Any]) -> dict[str, Any]:
    """读入的证据包文件是不是已提交的那一份，按内容比较。

    `--bundle` 可以指向任何文件（例如某次现场运行写出的 `kernel-evidence.json`），所以不能一律标成
    `committed_artifact`：只有内容等于 `_committed_reference` 给出的参照才这样标，否则标 `supplied_bundle_file`。
    参照取不到（仓库目录里的证据包与报告对不上，或有一个读不到）时 `bundle_matches_committed` 为 None，同样不标。
    两种情形都没有调用 Lean。
    """
    reference = _committed_reference()
    digest_ = reference["committed_bundle_sha256"]
    same = None if digest_ is None else digest_ == bundle["bundle_sha256"]
    return {"evidence_mode": "committed_artifact" if same else "supplied_bundle_file", "bundle_matches_committed": same, **reference}


_REINDEX_TMP_NAME = re.compile(r"pm-atlas-reindex-[A-Za-z0-9_]+")


def _portable_reason(error: str | None) -> str | None:
    """重新索引没跑成的原因。上游的错误文本可能带着它的临时输出目录（每次运行都不同，还带着本机的临时目录路径），
    写进输出前把这一段换成占位符：原因照旧说明，`run-status.json` 与 `inputs-manifest.json` 不因此逐次不同。"""
    if error is None:
        return None
    for root in sorted({tempfile.gettempdir(), os.path.realpath(tempfile.gettempdir())}, key=len, reverse=True):
        error = error.replace(root, "<tmp>")
    return _REINDEX_TMP_NAME.sub("pm-atlas-reindex-*", error)


def _atlas_binding(record: dict[str, Any], pm_atlas_bin: Path | None) -> dict[str, Any]:
    """本次运行里用 pm-atlas 重新索引槽位根目录，核对记录声称的 `atlas_entries_sha256`。

    没有 pm-atlas 时记 `not_run`。有 pm-atlas 但重新索引没有跑成（进程出错、不可执行、输出读不了）时也记 `not_run`，
    原因写在 `error` 里：没有得到可比较的摘要，这一项就是没执行，不算通过也不算失败。
    """
    from research.amplifier.atlas_to_graph import reindex_entries_sha256

    expected = record["version"].get("atlas_entries_sha256")
    if expected is None:
        return {"expected_atlas_entries_sha256": None, "reindexed_atlas_entries_sha256": None,
                "error": "the record carries no atlas binding", "status": "not_applicable"}
    root = REPO_ROOT / "kb" / "entries" / "lean_kits.d" / record["slot_id"]
    fresh, error = reindex_entries_sha256({record["slot_id"]: root}, pm_atlas_bin=pm_atlas_bin)
    return {"expected_atlas_entries_sha256": expected, "reindexed_atlas_entries_sha256": fresh, "error": _portable_reason(error),
            "status": "not_run" if fresh is None else "passed" if fresh == expected else "failed"}


def _atlas_mismatch(atlas: dict[str, Any]) -> str | None:
    """只有不一致的重新索引结果才交给回执（本次构造的回执随之全部为 failed）。一致的结果不改回执，见 calibration 模块说明。"""
    return atlas["reindexed_atlas_entries_sha256"] if atlas["status"] == "failed" else None


PUBLIC_SAMPLE, THIS_OUTPUT = "public_sample_receipt", "receipt_in_this_output"
_SCOPE_LABEL = {PUBLIC_SAMPLE: "fixed-source recheck, public sample receipt", THIS_OUTPUT: "fixed-source recheck"}


def _scope_label(scope: dict[str, Any]) -> str:
    """标准错误里各行的前缀：说的是哪一份回执。"""
    describes = scope["describes"]
    if describes in _SCOPE_LABEL:
        return _SCOPE_LABEL[describes]
    return f"fixed-source recheck, receipt exported for {describes.partition(':')[2]}"


def _recheck_scope(receipt: dict[str, Any], atlas: dict[str, Any], describes: str, *, atlas_applies: bool = True) -> dict[str, Any]:
    """固定源复核到底执行了什么：回执里的清单，加上本次运行另外执行的 atlas 核对。`run`、`recheck`、`export-inputs` 共用。

    `receipt` 可以是回执本身，也可以是报告里的 `inputs.source_recheck`（两者同名字段相同）。
    `describes` 写明这是哪一份回执：一次运行里不同候选可以用不同的回执，只读这一块的人不该把它当成每条候选的。
    `atlas_applies` 为假表示这份回执的记录声称的是另一个图谱摘要，本次运行的 atlas 结果说的不是它：
    回执里这一项没执行就照旧列为没执行。
    """
    ran_here = atlas_applies and atlas["status"] in ("passed", "failed")
    still = []
    for u in receipt["unexecuted_checks"]:
        if u["id"] == "atlas_entries_binding" and atlas_applies:
            if ran_here:
                continue
            u = u | {"reason": atlas["error"] or u["reason"]}
        still.append(u)
    return {
        "describes": describes,
        "receipt_sha256": receipt["receipt_sha256"],
        # `required_checks_passed` 不是整体通过；只有 `passed` 表示回执里每一项都执行并通过。
        "receipt_status": receipt["status"],
        "executed_in_receipt": receipt["executed_checks"],
        "unexecuted_in_receipt": receipt["unexecuted_checks"],
        "not_applicable_in_receipt": receipt["not_applicable_checks"],
        # 本次运行里对 atlas 的核对。一致时不写进回执（回执与报告不随运行环境变化），所以单列在这里。
        "atlas_entries_binding_this_run": atlas,
        "unexecuted_this_run": still,
        "every_check_executed_this_run": not still,
    }


def _print_unexecuted(scope: dict[str, Any], *, run_level: bool = True) -> None:
    """本次运行里固定源复核没执行的项，逐条打印，前缀写明说的是哪一份回执。`run`、`recheck`、`export-inputs` 共用。

    `run_level=False` 时只打印这份回执自己的未执行项，不重复本次运行的 atlas 结果（同一次输出里已经说过）。
    """
    for u in scope["unexecuted_this_run"]:
        print(f"NOT EXECUTED ({_scope_label(scope)}): {u['id']}（{u['status']}）：{u['reason']}", file=sys.stderr)
    if not run_level:
        return
    a = scope["atlas_entries_binding_this_run"]
    if a["status"] == "passed" and any(u["id"] == "atlas_entries_binding" for u in scope["unexecuted_in_receipt"]):
        # 回执（与报告）里这一项仍记 not_run，本次运行却执行了：两处说法不同，这里说明各指什么。
        print("EXECUTED IN THIS RUN ONLY (fixed-source recheck): atlas_entries_binding（passed）：pm-atlas 重新索引与记录一致。"
              "这条结果只属于本次运行，不写进回执与报告，那里这一项仍记 not_run。", file=sys.stderr)
    if a["status"] == "failed":
        print(f"FAILED: atlas_entries_binding：pm-atlas 重新索引得到 {a['reindexed_atlas_entries_sha256']}，"
              f"记录声称 {a['expected_atlas_entries_sha256']}。本次构造的回执全部为 failed"
              "（含取自内核导出、自身不带图谱摘要的记录的回执），没有候选晋升。", file=sys.stderr)


def _evidence(args: argparse.Namespace) -> int:
    bundle, replay, request, timing = _live(args)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_json(args.out_dir / "kernel-evidence.json", bundle)
    write_json(args.out_dir / "kernel-evidence.request.json", request)
    write_text(args.out_dir / "kernel-evidence.replay.lean", replay)
    match = _committed_match(bundle, replay)
    print(json.dumps({"evidence_mode": "live_kernel", "bundle_sha256": bundle["bundle_sha256"], "counts": bundle["counts"],
                      **match, "timing_seconds": timing}, ensure_ascii=False, indent=1))
    return EXIT_FAILED if False in (match["bundle_matches_committed"], match["replay_matches_committed"]) else EXIT_OK


def _run(args: argparse.Namespace) -> int:
    start = time.monotonic()
    status: dict[str, Any] = {"schema": "pm725.multi-premise.run-status/v1"}
    replay: str | None = None
    try:
        if args.offline:
            raise LeanUnavailable("--offline was given")
        bundle, replay, _request, timing = _live(args)
        status |= {"evidence_mode": "live_kernel", "lean_not_run_reason": None, "lean_timing_seconds": timing,
                   **_committed_match(bundle, replay)}
    except LeanUnavailable as exc:
        bundle = evidence.load_bundle(args.bundle, args.slot)
        status |= {**_bundle_file_origin(bundle), "lean_not_run_reason": str(exc), "replay_matches_committed": None}
    # 有 pm-atlas 就现场执行 atlas 核对。不一致时交给回执（failed，候选不晋升）；一致时报告不变，结果写进运行状态。
    atlas = _atlas_binding(load_pr58_sample(), args.pm_atlas_bin)
    report, scores = calibration.build(bundle, atlas_mismatch_sha256=_atlas_mismatch(atlas))
    scope = _recheck_scope(report["inputs"]["source_recheck"], atlas, PUBLIC_SAMPLE)
    committed_report = load_json(REPORT)["report_sha256"] if REPORT.is_file() else None
    status |= {
        "bundle_sha256": bundle["bundle_sha256"], "report_sha256": report["report_sha256"],
        "committed_report_sha256": committed_report,
        "report_matches_committed": None if committed_report is None else committed_report == report["report_sha256"],
        "calibration_checks_met": report["calibration_checks_met"], "findings": report["findings"],
        "fixed_source_recheck": scope,
        "issue_acceptance": [{"item": x["item"], "status": x["status"]} for x in report["issue_acceptance"]],
        "unmet_items": [x["code"] for x in report["unmet_items"]],
        "candidates_scored": report["candidates_scored"],
    }
    drift = False in (status["bundle_matches_committed"], status["replay_matches_committed"], status["report_matches_committed"])
    if not report["calibration_checks_met"] or drift or atlas["status"] == "failed":
        code = EXIT_FAILED
    else:
        code = EXIT_OK if status["evidence_mode"] == "live_kernel" else EXIT_NOT_RUN
    status |= {"exit_code": code, "elapsed_seconds": round(time.monotonic() - start, 3)}

    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_json(args.out_dir / "int1-report.json", report)
    write_text(args.out_dir / "int1-report.md", markdown(report))
    write_json(args.out_dir / "int1-scores.json", scores)
    write_json(args.out_dir / "kernel-evidence.json", bundle)
    if replay is not None:
        write_text(args.out_dir / "kernel-evidence.replay.lean", replay)
    write_json(args.out_dir / "run-status.json", status)
    print(json.dumps(status, ensure_ascii=False, indent=1))
    for item in report["unmet_items"]:  # 说的是报告；本次运行另外执行了什么，由下面的 _print_unexecuted 说明
        print(f"UNMET (#59): {item['code']}：{item['summary']}", file=sys.stderr)
    _print_unexecuted(scope)
    if not report["calibration_checks_met"]:
        failed = [k for k, v in report["calibration_checks"].items() if not v]
        print(f"FAILED: 校准自检未过：{failed}", file=sys.stderr)
    elif drift:
        print("FAILED: 本次结果与 research/multi_premise/data/ 中已提交的产物不一致；"
              "若为有意变更，请用输出目录里的文件更新它们。", file=sys.stderr)
    elif code == EXIT_NOT_RUN:
        print(f"NOT RUN (live kernel): {status['lean_not_run_reason']}。"
              f"本次评分使用{_BUNDLE_WORDING[status['evidence_mode']]}（{status['evidence_mode']}），未做现场核验。", file=sys.stderr)
    return code


def _recheck(args: argparse.Namespace) -> int:
    """固定源复核。内核导出优先现场取；没有槽位 Lean 时改用证据包文件里的同一张声明卡，并如实标注。

    标注写在回执外面（回执只由记录、槽位与导出内容决定，两种取法得到同一份回执）。
    证据包文件若过不了核对，直接按契约错误退出，不把它降格成“未运行”。
    有 pm-atlas 时现场执行 atlas 核对：不一致则回执为 failed；一致时回执不变，结果单列在输出里。
    """
    record = load_pr58_sample(args.record)
    name = record["declaration"]
    try:
        if args.offline:
            raise LeanUnavailable("--offline was given")
        with LeanSlot(args.slot, timeout=args.timeout) as slot:
            decls = slot.export()
        card = evidence.declaration_card(decls[name], with_dependencies=False) if name in decls else None
        origin = {"kernel_card_source": "live_kernel", "lean_not_run_reason": None, "bundle_sha256": None,
                  "bundle_matches_committed": None, "committed_reference": None}
    except LeanUnavailable as exc:
        bundle = evidence.load_bundle(args.bundle, args.slot)
        card = bundle["declarations"].get(name)
        file_origin = _bundle_file_origin(bundle)
        origin = {"kernel_card_source": file_origin["evidence_mode"], "lean_not_run_reason": str(exc),
                  "bundle_sha256": bundle["bundle_sha256"], "bundle_matches_committed": file_origin["bundle_matches_committed"],
                  "committed_reference": file_origin["committed_reference"]}
    atlas = _atlas_binding(record, args.pm_atlas_bin)
    receipt = recheck_fixed_source(record, kernel_card=card, slot_path=args.slot, atlas_entries_sha256=_atlas_mismatch(atlas))
    scope = _recheck_scope(receipt, atlas, THIS_OUTPUT)
    if args.out:
        write_json(args.out, receipt)
    print(json.dumps({**origin, "fixed_source_recheck": scope, "receipt": receipt}, ensure_ascii=False, indent=1, sort_keys=True))
    _print_unexecuted(scope)
    if receipt["status"] == "failed":
        print("FAILED: 固定源复核未通过，见 receipt.checks 与 receipt.atlas_entries_binding", file=sys.stderr)
        return EXIT_FAILED
    if receipt["status"] == "not_run":
        print("NOT RUN: 没有该声明的内核导出，内核三项记 not_run", file=sys.stderr)
        return EXIT_NOT_RUN
    if origin["kernel_card_source"] != "live_kernel":
        print(f"NOT RUN (live kernel): {origin['lean_not_run_reason']}。内核三项的对照对象取自"
              f"{_BUNDLE_WORDING[origin['kernel_card_source']]}（{origin['kernel_card_source']}），"
              "回执内容已打印，但本次不算现场复核。", file=sys.stderr)
        return EXIT_NOT_RUN
    return EXIT_OK


def _atlas_check(args: argparse.Namespace) -> int:
    out = _atlas_binding(load_pr58_sample(args.record), args.pm_atlas_bin)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    if out["status"] in ("not_run", "not_applicable"):
        print(f"NOT RUN: {out['error']}", file=sys.stderr)
        return EXIT_NOT_RUN
    return EXIT_OK if out["status"] == "passed" else EXIT_FAILED


def _export_inputs(args: argparse.Namespace) -> int:
    """把逐候选的评分输入写成文件，之后可用 `score` 单条重放。

    只读 `--bundle` 指向的证据包文件（缺省为已提交的 `data/kernel-evidence.json`），从不调用 Lean，本机有没有 Lean 都一样。
    输出里的 `evidence_mode` 按读入文件的内容标注：与已提交证据包相同才是 `committed_artifact`，否则是 `supplied_bundle_file`。

    固定源复核的处理与 `run` 相同，免得同一环境里 `run` 说“不晋升”而这里导出一份可晋升的回执：
    有 pm-atlas 时现场执行 atlas 核对。一致或没有 pm-atlas：导出的回执就是报告里的那一份，输入与报告逐条对应。
    不一致：导出的回执全部是 `failed`，清单里的预期随之没有 `accepted`，退出码 1。
    没执行的项写进清单的 `fixed_source_recheck`，并逐条打印到标准错误。

    清单顶层的 `fixed_source_recheck` 说的是**公开样例**的回执（`describes: public_sample_receipt`），不一定是导出的那条候选的：
    有的对照用另一份回执（改过的记录、内核对照未运行、取自内核导出的记录），有的没有回执。所以每条候选另写它自己那份的
    编号、状态、没执行的项，以及是不是公开样例那一份；带 `--candidate-id` 时再在 `exported_candidate_recheck` 与标准错误里
    说这条候选自己的回执，免得只读顶层或标准错误的人拿到的是另一份回执的说法。
    """
    bundle = evidence.load_bundle(args.bundle, args.slot)
    atlas = _atlas_binding(load_pr58_sample(), args.pm_atlas_bin)
    report, scores, inputs = calibration.build_with_inputs(bundle, atlas_mismatch_sha256=_atlas_mismatch(atlas))
    scope = _recheck_scope(report["inputs"]["source_recheck"], atlas, PUBLIC_SAMPLE)

    def kind(receipt: dict[str, Any] | None) -> str:
        if receipt is None:
            return "no_receipt"
        return PUBLIC_SAMPLE if receipt["receipt_sha256"] == scope["receipt_sha256"] else "other_receipt"

    wanted = [args.candidate_id] if args.candidate_id else list(inputs)
    unknown = [c for c in wanted if c not in inputs]
    if unknown:
        raise ContractError(f"no such candidate id: {unknown}")
    manifest = []
    for cid in wanted:
        folder = re.sub(r"[^A-Za-z0-9._-]", "_", cid)  # 候选编号里的冒号不能当 Windows 文件名
        target = args.out_dir / folder
        target.mkdir(parents=True, exist_ok=True)
        argv = []
        for name, doc in inputs[cid].items():
            if doc is not None:
                write_json(target / f"{name}.json", doc)
                argv += [f"--{name.replace('_', '-')}", f"{folder}/{name}.json"]  # 文件名用下划线，选项名用连字符
        view = scores["scores"][cid]["recheck"]
        own = inputs[cid]["recheck"]
        manifest.append({"candidate_id": cid, "directory": folder, "score_arguments": argv,
                         "expected_final_class": scores["scores"][cid]["final_class"],
                         "expected_score_sha256": scores["scores"][cid]["score_sha256"],
                         # 这条候选的回执状态与没执行的项（没有回执时为 None）。`required_checks_passed` 不是整体通过。
                         "expected_recheck_status": view["status"],
                         "expected_recheck_unexecuted_checks": view["unexecuted_checks"],
                         # 导出的 recheck.json 是哪一份：它的编号（没有回执时为 None），以及是不是顶层 `fixed_source_recheck` 说的那一份。
                         "recheck_receipt_sha256": own["receipt_sha256"] if own is not None else None,
                         "recheck_receipt": kind(own)})
    by_kind = {k: sum(c["recheck_receipt"] == k for c in manifest) for k in (PUBLIC_SAMPLE, "other_receipt", "no_receipt")}
    origin = _bundle_file_origin(bundle)
    out = {**origin, "live_kernel_run": "not_run", "bundle_sha256": bundle["bundle_sha256"],
           "fixed_source_recheck": scope, "candidates_by_recheck_receipt": by_kind, "candidates": manifest}
    own_scope = None
    if args.candidate_id:
        own = inputs[args.candidate_id]["recheck"]
        if own is not None:
            # 本次运行的 atlas 结果说的是公开样例声称的那个图谱摘要：记录声称同一个摘要、或不带摘要（按槽位）时适用。
            claimed = own["binding"]["version"].get("atlas_entries_sha256")
            own_scope = _recheck_scope(own, atlas, f"receipt_exported_for:{args.candidate_id}",
                                       atlas_applies=claimed in (None, atlas["expected_atlas_entries_sha256"]))
        out["exported_candidate_recheck"] = {"candidate_id": args.candidate_id, "recheck_receipt": kind(own),
                                             "fixed_source_recheck": own_scope}
    write_json(args.out_dir / "inputs-manifest.json", out)
    print(json.dumps(out if args.candidate_id else out | {"candidates": len(manifest)}, ensure_ascii=False, indent=1))
    if origin["evidence_mode"] != "committed_artifact":
        print(f"NOT VERIFIED: 输入导出自{_BUNDLE_WORDING[origin['evidence_mode']]}（{origin['evidence_mode']}）。", file=sys.stderr)
    _print_unexecuted(scope)
    if args.candidate_id:
        cid = args.candidate_id
        if own_scope is None:
            print(f"NO RECEIPT (fixed-source recheck, candidate {cid}): 这条候选没有回执，导出目录里没有 recheck.json；"
                  "上面各行说的是公开样例的回执，不是这条候选的。", file=sys.stderr)
        elif out["exported_candidate_recheck"]["recheck_receipt"] == PUBLIC_SAMPLE:
            print(f"SAME RECEIPT (fixed-source recheck, candidate {cid}): 导出的 recheck.json 就是公开样例的回执，上面各行说的就是它。",
                  file=sys.stderr)
        else:
            print(f"OTHER RECEIPT (fixed-source recheck, candidate {cid}): 导出的 recheck.json 是另一份回执 "
                  f"{own_scope['receipt_sha256']}，状态 {own_scope['receipt_status']}；上面各行说的是公开样例的回执，这条候选的见下。",
                  file=sys.stderr)
            _print_unexecuted(own_scope, run_level=False)
    elif by_kind["other_receipt"] or by_kind["no_receipt"]:
        print(f"NOTE (fixed-source recheck): 上面各行说的是公开样例的回执。导出的 {len(manifest)} 条候选里，"
              f"{by_kind[PUBLIC_SAMPLE]} 条用的是它，{by_kind['other_receipt']} 条用的是另一份回执，{by_kind['no_receipt']} 条没有回执；"
              "逐条见清单里的 recheck_receipt、expected_recheck_status 与 expected_recheck_unexecuted_checks。", file=sys.stderr)
    if atlas["status"] == "failed":
        print("FAILED: 导出的固定源复核回执全部为 failed，清单里没有 accepted 的预期；这些输入交给 score 不会晋升任何候选。", file=sys.stderr)
        return EXIT_FAILED
    return EXIT_OK


def _score(args: argparse.Namespace) -> int:
    def opt(path: Path | None) -> dict[str, Any] | None:
        if path is None:
            return None
        try:
            return load_json(path)
        except OSError as exc:  # 读不到输入文件是输入问题（退出码 2），不是“计分未通过”
            raise ContractError(f"cannot read input document {path.name}: {type(exc).__name__}") from exc

    receipt = opt(args.recheck)
    try:
        result = score_candidate(opt(args.hidden), opt(args.candidate), opt(args.evidence), receipt,
                                 certificate=opt(args.certificate), trajectory_audit=opt(args.trajectory_audit))
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        # 形状检查之外的漏网之鱼也按契约错误报告，不让它以回溯和退出码 1 冒充“计分未通过”。
        raise ContractError(f"malformed input document ({type(exc).__name__}: {exc})") from exc
    print(json.dumps(result, ensure_ascii=False, indent=1, sort_keys=True))
    # `score` 只读交来的文件，不调用 pm-atlas。交来的回执里没执行的项照样说出来，结论是 accepted 时也一样。
    for u in (receipt["unexecuted_checks"] if receipt is not None else []):
        print(f"NOT EXECUTED (fixed-source recheck, per the supplied receipt): {u['id']}（{u['status']}）：{u['reason']}",
              file=sys.stderr)
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    utf8_console()
    ap = argparse.ArgumentParser(prog="python3 -m research.multi_premise.cli", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser, *, lean: bool) -> None:
        p.add_argument("--slot", type=Path, default=evidence.SLOT)
        p.add_argument("--bundle", type=Path, default=evidence.BUNDLE,
                       help="内核证据包文件，缺省为仓库目录里的 data/kernel-evidence.json；内容与它不同，或它与 data/int1-report.json "
                            "记下的证据包摘要对不上时，输出标 supplied_bundle_file（不对照 git 历史）")
        if lean:
            p.add_argument("--out-dir", type=Path, required=True)
            p.add_argument("--timeout", type=int, default=300, help="单个 Lean 进程的秒数上限")

    atlas_help = ("用来现场执行 atlas_entries_binding；默认读环境变量 PM_ATLAS_BIN，不搜索 PATH；都没有，或重新索引没有跑成时"
                  "该项记 not_run 并写明原因")
    r = sub.add_parser("run", help="复现全部结果，写出报告、摘要、逐候选计分与运行状态")
    common(r, lean=True)
    r.add_argument("--offline", action="store_true", help="不调用 Lean，只用 --bundle 指向的证据包文件（pm-atlas 核对照常执行）")
    r.add_argument("--pm-atlas-bin", type=Path, default=None, help=atlas_help)
    r.set_defaults(func=_run)
    e = sub.add_parser("evidence", help="现场重跑内核取证并与已提交证据包比较")
    common(e, lean=True)
    e.set_defaults(func=_evidence)
    c = sub.add_parser("recheck", help="对 #58 公开样例做固定源复核，打印回执与内核导出的取法")
    common(c, lean=False)
    c.add_argument("--record", type=Path, default=HEATH_BROWN_SAMPLE)
    c.add_argument("--offline", action="store_true", help="不调用 Lean，内核导出取自 --bundle 指向的证据包文件")
    c.add_argument("--pm-atlas-bin", type=Path, default=None, help=atlas_help)
    c.add_argument("--timeout", type=int, default=300, help="单个 Lean 进程的秒数上限")
    c.add_argument("--out", type=Path, default=None, help="另把回执本身写到这个文件（可直接交给 score --recheck）")
    c.set_defaults(func=_recheck)
    export_help = ("写出逐候选的评分输入（隐藏记录、候选、补证条目、回执、证书、轨迹审计）；只读 --bundle 指向的证据包文件，从不调用 Lean；"
                   "有 pm-atlas 时现场执行 atlas_entries_binding，不一致则导出的回执全部为 failed 并以 1 结束；"
                   "清单顶层的 fixed_source_recheck 说的是公开样例的回执，每条候选自己的回执见它的 recheck_receipt 与 expected_recheck_*")
    x = sub.add_parser("export-inputs", help=export_help, description=export_help)
    common(x, lean=False)
    x.add_argument("--out-dir", type=Path, required=True)
    x.add_argument("--candidate-id", default=None,
                   help="只导出这一条；缺省为全部。这条候选自己的回执另写在 exported_candidate_recheck 里并打印到标准错误")
    x.add_argument("--pm-atlas-bin", type=Path, default=None, help=atlas_help)
    x.set_defaults(func=_export_inputs)
    a = sub.add_parser("atlas-check", help="用 pm-atlas 重新索引槽位根目录，核对样例声称的 atlas_entries_sha256")
    a.add_argument("--record", type=Path, default=HEATH_BROWN_SAMPLE)
    a.add_argument("--pm-atlas-bin", type=Path, default=None, help="默认读环境变量 PM_ATLAS_BIN，不搜索 PATH")
    a.set_defaults(func=_atlas_check)
    s = sub.add_parser("score", help="把一条候选交给统一评分入口，打印结果；只读给它的文件，不调用 Lean 与 pm-atlas")
    for name, required in (("hidden", True), ("candidate", True), ("evidence", False), ("recheck", False), ("certificate", False)):
        s.add_argument(f"--{name}", type=Path, required=required)
    s.add_argument("--trajectory-audit", type=Path, default=None,
                   help="产生这条候选的搜索轨迹的防泄漏审计记录；只有标为自主搜索的候选可以带，没有它这类候选不会通过")
    s.set_defaults(func=_score)

    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except LeanUnavailable as exc:
        print(f"NOT RUN: {exc}", file=sys.stderr)
        return EXIT_NOT_RUN
    except (ContractError, HopError, ValueError) as exc:
        print(f"CONTRACT ERROR: {exc}", file=sys.stderr)
        return EXIT_CONTRACT
    except (LeanFailure, OSError) as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return EXIT_FAILED


if __name__ == "__main__":
    raise SystemExit(main())
