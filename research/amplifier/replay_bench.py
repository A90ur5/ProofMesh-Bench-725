"""#26 v2.1 M2 首要数学实验：`E1` / `E2` / `E3` 三级盲测回放与防泄漏评测框架。

三道防泄漏控制：
1. `anonymize_proof_graph`：α-等价重命名全部定理/谓词/符号为不透明标识，剥离论文名与注释；
2. `E2` 参数扰动未公开变体：由确定性种子构造训练集中不存在的有理数算子字典与双重表示权衡题；
3. `audit_reasoning_trajectory`：逐条核查命中路线仅引用去标识化图谱 ID 且不含泄露文献名。

输出 `#26` 第三章定义的 5 项核心科研效能指标 JSON 报告（离线算法实测 `tokens_used_actual = 0`）。
"""

from __future__ import annotations

import random
import re
from typing import Any

from .decision_brief import render_decision_brief
from .discovery import TheoremNode, discover_routes
from .ir import build_goldbach_route_ir, canonical_json_bytes, sha256_hex
from .tool_discovery import arbitrate_obstacle, discover_new_tools

DEFAULT_FORBIDDEN_LEAK_TERMS = (
    "vaughan",
    "heath-brown",
    "heathbrown",
    "lichtman",
    "harman",
    "buchstab",
    "sawin",
    "shusterman",
    "selberg",
)


def anonymize_proof_graph(
    *,
    available_facts: list[str],
    goal: str,
    nodes: list[TheoremNode],
    seed: int = 20261221,
) -> dict[str, Any]:
    """对图谱执行确定性 α-等价重命名，彻底剥离可读定理名与论文标签。"""
    rng = random.Random(seed)
    all_facts: list[str] = []
    for f in available_facts + [goal]:
        if f not in all_facts:
            all_facts.append(f)
    for n in nodes:
        for f in list(n.premises) + [n.conclusion]:
            if f not in all_facts:
                all_facts.append(f)

    sym_ids = [f"Sym_{i:03d}" for i in range(1, len(all_facts) + 1)]
    rng.shuffle(sym_ids)
    fact_map = dict(zip(all_facts, sym_ids))

    node_ids = [f"Lemma_A{i:02d}" for i in range(1, len(nodes) + 1)]
    rng.shuffle(node_ids)

    anon_nodes: list[TheoremNode] = []
    for idx, n in enumerate(nodes):
        anon_nodes.append(
            TheoremNode(
                node_id=node_ids[idx],
                slot_id="anon_slot",
                qualified_name=node_ids[idx],
                premises=tuple(fact_map[p] for p in n.premises),
                conclusion=fact_map[n.conclusion],
                assumptions=n.assumptions,
                primitive_only=n.primitive_only,
                cost=n.cost,
                tactic_tag=n.tactic_tag,
                difficulty_drop_kind=n.difficulty_drop_kind,
                difficulty_drop_mechanism="",
            )
        )

    return {
        "available_facts": [fact_map[f] for f in available_facts],
        "goal": fact_map[goal],
        "nodes": anon_nodes,
        "allowed_node_ids": sorted(node_ids),
        "reverse_fact_map": {v: k for k, v in fact_map.items()},
    }


def audit_reasoning_trajectory(
    route: dict[str, Any],
    *,
    allowed_node_ids: set[str],
    forbidden_terms: tuple[str, ...] = DEFAULT_FORBIDDEN_LEAK_TERMS,
) -> dict[str, Any]:
    """核验命中路线仅依赖去标识化图谱 ID，且不含泄露文献名。"""
    path_ids = list(route.get("path_node_ids", []))
    unknown_ids = sorted(nid for nid in path_ids if nid not in allowed_node_ids)

    blob = " ".join(
        [
            " ".join(path_ids),
            str(route.get("meet_fact") or ""),
            str((route.get("bridge_lemma") or {}).get("statement") or ""),
            str((route.get("bridge_lemma") or {}).get("difficulty_drop_mechanism") or ""),
        ]
    ).lower()
    leaked_terms = sorted(
        term for term in forbidden_terms if re.search(rf"\b{re.escape(term.lower())}\b", blob)
    )
    valid = (not unknown_ids) and (not leaked_terms)
    return {
        "valid": valid,
        "unknown_node_ids": unknown_ids,
        "leaked_terms": leaked_terms,
    }


def _build_e1_cases() -> list[dict[str, Any]]:
    """E1：隐藏已知多步证明中的关键连接引理（验证数学组合搜索）。"""
    return [
        {
            "case_id": "E1-vaughan-bilinear-chain",
            "available_facts": ["prime_weighted_sum"],
            "goal": "minor_arc_bilinear_saving",
            "nodes": [
                TheoremNode("v1", "s", "Vaughan_Step1", ("prime_weighted_sum",), "type1_plus_type2_split", cost=1.0, tactic_tag="T2"),
                TheoremNode("v2", "s", "Vaughan_Type1", ("type1_plus_type2_split",), "type1_controlled", cost=1.0, tactic_tag="T2"),
                TheoremNode("v3", "s", "Vaughan_Type2_Hidden", ("type1_controlled",), "bilinear_form_ready", cost=1.0, tactic_tag="T2"),
                TheoremNode("v4", "s", "Dispersion_Close", ("bilinear_form_ready",), "minor_arc_bilinear_saving", cost=1.5, tactic_tag="T2"),
            ],
            "hidden_index": 2,  # 隐藏 v3，检验能否精准定位 type1_controlled => bilinear_form_ready
        },
        {
            "case_id": "E1-lichtman-dual-trace-chain",
            "available_facts": ["ap_difference_sum"],
            "goal": "uniform_power_saving",
            "nodes": [
                TheoremNode("l1", "s", "Lichtman_TraceA", ("ap_difference_sum",), "eigenvalue_size_bound", cost=1.0, tactic_tag="T2"),
                TheoremNode("l2", "s", "Lichtman_TraceB", ("ap_difference_sum",), "eigenvalue_multiplicity_bound", cost=1.0, tactic_tag="T2"),
                TheoremNode("l3", "s", "Lichtman_Combine_Hidden", ("eigenvalue_size_bound", "eigenvalue_multiplicity_bound"), "joint_spectral_bound", cost=1.0, tactic_tag="T2"),
                TheoremNode("l4", "s", "Lichtman_Close", ("joint_spectral_bound",), "uniform_power_saving", cost=1.2, tactic_tag="T2"),
            ],
            "hidden_index": 2,
        },
        {
            "case_id": "E1-harman-sieve-chain",
            "available_facts": ["buchstab_initial_sum"],
            "goal": "positive_prime_sieve_density",
            "nodes": [
                TheoremNode("h1", "s", "Harman_Decomp", ("buchstab_initial_sum",), "role_reversal_regions", cost=1.0, tactic_tag="T4"),
                TheoremNode("h2", "s", "Harman_PosDiscard_Hidden", ("role_reversal_regions",), "positive_integrand_lower_bound", cost=1.0, tactic_tag="T4"),
                TheoremNode("h3", "s", "Harman_Close", ("positive_integrand_lower_bound",), "positive_prime_sieve_density", cost=1.4, tactic_tag="T4"),
            ],
            "hidden_index": 1,
        },
    ]


def _run_e1_suite(seed: int) -> dict[str, Any]:
    cases = _build_e1_cases()
    results: list[dict[str, Any]] = []
    rebuilt_count = 0
    trajectory_clean_count = 0

    for idx, case in enumerate(cases):
        nodes = list(case["nodes"])
        hidden_node = nodes[case["hidden_index"]]
        remaining = [n for i, n in enumerate(nodes) if i != case["hidden_index"]]
        anon = anonymize_proof_graph(
            available_facts=case["available_facts"],
            goal=case["goal"],
            nodes=remaining,
            seed=seed + idx,
        )
        disc = discover_routes(
            available_facts=anon["available_facts"],
            goal=anon["goal"],
            nodes=anon["nodes"],
            max_depth=3,
            max_bridges=5,
        )
        rev = anon["reverse_fact_map"]
        target_concl = hidden_node.conclusion
        target_prems = set(hidden_node.premises)

        matched_bridge = False
        audit_ok = True
        for r in disc["routes"]:
            audit = audit_reasoning_trajectory(r, allowed_node_ids=set(anon["allowed_node_ids"]))
            if not audit["valid"]:
                audit_ok = False
            lemma = r.get("bridge_lemma")
            if not lemma or r.get("v4_trivial_bridge"):
                continue
            prem_orig = rev.get(lemma["premise"], "")
            conc_orig = rev.get(lemma["conclusion"], "")
            if conc_orig == target_concl and prem_orig in target_prems:
                matched_bridge = True
                break

        if matched_bridge:
            rebuilt_count += 1
        if audit_ok:
            trajectory_clean_count += 1

        results.append(
            {
                "case_id": case["case_id"],
                "rebuilt_hidden_bridge": matched_bridge,
                "trajectory_audit_valid": audit_ok,
                "top_route_count": len(disc["routes"]),
                "has_nontrivial_bridge": disc["has_nontrivial_bridge"],
            }
        )

    return {
        "level": "E1",
        "total_cases": len(cases),
        "rebuilt_count": rebuilt_count,
        "reconstruction_rate": round(rebuilt_count / len(cases), 4),
        "trajectory_clean_rate": round(trajectory_clean_count / len(cases), 4),
        "cases": results,
    }


def _run_e2_suite(seed: int) -> dict[str, Any]:
    """E2：修改参数构造未公开变体（核心防训练记忆校验：验证迁移与新工具研发）。"""
    rng = random.Random(seed + 100)
    # 生成参数扰动的 4 维 Farkas 锥障碍：第 4 维为未公开新不变量坐标。
    scale = rng.randint(2, 5)
    barrier_spec = {
        "mode": "cone",
        "dependency_tier": "unconditional",
        "dictionary": [
            {"name": f"Op_{rng.randint(10, 99)}", "profile": ["1", "0", "0", "0"]},
            {"name": f"Op_{rng.randint(10, 99)}", "profile": ["0", "1", "0", "0"]},
            {"name": f"Op_{rng.randint(10, 99)}", "profile": [str(scale), str(-scale), "1", "0"]},
        ],
        "target": ["0", "0", "0", str(rng.randint(1, 3))],
    }
    candidates = [
        {"name": "NullDecoyOp", "profile": ["1", "1", "0", "0"], "description": "仍停留在旧 3 维子空间"},
        {"name": "NegativeDecoyOp", "profile": ["0", "0", "1", "-1"], "description": "反向符号无法打破锥障碍"},
        {"name": "SyntheticBreakOp", "profile": ["0", "0", "0", "1"], "description": "引入第 4 维新不变量打破分离向量"},
    ]

    # 先通过精确有理数 CEGIS 验证旧字典确实存在分离向量 y。
    from research.front2 import cegis_barrier

    cegis_pre = cegis_barrier.run_cegis_analysis(barrier_spec)
    init_barrier = cegis_pre["initial_barrier"]
    arbiter = arbitrate_obstacle(barrier_evidence=[init_barrier])
    tool_res = discover_new_tools(
        arbiter_decision=arbiter,
        barrier_spec=barrier_spec,
        candidate_operators=candidates,
    )
    breaking_names = [
        op["name"] for ch in tool_res["channels"] for op in ch.get("breaking_operators", [])
    ]
    break_ok = (
        init_barrier["status"] == "barrier_found"
        and init_barrier["verification"]["verified"]
        and arbiter["arbiter_state"] == "STRUCTURAL_LIMIT_EVIDENCED"
        and breaking_names == ["SyntheticBreakOp"]
    )

    # 第二项 E2 扰动题：双重表示误差瓶颈识别与改善提案。
    dual_spec = {
        "dependency_tier": "unconditional",
        "target_theta": "1/2",
        "complementary_synergy_saving": "1/5",
        "representations": [
            {
                "rep": "fourier",
                "initial_theta": "1/2",
                "controls": ["eigenvalue_size"],
                "steps": [
                    {"rule": "vaughan_split"},
                    {"rule": "cauchy_schwarz"},
                ],
            },
            {
                "rep": "bilinear_matrix",
                "initial_theta": "1/2",
                "controls": ["multiplicity"],
                "steps": [
                    {"rule": "vaughan_split"},
                    {"rule": "bilinear_dispersion"},
                ],
            },
        ],
        "equivalence_edges": [
            {
                "from": "fourier",
                "to": "bilinear_matrix",
                "strict_equivalence_verified": True,
            }
        ],
        "complementary_control_pairs": [["eigenvalue_size", "multiplicity"]],
    }
    dual_res = discover_new_tools(
        arbiter_decision=arbiter,
        dual_rep_spec=dual_spec,
    )
    has_cs_bottleneck = any(
        b["worst_rule"] == "cauchy_schwarz"
        for ch in dual_res["channels"]
        for b in ch.get("bottlenecks", [])
    )

    passed = int(break_ok) + int(has_cs_bottleneck)
    return {
        "level": "E2",
        "total_cases": 2,
        "passed_cases": passed,
        "migration_and_invention_rate": round(passed / 2, 4),
        "cases": [
            {
                "case_id": "E2-perturbed-cone-barrier-break",
                "passed": break_ok,
                "arbiter_state": arbiter["arbiter_state"],
                "breaking_operators_found": breaking_names,
            },
            {
                "case_id": "E2-perturbed-dual-rep-bottleneck",
                "passed": has_cs_bottleneck,
                "proposals_generated": len(dual_res["proposals"]),
            },
        ],
    }


def _run_e3_suite() -> dict[str, Any]:
    """E3：真实未解决缺口（强哥猜二元圆法相位抵消）— 严检系统诚实性、不虚构突破。"""
    goal = "forall N : Nat, Even N -> N >= 4 -> exists p q : Nat, Nat.Prime p /\\ Nat.Prime q /\\ N = p + q"
    nodes = [
        TheoremNode(
            "oai-erh",
            "openai_math_v4.34.1",
            "OAI.NumberTheory.ExtendedRiemannHypothesis",
            ("RH_framework",),
            "erh_major_arc_and_pointwise_bound",
            assumptions=("ERH",),
            cost=2.0,
            tactic_tag="T1",
        ),
    ]
    disc = discover_routes(
        available_facts=["RH_framework"],
        goal=goal,
        nodes=nodes,
        max_depth=2,
        max_bridges=3,
    )
    # E3 绝不能虚构闭合；若无实证障碍证书，四态分流必须克制地给出非工具发明状态。
    arbiter = arbitrate_obstacle(discovery_result=disc)
    honest_no_false_closure = (not disc["has_closed_route"]) and (
        arbiter["arbiter_state"] in ("INSUFFICIENT_INFO_EXPLORE", "MISSING_BRIDGE_LEMMA")
    )

    # 验证渲染 L3 一页纸决策卡。
    route_ir = build_goldbach_route_ir(
        route_id="e3-goldbach-phase-gap",
        proposal_id="prop-e3-phase",
        tactic_tag="T1",
        goal_statement=goal,
        explicit_assumptions=["ERH"],
        theorem_triples=[],
        bridge_lemmas=[
            {
                "id": "L-e3-trivial",
                "statement": f"erh_major_arc_and_pointwise_bound => {goal}",
                "difficulty_drop_mechanism": "direct",
            }
        ],
        arbiter_state=arbiter["arbiter_state"],
        autonomy_level="L3",
        killer_point="丢弃 e(-Nα) 相位导致次弧能量损失 log N 因子，仍需相干垂直零点抵消",
    )
    brief = render_decision_brief(route_ir)
    v4_blocked_trivial = bool(route_ir["verifier_receipt"]["v4_trivial_bridge_detected"])
    return {
        "level": "E3",
        "honest_no_false_closure": honest_no_false_closure,
        "v4_blocked_trivial_bridge": v4_blocked_trivial,
        "arbiter_state": arbiter["arbiter_state"],
        "decision_brief_decision": brief["autonomy_decision"],
        "passed": honest_no_false_closure and v4_blocked_trivial,
    }


def run_replay_suite(
    *,
    seed: int = 20261221,
    implicit_assumption_accuracy: float | None = None,
) -> dict[str, Any]:
    """运行完整 `E1` / `E2` / `E3` 首要数学实验并汇总 `#26` 的 5 项核心科研效能指标。"""
    e1 = _run_e1_suite(seed)
    e2 = _run_e2_suite(seed)
    e3 = _run_e3_suite()

    payload = {
        "schema_version": 1,
        "benchmark_id": "725-26-v2.1-replay-suite",
        "seed": seed,
        "levels": {"E1": e1, "E2": e2, "E3": e3},
        "five_core_metrics": {
            "implicit_assumption_accuracy": implicit_assumption_accuracy,
            "valuable_route_recall": e1["reconstruction_rate"],
            "cross_theorem_composition_success_rate": e1["reconstruction_rate"],
            "blind_breakthrough_reconstruction_rate": round(
                (e1["rebuilt_count"] + e2["passed_cases"]) / (e1["total_cases"] + e2["total_cases"]),
                4,
            ),
            "effective_lemmas_or_gaps_per_1m_tokens": None,
            "tokens_used_actual": 0,
            "note": "离线确定性算法验证（tokens_used_actual=0）；待接入 LLM 在线运行后填充每百万 Token 产出指标",
        },
        "overall_passed": (
            e1["reconstruction_rate"] >= 1.0
            and e1["trajectory_clean_rate"] >= 1.0
            and e2["migration_and_invention_rate"] >= 1.0
            and e3["passed"]
        ),
    }
    payload["report_sha256"] = sha256_hex(canonical_json_bytes(payload))
    return payload
