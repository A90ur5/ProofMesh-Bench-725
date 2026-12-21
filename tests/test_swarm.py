"""Unit tests for the pluggable MathSwarm submod (research/swarm/)."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "research" / "swarm"))
import swarm_cli  # noqa: E402


class MathSwarmTests(unittest.TestCase):
    def test_f1_freeze_ignores_prose_and_hypothesis_order(self) -> None:
        c1 = {
            "id": "c1",
            "statement": "prose version A",
            "quantifiers": "forall N >= 10",
            "hypotheses_used": ["b", "a"],
            "n0_kind": "explicit",
            "n0": 10,
            "parameter_domain": {"lower": 10, "upper": 100},
            "required_saving": "min>=4",
            "predicate": {"kind": "even_goldbach_lower_bound", "min_pairs": 4},
            "parent_digest": None,
        }
        c2 = dict(c1, id="c2", statement="completely rewritten prose B", hypotheses_used=["a", "b"])
        self.assertEqual(
            swarm_cli.freeze_candidate(c1)["candidate_digest"],
            swarm_cli.freeze_candidate(c2)["candidate_digest"],
        )

        first = swarm_cli.freeze_candidate(c1)
        reparented = swarm_cli.freeze_candidate(dict(c1, parent_digest="a" * 64))
        changed = swarm_cli.freeze_candidate(dict(c1, n0=12))
        self.assertNotEqual(first["candidate_digest"], reparented["candidate_digest"])
        self.assertEqual(first["math_fingerprint"], reparented["math_fingerprint"])
        self.assertNotEqual(first["math_fingerprint"], changed["math_fingerprint"])

    def test_f2_commit_reveal_recusal_and_precedence(self) -> None:
        va = {"reviewer": "rev-a", "reviewer_holder": "h-a", "candidate_digest": "d1", "verdict": "strict_counterexample"}
        vb = {"reviewer": "rev-b", "reviewer_holder": "h-b", "candidate_digest": "d1", "verdict": "incomplete_input"}
        ca = swarm_cli.commit_review(va, "salt-a")
        cb = swarm_cli.commit_review(vb, "salt-b")
        merged = swarm_cli.reveal_and_merge_reviews(ca, va, "salt-a", cb, vb, "salt-b", author="author-x", author_holder="h-x")
        self.assertEqual(merged["merged_verdict"], "incomplete_input")
        self.assertTrue(merged["needs_human_arbitration"])

        # Same holder must fail recusal.
        with self.assertRaises(ValueError):
            swarm_cli.reveal_and_merge_reviews(ca, va, "salt-a", cb, vb, "salt-b", author="author-x", author_holder="h-a")
        # Tampered salt fails commitment check.
        with self.assertRaises(ValueError):
            swarm_cli.reveal_and_merge_reviews(ca, va, "wrong-salt", cb, vb, "salt-b", author="author-x")

    def test_f3_finite_witness_does_not_refute_non_explicit_n0(self) -> None:
        cand = {
            "id": "asymp",
            "quantifiers": "for all sufficiently large even N",
            "hypotheses_used": ["h1"],
            "n0_kind": "effective_unspecified",
            "n0": None,
            "parameter_domain": {"lower": 10, "upper": 1000},
            "required_saving": "min>=4",
            "predicate": {"kind": "even_goldbach_lower_bound", "min_pairs": 4},
            "parent_digest": None,
        }
        res = swarm_cli.check_witness(cand, {"n": 12})
        self.assertEqual(res["verdict"], "warning")

    def test_f3_selberg_model_coverage_and_empty_hyps(self) -> None:
        cand_empty = {
            "id": "empty-hyp",
            "n0_kind": "explicit",
            "hypotheses_used": [],
            "predicate": {"kind": "even_goldbach_lower_bound", "min_pairs": 4},
        }
        res_empty = swarm_cli.check_witness(cand_empty, {"n": 12}, model={"verified_hypotheses": [], "conclusion_fails": True})
        self.assertEqual(res_empty["verdict"], "incomplete_input")

        cand_miss = dict(cand_empty, hypotheses_used=["h_unverified"])
        res_miss = swarm_cli.check_witness(
            cand_miss,
            {"n": 12},
            model={"verified_hypotheses": [{"name": "h_unverified", "evidence_level": "numerical"}], "conclusion_fails": True},
        )
        self.assertEqual(res_miss["verdict"], "inapplicable")

    def test_f4_case_pack_replay_deterministic(self) -> None:
        pack = REPO_ROOT / "research" / "swarm" / "examples" / "case_pack_b1_b2"
        r1 = swarm_cli.replay_case_pack(pack)
        r2 = swarm_cli.replay_case_pack(pack)
        self.assertEqual(r1["chain_sha256"], r2["chain_sha256"])
        self.assertEqual(r1["v1_verdict"], "strict_counterexample")
        self.assertEqual(r1["v2_revised_verdict"], "inapplicable")
        self.assertEqual(r1["v2_ablation_verdict"], "strict_counterexample")
        self.assertEqual(r1["selberg_model_verdict"], "strict_counterexample")

    def test_f3_witness_n_bounds_and_load_json_bounded_guards(self) -> None:
        import tempfile

        cand = {
            "id": "bound-test",
            "n0_kind": "explicit",
            "n0": 4,
            "hypotheses_used": ["h1"],
            "parameter_domain": {"lower": 4, "upper": 10_000_000},
            "predicate": {"kind": "even_goldbach_lower_bound", "min_pairs": 1},
        }
        # n > MAX_WITNESS_N must be rejected immediately (no O(n^{3/2}) DoS).
        res_huge = swarm_cli.check_witness(cand, {"n": swarm_cli.MAX_WITNESS_N + 2})
        self.assertEqual(res_huge["verdict"], "incomplete_input")
        # n < 2 and bool n rejected.
        self.assertEqual(swarm_cli.check_witness(cand, {"n": 1})["verdict"], "incomplete_input")
        self.assertEqual(swarm_cli.check_witness(cand, {"n": True})["verdict"], "incomplete_input")

        with tempfile.TemporaryDirectory() as td:
            nan_p = Path(td) / "nan.json"
            nan_p.write_text('{"x": NaN}', encoding="utf-8")
            with self.assertRaises(ValueError):
                swarm_cli.load_json_bounded(nan_p)

            big_p = Path(td) / "big.json"
            big_p.write_bytes(b"{" + b" " * (swarm_cli.MAX_DATA_BYTES + 32) + b"}")
            with self.assertRaises(ValueError):
                swarm_cli.load_json_bounded(big_p)


if __name__ == "__main__":
    unittest.main()
