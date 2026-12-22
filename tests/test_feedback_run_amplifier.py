"""#34 integration test; discovered and explicitly skipped on dev snapshots."""
import contextlib
import importlib.util
import io
import json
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


if __name__ == "__main__":
    unittest.main()
