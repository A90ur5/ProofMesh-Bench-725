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
    def test_review_excludes_submitter_and_preserves_exact_replay_idempotency(self):
        with tempfile.TemporaryDirectory() as td:
            ledger = m.Ledger(Path(td) / "events.jsonl")
            bound = m.binding("t", "a", "v1", b"artifact", "alice")
            ledger.append("dispatch", "dispatch", bound)
            m.claim(ledger, event_id="claim", bound=bound, worker="bob", expires_at=100, now=10)
            m.submission(ledger, event_id="submission", bound=bound, submitter="bob",
                         request_id="q", content_sha256=bound["artifact_sha256"], receipt={}, now=10)
            receipt = dict(bound, author_id="alice", reviewer_id="bob", expires_at=99)
            with self.assertRaisesRegex(m.ContractError, "submitter"):
                m.record_review(ledger, event_id="bob-review", bound=bound, reviewer="bob",
                                accepted=True, receipt=receipt, now=10)
            receipt["reviewer_id"] = "cara"
            first = m.record_review(ledger, event_id="cara-review", bound=bound, reviewer="cara",
                                    accepted=True, receipt=receipt, now=10)
            replay = m.record_review(ledger, event_id="cara-review", bound=bound, reviewer="cara",
                                     accepted=True, receipt=receipt, now=200)
            self.assertFalse(first["replayed"])
            self.assertTrue(replay["replayed"])
            self.assertEqual(first["data"]["submission_event_id"], "submission")
            self.assertEqual(first["data"]["submitter_id"], "bob")
            with self.assertRaises(m.ContractError):
                m.record_review(ledger, event_id="different-review", bound=bound, reviewer="dana",
                                accepted=True, receipt=dict(receipt, reviewer_id="dana"), now=10)
            with self.assertRaises(m.ContractError):
                m.record_review(ledger, event_id="cara-review", bound=bound, reviewer="cara",
                                accepted=False, receipt=receipt, now=10)
            self.assertEqual(sum(e["kind"] == "review" for e in ledger.events()), 1)

    def test_active_claim_of_someone_else_cannot_substitute_for_submitter(self):
        with tempfile.TemporaryDirectory() as td:
            ledger = m.Ledger(Path(td) / "events.jsonl")
            bound = m.binding("t", "a", "v1", b"artifact", "alice")
            ledger.append("dispatch", "dispatch", bound)
            m.claim(ledger, event_id="bob-claim", bound=bound, worker="bob", expires_at=15, now=10)
            m.submission(ledger, event_id="submission", bound=bound, submitter="bob", request_id="q",
                         content_sha256=bound["artifact_sha256"], receipt={}, now=10)
            m.claim(ledger, event_id="cara-claim", bound=bound, worker="cara", expires_at=100, now=10)
            receipt = dict(bound, author_id="alice", reviewer_id="dana", expires_at=99)
            with self.assertRaisesRegex(m.ContractError, "submitter claim lease"):
                m.record_review(ledger, event_id="review", bound=bound, reviewer="dana",
                                accepted=True, receipt=receipt, now=20)

    def test_review_rejects_ambiguous_submissions_and_tampered_ledger(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "events.jsonl"
            ledger = m.Ledger(path)
            bound = m.binding("t", "a", "v1", b"artifact", "alice")
            ledger.append("dispatch", "dispatch", bound)
            m.claim(ledger, event_id="claim", bound=bound, worker="bob", expires_at=100, now=10)
            m.submission(ledger, event_id="submission-1", bound=bound, submitter="bob", request_id="submission-1",
                         content_sha256=bound["artifact_sha256"], receipt={}, now=10)
            changed_bound = m.binding("t", "a", "v1", b"different artifact", "alice")
            ledger.append("submission-2", "submission", changed_bound,
                          {"submitter_id":"bob", "request_id":"submission-2",
                           "content_sha256":changed_bound["artifact_sha256"], "receipt":{}})
            receipt = dict(bound, author_id="alice", reviewer_id="cara", expires_at=99)
            with self.assertRaisesRegex(m.ContractError, "exactly one submission"):
                m.record_review(ledger, event_id="review", bound=bound, reviewer="cara",
                                accepted=True, receipt=receipt, now=10)
            raw = path.read_text(encoding="utf-8").replace('"worker_id":"bob"', '"worker_id":"cara"')
            path.write_text(raw, encoding="utf-8")
            with self.assertRaisesRegex(m.ContractError, "digest mismatch"):
                ledger.events()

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
