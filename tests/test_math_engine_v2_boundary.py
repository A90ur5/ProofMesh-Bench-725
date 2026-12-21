"""Boundary tests distinguishing real-analytic evaluation from bookkeeping
projections in `pm-math-core` Math Engine v2 and `math_engine_v2_dispatch`.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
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
            if os.environ.get("PM_MATH_CORE_BIN"):
                self.fail("configured PM_MATH_CORE_BIN does not exist")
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
        for result in (rb, rw):
            self.assertEqual(result["verdict"], "legacy_proxy_only")
            self.assertIs(result["summary"]["v3_eligible"], False)
            self.assertNotIn("breaks_parity_wall", result["summary"])
        self.assertFalse(rb["summary"]["proxy_positive"])
        self.assertTrue(rw["summary"]["proxy_positive"])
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

        # 5. Math Engine v3: autonomous operator discovery + closed-loop nullspace reduction.
        disc_job = json.loads((EXAMPLES_DIR / "mathv3-discovery-job.json").read_text(encoding="utf-8"))
        rd = self.disp.run_job(disc_job, binary=self.bin_path)
        self.assertEqual(rd["verdict"], "discovery_loop_verified")
        ids = {x["family_name"]: x for x in rd["summary"]["identities_rediscovered"]}
        self.assertEqual(ids["vaughan_four_term"]["integer_coefficients"], [1, 1, -1, 1])
        self.assertEqual(ids["heath_brown_k3"]["integer_coefficients"], [3, -3, 1])
        self.assertTrue(rd["summary"]["obstruction_dim_reduced"])
        self.assertLess(rd["summary"]["round1_nullspace_dim"], rd["summary"]["round0_nullspace_dim"])
        ok_d, errs_d = self.disp.verify_receipt(disc_job, rd, binary=self.bin_path)
        self.assertTrue(ok_d, f"discovery receipt verify failed: {errs_d}")

        # 6. Math Engine v3: Montgomery-Vaughan additive & multiplicative large sieve.
        ls_job = json.loads((EXAMPLES_DIR / "mathv3-largesieve-job.json").read_text(encoding="utf-8"))
        rls = self.disp.run_job(ls_job, binary=self.bin_path)
        self.assertEqual(rls["verdict"], "large_sieve_verified")
        self.assertTrue(all(row["bound_holds"] for row in rls["summary"]["additive_rows"]))
        self.assertTrue(all(row["max_parseval_rel_err"] < 1e-10 for row in rls["summary"]["multiplicative_rows"]))
        ok_ls, errs_ls = self.disp.verify_receipt(ls_job, rls, binary=self.bin_path)
        self.assertTrue(ok_ls, f"large sieve receipt verify failed: {errs_ls}")

        # 7. Math Engine v4: exceptional-set variance, 4th-moment Parseval & odd-target Linnik short-shift.
        exc_job = json.loads((EXAMPLES_DIR / "mathv4-exceptional-job.json").read_text(encoding="utf-8"))
        rexc = self.disp.run_job(exc_job, binary=self.bin_path)
        self.assertEqual(rexc["verdict"], "exceptional_set_verified")
        self.assertTrue(rexc["summary"]["parseval_fourth_holds"])
        lin = rexc["summary"]["linnik_short_shift"]
        self.assertTrue(lin["variance_identity_holds"])
        self.assertGreater(lin["nonzero_hit_rate"], 0.05)
        self.assertLess(lin["first_shift_diag_share"], 0.80)
        self.assertTrue(
            all(
                row["chebyshev_bound_holds"] and row["rough_chebyshev_bound_holds"]
                for row in rexc["summary"]["thresholds"]
            )
        )
        ok_exc, errs_exc = self.disp.verify_receipt(exc_job, rexc, binary=self.bin_path)
        self.assertTrue(ok_exc, f"exceptional-set receipt verify failed: {errs_exc}")

        # 8. Math Engine v4: rigorous Chen (1+2) & Harman frontier optimizer.
        hopt_job = json.loads((EXAMPLES_DIR / "mathv4-harman-opt-job.json").read_text(encoding="utf-8"))
        rhopt = self.disp.run_job(hopt_job, binary=self.bin_path)
        self.assertEqual(rhopt["verdict"], "harman_opt_proxy_only")
        self.assertIs(rhopt["summary"]["v3_eligible"], False)
        self.assertTrue(rhopt["summary"]["frontier_monotone_nonincreasing"])
        self.assertLessEqual(rhopt["summary"]["chen_best"]["v"], 3.0)
        self.assertEqual(rhopt["summary"]["chen_best"]["reachability_tier"], "unconditional_bv")
        self.assertGreaterEqual(rhopt["summary"]["chen_gain_over_1973"], 0.0)
        self.assertIn("saturates_proxy_ceiling", rhopt["summary"]["asymmetric_window"])
        ok_ho, errs_ho = self.disp.verify_receipt(hopt_job, rhopt, binary=self.bin_path)
        self.assertTrue(ok_ho, f"harman-optimize receipt verify failed: {errs_ho}")

        # Infeasible Chen domain (theta_base=0.35) must report infeasible_domain, not generic failure.
        infeas_job = copy.deepcopy(hopt_job)
        infeas_job["job_id"] = "boundary-harman-infeasible-035"
        infeas_job["params"]["theta_base"] = 0.35
        rinfeas = self.disp.run_job(infeas_job, binary=self.bin_path)
        self.assertEqual(rinfeas["verdict"], "harman_opt_infeasible_domain")
        self.assertFalse(rinfeas["summary"]["chen_1973_feasible"])

    def test_v3_validator_rejects_bad_params(self) -> None:
        disc = json.loads((EXAMPLES_DIR / "mathv3-discovery-job.json").read_text(encoding="utf-8"))
        self.assertEqual(self.disp.validate_job(disc), [])
        bad_dom = copy.deepcopy(disc)
        bad_dom["params"]["z"] = 10  # 10^3 = 1000 <= 4000
        self.assertTrue(any("z^3" in e for e in self.disp.validate_job(bad_dom)))

        ls = json.loads((EXAMPLES_DIR / "mathv3-largesieve-job.json").read_text(encoding="utf-8"))
        self.assertEqual(self.disp.validate_job(ls), [])
        bad_split = copy.deepcopy(ls)
        bad_split["params"]["q_split"] = bad_split["params"]["q_max"]
        self.assertTrue(self.disp.validate_job(bad_split))
        bad_bool = copy.deepcopy(ls)
        bad_bool["params"]["q_char"] = True
        self.assertTrue(self.disp.validate_job(bad_bool))

        # Regression checks for adversarial audit findings (P0/P1).
        bad_schema = copy.deepcopy(ls)
        bad_schema["schema_version"] = True
        self.assertTrue(self.disp.validate_job(bad_schema))
        bad_nl = copy.deepcopy(ls)
        bad_nl["job_id"] = "abc\n"
        self.assertTrue(self.disp.validate_job(bad_nl))
        bad_opt = copy.deepcopy(ls)
        bad_opt["work_id"] = "../../etc/passwd"
        self.assertTrue(self.disp.validate_job(bad_opt))
        bad_q_gt_n = copy.deepcopy(ls)
        bad_q_gt_n["params"]["n"] = 50
        bad_q_gt_n["params"]["q_max"] = 256
        bad_q_gt_n["params"]["q_char"] = 256
        self.assertTrue(self.disp.validate_job(bad_q_gt_n))
        bad_z_huge = copy.deepcopy(disc)
        bad_z_huge["params"]["z"] = 2**32
        self.assertTrue(self.disp.validate_job(bad_z_huge))
        sieve_huge = json.loads((EXAMPLES_DIR / "mathv2-sieve-job.json").read_text(encoding="utf-8"))
        sieve_huge["params"]["theta"] = 10**400
        self.assertTrue(self.disp.validate_job(sieve_huge))
        env = self.disp.build_clean_env(
            {"PATH": "/bin", "OPENAI_API_KEY": "sk-dummy", "DATABASE_URL": "postgres://x", "AWS_SECRET_ACCESS_KEY": "aws"}
        )
        self.assertEqual(env, {"PATH": "/bin"})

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

    def test_v4_validator_rejects_bad_params(self) -> None:
        exc = json.loads((EXAMPLES_DIR / "mathv4-exceptional-job.json").read_text(encoding="utf-8"))
        self.assertEqual(self.disp.validate_job(exc), [])
        bad_n = copy.deepcopy(exc)
        bad_n["params"]["n"] = 100_000
        self.assertTrue(self.disp.validate_job(bad_n))
        bad_z = copy.deepcopy(exc)
        bad_z["params"]["rough_z"] = 65
        self.assertTrue(self.disp.validate_job(bad_z))
        bad_k = copy.deepcopy(exc)
        bad_k["params"]["linnik_k"] = True
        self.assertTrue(self.disp.validate_job(bad_k))

        hopt = json.loads((EXAMPLES_DIR / "mathv4-harman-opt-job.json").read_text(encoding="utf-8"))
        self.assertEqual(self.disp.validate_job(hopt), [])
        bad_th = copy.deepcopy(hopt)
        bad_th["params"]["theta_base"] = float("inf")
        self.assertTrue(self.disp.validate_job(bad_th))
        bad_fw = copy.deepcopy(hopt)
        bad_fw["params"]["fixed_width"] = 0.95
        self.assertTrue(self.disp.validate_job(bad_fw))
        bad_gs = copy.deepcopy(hopt)
        bad_gs["params"]["grid_steps"] = 100
        self.assertTrue(self.disp.validate_job(bad_gs))

    def test_v3_v4_repro_receipt_and_val12_benchmark(self) -> None:
        receipt_path = REPO_ROOT / "research" / "math_engine_v2" / "repro_receipt_v3_v4_2026-12-21.json"
        data = json.loads(receipt_path.read_text(encoding="utf-8"))
        recorded_sha = data.pop("receipt_sha256")
        computed_sha = hashlib.sha256(
            json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        self.assertEqual(recorded_sha, computed_sha)
        self.assertEqual(data["jobs_count"], 4)
        self.assertTrue(data["all_bit_identical"])

        # Validate val_12.json balance & disjointness from pilot_6.json.
        pilot = json.loads((REPO_ROOT / "research" / "ab_benchmark" / "benchmarks" / "pilot_6.json").read_text(encoding="utf-8"))
        val12 = json.loads((REPO_ROOT / "research" / "ab_benchmark" / "benchmarks" / "val_12.json").read_text(encoding="utf-8"))
        self.assertEqual(val12["dataset_split"], "val")
        self.assertEqual(len(val12["items"]), 12)
        pilot_ids = {i["id"] for i in pilot["items"]}
        val12_ids = {i["id"] for i in val12["items"]}
        self.assertEqual(pilot_ids & val12_ids, set())
        counts: dict[str, int] = {}
        for item in val12["items"]:
            counts[item["expected_label"]] = counts.get(item["expected_label"], 0) + 1
        self.assertEqual(counts, {"strict_error": 4, "missing_input": 4, "valid_local": 4})

        # Confirm run_ab scores val_12 cleanly.
        import sys
        sys.path.insert(0, str(REPO_ROOT / "research" / "ab_benchmark"))
        import run_ab  # noqa: E402
        gold_preds = {item["id"]: item["expected_label"] for item in val12["items"]}
        scored = run_ab.evaluate_pilot(
            REPO_ROOT / "research" / "ab_benchmark" / "benchmarks" / "val_12.json",
            {"oracle_smoke": (gold_preds, None, 0)},
        )
        self.assertEqual(scored["arms"][0]["accuracy_n_over_N"], "12/12")


if __name__ == "__main__":
    unittest.main()
