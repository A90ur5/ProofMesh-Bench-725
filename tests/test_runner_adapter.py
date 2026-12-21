"""Unit tests for contracts/runner-v1/adapter.py."""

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
JOB_FIXTURE = REPO_ROOT / "contracts" / "runner-v1" / "examples" / "parity725-job.json"


class RunnerAdapterTests(unittest.TestCase):
    def _run_adapter(self, *extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(ADAPTER), *extra],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def test_validate_golden_job(self) -> None:
        proc = self._run_adapter("--validate-job", str(JOB_FIXTURE))
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_dry_run_never_fakes_passed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "res.json"
            proc = self._run_adapter("--job", str(JOB_FIXTURE), "--out", str(out), "--dry-run")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            res = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(res["verdict"], "not_run")
            self.assertIs(res["ok"], False)
            self.assertIs(res["trusted_execution"], False)
            val = self._run_adapter("--validate-result", str(out))
            self.assertEqual(val.returncode, 0, val.stderr)

    def test_rejects_path_traversal_and_lite_overflow(self) -> None:
        base = json.loads(JOB_FIXTURE.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as td:
            bad_path = json.loads(json.dumps(base))
            bad_path["params"]["candidate_path"] = "../outside.json"
            j1 = Path(td) / "bad-path.json"
            o1 = Path(td) / "bad-path-res.json"
            j1.write_text(json.dumps(bad_path), encoding="utf-8")
            p1 = self._run_adapter("--job", str(j1), "--out", str(o1), "--dry-run")
            self.assertEqual(p1.returncode, 2)
            r1 = json.loads(o1.read_text(encoding="utf-8"))
            self.assertEqual(r1["failure_class"], "invalid_input")

            bad_tier = json.loads(json.dumps(base))
            bad_tier["params"]["compute_tier"] = "lite"
            bad_tier["params"]["max_n"] = 2_000_000
            j2 = Path(td) / "bad-tier.json"
            o2 = Path(td) / "bad-tier-res.json"
            j2.write_text(json.dumps(bad_tier), encoding="utf-8")
            p2 = self._run_adapter("--job", str(j2), "--out", str(o2), "--dry-run")
            self.assertEqual(p2.returncode, 2)
            r2 = json.loads(o2.read_text(encoding="utf-8"))
            self.assertEqual(r2["failure_class"], "invalid_input")

    def test_deterministic_real_execution(self) -> None:
        lab_bin = os.environ.get("PM_PARITY_LAB_BIN")
        if not lab_bin or not Path(lab_bin).is_file():
            self.skipTest("PM_PARITY_LAB_BIN not set; run with built pm-parity-lab binary")
        with tempfile.TemporaryDirectory() as td:
            out1 = Path(td) / "r1.json"
            out2 = Path(td) / "r2.json"
            art1 = Path(td) / "a1"
            art2 = Path(td) / "a2"
            p1 = self._run_adapter(
                "--job", str(JOB_FIXTURE), "--out", str(out1),
                "--artifacts-dir", str(art1), "--lab-bin", lab_bin,
            )
            p2 = self._run_adapter(
                "--job", str(JOB_FIXTURE), "--out", str(out2),
                "--artifacts-dir", str(art2), "--lab-bin", lab_bin,
            )
            self.assertEqual(p1.returncode, 0, p1.stderr)
            self.assertEqual(p2.returncode, 0, p2.stderr)
            r1 = json.loads(out1.read_text(encoding="utf-8"))
            r2 = json.loads(out2.read_text(encoding="utf-8"))
            self.assertEqual(r1["verdict"], "passed")
            self.assertIs(r1["trusted_execution"], True)
            self.assertEqual(r1["config_sha256"], r2["config_sha256"])
            self.assertEqual(r1["result_sha256"], r2["result_sha256"])
            self.assertEqual(
                r1["summary"]["parity_report_sha256"],
                "8e75d81f666469bf9bef0a2d605094e681310cce349cfc5ee815964553a58890",
            )
            self.assertEqual(r1["summary"]["rough_control_verdict"], "negative_finding")
            v1 = self._run_adapter("--validate-result", str(out1))
            self.assertEqual(v1.returncode, 0, v1.stderr)

    def test_math_core_dry_run_and_deterministic_execution(self) -> None:
        job_path = REPO_ROOT / "contracts" / "runner-v1" / "examples" / "mathcore-parity-job.json"
        val = self._run_adapter("--validate-job", str(job_path))
        self.assertEqual(val.returncode, 0, val.stderr)
        with tempfile.TemporaryDirectory() as td:
            dry = Path(td) / "dry.json"
            pdry = self._run_adapter("--job", str(job_path), "--out", str(dry), "--dry-run")
            self.assertEqual(pdry.returncode, 0, pdry.stderr)
            dres = json.loads(dry.read_text(encoding="utf-8"))
            self.assertEqual(dres["verdict"], "not_run")
            self.assertIs(dres["trusted_execution"], False)

            mc_bin = os.environ.get("PM_MATH_CORE_BIN")
            if not mc_bin or not Path(mc_bin).is_file():
                return
            o1 = Path(td) / "mc1.json"
            o2 = Path(td) / "mc2.json"
            a1 = Path(td) / "a1"
            a2 = Path(td) / "a2"
            p1 = self._run_adapter(
                "--job", str(job_path), "--out", str(o1),
                "--artifacts-dir", str(a1), "--math-core-bin", mc_bin,
            )
            p2 = self._run_adapter(
                "--job", str(job_path), "--out", str(o2),
                "--artifacts-dir", str(a2), "--math-core-bin", mc_bin,
            )
            self.assertEqual(p1.returncode, 0, p1.stderr)
            self.assertEqual(p2.returncode, 0, p2.stderr)
            r1 = json.loads(o1.read_text(encoding="utf-8"))
            r2 = json.loads(o2.read_text(encoding="utf-8"))
            self.assertEqual(r1["verdict"], "passed")
            self.assertEqual(r1["config_sha256"], r2["config_sha256"])
            self.assertEqual(r1["result_sha256"], r2["result_sha256"])
            self.assertEqual(self._run_adapter("--validate-result", str(o1)).returncode, 0)

    def test_rejects_invalid_track_and_runs_swarm_check(self) -> None:
        base = json.loads(JOB_FIXTURE.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as td:
            bad = json.loads(json.dumps(base))
            bad["params"]["track"] = "Z"
            jp = Path(td) / "bad-track.json"
            op = Path(td) / "bad-track-res.json"
            jp.write_text(json.dumps(bad), encoding="utf-8")
            proc = self._run_adapter("--job", str(jp), "--out", str(op), "--dry-run")
            self.assertEqual(proc.returncode, 2)

            swarm_job = {
                "schema_version": 1,
                "job_id": "job-swarm-check-b1b2",
                "runner_kind": "swarm_check",
                "timeout_secs": 15,
                "resource_limits": {"max_memory_mb": 128, "max_cpus": 1, "max_output_bytes": 262144, "network": "none"},
                "params": {
                    "track": "F",
                    "candidate_path": "research/swarm/examples/case_pack_b1_b2/candidate_v1.json",
                    "witness_path": "research/swarm/examples/case_pack_b1_b2/witness_small.json",
                },
            }
            sj = Path(td) / "swarm-job.json"
            so = Path(td) / "swarm-out.json"
            sj.write_text(json.dumps(swarm_job), encoding="utf-8")
            ps = self._run_adapter("--job", str(sj), "--out", str(so))
            self.assertEqual(ps.returncode, 0, ps.stderr)
            sres = json.loads(so.read_text(encoding="utf-8"))
            self.assertEqual(sres["verdict"], "passed")
            self.assertEqual(sres["summary"]["swarm_verdict"], "strict_counterexample")

    def test_security_hardening_missing_schema_env_strip_model_path_and_qmax(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "contracts" / "runner-v1"))
        import adapter as runner_adapter  # noqa: E402

        # 1. Missing schema_version on malformed job must not crash with KeyError.
        with tempfile.TemporaryDirectory() as td:
            bad_job = {
                "job_id": "job-no-schema",
                "runner_kind": "parity_725",
                "timeout_secs": 10,
                "resource_limits": {"max_memory_mb": 64, "max_cpus": 1, "max_output_bytes": 4096},
                "params": {"candidate_path": "examples/request.json", "max_n": 100},
            }
            jp = Path(td) / "no-schema.json"
            op = Path(td) / "no-schema-out.json"
            jp.write_text(json.dumps(bad_job), encoding="utf-8")
            proc = self._run_adapter("--job", str(jp), "--out", str(op), "--dry-run")
            self.assertEqual(proc.returncode, 2, proc.stderr)
            res = json.loads(op.read_text(encoding="utf-8"))
            self.assertEqual(res["failure_class"], "invalid_input")

            # 2. swarm_check non-string model_path rejected cleanly.
            bad_swarm = {
                "schema_version": 1,
                "job_id": "job-swarm-bad-model",
                "runner_kind": "swarm_check",
                "timeout_secs": 10,
                "resource_limits": {"max_memory_mb": 64, "max_cpus": 1, "max_output_bytes": 4096},
                "params": {
                    "candidate_path": "research/swarm/examples/case_pack_b1_b2/candidate_v1.json",
                    "witness_path": "research/swarm/examples/case_pack_b1_b2/witness_small.json",
                    "model_path": 12345,
                },
            }
            sj = Path(td) / "bad-model.json"
            so = Path(td) / "bad-model-out.json"
            sj.write_text(json.dumps(bad_swarm), encoding="utf-8")
            ps = self._run_adapter("--job", str(sj), "--out", str(so))
            self.assertEqual(ps.returncode, 2, ps.stderr)
            sres = json.loads(so.read_text(encoding="utf-8"))
            self.assertEqual(sres["failure_class"], "invalid_input")

            # 3. math_core q_max > 10_000 rejected cleanly.
            bad_q = {
                "schema_version": 1,
                "job_id": "job-bad-qmax",
                "runner_kind": "math_core",
                "timeout_secs": 10,
                "resource_limits": {"max_memory_mb": 64, "max_cpus": 1, "max_output_bytes": 4096},
                "params": {"mode": "minor_arc_energy", "n": 200, "q_max": 50_000, "shift_len": 4},
            }
            self.assertTrue(any("q_max" in e for e in runner_adapter.validate_job(bad_q)))

            # 4. read_bounded_report rejects oversized file before loading full bytes.
            big_rep = Path(td) / "big-rep.json"
            big_rep.write_bytes(b"x" * 2048)
            data, err = runner_adapter.read_bounded_report(big_rep, 1024)
            self.assertIsNone(data)
            self.assertIn("exceeds max_output_bytes", err or "")

        # 5. build_clean_env strips sensitive bridge, GitHub, and LLM API secrets.
        secret_vars = (
            "PM_BRIDGE_TOKEN",
            "GITHUB_TOKEN",
            "GH_TOKEN",
            "GH_ENTERPRISE_TOKEN",
            "PROOFMESH_TOKEN",
            "OPENAI_API_KEY",
            "ANTHROPIC_API_KEY",
            "GEMINI_API_KEY",
            "DATABASE_URL",
            "PGPASSWORD",
        )
        saved = {k: os.environ.get(k) for k in secret_vars}
        try:
            for k in secret_vars:
                os.environ[k] = "dummy-secret"
            cleaned = runner_adapter.build_clean_env()
            for k in secret_vars:
                self.assertNotIn(k, cleaned)
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
