"""Unit tests for check_lean_kit.py, e6_handoff.py, and ab_benchmark/run_ab.py."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "kb" / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "contracts" / "pm-bridge"))
sys.path.insert(0, str(REPO_ROOT / "research" / "ab_benchmark"))
import check_lean_kit  # noqa: E402
import e6_handoff  # noqa: E402
import run_ab  # noqa: E402


class Phase2KitsAndAbTests(unittest.TestCase):
    def test_repo_lean_kits_pass(self) -> None:
        errs = check_lean_kit.check_all_kits(REPO_ROOT / "kb")
        self.assertEqual(errs, [], "\n".join(errs))

    def test_catches_sneaky_effective_abc_labeled_unconditional(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "slot"
            d.mkdir(parents=True)
            (d / "Sneaky.lean").write_text(
                "theorem fake : True := by\n  have := EffectiveABC\n  trivial\n",
                encoding="utf-8",
            )
            meta = {
                "schema_version": 1,
                "kit_name": "sneaky-unconditional",
                "status": "machine_verified_statement_pending",
                "upstream_repo": "openai/math",
                "commit_sha": "a" * 40,
                "slot_id": "v4.34.1_mathlib-d13f23b7",
                "dependency_tier": "unconditional",
                "consumer_file": "Sneaky.lean",
                "axioms_observed": ["propext", "Classical.choice", "Quot.sound"],
            }
            meta_path = d / "sneaky-meta.json"
            meta_path.write_text(json.dumps(meta), encoding="utf-8")
            errs = check_lean_kit.check_meta_and_consumer(meta_path)
            self.assertTrue(any("EffectiveABC" in e for e in errs), errs)

    def test_e6_handoff_dry_run_and_real_guard(self) -> None:
        import os
        import subprocess
        with tempfile.TemporaryDirectory() as td:
            report = Path(td) / "reflection-small-report.json"
            lab_bin = os.environ.get("PM_PARITY_LAB_BIN")
            if lab_bin and Path(lab_bin).is_file():
                cand = REPO_ROOT / "rust" / "crates" / "pm-parity-lab" / "tests" / "fixtures" / "reflection_small.v02.json"
                subprocess.run(
                    [lab_bin, "run", str(cand), "--max-n", "1006", "--split", "explore", "--timeout-secs", "10", "--out", str(report)],
                    check=True, capture_output=True,
                )
            else:
                report.write_text(json.dumps({
                    "candidate_id": "goldbach-reflection-mobius-small",
                    "config_sha256": "820f66619a2f0fdf94a934d4c3fd8c2aa7caa6f56d21c855d893798a18db3ad3",
                    "control_precondition_match": {},
                    "deduction": "stub",
                    "missing_inputs": [],
                    "proof_status": "numerical",
                    "report_sha256": "8e75d81f666469bf9bef0a2d605094e681310cce349cfc5ee815964553a58890",
                    "rough_control_verdict": "negative_finding",
                    "samples": [1000, 1002, 1004, 1006],
                    "source_sha256": "0" * 64,
                    "split": "explore",
                }), encoding="utf-8")
            res = e6_handoff.run_handoff(
                stage="dry-run",
                report_path=report,
                project_id="demo",
                work_id="w1",
                request_id="req-e6-test",
            )
            self.assertEqual(res["stage"], "dry-run")
            self.assertEqual(len(res["excerpt_keys"]), 11)
            self.assertTrue(res["response"]["dry_run"])

            with self.assertRaises(ValueError):
                e6_handoff.run_handoff(
                    stage="real",
                    report_path=report,
                    project_id="demo",
                    work_id="w1",
                    request_id="req-e6-real",
                    confirm_real=False,
                )

    def test_ab_pilot_self_test(self) -> None:
        self.assertEqual(run_ab.run_self_test(), 0)


if __name__ == "__main__":
    unittest.main()
