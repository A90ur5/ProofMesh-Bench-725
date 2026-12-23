"""#26 M3-3：同 Token 预算 A/B 对照回执（基线 vs 放大器）schema 与确定性离线校验器。

本模块只做两件事：
1. `build_ab_receipt`：把**已发生**的两臂在线运行记录封装为回执（逐例结果、实际 Token、模型 ID、
   有效引理/确认缺口/假阳性闭合/拒绝平凡桥计数、运行证据引用），计算逐臂 `outcomes_sha256` 与整体
   `receipt_sha256` 摘要；
2. `verify_ab_receipt`：确定性离线校验（不调用任何模型）。

安全边界（#26 M3 复审 P1-5，如实声明）：
- `receipt_sha256` / `outcomes_sha256` 是**无密钥**摘要，只能发现“改了内容却没重算摘要”的意外/粗糙篡改，
  **不能**防止有意伪造（伪造者可以重算摘要）。因此校验结果区分
  `structurally_valid`（结构、预算、加总、摘要自洽）与 `provenance_verified`（运行证据文件经独立核对）。
- `measured_online_llm` 只有在两臂都携带可核验的运行证据引用（runner-v1 回执或运行日志的 SHA-256）
  且调用方提供证据根目录、文件摘要逐一吻合时，`effective_measurement_status` 才保持 `measured_online_llm`；
  否则降级为 `not_measured` 并给出 `downgrade_reasons`。
- 两臂必须同一 `model_id`、同一预算、同一用例集合。

未实际跑在线对照时只能生成 `build_not_measured_receipt`：`measurement_status = not_measured`、
`tokens_used_actual = 0`、无任何结果声明。严禁用离线结果冒充在线 LLM 指标。
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from .ir import canonical_json_bytes, load_json_bounded, sha256_hex

AB_RECEIPT_SCHEMA = "pm-amplifier/ab-receipt/v2"
ARM_NAMES = ("baseline", "amplified")
CASE_OUTCOMES = ("solved", "partial", "unsolved", "error")
RECEIPT_KEYS = {
    "schema",
    "study_id",
    "benchmark_id",
    "token_budget_per_arm",
    "measurement_status",
    "arms",
    "note",
    "receipt_sha256",
}
COUNT_KEYS = ("valid_lemmas", "confirmed_gaps", "false_positive_closures", "trivial_bridges_rejected")
ARM_KEYS = {
    "arm",
    "model_id",
    "tokens_used_actual",
    "tokens_estimated",
    "cases",
    "outcomes_sha256",
    "run_evidence",
    *COUNT_KEYS,
}
CASE_KEYS = {"case_id", "outcome", "tokens_used"}
RUN_EVIDENCE_KEYS = {"kind", "ref", "sha256"}
RUN_EVIDENCE_KINDS = ("runner_v1_receipt", "llm_run_log")
RECEIPT_STATUSES = ("not_measured", "measured_online_llm")
MAX_RECEIPT_BYTES = 4 * 1024 * 1024
MAX_EVIDENCE_BYTES = 256 * 1024 * 1024
MAX_CASES = 10000
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_SAFE_REF = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*(/[A-Za-z0-9_][A-Za-z0-9_.-]*)*$")


class ABReceiptError(ValueError):
    pass


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _outcomes_sha(cases: list[dict[str, Any]]) -> str:
    return sha256_hex(canonical_json_bytes(sorted(cases, key=lambda c: c["case_id"])))


def _seal(receipt: dict[str, Any]) -> dict[str, Any]:
    body = {k: v for k, v in receipt.items() if k != "receipt_sha256"}
    receipt["receipt_sha256"] = sha256_hex(canonical_json_bytes(body))
    return receipt


def build_ab_receipt(
    *,
    study_id: str,
    benchmark_id: str,
    token_budget_per_arm: int,
    arms: list[dict[str, Any]],
    note: str = "",
) -> dict[str, Any]:
    """封装真实在线两臂运行记录。

    `arms[i]` 需含 arm/model_id/tokens_used_actual/cases/run_evidence 及四个计数字段
    （valid_lemmas, confirmed_gaps, false_positive_closures, trivial_bridges_rejected）。
    """
    built: list[dict[str, Any]] = []
    for a in arms:
        cases = [dict(c) for c in a["cases"]]
        arm = {
            "arm": a["arm"],
            "model_id": a["model_id"],
            "tokens_used_actual": a["tokens_used_actual"],
            "tokens_estimated": a.get("tokens_estimated"),
            "cases": sorted(cases, key=lambda c: c["case_id"]),
            "outcomes_sha256": _outcomes_sha(cases),
            "run_evidence": a.get("run_evidence"),
        }
        for k in COUNT_KEYS:
            arm[k] = a[k]
        built.append(arm)
    receipt = {
        "schema": AB_RECEIPT_SCHEMA,
        "study_id": study_id,
        "benchmark_id": benchmark_id,
        "token_budget_per_arm": token_budget_per_arm,
        "measurement_status": "measured_online_llm",
        "arms": sorted(built, key=lambda a: a["arm"]),
        "note": note,
    }
    _seal(receipt)
    report = verify_ab_receipt(receipt)
    if not report["structurally_valid"]:
        raise ABReceiptError("; ".join(report["errors"]))
    return receipt


def build_not_measured_receipt(*, study_id: str, benchmark_id: str, token_budget_per_arm: int) -> dict[str, Any]:
    """在线对照尚未运行时的诚实占位回执。"""
    arms = []
    for name in ARM_NAMES:
        arm = {
            "arm": name,
            "model_id": None,
            "tokens_used_actual": 0,
            "tokens_estimated": None,
            "cases": [],
            "outcomes_sha256": _outcomes_sha([]),
            "run_evidence": None,
        }
        for k in COUNT_KEYS:
            arm[k] = 0
        arms.append(arm)
    receipt = {
        "schema": AB_RECEIPT_SCHEMA,
        "study_id": study_id,
        "benchmark_id": benchmark_id,
        "token_budget_per_arm": token_budget_per_arm,
        "measurement_status": "not_measured",
        "arms": arms,
        "note": "在线同预算 A/B 对照尚未运行；tokens_used_actual=0，不含任何结果声明。",
    }
    return _seal(receipt)


def _result(errors, status, summary, *, provenance_verified=False, downgrade=None, evidence_checks=None):
    structurally_valid = not errors
    effective = None
    if structurally_valid:
        effective = status
        if status == "measured_online_llm" and not provenance_verified:
            effective = "not_measured"
    return {
        "valid": structurally_valid,
        "structurally_valid": structurally_valid,
        "provenance_verified": bool(structurally_valid and provenance_verified),
        "errors": errors,
        "declared_measurement_status": status if structurally_valid else None,
        "measurement_status": effective,
        "effective_measurement_status": effective,
        "downgrade_reasons": list(downgrade or []),
        "evidence_checks": list(evidence_checks or []),
        "digest_note": "receipt_sha256/outcomes_sha256 为无密钥摘要，不能防止有意伪造；来源可信度见 provenance_verified。",
        "summary": summary if structurally_valid else None,
    }


def _check_run_evidence(ev: Any, name: str) -> list[str]:
    if not isinstance(ev, dict) or set(ev) != RUN_EVIDENCE_KEYS:
        return [f"arm {name}: run_evidence must be an object with keys {sorted(RUN_EVIDENCE_KEYS)}"]
    errs = []
    if ev["kind"] not in RUN_EVIDENCE_KINDS:
        errs.append(f"arm {name}: run_evidence.kind must be one of {RUN_EVIDENCE_KINDS}")
    if not isinstance(ev["ref"], str) or not _SAFE_REF.match(ev["ref"]) or ".." in ev["ref"].split("/"):
        errs.append(f"arm {name}: run_evidence.ref must be a safe relative path")
    if not isinstance(ev["sha256"], str) or not _HEX64.match(ev["sha256"]):
        errs.append(f"arm {name}: run_evidence.sha256 must be 64 lowercase hex")
    return errs


def _verify_evidence_file(root: Path, ev: dict[str, Any]) -> dict[str, Any]:
    rec = {"ref": ev["ref"], "ok": False, "error": None}
    try:
        base = root.resolve(strict=True)
        p = base.joinpath(*ev["ref"].split("/"))
        if p.is_symlink():
            rec["error"] = "evidence file is a symlink"
            return rec
        rp = p.resolve(strict=True)
        if base not in rp.parents:
            rec["error"] = "evidence path escapes evidence root"
            return rec
        if not rp.is_file() or rp.stat().st_size > MAX_EVIDENCE_BYTES:
            rec["error"] = "evidence file missing, not regular, or too large"
            return rec
        digest = hashlib.sha256(rp.read_bytes()).hexdigest()
    except OSError as exc:
        rec["error"] = f"evidence unreadable: {exc.__class__.__name__}"
        return rec
    if digest != ev["sha256"]:
        rec["error"] = "evidence sha256 mismatch"
        return rec
    rec["ok"] = True
    return rec


def verify_ab_receipt(receipt: Any, *, evidence_root: str | Path | None = None) -> dict[str, Any]:
    """确定性离线校验；从不抛出（输入类型错误也记为错误）。

    返回 `{valid(=structurally_valid), structurally_valid, provenance_verified, errors,
    declared_measurement_status, measurement_status(=effective), effective_measurement_status,
    downgrade_reasons, evidence_checks, digest_note, summary}`。
    """
    errors: list[str] = []
    if not isinstance(receipt, dict):
        return _result(["receipt must be an object"], None, None)
    extra = set(receipt) - RECEIPT_KEYS
    missing = RECEIPT_KEYS - set(receipt)
    if extra:
        errors.append(f"unexpected keys: {sorted(extra)}")
    if missing:
        errors.append(f"missing keys: {sorted(missing)}")
    if errors:
        return _result(errors, None, None)
    if receipt["schema"] != AB_RECEIPT_SCHEMA:
        errors.append("schema mismatch")
    status = receipt["measurement_status"]
    if status not in RECEIPT_STATUSES:
        errors.append(f"measurement_status must be one of {RECEIPT_STATUSES}")
    budget = receipt["token_budget_per_arm"]
    if not _is_int(budget) or budget <= 0:
        errors.append("token_budget_per_arm must be a positive integer")
        budget = None
    for key in ("study_id", "benchmark_id"):
        if not isinstance(receipt[key], str) or not receipt[key].strip():
            errors.append(f"{key} must be a non-empty string")
    body = {k: v for k, v in receipt.items() if k != "receipt_sha256"}
    try:
        expect_sha = sha256_hex(canonical_json_bytes(body))
    except (TypeError, ValueError) as exc:
        errors.append(f"receipt not canonicalizable: {exc}")
        expect_sha = None
    if receipt["receipt_sha256"] != expect_sha:
        errors.append("receipt_sha256 mismatch (tampered or stale digest)")

    arms = receipt["arms"]
    summary: dict[str, Any] = {}
    case_sets: list[set[str]] = []
    model_ids: list[Any] = []
    evidences: list[dict[str, Any]] = []
    if (
        not isinstance(arms, list)
        or len(arms) != 2
        or sorted(str(a.get("arm")) for a in arms if isinstance(a, dict)) != sorted(ARM_NAMES)
    ):
        errors.append(f"arms must be exactly {list(ARM_NAMES)}")
        arms = []
    for a in arms:
        name = a.get("arm")
        if set(a) != ARM_KEYS:
            errors.append(f"arm {name}: keys must be {sorted(ARM_KEYS)}")
            continue
        used = a["tokens_used_actual"]
        if not _is_int(used) or used < 0:
            errors.append(f"arm {name}: tokens_used_actual must be a non-negative integer")
            continue
        if budget is not None and used > budget:
            errors.append(f"arm {name}: tokens_used_actual {used} exceeds token_budget_per_arm {budget}")
        est = a["tokens_estimated"]
        if est is not None and (not _is_int(est) or est < 0):
            errors.append(f"arm {name}: tokens_estimated must be null or non-negative integer")
        counts = {}
        for k in COUNT_KEYS:
            v = a[k]
            if not _is_int(v) or v < 0:
                errors.append(f"arm {name}: {k} must be a non-negative integer")
            counts[k] = v
        cases = a["cases"]
        if not isinstance(cases, list) or len(cases) > MAX_CASES:
            errors.append(f"arm {name}: cases must be a list (<= {MAX_CASES})")
            continue
        ids: set[str] = set()
        tok_sum = 0
        solved = 0
        bad_case = False
        for c in cases:
            if not isinstance(c, dict) or set(c) != CASE_KEYS:
                errors.append(f"arm {name}: case keys must be {sorted(CASE_KEYS)}")
                bad_case = True
                break
            if not isinstance(c["case_id"], str) or not c["case_id"] or c["case_id"] in ids:
                errors.append(f"arm {name}: case_id must be unique non-empty string")
                bad_case = True
                break
            if c["outcome"] not in CASE_OUTCOMES:
                errors.append(f"arm {name}: case {c['case_id']} outcome invalid")
                bad_case = True
                break
            if not _is_int(c["tokens_used"]) or c["tokens_used"] < 0:
                errors.append(f"arm {name}: case {c['case_id']} tokens_used invalid")
                bad_case = True
                break
            ids.add(c["case_id"])
            tok_sum += c["tokens_used"]
            solved += int(c["outcome"] == "solved")
        if bad_case:
            continue
        if tok_sum != used:
            errors.append(f"arm {name}: sum(cases.tokens_used)={tok_sum} != tokens_used_actual={used}")
        if a["outcomes_sha256"] != _outcomes_sha(cases):
            errors.append(f"arm {name}: outcomes_sha256 mismatch")
        case_sets.append(ids)
        model_ids.append(a["model_id"])
        if status == "measured_online_llm":
            if not isinstance(a["model_id"], str) or not a["model_id"].strip():
                errors.append(f"arm {name}: measured_online_llm requires model_id")
            if used <= 0 or not cases:
                errors.append(f"arm {name}: measured_online_llm requires real cases and tokens_used_actual > 0")
            if a["run_evidence"] is not None:
                ev_errs = _check_run_evidence(a["run_evidence"], name)
                errors.extend(ev_errs)
                if not ev_errs:
                    evidences.append(a["run_evidence"])
        elif status == "not_measured":
            if used != 0 or cases or any(counts.get(k) not in (0,) for k in COUNT_KEYS):
                errors.append(f"arm {name}: not_measured receipt must carry zero tokens, zero counts and no cases")
            if a["run_evidence"] is not None:
                errors.append(f"arm {name}: not_measured receipt must not carry run_evidence")
        summary[name] = {
            "cases": len(cases),
            "solved": solved,
            "tokens_used_actual": used,
            "solve_rate": round(solved / len(cases), 4) if cases else None,
            **counts,
        }
    if len(case_sets) == 2 and case_sets[0] != case_sets[1]:
        errors.append("arms must be evaluated on the identical case set")
    if status == "measured_online_llm" and len(model_ids) == 2 and model_ids[0] != model_ids[1]:
        errors.append("arms must use the same model_id")

    downgrade: list[str] = []
    checks: list[dict[str, Any]] = []
    provenance = False
    if not errors and status == "measured_online_llm":
        if len(evidences) != 2:
            downgrade.append("missing run_evidence on at least one arm")
        elif evidence_root is None:
            downgrade.append("no evidence_root supplied; run evidence not independently verified")
        else:
            checks = [_verify_evidence_file(Path(evidence_root), ev) for ev in evidences]
            if all(c["ok"] for c in checks):
                provenance = True
            else:
                downgrade.extend(f"{c['ref']}: {c['error']}" for c in checks if not c["ok"])
    return _result(errors, status, summary, provenance_verified=provenance, downgrade=downgrade, evidence_checks=checks)


def verify_ab_receipt_file(path: str | Path, *, evidence_root: str | Path | None = None) -> dict[str, Any]:
    """从文件严格加载（拒绝符号链接/超限/重复键/NaN）后校验。"""
    try:
        data = load_json_bounded(Path(path), max_bytes=MAX_RECEIPT_BYTES)
    except (ValueError, OSError) as exc:
        return _result([f"load failed: {exc}"], None, None)
    return verify_ab_receipt(data, evidence_root=evidence_root)
