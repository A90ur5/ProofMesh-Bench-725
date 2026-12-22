"""PR #29 审计缺陷修复回归：V4 空心桥接、五项指标独立口径、熔断器跨进程状态、E2 自主合成。"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from research.amplifier import (  # noqa: E402
    MEASUREMENT_STATUSES,
    CircuitBreakerRouter,
    RouterStateError,
    TheoremNode,
    audit_bridge_lemmas,
    build_drop_evidence,
    build_goldbach_route_ir,
    build_proposal_ir,
    build_theorem_index,
    detect_trivial_bridge_reduction,
    discover_routes,
    normalize_statement_for_equivalence,
    normalize_statement_strict,
    parse_statement,
    rank_routes,
    run_replay_suite,
    synthesize_breaking_operator,
)
from research.amplifier.operator_synthesis import (  # noqa: E402
    GENERIC_CONSTRUCTION_RULES,
    verify_synthesized_operator,
)
from research.amplifier import replay_bench  # noqa: E402
from research.amplifier.circuit_breaker import lock_fd_matches_path, router_state_lock  # noqa: E402
from research.amplifier.derivation_check import conservative_statement_key, verify_derivation  # noqa: E402
from research.amplifier.discovery import derive_closure, effective_relations  # noqa: E402
from research.amplifier.ir import is_structural_weakening, theorem_index_from_nodes  # noqa: E402
from research.amplifier.core_metrics import METRIC_KEYS, measure_cross_theorem_composition  # noqa: E402
from research.front2 import cegis_barrier  # noqa: E402

GOLDBACH = "forall N : Nat, Even N -> N >= 4 -> exists p q : Nat, Nat.Prime p /\\ Nat.Prime q /\\ N = p + q"


def _codes(route: dict) -> set[str]:
    return set(route.get("v4_reason_codes", []))


class TestV4TrivialBridge(unittest.TestCase):
    def test_single_forward_step_hollow_bridges_blocked(self) -> None:
        # A, A ⇒ F, 目标 G：A ⇒ G 与 F ⇒ G 都必须拦截，且 has_nontrivial_bridge 为 False。
        nodes = [TheoremNode("n1", "s", "AtoF", ("A",), "F", cost=1.0, tactic_tag="T2")]
        res = discover_routes(available_facts=["A"], goal="G", nodes=nodes, max_depth=3, max_bridges=5)
        self.assertFalse(res["has_closed_route"])
        self.assertFalse(res["has_nontrivial_bridge"])
        bridges = {r["bridge_lemma"]["premise"]: r for r in res["routes"] if r.get("bridge_lemma")}
        self.assertIn("A", bridges)
        self.assertIn("F", bridges)
        for r in bridges.values():
            self.assertTrue(r["v4_trivial_bridge"])
            self.assertIn("missing_drop_evidence", _codes(r))
            # 反向零拆解时不得赋任何降难元数据。
            self.assertEqual(r["bridge_lemma"]["difficulty_drop_kind"], "")
            self.assertIsNone(r["bridge_lemma"]["difficulty_drop_evidence"])
        self.assertIn("direct_goal_equivalence", _codes(bridges["A"]))
        self.assertIn("unreduced_forward_chain_to_goal", _codes(bridges["F"]))

    def test_multi_step_forward_chain_all_blocked(self) -> None:
        nodes = [
            TheoremNode("c1", "s", "AtoF1", ("A",), "F1", cost=1.0),
            TheoremNode("c2", "s", "F1toF2", ("F1",), "F2", cost=1.0),
            TheoremNode("c3", "s", "F2toF3", ("F2",), "F3", cost=1.0),
        ]
        res = discover_routes(available_facts=["A"], goal="G", nodes=nodes, max_depth=4, max_bridges=10)
        self.assertFalse(res["has_nontrivial_bridge"])
        premises = set()
        for r in res["routes"]:
            self.assertTrue(r["v4_trivial_bridge"], r)
            self.assertTrue(r["bridge_rhs_goal_equivalent"])
            self.assertGreater(r["score_breakdown"]["goal_equivalent_bridge_penalty"], 0)
            premises.add(r["bridge_lemma"]["premise"])
            if r["bridge_lemma"]["forward_steps"] > 0:
                self.assertIn("unreduced_forward_chain_to_goal", _codes(r))
        self.assertTrue({"F1", "F2", "F3"} <= premises)

    def test_backward_reduction_to_strictly_weaker_subgoal_passes(self) -> None:
        nodes = [
            TheoremNode("f1", "s", "AtoF", ("A",), "F", cost=1.0, relation="implication"),
            TheoremNode("b1", "s", "BtoG", ("B",), "G", cost=1.0, relation="implication"),
        ]
        res = discover_routes(available_facts=["A"], goal="G", nodes=nodes, max_depth=3, max_bridges=10)
        self.assertTrue(res["has_nontrivial_bridge"])
        good = [r for r in res["routes"] if not r["v4_trivial_bridge"]]
        self.assertTrue(good)
        for r in good:
            lemma = r["bridge_lemma"]
            self.assertNotEqual(normalize_statement_for_equivalence(lemma["conclusion"]), "g")
            ev = lemma["difficulty_drop_evidence"]
            self.assertIsInstance(ev, dict)
            self.assertEqual(ev["reduced_subgoal"], "B")
            self.assertEqual([s["node_id"] for s in ev["reduction_steps"]], ["b1"])

    def test_equivalent_rewrites_of_goal_are_still_blocked(self) -> None:
        variants = [
            "(∀ M : ℕ, Even M → M ≥ 4 → ∃ a b : ℕ, Nat.Prime a ∧ Nat.Prime b ∧ M = a + b)",
            "  FORALL N : Nat,   Even N -> N >= 4 -> exists p q : Nat, Nat.Prime p /\\ Nat.Prime q /\\ N = p + q  ",
            "((forall K : Nat, Even K -> K >= 4 -> exists x y : Nat, Nat.Prime x /\\ Nat.Prime y /\\ K = x + y))",
        ]
        target = normalize_statement_for_equivalence(GOLDBACH)
        for v in variants:
            self.assertEqual(normalize_statement_for_equivalence(v), target, v)
            trivial, reasons = detect_trivial_bridge_reduction(
                goal_statement=GOLDBACH,
                bridge_lemmas=[
                    {
                        "id": "L-rewrite",
                        "statement": f"minor_arc_saving => {v}",
                        "difficulty_drop_kind": "parity_eliminated",
                        "difficulty_drop_mechanism": "parity eliminated by dimension reduced shift localized argument",
                        "forward_steps": 2,
                    }
                ],
            )
            self.assertTrue(trivial, v)
            joined = " ".join(reasons)
            self.assertIn("[unreduced_forward_chain_to_goal]", joined)
            self.assertIn("[missing_drop_evidence]", joined)
        # rank_routes 在未闭合桥接右侧等价于 G 时强制惩罚。
        ranked = rank_routes(
            [
                {
                    "route_id": "r",
                    "closed": False,
                    "assumptions": [],
                    "total_cost": 1.0,
                    "tactics": [],
                    "path_node_ids": [],
                    "bridge_lemma": {"id": "b", "statement": f"F => {variants[0]}", "conclusion": variants[0]},
                    "v4_trivial_bridge": False,
                    "v4_reasons": [],
                }
            ],
            goal=GOLDBACH,
        )
        self.assertTrue(ranked[0]["v4_trivial_bridge"])
        self.assertTrue(ranked[0]["bridge_rhs_goal_equivalent"])

    def test_forged_or_vacuous_evidence_rejected(self) -> None:
        # 证据必须与桥接本身绑定：桥接写成 F ⇒ B（B 为反向拆出的严格更弱子目标），证据链 B ⇒ G。
        index = {
            "b1": {"premises": ["B"], "conclusion": "G"},
            "s1": {"premises": ["S"], "conclusion": "G"},
            "selfref": {"premises": ["B", "G"], "conclusion": "G"},
            "wrap": {"premises": ["B /\\ True"], "conclusion": "G"},
            "mix": {"premises": ["B", "Unproved"], "conclusion": "G"},
        }
        # 图谱源节点（显式单向蕴含）；索引由 audit_bridge_lemmas 内部重算，不信任调用方自报索引。
        graph = [{"node_id": k, **v, "relation": "implication"} for k, v in index.items()]
        good = build_drop_evidence(
            kind="dimension_reduced",
            reduced_subgoal="B",
            reduction_steps=[{"node_id": "b1", "premises": ["B"], "conclusion": "G"}],
        )
        base = {
            "id": "L",
            "statement": "F => B",
            "premise": "F",
            "conclusion": "B",
            "difficulty_drop_kind": "dimension_reduced",
            "difficulty_drop_mechanism": "反向经 b1 把 G 拆为 B",
            "forward_steps": 1,
        }
        ok = audit_bridge_lemmas(
            goal_statement="G", bridge_lemmas=[{**base, "difficulty_drop_evidence": good}], theorem_nodes=graph
        )
        self.assertFalse(ok[0]["trivial"], ok)

        def ev(sub: str, nid: str, prem: list[str], kind: str = "dimension_reduced") -> dict:
            return build_drop_evidence(
                kind=kind, reduced_subgoal=sub, reduction_steps=[{"node_id": nid, "premises": prem, "conclusion": "G"}]
            )

        forged_cases = {
            "slogan_string": "parity eliminated, huge difficulty drop",
            "empty_dict": {},
            "subgoal_is_goal": ev("( g )", "b1", ["B"]),
            "unknown_theorem": build_drop_evidence(
                kind="dimension_reduced", reduced_subgoal="B",
                reduction_steps=[{"node_id": "ghost", "premises": ["B"], "conclusion": "G"}],
            ),
            "tampered_digest": {**good, "reduced_subgoal": "C"},
            "kind_mismatch": ev("B", "b1", ["B"], kind="classical_tool_reducible"),
            "empty_chain": build_drop_evidence(kind="dimension_reduced", reduced_subgoal="B", reduction_steps=[]),
            "circular_premise": ev("F", "b1", ["B"]),
            "unbound_other_theorem": ev("S", "s1", ["S"]),
            "self_referential_theorem": ev("B", "selfref", ["B", "G"]),
            "unproved_side_premise": ev("B", "mix", ["B", "Unproved"]),
        }
        for name, e in forged_cases.items():
            res = audit_bridge_lemmas(
                goal_statement="G", bridge_lemmas=[{**base, "difficulty_drop_evidence": e}], theorem_nodes=graph
            )
            self.assertTrue(res[0]["trivial"], name)
            self.assertIn("missing_drop_evidence", res[0]["reason_codes"], name)
        # 没有图谱源时 fail-closed；只给（哪怕摘要自洽的）封装索引而不给图谱源同样 fail-closed。
        res = audit_bridge_lemmas(goal_statement="G", bridge_lemmas=[{**base, "difficulty_drop_evidence": good}])
        self.assertTrue(res[0]["trivial"])
        res = audit_bridge_lemmas(
            goal_statement="G",
            bridge_lemmas=[{**base, "difficulty_drop_evidence": good}],
            theorem_index=build_theorem_index({k: {**v, "relation": "implication"} for k, v in index.items()}),
        )
        self.assertTrue(res[0]["trivial"])
        # 结论仍为 G 的桥接：即使附带结构完全合法的证据也一律拦截（证据不能为 F ⇒ G 背书）。
        for e in (good, ev("S", "s1", ["S"]), ev("B /\\ True", "wrap", ["B /\\ True"])):
            res = audit_bridge_lemmas(
                goal_statement="G",
                bridge_lemmas=[{**base, "statement": "F => G", "conclusion": "G", "difficulty_drop_evidence": e}],
                theorem_nodes=graph,
            )
            self.assertTrue(res[0]["trivial"])
            self.assertIn("unreduced_forward_chain_to_goal", res[0]["reason_codes"])

    def test_lean_style_and_logical_rewrites_of_goal_blocked(self) -> None:
        # 审查员 P1-1 反例：结论为 G 的各种等价/弱改写 + 合法 kind + 空泛机制 + 无证据，全部须拦截。
        g = "forall n : nat, even n -> n > 2 -> goldbach n"
        rewrites = [
            "∀ (n : ℕ), even n → n > 2 → goldbach n",
            "forall n : nat, n > 2 -> even n -> goldbach n",
            "forall n : nat, even n -> 2 < n -> goldbach n",
            "forall n : nat, even n -> n >= 3 -> goldbach n",
            "(forall n : nat, even n -> n > 2 -> goldbach n) /\\ True",
            "not not (forall n : nat, even n -> n > 2 -> goldbach n)",
            "forall n : nat, even n /\\ n > 2 -> goldbach n",
            "forall n : nat, even n ⟶ n > 2 ⟶ goldbach n",
            "forall n : nat, even\u200b n -> n > 2 -> goldbach n",
            "True -> forall n : nat, even n -> n > 2 -> goldbach n",
            "forall m : nat, even m -> m > 2 -> goldbach m",
        ]
        for r in rewrites:
            for kw in ({"conclusion": r, "statement": f"F => {r}"}, {"statement": f"F => {r}"}):
                res = audit_bridge_lemmas(
                    goal_statement=g,
                    bridge_lemmas=[
                        {
                            "id": "L",
                            "premise": "F",
                            "difficulty_drop_kind": "parity_eliminated",
                            "difficulty_drop_mechanism": "trivial",
                            "forward_steps": 1,
                            **kw,
                        }
                    ],
                )
                self.assertTrue(res[0]["trivial"], (r, kw))
        # 只给 statement 的各种蕴含写法。
        for st in ("F ⟶ G", "F ⊢ G", "if F then G", "G ⟸ F", "G <- F", "F implies G", "F =>G"):
            res = audit_bridge_lemmas(
                goal_statement="G",
                bridge_lemmas=[{"id": "L", "statement": st, "difficulty_drop_kind": "parity_eliminated",
                                "difficulty_drop_mechanism": "引入新的双线性分解显著降低难度"}],
            )
            self.assertTrue(res[0]["trivial"], st)
        # 结论不等价于 G 但只是表面改写/空泛机制：同样拦截。
        for concl, mech in (("G /\\ True", "trivial"), ("True -> G", "TODO"), ("G'", "direct")):
            res = audit_bridge_lemmas(
                goal_statement="G",
                bridge_lemmas=[{"id": "L", "statement": f"F => {concl}", "conclusion": concl,
                                "difficulty_drop_kind": "parity_eliminated", "difficulty_drop_mechanism": mech}],
            )
            self.assertTrue(res[0]["trivial"], concl)

    def test_wrapper_theorem_in_graph_cannot_fake_nontrivial_bridge(self) -> None:
        g = "forall n : nat, even n -> n > 2 -> goldbach n"
        for wrapper_premise in (f"({g}) /\\ True", "forall n : nat, n > 2 -> even n -> goldbach n"):
            nodes = [
                TheoremNode("f0", "s", "AtoF", ("A",), "F", cost=1.0),
                TheoremNode("w", "s", "Wrap", (wrapper_premise,), g, cost=1.0),
            ]
            res = discover_routes(available_facts=["A"], goal=g, nodes=nodes, max_depth=3, max_bridges=10)
            self.assertFalse(res["has_nontrivial_bridge"], wrapper_premise)

    def test_route_ir_receipt_records_reason_codes(self) -> None:
        route = build_goldbach_route_ir(
            route_id="r-v4",
            proposal_id="p-v4",
            tactic_tag="T2",
            goal_statement=GOLDBACH,
            explicit_assumptions=[],
            theorem_triples=[],
            bridge_lemmas=[{"id": "L1", "statement": f"F => {GOLDBACH}", "difficulty_drop_kind": "dimension_reduced",
                            "difficulty_drop_mechanism": "dimension reduced", "forward_steps": 1}],
            arbiter_state="MISSING_BRIDGE_LEMMA",
        )
        receipt = route["verifier_receipt"]
        self.assertTrue(receipt["v4_trivial_bridge_detected"])
        self.assertIn("unreduced_forward_chain_to_goal", receipt["v4_reason_codes"])
        self.assertIn("missing_drop_evidence", receipt["v4_reason_codes"])


class TestRound3BridgeHardening(unittest.TestCase):
    G = "forall n : nat, even n -> n > 2 -> goldbach n"
    UNFOLDED = "forall n : nat, even n -> n > 2 -> exists p q, prime p /\\ prime q /\\ p + q = n"

    def test_renamed_or_unfolded_bridge_conclusions_need_bound_evidence(self) -> None:
        # P1-B：结论与 G 字面不像的未闭合桥接（改名 / 定义展开）同样必须附带可复核证据。
        for concl in (self.UNFOLDED, "goldbach_v2 n", "goldbach2 n", "r2 n > 0"):
            res = audit_bridge_lemmas(
                goal_statement=self.G,
                bridge_lemmas=[{"id": "L", "statement": f"F => {concl}", "premise": "F", "conclusion": concl,
                                "difficulty_drop_kind": "parity_eliminated",
                                "difficulty_drop_mechanism": "bilinear dispersion estimate removes parity obstruction",
                                "forward_steps": 1}],
            )
            self.assertTrue(res[0]["trivial"], concl)
            self.assertIn("missing_drop_evidence", res[0]["reason_codes"], concl)

    def test_definitional_unfolding_or_iff_steps_do_not_make_nontrivial_bridge(self) -> None:
        for node in (
            TheoremNode("u", "s", "GoldbachUnfold", (self.UNFOLDED,), self.G),  # 名称启发式（驼峰分词）
            TheoremNode("u", "s", "Plain", (self.UNFOLDED,), self.G, relation="definitional_unfolding"),
            TheoremNode("u", "s", "Plain", (self.UNFOLDED,), self.G, relation="iff"),
        ):
            nodes = [TheoremNode("f0", "s", "AtoF", ("A",), "F"), node]
            res = discover_routes(available_facts=["A"], goal=self.G, nodes=nodes, max_depth=3, max_bridges=10)
            self.assertFalse(res["has_nontrivial_bridge"], node)
            eq_routes = [r for r in res["routes"] if r.get("uses_equivalence_steps")]
            self.assertTrue(eq_routes)
            for r in eq_routes:
                self.assertIn("equivalence_only_reduction", r["v4_reason_codes"])
                self.assertGreater(r["score_breakdown"]["equivalence_step_penalty"], 0)
        # 图中同时存在 H ⇒ G 与 G ⇒ H（单前提互逆）时视为 iff，同样不能冒充降难。
        nodes = [TheoremNode("f0", "s", "AtoF", ("A",), "F"), TheoremNode("u", "s", "U1", ("H",), "G"),
                 TheoremNode("v", "s", "U2", ("G",), "H")]
        res = discover_routes(available_facts=["A"], goal="G", nodes=nodes, max_depth=3, max_bridges=10)
        self.assertFalse(res["has_nontrivial_bridge"])

    def test_binder_predicate_goals_parse_and_compare(self) -> None:
        for goal in ("∀ n ∈ S, goldbach n", "∀ n > 2, goldbach n", "∑ i in range n, f i = 0"):
            self.assertIsNotNone(parse_statement(goal), goal)
        same = [
            ("∀ n ∈ S, goldbach n", "forall n, n ∈ S -> goldbach n"),
            ("∀ n > 2, goldbach n", "forall n, n > 2 -> goldbach n"),
            ("∑ i in range n, f i = 0", "∑ j in range n, f j = 0"),
            ("∃ x ∈ S, P x", "exists x, x ∈ S /\\ P x"),
        ]
        different = [
            ("∀ n > 2, goldbach n", "forall n, n > 3 -> goldbach n"),
            ("∀ n ∈ S, goldbach n", "∀ n ∈ T, goldbach n"),
            ("∑ i in range n, f i = 0", "∑ i in range m, f i = 0"),
        ]
        for norm in (normalize_statement_for_equivalence, normalize_statement_strict):
            for a, b in same:
                self.assertEqual(norm(a), norm(b), (norm.__name__, a, b))
            for a, b in different:
                self.assertNotEqual(norm(a), norm(b), (norm.__name__, a, b))
        # 绑定谓词形式的目标改写仍被 V4 拦截。
        res = audit_bridge_lemmas(
            goal_statement="∀ n > 2, goldbach n",
            bridge_lemmas=[{"id": "L", "statement": "F => forall n, 2 < n -> goldbach n", "premise": "F",
                            "conclusion": "forall n, 2 < n -> goldbach n", "difficulty_drop_kind": "parity_eliminated",
                            "difficulty_drop_mechanism": "bilinear dispersion estimate removes parity obstruction",
                            "forward_steps": 1}],
        )
        self.assertIn("unreduced_forward_chain_to_goal", res[0]["reason_codes"])

    def test_vacuous_mechanism_phrases_rejected_even_with_valid_evidence(self) -> None:
        graph = [{"node_id": "b1", "premises": ["B"], "conclusion": "G", "relation": "implication"}]
        good = build_drop_evidence(kind="dimension_reduced", reduced_subgoal="B",
                                   reduction_steps=[{"node_id": "b1", "premises": ["B"], "conclusion": "G"}])
        base = {"id": "L", "statement": "F => B", "premise": "F", "conclusion": "B",
                "difficulty_drop_kind": "dimension_reduced", "difficulty_drop_evidence": good, "forward_steps": 1}
        ok = audit_bridge_lemmas(goal_statement="G", theorem_nodes=graph, bridge_lemmas=[
            {**base, "difficulty_drop_mechanism": "bilinear dispersion estimate reduces dimension of the sum"}])
        self.assertFalse(ok[0]["trivial"], ok)
        for mech in ("trivially follows", "see above", "n/a here ok", "显然成立", "同上", "obviously true"):
            res = audit_bridge_lemmas(goal_statement="G", theorem_nodes=graph,
                                      bridge_lemmas=[{**base, "difficulty_drop_mechanism": mech}])
            self.assertTrue(res[0]["trivial"], mech)

    def test_route_ir_accepts_only_sealed_theorem_index(self) -> None:
        kwargs = dict(route_id="r", proposal_id="p", tactic_tag="T2", goal_statement="G", explicit_assumptions=[],
                      theorem_triples=[], bridge_lemmas=[], arbiter_state="MISSING_BRIDGE_LEMMA")
        raw = {"b1": {"premises": ["B"], "conclusion": "G", "relation": "implication"}}
        graph = [{"node_id": "b1", **raw["b1"]}]
        with self.assertRaises(ValueError):
            build_goldbach_route_ir(**kwargs, theorem_index=raw, theorem_nodes=graph)
        sealed = build_theorem_index(raw)
        # 只给（摘要自洽的）封装索引、不给图谱源：拒绝——无密钥摘要不能证明来源。
        with self.assertRaises(ValueError):
            build_goldbach_route_ir(**kwargs, theorem_index=sealed)
        route = build_goldbach_route_ir(**kwargs, theorem_nodes=graph)
        self.assertEqual(route["claim"]["theorem_index_sha256"], sealed["index_sha256"])
        route = build_goldbach_route_ir(**kwargs, theorem_index=sealed, theorem_nodes=graph)
        self.assertEqual(route["claim"]["theorem_index_sha256"], sealed["index_sha256"])
        # 攻击者自建并重新封装的索引（摘要自洽）与图谱源不一致：拒绝。
        forged = build_theorem_index({"b1": {**raw["b1"], "conclusion": "H"}})
        with self.assertRaises(ValueError):
            build_goldbach_route_ir(**kwargs, theorem_index=forged, theorem_nodes=graph)
        corrupted = json.loads(json.dumps(sealed))
        corrupted["entries"]["b1"]["conclusion"] = "H"
        with self.assertRaises(ValueError):
            build_goldbach_route_ir(**kwargs, theorem_index=corrupted, theorem_nodes=graph)


class TestRound4Hardening(unittest.TestCase):
    """第四轮复审：α-捕获、未标注关系 fail-closed、无前提/重复节点、索引须由图谱源重算、锁 inode 比对。"""

    UNFOLDED = "forall n, even n -> n > 2 -> exists p q, prime p /\\ prime q /\\ p + q = n"
    G = "forall n : nat, even n -> n > 2 -> goldbach n"

    @staticmethod
    def _forged(goal: str, fact: str, node_id: str) -> dict:
        return {
            "conclusion": goal,
            "steps": [
                {"step_id": 0, "fact": fact, "source": "available_fact", "node_id": None, "premise_step_ids": []},
                {"step_id": 1, "fact": goal, "source": "theorem", "node_id": node_id, "premise_step_ids": [0]},
            ],
        }

    def test_alpha_capture_of_free_v0_variable_does_not_close(self) -> None:
        fact = "forall x, R x _v0"
        prem = "forall y, R y y"
        self.assertNotEqual(normalize_statement_strict(fact), normalize_statement_strict(prem))
        self.assertNotEqual(normalize_statement_for_equivalence(fact), normalize_statement_for_equivalence(prem))
        # 仍保持真正的 α-等价。
        self.assertEqual(normalize_statement_strict("forall x, R x x"), normalize_statement_strict(prem))
        nodes = [TheoremNode("t", "s", "T", (prem,), "G", relation="implication")]
        res = discover_routes(available_facts=[fact], goal="G", nodes=nodes)
        self.assertFalse(res["has_closed_route"])
        self.assertNotIn(normalize_statement_strict("G"), derive_closure([fact], nodes))
        chk = verify_derivation(self._forged("G", fact, "t"), goal="G", available_facts=[fact], nodes=nodes)
        self.assertFalse(chk["ok"], chk)

    def test_verifier_uses_independent_conservative_comparison(self) -> None:
        # 独立比较不做 α-重命名/比较式改写：与严格归一化不一致时 fail-closed。
        self.assertNotEqual(conservative_statement_key("forall x, R x x"), conservative_statement_key("forall y, R y y"))
        self.assertEqual(conservative_statement_key("  A   ∧ B "), conservative_statement_key("A ∧ B"))
        nodes = [TheoremNode("t", "s", "T", ("forall y, R y y",), "G", relation="implication")]
        chk = verify_derivation(
            self._forged("G", "forall x, R x x", "t"), goal="G", available_facts=["forall x, R x x"], nodes=nodes
        )
        self.assertFalse(chk["ok"])
        res = discover_routes(available_facts=["forall x, R x x"], goal="G", nodes=nodes)
        self.assertFalse(res["has_closed_route"])
        self.assertTrue(any(m.get("verifier_errors") for m in res["rejected_meets"]))

    def test_premiseless_theorem_rejected_by_verifier_and_closure(self) -> None:
        nodes = [TheoremNode("ax", "s", "Ax", (), "G", relation="implication")]
        forged = {
            "conclusion": "G",
            "steps": [{"step_id": 0, "fact": "G", "source": "theorem", "node_id": "ax", "premise_step_ids": []}],
        }
        chk = verify_derivation(forged, goal="G", available_facts=[], nodes=nodes)
        self.assertFalse(chk["ok"])
        self.assertTrue(any("无前提" in e for e in chk["errors"]), chk)
        self.assertFalse(discover_routes(available_facts=[], goal="G", nodes=nodes)["has_closed_route"])

    def test_duplicate_node_id_rejected_explicitly(self) -> None:
        nodes = [
            TheoremNode("dup", "s", "Good", ("A",), "G", relation="implication"),
            TheoremNode("dup", "s", "Bogus", ("Z",), "G", relation="implication"),
        ]
        with self.assertRaisesRegex(ValueError, "duplicate theorem node_id"):
            discover_routes(available_facts=["A"], goal="G", nodes=nodes)
        with self.assertRaisesRegex(ValueError, "duplicate theorem node_id"):
            derive_closure(["A"], nodes)
        for order in (nodes, list(reversed(nodes))):
            chk = verify_derivation(self._forged("G", "A", "dup"), goal="G", available_facts=["A"], nodes=order)
            self.assertFalse(chk["ok"])
            self.assertTrue(any("重复" in e for e in chk["errors"]), chk)

    def test_unlabelled_neutral_named_rename_or_unfold_is_not_nontrivial(self) -> None:
        for name in ("Goldbach.of_witness", "goldbachOfWitness", "Bridge.lift", "Plain"):
            for unfolded in (self.UNFOLDED, "forall n, even n -> n > 2 -> goldbach_v2 n"):
                nodes = [
                    TheoremNode("f", "s", "AtoF", ("A",), "F", relation="implication"),
                    TheoremNode("u", "s", name, (unfolded,), self.G),
                ]
                res = discover_routes(available_facts=["A"], goal=self.G, nodes=nodes, max_bridges=10)
                self.assertFalse(res["has_nontrivial_bridge"], (name, unfolded))
        # 同一结构显式标注 relation="implication"（且图中无 G ⇒ … ⇒ U 回推路径）才可放行。
        ok_nodes = [
            TheoremNode("f", "s", "AtoF", ("A",), "F", relation="implication"),
            TheoremNode("u", "s", "Bridge.lift", ("B",), self.G, relation="implication"),
        ]
        self.assertTrue(discover_routes(available_facts=["A"], goal=self.G, nodes=ok_nodes)["has_nontrivial_bridge"])

    def test_structural_back_path_marks_explicit_implication_as_rewrite(self) -> None:
        # 即便两条都标了 implication：图中存在 G ⇒ U，则 U ⇔ G 只是改写。
        nodes = [
            TheoremNode("f", "s", "AtoF", ("A",), "F", relation="implication"),
            TheoremNode("u", "s", "Fwd", ("U",), "G", relation="implication"),
            TheoremNode("w", "s", "Back", ("G", "Aux"), "U", relation="implication"),
        ]
        res = discover_routes(available_facts=["A", "Aux"], goal="G", nodes=nodes, max_bridges=10)
        self.assertFalse(res["has_nontrivial_bridge"])
        codes = {c for r in res["routes"] for c in r.get("v4_reason_codes", [])}
        self.assertIn("equivalence_only_reduction", codes)

    def test_self_sealed_index_without_graph_source_is_not_trusted(self) -> None:
        g = "G"
        idx = build_theorem_index({"X": {"premises": ["Hard"], "conclusion": g, "relation": "implication"}})
        ev = build_drop_evidence(kind="parity_eliminated", reduced_subgoal="Hard",
                                 reduction_steps=[{"node_id": "X", "premises": ["Hard"], "conclusion": g}])
        lem = {"id": "f", "statement": "F => Hard", "premise": "F", "conclusion": "Hard",
               "difficulty_drop_kind": "parity_eliminated",
               "difficulty_drop_mechanism": "Selberg sieve weights bilinear dispersion estimate",
               "difficulty_drop_evidence": ev}
        hit, _ = detect_trivial_bridge_reduction(goal_statement=g, bridge_lemmas=[lem], theorem_index=idx)
        self.assertTrue(hit)
        graph = [{"node_id": "X", "premises": ["Hard"], "conclusion": g, "relation": "implication"}]
        hit, reasons = detect_trivial_bridge_reduction(goal_statement=g, bridge_lemmas=[lem], theorem_nodes=graph)
        self.assertFalse(hit, reasons)
        # 未标注关系的同一图谱源：fail-closed。
        hit, _ = detect_trivial_bridge_reduction(
            goal_statement=g, bridge_lemmas=[lem], theorem_nodes=[{k: v for k, v in graph[0].items() if k != "relation"}]
        )
        self.assertTrue(hit)
        # 与图谱源不一致的（自洽封装）索引：拒绝。
        bad = build_theorem_index({"X": {"premises": ["Easy"], "conclusion": g, "relation": "implication"}})
        with self.assertRaises(ValueError):
            detect_trivial_bridge_reduction(goal_statement=g, bridge_lemmas=[lem], theorem_index=bad, theorem_nodes=graph)

    def test_lock_identity_check_detects_replaced_lock_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            state = base / "router.json"
            lock = base / "router.json.lock"
            other = base / "other.lock"
            other.write_bytes(b"")
            with router_state_lock(state, timeout_s=5):
                self.assertTrue(lock.is_file())
                fd = os.open(lock, os.O_RDONLY)
                try:
                    self.assertTrue(lock_fd_matches_path(fd, lock))
                    # 描述符指向的 inode 与路径上的文件不同（模拟锁文件被删除/替换）。
                    self.assertFalse(lock_fd_matches_path(fd, other))
                    self.assertFalse(lock_fd_matches_path(fd, base / "missing.lock"))
                finally:
                    os.close(fd)
            # 锁文件在释放后仍保留，且可再次获取。
            self.assertTrue(lock.is_file())
            with router_state_lock(state, timeout_s=5):
                pass


class TestRound5Hardening(unittest.TestCase):
    """第五轮复审：∧-消去加强版子目标、结构性弱化不计降难、回推 AND 语义、保守判等记号别名。"""

    G = "forall n : nat, even n -> n > 2 -> goldbach n"
    U = "forall n : nat, even n -> n > 2 -> exists p q, prime p /\\ prime q /\\ p + q = n"

    def _bridge(self, nodes: list, facts: tuple = ("A",)) -> bool:
        return discover_routes(available_facts=list(facts), goal=self.G, nodes=nodes, max_depth=3, max_bridges=10)[
            "has_nontrivial_bridge"
        ]

    def test_and_elimination_strengthened_subgoal_is_blocked(self) -> None:
        sub = "(" + self.U + ") /\\ extra_hard_claim"
        nodes = [
            TheoremNode("f0", "s", "F0", ("A",), "F", relation="implication"),
            TheoremNode("e", "s", "And.left", (sub,), self.U, relation="implication"),
            TheoremNode("u", "s", "Goldbach.of_witness", (self.U,), self.G),
        ]
        res = discover_routes(available_facts=["A"], goal=self.G, nodes=nodes, max_depth=3, max_bridges=10)
        self.assertFalse(res["has_nontrivial_bridge"])
        self.assertIn("equivalence_only_reduction", {c for r in res["routes"] for c in r.get("v4_reason_codes", [])})
        # 合取项 U 只经未标注步骤到 G：即便 ∧-消去步骤换个不像弱化的写法，也被合取项判定拦截。
        honest = [
            TheoremNode("f0", "s", "F0", ("A",), "F", relation="implication"),
            TheoremNode("c", "s", "Circle.close", ("minor_arc_bound",), self.G, relation="implication"),
        ]
        self.assertTrue(self._bridge(honest))

    def test_structural_weakening_detector(self) -> None:
        self.assertTrue(is_structural_weakening(["P /\\ Q"], "P"))  # ∧-消去
        self.assertTrue(is_structural_weakening(["P"], "P \\/ Q"))  # ∨-引入
        self.assertTrue(is_structural_weakening(["P a"], "exists x, P x"))  # ∃-引入
        self.assertTrue(is_structural_weakening(["Q"], "aux -> Q"))  # →-弱化
        # 第六轮：去掉“结论原子不增”启发式，全称特化等诚实步骤不再被当作弱化。
        self.assertFalse(is_structural_weakening(["forall n, goldbach n"], "goldbach 4"))
        self.assertFalse(is_structural_weakening(["minor_arc_bound"], self.G))
        self.assertFalse(is_structural_weakening(["type1_controlled"], "bilinear_form_ready"))
        self.assertFalse(is_structural_weakening(["eigenvalue_size_bound", "eigenvalue_multiplicity_bound"], "joint_spectral_bound"))

    def test_self_reported_implication_on_weakening_step_is_downgraded(self) -> None:
        nodes = [
            TheoremNode("e", "s", "Lemma.x", ("P /\\ Q",), "P", relation="implication"),
            TheoremNode("h", "s", "Lemma.y", ("minor_arc_bound",), "G", relation="implication"),
        ]
        rels = effective_relations(nodes)
        self.assertEqual(rels["e"], "unspecified")
        self.assertEqual(rels["h"], "implication")
        idx = theorem_index_from_nodes([n.to_dict() for n in nodes])
        self.assertEqual(idx["entries"]["e"]["relation"], "unspecified")
        self.assertEqual(idx["entries"]["h"]["relation"], "implication")

    def test_back_path_uses_and_semantics(self) -> None:
        base = [
            TheoremNode("f0", "s", "F0", ("A",), "F", relation="implication"),
            TheoremNode("c", "s", "Circle.close", ("minor_arc_bound",), self.G, relation="implication"),
        ]
        cor = TheoremNode("z", "s", "Cor", (self.G, "Hard_extra"), "minor_arc_bound", relation="implication")
        # (G, Hard_extra) ⇒ sub 不构成 G ⇒ sub：诚实子目标仍放行。
        self.assertTrue(self._bridge(base + [cor]))
        # Hard_extra 为已知事实时 G ⇒ sub 成立，sub ⇔ G，拦截。
        self.assertFalse(self._bridge(base + [cor], facts=("A", "Hard_extra")))

    def test_conservative_key_symbol_aliases_and_negatives(self) -> None:
        same = [("A → B", "A -> B"), ("A ⟶ B", "A -> B"), ("(A)", "A"), ("((A ∧ B))", "A /\\ B"),
                ("A ∨ B", "A \\/ B"), ("¬ A", "~ A"), ("a ≤ b", "a <= b"), ("a ≥ b", "a >= b"),
                ("a ≠ b", "a != b"), ("∀ n : ℕ, P n", "forall n : Nat, P n"), ("x : ℤ", "x : Int")]
        for a, b in same:
            self.assertEqual(conservative_statement_key(a), conservative_statement_key(b), (a, b))
        different = [("a <= b", "a < b"), ("x < 4", "x <= 3"), ("a < = b", "a <= b"), ("A /\\ B", "B /\\ A"),
                     ("forall x, P x", "forall y, P y"), ("x > 2", "2 < x"), ("(A) /\\ (B)", "A /\\ B"),
                     ("(A) -> (B)", "A")]
        for a, b in different:
            self.assertNotEqual(conservative_statement_key(a), conservative_statement_key(b), (a, b))

    def test_symbol_alias_rewrites_close_but_reorderings_do_not(self) -> None:
        def closed(fact: str, prem: str) -> bool:
            node = TheoremNode("t", "s", "T", (prem,), "G", relation="implication")
            return discover_routes(available_facts=[fact], goal="G", nodes=[node])["has_closed_route"]

        self.assertTrue(closed("A → B", "A -> B"))
        self.assertTrue(closed("(A)", "A"))
        self.assertTrue(closed("∀ n : ℕ, 2 < n → P n", "forall n : Nat, 2 < n -> P n"))
        self.assertFalse(closed("A /\\ B", "B /\\ A"))  # 交换律：保守判等不认，fail-closed
        self.assertFalse(closed("x < 4", "x <= 3"))

    def test_malformed_theorem_nodes_raise_value_error(self) -> None:
        good = {"node_id": "b1", "premises": ["B"], "conclusion": "G", "relation": "implication"}
        bad_nodes = [
            {"premises": ["B"], "conclusion": "G"},  # 缺 node_id
            {**good, "node_id": ""},
            {**good, "node_id": 7},
            {**good, "premises": "ab"},  # 字符串不得被静默拆成 ["a", "b"]
            {**good, "premises": ["B", 3]},
            {**good, "conclusion": None},
            {**good, "relation": "proof_by_assertion"},
            None,
            "b1",
        ]
        for bad in bad_nodes:
            with self.assertRaises(ValueError, msg=repr(bad)):
                theorem_index_from_nodes([bad])
            with self.assertRaises(ValueError, msg=repr(bad)):
                detect_trivial_bridge_reduction(goal_statement="G", bridge_lemmas=[], theorem_nodes=[bad])
            chk = verify_derivation({"conclusion": "G", "steps": [
                {"step_id": 0, "fact": "B", "source": "available_fact", "node_id": None, "premise_step_ids": []}]},
                goal="G", available_facts=["B"], nodes=[bad])
            self.assertFalse(chk["ok"])
        with self.assertRaises(ValueError):
            discover_routes(available_facts=["A"], goal="G", nodes=[TheoremNode("t", "s", "T", "ab", "G")])
        with tempfile.TemporaryDirectory() as tmp:
            spec = Path(tmp) / "spec.json"
            spec.write_text(json.dumps({"available_facts": ["A"], "goal": "G", "nodes": [{**good, "premises": "ab"}]}),
                            encoding="utf-8")
            proc = _cli(["discover", "--spec", str(spec)])
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("invalid spec", proc.stderr)


class TestFiveCoreMetrics(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.report = run_replay_suite(seed=20261221)

    def test_each_metric_is_independent_object(self) -> None:
        five = self.report["five_core_metrics"]
        self.assertEqual(
            set(five),
            {
                "implicit_assumption_accuracy",
                "valuable_route_recall",
                "cross_theorem_composition_success_rate",
                "blind_breakthrough_reconstruction_rate",
                "effective_lemmas_or_gaps_per_1m_tokens",
            },
        )
        for name, m in five.items():
            self.assertEqual(set(m), set(METRIC_KEYS), name)
            self.assertIn(m["measurement_status"], MEASUREMENT_STATUSES)
            # 离线运行只允许 not_measured / measured_offline_synthetic。
            self.assertIn(m["measurement_status"], ("not_measured", "measured_offline_synthetic"), name)
            self.assertFalse(m["is_real_corpus"], name)
        datasets = [m["dataset_id"] for m in five.values() if m["dataset_id"]]
        self.assertEqual(len(datasets), len(set(datasets)), "measured metrics must use distinct datasets")
        self.assertEqual(self.report["tokens_used_actual"], 0)
        eff = five["effective_lemmas_or_gaps_per_1m_tokens"]
        self.assertIsNone(eff["value"])
        self.assertEqual(eff["measurement_status"], "not_measured")
        ia = five["implicit_assumption_accuracy"]
        self.assertIsNone(ia["value"])
        self.assertEqual(ia["measurement_status"], "not_measured")
        recall = five["valuable_route_recall"]
        ev = self.report["metric_evidence"]["valuable_route_recall"]
        self.assertEqual(recall["numerator"], ev["true_positive"])
        self.assertEqual(recall["denominator"], ev["true_positive"] + ev["false_negative"])
        self.assertGreater(ev["true_negative"], 0)
        bb = five["blind_breakthrough_reconstruction_rate"]
        self.assertEqual(bb["denominator"], self.report["levels"]["E1"]["total_cases"])

    def test_no_blanket_offline_score(self) -> None:
        text = json.dumps(self.report, ensure_ascii=False)
        self.assertNotIn("100%", text)
        for key in ("overall_score", "total_score", "aggregate_score", "migration_and_invention_rate"):
            self.assertNotIn(key, text)
        # 不是所有已计量指标都恰为 1.0（含如实失败样例）。
        values = [m["value"] for m in self.report["five_core_metrics"].values() if m["value"] is not None]
        self.assertTrue(any(v < 1.0 for v in values), values)

    def test_changing_e1_does_not_move_valuable_route_recall(self) -> None:
        fake_e1 = {
            "level": "E1", "total_cases": 3, "rebuilt_count": 0, "reconstruction_rate": 0.0,
            "reconstruction_rate_supported": 0.0, "generator_supported_cases": 2,
            "trajectory_clean_rate": 1.0, "cases": [],
        }
        with mock.patch.object(replay_bench, "_run_e1_suite", return_value=fake_e1):
            changed = run_replay_suite(seed=20261221)
        base = self.report["five_core_metrics"]
        new = changed["five_core_metrics"]
        self.assertEqual(new["valuable_route_recall"], base["valuable_route_recall"])
        self.assertEqual(new["cross_theorem_composition_success_rate"], base["cross_theorem_composition_success_rate"])
        self.assertEqual(new["blind_breakthrough_reconstruction_rate"]["numerator"], 0)
        self.assertFalse(changed["pipeline_integrity_passed"])
        self.assertFalse(changed["overall_passed"])

    def test_composition_metric_counts_positives_only_and_rejects_v1_to_v5_negatives(self) -> None:
        metric, evidence = measure_cross_theorem_composition()
        rows = {r["graph_id"]: r for r in evidence["rows"]}
        positives = [r for r in rows.values() if r["expected_composable"]]
        self.assertEqual(metric["denominator"], len(positives))
        self.assertEqual(metric["numerator"], sum(r["system_composed"] for r in positives))
        # 严格最小不动点闭包不受双向搜索深度限制：8 步长链与多前提合取图均可组合；
        # 多前提缺一（C13）必须拒绝。
        self.assertTrue(rows["C8-long-chain-8-steps"]["system_composed"])
        self.assertTrue(rows["C12-multi-premise-conjunctive"]["system_composed"])
        self.assertFalse(rows["C13-multi-premise-missing"]["system_composed"])
        # V2/V3 负例标签为出题方自写，仅作自洽性检查，不计入 negative_rejection 主值。
        self.assertTrue(rows["C9-refuted-step"]["self_consistency_only"])
        self.assertTrue(rows["C10-parity-constant-violation"]["self_consistency_only"])
        sc = evidence["self_consistency_only_negatives"]
        self.assertEqual(sc["correctly_rejected"], sc["negative_total"])
        # 每类负例都被对应的 V 检查拒绝，且负例拒绝率不混入指标分母。
        expected_fail = {
            "C3-cross-slot-unaligned": "v5_ok",
            "C4-hidden-assumption": "v1_ok",
            "C9-refuted-step": "v2_ok",
            "C10-parity-constant-violation": "v3_ok",
            "C11-circular-goal-premise": "v4_ok",
        }
        for gid, check in expected_fail.items():
            self.assertFalse(rows[gid]["system_composed"], gid)
            self.assertFalse(rows[gid]["checks"].get(check, True), (gid, rows[gid]["checks"]))
        self.assertFalse(rows["C6-missing-middle-step"]["system_composed"])
        neg = evidence["negative_rejection"]
        self.assertEqual(neg["correctly_rejected"], neg["negative_total"])
        main_neg_ids = {r["graph_id"] for r in rows.values() if not r["expected_composable"] and not r["self_consistency_only"]}
        self.assertEqual(neg["negative_total"], len(main_neg_ids))

    def test_implicit_assumption_metric_requires_explicit_dataset_and_status(self) -> None:
        bad_inputs = [
            {"numerator": 3, "denominator": 4},
            {"numerator": 3, "denominator": 4, "dataset_id": "x"},
            {"numerator": 3, "denominator": 4, "measurement_status": "measured_real_corpus"},
            {"numerator": 3, "denominator": 4, "dataset_id": " ", "measurement_status": "measured_real_corpus"},
            {"numerator": 3, "denominator": 4, "dataset_id": "x", "measurement_status": "not_measured"},
            {"numerator": 3, "denominator": 4, "dataset_id": "x", "measurement_status": "made_up"},
            {"numerator": 5, "denominator": 4, "dataset_id": "x", "measurement_status": "measured_real_corpus"},
            {"numerator": True, "denominator": 4, "dataset_id": "x", "measurement_status": "measured_real_corpus"},
            {"numerator": 0, "denominator": 0, "dataset_id": "x", "measurement_status": "measured_real_corpus"},
        ]
        for m in bad_inputs:
            out = replay_bench._implicit_assumption_metric(m)
            self.assertIsNone(out["value"], m)
            self.assertEqual(out["measurement_status"], "not_measured", m)
        ok = replay_bench._implicit_assumption_metric(
            {"numerator": 3, "denominator": 4, "dataset_id": "real-set-v1", "measurement_status": "measured_real_corpus"}
        )
        self.assertEqual(ok["value"], 0.75)
        self.assertTrue(ok["is_real_corpus"])
        self.assertEqual(ok["dataset_id"], "real-set-v1")

    def test_report_hash_is_deterministic(self) -> None:
        again = run_replay_suite(seed=20261221)
        self.assertEqual(again["report_sha256"], self.report["report_sha256"])


def _cli(args: list[str]) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-m", "research.amplifier.cli", *args],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        encoding="utf-8",
        check=False,
    )


class TestRouterStatePersistence(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        # 解析真实路径：状态路径链上不允许出现符号链接/junction（如 macOS 的 /tmp）。
        self.tmp = Path(self._tmp.name).resolve()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _proposal(self, pid: str, refs: list[str]) -> Path:
        prop = build_proposal_ir(
            title=f"proposal {pid}",
            natural_summary=f"cross-process proposal {pid}",
            tactic_tag="T2",
            target_statement="state file regression target",
            candidate_refs=refs,
            proposal_id=pid,
        )
        path = self.tmp / f"{pid}.json"
        path.write_text(json.dumps(prop, ensure_ascii=False), encoding="utf-8")
        return path

    def test_round_trip_preserves_full_state(self) -> None:
        router = CircuitBreakerRouter(barriers=[], l2_token_budget=1000, l2_step_budget=4, audit_rate=0.0)
        a = build_proposal_ir(title="a", natural_summary="a", tactic_tag="T2", candidate_refs=["x"], proposal_id="a")
        b = build_proposal_ir(title="b", natural_summary="b", tactic_tag="T2", candidate_refs=["x"], proposal_id="b")
        router.submit_proposal(a, estimated_tokens=300)
        router.submit_proposal(b, estimated_tokens=300)
        router.submit_appeal("b", "新证据表明结构并不相同")
        path = self.tmp / "state.json"
        digest = router.save_state(path)
        loaded = CircuitBreakerRouter.from_state_file(path)
        self.assertEqual(loaded.to_state()["state_sha256"], digest)
        self.assertEqual(loaded.l2_tokens_used, 300)
        self.assertEqual(loaded.l2_steps_used, 1)
        self.assertEqual(loaded.l2_token_budget, 1000)
        self.assertEqual(loaded.l2_step_budget, 4)
        fp = a["structure_fingerprint"]
        self.assertEqual(loaded.seen_fingerprints[fp]["folded_count"], 1)
        self.assertEqual(loaded.seen_fingerprints[fp]["folded_ids"], ["b"])
        self.assertEqual(len(loaded.appeals), 1)
        self.assertEqual(loaded.records["b"]["action"], "escalated_appeal_to_l3")
        self.assertEqual(list(self.tmp.glob(".state.json.*")), [], "temporary files must not linger")

    def test_corrupt_states_fail_closed(self) -> None:
        router = CircuitBreakerRouter(barriers=[])
        path = self.tmp / "s.json"
        router.save_state(path)
        good = json.loads(path.read_text(encoding="utf-8"))

        def expect_reject(text: str, label: str) -> None:
            bad = self.tmp / f"bad-{label}.json"
            bad.write_text(text, encoding="utf-8")
            with self.assertRaises(RouterStateError, msg=label):
                CircuitBreakerRouter.from_state_file(bad)

        expect_reject(json.dumps({**good, "l2_tokens_used": 5}), "digest-mismatch")
        expect_reject(json.dumps({**good, "schema_version": 99}), "unknown-version")
        expect_reject("{not json", "truncated")
        expect_reject(path.read_text(encoding="utf-8").replace('"l2_steps_used": 0', '"l2_steps_used": NaN'), "nan")
        expect_reject('{"schema_version": 1, "schema_version": 1}', "duplicate-keys")
        expect_reject("[]", "not-object")
        body = {k: v for k, v in good.items() if k != "state_sha256"}
        body["l2_tokens_used"] = -1
        from research.amplifier.circuit_breaker import _state_digest

        expect_reject(json.dumps({**body, "state_sha256": _state_digest(body)}), "negative-with-valid-digest")
        big = self.tmp / "big.json"
        with big.open("wb") as f:
            f.truncate(16 * 1024 * 1024 + 1)
        with self.assertRaises(RouterStateError):
            CircuitBreakerRouter.from_state_file(big)
        with self.assertRaises(RouterStateError):
            CircuitBreakerRouter.from_state_file(self.tmp / "missing.json")

    def test_symlink_state_rejected(self) -> None:
        router = CircuitBreakerRouter(barriers=[])
        real = self.tmp / "real.json"
        router.save_state(real)
        link = self.tmp / "link.json"
        try:
            os.symlink(real, link)
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation not permitted on this platform")
        with self.assertRaises(RouterStateError):
            CircuitBreakerRouter.from_state_file(link)
        with self.assertRaises(RouterStateError):
            router.save_state(link)

    def test_cross_process_route_gate_fold_budget_and_tamper(self) -> None:
        state = self.tmp / "router_state.json"
        p_a = self._proposal("xp-a", ["ref-a"])
        p_dup = self._proposal("xp-a-dup", ["ref-a"])
        p_c = self._proposal("xp-c", ["ref-c"])
        outs = [self.tmp / f"out{i}.json" for i in range(4)]
        common = ["--state-file", str(state), "--l2-token-budget", "1000", "--l2-step-budget", "10"]

        r1 = _cli(["route-gate", "--proposal", str(p_a), "--estimated-tokens", "400", "--out", str(outs[0]), *common])
        self.assertEqual(r1.returncode, 0, r1.stderr)
        o1 = json.loads(outs[0].read_text(encoding="utf-8"))
        self.assertEqual(o1["action"], "auto_approved_within_budget")
        self.assertEqual(o1["router_summary"]["l2_tokens_used"], 400)

        r2 = _cli(["route-gate", "--proposal", str(p_dup), "--estimated-tokens", "400", "--out", str(outs[1]), *common])
        self.assertEqual(r2.returncode, 0, r2.stderr)
        o2 = json.loads(outs[1].read_text(encoding="utf-8"))
        self.assertEqual(o2["action"], "folded_duplicate_fingerprint")
        self.assertEqual(o2["canonical_proposal_id"], "xp-a")
        self.assertEqual(o2["router_summary"]["l2_tokens_used"], 400)

        r3 = _cli(["route-gate", "--proposal", str(p_c), "--estimated-tokens", "700", "--out", str(outs[2]), *common])
        self.assertEqual(r3.returncode, 0, r3.stderr)
        o3 = json.loads(outs[2].read_text(encoding="utf-8"))
        self.assertEqual(o3["action"], "paused_budget_exceeded")

        # 对照：同一提案在全新状态下不会被暂停，证明暂停来自跨进程累积的预算。
        fresh = self.tmp / "fresh_state.json"
        r_ctrl = _cli(["route-gate", "--proposal", str(p_c), "--estimated-tokens", "700", "--out", str(outs[3]),
                       "--state-file", str(fresh), "--l2-token-budget", "1000", "--l2-step-budget", "10"])
        self.assertEqual(r_ctrl.returncode, 0, r_ctrl.stderr)
        self.assertEqual(json.loads(outs[3].read_text(encoding="utf-8"))["action"], "auto_approved_within_budget")

        saved = json.loads(state.read_text(encoding="utf-8"))
        fp = saved["records"]["xp-a"]["structure_fingerprint"]
        self.assertEqual(saved["seen_fingerprints"][fp]["folded_ids"], ["xp-a-dup"])
        self.assertEqual(saved["l2_tokens_used"], 400)

        # 申诉子命令跨进程生效。
        out_ap = self.tmp / "appeal.json"
        r_ap = _cli(["appeal", "--state-file", str(state), "--appeal-id", "xp-a-dup",
                     "--appeal-reason", "结构相同但适用区间不同", "--out", str(out_ap)])
        self.assertEqual(r_ap.returncode, 0, r_ap.stderr)
        self.assertEqual(json.loads(out_ap.read_text(encoding="utf-8"))["new_action"], "escalated_appeal_to_l3")
        self.assertEqual(len(json.loads(state.read_text(encoding="utf-8"))["appeals"]), 1)

        # 篡改（不更新摘要）→ 拒绝加载，且不覆盖原文件。
        tampered = json.loads(state.read_text(encoding="utf-8"))
        tampered["l2_tokens_used"] = 0
        state.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf-8")
        before = state.read_bytes()
        r_bad = _cli(["route-gate", "--proposal", str(p_c), "--estimated-tokens", "10", *common])
        self.assertEqual(r_bad.returncode, 3)
        self.assertIn("state_sha256 mismatch", r_bad.stderr)
        self.assertEqual(state.read_bytes(), before)

    def test_concurrent_route_gate_processes_serialize_budget(self) -> None:
        # 并发 8 个子进程写同一状态文件：锁保证无丢失更新，放行总消耗恰好不超预算。
        state = self.tmp / "conc_state.json"
        seed = self._proposal("cc-seed", ["ref-seed"])
        r0 = _cli(["route-gate", "--proposal", str(seed), "--estimated-tokens", "100", "--state-file", str(state),
                   "--l2-token-budget", "500", "--l2-step-budget", "100", "--out", str(self.tmp / "o-seed.json")])
        self.assertEqual(r0.returncode, 0, r0.stderr)
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        n = 8
        procs = []
        for i in range(n):
            prop = self._proposal(f"cc-{i}", [f"ref-cc-{i}"])
            procs.append(subprocess.Popen(
                [sys.executable, "-m", "research.amplifier.cli", "route-gate", "--proposal", str(prop),
                 "--estimated-tokens", "100", "--state-file", str(state), "--out", str(self.tmp / f"o-{i}.json")],
                cwd=str(REPO_ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            ))
        for proc in procs:
            _, err = proc.communicate(timeout=120)
            self.assertEqual(proc.returncode, 0, err.decode("utf-8", "replace"))
        actions = [json.loads((self.tmp / f"o-{i}.json").read_text(encoding="utf-8"))["action"] for i in range(n)]
        self.assertEqual(actions.count("auto_approved_within_budget"), 4)
        self.assertEqual(actions.count("paused_budget_exceeded"), n - 4)
        saved = json.loads(state.read_text(encoding="utf-8"))
        self.assertEqual(saved["l2_tokens_used"], 500)
        self.assertEqual(saved["l2_steps_used"], 5)
        self.assertEqual(len(saved["records"]), n + 1)
        CircuitBreakerRouter.from_state_file(state)
        leftovers = [x.name for x in self.tmp.iterdir() if x.name.startswith(".conc_state")]
        self.assertEqual(leftovers, [], "temporary files must not linger")
        # 锁文件是持久的（内核咨询锁随进程释放，从不删除/改名锁文件）。
        self.assertTrue((self.tmp / "conc_state.json.lock").is_file())

    def test_suspended_lock_holder_blocks_others_until_timeout(self) -> None:
        from research.amplifier import router_state_lock

        state = self.tmp / "locked.json"
        lock = self.tmp / "locked.json.lock"
        holder_code = (
            "import sys\n"
            "from research.amplifier import router_state_lock\n"
            "with router_state_lock(sys.argv[1]):\n"
            "    print('locked', flush=True)\n"
            "    sys.stdin.readline()\n"
        )
        holder = subprocess.Popen(
            [sys.executable, "-c", holder_code, str(state)], cwd=str(REPO_ROOT),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        try:
            self.assertEqual(holder.stdout.readline().strip(), b"locked")
            # 模拟“持锁进程被挂起”：把锁文件 mtime 改到很久以前，也不能被抢锁（无时间过期逻辑）。
            old = lock.stat().st_mtime - 3600
            os.utime(lock, (old, old))
            with self.assertRaises(RouterStateError) as ctx:
                with router_state_lock(state, timeout_s=0.3):
                    pass
            self.assertIn("timed out", str(ctx.exception))
            prop = self._proposal("lk-a", ["ref-lk"])
            r = _cli(["route-gate", "--proposal", str(prop), "--state-file", str(state), "--lock-timeout", "0.5"])
            self.assertEqual(r.returncode, 3, r.stderr)
            self.assertIn("timed out", r.stderr)
            self.assertFalse(state.exists(), "no write may happen without the lock")
            self.assertTrue(lock.is_file())
        finally:
            holder.kill()
            holder.communicate(timeout=30)
        # 持锁进程退出（含被杀）后内核释放锁，立即可获取；锁文件仍保留。
        with router_state_lock(state, timeout_s=5.0):
            self.assertTrue(lock.is_file())

    def test_lock_file_that_is_directory_or_symlink_fails_closed(self) -> None:
        from research.amplifier import router_state_lock

        state = self.tmp / "dirlock.json"
        (self.tmp / "dirlock.json.lock").mkdir()
        with self.assertRaises(RouterStateError):
            with router_state_lock(state, timeout_s=0.2):
                pass
        prop = self._proposal("dl-a", ["ref-dl"])
        r = _cli(["route-gate", "--proposal", str(prop), "--state-file", str(state), "--lock-timeout", "0.5"])
        self.assertEqual(r.returncode, 3, r.stderr)
        real = self.tmp / "elsewhere.lock"
        real.write_text("", encoding="utf-8")
        try:
            os.symlink(real, self.tmp / "symlock.json.lock")
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation not permitted on this platform")
        with self.assertRaises(RouterStateError):
            with router_state_lock(self.tmp / "symlock.json", timeout_s=0.2):
                pass

    def test_save_state_compare_and_swap_rejects_lost_updates(self) -> None:
        path = self.tmp / "cas.json"
        base = CircuitBreakerRouter(barriers=[], l2_token_budget=1000, l2_step_budget=10, audit_rate=0.0)
        base.save_state(path)
        r_a = CircuitBreakerRouter.from_state_file(path)
        r_b = CircuitBreakerRouter.from_state_file(path)
        pa = build_proposal_ir(title="a", natural_summary="a", tactic_tag="T2", candidate_refs=["ca"], proposal_id="ca")
        pb = build_proposal_ir(title="b", natural_summary="b", tactic_tag="T2", candidate_refs=["cb"], proposal_id="cb")
        r_b.submit_proposal(pb, estimated_tokens=100)
        digest_b = r_b.save_state(path)
        r_a.submit_proposal(pa, estimated_tokens=100)
        with self.assertRaises(RouterStateError) as ctx:
            r_a.save_state(path)
        self.assertIn("CAS conflict", str(ctx.exception))
        on_disk = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(on_disk["state_sha256"], digest_b)
        self.assertIn("cb", on_disk["records"])
        self.assertNotIn("ca", on_disk["records"])
        # 写入后基线前移：同一路由器可继续保存。
        r_b.submit_proposal(pa, estimated_tokens=100)
        r_b.save_state(path)
        # 新路由器（从未加载）不得覆盖已存在的状态文件。
        with self.assertRaises(RouterStateError):
            CircuitBreakerRouter(barriers=[]).save_state(path)
        # 加载后文件被删除：同样冲突。
        r_c = CircuitBreakerRouter.from_state_file(path)
        path.unlink()
        with self.assertRaises(RouterStateError):
            r_c.save_state(path)
        self.assertEqual([x.name for x in self.tmp.iterdir() if x.name.startswith(".cas.json")], [])

    def test_only_admitted_proposals_register_fingerprint(self) -> None:
        router = CircuitBreakerRouter(barriers=[], l2_token_budget=100, l2_step_budget=10, audit_rate=0.0)
        big = build_proposal_ir(title="t", natural_summary="s", tactic_tag="T2", candidate_refs=["r"], proposal_id="big")
        self.assertEqual(router.submit_proposal(big, estimated_tokens=500)["action"], "paused_budget_exceeded")
        self.assertEqual(router.seen_fingerprints, {})
        self.assertEqual(router.l2_tokens_used, 0)
        retry = build_proposal_ir(title="t", natural_summary="s", tactic_tag="T2", candidate_refs=["r"],
                                  proposal_id="big-retry")
        self.assertEqual(router.submit_proposal(retry, estimated_tokens=50)["action"], "auto_approved_within_budget")
        dup = build_proposal_ir(title="t", natural_summary="s", tactic_tag="T2", candidate_refs=["r"], proposal_id="dup")
        self.assertEqual(router.submit_proposal(dup)["action"], "folded_duplicate_fingerprint")
        # V4 拦截同样不登记、不消耗预算。
        other = build_proposal_ir(title="o", natural_summary="o", tactic_tag="T2", candidate_refs=["o"], proposal_id="v4")
        self.assertEqual(router.submit_proposal(other, estimated_tokens=10, v4_trivial_bridge=True)["action"],
                         "blocked_v4_trivial_bridge")
        self.assertNotIn(other["structure_fingerprint"], router.seen_fingerprints)
        self.assertEqual(router.l2_tokens_used, 50)

    def test_duplicate_proposal_id_is_idempotent_or_rejected(self) -> None:
        router = CircuitBreakerRouter(barriers=[], l2_token_budget=1000, l2_step_budget=10, audit_rate=0.0)
        a = build_proposal_ir(title="a", natural_summary="a", tactic_tag="T2", candidate_refs=["x"], proposal_id="a")
        b = build_proposal_ir(title="b", natural_summary="b", tactic_tag="T2", candidate_refs=["x"], proposal_id="b")
        router.submit_proposal(a, estimated_tokens=100)
        router.submit_proposal(b)
        again = router.submit_proposal(b)
        self.assertTrue(again["duplicate_submission"])
        self.assertEqual(again["action"], "folded_duplicate_fingerprint")
        fp = a["structure_fingerprint"]
        self.assertEqual(router.seen_fingerprints[fp]["folded_ids"], ["b"])
        self.assertEqual(router.seen_fingerprints[fp]["folded_count"], 1)
        self.assertTrue(router.submit_proposal(a, estimated_tokens=100)["duplicate_submission"])
        self.assertEqual(router.l2_tokens_used, 100)
        changed = build_proposal_ir(title="a2", natural_summary="other", tactic_tag="T2", candidate_refs=["zzz"],
                                    proposal_id="a")
        with self.assertRaises(ValueError):
            router.submit_proposal(changed)
        self.assertEqual(router.records["a"]["structure_fingerprint"], fp)

    def test_route_gate_appeal_reason_is_recorded_in_appeals(self) -> None:
        router = CircuitBreakerRouter(barriers=[], audit_rate=0.0)
        p = build_proposal_ir(title="p", natural_summary="p", tactic_tag="T2", candidate_refs=["x"], proposal_id="p")
        res = router.submit_proposal(p, appeal_reason="新证据显示该结构适用区间不同")
        self.assertEqual(res["action"], "escalated_appeal_to_l3")
        self.assertEqual(len(router.appeals), 1)
        self.assertEqual(router.appeals[0]["proposal_id"], "p")
        with self.assertRaises(ValueError):
            router.submit_proposal(
                build_proposal_ir(title="q", natural_summary="q", tactic_tag="T2", candidate_refs=["q"],
                                  proposal_id="q"),
                appeal_reason="短",
            )
        # CLI 路径同样写入申诉台账。
        state = self.tmp / "ap_state.json"
        prop = self._proposal("cli-ap", ["ref-ap"])
        r = _cli(["route-gate", "--proposal", str(prop), "--state-file", str(state),
                  "--appeal-reason", "结构相同但适用区间不同", "--out", str(self.tmp / "ap.json")])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(json.loads(state.read_text(encoding="utf-8"))["appeals"]), 1)

    def test_budget_flags_conflicting_with_existing_state_rejected(self) -> None:
        state = self.tmp / "bud_state.json"
        p1 = self._proposal("bud-1", ["ref-b1"])
        p2 = self._proposal("bud-2", ["ref-b2"])
        r1 = _cli(["route-gate", "--proposal", str(p1), "--state-file", str(state), "--l2-token-budget", "100",
                   "--out", str(self.tmp / "b1.json")])
        self.assertEqual(r1.returncode, 0, r1.stderr)
        before = state.read_bytes()
        r2 = _cli(["route-gate", "--proposal", str(p2), "--state-file", str(state), "--l2-token-budget", "999999",
                   "--out", str(self.tmp / "b2.json")])
        self.assertEqual(r2.returncode, 2)
        self.assertIn("conflict", r2.stderr)
        self.assertEqual(state.read_bytes(), before)
        r3 = _cli(["route-gate", "--proposal", str(p2), "--state-file", str(state), "--l2-token-budget", "100",
                   "--out", str(self.tmp / "b3.json")])
        self.assertEqual(r3.returncode, 0, r3.stderr)

    def test_nonfinite_deep_and_inconsistent_states_fail_closed(self) -> None:
        from research.amplifier.circuit_breaker import _state_digest

        router = CircuitBreakerRouter(barriers=[])
        p = build_proposal_ir(title="p", natural_summary="p", tactic_tag="T2", candidate_refs=["x"], proposal_id="p")
        router.submit_proposal(p, estimated_tokens=1)
        path = self.tmp / "s.json"
        router.save_state(path)
        good = json.loads(path.read_text(encoding="utf-8"))
        body = {k: v for k, v in good.items() if k != "state_sha256"}

        def expect_reject(text: str, label: str) -> None:
            bad = self.tmp / f"bad-{label}.json"
            bad.write_text(text, encoding="utf-8")
            with self.assertRaises(RouterStateError, msg=label):
                CircuitBreakerRouter.from_state_file(bad)

        expect_reject(json.dumps(good).replace('"l2_tokens_used": 1', '"l2_tokens_used": 1e400'), "overflow-float")
        expect_reject("[" * 200000 + "]" * 200000, "deep-nesting")
        ghost = json.loads(json.dumps(body))
        fp = p["structure_fingerprint"]
        ghost["seen_fingerprints"][fp]["folded_ids"] = ["ghost"]
        ghost["seen_fingerprints"][fp]["folded_count"] = 1
        expect_reject(json.dumps({**ghost, "state_sha256": _state_digest(ghost)}), "dangling-folded-id")
        orphan = json.loads(json.dumps(body))
        orphan["appeals"] = [{"proposal_id": "nobody"}]
        expect_reject(json.dumps({**orphan, "state_sha256": _state_digest(orphan)}), "orphan-appeal")
        over = json.loads(json.dumps(body))
        over["l2_tokens_used"] = over["config"]["l2_token_budget"] + 1
        expect_reject(json.dumps({**over, "state_sha256": _state_digest(over)}), "usage-over-budget")
        with self.assertRaises(RouterStateError):
            router.save_state(self.tmp / "no_such_dir" / "s.json")
        r = _cli(["route-gate", "--proposal", str(self._proposal("nd", ["n"])),
                  "--state-file", str(self.tmp / "no_such_dir" / "s.json")])
        self.assertEqual(r.returncode, 3)
        self.assertNotIn("Traceback", r.stderr)

    def test_symlinked_ancestor_directory_rejected(self) -> None:
        real_dir = self.tmp / "real_dir"
        real_dir.mkdir()
        link_dir = self.tmp / "link_dir"
        try:
            os.symlink(real_dir, link_dir, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation not permitted on this platform")
        router = CircuitBreakerRouter(barriers=[])
        with self.assertRaises(RouterStateError):
            router.save_state(link_dir / "nested.json")
        router.save_state(real_dir / "nested.json")
        with self.assertRaises(RouterStateError):
            CircuitBreakerRouter.from_state_file(link_dir / "nested.json")


class TestE2AutonomousSynthesis(unittest.TestCase):
    def _check_breaks(self, problem: dict, synth: dict) -> None:
        a_new = [Fraction(v) for v in synth["profile"]]
        dict_vecs = [[Fraction(v) for v in d["profile"]] for d in problem["dictionary"]]
        target = [Fraction(v) for v in problem["target"]]
        mode = problem["mode"]
        self.assertNotIn(a_new, dict_vecs)
        self.assertEqual(synth["parallel_to_target"], replay_bench_parallel(a_new, target))
        self.assertLessEqual(synth["ast_depth"], cegis_barrier.DEFAULT_ANTI_CHEAT["max_ast_depth"])
        self.assertLessEqual(synth["node_count"], cegis_barrier.DEFAULT_ANTI_CHEAT["max_node_count"])
        self.assertLessEqual(synth["free_params"], cegis_barrier.DEFAULT_ANTI_CHEAT["max_free_params"])
        # 测试侧独立复核：y 来自 cegis_barrier，<y, a_new> 符合模式要求，加入后障碍被打破。
        synth_fn = (
            cegis_barrier.synthesize_equality_barrier if mode == "equality" else cegis_barrier.synthesize_farkas_cone_barrier
        )
        barrier = synth_fn(dict_vecs, target)
        self.assertEqual(barrier["status"], "barrier_found")
        ip = cegis_barrier.dot(barrier["separator"], a_new)
        self.assertTrue(ip > 0 if mode == "cone" else ip != 0)
        after = synth_fn(dict_vecs + [a_new], target)
        self.assertEqual(after["status"], "barrier_broken")
        ver = cegis_barrier.verify_barrier_certificate(
            dict_vecs + [a_new], target, after["separator"], after["primal_witness"], mode
        )
        self.assertTrue(ver["verified"])

    def test_inputs_carry_no_answer_and_primitives_do_not_leak_target(self) -> None:
        # 通用原语只含字典原子叶子：不再提供 unit(j) 这类暴露目标支撑坐标的叶子。
        self.assertEqual(GENERIC_CONSTRUCTION_RULES["leaf_kinds"], ["atom"])
        for seed in (20261221, 7, 11):
            for problem in (replay_bench._e2_cone_problem(seed), replay_bench._e2_equality_problem(seed)):
                self.assertEqual(set(problem), {"mode", "dictionary", "target"})
                blob = json.dumps(problem)
                self.assertNotIn("SyntheticBreakOp", blob)
                self.assertNotIn("candidates", blob)
                rep = synthesize_breaking_operator(problem)
                self.assertGreater(rep["search_nodes_expanded"], 0)
                if rep["synthesized"]:
                    self.assertNotIn("unit(", rep["synthesized"]["formula"])

    def test_equality_case_breaks_barrier_with_independent_verification(self) -> None:
        for seed in (20261221, 7, 11):
            problem = replay_bench._e2_equality_problem(seed)
            rep = synthesize_breaking_operator(problem)
            self.assertTrue(rep["passed"], rep)
            self._check_breaks(problem, rep["synthesized"])
            iv = rep["independent_verification"]
            self.assertTrue(iv["verified"])
            self.assertEqual(iv["recomputed"]["profile"], rep["synthesized"]["profile"])
            # 诊断字段：任何单算子破障者都满足 a_new − λ·target ∈ span(D)（定理），故只报告不拒绝。
            self.assertTrue(iv["target_direction_mod_dictionary"])

    def test_cone_case_fails_honestly_without_leaky_primitives(self) -> None:
        # 锥题所有字典原子第 4 坐标为 0：仅凭字典原子与通用运算不可达目标方向，须如实失败。
        for seed in (20261221, 7, 11):
            rep = synthesize_breaking_operator(replay_bench._e2_cone_problem(seed))
            self.assertFalse(rep["passed"])
            self.assertIsNone(rep["synthesized"])
            self.assertIn("结构性阴性结果", rep["note"])

    def test_preset_answer_keys_rejected(self) -> None:
        problem = replay_bench._e2_cone_problem(20261221)
        with self.assertRaises(ValueError):
            synthesize_breaking_operator({**problem, "candidates": [{"profile": ["0", "0", "0", "1"]}]})

    def test_honest_simplest_construction_equal_to_target_is_allowed_and_labelled(self) -> None:
        # 审查反例：字典 (1,1,0),(0,1,1)、目标 (0,1,0)。诚实最简构造 hadamard(atom(0), atom(1)) 恰等于目标，
        # 上一版“target ± 单原子”规则会拒绝它却放行冗长的 add(add(hadamard(..), atom(0)), atom(1))。
        problem = {"mode": "equality", "dictionary": [{"profile": ["1", "1", "0"]}, {"profile": ["0", "1", "1"]}],
                   "target": ["0", "1", "0"]}
        rep = synthesize_breaking_operator(problem)
        self.assertTrue(rep["passed"], rep)
        synth = rep["synthesized"]
        self.assertEqual(synth["formula"], "hadamard(atom(0), atom(1))")
        self.assertEqual(synth["node_count"], 3)
        self.assertTrue(synth["equals_target"])
        self.assertTrue(synth["simplest_in_search_order"])
        self._check_breaks(problem, synth)
        self.assertNotIn("target_plus_single_atom", rep["anti_cheat_rejections"])
        padded = verify_synthesized_operator(problem, "add(add(hadamard(atom(0), atom(1)), atom(0)), atom(1))")
        self.assertTrue(padded["verified"])  # 同样合法，但搜索端报告的是更简单的那个
        self.assertGreater(padded["recomputed"]["node_count"], synth["node_count"])

    def test_anti_goodhart_coefficient_cap_and_budget_cannot_be_relaxed(self) -> None:
        tight = synthesize_breaking_operator(
            {"mode": "equality", "dictionary": [{"profile": ["5", "0", "0"]}, {"profile": ["0", "7", "0"]}],
             "target": ["0", "0", "1"]},
            budget={"max_abs_coefficient": 2},
        )
        self.assertGreater(tight["anti_cheat_rejections"]["coefficient_cap"], 0)
        problem = replay_bench._e2_equality_problem(20261221)
        for relaxed in ({"max_abs_coefficient": 10**6}, {"max_expr_nodes": 99}, {"max_search_nodes": 10**9},
                        {"max_ast_depth": 50}):
            with self.assertRaises(ValueError, msg=str(relaxed)):
                synthesize_breaking_operator(problem, budget=relaxed)
        # 验真器不接受任何调用方预算参数。
        with self.assertRaises(TypeError):
            verify_synthesized_operator(problem, "hadamard(atom(2), atom(2))", budget={"max_abs_coefficient": 10**6})
        huge = verify_synthesized_operator(problem, "scale(3, scale(3, scale(3, scale(3, atom(0)))))")
        self.assertFalse(huge["verified"])
        self.assertIn("coefficient cap exceeded", huge["errors"])

    def test_independent_verifier_recomputes_from_ast_and_rejects_forgeries(self) -> None:
        problem = replay_bench._e2_equality_problem(20261221)
        for formula in ("unit(3)", "sub(unit(3), atom(0))", "atom(9)", "scale(1000, atom(0))", "target()", "atom(0"):
            self.assertFalse(verify_synthesized_operator(problem, formula)["verified"], formula)
        good = verify_synthesized_operator(problem, "hadamard(atom(2), atom(2))")
        self.assertTrue(good["verified"], good)
        self.assertEqual(good["recomputed"]["analytic_reachability_tier"], "R1_known_local_reduction")
        # cegis_barrier 自身也拒绝超大系数与目标缩放复制（即便自报 R0、深度 1）。
        spec = {
            "spec_id": "forged", "mode": "cone",
            "dictionary": [{"profile": ["1", "0", "0", "0"]}, {"profile": ["0", "1", "0", "0"]},
                           {"profile": ["3", "-3", "1", "0"]}],
            "target": ["0", "0", "0", "2"],
            "candidates": [
                {"id": "huge", "profile": ["1", "0", "0", "1000000"], "ast_depth": 1, "node_count": 1,
                 "free_params": 0, "human_readable_formula": "x",
                 "analytic_reachability_tier": "R0_classical_established"},
                {"id": "tcopy", "profile": ["0", "0", "0", "2"], "ast_depth": 1, "node_count": 1,
                 "free_params": 0, "human_readable_formula": "target",
                 "analytic_reachability_tier": "R0_classical_established"},
            ],
        }
        out = cegis_barrier.run_cegis_analysis(spec)
        self.assertEqual({c["classification"] for c in out["candidates"]}, {"rejected_goodhart_complexity"})
        self.assertNotEqual(out["closure"]["status"], "barrier_broken_by_admissible")

    def test_report_separates_screening_and_autonomous(self) -> None:
        report = run_replay_suite(seed=20261221)
        self.assertIn("screening_sanity_passed", report)
        self.assertIn("autonomous_synthesis_passed", report)
        self.assertNotIn("E2", report["levels"])
        auto = report["levels"]["E2_autonomous_synthesis"]
        self.assertTrue(auto["counts_toward_invention_score"])
        self.assertGreater(auto["search_nodes_expanded_total"], 0)
        self.assertGreater(auto["anti_cheat_rejections_total"], 0)
        self.assertIn("e2_autonomous_synthesis_elapsed_ms", report["runtime"])
        # 如实：等式题合成成功、锥题失败 ⇒ 自主合成未全部通过，但完整性（无未验真的“成功”）成立。
        self.assertEqual(auto["passed_cases"], 1)
        self.assertFalse(report["autonomous_synthesis_passed"])
        self.assertTrue(report["autonomous_synthesis_integrity_ok"])
        for case in auto["cases"]:
            self.assertEqual(case["input_keys"], ["dictionary", "mode", "target"])



def replay_bench_parallel(u: list[Fraction], v: list[Fraction]) -> bool:
    from research.amplifier.operator_synthesis import _is_parallel

    return _is_parallel(u, v)


class TestRound6Hardening(unittest.TestCase):
    """第六轮复审：多步弱化绕过改为子目标结构判定（G 等价核）、弱化规则收窄、Lean 注释 fail-closed、discover CLI 输入校验。"""

    G = "forall n : nat, even n -> n > 2 -> goldbach n"
    E = "exists p q, prime p /\\ prime q /\\ p + q = n"

    def setUp(self) -> None:
        self.U = f"forall n : nat, even n -> n > 2 -> {self.E}"
        self.SUBQ = f"forall n : nat, even n -> n > 2 -> ({self.E}) /\\ extra n"
        self.f0 = TheoremNode("f0", "s", "F0", ("A",), "F", relation="implication")
        self.unf = TheoremNode("u", "s", "Goldbach.of_witness", (self.U,), self.G)  # 未标注：可能的定义展开

    def _run(self, nodes: list, facts: tuple = ("A",), goal: str | None = None) -> dict:
        return discover_routes(
            available_facts=list(facts), goal=goal or self.G, nodes=nodes, max_depth=5, max_bridges=12
        )

    @staticmethod
    def _i(nid: str, prem: tuple, conc: str) -> TheoremNode:
        return TheoremNode(nid, "s", nid, prem, conc, relation="implication")

    def test_multistep_weakening_bypass_variants_blocked(self) -> None:
        uh = f"forall n : nat, even n -> n > 2 -> trivially_true n -> {self.E}"
        guard = "forall n : nat, trivially_true n"
        aux = f"aux_atom -> {self.SUBQ}"
        marked = f"({self.U}) /\\ marker_atom"
        variants = {
            "and_in_forall_fresh_hyp_known_fact": (
                [self.f0, self._i("e1", (self.SUBQ,), uh), self._i("e2", (uh, guard), self.U), self.unf],
                ("A", guard),
            ),
            "imp_weakening_known_aux": (
                [self.f0, self._i("e1", (self.SUBQ,), aux), self._i("e2", (aux, "aux_atom"), self.U), self.unf],
                ("A", "aux_atom"),
            ),
            "two_step_split": (
                [self.f0, self._i("e1", (self.SUBQ,), marked), self._i("e2", (marked,), self.U), self.unf],
                ("A",),
            ),
            "r4b_top_level_and_elim": (
                [self.f0, self._i("e", (f"({self.U}) /\\ extra_hard_claim",), self.U), self.unf],
                ("A",),
            ),
        }
        for name, (nodes, facts) in variants.items():
            with self.subTest(name):
                res = self._run(nodes, facts)
                self.assertFalse(res["has_nontrivial_bridge"], name)
                codes = {c for r in res["routes"] for c in r.get("v4_reason_codes", [])}
                self.assertIn("strengthened_goal_subgoal", codes, name)

    def test_honest_positives_not_blocked(self) -> None:
        self.assertTrue(self._run([self.f0, self._i("c", ("minor_arc_bound",), self.G)])["has_nontrivial_bridge"])
        circle = [self.f0, self._i("c", ("minor_arc_bound", "major_arc_main_term"), "goldbach_all_even")]
        self.assertTrue(
            self._run(circle, ("A", "major_arc_main_term"), goal="goldbach_all_even")["has_nontrivial_bridge"]
        )
        gi = "forall n, P n"
        ind = [self.f0, self._i("ind", ("P 0 /\\ (forall n, P n -> P (succ n))",), gi)]
        self.assertTrue(self._run(ind, goal=gi)["has_nontrivial_bridge"])
        tight = [self.f0, self._i("c", ("pair_density_bound 1/2",), "pair_density_bound 1/3")]
        self.assertTrue(self._run(tight, goal="pair_density_bound 1/3")["has_nontrivial_bridge"])

    def test_weakening_rules_restricted_to_four_structural_forms(self) -> None:
        self.assertTrue(is_structural_weakening(["P /\\ Q"], "P"))
        self.assertTrue(is_structural_weakening(["P a"], "P a \\/ Q b"))
        self.assertTrue(is_structural_weakening(["P a"], "exists x, P x"))
        self.assertTrue(is_structural_weakening(["Q"], "aux -> Q"))
        self.assertFalse(is_structural_weakening(["P 0 /\\ (forall n, P n -> P (succ n))"], "forall n, P n"))
        self.assertFalse(is_structural_weakening(["pair_density_bound 1/2"], "pair_density_bound 1/3"))
        self.assertFalse(is_structural_weakening(["forall n, goldbach n"], "goldbach 4"))

    def test_weakening_and_equivalence_messages_are_distinct(self) -> None:
        res = self._run([self.f0, self._i("e", (f"({self.U}) /\\ extra_hard_claim",), self.U), self.unf])
        text = " ".join(x for r in res["routes"] for x in r.get("v4_reasons", []))
        self.assertIn("strengthened_goal_subgoal", text)
        self.assertIn("结构性弱化", text)
        self.assertIn("可能等价改写", text)

    def test_lean_comment_token_fails_closed_in_both_keys(self) -> None:
        self.assertNotEqual(normalize_statement_strict("a - -b"), normalize_statement_strict("a --b"))
        self.assertNotEqual(conservative_statement_key("a - -b"), conservative_statement_key("a --b"))
        self.assertNotEqual(normalize_statement_strict("A -- note"), normalize_statement_strict("A"))
        self.assertNotEqual(conservative_statement_key("A -- note"), conservative_statement_key("A"))
        self.assertEqual(normalize_statement_strict("a --b"), normalize_statement_strict(" a --b "))
        res = discover_routes(
            available_facts=["A -- comment"], goal="G", nodes=[self._i("g", ("A",), "G")], max_depth=2, max_bridges=3
        )
        self.assertFalse(res["has_closed_route"])

    def test_discover_cli_rejects_malformed_specs_with_exit_2(self) -> None:
        good_node = {"node_id": "g", "premises": ["A"], "conclusion": "G", "relation": "implication"}
        cases = {
            "top_level_array": [good_node],
            "duplicate_node_id": {"goal": "G", "available_facts": ["A"], "nodes": [good_node, good_node]},
            "cost_not_number": {"goal": "G", "available_facts": ["A"], "nodes": [{**good_node, "cost": "abc"}]},
            "missing_goal": {"available_facts": ["A"], "nodes": [good_node]},
            "facts_is_string": {"goal": "G", "available_facts": "A", "nodes": [good_node]},
            "assumptions_is_string": {"goal": "G", "available_facts": ["A"], "nodes": [{**good_node, "assumptions": "a"}]},
            "max_depth_not_int": {"goal": "G", "available_facts": ["A"], "nodes": [good_node], "max_depth": "3"},
        }
        with tempfile.TemporaryDirectory() as tmp:
            for name, spec in cases.items():
                with self.subTest(name):
                    path = Path(tmp) / f"{name}.json"
                    path.write_text(json.dumps(spec), encoding="utf-8")
                    proc = _cli(["discover", "--spec", str(path), "--out", str(Path(tmp) / "out.json")])
                    self.assertEqual(proc.returncode, 2, proc.stderr)
                    self.assertNotIn("Traceback", proc.stderr)
                    self.assertIn("discover: invalid spec", proc.stderr)
            ok = Path(tmp) / "ok.json"
            ok.write_text(json.dumps({"goal": "G", "available_facts": ["A"], "nodes": [good_node]}), encoding="utf-8")
            out = Path(tmp) / "ok_out.json"
            proc = _cli(["discover", "--spec", str(ok), "--out", str(out)])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(json.loads(out.read_text(encoding="utf-8"))["has_closed_route"])


class TestRound7Hardening(unittest.TestCase):
    """第七轮复审：加强版判定改为小型结构蕴含（交换律、∃/∀ 绑定顺序、∃ 内 ∧-消去、假设集合包含）；
    带额外假设的更弱子目标（渐近 + 有限验证）放行；discover CLI 只在校验阶段吞类型错误。"""

    G = "forall n : nat, even n -> n > 2 -> goldbach n"
    E = "exists p q, prime p /\\ prime q /\\ p + q = n"

    def setUp(self) -> None:
        self.U = f"forall n : nat, even n -> n > 2 -> {self.E}"
        self.f0 = TheoremNode("f0", "s", "F0", ("A",), "F", relation="implication")
        self.unf = TheoremNode("u", "s", "Goldbach.of_witness", (self.U,), self.G)

    def _chain(self, sub: str, facts: tuple = ("A",)) -> dict:
        nodes = [self.f0, TheoremNode("e1", "s", "step1", (sub,), self.U, relation="implication"), self.unf]
        return discover_routes(available_facts=list(facts), goal=self.G, nodes=nodes, max_depth=5, max_bridges=16)

    def test_commutativity_binder_order_and_inner_and_elim_variants_blocked(self) -> None:
        pre = "forall n : nat, even n -> n > 2 -> "
        variants = {
            "inner_extra_conjunct": pre + "exists p q, prime p /\\ prime q /\\ p + q = n /\\ p <= q",
            "exists_binder_swap": pre + "(exists q p, prime p /\\ prime q /\\ p + q = n) /\\ extra n",
            "addition_commuted": pre + "(exists p q, prime p /\\ prime q /\\ q + p = n) /\\ extra n",
            "equality_sides_and_mult": pre + "(exists p q, prime p /\\ prime q /\\ n = q + p) /\\ extra n",
            "combined_swap_commute_inner": pre + "exists q p, q + p = n /\\ prime q /\\ prime p /\\ q <= p",
            "forall_binder_order": "forall m : nat, forall n : nat, even n -> n > 2 -> "
            + "(exists p q, prime p /\\ prime q /\\ q + p = n) /\\ extra m",
            "fewer_hypotheses": "forall n : nat, n > 2 -> exists q p, prime p /\\ prime q /\\ q + p = n",
            "conjunct_reordered": pre + "(exists p q, p + q = n /\\ prime q /\\ prime p) /\\ extra n",
        }
        for name, sub in variants.items():
            with self.subTest(name):
                res = self._chain(sub)
                self.assertFalse(res["has_nontrivial_bridge"], name)
                self.assertIn("strengthened_goal_subgoal", {c for r in res["routes"] for c in r.get("v4_reason_codes", [])})
                self.assertTrue(is_structural_weakening([sub], self.U), name)

    def test_previous_round_bypasses_still_blocked(self) -> None:
        subq = f"forall n : nat, even n -> n > 2 -> ({self.E}) /\\ extra n"
        uh = f"forall n : nat, even n -> n > 2 -> trivially_true n -> {self.E}"
        guard = "forall n : nat, trivially_true n"
        aux = f"aux_atom -> {subq}"
        cases = {
            "fresh_guard_discharged_by_known_fact": (
                [self.f0, TheoremNode("e1", "s", "x", (subq,), uh, relation="implication"),
                 TheoremNode("e2", "s", "x", (uh, guard), self.U, relation="implication"), self.unf],
                ("A", guard),
            ),
            "aux_hypothesis_discharged_by_known_fact": (
                [self.f0, TheoremNode("e1", "s", "x", (subq,), aux, relation="implication"),
                 TheoremNode("e2", "s", "x", (aux, "aux_atom"), self.U, relation="implication"), self.unf],
                ("A", "aux_atom"),
            ),
            "top_level_and_elim": (
                [self.f0, TheoremNode("e", "s", "x", (f"({self.U}) /\\ extra_hard_claim",), self.U, relation="implication"),
                 self.unf],
                ("A",),
            ),
        }
        for name, (nodes, facts) in cases.items():
            with self.subTest(name):
                res = discover_routes(available_facts=list(facts), goal=self.G, nodes=nodes, max_depth=5, max_bridges=16)
                self.assertFalse(res["has_nontrivial_bridge"], name)

    def test_weaker_subgoal_with_extra_hypothesis_is_allowed(self) -> None:
        small = f"forall n : nat, even n -> n > 2 -> n <= 1000 -> {self.E}"
        big = f"forall n : nat, even n -> n > 1000 -> {self.E}"
        nodes = [self.f0, TheoremNode("e1", "s", "split", (big, small), self.U, relation="implication"), self.unf]
        res = discover_routes(available_facts=["A", small], goal=self.G, nodes=nodes, max_depth=4, max_bridges=12)
        self.assertTrue(res["has_nontrivial_bridge"])
        hit = [r for r in res["routes"] if "1000" in (r.get("bridge_lemma") or {}).get("conclusion", "")]
        self.assertTrue(hit and not any("strengthened_goal_subgoal" in r.get("v4_reason_codes", []) for r in hit))
        # 子目标假设 ⊆ G 假设（删掉 even）的加强版仍拦截
        self.assertFalse(self._chain(f"forall n : nat, n > 2 -> {self.E}")["has_nontrivial_bridge"])

    def test_known_undetected_variants_documented_limitations(self) -> None:
        # 已披露限制（docs“V4 保证边界”）：超出语法层的逻辑等价与图外定义名当前不识别，断言现状为放行。
        # 若日后这些断言失败，说明识别范围扩大了，应同步更新文档而非视为回归。
        pre = "forall n : nat, even n -> n > 2 -> "
        known_limits = {
            "de_morgan_not_forall_not": pre + "(~ (forall p q, ~ (prime p /\\ prime q /\\ p + q = n))) /\\ extra n",
            "iff_true_wrapper": pre + f"(({self.E}) <-> True) /\\ extra n",
            "out_of_graph_definition_name": pre + "gb_strong n",
            # 第八轮：∃ 识别只限同元数对齐，以下变形当前不识别（未新增 ∃-引入规则）。
            "extra_exists_binder": pre + "(exists p q r, prime p /\\ prime q /\\ p + q = n /\\ r = r) /\\ extra n",
            "exists_split_into_conjunction": pre + "(exists p, prime p /\\ (exists q, prime q /\\ p + q = n)) /\\ extra n",
            "additive_zero_padding": pre + "(exists p q, prime p /\\ prime q /\\ p + q + 0 = n) /\\ extra n",
        }
        for name, sub in known_limits.items():
            with self.subTest(name):
                self.assertTrue(self._chain(sub)["has_nontrivial_bridge"], f"documented limitation changed: {name}")

    def test_discover_cli_only_swallows_spec_errors(self) -> None:
        from research.amplifier import cli

        with tempfile.TemporaryDirectory() as tmp:
            spec = Path(tmp) / "spec.json"
            node = {"node_id": "g", "premises": ["A"], "conclusion": "G", "relation": "implication"}
            spec.write_text(json.dumps({"goal": "G", "available_facts": ["A"], "nodes": [node]}), encoding="utf-8")
            argv = ["discover", "--spec", str(spec), "--out", str(Path(tmp) / "o.json")]
            for exc in (TypeError("internal bug"), KeyError("internal bug")):
                with self.subTest(type(exc).__name__):
                    with mock.patch.object(cli, "discover_routes", side_effect=exc):
                        with self.assertRaises(type(exc)):
                            cli.main(argv)
            with mock.patch.object(cli, "discover_routes", side_effect=ValueError("duplicate theorem node_id")):
                with mock.patch("sys.stderr"):
                    self.assertEqual(cli.main(argv), 2)



class TestRound8Hardening(unittest.TestCase):
    """第八轮复审：结构判定共享步数预算 + 记忆化（防 CPU DoS），预算耗尽两个方向都 fail-closed；
    CLI 在 GBK 等控制台编码下仍以 UTF-8 输出。"""

    @staticmethod
    def _heavy_nodes(count: int) -> list:
        big = " ∧ ".join(f"(f{i} x + g{i} y * h{i} z = k{i})" for i in range(120))
        burn = " ".join(f"∀ a{i} b{i} c{i} d{i}," for i in range(6)) + " (" + big + ")"
        return [
            TheoremNode(f"n{i}", "s", f"heavy{i}", (burn,), "∀ n, " + big.replace("k0", f"q{i}"), relation="implication")
            for i in range(count)
        ]

    def test_heavy_structural_nodes_finish_within_time_budget(self) -> None:
        import time

        nodes = self._heavy_nodes(50)
        start = time.perf_counter()
        res = discover_routes(available_facts=["a"], goal="goldbach", nodes=nodes, max_depth=3, max_bridges=5)
        elapsed = time.perf_counter() - start
        self.assertLess(elapsed, 30.0, f"discover over 50 heavy nodes took {elapsed:.1f}s")
        self.assertFalse(res["has_nontrivial_bridge"])

    def test_budget_exhaustion_fails_closed_in_both_directions(self) -> None:
        from research.amplifier import ir

        g = "forall n : nat, even n -> n > 2 -> goldbach n"
        weaker = "forall n : nat, even n -> n > 2 -> exists p q, prime p /\\ prime q /\\ p + q = n"
        # 正常预算：诚实的弱化子目标不判为加强版，换字母的结论也不判为弱化
        self.assertFalse(ir.structurally_implies("minor_arc_bound", g))
        self.assertFalse(ir.is_structural_weakening(["P a"], "Q a"))
        with ir.structural_check_scope(0) as scope:
            self.assertTrue(ir.structurally_implies("minor_arc_bound", g))  # 加强版方向：视为加强（拦截）
            self.assertTrue(ir.is_structural_weakening(["P a"], "Q a"))  # 弱化方向：视为弱化（不计降难）
            self.assertTrue(scope.exhausted)
        # 审计层：预算耗尽时桥接被拦截并记录原因代码
        graph = [
            {"node_id": "s", "premises": ["minor_arc_bound"], "conclusion": weaker, "relation": "implication"},
            {"node_id": "u", "premises": [weaker], "conclusion": g},
        ]
        evidence = build_drop_evidence(
            kind="shift_localized",
            reduced_subgoal="minor_arc_bound",
            reduction_steps=[{k: v for k, v in n.items() if k != "relation"} for n in graph],
        )
        lemma = {
            "id": "L",
            "statement": "F => minor_arc_bound",
            "premise": "F",
            "conclusion": "minor_arc_bound",
            "difficulty_drop_kind": "shift_localized",
            "difficulty_drop_mechanism": "minor arc dispersion bound localises the binary shift",
            "forward_steps": 1,
            "difficulty_drop_evidence": evidence,
        }
        ok = ir.audit_bridge_lemmas(goal_statement=g, bridge_lemmas=[lemma], theorem_nodes=graph, known_facts=["F"])
        self.assertFalse(ok[0]["trivial"], ok[0]["reasons"])
        with ir.structural_check_scope(0):
            blocked = ir.audit_bridge_lemmas(goal_statement=g, bridge_lemmas=[lemma], theorem_nodes=graph, known_facts=["F"])
        self.assertTrue(blocked[0]["trivial"])
        self.assertIn("structural_check_budget_exhausted", blocked[0]["reason_codes"])

    def test_cli_writes_utf8_even_on_gbk_console(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            spec = Path(tmp) / "spec.json"
            node = {"node_id": "g", "premises": ["A"], "conclusion": "G", "relation": "implication"}
            spec.write_text(
                json.dumps({"goal": "G", "available_facts": ["A", "事实 ⇒ ∀ x, P x"], "nodes": [node]}, ensure_ascii=False),
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["PYTHONIOENCODING"] = "gbk"
            proc = subprocess.run(
                [sys.executable, "-m", "research.amplifier.cli", "discover", "--spec", str(spec)],
                cwd=str(REPO_ROOT),
                env=env,
                capture_output=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
            out = json.loads(proc.stdout.decode("utf-8"))
            self.assertIn("事实 ⇒ ∀ x, P x", out["available_facts"])


    def test_long_statements_bypass_parse_cache_with_identical_result(self) -> None:
        from research.amplifier import ir

        # 长标识符让文本超过 16 KB，同时记号数仍在解析上限内
        big = " ∧ ".join(f"(f{i}_{'a' * 400} x = k{i})" for i in range(60))
        self.assertGreater(len(big), ir.PARSE_CACHE_MAX_TEXT_CHARS)
        ir._parse_statement_cached.cache_clear()
        direct = ir.parse_statement(big, strict=True)
        self.assertIsNotNone(direct)
        self.assertEqual(ir._parse_statement_cached.cache_info().currsize, 0)
        self.assertEqual(direct, ir._parse_statement_cached(big, True))  # 与进缓存时结果一致
        ir._parse_statement_cached.cache_clear()
        ir.parse_statement("forall n, P n", strict=True)
        self.assertEqual(ir._parse_statement_cached.cache_info().currsize, 1)
        self.assertEqual(ir._parse_statement_cached.cache_info().maxsize, 1024)



class TestPR33ReviewFixes(unittest.TestCase):
    """PR #33 维护者复审：E1 完整重建判据、非法预算入口拒绝、字符串字面量保留、--out 与状态文件冲突。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # ---- P1：E1 完整重建 ----
    def test_check_full_reconstruction_contract(self) -> None:
        from research.amplifier.reconstruction import check_full_reconstruction as chk

        hidden = {"premises": ["A", "B"], "conclusion": "C"}
        full = {"premises": ["B", "A"], "conclusion": "C"}
        self.assertTrue(chk(hidden, full, ["A", "B"], trajectory_ok=True)["ok"])
        for removed in ("A", "B"):
            res = chk(hidden, full, [x for x in ("A", "B") if x != removed], trajectory_ok=True)
            self.assertFalse(res["ok"])
            self.assertEqual(res["status"], "unsupported_premise_source")
            self.assertEqual(res["missing_premises"], [removed])
        cases = {
            "partial_premise_match": ({"premises": ["A"], "conclusion": "C"}, {}),
            "premise_mismatch": ({"premises": ["A", "B", "D"], "conclusion": "C"}, {}),
            "conclusion_mismatch": ({"premises": ["A", "B"], "conclusion": "C2"}, {}),
        }
        for status, (cand, kw) in cases.items():
            with self.subTest(status):
                res = chk(hidden, cand, ["A", "B", "D"], trajectory_ok=True, **kw)
                self.assertFalse(res["ok"])
                self.assertEqual(res["status"], status)
        for kw in ({"trajectory_ok": False}, {"trajectory_ok": True, "v4_trivial_bridge": True},
                   {"trajectory_ok": True, "cross_slot_unaligned": True}):
            with self.subTest(kw):
                res = chk(hidden, full, ["A", "B"], **kw)
                self.assertFalse(res["ok"])
                self.assertEqual(res["status"], "invalid_derivation")
        with self.assertRaises(ValueError):
            chk({"premises": "A", "conclusion": "C"}, full, ["A"], trajectory_ok=True)

    def test_e1_partial_premise_hit_is_not_a_rebuild(self) -> None:
        cases = replay_bench._build_e1_cases()
        # 维护者复现：删去 l2（重数界的唯一来源），仍隐藏 l3
        c = cases[1]
        c["nodes"].pop(1)
        c["hidden_index"] = 1
        with mock.patch.object(replay_bench, "_build_e1_cases", lambda: [c]):
            e1 = replay_bench._run_e1_suite(20261221)
        self.assertEqual(e1["rebuilt_count"], 0)
        self.assertEqual(e1["reconstruction_rate"], 0.0)
        # 未修改的 Lichtman 双前提隐藏引理：单前提生成器只能部分命中，单列且不计成功
        e1 = replay_bench._run_e1_suite(20261221)
        lich = next(x for x in e1["cases"] if x["case_id"] == "E1-lichtman-dual-trace-chain")
        self.assertFalse(lich["rebuilt_hidden_bridge"])
        self.assertEqual(lich["reconstruction_status"], "partial_premise_match")
        self.assertEqual(lich["hidden_arity"], 2)
        self.assertFalse(lich["generator_supported"])
        self.assertEqual((e1["rebuilt_count"], e1["total_cases"]), (2, 3))
        self.assertEqual(e1["generator_arity_coverage"], 0.6667)
        self.assertEqual(e1["partial_premise_match_count"], 1)

    def test_e1_removing_premise_source_scores_zero(self) -> None:
        base = replay_bench._build_e1_cases()[0]  # Vaughan：隐藏 v3（type1_controlled ⇒ bilinear_form_ready）
        c = {**base, "nodes": [n for n in base["nodes"] if n.node_id != "v2"]}  # 删去 type1_controlled 的唯一来源
        c["hidden_index"] = [n.node_id for n in c["nodes"]].index("v3")
        with mock.patch.object(replay_bench, "_build_e1_cases", lambda: [c]):
            e1 = replay_bench._run_e1_suite(20261221)
        self.assertEqual(e1["rebuilt_count"], 0)
        with mock.patch.object(replay_bench, "_build_e1_cases", lambda: [base]):
            self.assertEqual(replay_bench._run_e1_suite(20261221)["rebuilt_count"], 1)

    # ---- P1：非法预算 ----
    def _prop(self, pid: str = "neg") -> dict:
        return build_proposal_ir(title=pid, natural_summary=pid, tactic_tag="T2", candidate_refs=[pid], proposal_id=pid)

    def test_router_rejects_invalid_estimates_before_any_state_change(self) -> None:
        router = CircuitBreakerRouter(barriers=[], l2_token_budget=0, l2_step_budget=0, audit_rate=0.0)
        before = router.to_state()
        bad = [
            {"estimated_tokens": -1},
            {"estimated_steps": -1},
            {"estimated_tokens": -1, "estimated_steps": -1},
            {"estimated_tokens": float("nan")},
            {"estimated_tokens": 1.5},
            {"estimated_steps": True},
            {"estimated_steps": 0},  # L2 零步数不可用来绕开步骤上限
        ]
        for kw in bad:
            with self.subTest(kw):
                with self.assertRaises(ValueError):
                    router.submit_proposal(self._prop(), **kw)
                self.assertEqual(router.to_state(), before)
        # 预算 0：不自动放行任何需步数的 L2 提案
        self.assertEqual(router.submit_proposal(self._prop("zero"), estimated_tokens=0)["action"], "paused_budget_exceeded")
        for kw in ({"l2_token_budget": -1}, {"l2_step_budget": -5}, {"l2_token_budget": 1.0}, {"audit_rate": float("nan")}):
            with self.subTest(kw):
                with self.assertRaises(ValueError):
                    CircuitBreakerRouter(barriers=[], **kw)

    def test_route_gate_cli_rejects_negative_estimates_and_keeps_ledger(self) -> None:
        prop = self.tmp / "p.json"
        prop.write_text(json.dumps(self._prop(), ensure_ascii=False), encoding="utf-8")
        state = self.tmp / "state.json"
        fresh = ["route-gate", "--proposal", str(prop), "--state-file", str(state),
                 "--l2-token-budget", "0", "--l2-step-budget", "0"]
        r = _cli([*fresh, "--estimated-tokens", "-1", "--estimated-steps", "-1", "--out", str(self.tmp / "o.json")])
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(state.exists())
        self.assertFalse((self.tmp / "o.json").exists())
        # 已有账本：单项负、两项负、L2 零步数都拒绝且账本字节不变
        other = self.tmp / "q.json"
        other.write_text(json.dumps(self._prop("seed"), ensure_ascii=False), encoding="utf-8")
        ok = _cli(["route-gate", "--proposal", str(other), "--state-file", str(state),
                   "--l2-token-budget", "1000", "--l2-step-budget", "5", "--estimated-tokens", "10"])
        self.assertEqual(ok.returncode, 0, ok.stderr)
        snapshot = state.read_bytes()
        base = ["route-gate", "--proposal", str(prop), "--state-file", str(state)]
        for extra in (["--estimated-tokens", "-1"], ["--estimated-steps", "-1"],
                      ["--estimated-tokens", "-1", "--estimated-steps", "-1"], ["--estimated-steps", "0"],
                      ["--estimated-tokens", "nan"], ["--estimated-tokens", "1.5"]):
            with self.subTest(extra):
                res = _cli([*base, *extra])
                self.assertNotEqual(res.returncode, 0)
                self.assertEqual(state.read_bytes(), snapshot)
        self.assertEqual(CircuitBreakerRouter.from_state_file(state).l2_tokens_used, 10)

    # ---- P2：字符串字面量 ----
    def test_string_literal_whitespace_is_preserved(self) -> None:
        known, other = 'f "a b" = x', 'f "a  b" = x'
        self.assertNotEqual(normalize_statement_strict(known), normalize_statement_strict(other))
        self.assertNotEqual(conservative_statement_key(known), conservative_statement_key(other))
        from research.amplifier.ir import normalize_statement_for_equivalence

        self.assertNotEqual(normalize_statement_for_equivalence(known), normalize_statement_for_equivalence(other))
        # 字面量外的空白仍归一化；字面量内大小写与转义原样保留；未闭合引号逐字比较
        self.assertEqual(normalize_statement_strict(known), normalize_statement_strict('f  "a b"   = x'))
        self.assertEqual(conservative_statement_key(known), conservative_statement_key('f  "a b"   = x'))
        self.assertNotEqual(normalize_statement_strict('f "A" = x'), normalize_statement_strict('f "a" = x'))
        esc_a, esc_b = r'f "a\" b" = x', r'f "a\"  b" = x'
        self.assertNotEqual(normalize_statement_strict(esc_a), normalize_statement_strict(esc_b))
        self.assertNotEqual(conservative_statement_key(esc_a), conservative_statement_key(esc_b))
        self.assertNotEqual(normalize_statement_strict('f "a = x'), normalize_statement_strict('f "a  = x'))
        self.assertNotEqual(conservative_statement_key('f "a = x'), conservative_statement_key('f "a  = x'))
        node = TheoremNode("n", "s", "N", (other,), "G", relation="implication")
        self.assertFalse(discover_routes(available_facts=[known], goal="G", nodes=[node])["has_closed_route"])
        same = TheoremNode("n", "s", "N", ('f  "a b" = x',), "G", relation="implication")
        self.assertTrue(discover_routes(available_facts=[known], goal="G", nodes=[same])["has_closed_route"])

    def test_derivation_verifier_rejects_literal_whitespace_forgery(self) -> None:
        known, other = 'f "a b" = x', 'f "a  b" = x'
        node = {"node_id": "n", "premises": [other], "conclusion": "G", "relation": "implication"}
        forged = {
            "conclusion": "G",
            "steps": [
                {"step_id": 0, "fact": known, "source": "available_fact", "node_id": None, "premise_step_ids": []},
                {"step_id": 1, "fact": "G", "source": "theorem", "node_id": "n", "premise_step_ids": [0]},
            ],
        }
        res = verify_derivation(forged, goal="G", available_facts=[known], nodes=[node])
        self.assertFalse(res["ok"], res)
        honest = verify_derivation(forged, goal="G", available_facts=[known], nodes=[{**node, "premises": [known]}])
        self.assertTrue(honest["ok"], honest)

    # ---- P2：--out 与状态文件冲突 ----
    def test_out_path_conflicting_with_state_file_is_rejected(self) -> None:
        prop = self.tmp / "p.json"
        prop.write_text(json.dumps(self._prop("conf"), ensure_ascii=False), encoding="utf-8")
        state = self.tmp / "state.json"
        first = _cli(["route-gate", "--proposal", str(prop), "--state-file", str(state), "--estimated-tokens", "5"])
        self.assertEqual(first.returncode, 0, first.stderr)
        snapshot = state.read_bytes()
        prop2 = self.tmp / "p2.json"
        prop2.write_text(json.dumps(self._prop("conf2"), ensure_ascii=False), encoding="utf-8")
        conflicts = [state, self.tmp / "sub" / ".." / "state.json", Path(str(state) + ".lock")]
        if os.name == "nt":
            conflicts.append(Path(str(state).upper()))
        link = self.tmp / "alias.json"
        try:
            os.symlink(state, link)
            conflicts.append(link)
        except (OSError, NotImplementedError):
            pass  # 无符号链接权限的平台：只验证其余等价写法
        (self.tmp / "sub").mkdir()
        for out in conflicts:
            with self.subTest(str(out)):
                r = _cli(["route-gate", "--proposal", str(prop2), "--state-file", str(state), "--out", str(out)])
                self.assertEqual(r.returncode, 2, r.stderr)
                a = _cli(["appeal", "--state-file", str(state), "--appeal-id", "conf",
                          "--appeal-reason", "新的结构证据需要复核", "--out", str(out)])
                self.assertEqual(a.returncode, 2, a.stderr)
                self.assertEqual(state.read_bytes(), snapshot)
        loaded = CircuitBreakerRouter.from_state_file(state)
        self.assertIn("conf", loaded.records)
        ok = _cli(["route-gate", "--proposal", str(prop2), "--state-file", str(state), "--out", str(self.tmp / "o.json")])
        self.assertEqual(ok.returncode, 0, ok.stderr)



class TestPR33FollowUp(unittest.TestCase):
    """PR #33 第二轮内部复核：退化隐藏引理、E1 完整性门禁一致性、--out 预检、严格 ASCII 整数、L0/L1 信任假设。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _prop_file(self, pid: str, level: str = "L2") -> Path:
        prop = build_proposal_ir(title=pid, natural_summary=pid, tactic_tag="T2", candidate_refs=[pid],
                                 proposal_id=pid, autonomy_level=level)
        path = self.tmp / f"{pid}.json"
        path.write_text(json.dumps(prop, ensure_ascii=False), encoding="utf-8")
        return path

    def test_degenerate_hidden_lemma_is_rejected(self) -> None:
        from research.amplifier.reconstruction import check_full_reconstruction as chk

        cases = {
            "empty_premises": ({"premises": [], "conclusion": "C"}, {"premises": [], "conclusion": "C"}),
            "premise_equals_conclusion": ({"premises": ["C"], "conclusion": "C"}, {"premises": ["C"], "conclusion": "C"}),
            "premise_equals_conclusion_up_to_spacing": (
                {"premises": ["A", "f  x"], "conclusion": "f x"}, {"premises": ["A", "f x"], "conclusion": "f x"}),
        }
        for name, (hidden, cand) in cases.items():
            with self.subTest(name):
                res = chk(hidden, cand, ["A", "C", "f x"], trajectory_ok=True)
                self.assertFalse(res["ok"])
                self.assertEqual(res["status"], "degenerate_hidden_lemma")

    def test_e1_integrity_gate_requires_failures_only_outside_capability(self) -> None:
        good = replay_bench._run_e1_suite(20261221)
        self.assertTrue(replay_bench._e1_failures_consistent(good))
        bad_inside = json.loads(json.dumps(good))
        inside = next(c for c in bad_inside["cases"] if c["generator_supported"])
        inside["rebuilt_hidden_bridge"] = False
        inside["reconstruction_status"] = "conclusion_mismatch"
        bad_inside["rebuilt_count"] -= 1
        self.assertFalse(replay_bench._e1_failures_consistent(bad_inside))
        bad_kind = json.loads(json.dumps(good))
        next(c for c in bad_kind["cases"] if not c["generator_supported"])["reconstruction_status"] = "invalid_derivation"
        self.assertFalse(replay_bench._e1_failures_consistent(bad_kind))
        bad_count = {**good, "rebuilt_count": good["rebuilt_count"] - 1}
        self.assertFalse(replay_bench._e1_failures_consistent(bad_count))
        with mock.patch.object(replay_bench, "_run_e1_suite", return_value=bad_kind):
            report = run_replay_suite(seed=20261221)
        self.assertFalse(report["pipeline_integrity_passed"])
        # 正式比率口径不变
        self.assertEqual(good["reconstruction_rate"], 0.6667)

    def test_out_precheck_rejects_directory_lock_and_other_router_state(self) -> None:
        prop = self._prop_file("pre")
        state = self.tmp / "state.json"
        first = _cli(["route-gate", "--proposal", str(prop), "--state-file", str(state), "--estimated-tokens", "5"])
        self.assertEqual(first.returncode, 0, first.stderr)
        other_state = self.tmp / "other_state.json"
        other = CircuitBreakerRouter(barriers=[])
        other.save_state(other_state)
        other_bytes = other_state.read_bytes()
        state_bytes = state.read_bytes()
        outdir = self.tmp / "outdir"
        outdir.mkdir()
        prop2 = self._prop_file("pre2")
        for out in (outdir, other_state, self.tmp / "something.lock"):
            with self.subTest(str(out)):
                r = _cli(["route-gate", "--proposal", str(prop2), "--state-file", str(state), "--out", str(out)])
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertNotIn("Traceback", r.stderr)
                a = _cli(["appeal", "--state-file", str(state), "--appeal-id", "pre",
                          "--appeal-reason", "新的结构证据需要复核", "--out", str(out)])
                self.assertEqual(a.returncode, 2, a.stderr)
                self.assertNotIn("Traceback", a.stderr)
        self.assertEqual(other_state.read_bytes(), other_bytes)
        self.assertEqual(state.read_bytes(), state_bytes)
        self.assertFalse((self.tmp / "something.lock").exists())
        # 覆盖自己上一次的 route-gate 输出仍然允许
        out = self.tmp / "o.json"
        for pid in ("pre3", "pre4"):
            r = _cli(["route-gate", "--proposal", str(self._prop_file(pid)), "--state-file", str(state), "--out", str(out)])
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_cli_integer_arguments_are_strict_ascii(self) -> None:
        from research.amplifier import cli

        for good, value in (("0", 0), ("15", 15), ("007", 7)):
            self.assertEqual(cli._nonnegative_int(good), value)
        for bad in ("1_000", "１２", "+5", " 5", "5 ", "-1", "", "1.0", "nan", "٣"):
            with self.subTest(bad):
                with self.assertRaises(argparse.ArgumentTypeError):
                    cli._nonnegative_int(bad)
        prop = self._prop_file("ascii")
        r = _cli(["route-gate", "--proposal", str(prop), "--estimated-tokens", "1_000"])
        self.assertEqual(r.returncode, 2)

    def test_self_declared_l0_l1_bypasses_l2_budget_known_trust_assumption(self) -> None:
        # 已知信任假设（docs 预算一节）：autonomy_level 由提交方自报，路由不核验；L0/L1 不计入 L2 预算。
        # 本测试固定当前行为；若日后改为独立核验级别，应同步修改文档与本测试。
        router = CircuitBreakerRouter(barriers=[], l2_token_budget=0, l2_step_budget=0, audit_rate=0.0)
        for level in ("L0", "L1"):
            with self.subTest(level):
                prop = build_proposal_ir(title=level, natural_summary=level, tactic_tag="T2", candidate_refs=[level],
                                         proposal_id=f"trust-{level}", autonomy_level=level)
                res = router.submit_proposal(prop, estimated_tokens=10_000, estimated_steps=100)
                self.assertNotEqual(res["action"], "paused_budget_exceeded")
                self.assertEqual((router.l2_tokens_used, router.l2_steps_used), (0, 0))
        l2 = build_proposal_ir(title="L2", natural_summary="L2", tactic_tag="T2", candidate_refs=["L2"], proposal_id="trust-L2")
        self.assertEqual(router.submit_proposal(l2, estimated_tokens=1)["action"], "paused_budget_exceeded")


if __name__ == "__main__":
    unittest.main()
