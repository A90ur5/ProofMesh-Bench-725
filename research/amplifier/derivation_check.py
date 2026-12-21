"""闭合推导的独立核验器（与 `discovery` 的搜索代码路径完全分离）。

只读取路线输出的 `derivation = {conclusion, steps}` 与原始输入（已知事实、图谱定理），逐步复核：
1. 步骤按 `step_id = 0, 1, 2, …` 顺序排列；每步前提只能引用**更早**的步骤（无环、良基）；
2. `available_fact` 叶子必须正是输入的已知事实之一；
3. `theorem` 步骤必须对应图谱中真实存在的定理，其结论与该步陈述一致，且前提引用与定理前提
   **逐一、全部**对应（AND 语义：缺任何一个前提都判失败）；
4. 最后一步陈述等于目标 G。
事实比较只用严格归一化（不折叠大小写/下标、不合并整数字面量边界、`decl:` 逐字匹配）。
"""

from __future__ import annotations

from typing import Any

from .ir import normalize_statement_strict

MAX_DERIVATION_STEPS = 100_000


def _node_view(node: Any) -> tuple[str, list[str], str]:
    if isinstance(node, dict):
        return str(node["node_id"]), [str(p) for p in node.get("premises", [])], str(node["conclusion"])
    return str(node.node_id), [str(p) for p in node.premises], str(node.conclusion)


def verify_derivation(
    derivation: Any,
    *,
    goal: str,
    available_facts: list[str],
    nodes: list[Any],
) -> dict[str, Any]:
    """返回 `{ok, errors, leaf_facts, theorem_node_ids}`；`ok` 仅在全部检查通过时为真。"""
    errors: list[str] = []
    if not isinstance(derivation, dict) or not isinstance(derivation.get("steps"), list):
        return {"ok": False, "errors": ["derivation 缺失或 steps 不是列表"], "leaf_facts": [], "theorem_node_ids": []}
    steps = derivation["steps"]
    if not steps or len(steps) > MAX_DERIVATION_STEPS:
        return {"ok": False, "errors": ["derivation.steps 为空或过大"], "leaf_facts": [], "theorem_node_ids": []}

    facts = {normalize_statement_strict(f) for f in available_facts}
    index: dict[str, tuple[list[str], str]] = {}
    for n in nodes:
        nid, prem, conc = _node_view(n)
        index[nid] = ([normalize_statement_strict(p) for p in prem], normalize_statement_strict(conc))

    norms: list[str] = []
    leaves: list[str] = []
    used: list[str] = []
    for pos, step in enumerate(steps):
        if not isinstance(step, dict) or step.get("step_id") != pos:
            errors.append(f"steps[{pos}] 缺失或 step_id 不连续")
            break
        fact = step.get("fact")
        if not isinstance(fact, str) or not fact.strip():
            errors.append(f"steps[{pos}] 缺少陈述")
            break
        norm = normalize_statement_strict(fact)
        source = step.get("source")
        if source == "available_fact":
            if norm not in facts:
                errors.append(f"steps[{pos}] 声称已知事实，但 {fact!r} 不在输入事实中")
            leaves.append(fact)
        elif source == "theorem":
            nid = str(step.get("node_id", ""))
            ref = index.get(nid)
            if ref is None:
                errors.append(f"steps[{pos}] 引用的定理 {nid!r} 不在图谱中")
            else:
                ref_prem, ref_conc = ref
                if ref_conc != norm:
                    errors.append(f"steps[{pos}] 陈述与定理 {nid} 的结论不一致")
                ids = step.get("premise_step_ids")
                if not isinstance(ids, list) or len(ids) != len(ref_prem):
                    errors.append(f"steps[{pos}] 前提引用数与定理 {nid} 的前提数不一致（AND 语义要求全部前提）")
                else:
                    for k, (sid, want) in enumerate(zip(ids, ref_prem)):
                        if not isinstance(sid, int) or isinstance(sid, bool) or not (0 <= sid < pos):
                            errors.append(f"steps[{pos}] 前提 {k} 引用非更早步骤 {sid!r}（循环或前向引用）")
                        elif norms[sid] != want:
                            errors.append(f"steps[{pos}] 前提 {k} 引用的步骤陈述与定理 {nid} 的前提不符")
                used.append(nid)
        else:
            errors.append(f"steps[{pos}] 未知来源 {source!r}")
        norms.append(norm)

    if not errors and norms[-1] != normalize_statement_strict(goal):
        errors.append("最后一步不是目标 G")
    return {"ok": not errors, "errors": errors, "leaf_facts": leaves, "theorem_node_ids": used}
