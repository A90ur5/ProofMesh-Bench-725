"""#34 integration test; discovered and explicitly skipped on dev snapshots."""
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from research.feedback_run import _candidate_id, _m3_discover, main

HAS_AMPLIFIER = importlib.util.find_spec("research.amplifier") is not None
if HAS_AMPLIFIER:
    from research.amplifier import TheoremNode, discover_routes


@unittest.skipUnless(HAS_AMPLIFIER, "requires #34 research/amplifier; dev runs offline tests instead")
class TestAmplifierAdapter(unittest.TestCase):
    def test_m3_cli_backend_and_feedback_control(self):
        spec = {"goal":"G", "available_facts":["A"], "nodes":[
            {"node_id":"n1", "premises":["A"], "conclusion":"G", "relation":"implication"}]}
        with tempfile.TemporaryDirectory() as td:
            spec_path=Path(td)/"spec.json"
            spec_path.write_text(json.dumps(spec),encoding="utf-8")
            out=io.StringIO()
            with contextlib.redirect_stdout(out):
                code=main(["--backend","m3","--spec",str(spec_path),"--run-dir",str(Path(td)/"run"),"--no-feedback"])
            receipt=json.loads(out.getvalue())
            self.assertEqual(code,1)
            self.assertEqual(receipt["calls_started"],2)
            self.assertEqual(receipt["rounds"][1]["status"],"duplicate_candidate")

    def test_existing_discovery_api_positive_feedback(self):
        goal="G"
        nodes=[
            TheoremNode(node_id="n1",slot_id="offline",qualified_name="n1",premises=("A",),
                conclusion=goal,assumptions=(),primitive_only=True,cost=1,tactic_tag="CUSTOM",relation="implication"),
            TheoremNode(node_id="n2",slot_id="offline",qualified_name="n2",premises=("B",),
                conclusion=goal,assumptions=(),primitive_only=True,cost=1,tactic_tag="CUSTOM",relation="implication"),
        ]
        spec={"goal":goal,"available_facts":["A","B"],"nodes":[
            {"node_id":"n1","premises":["A"],"conclusion":goal},
            {"node_id":"n2","premises":["B"],"conclusion":goal}]}
        def discover(data, context):
            routes=discover_routes(goal=data["goal"],nodes=nodes,available_facts=data["available_facts"]).get("routes",[])
            rejected=set(context["rejected_candidate_ids"])
            return [route for route in routes if _candidate_id(route) not in rejected]
        with tempfile.TemporaryDirectory() as td:
            from research.feedback_run import run
            result=run(spec,Path(td),feedback=True,discovery=discover)
            self.assertEqual(result["status"],"complete")
            self.assertEqual([item["verdict"] for item in result["rounds"]],["rejected","accepted"])

    def test_v5_blocks_non_adjacent_and_dependency_across_slots(self):
        spec={"goal":"G","available_facts":["A","B"],"nodes":[
            {"node_id":"step-x","slot_id":"s1","premises":["A"],"conclusion":"X",
             "primitive_only":False,"triple":{"non_primitive_symbols":["Drift"]},"relation":"implication"},
            {"node_id":"step-y","slot_id":"s1","premises":["B"],"conclusion":"Y",
             "primitive_only":True,"triple":{"non_primitive_symbols":[]},"relation":"implication"},
            {"node_id":"step-z","slot_id":"s2","premises":["X","Y"],"conclusion":"G",
             "primitive_only":True,"triple":{"non_primitive_symbols":[]},"relation":"implication"}]}
        result=_m3_discover(spec,{})
        self.assertEqual(result["routes"],[])
        self.assertGreaterEqual(result["amplifier_check"]["bridge_gate"]["blocked_open_or_unverified"],1)

    def test_m3_adapter_preserves_triples_and_blocks_v5_route_and_goal_leaf(self):
        spec={"goal":"G","available_facts":["A"],"nodes":[
            {"node_id":"step-a","slot_id":"s1","premises":["A"],"conclusion":"B",
             "primitive_only":False,"triple":{"non_primitive_symbols":["Drift"]},"relation":"implication"},
            {"node_id":"step-b","slot_id":"s2","premises":["B"],"conclusion":"G",
             "primitive_only":True,"triple":{"non_primitive_symbols":[]},"relation":"implication"}]}
        result=_m3_discover(spec,{})
        self.assertEqual(result["routes"],[])
        self.assertGreaterEqual(result["amplifier_check"]["bridge_gate"]["blocked_open_or_unverified"],1)
        leaf_spec={**spec,"available_facts":["A","G"]}
        leaf=_m3_discover(leaf_spec,{})
        self.assertFalse(any(not route.get("path_node_ids") for route in leaf["routes"]))

    def test_gap_feedback_selects_frozen_rule_and_closes_in_round_two(self):
        from research.feedback_run import run
        spec={"goal":"G","available_facts":["A"],"max_depth":3,
            "nodes":[{"node_id":"ab","slot_id":"s","premises":["A"],"conclusion":"B","relation":"implication"},
                     {"node_id":"goal","slot_id":"s","premises":["B","C"],"conclusion":"G","relation":"implication"}],
            "candidate_library":[{"node_id":"ac","slot_id":"s","premises":["A"],"conclusion":"C","relation":"implication"}]}
        with tempfile.TemporaryDirectory() as td:
            result=run(spec,Path(td),backend="m3")  # built-in replay receipts; no candidate-ID precomputation
        self.assertEqual(result["status"],"complete")
        self.assertEqual(result["rounds"][0]["status"],"gap_open")
        self.assertEqual(result["rounds"][0]["candidate_refs"],["ac"])
        self.assertEqual(result["rounds"][1]["verdict"],"accepted")
        self.assertIn("ac",result["rounds"][1]["route"]["path_node_ids"])

    def test_gap_without_feedback_never_becomes_closed(self):
        from research.feedback_run import run
        spec={"goal":"G","available_facts":["A"],"max_depth":3,
            "nodes":[{"node_id":"ab","slot_id":"s","premises":["A"],"conclusion":"B","relation":"implication"},
                     {"node_id":"goal","slot_id":"s","premises":["B","C"],"conclusion":"G","relation":"implication"}],
            "candidate_library":[{"node_id":"ac","slot_id":"s","premises":["A"],"conclusion":"C","relation":"implication"}]}
        with tempfile.TemporaryDirectory() as td:
            result=run(spec,Path(td),backend="m3",feedback=False)
        self.assertNotEqual(result["status"],"complete")
        self.assertFalse(any(item.get("verdict")=="accepted" for item in result["rounds"]))

    def test_local_ir_dispatch_dryrun_binds_claim(self):
        from research.amplifier import build_goldbach_route_ir, build_proposal_ir
        from research.feedback_run import _local_ir_gates
        proposal=build_proposal_ir(title="local dispatch",natural_summary="dry-run proposal gate",
            tactic_tag="CUSTOM",autonomy_level="L1",proposal_id="prop-local-dispatch")
        route=build_goldbach_route_ir(route_id="route-local-dispatch",proposal_id=proposal["proposal_id"],
            tactic_tag="CUSTOM",goal_statement="G",explicit_assumptions=[],theorem_triples=[],
            bridge_lemmas=[],arbiter_state="TOOL_FOUND",autonomy_level="L1")
        receipt=_local_ir_gates(proposal,route,token_budget=10,step_budget=5)
        self.assertEqual(receipt["status"],"proposal_approved")
        self.assertIsNone(receipt["dispatch"])

    def test_feedback_cannot_assert_missing_fact(self):
        from research.feedback_run import run
        with tempfile.TemporaryDirectory() as td, self.assertRaisesRegex(ValueError,"cannot assert facts"):
            run({"goal":"G","nodes":[]},Path(td),feedback_receipts=[
                {"receipt_id":"fake-fact","candidate_id":"candidate","verdict":"rejected","facts":["C"]}])

    def test_invalid_gap_candidate_ref_is_rejected(self):
        from research.feedback_run import run
        spec={"goal":"G","nodes":[],"candidate_library":[{"node_id":"ac","conclusion":"C","premises":["A"]}]}
        open_route={"route_id":"open","closed":False,"path_node_ids":["x"],"bridge_lemma":{"conclusion":"C"}}
        def discover(data, context):
            return {"routes":[],"gap_routes":[open_route]}
        with tempfile.TemporaryDirectory() as td:
            result=run(spec,Path(td),discovery=discover,feedback_receipts=[
                {"receipt_id":"bad-ref","candidate_id":_candidate_id(open_route),"verdict":"rejected","candidate_refs":["missing"]}])
        self.assertEqual(result["status"],"invalid_receipt")
        self.assertFalse(any(item.get("verdict")=="accepted" for item in result["rounds"]))

    @unittest.skipUnless(os.environ.get("PM_ATLAS_BIN") and Path(os.environ["PM_ATLAS_BIN"]).is_file(),
                         "requires real PM_ATLAS_BIN; run this regression in Debian WSL")
    def test_real_atlas_demo_closure_dispatch_and_controls(self):
        script=Path(__file__).resolve().parents[1]/"examples"/"feedback_gap_demo.py"
        proc=subprocess.run([sys.executable,str(script)],capture_output=True,text=True,check=False,
                            env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        self.assertEqual(proc.returncode,0,proc.stderr+proc.stdout)
        receipt=json.loads(proc.stdout)
        self.assertTrue(receipt["positive"]["local_gate_receipt"]["dispatch"]["dispatchable"])
        self.assertTrue(receipt["positive"]["local_gate_receipt"]["dispatch"]["derivation_check_ok"])
        self.assertFalse(receipt["no_feedback"]["accepted"])
        self.assertEqual(receipt["budget_control"]["status"],"budget_rejected")
        self.assertEqual(receipt["budget_control"]["calls_started"],0)

    def test_route_ir_requires_proposal_ir(self):
        from research.amplifier import build_goldbach_route_ir
        from research.feedback_run import run
        route=build_goldbach_route_ir(route_id="r",proposal_id="p",tactic_tag="CUSTOM",goal_statement="G",
            explicit_assumptions=[],theorem_triples=[],bridge_lemmas=[],arbiter_state="TOOL_FOUND",autonomy_level="L1")
        with tempfile.TemporaryDirectory() as td, self.assertRaisesRegex(ValueError,"requires proposal_ir"):
            run({"goal":"G","nodes":[]},Path(td),route_ir=route)

    def test_dispatch_binding_mismatch_cannot_count_as_accepted(self):
        from research.amplifier import build_goldbach_route_ir, build_proposal_ir
        from research.feedback_run import run
        proposal=build_proposal_ir(title="bound",natural_summary="bound route test",tactic_tag="CUSTOM",
            autonomy_level="L1",proposal_id="prop-bound")
        template=build_goldbach_route_ir(route_id="wrong-route",proposal_id=proposal["proposal_id"],tactic_tag="CUSTOM",
            goal_statement="G",explicit_assumptions=[],theorem_triples=[],bridge_lemmas=[],arbiter_state="TOOL_FOUND",autonomy_level="L1")
        route={"route_id":"closed-route","closed":True,"path_node_ids":["n"],"derivation":{"steps":[]}}
        with tempfile.TemporaryDirectory() as td:
            result=run({"goal":"G","nodes":[]},Path(td),discovery=lambda s,c:[route],
                feedback_receipts=[{"receipt_id":"accept","candidate_id":_candidate_id(route),"verdict":"accepted"}],
                proposal_ir=proposal,route_ir=template,route_derivation_base={"available_facts":[],"atlas":{},"corpus_roots":{}})
        self.assertEqual(result["status"],"dispatch_blocked")
        self.assertEqual(result["rounds"][0]["verdict"],"dispatch_blocked")
        self.assertFalse(result["rounds"][0]["counts_as_new_result"])
        with tempfile.TemporaryDirectory() as td:
            first=run({"goal":"G","nodes":[]},Path(td),discovery=lambda s,c:[route],
                feedback_receipts=[{"receipt_id":"accept","candidate_id":_candidate_id(route),"verdict":"accepted"}],
                proposal_ir=proposal,route_ir=template,route_derivation_base={"available_facts":[],"atlas":{},"corpus_roots":{}})
            calls=[]
            second=run({"goal":"G","nodes":[]},Path(td),discovery=lambda s,c:(calls.append(1) or [route]),
                feedback_receipts=[{"receipt_id":"accept","candidate_id":_candidate_id(route),"verdict":"accepted"}],
                proposal_ir=proposal,route_ir=template,route_derivation_base={"available_facts":[],"atlas":{},"corpus_roots":{}})
        self.assertEqual(first["status"],"dispatch_blocked")
        self.assertEqual(second,first)
        self.assertEqual(calls,[])

    def test_local_ir_budget_rejection_does_not_dispatch(self):
        from research.amplifier import build_goldbach_route_ir, build_proposal_ir
        from research.feedback_run import _local_ir_gates
        proposal=build_proposal_ir(title="gap follow-up",natural_summary="fill one local gap",
            tactic_tag="CUSTOM",autonomy_level="L2",proposal_id="prop-gap-follow-up")
        route=build_goldbach_route_ir(route_id="route-gap-follow-up",proposal_id=proposal["proposal_id"],
            tactic_tag="CUSTOM",goal_statement="G",explicit_assumptions=[],theorem_triples=[],
            bridge_lemmas=[],arbiter_state="INSUFFICIENT_INFO_EXPLORE",autonomy_level="L2",budget_ok=False)
        receipt=_local_ir_gates(proposal,route,token_budget=0,step_budget=0)
        self.assertEqual(receipt["status"],"budget_rejected")
        self.assertFalse(receipt["dispatch"]["invoked"])
        self.assertEqual(receipt["proposal"]["decision"],"paused_budget_exceeded")


if __name__ == "__main__":
    unittest.main()
