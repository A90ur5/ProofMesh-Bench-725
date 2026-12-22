import copy
import unittest
from unittest.mock import patch

from research.three_arm_replay import CONFIG, replay, validate, sha, paired, summarize, outcome, validate_budgets

class ThreeArmReplayTests(unittest.TestCase):
    def test_frozen_replay_and_three_groups(self):
        report = replay()
        self.assertEqual(set(report["arms"]), set("ABC"))
        self.assertTrue(validate(report)["valid"])
        self.assertEqual(report["status"], "synthetic_offline_only")
        self.assertEqual(report["arms"]["A"]["summary"]["error_accepted"], 1)
        self.assertEqual(report["arms"]["C"]["summary"]["error_accepted"], 0)
        self.assertTrue(all("725_card" in row for row in report["arms"]["C"]["rows"]))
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
            {"case_id":"x", "tokens":10, "duration_ms":20},
            {"case_id":"y", "tokens":5, "duration_ms":10}],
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

if __name__ == "__main__":
    unittest.main()
