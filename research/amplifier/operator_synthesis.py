"""#26 M2 E2 自主合成：在有界 AST 空间内从通用原语自主构造新算子以打破 CEGIS 障碍。

与 `E2_screening_sanity`（从预置候选池中筛选）严格区分：
- 输入仅含 `mode`、`dictionary`、`target` 与通用构造规则（原语/运算符/预算），
  不含任何候选答案向量或命名算子；
- 先由 `research.front2.cegis_barrier` 求精确有理分离向量 `y`，再自底向上枚举表达式，
  按 `<y, a_new>` 筛选，并经反作弊（超大系数、目标复制/平凡缩放、纯簿记投影、复杂度）过滤；
- 候选最终由 `cegis_barrier.run_cegis_analysis` 独立复核：分离性、`DEFAULT_ANTI_CHEAT`
  复杂度门禁，以及加入字典后 `barrier_broken` 的闭合证书。

注意：这是在声明的有限轮廓空间内的代数/锥分离合成，不构成任何解析数论意义上的突破。
"""

from __future__ import annotations

import time
from fractions import Fraction
from typing import Any

from research.front2 import cegis_barrier

# 通用构造规则：与具体题目无关，只依赖维数 `dim` 与字典大小。
# 叶子：`atom(k)` = 已有字典算子 k 的轮廓；`unit(j)` = 第 j 个不变量坐标的投影权重。
# 运算：取负、加、减、整数倍缩放（引入 1 个自由参数）、逐点乘积。
GENERIC_CONSTRUCTION_RULES: dict[str, Any] = {
    "leaf_kinds": ["atom", "unit"],
    "unary_ops": ["neg", "scale"],
    "binary_ops": ["add", "sub", "hadamard"],
    "scale_constants": [2, 3],
    # 叶子的解析可达性分层（规则级声明，非针对任何题目）：
    # 已有字典算子视为 R0；坐标投影视为 R1（已知局部约化），纯坐标投影组合视为簿记投影。
    "leaf_reachability": {"atom": "R0_classical_established", "unit": "R1_known_local_reduction"},
}

DEFAULT_SEARCH_BUDGET: dict[str, Any] = {
    "max_expr_nodes": 7,
    "max_search_nodes": 20000,
    "max_abs_coefficient": 64,
}

_TIER_ORDER = ["R0_classical_established", "R1_known_local_reduction", "R2_open_or_unproved_conjecture", "insufficient_evidence"]


def _worst_tier(a: str, b: str) -> str:
    return a if _TIER_ORDER.index(a) >= _TIER_ORDER.index(b) else b


def _is_parallel(u: list[Fraction], v: list[Fraction]) -> bool:
    """u 是否为 v 的非零标量倍（含精确复制）。"""
    ratio: Fraction | None = None
    for a, b in zip(u, v):
        if b == 0:
            if a != 0:
                return False
            continue
        r = a / b
        if ratio is None:
            ratio = r
        elif r != ratio:
            return False
    return ratio is not None and ratio != 0


def _leaves(dictionary: list[list[Fraction]], dim: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for k, vec in enumerate(dictionary):
        out.append({"formula": f"atom({k})", "profile": list(vec), "depth": 1, "nodes": 1, "params": 0,
                    "tier": GENERIC_CONSTRUCTION_RULES["leaf_reachability"]["atom"], "uses_atom": True})
    for j in range(dim):
        prof = [Fraction(1 if i == j else 0) for i in range(dim)]
        out.append({"formula": f"unit({j})", "profile": prof, "depth": 1, "nodes": 1, "params": 0,
                    "tier": GENERIC_CONSTRUCTION_RULES["leaf_reachability"]["unit"], "uses_atom": False})
    return out


def _combine_unary(op: str, e: dict[str, Any], c: int | None = None) -> dict[str, Any]:
    if op == "neg":
        prof = [-x for x in e["profile"]]
        formula = f"neg({e['formula']})"
        params = e["params"]
    else:
        assert c is not None
        prof = [c * x for x in e["profile"]]
        formula = f"scale({c}, {e['formula']})"
        params = e["params"] + 1
    return {"formula": formula, "profile": prof, "depth": e["depth"] + 1, "nodes": e["nodes"] + 1,
            "params": params, "tier": e["tier"], "uses_atom": e["uses_atom"]}


def _combine_binary(op: str, a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    if op == "add":
        prof = [x + y for x, y in zip(a["profile"], b["profile"])]
    elif op == "sub":
        prof = [x - y for x, y in zip(a["profile"], b["profile"])]
    else:
        prof = [x * y for x, y in zip(a["profile"], b["profile"])]
    return {"formula": f"{op}({a['formula']}, {b['formula']})", "profile": prof,
            "depth": max(a["depth"], b["depth"]) + 1, "nodes": a["nodes"] + b["nodes"] + 1,
            "params": a["params"] + b["params"], "tier": _worst_tier(a["tier"], b["tier"]),
            "uses_atom": a["uses_atom"] or b["uses_atom"]}


def _as_candidate(expr: dict[str, Any], idx: int) -> dict[str, Any]:
    return {
        "id": f"synth-{idx}",
        "name": f"Synth_{idx}",
        "profile": [cegis_barrier.fmt_fraction(v) for v in expr["profile"]],
        "ast_depth": expr["depth"],
        "node_count": expr["nodes"],
        "free_params": expr["params"],
        "human_readable_formula": expr["formula"],
        "analytic_reachability_tier": expr["tier"],
        # 仅由坐标投影拼成（不含任何已有算子）的表达式视为簿记投影，Gate-3 拒绝。
        "uses_bookkeeping_projection_only": not expr["uses_atom"],
        "dependency_tier": "unconditional",
    }


def synthesize_breaking_operator(
    problem: dict[str, Any],
    *,
    budget: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """在有界 AST 空间内自主合成打破障碍的新算子。

    `problem` 只允许键 `mode` / `dictionary` / `target`（以及可选 `dependency_tier`）；
    出现 `candidates` 等预置答案键时直接拒绝。
    """
    allowed_keys = {"mode", "dictionary", "target", "dependency_tier"}
    extra = set(problem.keys()) - allowed_keys
    if extra:
        raise ValueError(f"autonomous synthesis input must not carry extra keys (preset answers?): {sorted(extra)}")
    cfg = dict(DEFAULT_SEARCH_BUDGET)
    if budget:
        cfg.update(budget)
    anti_cheat = dict(cegis_barrier.DEFAULT_ANTI_CHEAT)
    max_nodes = min(int(cfg["max_expr_nodes"]), int(anti_cheat["max_node_count"]))
    max_depth = int(anti_cheat["max_ast_depth"])
    max_params = int(anti_cheat["max_free_params"])
    coef_cap = Fraction(int(cfg["max_abs_coefficient"]))
    max_search = int(cfg["max_search_nodes"])

    mode = str(problem["mode"])
    dict_vecs = [[cegis_barrier.parse_fraction(v) for v in item["profile"]] for item in problem["dictionary"]]
    target = [cegis_barrier.parse_fraction(v) for v in problem["target"]]
    dim = len(target)

    t0 = time.perf_counter()
    synth = (
        cegis_barrier.synthesize_equality_barrier(dict_vecs, target)
        if mode == "equality"
        else cegis_barrier.synthesize_farkas_cone_barrier(dict_vecs, target)
    )
    y = synth["separator"]
    rejections: dict[str, int] = {
        "coefficient_cap": 0,
        "target_copy_or_scaled_copy": 0,
        "bookkeeping_projection_only": 0,
        "anti_cheat_complexity_or_score": 0,
        "separating_but_barrier_persists": 0,
    }
    report: dict[str, Any] = {
        "mode": mode,
        "construction_rules": GENERIC_CONSTRUCTION_RULES,
        "search_budget": {**cfg, "max_ast_depth": max_depth, "max_free_params": max_params},
        "initial_barrier_status": synth["status"],
        "separator": [cegis_barrier.fmt_fraction(v) for v in y] if y is not None else None,
        "search_nodes_expanded": 0,
        "distinct_profiles": 0,
        "separating_candidates_seen": 0,
        "anti_cheat_rejections": rejections,
        "synthesized": None,
        "passed": False,
    }
    if y is None:
        report["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 3)
        report["note"] = "初始字典无活跃障碍，无需合成"
        return report

    by_size: dict[int, list[dict[str, Any]]] = {1: _leaves(dict_vecs, dim)}
    seen: set[tuple[Fraction, ...]] = set()
    expanded = 0
    found: dict[str, Any] | None = None

    def consider(expr: dict[str, Any]) -> bool:
        nonlocal expanded, found
        expanded += 1
        key = tuple(expr["profile"])
        if key in seen or all(v == 0 for v in key):
            return False
        if expr["depth"] > max_depth or expr["params"] > max_params:
            return False
        seen.add(key)
        if any(abs(v) > coef_cap for v in key):
            rejections["coefficient_cap"] += 1
            return False
        by_size.setdefault(expr["nodes"], []).append(expr)
        ip = cegis_barrier.dot(y, expr["profile"])
        if not (ip > 0 if mode == "cone" else ip != 0):
            return False
        report["separating_candidates_seen"] += 1
        if _is_parallel(expr["profile"], target):
            rejections["target_copy_or_scaled_copy"] += 1
            return False
        cand = _as_candidate(expr, expanded)
        ev = cegis_barrier.evaluate_candidate_operator(cand, y, mode, anti_cheat)
        if ev["classification"] == "rejected_gate3_unreachable":
            rejections["bookkeeping_projection_only"] += 1
            return False
        if ev["classification"] != "admissible_candidate":
            rejections["anti_cheat_complexity_or_score"] += 1
            return False
        aug = dict_vecs + [expr["profile"]]
        after = (
            cegis_barrier.synthesize_equality_barrier(aug, target)
            if mode == "equality"
            else cegis_barrier.synthesize_farkas_cone_barrier(aug, target)
        )
        if after["status"] != "barrier_broken":
            rejections["separating_but_barrier_persists"] += 1
            return False
        found = {"candidate": cand, "evaluation": ev, "dot_product": cegis_barrier.fmt_fraction(ip)}
        return True

    # 叶子本身也参与评估（会被目标复制/簿记规则拦截）。
    leaves = list(by_size[1])
    by_size[1] = []
    for leaf in leaves:
        if consider(leaf):
            break
    size = 1
    while found is None and size < max_nodes and expanded < max_search:
        size += 1
        new_exprs: list[dict[str, Any]] = []
        for e in list(by_size.get(size - 1, [])):
            new_exprs.append(_combine_unary("neg", e))
            for c in GENERIC_CONSTRUCTION_RULES["scale_constants"]:
                new_exprs.append(_combine_unary("scale", e, c))
        for left_size in range(1, size - 1):
            right_size = size - 1 - left_size
            for a in list(by_size.get(left_size, [])):
                for b in list(by_size.get(right_size, [])):
                    for op in GENERIC_CONSTRUCTION_RULES["binary_ops"]:
                        new_exprs.append(_combine_binary(op, a, b))
        for expr in new_exprs:
            if expanded >= max_search:
                break
            if consider(expr):
                break

    report["search_nodes_expanded"] = expanded
    report["distinct_profiles"] = len(seen)
    report["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 3)
    if found is None:
        report["note"] = "预算内未合成出可放行且闭合的新算子"
        return report

    # 独立复核：交给 cegis_barrier 全流程（默认 DEFAULT_ANTI_CHEAT）。
    verify_spec = {
        "spec_id": "e2-autonomous-synthesis-verify",
        "mode": mode,
        "dictionary": [{"profile": [cegis_barrier.fmt_fraction(v) for v in vec]} for vec in dict_vecs],
        "target": [cegis_barrier.fmt_fraction(v) for v in target],
        "candidates": [found["candidate"]],
    }
    verify = cegis_barrier.run_cegis_analysis(verify_spec)
    ev = verify["candidates"][0]
    independent_ok = (
        verify["initial_barrier"]["status"] == "barrier_found"
        and verify["initial_barrier"]["verification"]["verified"]
        and verify["initial_barrier"]["separator"] == report["separator"]
        and ev["classification"] == "admissible_candidate"
        and ev["passes_separation"]
        and verify["closure"]["status"] == "barrier_broken_by_admissible"
        and bool(verify["closure"]["certificate"] and verify["closure"]["certificate"]["verified"])
    )
    report["synthesized"] = {
        "formula": found["candidate"]["human_readable_formula"],
        "profile": found["candidate"]["profile"],
        "ast_depth": found["candidate"]["ast_depth"],
        "node_count": found["candidate"]["node_count"],
        "free_params": found["candidate"]["free_params"],
        "analytic_reachability_tier": found["candidate"]["analytic_reachability_tier"],
        "dot_product_with_separator": found["dot_product"],
        "effective_score": found["evaluation"]["effective_score"],
    }
    report["independent_verification"] = {
        "engine": verify["engine"],
        "classification": ev["classification"],
        "dot_product": ev["dot_product"],
        "closure_status": verify["closure"]["status"],
        "closure_certificate_verified": bool(
            verify["closure"]["certificate"] and verify["closure"]["certificate"]["verified"]
        ),
        "anti_cheat_budget": verify["anti_cheat_budget"],
        "verified": independent_ok,
    }
    report["passed"] = independent_ok
    return report
