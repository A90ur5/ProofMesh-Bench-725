#!/usr/bin/env python3
"""Cold-rerun reproducibility receipt generator for Math Engine v3 & v4 golden jobs."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DISPATCH_DIR = REPO_ROOT / "contracts" / "runner-v1"
sys.path.insert(0, str(DISPATCH_DIR))
import math_engine_v2_dispatch as disp  # noqa: E402

GOLDEN_JOBS = (
    "contracts/runner-v1/examples/mathv3-discovery-job.json",
    "contracts/runner-v1/examples/mathv3-largesieve-job.json",
    "contracts/runner-v1/examples/mathv4-exceptional-job.json",
    "contracts/runner-v1/examples/mathv4-harman-opt-job.json",
)


def build_receipt(binary: Path | None = None) -> dict:
    entries = []
    for rel in GOLDEN_JOBS:
        job_path = REPO_ROOT / rel
        job = disp._load_json_strict(job_path)
        run1 = disp.run_job(job, binary=binary, dry_run=False)
        if not run1.get("ok"):
            raise RuntimeError(f"job {rel} failed: {run1.get('verdict')} {run1.get('diagnostics')}")
        ok, errs = disp.verify_receipt(job, run1, binary=binary)
        if not ok:
            raise RuntimeError(f"cold rerun mismatch on {rel}: {errs}")
        entries.append(
            {
                "job_path": rel,
                "job_id": job["job_id"],
                "runner_kind": job["runner_kind"],
                "config_sha256": run1["config_sha256"],
                "result_sha256": run1["result_sha256"],
                "content_sha256": run1["metrics"]["content_sha256"],
                "verdict": run1["verdict"],
                "cold_rerun_bit_identical": True,
                "metrics": {
                    k: v
                    for k, v in run1["metrics"].items()
                    if k != "duration_ms"
                },
            }
        )
    core = {
        "schema_version": 1,
        "receipt_id": "math-engine-v3-v4-cold-repro-2026-12-21",
        "evidence_level": "numerical",
        "jobs_count": len(entries),
        "all_bit_identical": all(e["cold_rerun_bit_identical"] for e in entries),
        "jobs": entries,
    }
    raw = json.dumps(core, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    core["receipt_sha256"] = hashlib.sha256(raw).hexdigest()
    return core


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate Math Engine v3/v4 cold-rerun receipt")
    parser.add_argument("--binary", type=Path, default=None)
    parser.add_argument(
        "--out",
        type=Path,
        default=REPO_ROOT / "research" / "math_engine_v2" / "repro_receipt_v3_v4_2026-12-21.json",
    )
    args = parser.parse_args(argv)
    receipt = build_receipt(binary=args.binary)
    text = json.dumps(receipt, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(text.encode("utf-8"))
    print(f"OK wrote {args.out} jobs={receipt['jobs_count']} receipt_sha256={receipt['receipt_sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
