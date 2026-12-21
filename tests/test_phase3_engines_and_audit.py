"""Unit tests for Phase 3 math engines (via adapter) and #830 KB auditor."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ADAPTER = REPO_ROOT / "contracts" / "runner-v1" / "adapter.py"
sys.path.insert(0, str(REPO_ROOT / "kb" / "scripts"))
import audit_kb  # noqa: E402


class Phase3EnginesAndAuditTests(unittest.TestCase):
    def _run_adapter(self, *extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(ADAPTER), *extra],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def test_phase3_adapter_dry_run_and_deterministic_exec(self) -> None:
        mc_bin = os.environ.get("PM_MATH_CORE_BIN")
        jobs = [
            ("cegis_eval", {"mode": "cegis_eval", "compute_tier": "lite", "track": "B", "n": 1200, "rough_z": 10, "u": 12, "v": 15}),
            ("dual_rep_eval", {"mode": "dual_rep_eval", "compute_tier": "lite", "track": "B", "n": 1000, "u": 10, "v": 12, "q_max": 10, "rough_z": 10}),
            ("tensor_sandbox", {"mode": "tensor_sandbox", "compute_tier": "lite", "track": "B", "n": 1024, "dim": 16, "rough_z": 10}),
        ]
        with tempfile.TemporaryDirectory() as td:
            for name, params in jobs:
                job = {
                    "schema_version": 1,
                    "job_id": f"job-p3-{name}",
                    "runner_kind": "math_core",
                    "timeout_secs": 30,
                    "resource_limits": {"max_memory_mb": 256, "max_cpus": 1, "max_output_bytes": 1048576, "network": "none"},
                    "params": params,
                }
                jp = Path(td) / f"{name}.json"
                dry = Path(td) / f"{name}.dry.json"
                jp.write_text(json.dumps(job), encoding="utf-8")
                pdry = self._run_adapter("--job", str(jp), "--out", str(dry), "--dry-run")
                self.assertEqual(pdry.returncode, 0, pdry.stderr)
                self.assertEqual(json.loads(dry.read_text(encoding="utf-8"))["verdict"], "not_run")

                if mc_bin and Path(mc_bin).is_file():
                    o1 = Path(td) / f"{name}.1.json"
                    o2 = Path(td) / f"{name}.2.json"
                    a1 = Path(td) / f"{name}.a1"
                    a2 = Path(td) / f"{name}.a2"
                    p1 = self._run_adapter("--job", str(jp), "--out", str(o1), "--artifacts-dir", str(a1), "--math-core-bin", mc_bin)
                    p2 = self._run_adapter("--job", str(jp), "--out", str(o2), "--artifacts-dir", str(a2), "--math-core-bin", mc_bin)
                    self.assertEqual(p1.returncode, 0, p1.stderr)
                    self.assertEqual(p2.returncode, 0, p2.stderr)
                    r1 = json.loads(o1.read_text(encoding="utf-8"))
                    r2 = json.loads(o2.read_text(encoding="utf-8"))
                    self.assertEqual(r1["result_sha256"], r2["result_sha256"])

    def test_repo_kb_audit_has_no_flood_warnings(self) -> None:
        rep = audit_kb.audit_kb(REPO_ROOT / "kb")
        self.assertEqual(rep["flood_warnings"], [], rep["flood_warnings"])
        self.assertGreaterEqual(rep["entry_count"], 5)

    def test_audit_propagates_tombstone_and_detects_flood(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            kb = Path(td) / "kb"
            (kb / "entries" / "auto_data.d").mkdir(parents=True)
            (kb / "entries" / "reviewed.d").mkdir(parents=True)
            (kb / "entries" / "reviewed.d" / "root.json").write_text(
                json.dumps({"canonical_id": "gap:root", "status": "expert_reviewed", "depends_on": []}),
                encoding="utf-8",
            )
            (kb / "entries" / "reviewed.d" / "tomb.json").write_text(
                json.dumps({"canonical_id": "gap:tomb", "status": "retracted", "supersedes": "gap:root", "depends_on": []}),
                encoding="utf-8",
            )
            (kb / "entries" / "auto_data.d" / "child1.json").write_text(
                json.dumps({
                    "canonical_id": "attempt:c1",
                    "status": "machine_checked",
                    "author": "bot-1",
                    "created_at": "2026-12-20T00:00:00Z",
                    "depends_on": ["gap:root"],
                    "metrics": {"runner_result_sha256": "abc"},
                }),
                encoding="utf-8",
            )
            (kb / "entries" / "auto_data.d" / "child2.json").write_text(
                json.dumps({
                    "canonical_id": "attempt:c2",
                    "status": "machine_checked",
                    "author": "bot-1",
                    "created_at": "2026-12-20T00:01:00Z",
                    "depends_on": ["attempt:c1"],
                    "metrics": {"runner_result_sha256": "abc"},
                }),
                encoding="utf-8",
            )
            rep = audit_kb.audit_kb(kb, max_per_author_day=1)
            affected_ids = {x["canonical_id"] for x in rep["needs_review_targets"]}
            self.assertIn("gap:root", affected_ids)
            self.assertIn("attempt:c1", affected_ids)
            self.assertIn("attempt:c2", affected_ids)
            kinds = {w["kind"] for w in rep["flood_warnings"]}
            self.assertIn("author_daily_quota_exceeded", kinds)
            self.assertIn("duplicate_runner_result_sha256", kinds)


if __name__ == "__main__":
    unittest.main()
