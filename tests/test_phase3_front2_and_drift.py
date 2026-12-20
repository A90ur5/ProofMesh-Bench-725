"""Unit and regression tests for Phase 3 Front II engines, #830 drift auditor, and runner-v1 integration."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from kb.scripts import audit_snapshot_drift as drift_mod  # noqa: E402
from research.front2 import cegis_barrier as cegis_mod  # noqa: E402
from research.front2 import dual_rep_tracker as dual_mod  # noqa: E402
from research.front2 import tensor_sandbox as tensor_mod  # noqa: E402

ADAPTER = REPO_ROOT / "contracts" / "runner-v1" / "adapter.py"


class CegisDualBarrierTests(unittest.TestCase):
    def test_selberg_9cell_equality_barrier_and_anti_cheat(self) -> None:
        spec = cegis_mod.built_in_preset("selberg_9cell")
        r1 = cegis_mod.run_cegis_analysis(spec)
        r2 = cegis_mod.run_cegis_analysis(spec)
        self.assertEqual(r1["result_sha256"], r2["result_sha256"])
        self.assertEqual(r1["config_sha256"], r2["config_sha256"])
        self.assertEqual(r1["initial_barrier"]["status"], "barrier_found")
        self.assertTrue(r1["initial_barrier"]["verification"]["verified"])
        self.assertEqual(r1["dependency_tier"], "unconditional")

        by_id = {c["id"]: c for c in r1["candidates"]}
        self.assertEqual(by_id["cand-sym-sieve-clone"]["classification"], "obstructed")
        self.assertEqual(by_id["cand-goodhart-monster"]["classification"], "rejected_goodhart_complexity")
        self.assertEqual(by_id["cand-bookkeeping-projection"]["classification"], "rejected_gate3_unreachable")
        self.assertEqual(by_id["cand-bilinear-typeII-vaughan"]["classification"], "admissible_candidate")
        self.assertEqual(r1["closure"]["status"], "barrier_broken_by_admissible")
        self.assertTrue(r1["closure"]["certificate"]["verified"])

    def test_farkas_cone_barrier_goodhart_filtering_and_primal_witness(self) -> None:
        spec = cegis_mod.built_in_preset("farkas_cone")
        rep = cegis_mod.run_cegis_analysis(spec)
        self.assertEqual(rep["initial_barrier"]["status"], "barrier_found")
        self.assertTrue(rep["initial_barrier"]["verification"]["verified"])
        by_id = {c["id"]: c for c in rep["candidates"]}
        self.assertEqual(by_id["cand-nonneg-blend"]["classification"], "obstructed")
        self.assertEqual(by_id["cand-goodhart-cone-breaker"]["classification"], "rejected_goodhart_complexity")
        self.assertEqual(by_id["cand-trilinear-buchstab-switch"]["classification"], "admissible_candidate")
        self.assertEqual(rep["closure"]["status"], "barrier_persists_goodhart_filtered")
        self.assertTrue(rep["closure"]["certificate"]["verified"])

        # When target lies in the non-negative cone, exact primal witness is synthesized & verified.
        primal_spec = {
            "spec_id": "cone-primal-feasible",
            "mode": "cone",
            "target": ["5/2", "3/2", "1"],
            "dictionary": [
                {"id": "a1", "profile": [1, 0, 0]},
                {"id": "a2", "profile": [1, 1, 0]},
                {"id": "a3", "profile": [0, "1/2", 1]},
            ],
            "candidates": [],
        }
        prep = cegis_mod.run_cegis_analysis(primal_spec)
        self.assertEqual(prep["initial_barrier"]["status"], "barrier_broken")
        self.assertTrue(prep["initial_barrier"]["verification"]["verified"])
        self.assertEqual(prep["initial_barrier"]["verification"]["certificate_kind"], "primal_witness")
        self.assertEqual(prep["initial_barrier"]["primal_witness"], ["3/2", "1", "1"])

    def test_rejects_floats_and_detects_tampered_certificate_and_propagates_tier(self) -> None:
        with self.assertRaises(ValueError):
            cegis_mod.parse_fraction(0.25)
        with self.assertRaises(ValueError):
            cegis_mod.parse_fraction("0.25")

        bad_ver = cegis_mod.verify_barrier_certificate(
            dictionary=[[Fraction(1), Fraction(0)]],
            target=[Fraction(1), Fraction(1)],
            separator=[Fraction(1), Fraction(1)],
            primal_witness=None,
            mode="equality",
        )
        self.assertFalse(bad_ver["verified"])
        self.assertGreaterEqual(len(bad_ver["errors"]), 2)

        spec = cegis_mod.built_in_preset("selberg_9cell")
        spec["candidates"][-1]["dependency_tier"] = "conditional_strong_theorem"
        rep = cegis_mod.run_cegis_analysis(spec)
        self.assertEqual(rep["dependency_tier"], "conditional_strong_theorem")

    def test_cegis_bounds_verifier_mode_type_and_safe_spec_loader(self) -> None:
        # Invalid mode and non-Fraction elements must fail verification cleanly.
        bad_mode = cegis_mod.verify_barrier_certificate(
            dictionary=[[Fraction(1)]],
            target=[Fraction(1)],
            separator=[Fraction(1)],
            primal_witness=None,
            mode="bogus_mode",
        )
        self.assertFalse(bad_mode["verified"])
        bad_types = cegis_mod.verify_barrier_certificate(
            dictionary=[[1.0]],  # type: ignore[list-item]
            target=[Fraction(1)],
            separator=[Fraction(1)],
            primal_witness=None,
            mode="equality",
        )
        self.assertFalse(bad_types["verified"])

        # Dimension, dictionary, candidates, string-length, and bit-length caps.
        with self.assertRaises(ValueError):
            cegis_mod.parse_fraction("1" + "0" * 130)
        with self.assertRaises(ValueError):
            cegis_mod.parse_fraction(1 << 300)
        with self.assertRaises(ValueError):
            cegis_mod.run_cegis_analysis({"target": [1] * 65, "dictionary": [{"id": "a", "profile": [1] * 65}]})
        with self.assertRaises(ValueError):
            cegis_mod.run_cegis_analysis({"target": [1], "dictionary": [{"id": f"a{i}", "profile": [1]} for i in range(129)]})
        with self.assertRaises(ValueError):
            cegis_mod.run_cegis_analysis({
                "target": [1],
                "dictionary": [{"id": "a", "profile": [1]}],
                "candidates": [{"id": f"c{i}", "profile": [1]} for i in range(129)],
            })
        with tempfile.TemporaryDirectory() as td:
            nan_p = Path(td) / "nan.json"
            nan_p.write_text('{"target": [NaN]}', encoding="utf-8")
            with self.assertRaises(ValueError):
                cegis_mod.load_safe_spec(nan_p)
            big_p = Path(td) / "big.json"
            big_p.write_bytes(b" " * (cegis_mod.MAX_SPEC_BYTES + 10))
            with self.assertRaises(ValueError):
                cegis_mod.load_safe_spec(big_p)


class DualRepLossTrackerTests(unittest.TestCase):
    def test_lichtman_fixture_sha_and_function_field_to_integer_gap(self) -> None:
        spec, fx_sha = dual_mod.build_lichtman_spec(REPO_ROOT)
        self.assertEqual(fx_sha, dual_mod.LICHTMAN_FIXTURE_SHA256)
        r1 = dual_mod.run_dual_rep_analysis(spec, fixture_sha256=fx_sha)
        r2 = dual_mod.run_dual_rep_analysis(spec, fixture_sha256=fx_sha)
        self.assertEqual(r1["result_sha256"], r2["result_sha256"])

        ff = r1["domains"]["function_field"]
        self.assertEqual(ff["envelope"]["joint_theta"], "3/5")
        self.assertEqual(ff["envelope"]["joint_log_power"], "1")
        self.assertTrue(ff["envelope"]["strict_improvement_over_single"])
        self.assertTrue(ff["meets_target"])
        self.assertEqual(ff["exponent_deficit"], "0")

        # Classical Fourier baseline pinpoints Cauchy-Schwarz as worst loss step (+1/2).
        fourier_rep = next(x for x in ff["representations"] if x["rep"] == "fourier")
        self.assertEqual(fourier_rep["worst_loss_step"]["rule"], "cauchy_schwarz")
        self.assertEqual(fourier_rep["worst_loss_step"]["delta_theta"], "1/2")
        self.assertEqual(fourier_rep["total_exponent_loss"], "3/4")

        # Integer transfer is honestly blocked at poincare_sheaf_trace with 3 missing theorems.
        gap = r1["function_field_to_integer_gap"]
        self.assertTrue(gap["transfer_blocked"])
        self.assertEqual(gap["function_field_joint_theta"], "3/5")
        self.assertEqual(gap["integers_joint_theta"], "9/10")
        self.assertEqual(gap["transfer_exponent_gap"], "3/10")
        self.assertTrue(gap["matches_fixture_missing_theorems"])
        self.assertEqual(
            set(gap["missing_integer_theorems"]),
            {
                "positive_char_derivative_fiber",
                "pellet_formula",
                "frobenius_deligne_etale_cohomology",
            },
        )

    def test_range_exceeded_and_parity_wall_rules(self) -> None:
        tr = dual_mod.trace_representation_chain(
            {
                "rep": "dirichlet_conv",
                "initial_theta": "3/4",
                "steps": ["bombieri_vinogradov", "parity_obstruction_wall"],
            },
            domain="integers",
        )
        self.assertFalse(tr["complete"])
        self.assertEqual(tr["steps"][0]["status"], "range_exceeded")
        self.assertEqual(tr["steps"][1]["status"], "parity_blocked")
        self.assertEqual(tr["final_theta"], "3/4")

    def test_dual_rep_blocked_arm_does_not_hijack_log_power_and_caps(self) -> None:
        # Arm 1 (spectral_trace) is blocked in integers with low log_power=0,
        # while arm 2 (bilinear_matrix) is complete with theta=9/10 and log_power=3.
        # Blocked arm must NOT lower joint_log_power or change joint_source.
        spec = {
            "spec_id": "blocked-arm-log-guard",
            "target_theta": "3/5",
            "complementary_synergy_saving": "1/5",
            "representations": [
                {
                    "rep": "spectral_trace",
                    "controls": ["max_entry_size"],
                    "initial_theta": "9/10",
                    "initial_log_power": 0,
                    "steps": ["poincare_sheaf_trace"],
                },
                {
                    "rep": "bilinear_matrix",
                    "controls": ["total_multiplicity"],
                    "initial_theta": "1",
                    "initial_log_power": 2,
                    "steps": ["bilinear_matrix_completion"],
                },
            ],
            "equivalence_edges": [
                {"from": "spectral_trace", "to": "bilinear_matrix", "strict_equivalence_verified": True}
            ],
            "complementary_control_pairs": [["max_entry_size", "total_multiplicity"]],
        }
        rep = dual_mod.run_dual_rep_analysis(spec)
        int_env = rep["domains"]["integers"]["envelope"]
        self.assertEqual(int_env["joint_theta"], "9/10")
        self.assertEqual(int_env["joint_log_power"], "3")
        self.assertEqual(int_env["joint_source"], "single:bilinear_matrix")
        self.assertEqual(int_env["verified_complementary_pairs"][0]["pair_joint_log_power"], "3")

        # Caps on representations, steps, edges, pairs, and rational string length.
        with self.assertRaises(ValueError):
            dual_mod.parse_fraction("1" + "0" * 130)
        with self.assertRaises(ValueError):
            dual_mod.run_dual_rep_analysis({"target_theta": "1/2", "representations": [{"rep": "fourier", "initial_theta": "1"}] * 33})
        with self.assertRaises(ValueError):
            dual_mod.trace_representation_chain({"rep": "fourier", "initial_theta": "1", "steps": ["vaughan_split"] * 65}, "integers")
        with self.assertRaises(ValueError):
            dual_mod.run_dual_rep_analysis({
                "target_theta": "1/2",
                "representations": [{"rep": "fourier", "initial_theta": "1"}],
                "equivalence_edges": [{}] * 129,
            })
        with self.assertRaises(ValueError):
            dual_mod.run_dual_rep_analysis({
                "target_theta": "1/2",
                "representations": [{"rep": "fourier", "initial_theta": "1"}],
                "complementary_control_pairs": [["a", "b"]] * 65,
            })


class TensorRigiditySandboxTests(unittest.TestCase):
    def test_lite_sandbox_deterministic_honest_negative_result(self) -> None:
        r1 = tensor_mod.run_tensor_sandbox({"compute_tier": "lite"})
        r2 = tensor_mod.run_tensor_sandbox({"compute_tier": "lite"})
        self.assertEqual(r1["result_sha256"], r2["result_sha256"])
        self.assertEqual(r1["config_sha256"], r2["config_sha256"])
        self.assertTrue(r1["completed"])
        self.assertEqual(r1["status"], "negative_result")
        self.assertEqual(r1["orthogonal_adversaries"], ["lambda_tilde_minus", "twisted_liouville_rough"])
        self.assertEqual(len(r1["scales"]), 2)
        self.assertGreater(len(r1["scales"][0]["local_scaling_gaps"]), 0)

    def test_signal_detected_branch_and_tier_bounds(self) -> None:
        # Lowering threshold below observed finite separation exercises the signal_detected branch cleanly.
        rsig = tensor_mod.run_tensor_sandbox(
            {"compute_tier": "lite", "min_separation_threshold": 0.01}
        )
        self.assertEqual(rsig["status"], "signal_detected")
        self.assertTrue(rsig["completed"])

        with self.assertRaises(ValueError):
            tensor_mod.run_tensor_sandbox({"compute_tier": "lite", "n_values": [2_000_000]})
        with self.assertRaises(ValueError):
            tensor_mod.run_tensor_sandbox({"compute_tier": "lite", "rough_z1": 11, "rough_z2": 7})

    def test_tensor_sandbox_strict_bounds_bool_rejection_and_zero_mass_guard(self) -> None:
        # Reject booleans in integer/threshold fields.
        for bad_spec in [
            {"compute_tier": "lite", "window": True},
            {"compute_tier": "lite", "n_values": [True]},
            {"compute_tier": "lite", "primes": [True]},
            {"compute_tier": "lite", "exponents": [True]},
            {"compute_tier": "lite", "shift_h": False},
            {"compute_tier": "lite", "min_separation_threshold": True},
            {"compute_tier": "lite", "primes": [101]},
            {"compute_tier": "lite", "primes": [2] * 9},
            {"compute_tier": "lite", "exponents": [0]},
            {"compute_tier": "lite", "exponents": [-1]},
            {"compute_tier": "lite", "exponents": [7]},
            {"compute_tier": "lite", "shift_h": 10_001},
            {"compute_tier": "lite", "n_values": [200] * 9},
            # Derived sieve_limit = (100+2)*(97^2)*(100+2) >> 1_000_000 lite cap!
            {"compute_tier": "lite", "window": 100, "primes": [97], "exponents": [2]},
            # Degenerate zero-mass adversary (rough_z2 exceeds max possible prime factor).
            {"compute_tier": "lite", "n_values": [200], "window": 6, "primes": [2], "exponents": [1], "rough_z1": 7, "rough_z2": 500},
        ]:
            with self.assertRaises(ValueError, msg=f"expected ValueError for {bad_spec!r}"):
                tensor_mod.run_tensor_sandbox(bad_spec)


class SnapshotDriftAuditTests(unittest.TestCase):
    def test_live_kb_is_clean_and_read_only(self) -> None:
        kb_root = REPO_ROOT / "kb"
        r1 = drift_mod.audit_kb(kb_root)
        r2 = drift_mod.audit_kb(kb_root)
        self.assertEqual(r1["report_sha256"], r2["report_sha256"])
        self.assertTrue(r1["read_only"])
        self.assertFalse(r1["network_access"])
        self.assertFalse(r1["code_execution"])
        self.assertEqual(r1["mutated_files"], [])
        self.assertFalse(r1["has_findings"], r1["findings"])
        self.assertIn("goldbach-proofs", r1["snapshots_checked"])
        self.assertIn("openai-math", r1["snapshots_checked"])

    def test_detects_commit_blob_slot_drift_and_transitive_tombstone_invalidation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            kb = Path(td) / "kb"
            shutil.copytree(REPO_ROOT / "kb", kb)

            # 1. Introduce commit drift in openai-math snapshot (simulating upstream upgrade #830).
            oai_snap_path = kb / "snapshots" / "openai-math.json"
            oai_snap = json.loads(oai_snap_path.read_text(encoding="utf-8"))
            oai_snap["commit"] = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
            oai_snap["files"][0]["blob_sha"] = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
            oai_snap_path.write_text(json.dumps(oai_snap, indent=2) + "\n", encoding="utf-8")

            # 2. Introduce slot mismatch + blob SHA pin in a lean kit meta.
            kit_meta_path = kb / "entries" / "lean_kits.d" / "v4.34.1_mathlib-d13f23b7" / "effective-abc-meta.json"
            kit_meta = json.loads(kit_meta_path.read_text(encoding="utf-8"))
            kit_meta["slot_id"] = "v4.34.1_mathlib-deadbeef"
            kit_meta["upstream_files"] = [
                {
                    "path": "lean/OAI/NumberTheory/ABC/Basic.lean",
                    "blob_sha": "cf144e7d451f9ab5c3f776253006a5a6eb203803",
                }
            ]
            kit_meta_path.write_text(json.dumps(kit_meta, indent=2) + "\n", encoding="utf-8")

            # 3. Introduce retracted tombstone superseding A -> B depends_on A -> C depends_on B.
            def _write_shard(bucket: str, name: str, obj: dict) -> None:
                p = kb / "entries" / bucket / name
                p.write_text(json.dumps(obj, indent=2) + "\n", encoding="utf-8")

            base_entry = {
                "schema_version": 1,
                "kind": "attempt",
                "status": "machine_checked",
                "supersedes": None,
                "dependency_tier": "unconditional",
                "depends_on": [],
                "dataset_split": "explore",
                "evidence_level": "numerical",
                "created_at": "2026-12-20T15:00:00Z",
                "author": "tester",
                "author_self_check": {"passed": True, "command": "test", "notes": "test"},
                "independent_review": None,
                "summary": "synthetic test shard",
                "evidence_refs": [],
            }
            _write_shard("auto_data.d", "a.json", {**base_entry, "canonical_id": "test:root-a"})
            _write_shard("auto_data.d", "b.json", {**base_entry, "canonical_id": "test:mid-b", "depends_on": ["test:root-a"]})
            _write_shard("auto_data.d", "c.json", {**base_entry, "canonical_id": "test:leaf-c", "depends_on": ["test:mid-b"]})
            _write_shard(
                "reviewed.d",
                "tombstone.json",
                {
                    **base_entry,
                    "canonical_id": "test:tomb-a",
                    "kind": "gap",
                    "status": "retracted",
                    "supersedes": "test:root-a",
                },
            )

            before_snapshot = {
                str(p.relative_to(kb)): p.read_bytes()
                for p in sorted(kb.rglob("*"))
                if p.is_file()
            }
            rep = drift_mod.audit_kb(kb)
            after_snapshot = {
                str(p.relative_to(kb)): p.read_bytes()
                for p in sorted(kb.rglob("*"))
                if p.is_file()
            }
            # Strictly read-only: zero files modified.
            self.assertEqual(before_snapshot, after_snapshot)
            self.assertTrue(rep["has_findings"])
            categories = {f["category"] for f in rep["findings"]}
            self.assertIn("upstream_commit_drift", categories)
            self.assertIn("upstream_blob_sha_drift", categories)
            self.assertIn("slot_mismatch", categories)
            self.assertIn("downstream_tombstone_invalidation", categories)

            affected = set(rep["affected_canonical_ids"])
            self.assertIn("audit:2026-12-20/openai-math-effective-abc-scope-pending", affected)
            self.assertIn("lean_kit:openai-math-effective-abc-pending", affected)
            self.assertIn("test:mid-b", affected)
            self.assertIn("test:leaf-c", affected)
            for act in rep["suggested_actions"]:
                self.assertIn("needs-review", act["labels"])
                self.assertEqual(len(act["idempotency_key"]), 16)

            md = drift_mod.render_markdown_report(rep)
            self.assertIn("needs-review", md)
            self.assertIn("test:leaf-c", md)

            proc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "kb" / "scripts" / "audit_snapshot_drift.py"), "--kb-root", str(kb), "--fail-on-drift"],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 1)

    def test_auditor_handles_malformed_files_non_dict_nan_and_missing_source_id(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            kb = Path(td) / "kb"
            shutil.copytree(REPO_ROOT / "kb", kb)

            # Malformed JSON, NaN JSON, oversized file, non-dict root, non-list files, non-string status.
            (kb / "entries" / "auto_data.d" / "bad-json.json").write_text("{broken", encoding="utf-8")
            (kb / "entries" / "auto_data.d" / "bad-nan.json").write_text('{"x": NaN}', encoding="utf-8")
            (kb / "entries" / "auto_data.d" / "bad-list.json").write_text("[1, 2, 3]", encoding="utf-8")
            (kb / "entries" / "auto_data.d" / "bad-big.json").write_bytes(b" " * (drift_mod.MAX_FILE_BYTES + 16))
            (kb / "entries" / "auto_data.d" / "bad-status.json").write_text(
                json.dumps({"canonical_id": "test:weird-status", "status": ["retracted"]}),
                encoding="utf-8",
            )
            # Snapshot without source_id (only repo) and non-list files to verify safe fallback.
            (kb / "snapshots" / "no-source-id.json").write_text(
                json.dumps({"repo": "org/no-sid", "commit": "1" * 40, "slot_id": "v4.36.0_mathlib-11111111", "files": "not-a-list"}),
                encoding="utf-8",
            )
            kit_dir = kb / "entries" / "lean_kits.d" / "v4.36.0_mathlib-11111111"
            kit_dir.mkdir(parents=True, exist_ok=True)
            (kit_dir / "nosid-meta.json").write_text(
                json.dumps({
                    "kit_name": "nosid-kit",
                    "upstream_repo": "org/no-sid",
                    "commit_sha": "2" * 40,
                    "slot_id": "v4.36.0_mathlib-11111111",
                }),
                encoding="utf-8",
            )

            rep = drift_mod.audit_kb(kb)
            self.assertTrue(rep["has_findings"])
            cats = {f["category"] for f in rep["findings"]}
            self.assertIn("malformed_kb_file", cats)
            self.assertIn("upstream_commit_drift", cats)

            # Intermediate symlink component detection check.
            fake_root = Path(td) / "sym_kb"
            fake_sub = fake_root / "entries" / "auto_data.d"
            fake_sub.mkdir(parents=True)
            fake_file = fake_sub / "x.json"
            fake_file.write_text("{}", encoding="utf-8")
            orig_is_symlink = Path.is_symlink

            def _mock_symlink(self_p: Path) -> bool:
                if self_p == fake_root / "entries":
                    return True
                return orig_is_symlink(self_p)

            from unittest.mock import patch

            with patch.object(Path, "is_symlink", _mock_symlink):
                with self.assertRaises(ValueError):
                    drift_mod._read_safe_json(fake_file, fake_root)


class Front2RunnerAdapterTests(unittest.TestCase):
    def _run_adapter(self, *extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(ADAPTER), *extra],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def test_all_three_front2_jobs_dry_run_and_deterministic_execution(self) -> None:
        examples = [
            ("front2-cegis-job.json", "front2-cegis-report.json"),
            ("front2-dual-rep-job.json", "front2-dual-rep-report.json"),
            ("front2-tensor-sandbox-job.json", "front2-tensor-sandbox-report.json"),
        ]
        with tempfile.TemporaryDirectory() as td:
            for job_name, art_name in examples:
                job_path = REPO_ROOT / "contracts" / "runner-v1" / "examples" / job_name
                self.assertEqual(self._run_adapter("--validate-job", str(job_path)).returncode, 0)

                dry_out = Path(td) / f"{job_name}.dry.json"
                pdry = self._run_adapter("--job", str(job_path), "--out", str(dry_out), "--dry-run")
                self.assertEqual(pdry.returncode, 0, pdry.stderr)
                dry_res = json.loads(dry_out.read_text(encoding="utf-8"))
                self.assertEqual(dry_res["verdict"], "not_run")
                self.assertFalse(dry_res["trusted_execution"])

                o1 = Path(td) / f"{job_name}.1.json"
                o2 = Path(td) / f"{job_name}.2.json"
                a1 = Path(td) / f"art1_{job_name}"
                a2 = Path(td) / f"art2_{job_name}"
                p1 = self._run_adapter("--job", str(job_path), "--out", str(o1), "--artifacts-dir", str(a1))
                p2 = self._run_adapter("--job", str(job_path), "--out", str(o2), "--artifacts-dir", str(a2))
                self.assertEqual(p1.returncode, 0, p1.stderr)
                self.assertEqual(p2.returncode, 0, p2.stderr)
                r1 = json.loads(o1.read_text(encoding="utf-8"))
                r2 = json.loads(o2.read_text(encoding="utf-8"))
                self.assertEqual(r1["verdict"], "passed")
                self.assertTrue(r1["trusted_execution"])
                self.assertEqual(r1["config_sha256"], r2["config_sha256"])
                self.assertEqual(r1["result_sha256"], r2["result_sha256"])
                self.assertTrue((a1 / art_name).is_file())
                self.assertEqual(self._run_adapter("--validate-result", str(o1)).returncode, 0)

    def test_front2_rejects_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bad_job = {
                "schema_version": 1,
                "job_id": "job-front2-bad-path",
                "runner_kind": "front2_cegis",
                "timeout_secs": 15,
                "resource_limits": {"max_memory_mb": 128, "max_cpus": 1, "max_output_bytes": 65536, "network": "none"},
                "params": {"track": "B", "spec_path": "../escape.json"},
            }
            jp = Path(td) / "bad.json"
            op = Path(td) / "out.json"
            jp.write_text(json.dumps(bad_job), encoding="utf-8")
            proc = self._run_adapter("--job", str(jp), "--out", str(op))
            self.assertEqual(proc.returncode, 2)
            res = json.loads(op.read_text(encoding="utf-8"))
            self.assertEqual(res["failure_class"], "invalid_input")

    def test_front2_rejects_unhashable_params_and_nan_or_oversized_spec(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            # Unhashable preset (list) and compute_tier (dict) must return clean invalid_input, not TypeError.
            for runner_kind, params in [
                ("front2_cegis", {"track": "B", "preset": ["selberg_9cell"]}),
                ("front2_tensor_sandbox", {"track": "B", "compute_tier": {"tier": "lite"}}),
            ]:
                job = {
                    "schema_version": 1,
                    "job_id": f"job-unhashable-{runner_kind}",
                    "runner_kind": runner_kind,
                    "timeout_secs": 15,
                    "resource_limits": {"max_memory_mb": 128, "max_cpus": 1, "max_output_bytes": 65536, "network": "none"},
                    "params": params,
                }
                jp = Path(td) / f"{runner_kind}.json"
                op = Path(td) / f"{runner_kind}.out.json"
                jp.write_text(json.dumps(job), encoding="utf-8")
                proc = self._run_adapter("--job", str(jp), "--out", str(op))
                self.assertEqual(proc.returncode, 2, proc.stderr)
                res = json.loads(op.read_text(encoding="utf-8"))
                self.assertEqual(res["failure_class"], "invalid_input")

            # NaN spec file inside temp repo root rejected pre-execution.
            fake_repo = Path(td) / "repo"
            fake_repo.mkdir()
            (fake_repo / "bad_nan_spec.json").write_text('{"compute_tier": "lite", "shift_h": NaN}', encoding="utf-8")
            nan_job = {
                "schema_version": 1,
                "job_id": "job-nan-spec",
                "runner_kind": "front2_tensor_sandbox",
                "timeout_secs": 15,
                "resource_limits": {"max_memory_mb": 128, "max_cpus": 1, "max_output_bytes": 65536, "network": "none"},
                "params": {"track": "B", "spec_path": "bad_nan_spec.json"},
            }
            njp = Path(td) / "nan-job.json"
            nop = Path(td) / "nan-out.json"
            njp.write_text(json.dumps(nan_job), encoding="utf-8")
            pnan = self._run_adapter("--job", str(njp), "--out", str(nop), "--repo-root", str(fake_repo))
            self.assertEqual(pnan.returncode, 2, pnan.stderr)
            nres = json.loads(nop.read_text(encoding="utf-8"))
            self.assertEqual(nres["failure_class"], "invalid_input")


if __name__ == "__main__":
    unittest.main()
