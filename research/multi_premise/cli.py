"""命令行入口。全程离线，不需要密钥，不调用任何模型。

    python3 -m research.multi_premise.cli run --out-dir <目录>      # 全部复现：校准矩阵、配对追踪、遮蔽正例
    python3 -m research.multi_premise.cli evidence --out-dir <目录> # 只重跑内核取证（需要槽位 Lean）
    python3 -m research.multi_premise.cli recheck                   # 对公开样例做固定源复核
    python3 -m research.multi_premise.cli atlas-check               # 用 pm-atlas 重新索引，核对样例声称的图谱摘要
    python3 -m research.multi_premise.cli score --hidden H --candidate C [--evidence E] [--recheck R]

退出码：0 现场内核重跑且验收项全部满足；1 验收项未满足，或现场结果与已提交产物不一致；
2 输入不符合契约；3 未现场运行（本机没有槽位 Lean 或 pm-atlas），此时 `run` 仍会用已提交的
内核证据包完成评分并写出同样的报告，但不把它当作现场核验。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from research.relation_evidence.lean_slot import LeanFailure, LeanUnavailable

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
        "acceptance_met": report["acceptance_met"], "findings": report["findings"],
        "candidates_scored": report["candidates_scored"],
    }
    drift = False in (status["bundle_matches_committed"], status["replay_matches_committed"], status["report_matches_committed"])
    if not report["acceptance_met"] or drift:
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
    if not report["acceptance_met"]:
        failed = [k for k, v in report["acceptance"].items() if not v]
        print(f"FAILED: 验收项未满足：{failed}", file=sys.stderr)
    elif drift:
        print("FAILED: 本次结果与 research/multi_premise/data/ 中已提交的产物不一致；"
              "若为有意变更，请用输出目录里的文件更新它们。", file=sys.stderr)
    elif code == EXIT_NOT_RUN:
        print(f"NOT RUN (live kernel): {status['lean_not_run_reason']}。"
              "本次评分使用已提交的内核证据包（committed_artifact），未做现场核验。", file=sys.stderr)
    return code


def _recheck(args: argparse.Namespace) -> int:
    record = load_pr58_sample(args.record)
    try:
        cards = evidence.load_bundle(args.bundle, args.slot)["declarations"]
    except ContractError as exc:
        print(f"内核导出不可用，内核三项记 not_run：{exc}", file=sys.stderr)
        cards = {}
    receipt = recheck_fixed_source(record, kernel_card=cards.get(record["declaration"]), slot_path=args.slot)
    print(json.dumps(receipt, ensure_ascii=False, indent=1, sort_keys=True))
    return {"passed": EXIT_OK, "failed": EXIT_FAILED, "not_run": EXIT_NOT_RUN}[receipt["status"]]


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


def _score(args: argparse.Namespace) -> int:
    def opt(path: Path | None) -> dict[str, Any] | None:
        return load_json(path) if path else None

    result = score_candidate(load_json(args.hidden), load_json(args.candidate), opt(args.evidence), opt(args.recheck),
                             certificate=opt(args.certificate))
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
    c = sub.add_parser("recheck", help="对 #58 公开样例做固定源复核，打印回执")
    common(c, lean=False)
    c.add_argument("--record", type=Path, default=HEATH_BROWN_SAMPLE)
    c.set_defaults(func=_recheck)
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
