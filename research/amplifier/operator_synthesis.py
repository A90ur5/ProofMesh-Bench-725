"""#26 M2 E2 自主合成：在有界 AST 空间内从通用原语自主构造新算子以打破 CEGIS 障碍。

与 `E2_screening_sanity`（从预置候选池中筛选）严格区分：
- 输入仅含 `mode`、`dictionary`、`target` 与通用构造规则（原语/运算符/预算），
  不含任何候选答案向量或命名算子；
- **叶子只允许已有字典算子 `atom(k)`**。上一版的坐标投影叶子 `unit(j)` 直接暴露了目标的支撑坐标
  （等价于间接泄露答案方向），已移除；运算（取负/整数倍/加/减/逐点乘积）与具体题目无关；
- 先由 `research.front2.cegis_barrier` 求精确有理分离向量 `y`，再按节点数自底向上枚举表达式
  （因此首个放行者即预算内节点数最少的表达式），按 `<y, a_new>` 筛选，并经反作弊（超大系数、复杂度、
  有效分）过滤；
- 候选最终由 `verify_synthesized_operator` **从 AST 公式重新计算** 轮廓、深度、节点数、自由参数、
  可达性等级与簿记标记（不信任搜索端自报元数据），再交 `cegis_barrier.run_cegis_analysis` 复核分离性、
  `DEFAULT_ANTI_CHEAT`（含系数上限与目标复制拒绝）以及加入字典后 `barrier_broken` 的闭合证书。

关于“目标复制”判定（第三轮修订）：上一版曾按“轮廓 ∈ span{target, 单个字典原子}”拒绝候选，审查指出
该规则既拒掉诚实的最简构造（例如字典 (1,1,0),(0,1,1)、目标 (0,1,0) 时 `hadamard(atom(0), atom(1))`
恰好等于目标），又会被“再加减几个原子”的冗长表达式绕过，因此已移除。对单个新增算子而言，打破等式障碍
（target ∈ span(D ∪ {a_new})）**等价于**存在 λ≠0 使 a_new − λ·target ∈ span(D)，任何“与目标方向相关”
的轮廓判据都无法区分诚实合成与复制。本模块的防泄露依据是**原语来源约束**：叶子只能是字典原子、运算只能是
与题目无关的通用运算、验真器只接受 AST 公式并自行重算；题面输入不含答案。由字典原子经通用运算恰好构造出
目标（或其缩放）是合法结果，如实标注 `equals_target` / `parallel_to_target`，并给出 `target_direction_mod_dictionary`
诊断字段。验真端使用固定常量（`DEFAULT_SEARCH_BUDGET` 与 `DEFAULT_ANTI_CHEAT`），调用方不能放宽；
搜索端预算只允许收紧。

注意：这是在声明的有限轮廓空间内的代数/锥分离合成，不构成任何解析数论意义上的突破。
"""

from __future__ import annotations

import re
import time
from fractions import Fraction
from typing import Any

from research.front2 import cegis_barrier

# 通用构造规则：与具体题目无关，只依赖字典大小。
# 叶子：`atom(k)` = 已有字典算子 k 的轮廓（不提供任何坐标投影/目标相关叶子）。
# 运算：取负、整数倍缩放（引入 1 个自由参数）、加、减、逐点乘积。
GENERIC_CONSTRUCTION_RULES: dict[str, Any] = {
    "leaf_kinds": ["atom"],
    "unary_ops": ["neg", "scale"],
    "binary_ops": ["add", "sub", "hadamard"],
    "scale_constants": [2, 3],
    # 解析可达性分层（规则级声明，非针对任何题目）：字典算子为 R0；线性组合保持 R0；
    # 逐点乘积（已知算子的双线性复合）记为 R1。
    "leaf_reachability": {"atom": "R0_classical_established"},
    "op_reachability": {"hadamard": "R1_known_local_reduction"},
}

DEFAULT_SEARCH_BUDGET: dict[str, Any] = {
    "max_expr_nodes": 7,
    "max_search_nodes": 20000,
    "max_abs_coefficient": 64,
}

_TIER_ORDER = ["R0_classical_established", "R1_known_local_reduction", "R2_open_or_unproved_conjecture", "insufficient_evidence"]

MAX_FORMULA_CHARS = 2048


def _synthesis_anti_cheat() -> dict[str, Any]:
    """合成/验真使用的固定反作弊配置：沿用 DEFAULT_ANTI_CHEAT，仅关闭“目标缩放复制”拒绝。

    理由见模块文档：叶子只限字典原子时，经通用运算恰好得到目标方向是合法构造（如实标注），
    而复杂度、有效分、系数上限、可达性等级、簿记投影等其余门禁全部保持默认值且不可由调用方修改。
    """
    cfg = dict(cegis_barrier.DEFAULT_ANTI_CHEAT)
    cfg["reject_target_scaled_copy"] = False
    return cfg


def _checked_search_budget(budget: dict[str, Any] | None) -> dict[str, Any]:
    """搜索预算只允许收紧：未知键或超过默认值的放宽一律拒绝。"""
    cfg = dict(DEFAULT_SEARCH_BUDGET)
    if not budget:
        return cfg
    unknown = set(budget) - set(DEFAULT_SEARCH_BUDGET)
    if unknown:
        raise ValueError(f"unknown search budget keys: {sorted(unknown)}")
    for key, value in budget.items():
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"search budget {key} must be a positive int")
        if value > int(DEFAULT_SEARCH_BUDGET[key]):
            raise ValueError(f"search budget {key}={value} exceeds the fixed default {DEFAULT_SEARCH_BUDGET[key]} (may only tighten)")
        cfg[key] = value
    return cfg


def _worst_tier(a: str, b: str) -> str:
    return a if _TIER_ORDER.index(a) >= _TIER_ORDER.index(b) else b


def _is_parallel(u: list[Fraction], v: list[Fraction]) -> bool:
    """u 是否为 v 的非零标量倍（含精确复制）。"""
    return cegis_barrier.is_scaled_copy(u, v)


def _rank(rows: list[list[Fraction]]) -> int:
    m = [list(r) for r in rows if any(x != 0 for x in r)]
    if not m:
        return 0
    rank = 0
    cols = len(m[0])
    for c in range(cols):
        piv = next((i for i in range(rank, len(m)) if m[i][c] != 0), None)
        if piv is None:
            continue
        m[rank], m[piv] = m[piv], m[rank]
        for i in range(len(m)):
            if i != rank and m[i][c] != 0:
                f = m[i][c] / m[rank][c]
                m[i] = [a - f * b for a, b in zip(m[i], m[rank])]
        rank += 1
        if rank == len(m):
            break
    return rank


def _in_span(v: list[Fraction], basis: list[list[Fraction]]) -> bool:
    return _rank(basis + [v]) == _rank(basis)


def target_direction_mod_dictionary(a: list[Fraction], target: list[Fraction], dictionary: list[list[Fraction]]) -> bool:
    """诊断：是否存在 λ≠0 使 a − λ·target ∈ span(D)。对任何单算子破障者恒为真（见模块文档），仅作报告。"""
    return _in_span(a, dictionary + [target]) and not _in_span(a, dictionary)


def _leaves(dictionary: list[list[Fraction]]) -> list[dict[str, Any]]:
    tier = GENERIC_CONSTRUCTION_RULES["leaf_reachability"]["atom"]
    return [
        {"formula": f"atom({k})", "profile": list(vec), "depth": 1, "nodes": 1, "params": 0, "tier": tier, "uses_atom": True}
        for k, vec in enumerate(dictionary)
    ]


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
    tier = _worst_tier(a["tier"], b["tier"])
    tier = _worst_tier(tier, GENERIC_CONSTRUCTION_RULES["op_reachability"].get(op, tier))
    return {"formula": f"{op}({a['formula']}, {b['formula']})", "profile": prof,
            "depth": max(a["depth"], b["depth"]) + 1, "nodes": a["nodes"] + b["nodes"] + 1,
            "params": a["params"] + b["params"], "tier": tier,
            "uses_atom": a["uses_atom"] or b["uses_atom"]}


_TOKEN_RE = re.compile(r"\s*(?:(?P<name>[a-z]+)|(?P<int>-?\d+)|(?P<p>[(),]))")


def _tokenize_formula(formula: str) -> list[str]:
    if not isinstance(formula, str) or not formula or len(formula) > MAX_FORMULA_CHARS:
        raise ValueError("formula must be a non-empty string within the length cap")
    pos = 0
    out: list[str] = []
    while pos < len(formula):
        m = _TOKEN_RE.match(formula, pos)
        if not m or m.end() == pos:
            if formula[pos:].strip() == "":
                break
            raise ValueError(f"unexpected character in formula at {pos}")
        out.append(m.group("name") or m.group("int") or m.group("p"))
        pos = m.end()
    return out


def evaluate_formula(formula: str, dictionary: list[list[Fraction]]) -> dict[str, Any]:
    """独立验真：只按通用构造规则从 AST 重算轮廓与元数据；未知叶子（如 unit/target）一律拒绝。"""
    toks = _tokenize_formula(formula)
    pos = 0

    def expect(t: str) -> None:
        nonlocal pos
        if pos >= len(toks) or toks[pos] != t:
            raise ValueError(f"formula parse error: expected {t!r}")
        pos += 1

    def parse(depth: int) -> dict[str, Any]:
        nonlocal pos
        if depth > 64:
            raise ValueError("formula nesting too deep")
        if pos >= len(toks):
            raise ValueError("formula truncated")
        name = toks[pos]
        pos += 1
        expect("(")
        if name == "atom":
            k = int(toks[pos])
            pos += 1
            expect(")")
            if not (0 <= k < len(dictionary)):
                raise ValueError(f"atom index {k} out of range")
            return _leaves(dictionary)[k]
        if name == "neg":
            e = parse(depth + 1)
            expect(")")
            return _combine_unary("neg", e)
        if name == "scale":
            c = int(toks[pos])
            pos += 1
            if c not in GENERIC_CONSTRUCTION_RULES["scale_constants"]:
                raise ValueError(f"scale constant {c} not in generic construction rules")
            expect(",")
            e = parse(depth + 1)
            expect(")")
            return _combine_unary("scale", e, c)
        if name in GENERIC_CONSTRUCTION_RULES["binary_ops"]:
            a = parse(depth + 1)
            expect(",")
            b = parse(depth + 1)
            expect(")")
            return _combine_binary(name, a, b)
        raise ValueError(f"primitive {name!r} is not an admissible generic construction rule")

    expr = parse(0)
    if pos != len(toks):
        raise ValueError("trailing tokens in formula")
    return expr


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
        # 不含任何已有算子的表达式视为簿记投影（叶子仅允许 atom 时不会出现，保留为防御）。
        "uses_bookkeeping_projection_only": not expr["uses_atom"],
        "dependency_tier": "unconditional",
    }


def _parse_problem(problem: dict[str, Any]) -> tuple[str, list[list[Fraction]], list[Fraction]]:
    allowed_keys = {"mode", "dictionary", "target", "dependency_tier"}
    extra = set(problem.keys()) - allowed_keys
    if extra:
        raise ValueError(f"autonomous synthesis input must not carry extra keys (preset answers?): {sorted(extra)}")
    mode = str(problem["mode"])
    if mode not in ("equality", "cone"):
        raise ValueError(f"mode must be 'equality' or 'cone', got {mode!r}")
    dict_vecs = [[cegis_barrier.parse_fraction(v) for v in item["profile"]] for item in problem["dictionary"]]
    target = [cegis_barrier.parse_fraction(v) for v in problem["target"]]
    return mode, dict_vecs, target


def verify_synthesized_operator(problem: dict[str, Any], formula: str) -> dict[str, Any]:
    """独立验真器：不接受任何自报轮廓/等级/复杂度，也不接受调用方预算，只接受 AST 公式并从题面字典重算一切。

    所有阈值取固定常量（`DEFAULT_SEARCH_BUDGET`、`_synthesis_anti_cheat()`），调用方无法放宽。
    """
    cfg = dict(DEFAULT_SEARCH_BUDGET)
    anti_cheat = _synthesis_anti_cheat()
    mode, dict_vecs, target = _parse_problem(problem)
    errors: list[str] = []
    try:
        expr = evaluate_formula(formula, dict_vecs)
    except (ValueError, IndexError) as exc:
        return {"verified": False, "errors": [f"formula rejected: {exc}"]}
    prof = expr["profile"]
    if any(abs(v) > Fraction(int(cfg["max_abs_coefficient"])) for v in prof):
        errors.append("coefficient cap exceeded")
    if expr["nodes"] > int(cfg["max_expr_nodes"]):
        errors.append("expression node budget exceeded")
    cand = _as_candidate(expr, 0)
    verify = cegis_barrier.run_cegis_analysis(
        {
            "spec_id": "e2-autonomous-synthesis-verify",
            "mode": mode,
            "dictionary": [{"profile": [cegis_barrier.fmt_fraction(v) for v in vec]} for vec in dict_vecs],
            "target": [cegis_barrier.fmt_fraction(v) for v in target],
            "candidates": [cand],
            "anti_cheat": anti_cheat,
        }
    )
    ev = verify["candidates"][0]
    if not (verify["initial_barrier"]["status"] == "barrier_found" and verify["initial_barrier"]["verification"]["verified"]):
        errors.append("no verified initial barrier")
    if ev["classification"] != "admissible_candidate" or not ev["passes_separation"]:
        errors.append(f"cegis_barrier classification={ev['classification']}")
    if verify["closure"]["status"] != "barrier_broken_by_admissible" or not (
        verify["closure"]["certificate"] and verify["closure"]["certificate"]["verified"]
    ):
        errors.append(f"closure status={verify['closure']['status']}")
    return {
        "verified": not errors,
        "errors": errors,
        "recomputed": {
            "formula": expr["formula"],
            "profile": cand["profile"],
            "ast_depth": expr["depth"],
            "node_count": expr["nodes"],
            "free_params": expr["params"],
            "analytic_reachability_tier": expr["tier"],
        },
        "engine": verify["engine"],
        "classification": ev["classification"],
        "dot_product": ev["dot_product"],
        "closure_status": verify["closure"]["status"],
        "closure_certificate_verified": bool(verify["closure"]["certificate"] and verify["closure"]["certificate"]["verified"]),
        "anti_cheat_budget": verify["anti_cheat_budget"],
        "equals_target": prof == target,
        "parallel_to_target": _is_parallel(prof, target),
        "target_direction_mod_dictionary": target_direction_mod_dictionary(prof, target, dict_vecs),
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
    mode, dict_vecs, target = _parse_problem(problem)
    cfg = _checked_search_budget(budget)
    anti_cheat = _synthesis_anti_cheat()
    max_nodes = min(int(cfg["max_expr_nodes"]), int(anti_cheat["max_node_count"]))
    max_depth = int(anti_cheat["max_ast_depth"])
    max_params = int(anti_cheat["max_free_params"])
    coef_cap = Fraction(int(cfg["max_abs_coefficient"]))
    max_search = int(cfg["max_search_nodes"])

    t0 = time.perf_counter()
    synth = (
        cegis_barrier.synthesize_equality_barrier(dict_vecs, target)
        if mode == "equality"
        else cegis_barrier.synthesize_farkas_cone_barrier(dict_vecs, target)
    )
    y = synth["separator"]
    rejections: dict[str, int] = {
        "coefficient_cap": 0,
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

    by_size: dict[int, list[dict[str, Any]]] = {1: _leaves(dict_vecs)}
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
        cand = _as_candidate(expr, expanded)
        ev = cegis_barrier.evaluate_candidate_operator(cand, y, mode, anti_cheat, target)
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
        report["note"] = (
            "预算内未合成出可放行且闭合的新算子（叶子仅限字典原子；若所有字典原子在目标所需坐标上恒为 0，"
            "线性组合与逐点乘积都无法到达目标方向，属结构性阴性结果）"
        )
        return report

    # 独立复核：只把 AST 公式交给验真器，由其从题面重算一切后再交 cegis_barrier 全流程。
    verification = verify_synthesized_operator(problem, found["candidate"]["human_readable_formula"])
    report["synthesized"] = {
        "formula": found["candidate"]["human_readable_formula"],
        "profile": found["candidate"]["profile"],
        "ast_depth": found["candidate"]["ast_depth"],
        "node_count": found["candidate"]["node_count"],
        "free_params": found["candidate"]["free_params"],
        "analytic_reachability_tier": found["candidate"]["analytic_reachability_tier"],
        "dot_product_with_separator": found["dot_product"],
        "effective_score": found["evaluation"]["effective_score"],
        "equals_target": verification.get("equals_target", False),
        "parallel_to_target": verification.get("parallel_to_target", False),
        "simplest_in_search_order": True,
    }
    report["independent_verification"] = verification
    report["passed"] = bool(verification["verified"]) and verification["recomputed"]["profile"] == found["candidate"]["profile"]
    return report
