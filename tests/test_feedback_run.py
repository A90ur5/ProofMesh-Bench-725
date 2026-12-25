import json
import time
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from research.feedback_run import _candidate_id, run


class TestFeedbackRun(unittest.TestCase):
    def test_replay_feedback_rejects_first_and_changes_candidate(self):
        spec = {"goal":"G", "available_facts":["A","B"], "nodes":[
            {"node_id":"a","premises":["A"],"conclusion":"G","relation":"implication"},
            {"node_id":"b","premises":["B"],"conclusion":"G","relation":"implication"}]}
        with tempfile.TemporaryDirectory() as td:
            receipt=run(spec,Path(td),seed=37)
            self.assertEqual(receipt["status"],"complete")
            self.assertEqual([r["verdict"] for r in receipt["rounds"]],["rejected","accepted"])
            self.assertNotEqual(receipt["rounds"][0]["candidate_id"],receipt["rounds"][1]["candidate_id"])
            self.assertEqual(run(spec,Path(td),seed=37),receipt)
            self.assertEqual(receipt["rounds"][1]["parent_id"],receipt["rounds"][0]["candidate_id"])

    def test_same_seed_no_feedback_control(self):
        spec = {"goal":"G", "available_facts":["A","B"], "nodes":[
            {"node_id":"a","premises":["A"],"conclusion":"G"},
            {"node_id":"b","premises":["B"],"conclusion":"G"}]}
        with tempfile.TemporaryDirectory() as td:
            with_feedback=run(spec,Path(td)/"feedback",seed=9)
            control=run(spec,Path(td)/"control",seed=9,feedback=False)
            self.assertEqual(with_feedback["seed"],control["seed"])
            self.assertNotEqual(with_feedback["rounds"][1]["candidate_id"],control["rounds"][0]["candidate_id"])
            self.assertEqual(control["rounds"][0]["verdict"],"unreviewed")
            self.assertEqual(control["rounds"][1]["status"],"duplicate_candidate")
            self.assertFalse(control["rounds"][1]["counts_as_new_result"])

    def test_no_feedback_rejects_explicit_receipts(self):
        spec={"goal":"G","available_facts":["A"],"nodes":[{"node_id":"a","premises":["A"],"conclusion":"G"}]}
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(ValueError,"no-feedback control"):
                run(spec,Path(td),feedback=False,feedback_receipts=[{"receipt_id":"r","verdict":"accepted"}])

    def test_receipt_fields_are_strictly_validated(self):
        spec={"goal":"G","available_facts":["A"],"nodes":[{"node_id":"a","premises":["A"],"conclusion":"G"}]}
        invalid=[
            {"receipt_id":"x","verdict":"maybe","candidate_id":"c"},
            {"receipt_id":"","verdict":"accepted","candidate_id":"c"},
            {"receipt_id":"x","verdict":"accepted"},
        ]
        for receipt in invalid:
            with tempfile.TemporaryDirectory() as td, self.subTest(receipt=receipt):
                with self.assertRaises(ValueError):
                    run(spec,Path(td),feedback_receipts=[receipt])
        with tempfile.TemporaryDirectory() as td:
            bad=run(spec,Path(td),feedback_receipts=[
                {"receipt_id":"r","verdict":"accepted","candidate_id":"wrong-route"}])
            self.assertEqual(bad["status"],"invalid_receipt")
            self.assertEqual(run(spec,Path(td),feedback_receipts=[
                {"receipt_id":"r","verdict":"accepted","candidate_id":"wrong-route"}]),bad)

    def test_timeout_is_terminal_and_run_metadata_is_logged(self):
        spec={"goal":"G","nodes":[]}
        with tempfile.TemporaryDirectory() as td:
            result=run(spec,Path(td),max_seconds=0,backend="offline")
            self.assertEqual(result["status"],"timeout")
            self.assertEqual(run(spec,Path(td),max_seconds=0,backend="offline"),result)
            self.assertEqual(result["goal"],"G")
            self.assertEqual(result["backend"],"offline")
            events=(Path(td)/"events.jsonl").read_text(encoding="utf-8")
            self.assertEqual(events,"")

    def test_zero_deadline_at_exact_boundary_is_terminal_and_recoverable(self):
        spec={"goal":"G","available_facts":["A"],"nodes":[{"node_id":"a","premises":["A"],"conclusion":"G"}]}
        with tempfile.TemporaryDirectory() as td:
            with mock.patch("research.feedback_run.time.time", return_value=100.0):
                result=run(spec,Path(td),max_seconds=0)
                recovered=run(spec,Path(td),max_seconds=0)
            self.assertEqual(result["status"],"timeout")
            self.assertEqual(result["calls_started"],0)
            self.assertEqual(result["events"],[])
            self.assertEqual(recovered,result)

    def test_legacy_checkpoint_restores_consumed_feedback_cursor(self):
        spec={"goal":"G","nodes":[]}
        a={"node_id":"a","conclusion":"G"}; b={"node_id":"b","conclusion":"G"}
        feedback=[{"receipt_id":"first","verdict":"rejected","candidate_id":_candidate_id(a)},
                  {"receipt_id":"second","verdict":"accepted","candidate_id":_candidate_id(b)}]
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(RuntimeError,"stop after first round"):
                run(spec,Path(td),discovery=lambda s,c: [a] if c["round"] == 1 else (_ for _ in ()).throw(RuntimeError("stop after first round")),feedback_receipts=feedback)
            state_path=Path(td)/"run.json"
            state=json.loads(state_path.read_text(encoding="utf-8"))
            state.pop("feedback_cursor")  # pre-fix v1 checkpoint shape
            state["calls_started"] = 1  # crash happened after first round was committed
            state_path.write_text(json.dumps(state),encoding="utf-8")
            result=run(spec,Path(td),discovery=lambda s,c:[b],feedback_receipts=feedback)
            self.assertEqual(result["rounds"][1]["feedback_receipt_id"],"second")
            self.assertEqual(result["rounds"][1]["verdict"],"accepted")
            self.assertEqual(result["feedback_cursor"],2)

    def test_discovery_exception_does_not_consume_feedback_on_restart(self):
        spec={"goal":"G","available_facts":["A","B"],"nodes":[]}
        candidate={"node_id":"a","conclusion":"G"}
        feedback=[{"receipt_id":"first","verdict":"rejected","candidate_id":_candidate_id(candidate)},
                  {"receipt_id":"second","verdict":"accepted","candidate_id":_candidate_id({"node_id":"b","conclusion":"G"})}]
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(RuntimeError,"discovery crash"):
                run(spec,Path(td),discovery=lambda s,c: (_ for _ in ()).throw(RuntimeError("discovery crash")),feedback_receipts=feedback)
            interrupted=json.loads((Path(td)/"run.json").read_text(encoding="utf-8"))
            self.assertEqual(interrupted["feedback_cursor"],0)
            result=run(spec,Path(td),discovery=lambda s,c:[candidate],feedback_receipts=feedback)
            self.assertEqual(result["rounds"][0]["feedback_receipt_id"],"first")
            self.assertEqual(result["rounds"][0]["verdict"],"rejected")
            self.assertEqual(result["feedback_cursor"],1)

    def test_no_candidate_when_single_route_feedback_rejects_it(self):
        spec={"goal":"G","available_facts":["A"],"nodes":[{"node_id":"a","premises":["A"],"conclusion":"G","relation":"implication"}]}
        with tempfile.TemporaryDirectory() as td:
            result=run(spec,Path(td))
            self.assertEqual(result["status"],"no_candidate")
            self.assertEqual(run(spec,Path(td)),result)

    def test_cancel_and_budget_exhaustion(self):
        spec={"goal":"G","available_facts":["A"],"nodes":[{"node_id":"a","premises":["A"],"conclusion":"G"}]}
        with tempfile.TemporaryDirectory() as td:
            cancel=Path(td)/"cancel"; cancel.touch()
            cancelled=run(spec,Path(td)/"c",cancel_file=cancel)
            self.assertEqual(cancelled["status"],"cancelled")
            self.assertIn("input_sha256",json.loads((Path(td)/"c"/"run.json").read_text(encoding="utf-8")))
            feedback=[{"receipt_id":"r1","verdict":"rejected","candidate_id":_candidate_id({"node_id":"a","premises":["A"],"conclusion":"G","relation":"implication"})},
                      {"receipt_id":"r2","verdict":"rejected","candidate_id":"unused"}]
            self.assertEqual(run(spec,Path(td)/"b",feedback_receipts=feedback,max_calls=1)["status"],"budget_exhausted")
            timed_out=run(spec,Path(td)/"t",feedback=False,max_seconds=0)
            self.assertEqual(timed_out["status"],"timeout")
            timeout_state=json.loads((Path(td)/"t"/"run.json").read_text(encoding="utf-8"))
            self.assertIn("input_sha256",timeout_state)
            self.assertIn("deadline_epoch",timeout_state)
            def late(s, context):
                time.sleep(0.03)
                return [{"node_id":"a","conclusion":"G"}]
            late_result=run(spec,Path(td)/"late",feedback=False,max_seconds=0.01,discovery=late)
            self.assertEqual(late_result["status"],"timeout")
            self.assertFalse(any(r.get("verdict")=="accepted" for r in late_result["rounds"]))

    def test_first_empty_result_can_continue_from_checkpoint(self):
        spec={"goal":"G","available_facts":["A"],"nodes":[{"node_id":"a","premises":["A"],"conclusion":"G"}]}
        def sometimes_empty(s, context):
            return [] if context["round"] == 1 else [{"node_id":"a","conclusion":"G"}]
        with tempfile.TemporaryDirectory() as td:
            result=run(spec,Path(td),discovery=sometimes_empty,
                       feedback_receipts=[{"receipt_id":"r0","verdict":"accepted","candidate_id":_candidate_id({"node_id":"a","conclusion":"G"})}])
            self.assertEqual(result["status"],"complete")
            self.assertEqual(result["rounds"][0]["status"],"no_candidate")
            self.assertEqual(result["rounds"][1]["verdict"],"accepted")
            self.assertEqual(result["feedback_cursor"],1)

    def test_duplicate_receipt_and_recovery_after_checkpoint(self):
        spec={"goal":"G","available_facts":["A","B"],"nodes":[
            {"node_id":"a","premises":["A"],"conclusion":"G"},{"node_id":"b","premises":["B"],"conclusion":"G"}]}
        with tempfile.TemporaryDirectory() as td:
            calls=[]
            def interrupted(s, feedback_context):
                calls.append(1)
                if len(calls)==1: return [{"node_id":"a","conclusion":"G"}]
                raise RuntimeError("simulated process crash")
            with self.assertRaises(RuntimeError):
                run(spec,Path(td),discovery=interrupted,feedback_receipts=[
                    {"receipt_id":"same","verdict":"rejected","candidate_id":_candidate_id({"node_id":"a","conclusion":"G"})},
                    {"receipt_id":"same","verdict":"accepted","candidate_id":_candidate_id({"node_id":"b","conclusion":"G"})},
                ])
            state=json.loads((Path(td)/"run.json").read_text(encoding="utf-8"))
            self.assertEqual(state["status"],"interrupted")
            self.assertEqual(state["last_failure"]["reason"],"simulated process crash")
            # Checkpoint committed before next discovery. Reuse receipt is deduplicated on replay.
            self.assertEqual(run(spec,Path(td),discovery=lambda s,ctx:[{"node_id":"b","conclusion":"G"}],
                                 feedback_receipts=[{"receipt_id":"same","verdict":"rejected","candidate_id":_candidate_id({"node_id":"a","conclusion":"G"})},
                                                    {"receipt_id":"same","verdict":"accepted","candidate_id":_candidate_id({"node_id":"b","conclusion":"G"})}])["status"],"budget_exhausted")
            with tempfile.TemporaryDirectory() as duplicate_dir:
                duplicate = run(spec,Path(duplicate_dir),
                    discovery=lambda s,ctx:[{"node_id":"b","conclusion":"G"}] if ctx["round"] == 2 else [{"node_id":"a","conclusion":"G"}],
                    feedback_receipts=[{"receipt_id":"same","verdict":"rejected","candidate_id":_candidate_id({"node_id":"a","conclusion":"G"})},
                                       {"receipt_id":"same","verdict":"accepted","candidate_id":_candidate_id({"node_id":"b","conclusion":"G"})}])
                self.assertEqual(duplicate["status"],"duplicate_receipt")
                self.assertEqual(len(duplicate["feedback_receipt_ids"]),1)

    def test_completed_run_repairs_torn_event_log_and_binds_config(self):
        spec={"goal":"G","available_facts":["A"],"nodes":[{"node_id":"a","premises":["A"],"conclusion":"G"}]}
        with tempfile.TemporaryDirectory() as td:
            run(spec,Path(td),feedback=False)
            (Path(td)/"events.jsonl").write_text("torn",encoding="utf-8")
            recovered=run(spec,Path(td),feedback=False)
            events=[json.loads(x) for x in (Path(td)/"events.jsonl").read_text(encoding="utf-8").splitlines()]
            receipts=[event for event in events if event.get("event")=="receipt"]
            self.assertEqual(len(receipts),1)
            self.assertEqual(receipts[0]["receipt_id"],recovered["rounds"][0]["feedback_receipt_id"])
            with self.assertRaisesRegex(ValueError,"configuration"):
                run(spec,Path(td),feedback=False,seed=38)


if __name__ == "__main__": unittest.main()
