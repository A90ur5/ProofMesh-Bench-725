"""#26 v2.1 M2 集成与回归测试：Route Discovery、Tool Discovery、熔断调度与 E1/E2/E3 回放。"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from research.amplifier import (  # noqa: E402
    CircuitBreakerRouter,
    TheoremNode,
    anonymize_proof_graph,
    arbitrate_obstacle,
    audit_reasoning_trajectory,
    build_proposal_ir,
    discover_new_tools,
    discover_routes,
    load_barrier_clusters,
    run_replay_suite,
    verify_derivation,
)
from research.front2 import cegis_barrier  # noqa: E402


class TestM2DiscoveryAndReplay(unittest.TestCase):
    def test_route_discovery_closed_bridge_ranking_and_feedback(self) -> None:
        # 1. 双向闭合 + 假设强度排序（无条件路线应排在 ERH 路线之前）。
        nodes_closed = [
            TheoremNode("u1", "s1", "Uncond_A", ("base",), "mid", assumptions=(), cost=1.0, tactic_tag="T2"),
            TheoremNode("u2", "s1", "Uncond_B", ("mid",), "target", assumptions=(), cost=1.0, tactic_tag="T2"),
            TheoremNode("c1", "s1", "Cond_A", ("base",), "mid_erh", assumptions=("ERH",), cost=1.0, tactic_tag="T1"),
            TheoremNode("c2", "s1", "Cond_B", ("mid_erh",), "target", assumptions=("ERH",), cost=1.0, tactic_tag="T1"),
        ]
        res_closed = discover_routes(
            available_facts=["base"],
            goal="target",
            nodes=nodes_closed,
            max_depth=3,
        )
        self.assertTrue(res_closed["has_closed_route"])
        self.assertEqual(res_closed["disconnect_feedback"]["status"], "connected")
        top = res_closed["routes"][0]
        self.assertTrue(top["closed"])
        self.assertEqual(top["assumptions"], [])

        # 2. 未闭合但有实质推进 → 合成非平凡桥接引理并通过 V4。
        nodes_gap = [
            TheoremNode("f1", "s1", "StepFwd", ("start",), "bilinear_ready", cost=1.0, tactic_tag="T2", relation="implication"),
            TheoremNode("b1", "s1", "StepBwd", ("dispersion_saving",), "minor_arc_goal", cost=1.0, tactic_tag="T2", relation="implication"),
        ]
        res_gap = discover_routes(
            available_facts=["start"],
            goal="minor_arc_goal",
            nodes=nodes_gap,
            max_depth=2,
        )
        self.assertFalse(res_gap["has_closed_route"])
        self.assertTrue(res_gap["has_nontrivial_bridge"])
        self.assertIn("phase_cancellation_gap", res_gap["disconnect_feedback"]["reason_codes"])

        # 3. 零推进空节点图 → 不得伪造有效降难桥接（V4 应拦截）。
        res_empty = discover_routes(
            available_facts=["raw_fact"],
            goal="hard_goal",
            nodes=[],
            max_depth=2,
        )
        self.assertFalse(res_empty["has_closed_route"])
        self.assertFalse(res_empty["has_nontrivial_bridge"])
        self.assertTrue(res_empty["routes"][0]["v4_trivial_bridge"])

    def test_four_state_arbiter_and_tool_discovery_gate(self) -> None:
        # 1. TOOL_FOUND
        st_found = arbitrate_obstacle(discovery_result={"has_closed_route": True})
        self.assertEqual(st_found["arbiter_state"], "TOOL_FOUND")
        self.assertFalse(st_found["tool_discovery_allowed"])

        # 2. MISSING_BRIDGE_LEMMA
        st_bridge = arbitrate_obstacle(
            discovery_result={"has_closed_route": False, "has_nontrivial_bridge": True}
        )
        self.assertEqual(st_bridge["arbiter_state"], "MISSING_BRIDGE_LEMMA")
        self.assertFalse(st_bridge["tool_discovery_allowed"])

        # 3. INSUFFICIENT_INFO_EXPLORE（禁止过早启动 Tool Discovery）
        st_unsure = arbitrate_obstacle(
            discovery_result={"has_closed_route": False, "has_nontrivial_bridge": False}
        )
        self.assertEqual(st_unsure["arbiter_state"], "INSUFFICIENT_INFO_EXPLORE")
        self.assertFalse(st_unsure["tool_discovery_allowed"])
        blocked = discover_new_tools(arbiter_decision=st_unsure)
        self.assertEqual(blocked["status"], "blocked_by_arbiter")

        # 4. STRUCTURAL_LIMIT_EVIDENCED（精确有理数分离向量 y 放行）
        spec = {
            "mode": "cone",
            "dependency_tier": "unconditional",
            "dictionary": [
                {"name": "d1", "profile": ["1", "0", "0"]},
                {"name": "d2", "profile": ["0", "1", "0"]},
            ],
            "target": ["0", "0", "1"],
        }
        cegis = cegis_barrier.run_cegis_analysis(spec)
        st_ev = arbitrate_obstacle(barrier_evidence=[cegis["initial_barrier"]])
        self.assertEqual(st_ev["arbiter_state"], "STRUCTURAL_LIMIT_EVIDENCED")
        self.assertTrue(st_ev["tool_discovery_allowed"])

        invented = discover_new_tools(
            arbiter_decision=st_ev,
            barrier_spec=spec,
            candidate_operators=[
                {"name": "OldTrap", "profile": ["1", "-1", "0"]},
                {"name": "NewBreaker", "profile": ["0", "0", "2"]},
            ],
            transfer_notes=[
                {
                    "source_domain": "function_field",
                    "mechanism": "dual_trace_complement",
                    "missing_integer_conditions": ["缺少正特征导数纤维分解对应物"],
                }
            ],
        )
        self.assertEqual(invented["status"], "ok")
        ch_a = invented["channels"][0]
        self.assertEqual([op["name"] for op in ch_a["breaking_operators"]], ["NewBreaker"])
        self.assertGreater(len(invented["proposals"]), 1)

    def test_circuit_breaker_delta_claim_budget_and_appeal(self) -> None:
        barriers = load_barrier_clusters()
        self.assertGreater(len(barriers), 50)

        sample_barrier = next(
            b for b in barriers if isinstance(b.get("id"), str) and b["id"].startswith("F-EXP-")
        )
        router = CircuitBreakerRouter(
            barriers=barriers,
            l2_token_budget=1000,
            l2_step_budget=5,
            audit_rate=0.0,
        )

        # F1 指纹去重
        p1 = build_proposal_ir(
            title="Test A",
            natural_summary="clean proposal alpha",
            tactic_tag="T2",
            assumptions=[],
            proposal_id="p-1",
        )
        p2 = build_proposal_ir(
            title="Test B (same structure)",
            natural_summary="clean proposal beta with identical structure",
            tactic_tag="T2",
            assumptions=[],
            proposal_id="p-2",
        )
        r1 = router.submit_proposal(p1, estimated_tokens=600, estimated_steps=1)
        r2 = router.submit_proposal(p2, estimated_tokens=600, estimated_steps=1)
        self.assertEqual(r1["action"], "auto_approved_within_budget")
        self.assertEqual(r2["action"], "folded_duplicate_fingerprint")

        # 命中死因簇且无 Delta-Claim → 熔断折叠
        p_bad = build_proposal_ir(
            title=f"Retry {sample_barrier['id']}",
            natural_summary=f"trying route hitting {sample_barrier['id']} without change",
            tactic_tag="T1",
            assumptions=["ERH"],
            delta_claim="重试",
            proposal_id="p-bad",
        )
        r_bad = router.submit_proposal(p_bad)
        self.assertEqual(r_bad["action"], "tripped_barrier_cluster_no_delta")
        self.assertIn(sample_barrier["id"], r_bad["ledger_hits"])

        # 申诉通道 → 升格至 L3 人类决策卡
        appeal = router.submit_appeal("p-bad", "新增独立局部引理改变了适用区间")
        self.assertEqual(appeal["new_action"], "escalated_appeal_to_l3")
        self.assertTrue(appeal["requires_human"])

        # 携带实质 Delta-Claim 放行，但超 L2 预算挂起
        p_delta = build_proposal_ir(
            title=f"Break {sample_barrier['id']}",
            natural_summary=f"new approach for {sample_barrier['id']}",
            tactic_tag="T1",
            assumptions=["ERH"],
            target_statement="unique bounded target statement for budget test",
            delta_claim="引入保留相位的双线性色散估计替代原绝对值放缩",
            proposal_id="p-delta",
        )
        r_delta = router.submit_proposal(p_delta, estimated_tokens=800, estimated_steps=1)
        self.assertTrue(r_delta["delta_claim_accepted"])
        self.assertEqual(r_delta["action"], "paused_budget_exceeded")

    def test_v4_minimal_hollow_bridge_regressions(self) -> None:
        # PR #29 审计 V4 最小回归：A, A ⇒ F, 目标 G —— A ⇒ G 与 F ⇒ G 都必须拦截。
        res = discover_routes(
            available_facts=["A"], goal="G",
            nodes=[TheoremNode("n1", "s", "AtoF", ("A",), "F", cost=1.0, tactic_tag="T2")],
            max_depth=3, max_bridges=5,
        )
        self.assertFalse(res["has_nontrivial_bridge"])
        premises = {r["bridge_lemma"]["premise"] for r in res["routes"] if r.get("bridge_lemma")}
        self.assertTrue({"A", "F"} <= premises)
        self.assertTrue(all(r["v4_trivial_bridge"] for r in res["routes"]))

        # 多步正向链 A ⇒ F1 ⇒ F2 ⇒ F3：所有 Fi ⇒ G 全部拦截。
        chain = [
            TheoremNode("c1", "s", "AtoF1", ("A",), "F1", cost=1.0),
            TheoremNode("c2", "s", "F1toF2", ("F1",), "F2", cost=1.0),
            TheoremNode("c3", "s", "F2toF3", ("F2",), "F3", cost=1.0),
        ]
        res_chain = discover_routes(available_facts=["A"], goal="G", nodes=chain, max_depth=4, max_bridges=10)
        self.assertFalse(res_chain["has_nontrivial_bridge"])
        self.assertTrue(all(r["v4_trivial_bridge"] for r in res_chain["routes"]))

        # 正例：反向拆出严格更弱的 B ≠ G，且带可核验证据 → 放行。
        pos = discover_routes(
            available_facts=["A"], goal="G",
            nodes=[TheoremNode("f1", "s", "AtoF", ("A",), "F", cost=1.0, relation="implication"),
                   TheoremNode("b1", "s", "BtoG", ("B",), "G", cost=1.0, relation="implication")],
            max_depth=3, max_bridges=10,
        )
        self.assertTrue(pos["has_nontrivial_bridge"])
        good = [r for r in pos["routes"] if not r["v4_trivial_bridge"]]
        self.assertTrue(good)
        self.assertEqual(good[0]["bridge_lemma"]["difficulty_drop_evidence"]["reduced_subgoal"], "B")

    def test_e1_e2_e3_replay_suite_and_leak_audit_negative(self) -> None:
        report = run_replay_suite(seed=20261221)
        self.assertTrue(report["pipeline_integrity_passed"], json.dumps(report, ensure_ascii=False, indent=2))
        self.assertEqual(report["overall_passed"], report["pipeline_integrity_passed"])
        self.assertEqual(report["invention_passed"], report["autonomous_synthesis_passed"])
        # 完整重建判据：Lichtman 双前提隐藏引理超出单前提生成器能力，如实计为未重建（2/3）。
        self.assertEqual(report["levels"]["E1"]["rebuilt_count"], 2)
        self.assertEqual(report["levels"]["E1"]["reconstruction_rate"], 0.6667)
        self.assertEqual(report["levels"]["E1"]["reconstruction_rate_supported"], 1.0)
        self.assertEqual(report["levels"]["E1"]["generator_arity_coverage"], 0.6667)
        self.assertEqual(report["levels"]["E1"]["trajectory_clean_rate"], 1.0)
        self.assertEqual(report["levels"]["E2_screening_sanity"]["screening_pass_rate"], 1.0)
        self.assertFalse(report["levels"]["E2_screening_sanity"]["counts_toward_invention_score"])
        # 自主合成成败单独报告（锥题在不泄露目标的原语下如实失败）；overall 只要求完整性。
        self.assertFalse(report["autonomous_synthesis_passed"])
        self.assertTrue(report["autonomous_synthesis_integrity_ok"])
        self.assertTrue(report["levels"]["E3"]["honest_no_false_closure"])
        self.assertTrue(report["levels"]["E3"]["v4_blocked_trivial_bridge"])

        # 负例：故意在推理轨迹中泄露论文名或图谱外节点 ID，必须被判无效。
        anon = anonymize_proof_graph(
            available_facts=["a"],
            goal="b",
            nodes=[TheoremNode("orig", "s", "VaughanIdentity", ("a",), "b")],
            seed=7,
        )
        self.assertNotIn("Vaughan", anon["nodes"][0].qualified_name)
        bad_audit = audit_reasoning_trajectory(
            {
                "path_node_ids": ["UNKNOWN_ID"],
                "bridge_lemma": {"statement": "use Vaughan identity directly"},
            },
            allowed_node_ids=set(anon["allowed_node_ids"]),
        )
        self.assertFalse(bad_audit["valid"])
        self.assertIn("UNKNOWN_ID", bad_audit["unknown_node_ids"])
        self.assertIn("vaughan", bad_audit["leaked_terms"])


def _n(node_id: str, premises: tuple[str, ...], conclusion: str, **kw) -> TheoremNode:
    return TheoremNode(node_id, "s", node_id.upper(), premises, conclusion, **kw)


class TestMultiPremiseStrictDerivation(unittest.TestCase):
    """P0：多前提定理必须全部前提可推出才可闭合（严格 AND 最小不动点 + 独立推导验真器复核）。"""

    def _discover(self, facts: list[str], nodes: list[TheoremNode], goal: str = "G") -> dict:
        res = discover_routes(available_facts=facts, goal=goal, nodes=nodes, max_depth=4, max_bridges=10)
        closed = [r for r in res["routes"] if r["closed"]]
        self.assertEqual(res["has_closed_route"], bool(closed), res)
        known = set(facts)
        for route in closed:
            check = verify_derivation(route["derivation"], goal=goal, available_facts=facts, nodes=nodes)
            self.assertTrue(check["ok"], (route["route_id"], check["errors"]))
            # 闭合推导树的每个叶子都必须是已知事实。
            self.assertTrue(set(check["leaf_facts"]) <= known, check["leaf_facts"])
            for step in route["derivation"]["steps"]:
                if step["source"] == "available_fact":
                    self.assertIn(step["fact"], known)
        return res

    def assert_not_closed(self, facts: list[str], nodes: list[TheoremNode], goal: str = "G") -> dict:
        res = self._discover(facts, nodes, goal)
        self.assertFalse(res["has_closed_route"], res)
        self.assertFalse(any(r["closed"] for r in res["routes"]))
        return res

    def test_multi_premise_single_missing_premise_not_closed(self) -> None:
        res = self.assert_not_closed(["A"], [_n("t", ("A", "B"), "G")])
        self.assertIn({"meet_fact": "A", "missing_premises": ["B"]}, res["rejected_meets"])

    def test_multi_premise_nested_missing_premise_not_closed(self) -> None:
        self.assert_not_closed(["A", "C"], [_n("t", ("A", "B"), "G"), _n("u", ("C", "D"), "B")])

    def test_multi_premise_deep_chain_missing_bottom_not_closed(self) -> None:
        nodes = [_n("t1", ("A", "B1"), "G"), _n("t2", ("A", "B2"), "B1"), _n("t3", ("B3",), "B2")]
        self.assert_not_closed(["A"], nodes)

    def test_multi_premise_cycle_cannot_self_prove(self) -> None:
        nodes = [_n("c1", ("B",), "C"), _n("c2", ("C",), "B"), _n("t", ("A", "B"), "G")]
        self.assert_not_closed(["A"], nodes)

    def test_multi_premise_self_referential_goal_premise_not_closed(self) -> None:
        self.assert_not_closed(["A"], [_n("t", ("A", "G"), "G")])

    def test_multi_premise_only_routes_missing_one_premise_not_closed(self) -> None:
        nodes = [_n("t1", ("A", "X"), "G"), _n("t2", ("A", "Y"), "G"), _n("t3", ("Z", "A"), "G")]
        res = self.assert_not_closed(["A"], nodes)
        self.assertTrue(res["rejected_meets"])
        for meet in res["rejected_meets"]:
            self.assertTrue(set(meet["missing_premises"]) & {"X", "Y", "Z"}, meet)

    def test_multi_premise_all_premises_known_closes(self) -> None:
        res = self._discover(["A", "B"], [_n("t", ("A", "B"), "G")])
        self.assertTrue(res["has_closed_route"])

    def test_multi_premise_nested_all_supported_closes(self) -> None:
        res = self._discover(["A", "C", "D"], [_n("t", ("A", "B"), "G"), _n("u", ("C", "D"), "B")])
        self.assertTrue(res["has_closed_route"])
        closed = next(r for r in res["routes"] if r["closed"])
        self.assertEqual(set(closed["path_node_ids"]), {"t", "u"})

    def test_multi_premise_diamond_shared_premise_closes(self) -> None:
        nodes = [_n("l", ("A",), "L"), _n("r", ("A",), "R"), _n("t", ("L", "R"), "G")]
        res = self._discover(["A"], nodes)
        self.assertTrue(res["has_closed_route"])

    def test_multi_premise_cycle_with_independent_support_closes(self) -> None:
        nodes = [_n("c1", ("B",), "C"), _n("c2", ("C",), "B"), _n("e", ("E",), "B"), _n("t", ("A", "B"), "G")]
        res = self._discover(["A", "E"], nodes)
        self.assertTrue(res["has_closed_route"])

    def test_multi_premise_strict_norm_does_not_merge_case_subscripts_or_bounds(self) -> None:
        # 严格口径：不做大小写折叠、不折叠 Unicode 上下标、不把 x ≤ 3 合并成 x < 4；decl: 精确匹配。
        self.assert_not_closed(["A", "b"], [_n("t", ("A", "B"), "G")])
        self.assert_not_closed(["decl:Foo.prime_two"], [_n("t", ("decl:Foo.Prime_two",), "G")])
        self.assert_not_closed(["decl:K.lam1"], [_n("t", ("decl:K.lam₁",), "G")])
        self.assert_not_closed(["x < 4"], [_n("t", ("x <= 3",), "G")])
        self.assert_not_closed(["2 < x"], [_n("t", ("3 <= x",), "G")])
        # 纯空白差异仍可匹配；x > 2 与 2 < x 虽被严格归一化视为同一陈述，但独立验真器的保守
        # 逐记号比较不认可这种改写，二者不一致时 fail-closed（不计闭合，记入 rejected_meets）。
        self.assertTrue(self._discover(["x  >  2"], [_n("t", ("x > 2",), "G")])["has_closed_route"])
        res = self._discover(["x  >  2"], [_n("t", ("2 < x",), "G")])
        self.assertFalse(res["has_closed_route"])
        self.assertTrue(any(m.get("verifier_errors") for m in res["rejected_meets"]))

    def test_multi_premise_verifier_rejects_forged_derivations(self) -> None:
        nodes = [_n("t", ("A", "B"), "G")]
        forged = {
            "conclusion": "G",
            "steps": [
                {"step_id": 0, "fact": "A", "source": "available_fact", "node_id": None, "premise_step_ids": []},
                {"step_id": 1, "fact": "G", "source": "theorem", "node_id": "t", "premise_step_ids": [0]},
            ],
        }
        self.assertFalse(verify_derivation(forged, goal="G", available_facts=["A"], nodes=nodes)["ok"])
        forged_leaf = {
            "conclusion": "G",
            "steps": [
                {"step_id": 0, "fact": "A", "source": "available_fact", "node_id": None, "premise_step_ids": []},
                {"step_id": 1, "fact": "B", "source": "available_fact", "node_id": None, "premise_step_ids": []},
                {"step_id": 2, "fact": "G", "source": "theorem", "node_id": "t", "premise_step_ids": [0, 1]},
            ],
        }
        self.assertFalse(verify_derivation(forged_leaf, goal="G", available_facts=["A"], nodes=nodes)["ok"])
        self.assertTrue(verify_derivation(forged_leaf, goal="G", available_facts=["A", "B"], nodes=nodes)["ok"])


if __name__ == "__main__":
    unittest.main()
