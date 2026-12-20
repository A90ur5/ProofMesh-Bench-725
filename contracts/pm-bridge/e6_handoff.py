#!/usr/bin/env python3
"""E6 three-step handoff driver: dry-run -> sandbox -> real (ProofMesh v4).

Chains runner-v1 output -> 11-key probe_report excerpt (strictly aligned with
EXCERPT_KEYS in pm-parity-daemon/src/delivery.rs) -> PMBridgeClient durable
pre-send outbox -> optional independent review.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "contracts" / "pm-bridge"))
from client import BridgeError, PMBridgeClient  # noqa: E402

EXCERPT_KEYS = (
    "candidate_id",
    "config_sha256",
    "control_precondition_match",
    "deduction",
    "missing_inputs",
    "proof_status",
    "report_sha256",
    "rough_control_verdict",
    "samples",
    "source_sha256",
    "split",
)


def build_probe_report_excerpt(full_report: dict[str, Any]) -> tuple[str, str]:
    """Extract strictly the 11 pinned keys into canonical UTF-8 LF JSON."""
    if "samples" not in full_report and isinstance(full_report.get("rows"), list):
        samples = [row["N"] for row in full_report["rows"]]
    else:
        samples = full_report.get("samples", [])
    excerpt = {
        key: (samples if key == "samples" else full_report[key])
        for key in EXCERPT_KEYS
    }
    text = json.dumps(excerpt, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return text, sha


def run_handoff(
    *,
    stage: str,
    report_path: Path,
    project_id: str,
    work_id: str,
    request_id: str,
    work_version: int = 1,
    lease_epoch: int = 1,
    base_url: str = "http://127.0.0.1:0",
    token: str | None = None,
    outbox_dir: Path | None = None,
    confirm_real: bool = False,
) -> dict[str, Any]:
    if stage not in ("dry-run", "sandbox", "real"):
        raise ValueError(f"invalid stage: {stage!r}")
    if stage == "real" and (not confirm_real or not token or base_url.startswith("http://127.0.0.1:0")):
        raise ValueError("stage='real' requires --confirm-real, PM_BRIDGE_TOKEN, and real PM_BASE_URL")

    full_report = json.loads(report_path.read_text(encoding="utf-8"))
    excerpt_text, excerpt_sha = build_probe_report_excerpt(full_report)
    cfg_sha = full_report["config_sha256"]

    client = PMBridgeClient(
        base_url=base_url,
        token=token,
        outbox_dir=outbox_dir,
        dry_run=(stage == "dry-run"),
    )
    record = client.prepare_delivery(
        project_id=project_id,
        work_id=work_id,
        work_version=work_version,
        lease_epoch=lease_epoch,
        request_id=request_id,
        kind="probe_report",
        config_sha256=cfg_sha,
        evidence_level="numerical",
        content_text=excerpt_text,
    )
    resp = client.submit_delivery(record)
    return {
        "schema_version": 1,
        "stage": stage,
        "excerpt_keys": list(EXCERPT_KEYS),
        "content_sha256": excerpt_sha,
        "config_sha256": cfg_sha,
        "request_id": request_id,
        "outbox_state": "prepared" if stage == "dry-run" else "submitted",
        "response": resp,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="E6 three-step PM v4 handoff driver")
    parser.add_argument("--stage", choices=("dry-run", "sandbox", "real"), default="dry-run")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--project-id", default="demo")
    parser.add_argument("--work-id", default="work-parity-725-smoke")
    parser.add_argument("--request-id", default="req-e6-smoke-1")
    parser.add_argument("--work-version", type=int, default=1)
    parser.add_argument("--lease-epoch", type=int, default=1)
    parser.add_argument("--base-url", default=os.environ.get("PM_BASE_URL", "http://127.0.0.1:0"))
    parser.add_argument("--outbox-dir", type=Path, default=None)
    parser.add_argument("--confirm-real", action="store_true")
    args = parser.parse_args(argv)

    token = os.environ.get("PM_BRIDGE_TOKEN")
    try:
        result = run_handoff(
            stage=args.stage,
            report_path=args.report,
            project_id=args.project_id,
            work_id=args.work_id,
            request_id=args.request_id,
            work_version=args.work_version,
            lease_epoch=args.lease_epoch,
            base_url=args.base_url,
            token=token,
            outbox_dir=args.outbox_dir,
            confirm_real=args.confirm_real,
        )
    except (BridgeError, ValueError, KeyError) as exc:
        print(f"e6_handoff error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
