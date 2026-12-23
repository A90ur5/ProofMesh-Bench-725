"""计费口径 `pm-int3/billing/v1`：调度、重试、复核与模型用量一并计费。

    billed_tokens = tokens_used + scheduler_tokens + retry_tokens + review_tokens
    billed_ms     = duration_ms + scheduler_ms     + retry_ms     + review_ms

- 任何一项为 `null`（未实测）时，该行的合计就是 `null`，状态记 `not_measured`；绝不把缺失当 0。
  依赖它的组合计同样是 `null`，另列“已实测小计”和“已知下界”。尝试次数同理：有一行不知道，合计就是 `null`。
- 一行只要有任何一项未实测（token 或耗时），评分时就按 pm-blind 的 `unmeasurable/missing_usage` 处理，不计入命中：
  没有完整用量的行无法证明在单题上限之内（见 `scoring._blind_usage`）。
- 超时、报错、拒答和被重试的尝试照常计费：行还在，用量还在。重试只增加用量，不增加命中数。
- 与 #47 的对应：#47 的 `tokens`、`duration_ms` 是含开销的总数，对应这里的 `billed_*`；
  `scheduler_retry_tokens` 对应 `scheduler_tokens + retry_tokens`，`review_ms` 同名，二者都是总数内的子集。
  `review_tokens`、`scheduler_ms`、`retry_ms` 在 #47 行里没有单独的位置，只进总数。
- 上限校验调用 `three_arm_replay.validate_budgets`，喂给它的是已知下界：下界超限即确定超限；
  下界未超但存在未实测行时，结论是 `not_measured`，不是“合规”。
"""

from __future__ import annotations

from typing import Any

from research.three_arm_replay import validate_budgets

from .common import Int3Error, is_int
from .runconfig import BILLING_RULE, BUDGET_FIELDS, three_arm_budget_config

TOKEN_OVERHEAD = ("scheduler_tokens", "retry_tokens", "review_tokens")
MS_OVERHEAD = ("scheduler_ms", "retry_ms", "review_ms")
OVERHEAD_FIELDS = TOKEN_OVERHEAD + MS_OVERHEAD


def _sum_known(values: list[Any]) -> int | None:
    """只对已实测的值求和；一个都没有时返回 `None`（没有可加的数，不写 0）。"""
    known = [v for v in values if is_int(v)]
    return sum(known) if known else None


def _sum_all(values: list[Any]) -> int | None:
    return sum(values) if values and all(is_int(v) for v in values) else None


def billing_row(anon_id: str, status: str, usage: dict[str, Any] | None) -> dict[str, Any]:
    if usage is None:
        return {
            "anon_id": anon_id,
            "status": status,
            "attempts": None,
            "model_tokens": None,
            "model_ms": None,
            "overhead": {name: None for name in OVERHEAD_FIELDS},
            "billed_tokens": None,
            "billed_ms": None,
            "tokens_estimated": None,
            "known_tokens_lower_bound": None,
            "known_ms_lower_bound": None,
            "measurement_status": "not_measured",
            "not_measured_fields": ["usage"],
        }
    overhead = usage["overhead"]
    token_parts = [usage["tokens_used"], *(overhead[name] for name in TOKEN_OVERHEAD)]
    ms_parts = [usage["duration_ms"], *(overhead[name] for name in MS_OVERHEAD)]
    missing = [name for name in ("tokens_used", "duration_ms") if usage[name] is None]
    missing += [name for name in OVERHEAD_FIELDS if overhead[name] is None]
    return {
        "anon_id": anon_id,
        "status": status,
        "attempts": usage["attempts"],
        "model_tokens": usage["tokens_used"],
        "model_ms": usage["duration_ms"],
        "overhead": {name: overhead[name] for name in OVERHEAD_FIELDS},
        "billed_tokens": _sum_all(token_parts),
        "billed_ms": _sum_all(ms_parts),
        "tokens_estimated": usage["tokens_estimated"],
        # 下界只用于上限校验（已知部分已经超限就确定超限），不作为用量上报；一项都不知道时是 null。
        "known_tokens_lower_bound": _sum_known(token_parts),
        "known_ms_lower_bound": _sum_known(ms_parts),
        "measurement_status": "measured" if not missing else "not_measured",
        "not_measured_fields": sorted(missing),
    }


def three_arm_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """投影成 #47 的行形状（总数 + 两个“含在总数内”的开销子集），供 `validate_budgets` 使用。

    `validate_budgets` 只接受整数，所以未实测的部分在这里按“对下界无贡献”处理；
    这份投影只在本模块内做上限校验，不写进任何报告。
    """
    out = []
    for row in rows:
        overhead = row["overhead"]
        out.append(
            {
                "case_id": row["anon_id"],
                "tokens": row["known_tokens_lower_bound"] or 0,
                "duration_ms": row["known_ms_lower_bound"] or 0,
                "scheduler_retry_tokens": (overhead["scheduler_tokens"] or 0) + (overhead["retry_tokens"] or 0),
                "review_ms": overhead["review_ms"] or 0,
            }
        )
    return out


def arm_billing(arm: str, arm_output: dict[str, Any], run_config: dict[str, Any]) -> dict[str, Any]:
    """逐行计费、汇总开销并校验上限；超限抛 `Int3Error("budget_exceeded")`。"""
    rows = [billing_row(item["anon_id"], item["status"], item["usage"]) for item in arm_output["items"]]
    projected = three_arm_rows(rows)
    lower_tokens = sum(r["tokens"] for r in projected)
    lower_ms = sum(r["duration_ms"] for r in projected)
    try:
        validate_budgets(
            three_arm_budget_config(run_config),
            {arm: {"rows": projected, "total_tokens": lower_tokens, "total_duration_ms": lower_ms}},
        )
    except ValueError as exc:
        raise Int3Error("budget_exceeded", str(exc)) from exc
    measured_tokens = [r for r in rows if r["billed_tokens"] is not None]
    measured_ms = [r for r in rows if r["billed_ms"] is not None]
    known_attempts = [r["attempts"] for r in rows if is_int(r["attempts"])]
    all_tokens = len(measured_tokens) == len(rows)
    all_ms = len(measured_ms) == len(rows)
    all_attempts = len(known_attempts) == len(rows)
    totals = {
        "rule": BILLING_RULE,
        "rows": len(rows),
        "rows_tokens_measured": len(measured_tokens),
        "rows_tokens_not_measured": len(rows) - len(measured_tokens),
        "rows_ms_measured": len(measured_ms),
        "rows_ms_not_measured": len(rows) - len(measured_ms),
        "billed_tokens_total": sum(r["billed_tokens"] for r in rows) if all_tokens else None,
        "billed_ms_total": sum(r["billed_ms"] for r in rows) if all_ms else None,
        "tokens_measurement_status": "measured" if all_tokens else "not_measured",
        "ms_measurement_status": "measured" if all_ms else "not_measured",
        "billed_tokens_measured_subtotal": _sum_known([r["billed_tokens"] for r in rows]),
        "billed_ms_measured_subtotal": _sum_known([r["billed_ms"] for r in rows]),
        "model_tokens_measured_subtotal": _sum_known([r["model_tokens"] for r in rows]),
        "model_ms_measured_subtotal": _sum_known([r["model_ms"] for r in rows]),
        "overhead_measured_subtotal": {name: _sum_known([r["overhead"][name] for r in rows]) for name in OVERHEAD_FIELDS},
        "overhead_not_measured_rows": {name: sum(1 for r in rows if r["overhead"][name] is None) for name in OVERHEAD_FIELDS},
        "tokens_estimated_separate": _sum_known([r["tokens_estimated"] for r in rows]),
        # 尝试次数与其它合计同一规则：有一行不知道（整个 usage 缺失），合计就是 null，另列已知小计。
        "attempts_total": sum(known_attempts) if all_attempts and rows else None,
        "attempts_measurement_status": "measured" if all_attempts and rows else "not_measured",
        "attempts_measured_subtotal": _sum_known(known_attempts),
        "rows_attempts_not_measured": len(rows) - len(known_attempts),
        "retried_rows_measured": sum(1 for attempts in known_attempts if attempts > 1),
        "known_tokens_lower_bound": _sum_known([r["known_tokens_lower_bound"] for r in rows]),
        "known_ms_lower_bound": _sum_known([r["known_ms_lower_bound"] for r in rows]),
        "caps": {name: run_config[name] for name in BUDGET_FIELDS},
        # 下界已过 validate_budgets；只有全部实测时才能说在上限内。
        "cap_check": "within_caps" if all_tokens and all_ms else "not_measured",
    }
    return {"arm": arm, "rows": rows, "totals": totals}
