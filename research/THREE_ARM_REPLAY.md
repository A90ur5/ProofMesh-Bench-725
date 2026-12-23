# Frozen synthetic three arm replay

This replay uses eight fixed synthetic cases and never calls a model, reads a hidden benchmark, or incurs external cost. Four independent files under `research/three_arm_fixture/` hold question text, answer-free retrieval materials, adjudication labels, and frozen A/B/C offline output records (including each recorded answer and usage). The code no longer constructs C's answers from labels or derives answers from the material file. `manifest.json` hashes each file and their bundle; `fixture.sha256` is an independent lock digest for the manifest. External output snapshots can use the same file schema and be loaded with `--inputs`.

- A: one synthetic agent.
- B: ordinary synthetic multi-agent at the same concurrency and budgets.
- C: B plus lookup over the answer-free synthetic reference collection and a citation gate. A C output is scored only when its citation exists in that collection. The references and outputs are frozen independently; they are synthetic and not evidence from an independent 725 corpus or experiment.

This package keeps a standalone frozen replay implementation. Where the #34 snapshot is available, it calls the existing `replay_bench.run_replay_suite` as a separate integrity check only; its output is never used as an A/B/C score. It also uses the existing `ab_compare` builder/verifier to produce a compatibility receipt that correctly says `not_measured`. The legacy `research.amplifier.cli verify-ab-receipt` command remains unchanged.

Run and verify:

```sh
python research/three_arm_replay.py run --out /tmp/three-arm.json
python research/three_arm_replay.py verify /tmp/three-arm.json
python research/three_arm_replay.py run --inputs research/three_arm_fixture --out /tmp/three-arm.json
python research/three_arm_replay.py verify /tmp/three-arm.json --inputs research/three_arm_fixture
python research/three_arm_replay.py run --inputs C:/frozen/outputs --expected-manifest-sha256 <trusted-sha256> --out /tmp/three-arm.json
python research/three_arm_replay.py verify /tmp/three-arm.json --inputs C:/frozen/outputs --expected-manifest-sha256 <trusted-sha256>
python -m unittest tests.test_three_arm_replay -v
```

In a checkout with the #34 `research.amplifier` snapshot, produce a deliberately `not_measured` compatibility receipt and run the existing verifier:

```sh
python research/three_arm_replay.py receipt --out /tmp/three-arm-ab-receipt.json
python -m research.amplifier.cli verify-ab-receipt --receipt /tmp/three-arm-ab-receipt.json
```

The report gives paired case outcomes, valid solutions, false accepts, refusals, timeouts, unmeasurable cases, token/time costs, and Wilson 95% intervals. It is synthetic only and supports no claim of real model gain. Tampering tests include digest recomputation; frozen outputs, labels, costs, materials, case set, budget, and schedule are independently checked. Tests change a case's truth mapping while holding output answers fixed, preserve C's frozen answers and costs when retrieval is empty while marking all affected scores unmeasurable and suppressing paired gain, and reject changed external records through a caller supplied manifest digest. For protection against replacing both records and the same-directory lock, obtain `--expected-manifest-sha256` separately from a trusted source.

## Scoring and budget audit

Only `valid_solution` scores one. An explicit `reject` on an unsolvable case is a `valid_solution`; a reject on a solvable case is `wrong_rejection`. `error` is a zero-score outcome and remains in the measured denominator. `unknown` and any other unrecognized answer or truth label are rejected. Only `unmeasurable` is excluded from the denominator.

Budget verification walks every arm row, requires nonnegative integer token/time totals and explicit scheduler/retry-token and review-time overhead, checks overhead does not exceed the corresponding total, checks each case against both per-case caps, sums rows again, compares those sums with arm totals, then checks both arm-wide caps. Equal-to-cap usage is allowed. The regression suite covers each limit exceeded by one unit, exact limits, a tampered reported total, missing usage, and all four tightened limits through both `replay()` and `validate()`. An outcome may be marked `unmeasurable` when its score cannot be determined, but that does not establish budget compliance: missing usage or overhead is rejected, including when the outcome is `unmeasurable`. Do not fabricate missing usage as zero.

For each case, the seeded schedule lists the arm execution order. Each arm output record carries its own frozen answer and measured synthetic usage. In this fixture, A totals 640 tokens/440 ms, B 920 tokens/560 ms, and C 800 tokens/624 ms. The scored outcomes are A 1/7, B 4/7, and C 4/7; each excludes only case-06 as unmeasurable. False accepts are A 2, B 1, C 2; error counts are zero. If a C citation is absent from the reference collection, the row retains its frozen answer and costs but is marked `unmeasurable`; it is excluded from both C's score denominator and paired comparisons. Missing usage fails budget validation even for an unmeasurable answer. The fixture does not model recovery after a first failed attempt, so such a recovery cannot contribute an extra successful outcome; it is not connected to a recovery-aware success metric.

Reports from an earlier worktree/environment are verifiable only against this exact frozen source snapshot and configuration. A successful hash check by itself is insufficient: run `verify` in the matching snapshot, which reconstructs the expected report and checks per-row usage and caps. The optional #34 replay integrity check is meaningful only when that exact `research.amplifier.replay_bench` implementation is present; if it is unavailable, the report records `unavailable_in_standalone_snapshot`, not a pass. A report generated by another snapshot or changed configuration is not evidence that the current code's budget checks passed.
