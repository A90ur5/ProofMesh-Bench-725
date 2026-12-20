#!/usr/bin/env python3
"""Verify and plug pre-assembled packages cleanly into ProofMesh-Bench-725 `kb/`.

Modes:
- `--verify`        : check integrity, SHA-256 digests, and Lean kit reachability.
- `--dry-run-plug`  : preview exact `<hash8>` KB shards & Lean kit files to write.
- `--apply`         : write shards into `--target-kb` and run validate_kb + check_lean_kit.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
sys.path.insert(0, str(REPO_ROOT / "kb" / "scripts"))
import check_lean_kit  # noqa: E402
import validate_kb  # noqa: E402


def verify_packages() -> list[str]:
    errs: list[str] = []

    harman_cert = HERE / "harman_evo" / "baseline_certificate.json"
    if not harman_cert.is_file():
        errs.append("missing harman_evo/baseline_certificate.json")
    else:
        data = json.loads(harman_cert.read_text(encoding="utf-8"))
        core = {k: v for k, v in data.items() if k != "certificate_sha256"}
        got = hashlib.sha256(
            json.dumps(core, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        if got != data.get("certificate_sha256"):
            errs.append(f"harman certificate_sha256 mismatch: expected {got}, got {data.get('certificate_sha256')}")

    scale_res = HERE / "scale_campaign" / "scale_campaign_results.json"
    if not scale_res.is_file():
        errs.append("missing scale_campaign/scale_campaign_results.json")
    else:
        data = json.loads(scale_res.read_text(encoding="utf-8"))
        core = {k: v for k, v in data.items() if k not in ("elapsed_ms", "result_sha256")}
        got = hashlib.sha256(
            json.dumps(core, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        if got != data.get("result_sha256"):
            errs.append(f"scale_campaign result_sha256 mismatch: expected {got}, got {data.get('result_sha256')}")

    kit_meta = HERE / "lean_kits_ready" / "vaughan-algebraic-meta.json"
    kit_rec = HERE / "lean_kits_ready" / "vaughan-algebraic.receipt.json"
    if not kit_meta.is_file() or not kit_rec.is_file():
        errs.append("missing lean_kits_ready vaughan-algebraic meta or receipt")
    else:
        errs.extend(check_lean_kit.check_meta_and_consumer(kit_meta))
        rec = json.loads(kit_rec.read_text(encoding="utf-8"))
        core = {k: v for k, v in rec.items() if k != "receipt_sha256"}
        got = hashlib.sha256(
            json.dumps(core, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        if got != rec.get("receipt_sha256"):
            errs.append(f"lean receipt_sha256 mismatch: expected {got}, got {rec.get('receipt_sha256')}")
        if not rec.get("sorry_free"):
            errs.append("lean receipt is not sorry_free")

    return errs


def build_shards() -> list[tuple[str, str, bytes]]:
    """Build deterministic `(rel_dest, slug, raw_lf_bytes)` items to plug into kb/."""
    harman = json.loads((HERE / "harman_evo" / "baseline_certificate.json").read_text(encoding="utf-8"))
    scale = json.loads((HERE / "scale_campaign" / "scale_campaign_results.json").read_text(encoding="utf-8"))
    rec = json.loads((HERE / "lean_kits_ready" / "vaughan-algebraic.receipt.json").read_text(encoding="utf-8"))

    out: list[tuple[str, str, bytes]] = []

    def add_entry(slug: str, obj: dict[str, Any]) -> None:
        raw = (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        h8 = hashlib.sha256(raw).hexdigest()[:8]
        out.append((f"entries/auto_data.d/2026-12-20-{h8}-{slug}.json", slug, raw))

    add_entry("preassembled-harman-evo", {
        "schema_version": 1,
        "canonical_id": "attempt:2026-12-20/preassembled-harman-evo-seed42",
        "kind": "attempt",
        "status": "machine_checked",
        "supersedes": None,
        "dependency_tier": "unconditional",
        "depends_on": [],
        "dataset_split": "regression_seed",
        "evidence_level": "numerical",
        "created_at": "2026-12-20T14:26:00Z",
        "author": "ClaydenPyridine",
        "author_self_check": {
            "passed": True,
            "command": "python3 research/preassembled/harman_evo/harman_evo.py --seed 42 --generations 20",
            "notes": "Surrogate 1D/2D/3D Buchstab integral optimization baseline; not a theorem proof."
        },
        "independent_review": None,
        "summary": "预组装 Harman-Buchstab 多维演化权搜索基线（seed=42, gen=20），锁定 buchstab_e_minus_gamma_v1 归一化。",
        "evidence_refs": ["research/preassembled/harman_evo/baseline_certificate.json"],
        "metrics": {
            "certificate_sha256": harman["certificate_sha256"],
            "delta_vs_baseline": harman["delta_vs_baseline"],
        },
    })

    add_entry("preassembled-scale-1e6", {
        "schema_version": 1,
        "canonical_id": "attempt:2026-12-20/preassembled-scale-campaign-1e6",
        "kind": "attempt",
        "status": "machine_checked",
        "supersedes": None,
        "dependency_tier": "unconditional",
        "depends_on": [],
        "dataset_split": "regression_seed",
        "evidence_level": "numerical",
        "created_at": "2026-12-20T14:26:00Z",
        "author": "ClaydenPyridine",
        "author_self_check": {
            "passed": True,
            "command": "python3 research/preassembled/scale_campaign/run_scale_campaign.py",
            "notes": "Multi-scale scan up to N=10^6 using release pm-math-core."
        },
        "independent_review": None,
        "summary": "预组装 N=10^6 多尺度对抗/次弧/张量刚性/双表示战役数据（附 log-log 缩放斜率与诚实阴性信号）。",
        "evidence_refs": [
            "research/preassembled/scale_campaign/scale_campaign_results.json",
            "research/preassembled/scale_campaign/scale_campaign_report.md",
        ],
        "metrics": {
            "runner_result_sha256": scale["result_sha256"],
            "lean_v436_receipt_sha256": rec["receipt_sha256"],
            "loglog_slopes": scale["loglog_slopes"],
        },
    })

    return out


def copy_lean_kit_files(target_kb: Path, dry_run: bool) -> list[str]:
    slot_dir = target_kb / "entries" / "lean_kits.d" / "v4.36.0_mathlib-fc4f59e5"
    src_dir = HERE / "lean_kits_ready"
    planned = []
    for fname in ("VaughanAlgebraicConsumer.lean", "vaughan-algebraic-meta.json", "vaughan-algebraic.receipt.json"):
        dest = slot_dir / fname
        planned.append(f"entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/{fname}")
        if not dry_run:
            slot_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src_dir / fname, dest)
    return planned


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify & plug pre-assembled packages into 725 kb/")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--dry-run-plug", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--target-kb", type=Path, default=REPO_ROOT / "kb")
    args = parser.parse_args(argv)

    if args.verify or args.dry_run_plug or args.apply:
        errs = verify_packages()
        if errs:
            print("PREASSEMBLED VERIFY FAILED:", file=sys.stderr)
            for e in errs:
                print(f"  - {e}", file=sys.stderr)
            return 1
        print("OK preassembled packages verified")

    if args.dry_run_plug or args.apply:
        shards = build_shards()
        kit_files = copy_lean_kit_files(args.target_kb, dry_run=not args.apply)
        plan = [s[0] for s in shards] + kit_files
        if args.apply:
            for rel, _, raw in shards:
                dest = args.target_kb / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(raw)
            v_errs = validate_kb.validate_kb(args.target_kb)
            k_errs = check_lean_kit.check_all_kits(args.target_kb)
            if v_errs or k_errs:
                print("PLUG VALIDATION FAILED:", v_errs + k_errs, file=sys.stderr)
                return 1
        print(json.dumps({"mode": "apply" if args.apply else "dry-run-plug", "target_kb": str(args.target_kb), "planned_files": plan}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
