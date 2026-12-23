"""INT-2（#60）结果的公开合成替身。#60 由他人认领、接口尚未公布；属于 INT-2 的暂定口径都收在本模块。

#60 落定后要换的是本模块，外加 `scoring.py` 里两处调用点（`_score_arm` 对 `classify` 的调用、`project_rank`），
步骤见 `docs/INT3_BLIND_THREE_ARM.md` 第 9 节。

本模块只做两件事，都是暂定口径：

1. `build_result`：按 #60 正文列出的冻结字段（匿名题号、候选陈述和前提、次序、k、种子、模型与版本摘要）
   给出一份“有序候选冻结结果”替身。INT-3 的冻结回执只用 `binding()` 返回的摘要和字段清单绑定它。
2. `classify` / `summarize_arm`：把逐名次的判定汇总成 Top-1（主报）、固定 Top-k（辅报）和答案择优（仅诊断）。

逐名次的判定本身不在这里：它来自 pm-blind 的 `score_run`。本模块不做排序，不做判分。

暂定的 Top-k 规则有一个已知的弱点：只要前 k 名里有一条正确就算命中，不管它前面的名次写了什么。
一组可以在同一题里既写“可推出”又写“不可推出”，或把几种原因代码轮流列一遍来对冲。
本模块不改这条规则（那是 #60 的事），只把受影响的命中数单独数出来：`hits_after_false_accept`、
`hits_with_mixed_verdicts_within_k`。
"""

from __future__ import annotations

from typing import Any

from .common import SIMULATION_STATUS, digest_obj, with_digest

SOURCE = "public_synthetic_standin"
INTERFACE = "pm-int3/int2-standin/v1"
# INT-3 只按这些字段绑定 INT-2 的结果；换成 #60 的真实结果时，对齐的就是这张清单。
BOUND_FIELDS = (
    "anon_id",
    "candidates[].rank",
    "candidates[].statement.premises",
    "candidates[].statement.conclusion",
    "candidates[].verdict",
    "candidates[].reason_code",
    "k",
    "seed",
    "model_version_sha256",
)
CATEGORIES = ("hit", "zero_hit", "refused", "timeout", "error", "unmeasurable", "tampered")
# #60 要求单列“核验未决”。替身的判定是 pm-blind 的记号级文本比对，不存在未决状态，所以这一项不适用。
VERIFICATION_UNRESOLVED = {"count": None, "status": "not_applicable_in_standin"}


def candidate_record(rank: int, candidate: dict[str, Any]) -> dict[str, Any]:
    bridge = candidate.get("bridge")
    return {
        "rank": rank,
        "verdict": candidate.get("verdict"),
        "reason_code": candidate.get("reason_code"),
        "statement": None if bridge is None else {"premises": list(bridge["premises"]), "conclusion": bridge["conclusion"]},
    }


def build_result(arm_output: dict[str, Any], model_version_sha256: str) -> dict[str, Any]:
    """一组的有序候选冻结结果（替身）。只含匿名题号与候选内容，不含用量、答案或原题号。"""
    items = []
    for item in arm_output["items"]:
        records = [candidate_record(rank, cand) for rank, cand in enumerate(item["candidates"], start=1)]
        items.append({"anon_id": item["anon_id"], "candidates": records, "candidates_sha256": digest_obj(records)})
    body = {
        "schema": INTERFACE,
        "source": SOURCE,
        "status": SIMULATION_STATUS,
        "arm": arm_output["arm"],
        "k": arm_output["k"],
        "seed": arm_output["seed"],
        "model_version_sha256": model_version_sha256,
        "items": items,
    }
    return with_digest(body, "result_sha256")


def binding(result: dict[str, Any]) -> dict[str, Any]:
    """INT-3 回执里的 `int2_binding`：来源标签、接口名、结果摘要和绑定字段清单。"""
    return {
        "source": result["source"],
        "interface": result["schema"],
        "result_sha256": result["result_sha256"],
        "bound_fields": list(BOUND_FIELDS),
        "k": result["k"],
        "seed": result["seed"],
        "model_version_sha256": result["model_version_sha256"],
        "semantics": "provisional_pending_issue_60",
    }


def _rank_category(row: dict[str, Any] | None) -> tuple[str, str | None]:
    """把 pm-blind 的单行判定映射到本层类别；`absent` 表示该名次没有候选。"""
    if row is None:
        return "absent", None
    verdict = row["verdict"]
    if verdict == "correct":
        return "hit", None
    if verdict in ("missing_premise", "false_accept", "wrong"):
        return "miss", None
    if verdict in ("refused", "tampered"):
        return verdict, row.get("detail")
    reason = row.get("unmeasurable_reason")
    if reason == "no_response":
        return "absent", None
    if reason == "timeout":
        return "timeout", None
    if reason == "error_status":
        return "error", None
    return "unmeasurable", reason


def classify(
    rank_rows: list[dict[str, Any] | None],
    k: int,
    tamper_code: str | None,
    submitted_verdicts: list[Any] | None = None,
) -> dict[str, Any]:
    """一题在一组内的结果。`rank_rows[r-1]` 是名次 r 的 pm-blind 判定行（没有候选时为 `None`）。

    类别互斥：tampered > refused / timeout / error > unmeasurable > hit / zero_hit。
    拒答、超时、报错和不可测是整题状态，与名次无关；只有“已作答且可测”的题才区分命中与零命中。
    `submitted_verdicts[r-1]` 是名次 r 的候选自己写的判定（`derivable` / `not_derivable`），只用来数对冲。
    """
    first_category, first_reason = _rank_category(rank_rows[0] if rank_rows else None)
    if tamper_code is not None or first_category == "tampered":
        category, reason = "tampered", tamper_code or first_reason
        return _outcome(category, category, reason, None, None)
    if first_category in ("refused", "timeout", "error", "unmeasurable"):
        return _outcome(first_category, first_category, first_reason, None, _content_hit(rank_rows))
    correct_ranks = [i for i, row in enumerate(rank_rows, start=1) if _rank_category(row)[0] == "hit"]
    first_correct = correct_ranks[0] if correct_ranks else None
    top1 = "hit" if first_correct == 1 else "zero_hit"
    topk = "hit" if first_correct is not None and first_correct <= k else "zero_hit"
    outcome = _outcome(top1, topk, None, first_correct, None)
    if topk == "hit":
        earlier = rank_rows[: first_correct - 1]
        outcome["topk_hit_after_false_accept"] = any(row is not None and row["verdict"] == "false_accept" for row in earlier)
        within_k = {v for v in (submitted_verdicts or [])[:k] if v is not None}
        outcome["topk_hit_with_mixed_verdicts"] = len(within_k) > 1
    return outcome


def _content_hit(rank_rows: list[dict[str, Any] | None]) -> bool | None:
    """缺用量的题：pm-blind 保留了“内容本应得什么”，这里只取名次 1 是否正确，供单列计数，不进命中数。"""
    row = rank_rows[0] if rank_rows else None
    if row is None or row.get("unmeasurable_reason") != "missing_usage":
        return None
    return row.get("content_verdict") == "correct"


def _outcome(top1: str, topk: str, reason: str | None, first_correct: int | None, content_hit: bool | None) -> dict[str, Any]:
    return {
        "top1": top1,
        "topk": topk,
        "reason": reason,
        "first_correct_rank": first_correct,
        "content_correct_at_rank1_but_unmeasured": content_hit,
        "topk_hit_after_false_accept": False,
        "topk_hit_with_mixed_verdicts": False,
    }


def _rate(numerator: int, denominator: int, observed: int) -> float | None:
    """固定分母下的比率。分母始终是固定题数；超时、报错、拒答、tampered 都是观察到的结果，按非命中留在分母里。

    只有一题都没有观察到结果（全部不可测）时记 `None`（not_measured），不写 0。
    """
    if not denominator or not observed:
        return None
    return round(numerator / denominator, 4)


def _view(outcomes: list[dict[str, Any]], key: str, total: int) -> dict[str, Any]:
    counts = {c: sum(1 for o in outcomes if o[key] == c) for c in CATEGORIES}
    reasons: dict[str, int] = {}
    for o in outcomes:
        if o[key] == "unmeasurable" and o["reason"]:
            reasons[o["reason"]] = reasons.get(o["reason"], 0) + 1
    blind_measurable = counts["hit"] + counts["zero_hit"] + counts["refused"] + counts["tampered"]
    three_arm_observed = total - counts["unmeasurable"]
    return {
        "hits": counts["hit"],
        "denominator_fixed": total,
        "rate_fixed": _rate(counts["hit"], total, three_arm_observed),
        "outcomes": counts,
        "unmeasurable_reasons": dict(sorted(reasons.items())),
        "verification_unresolved": dict(VERIFICATION_UNRESOLVED),
        # 另外两种分母只为对照 #56 与 #47 各自的口径，主报仍是固定分母。
        "denominator_blind_measurable": blind_measurable,
        "rate_blind_measurable": round(counts["hit"] / blind_measurable, 4) if blind_measurable else None,
        "denominator_three_arm_observed": three_arm_observed,
        "rate_three_arm_observed": round(counts["hit"] / three_arm_observed, 4) if three_arm_observed else None,
    }


def summarize_arm(outcomes: list[dict[str, Any]], k: int, max_rank: int) -> dict[str, Any]:
    total = len(outcomes)
    any_rank = sum(1 for o in outcomes if o["first_correct_rank"] is not None)
    return {
        "top1": {"role": "primary", **_view(outcomes, "top1", total)},
        "topk": {
            "role": "secondary_fixed_k",
            "k": k,
            **_view(outcomes, "topk", total),
            # 暂定的 Top-k 规则不看正确名次之前写了什么；下面两个数说明有多少命中带着对冲的痕迹。
            "hits_after_false_accept": sum(1 for o in outcomes if o["topk_hit_after_false_accept"]),
            "hits_with_mixed_verdicts_within_k": sum(1 for o in outcomes if o["topk_hit_with_mixed_verdicts"]),
        },
        "answer_selected_diagnostic": {
            "role": "diagnostic_only_not_a_score",
            "max_rank": max_rank,
            "items_with_a_correct_candidate_at_any_frozen_rank": any_rank,
            "denominator_fixed": total,
            "note": "看过答案后在全部已冻结候选里挑对的那一条；只用于判断“候选里有没有”，不计入任何成绩。",
        },
        "content_correct_at_rank1_but_unmeasured": sum(
            1 for o in outcomes if o["content_correct_at_rank1_but_unmeasured"] is True
        ),
    }
