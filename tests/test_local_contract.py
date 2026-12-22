import importlib.util
import tempfile
import unittest
from unittest.mock import patch
import subprocess
from pathlib import Path

MOD = Path(__file__).resolve().parents[1] / "contracts/pm-bridge/local_contract.py"
spec = importlib.util.spec_from_file_location("local_contract", MOD)
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)

class LocalContractTests(unittest.TestCase):
    def test_axiom_parser_requires_complete_single_line_brackets(self):
        cases = [
            ("'smoke_true' depends on axioms: [propext, Classical.choice]", "kernel_checked", ["propext", "Classical.choice"]),
            ("'smoke_true' does not depend on any axioms", "kernel_checked", []),
            ("'smoke_true' depends on axioms: [propext, Classical.choice", "unverified", None),
            ("'smoke_true' depends on axioms: [propext,\n Classical.choice]", "unverified", None),
            ("'smoke_true' depends on axioms: [propext] trailing", "unverified", None),
        ]
        for output, expected_status, expected_axioms in cases:
            with self.subTest(output=output):
                proc = subprocess.CompletedProcess(["lean"], 0, output + "\n", "")
                with patch.object(m.subprocess, "run", return_value=proc):
                    result = m.lean_check("theorem smoke_true : True := trivial")
                self.assertEqual(result["status"], expected_status)
                self.assertEqual(result["axioms"], expected_axioms)

    def test_replay_binding_review_and_dedup(self):
        with tempfile.TemporaryDirectory() as td:
            ledger = m.Ledger(Path(td) / "events.jsonl")
            bound = m.binding("t", "a", "v1", b"fixed artifact", "alice")
            first = ledger.append("dispatch-1", "dispatch", bound)
            self.assertFalse(first["replayed"])
            self.assertTrue(ledger.append("dispatch-1", "dispatch", bound)["replayed"])
            m.claim(ledger, event_id="claim-1", bound=bound, worker="node", expires_at=100, now=10)
            receipt = {"r": "ok"}
            m.submission(ledger, event_id="submit-1", bound=bound, submitter="node", request_id="q", content_sha256=bound["artifact_sha256"], receipt=receipt, now=10)
            m.readback(ledger, event_id="submit-1", bound=bound, request_id="q", content_sha256=bound["artifact_sha256"], receipt=receipt)
            with self.assertRaises(m.ContractError): m.readback(ledger, event_id="submit-1", bound=dict(bound, task_id="wrong"), request_id="q", content_sha256=bound["artifact_sha256"], receipt=receipt)
            with self.assertRaises(m.ContractError): m.readback(ledger, event_id="submit-1", bound=bound, request_id="wrong", content_sha256=bound["artifact_sha256"], receipt=receipt)
            with self.assertRaises(m.ContractError): ledger.append("dispatch-1", "claim", bound)
            receipt = dict(bound, reviewer_id="bob", author_id="alice", expires_at=99)
            with self.assertRaises(m.ContractError): m.record_review(ledger, event_id="r0", bound=bound, reviewer="alice", accepted=True, receipt=receipt, now=10)
            wrong = dict(receipt, attempt_id="other")
            with self.assertRaises(m.ContractError): m.record_review(ledger, event_id="r1", bound=bound, reviewer="bob", accepted=True, receipt=wrong)
            with self.assertRaises(m.ContractError): m.claim(ledger, event_id="c0", bound=bound, worker="node", expires_at=9, now=10)
            with self.assertRaises(m.ContractError): m.validate_receipt(bound, dict(receipt, expires_at=9), now=10)
            m.record_review(ledger, event_id="r2", bound=bound, reviewer="bob", accepted=True, receipt=receipt, now=10)
            with self.assertRaises(m.ContractError): m.record_review(ledger, event_id="r3", bound=bound, reviewer="cara", accepted=True, receipt=dict(receipt, reviewer_id="cara"), now=10)
            self.assertEqual(len(ledger.events()), 5)

    def test_stage_states_never_conflate(self):
        s = m.stages(exploration="report", accepted=None, kernel={"status":"unverified"}, axioms=["fake"])
        self.assertEqual((s["human_acceptance"], s["lean_kernel"], s["axiom_check"]), (None, "unverified", "unverified"))
        fake_kernel = {"status":"kernel_checked", "axioms":["Surprise.ax"]}
        self.assertEqual(m.stages(exploration="report", accepted=True, kernel=fake_kernel, axioms=["Surprise.ax"])["axiom_check"], "unverified")
        self.assertEqual(m.stages(exploration="report", accepted=True, kernel={"status":"kernel_checked"}, axioms=[])["axiom_check"], "unverified")
        with self.assertRaises(m.ContractError): m.validate_receipt({"task_id":"t","attempt_id":"a","source_version":"v","artifact_sha256":"x"}, {"task_id":"t","attempt_id":"a","source_version":"v","artifact_sha256":"x"})

if __name__ == "__main__": unittest.main()
