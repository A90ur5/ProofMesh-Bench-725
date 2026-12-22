import copy
import unittest

from research.three_arm_replay import replay, validate, sha, paired, summarize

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
        with self.assertRaisesRegex(ValueError, "deterministic reconstruction"):
            over["report_sha256"] = sha(
                {key: value for key, value in over.items() if key != "report_sha256"}
            )
            validate(over)
        missing = copy.deepcopy(report)
        del missing["arms"]["B"]["rows"][0]["tokens"]
        missing["report_sha256"] = sha(
            {key: value for key, value in missing.items() if key != "report_sha256"}
        )
        with self.assertRaisesRegex(ValueError, "deterministic reconstruction"):
            validate(missing)
        changed = copy.deepcopy(report)
        changed["arms"]["C"]["rows"].pop()
        with self.assertRaises(ValueError): validate(changed)
        none = {"rows":[{"case_id":"x","outcome":"unmeasurable","valid_solution":False}]}
        self.assertIsNone(paired(none, none)["difference"])
        zero = summarize([{"outcome":"wrong","valid_solution":False,"error_accepted":False}], 10, 12)
        self.assertEqual(zero["valid_solution"], 0)
        self.assertEqual(zero["success_rate"], 0.0)

if __name__ == "__main__":
    unittest.main()
