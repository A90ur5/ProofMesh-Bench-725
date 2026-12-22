"""Regression coverage for the k=10,d=9 conditional candidate."""

from __future__ import annotations

import unittest

from research.atg_k10_d9.finite import run


class TestATGK10D9(unittest.TestCase):
    def test_finite_partition_and_bound(self) -> None:
        result = run()
        self.assertEqual(result["even_n_count"], 249)
        self.assertEqual(result["alpha_distinct_p_rows"], 9567)
        self.assertEqual(result["leakage_distinct_p_rows"], 4428)

    def test_actual_statement_v4_v5_api(self) -> None:
        try:
            from research.amplifier.discovery import TheoremNode, discover_routes
            from research.amplifier.tier2_audit import check_cross_slot_bridge
        except ImportError as exc:
            self.skipTest(f"M3 API unavailable in this worktree: {exc}")

        split = (
            "alphaRows(10,9,n).card = rank(flattenInt n) + "
            "leakageRows(10,9,n).card"
        )
        gap = "alphaRows(10,9,n).card > leakageRows(10,9,n).card"
        rank = "0 < rank(flattenInt n)"
        goal = "GoldbachATG.IsGoldbachSum n"
        rank_goal = TheoremNode(
            "rank_goal",
            "v4.37.0_mathlib-435c53e9",
            "rank_flattenInt_eq",
            (rank,),
            goal,
        )
        result = discover_routes(
            available_facts=[split],
            goal=goal,
            nodes=[rank_goal],
            max_depth=3,
            max_bridges=8,
        )
        bridges = [route for route in result["routes"] if route.get("bridge_lemma")]
        self.assertTrue(bridges)
        self.assertTrue(all(route["v4_trivial_bridge"] for route in bridges))

        arithmetic = TheoremNode(
            "omega",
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
        self.assertTrue(conditional["has_closed_route"])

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
        self.assertTrue(v5["auto_assembly_blocked"])

    def test_target_as_assumption_is_only_reachability(self) -> None:
        try:
            from research.amplifier.derivation_check import verify_derivation
            from research.amplifier.discovery import discover_routes
        except ImportError as exc:
            self.skipTest(f"M3 API unavailable in this worktree: {exc}")

        gap = "alphaRows(10,9,n).card > leakageRows(10,9,n).card"
        result = discover_routes(
            available_facts=[gap], goal=gap, nodes=[], max_depth=1
        )
        self.assertTrue(result["has_closed_route"])
        self.assertEqual(result["routes"][0]["path_node_ids"], [])
        derivation = {
            "steps": [{"step_id": 0, "fact": gap, "source": "available_fact"}]
        }
        checked = verify_derivation(
            derivation, goal=gap, available_facts=[gap], nodes=[]
        )
        self.assertTrue(checked["ok"])
        # This is reachability only; the formal A1b handoff gate rejects goal-as-leaf.


if __name__ == "__main__":
    unittest.main()
