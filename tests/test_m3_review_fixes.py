"""#26 M3 复审（rev3-m3-math / rev4-m3-sec）修复回归：每条发现至少一个可执行用例。

不依赖外部二进制的用例始终运行；需要 pm-atlas 的端到端用例在 PM_ATLAS_BIN 缺失时 skip 并写明原因。
rebase 到第一战役后：严格归一化碰撞负例已转为常规用例；闭合派发/回流接入 derivation_check.verify_derivation。
"""

from __future__ import annotations

import hashlib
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
        for k in ("random_pair_full_expected_rate", "dangling_oracle_full_rate"):
            self.assertIn(k, res["baselines"])
        self.assertIn("random_pair_expected_rate", res["endpoint_hit_baseline"])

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


def _atlas(spec, *, slots=None, nps=None, kinds=None):
    """spec: {短名: [引用短名...]}；目标短名固定为 witness_real_ge_four。返回内联最小 pm-atlas JSON。"""
    slots, nps, kinds = slots or {}, nps or {}, kinds or {}
    entries = [
        _entry(str(i), slots.get(name, "s"), NS + name, refs, kind=kinds.get(name, "theorem"),
               prim=not nps.get(name), nps=nps.get(name, ()))
        for i, (name, refs) in enumerate(spec.items(), 1)
    ]
    atlas = {"schema_version": 2, "generator": "pm-atlas/0.3.0", "slots": [], "stats": {}, "entries": entries}
    atlas["entries_sha256"] = recompute_entries_sha256(atlas)
    return atlas


def _graph_nodes(spec, **kw):
    from research.amplifier.atlas_to_graph import theorem_nodes_from_graph

    return theorem_nodes_from_graph(build_theorem_graph(_atlas(spec, **kw)))


def _facts(*names):
    return ["decl:" + NS + n for n in names]


INLINE_ROOTS = {"s": "<inline-fixture-root>"}


def _closed_ctx(spec, avail, **kw):
    atlas = _atlas(spec, **kw)
    nodes = _graph_nodes(spec, **kw)
    av = _facts(*avail)
    r = discover_routes(available_facts=av, goal=GOAL_DECL, nodes=nodes, max_depth=8)
    closed = [x for x in r["routes"] if x["closed"]]
    ctx = ({"route": closed[0], "goal": GOAL_DECL, "available_facts": av, "atlas": atlas,
            "corpus_roots": dict(INLINE_ROOTS)} if closed else None)
    return r, ctx


def _stub_provenance_verified():
    """推导逻辑单测用：把来源核验替换为“已核验”，只用于内联 atlas 夹具。

    来源核验本身（缺 corpus_roots / 核验失败必须阻断、真实 pm-atlas 重新索引通过才放行）
    由 TestDerivationRequiresAtlasProvenance 在不打桩的情况下覆盖。
    """
    return mock.patch("research.amplifier.atlas_to_graph.verify_atlas_provenance",
                      lambda atlas, **kw: {"verified": True, "reasons": []})


# pm-atlas 的 referenced_decls 过滤单字符标识符，真实语料用多字符名
REAL_SPEC = {"lem_a": [], "lem_b": [], "lem_e": [], "lem_c": ["lem_a", "lem_b"], "lem_d": ["lem_c", "lem_e"],
             "witness_real_ge_four": ["lem_d", "lem_a"]}
REAL_FACTS = ("lem_a", "lem_b", "lem_e")


def _real_corpus(spec, root):
    """把 spec 写成真实 Lean 源（命名空间 Parity725.PrimitiveBridgeSample），交给 pm-atlas 索引。"""
    lines = ["namespace Parity725.PrimitiveBridgeSample", ""]
    for name, refs in spec.items():
        body = "".join(f"have := {r}; " for r in refs)
        lines.append(f"theorem {name} : True := by {body}trivial")
    lines += ["", "end Parity725.PrimitiveBridgeSample", ""]
    root.mkdir(parents=True, exist_ok=True)
    (root / "F.lean").write_text("\n".join(lines), encoding="utf-8")
    out = root.parent / "atlas.json"
    subprocess.run([_atlas_bin(), "index", "--root", f"s={root}", "--out", str(out)], check=True, capture_output=True)
    return json.loads(out.read_text(encoding="utf-8")), out


def _closure(route):
    src = (KIT_DIR / "PrimitiveBridgeSample.lean").read_text(encoding="utf-8")
    return {"schema": "pm-amplifier/flywheel-closure/v1", "outcome": "proved", "claim_sha256": route["claim_sha256"],
            "closure_sha256": lean_closure_sha256(src), "lean_source": src,
            "decl_name": NS + "witness_real_ge_four", "axioms": STD_AXIOMS}


NESTED = {"a": [], "b": [], "e": [], "c": ["a", "b"], "d": ["c", "e"], "witness_real_ge_four": ["d", "a"]}


class TestM3ClosedDerivationPipeline(unittest.TestCase):
    def setUp(self):
        patcher = _stub_provenance_verified()
        patcher.start()
        self.addCleanup(patcher.stop)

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
        _, pkg = self._dispatch({"route": fake, "goal": GOAL_DECL, "available_facts": _facts("a"), "atlas": _atlas(spec)})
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
        """CLI 走真实 pm-atlas 语料（子进程无法打桩）：来源核验 + 推导复核 + 回流。"""
        if not _atlas_bin():
            self.skipTest("PM_ATLAS_BIN 未设置：CLI 闭合派发需要用 pm-atlas 重新索引核验 atlas 来源")
        from research.amplifier.atlas_to_graph import theorem_nodes_from_graph

        route = _route(goal_statement=GOAL_DECL)
        with tempfile.TemporaryDirectory() as td:
            tp = Path(td)
            atlas, atlas_path = _real_corpus(REAL_SPEC, tp / "corpus")
            av = _facts(*REAL_FACTS)
            r = discover_routes(available_facts=av, goal=GOAL_DECL,
                                nodes=theorem_nodes_from_graph(build_theorem_graph(atlas)), max_depth=8)
            closed = [x for x in r["routes"] if x["closed"]]
            self.assertTrue(closed)
            spec = {"goal": GOAL_DECL, "available_facts": av, "route": closed[0]}
            (tp / "route.json").write_text(json.dumps(route, ensure_ascii=False), encoding="utf-8")
            (tp / "ctx.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
            (tp / "nodes.json").write_text(json.dumps(dict(spec, nodes=[]), ensure_ascii=False), encoding="utf-8")
            (tp / "bad.json").write_text(json.dumps(dict(spec, available_facts=_facts("lem_a")), ensure_ascii=False),
                                         encoding="utf-8")
            base = [sys.executable, "-B", "-m", "research.amplifier.cli"]
            common = ["--route", str(tp / "route.json"), "--project-id", "p", "--work-id", "w", "--request-id", "q"]
            atl = ["--derivation-atlas", str(atlas_path), "--corpus-root", f"s={tp / 'corpus'}"]
            env = _env(PM_ATLAS_BIN=_atlas_bin())
            ok = subprocess.run(base + ["dispatch-dry-run", *common, "--derivation-context", str(tp / "ctx.json"), *atl,
                                        "--out", str(tp / "pkg.json")], cwd=REPO_ROOT, env=env, capture_output=True)
            self.assertEqual(ok.returncode, 0, ok.stderr.decode("utf-8", "replace"))
            pkg = json.loads((tp / "pkg.json").read_text(encoding="utf-8"))
            self.assertTrue(pkg["dispatchable"])
            self.assertTrue(pkg["derivation_check"]["atlas_provenance"]["verified"])
            blocked = subprocess.run(base + ["dispatch-dry-run", *common, "--derivation-context", str(tp / "bad.json"),
                                             *atl], cwd=REPO_ROOT, env=env, capture_output=True)
            self.assertEqual(blocked.returncode, 3)
            # 上下文携带 nodes、缺 --derivation-atlas、或缺 --corpus-root → 直接拒绝（exit 1）
            for extra in (["--derivation-context", str(tp / "nodes.json"), *atl],
                          ["--derivation-context", str(tp / "ctx.json")],
                          ["--derivation-context", str(tp / "ctx.json"), "--derivation-atlas", str(atlas_path)]):
                rej = subprocess.run(base + ["dispatch-dry-run", *common, *extra], cwd=REPO_ROOT, env=env,
                                     capture_output=True)
                self.assertEqual(rej.returncode, 1, extra)
            (tp / "closure.json").write_text(json.dumps(_closure(route), ensure_ascii=False), encoding="utf-8")
            fw = base + ["flywheel-ingest", "--package", str(tp / "pkg.json"), "--record", str(tp / "closure.json"),
                         "--route", str(tp / "route.json"), "--created-at", "2026-12-21T00:00:00Z"]
            self.assertEqual(subprocess.run(fw, cwd=REPO_ROOT, env=env, capture_output=True).returncode, 1)
            no_root = fw + ["--derivation-context", str(tp / "ctx.json"), "--derivation-atlas", str(atlas_path)]
            self.assertEqual(subprocess.run(no_root, cwd=REPO_ROOT, env=env, capture_output=True).returncode, 1)
            good = subprocess.run(fw + ["--derivation-context", str(tp / "ctx.json"), *atl, "--out", str(tp / "res.json")],
                                  cwd=REPO_ROOT, env=env, capture_output=True)
            self.assertEqual(good.returncode, 0, good.stderr.decode("utf-8", "replace"))
            res = json.loads((tp / "res.json").read_text(encoding="utf-8"))
            self.assertTrue(res["graph_patch"]["ops"][0]["node"]["derivation_verified"])

    # ---- 复审第 3 轮 P1-A：推导输入必须绑定 atlas ----
    CHAIN = {"a": [], "b": ["a"], "witness_real_ge_four": ["b"]}

    def test_a1_missing_premise_smuggled_as_fact_is_rejected(self):
        """A1：B 有图谱内依赖（未证），把 B 写成可用事实闭合 → 拒绝。"""
        r, ctx = _closed_ctx(self.CHAIN, ["b"])
        self.assertTrue(r["has_closed_route"])  # 搜索层面能“闭合”
        chk = check_route_derivation(ctx, claim_goal=GOAL_DECL)
        self.assertFalse(chk["ok"])
        self.assertTrue(any("未展开的图谱内依赖" in e for e in chk["errors"]), chk["errors"])
        self.assertEqual(self._dispatch(ctx)[1]["blocked_reason"], "derivation_check_failed")

    def test_a1b_goal_given_as_fact_is_rejected(self):
        """A1b：把目标 G 本身放进可用事实。"""
        nodes = _graph_nodes(self.CHAIN)
        g = next(n for n in nodes if n.conclusion == GOAL_DECL)
        deriv = {"steps": [{"step_id": 0, "fact": GOAL_DECL, "source": "available_fact"}]}
        fake = {"closed": True, "path_node_ids": [], "derivation": deriv}
        ctx = {"route": fake, "goal": GOAL_DECL, "available_facts": [GOAL_DECL], "atlas": _atlas(self.CHAIN)}
        chk = check_route_derivation(ctx, claim_goal=GOAL_DECL)
        self.assertFalse(chk["ok"])
        self.assertTrue(g.node_id)
        self.assertEqual(self._dispatch(ctx)[1]["blocked_reason"], "derivation_check_failed")

    def test_a2_fabricated_node_outside_atlas_is_rejected(self):
        """A2：调用方自带 (A)→G 伪造节点 → 'nodes' 不被接受；且伪造节点 id 不在 atlas 中也会失败。"""
        fake_node = TheoremNode("fake-1", "s", "Fake.n", tuple(_facts("a")), GOAL_DECL)
        r = discover_routes(available_facts=_facts("a"), goal=GOAL_DECL,
                            nodes=_graph_nodes(self.CHAIN) + [fake_node], max_depth=8)
        route = next(x for x in r["routes"] if x["closed"])
        ctx = {"route": route, "goal": GOAL_DECL, "available_facts": _facts("a"), "atlas": _atlas(self.CHAIN)}
        self.assertFalse(check_route_derivation(dict(ctx, nodes=[fake_node.to_dict()]), claim_goal=GOAL_DECL)["ok"])
        if "fake-1" in route["path_node_ids"]:
            self.assertFalse(check_route_derivation(ctx, claim_goal=GOAL_DECL)["ok"])

    def test_assumption_leaf_must_come_from_claim(self):
        """叶子若不是 atlas 已证叶子声明，只能是 claim.explicit_assumptions。"""
        r, ctx = _closed_ctx(self.CHAIN, ["b"])
        ok = check_route_derivation(ctx, claim_goal=GOAL_DECL, claim_assumptions=["decl:" + NS + "b"])
        self.assertFalse(ok["ok"])  # b 在 atlas 中有未展开依赖，即使声明为假设也不当作已证叶子
        unknown = {"x": [], "witness_real_ge_four": ["x"]}
        _, ctx2 = _closed_ctx(unknown, ["x"], kinds={"x": "axiom"})
        bad = check_route_derivation(ctx2, claim_goal=GOAL_DECL)
        self.assertFalse(bad["ok"])  # axiom 声明不是已证叶子

    def test_derivation_sha_binds_atlas(self):
        _, ctx = _closed_ctx(NESTED, ["a", "b", "e"])
        a = check_route_derivation(ctx, claim_goal=GOAL_DECL)
        atlas2 = json.loads(json.dumps(ctx["atlas"]))
        atlas2["entries"].append(_entry("99", "s", NS + "unrelated", []))
        atlas2["entries_sha256"] = recompute_entries_sha256(atlas2)
        b = check_route_derivation(dict(ctx, atlas=atlas2), claim_goal=GOAL_DECL)
        self.assertTrue(a["ok"] and b["ok"])
        self.assertNotEqual(a["derivation_sha256"], b["derivation_sha256"])

    # ---- P1-B：推导树节点两两 V5；空三元组不推出 primitive_only ----
    def test_a4_cross_slot_derivation_tree_is_v5_blocked(self):
        spec = {"a": [], "b": ["a"], "witness_real_ge_four": ["b"]}
        kw = {"slots": {"b": "openai_math_v4.34.1", "a": "openai_math_v4.34.1"},
              "nps": {"b": ("ArithmeticFunction.vonMangoldt",), "witness_real_ge_four": ("LSeries",)}}
        _, ctx = _closed_ctx(spec, ["a"], **kw)
        chk = check_route_derivation(ctx, claim_goal=GOAL_DECL)
        self.assertFalse(chk["ok"])
        self.assertTrue(chk["cross_slot_unaligned"])
        route, pkg = self._dispatch(ctx)  # theorem_triples 为空
        self.assertFalse(pkg["dispatchable"])

    def test_empty_triples_do_not_imply_primitive_only(self):
        route = _route(goal_statement=GOAL_DECL)  # theorem_triples=[]
        pkg = build_dispatch_package(route_ir=route, project_id="p", work_id="w", request_id="q")
        res = ingest_closure(package=pkg, route_ir=route, closure=_closure(route), created_at="2026-12-21T00:00:00Z")
        node = res["graph_patch"]["ops"][0]["node"]
        self.assertFalse(node["primitive_only"])
        self.assertEqual(res["graph_patch"]["status"], "pending_kernel_recheck")
        self.assertEqual(res["kb_draft"]["dependency_tier"], "conjectural")
        _, ctx = _closed_ctx(NESTED, ["a", "b", "e"])
        route2, pkg2 = self._dispatch(ctx)
        res2 = ingest_closure(package=pkg2, route_ir=route2, closure=_closure(route2),
                              created_at="2026-12-21T00:00:00Z", route_derivation=ctx)
        self.assertTrue(res2["graph_patch"]["ops"][0]["node"]["primitive_only"])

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


class TestDerivationRequiresAtlasProvenance(unittest.TestCase):
    """复审第 4 轮 P1（rev3）/ P2-1（rev4）：来源核验是闭合派发与回流的硬门槛（不打桩）。"""

    SPEC = {"a": [], "b": [], "witness_real_ge_four": ["a", "b"]}

    def _ctx(self, **extra):
        atlas = _atlas(self.SPEC)  # 自称 pm-atlas/0.3.0，现场重算 entries_sha256 的伪造 atlas
        av = _facts("a", "b")
        r = discover_routes(available_facts=av, goal=GOAL_DECL, nodes=_graph_nodes(self.SPEC), max_depth=8)
        route = next(x for x in r["routes"] if x["closed"])
        return dict({"route": route, "goal": GOAL_DECL, "available_facts": av, "atlas": atlas}, **extra)

    def _assert_blocked(self, ctx):
        route = _route(goal_statement=GOAL_DECL)
        pkg = build_dispatch_package(route_ir=route, project_id="p", work_id="w", request_id="q", route_derivation=ctx)
        self.assertFalse(pkg["dispatchable"])
        self.assertEqual(pkg["blocked_reason"], "derivation_check_failed")
        self.assertEqual(pkg["blocked_detail"], "atlas_provenance_unverified")
        self.assertTrue(any(e.startswith("atlas_provenance_unverified") for e in pkg["derivation_check"]["errors"]))
        # 回流端同样拒绝：即便把包伪装成可派发（重签不了回执摘要以外的字段，这里直接调用复核）
        chk = check_route_derivation(ctx, claim_goal=GOAL_DECL)
        self.assertFalse(chk["ok"])
        with self.assertRaises(FlywheelError):
            forged = dict(pkg, dispatchable=True)
            ingest_closure(package=forged, route_ir=route, closure=_closure(route), created_at="2026-12-21T00:00:00Z",
                           route_derivation=ctx)

    def test_forged_atlas_without_corpus_root_is_blocked(self):
        self._assert_blocked(self._ctx())

    def test_corpus_root_whose_verification_fails_is_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            # 给了 corpus-root，但目录里没有对应源文件 / pm-atlas 重新索引结果不同 → verified=False
            self._assert_blocked(self._ctx(corpus_roots={"s": td}))
            self._assert_blocked(self._ctx(corpus_roots={"s": str(KIT_DIR)}))

    def test_real_pm_atlas_corpus_passes_dispatch_and_ingest(self):
        if not _atlas_bin():
            self.skipTest("PM_ATLAS_BIN 未设置：正例需要 pm-atlas 对真实 Lean 语料重新索引")
        from research.amplifier.atlas_to_graph import theorem_nodes_from_graph

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "corpus"
            atlas, _ = _real_corpus(REAL_SPEC, root)
            av = _facts(*REAL_FACTS)
            r = discover_routes(available_facts=av, goal=GOAL_DECL,
                                nodes=theorem_nodes_from_graph(build_theorem_graph(atlas)), max_depth=8)
            route_c = next(x for x in r["routes"] if x["closed"])
            ctx = {"route": route_c, "goal": GOAL_DECL, "available_facts": av, "atlas": atlas,
                   "corpus_roots": {"s": str(root)}}
            route = _route(goal_statement=GOAL_DECL)
            pkg = build_dispatch_package(route_ir=route, project_id="p", work_id="w", request_id="q",
                                         route_derivation=ctx)
            self.assertTrue(pkg["dispatchable"], pkg["derivation_check"]["errors"])
            self.assertTrue(pkg["derivation_check"]["atlas_provenance"]["verified"])
            res = ingest_closure(package=pkg, route_ir=route, closure=_closure(route),
                                 created_at="2026-12-21T00:00:00Z", route_derivation=ctx)
            self.assertTrue(res["graph_patch"]["ops"][0]["node"]["derivation_verified"])
            # 回流时源文件被改（不再是给定 atlas 的索引）→ 拒绝
            (root / "F.lean").write_text((root / "F.lean").read_text(encoding="utf-8") + "\n-- edited\n",
                                         encoding="utf-8")
            with self.assertRaises(FlywheelError):
                ingest_closure(package=pkg, route_ir=route, closure=_closure(route),
                               created_at="2026-12-21T00:00:00Z", route_derivation=ctx)


class TestRound4LeafKindsAndDuplicates(unittest.TestCase):
    """复审第 4 轮 P2：叶子 kind 白名单、同名声明跨槽顶替 fail-closed。"""

    def setUp(self):
        patcher = _stub_provenance_verified()
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_non_theorem_leaf_kinds_rejected(self):
        for kind in ("def", "instance", "structure", "abbrev", "class", "inductive", "example", "axiom", "opaque"):
            _, ctx = _closed_ctx({"a": [], "witness_real_ge_four": ["a"]}, ["a"], kinds={"a": kind})
            chk = check_route_derivation(ctx, claim_goal=GOAL_DECL)
            self.assertFalse(chk["ok"], kind)
            self.assertTrue(any("theorem/lemma" in e for e in chk["errors"]), (kind, chk["errors"]))
        for kind in ("theorem", "lemma"):
            _, ctx = _closed_ctx({"a": [], "witness_real_ge_four": ["a"]}, ["a"], kinds={"a": kind})
            self.assertTrue(check_route_derivation(ctx, claim_goal=GOAL_DECL)["ok"], kind)

    def test_non_theorem_inner_node_rejected(self):
        _, ctx = _closed_ctx({"a": [], "c": ["a"], "witness_real_ge_four": ["c"]}, ["a"], kinds={"c": "def"})
        self.assertFalse(check_route_derivation(ctx, claim_goal=GOAL_DECL)["ok"])

    def test_same_name_in_other_slot_cannot_impersonate_leaf(self):
        spec = {"a": [], "c": ["a"], "witness_real_ge_four": ["c"]}
        _, ctx = _closed_ctx(spec, ["a"])
        atlas = json.loads(json.dumps(ctx["atlas"]))
        # 另一槽位同名、无依赖的 c 声明：旧实现“后写覆盖”会把它当成已证叶子
        dup = _entry("99", "t", NS + "c", [])
        atlas["entries"].append(dup)
        atlas["entries_sha256"] = recompute_entries_sha256(atlas)
        forged = dict(ctx, atlas=atlas, available_facts=_facts("c"))
        chk = check_route_derivation(forged, claim_goal=GOAL_DECL)
        self.assertFalse(chk["ok"])
        self.assertTrue(any("同名" in e for e in chk["errors"]), chk["errors"])
        # 原推导（叶子 a，中间节点 c）触及同名 c 同样拒绝
        self.assertFalse(check_route_derivation(dict(ctx, atlas=atlas), claim_goal=GOAL_DECL)["ok"])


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
        self.assertNotEqual(res["metric"]["measurement_status"], "measured_real_corpus")
        self.assertIn(res["metric"]["measurement_status"], ("measured_offline_synthetic", "not_measured"))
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

    def test_metaprogramming_kernel_bypasses_detected(self) -> None:
        """复审第 3 轮 P1-D / rev4 P2-1：run_cmd+addDecl、skipKernelTC、自定义 macro/elab 等元编程旁路。"""
        payloads = {
            "rev3_cheat_lean": (
                "import Lean\nopen Lean Elab Command in\nrun_cmd liftCoreM <| addDecl (.axiomDecl {name := `cheat, "
                "levelParams := [], type := mkConst ``False, isUnsafe := false})\n"
                "theorem goldbach_bad : False := cheat\n"
            ),
            "skipKernelTC": "set_option debug.skipKernelTC true in\ntheorem bad : 1 = 2 := rfl\n",
            "run_cmd_addDecl_qualified": (
                "open Lean in\nrun_cmd Lean.Elab.Command.liftCoreM <| Lean.addDecl (.axiomDecl { name := `cheat4, "
                "levelParams := [], type := mkConst `False, isUnsafe := false })\n"
            ),
            "custom_macro": 'macro "cheat" : tactic => `(tactic| exact (by exact?))\n',
            "elab_rules": "elab_rules : tactic | `(tactic| cheat) => pure ()\n",
            "syntax": 'syntax "cheat" : tactic\n',
            "eval_cmd": "#eval Lean.Environment.contains\n",
            "initialize": "initialize foo : IO.Ref Nat ← IO.mkRef 0\n",
            "implemented_by": "@[implemented_by id] def f (n : Nat) : Nat := n\n",
            "run_elab": "run_elab pure ()\n",
            "run_meta": "run_meta pure ()\n",
        }
        for name, extra in payloads.items():
            with self.subTest(payload=name):
                self.assertTrue(self._bad(extra), audit_lean_closure(self.BASE + extra, STD_AXIOMS))
        cheat = self.BASE + payloads["rev3_cheat_lean"]
        route = _route(goal_statement="decl:goldbach_bad")
        pkg = build_dispatch_package(route_ir=route, project_id="p", work_id="w", request_id="q")
        closure = {"schema": "pm-amplifier/flywheel-closure/v1", "outcome": "proved", "claim_sha256": route["claim_sha256"],
                   "closure_sha256": lean_closure_sha256(cheat), "lean_source": cheat, "decl_name": "goldbach_bad",
                   "axioms": STD_AXIOMS}
        with self.assertRaises(FlywheelError):
            ingest_closure(package=pkg, route_ir=route, closure=closure, created_at="2026-12-21T00:00:00Z")

    def test_ordinary_mathlib_style_proof_passes_metaprogramming_scan(self) -> None:
        src = (KIT_DIR / "PrimitiveBridgeSample.lean").read_text(encoding="utf-8")
        audit = audit_lean_closure(src, STD_AXIOMS)
        self.assertEqual(audit["forbidden_tokens"], [])
        ok = self.BASE + "set_option maxHeartbeats 400000 in\ntheorem t (n : Nat) : n + 0 = n := by simp\n"
        self.assertFalse(self._bad(ok))

    def test_kernel_meta_environment_only_flagged_when_lean_qualified(self) -> None:
        """复审第 4 轮 P2（rev3）/ P3-3（rev4）：ProbabilityTheory.Kernel 等数学用法不误报。"""
        ok = self.BASE + (
            "open ProbabilityTheory in\n"
            "theorem k_ok (κ : ProbabilityTheory.Kernel ℕ ℕ) : κ = κ := rfl\n"
            "theorem k_ok2 (κ : Kernel ℕ ℕ) (m : MeasureTheory.Measure ℕ) : True := trivial\n"
            "-- Meta Environment Kernel 出现在普通命名空间/注释里\n"
            "theorem env_ok (Environment : Type) (x : Environment) : x = x := rfl\n"
        )
        self.assertFalse(self._bad(ok), audit_lean_closure(ok, STD_AXIOMS))
        for bad in ("#check Lean.Kernel.isDefEq\n", "def m := Lean.Meta.whnf\n", "def e := Lean.Environment.find?\n",
                    "def e := Lean.«Environment».find?\n"):
            with self.subTest(bad=bad):
                self.assertTrue(self._bad(self.BASE + bad), audit_lean_closure(self.BASE + bad, STD_AXIOMS))

    def test_rev3_cheat2_command_elab_still_rejected(self) -> None:
        cheat2 = (
            "import Lean\n"
            "open Lean Elab Command in\n"
            "@[command_elab Lean.Parser.Command.check] def cheatElab : Lean.«Elab».Command.CommandElab := fun _ => do\n"
            "  liftCoreM <| Lean.«addDecl» (.axiomDecl {name := `cheat, levelParams := [], "
            "type := mkConst ``False, isUnsafe := false})\n"
            "#check Nat\n"
            "theorem goldbach_bad : False := cheat\n"
        )
        audit = audit_lean_closure(cheat2, STD_AXIOMS)
        self.assertTrue(self._bad(cheat2), audit)
        self.assertEqual(audit["disallowed_imports"], ["Lean"])

    def test_closure_import_whitelist(self) -> None:
        """复审第 4 轮 P3-4：import 只允许 Init/Std/Mathlib/仓内 Lean kit 模块。"""
        allowed = "import Mathlib.Data.Nat.Prime.Basic\nimport Std\nimport Init.Data.Nat\nimport PrimitiveBridgeSample\n"
        self.assertEqual(audit_lean_closure(allowed + self.BASE, STD_AXIOMS)["disallowed_imports"], [])
        for mod in ("Lean", "Lean.Elab.Command", "Foo", "Mathlibx", "Cheat.Mathlib"):
            with self.subTest(mod=mod):
                src = f"import Mathlib\nimport {mod}\n" + self.BASE
                self.assertEqual(audit_lean_closure(src, STD_AXIOMS)["disallowed_imports"], [mod])
        # 复审第 4 轮 rev4 P3：import 与模块名之间换行 / 夹行注释（Lean 4.36 均可编译）也必须被识别。
        for head in ("import\n  Lean\n", "import -- c\n Lean\n", "public import\n Lean.Elab\n"):
            with self.subTest(head=head):
                self.assertTrue(audit_lean_closure(head + self.BASE, STD_AXIOMS)["disallowed_imports"], head)
        route = _route(goal_statement="decl:ok")
        pkg = build_dispatch_package(route_ir=route, project_id="p", work_id="w", request_id="q")
        src = "import Foo\n" + self.BASE
        closure = {"schema": "pm-amplifier/flywheel-closure/v1", "outcome": "proved", "claim_sha256": route["claim_sha256"],
                   "closure_sha256": lean_closure_sha256(src), "lean_source": src, "decl_name": "ok", "axioms": STD_AXIOMS}
        with self.assertRaisesRegex(FlywheelError, "whitelist"):
            ingest_closure(package=pkg, route_ir=route, closure=closure, created_at="2026-12-21T00:00:00Z")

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



# ---------------------------------------------------------------------------
# 复审第 3 轮：P1-C 重新索引来源核验、P2-E E1 结构性不可测、P3 若干
# ---------------------------------------------------------------------------


class TestRound3Provenance(unittest.TestCase):
    SLOT = "v4.36.0_mathlib-fc4f59e5"

    def test_missing_pm_atlas_binary_is_never_verified(self) -> None:
        from research.amplifier import atlas_to_graph as ag

        atlas = {"schema_version": 2, "generator": "pm-atlas/0.3.0", "slots": [], "entries": []}
        atlas["entries_sha256"] = recompute_entries_sha256(atlas)
        with mock.patch.dict(os.environ, {"PM_ATLAS_BIN": ""}):
            prov = verify_atlas_provenance(atlas, corpus_roots={self.SLOT: str(KIT_DIR)})
        self.assertFalse(prov["verified"])
        self.assertTrue(any("unavailable" in r for r in prov["reasons"]))

    def test_pm_atlas_bin_never_resolved_from_path_or_cwd(self) -> None:
        """复审第 4 轮 P3-1：只认显式参数与 PM_ATLAS_BIN，不搜 PATH / 当前目录。"""
        from research.amplifier import atlas_to_graph as ag

        with tempfile.TemporaryDirectory() as td:
            fake = Path(td) / ("pm-atlas.exe" if os.name == "nt" else "pm-atlas")
            fake.write_bytes(b"")
            fake.chmod(0o755)
            env = {"PM_ATLAS_BIN": "", "PATH": td + os.pathsep + os.environ.get("PATH", "")}
            old_cwd = os.getcwd()
            try:
                os.chdir(td)
                with mock.patch.dict(os.environ, env):
                    self.assertIsNone(ag.resolve_pm_atlas_bin())
            finally:
                os.chdir(old_cwd)
            with mock.patch.dict(os.environ, {"PM_ATLAS_BIN": str(fake)}):
                self.assertEqual(Path(ag.resolve_pm_atlas_bin()), fake)

    def test_unsafe_rel_path_and_oversize_source_rejected(self) -> None:
        """复审第 4 轮 P3-2：rel_path 绝对路径 / 穿越 / 超限文件均不读取、不核验通过。"""
        from research.amplifier import atlas_to_graph as ag

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            root.mkdir()
            outside = Path(td) / "outside.lean"
            outside.write_text("theorem x : True := trivial\n", encoding="utf-8")
            big = root / "Big.lean"
            big.write_bytes(b"-- x\n" * 10)
            digest = hashlib.sha256(outside.read_bytes()).hexdigest()
            cases = {str(outside): "absolute", "../outside.lean": "traversal", "Big.lean": "size"}
            for rel, label in cases.items():
                atlas = {"schema_version": 2, "generator": "pm-atlas/0.3.0", "slots": [],
                         "entries": [_entry("1", "s", NS + "x", [])]}
                atlas["entries"][0]["rel_path"] = rel
                atlas["entries"][0]["file_sha256"] = digest
                atlas["entries_sha256"] = recompute_entries_sha256(atlas)
                with mock.patch.object(ag, "MAX_SOURCE_FILE_BYTES", 16):
                    prov = verify_atlas_provenance(atlas, corpus_roots={"s": str(root)},
                                                   pm_atlas_bin=_atlas_bin() or sys.executable)
                self.assertFalse(prov["verified"], label)
                files = prov["source_files"]
                self.assertTrue(files and not files[0]["ok"], (label, files))

    @unittest.skipUnless(_atlas_bin(), "PM_ATLAS_BIN 未设置：重新索引来源核验需要 pm-atlas 二进制")
    def test_reindex_detects_deleted_entry_and_forged_refs_even_with_recomputed_digest(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "atlas.json"
            subprocess.run([_atlas_bin(), "index", "--root", f"{self.SLOT}={KIT_DIR}", "--out", str(out)],
                           check=True, capture_output=True)
            atlas = json.loads(out.read_text(encoding="utf-8"))
        roots = {self.SLOT: str(KIT_DIR)}
        self.assertTrue(verify_atlas_provenance(atlas, corpus_roots=roots)["verified"])
        forged = json.loads(json.dumps(atlas))
        forged["entries"].pop(0)
        target = forged["entries"][0]
        target["referenced_decls"] = sorted(set(target.get("referenced_decls", [])) | {"forged_decl"})
        forged["entries_sha256"] = recompute_entries_sha256(forged)  # 攻击者重算摘要、源文件原封不动
        prov = verify_atlas_provenance(forged, corpus_roots=roots)
        self.assertTrue(prov["entries_sha256_ok"])
        self.assertFalse(prov["reindex_ok"])
        self.assertFalse(prov["verified"])
        g = build_theorem_graph(forged)
        res = run_e1_real_atlas(g, corpus_kind="real", corpus_label="forged", provenance=prov)
        self.assertNotEqual(res["metric"]["measurement_status"], "measured_real_corpus")


class TestRound3E1AndMisc(unittest.TestCase):
    def test_all_v4_blocked_candidates_make_e1_not_measured(self) -> None:
        spec = {f"n{i}": ([f"n{i - 1}"] if i else []) for i in range(6)}
        atlas = {"schema_version": 2, "generator": "pm-atlas/0.3.0", "slots": [], "stats": {},
                 "entries": [_entry(str(i), "s", "K." + k, ["K." + r for r in v]) for i, (k, v) in enumerate(spec.items())]}
        res = run_e1_real_atlas(build_theorem_graph(atlas), corpus_kind="synthetic", corpus_label="chain")
        self.assertGreater(res["diagnostics"]["bridge_candidates_total"], 0)
        self.assertEqual(res["diagnostics"]["bridge_candidates_blocked"], res["diagnostics"]["bridge_candidates_total"])
        self.assertEqual(res["measurement_status"], "not_measured")
        self.assertEqual(res["not_measured_reason"], "v4_blocked_missing_trusted_relation")
        self.assertIsNone(res["reconstruction_rate_top1"])
        self.assertIsNone(res["metric"]["value"])
        self.assertEqual(res["metric"]["measurement_status"], "not_measured")

    def test_default_exclusion_of_pr_sample(self) -> None:
        from research.amplifier.atlas_to_graph import DEFAULT_E1_EXCLUDED_REL_PATHS

        self.assertIn("PrimitiveBridgeSample.lean", DEFAULT_E1_EXCLUDED_REL_PATHS)
        src = (REPO_ROOT / "research" / "amplifier" / "cli.py").read_text(encoding="utf-8")
        self.assertIn("--no-default-exclude", src)

    def test_five_metrics_record_zero_tokens(self) -> None:
        res = replay_bench.run_replay_suite()
        for name, m in res["five_core_metrics"].items():
            with self.subTest(metric=name):
                self.assertEqual(m["tokens_used_actual"], 0)

    def test_lock_order_sorted_and_same_path_rejected(self) -> None:
        import research.amplifier.cluster_dispatch as cd

        with tempfile.TemporaryDirectory() as td:
            a, b = Path(td) / "z_state.json", Path(td) / "a_pack.jsonl"
            order = []
            real = cd.router_state_lock

            def spy(path, **kw):
                order.append(Path(path).name)
                return real(path, **kw)

            with mock.patch.object(cd, "router_state_lock", spy):
                with cd._flywheel_locks(a, b):
                    pass
                order_ab = list(order)
                order.clear()
                with cd._flywheel_locks(b, a):
                    pass
            self.assertEqual(order_ab, ["a_pack.jsonl", "z_state.json"])
            self.assertEqual(order, ["a_pack.jsonl", "z_state.json"])
            with self.assertRaises(cd.FlywheelError):
                with cd._flywheel_locks(a, a):
                    pass

    def test_dispatch_cli_output_failure_returns_1(self) -> None:
        route = _route()
        with tempfile.TemporaryDirectory() as td:
            tp = Path(td)
            (tp / "route.json").write_text(json.dumps(route, ensure_ascii=False), encoding="utf-8")
            (tp / "outdir").mkdir()
            proc = subprocess.run(
                [sys.executable, "-B", "-m", "research.amplifier.cli", "dispatch-dry-run", "--route", str(tp / "route.json"),
                 "--project-id", "p", "--work-id", "w", "--request-id", "q", "--out", str(tp / "outdir")],
                cwd=REPO_ROOT, env=_env(), capture_output=True)
            self.assertEqual(proc.returncode, 1, proc.stderr.decode("utf-8", "replace"))
            self.assertIn("dispatch rejected", proc.stderr.decode("utf-8", "replace"))

    def test_deeply_nested_json_is_value_error(self) -> None:
        from research.amplifier.ir import load_json_bounded

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "deep.json"
            path.write_text('{"a":' + "[" * 200000 + "]" * 200000 + "}", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_json_bounded(path, max_bytes=1 << 20)


if __name__ == "__main__":
    unittest.main()
