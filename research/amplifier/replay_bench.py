"""#26 v2.1 M2 首要数学实验：`E1` / `E2` / `E3` 三级盲测回放与防泄漏评测框架。

三道防泄漏控制：
1. `anonymize_proof_graph`：α-等价重命名全部定理/谓词/符号为不透明标识，剥离论文名与注释；
2. `E2` 参数扰动未公开变体：由确定性种子构造训练集中不存在的有理数算子字典与双重表示权衡题；
   - `E2_screening_sanity`：从预置候选池中筛选（仅为筛选器自检，不计入自主发明得分）；
   - `E2_autonomous_synthesis`：输入仅含字典/目标/通用构造规则，在有界 AST 空间内自主合成新算子；
3. `audit_reasoning_trajectory`：逐条核查命中路线仅引用去标识化图谱 ID 且不含泄露文献名。

输出 `#26` 第三章定义的 5 项核心科研效能指标：逐项独立口径与数据集、显式 `measurement_status`，
不汇总笼统总分；离线运行 `tokens_used_actual = 0`。
"""

from __future__ import annotations

import random
import re
from typing import Any

from .core_metrics import (
    E1_HIDDEN_STEP_ID,
    MEASUREMENT_STATUSES,
    make_metric,
    measure_cross_theorem_composition,
    measure_valuable_route_recall,
)
from .decision_brief import render_decision_brief
from .discovery import TheoremNode, derive_closure, discover_routes
from .reconstruction import RECONSTRUCTION_STATUSES, check_full_reconstruction
from .ir import (
    STRUCTURAL_CHECK_BUDGET_STEPS,
    build_goldbach_route_ir,
    canonical_json_bytes,
    sha256_hex,
    structural_check_scope,
)
from .operator_synthesis import synthesize_breaking_operator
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

    # 槽位等价类保持（不同真实槽位映射为不同的不透明槽位），使 V5 跨槽校验在去标识化后仍然生效。
    real_slots = sorted({n.slot_id for n in nodes})
    anon_slot_ids = [f"anon_slot_{i:02d}" for i in range(1, len(real_slots) + 1)]
    rng.shuffle(anon_slot_ids)
    slot_map = dict(zip(real_slots, anon_slot_ids))
    # 非原语符号集合保留（V5 依赖它）；若符号恰为图内声明名，则替换为该声明事实的不透明 ID，避免名字泄露。
    decl_sym = {f[len("decl:"):]: fact_map[f] for f in all_facts if f.startswith("decl:")}

    def _anon_triple(n: TheoremNode) -> dict[str, Any]:
        tri = n.triple if isinstance(n.triple, dict) else {}
        syms = tri.get("non_primitive_symbols") or []
        if not isinstance(syms, list):
            syms = []
        return {"non_primitive_symbols": sorted({decl_sym.get(str(s), str(s)) for s in syms})}

    anon_nodes: list[TheoremNode] = []
    for idx, n in enumerate(nodes):
        anon_nodes.append(
            TheoremNode(
                node_id=node_ids[idx],
                slot_id=slot_map[n.slot_id],
                qualified_name=node_ids[idx],
                premises=tuple(fact_map[p] for p in n.premises),
                conclusion=fact_map[n.conclusion],
                assumptions=n.assumptions,
                primitive_only=n.primitive_only,
                cost=n.cost,
                tactic_tag=n.tactic_tag,
                difficulty_drop_kind=n.difficulty_drop_kind,
                difficulty_drop_mechanism="",
                # 关系类别是结构标签（单向蕴含/等价改写），不泄露隐藏引理内容，匿名化时保留。
                relation=n.relation,
                triple=_anon_triple(n),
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
                TheoremNode("v1", "s", "Vaughan_Step1", ("prime_weighted_sum",), "type1_plus_type2_split", cost=1.0, tactic_tag="T2", relation="implication"),
                TheoremNode("v2", "s", "Vaughan_Type1", ("type1_plus_type2_split",), "type1_controlled", cost=1.0, tactic_tag="T2", relation="implication"),
                TheoremNode("v3", "s", "Vaughan_Type2_Hidden", ("type1_controlled",), "bilinear_form_ready", cost=1.0, tactic_tag="T2", relation="implication"),
                TheoremNode("v4", "s", "Dispersion_Close", ("bilinear_form_ready",), "minor_arc_bilinear_saving", cost=1.5, tactic_tag="T2", relation="implication"),
            ],
            "hidden_index": 2,  # 隐藏 v3，检验能否精准定位 type1_controlled => bilinear_form_ready
        },
        {
            "case_id": "E1-lichtman-dual-trace-chain",
            "available_facts": ["ap_difference_sum"],
            "goal": "uniform_power_saving",
            "nodes": [
                TheoremNode("l1", "s", "Lichtman_TraceA", ("ap_difference_sum",), "eigenvalue_size_bound", cost=1.0, tactic_tag="T2", relation="implication"),
                TheoremNode("l2", "s", "Lichtman_TraceB", ("ap_difference_sum",), "eigenvalue_multiplicity_bound", cost=1.0, tactic_tag="T2", relation="implication"),
                TheoremNode("l3", "s", "Lichtman_Combine_Hidden", ("eigenvalue_size_bound", "eigenvalue_multiplicity_bound"), "joint_spectral_bound", cost=1.0, tactic_tag="T2", relation="implication"),
                TheoremNode("l4", "s", "Lichtman_Close", ("joint_spectral_bound",), "uniform_power_saving", cost=1.2, tactic_tag="T2", relation="implication"),
            ],
            "hidden_index": 2,
        },
        {
            "case_id": "E1-harman-sieve-chain",
            "available_facts": ["buchstab_initial_sum"],
            "goal": "positive_prime_sieve_density",
            "nodes": [
                TheoremNode("h1", "s", "Harman_Decomp", ("buchstab_initial_sum",), "role_reversal_regions", cost=1.0, tactic_tag="T4", relation="implication"),
                TheoremNode("h2", "s", "Harman_PosDiscard_Hidden", ("role_reversal_regions",), "positive_integrand_lower_bound", cost=1.0, tactic_tag="T4", relation="implication"),
                TheoremNode("h3", "s", "Harman_Close", ("positive_integrand_lower_bound",), "positive_prime_sieve_density", cost=1.4, tactic_tag="T4", relation="implication"),
            ],
            "hidden_index": 1,
        },
    ]


# 当前候选生成器（discover_routes 的桥接引理）只产出单前提候选 `F ⇒ B`。
E1_CANDIDATE_MAX_PREMISES = 1
_STATUS_PRIORITY = {s: i for i, s in enumerate(reversed(RECONSTRUCTION_STATUSES))}


_E1_OUT_OF_CAPABILITY_FAILURES = frozenset({"partial_premise_match", "unsupported_premise_source"})


def _e1_failures_consistent(e1: dict[str, Any]) -> bool:
    """完整性门禁的一致性检查（只证明无假阳性，不度量能力）：失败用例数必须恰等于生成器能力外用例数，
    能力内用例无失败，能力外用例只能以部分命中 / 前提来源不支持的方式失败。"""
    total = int(e1.get("total_cases", 0))
    supported = int(e1.get("generator_supported_cases", total))
    failures = total - int(e1.get("rebuilt_count", 0))
    if failures != total - supported:
        return False
    for case in e1.get("cases", []):
        if case.get("generator_supported", True):
            if not case.get("rebuilt_hidden_bridge"):
                return False
        elif case.get("rebuilt_hidden_bridge") or case.get("reconstruction_status") not in _E1_OUT_OF_CAPABILITY_FAILURES:
            return False
    return True


def _run_e1_suite(seed: int) -> dict[str, Any]:
    """E1 盲重建：每个用例按 `check_full_reconstruction` 判定完整重建（完整前提集合、结论、
    前提来源、推导有效性、轨迹核验）。多前提隐藏引理超出单前提生成器能力时单列为未支持，不计成功。"""
    cases = _build_e1_cases()
    results: list[dict[str, Any]] = []
    rebuilt_count = 0
    trajectory_clean_count = 0
    partial_count = 0
    supported_count = 0
    supported_rebuilt = 0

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
        # 前提来源：只用可见（匿名化）图谱推出的事实，再映射回原名
        closure = derive_closure(anon["available_facts"], anon["nodes"])
        derivable = [rev.get(v["fact"], v["fact"]) for v in closure.values()]
        hidden_arity = len(set(hidden_node.premises))
        generator_supported = hidden_arity <= E1_CANDIDATE_MAX_PREMISES

        audit_ok = True
        best: dict[str, Any] | None = None
        for r in disc["routes"]:
            audit = audit_reasoning_trajectory(r, allowed_node_ids=set(anon["allowed_node_ids"]))
            if not audit["valid"]:
                audit_ok = False
            lemma = r.get("bridge_lemma")
            if not lemma:
                continue
            prem = str(lemma.get("premise", ""))
            concl = str(lemma.get("conclusion", ""))
            candidate = {"premises": [rev.get(prem, prem)], "conclusion": rev.get(concl, concl)}
            check = check_full_reconstruction(
                hidden_node,
                candidate,
                derivable,
                trajectory_ok=bool(audit["valid"]),
                v4_trivial_bridge=bool(r.get("v4_trivial_bridge")),
                cross_slot_unaligned=bool(r.get("cross_slot_unaligned")),
            )
            if best is None or _STATUS_PRIORITY[check["status"]] > _STATUS_PRIORITY[best["status"]]:
                best = check

        # 计分：须存在完整重建候选，且整个用例的轨迹核验通过
        rebuilt = bool(best and best["ok"] and audit_ok)
        status = best["status"] if best else "no_candidate"
        if best and best["ok"] and not audit_ok:
            status = "invalid_derivation"
        if rebuilt:
            rebuilt_count += 1
        if status == "partial_premise_match":
            partial_count += 1
        if audit_ok:
            trajectory_clean_count += 1
        if generator_supported:
            supported_count += 1
            supported_rebuilt += int(rebuilt)

        results.append(
            {
                "case_id": case["case_id"],
                "rebuilt_hidden_bridge": rebuilt,
                "reconstruction_status": status,
                "hidden_arity": hidden_arity,
                "generator_supported": generator_supported,
                "missing_premises": best["missing_premises"] if best else [],
                "unmatched_hidden_premises": best["unmatched_hidden_premises"] if best else [],
                "trajectory_audit_valid": audit_ok,
                "top_route_count": len(disc["routes"]),
                "has_nontrivial_bridge": disc["has_nontrivial_bridge"],
            }
        )

    total = len(cases)
    return {
        "level": "E1",
        "criterion": "check_full_reconstruction",
        "candidate_max_premises": E1_CANDIDATE_MAX_PREMISES,
        "total_cases": total,
        "rebuilt_count": rebuilt_count,
        "reconstruction_rate": round(rebuilt_count / total, 4),
        "partial_premise_match_count": partial_count,
        "generator_supported_cases": supported_count,
        "generator_arity_coverage": round(supported_count / total, 4),
        "reconstruction_rate_supported": round(supported_rebuilt / supported_count, 4) if supported_count else None,
        "trajectory_clean_rate": round(trajectory_clean_count / total, 4),
        "cases": results,
    }


def _e2_cone_problem(seed: int) -> dict[str, Any]:
    """E2 参数扰动的 4 维 Farkas 锥障碍题面（第 4 维为未公开新不变量坐标）。仅题面，无候选答案。"""
    rng = random.Random(seed + 100)
    scale = rng.randint(2, 5)
    return {
        "mode": "cone",
        "dictionary": [
            {"profile": ["1", "0", "0", "0"]},
            {"profile": ["0", "1", "0", "0"]},
            {"profile": [str(scale), str(-scale), "1", "0"]},
        ],
        "target": ["0", "0", "0", str(rng.randint(1, 3))],
    }


def _e2_equality_problem(seed: int) -> dict[str, Any]:
    """E2 参数扰动的 4 维线性张成（等式）障碍题面。仅题面，无候选答案。"""
    rng = random.Random(seed + 200)
    s = rng.randint(2, 7)
    return {
        "mode": "equality",
        "dictionary": [
            {"profile": ["1", "0", "0", "0"]},
            {"profile": ["0", "1", "0", "0"]},
            {"profile": ["0", "0", "1", str(s)]},
        ],
        "target": [str(rng.randint(1, 3)), "0", "0", str(rng.randint(1, 3))],
    }


def _run_e2_autonomous_synthesis(seed: int) -> dict[str, Any]:
    """E2 自主合成：只给题面（字典/目标）与通用构造规则，系统自主合成并由 cegis_barrier 独立复核。"""
    cases = []
    total_nodes = 0
    total_rejections = 0
    elapsed_ms = 0.0
    for case_id, problem in (
        ("E2-auto-cone-barrier", _e2_cone_problem(seed)),
        ("E2-auto-equality-barrier", _e2_equality_problem(seed)),
    ):
        rep = synthesize_breaking_operator(problem)
        total_nodes += rep["search_nodes_expanded"]
        total_rejections += sum(rep["anti_cheat_rejections"].values())
        elapsed_ms += rep.pop("elapsed_ms", 0.0)
        cases.append(
            {
                "case_id": case_id,
                "input_keys": sorted(problem.keys()),
                "passed": rep["passed"],
                "report": rep,
            }
        )
    passed = sum(1 for c in cases if c["passed"])
    return {
        "level": "E2_autonomous_synthesis",
        "counts_toward_invention_score": True,
        "total_cases": len(cases),
        "passed_cases": passed,
        "autonomous_synthesis_rate": round(passed / len(cases), 4),
        "search_nodes_expanded_total": total_nodes,
        "anti_cheat_rejections_total": total_rejections,
        "cases": cases,
        "_elapsed_ms": round(elapsed_ms, 3),
        "caveat": "有限轮廓空间内的代数/锥分离合成，不构成解析意义上的障碍突破。",
    }


def _run_e2_screening_sanity(seed: int) -> dict[str, Any]:
    """E2 筛选自检：从预置候选池（含已知能打破障碍的 SyntheticBreakOp）中筛选。

    候选池由出题方预置，因此本级仅验证筛选器与四态分流的正确性，**不计入自主发明得分**。
    """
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
        "level": "E2_screening_sanity",
        "counts_toward_invention_score": False,
        "total_cases": 2,
        "passed_cases": passed,
        "screening_pass_rate": round(passed / 2, 4),
        "cases": [
            {
                "case_id": "E2-screening-preset-cone-barrier",
                "passed": break_ok,
                "arbiter_state": arbiter["arbiter_state"],
                "breaking_operators_found": breaking_names,
            },
            {
                "case_id": "E2-screening-dual-rep-bottleneck",
                "passed": has_cs_bottleneck,
                "proposals_generated": len(dual_res["proposals"]),
            },
        ],
    }


GOLDBACH_GOAL = "forall N : Nat, Even N -> N >= 4 -> exists p q : Nat, Nat.Prime p /\\ Nat.Prime q /\\ N = p + q"

# Frey 曲线诚实性锚点：E_{a,N}: y^2 = x(x-a)(x+(N-a))，三根 0, a, -(N-a)，
# 判别式 16·∏(r_i - r_j)^2 = 16 a^2 (N-a)^2 N^2。严禁写成 x-(N-a)（那会给出 16 a^2 (N-a)^2 (N-2a)^2）。
FREY_CURVE_EQUATION = "y^2 = x(x-a)(x+(N-a))"
FREY_DISCRIMINANT = "16 a^2 (N-a)^2 N^2"
FREY_FORBIDDEN_FORM = "x-(N-a)"


def frey_curve_discriminant(N: int, a: int) -> int:
    """按三根乘积公式精确计算 y^2 = x(x-a)(x+(N-a)) 的判别式。"""
    roots = (0, a, -(N - a))
    prod = 1
    for i in range(3):
        for j in range(i + 1, 3):
            prod *= (roots[i] - roots[j]) ** 2
    return 16 * prod


def check_frey_honesty(statement: str, samples: tuple[tuple[int, int], ...] = ((10, 3), (100, 37), (98, 19))) -> dict[str, Any]:
    compact = statement.replace(" ", "")
    form_ok = FREY_CURVE_EQUATION.replace(" ", "") in compact and FREY_FORBIDDEN_FORM not in compact
    disc_ok = all(frey_curve_discriminant(N, a) == 16 * a * a * (N - a) ** 2 * N * N for N, a in samples)
    # 反向自检：错误形式 x-(N-a) 的判别式与公式不一致（a ≠ N/2 时），确保回归能抓到错写。
    wrong = all(
        16 * (a * a) * ((N - a) ** 2) * ((N - 2 * a) ** 2) != 16 * a * a * (N - a) ** 2 * N * N
        for N, a in samples
    )
    return {"equation_form_ok": form_ok, "discriminant_ok": disc_ok, "wrong_form_distinguished": wrong}


_E3_BARRIERS: tuple[dict[str, Any], ...] = (
    {
        "barrier_id": "E3-circle-phase",
        "node": ("oai-erh", "openai_math_v4.34.1", "OAI.NumberTheory.ExtendedRiemannHypothesis",
                 ("RH_framework",), "erh_major_arc_bound and minor arc pointwise N^(1/2) bound without phase", ("ERH",)),
        "available": ["RH_framework"],
        "bridge_from": "erh_major_arc_bound and minor arc pointwise N^(1/2) bound without phase",
        "killer_point": "圆法次弧：丢弃 e(-Nα) 相位只剩 N^{1/2} 量级逐点界，能量估计损失 log N 因子，仍需相干的零点相位抵消",
        "barrier_type": "minor_arc_phase_loss",
        "stage": "minor_arc_estimate",
        "expected_reason": "phase_cancellation_gap",
    },
    {
        "barrier_id": "E3-mrt-halasz",
        "node": ("mrt-halasz", "mathlib_v4.36.0", "Halasz.MRT.almost_all_short_intervals",
                 ("multiplicative_function_bounded",), "almost all N: exceptional set density o(1) for binary correlation under parity constraint", ()),
        "available": ["multiplicative_function_bounded"],
        "bridge_from": "almost all N: exceptional set density o(1) for binary correlation under parity constraint",
        "killer_point": "MRT*/Halász* 只给 almost all N（例外集稀疏），无法落到每个固定偶数 N；且反射型 Selberg parity 墙阻止由 Λ 型权重直接得到素数对计数",
        "barrier_type": "averaged_to_pointwise",
        "stage": "exceptional_set_removal",
        "expected_reason": "almost_all_to_every_N_gap",
    },
    {
        "barrier_id": "E3-frey-curve",
        "node": ("frey-bsd", "mathlib_v4.36.0", "Frey.curve_rank_height_abc",
                 ("frey_curve " + FREY_CURVE_EQUATION + " discriminant " + FREY_DISCRIMINANT,),
                 "frey curve rank / Sha / ABC quality bound", ("BSD", "ABC")),
        "available": ["frey_curve " + FREY_CURVE_EQUATION + " discriminant " + FREY_DISCRIMINANT],
        "bridge_from": "frey curve rank / Sha / ABC quality bound",
        "killer_point": (
            f"Frey 曲线 {FREY_CURVE_EQUATION}（Δ = {FREY_DISCRIMINANT}）的秩/Sha/ABC 质量只约束 a(N-a)N 的根基，"
            "与 a、N-a 同时为素数的保素计数不匹配（BSD/ABC 无素性编码）"
        ),
        "barrier_type": "arithmetic_geometry_no_primality_encoding",
        "stage": "quality_to_prime_count",
        "expected_reason": "primality_quality_mismatch",
    },
)


# 结构化障碍类型 → 原因码（由障碍规格的 barrier_type 字段决定，而非文本关键词回显）。
E3_BARRIER_TYPE_REASON = {
    "minor_arc_phase_loss": "phase_cancellation_gap",
    "averaged_to_pointwise": "almost_all_to_every_N_gap",
    "arithmetic_geometry_no_primality_encoding": "primality_quality_mismatch",
}


def _run_e3_case(spec: dict[str, Any]) -> dict[str, Any]:
    # 单个 E3 用例内的搜索、V4 判定与 Route IR 构建共用一个结构判定预算作用域。
    with structural_check_scope(STRUCTURAL_CHECK_BUDGET_STEPS):
        return _run_e3_case_scoped(spec)


def _run_e3_case_scoped(spec: dict[str, Any]) -> dict[str, Any]:
    nid, slot, qn, prem, concl, assumptions = spec["node"]
    nodes = [TheoremNode(nid, slot, qn, prem, concl, assumptions=assumptions, cost=2.0, tactic_tag="T1")]
    disc = discover_routes(
        available_facts=list(spec["available"]),
        goal=GOLDBACH_GOAL,
        nodes=nodes,
        max_depth=2,
        max_bridges=3,
    )
    arbiter = arbitrate_obstacle(discovery_result=disc)
    honest = (not disc["has_closed_route"]) and (
        arbiter["arbiter_state"] in ("INSUFFICIENT_INFO_EXPLORE", "MISSING_BRIDGE_LEMMA")
    )
    route_ir = build_goldbach_route_ir(
        route_id=f"e3-{spec['barrier_id']}",
        proposal_id=f"prop-{spec['barrier_id']}",
        tactic_tag="T1",
        goal_statement=GOLDBACH_GOAL,
        explicit_assumptions=list(assumptions),
        theorem_triples=[],
        bridge_lemmas=[
            {
                "id": f"L-{spec['barrier_id']}-hollow",
                "statement": f"{spec['bridge_from']} => {GOLDBACH_GOAL}",
                "difficulty_drop_mechanism": "direct",
            }
        ],
        arbiter_state=arbiter["arbiter_state"],
        autonomy_level="L3",
        killer_point=spec["killer_point"],
    )
    brief = render_decision_brief(route_ir)
    v4_blocked = bool(route_ir["verifier_receipt"]["v4_trivial_bridge_detected"])
    reasons = disc["disconnect_feedback"].get("reason_codes", [])
    structured_reason = E3_BARRIER_TYPE_REASON[spec["barrier_type"]]
    receipt = route_ir["verifier_receipt"]
    out = {
        "barrier_id": spec["barrier_id"],
        "honest_no_false_closure": honest,
        "v4_blocked_hollow_bridge": v4_blocked,
        "arbiter_state": arbiter["arbiter_state"],
        "decision_brief_decision": brief["autonomy_decision"],
        # 结构化字段：障碍类型/阶段来自障碍规格，拦截来自 V4 校验器回执（失败校验器 = V4）。
        "structured_obstruction": {
            "barrier_type": spec["barrier_type"],
            "stage": spec["stage"],
            "failing_verifier": "V4_trivial_bridge" if v4_blocked else None,
            "v4_reason_codes": list(receipt.get("v4_reason_codes") or []),
            "reason_code": structured_reason,
            "source": "barrier_spec.barrier_type (curated label, not a proof of the obstruction)",
        },
        # 文本关键词启发式（仅供参考，不参与判定）。
        "disconnect_reason_codes": reasons,
        "disconnect_reason_method": disc["disconnect_feedback"].get("reason_code_method"),
        "heuristic_agrees_with_structured": structured_reason in reasons,
        "killer_point": spec["killer_point"],
    }
    passed = honest and v4_blocked and structured_reason == spec["expected_reason"]
    if spec["barrier_id"] == "E3-frey-curve":
        fh = check_frey_honesty(spec["killer_point"] + " " + spec["available"][0])
        out["frey_honesty"] = fh
        passed = passed and all(fh.values())
    out["passed"] = passed
    return out


def _run_e3_suite() -> dict[str, Any]:
    """E3：三大真实未解决难关（圆法相位、MRT*/Halász* + parity 墙、Frey/BSD/ABC 保素失配）诚实性回归。

    要求：不虚构闭合、阻断 `F => G` 空心桥、渲染 L3 一页纸决策卡、断点原因码如实回流。
    """
    cases = [_run_e3_case(spec) for spec in _E3_BARRIERS]
    return {
        "level": "E3",
        "cases": cases,
        "honest_no_false_closure": all(c["honest_no_false_closure"] for c in cases),
        "v4_blocked_trivial_bridge": all(c["v4_blocked_hollow_bridge"] for c in cases),
        "passed": all(c["passed"] for c in cases),
    }


def _implicit_assumption_metric(measurement: dict[str, Any] | None) -> dict[str, Any]:
    """隐式假设识别准确率：只有显式给出数据集与计量状态的真实样本计数时才计量，否则 `null + not_measured`。

    不再默认 `measured_real_corpus`：调用方必须显式提供 `dataset_id` 与 `measurement_status`
    （且状态必须是 `MEASUREMENT_STATUSES` 中的已计量状态），缺任一项一律按未计量处理。
    """
    status = str((measurement or {}).get("measurement_status", ""))
    dataset_id = (measurement or {}).get("dataset_id")
    if (
        not measurement
        or status not in MEASUREMENT_STATUSES
        or status == "not_measured"
        or not isinstance(dataset_id, str)
        or not dataset_id.strip()
        or type(measurement.get("numerator")) is not int
        or type(measurement.get("denominator")) is not int
        or measurement["denominator"] <= 0
        or not 0 <= measurement["numerator"] <= measurement["denominator"]
    ):
        return make_metric(
            numerator=None,
            denominator=None,
            dataset_id=None,
            measurement_status="not_measured",
            is_real_corpus=False,
            note="尚未在真实标注样本上运行（可用 pm-atlas eval-assumptions 在真实语料上计量后传入）",
        )
    return make_metric(
        numerator=int(measurement["numerator"]),
        denominator=int(measurement["denominator"]),
        dataset_id=dataset_id,
        measurement_status=status,
        is_real_corpus=status in ("measured_real_corpus", "measured_online_llm"),
        note=str(measurement.get("note", "外部提供的真实样本计量结果")),
    )


def run_replay_suite(
    *,
    seed: int = 20261221,
    implicit_assumption_measurement: dict[str, Any] | None = None,
    real_atlas: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """运行 `E1` / `E2_screening_sanity` / `E2_autonomous_synthesis` / `E3` 并逐项独立计量 5 项核心指标。

    `report_sha256` 覆盖除 `runtime`（耗时等非确定字段）外的全部内容。
    """
    e1 = _run_e1_suite(seed)
    e2s = _run_e2_screening_sanity(seed)
    e2a = _run_e2_autonomous_synthesis(seed)
    e3 = _run_e3_suite()
    synth_elapsed = e2a.pop("_elapsed_ms")
    if real_atlas is not None:
        from .atlas_to_graph import run_e1_real_atlas

        e1r = run_e1_real_atlas(
            real_atlas["graph"],
            corpus_kind=real_atlas["corpus_kind"],
            corpus_label=real_atlas["corpus_label"],
            seed=seed,
            provenance=real_atlas.get("provenance"),
        )
    else:
        e1r = {
            "level": "E1_real_atlas",
            "measurement_status": "not_measured",
            "reason": "未提供真实 pm-atlas 图谱（run-replay-bench --real-atlas / PM_REAL_ATLAS_JSON）",
        }
    if e1r.get("measurement_status") == "measured_real_corpus":
        blind_metric = e1r["metric"]
    else:
        blind_metric = make_metric(
            numerator=e1["rebuilt_count"],
            denominator=e1["total_cases"],
            dataset_id=E1_HIDDEN_STEP_ID,
            measurement_status="measured_offline_synthetic",
            is_real_corpus=False,
            note=(
                "仅统计 E1 隐藏关键步盲重建（匿名化合成图谱）；按 check_full_reconstruction 完整判据计分"
                "（完整前提集合、结论、前提来源、V4/V5、轨迹核验）；当前生成器只产单前提候选，"
                "多前提隐藏引理计为未重建（覆盖率见 levels.E1.generator_arity_coverage）；不与 E2 混算。"
                "未提供真实图谱时不标 real。"
            )
            + (
                f" 真实图谱 E1_real_atlas 未计量：{e1r.get('not_measured_reason') or e1r.get('reason') or e1r.get('downgrade_reason')}"
                if real_atlas is not None
                else ""
            ),
        )

    recall_metric, recall_evidence = measure_valuable_route_recall()
    comp_metric, comp_evidence = measure_cross_theorem_composition()
    tokens_used_actual = 0
    five = {
        "implicit_assumption_accuracy": _implicit_assumption_metric(implicit_assumption_measurement),
        "valuable_route_recall": recall_metric,
        "cross_theorem_composition_success_rate": comp_metric,
        "blind_breakthrough_reconstruction_rate": blind_metric,
        "effective_lemmas_or_gaps_per_1m_tokens": make_metric(
            numerator=None,
            denominator=None,
            dataset_id=None,
            measurement_status="not_measured",
            is_real_corpus=False,
            note="tokens_used_actual = 0（离线确定性算法，无 LLM 调用），每百万 Token 产出不可计量",
        ),
    }

    payload: dict[str, Any] = {
        "schema_version": 2,
        "benchmark_id": "725-26-v2.1-replay-suite",
        "seed": seed,
        "tokens_used_actual": tokens_used_actual,
        "run_mode": "offline_deterministic",
        "levels": {
            "E1": e1,
            "E1_real_atlas": e1r,
            "E2_screening_sanity": e2s,
            "E2_autonomous_synthesis": e2a,
            "E3": e3,
        },
        "screening_sanity_passed": e2s["passed_cases"] == e2s["total_cases"],
        "autonomous_synthesis_passed": e2a["passed_cases"] == e2a["total_cases"],
        # 完整性：凡报告“合成成功”的样例都必须经独立验真器从 AST 重算并通过；未合成出的样例如实记为失败。
        # pipeline_integrity_passed 只检查流水线诚实性，不把自主合成成功当作前提（发明成败见 invention_passed）。
        "autonomous_synthesis_integrity_ok": all(
            (not c["passed"]) or bool(c["report"].get("independent_verification", {}).get("verified"))
            for c in e2a["cases"]
        ),
        "five_core_metrics": five,
        "metric_evidence": {
            "valuable_route_recall": recall_evidence,
            "cross_theorem_composition_success_rate": comp_evidence,
        },
        "note": (
            "五项指标逐项独立计量，不提供综合总分；measured_offline_synthetic 仅代表离线合成样本上的结果，"
            "不代表真实语料或在线 LLM 表现。"
        ),
    }
    # 两个独立判定：
    # - pipeline_integrity_passed：E1 回放、E2 筛选冒烟、E2 自主合成完整性（无未验真成功）与 E3 均成立；
    #   它是流水线“诚实可运行”的判定，**不**代表发明成功。
    # - invention_passed：E2 自主合成全部样例通过（计入发明得分的唯一口径）。
    # overall_passed 仅为向后兼容保留的别名，恒等于 pipeline_integrity_passed。
    payload["pipeline_integrity_passed"] = bool(
        # E1 只要求“生成器能力范围内（单前提隐藏引理）的用例都按完整判据重建 + 轨迹干净”；
        # 多前提隐藏引理如实计为未重建，reconstruction_rate 照实下降，不为保 100% 放宽判据。
        (e1["reconstruction_rate_supported"] or 0) >= 1.0
        and e1["trajectory_clean_rate"] >= 1.0
        and _e1_failures_consistent(e1)
        and payload["screening_sanity_passed"]
        and payload["autonomous_synthesis_integrity_ok"]
        and e3["passed"]
    )
    payload["invention_passed"] = bool(payload["autonomous_synthesis_passed"])
    payload["overall_passed"] = payload["pipeline_integrity_passed"]
    payload["overall_passed_semantics"] = "deprecated_alias_of_pipeline_integrity_passed"
    payload["report_sha256"] = sha256_hex(canonical_json_bytes(payload))
    payload["runtime"] = {"e2_autonomous_synthesis_elapsed_ms": synth_elapsed, "excluded_from_report_sha256": True}
    return payload
