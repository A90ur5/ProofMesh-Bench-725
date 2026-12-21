"""#26 M3-3：同 Token 预算 A/B 对照回执（基线 vs 放大器）schema 与确定性离线校验器。

本模块只做两件事：
1. `build_ab_receipt`：把**已发生**的两臂在线运行记录封装为回执（逐例结果、实际 Token、模型 ID），
   计算逐臂 `outcomes_sha256` 与整体 `receipt_sha256` 防篡改摘要；
2. `verify_ab_receipt`：确定性离线校验（不调用任何模型）：字段白名单、两臂同预算、各臂未越预算、
   逐例 Token 加总一致、两臂用例集合一致、摘要未被篡改、`measurement_status` 与实测 Token 自洽。

未实际跑在线对照时只能生成 `build_not_measured_receipt`：`measurement_status = not_measured`、
`tokens_used_actual = 0`、无任何结果声明。严禁用离线结果冒充在线 LLM 指标。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .ir import canonical_json_bytes, load_json_bounded, sha256_hex

AB_RECEIPT_SCHEMA = "pm-amplifier/ab-receipt/v1"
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
ARM_KEYS = {"arm", "model_id", "tokens_used_actual", "tokens_estimated", "cases", "outcomes_sha256"}
CASE_KEYS = {"case_id", "outcome", "tokens_used"}
RECEIPT_STATUSES = ("not_measured", "measured_online_llm")
MAX_RECEIPT_BYTES = 4 * 1024 * 1024
MAX_CASES = 10000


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
    """封装真实在线两臂运行记录（`arms[i]` 需含 arm/model_id/tokens_used_actual/cases）。"""
    built: list[dict[str, Any]] = []
    for a in arms:
        cases = [dict(c) for c in a["cases"]]
        built.append(
            {
                "arm": a["arm"],
                "model_id": a["model_id"],
                "tokens_used_actual": a["tokens_used_actual"],
                "tokens_estimated": a.get("tokens_estimated"),
                "cases": sorted(cases, key=lambda c: c["case_id"]),
                "outcomes_sha256": _outcomes_sha(cases),
            }
        )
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
    if not report["valid"]:
        raise ABReceiptError("; ".join(report["errors"]))
    return receipt


def build_not_measured_receipt(*, study_id: str, benchmark_id: str, token_budget_per_arm: int) -> dict[str, Any]:
    """在线对照尚未运行时的诚实占位回执。"""
    receipt = {
        "schema": AB_RECEIPT_SCHEMA,
        "study_id": study_id,
        "benchmark_id": benchmark_id,
        "token_budget_per_arm": token_budget_per_arm,
        "measurement_status": "not_measured",
        "arms": [
            {
                "arm": name,
                "model_id": None,
                "tokens_used_actual": 0,
                "tokens_estimated": None,
                "cases": [],
                "outcomes_sha256": _outcomes_sha([]),
            }
            for name in ARM_NAMES
        ],
        "note": "在线同预算 A/B 对照尚未运行；tokens_used_actual=0，不含任何结果声明。",
    }
    return _seal(receipt)


def verify_ab_receipt(receipt: Any) -> dict[str, Any]:
    """确定性离线校验；返回 `{valid, errors, measurement_status, summary}`，从不抛出（输入类型错误也记为错误）。"""
    errors: list[str] = []
    if not isinstance(receipt, dict):
        return {"valid": False, "errors": ["receipt must be an object"], "measurement_status": None, "summary": None}
    extra = set(receipt) - RECEIPT_KEYS
    missing = RECEIPT_KEYS - set(receipt)
    if extra:
        errors.append(f"unexpected keys: {sorted(extra)}")
    if missing:
        errors.append(f"missing keys: {sorted(missing)}")
    if errors:
        return {"valid": False, "errors": errors, "measurement_status": None, "summary": None}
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
    if not isinstance(arms, list) or sorted(a.get("arm") for a in arms if isinstance(a, dict)) != sorted(ARM_NAMES) or len(arms) != 2:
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
        if status == "measured_online_llm":
            if not isinstance(a["model_id"], str) or not a["model_id"].strip():
                errors.append(f"arm {name}: measured_online_llm requires model_id")
            if used <= 0 or not cases:
                errors.append(f"arm {name}: measured_online_llm requires real cases and tokens_used_actual > 0")
        elif status == "not_measured":
            if used != 0 or cases:
                errors.append(f"arm {name}: not_measured receipt must carry tokens_used_actual=0 and no cases")
        summary[name] = {
            "cases": len(cases),
            "solved": solved,
            "tokens_used_actual": used,
            "solve_rate": round(solved / len(cases), 4) if cases else None,
        }
    if len(case_sets) == 2 and case_sets[0] != case_sets[1]:
        errors.append("arms must be evaluated on the identical case set")
    return {
        "valid": not errors,
        "errors": errors,
        "measurement_status": status if not errors else None,
        "summary": summary if not errors else None,
    }


def verify_ab_receipt_file(path: str | Path) -> dict[str, Any]:
    """从文件严格加载（拒绝符号链接/超限/重复键/NaN）后校验。"""
    try:
        data = load_json_bounded(Path(path), max_bytes=MAX_RECEIPT_BYTES)
    except (ValueError, OSError) as exc:
        return {"valid": False, "errors": [f"load failed: {exc}"], "measurement_status": None, "summary": None}
    return verify_ab_receipt(data)
