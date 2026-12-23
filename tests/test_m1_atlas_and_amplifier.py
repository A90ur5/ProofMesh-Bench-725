"""#26 v2.1 M1 集成与回归测试：pm-atlas + research/amplifier 闭环。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from research.amplifier import (  # noqa: E402
    build_drop_evidence,
    build_goldbach_route_ir,
    check_cross_slot_bridge,
    detect_trivial_bridge_reduction,
    render_decision_brief,
    translate_zero_form,
    validate_goldbach_route_ir,
)


def _locate_pm_atlas() -> Path:
    env_bin = os.environ.get("PM_ATLAS_BIN")
    if env_bin:
        p = Path(env_bin)
        if p.is_file():
            return p
    exe = "pm-atlas.exe" if os.name == "nt" else "pm-atlas"
    for cand in (
        REPO_ROOT / "rust" / "target" / "release" / exe,
        REPO_ROOT / "rust" / "target" / "debug" / exe,
    ):
        if cand.is_file():
            return cand
    found = shutil.which("pm-atlas")
    if found:
        return Path(found)
    raise FileNotFoundError("pm-atlas binary not found; build it or set PM_ATLAS_BIN")


def _write_fixture_corpora(base: Path) -> tuple[Path, Path]:
    oai = base / "openai_math"
    gb = base / "goldbach_proofs"
    (oai / "OAI" / "NumberTheory" / "ABC").mkdir(parents=True)
    (oai / "OAI" / "NumberTheory" / "TwoPointCorrelations").mkdir(parents=True)
    (gb / "Goldbach").mkdir(parents=True)

    # 贴近 openai/math v4.34.1：含 section + variable (hERH : ERH) 与 end 后无条件定理。
    (oai / "OAI" / "NumberTheory" / "ABC" / "Main.lean").write_text(
        "import Mathlib\r\n"
        "namespace OAI.NumberTheory.ABC\r\n"
        "section Conditional\r\n"
        "variable (hERH : ERH)\r\n"
        "theorem quality_bound (a b c : Nat) : a + b = c -> a <= c := by\r\n"
        "  omega\r\n"
        "end Conditional\r\n"
        "theorem uncond_after_end (n : Nat) : n + 0 = n := by rfl\r\n"
        "end OAI.NumberTheory.ABC\r\n",
        encoding="utf-8",
    )
    (oai / "OAI" / "NumberTheory" / "BSD.lean").write_text(
        "namespace OAI.NumberTheory.BSD\n"
        "theorem main (E : WeierstrassCurve Rat) : True := by trivial\n"
        "end OAI.NumberTheory.BSD\n",
        encoding="utf-8",
    )
    (oai / "OAI" / "NumberTheory" / "TwoPointCorrelations" / "MRT.lean").write_text(
        "namespace OAI.NumberTheory.TwoPointCorrelations\n"
        "section S\n"
        "variable (hGRH : GRH)\n"
        "omit hGRH in\n"
        "theorem mrt_uncond_helper (n : Nat) : n = n := rfl\n"
        "end S\n"
        "end OAI.NumberTheory.TwoPointCorrelations\n",
        encoding="utf-8",
    )

    # 贴近 goldbach-proofs v4.36.0：含 vonMangoldt 非原语定义与 Nat.Prime 原语桥接定理。
    (gb / "Goldbach" / "Bridge.lean").write_text(
        "namespace Goldbach\n"
        "theorem mangoldt_nonneg (n : Nat) : vonMangoldt n >= 0 := by positivity\n"
        "theorem prime_pair_exists_small : exists p q : Nat, Nat.Prime p /\\ Nat.Prime q /\\ 4 = p + q := by\n"
        "  exact ⟨2, 2, by decide⟩\n"
        "end Goldbach\n",
        encoding="utf-8",
    )
    return oai, gb


class TestM1AtlasAndAmplifier(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.oai, self.gb = _write_fixture_corpora(self.base)
        self.atlas_bin = _locate_pm_atlas()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_pm_atlas_index_determinism_cache_query_and_eval(self) -> None:
        atlas_1 = self.base / "atlas_1.json"
        atlas_4 = self.base / "atlas_4.json"
        cache = self.base / "cache.json"

        r1 = subprocess.run(
            [
                str(self.atlas_bin),
                "index",
                "--root",
                f"openai_math_v4.34.1={self.oai}",
                "--root",
                f"goldbach_proofs_v4.36.0={self.gb}",
                "--threads",
                "1",
                "--cache",
                str(cache),
                "--out",
                str(atlas_1),
            ],
            check=True,
            capture_output=True,
            encoding="utf-8",
        )
        self.assertIn("pm-atlas indexed", r1.stderr)

        subprocess.run(
            [
                str(self.atlas_bin),
                "index",
                "--root",
                f"openai_math_v4.34.1={self.oai}",
                "--root",
                f"goldbach_proofs_v4.36.0={self.gb}",
                "--threads",
                "4",
                "--cache",
                str(cache),
                "--out",
                str(atlas_4),
            ],
            check=True,
            capture_output=True,
            encoding="utf-8",
        )

        d1 = json.loads(atlas_1.read_text(encoding="utf-8"))
        d4 = json.loads(atlas_4.read_text(encoding="utf-8"))
        self.assertEqual(d1["entries_sha256"], d4["entries_sha256"])
        self.assertEqual(d4["stats"]["cache"]["cache_hits"], 4)
        self.assertEqual(d4["stats"]["cache"]["cache_misses"], 0)

        # 验证查询三元组与作用域栈弹出不泄漏。
        q_erh = subprocess.run(
            [
                str(self.atlas_bin),
                "query",
                "--atlas",
                str(atlas_1),
                "--assumption",
                "ERH",
            ],
            check=True,
            capture_output=True,
            encoding="utf-8",
        )
        erh_hits = json.loads(q_erh.stdout)["hits"]
        self.assertEqual(len(erh_hits), 1)
        self.assertEqual(erh_hits[0]["qualified_name"], "OAI.NumberTheory.ABC.quality_bound")
        self.assertIn("ERH", erh_hits[0]["implicit_scope_assumptions"])

        q_uncond = subprocess.run(
            [
                str(self.atlas_bin),
                "query",
                "--atlas",
                str(atlas_1),
                "--unconditional-only",
                "--primitive-only",
            ],
            check=True,
            capture_output=True,
            encoding="utf-8",
        )
        uncond_names = {h["qualified_name"] for h in json.loads(q_uncond.stdout)["hits"]}
        self.assertIn("OAI.NumberTheory.ABC.uncond_after_end", uncond_names)
        self.assertIn("OAI.NumberTheory.TwoPointCorrelations.mrt_uncond_helper", uncond_names)
        self.assertIn("Goldbach.prime_pair_exists_small", uncond_names)
        self.assertNotIn("OAI.NumberTheory.ABC.quality_bound", uncond_names)
        self.assertNotIn("Goldbach.mangoldt_nonneg", uncond_names)

        # 隐含假设识别准确率评测：完美基线 + 故意漏标负例。
        truth_ok = self.base / "truth_ok.json"
        truth_ok.write_text(
            json.dumps(
                {
                    "entries": [
                        {
                            "slot_id": "openai_math_v4.34.1",
                            "rel_path": "OAI/NumberTheory/ABC/Main.lean",
                            "qualified_name": "OAI.NumberTheory.ABC.quality_bound",
                            "expected_assumptions": ["ERH"],
                            # #26 M3 复审 P1-2：原语层改为严格白名单，未知符号（含作用域假设 ERH）一律非原语。
                            "expected_primitive_only": False,
                        },
                        {
                            "slot_id": "openai_math_v4.34.1",
                            "rel_path": "OAI/NumberTheory/ABC/Main.lean",
                            "qualified_name": "OAI.NumberTheory.ABC.uncond_after_end",
                            "expected_assumptions": [],
                            "expected_primitive_only": True,
                        },
                        {
                            "slot_id": "goldbach_proofs_v4.36.0",
                            "rel_path": "Goldbach/Bridge.lean",
                            "qualified_name": "Goldbach.mangoldt_nonneg",
                            "expected_assumptions": [],
                            "expected_primitive_only": False,
                        },
                    ]
                }
            ),
            encoding="utf-8",
        )
        ev_ok = subprocess.run(
            [
                str(self.atlas_bin),
                "eval-assumptions",
                "--atlas",
                str(atlas_1),
                "--truth",
                str(truth_ok),
            ],
            check=True,
            capture_output=True,
            encoding="utf-8",
        )
        rep_ok = json.loads(ev_ok.stdout)
        self.assertEqual(rep_ok["precision"], 1.0)
        self.assertEqual(rep_ok["recall"], 1.0)
        self.assertEqual(rep_ok["exact_match_rate"], 1.0)
        self.assertEqual(rep_ok["primitive_layer_accuracy"], 1.0)

        # 负例：故意期望额外 GRH，应检出 FN。
        truth_fn = self.base / "truth_fn.json"
        truth_fn.write_text(
            json.dumps(
                {
                    "entries": [
                        {
                            "slot_id": "openai_math_v4.34.1",
                            "rel_path": "OAI/NumberTheory/ABC/Main.lean",
                            "qualified_name": "OAI.NumberTheory.ABC.quality_bound",
                            "expected_assumptions": ["ERH", "GRH"],
                            "expected_primitive_only": True,
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        ev_fn = subprocess.run(
            [
                str(self.atlas_bin),
                "eval-assumptions",
                "--atlas",
                str(atlas_1),
                "--truth",
                str(truth_fn),
            ],
            check=True,
            capture_output=True,
            encoding="utf-8",
        )
        rep_fn = json.loads(ev_fn.stdout)
        self.assertEqual(rep_fn["fn_count"], 1)
        self.assertEqual(rep_fn["details"][0]["false_negatives"], ["GRH"])

        # V5 跨槽核验：原语对齐放行，非原语（WeierstrassCurve / vonMangoldt）阻断。
        all_entries = {(e["slot_id"], e["qualified_name"]): e for e in d1["entries"]}
        prim_bridge = check_cross_slot_bridge(
            all_entries[("openai_math_v4.34.1", "OAI.NumberTheory.ABC.uncond_after_end")],
            all_entries[("goldbach_proofs_v4.36.0", "Goldbach.prime_pair_exists_small")],
        )
        self.assertFalse(prim_bridge["cross_slot_unaligned"])
        self.assertEqual(prim_bridge["status"], "cross_slot_primitive_aligned")

        non_prim_bridge = check_cross_slot_bridge(
            all_entries[("openai_math_v4.34.1", "OAI.NumberTheory.BSD.main")],
            all_entries[("goldbach_proofs_v4.36.0", "Goldbach.mangoldt_nonneg")],
        )
        self.assertTrue(non_prim_bridge["cross_slot_unaligned"])
        self.assertTrue(non_prim_bridge["auto_assembly_blocked"])
        self.assertIn("WeierstrassCurve", non_prim_bridge["blocking_symbols"])
        self.assertIn("vonMangoldt", non_prim_bridge["blocking_symbols"])

        same_slot = check_cross_slot_bridge(
            all_entries[("openai_math_v4.34.1", "OAI.NumberTheory.BSD.main")],
            all_entries[("openai_math_v4.34.1", "OAI.NumberTheory.ABC.quality_bound")],
        )
        self.assertFalse(same_slot["cross_slot_unaligned"])
        self.assertEqual(same_slot["status"], "same_slot_aligned")

    def test_zero_form_intake_and_route_ir_guards(self) -> None:
        proposal = translate_zero_form(
            "尝试用 Frey 曲线结合 BSD 与 ABC 路线探索强哥猜的保素编码。",
            atlas_hits=[
                {"slot_id": "openai_math_v4.34.1", "qualified_name": "OAI.NumberTheory.BSD.main"},
                {"slot_id": "goldbach_proofs_v4.36.0", "qualified_name": "Goldbach.mangoldt_nonneg"},
            ],
        )
        self.assertEqual(proposal["tactic_tag"], "T3")
        self.assertIn("BSD", proposal["assumptions"])
        self.assertIn("ABC", proposal["assumptions"])
        self.assertLessEqual(len(proposal["clarification_questions"]), 3)
        self.assertTrue(any("y^2 = x(x-a)(x+(N-a))" in q for q in proposal["clarification_questions"]))

        goal = "forall N : Nat, Even N -> N >= 4 -> exists p q : Nat, Nat.Prime p /\\ Nat.Prime q /\\ N = p + q"
        # V4 空心桥接 F => G 必须拦截。
        trivial_hit, reasons = detect_trivial_bridge_reduction(
            goal_statement=goal,
            bridge_lemmas=[
                {
                    "id": "L-triv",
                    "statement": f"ERH => {goal}",
                    "difficulty_drop_mechanism": "direct",
                }
            ],
        )
        self.assertTrue(trivial_hit)
        self.assertTrue(reasons)

        # 四态 arbiter_state：STRUCTURAL_LIMIT_EVIDENCED 无证据必须拒绝。
        with self.assertRaises(ValueError):
            build_goldbach_route_ir(
                route_id="rt-bad",
                proposal_id=proposal["proposal_id"],
                tactic_tag="T3",
                goal_statement=goal,
                explicit_assumptions=["BSD"],
                theorem_triples=[],
                bridge_lemmas=[],
                arbiter_state="STRUCTURAL_LIMIT_EVIDENCED",
                structural_evidence=[],
            )

        # 允许不确定（INSUFFICIENT_INFO_EXPLORE）且严禁切入 Tool Discovery。
        # #26 M2 审计修复：任何未闭合桥接都须附带可在图谱定理索引中逐条复核到 G 的降难证据，
        # 索引只由图谱源节点在内部重算（不信任调用方自报的索引摘要）。
        # 第四轮：索引只由图谱源节点内部重算；正例节点须显式标注 relation="implication"。
        theorem_nodes = [
            {
                "node_id": "esz-to-goal",
                "premises": ["ExceptionalSetZeroDensity"],
                "conclusion": goal,
                "relation": "implication",
            }
        ]
        drop_evidence = build_drop_evidence(
            kind="exceptional_set_shrunk",
            reduced_subgoal="ExceptionalSetZeroDensity",
            reduction_steps=[{"node_id": "esz-to-goal", "premises": ["ExceptionalSetZeroDensity"], "conclusion": goal}],
        )
        route_ok = build_goldbach_route_ir(
            route_id="rt-ok",
            proposal_id=proposal["proposal_id"],
            tactic_tag="T3",
            goal_statement=goal,
            explicit_assumptions=["BSD"],
            theorem_triples=[
                {
                    "slot_id": "openai_math_v4.34.1",
                    "qualified_name": "OAI.NumberTheory.BSD.main",
                    "triple": {
                        "exact_signature": "theorem main (E : WeierstrassCurve Rat) : True",
                        "expanded_hypotheses": ["scope:(h : BSD)"],
                        "primitive_layer": "non_primitive",
                        "non_primitive_symbols": ["WeierstrassCurve"],
                    },
                }
            ],
            bridge_lemmas=[
                {
                    "id": "L-drop",
                    "statement": "RankBound => ExceptionalSetZeroDensity",
                    "difficulty_drop_kind": "exceptional_set_shrunk",
                    "difficulty_drop_mechanism": "将单点问题降为例外集零密度估计",
                    "difficulty_drop_evidence": drop_evidence,
                }
            ],
            arbiter_state="INSUFFICIENT_INFO_EXPLORE",
            autonomy_level="L3",
            theorem_nodes=theorem_nodes,
        )
        self.assertFalse(route_ok["verifier_receipt"]["tool_discovery_allowed"])
        self.assertFalse(route_ok["verifier_receipt"]["v4_trivial_bridge_detected"])

        # 篡改 claim 必须被 validate_goldbach_route_ir 拦截。
        tampered = json.loads(json.dumps(route_ok))
        tampered["claim"]["goal_statement"] = "True"
        with self.assertRaises(ValueError):
            validate_goldbach_route_ir(tampered)

        # 渲染一页纸决策卡：含三元组、四态状态与 2–3 个一键动作。
        brief = render_decision_brief(route_ok)
        self.assertEqual(len(brief["triples"]), 1)
        self.assertIn(len(brief["actions"]), (2, 3))
        self.assertIn("OAI.NumberTheory.BSD.main", brief["markdown"])
        self.assertIn("INSUFFICIENT_INFO_EXPLORE", brief["markdown"])


if __name__ == "__main__":
    unittest.main()
