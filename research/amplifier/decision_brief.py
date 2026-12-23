"""单屏一页纸决策卡（1-Page Decision Brief）渲染器。"""

from __future__ import annotations

from typing import Any


def _format_triple_row(entry: dict[str, Any]) -> dict[str, Any]:
    triple = entry.get("triple") if isinstance(entry.get("triple"), dict) else {}
    exact_sig = str(
        triple.get("exact_signature")
        or entry.get("exact_signature")
        or entry.get("type_pretty")
        or ""
    ).strip()
    hyps = triple.get("expanded_hypotheses") or entry.get("expanded_hypotheses") or []
    prim_layer = str(
        triple.get("primitive_layer")
        or entry.get("primitive_layer")
        or ("primitive_only" if entry.get("primitive_only") else "non_primitive")
    )
    non_prim = triple.get("non_primitive_symbols") or entry.get("non_primitive_symbols") or []
    return {
        "qualified_name": str(entry.get("qualified_name") or entry.get("root") or "<unknown>"),
        "slot_id": str(entry.get("slot_id") or entry.get("module") or "<unknown>"),
        "exact_signature": exact_sig,
        "expanded_hypotheses": [str(h) for h in hyps],
        "primitive_layer": prim_layer,
        "non_primitive_symbols": [str(s) for s in non_prim],
    }


def render_decision_brief(
    route_ir: dict[str, Any],
    *,
    atlas_hits: list[dict[str, Any]] | None = None,
    max_triples: int = 5,
) -> dict[str, Any]:
    """输出单屏一页纸决策卡（结构化 JSON + Markdown 文本）。"""
    claim = route_ir["claim"]
    receipt = route_ir["verifier_receipt"]
    gate = receipt["autonomy_gate"]

    raw_items = list(claim.get("theorem_triples") or [])
    if not raw_items and atlas_hits:
        raw_items = list(atlas_hits)
    triples = [_format_triple_row(x) for x in raw_items[:max_triples]]

    # 按状态生成 2–3 个一键决策动作。
    if receipt["v4_trivial_bridge_detected"]:
        actions = [
            {"id": "revise_bridge", "label": "退回重写桥接引理（补足实质降难机制）"},
            {"id": "fold_barrier", "label": "折入死因簇并记录空心归约"},
        ]
    elif receipt["v5_cross_slot_unaligned"]:
        actions = [
            {"id": "rewrite_primitive", "label": "改写跨槽接口至原语层（Nat/Int/Rat/Real/Nat.Prime）"},
            {"id": "stay_single_slot", "label": "收敛至单一工具链槽位（如 openai/math v4.34.1）"},
            {"id": "fold_barrier", "label": "暂缓并归档至待对齐队列"},
        ]
    elif receipt["arbiter_state"] == "STRUCTURAL_LIMIT_EVIDENCED":
        actions = [
            {"id": "launch_tool_discovery", "label": "放行切入 Mathematical Tool Discovery"},
            {"id": "revise_hypotheses", "label": "修正假设或限定区间重试"},
            {"id": "fold_barrier", "label": "折入死因簇"},
        ]
    else:
        actions = [
            {"id": "approve_dispatch", "label": "放行派单（进入 ProofMesh 集群切片）"},
            {"id": "revise_hypotheses", "label": "修正假设或补充局部引理重试"},
            {"id": "fold_barrier", "label": "折入死因簇"},
        ]

    blocker_summary = receipt.get("killer_point")
    if not blocker_summary:
        if receipt["v4_trivial_bridge_detected"]:
            blocker_summary = "; ".join(receipt["v4_reasons"])
        elif receipt["v5_cross_slot_unaligned"]:
            blocker_summary = "V5 检测到跨槽非原语定义漂移风险（cross_slot_unaligned）"
        else:
            blocker_summary = "无致命反例；待人类确认假设强度与集群预算"

    lines = [
        f"# 一页纸决策卡 · `{claim['route_id']}`",
        "",
        f"- **战术标签**：`{claim['tactic_tag']}` · **自治等级**：`{gate['autonomy_level']}` · **判决**：`{gate['decision']}`",
        f"- **四态分流**：`{receipt['arbiter_state']}` · **允许切入新工具发明**：`{receipt['tool_discovery_allowed']}`",
        f"- **杀手点 / 唯一缺口**：{blocker_summary}",
        f"- **V1–V5**：V1={receipt['v1_scope_audit_ok']} | V2={receipt['v2_counterexample_ok']} | V3={receipt['v3_parity_constant_ok']} | V4_trivial={receipt['v4_trivial_bridge_detected']} | V5_unaligned={receipt['v5_cross_slot_unaligned']}",
        "",
        "## 命中签名三元组（最多 5 条）",
    ]
    if triples:
        for i, t in enumerate(triples, 1):
            hyps_txt = ", ".join(t["expanded_hypotheses"]) if t["expanded_hypotheses"] else "无隐式假设"
            lines.append(
                f"{i}. `{t['slot_id']}::{t['qualified_name']}` — `[{t['exact_signature']} | {hyps_txt} | {t['primitive_layer']}]`"
            )
    else:
        lines.append("- （暂无命中定理三元组）")

    lines.extend(["", "## 一键决策动作"])
    for a in actions:
        lines.append(f"- `{a['id']}`：{a['label']}")

    return {
        "route_id": claim["route_id"],
        "claim_sha256": route_ir["claim_sha256"],
        "arbiter_state": receipt["arbiter_state"],
        "autonomy_decision": gate["decision"],
        "requires_human": gate["requires_human"],
        "blocker_summary": blocker_summary,
        "triples": triples,
        "actions": actions,
        "markdown": "\n".join(lines) + "\n",
    }
