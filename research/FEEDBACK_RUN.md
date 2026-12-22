# Offline feedback run prototype

## Existing entry points and gap

The #34 snapshot exposes `research/amplifier/cli.py` commands `discover`,
`invent-tools`, `route-gate`, and cluster dispatch APIs in
`research/amplifier/cluster_dispatch.py`. Dev has no #34 package. This runner
accepts an injected discovery function: dev uses a fixed offline enumerator,
and the `m3` backend uses existing `discover_routes` and
`arbitrate_obstacle`. The stateful `route-gate` and cluster dispatch stay
outside this runner because no validated Proposal IR / GoldbachRoute IR exists
at the discovery boundary.

## Offline command

On a checkout containing #34, from its root:

```sh
python -m research.feedback_run --spec feedback.json --run-dir runs/demo --seed 37
# On the #34/m3 snapshot, call its existing discovery API from the same CLI:
python -m research.feedback_run --backend m3 --spec feedback.json --run-dir runs/m3-demo --seed 37
```

Minimal `feedback.json`:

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

Input needs `goal` and `nodes`; optional `available_facts`, `max_depth`, and
`max_bridges` are passed to existing route discovery. Maximums are two rounds,
32 candidate routes per round, one concurrent call, and 30 seconds by default.
`--no-feedback` is the same-seed no-feedback control. `--cancel-file PATH`
cancels at a round boundary. `run.json` is atomically checkpointed after each
receipt, with an absolute deadline that survives process restart. `events.jsonl`
records discovery starts/results/failures, decisions, and receipts; recovery
rebuilds it from committed state. A mismatched input
in an existing run directory is rejected.

All results are `mode: replay`; there are no real tool or model calls. Usage is
explicitly null because the reused discovery interface does not report token
usage. Therefore this prototype cannot claim a verified token budget. Candidate
IDs hash the whole route; repeated candidates are rejected as already seen.

## Current coverage and missing integration

Dev regressions cover feedback versus no-feedback with the same seed, parent
IDs, rejection/de-duplication, atomic checkpoint recovery, duplicate receipt
suppression, cancellation, call-budget exhaustion, and no candidates. Timeout
uses the persisted absolute deadline. The m3 backend calls #34 discovery and
the four-state tool-discovery arbiter on the actual graph result; only closed,
non-V4/V5-blocked routes enter candidate selection. It records that
`CircuitBreakerRouter` is not applicable because discovery returns no Proposal
IR, and that cluster dispatch is not applicable because no validated
GoldbachRoute IR/dispatch IDs exist. It does not invent either input. Offline
replay records these checks as not applicable. No production or credentialed
path is used.
