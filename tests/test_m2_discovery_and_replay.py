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
            TheoremNode("f1", "s1", "StepFwd", ("start",), "bilinear_ready", cost=1.0, tactic_tag="T2"),
            TheoremNode("b1", "s1", "StepBwd", ("dispersion_saving",), "minor_arc_goal", cost=1.0, tactic_tag="T2"),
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
            nodes=[TheoremNode("f1", "s", "AtoF", ("A",), "F", cost=1.0),
                   TheoremNode("b1", "s", "BtoG", ("B",), "G", cost=1.0)],
            max_depth=3, max_bridges=10,
        )
        self.assertTrue(pos["has_nontrivial_bridge"])
        good = [r for r in pos["routes"] if not r["v4_trivial_bridge"]]
        self.assertTrue(good)
        self.assertEqual(good[0]["bridge_lemma"]["difficulty_drop_evidence"]["reduced_subgoal"], "B")

    def test_e1_e2_e3_replay_suite_and_leak_audit_negative(self) -> None:
        report = run_replay_suite(seed=20261221)
        self.assertTrue(report["overall_passed"], json.dumps(report, ensure_ascii=False, indent=2))
        self.assertEqual(report["levels"]["E1"]["reconstruction_rate"], 1.0)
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


if __name__ == "__main__":
    unittest.main()
