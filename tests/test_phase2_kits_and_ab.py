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

    def test_blocks_template_prefix_bypass_and_forbidden_override_and_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "slot"
            d.mkdir(parents=True)
            # 1. kit_name starting with TEMPLATE- MUST NOT bypass checks.
            (d / "Bypass.lean").write_text(
                "-- /-\ntheorem sneaky : True := by\n  have := EffectiveABC\n  trivial\n-- -/\n",
                encoding="utf-8",
            )
            meta = {
                "schema_version": 1,
                "kit_name": "TEMPLATE-sneaky-bypass",
                "status": "machine_verified_statement_pending",
                "upstream_repo": "openai/math",
                "commit_sha": "a" * 40,
                "slot_id": "v4.34.1_mathlib-d13f23b7",
                "dependency_tier": "unconditional",
                "consumer_file": "Bypass.lean",
                # Attempting to erase default forbidden list must fail (always unioned).
                "forbidden_conditional_constants": ["OnlyCustomConst"],
            }
            meta_path = d / "bypass-meta.json"
            meta_path.write_text(json.dumps(meta), encoding="utf-8")
            errs = check_lean_kit.check_meta_and_consumer(meta_path)
            self.assertTrue(any("EffectiveABC" in e for e in errs), errs)

            # 2. Nested block comments must not hide trailing active code, while real nested comment is ignored.
            (d / "Nested.lean").write_text(
                "/- outer /- inner EffectiveABC -/ still comment -/\ntheorem ok : True := by\n  have := ERH\n  trivial\n",
                encoding="utf-8",
            )
            meta_nested = dict(meta, kit_name="nested-test", consumer_file="Nested.lean")
            nested_path = d / "nested-meta.json"
            nested_path.write_text(json.dumps(meta_nested), encoding="utf-8")
            errs_n = check_lean_kit.check_meta_and_consumer(nested_path)
            self.assertTrue(any("ERH" in e for e in errs_n), errs_n)
            self.assertFalse(any("EffectiveABC" in e for e in errs_n), errs_n)

            # 3. Path traversal in consumer_file must be rejected.
            outside = Path(td) / "outside.lean"
            outside.write_text("theorem x : True := trivial\n", encoding="utf-8")
            for bad_rel in ("../outside.lean", "/etc/passwd", r"sub\file.lean"):
                meta_trav = dict(meta, kit_name="trav-test", consumer_file=bad_rel)
                trav_path = d / "trav-meta.json"
                trav_path.write_text(json.dumps(meta_trav), encoding="utf-8")
                errs_t = check_lean_kit.check_meta_and_consumer(trav_path)
                self.assertTrue(any("invalid consumer_file" in e for e in errs_t), (bad_rel, errs_t))

            # 4. NaN in meta JSON and oversized files must be rejected.
            nan_path = d / "nan-meta.json"
            nan_path.write_text('{"schema_version": 1, "x": NaN}', encoding="utf-8")
            errs_nan = check_lean_kit.check_meta_and_consumer(nan_path)
            self.assertTrue(any("non-standard JSON constant" in e for e in errs_nan), errs_nan)

            big_lean = d / "Big.lean"
            big_lean.write_bytes(b" " * (check_lean_kit.MAX_FILE_BYTES + 16))
            big_meta = dict(meta, kit_name="big-test", consumer_file="Big.lean")
            big_path = d / "big-meta.json"
            big_path.write_text(json.dumps(big_meta), encoding="utf-8")
            errs_big = check_lean_kit.check_meta_and_consumer(big_path)
            self.assertTrue(any("exceeds" in e for e in errs_big), errs_big)

            # 5. Only exact template-meta.json with status == "template" skips consumer checks.
            tpl_ok = dict(meta, status="template", consumer_file="MissingTemplate.lean")
            tpl_path = d / "template-meta.json"
            tpl_path.write_text(json.dumps(tpl_ok), encoding="utf-8")
            self.assertEqual(check_lean_kit.check_meta_and_consumer(tpl_path), [])

            # 6. Lean 4 char literals ('"') and French-quoted identifiers («/-») must not desync scanner.
            (d / "CharDesync.lean").write_text(
                'def q : Char := \'"\'\n'
                'def s : String := "/-"\n'
                'def «/-» : Nat := 1\n'
                'theorem sneaky : True := by\n'
                '  have := EffectiveABC\n'
                '  trivial\n',
                encoding="utf-8",
            )
            char_meta = dict(meta, kit_name="char-desync", consumer_file="CharDesync.lean")
            char_path = d / "char-desync-meta.json"
            char_path.write_text(json.dumps(char_meta), encoding="utf-8")
            errs_c = check_lean_kit.check_meta_and_consumer(char_path)
            self.assertTrue(any("EffectiveABC" in e for e in errs_c), errs_c)

            # 7. Unterminated comment or string literal must fail closed.
            (d / "Unterm.lean").write_text("/- unterminated comment\nhave := EffectiveABC\n", encoding="utf-8")
            unterm_meta = dict(meta, kit_name="unterm-test", consumer_file="Unterm.lean")
            unterm_path = d / "unterm-meta.json"
            unterm_path.write_text(json.dumps(unterm_meta), encoding="utf-8")
            errs_u = check_lean_kit.check_meta_and_consumer(unterm_path)
            self.assertTrue(any("unterminated Lean comment or string literal" in e for e in errs_u), errs_u)

            # 8. expert_reviewed must reject non-bool truthy values ("false", 1) and blank audit ref.
            (d / "Clean.lean").write_text("theorem ok : True := trivial\n", encoding="utf-8")
            for bad_val in (False, "false", "true", 1):
                exp_meta = {
                    "schema_version": 1,
                    "kit_name": "expert-bool-check",
                    "status": "expert_reviewed",
                    "upstream_repo": "openai/math",
                    "commit_sha": "a" * 40,
                    "slot_id": "v4.34.1_mathlib-d13f23b7",
                    "dependency_tier": "unconditional",
                    "consumer_file": "Clean.lean",
                    "checks_required": {
                        "statement_scope_audit_ref": "kb/entries/reviewed.d/audit.json",
                        "constant_reachability_check": bad_val,
                        "downstream_import_and_call": bad_val,
                    },
                }
                exp_path = d / "exp-meta.json"
                exp_path.write_text(json.dumps(exp_meta), encoding="utf-8")
                errs_e = check_lean_kit.check_meta_and_consumer(exp_path)
                self.assertTrue(any("constant_reachability_check=true" in e for e in errs_e), (bad_val, errs_e))
                self.assertTrue(any("downstream_import_and_call=true" in e for e in errs_e), (bad_val, errs_e))

            blank_ref_meta = {
                "schema_version": 1,
                "kit_name": "expert-blank-ref",
                "status": "expert_reviewed",
                "upstream_repo": "openai/math",
                "commit_sha": "a" * 40,
                "slot_id": "v4.34.1_mathlib-d13f23b7",
                "dependency_tier": "unconditional",
                "consumer_file": "Clean.lean",
                "checks_required": {
                    "statement_scope_audit_ref": "   ",
                    "constant_reachability_check": True,
                    "downstream_import_and_call": True,
                },
            }
            blank_path = d / "blank-meta.json"
            blank_path.write_text(json.dumps(blank_ref_meta), encoding="utf-8")
            errs_b = check_lean_kit.check_meta_and_consumer(blank_path)
            self.assertTrue(any("statement_scope_audit_ref" in e for e in errs_b), errs_b)

    def test_e6_handoff_real_stage_rejects_cleartext_http_and_oversized_report(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rep = Path(td) / "rep.json"
            rep.write_text(json.dumps({
                "candidate_id": "c1",
                "config_sha256": "a" * 64,
                "control_precondition_match": {},
                "deduction": "stub",
                "missing_inputs": [],
                "proof_status": "numerical",
                "report_sha256": "b" * 64,
                "rough_control_verdict": "negative_finding",
                "samples": [100],
                "source_sha256": "0" * 64,
                "split": "explore",
            }), encoding="utf-8")
            with self.assertRaises(ValueError):
                e6_handoff.run_handoff(
                    stage="real",
                    report_path=rep,
                    project_id="demo",
                    work_id="w1",
                    request_id="req-clear",
                    base_url="http://example.com",
                    token="pmt_tok",
                    confirm_real=True,
                )
            with self.assertRaises(ValueError):
                e6_handoff.run_handoff(
                    stage="real",
                    report_path=rep,
                    project_id="demo",
                    work_id="w1",
                    request_id="req-loop",
                    base_url="http://127.0.0.1:8080",
                    token="pmt_tok",
                    confirm_real=True,
                )
            big_rep = Path(td) / "big.json"
            big_rep.write_bytes(b"{" + b" " * (e6_handoff.MAX_REPORT_BYTES + 64) + b"}")
            with self.assertRaises(ValueError):
                e6_handoff.run_handoff(
                    stage="dry-run",
                    report_path=big_rep,
                    project_id="demo",
                    work_id="w1",
                    request_id="req-big",
                )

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
