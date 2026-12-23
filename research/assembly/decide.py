"""四个场次（离线单轮、付费三组、两轮、公网）的开测判定建议。

只读三样东西：总装报告里的步骤结果、人工维护的门禁文件、可选的复跑对齐结果。不联网，不调用模型。
结论是建议，不是授权；本工具不开正式题、不部署、不启动任何付费调用。

- no_go：至少有一条负面事实（步骤失败、矩阵偏离、复跑不一致、所需门禁未满足）。
- conditional：没有负面事实，但证据不全（步骤没跑、没有复跑对齐、门禁快照未确认或过期等）。
- go：没有任何阻塞项。
"""

from __future__ import annotations

import datetime as _dt
from typing import Any

from .common import AssemblyError, digest
from .compare import COMPARISON_SCHEMA, check_report
from .steps import build_steps

GATES_SCHEMA = "pm725.assembly.gates/v1"
DECISION_SCHEMA = "pm725.assembly.decision/v1"
NEGATIVE, MISSING = "negative", "missing"


def _date(text: Any, what: str) -> _dt.date:
    try:
        return _dt.date.fromisoformat(text)
    except (TypeError, ValueError):
        raise AssemblyError(f"{what} must be a YYYY-MM-DD date, got {text!r}") from None


def check_gates(gates: Any) -> dict[str, Any]:
    if not isinstance(gates, dict) or gates.get("schema") != GATES_SCHEMA:
        raise AssemblyError(f"gates file is not a {GATES_SCHEMA} document")
    for key in ("snapshot", "gates", "common_required_gates", "sessions"):
        if key not in gates:
            raise AssemblyError(f"gates file lacks {key!r}")
    for name, gate in gates["gates"].items():
        if gate.get("status") not in ("met", "not_met"):
            raise AssemblyError(f"gate {name}: status must be met or not_met")
    needed = set(gates["common_required_gates"]) | {g for s in gates["sessions"].values() for g in s["required_gates"]}
    unknown = sorted(needed - set(gates["gates"]))
    if unknown:
        raise AssemblyError(f"sessions refer to undefined gates: {unknown}")
    _date(gates["snapshot"].get("checked_on"), "snapshot.checked_on")
    return gates


def _blocker(code: str, kind: str, detail: str) -> dict[str, str]:
    return {"code": code, "class": kind, "detail": detail}


def report_blockers(report: dict[str, Any]) -> list[dict[str, str]]:
    det = report["deterministic"]
    out = []
    if report.get("role") != "assembler":
        out.append(_blocker("report_not_from_assembler", MISSING, f"报告的角色是 {report.get('role')!r}，判定须基于总装负责人的报告"))
    if not det["selection"]["complete_run"]:
        out.append(_blocker("partial_run", MISSING, "报告带了 --only，不是完整运行"))
    if det["selection"].get("nested"):
        out.append(_blocker("nested_run", MISSING, "报告产生于嵌套运行，测试步骤被跳过"))
    if det["git"]["head_sha"] is None:
        out.append(_blocker("no_git_head", MISSING, "报告没有 HEAD SHA"))
    if det["git"]["dirty"] is not False or det["git"].get("dirty_at_end") is not False:
        out.append(_blocker("worktree_dirty", MISSING, "工作树不干净或状态未知，报告不对应单一的 dev SHA"))
    if det.get("redactions"):
        out.append(_blocker("deterministic_section_redacted", MISSING, f"确定性段有 {len(det['redactions'])} 处被替换的本机路径"))
    steps = {s["id"]: s for s in det["steps"]}
    for spec in build_steps():
        step = steps.get(spec.id)
        if step is None:
            out.append(_blocker(f"step_missing:{spec.id}", MISSING, "报告里没有这一步（清单与报告的版本不一致）"))
        elif step["status"] == "failed":
            out.append(_blocker(f"step_failed:{spec.id}", NEGATIVE, f"{step['reason_code']}：{step['reason']}"))
        elif step["status"] != "passed":
            out.append(_blocker(f"step_{step['status']}:{spec.id}", MISSING, f"{step['reason_code']}：{step['reason']}"))
    for row in steps.get("matrix.public_cases", {}).get("outputs", {}).get("rows", []):
        if row["outcome"] == "deviates":
            out.append(_blocker(f"matrix_row_deviates:{row['row']}", NEGATIVE,
                                f"{row['kind_title']}：{row['deviation']}，预期 {row['expected']}，实际 {row['actual']}；退回 {row['return_to']}"))
        elif row["outcome"] != "as_expected":
            out.append(_blocker(f"matrix_row_not_available:{row['row']}", MISSING, f"{row['kind_title']}：{row['reason_code']}"))
    for test in det["totals"].get("uncatalogued_skips") or []:
        out.append(_blocker(f"uncatalogued_skip:{test}", MISSING, "全量单测里被跳过，但不在门控测试清单内"))
    return out


def comparison_blockers(report: dict[str, Any], comparison: dict[str, Any] | None) -> list[dict[str, str]]:
    if comparison is None:
        return [_blocker("no_independent_rerun_comparison", MISSING, "没有提供独立复跑的对齐结果（compare 的输出）")]
    body = {k: v for k, v in comparison.items() if k not in ("comparison_sha256", "informational")}
    if comparison.get("schema") != COMPARISON_SCHEMA or digest(body) != comparison.get("comparison_sha256"):
        raise AssemblyError("comparison file is not an unmodified compare output")
    out = []
    if comparison["a"]["deterministic_sha256"] != report["deterministic_sha256"]:
        out.append(_blocker("rerun_comparison_for_other_report", MISSING, "对齐结果的 A 侧不是这份报告"))
    if not comparison["independent_pair_claimed"]:
        out.append(_blocker("rerun_not_an_independent_pair", MISSING, "对齐的两份报告不是一份 assembler、一份 rerunner"))
    if comparison["verdict"] == "mismatch":
        out.append(_blocker("rerun_comparison_mismatch", NEGATIVE, f"独立复跑有 {len(comparison['mismatches'])} 处确定性字段不一致"))
    elif comparison["verdict"] != "match":
        out.append(_blocker("rerun_comparison_has_gaps", MISSING, f"独立复跑一致，但有 {len(comparison['gaps'])} 个步骤两边都没有通过"))
    return out


def snapshot_blockers(gates: dict[str, Any], decision_date: _dt.date) -> list[dict[str, str]]:
    snap = gates["snapshot"]
    if snap.get("confirmed") is not True:
        return [_blocker("gate_snapshot_unconfirmed", MISSING,
                         f"门禁快照（{snap['checked_on']}）未经人工在判定时确认：需逐条核对 GitHub 上的状态并把 confirmed 设为 true")]
    confirmed = _date(snap.get("confirmed_on"), "snapshot.confirmed_on")
    age = (decision_date - confirmed).days
    if age < 0 or age > int(snap.get("max_age_days", 0)):
        return [_blocker("gate_snapshot_stale", MISSING,
                         f"门禁快照确认于 {confirmed}，判定日期 {decision_date}，超出允许的 {snap.get('max_age_days', 0)} 天")]
    return []


def decide(report: dict[str, Any], gates: dict[str, Any], comparison: dict[str, Any] | None, decision_date: str) -> dict[str, Any]:
    check_report(report, "report")
    check_gates(gates)
    day = _date(decision_date, "--decision-date")
    shared = report_blockers(report) + comparison_blockers(report, comparison) + snapshot_blockers(gates, day)
    sessions = {}
    for name, session in gates["sessions"].items():
        blockers = list(shared)
        for gate_id in list(gates["common_required_gates"]) + list(session["required_gates"]):
            gate = gates["gates"][gate_id]
            if gate["status"] != "met":
                blockers.append(_blocker(f"gate_not_met:{gate_id}", NEGATIVE, f"#{gate['issue']} {gate['title']}：{gate['needed_for_met']}"))
        kinds = {b["class"] for b in blockers}
        decision = "no_go" if NEGATIVE in kinds else "conditional" if blockers else "go"
        sessions[name] = {"title": session["title"], "decision": decision,
                          "required_gates": list(gates["common_required_gates"]) + list(session["required_gates"]),
                          "blockers": blockers,
                          "blocker_counts": {NEGATIVE: sum(b["class"] == NEGATIVE for b in blockers), MISSING: sum(b["class"] == MISSING for b in blockers)}}
    body = {
        "schema": DECISION_SCHEMA,
        "statement": "判定建议，不是授权。本工具只读报告与门禁文件，不联网、不开正式题、不部署、不启动付费调用。",
        "decision_date": day.isoformat(),
        "report": {"role": report.get("role"), "deterministic_sha256": report["deterministic_sha256"],
                   "head_sha": report["deterministic"]["git"]["head_sha"]},
        "comparison": None if comparison is None else {"comparison_sha256": comparison["comparison_sha256"], "verdict": comparison["verdict"]},
        "gates": {"gates_sha256": digest(gates), "checked_on": gates["snapshot"]["checked_on"],
                  "confirmed": gates["snapshot"].get("confirmed"), "confirmed_on": gates["snapshot"].get("confirmed_on"),
                  "status": {k: v["status"] for k, v in gates["gates"].items()}},
        "sessions": sessions,
    }
    return {**body, "decision_sha256": digest(body)}


def render_markdown(result: dict[str, Any]) -> str:
    lines = ["# INT-4 四个场次的开测判定建议", "", f"> {result['statement']}", "",
             f"- 判定日期：{result['decision_date']}", f"- 报告：`{result['report']['deterministic_sha256']}`，HEAD `{result['report']['head_sha']}`",
             f"- 复跑对齐：{'未提供' if result['comparison'] is None else result['comparison']['verdict']}",
             f"- 门禁快照：核对于 {result['gates']['checked_on']}，" + (f"确认于 {result['gates']['confirmed_on']}" if result["gates"]["confirmed"] else "**未经人工确认**"),
             "", "| 场次 | 结论 | 负面事实 | 证据缺口 |", "| :--- | :--- | :--- | :--- |"]
    for name, s in result["sessions"].items():
        lines.append(f"| {s['title']} `{name}` | **{s['decision']}** | {s['blocker_counts'][NEGATIVE]} | {s['blocker_counts'][MISSING]} |")
    lines.append("")
    for name, s in result["sessions"].items():
        lines += [f"## {s['title']}：{s['decision']}", ""]
        lines += [f"- `{b['code']}`（{'负面事实' if b['class'] == NEGATIVE else '证据缺口'}）：{b['detail']}" for b in s["blockers"]] or ["- 没有阻塞项"]
        lines.append("")
    return "\n".join(lines)
