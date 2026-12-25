"""Real M3 feedback + atlas-provenance dispatch demo; run inside Debian WSL (docs/feedback_gap_loop.md)."""
from __future__ import annotations
import json
import os
import subprocess
import tempfile
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from research.amplifier import build_theorem_graph, theorem_nodes_from_graph, build_proposal_ir
from research.feedback_run import run

pm_atlas = os.environ.get("PM_ATLAS_BIN")
if not pm_atlas or not Path(pm_atlas).is_file():
    raise SystemExit("set PM_ATLAS_BIN to the real pm-atlas executable")
with tempfile.TemporaryDirectory(prefix="feedback-gap-demo-") as td:
    root = Path(td) / "corpus"
    root.mkdir()
    (root / "FeedbackDemo.lean").write_text("""namespace FeedbackDemo
theorem lemmaAlpha : True := by trivial
theorem lemmaBeta : True := by have := lemmaAlpha; trivial
theorem lemmaGamma : True := by have := lemmaAlpha; trivial
theorem lemmaGoal : True := by have := lemmaBeta; have := lemmaGamma; trivial
end FeedbackDemo
""", encoding="utf-8")
    atlas_path = Path(td) / "atlas.json"
    subprocess.run([pm_atlas, "index", "--root", f"demo={root}", "--out", str(atlas_path)], check=True)
    atlas = json.loads(atlas_path.read_text(encoding="utf-8"))
    all_nodes = theorem_nodes_from_graph(build_theorem_graph(atlas))
    by_name = {node.qualified_name: node for node in all_nodes}
    def input_node(node):
        return {"node_id": node.node_id, "slot_id": node.slot_id, "qualified_name": node.qualified_name,
                "premises": list(node.premises), "conclusion": node.conclusion,
                "assumptions": list(node.assumptions), "primitive_only": node.primitive_only,
                "cost": node.cost, "tactic_tag": node.tactic_tag, "relation": "implication", "triple": node.triple}
    spec = {"goal": by_name["FeedbackDemo.lemmaGoal"].conclusion,
        "available_facts": [by_name["FeedbackDemo.lemmaAlpha"].conclusion], "max_depth": 5,
        "nodes": [input_node(by_name["FeedbackDemo.lemmaBeta"]), input_node(by_name["FeedbackDemo.lemmaGoal"])],
        "candidate_library": [input_node(by_name["FeedbackDemo.lemmaGamma"])]}
    proposal = build_proposal_ir(title="close one route gap", natural_summary="Select an independently derived lemma from the frozen atlas candidate library.",
        tactic_tag="CUSTOM", autonomy_level="L1", proposal_id="prop-feedback-gap-demo")
    derivation_base = {"available_facts": spec["available_facts"], "atlas": atlas,
                       "corpus_roots": {"demo": str(root)}}
    result = run(spec, Path(td) / "run", backend="m3", proposal_ir=proposal,
                 route_derivation_base=derivation_base)
    gate = result.get("local_gate_receipt", {}).get("dispatch", {})
    if result["status"] != "complete" or not gate.get("dispatchable") or not gate.get("claim_sha256") or not gate.get("derivation_check_ok"):
        raise SystemExit(f"closed route failed verified local dispatch gate: {gate}")
    if any(event.get("amplifier_check", {}).get("cluster_dispatch", {}).get("status") != "deferred_until_closed_route"
           for event in result["events"] if event.get("event") == "discovery_result"):
        raise SystemExit("dispatch was not deferred until after discovery closure")
    no_feedback = run(spec, Path(td) / "no-feedback", backend="m3", feedback=False,
                      proposal_ir=proposal, route_derivation_base=derivation_base)
    if no_feedback["status"] == "complete" or any(
        item.get("route", {}).get("closed") is True for item in no_feedback["rounds"]
    ):
        raise SystemExit("no-feedback control unexpectedly closed a route")
    budget_proposal = build_proposal_ir(title="budget denied", natural_summary="budget control",
        tactic_tag="CUSTOM", autonomy_level="L2", proposal_id="prop-budget-control")
    budget = run(spec, Path(td) / "budget", backend="m3", proposal_ir=budget_proposal,
                 local_token_budget=0, local_step_budget=0, route_derivation_base=derivation_base)
    summary = {"positive": {"status": result["status"], "rounds": result["rounds"], "local_gate_receipt": result["local_gate_receipt"]},
               "no_feedback": {"status": no_feedback["status"], "accepted": any(r.get("verdict")=="accepted" for r in no_feedback["rounds"]),
                               "closed_routes": sum(r.get("route", {}).get("closed") is True for r in no_feedback["rounds"])},
               "budget_control": {"status": budget["status"], "calls_started": budget["calls_started"], "local_gate_receipt": budget["local_gate_receipt"]}}
    print(json.dumps(summary, indent=2, ensure_ascii=False))
