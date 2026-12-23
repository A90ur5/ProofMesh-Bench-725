"""命令行入口：`check` 核验请求，`corpus` 跑公开语料对照。全程离线，无需密钥。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .contract import ContractError, load_json, utf8_console, validate_request
from .corpus import DEFAULT_CANDIDATES, load_candidates, run
from .engine import evaluate
from .contract import digest
from .followup import document, drafts
from .lean_slot import DEFAULT_SLOT, LeanFailure, LeanSlot, LeanUnavailable


def _write(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")


def _check(args: argparse.Namespace) -> dict[str, Any]:
    request = validate_request(load_json(args.request))
    with LeanSlot(args.slot, timeout=args.timeout) as slot:
        result, source = evaluate(slot, request)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    if args.amplifier_root:
        from .amplifier_check import check

        body = {"result_sha256": result["result_sha256"], "checks": check(args.amplifier_root.resolve(), result["results"])}
        _write(args.out_dir / "amplifier-check.json", body | {"check_sha256": digest(body)})
    _write(args.out_dir / "result.json", result)
    (args.out_dir / "Replay.lean").write_text(source, encoding="utf-8", newline="\n")
    followups = drafts(request, result)
    (args.out_dir / "followups.md").write_text(document(followups), encoding="utf-8", newline="\n")
    return {"counts": result["counts"], "result_sha256": result["result_sha256"], "followups": len(followups)}


def _corpus(args: argparse.Namespace) -> dict[str, Any]:
    data = load_candidates(args.candidates)
    with LeanSlot(args.slot, timeout=args.timeout) as slot:
        report, source, edges_request, edges_result = run(slot, data)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    _write(args.out_dir / "corpus-report.json", report)
    (args.out_dir / "CorpusReplay.lean").write_text(source, encoding="utf-8", newline="\n")
    _write(args.out_dir / "original-edges.request.json", edges_request)
    (args.out_dir / "followups.md").write_text(document(drafts(edges_request, edges_result)), encoding="utf-8", newline="\n")
    keep = ("before", "after", "method_comparison", "report_sha256", "timing_excluded_from_sha256")
    controls = {k: report["negative_controls"][k] for k in ("mathematical", "policy")}
    return {k: report[k] for k in keep} | {"negative_controls": controls}


def main(argv: list[str] | None = None) -> int:
    utf8_console()
    ap = argparse.ArgumentParser(prog="python3 -m research.relation_evidence.cli", description=__doc__)
    sub = ap.add_subparsers(dest="command", required=True)
    c = sub.add_parser("check", help="核验一份请求，写出结果、可编译的 Lean 源码和后续问题草稿")
    c.add_argument("--request", type=Path, required=True)
    c.add_argument("--amplifier-root", type=Path, help="可选：含 research/amplifier 的检出目录（可填 .），用原检查器复验")
    c.set_defaults(func=_check)
    r = sub.add_parser("corpus", help="在 #42 公开语料上做前后对照与负对照")
    r.add_argument("--candidates", type=Path, default=DEFAULT_CANDIDATES)
    r.set_defaults(func=_corpus)
    for p in (c, r):
        p.add_argument("--out-dir", type=Path, required=True)
        p.add_argument("--slot", type=Path, default=DEFAULT_SLOT)
        p.add_argument("--timeout", type=int, default=300, help="单个 Lean 进程的秒数上限")
    args = ap.parse_args(argv)
    try:
        print(json.dumps(args.func(args), ensure_ascii=False, indent=1))
    except LeanUnavailable as exc:
        print(f"NOT RUN: {exc}", file=sys.stderr)
        return 3
    except (ContractError, LeanFailure, OSError) as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
