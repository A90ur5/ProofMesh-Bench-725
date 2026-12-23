"""命令行入口。全程离线，不需要密钥，不调用任何模型。

    python3 -m research.multi_premise.cli run --out-dir <目录>      # 全部复现：校准矩阵、配对追踪、遮蔽正例
    python3 -m research.multi_premise.cli evidence --out-dir <目录> # 只重跑内核取证（需要槽位 Lean）
    python3 -m research.multi_premise.cli recheck                   # 对公开样例做固定源复核
    python3 -m research.multi_premise.cli atlas-check               # 用 pm-atlas 重新索引，核对样例声称的图谱摘要
    python3 -m research.multi_premise.cli export-inputs --out-dir <目录> [--candidate-id ID]  # 写出逐候选的评分输入
    python3 -m research.multi_premise.cli score --hidden H --candidate C [--evidence E] [--recheck R] [--certificate K]

退出码按子命令分别约定。2 一律表示输入不符合契约（含已提交证据包被拒用）。

- `run`：0 现场内核重跑、校准自检全过且与已提交产物逐字节一致；1 校准自检未过，或与已提交产物不一致；
  3 未现场运行（没有槽位 Lean），此时仍用已提交的内核证据包完成评分并写出同样的报告，但不算现场核验。
  **0 不表示 issue 的验收全过**：未过项写在报告的 `unmet_items` 里，每次运行都打印到标准错误。
- `evidence`：0 现场重跑且与已提交证据包一致；1 不一致；3 没有槽位 Lean。
- `recheck`：0 内核导出为现场所得且回执 `passed`；1 回执 `failed`；3 回执 `not_run`，或内核三项的对照对象
  取自已提交证据包（回执内容照常打印，但不算现场复核）。
- `atlas-check`：0 一致；1 不一致；3 没有 pm-atlas。
- `export-inputs`：0 已写出。输入由已提交证据包导出，不调用 Lean。
- `score`：0 已完成计分（结论见输出的 `final_class`，三种都可能）；输入文件读不到或畸形为 2。

此外，Lean 进程出错（不是“不可用”）或写输出文件失败时，各子命令以 1 结束并在标准错误说明。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

from research.relation_evidence.lean_slot import LeanFailure, LeanSlot, LeanUnavailable

from . import calibration, evidence
from .common import PKG, REPO_ROOT, ContractError, HopError, load_json, utf8_console, write_json, write_text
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
        status |= {"evidence_mode": "committed_artifact", "lean_not_run_reason": str(exc),
                   "committed_bundle_sha256": bundle["bundle_sha256"], "bundle_matches_committed": None,
                   "replay_matches_committed": None}
    report, scores = calibration.build(bundle)
    committed_report = load_json(REPORT)["report_sha256"] if REPORT.is_file() else None
    status |= {
        "bundle_sha256": bundle["bundle_sha256"], "report_sha256": report["report_sha256"],
        "committed_report_sha256": committed_report,
        "report_matches_committed": None if committed_report is None else committed_report == report["report_sha256"],
        "calibration_checks_met": report["calibration_checks_met"], "findings": report["findings"],
        "issue_acceptance": [{"item": x["item"], "status": x["status"]} for x in report["issue_acceptance"]],
        "unmet_items": [x["code"] for x in report["unmet_items"]],
        "candidates_scored": report["candidates_scored"],
    }
    drift = False in (status["bundle_matches_committed"], status["replay_matches_committed"], status["report_matches_committed"])
    if not report["calibration_checks_met"] or drift:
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
    for item in report["unmet_items"]:
        print(f"UNMET (#59): {item['code']}：{item['summary']}", file=sys.stderr)
    if not report["calibration_checks_met"]:
        failed = [k for k, v in report["calibration_checks"].items() if not v]
        print(f"FAILED: 校准自检未过：{failed}", file=sys.stderr)
    elif drift:
        print("FAILED: 本次结果与 research/multi_premise/data/ 中已提交的产物不一致；"
              "若为有意变更，请用输出目录里的文件更新它们。", file=sys.stderr)
    elif code == EXIT_NOT_RUN:
        print(f"NOT RUN (live kernel): {status['lean_not_run_reason']}。"
              "本次评分使用已提交的内核证据包（committed_artifact），未做现场核验。", file=sys.stderr)
    return code


def _recheck(args: argparse.Namespace) -> int:
    """固定源复核。内核导出优先现场取；没有槽位 Lean 时改用已提交证据包里的同一张声明卡，并如实标注。

    标注写在回执外面（回执只由记录、槽位与导出内容决定，两种取法得到同一份回执）。
    已提交证据包若过不了核对，直接按契约错误退出，不把它降格成“未运行”。
    """
    record = load_pr58_sample(args.record)
    name = record["declaration"]
    try:
        if args.offline:
            raise LeanUnavailable("--offline was given")
        with LeanSlot(args.slot, timeout=args.timeout) as slot:
            decls = slot.export()
        card = evidence.declaration_card(decls[name], with_dependencies=False) if name in decls else None
        origin = {"kernel_card_source": "live_kernel", "lean_not_run_reason": None, "bundle_sha256": None}
    except LeanUnavailable as exc:
        bundle = evidence.load_bundle(args.bundle, args.slot)
        card = bundle["declarations"].get(name)
        origin = {"kernel_card_source": "committed_artifact", "lean_not_run_reason": str(exc),
                  "bundle_sha256": bundle["bundle_sha256"]}
    receipt = recheck_fixed_source(record, kernel_card=card, slot_path=args.slot)
    if args.out:
        write_json(args.out, receipt)
    print(json.dumps({**origin, "receipt": receipt}, ensure_ascii=False, indent=1, sort_keys=True))
    if receipt["status"] == "failed":
        print("FAILED: 固定源复核未通过，见 receipt.checks", file=sys.stderr)
        return EXIT_FAILED
    if receipt["status"] == "not_run":
        print("NOT RUN: 没有该声明的内核导出，内核三项记 not_run", file=sys.stderr)
        return EXIT_NOT_RUN
    if origin["kernel_card_source"] != "live_kernel":
        print(f"NOT RUN (live kernel): {origin['lean_not_run_reason']}。内核三项的对照对象取自已提交的内核证据包"
              "（committed_artifact），回执内容已打印，但本次不算现场复核。", file=sys.stderr)
        return EXIT_NOT_RUN
    return EXIT_OK


def _atlas_check(args: argparse.Namespace) -> int:
    from research.amplifier.atlas_to_graph import reindex_entries_sha256

    record = load_pr58_sample(args.record)
    root = REPO_ROOT / "kb" / "entries" / "lean_kits.d" / record["slot_id"]
    fresh, error = reindex_entries_sha256({record["slot_id"]: root}, pm_atlas_bin=args.pm_atlas_bin)
    expected = record["version"]["atlas_entries_sha256"]
    out = {"expected_atlas_entries_sha256": expected, "reindexed_atlas_entries_sha256": fresh, "error": error,
           "status": "not_run" if fresh is None else "passed" if fresh == expected else "failed"}
    print(json.dumps(out, ensure_ascii=False, indent=1))
    if fresh is None:
        print(f"NOT RUN: {error}", file=sys.stderr)
        return EXIT_NOT_RUN
    return EXIT_OK if fresh == expected else EXIT_FAILED


def _export_inputs(args: argparse.Namespace) -> int:
    """把逐候选的评分输入写成文件，之后可用 `score` 单条重放。输入由已提交证据包导出，不调用 Lean。"""
    bundle = evidence.load_bundle(args.bundle, args.slot)
    _report, scores, inputs = calibration.build_with_inputs(bundle)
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
                argv += [f"--{name}", f"{folder}/{name}.json"]
        manifest.append({"candidate_id": cid, "directory": folder, "score_arguments": argv,
                         "expected_final_class": scores["scores"][cid]["final_class"],
                         "expected_score_sha256": scores["scores"][cid]["score_sha256"]})
    out = {"evidence_mode": "committed_artifact", "bundle_sha256": bundle["bundle_sha256"], "candidates": manifest}
    write_json(args.out_dir / "inputs-manifest.json", out)
    print(json.dumps(out if args.candidate_id else out | {"candidates": len(manifest)}, ensure_ascii=False, indent=1))
    return EXIT_OK


def _score(args: argparse.Namespace) -> int:
    def opt(path: Path | None) -> dict[str, Any] | None:
        if path is None:
            return None
        try:
            return load_json(path)
        except OSError as exc:  # 读不到输入文件是输入问题（退出码 2），不是“计分未通过”
            raise ContractError(f"cannot read input document {path.name}: {type(exc).__name__}") from exc

    try:
        result = score_candidate(opt(args.hidden), opt(args.candidate), opt(args.evidence), opt(args.recheck),
                                 certificate=opt(args.certificate))
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        # 形状检查之外的漏网之鱼也按契约错误报告，不让它以回溯和退出码 1 冒充“计分未通过”。
        raise ContractError(f"malformed input document ({type(exc).__name__}: {exc})") from exc
    print(json.dumps(result, ensure_ascii=False, indent=1, sort_keys=True))
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    utf8_console()
    ap = argparse.ArgumentParser(prog="python3 -m research.multi_premise.cli", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser, *, lean: bool) -> None:
        p.add_argument("--slot", type=Path, default=evidence.SLOT)
        p.add_argument("--bundle", type=Path, default=evidence.BUNDLE, help="已提交的内核证据包")
        if lean:
            p.add_argument("--out-dir", type=Path, required=True)
            p.add_argument("--timeout", type=int, default=300, help="单个 Lean 进程的秒数上限")

    r = sub.add_parser("run", help="复现全部结果，写出报告、摘要、逐候选计分与运行状态")
    common(r, lean=True)
    r.add_argument("--offline", action="store_true", help="不调用 Lean，只用已提交的内核证据包")
    r.set_defaults(func=_run)
    e = sub.add_parser("evidence", help="现场重跑内核取证并与已提交证据包比较")
    common(e, lean=True)
    e.set_defaults(func=_evidence)
    c = sub.add_parser("recheck", help="对 #58 公开样例做固定源复核，打印回执与内核导出的取法")
    common(c, lean=False)
    c.add_argument("--record", type=Path, default=HEATH_BROWN_SAMPLE)
    c.add_argument("--offline", action="store_true", help="不调用 Lean，内核导出取自已提交的内核证据包")
    c.add_argument("--timeout", type=int, default=300, help="单个 Lean 进程的秒数上限")
    c.add_argument("--out", type=Path, default=None, help="另把回执本身写到这个文件（可直接交给 score --recheck）")
    c.set_defaults(func=_recheck)
    x = sub.add_parser("export-inputs", help="写出逐候选的评分输入（隐藏记录、候选、补证条目、回执、证书）")
    common(x, lean=False)
    x.add_argument("--out-dir", type=Path, required=True)
    x.add_argument("--candidate-id", default=None, help="只导出这一条；缺省为全部")
    x.set_defaults(func=_export_inputs)
    a = sub.add_parser("atlas-check", help="用 pm-atlas 重新索引槽位根目录，核对样例声称的 atlas_entries_sha256")
    a.add_argument("--record", type=Path, default=HEATH_BROWN_SAMPLE)
    a.add_argument("--pm-atlas-bin", type=Path, default=None, help="默认读环境变量 PM_ATLAS_BIN，不搜索 PATH")
    a.set_defaults(func=_atlas_check)
    s = sub.add_parser("score", help="把一条候选交给统一评分入口，打印结果")
    for name, required in (("hidden", True), ("candidate", True), ("evidence", False), ("recheck", False), ("certificate", False)):
        s.add_argument(f"--{name}", type=Path, required=required)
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
