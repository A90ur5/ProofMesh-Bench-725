import copy
import contextlib
import io
import unittest
from unittest.mock import patch

from research.three_arm_replay import CONFIG, DEFAULT_INPUT_DIR, load_inputs, _validate_input_shapes, _build_report, replay, validate, main, sha, paired, summarize, outcome, validate_budgets

class ThreeArmReplayTests(unittest.TestCase):
    def test_frozen_replay_and_three_groups(self):
        report = replay()
        self.assertEqual(set(report["arms"]), set("ABC"))
        self.assertTrue(validate(report)["valid"])
        self.assertEqual(report["status"], "synthetic_offline_only")
        self.assertEqual(report["arms"]["A"]["summary"]["error_accepted"], 2)
        self.assertEqual(report["arms"]["C"]["summary"]["error_accepted"], 2)
        self.assertTrue(all("materials_sha256" in row["reference"] for row in report["arms"]["C"]["rows"]))
        if report["receipt_check"]["available"]:
            self.assertEqual(report["receipt_check"]["measurement_status"], "not_measured")

    def test_recomputed_tampering_is_rejected(self):
        report = replay()
        changed = copy.deepcopy(report)
        changed["arms"]["A"]["rows"][2]["outcome"] = "valid_solution"
        changed["report_sha256"] = sha(
            {key: value for key, value in changed.items() if key != "report_sha256"}
        )
        with self.assertRaisesRegex(ValueError, "deterministic reconstruction"):
            validate(changed)
        nested = replay()
        nested["config"]["arms"]["C"] = "725 unavailable"
        nested["report_sha256"] = sha(
            {key: value for key, value in nested.items() if key != "report_sha256"}
        )
        with self.assertRaisesRegex(ValueError, "frozen config"):
            validate(nested)
        self.assertTrue(validate(replay())["valid"])

    def test_budget_usage_case_and_zero_success(self):
        report = replay()
        over = copy.deepcopy(report)
        over["arms"]["A"]["total_tokens"] = 9999
        with self.assertRaisesRegex(ValueError, "reported usage totals"):
            over["report_sha256"] = sha(
                {key: value for key, value in over.items() if key != "report_sha256"}
            )
            validate(over)
        missing = copy.deepcopy(report)
        del missing["arms"]["B"]["rows"][0]["tokens"]
        missing["report_sha256"] = sha(
            {key: value for key, value in missing.items() if key != "report_sha256"}
        )
        with self.assertRaisesRegex(ValueError, "missing or invalid usage"):
            validate(missing)
        changed = copy.deepcopy(report)
        changed["arms"]["C"]["rows"].pop()
        with self.assertRaises(ValueError): validate(changed)
        none = {"rows":[{"case_id":"x","outcome":"unmeasurable","valid_solution":False}]}
        self.assertIsNone(paired(none, none)["difference"])
        zero = summarize([{"outcome":"wrong","valid_solution":False,"error_accepted":False}], 10, 12)
        self.assertEqual(zero["valid_solution"], 0)
        self.assertEqual(zero["success_rate"], 0.0)

    def test_outcome_labels_and_error_denominator(self):
        self.assertEqual(outcome("unsolvable", "reject"), "valid_solution")
        self.assertEqual(outcome("solvable", "reject"), "wrong_rejection")
        self.assertEqual(outcome("unsolvable", "error"), "error")
        for truth, answer in (("x", "solve"), ("solvable", "garbage"), ("unsolvable", "unknown")):
            with self.assertRaisesRegex(ValueError, "illegal"):
                outcome(truth, answer)
        stats = summarize([
            {"outcome":"error", "valid_solution":False, "error_accepted":False},
            {"outcome":"valid_solution", "valid_solution":True, "error_accepted":False},
            {"outcome":"unmeasurable", "valid_solution":False, "error_accepted":False},
        ], 5, 9)
        self.assertEqual(stats["success_rate"], 0.5)
        self.assertEqual(stats["unmeasurable"], 1)
        self.assertEqual(stats["error"], 1)

    def test_budget_checker_boundaries_and_recomputed_totals(self):
        cfg = {"per_case_token_cap":10, "per_case_time_cap_ms":20,
               "total_arm_token_cap":15, "total_arm_time_cap_ms":30}
        arms = {"A":{"rows":[
            {"case_id":"x", "tokens":10, "duration_ms":20,"scheduler_retry_tokens":0,"review_ms":0},
            {"case_id":"y", "tokens":5, "duration_ms":10,"scheduler_retry_tokens":0,"review_ms":0}],
            "total_tokens":15, "total_duration_ms":30}}
        self.assertTrue(validate_budgets(cfg, arms))
        for key, value in (("per_case_token_cap", 9), ("per_case_time_cap_ms", 19),
                           ("total_arm_token_cap", 14), ("total_arm_time_cap_ms", 29)):
            over_cfg = dict(cfg, **{key:value})
            with self.assertRaisesRegex(ValueError, "budget exceeded"):
                validate_budgets(over_cfg, arms)
        inconsistent = copy.deepcopy(arms)
        inconsistent["A"]["total_tokens"] = 14
        with self.assertRaisesRegex(ValueError, "row sums"):
            validate_budgets(cfg, inconsistent)
        missing_usage = copy.deepcopy(arms)
        del missing_usage["A"]["rows"][0]["tokens"]
        del missing_usage["A"]["rows"][0]["duration_ms"]
        missing_usage["A"]["rows"][0]["outcome"] = "unmeasurable"
        missing_usage["A"]["total_tokens"] = 5
        missing_usage["A"]["total_duration_ms"] = 10
        invalid_missing = copy.deepcopy(arms)
        del invalid_missing["A"]["rows"][0]["duration_ms"]
        with self.assertRaisesRegex(ValueError, "missing or invalid usage"):
            validate_budgets(cfg, invalid_missing)
        with self.assertRaisesRegex(ValueError, "missing or invalid usage"):
            validate_budgets(cfg, missing_usage)

    def test_replay_rejects_all_four_tightened_caps(self):
        report = replay()
        for key in ("per_case_token_cap", "per_case_time_cap_ms",
                    "total_arm_token_cap", "total_arm_time_cap_ms"):
            with self.subTest(cap=key), patch.dict(CONFIG, {key:1}):
                with self.assertRaisesRegex(ValueError, "budget exceeded"):
                    replay()
                changed = copy.deepcopy(report)
                changed["config"][key] = 1
                changed["report_sha256"] = sha(
                    {name:value for name,value in changed.items() if name != "report_sha256"}
                )
                with self.assertRaisesRegex(ValueError, "budget exceeded"):
                    validate(changed)

    def test_labels_are_separate_from_outputs_and_empty_material_has_no_gain(self):
        inputs = load_inputs()
        baseline = _build_report(inputs)
        shuffled = copy.deepcopy(inputs)
        shuffled["labels"].reverse()
        rerun = _build_report(shuffled)
        for arm in "ABC":
            self.assertEqual([x["answer"] for x in baseline["arms"][arm]["rows"]],
                             [x["answer"] for x in rerun["arms"][arm]["rows"]])
        changed_labels = copy.deepcopy(inputs)
        changed_labels["labels"] = [dict(x) for x in changed_labels["labels"]]
        changed_labels["labels"] = [dict(x, truth="unsolvable") if x["case_id"] == "case-01" else x
                                     for x in changed_labels["labels"]]
        changed_truth = _build_report(changed_labels)
        for arm in "ABC":
            self.assertEqual([x["answer"] for x in baseline["arms"][arm]["rows"]],
                             [x["answer"] for x in changed_truth["arms"][arm]["rows"]])
            self.assertNotEqual(baseline["arms"][arm]["summary"]["valid_solution"],
                                changed_truth["arms"][arm]["summary"]["valid_solution"])
        empty = copy.deepcopy(inputs)
        empty["materials"]["records"] = []
        no_retrieval = _build_report(empty)
        self.assertEqual([x["answer"] for x in no_retrieval["arms"]["C"]["rows"]],
                         [x["answer"] for x in baseline["arms"]["C"]["rows"]])
        self.assertEqual(no_retrieval["arms"]["C"]["summary"]["valid_solution"], 0)
        self.assertEqual(no_retrieval["arms"]["C"]["summary"]["unmeasurable"], 8)
        self.assertEqual(no_retrieval["arms"]["C"]["total_tokens"], baseline["arms"]["C"]["total_tokens"])
        self.assertIsNone(no_retrieval["paired"]["A_vs_C"]["difference"])
        self.assertEqual(no_retrieval["paired"]["A_vs_C"]["paired_n"], 0)
        invalid = copy.deepcopy(empty)
        next(row for row in invalid["outputs"] if row["arm"] == "C")["answer"] = "unknown"
        with self.assertRaisesRegex(ValueError, "illegal answer label"):
            _build_report(invalid)

    def test_input_sets_allowlist_and_bundle_digest_are_strict(self):
        inputs = load_inputs()
        duplicate = copy.deepcopy(inputs)
        duplicate["outputs"].append(copy.deepcopy(duplicate["outputs"][0]))
        with self.assertRaisesRegex(ValueError, "output case/arm keys"):
            _validate_input_shapes(duplicate)
        extra = copy.deepcopy(inputs)
        extra["outputs"][0]["case_id"] = "case-99"
        with self.assertRaisesRegex(ValueError, "output case/arm keys"):
            _validate_input_shapes(extra)
        mismatched = copy.deepcopy(inputs)
        mismatched["labels"].pop()
        with self.assertRaisesRegex(ValueError, "sets must match"):
            _validate_input_shapes(mismatched)
        answer_in_material = copy.deepcopy(inputs)
        answer_in_material["materials"]["records"][0]["answer"] = "solve"
        with self.assertRaisesRegex(ValueError, "answer-free"):
            _validate_input_shapes(answer_in_material)
        for key, value in (("ref_id", None), ("ref_id", "  "), ("text", None), ("text", " \n ")):
            invalid_material = copy.deepcopy(inputs)
            invalid_material["materials"]["records"][0][key] = value
            with self.assertRaisesRegex(ValueError, "answer-free"):
                _validate_input_shapes(invalid_material)
        invalid_citation = copy.deepcopy(inputs)
        invalid_citation["outputs"][2]["citation"] = None
        with self.assertRaisesRegex(ValueError, "C citation"):
            _validate_input_shapes(invalid_citation)
        missing_overhead = copy.deepcopy(inputs)
        del missing_overhead["outputs"][0]["scheduler_retry_tokens"]
        with self.assertRaisesRegex(ValueError, "invalid output fields"):
            _validate_input_shapes(missing_overhead)
        excessive_overhead = copy.deepcopy(inputs)
        excessive_overhead["outputs"][0]["scheduler_retry_tokens"] = excessive_overhead["outputs"][0]["tokens"] + 1
        with self.assertRaisesRegex(ValueError, "overhead cannot exceed"):
            _validate_input_shapes(excessive_overhead)
        for path in DEFAULT_INPUT_DIR.glob("*.json"):
            self.assertNotIn(b"\r", path.read_bytes(), str(path))

    def test_external_fixture_digest_and_output_tampering_rejected(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "fixture"
            import shutil
            shutil.copytree(DEFAULT_INPUT_DIR, target)
            expected = load_inputs(target)["manifest"]
            trusted_manifest_sha = __import__('hashlib').sha256((target / "manifest.json").read_bytes()).hexdigest()
            original = replay(target, trusted_manifest_sha)
            output_capture = io.StringIO()
            with contextlib.redirect_stdout(output_capture):
                self.assertEqual(main(["run", "--inputs", str(target), "--expected-manifest-sha256", trusted_manifest_sha,
                                       "--out", str(Path(tmp) / "external-report.json")]), 0)
                self.assertEqual(main(["verify", str(Path(tmp) / "external-report.json"), "--inputs", str(target),
                                       "--expected-manifest-sha256", trusted_manifest_sha]), 0)
            output_path = target / "outputs.json"
            output_path.write_text(output_path.read_text(encoding="utf-8").replace('"answer": "solve"', '"answer": "reject"', 1), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "input digest mismatch"):
                replay(target)
            import json, hashlib
            files = {name:hashlib.sha256((target/name).read_bytes()).hexdigest() for name in expected["files"]}
            bundle = hashlib.sha256(json.dumps(files,sort_keys=True,separators=(",", ":")).encode()).hexdigest()
            manifest = {"schema":expected["schema"],"files":files,"bundle_sha256":bundle}
            raw = (json.dumps(manifest,sort_keys=True,indent=2)+'\n').encode()
            (target/"manifest.json").write_bytes(raw)
            (target/"fixture.sha256").write_text(hashlib.sha256(raw).hexdigest()+"  manifest.json\n",encoding="ascii")
            with self.assertRaisesRegex(ValueError, "caller expected manifest digest mismatch"):
                replay(target, trusted_manifest_sha)
            self.assertTrue(validate(original))

if __name__ == "__main__":
    unittest.main()
