"""闭合推导的独立核验器（与 `discovery` 的搜索代码路径完全分离）。

只读取路线输出的 `derivation = {conclusion, steps}` 与原始输入（已知事实、图谱定理），逐步复核：
1. 步骤按 `step_id = 0, 1, 2, …` 顺序排列；每步前提只能引用**更早**的步骤（无环、良基）；
2. `available_fact` 叶子必须正是输入的已知事实之一；
3. `theorem` 步骤必须对应图谱中真实存在的定理，其结论与该步陈述一致，且前提引用与定理前提
   **逐一、全部**对应（AND 语义：缺任何一个前提都判失败）；
4. 最后一步陈述等于目标 G；
5. 无前提定理不视为已证（与 `derive_closure` 共用 `ir.REQUIRE_NONEMPTY_PREMISES` 规则）；
6. 图谱中 `node_id` 必须唯一（重复即整体拒绝，不允许“后者覆盖前者”）。

陈述比较采用**双重判等**：既要求 `ir.normalize_statement_strict` 相等，又要求本模块独立实现的
保守记号比较（仅做 Unicode NFC、剔除控制字符、空白折叠后逐记号精确比较，不做任何 α-重命名、
括号剥离或比较式改写）相等；两者任一不一致即判失败（fail-closed），因此归一化器自身的缺陷
（例如 α-捕获）不能同时骗过搜索与验真。
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from typing import Any

from .ir import REQUIRE_NONEMPTY_PREMISES, normalize_statement_strict, validate_theorem_node_fields

MAX_DERIVATION_STEPS = 100_000


# 多字符 ASCII 记号优先整体切分（`<=` 不拆成 `<` + `=`，因此 `a < = b` 与 `a <= b` 不等）。
_CONSERVATIVE_TOKEN_RE = re.compile(r"<->|<=>|->|=>|<=|>=|!=|/\\|\\/|:=|\w+|[^\w\s]")
# 纯记号别名（本模块独立维护，不与 ir 的严格归一化共用）：只统一同一记号的不同写法，
# 不做 α-改名、交换律、比较方向翻转或整数边界合并。
_CONSERVATIVE_ALIASES = {
    "→": "->", "⟶": "->", "=>": "->",
    "↔": "<->", "<=>": "<->", "⟷": "<->",
    "∧": "/\\", "∨": "\\/",
    "¬": "~",
    "≤": "<=", "≥": ">=", "≠": "!=",
    "∀": "forall", "∃": "exists",
    "ℕ": "Nat", "ℤ": "Int", "ℚ": "Rat", "ℝ": "Real", "ℂ": "Complex",
}


def _strip_outer_parens(toks: list[str]) -> list[str]:
    while len(toks) >= 2 and toks[0] == "(" and toks[-1] == ")":
        depth = 0
        for i, tok in enumerate(toks):
            depth += tok == "("
            depth -= tok == ")"
            if depth == 0 and i < len(toks) - 1:
                return toks  # 首个括号在末尾之前就闭合：不是包裹整体的冗余括号
        toks = toks[1:-1]
    return toks


_QUOTED_RE = re.compile(r'"(?:[^"\\]|\\.)*"')


def _split_quoted(s: str) -> list[tuple[bool, str]] | None:
    """独立于 `ir` 的字面量切分：`"…"`（含 `\\` 转义）原样保留；残留未闭合引号返回 `None`。"""
    out: list[tuple[bool, str]] = []
    pos = 0
    for m in _QUOTED_RE.finditer(s):
        if '"' in s[pos : m.start()]:
            return None
        out.append((False, s[pos : m.start()]))
        out.append((True, m.group(0)))
        pos = m.end()
    if '"' in s[pos:]:
        return None
    out.append((False, s[pos:]))
    return out


def conservative_statement_key(text: str) -> tuple[str, ...]:
    """独立于 `ir` 的保守判等键：NFC + 剔除控制/格式字符 + 纯记号别名 + 剥最外层冗余括号后逐记号精确比较
    （大小写、下标、绑定变量名、操作数顺序、比较方向均保留）。"""
    s = unicodedata.normalize("NFC", str(text))
    s = "".join(" " if ch.isspace() else ch for ch in s if unicodedata.category(ch) not in ("Cc", "Cf", "Co", "Cs", "Cn"))
    s = s.strip().rstrip(".;, ")
    if "--" in s:
        # Lean 行注释记号：保守键 fail-closed，只与逐字相同（经 NFC/去控制字符）的输入相等。
        return ("\x00lean_comment_raw", s)
    if '"' in s:
        # 字符串字面量：内容原样作为单个记号（不改空白/大小写/转义）；引号未闭合则整体逐字比较。
        lits = _split_quoted(s)
        if lits is None:
            return ("\x00quoted_raw", s)
        toks = []
        for is_lit, seg in lits:
            toks.extend([seg] if is_lit else [_CONSERVATIVE_ALIASES.get(t, t) for t in _CONSERVATIVE_TOKEN_RE.findall(seg)])
        return tuple(_strip_outer_parens(toks))
    toks = [_CONSERVATIVE_ALIASES.get(t, t) for t in _CONSERVATIVE_TOKEN_RE.findall(s)]
    return tuple(_strip_outer_parens(toks))


def _key(text: str) -> tuple[str, tuple[str, ...]]:
    return (normalize_statement_strict(text), conservative_statement_key(text))


def duplicate_node_ids(nodes: list[Any]) -> list[str]:
    """返回图谱中重复出现的 `node_id`（排序去重）；空列表表示全部唯一。"""
    counts = Counter(_node_view(n)[0] for n in nodes)
    return sorted(k for k, c in counts.items() if c > 1)


def _node_view(node: Any) -> tuple[str, list[str], str]:
    nid, prem, conc, _ = validate_theorem_node_fields(node)  # 畸形节点统一抛 ValueError
    return nid, prem, conc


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

    try:
        dups = duplicate_node_ids(nodes)
    except (ValueError, KeyError, AttributeError, TypeError) as exc:
        return {"ok": False, "errors": [f"图谱节点结构无效: {exc!r}"], "leaf_facts": [], "theorem_node_ids": []}
    if dups:
        return {
            "ok": False,
            "errors": [f"图谱 node_id 重复: {dups}（拒绝：重复节点会让引用歧义）"],
            "leaf_facts": [],
            "theorem_node_ids": [],
        }
    facts = {_key(f) for f in available_facts}
    index: dict[str, tuple[list[tuple[str, tuple[str, ...]]], tuple[str, tuple[str, ...]]]] = {}
    for n in nodes:
        nid, prem, conc = _node_view(n)
        index[nid] = ([_key(p) for p in prem], _key(conc))

    norms: list[tuple[str, tuple[str, ...]]] = []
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
        norm = _key(fact)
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
                if REQUIRE_NONEMPTY_PREMISES and not ref_prem:
                    errors.append(f"steps[{pos}] 引用的定理 {nid} 无前提：无前提节点不视为已证（与 derive_closure 一致）")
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

    if not errors and norms[-1] != _key(goal):
        errors.append("最后一步不是目标 G")
    return {"ok": not errors, "errors": errors, "leaf_facts": leaves, "theorem_node_ids": used}
