"""#34 复审 P1-2 / P1-1（半）回归：E1_real_atlas 按候选记录实际阻断原因，不再把“全部被拦”一律归因于缺少关系。

- 全部候选仅因缺少可信关系被 V4 拦截 → not_measured + 关系归因，正式比率 null；
- 关系已显式标注但全部重建失败（等价/加强版/空心）→ measured、比率 0，不归因于关系；
- 混合样本：只在可评用例上计分，保留原始分母与覆盖率；
- 人工 test-only 关系标注夹具（带显式来源）证明计分路径可达，但绝不记 measured_real_corpus；
- 轨迹审计失败的用例不累计命中；V5 cross_slot_unaligned 候选显式不计分。
全部用例使用内联最小 atlas 夹具，不依赖外部二进制。
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import research.amplifier.atlas_to_graph as ag  # noqa: E402
from research.amplifier.atlas_to_graph import (  # noqa: E402
    BLOCK_AUDIT,
    BLOCK_HOLLOW,
    BLOCK_RELATION_MISSING,
    BLOCK_STRENGTHENED,
    BLOCK_V5,
    NOT_MEASURED_MISSING_RELATION,
    RELATION_ANNOTATIONS_SCHEMA,
    AtlasGraphError,
    apply_relation_annotations,
    build_theorem_graph,
    run_e1_real_atlas,
)

CHAIN = [f"n{i}" for i in range(6)]  # K.n0 <- K.n1 <- ... <- K.n5（每步一条前提）


def _entry(eid, qual, refs):
    ns, _, decl = qual.rpartition(".")
    return {
        "id": eid, "slot_id": "s", "rel_path": "s/F.lean", "line_no": 1, "namespace": ns,
        "decl_name": decl, "qualified_name": qual, "kind": "theorem", "imports": [], "opens": [],
        "explicit_assumptions": [], "implicit_scope_assumptions": [], "all_assumptions": [],
        "primitive_only": True, "non_primitive_symbols": [], "has_sorry": False,
        "triple": {"exact_signature": f"theorem {qual}", "expanded_hypotheses": [], "non_primitive_symbols": []},
        "referenced_decls": sorted(set(refs)),
    }


def _chain_graph():
    entries = [_entry(str(i), "K." + k, ["K." + CHAIN[i - 1]] if i else []) for i, k in enumerate(CHAIN)]
    return build_theorem_graph({"schema_version": 2, "generator": "pm-atlas/0.3.0", "slots": [], "stats": {},
                                "entries": entries})


def _annotations(relation, names, *, kind="test_only_fixture"):
    # 人工标注夹具：每条都写明依据（此处为测试链 K.nI 的证明“直接 apply 前件 K.n(I-1)”）
    return {
        "schema": RELATION_ANNOTATIONS_SCHEMA,
        "fixture_kind": kind,
        "entries": [
            {"qualified_name": "K." + k, "relation": relation,
             "source": f"test-only 人工核对：K.{k} 的证明直接 apply 其唯一前件（{relation}）"}
            for k in names
        ],
    }


VERIFIED = {"verified": True, "reasons": []}


class TestE1BlockReasonAttribution(unittest.TestCase):
    def test_all_candidates_missing_relation_is_not_measured_with_attribution(self) -> None:
        res = run_e1_real_atlas(_chain_graph(), corpus_kind="synthetic", corpus_label="chain")
        d = res["diagnostics"]
        self.assertEqual(res["measurement_status"], "not_measured")
        self.assertEqual(res["not_measured_reason"], NOT_MEASURED_MISSING_RELATION)
        self.assertGreater(res["total_cases"], 0)
        self.assertEqual(res["evaluable_cases"], 0)
        self.assertEqual(res["evaluable_coverage"], 0.0)
        for key in ("reconstruction_rate_top1", "reconstruction_rate_any", "trajectory_clean_rate"):
            self.assertIsNone(res[key], key)
        self.assertIsNone(res["baselines"]["random_pair_full_expected_rate"])
        self.assertIsNone(res["endpoint_hit_baseline"]["random_pair_expected_rate"])
        self.assertIsNone(res["metric"]["value"])
        # 原始计数保留在诊断中，且按原因分开
        self.assertGreater(d["bridge_candidates_total"], 0)
        self.assertGreater(d["blocked_reason_counts"][BLOCK_RELATION_MISSING], 0)
        self.assertGreater(d["blocked_reason_counts"][BLOCK_HOLLOW], 0)
        self.assertFalse(d["all_v4_blocked_are_missing_relation"])  # 另有真实空心桥接，不笼统归因
        self.assertEqual(sum(d["blocked_reason_counts"].values()), d["bridge_candidates_blocked"])
        for c in res["cases"]:
            self.assertFalse(c["evaluable"])
            self.assertIsNone(c["rebuilt_top1"])

    def test_evaluable_but_all_wrong_is_measured_zero_not_relation(self) -> None:
        for rel in ("iff", "definitional_unfolding"):
            with self.subTest(relation=rel):
                g = apply_relation_annotations(_chain_graph(), _annotations(rel, CHAIN))
                res = run_e1_real_atlas(g, corpus_kind="synthetic", corpus_label="chain")
                counts = res["diagnostics"]["blocked_reason_counts"]
                self.assertEqual(res["measurement_status"], "measured_offline_synthetic")
                self.assertIsNone(res["not_measured_reason"])
                self.assertEqual(res["evaluable_cases"], res["total_cases"])
                self.assertEqual(res["reconstruction_rate_top1"], 0.0)
                self.assertEqual(res["reconstruction_rate_any"], 0.0)
                self.assertEqual(counts[BLOCK_RELATION_MISSING], 0)
                self.assertGreater(counts[BLOCK_STRENGTHENED] + counts[BLOCK_HOLLOW], 0)
                self.assertFalse(res["diagnostics"]["all_v4_blocked_are_missing_relation"])
                self.assertEqual(res["metric"]["value"], 0.0)

    def test_mixed_sample_scores_only_evaluable_cases(self) -> None:
        g = apply_relation_annotations(_chain_graph(), _annotations("implication", CHAIN[:4]))
        res = run_e1_real_atlas(g, corpus_kind="synthetic", corpus_label="chain")
        n, n_ev = res["total_cases"], res["evaluable_cases"]
        self.assertGreater(n_ev, 0)
        self.assertLess(n_ev, n)
        self.assertEqual(res["diagnostics"]["unevaluable_cases"], n - n_ev)
        self.assertEqual(res["evaluable_coverage"], round(n_ev / n, 4))
        self.assertEqual(res["measurement_status"], "measured_offline_synthetic")
        self.assertEqual(res["metric"]["denominator"], n_ev)
        self.assertEqual(res["metric"]["numerator"], res["diagnostics"]["rebuilt_top1_evaluable"])
        self.assertGreater(res["diagnostics"]["blocked_reason_counts"][BLOCK_RELATION_MISSING], 0)
        for c in res["cases"]:
            has_missing = any(BLOCK_RELATION_MISSING in b["blocks"] for b in c["bridge_candidates"])
            self.assertEqual(c["evaluable"], not has_missing)
            if not c["evaluable"]:
                self.assertIsNone(c["rebuilt_top1"])

    def test_labeled_test_only_fixture_reaches_scoring_path(self) -> None:
        g = apply_relation_annotations(_chain_graph(), _annotations("implication", CHAIN))
        self.assertEqual(g["relation_annotations"]["fixture_kind"], "test_only_fixture")
        self.assertTrue(all(nd["relation"] == "implication" and nd["relation_source"] for nd in g["nodes"]))
        res = run_e1_real_atlas(g, corpus_kind="synthetic", corpus_label="chain")
        self.assertEqual(res["measurement_status"], "measured_offline_synthetic")
        self.assertEqual(res["evaluable_cases"], res["total_cases"])
        self.assertGreater(res["diagnostics"]["bridge_candidates_scorable"], 0)
        self.assertGreater(res["diagnostics"]["rebuilt_top1_evaluable"], 0)  # 计分分支确实可达且命中
        self.assertGreater(res["reconstruction_rate_top1"], 0.0)
        hit = next(c for c in res["cases"] if c["rebuilt_top1"])
        first = next(b for b in hit["bridge_candidates"] if not b["blocks"])
        self.assertTrue(first["full_reconstruction"] and first["closes_goal_if_proved"])
        self.assertEqual(first["reconstruction_status"], "full_reconstruction")
        self.assertEqual(res["criterion"], "check_full_reconstruction")

    def test_test_only_annotations_never_count_as_real_corpus(self) -> None:
        g = apply_relation_annotations(_chain_graph(), _annotations("implication", CHAIN))
        res = run_e1_real_atlas(g, corpus_kind="real", corpus_label="chain", provenance=VERIFIED)
        self.assertEqual(res["measurement_status"], "measured_offline_synthetic")
        self.assertFalse(res["metric"]["is_real_corpus"])
        self.assertIn("test_only_fixture", res["downgrade_reason"])

    def test_unannotated_graph_is_not_default_labeled_implication(self) -> None:
        g = _chain_graph()
        self.assertNotIn("relation_annotations", g)
        nodes = ag.theorem_nodes_from_graph(g)
        self.assertTrue(all(n.relation == "unspecified" for n in nodes))


class TestRelationAnnotationsFailClosed(unittest.TestCase):
    def test_invalid_annotations_rejected(self) -> None:
        g = _chain_graph()
        good = _annotations("implication", ["n1"])
        bad_cases = {
            "schema": dict(good, schema="other"),
            "fixture_kind": dict(good, fixture_kind="auto_default"),
            "empty": dict(good, entries=[]),
            "unknown_decl": dict(good, entries=[dict(good["entries"][0], qualified_name="K.nope")]),
            "duplicate": dict(good, entries=good["entries"] * 2),
            "unspecified": dict(good, entries=[dict(good["entries"][0], relation="unspecified")]),
            "bogus_relation": dict(good, entries=[dict(good["entries"][0], relation="implies")]),
            "no_source": dict(good, entries=[dict(good["entries"][0], source="  ")]),
        }
        for label, a in bad_cases.items():
            with self.subTest(case=label):
                with self.assertRaises(AtlasGraphError):
                    apply_relation_annotations(g, a)
        out = apply_relation_annotations(g, good)
        self.assertNotEqual(out["graph_sha256"], g["graph_sha256"])
        self.assertNotIn("relation_source", next(nd for nd in g["nodes"] if nd["qualified_name"] == "K.n1"))


def _multi_premise_graph():
    # K.c 有两个前提 K.p（A）与 K.b（B）；K.p、K.d、K.e 各一个前提
    refs = {"a": [], "b": [], "p": ["K.a"], "c": ["K.p", "K.b"], "d": ["K.c"], "e": ["K.d"]}
    entries = [_entry(str(i), "K." + k, r) for i, (k, r) in enumerate(refs.items())]
    g = build_theorem_graph({"schema_version": 2, "generator": "pm-atlas/0.3.0", "slots": [], "stats": {},
                             "entries": entries})
    return apply_relation_annotations(g, _annotations("implication", list(refs)))


class TestE1RealFullReconstructionCriterion(unittest.TestCase):
    """#33 同步：真实 E1 与合成 E1 同一完整重建判据；端点命中只作诊断。"""

    def setUp(self) -> None:
        self.res = run_e1_real_atlas(_multi_premise_graph(), corpus_kind="synthetic", corpus_label="multi")
        self.case_c = next(c for c in self.res["cases"] if c["hidden_arity"] == 2)

    def test_full_match_counts(self) -> None:
        hits = [c for c in self.res["cases"] if c["rebuilt_top1"]]
        self.assertTrue(hits)
        for c in hits:
            self.assertEqual(c["hidden_arity"], 1)
            top = next(b for b in c["bridge_candidates"] if not b["blocks"])
            self.assertEqual(top["reconstruction_status"], "full_reconstruction")
            self.assertTrue(top["full_reconstruction"])
        self.assertEqual(self.res["criterion"], "check_full_reconstruction")

    def test_missing_premise_a_or_b_never_counts(self) -> None:
        c = self.case_c
        self.assertFalse(c["generator_supported"])
        self.assertFalse(c["rebuilt_top1"])
        self.assertFalse(c["rebuilt_in_candidates"])
        self.assertEqual(c["best_reconstruction_status"], "partial_premise_match")
        partial = [b for b in c["bridge_candidates"] if b["reconstruction_status"] == "partial_premise_match"]
        missing = {tuple(b["unmatched_hidden_premises"]) for b in partial}
        self.assertIn(("decl:K.b",), missing)  # 缺 B：只给了 A
        self.assertIn(("decl:K.p",), missing)  # 缺 A：只给了 B
        for b in partial:
            self.assertFalse(b["full_reconstruction"])
            self.assertTrue(b["endpoint_hit"])  # 旧端点口径会算命中——现仅诊断

    def test_arity_coverage_and_endpoint_baseline_separated(self) -> None:
        r = self.res
        self.assertEqual(r["candidate_max_premises"], 1)
        self.assertEqual(r["generator_supported_cases"], 2)
        self.assertAlmostEqual(r["generator_arity_coverage"], 2 / 3, places=3)
        self.assertGreaterEqual(r["partial_premise_match_count"], 1)
        self.assertIn("random_pair_full_expected_rate", r["baselines"])
        self.assertIn("dangling_oracle_full_rate", r["baselines"])
        self.assertNotIn("random_pair_expected_rate", r["baselines"])
        ep = r["endpoint_hit_baseline"]
        self.assertGreaterEqual(ep["random_pair_expected_rate"], r["baselines"]["random_pair_full_expected_rate"])
        self.assertGreater(r["diagnostics"]["endpoint_hit_candidates"],
                           r["diagnostics"]["full_reconstruction_candidates"])

    def test_trajectory_leak_and_v5_mark_candidates_not_full(self) -> None:
        orig_audit, orig_routes = ag.audit_reasoning_trajectory, ag.discover_routes

        def leaky(*a, **kw):
            out = dict(orig_audit(*a, **kw))
            out["valid"] = False
            return out

        with mock.patch.object(ag, "audit_reasoning_trajectory", side_effect=leaky):
            res = run_e1_real_atlas(_multi_premise_graph(), corpus_kind="synthetic", corpus_label="multi")
        cands = [b for c in res["cases"] for b in c["bridge_candidates"]]
        self.assertFalse(any(b["full_reconstruction"] for b in cands))
        self.assertTrue(any(b["reconstruction_status"] == "invalid_derivation" and b["endpoint_hit"] for b in cands))
        self.assertEqual(res["diagnostics"]["rebuilt_any_evaluable"], 0)

        def unaligned(**kw):
            out = orig_routes(**kw)
            for r in out["routes"]:
                if r.get("bridge_lemma"):
                    r["cross_slot_unaligned"] = True
            return out

        with mock.patch.object(ag, "discover_routes", side_effect=unaligned):
            res = run_e1_real_atlas(_multi_premise_graph(), corpus_kind="synthetic", corpus_label="multi")
        cands = [b for c in res["cases"] for b in c["bridge_candidates"]]
        self.assertFalse(any(b["full_reconstruction"] for b in cands))
        self.assertEqual(res["diagnostics"]["rebuilt_any_evaluable"], 0)


REVIEW = {"reviewer": "rev-b", "verdict": "approved", "reviewed_at": "2026-12-22T00:00:00Z",
          "notes": "逐条核对 K.nI 证明直接 apply 前件"}


def _human(names, *, review=REVIEW, author="author-a"):
    ann = _annotations("implication", names, kind="human_curated")
    if author is not None:
        ann["author"] = author
    if review is not None:
        ann["independent_review"] = dict(review)
    return ann


class TestRelationAnnotationLaundering(unittest.TestCase):
    """rev3 复审 r5/launder.py 四场景：均不得得到 measured_real_corpus。"""

    def _real(self, g):
        return run_e1_real_atlas(g, corpus_kind="real", corpus_label="chain", provenance=VERIFIED)

    def test_test_only_then_human_curated_stacking_rejected(self) -> None:
        g1 = apply_relation_annotations(_chain_graph(), _annotations("implication", CHAIN))
        self.assertEqual(self._real(g1)["measurement_status"], "measured_offline_synthetic")
        with self.assertRaises(AtlasGraphError):
            apply_relation_annotations(g1, _human(CHAIN[:1]))  # 合格复核也不能叠加洗白
        g1b = json.loads(json.dumps(g1))
        g1b["relation_annotations"] = {**g1b["relation_annotations"], "fixture_kind": "human_curated",
                                       "independent_review": {**REVIEW, "author": "author-a"}}
        res = self._real(g1b)  # 直接改记录：节点仍标着 test_only_fixture
        self.assertNotEqual(res["measurement_status"], "measured_real_corpus")
        self.assertIn("test_only_fixture", res["downgrade_reason"])

    def test_raw_node_relation_edit_downgraded(self) -> None:
        g = _chain_graph()
        for nd in g["nodes"]:
            nd["relation"] = "implication"
        res = self._real(g)
        self.assertEqual(res["measurement_status"], "measured_offline_synthetic")
        self.assertFalse(res["metric"]["is_real_corpus"])
        self.assertIn("无对应标注记录", res["downgrade_reason"])
        self.assertTrue(res["diagnostics"]["relation_provenance_reasons"])
        with self.assertRaises(AtlasGraphError):
            apply_relation_annotations(g, _human(CHAIN))  # 已有裸关系时也不接受补标注

    def test_forged_node_kind_without_record_downgraded(self) -> None:
        g = _chain_graph()
        for nd in g["nodes"]:
            nd.update(relation="implication", relation_source="x", relation_fixture_kind="human_curated")
        res = self._real(g)
        self.assertNotEqual(res["measurement_status"], "measured_real_corpus")
        self.assertEqual(res["relation_provenance"]["unrecorded_nodes"], len(CHAIN))

    def test_human_curated_requires_independent_review(self) -> None:
        for ann in (_human(CHAIN, review=None), _human(CHAIN, author=None),
                    _human(CHAIN, review={**REVIEW, "reviewer": "author-a"}),
                    _human(CHAIN, review={**REVIEW, "verdict": "rejected"}),
                    _human(CHAIN, review={**REVIEW, "notes": " "}),
                    _human(CHAIN, review={**REVIEW, "notes": "ok"}),
                    _human(CHAIN, review={**REVIEW, "reviewer": " "}),
                    _human(CHAIN, review={**REVIEW, "reviewer": "AUTHOR-A"}),
                    _human(CHAIN, review={**REVIEW, "reviewed_at": "yesterday"})):
            with self.assertRaises(AtlasGraphError):
                apply_relation_annotations(_chain_graph(), ann)
        # rev4 probe_ann：human_curated + 敷衍来源 "."（即使附合格复核）被拒
        lazy = _human(CHAIN)
        for e in lazy["entries"]:
            e["source"] = "."
        with self.assertRaises(AtlasGraphError):
            apply_relation_annotations(_chain_graph(), lazy)
        # 合格复核记录：关系来源一致，才不因关系来源降级（真实性仍取决于语料来源核验）
        g = apply_relation_annotations(_chain_graph(), _human(CHAIN))
        self.assertTrue(all(nd["relation_fixture_kind"] == "human_curated" for nd in g["nodes"]))
        res = self._real(g)
        self.assertTrue(res["relation_provenance"]["real_eligible"])
        self.assertEqual(res["measurement_status"], "measured_real_corpus")
        res_syn = run_e1_real_atlas(g, corpus_kind="real", corpus_label="chain",
                                    provenance={"verified": False, "reasons": ["no corpus root"]})
        self.assertNotEqual(res_syn["measurement_status"], "measured_real_corpus")


class TestE1ScoringExclusions(unittest.TestCase):
    def setUp(self) -> None:
        self.graph = apply_relation_annotations(_chain_graph(), _annotations("implication", CHAIN))
        self.baseline = run_e1_real_atlas(self.graph, corpus_kind="synthetic", corpus_label="chain")
        self.assertGreater(self.baseline["diagnostics"]["rebuilt_any_evaluable"], 0)

    def test_v5_cross_slot_unaligned_candidates_never_score(self) -> None:
        orig = ag.discover_routes

        def marked(**kw):
            out = orig(**kw)
            for r in out["routes"]:
                if r.get("bridge_lemma"):
                    r["cross_slot_unaligned"] = True
            return out

        with mock.patch.object(ag, "discover_routes", side_effect=marked):
            res = run_e1_real_atlas(self.graph, corpus_kind="synthetic", corpus_label="chain")
        self.assertEqual(res["measurement_status"], "measured_offline_synthetic")
        self.assertEqual(res["diagnostics"]["rebuilt_any_evaluable"], 0)
        self.assertEqual(res["reconstruction_rate_any"], 0.0)
        self.assertEqual(res["diagnostics"]["bridge_candidates_scorable"], 0)
        self.assertEqual(res["diagnostics"]["blocked_reason_counts"][BLOCK_V5],
                         res["diagnostics"]["bridge_candidates_total"])

    def test_trajectory_audit_failure_blocks_hits_for_whole_case(self) -> None:
        orig = ag.audit_reasoning_trajectory

        def leaky_other_route(route, **kw):
            out = orig(route, **kw)
            # 只让“补上也不闭合”的其他路线泄漏：命中候选本身干净可计分，但用例整体轨迹不可信
            if not route.get("bridge_closes_goal_if_proved"):
                out = dict(out, valid=False, leaked_terms=["k.leak"])
            return out

        with mock.patch.object(ag, "audit_reasoning_trajectory", side_effect=leaky_other_route):
            res = run_e1_real_atlas(self.graph, corpus_kind="synthetic", corpus_label="chain")
        leaky_cases = [c for c in res["cases"] if not c["trajectory_audit_valid"]]
        self.assertTrue(leaky_cases)
        clean_hit_candidate = False
        for c in leaky_cases:
            self.assertFalse(c["rebuilt_top1"])
            self.assertFalse(c["rebuilt_in_candidates"])
            clean_hit_candidate |= any(
                not b["blocks"] and b["endpoint_hit"] and b["closes_goal_if_proved"]
                for b in c["bridge_candidates"]
            )
        self.assertTrue(clean_hit_candidate)  # 确实走到了“候选可计分但用例审计失败”分支
        self.assertLess(res["diagnostics"]["rebuilt_any_evaluable"],
                        self.baseline["diagnostics"]["rebuilt_any_evaluable"])

    def test_audit_leaking_candidate_is_blocked(self) -> None:
        orig = ag.audit_reasoning_trajectory

        def leaky(route, **kw):
            return dict(orig(route, **kw), valid=False, leaked_terms=["k.leak"])

        with mock.patch.object(ag, "audit_reasoning_trajectory", side_effect=leaky):
            res = run_e1_real_atlas(self.graph, corpus_kind="synthetic", corpus_label="chain")
        self.assertEqual(res["diagnostics"]["rebuilt_any_evaluable"], 0)
        self.assertEqual(res["diagnostics"]["blocked_reason_counts"][BLOCK_AUDIT],
                         res["diagnostics"]["bridge_candidates_total"])
        self.assertEqual(res["trajectory_clean_rate"], 0.0)


if __name__ == "__main__":
    unittest.main()
