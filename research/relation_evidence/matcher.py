"""方案 A：受限结构匹配。

对 Lean 环境导出的类型树做一阶匹配，不展开定义，不检查类型和宇宙层级，也不搜索补证引理。
它只给出候选代换，永远不能单独构成证据；`supported` 只能来自方案 B 的内核复核。
"""

from __future__ import annotations

from typing import Any, Iterator

Tree = list
Subst = dict[int, Tree]


def _app(head: Tree, args: list[Tree]) -> Tree:
    if not args:
        return head
    if head[0] == "a":
        return ["a", head[1], *head[2:], *args]
    return ["a", head, *args]


def _has_loose_bvar(t: Any, depth: int = 0) -> bool:
    tag = t[0]
    if tag == "b":
        return t[1] >= depth
    if tag in ("lam", "pi"):
        return _has_loose_bvar(t[1], depth) or _has_loose_bvar(t[2], depth + 1)
    if tag == "let":
        return any(_has_loose_bvar(x, depth) for x in t[1:3]) or _has_loose_bvar(t[3], depth + 1)
    if tag == "a":
        return any(_has_loose_bvar(x, depth) for x in t[1:])
    if tag == "proj":
        return _has_loose_bvar(t[3], depth)
    return False


def match(pattern: Tree, target: Tree, subst: Subst) -> Subst | None:
    """把 `pattern` 中的 `["v", i]` 视为待定参数；`target` 中的 `["v", i]` 是目标自己的变量。"""
    tag = pattern[0]
    if tag == "v":
        bound = subst.get(pattern[1])
        if bound is not None:
            return subst if bound == target else None
        if _has_loose_bvar(target):
            return None
        return {**subst, pattern[1]: target}
    if tag == "a" and pattern[1][0] == "v" and target[0] == "a" and len(target) >= len(pattern):
        extra = len(target) - len(pattern)
        head = _app(target[1], target[2 : 2 + extra])
        pairs = [(pattern[1], head), *zip(pattern[2:], target[2 + extra :])]
    elif tag != target[0] or len(pattern) != len(target):
        return None
    elif tag in ("a", "lam", "pi", "let"):
        pairs = list(zip(pattern[1:], target[1:]))
    elif tag == "proj":
        if pattern[1:3] != target[1:3]:
            return None
        pairs = [(pattern[3], target[3])]
    else:
        return subst if pattern == target and tag != "?" else None
    for p, t in pairs:
        out = match(p, t, subst)
        if out is None:
            return None
        subst = out
    return subst


def _is(tree: Tree, name: str, arity: int) -> bool:
    return tree[0] == "a" and tree[1] == ["c", name] and len(tree) == arity + 2


def _directions(conclusion: Tree) -> Iterator[tuple[str, Tree, list[tuple[str, Tree]]]]:
    yield "direct", conclusion, []
    if _is(conclusion, "Iff", 2):
        yield "iff_mp", conclusion[3], [("iff_lhs", conclusion[2])]
        yield "iff_mpr", conclusion[2], [("iff_rhs", conclusion[3])]
    if _is(conclusion, "Eq", 3):
        yield "eq_symm", ["a", conclusion[1], conclusion[2], conclusion[4], conclusion[3]], []


def structural_match(candidate: dict[str, Any], goal: dict[str, Any]) -> dict[str, Any]:
    """返回 `full` / `partial` / `none`，附方向、代换和逐条前提。"""
    hyps = [(b["name"], b["tree"]) for b in goal["binders"] if b["role"] == "premise"]
    params = candidate["binders"]
    premises0 = [(b["name"], b["tree"], b["binder"]) for b in params if b["role"] == "premise"]
    variables = [i for i, b in enumerate(params) if b["role"] == "variable"]
    best: dict[str, Any] | None = None
    for direction, conclusion, extra in _directions(candidate["conclusion_tree"]):
        start = match(conclusion, goal["conclusion_tree"], {})
        if start is None:
            continue
        premises = premises0 + [(n, t, "explicit") for n, t in extra]

        def solve(i: int, subst: Subst, used: list[tuple[str, str | None]]) -> Iterator[tuple[Subst, list]]:
            if i == len(premises):
                yield subst, used
                return
            name, tree, _ = premises[i]
            for hyp, hyp_tree in hyps:
                out = match(tree, hyp_tree, subst)
                if out is not None:
                    yield from solve(i + 1, out, used + [(name, hyp)])
            yield from solve(i + 1, subst, used + [(name, None)])

        for steps, (subst, used) in enumerate(solve(0, start, [])):
            missing = [n for n, h in used if h is None]
            unknown = [params[i]["name"] for i in variables if i not in subst]
            found = {
                "status": "full" if not missing and not unknown else "partial",
                "direction": direction,
                "premise_sources": {n: h for n, h in used},
                "missing_premises": missing,
                "undetermined_variables": unknown,
            }
            if best is None or len(missing) + len(unknown) < len(best["missing_premises"]) + len(
                best["undetermined_variables"]
            ):
                best = found
            if found["status"] == "full" or steps >= 2000:
                break
        if best and best["status"] == "full":
            break
    return best or {"status": "none"}
