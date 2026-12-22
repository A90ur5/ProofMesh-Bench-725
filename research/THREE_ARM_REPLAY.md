# Frozen synthetic three arm replay

This replay uses eight fixed synthetic labels and never calls a model, reads a hidden benchmark, or incurs external cost. The frozen config includes a synthetic model/version tag, case digest, materials, base tools, seed, scoring/exclusion rules, and per-case/per-arm token and time caps. Execution order is seeded and randomized per paired case. All synthetic scheduler/retry/review overhead is charged to its arm. Parallelism is fixed to one for A, B, and C.

- A: one synthetic agent.
- B: ordinary synthetic multi-agent at the same concurrency and budgets.
- C: B plus a synthetic 725-card lookup, digest check, and citation gate. The card is constructed from the predeclared synthetic C answers in this fixture; it is not evidence from an independent 725 corpus or experiment.

This package keeps a standalone frozen replay implementation. Where the #34 snapshot is available, it calls the existing `replay_bench.run_replay_suite` as a separate integrity check only; its output is never used as an A/B/C score. It also uses the existing `ab_compare` builder/verifier to produce a compatibility receipt that correctly says `not_measured`. The legacy `research.amplifier.cli verify-ab-receipt` command remains unchanged.

Run and verify:

```sh
python research/three_arm_replay.py run --out /tmp/three-arm.json
python research/three_arm_replay.py verify /tmp/three-arm.json
python -m unittest tests.test_three_arm_replay -v
```

In a checkout with the #34 `research.amplifier` snapshot, produce a deliberately `not_measured` compatibility receipt and run the existing verifier:

```sh
python research/three_arm_replay.py receipt --out /tmp/three-arm-ab-receipt.json
python -m research.amplifier.cli verify-ab-receipt --receipt /tmp/three-arm-ab-receipt.json
```

The report gives paired case outcomes, valid solutions, false accepts, refusals, timeouts, unmeasurable cases, token/time costs, and Wilson 95% intervals. It is synthetic only and supports no claim of real model gain. Tampering tests include digest recomputation; frozen outcomes, costs, case set, budget, and schedule are independently checked.
