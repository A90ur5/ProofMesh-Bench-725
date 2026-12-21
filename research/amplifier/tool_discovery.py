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
   - 通道 C：跨领域机制迁移与反例修正提案生成；
   - 通道 D（M3）：反例驱动收紧——仅使用已核验反例，以精确有理数把命题参数适用区间收紧到
     包含锚点且排除全部反例的最大子区间，产出带具体 `delta_claim` 的 `ProposalIR`；
   - 通道 E（M3）：L2 硬预算下调用真实 `pm-math-core`（`--binary` → `PM_MATH_CORE_BIN` →
     Cargo 目标目录 → `PATH` 探测），每次执行绑定 `verifier_receipt`（配置/结果摘要、二进制摘要、
     独立重跑核验）；旧 Buchstab/Harman 代理输出保持 `v3_eligible=false`，绝不升格为提案。
"""

from __future__ import annotations

import hashlib
import os
import shutil
from fractions import Fraction
from pathlib import Path
from typing import Any

from research.front2 import cegis_barrier, dual_rep_tracker

from .contracts_bridge import load_contract
from .ir import build_proposal_ir, canonical_json_bytes, sha256_hex

LEGACY_PROXY_RUNNER_KINDS = frozenset({"math_v2_sieve_deficit", "math_v4_harman_optimize"})
DEFAULT_L2_PROBE_BUDGET = {"max_jobs": 4, "max_total_timeout_secs": 600}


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


COUNTEREXAMPLE_CONFIRMED = "counterexample_confirmed"


def counterexample_receipt_check(ce: dict[str, Any], *, claim_id: str, parameter: str) -> str | None:
    """核对反例的核验回执；通过返回 None，否则返回拒绝原因。

    不采信自报的 `verified=True`：反例必须携带 `verifier_receipt` 对象，其规范 JSON 的 SHA-256
    必须等于 `verifier_receipt_sha256`，且回执内容绑定同一 claim_id / parameter / value，
    verdict 为 `counterexample_confirmed`。注意这只是内容绑定（无密钥），不证明核验器本身可信。
    """
    if ce.get("verified") is False:
        return "unverified_counterexample"
    rc = ce.get("verifier_receipt")
    digest = ce.get("verifier_receipt_sha256")
    if not isinstance(rc, dict) or not isinstance(digest, str):
        return "verifier_receipt_missing"
    try:
        actual = sha256_hex(canonical_json_bytes(rc))
    except (TypeError, ValueError):
        return "verifier_receipt_not_canonical"
    if actual != digest:
        return "verifier_receipt_digest_mismatch"
    try:
        same_value = Fraction(str(rc.get("value"))) == Fraction(str(ce.get("value")))
    except (ValueError, ZeroDivisionError):
        same_value = False
    if (
        rc.get("claim_id") != claim_id
        or rc.get("parameter") != parameter
        or not same_value
        or rc.get("verdict") != COUNTEREXAMPLE_CONFIRMED
    ):
        return "verifier_receipt_binding_mismatch"
    return None


def _discover_counterexample_tightening(specs: list[dict[str, Any]]) -> dict[str, Any]:
    """通道 D：反例驱动收紧。只采信回执可核对（摘要+内容绑定）的精确有理数反例点。

    收紧后的区间只是“排除了已核验反例”的**猜想性收紧**（conjectured_tightening），并未证明新区间成立。
    """
    proposals: list[dict[str, Any]] = []
    tightenings: list[dict[str, Any]] = []
    for spec in specs:
        claim_id = str(spec.get("claim_id") or "").strip()
        param = str(spec.get("parameter") or "theta").strip()
        statement = str(spec.get("statement") or "").strip()
        lo_s, hi_s = spec["claimed_interval"]
        lo = Fraction(str(lo_s))
        hi = Fraction(str(hi_s))
        if not claim_id or not statement or lo > hi:
            raise ValueError("counterexample spec requires claim_id, statement and lo <= hi")
        anchor = Fraction(str(spec.get("anchor", lo_s)))
        if not lo <= anchor <= hi:
            raise ValueError("anchor must lie in claimed_interval")
        used: list[dict[str, Any]] = []
        ignored: list[dict[str, Any]] = []
        for ce in spec.get("counterexamples") or []:
            val = Fraction(str(ce["value"]))
            cid = str(ce.get("id") or "")
            reason = counterexample_receipt_check(ce, claim_id=claim_id, parameter=param)
            if reason is not None:
                ignored.append({"id": cid, "reason": reason})
                continue
            if not lo <= val <= hi:
                ignored.append({"id": cid, "reason": "outside_claimed_interval"})
                continue
            used.append({"id": cid, "value": val, "receipt": ce.get("verifier_receipt_sha256")})
        if not used:
            tightenings.append({"claim_id": claim_id, "status": "no_effective_counterexample", "ignored": ignored})
            continue
        if any(u["value"] == anchor for u in used):
            new_lo = new_hi = None
            status = "anchor_refuted"
        else:
            below = [u["value"] for u in used if u["value"] < anchor]
            above = [u["value"] for u in used if u["value"] > anchor]
            new_lo = max(below) if below else lo
            new_hi = min(above) if above else hi
            status = "conjectured_tightening"
        lo_open = new_lo is not None and any(u["value"] == new_lo for u in used)
        hi_open = new_hi is not None and any(u["value"] == new_hi for u in used)
        ce_text = ", ".join(f"{param}={u['value']}({u['id']})" for u in sorted(used, key=lambda x: x["value"]))
        if status == "conjectured_tightening":
            new_text = f"{'(' if lo_open else '['}{new_lo}, {new_hi}{')' if hi_open else ']'}"
            delta = (
                f"猜想性收紧：将 {claim_id} 的 {param} 适用区间由 [{lo}, {hi}] 收紧为 {new_text}，"
                f"排除已核验反例 {ce_text}（新区间成立性未证明）"
            )
        else:
            new_text = "∅"
            delta = f"锚点 {param}={anchor} 本身为已核验反例（{ce_text}），撤回 {claim_id} 的原表述"
        rec = {
            "claim_id": claim_id,
            "status": status,
            "parameter": param,
            "original_interval": [str(lo), str(hi)],
            "tightened_interval": None if status != "conjectured_tightening" else [str(new_lo), str(new_hi)],
            "tightening_kind": "conjectured_not_proved" if status == "conjectured_tightening" else "retraction",
            "open_lower": lo_open,
            "open_upper": hi_open,
            "counterexamples_used": [{"id": u["id"], "value": str(u["value"]), "receipt": u["receipt"]} for u in used],
            "ignored": ignored,
        }
        tightenings.append(rec)
        proposals.append(
            build_proposal_ir(
                title=f"反例驱动收紧：{claim_id}",
                natural_summary=f"原命题：{statement}。已核验反例 {ce_text} 落在原区间内；新区间 {new_text}。",
                tactic_tag="CUSTOM",
                assumptions=[f"{param} in {new_text}"],
                candidate_refs=[claim_id] + [u["id"] for u in used if u["id"]],
                delta_claim=delta,
                autonomy_level="L2",
            )
        )
    return {"channel": "counterexample_driven_tightening", "tightenings": tightenings, "proposals": proposals}


def _binary_resolution_source(explicit: str | None) -> str:
    if explicit:
        return "explicit_binary_arg"
    if os.environ.get("PM_MATH_CORE_BIN"):
        return "env_PM_MATH_CORE_BIN"
    target = Path(os.environ.get("CARGO_TARGET_DIR") or Path(__file__).resolve().parents[2] / "rust" / "target")
    if (target / "release" / ("pm-math-core.exe" if os.name == "nt" else "pm-math-core")).is_file():
        return "cargo_target_dir"
    if shutil.which("pm-math-core"):
        return "path_lookup"
    return "unresolved"


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _discover_math_core_probe(
    probe_spec: dict[str, Any],
    *,
    binary: str | None = None,
    budget: dict[str, int] | None = None,
) -> dict[str, Any]:
    """通道 E：L2 硬预算内运行真实 `pm-math-core` 并绑定 `verifier_receipt`。"""
    dispatch = load_contract("math_engine_v2_dispatch")
    bud = dict(DEFAULT_L2_PROBE_BUDGET)
    bud.update(budget or {})
    jobs = list(probe_spec.get("jobs") or [])
    verify = bool(probe_spec.get("verify", True))
    total_timeout = sum(int(j.get("timeout_secs", 0)) * (2 if verify else 1) for j in jobs)
    base = {"channel": "math_core_probe", "l2_budget": bud, "requested_jobs": len(jobs)}
    if len(jobs) > bud["max_jobs"] or total_timeout > bud["max_total_timeout_secs"]:
        return {
            **base,
            "status": "paused_budget_exceeded",
            "requested_total_timeout_secs": total_timeout,
            "receipts": [],
            "proposals": [],
        }
    for j in jobs:
        errs = dispatch.validate_job(j)
        if errs:
            raise ValueError("invalid math-core job: " + "; ".join(errs))
    source = _binary_resolution_source(binary)
    exe = dispatch.resolve_binary(Path(binary) if binary else None)
    if exe is None:
        return {**base, "status": "binary_unavailable", "binary_resolution": source, "receipts": [], "proposals": []}
    bin_sha = _file_sha256(exe)
    receipts: list[dict[str, Any]] = []
    proposals: list[dict[str, Any]] = []
    for job in jobs:
        res = dispatch.run_job(job, binary=exe)
        summary = res.get("summary") or {}
        verified = False
        verify_errs: list[str] = []
        if verify and res.get("ok"):
            verified, verify_errs = dispatch.verify_receipt(job, res, binary=exe)
        legacy = job["runner_kind"] in LEGACY_PROXY_RUNNER_KINDS
        v3_eligible = False if legacy else summary.get("v3_eligible")
        receipt = {
            "job_id": job["job_id"],
            "runner_kind": job["runner_kind"],
            "config_sha256": res["config_sha256"],
            "result_sha256": res["result_sha256"],
            "verdict": res["verdict"],
            "ok": bool(res.get("ok")),
            "evidence_level": res.get("evidence_level"),
            "trusted_execution": res.get("trusted_execution"),
            "binary_sha256": bin_sha,
            "binary_resolution": source,
            "rerun_verified": verified,
            "rerun_errors": verify_errs,
            "v3_eligible": v3_eligible,
            "legacy_proxy_only": legacy,
            "duration_ms": (res.get("metrics") or {}).get("duration_ms"),
        }
        receipts.append(receipt)
        if not res.get("ok") or legacy or v3_eligible is False or (verify and not verified):
            continue
        proposals.append(
            build_proposal_ir(
                title=f"pm-math-core 数值探针：{job['runner_kind']}",
                natural_summary=(
                    f"在 L2 硬预算内执行真实 pm-math-core（{job['runner_kind']}），verdict={res['verdict']}；"
                    "仅为数值证据（evidence_level=numerical），不构成定理。"
                ),
                tactic_tag="CUSTOM",
                assumptions=[],
                candidate_refs=[f"verifier_receipt:{res['result_sha256'][:16]}"],
                delta_claim=(
                    f"数值探针 {job['runner_kind']} verdict={res['verdict']}，"
                    f"result_sha256={res['result_sha256'][:16]} 经独立重跑复核一致"
                ),
                autonomy_level="L2",
            )
        )
    return {
        **base,
        "status": "executed",
        "binary_resolution": source,
        "binary_sha256": bin_sha,
        "receipts": receipts,
        "proposals": proposals,
    }


def discover_new_tools(
    *,
    arbiter_decision: dict[str, Any],
    barrier_spec: dict[str, Any] | None = None,
    candidate_operators: list[dict[str, Any]] | None = None,
    dual_rep_spec: dict[str, Any] | None = None,
    transfer_notes: list[dict[str, Any]] | None = None,
    counterexample_specs: list[dict[str, Any]] | None = None,
    math_core_probe: dict[str, Any] | None = None,
    math_core_binary: str | None = None,
    l2_probe_budget: dict[str, int] | None = None,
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
    if counterexample_specs:
        ch_d = _discover_counterexample_tightening(counterexample_specs)
        channels.append(ch_d)
        all_proposals.extend(ch_d["proposals"])
    if math_core_probe is not None:
        ch_e = _discover_math_core_probe(math_core_probe, binary=math_core_binary, budget=l2_probe_budget)
        channels.append(ch_e)
        all_proposals.extend(ch_e["proposals"])

    return {
        "status": "ok",
        "arbiter_state": arbiter_decision["arbiter_state"],
        "channels": channels,
        "proposals": all_proposals,
    }
