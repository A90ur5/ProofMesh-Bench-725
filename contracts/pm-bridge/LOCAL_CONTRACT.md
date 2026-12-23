# Local proof lifecycle contract

`local_contract.py` is an offline JSONL lifecycle ledger. Each event carries task, attempt, source version, artifact SHA-256, and author identity; event digests are checked whenever the ledger is read. Replaying the same event ID and bytes is idempotent; a different payload under that ID fails. An attempt can have only one submission across all artifact bindings. Review requires that unique submission, rejects its author and actual submitter, and records the submission event ID and submitter ID in the review payload. A new review requires an unexpired claim held by that submitter. An exact replay of a persisted review is idempotent even after expiry; a different event ID or changed payload is rejected. Multiple submissions for the same task/attempt are treated as ambiguous and cannot be reviewed.

Dispatch, claim, submission, review, readback, and result return can be represented as event kinds using `Ledger.append`. Exploration text, human acceptance, Lean kernel result, and axiom check have separate fields through `stages`; missing Lean or timeout is explicitly `unverified`. `lean_check` starts an independent `lean --stdin` process and returns `kernel_checked`, `rejected`, or `unverified`.

`contracts/pm-bridge/client.py` remains the optional transport integration. No HTTP calls are made by this contract. Before transport wiring, map dispatch/claim/delivery/review/readback responses into events and verify every echoed binding against the local binding. Current follow-up items: agreed service event names and receipt shape; durable cross-process locking for concurrent ledger writers; production Lean command/toolchain pin. These are not asserted as integrated.

Run the full offline demonstration from the worktree root (WSL example):

```sh
LEAN_COMMAND='elan run leanprover/lean4:v4.36.0 lean --stdin' python3 contracts/pm-bridge/demo_lifecycle.py
```

The demo calls `PMBridgeClient` in dry-run mode, so it validates prepared delivery content without network or service readback. Its local readback compares the binding and content digest available in the dry-run submission record; it does not claim to exercise server `get_delivery`. It records the successful fixed lemma and the rejected fixed false proof as separate attempts. Promotion requires successful kernel checking, a parsed standard axiom result, a matching readback, and non-author acceptance. The demo prints per-proof Lean milliseconds, total duration, content and artifact hashes, and confirms temporary-directory cleanup. Result/cleanup output is an offline simulation, not staging acceptance.

Run offline tests from the repository root:

```powershell
python -m unittest tests.test_local_contract -v
```

Fixed Lean smoke examples (no candidate supplied code):

```lean
theorem smoke_true : True := True.intro
```

```lean
theorem smoke_false : False := by exact True.intro
```

Run these through `lean_check` with `command=["elan", "run", "leanprover/lean4:v4.36.0", "lean", "--stdin"]`. It appends `#print axioms <declaration>` in the same process, rejects `sorry`/`admit`, and returns `unverified` when axiom output cannot be parsed. No live staging, online service, or acceptance was exercised.
