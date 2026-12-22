from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from research.atg_k10_d9 import check


class TestFormalGoalLeafGate(unittest.TestCase):
    def _run_gate(self, test_case: unittest.TestCase) -> dict:
        suite = unittest.TestSuite([test_case])
        with mock.patch.object(check.importlib, "import_module"), \
             mock.patch.object(check.unittest.defaultTestLoader, "loadTestsFromName", return_value=suite):
            return check._formal_goal_leaf_gate()

    def test_single_skip_is_skip_and_keeps_reason(self) -> None:
        class Skipped(unittest.TestCase):
            def runTest(self):
                self.skipTest("M3 unavailable in this checkout")
        result = self._run_gate(Skipped())
        self.assertEqual(result["status"], "skip")
        self.assertIn("M3 unavailable", result["reason"])
        self.assertEqual(result["skipped"][0]["reason"], "M3 unavailable in this checkout")

    def test_set_up_class_error_is_failure_even_when_tests_run_is_zero(self) -> None:
        class SetupError(unittest.TestCase):
            @classmethod
            def setUpClass(cls):
                raise RuntimeError("setup failed")
            def runTest(self):
                pass
        result = self._run_gate(SetupError())
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["tests_run"], 0)
        self.assertEqual(result["failures"], 1)

    def test_failure_takes_priority_over_sibling_skip(self) -> None:
        class Mixed(unittest.TestCase):
            def test_failure(self):
                self.fail("assertion failed")
            @unittest.skip("optional dependency missing")
            def test_skip(self):
                pass
        suite = unittest.TestSuite([Mixed("test_failure"), Mixed("test_skip")])
        result = self._run_gate(suite)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failures"], 1)
        self.assertEqual(len(result["skipped"]), 1)

    def test_expected_failure_is_not_passed(self) -> None:
        class ExpectedFailure(unittest.TestCase):
            @unittest.expectedFailure
            def runTest(self):
                self.fail("still failing")
        result = self._run_gate(ExpectedFailure())
        self.assertEqual(result["status"], "failed")
        self.assertEqual(len(result["expected_failures"]), 1)

    def test_unexpected_success_is_not_passed(self) -> None:
        class UnexpectedSuccess(unittest.TestCase):
            @unittest.expectedFailure
            def runTest(self):
                pass
        result = self._run_gate(UnexpectedSuccess())
        self.assertEqual(result["status"], "failed")
        self.assertEqual(len(result["unexpected_successes"]), 1)

    def test_failure_is_reported_and_cli_returns_nonzero_after_writing_receipt(self) -> None:
        class Failing(unittest.TestCase):
            def runTest(self):
                self.fail("regression reproduced")
        result = self._run_gate(Failing())
        self.assertEqual(result["status"], "failed")
        receipt = {"m3": {"target_rewrite_negative": {
            "formal_m3_handoff_regression": result}}}
        with TemporaryDirectory() as td, mock.patch.object(check, "build_receipt", return_value=receipt):
            out = Path(td) / "receipt.json"
            self.assertEqual(check.main(["--out", str(out)]), 1)
            self.assertEqual(json.loads(out.read_text(encoding="utf-8")), receipt)


if __name__ == "__main__":
    unittest.main()
