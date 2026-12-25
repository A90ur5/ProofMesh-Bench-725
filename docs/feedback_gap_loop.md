# Feedback gap and local IR gates

Run in Debian WSL with the real pm-atlas binary:

```bash
cd <repository-root>/bench
PM_ATLAS_BIN=/path/to/pm-atlas python3 examples/feedback_gap_demo.py
```

This creates and indexes a temporary Lean corpus, rebuilds the frozen theorem graph from the atlas, runs the built-in replay feedback, and dispatches only after the second-round M3 route is closed and `check_route_derivation` plus real atlas provenance verification pass. The printed summary includes a no-feedback control and a zero-budget L2 control.

The successful result is a local `dry_run` package. It does not submit a cluster job or claim that Lean has proved the goal.
