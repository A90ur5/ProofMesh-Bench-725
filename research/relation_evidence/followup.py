"""把证据不足的结果写成可直接开单的最小问题描述。只写草稿，不联网、不发布。"""

from __future__ import annotations

import json
from typing import Any

from .contract import digest

_ADD_EVIDENCE = "在 `evidence` 中加入新的可见声明后，同一目标与候选返回 `supported`。"
_OTHER_CANDIDATE = "换用另一条可见声明作候选，同一目标返回 `supported`。只向 `evidence` 添加声明不会改变本条结果。"
_MORE_BUDGET = "提高 `budget` 后得到确定结论。在此之前不作任何数学判断。"

# 原因 → (已试方法, 验收办法)
_BY_REASON = {
    "open_premises": ("结论可以匹配，但有前提没有来源。", _ADD_EVIDENCE),
    "open_after_rewrite": ("候选等式可以把目标改写一次，之后仍有未决部分。", _ADD_EVIDENCE),
    "premise_restates_goal": ("能找到的补证本身就是目标，候选没有带来进展。", _ADD_EVIDENCE),
    "conclusion_mismatch": ("直接匹配（含 iff 两个方向和等式换边）与单次改写都不适用。", _OTHER_CANDIDATE),
    "converse_only": ("现有假设只匹配候选的结论，目标是候选的前提。单向定理不能反用。", _OTHER_CANDIDATE),
    "budget_exhausted": ("超出搜索预算，未得出结论。", _MORE_BUDGET),
    "process_timeout": ("核验进程超时，未得出结论。", _MORE_BUDGET),
    "candidate_statement_withheld": ("候选的陈述处于遮蔽状态，未读取。", "候选改为直接给出待核对的陈述，而不是被隐藏声明的名字。"),
}


def first_missing(r: dict[str, Any]) -> str:
    """一句话说明首个缺失条件。"""
    if r["open_premises"]:
        o = r["open_premises"][0]
        return f"`{o['premise']}`：`{o['type']}`（{o['reason']}）"
    if r["reason"] in ("conclusion_mismatch", "converse_only"):
        return f"候选结论 `{r['candidate_conclusion']}` 不能推进目标 `{r['conclusion']}`"
    return _BY_REASON.get(r["reason"], (f"`{r['reason']}`", ""))[0]


def drafts(request: dict[str, Any], result: dict[str, Any]) -> list[dict[str, str]]:
    if result["request_sha256"] != digest(request):
        raise ValueError("result does not belong to this request")
    queries = {q["id"]: q for q in request["queries"]}
    return [
        {"id": r["id"], "markdown": _draft(request, queries[r["id"]], r, result["slot"])}
        for r in result["results"] if r["verdict"] == "insufficient"
    ]


def document(items: list[dict[str, str]]) -> str:
    """全部草稿合成一个文件，重跑即整体替换，不会残留旧草稿。"""
    if not items:
        return "没有证据不足的案例。\n"
    return "\n---\n\n".join(d["markdown"] for d in items)


def _where(ref: dict[str, Any]) -> str:
    if ref.get("withheld"):
        return f"`{ref['name']}`（陈述未读取）"
    if not ref.get("known"):
        return f"`{ref['name']}`（Lean 自带库或未找到）"
    return f"`{ref['name']}`（`{ref['path']}:{ref['line']}`）"


def _draft(request: dict[str, Any], q: dict[str, Any], r: dict[str, Any], slot: dict[str, Any]) -> str:
    single = {k: v for k, v in request.items() if k != "note"} | {"queries": [q]}
    tried, acceptance = _BY_REASON.get(r["reason"], (f"结果为 `{r['reason']}`。", _ADD_EVIDENCE))
    missing = [f"- `{o['premise']}`：`{o['type']}`（{o['reason']}）" for o in r["open_premises"]] or [f"- {first_missing(r)}"]
    found = [f"- `{p['premise']}`：{p['source']} `{p['name']}`" for p in r["premises"]] or ["- 无"]
    evidence = r["evidence_allowed"]
    return "\n".join([
        f"# 补证：`{r['candidate']['name'].rsplit('.', 1)[-1]}` 用于 `{r['goal']['name'].rsplit('.', 1)[-1]}`", "",
        f"查询 `{r['id']}`。证据不足不表示命题为假。", "",
        "## 定位", "",
        f"- 目标：{_where(r['goal'])}", f"- 候选：{_where(r['candidate'])}",
        f"- 槽位：`{slot['slot_id']}`，Lean {slot['lean_version']}", "",
        "## 缺失的证据", "", *missing, "",
        "## 已试方法", "",
        f"- {tried}（`{r['reason']}`）",
        f"- 除目标自身假设外，允许使用 {len(evidence)} 条补证声明，见复现请求的 `evidence`。", "",
        "已有来源的前提：", "", *found, "",
        "## 复现", "", "把以下内容存为 `request.json`：", "",
        "```json", json.dumps(single, ensure_ascii=False), "```", "",
        "```sh", "python3 -m research.relation_evidence.cli check --request request.json --out-dir out", "```", "",
        "## 验收", "", f"- {acceptance}",
        "- 不得依赖被隐藏的声明或目标自身，公理仅限 `propext`、`Classical.choice`、`Quot.sound`。",
        "- 若该步在数学上不成立，提交反例或前提的否定，并说明适用范围。", "",
    ])
