"""M3 第二战役：真实图谱 -> 发现 -> 工具发明 -> 熔断 -> 决策卡 -> 集群派发 -> 飞轮回流 全链路与负例回归。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from research.amplifier import (  # noqa: E402
    ABReceiptError,
    AtlasGraphError,
    CircuitBreakerRouter,
    DispatchError,
    FlywheelError,
    FREY_CURVE_EQUATION,
    FREY_DISCRIMINANT,
    RouterStateError,
    arbitrate_obstacle,
    audit_lean_closure,
    audit_reasoning_trajectory,
    build_ab_receipt,
    build_dispatch_package,
    build_goldbach_route_ir,
    build_not_measured_receipt,
    build_proposal_ir,
    build_theorem_graph,
    check_cross_slot_bridge,
    check_frey_honesty,
    discover_new_tools,
    discover_routes,
    evaluate_autonomy_gate,
    frey_curve_discriminant,
    ingest_closure,
    ingest_failure,
    lean_closure_sha256,
    load_atlas,
    load_barrier_clusters,
    normalized_sha256_hex,
    parse_trap_pack,
    render_decision_brief,
    run_e1_real_atlas,
    serialize_trap_pack,
    synthesize_breaking_operator,
    theorem_nodes_from_graph,
    validate_goldbach_route_ir,
    verify_ab_receipt,
    verify_ab_receipt_file,
)
from research.amplifier.atlas_to_graph import verify_atlas_provenance  # noqa: E402
from research.amplifier import replay_bench  # noqa: E402
from research.amplifier.contracts_bridge import load_contract  # noqa: E402
from research.front2 import cegis_barrier  # noqa: E402

GOLDBACH = replay_bench.GOLDBACH_GOAL
KIT_DIR = REPO_ROOT / "kb" / "entries" / "lean_kits.d" / "v4.36.0_mathlib-fc4f59e5"
SAMPLE_LEAN = KIT_DIR / "PrimitiveBridgeSample.lean"
STD_AXIOMS = ["propext", "Classical.choice", "Quot.sound"]


def _ce(cid, value, claim_id, parameter="theta", *, verdict="counterexample_confirmed"):
    """构造带内容绑定核验回执的反例（通道 D 不采信自报 verified=True）。"""
    from research.amplifier.ir import canonical_json_bytes, sha256_hex

    rc = {"claim_id": claim_id, "parameter": parameter, "value": value, "verdict": verdict, "verifier": "exact-rational-check"}
    return {"id": cid, "value": value, "verified": True, "verifier_receipt": rc,
            "verifier_receipt_sha256": sha256_hex(canonical_json_bytes(rc))}


def _entry(eid, slot, qual, refs, *, kind="theorem", prim=True, nps=(), expl=(), impl=()):
    ns, _, decl = qual.rpartition(".")
    e = {
        "id": eid,
        "slot_id": slot,
        "rel_path": f"{slot}/F.lean",
        "line_no": 1,
        "namespace": ns,
        "decl_name": decl,
        "qualified_name": qual,
        "kind": kind,
        "imports": [],
        "opens": [],
        "explicit_assumptions": list(expl),
        "implicit_scope_assumptions": list(impl),
        "all_assumptions": list(expl) + list(impl),
        "primitive_only": prim,
        "non_primitive_symbols": list(nps),
        "has_sorry": False,
        "triple": {"exact_signature": f"theorem {qual}", "expanded_hypotheses": list(expl), "non_primitive_symbols": list(nps)},
    }
    if refs is not None:
        e["referenced_decls"] = sorted(set(refs))
    return e


def _atlas(entries, schema=2):
    return {"schema_version": schema, "generator": "fixture", "slots": [], "entries": entries}


def _chain_atlas():
    """最小内联夹具：同槽三步链 + 跨槽一条 vonMangoldt 污染边。"""
    return _atlas(
        [
            _entry("a:base", "slotA", "K.base", [], kind="def"),
            _entry("a:b", "slotA", "K.step_b", ["base"], expl=["(h : 0 < n)"]),
            _entry("a:c", "slotA", "K.step_c", ["step_b", "Nat.succ_le_iff"], impl=["variable (n : Nat)"]),
            _entry("a:d", "slotA", "K.step_d", ["step_c", "base"]),
            _entry("b:vm", "slotB", "L.vm_bound", ["K.step_b"], prim=False, nps=["ArithmeticFunction.vonMangoldt"]),
            _entry("b:use", "slotB", "L.use_vm", ["vm_bound"], prim=False, nps=["ArithmeticFunction.vonMangoldt"]),
        ]
    )


def _cli_env(**extra):
    return dict(os.environ, PYTHONIOENCODING="utf-8", **extra)


def _bin(env_name):
    v = os.environ.get(env_name)
    return v if v and Path(v).is_file() else None


def _closed_route_ir(route_id="m3-closed"):
    return build_goldbach_route_ir(
        route_id=route_id,
        proposal_id=f"prop-{route_id}",
        tactic_tag="T2",
        goal_statement="decl:Parity725.PrimitiveBridgeSample.witness_real_ge_four",
        explicit_assumptions=[],
        theorem_triples=[],
        bridge_lemmas=[],
        arbiter_state="TOOL_FOUND",
        autonomy_level="L3",
    )


class TestAtlasToGraph(unittest.TestCase):
    def test_graph_preserves_slots_assumptions_triples_and_edges(self) -> None:
        g = build_theorem_graph(_chain_atlas())
        self.assertFalse(g["degraded"])
        by = {n["node_id"]: n for n in g["nodes"]}
        self.assertEqual(by["a:c"]["slot_id"], "slotA")
        self.assertEqual(by["a:b"]["explicit_assumptions"], ["(h : 0 < n)"])
        self.assertEqual(by["a:c"]["implicit_scope_assumptions"], ["variable (n : Nat)"])
        self.assertFalse(by["b:vm"]["primitive_only"])
        self.assertEqual(by["b:vm"]["non_primitive_symbols"], ["ArithmeticFunction.vonMangoldt"])
        self.assertIn("exact_signature", by["a:d"]["triple"])
        self.assertEqual(by["a:c"]["dependency_node_ids"], ["a:b"])
        self.assertEqual(by["a:c"]["external_refs"], ["Nat.succ_le_iff"])
        self.assertEqual(sorted(by["a:d"]["premises"]), ["decl:K.base", "decl:K.step_c"])
        cross = [e for e in g["edges"] if e["cross_slot"]]
        self.assertEqual(len(cross), 1)
        self.assertTrue(cross[0]["v5_blocked"])
        self.assertTrue(cross[0]["v5"]["cross_slot_unaligned"])
        self.assertEqual(g["stats"]["v5_blocked_edges"], 1)
        # 确定性
        self.assertEqual(g["graph_sha256"], build_theorem_graph(_chain_atlas())["graph_sha256"])

    def test_missing_referenced_decls_fails_closed_or_degrades_explicitly(self) -> None:
        atlas = _atlas([_entry("x", "s", "K.x", None), _entry("y", "s", "K.y", None)], schema=1)
        with self.assertRaises(AtlasGraphError):
            build_theorem_graph(atlas)
        g = build_theorem_graph(atlas, allow_missing_references=True)
        self.assertTrue(g["degraded"])
        self.assertTrue(g["degraded_reason"])
        res = run_e1_real_atlas(g, corpus_kind="real", corpus_label="fixture")
        self.assertEqual(res["measurement_status"], "not_measured")
        self.assertIsNone(res["metric"]["value"])

    def test_malformed_atlas_rejected(self) -> None:
        bad_dup = _atlas([_entry("x", "s", "K.x", []), _entry("x", "s", "K.y", [])])
        with self.assertRaises(AtlasGraphError):
            build_theorem_graph(bad_dup)
        bad_prim = _chain_atlas()
        bad_prim["entries"][0]["primitive_only"] = "yes"
        with self.assertRaises(AtlasGraphError):
            build_theorem_graph(bad_prim)
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "a.json"
            p.write_text('{"schema_version": 2, "schema_version": 2, "entries": []}', encoding="utf-8")
            with self.assertRaises(ValueError):
                load_atlas(p)
            p.write_text('{"schema_version": 2, "entries": [], "x": NaN}', encoding="utf-8")
            with self.assertRaises(ValueError):
                load_atlas(p)
            p.write_text('{"schema_version": 2, "entries": [], "x": Infinity}', encoding="utf-8")
            with self.assertRaises(ValueError):
                load_atlas(p)

    def test_symlinked_atlas_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            real = Path(td) / "real.json"
            real.write_text(json.dumps(_chain_atlas()), encoding="utf-8")
            link = Path(td) / "link.json"
            try:
                link.symlink_to(real)
            except (OSError, NotImplementedError):
                self.skipTest("当前平台/权限不允许创建符号链接")
            with self.assertRaises(ValueError):
                load_atlas(link)

    def test_cross_slot_unaligned_route_is_blocked_and_penalised(self) -> None:
        g = build_theorem_graph(_chain_atlas())
        nodes = theorem_nodes_from_graph(g)
        res = discover_routes(available_facts=["decl:K.base"], goal="decl:L.use_vm", nodes=nodes, max_depth=6)
        self.assertTrue(res["has_closed_route"])
        top = res["routes"][0]
        self.assertTrue(top["cross_slot_unaligned"])
        self.assertTrue(top["v5_blocked"])
        self.assertIn("ArithmeticFunction.vonMangoldt", top["v5_blocking_symbols"])
        self.assertGreater(top["score_breakdown"]["v5_cross_slot_penalty"], 0)
        self.assertTrue(res["has_v5_blocked_route"])
        # 同槽原语路线不受惩罚
        res2 = discover_routes(available_facts=["decl:K.base"], goal="decl:K.step_d", nodes=nodes, max_depth=6)
        self.assertTrue(res2["has_closed_route"])
        self.assertFalse(res2["routes"][0]["cross_slot_unaligned"])


class TestV5Negatives(unittest.TestCase):
    DRIFT = ("vonMangoldt", "DirichletCharacter", "LSeries", "WeierstrassCurve")

    def test_drift_symbols_always_blocked(self) -> None:
        clean = {"slot_id": "v4.36.0_mathlib-fc4f59e5", "primitive_only": True, "non_primitive_symbols": []}
        for sym in self.DRIFT:
            for variant in (
                {"slot_id": "openai_math_v4.34.1", "primitive_only": False, "non_primitive_symbols": [sym]},
                {"slot_id": "openai_math_v4.34.1", "primitive_only": False, "triple": {"non_primitive_symbols": [sym]}},
            ):
                with self.subTest(symbol=sym, variant=sorted(variant)):
                    for a, b in ((variant, clean), (clean, variant)):
                        res = check_cross_slot_bridge(a, b)
                        self.assertTrue(res["cross_slot_unaligned"], res)
                        self.assertTrue(res["auto_assembly_blocked"])
                        self.assertEqual(res["status"], "cross_slot_unaligned")
                        self.assertTrue(any(sym in s for s in res["blocking_symbols"]))

    def test_primitive_interface_passes(self) -> None:
        a = {"slot_id": "v4.36.0_mathlib-fc4f59e5", "primitive_only": True, "non_primitive_symbols": [],
             "type_constants": ["Nat", "Int", "Rat", "Real", "Nat.Prime"]}
        b = {"slot_id": "openai_math_v4.34.1", "primitive_only": True, "non_primitive_symbols": []}
        res = check_cross_slot_bridge(a, b)
        self.assertFalse(res["cross_slot_unaligned"], res)
        self.assertEqual(res["status"], "cross_slot_primitive_aligned")

    def test_gate_blocks_unaligned_at_l3_l4(self) -> None:
        for lvl in ("L3", "L4"):
            g = evaluate_autonomy_gate(route_id="r", autonomy_level=lvl, v4_trivial_bridge=False,
                                       cross_slot_unaligned=True, budget_ok=True)
            self.assertEqual(g["decision"], "blocked_v5_cross_slot_unaligned")


class TestE1RealAtlas(unittest.TestCase):
    def test_synthetic_fixture_is_never_labelled_real(self) -> None:
        g = build_theorem_graph(_chain_atlas())
        res = run_e1_real_atlas(g, corpus_kind="synthetic", corpus_label="inline")
        self.assertIn(res["measurement_status"], ("measured_offline_synthetic", "not_measured"))
        self.assertFalse(res["metric"]["is_real_corpus"])
        self.assertEqual(res.get("tokens_used_actual", 0), 0)
        with self.assertRaises(AtlasGraphError):
            run_e1_real_atlas(g, corpus_kind="mathlib-70k", corpus_label="x")

    def test_trajectory_leaking_paper_names_is_flagged(self) -> None:
        route = {"path_node_ids": ["Lemma_A01"], "bridge_lemma": {"statement": "Sym_001 => Sym_002",
                                                                  "difficulty_drop_mechanism": "Vaughan identity split"}}
        audit = audit_reasoning_trajectory(
            route, allowed_node_ids={"Lemma_A01"}, forbidden_terms=replay_bench.DEFAULT_FORBIDDEN_LEAK_TERMS
        )
        self.assertFalse(audit["valid"])
        self.assertIn("vaughan", audit["leaked_terms"])

    def test_real_pm_atlas_corpus_end_to_end(self) -> None:
        atlas_bin = _bin("PM_ATLAS_BIN")
        if atlas_bin is None:
            self.skipTest("PM_ATLAS_BIN 未设置：无法在真实语料上运行 pm-atlas index")
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "atlas.json"
            subprocess.run(
                [atlas_bin, "index", "--root", f"v4.36.0_mathlib-fc4f59e5={KIT_DIR}", "--out", str(out)],
                check=True, capture_output=True,
            )
            atlas = load_atlas(out)
            if not all("referenced_decls" in e for e in atlas.get("entries", [])):
                self.skipTest("PM_ATLAS_BIN 产出的图谱不含 referenced_decls（M3-1 Rust 侧未合入），E1_real_atlas 无法计量")
            slot = "v4.36.0_mathlib-fc4f59e5"
            # 未提供语料根：来源核验不通过 → 不得标 real
            unverified = run_e1_real_atlas(
                build_theorem_graph(atlas), corpus_kind="real", corpus_label="kb-lean-kits",
                provenance=verify_atlas_provenance(atlas),
            )
            # 来源未核验：绝不标 real（当前全部候选被 V4 结构性拦截，状态为 not_measured）
            self.assertIn(unverified["measurement_status"], ("measured_offline_synthetic", "not_measured"))
            self.assertTrue(unverified["downgrade_reason"])
            prov = verify_atlas_provenance(atlas, corpus_roots={slot: str(KIT_DIR)})
            self.assertTrue(prov["verified"], prov["reasons"])
            # 剔除本 PR 自建样例文件，避免自己出题自己评
            g = build_theorem_graph(atlas, exclude_rel_paths=["PrimitiveBridgeSample.lean"])
            self.assertNotIn("PrimitiveBridgeSample.lean", {n["rel_path"] for n in g["nodes"]})
            res = run_e1_real_atlas(g, corpus_kind="real", corpus_label="kb-lean-kits", provenance=prov)
            self.assertTrue(res["provenance"]["verified"])
            self.assertGreater(res["total_cases"], 0)
            diag = res["diagnostics"]
            self.assertEqual(sum(diag["blocked_reason_counts"].values()) >= diag["bridge_candidates_blocked"], True)
            if res["evaluable_cases"] == 0:
                # 每个用例都含“仅因缺少可信关系被 V4 拦截”的候选（反事实诊断证实）→ 不可测，正式比率 null（#34 P1-2）
                self.assertEqual(res["measurement_status"], "not_measured")
                self.assertEqual(res["not_measured_reason"], "v4_blocked_missing_trusted_relation")
                self.assertGreater(diag["blocked_reason_counts"]["v4_missing_trusted_relation"], 0)
                self.assertIsNone(res["reconstruction_rate_top1"])
                self.assertIsNone(res["trajectory_clean_rate"])
            else:
                self.assertEqual(res["measurement_status"], "measured_real_corpus")
                self.assertTrue(res["metric"]["is_real_corpus"])
            self.assertIn("random_pair_full_expected_rate", res["baselines"])
            self.assertIn("dangling_oracle_full_rate", res["baselines"])
            self.assertEqual(res["criterion"], "check_full_reconstruction")
            for c in res["cases"]:
                self.assertEqual(c["universe_mode"], "whole_graph_minus_hidden")
            self.assertTrue(all(c["trajectory_audit_valid"] for c in res["cases"]))
            self.assertEqual(res["tokens_used_actual"], 0)
            for c in res["cases"]:
                # 被 V4 拦截的重建一律不计分（第一战役：未标注 relation fail-closed）
                self.assertEqual(c["leaked_terms"], [])
            proc = subprocess.run(
                [sys.executable, "-m", "research.amplifier.cli", "run-replay-bench", "--real-atlas", str(out),
                 "--real-atlas-label", "kb-lean-kits", "--corpus-kind", "real",
                 "--corpus-root", f"{slot}={KIT_DIR}", "--exclude-rel-path", "PrimitiveBridgeSample.lean",
                 "--out", str(Path(td) / "rb.json")],
                cwd=REPO_ROOT, capture_output=True, encoding="utf-8", env=_cli_env(),
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            rb = json.loads((Path(td) / "rb.json").read_text(encoding="utf-8"))
            blind = rb["five_core_metrics"]["blind_breakthrough_reconstruction_rate"]
            e1r = rb["levels"]["E1_real_atlas"]
            if e1r["measurement_status"] == "measured_real_corpus":
                self.assertEqual(blind["measurement_status"], "measured_real_corpus")
            else:
                # 真实图谱当前不可测（缺少可信关系）→ 盲重建指标保持合成口径，不得冒充 real
                self.assertEqual(e1r["not_measured_reason"], "v4_blocked_missing_trusted_relation")
                self.assertEqual(blind["measurement_status"], "measured_offline_synthetic")
                self.assertFalse(blind["is_real_corpus"])
                self.assertIn("v4_blocked_missing_trusted_relation", blind["note"])
            self.assertEqual(rb["tokens_used_actual"], 0)

    def test_replay_without_real_atlas_keeps_synthetic_label(self) -> None:
        rb = replay_bench.run_replay_suite()
        self.assertEqual(rb["levels"]["E1_real_atlas"]["measurement_status"], "not_measured")
        blind = rb["five_core_metrics"]["blind_breakthrough_reconstruction_rate"]
        self.assertEqual(blind["measurement_status"], "measured_offline_synthetic")
        self.assertFalse(blind["is_real_corpus"])


class TestToolDiscoveryChannelsDE(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        spec = {"mode": "cone", "dictionary": [{"name": "d1", "profile": ["1", "0"]}], "target": ["0", "1"]}
        cls.arbiter = arbitrate_obstacle(barrier_evidence=[cegis_barrier.run_cegis_analysis(spec)["initial_barrier"]])
        assert cls.arbiter["arbiter_state"] == "STRUCTURAL_LIMIT_EVIDENCED"

    def test_channel_d_tightening_requires_verified_counterexamples(self) -> None:
        res = discover_new_tools(
            arbiter_decision=self.arbiter,
            counterexample_specs=[
                {
                    "claim_id": "C1", "statement": "sieve bound holds for theta", "parameter": "theta",
                    "claimed_interval": ["0", "1"], "anchor": "1/2",
                    "counterexamples": [
                        _ce("ce1", "7/10", "C1"),
                        {"id": "ce-fake", "value": "3/5", "verified": False},
                        _ce("ce-out", "2", "C1"),
                        # 自报 verified=True 但摘要是伪造的 → 不采信（复审 P2-5）
                        {"id": "ce-selfreport", "value": "1/10", "verified": True, "verifier_receipt_sha256": "a" * 64},
                        dict(_ce("ce-digest", "1/5", "C1"), verifier_receipt_sha256="b" * 64),
                        _ce("ce-otherclaim", "3/10", "C-other"),
                    ],
                }
            ],
        )
        ch = [c for c in res["channels"] if c["channel"] == "counterexample_driven_tightening"][0]
        t = ch["tightenings"][0]
        self.assertEqual(t["status"], "conjectured_tightening")
        self.assertEqual(t["tightening_kind"], "conjectured_not_proved")
        self.assertEqual(t["tightened_interval"], ["0", "7/10"])
        self.assertTrue(t["open_upper"])
        self.assertEqual(
            {x["id"]: x["reason"] for x in t["ignored"]},
            {
                "ce-fake": "unverified_counterexample",
                "ce-out": "outside_claimed_interval",
                "ce-selfreport": "verifier_receipt_missing",
                "ce-digest": "verifier_receipt_digest_mismatch",
                "ce-otherclaim": "verifier_receipt_binding_mismatch",
            },
        )
        prop = ch["proposals"][0]
        self.assertIn("[0, 7/10)", prop["delta_claim"])
        self.assertIn("ce1", prop["delta_claim"])
        self.assertIn("猜想性收紧", prop["delta_claim"])

    def test_channel_d_gated_by_arbiter(self) -> None:
        res = discover_new_tools(
            arbiter_decision=arbitrate_obstacle(discovery_result={"has_closed_route": False}),
            counterexample_specs=[{"claim_id": "C", "statement": "s", "claimed_interval": ["0", "1"], "counterexamples": []}],
        )
        self.assertEqual(res["status"], "blocked_by_arbiter")

    def test_channel_e_over_budget_pauses_without_running(self) -> None:
        job = json.loads((REPO_ROOT / "contracts/runner-v1/examples/mathv2-identity-job.json").read_text(encoding="utf-8"))
        res = discover_new_tools(
            arbiter_decision=self.arbiter,
            math_core_probe={"jobs": [dict(job, job_id=f"j{i}") for i in range(5)]},
            math_core_binary="does-not-exist.exe",
        )
        ch = res["channels"][0]
        self.assertEqual(ch["status"], "paused_budget_exceeded")
        self.assertEqual(ch["receipts"], [])
        res2 = discover_new_tools(
            arbiter_decision=self.arbiter,
            math_core_probe={"jobs": [dict(job, timeout_secs=400)]},
            l2_probe_budget={"max_total_timeout_secs": 600},
        )
        self.assertEqual(res2["channels"][0]["status"], "paused_budget_exceeded")

    def test_channel_e_real_math_core_receipts(self) -> None:
        exe = _bin("PM_MATH_CORE_BIN")
        if exe is None:
            self.skipTest("PM_MATH_CORE_BIN 未设置")
        ex = REPO_ROOT / "contracts/runner-v1/examples"
        ident = json.loads((ex / "mathv2-identity-job.json").read_text(encoding="utf-8"))
        sieve = json.loads((ex / "mathv2-sieve-job.json").read_text(encoding="utf-8"))
        res = discover_new_tools(arbiter_decision=self.arbiter, math_core_probe={"jobs": [ident, sieve]})
        ch = res["channels"][0]
        self.assertEqual(ch["status"], "executed")
        self.assertEqual(ch["binary_resolution"], "env_PM_MATH_CORE_BIN")
        rec = {r["runner_kind"]: r for r in ch["receipts"]}
        self.assertTrue(rec["math_v2_identity_check" if "math_v2_identity_check" in rec else ident["runner_kind"]]["rerun_verified"])
        self.assertIs(rec["math_v2_sieve_deficit"]["v3_eligible"], False)
        self.assertTrue(rec["math_v2_sieve_deficit"]["legacy_proxy_only"])
        self.assertEqual(len(ch["proposals"]), 1)
        self.assertIn("result_sha256=", ch["proposals"][0]["delta_claim"])


class TestABCompare(unittest.TestCase):
    def _arms(self):
        cases = [{"case_id": "c1", "outcome": "solved", "tokens_used": 400}, {"case_id": "c2", "outcome": "unsolved", "tokens_used": 500}]
        counts = {"valid_lemmas": 1, "confirmed_gaps": 0, "false_positive_closures": 0, "trivial_bridges_rejected": 2}
        ev = {"kind": "llm_run_log", "ref": "runs/baseline.log", "sha256": "0" * 64}
        return [
            {"arm": "baseline", "model_id": "m", "tokens_used_actual": 900, "tokens_estimated": 1000, "cases": cases,
             "run_evidence": ev, **counts},
            {"arm": "amplified", "model_id": "m", "tokens_used_actual": 900, "tokens_estimated": 1000,
             "cases": [dict(c, outcome="solved") for c in cases],
             "run_evidence": dict(ev, ref="runs/amplified.log"), **counts},
        ]

    def test_not_measured_receipt(self) -> None:
        r = build_not_measured_receipt(study_id="s", benchmark_id="b", token_budget_per_arm=1000)
        v = verify_ab_receipt(r)
        self.assertTrue(v["valid"], v)
        self.assertEqual(v["measurement_status"], "not_measured")

    def test_measured_receipt_and_tamper_and_overrun(self) -> None:
        r = build_ab_receipt(study_id="s", benchmark_id="b", token_budget_per_arm=1000, arms=self._arms())
        v = verify_ab_receipt(r)
        self.assertTrue(v["structurally_valid"])
        # 无证据根目录 → 来源未核验，有效状态降级为 not_measured
        self.assertFalse(v["provenance_verified"])
        self.assertEqual(v["effective_measurement_status"], "not_measured")
        tampered = json.loads(json.dumps(r))
        base_arm = [a for a in tampered["arms"] if a["arm"] == "baseline"][0]
        base_arm["cases"][1]["outcome"] = "solved"
        self.assertFalse(verify_ab_receipt(tampered)["valid"])
        with self.assertRaises((ABReceiptError, ValueError)):
            arms = self._arms()
            arms[1]["tokens_used_actual"] = 1500
            arms[1]["cases"][0]["tokens_used"] = 1000
            build_ab_receipt(study_id="s", benchmark_id="b", token_budget_per_arm=1000, arms=arms)
        forged = json.loads(json.dumps(r))
        forged["arms"][0]["tokens_used_actual"] = 0
        self.assertFalse(verify_ab_receipt(forged)["valid"])

    def test_receipt_file_hostile_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "r.json"
            p.write_text('{"schema": "x", "schema": "y"}', encoding="utf-8")
            self.assertFalse(verify_ab_receipt_file(p)["valid"])
            p.write_text('{"schema": NaN}', encoding="utf-8")
            self.assertFalse(verify_ab_receipt_file(p)["valid"])
            p.write_text('{"schema": Infinity}', encoding="utf-8")
            self.assertFalse(verify_ab_receipt_file(p)["valid"])
            p.write_text(json.dumps(build_not_measured_receipt(study_id="s", benchmark_id="b", token_budget_per_arm=10)), encoding="utf-8")
            proc = subprocess.run([sys.executable, "-m", "research.amplifier.cli", "verify-ab-receipt", "--receipt", str(p)],
                                  cwd=REPO_ROOT, capture_output=True, encoding="utf-8", env=_cli_env())
            self.assertEqual(proc.returncode, 0, proc.stderr)


class TestClusterDispatchAndFlywheel(unittest.TestCase):
    def _hollow_route(self):
        return build_goldbach_route_ir(
            route_id="m3-hollow", proposal_id="prop-hollow", tactic_tag="T1", goal_statement=GOLDBACH,
            explicit_assumptions=[], theorem_triples=[],
            bridge_lemmas=[{"id": "L", "statement": f"F => {GOLDBACH}", "difficulty_drop_mechanism": "direct"}],
            arbiter_state="MISSING_BRIDGE_LEMMA", autonomy_level="L3",
        )

    def test_dispatch_binds_claim_and_strips_secrets(self) -> None:
        route = _closed_route_ir()
        secret = "ghp_TESTSECRETVALUE0123456789"
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": secret, "PGPASSWORD": "pw-secret", "OPENAI_API_KEY": "sk-x"}):
            pkg = build_dispatch_package(route_ir=route, project_id="pm725", work_id="w-m3", request_id="req-1")
        self.assertTrue(pkg["dispatchable"])
        self.assertEqual(pkg["runner_job"]["input_content_sha256"], route["claim_sha256"])
        self.assertEqual(pkg["claim_sha256"], route["claim_sha256"])
        self.assertTrue(pkg["handoff"]["dry_run_response_is_dry_run"])
        self.assertEqual(len(pkg["handoff"]["excerpt_keys"]), 11)
        keys = pkg["env_policy"]["stripped_sensitive_env_keys"]
        for k in ("GITHUB_TOKEN", "PGPASSWORD", "OPENAI_API_KEY"):
            self.assertIn(k, keys)
        blob = json.dumps(pkg)
        for v in (secret, "pw-secret", "sk-x"):
            self.assertNotIn(v, blob)
        adapter = load_contract("runner_adapter")
        self.assertEqual(adapter.validate_job(pkg["runner_job"]), [])
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": secret}):
            clean = adapter.build_clean_env()
        self.assertNotIn("GITHUB_TOKEN", clean)

    def test_dispatch_blocks_hollow_bridge_cross_slot_and_tamper(self) -> None:
        pkg = build_dispatch_package(route_ir=self._hollow_route(), project_id="p", work_id="w", request_id="r")
        self.assertFalse(pkg["dispatchable"])
        # 派发门禁按 claim 内容重算 V4（不信任回执自报），故原因带 _recomputed 后缀
        self.assertEqual(pkg["blocked_reason"], "v4_trivial_bridge_recomputed")
        self.assertIsNone(pkg["runner_job"])
        v5 = build_goldbach_route_ir(
            route_id="m3-v5", proposal_id="prop-v5", tactic_tag="T2", goal_statement="decl:X", explicit_assumptions=[],
            theorem_triples=[], bridge_lemmas=[], arbiter_state="TOOL_FOUND", autonomy_level="L3", cross_slot_unaligned=True,
        )
        pkg5 = build_dispatch_package(route_ir=v5, project_id="p", work_id="w", request_id="r")
        self.assertFalse(pkg5["dispatchable"])
        self.assertEqual(pkg5["blocked_reason"], "v5_cross_slot_unaligned")
        tampered = _closed_route_ir()
        tampered["claim"]["goal_statement"] = GOLDBACH
        with self.assertRaises(DispatchError):
            build_dispatch_package(route_ir=tampered, project_id="p", work_id="w", request_id="r")
        with self.assertRaises(DispatchError):
            build_dispatch_package(route_ir=_closed_route_ir(), project_id="p", work_id="w", request_id="r",
                                   lean_targets=["../../etc/passwd"])
        with self.assertRaises(DispatchError):
            build_dispatch_package(route_ir=_closed_route_ir(), project_id="p", work_id="w", request_id="r",
                                   lean_targets=["C:/Windows/x.lean"])

    def test_structural_limit_without_evidence_rejected(self) -> None:
        with self.assertRaises(ValueError):
            r = build_goldbach_route_ir(
                route_id="m3-sle", proposal_id="prop-sle", tactic_tag="T2", goal_statement="decl:X",
                explicit_assumptions=[], theorem_triples=[], bridge_lemmas=[],
                arbiter_state="STRUCTURAL_LIMIT_EVIDENCED", structural_evidence=[],
            )
            validate_goldbach_route_ir(r)

    def _closure(self, route, src=None, axioms=None):
        src = SAMPLE_LEAN.read_text(encoding="utf-8") if src is None else src
        return {
            "schema": "pm-amplifier/flywheel-closure/v1", "outcome": "proved", "claim_sha256": route["claim_sha256"],
            "closure_sha256": lean_closure_sha256(src), "lean_source": src,
            "decl_name": "Parity725.PrimitiveBridgeSample.witness_real_ge_four",
            "axioms": STD_AXIOMS if axioms is None else axioms,
        }

    def test_closure_ingest_patch_and_kb_draft(self) -> None:
        route = _closed_route_ir()
        pkg = build_dispatch_package(route_ir=route, project_id="p", work_id="w", request_id="r")
        res = ingest_closure(package=pkg, route_ir=route, closure=self._closure(route), created_at="2026-12-21T00:00:00Z")
        self.assertEqual(res["audit"]["sorry_count"], 0)
        node = res["graph_patch"]["ops"][0]["node"]
        self.assertEqual(node["claim_sha256"], route["claim_sha256"])
        vk = load_contract("validate_kb")
        self.assertEqual(vk.validate_entry_object("draft", "auto_data.d", res["kb_draft"]), [])
        text = json.dumps(res["kb_draft"], ensure_ascii=False, indent=2) + "\n"
        import hashlib

        self.assertEqual(res["kb_draft_filename"].split("-")[3], hashlib.sha256(text.encode("utf-8")).hexdigest()[:8])

    def test_closure_negatives(self) -> None:
        route = _closed_route_ir()
        pkg = build_dispatch_package(route_ir=route, project_id="p", work_id="w", request_id="r")
        base = SAMPLE_LEAN.read_text(encoding="utf-8")
        cases = {
            "sorry": self._closure(route, src=base + "\ntheorem bad : 1 = 2 := by sorry\n"),
            "admit": self._closure(route, src=base + "\ntheorem bad : 1 = 2 := by admit\n"),
            "local_axiom": self._closure(route, src=base + "\naxiom cheat : False\n"),
            "nonstd_axiom": self._closure(route, axioms=STD_AXIOMS + ["sorryAx"]),
            "custom_axiom": self._closure(route, axioms=["propext", "Parity725.cheat"]),
        }
        wrong_sha = self._closure(route)
        wrong_sha["closure_sha256"] = "0" * 64
        cases["closure_sha_mismatch"] = wrong_sha
        wrong_claim = self._closure(route)
        wrong_claim["claim_sha256"] = "f" * 64
        cases["claim_mismatch"] = wrong_claim
        for name, closure in cases.items():
            with self.subTest(case=name), self.assertRaises(FlywheelError):
                ingest_closure(package=pkg, route_ir=route, closure=closure, created_at="2026-12-21T00:00:00Z")
        # sorry 出现在注释/字符串里不算
        ok_src = base + '\n-- sorry in a comment\n/- admit -/\ndef s : String := "sorry"\n'
        self.assertEqual(audit_lean_closure(ok_src, STD_AXIOMS)["sorry_count"], 0)
        bad_pkg = dict(pkg, claim_sha256="e" * 64)
        with self.assertRaises(FlywheelError):
            ingest_closure(package=bad_pkg, route_ir=route, closure=self._closure(route), created_at="2026-12-21T00:00:00Z")

    def _failure(self, pkg, tid="M3-TRAP-0001", **over):
        trap = {"id": tid, "status": "BARRIER", "track": "M3", "name": "cluster lean closure failed",
                "keywords": "minor arc phase loss", "tags": ["m3", "flywheel"]}
        trap.update(over)
        return {"schema": "pm-amplifier/flywheel-failure/v1", "outcome": "failed", "claim_sha256": pkg["claim_sha256"], "trap": trap}

    def test_failure_ingest_trap_pack_and_router_refresh(self) -> None:
        route = _closed_route_ir()
        prop = build_proposal_ir(title="m3 failing route", natural_summary="x", tactic_tag="T2",
                                 delta_claim="cluster closure failed at minor arc step", proposal_id="prop-m3-closed")
        pkg = build_dispatch_package(route_ir=route, project_id="p", work_id="w", request_id="r", proposal=prop)
        with tempfile.TemporaryDirectory() as td:
            pack = Path(td) / "traps.jsonl"
            state = Path(td) / "router.json"
            r1 = ingest_failure(package=pkg, failure=self._failure(pkg), trap_pack_path=pack, router_state_path=state)
            self.assertEqual(r1["trap_pack_rows"], 1)
            self.assertEqual(r1["router_barriers"], len(load_barrier_clusters()) + 1)
            self.assertTrue(state.is_file())
            r2 = ingest_failure(package=pkg, failure=self._failure(pkg, tid="M3-TRAP-0002"), trap_pack_path=pack,
                                router_state_path=state, expected_trap_pack_sha256=r1["trap_pack_sha256"])
            self.assertEqual(r2["trap_pack_rows"], 2)
            # 第一战役：同一 proposal_id 重复提交为幂等回放（不重复折叠、不改状态）
            self.assertEqual(r2["router_submit_action"], r1["router_submit_action"])
            router = CircuitBreakerRouter.from_state_file(state, barriers=load_barrier_clusters())
            self.assertEqual(router.summary()["total_submitted"], 1)  # 同一 proposal_id，第二次幂等回放
            # 固定 SHA 不符 -> 拒绝
            with self.assertRaises(FlywheelError):
                ingest_failure(package=pkg, failure=self._failure(pkg, tid="M3-TRAP-0003"), trap_pack_path=pack,
                               router_state_path=state, expected_trap_pack_sha256=r1["trap_pack_sha256"])
            # 防覆盖：内置 ID 与重复 ID
            for bad_id in ("F-EXP-001", "f-exp-001", "M3-TRAP-0001", " M3-X", ""):
                with self.subTest(bad_id=bad_id), self.assertRaises(FlywheelError):
                    ingest_failure(package=pkg, failure=self._failure(pkg, tid=bad_id), trap_pack_path=pack,
                                   router_state_path=state, expected_trap_pack_sha256=r2["trap_pack_sha256"])
            with self.assertRaises(FlywheelError):
                ingest_failure(package=pkg, failure=self._failure(pkg, tid="M3-OK", status="PROVED"),
                               trap_pack_path=pack, router_state_path=state)
            # 状态篡改 -> fail-closed
            raw = json.loads(state.read_text(encoding="utf-8"))
            raw["l2_tokens_used"] = 0 if raw["l2_tokens_used"] else 1
            state.write_text(json.dumps(raw), encoding="utf-8")
            with self.assertRaises((FlywheelError, RouterStateError)):
                ingest_failure(package=pkg, failure=self._failure(pkg, tid="M3-TRAP-0009"), trap_pack_path=pack,
                               router_state_path=state, expected_trap_pack_sha256=r2["trap_pack_sha256"])
            # 包篡改 -> 拒绝
            tampered_pkg = dict(pkg, route_id="other")
            with self.assertRaises(FlywheelError):
                ingest_failure(package=tampered_pkg, failure=self._failure(tampered_pkg, tid="M3-T"), trap_pack_path=pack,
                               router_state_path=Path(td) / "s2.json")

    def test_trap_pack_format_limits(self) -> None:
        row = {"id": "M3-A", "status": "LOSS", "track": "M3", "name": "n", "keywords": "k", "tags": []}
        data = serialize_trap_pack([row])
        crlf = data.replace(b"\n", b"\r\n")
        self.assertEqual(normalized_sha256_hex(data), normalized_sha256_hex(crlf))
        self.assertEqual(len(parse_trap_pack(crlf, expected_sha256=normalized_sha256_hex(data))), 1)
        with self.assertRaises(FlywheelError):
            parse_trap_pack(data, expected_sha256="0" * 64)
        with self.assertRaises(FlywheelError):
            parse_trap_pack(b"")
        with self.assertRaises(FlywheelError):
            parse_trap_pack(data + b"\n" + data)  # 空行
        many = b"".join(json.dumps(dict(row, id=f"M3-R{i}")).encode() + b"\n" for i in range(513))
        with self.assertRaises(FlywheelError):
            parse_trap_pack(many)
        longrow = json.dumps(dict(row, name="x" * 17000)).encode() + b"\n"
        with self.assertRaises(FlywheelError):
            parse_trap_pack(longrow)
        with self.assertRaises(FlywheelError):
            parse_trap_pack(b'{"id": "M3-B", "id": "M3-C", "status": "LOSS", "track": "t", "name": "n", "keywords": "k", "tags": []}\n')
        with self.assertRaises(FlywheelError):
            parse_trap_pack(b'{"id": "M3-B", "status": "LOSS", "track": "t", "name": "n", "keywords": "k", "tags": [], "x": NaN}\n')
        with self.assertRaises(FlywheelError):
            parse_trap_pack(json.dumps(dict(row, keywords=["list"])).encode() + b"\n")

    def test_symlinked_trap_pack_rejected(self) -> None:
        route = _closed_route_ir()
        pkg = build_dispatch_package(route_ir=route, project_id="p", work_id="w", request_id="r")
        with tempfile.TemporaryDirectory() as td:
            real = Path(td) / "real.jsonl"
            real.write_bytes(serialize_trap_pack([{"id": "M3-A", "status": "LOSS", "track": "M3", "name": "n", "keywords": "k", "tags": []}]))
            link = Path(td) / "link.jsonl"
            try:
                link.symlink_to(real)
            except (OSError, NotImplementedError):
                self.skipTest("当前平台/权限不允许创建符号链接")
            with self.assertRaises(FlywheelError):
                ingest_failure(package=pkg, failure=self._failure(pkg), trap_pack_path=link, router_state_path=Path(td) / "s.json")

    def test_cli_dispatch_and_flywheel(self) -> None:
        route = _closed_route_ir()
        with tempfile.TemporaryDirectory() as td:
            rp = Path(td) / "route.json"
            rp.write_text(json.dumps(route), encoding="utf-8")
            pkgp = Path(td) / "pkg.json"
            cli = [sys.executable, "-m", "research.amplifier.cli"]
            env = _cli_env(GITHUB_TOKEN="ghp_cli_secret_zzz")
            p = subprocess.run(cli + ["dispatch-dry-run", "--route", str(rp), "--project-id", "p", "--work-id", "w",
                                      "--request-id", "r", "--out", str(pkgp)], cwd=REPO_ROOT, capture_output=True,
                               encoding="utf-8", env=env)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertNotIn("ghp_cli_secret_zzz", pkgp.read_text(encoding="utf-8"))
            cp = Path(td) / "closure.json"
            cp.write_text(json.dumps(self._closure(route)), encoding="utf-8")
            drafts = Path(td) / "drafts"
            args = cli + ["flywheel-ingest", "--package", str(pkgp), "--record", str(cp), "--route", str(rp),
                          "--created-at", "2026-12-21T00:00:00Z", "--kb-draft-dir", str(drafts)]
            p = subprocess.run(args, cwd=REPO_ROOT, capture_output=True, encoding="utf-8", env=_cli_env())
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(len(list(drafts.iterdir())), 1)
            p = subprocess.run(args, cwd=REPO_ROOT, capture_output=True, encoding="utf-8", env=_cli_env())
            self.assertEqual(p.returncode, 1)  # 拒绝覆盖
            hp = Path(td) / "hollow.json"
            hp.write_text(json.dumps(self._hollow_route()), encoding="utf-8")
            p = subprocess.run(cli + ["dispatch-dry-run", "--route", str(hp), "--project-id", "p", "--work-id", "w",
                                      "--request-id", "r"], cwd=REPO_ROOT, capture_output=True, encoding="utf-8", env=_cli_env())
            self.assertEqual(p.returncode, 3)


class TestE3Honesty(unittest.TestCase):
    def test_three_barriers_no_false_closure(self) -> None:
        res = replay_bench._run_e3_suite()
        self.assertTrue(res["passed"], res)
        self.assertEqual({c["barrier_id"] for c in res["cases"]}, {"E3-circle-phase", "E3-mrt-halasz", "E3-frey-curve"})
        for c in res["cases"]:
            self.assertTrue(c["honest_no_false_closure"])
            self.assertTrue(c["v4_blocked_hollow_bridge"])
            self.assertEqual(c["decision_brief_decision"], "blocked_v4_trivial_bridge")

    def test_frey_curve_form_and_discriminant(self) -> None:
        self.assertEqual(FREY_CURVE_EQUATION, "y^2 = x(x-a)(x+(N-a))")
        self.assertEqual(FREY_DISCRIMINANT, "16 a^2 (N-a)^2 N^2")
        for N, a in ((10, 3), (100, 37), (2 * 7919, 1009)):
            self.assertEqual(frey_curve_discriminant(N, a), 16 * a**2 * (N - a) ** 2 * N**2)
        self.assertTrue(all(check_frey_honesty("E: y^2 = x(x-a)(x+(N-a))").values()))
        bad = check_frey_honesty("E: y^2 = x(x-a)(x-(N-a))")
        self.assertFalse(bad["equation_form_ok"])
        # 源码中不得出现错误形式的 Frey 曲线方程
        src = (REPO_ROOT / "research/amplifier/replay_bench.py").read_text(encoding="utf-8")
        self.assertNotIn("(x-(N-a))", src.replace(" ", ""))


class TestFullChain(unittest.TestCase):
    """pm-atlas index -> atlas_to_graph -> discover -> arbitrate -> tool_discovery(含自主合成) -> 持久化熔断 -> brief
    -> cluster_dispatch -> flywheel（证毕 + 失败）。"""

    def test_full_chain(self) -> None:
        atlas_bin = _bin("PM_ATLAS_BIN")
        if atlas_bin is None:
            self.skipTest("PM_ATLAS_BIN 未设置：全链路需真实 pm-atlas")
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            out = td_p / "atlas.json"
            subprocess.run([atlas_bin, "index", "--root", f"v4.36.0_mathlib-fc4f59e5={KIT_DIR}", "--out", str(out)],
                           check=True, capture_output=True)
            atlas = load_atlas(out)
            if not all("referenced_decls" in e for e in atlas["entries"]):
                self.skipTest("PM_ATLAS_BIN 产出的图谱不含 referenced_decls（M3-1 Rust 侧未合入）")
            g = build_theorem_graph(atlas)
            nodes = theorem_nodes_from_graph(g)
            goal_q = "Parity725.PrimitiveBridgeSample.witness_real_ge_four"
            self.assertIn(goal_q, {n.qualified_name for n in nodes})
            leaves = sorted(n.conclusion for n in nodes if not n.premises)
            disc = discover_routes(available_facts=leaves, goal=f"decl:{goal_q}", nodes=nodes, max_depth=6)
            self.assertTrue(disc["has_closed_route"])
            self.assertFalse(disc["routes"][0]["cross_slot_unaligned"])
            # 去掉中间声明后：未闭合 → 判决器不得放行工具发明
            hidden = "Parity725.PrimitiveBridgeSample.witness_ge_four"
            disc_gap = discover_routes(available_facts=leaves, goal=f"decl:{goal_q}",
                                       nodes=[n for n in nodes if n.qualified_name != hidden], max_depth=6)
            self.assertFalse(disc_gap["has_closed_route"])
            arb_gap = arbitrate_obstacle(discovery_result=disc_gap)
            self.assertFalse(arb_gap["tool_discovery_allowed"])
            # 结构证据（CEGIS 精确分离向量）后才允许 Tool Discovery；并跑通自主合成
            spec = replay_bench._e2_cone_problem(20261221)
            barrier = cegis_barrier.run_cegis_analysis({**spec, "dictionary": [dict(d, name=f"d{i}") for i, d in enumerate(spec["dictionary"])]})
            arb = arbitrate_obstacle(discovery_result=disc_gap, barrier_evidence=[barrier["initial_barrier"]])
            self.assertEqual(arb["arbiter_state"], "STRUCTURAL_LIMIT_EVIDENCED")
            # 第一战役：锥题仅凭字典原子不可达，须如实失败；等式题可自主合成并独立复核
            self.assertFalse(synthesize_breaking_operator(spec)["passed"])
            synth = synthesize_breaking_operator(replay_bench._e2_equality_problem(20261221))
            self.assertTrue(synth["passed"])
            self.assertTrue(synth["independent_verification"]["verified"])
            tools_res = discover_new_tools(
                arbiter_decision=arb,
                counterexample_specs=[{"claim_id": "C-chain", "statement": "toy", "claimed_interval": ["0", "1"],
                                       "anchor": "0", "counterexamples": [_ce("x", "1/2", "C-chain")]}],
                math_core_probe={"jobs": [json.loads((REPO_ROOT / "contracts/runner-v1/examples/mathv2-identity-job.json").read_text(encoding="utf-8"))]}
                if _bin("PM_MATH_CORE_BIN") else None,
            )
            self.assertEqual(tools_res["status"], "ok")
            self.assertTrue(tools_res["proposals"])
            # 持久化熔断器：跨进程重载后折叠重复指纹
            state = td_p / "router.json"
            router = CircuitBreakerRouter(barriers=load_barrier_clusters())
            first = tools_res["proposals"][0]
            router.submit_proposal(first, estimated_tokens=100, estimated_steps=1)
            router.save_state(state)
            again = CircuitBreakerRouter.from_state_file(state, barriers=load_barrier_clusters())
            # 同指纹、不同 proposal_id → F1 折叠（同 proposal_id 在第一战役中为幂等回放）
            dup = dict(first, proposal_id=first["proposal_id"] + "-dup")
            self.assertEqual(again.submit_proposal(dup, estimated_tokens=100, estimated_steps=1)["action"],
                             "folded_duplicate_fingerprint")
            replay = again.submit_proposal(first, estimated_tokens=100, estimated_steps=1)
            self.assertTrue(replay.get("duplicate_submission"))
            again.save_state(state)
            # 决策卡 + 派发 + 回流
            route = build_goldbach_route_ir(
                route_id="m3-chain", proposal_id=first["proposal_id"], tactic_tag="T2", goal_statement=f"decl:{goal_q}",
                explicit_assumptions=list(disc["routes"][0]["assumptions"]), theorem_triples=[], bridge_lemmas=[],
                arbiter_state="TOOL_FOUND", autonomy_level="L3",
            )
            brief = render_decision_brief(route)
            self.assertIn("markdown", brief)
            pkg = build_dispatch_package(route_ir=route, project_id="pm725", work_id="m3-chain", request_id="req-chain",
                                         proposal=first, lean_targets=["kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/PrimitiveBridgeSample.lean"])
            self.assertTrue(pkg["dispatchable"])
            src = SAMPLE_LEAN.read_text(encoding="utf-8")
            closure = {"schema": "pm-amplifier/flywheel-closure/v1", "outcome": "proved", "claim_sha256": route["claim_sha256"],
                       "closure_sha256": lean_closure_sha256(src), "lean_source": src, "decl_name": goal_q, "axioms": STD_AXIOMS}
            ok = ingest_closure(package=pkg, route_ir=route, closure=closure, created_at="2026-12-21T00:00:00Z")
            self.assertEqual(ok["graph_patch"]["ops"][0]["node"]["conclusion"], f"decl:{goal_q}")
            fail = ingest_failure(
                package=pkg,
                failure={"schema": "pm-amplifier/flywheel-failure/v1", "outcome": "failed", "claim_sha256": route["claim_sha256"],
                         "trap": {"id": "M3-CHAIN-1", "status": "BARRIER", "track": "M3", "name": "chain probe",
                                  "keywords": "chain probe", "tags": []}},
                trap_pack_path=td_p / "traps.jsonl", router_state_path=state,
            )
            # 同一 proposal_id 已在持久化状态中：第一战役幂等回放原决策（不重复计账）
            self.assertEqual(fail["router_submit_action"], again.records[first["proposal_id"]]["action"])
            self.assertEqual(fail["router_barriers"], len(load_barrier_clusters()) + 1)  # LOSS 行不进熔断簇，BARRIER 行进


if __name__ == "__main__":
    unittest.main()
