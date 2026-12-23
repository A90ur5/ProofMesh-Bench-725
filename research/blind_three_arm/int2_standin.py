"""#36 桥接题的 Top-1 / Top-k 汇总：本层自己的暂定口径，不是 INT-2（#60 / PR #63）的结果。

PR #63 @ 353b662 公布了有序候选的冻结格式、绑定元组和信任锚规则，本层照用，见 `int2_binding.py`。
它的判分和 Top-k 汇总（`research/ranked_replay/score.py`）只对合成 E1 蕴含图有定义，题包不是那种图就拒收，
所以 #36 桥接题没有可用的 INT-2 判分。逐名次的判定仍来自 pm-blind 的 `score_run`；把逐名次判定
汇总成 Top-1（主报）、固定 Top-k（辅报）和答案择优（仅诊断）的规则，只能先由本模块暂定。

本模块只做这一件事（`classify` / `summarize_arm`），不做排序，不做判分，也没有导入或重写 #63 的 `score.py`。
#60 给出桥接题的判分与汇总口径之后，要换的是本模块，外加 `scoring.py` 里对 `classify` 的调用，
步骤见 `docs/INT3_BLIND_THREE_ARM.md` 第 9 节。

暂定的 Top-k 规则有一个已知的弱点：只要前 k 名里有一条正确就算命中，不管它前面的名次写了什么。
一组可以在同一题里既写“可推出”又写“不可推出”，或把几种原因代码轮流列一遍来对冲。
本模块不改这条规则（那是 #60 的事），只把受影响的命中数单独数出来：`hits_after_false_accept`、
`hits_with_mixed_verdicts_within_k`。
"""

from __future__ import annotations

from typing import Any

CATEGORIES = ("hit", "zero_hit", "refused", "timeout", "error", "unmeasurable", "tampered")
# #63 的冻结状态里有 verification_pending，但那是给它自己的有限蕴含图核验用的。
# 这里的判定是 pm-blind 的记号级文本比对，不存在未决状态，所以这一项不适用。
VERIFICATION_UNRESOLVED = {"count": None, "status": "not_applicable_in_standin"}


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
