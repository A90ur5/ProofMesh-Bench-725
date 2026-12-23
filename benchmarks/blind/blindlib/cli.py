"""`benchmarks/blind/tools/blind.py` 的子命令实现（仅标准库）。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .canonical import BlindError, dump_json, load_json, utc_now
from .demo import run_demo
from .freeze import freeze_responses
from .leakcheck import leak_report
from .profiles import check_profile
from .publish import build_public_pack
from .score import score_run
from .seal import assert_not_in_git, build_bundle, check_bundle_against_commitment
from .validate import validate_instance
from .verify import verify_run

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_INTEGRITY = 3


def _emit(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True))


def _cmd_validate_master(args: argparse.Namespace) -> int:
    master = load_json(args.master)
    result = check_profile(master, args.profile)
    _emit({"profile": args.profile or master.get("profile"), **result})
    return EXIT_OK if not result["errors"] else EXIT_INTEGRITY


def _cmd_seal(args: argparse.Namespace) -> int:
    master = load_json(args.master)
    out = Path(args.out_dir)
    if master.get("split") == "formal":
        assert_not_in_git(out)
    bundle, commitment = build_bundle(
        master, now=args.now, order_seed=args.order_seed, deterministic_salts=args.deterministic_salts
    )
    dump_json(out / "sealed_bundle.json", bundle)
    dump_json(out / "commitment.json", commitment)
    _emit(
        {
            "set_id": bundle["set_id"],
            "split": bundle["split"],
            "item_count": commitment["item_count"],
            "set_commitment_sha256": commitment["set_commitment_sha256"],
            "sealed_bundle": str(out / "sealed_bundle.json"),
            "commitment": str(out / "commitment.json"),
            "note": "sealed_bundle.json 含答案与盐：正式题集必须留在独立保管环境，不得进入 Git",
        }
    )
    return EXIT_OK


def _cmd_publish(args: argparse.Namespace) -> int:
    bundle, commitment = load_json(args.bundle), load_json(args.commitment)
    pack = build_public_pack(bundle, commitment, include_unqualified=args.include_unqualified)
    dump_json(args.out, pack)
    _emit({"public_pack": args.out, "pack_sha256": pack["pack_sha256"], "item_count": pack["item_count"]})
    return EXIT_OK


def _cmd_leak_check(args: argparse.Namespace) -> int:
    bundle, commitment, pack = load_json(args.bundle), load_json(args.commitment), load_json(args.pack)
    report = leak_report(
        pack, bundle, commitment, directory=args.dir, include_unqualified=args.include_unqualified
    )
    if args.out:
        dump_json(args.out, report)
    _emit({"ok": report["ok"], "counts_by_category": report["counts_by_category"], "files_scanned": report["files_scanned"]})
    if not report["ok"]:
        for f in report["findings"][:20]:
            print(f"LEAK {f['file']}:{f['line']} [{f['category']}] {f['item_id']} :: {f['term'][:80]}", file=sys.stderr)
    return EXIT_OK if report["ok"] else EXIT_INTEGRITY


def _cmd_freeze(args: argparse.Namespace) -> int:
    bundle = load_json(args.bundle) if args.bundle else None
    commitment = load_json(args.commitment) if args.commitment else None
    if (bundle is None) != (commitment is None):
        raise BlindError("--bundle and --commitment must be given together")
    frozen = freeze_responses(
        load_json(args.responses), load_json(args.pack), now=args.now, bundle=bundle, commitment=commitment
    )
    dump_json(args.out, frozen)
    _emit({"frozen": args.out, "responses_sha256": frozen["responses_sha256"], "response_count": frozen["response_count"]})
    return EXIT_OK


def _cmd_score(args: argparse.Namespace) -> int:
    report = score_run(
        load_json(args.bundle), load_json(args.commitment), load_json(args.pack), load_json(args.frozen), load_json(args.responses)
    )
    dump_json(args.out, report)
    _emit({"score_report": args.out, "integrity_ok": report["integrity_ok"], "summary": report["summary"]})
    return EXIT_OK if report["integrity_ok"] else EXIT_INTEGRITY


def _cmd_verify(args: argparse.Namespace) -> int:
    report = verify_run(
        load_json(args.bundle),
        load_json(args.commitment),
        load_json(args.pack),
        load_json(args.frozen),
        load_json(args.responses),
        load_json(args.report),
    )
    if args.out:
        dump_json(args.out, report)
    _emit({"ok": report["ok"], "checks": report["checks"], "issues": report["issues"]})
    return EXIT_OK if report["ok"] else EXIT_INTEGRITY


def _cmd_check_commitment(args: argparse.Namespace) -> int:
    issues = check_bundle_against_commitment(load_json(args.bundle), load_json(args.commitment))
    _emit({"ok": not issues, "issues": issues})
    return EXIT_OK if not issues else EXIT_INTEGRITY


def _cmd_validate_doc(args: argparse.Namespace) -> int:
    errors = validate_instance(load_json(args.file), args.schema, args.pointer)
    _emit({"ok": not errors, "errors": errors})
    return EXIT_OK if not errors else EXIT_INTEGRITY


def _cmd_demo(args: argparse.Namespace) -> int:
    receipt = run_demo(args.example_dir, args.out_dir, now=args.now, order_seed=args.order_seed)
    _emit(receipt)
    return EXIT_OK if receipt["leak_ok"] and receipt["integrity_ok"] and receipt["verify_ok"] else EXIT_INTEGRITY


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="blind", description="pm-blind：30 题盲测集的封存、发布、泄漏检查、冻结、评分与复算")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("validate-master", help="校验母版 schema、语义与 profile（分布/去重/隔离/复核）")
    s.add_argument("--master", required=True)
    s.add_argument("--profile", default=None, choices=["synthetic-demo", "calibration", "formal-30"])
    s.set_defaults(func=_cmd_validate_master)

    s = sub.add_parser("seal", help="生成随机盐、公开承诺与保管端封存包")
    s.add_argument("--master", required=True)
    s.add_argument("--out-dir", required=True)
    s.add_argument("--now", default=None)
    s.add_argument("--order-seed", default=None)
    s.add_argument("--deterministic-salts", action="store_true", help="仅合成示例可用（复现）")
    s.set_defaults(func=_cmd_seal)

    s = sub.add_parser("publish", help="由封存包生成候选可见包")
    s.add_argument("--bundle", required=True)
    s.add_argument("--commitment", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--include-unqualified", action="store_true")
    s.set_defaults(func=_cmd_publish)

    s = sub.add_parser("leak-check", help="检查可见包与候选可见目录是否透露答案")
    s.add_argument("--bundle", required=True)
    s.add_argument("--commitment", required=True)
    s.add_argument("--pack", required=True)
    s.add_argument("--dir", default=None, help="候选可见目录（检索索引、缓存等）")
    s.add_argument("--out", default=None)
    s.add_argument("--include-unqualified", action="store_true")
    s.set_defaults(func=_cmd_leak_check)

    s = sub.add_parser("freeze", help="冻结候选作答（给出 --bundle/--commitment 时同时核对公开包来自本份封存母版）")
    s.add_argument("--responses", required=True)
    s.add_argument("--pack", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--bundle", default=None, help="保管端封存包（可选；给出时按承诺与固定发布策略重建投影核对公开包）")
    s.add_argument("--commitment", default=None, help="公开承诺（与 --bundle 同时给出）")
    s.add_argument("--now", default=None)
    s.set_defaults(func=_cmd_freeze)

    s = sub.add_parser("score", help="独立评分（须先冻结）")
    s.add_argument("--bundle", required=True)
    s.add_argument("--commitment", required=True)
    s.add_argument("--pack", required=True)
    s.add_argument("--frozen", required=True)
    s.add_argument("--responses", required=True)
    s.add_argument("--out", required=True)
    s.set_defaults(func=_cmd_score)

    s = sub.add_parser("verify", help="复算评分并核对承诺与冻结摘要")
    s.add_argument("--bundle", required=True)
    s.add_argument("--commitment", required=True)
    s.add_argument("--pack", required=True)
    s.add_argument("--frozen", required=True)
    s.add_argument("--responses", required=True)
    s.add_argument("--report", required=True)
    s.add_argument("--out", default=None)
    s.set_defaults(func=_cmd_verify)

    s = sub.add_parser("check-commitment", help="封存包与公开承诺的逐题核对")
    s.add_argument("--bundle", required=True)
    s.add_argument("--commitment", required=True)
    s.set_defaults(func=_cmd_check_commitment)

    s = sub.add_parser("validate-doc", help="按 schema 校验任意阶段文档")
    s.add_argument("--file", required=True)
    s.add_argument("--schema", required=True)
    s.add_argument("--pointer", default=None)
    s.set_defaults(func=_cmd_validate_doc)

    s = sub.add_parser("demo", help="合成示例的离线全流程演示")
    s.add_argument("--example-dir", required=True)
    s.add_argument("--out-dir", required=True)
    s.add_argument("--now", default=None)
    s.add_argument("--order-seed", default=None)
    s.set_defaults(func=_cmd_demo)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except BlindError as exc:
        print(f"blind error: {exc}", file=sys.stderr)
        return EXIT_ERROR
