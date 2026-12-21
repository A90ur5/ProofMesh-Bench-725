"""#26 M3 复审（rev3-m3-math / rev4-m3-sec）修复回归：每条发现至少一个可执行用例。

不依赖外部二进制的用例始终运行；需要 pm-atlas 的端到端用例在 PM_ATLAS_BIN 缺失时 skip 并写明原因。
rebase 到第一战役后：严格归一化碰撞负例已转为常规用例；闭合派发/回流接入 derivation_check.verify_derivation。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from research.amplifier import replay_bench  # noqa: E402
from research.amplifier.ab_compare import build_ab_receipt, verify_ab_receipt  # noqa: E402
from research.amplifier.atlas_to_graph import (  # noqa: E402
    build_theorem_graph,
    recompute_entries_sha256,
    run_e1_real_atlas,
    sample_hidden_step_chains,
    verify_atlas_provenance,
)
from research.amplifier.cluster_dispatch import (  # noqa: E402
    FlywheelError,
    audit_lean_closure,
    build_dispatch_package,
    check_route_derivation,
    ingest_closure,
    is_sensitive_env_key,
    lean_closure_sha256,
    parse_trap_pack,
    stripped_env_keys,
)
from research.amplifier.circuit_breaker import CircuitBreakerRouter  # noqa: E402
from research.amplifier.discovery import TheoremNode, discover_routes  # noqa: E402
from research.amplifier.ir import build_goldbach_route_ir, canonical_json_bytes, sha256_hex  # noqa: E402
from research.amplifier.safe_io import UnsafeOutputPath, atomic_write_bytes, write_new_file_exclusive  # noqa: E402

GOLDBACH = replay_bench.GOLDBACH_GOAL
KIT_DIR = REPO_ROOT / "kb" / "entries" / "lean_kits.d" / "v4.36.0_mathlib-fc4f59e5"
STD_AXIOMS = ["propext", "Classical.choice", "Quot.sound"]


def _env(**extra):
    return dict(os.environ, PYTHONIOENCODING="utf-8", **extra)


def _atlas_bin():
    v = os.environ.get("PM_ATLAS_BIN")
    return v if v and Path(v).is_file() else None


def _entry(eid, slot, qual, refs, *, kind="theorem", prim=True, nps=()):
    ns, _, decl = qual.rpartition(".")
    return {
        "id": eid, "slot_id": slot, "rel_path": f"{slot}/F.lean", "line_no": 1, "namespace": ns,
        "decl_name": decl, "qualified_name": qual, "kind": kind, "imports": [], "opens": [],
        "explicit_assumptions": [], "implicit_scope_assumptions": [], "all_assumptions": [],
        "primitive_only": prim, "non_primitive_symbols": list(nps), "has_sorry": False,
        "triple": {"exact_signature": f"theorem {qual}", "expanded_hypotheses": [], "non_primitive_symbols": list(nps)},
        "referenced_decls": sorted(set(refs)),
    }


def _route(**over):
    kw = dict(route_id="rf", proposal_id="prop-rf", tactic_tag="T2", goal_statement="decl:X.goal",
              explicit_assumptions=[], theorem_triples=[], bridge_lemmas=[], arbiter_state="TOOL_FOUND",
              autonomy_level="L3")
    kw.update(over)
    return build_goldbach_route_ir(**kw)


# ---------------------------------------------------------------------------
# P0-1 E1 盲测：宇宙不由隐藏答案结构决定；悬空优先已删除；报告无搜索基线
# ---------------------------------------------------------------------------


class TestE1Blindness(unittest.TestCase):
    def _wide_atlas(self):
        es = [_entry("base", "s", "K.base", [], kind="def")]
        es += [_entry(f"b{i}", "s", f"K.b{i}", ["base"]) for i in range(6)]
        es += [_entry(f"c{i}", "s", f"K.c{i}", [f"b{i}"]) for i in range(6)]
        es += [_entry(f"d{i}", "s", f"K.d{i}", [f"c{i}", "base"]) for i in range(6)]
        return {"schema_version": 2, "generator": "fixture", "slots": [], "entries": es}

    def test_universe_is_whole_graph_minus_hidden_and_baselines_reported(self) -> None:
        g = build_theorem_graph(self._wide_atlas())
        s = sample_hidden_step_chains(g, max_cases=50)
        self.assertTrue(s["cases"])
        ids = {n["node_id"] for n in g["nodes"]}
        for case in s["cases"]:
            self.assertEqual(case["universe_mode"], "whole_graph_minus_hidden")
            self.assertEqual(set(case["universe"]), ids - {case["hidden"]})
        res = run_e1_real_atlas(g, corpus_kind="synthetic", corpus_label="wide")
        self.assertIn("baselines", res)
        for k in ("random_pair_expected_rate", "dangling_oracle_rate"):
            self.assertIn(k, res["baselines"])

    def test_universe_with_cap_skips_hidden_premises_and_adds_distractors(self) -> None:
        g = build_theorem_graph(self._wide_atlas())
        s = sample_hidden_step_chains(g, max_cases=50, max_universe=6)
        for case in s["cases"]:
            self.assertEqual(case["universe_mode"], "goal_ancestors_plus_random_distractors")
            self.assertNotIn(case["hidden"], case["universe"])

    def test_dangling_priority_removed_from_bridge_sort(self) -> None:
        src = (REPO_ROOT / "research" / "amplifier" / "discovery.py").read_text(encoding="utf-8")
        self.assertNotIn("dangling", src.split("def discover_routes", 1)[1])


# ---------------------------------------------------------------------------
# P0-MP-1 / P1-MP-2（rebase 后）：M3 闭合派发/回流链路接入第一战役推导树校验器。
# 通用多前提场景（单/嵌套/深层缺前提、环、菱形、严格归一化、伪造推导）已由
# tests/test_m2_discovery_and_replay.py::TestMultiPremiseStrictDerivation 覆盖，这里只测 M3 新路径：
# 图谱 JSON → build_theorem_graph → discover_routes → check_route_derivation → build_dispatch_package
# (route_derivation) → ingest_closure。
# ---------------------------------------------------------------------------

NS = "Parity725.PrimitiveBridgeSample."
GOAL_DECL = "decl:" + NS + "witness_real_ge_four"


def _graph_nodes(spec):
    """spec: {短名: [引用短名...]}；目标短名固定为 witness_real_ge_four。"""
    from research.amplifier.atlas_to_graph import theorem_nodes_from_graph

    entries = [_entry(str(i), "s", NS + name, refs) for i, (name, refs) in enumerate(spec.items(), 1)]
    graph = build_theorem_graph({"schema_version": 2, "generator": "pm-atlas/0.3.0", "slots": [], "stats": {},
                                 "entries": entries})
    return theorem_nodes_from_graph(graph)


def _facts(*names):
    return ["decl:" + NS + n for n in names]


def _closed_ctx(spec, avail):
    nodes = _graph_nodes(spec)
    av = _facts(*avail)
    r = discover_routes(available_facts=av, goal=GOAL_DECL, nodes=nodes, max_depth=8)
    closed = [x for x in r["routes"] if x["closed"]]
    ctx = {"route": closed[0], "goal": GOAL_DECL, "available_facts": av, "nodes": nodes} if closed else None
    return r, ctx


def _closure(route):
    src = (KIT_DIR / "PrimitiveBridgeSample.lean").read_text(encoding="utf-8")
    return {"schema": "pm-amplifier/flywheel-closure/v1", "outcome": "proved", "claim_sha256": route["claim_sha256"],
            "closure_sha256": lean_closure_sha256(src), "lean_source": src,
            "decl_name": NS + "witness_real_ge_four", "axioms": STD_AXIOMS}


NESTED = {"a": [], "b": [], "e": [], "c": ["a", "b"], "d": ["c", "e"], "witness_real_ge_four": ["d", "a"]}


class TestM3ClosedDerivationPipeline(unittest.TestCase):
    def _dispatch(self, ctx):
        route = _route(goal_statement=GOAL_DECL)
        return route, build_dispatch_package(route_ir=route, project_id="p", work_id="w", request_id="q",
                                             route_derivation=ctx)

    def test_normal_closure_dispatches_and_ingests_with_verified_derivation(self):
        _, ctx = _closed_ctx({"a": [], "b": [], "witness_real_ge_four": ["a", "b"]}, ["a", "b"])
        route, pkg = self._dispatch(ctx)
        self.assertTrue(pkg["dispatchable"])
        self.assertEqual(pkg["route_kind"], "closed_derivation")
        self.assertEqual(pkg["runner_job"]["params"]["derivation_sha256"], pkg["derivation_check"]["derivation_sha256"])
        res = ingest_closure(package=pkg, route_ir=route, closure=_closure(route), created_at="2026-12-21T00:00:00Z",
                             route_derivation=ctx)
        node = res["graph_patch"]["ops"][0]["node"]
        self.assertTrue(node["derivation_verified"])
        self.assertEqual(node["derivation_sha256"], pkg["derivation_check"]["derivation_sha256"])

    def test_nested_multi_premise_tree_is_fully_checked(self):
        r, ctx = _closed_ctx(NESTED, ["a", "b", "e"])
        self.assertTrue(r["has_closed_route"])
        chk = check_route_derivation(ctx, claim_goal=GOAL_DECL)
        self.assertTrue(chk["ok"], chk["errors"])
        self.assertEqual(len(chk["theorem_node_ids"]), 3)  # c, d, goal 全部进入推导树
        self.assertEqual(sorted(chk["leaf_facts"]), sorted(_facts("a", "b", "e")))
        self.assertTrue(self._dispatch(ctx)[1]["dispatchable"])

    def test_missing_nested_premise_blocks_dispatch(self):
        r, _ = _closed_ctx(NESTED, ["a", "b"])  # 缺 e：d 的第二前提无来源
        self.assertFalse(r["has_closed_route"])
        _, ctx = _closed_ctx(NESTED, ["a", "b", "e"])
        forged = dict(ctx, available_facts=_facts("a", "b"))  # 拿完整推导冒充缺前提场景
        _, pkg = self._dispatch(forged)
        self.assertFalse(pkg["dispatchable"])
        self.assertEqual(pkg["blocked_reason"], "derivation_check_failed")

    def test_cyclic_dependency_never_closes_or_dispatches(self):
        spec = {"a": [], "p": ["q"], "q": ["p"], "witness_real_ge_four": ["p", "a"]}
        r, ctx = _closed_ctx(spec, ["a"])
        self.assertFalse(r["has_closed_route"])
        self.assertIsNone(ctx)
        nodes = _graph_nodes(spec)
        by_conc = {n.conclusion: n.node_id for n in nodes}
        p, q, g = (by_conc["decl:" + NS + x] for x in ("p", "q", "witness_real_ge_four"))
        cyc = {"steps": [
            {"step_id": 0, "fact": "decl:" + NS + "p", "source": "theorem", "node_id": p, "premise_step_ids": [1]},
            {"step_id": 1, "fact": "decl:" + NS + "q", "source": "theorem", "node_id": q, "premise_step_ids": [0]},
            {"step_id": 2, "fact": "decl:" + NS + "a", "source": "available_fact"},
            {"step_id": 3, "fact": GOAL_DECL, "source": "theorem", "node_id": g, "premise_step_ids": [0, 2]},
        ]}
        fake = {"closed": True, "path_node_ids": [p, q, g], "derivation": cyc}
        _, pkg = self._dispatch({"route": fake, "goal": GOAL_DECL, "available_facts": _facts("a"), "nodes": nodes})
        self.assertEqual(pkg["blocked_reason"], "derivation_check_failed")
        self.assertTrue(any("循环或前向引用" in e for e in pkg["derivation_check"]["errors"]))

    def test_decl_case_collision_does_not_close(self):
        spec = {"prime_two": [], "Prime_two": [], "witness_real_ge_four": ["Prime_two"]}
        r, _ = _closed_ctx(spec, ["prime_two"])
        self.assertFalse(r["has_closed_route"])

    def test_case_collision_generic_facts_do_not_close(self):
        r = discover_routes(available_facts=["A", "b"], goal="G",
                            nodes=[TheoremNode("n1", "s", "q1", ("A", "B"), "G")], max_depth=5)
        self.assertFalse(r["has_closed_route"])

    def test_path_ids_must_match_derivation_tree(self):
        _, ctx = _closed_ctx(NESTED, ["a", "b", "e"])
        bad = dict(ctx, route=dict(ctx["route"], path_node_ids=ctx["route"]["path_node_ids"][-1:]))
        chk = check_route_derivation(bad, claim_goal=GOAL_DECL)
        self.assertFalse(chk["ok"])

    def test_goal_mismatch_with_claim_blocks(self):
        _, ctx = _closed_ctx(NESTED, ["a", "b", "e"])
        route = _route(goal_statement="decl:" + NS + "witness_cast_real")
        pkg = build_dispatch_package(route_ir=route, project_id="p", work_id="w", request_id="q", route_derivation=ctx)
        self.assertEqual(pkg["blocked_reason"], "derivation_check_failed")

    def test_open_route_marked_closed_is_rejected(self):
        _, ctx = _closed_ctx(NESTED, ["a", "b", "e"])
        _, pkg = self._dispatch(dict(ctx, route=dict(ctx["route"], closed=False)))
        self.assertEqual(pkg["blocked_reason"], "derivation_check_failed")

    def test_ingest_rejects_missing_tampered_or_unexpected_derivation(self):
        _, ctx = _closed_ctx(NESTED, ["a", "b", "e"])
        route, pkg = self._dispatch(ctx)
        closure = _closure(route)
        with self.assertRaises(FlywheelError):  # 闭合派发但回流不给推导 → 拒绝
            ingest_closure(package=pkg, route_ir=route, closure=closure, created_at="2026-12-21T00:00:00Z")
        # 换成另一条同样合法但不同的推导（多给一个可用事实使叶子集合不同）→ 摘要不符拒绝
        _, ctx2 = _closed_ctx({"a": [], "b": [], "witness_real_ge_four": ["a", "b"]}, ["a", "b"])
        with self.assertRaises(FlywheelError):
            ingest_closure(package=pkg, route_ir=route, closure=closure, created_at="2026-12-21T00:00:00Z",
                           route_derivation=ctx2)
        # 回流时推导被篡改（无效）→ 拒绝
        bad = dict(ctx, available_facts=_facts("a"))
        with self.assertRaises(FlywheelError):
            ingest_closure(package=pkg, route_ir=route, closure=closure, created_at="2026-12-21T00:00:00Z",
                           route_derivation=bad)
        # 开放声明包却附推导 → 拒绝
        open_pkg = build_dispatch_package(route_ir=route, project_id="p", work_id="w", request_id="q")
        self.assertEqual(open_pkg["route_kind"], "open_claim")
        with self.assertRaises(FlywheelError):
            ingest_closure(package=open_pkg, route_ir=route, closure=closure, created_at="2026-12-21T00:00:00Z",
                           route_derivation=ctx)

    def test_cli_dispatch_and_ingest_with_derivation_context(self):
        _, ctx = _closed_ctx(NESTED, ["a", "b", "e"])
        spec = {"goal": ctx["goal"], "available_facts": ctx["available_facts"], "max_depth": 8,
                "nodes": [n.to_dict() for n in ctx["nodes"]], "route": ctx["route"]}
        route = _route(goal_statement=GOAL_DECL)
        with tempfile.TemporaryDirectory() as td:
            tp = Path(td)
            (tp / "route.json").write_text(json.dumps(route, ensure_ascii=False), encoding="utf-8")
            (tp / "ctx.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
            bad = dict(spec, available_facts=_facts("a"))
            (tp / "bad.json").write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
            base = [sys.executable, "-B", "-m", "research.amplifier.cli"]
            common = ["--route", str(tp / "route.json"), "--project-id", "p", "--work-id", "w", "--request-id", "q"]
            ok = subprocess.run(base + ["dispatch-dry-run", *common, "--derivation-context", str(tp / "ctx.json"),
                                        "--out", str(tp / "pkg.json")], cwd=REPO_ROOT, env=_env(), capture_output=True)
            self.assertEqual(ok.returncode, 0, ok.stderr.decode("utf-8", "replace"))
            blocked = subprocess.run(base + ["dispatch-dry-run", *common, "--derivation-context", str(tp / "bad.json")],
                                     cwd=REPO_ROOT, env=_env(), capture_output=True)
            self.assertEqual(blocked.returncode, 3)
            (tp / "closure.json").write_text(json.dumps(_closure(route), ensure_ascii=False), encoding="utf-8")
            fw = base + ["flywheel-ingest", "--package", str(tp / "pkg.json"), "--record", str(tp / "closure.json"),
                         "--route", str(tp / "route.json"), "--created-at", "2026-12-21T00:00:00Z"]
            self.assertEqual(subprocess.run(fw, cwd=REPO_ROOT, env=_env(), capture_output=True).returncode, 1)
            good = subprocess.run(fw + ["--derivation-context", str(tp / "ctx.json"), "--out", str(tp / "res.json")],
                                  cwd=REPO_ROOT, env=_env(), capture_output=True)
            self.assertEqual(good.returncode, 0, good.stderr.decode("utf-8", "replace"))
            res = json.loads((tp / "res.json").read_text(encoding="utf-8"))
            self.assertTrue(res["graph_patch"]["ops"][0]["node"]["derivation_verified"])

    def test_checks_share_structural_budget_scope(self):
        """派发内 V4/V5 重算与推导复核挂在同一个共享预算作用域上（内层复用外层，不另开预算）。"""
        import contextlib

        import research.amplifier.cluster_dispatch as cd
        from research.amplifier import ir

        _, ctx = _closed_ctx(NESTED, ["a", "b", "e"])
        seen = []
        real = ir.structural_check_scope

        @contextlib.contextmanager
        def spy(steps=None):
            with real(steps) as scope:
                seen.append((steps, scope))
                yield scope

        with mock.patch.object(cd, "structural_check_scope", spy):
            self._dispatch(ctx)
        self.assertGreaterEqual(len(seen), 2)
        self.assertEqual(seen[0][0], ir.STRUCTURAL_CHECK_BUDGET_STEPS)
        self.assertTrue(all(sc is seen[0][1] for _, sc in seen))


# ---------------------------------------------------------------------------
# P1-1 measured_real_corpus 需真实来源
# ---------------------------------------------------------------------------


class TestCorpusProvenance(unittest.TestCase):
    def test_fake_atlas_downgraded(self) -> None:
        atlas = {"schema_version": 2, "generator": "hand-written-not-pm-atlas", "entries_sha256": "deadbeef", "slots": [],
                 "entries": [_entry("a", "s", "K.a", []), _entry("b", "s", "K.b", ["a"]), _entry("c", "s", "K.c", ["b"])]}
        prov = verify_atlas_provenance(atlas, corpus_roots={})
        self.assertFalse(prov["verified"])
        res = run_e1_real_atlas(build_theorem_graph(atlas), corpus_kind="real", corpus_label="fake", provenance=prov)
        self.assertEqual(res["metric"]["measurement_status"], "measured_offline_synthetic")
        self.assertTrue(res.get("downgrade_reason"))
        # 生成器正确但摘要伪造 → 仍降级
        atlas["generator"] = "pm-atlas/0.3.0"
        self.assertFalse(verify_atlas_provenance(atlas, corpus_roots={})["entries_sha256_ok"])
        atlas["entries_sha256"] = recompute_entries_sha256(atlas)
        prov2 = verify_atlas_provenance(atlas, corpus_roots={})
        self.assertTrue(prov2["entries_sha256_ok"])
        self.assertFalse(prov2["verified"])  # 无语料根，无法回溯源文件

    def test_cli_default_corpus_kind_is_not_real(self) -> None:
        src = (REPO_ROOT / "research" / "amplifier" / "cli.py").read_text(encoding="utf-8")
        idx = src.index('"--corpus-kind"')
        self.assertIn('default="synthetic"', src[idx: idx + 300])


# ---------------------------------------------------------------------------
# P1-2 / P2-2 真实 Lean → pm-atlas → atlas_to_graph → V5 端到端负例
# ---------------------------------------------------------------------------

SLOT_A = """import Mathlib
open ArithmeticFunction
open scoped ArithmeticFunction.vonMangoldt
open scoped ArithmeticFunction.Moebius

namespace SlotA

abbrev Lam := ArithmeticFunction.vonMangoldt
abbrev Curve := WeierstrassCurve ℚ

theorem lam_nonneg (n : ℕ) : 0 ≤ Λ n := ArithmeticFunction.vonMangoldt_nonneg

theorem lam_alias (n : ℕ) : 0 ≤ Lam n := lam_nonneg n

theorem mu_bound (n : ℕ) : |μ n| ≤ 1 := by
  exact abs_moebius_le_one

theorem sigma_pos (n : ℕ) (h : 0 < n) : 0 < Nat.ArithmeticFunction.sigma 1 n := by
  exact sigma_pos_aux n h

theorem curve_fact (E : Curve) : E = E := rfl

theorem chi_fact (χ : DirichletCharacter ℂ 4) : χ = χ := rfl

theorem lseries_fact (f : ℕ → ℂ) (s : ℂ) : LSeries f s = LSeries f s := rfl

theorem vm_short (n : ℕ) : 0 ≤ vonMangoldt n := vonMangoldt_nonneg

theorem helper (n : ℕ) : n ≤ n + 1 := Nat.le_succ n

theorem binder_test (n : ℕ) : n ≤ n + 1 := by
  induction n with
  | zero => simp
  | succ helper ih => omega

theorem sum_test (s : Finset ℕ) : ∑ helper ∈ s, helper = ∑ k ∈ s, k := by
  rfl

theorem gen_test (n : ℕ) : n ≤ n + 1 := by
  generalize hg : n + 1 = helper
  omega

theorem plain (p : ℕ) (hp : p.Prime) : (p : ℤ) = (p : ℤ) := rfl

end SlotA
"""

SLOT_B = """import Mathlib
namespace SlotB

theorem uses_lam (n : ℕ) : True := by
  have := SlotA.lam_nonneg n
  trivial

theorem uses_alias (n : ℕ) : True := by
  have := SlotA.lam_alias n
  trivial

theorem uses_mu (n : ℕ) : True := by
  have := SlotA.mu_bound n
  trivial

theorem uses_curve : True := by
  have := @SlotA.curve_fact
  trivial

theorem uses_plain (p : ℕ) (hp : p.Prime) : True := by
  have := SlotA.plain p hp
  trivial

end SlotB
"""


@unittest.skipUnless(_atlas_bin(), "PM_ATLAS_BIN 未设置或不存在：真实 Lean→pm-atlas 端到端 V5 负例需要已构建的 pm-atlas")
class TestRealLeanV5EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._td = tempfile.TemporaryDirectory()
        base = Path(cls._td.name)
        (base / "a").mkdir()
        (base / "b").mkdir()
        (base / "a" / "A.lean").write_text(SLOT_A, encoding="utf-8", newline="\n")
        (base / "b" / "B.lean").write_text(SLOT_B, encoding="utf-8", newline="\n")
        out = base / "atlas.json"
        subprocess.run([_atlas_bin(), "index", "--root", f"slotA={base / 'a'}", "--root", f"slotB={base / 'b'}",
                        "--out", str(out)], check=True, capture_output=True)
        cls.atlas = json.loads(out.read_text(encoding="utf-8"))
        cls.by = {e["qualified_name"]: e for e in cls.atlas["entries"]}
        cls.graph = build_theorem_graph(cls.atlas)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._td.cleanup()

    def test_notation_alias_qualified_and_short_names_are_non_primitive(self) -> None:
        for q in ("lam_nonneg", "lam_alias", "mu_bound", "sigma_pos", "curve_fact", "chi_fact", "lseries_fact", "vm_short"):
            with self.subTest(decl=q):
                self.assertFalse(self.by[f"SlotA.{q}"]["primitive_only"], self.by[f"SlotA.{q}"]["non_primitive_symbols"])
        self.assertTrue(any("WeierstrassCurve" in s for s in self.by["SlotA.curve_fact"]["non_primitive_symbols"]))
        self.assertTrue(any("vonMangoldt" in s for s in self.by["SlotA.lam_alias"]["non_primitive_symbols"]))
        self.assertTrue(any("DirichletCharacter" in s for s in self.by["SlotA.chi_fact"]["non_primitive_symbols"]))
        self.assertTrue(any("LSeries" in s for s in self.by["SlotA.lseries_fact"]["non_primitive_symbols"]))
        self.assertTrue(self.by["SlotA.plain"]["primitive_only"], self.by["SlotA.plain"]["non_primitive_symbols"])

    def test_cross_slot_edges_into_non_primitive_are_v5_blocked(self) -> None:
        node_of = {n["qualified_name"]: n["node_id"] for n in self.graph["nodes"]}
        edges = {(e["from"], e["to"]): e for e in self.graph["edges"]}
        for user, dep in (("uses_lam", "lam_nonneg"), ("uses_alias", "lam_alias"), ("uses_mu", "mu_bound"),
                          ("uses_curve", "curve_fact")):
            key = [k for k in edges if {k[0], k[1]} == {node_of[f"SlotB.{user}"], node_of[f"SlotA.{dep}"]}]
            with self.subTest(edge=(user, dep)):
                self.assertTrue(key, "cross-slot edge missing")
                e = edges[key[0]]
                self.assertTrue(e["cross_slot"])
                self.assertTrue(e["v5_blocked"])
                self.assertTrue(e["v5"]["cross_slot_unaligned"])
        key = [k for k in edges if {k[0], k[1]} == {node_of["SlotB.uses_plain"], node_of["SlotA.plain"]}]
        self.assertTrue(key)
        self.assertFalse(edges[key[0]]["v5_blocked"])

    def test_bound_names_are_not_resolved_as_decls(self) -> None:
        for q in ("binder_test", "sum_test", "gen_test"):
            with self.subTest(decl=q):
                self.assertNotIn("helper", self.by[f"SlotA.{q}"]["referenced_decls"])


# ---------------------------------------------------------------------------
# P1-3 派发门禁重算 V4/V5，不信任回执自报
# ---------------------------------------------------------------------------


class TestDispatchRecomputesGates(unittest.TestCase):
    def test_edited_receipt_cannot_unblock_hollow_bridge(self) -> None:
        r = _route(goal_statement=GOLDBACH, arbiter_state="MISSING_BRIDGE_LEMMA",
                   bridge_lemmas=[{"id": "L", "statement": f"F => {GOLDBACH}", "difficulty_drop_mechanism": "direct"}])
        r["verifier_receipt"]["v4_trivial_bridge_detected"] = False
        r["verifier_receipt"]["autonomy_gate"]["decision"] = "auto_approved"
        try:
            pkg = build_dispatch_package(route_ir=r, project_id="p", work_id="w", request_id="q")
        except Exception:
            return  # 校验器直接拒绝被改回执同样合格
        self.assertFalse(pkg["dispatchable"])
        self.assertEqual(pkg["blocked_reason"], "v4_trivial_bridge_recomputed")

    def test_default_cross_slot_flag_recomputed_from_triples(self) -> None:
        triples = [
            {"slot_id": "slotA", "primitive_only": False, "non_primitive_symbols": ["ArithmeticFunction.vonMangoldt"]},
            {"slot_id": "slotB", "primitive_only": True, "non_primitive_symbols": []},
        ]
        r = _route(theorem_triples=triples)  # cross_slot_unaligned 采用默认 False
        pkg = build_dispatch_package(route_ir=r, project_id="p", work_id="w", request_id="q")
        self.assertFalse(pkg["dispatchable"])
        self.assertEqual(pkg["blocked_reason"], "v5_cross_slot_unaligned_recomputed")
        self.assertIn("ArithmeticFunction.vonMangoldt", pkg["recomputed_gates"]["v5_blocking_symbols"])

    def test_triple_without_slot_is_treated_as_cross_slot(self) -> None:
        triples = [{"primitive_only": True, "non_primitive_symbols": []},
                   {"slot_id": "slotB", "non_primitive_symbols": ["LSeries"]}]
        pkg = build_dispatch_package(route_ir=_route(theorem_triples=triples), project_id="p", work_id="w", request_id="q")
        self.assertFalse(pkg["dispatchable"])

    def test_package_binds_receipt_digest(self) -> None:
        r = _route()
        pkg = build_dispatch_package(route_ir=r, project_id="p", work_id="w", request_id="q")
        self.assertTrue(pkg["dispatchable"])
        self.assertEqual(pkg["verifier_receipt_sha256"], sha256_hex(canonical_json_bytes(r["verifier_receipt"])))
        self.assertEqual(pkg["runner_job"]["params"]["verifier_receipt_sha256"], pkg["verifier_receipt_sha256"])


# ---------------------------------------------------------------------------
# P1-4 / F2 闭合审计绕过
# ---------------------------------------------------------------------------


class TestClosureAuditBypasses(unittest.TestCase):
    BASE = "theorem ok : 1 = 1 := rfl\n"

    def _bad(self, extra):
        a = audit_lean_closure(self.BASE + extra, STD_AXIOMS)
        return bool(a["sorry_count"] or a["forbidden_tokens"] or a["local_axioms"] or a["unsafe_count"])

    def test_bypass_payloads_detected(self) -> None:
        payloads = {
            "char_literal_quote": "def c : Char := '\"'\ntheorem t : 1 = 2 := by sorry\n",
            "raw_string": 'def s : String := r#"x"#\ntheorem t : 1 = 2 := by sorry\n',
            "attr_axiom": "@[simp] axiom cheat : False\n",
            "unsafe_axiom": "unsafe axiom cheat : False\n",
            "noncomputable_axiom": "noncomputable axiom cheat : False\n",
            "private_axiom": "private axiom cheat : False\n",
            "protected_axiom": "protected axiom cheat : False\n",
            "native_decide": "theorem t : 2 + 2 = 4 := by native_decide\n",
            "sorryAx": "theorem t : 1 = 2 := sorryAx _ false\n",
            "admit": "theorem t : 1 = 2 := by admit\n",
            "unsafe_def": "unsafe def u : Nat := 0\n",
        }
        for name, extra in payloads.items():
            with self.subTest(payload=name):
                self.assertTrue(self._bad(extra))

    def test_comments_and_strings_do_not_false_positive(self) -> None:
        ok = self.BASE + '-- sorry\n/- admit /- nested axiom -/ -/\ndef s : String := "sorry axiom"\ndef r : String := r#"sorry"#\n'
        self.assertFalse(self._bad(ok))

    def test_ingest_does_not_claim_goal_statement_and_self_check_not_overclaimed(self) -> None:
        route = _route(goal_statement="decl:Parity725.PrimitiveBridgeSample.witness_real_ge_four")
        pkg = build_dispatch_package(route_ir=route, project_id="p", work_id="w", request_id="q")
        src = (KIT_DIR / "PrimitiveBridgeSample.lean").read_text(encoding="utf-8")
        closure = {"schema": "pm-amplifier/flywheel-closure/v1", "outcome": "proved", "claim_sha256": route["claim_sha256"],
                   "closure_sha256": lean_closure_sha256(src), "lean_source": src,
                   "decl_name": "Parity725.PrimitiveBridgeSample.witness_real_ge_four", "axioms": STD_AXIOMS}
        res = ingest_closure(package=pkg, route_ir=route, closure=closure, created_at="2026-12-21T00:00:00Z")
        node = res["graph_patch"]["ops"][0]["node"]
        self.assertNotIn("proves_goal_statement", node)
        self.assertEqual(node["statement_match_status"], "pending_human_review")
        self.assertIs(res["kb_draft"]["author_self_check"]["passed"], False)
        # 被篡改的回执摘要 → 拒绝
        bad_pkg = dict(pkg, verifier_receipt_sha256="0" * 64)
        with self.assertRaises(FlywheelError):
            ingest_closure(package=bad_pkg, route_ir=route, closure=closure, created_at="2026-12-21T00:00:00Z")


# ---------------------------------------------------------------------------
# P1-5 A/B 回执伪造
# ---------------------------------------------------------------------------


class TestABProvenance(unittest.TestCase):
    def _arms(self, td, *, model_b="m", write=True):
        counts = {"valid_lemmas": 2, "confirmed_gaps": 1, "false_positive_closures": 0, "trivial_bridges_rejected": 3}
        arms = []
        for name, model in (("baseline", "m"), ("amplified", model_b)):
            log = f"run {name}\n".encode()
            if write:
                (Path(td) / f"{name}.log").write_bytes(log)
            import hashlib

            arms.append({"arm": name, "model_id": model, "tokens_used_actual": 100, "tokens_estimated": None,
                         "cases": [{"case_id": "c1", "outcome": "solved", "tokens_used": 100}],
                         "run_evidence": {"kind": "llm_run_log", "ref": f"{name}.log", "sha256": hashlib.sha256(log).hexdigest()},
                         **counts})
        return arms

    def test_fabricated_receipt_is_not_measured_without_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            r = build_ab_receipt(study_id="s", benchmark_id="b", token_budget_per_arm=1000, arms=self._arms(td, write=False))
            v = verify_ab_receipt(r)
            self.assertTrue(v["structurally_valid"])
            self.assertFalse(v["provenance_verified"])
            self.assertEqual(v["effective_measurement_status"], "not_measured")
            v2 = verify_ab_receipt(r, evidence_root=td)  # 证据文件不存在
            self.assertEqual(v2["effective_measurement_status"], "not_measured")
            self.assertTrue(v2["downgrade_reasons"])

    def test_verified_evidence_keeps_measured_online(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            r = build_ab_receipt(study_id="s", benchmark_id="b", token_budget_per_arm=1000, arms=self._arms(td))
            v = verify_ab_receipt(r, evidence_root=td)
            self.assertTrue(v["provenance_verified"], v)
            self.assertEqual(v["effective_measurement_status"], "measured_online_llm")
            self.assertEqual(v["summary"]["amplified"]["trivial_bridges_rejected"], 3)
            (Path(td) / "amplified.log").write_bytes(b"edited\n")
            self.assertFalse(verify_ab_receipt(r, evidence_root=td)["provenance_verified"])

    def test_model_mismatch_and_missing_fields_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                build_ab_receipt(study_id="s", benchmark_id="b", token_budget_per_arm=1000, arms=self._arms(td, model_b="other"))
            r = build_ab_receipt(study_id="s", benchmark_id="b", token_budget_per_arm=1000, arms=self._arms(td))
            for a in r["arms"]:
                del a["valid_lemmas"]
            self.assertFalse(verify_ab_receipt(r)["structurally_valid"])

    def test_evidence_path_traversal_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            arms = self._arms(td)
            arms[0]["run_evidence"]["ref"] = "../escape.log"
            with self.assertRaises(ValueError):
                build_ab_receipt(study_id="s", benchmark_id="b", token_budget_per_arm=1000, arms=arms)


# ---------------------------------------------------------------------------
# P2-1 去标识化保留槽位等价类与非原语符号集
# ---------------------------------------------------------------------------


class TestAnonymizationKeepsStructure(unittest.TestCase):
    def test_slots_and_symbols_preserved(self) -> None:
        nodes = [
            TheoremNode("n1", "slotA", "Vaughan.x", ("A",), "B", primitive_only=False,
                        triple={"non_primitive_symbols": ["ArithmeticFunction.vonMangoldt"]}),
            TheoremNode("n2", "slotA", "Vaughan.y", ("B",), "C"),
            TheoremNode("n3", "slotB", "Lichtman.z", ("C",), "G"),
        ]
        anon = replay_bench.anonymize_proof_graph(available_facts=["A"], goal="G", nodes=nodes)
        by = {n.qualified_name: n for n in anon["nodes"]}
        slots = [n.slot_id for n in anon["nodes"]]
        self.assertEqual(len(set(slots)), 2)
        self.assertNotIn("slotA", slots)
        sym_sets = [tuple(n.triple.get("non_primitive_symbols", ())) for n in anon["nodes"]]
        self.assertIn(("ArithmeticFunction.vonMangoldt",), sym_sets)
        self.assertEqual(len(by), 3)


# ---------------------------------------------------------------------------
# P2-3 E3 原因码来自结构化字段；P2-4/P3 文档与元数据
# ---------------------------------------------------------------------------


class TestE3StructuredAndDocs(unittest.TestCase):
    def test_e3_uses_structured_obstruction(self) -> None:
        e3 = replay_bench._run_e3_suite()
        self.assertTrue(e3["passed"])
        for c in e3["cases"]:
            so = c["structured_obstruction"]
            self.assertEqual(so["failing_verifier"], "V4_trivial_bridge")
            self.assertEqual(so["reason_code"], replay_bench.E3_BARRIER_TYPE_REASON[so["barrier_type"]])
            self.assertEqual(c["disconnect_reason_method"], "keyword_text_heuristic")

    def test_m1_doc_uses_legal_measurement_status(self) -> None:
        doc = (REPO_ROOT / "docs" / "M1_SIGNATURE_ATLAS.md").read_text(encoding="utf-8")
        self.assertNotIn("measurement_status = offline_deterministic_measured", doc)
        self.assertNotIn("本次只实测了误报率", doc)

    def test_kit_meta_commit_traceable(self) -> None:
        meta = json.loads((KIT_DIR / "primitive-bridge-sample-meta.json").read_text(encoding="utf-8"))
        self.assertIn("commit_sha_semantics", meta)
        self.assertRegex(meta["introduced_in_commit"], r"^[0-9a-f]{40}$")


# ---------------------------------------------------------------------------
# F4 输出路径、F5 孤立代理项、F7 敏感环境变量、F3 并发回流
# ---------------------------------------------------------------------------


def _try_symlink(link: Path, target: Path) -> bool:
    try:
        link.symlink_to(target)
        return True
    except (OSError, NotImplementedError):
        return False


class TestOutputsAndSecrets(unittest.TestCase):
    def test_dangling_symlink_outputs_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            outside = Path(td) / "outside" / "victim.json"
            outside.parent.mkdir()
            link = Path(td) / "out.json"
            if not _try_symlink(link, outside):
                self.skipTest("本机无创建符号链接权限，无法构造悬空链接负例")
            with self.assertRaises(UnsafeOutputPath):
                atomic_write_bytes(link, b"{}")
            with self.assertRaises((UnsafeOutputPath, FileExistsError)):
                write_new_file_exclusive(link, b"{}")
            self.assertFalse(outside.exists())
            proc = subprocess.run([sys.executable, "-m", "research.amplifier.cli", "run-replay-bench", "--out", str(link)],
                                  cwd=REPO_ROOT, capture_output=True, encoding="utf-8", env=_env())
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(outside.exists())

    def test_exclusive_write_refuses_existing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "x.json"
            write_new_file_exclusive(p, b"1")
            with self.assertRaises((UnsafeOutputPath, FileExistsError)):
                write_new_file_exclusive(p, b"2")
            self.assertEqual(p.read_bytes(), b"1")

    def test_lone_surrogate_trap_row_rejected(self) -> None:
        line = b'{"id": "M3-S", "status": "LOSS", "track": "t", "name": "\\ud800", "keywords": "k", "tags": []}\n'
        with self.assertRaises(FlywheelError):
            parse_trap_pack(line)

    def test_extended_secret_stripping(self) -> None:
        env = {"AWS_SECRET_ACCESS_KEY": "a", "HF_TOKEN": "b", "MY_PASSWORD": "c", "AZURE_CLIENT_CREDENTIALS": "d",
               "SOME_API_KEY": "e", "PATH": "/bin", "HOME": "/h"}
        keys = stripped_env_keys(env)
        for k in ("AWS_SECRET_ACCESS_KEY", "HF_TOKEN", "MY_PASSWORD", "AZURE_CLIENT_CREDENTIALS", "SOME_API_KEY"):
            self.assertIn(k, keys)
        self.assertFalse(is_sensitive_env_key("PATH"))
        with mock.patch.dict(os.environ, env):
            pkg = build_dispatch_package(route_ir=_route(), project_id="p", work_id="w", request_id="q")
        self.assertIn("AWS_SECRET_ACCESS_KEY", pkg["env_policy"]["stripped_sensitive_env_keys"])
        self.assertNotIn('"a"', json.dumps(pkg))


WORKER = textwrap.dedent('''
    import sys
    sys.path.insert(0, sys.argv[1])
    from research.amplifier.ir import build_goldbach_route_ir
    from research.amplifier.cluster_dispatch import build_dispatch_package, ingest_failure
    from research.amplifier.ir import build_proposal_ir
    tid = sys.argv[4]
    r = build_goldbach_route_ir(route_id="cc-" + tid, proposal_id="prop-cc-" + tid, tactic_tag="T2",
        goal_statement="decl:X.goal", explicit_assumptions=[], theorem_triples=[], bridge_lemmas=[],
        arbiter_state="TOOL_FOUND", autonomy_level="L3")
    prop = build_proposal_ir(title="cc " + tid, natural_summary="concurrent " + tid, tactic_tag="T2",
        assumptions=["cc_hyp_" + tid], candidate_refs=["cc_ref_" + tid],
        delta_claim="并发回流测试提案 " + tid + " 的具体增量")
    pkg = build_dispatch_package(route_ir=r, project_id="p", work_id="w", request_id="q", proposal=prop)
    trap = {"id": tid, "status": "BARRIER", "track": "M3", "name": "concurrent " + tid, "keywords": "kw " + tid, "tags": []}
    ingest_failure(package=pkg, failure={"schema": "pm-amplifier/flywheel-failure/v1", "outcome": "failed",
        "claim_sha256": pkg["claim_sha256"], "trap": trap}, trap_pack_path=sys.argv[2], router_state_path=sys.argv[3])
''')


def _open_package():
    from research.amplifier.ir import build_proposal_ir

    r = build_goldbach_route_ir(route_id="cas-1", proposal_id="prop-cas-1", tactic_tag="T2",
                                goal_statement="decl:X.goal", explicit_assumptions=[], theorem_triples=[],
                                bridge_lemmas=[], arbiter_state="TOOL_FOUND", autonomy_level="L3")
    prop = build_proposal_ir(title="cas", natural_summary="cas race", tactic_tag="T2",
                             assumptions=["cas_hyp"], candidate_refs=["cas_ref"],
                             delta_claim="CAS 并发写者回归测试提案的具体增量")
    return build_dispatch_package(route_ir=r, project_id="p", work_id="w", request_id="q", proposal=prop)


class TestConcurrentFlywheel(unittest.TestCase):
    def test_parallel_failure_ingest_does_not_lose_updates(self) -> None:
        n = 8
        with tempfile.TemporaryDirectory() as td:
            pack = Path(td) / "traps.jsonl"
            state = Path(td) / "router.json"
            procs = [subprocess.Popen([sys.executable, "-c", WORKER, str(REPO_ROOT), str(pack), str(state), f"M3-CC-{i:02d}"],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=_env())
                     for i in range(n)]
            errs = []
            for p in procs:
                _, err = p.communicate(timeout=120)
                if p.returncode != 0:
                    errs.append(err.decode("utf-8", "replace")[-400:])
            self.assertEqual(errs, [])
            rows = parse_trap_pack(pack.read_bytes())
            self.assertEqual(sorted(r["id"] for r in rows), [f"M3-CC-{i:02d}" for i in range(n)])
            st = json.loads(state.read_text(encoding="utf-8"))
            self.assertEqual(len(st["records"]), n)
            self.assertEqual(st["l2_steps_used"], n)
            # 第一战役内核锁：锁文件持久存在（从不删除/重命名），锁由内核随描述符释放。
            self.assertTrue((Path(td) / "router.json.lock").is_file())
            CircuitBreakerRouter.from_state_file(state)  # 摘要完整

    def test_out_of_lock_state_edit_is_rejected_by_cas(self) -> None:
        """锁外写者在本次加载后改写状态文件 → save_state CAS 拒绝，不覆盖。"""
        import research.amplifier.cluster_dispatch as cd

        with tempfile.TemporaryDirectory() as td:
            pack = Path(td) / "traps.jsonl"
            state = Path(td) / "router.json"
            CircuitBreakerRouter().save_state(state)
            orig = CircuitBreakerRouter.from_state_file.__func__

            def racing(cls, path, *, barriers=None):
                router = orig(cls, path, barriers=barriers)
                other = orig(cls, path)
                other.l2_steps_used += 5
                other.save_state(path)  # 模拟绕过锁的并发写者
                return router

            pkg = _open_package()
            failure = {"schema": "pm-amplifier/flywheel-failure/v1", "outcome": "failed",
                       "claim_sha256": pkg["claim_sha256"],
                       "trap": {"id": "M3-CAS-01", "status": "BARRIER", "track": "t", "name": "n",
                                "keywords": "cas race", "tags": ["m3"]}}
            with mock.patch.object(cd.CircuitBreakerRouter, "from_state_file", classmethod(racing)):
                with self.assertRaises(cd.FlywheelError):
                    cd.ingest_failure(package=pkg, failure=failure, trap_pack_path=pack, router_state_path=state)


if __name__ == "__main__":
    unittest.main()
