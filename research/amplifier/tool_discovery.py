"""#26 v2.1 M2 独立模块：四态障碍分流判决器 + Mathematical Tool Discovery。

核心规则：
1. **四态 `Gap-vs-Invention Arbiter`（允许“不确定”）**：
   - `TOOL_FOUND`：存在闭合组合路径；
   - `MISSING_BRIDGE_LEMMA`：存在通过 `V4` 实质降难审计的非平凡桥接缺口；
   - `STRUCTURAL_LIMIT_EVIDENCED`：携带实证依据（精确有理数分离向量 `y`、
     精确指数赤字报告或命中死因账本 `BARRIER` 证据）表明现有字典存在结构性限制；
   - `INSUFFICIENT_INFO_EXPLORE`：未搜到且无实证障碍依据，留在 `L2` 继续探索。
2. **硬门禁**：仅当 `arbiter_state == "STRUCTURAL_LIMIT_EVIDENCED"` 且实证非空时，
   才允许启动 `Mathematical Tool Discovery` 研发新数学工具。
3. **直接复用仓内精确有理数引擎**（零重复造轮子）：
   - 通道 A：`research.front2.cegis_barrier` 精确 `Fraction` 超平面/Farkas 障碍证书；
   - 通道 B：`research.front2.dual_rep_tracker` 精确 `Fraction` 双重表示与损耗分析；
   - 通道 C：跨领域机制迁移与反例修正提案生成。
"""

from __future__ import annotations

from fractions import Fraction
from typing import Any

from research.front2 import cegis_barrier, dual_rep_tracker

from .ir import build_proposal_ir


def arbitrate_obstacle(
    *,
    discovery_result: dict[str, Any] | None = None,
    barrier_evidence: list[dict[str, Any]] | None = None,
    dual_rep_report: dict[str, Any] | None = None,
    ledger_barrier_hits: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """执行四态障碍分流判决，严禁在无证据时过早宣称需发明新数学。"""
    disc = discovery_result or {}

    if disc.get("has_closed_route"):
        return {
            "arbiter_state": "TOOL_FOUND",
            "tool_discovery_allowed": False,
            "structural_evidence": [],
            "reason": "Route Discovery Engine 已找到闭合组合路径，无需发明新工具",
        }

    evidence_items: list[str] = []
    for ev in barrier_evidence or []:
        if ev.get("status") == "barrier_found" and ev.get("separator") is not None:
            mode = ev.get("mode", "cone")
            evidence_items.append(f"exact_dual_barrier({mode}): verified separator vector y")
    if dual_rep_report:
        int_rep = dual_rep_report.get("domains", {}).get("integers", {})
        if int_rep and not int_rep.get("meets_target", True):
            deficit = int_rep.get("exponent_deficit", "unknown")
            evidence_items.append(f"exact_exponent_deficit(integers): deficit={deficit}")
    for hit in ledger_barrier_hits or []:
        if hit.get("status") in ("BARRIER", "FALSE"):
            evidence_items.append(f"ledger_{hit['status']}:{hit.get('id', 'unknown')}")

    if evidence_items:
        return {
            "arbiter_state": "STRUCTURAL_LIMIT_EVIDENCED",
            "tool_discovery_allowed": True,
            "structural_evidence": evidence_items,
            "reason": "已具备可复核的结构性限制实证依据，允许切入 Mathematical Tool Discovery",
        }

    if disc.get("has_nontrivial_bridge"):
        return {
            "arbiter_state": "MISSING_BRIDGE_LEMMA",
            "tool_discovery_allowed": False,
            "structural_evidence": [],
            "reason": "两端已有可用工具并合成通过 V4 审计的局部桥接缺口，应优先攻克连接引理",
        }

    return {
        "arbiter_state": "INSUFFICIENT_INFO_EXPLORE",
        "tool_discovery_allowed": False,
        "structural_evidence": [],
        "reason": "未找到闭合路径且暂无结构性限制实证依据；严禁宣称需发明新数学，留在 L2 继续探索",
    }


def _discover_operator_breaking_barrier(
    barrier_spec: dict[str, Any],
    candidate_operators: list[dict[str, Any]],
) -> dict[str, Any]:
    """通道 A：调用 `cegis_barrier` 求出精确分离向量 `y`，筛选破障新算子。"""
    analysis = cegis_barrier.run_cegis_analysis(barrier_spec)
    barrier = analysis["initial_barrier"]
    mode = barrier_spec.get("mode", "cone")
    if barrier["status"] != "barrier_found":
        return {
            "channel": "barrier_certificate_operator",
            "barrier_status": barrier["status"],
            "verified": barrier["verification"]["verified"],
            "separator": None,
            "breaking_operators": [],
            "proposals": [],
        }

    y_vec = [cegis_barrier.parse_fraction(v) for v in barrier["separator"]]
    breaking: list[dict[str, Any]] = []
    proposals: list[dict[str, Any]] = []
    for cand in candidate_operators:
        prof = [cegis_barrier.parse_fraction(v) for v in cand["profile"]]
        if len(prof) != len(y_vec):
            continue
        score = cegis_barrier.dot(y_vec, prof)
        breaks = (score != 0) if mode == "equality" else (score > 0)
        if not breaks:
            continue
        name = str(cand.get("name") or "unnamed_operator")
        desc = str(cand.get("description") or f"新算子 {name}")
        rec = {
            "name": name,
            "inner_product_with_y": cegis_barrier.fmt_fraction(score),
            "mode": mode,
            "profile": [cegis_barrier.fmt_fraction(v) for v in prof],
            "breaks_barrier": True,
            "description": desc,
        }
        breaking.append(rec)
        proposals.append(
            build_proposal_ir(
                title=f"破障新算子：{name}",
                natural_summary=(
                    f"基于精确有理数分离向量 y（{mode} 障碍证书），算子 {name} 满足 "
                    f"<y, a_new> = {cegis_barrier.fmt_fraction(score)}，打破原有限字典障碍。"
                ),
                tactic_tag="T2",
                assumptions=list(cand.get("assumptions", [])),
                candidate_refs=list(cand.get("candidate_refs", [])),
                delta_claim=f"突破 {mode} 分离向量 y：⟨y, a_new⟩ = {cegis_barrier.fmt_fraction(score)}",
                autonomy_level="L2",
            )
        )

    return {
        "channel": "barrier_certificate_operator",
        "barrier_status": barrier["status"],
        "verified": barrier["verification"]["verified"],
        "separator": [cegis_barrier.fmt_fraction(v) for v in y_vec],
        "breaking_operators": breaking,
        "proposals": proposals,
    }


def _discover_dual_representation_upgrade(dual_rep_spec: dict[str, Any]) -> dict[str, Any]:
    """通道 B：调用 `dual_rep_tracker` 定位最大指数损耗步与互补表示缺口。"""
    report = dual_rep_tracker.run_dual_rep_analysis(dual_rep_spec)
    int_dom = report["domains"]["integers"]
    ff_dom = report["domains"]["function_field"]

    bottlenecks: list[dict[str, Any]] = []
    proposals: list[dict[str, Any]] = []
    for trace in int_dom["representations"]:
        worst_loss = Fraction(0, 1)
        worst_step: dict[str, Any] | None = None
        for step in trace["steps"]:
            loss = dual_rep_tracker.parse_fraction(step.get("delta_theta", "0"))
            if loss > worst_loss:
                worst_loss = loss
                worst_step = step
        if worst_step is not None:
            hint = str(worst_step.get("replacement_hint") or "替换为保留符号的互补表示估计")
            bottlenecks.append(
                {
                    "rep": trace["rep"],
                    "worst_rule": worst_step["rule"],
                    "delta_theta": dual_rep_tracker.fmt_fraction(worst_loss),
                    "replacement_hint": hint,
                }
            )
            proposals.append(
                build_proposal_ir(
                    title=f"双重表示优化：{trace['rep']} 瓶颈 {worst_step['rule']}",
                    natural_summary=(
                        f"整数世界表示 {trace['rep']} 的最大损耗步为 {worst_step['rule']} "
                        f"(Δθ = {dual_rep_tracker.fmt_fraction(worst_loss)})；建议：{hint}。"
                    ),
                    tactic_tag="T2",
                    assumptions=[],
                    delta_claim=(
                        f"替换表示 {trace['rep']} 中的 {worst_step['rule']} "
                        f"（当前 Δθ={dual_rep_tracker.fmt_fraction(worst_loss)}），"
                        f"消除整数赤字 {int_dom['exponent_deficit']}"
                    ),
                    autonomy_level="L2",
                )
            )

    return {
        "channel": "dual_representation_and_inequality",
        "function_field_meets_target": ff_dom["meets_target"],
        "integers_meets_target": int_dom["meets_target"],
        "integers_exponent_deficit": int_dom["exponent_deficit"],
        "blocked_steps": int_dom["blocked_steps"],
        "bottlenecks": bottlenecks,
        "proposals": proposals,
    }


def _discover_cross_domain_transfer(transfer_notes: list[dict[str, Any]]) -> dict[str, Any]:
    """通道 C：跨领域机制迁移与反例驱动修正提案生成。"""
    proposals: list[dict[str, Any]] = []
    for note in transfer_notes:
        src_domain = str(note.get("source_domain") or "function_field")
        mechanism = str(note.get("mechanism") or "").strip()
        missing = list(note.get("missing_integer_conditions") or [])
        if not mechanism:
            continue
        proposals.append(
            build_proposal_ir(
                title=f"跨领域迁移：{src_domain} → integers ({mechanism[:32]})",
                natural_summary=(
                    f"提取 {src_domain} 机制“{mechanism}”，迁移至整数强哥猜尚缺条件："
                    + ("；".join(str(m) for m in missing) if missing else "待进一步形式化")
                ),
                tactic_tag="T4" if "mrt" in mechanism.lower() or "correlation" in mechanism.lower() else "T2",
                assumptions=[],
                delta_claim=f"跨领域迁移自 {src_domain}：{mechanism}",
                autonomy_level="L2",
            )
        )
    return {
        "channel": "cross_domain_transfer",
        "proposals": proposals,
    }


def discover_new_tools(
    *,
    arbiter_decision: dict[str, Any],
    barrier_spec: dict[str, Any] | None = None,
    candidate_operators: list[dict[str, Any]] | None = None,
    dual_rep_spec: dict[str, Any] | None = None,
    transfer_notes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """`Mathematical Tool Discovery` 入口（受四态判决硬门禁保护）。"""
    if arbiter_decision.get("arbiter_state") != "STRUCTURAL_LIMIT_EVIDENCED" or not arbiter_decision.get(
        "tool_discovery_allowed"
    ):
        return {
            "status": "blocked_by_arbiter",
            "arbiter_state": arbiter_decision.get("arbiter_state"),
            "reason": "四态判决器未给出带实证依据的 STRUCTURAL_LIMIT_EVIDENCED，拒绝过早启动新工具发明",
            "channels": [],
            "proposals": [],
        }

    channels: list[dict[str, Any]] = []
    all_proposals: list[dict[str, Any]] = []
    if barrier_spec is not None:
        ch_a = _discover_operator_breaking_barrier(barrier_spec, candidate_operators or [])
        channels.append(ch_a)
        all_proposals.extend(ch_a["proposals"])
    if dual_rep_spec is not None:
        ch_b = _discover_dual_representation_upgrade(dual_rep_spec)
        channels.append(ch_b)
        all_proposals.extend(ch_b["proposals"])
    if transfer_notes:
        ch_c = _discover_cross_domain_transfer(transfer_notes)
        channels.append(ch_c)
        all_proposals.extend(ch_c["proposals"])

    return {
        "status": "ok",
        "arbiter_state": arbiter_decision["arbiter_state"],
        "channels": channels,
        "proposals": all_proposals,
    }
