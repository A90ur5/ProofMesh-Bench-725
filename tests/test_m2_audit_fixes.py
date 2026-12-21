"""PR #29 审计缺陷修复回归：V4 空心桥接、五项指标独立口径、熔断器跨进程状态、E2 自主合成。"""

from __future__ import annotations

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
    detect_trivial_bridge_reduction,
    discover_routes,
    normalize_statement_for_equivalence,
    rank_routes,
    run_replay_suite,
    synthesize_breaking_operator,
)
from research.amplifier import replay_bench  # noqa: E402
from research.amplifier.core_metrics import METRIC_KEYS  # noqa: E402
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
            TheoremNode("f1", "s", "AtoF", ("A",), "F", cost=1.0),
            TheoremNode("b1", "s", "BtoG", ("B",), "G", cost=1.0),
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
        index = {"b1": {"premises": ["B"], "conclusion": "G"}}
        good = build_drop_evidence(
            kind="dimension_reduced",
            reduced_subgoal="B",
            reduction_steps=[{"node_id": "b1", "premises": ["B"], "conclusion": "G"}],
        )
        base = {
            "id": "L",
            "statement": "F => G",
            "premise": "F",
            "conclusion": "G",
            "difficulty_drop_kind": "dimension_reduced",
            "difficulty_drop_mechanism": "反向经 b1 把 G 拆为 B",
            "forward_steps": 1,
        }
        ok = audit_bridge_lemmas(goal_statement="G", bridge_lemmas=[{**base, "difficulty_drop_evidence": good}], theorem_index=index)
        self.assertFalse(ok[0]["trivial"], ok)

        forged_cases = {
            "slogan_string": "parity eliminated, huge difficulty drop",
            "empty_dict": {},
            "subgoal_is_goal": build_drop_evidence(
                kind="dimension_reduced", reduced_subgoal="( g )",
                reduction_steps=[{"node_id": "b1", "premises": ["B"], "conclusion": "G"}],
            ),
            "unknown_theorem": build_drop_evidence(
                kind="dimension_reduced", reduced_subgoal="B",
                reduction_steps=[{"node_id": "ghost", "premises": ["B"], "conclusion": "G"}],
            ),
            "tampered_digest": {**good, "reduced_subgoal": "C"},
            "trivial_kind": build_drop_evidence(
                kind="classical_tool_reducible", reduced_subgoal="B",
                reduction_steps=[{"node_id": "b1", "premises": ["B"], "conclusion": "G"}],
            ),
            "empty_chain": build_drop_evidence(kind="dimension_reduced", reduced_subgoal="B", reduction_steps=[]),
            "circular_premise": build_drop_evidence(
                kind="dimension_reduced", reduced_subgoal="F",
                reduction_steps=[{"node_id": "b1", "premises": ["B"], "conclusion": "G"}],
            ),
        }
        for name, ev in forged_cases.items():
            res = audit_bridge_lemmas(goal_statement="G", bridge_lemmas=[{**base, "difficulty_drop_evidence": ev}], theorem_index=index)
            self.assertTrue(res[0]["trivial"], name)
            self.assertIn("missing_drop_evidence", res[0]["reason_codes"], name)
        # 没有 theorem_index 时 fail-closed。
        res = audit_bridge_lemmas(goal_statement="G", bridge_lemmas=[{**base, "difficulty_drop_evidence": good}])
        self.assertTrue(res[0]["trivial"])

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
            "trajectory_clean_rate": 1.0, "cases": [],
        }
        with mock.patch.object(replay_bench, "_run_e1_suite", return_value=fake_e1):
            changed = run_replay_suite(seed=20261221)
        base = self.report["five_core_metrics"]
        new = changed["five_core_metrics"]
        self.assertEqual(new["valuable_route_recall"], base["valuable_route_recall"])
        self.assertEqual(new["cross_theorem_composition_success_rate"], base["cross_theorem_composition_success_rate"])
        self.assertEqual(new["blind_breakthrough_reconstruction_rate"]["numerator"], 0)
        self.assertFalse(changed["overall_passed"])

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
        self.tmp = Path(self._tmp.name)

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


class TestE2AutonomousSynthesis(unittest.TestCase):
    def test_inputs_carry_no_answer_and_synthesis_breaks_barrier(self) -> None:
        for seed in (20261221, 7, 11):
            for problem in (replay_bench._e2_cone_problem(seed), replay_bench._e2_equality_problem(seed)):
                self.assertEqual(set(problem), {"mode", "dictionary", "target"})
                blob = json.dumps(problem)
                self.assertNotIn("SyntheticBreakOp", blob)
                self.assertNotIn("candidates", blob)
                rep = synthesize_breaking_operator(problem)
                self.assertTrue(rep["passed"], rep)
                synth = rep["synthesized"]
                a_new = [Fraction(v) for v in synth["profile"]]
                dict_vecs = [[Fraction(v) for v in d["profile"]] for d in problem["dictionary"]]
                target = [Fraction(v) for v in problem["target"]]
                # 合成结果不是输入中的任何向量，也不是目标的复制/缩放。
                self.assertNotIn(a_new, dict_vecs)
                self.assertFalse(replay_bench_parallel(a_new, target))
                self.assertLessEqual(synth["ast_depth"], cegis_barrier.DEFAULT_ANTI_CHEAT["max_ast_depth"])
                self.assertLessEqual(synth["node_count"], cegis_barrier.DEFAULT_ANTI_CHEAT["max_node_count"])
                self.assertLessEqual(synth["free_params"], cegis_barrier.DEFAULT_ANTI_CHEAT["max_free_params"])
                # 测试侧独立复核：y 来自 cegis_barrier，<y, a_new> 符合模式要求，加入后障碍被打破。
                mode = problem["mode"]
                barrier = (
                    cegis_barrier.synthesize_equality_barrier(dict_vecs, target)
                    if mode == "equality"
                    else cegis_barrier.synthesize_farkas_cone_barrier(dict_vecs, target)
                )
                self.assertEqual(barrier["status"], "barrier_found")
                ip = cegis_barrier.dot(barrier["separator"], a_new)
                self.assertTrue(ip > 0 if mode == "cone" else ip != 0)
                after = (
                    cegis_barrier.synthesize_equality_barrier(dict_vecs + [a_new], target)
                    if mode == "equality"
                    else cegis_barrier.synthesize_farkas_cone_barrier(dict_vecs + [a_new], target)
                )
                self.assertEqual(after["status"], "barrier_broken")
                ver = cegis_barrier.verify_barrier_certificate(
                    dict_vecs + [a_new], target, after["separator"], after["primal_witness"], mode
                )
                self.assertTrue(ver["verified"])
                self.assertTrue(rep["independent_verification"]["verified"])
                self.assertGreater(rep["search_nodes_expanded"], 0)

    def test_preset_answer_keys_rejected(self) -> None:
        problem = replay_bench._e2_cone_problem(20261221)
        with self.assertRaises(ValueError):
            synthesize_breaking_operator({**problem, "candidates": [{"profile": ["0", "0", "0", "1"]}]})

    def test_anti_goodhart_rejects_copies_and_huge_coefficients(self) -> None:
        problem = replay_bench._e2_cone_problem(20261221)
        rep = synthesize_breaking_operator(problem)
        rej = rep["anti_cheat_rejections"]
        self.assertGreater(rej["target_copy_or_scaled_copy"], 0)
        self.assertGreater(rej["bookkeeping_projection_only"], 0)
        tight = synthesize_breaking_operator(
            {"mode": "cone", "dictionary": [{"profile": ["1", "0"]}], "target": ["0", "100"]},
            budget={"max_abs_coefficient": 2},
        )
        self.assertGreater(tight["anti_cheat_rejections"]["coefficient_cap"], 0)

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
        for case in auto["cases"]:
            self.assertEqual(case["input_keys"], ["dictionary", "mode", "target"])


def replay_bench_parallel(u: list[Fraction], v: list[Fraction]) -> bool:
    from research.amplifier.operator_synthesis import _is_parallel

    return _is_parallel(u, v)


if __name__ == "__main__":
    unittest.main()
