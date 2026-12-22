"""One-command #39 probe with finite-only fallback when M3 is unavailable."""

from __future__ import annotations

import argparse
import importlib
import io
import json
import unittest
from pathlib import Path
from typing import Any

from .finite import run


def _formal_goal_leaf_gate() -> dict[str, Any]:
    """Run the repository's independent handoff regression without faking a pass."""
    test_name = (
        "tests.test_m3_review_fixes.TestM3ClosedDerivationPipeline."
        "test_a1b_goal_given_as_fact_is_rejected"
    )
    try:
        importlib.import_module("tests.test_m3_review_fixes")
    except ImportError as exc:
        return {"status": "skip", "reason": str(exc)}

    suite = unittest.defaultTestLoader.loadTestsFromName(test_name)

    stream = io.StringIO()
    result = unittest.TextTestRunner(stream=stream, verbosity=0).run(suite)
    test_count = result.testsRun
    failure_count = len(result.failures) + len(result.errors)
    skipped = [
        {"test": str(test), "reason": str(reason)}
        for test, reason in result.skipped
    ]
    expected_failures = [str(test) for test, _ in result.expectedFailures]
    unexpected_successes = [str(test) for test in result.unexpectedSuccesses]
    if failure_count:
        status = "failed"
        reason = stream.getvalue().strip() or "A1b regression failed"
    elif expected_failures:
        status = "failed"
        reason = "A1b regression was marked as an expected failure"
    elif unexpected_successes:
        status = "failed"
        reason = "A1b regression unexpectedly succeeded"
    elif test_count == 0:
        status = "skip"
        reason = "A1b regression loader found no tests"
    elif skipped:
        status = "skip"
        reason = "; ".join(item["reason"] for item in skipped)
    elif test_count == 1 and result.wasSuccessful():
        status = "passed"
        reason = None
    else:
        status = "failed"
        reason = stream.getvalue().strip() or "A1b regression did not complete successfully"
    return {
        "status": status,
        "tests_run": test_count,
        "failures": failure_count,
        "skipped": skipped,
        "expected_failures": expected_failures,
        "unexpected_successes": unexpected_successes,
        "reason": reason,
    }



def _run_m3_probe() -> dict[str, Any] | None:
    """Run M3 API checks, or return None when the worktree lacks those modules."""
    try:
        from research.amplifier.derivation_check import verify_derivation
        from research.amplifier.discovery import TheoremNode, discover_routes
        from research.amplifier.tier2_audit import check_cross_slot_bridge
    except ImportError:
        return None

    split = (
        "alphaRows(10,9,n).card = rank(flattenInt n) + "
        "leakageRows(10,9,n).card"
    )
    gap = "alphaRows(10,9,n).card > leakageRows(10,9,n).card"
    rank = "0 < rank(flattenInt n)"
    goal = "GoldbachATG.IsGoldbachSum n"

    rank_to_goldbach = TheoremNode(
        "rank_to_goldbach",
        "v4.37.0_mathlib-435c53e9",
        "rank_flattenInt_eq",
        (rank,),
        goal,
    )
    missing_gap = discover_routes(
        available_facts=[split],
        goal=goal,
        nodes=[rank_to_goldbach],
        max_depth=3,
        max_bridges=8,
    )
    blocked_bridges = [
        route for route in missing_gap["routes"] if route.get("bridge_lemma")
    ]
    assert blocked_bridges
    assert all(route["v4_trivial_bridge"] for route in blocked_bridges)

    # Only the split identity plus the separate, unproved gap premise yields rank > 0.
    arithmetic = TheoremNode(
        "omega_from_split_and_gap",
        "v4.37.0_mathlib-435c53e9",
        "Nat arithmetic",
        (split, gap),
        rank,
    )
    conditional = discover_routes(
        available_facts=[split, gap],
        goal=rank,
        nodes=[arithmetic],
        max_depth=2,
    )
    assert conditional["has_closed_route"]

    # Rewriting the unresolved pointwise target as an assumption is reachability only.
    target_leaf = discover_routes(
        available_facts=[gap], goal=gap, nodes=[], max_depth=1
    )
    assert target_leaf["has_closed_route"]
    assert not target_leaf["routes"][0]["path_node_ids"]
    raw_derivation = verify_derivation(
        {"steps": [{"step_id": 0, "fact": gap, "source": "available_fact"}]},
        goal=gap,
        available_facts=[gap],
        nodes=[arithmetic, rank_to_goldbach],
    )

    v5 = check_cross_slot_bridge(
        {
            "slot_id": "v4.37.0_mathlib-435c53e9",
            "primitive_only": False,
            "non_primitive_symbols": ["alphaRows", "leakageRows", "flattenInt"],
        },
        {
            "slot_id": "v4.36.0_mathlib-fc4f59e5",
            "primitive_only": True,
            "non_primitive_symbols": [],
        },
    )
    assert v5["auto_assembly_blocked"]

    return {
        "status": "synthetic_api_fixture",
        "candidate": {
            "known_identity_fact": split,
            "unproved_extra_condition": gap,
            "target": goal,
            "search_without_gap_routes": len(missing_gap["routes"]),
            "unproved_bridge_candidates": len(blocked_bridges),
            "all_v4_blocked": all(
                route["v4_trivial_bridge"] for route in blocked_bridges
            ),
            "v4_reason_codes": sorted(
                {
                    code
                    for route in blocked_bridges
                    for code in route.get("v4_reason_codes", [])
                }
            ),
        },
        "conditional_positive": {
            "premises": [split, gap],
            "conclusion": rank,
            "discover_closed": conditional["has_closed_route"],
            "meaning": (
                "conditioned on the unproved pointwise gap; equivalence to rank "
                "positivity is a reformulation, not an independent gain"
            ),
        },
        "target_rewrite_negative": {
            "assumed_leaf": gap,
            "search_reachable": target_leaf["has_closed_route"],
            "empty_theorem_path": target_leaf["routes"][0]["path_node_ids"],
            "raw_verify_derivation": raw_derivation["ok"],
            "counts_as_difficulty_drop": False,
            "formal_m3_handoff_regression": _formal_goal_leaf_gate(),
        },
        "v5": v5,
        "full_provenance_dispatch_receipt": (
            "not produced: pinned v4.37 corpus/atlas is unavailable; "
            "no provenance fabricated"
        ),
    }


def build_receipt() -> dict[str, Any]:
    """Return the reproducible finite result and optional M3 API evidence."""
    conditional_checks = 0
    for rank in range(101):
        for leakage in range(101):
            alpha = rank + leakage
            assert (alpha > leakage) == (rank > 0)
            conditional_checks += 1

    receipt: dict[str, Any] = {
        "schema": "issue39-k10-d9-probe/v3",
        "finite": run(),
        "conditional_arithmetic": {
            "checked_nonnegative_rank_leak_pairs": conditional_checks,
            "identity": "alpha_count = rank + leakage_count",
            "conditional": "(alpha_count > leakage_count) iff rank > 0",
            "universal_gap_estimate_proved": False,
        },
        "m3_status": "not_available",
        "m3_skip_reason": None,
    }
    m3 = _run_m3_probe()
    if m3 is None:
        receipt["m3_skip_reason"] = (
            "M3 API unavailable in this worktree: research.amplifier import failed"
        )
    else:
        receipt["m3_status"] = m3["status"]
        receipt["m3"] = m3
    return receipt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="issue39_receipt.json")
    args = parser.parse_args(argv)
    receipt = build_receipt()
    output = Path(args.out)
    output.write_text(
        json.dumps(receipt, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps(receipt, ensure_ascii=False))
    formal = receipt.get("m3", {}).get("target_rewrite_negative", {}).get("formal_m3_handoff_regression", {})
    return 1 if formal.get("status") == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
