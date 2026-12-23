# Feedback runner: offline replay and M3 gap loop

## Basic input and commands

A minimal replay spec contains a goal, known facts, and theorem nodes:

```json
{
  "goal": "G",
  "available_facts": ["A", "B"],
  "nodes": [
    {"node_id": "route-a", "premises": ["A"], "conclusion": "G", "relation": "implication"},
    {"node_id": "route-b", "premises": ["B"], "conclusion": "G", "relation": "implication"}
  ]
}
```

Run the offline deterministic backend with:

```powershell
python -m research.feedback_run --spec feedback.json --run-dir runs/demo --seed 37
python -m research.feedback_run --backend m3 --spec feedback.json --run-dir runs/m3-demo --seed 37
```

Bounds remain two rounds, 8 candidate routes per round, one concurrent call, and 30 seconds by default. `--no-feedback` is the same-seed control. `--cancel-file PATH` cancels at a round boundary. `run.json` is atomically checkpointed with an absolute deadline; terminal statuses and local IR receipts are reused on restart. The input digest binds specs, receipts, proposal/route IR, and local budgets. `events.jsonl` records discovery and gate events.

## Gap feedback and local gates

The M3 backend exposes eligible closed routes and non-trivial open bridge routes separately. An open bridge records its missing conclusion. When a receipt rejects that open candidate, the runner finds candidate theorem nodes in the same frozen `candidate_library` whose conclusion matches the missing statement, activates those node IDs for round two, and reruns `discover_routes` with the same search depth. It never inserts a missing premise into `available_facts`. A gap is complete only after M3 derives a closed route and the receipt accepts that route. V4/V5-blocked gap candidates are excluded.

For a complete local integration, run the real-atlas demo in Debian WSL:

```bash
cd <repository-root>/bench
PM_ATLAS_BIN=/path/to/pm-atlas python3 examples/feedback_gap_demo.py
```

The script creates a temporary Lean corpus with long theorem names, indexes it using real `pm-atlas`, reconstructs theorem nodes from that atlas, then uses the built-in replay receipts. It includes a no-feedback control and an L2 zero-budget control. The positive result requires `closed_derivation=true`, `derivation_check_ok=true`, `dispatchable=true`, and a bound non-empty `claim_sha256`.

`run()` optionally accepts `proposal_ir`, `route_ir`, `route_derivation_base`, `local_token_budget`, and `local_step_budget`. It runs `validate_proposal_ir` and `CircuitBreakerRouter.submit_proposal`; L2 budget rejection makes zero discovery calls and never invokes dispatch. After an accepted closed route, it builds the expected GoldbachRoute IR from the actual candidate and proposal. A supplied route IR must match that entire claim and digest. Dispatch requires the route, goal, atlas, corpus roots, and `check_route_derivation` provenance checks; missing provenance blocks dispatch. The resulting `build_dispatch_package` call is dry-run only. It does not submit a cluster job or claim a Lean proof.

All results are replay mode and use no model calls. Usage remains null because the reused discovery interface does not report token use.
