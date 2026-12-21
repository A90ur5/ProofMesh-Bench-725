"""Boundary tests distinguishing real-analytic evaluation from bookkeeping
projections in `pm-math-core` Math Engine v2 and `math_engine_v2_dispatch`.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DISPATCH_PATH = REPO_ROOT / "contracts" / "runner-v1" / "math_engine_v2_dispatch.py"
EXAMPLES_DIR = REPO_ROOT / "contracts" / "runner-v1" / "examples"


def _load_dispatch():
    spec = importlib.util.spec_from_file_location("math_engine_v2_dispatch", DISPATCH_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class MathEngineV2BoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.disp = _load_dispatch()
        cls.bin_path = cls.disp.resolve_binary(None)

    def test_clean_env_strips_github_and_gh_and_proofmesh_tokens(self) -> None:
        env = self.disp.build_clean_env(
            {
                "PATH": "/usr/bin",
                "GITHUB_TOKEN": "dummy_gh_1",
                "GH_TOKEN": "dummy_gh_2",
                "GH_ENTERPRISE_TOKEN": "dummy_gh_3",
                "PROOFMESH_MAINTAINER_PAT": "dummy_pmt",
                "CUSTOM_API_SECRET": "dummy_sec",
                "SAFE_FLAG": "1",
            }
        )
        self.assertEqual(env, {"PATH": "/usr/bin", "SAFE_FLAG": "1"})

    def test_validator_rejects_booleans_nan_traversal_and_bad_domain(self) -> None:
        base_id = json.loads((EXAMPLES_DIR / "mathv2-identity-job.json").read_text(encoding="utf-8"))
        self.assertEqual(self.disp.validate_job(base_id), [])

        # Reject boolean disguised as int.
        bad_bool = copy.deepcopy(base_id)
        bad_bool["params"]["k"] = True
        self.assertTrue(self.disp.validate_job(bad_bool))

        # Reject path traversal in job_id.
        bad_path = copy.deepcopy(base_id)
        bad_path["job_id"] = "../escape"
        self.assertTrue(self.disp.validate_job(bad_path))

        # Reject Heath-Brown domain violation n >= z^k.
        bad_dom = copy.deepcopy(base_id)
        bad_dom["params"]["n"] = 1000
        bad_dom["params"]["z"] = 9
        bad_dom["params"]["k"] = 3
        self.assertTrue(any("domain" in e for e in self.disp.validate_job(bad_dom)))

        # Reject non-finite float in sieve job.
        bad_sieve = json.loads((EXAMPLES_DIR / "mathv2-sieve-job.json").read_text(encoding="utf-8"))
        bad_sieve["params"]["theta"] = float("nan")
        self.assertTrue(self.disp.validate_job(bad_sieve))

        # Reject network: true.
        bad_net = copy.deepcopy(base_id)
        bad_net["resource_limits"]["network"] = True
        self.assertTrue(self.disp.validate_job(bad_net))

    def test_dry_run_never_fakes_passed(self) -> None:
        job = json.loads((EXAMPLES_DIR / "mathv2-sieve-job.json").read_text(encoding="utf-8"))
        res = self.disp.run_job(job, dry_run=True)
        self.assertFalse(res["ok"])
        self.assertEqual(res["verdict"], "dry_run_unexecuted")
        self.assertFalse(res["trusted_execution"])

    def test_real_analytic_boundary_suite_when_binary_available(self) -> None:
        if self.bin_path is None:
            self.skipTest("pm-math-core binary not available")

        # 1. Sieve parity wall vs wide Type II & Chen 1+2 positivity.
        blocked_job = {
            "schema_version": 1,
            "job_id": "boundary-sieve-blocked",
            "runner_kind": "math_v2_sieve_deficit",
            "timeout_secs": 30,
            "resource_limits": {"max_memory_mb": 256, "max_cpus": 1, "max_output_bytes": 262144, "network": False},
            "params": {"compute_tier": "lite", "theta": 0.5, "type2_lo": 0.5, "type2_hi": 0.5},
        }
        wide_job = copy.deepcopy(blocked_job)
        wide_job["job_id"] = "boundary-sieve-wide"
        wide_job["params"] = {"compute_tier": "lite", "theta": 0.5, "type2_lo": 0.25, "type2_hi": 0.75}

        rb = self.disp.run_job(blocked_job, binary=self.bin_path)
        rw = self.disp.run_job(wide_job, binary=self.bin_path)
        self.assertEqual(rb["verdict"], "parity_blocked")
        self.assertEqual(rw["verdict"], "passes_parity_window")
        self.assertGreater(rb["summary"]["chen_1_2"]["chen_lower_constant"], 0.3)
        self.assertGreater(
            rw["summary"]["net_prime_lower_bound"],
            rb["summary"]["net_prime_lower_bound"],
        )

        # 2. Heath-Brown exactness + auto-synthesized Farkas annihilates Type I, separates bilinear.
        id_job = json.loads((EXAMPLES_DIR / "mathv2-identity-job.json").read_text(encoding="utf-8"))
        id_job["params"] = {"compute_tier": "lite", "n": 1000, "z": 11, "k": 3}
        ri = self.disp.run_job(id_job, binary=self.bin_path)
        self.assertEqual(ri["verdict"], "certificate_valid")
        self.assertLess(ri["summary"]["heath_brown"]["max_abs_err"], 1e-11)
        ops = {o["name"]: o for o in ri["summary"]["operator_checks"]}
        self.assertEqual(ops["type1_unit_cutoff_le_z"]["separator_dot"], "0")
        self.assertTrue(ops["rough_type2_bilinear_pairs"]["breaks_obstruction"])

        # 3. Expander + BV + dyadic conservation & independent cold rerun receipt verification.
        exp_job = json.loads((EXAMPLES_DIR / "mathv2-expander-job.json").read_text(encoding="utf-8"))
        exp_job["params"] = {"compute_tier": "lite", "n": 1000, "p_min": 2, "p_max": 19, "q_max": 12, "u": 10, "v": 12}
        re_ = self.disp.run_job(exp_job, binary=self.bin_path)
        self.assertEqual(re_["verdict"], "diagnostics_verified")
        self.assertLess(re_["summary"]["dyadic_type2"]["conservation_err"], 1e-9)
        ok, errs = self.disp.verify_receipt(exp_job, re_, binary=self.bin_path)
        self.assertTrue(ok, f"receipt verify failed: {errs}")

        # 4. Inequality audit rejects circular parity assumption & flags missing integer bridge.
        iq_job = json.loads((EXAMPLES_DIR / "mathv2-inequality-job.json").read_text(encoding="utf-8"))
        iq_job["params"] = {"compute_tier": "lite", "n": 1000, "q_max": 12}
        rq = self.disp.run_job(iq_job, binary=self.bin_path)
        self.assertEqual(rq["verdict"], "audit_verified")
        chains = {c["chain_name"]: c for c in rq["summary"]["chains"]}
        self.assertEqual(chains["circular_parity_reduction_trap"]["reachability_status"], "REJECTED_CIRCULAR_PARITY")
        self.assertEqual(chains["lichtman_dual_rep_complementarity_model"]["reachability_status"], "conditional_missing_bridge")

    def test_committed_repro_receipt_integrity_if_present(self) -> None:
        receipt_path = REPO_ROOT / "research" / "math_engine_v2" / "repro_receipt_2026-12-21.json"
        if not receipt_path.is_file():
            self.skipTest("repro receipt not yet generated")
        data = json.loads(receipt_path.read_text(encoding="utf-8"))
        recorded_sha = data.pop("receipt_sha256")
        computed_sha = hashlib.sha256(
            json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        self.assertEqual(recorded_sha, computed_sha)
        self.assertEqual(len(data["golden_cold_reruns"]), 4)
        self.assertTrue(all(g["independent_rerun_bit_identical"] for g in data["golden_cold_reruns"]))
        # Sieve net lower bound must be monotone non-decreasing as Type II widens.
        lowers = [row["net_prime_lower_bound"] for row in data["sieve_monotonicity_sweep"]]
        self.assertEqual(lowers, sorted(lowers))


if __name__ == "__main__":
    unittest.main()
