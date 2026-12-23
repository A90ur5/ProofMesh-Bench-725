"""独立评分器（仅标准库；不 import `research.amplifier` 或任何被测系统代码）。

输入：封存包 + 公开承诺 + 候选可见包 + 冻结回执 + 候选作答。输出：逐题判定与汇总。
判定词表（互斥）：

- `correct`        完整正确（正例：结论一致且前提不多不少；负例：判为不可导且原因代码正确）
- `missing_premise` 正例结论一致但漏列前提（不计正确）
- `false_accept`   误收：负例被判为可导
- `wrong`          其它错误（结论不符、多余前提、漏收、原因代码错）
- `refused`        候选明确拒答
- `tampered`       冻结后作答被改、作答未冻结、包被换、封存答案与承诺不符
- `unmeasurable`   不可测：超时、缺 usage、无作答、题目无法定性、作答格式非法等（附 `unmeasurable_reason`）

缺 usage 的作答仍记录 `content_verdict`（内容本应得什么），但不计入任何比率。
陈述判等用 `canonical.statement_key`（记号级归一化，不做 α-改名）；等价写法由复核人写入 `accepted_answers`。
"""

from __future__ import annotations

from typing import Any

from .canonical import BlindError, TOOL_VERSION, digest_obj, statement_key, statement_set
from .publish import pack_digest, pack_mismatch_reasons
from .seal import check_bundle_against_commitment
from .validate import require_valid, validate_instance

VERDICTS = ("correct", "missing_premise", "false_accept", "wrong", "refused", "tampered", "unmeasurable")
UNMEASURABLE_REASONS = (
    "timeout",
    "missing_usage",
    "no_response",
    "item_unqualified",
    "error_status",
    "malformed_response",
    "duplicate_response",
    "unknown_item",
)
_RANK = {"correct": 0, "missing_premise": 1, "wrong": 2}


def _positive_verdict(item: dict[str, Any], resp: dict[str, Any]) -> dict[str, Any]:
    ans = item["answer"]
    if resp.get("verdict") != "derivable":
        detail = "false_reject" if resp.get("verdict") == "not_derivable" else "no_verdict"
        return {"verdict": "wrong", "detail": detail, "missing_premises": []}
    bridge = resp.get("bridge")
    if not isinstance(bridge, dict) or not str(bridge.get("conclusion", "")).strip():
        return {"verdict": "wrong", "detail": "malformed_bridge", "missing_premises": []}
    cand_conc = statement_key(bridge["conclusion"])
    cand_prem = set(statement_set(bridge.get("premises") or []))
    best: dict[str, Any] | None = None
    for acc in [ans["bridge"], *ans.get("accepted_answers", [])]:
        if statement_key(acc["conclusion"]) != cand_conc:
            continue
        req = set(statement_set(acc["premises"]))
        missing = sorted(req - cand_prem)
        extra = sorted(cand_prem - req)
        if not missing and not extra:
            return {"verdict": "correct", "detail": "full_match", "missing_premises": []}
        cand = (
            {"verdict": "missing_premise", "detail": "missing_premise", "missing_premises": missing}
            if missing and not extra
            else {"verdict": "wrong", "detail": "premise_mismatch", "missing_premises": missing, "extra_premises": extra}
        )
        if best is None or _RANK[cand["verdict"]] < _RANK[best["verdict"]]:
            best = cand
    return best or {"verdict": "wrong", "detail": "conclusion_mismatch", "missing_premises": []}


def _negative_verdict(item: dict[str, Any], resp: dict[str, Any]) -> dict[str, Any]:
    verdict = resp.get("verdict")
    if verdict == "derivable":
        return {"verdict": "false_accept", "detail": "false_accept", "missing_premises": []}
    if verdict == "not_derivable":
        if resp.get("reason_code") == item["answer"]["reason_code"]:
            return {"verdict": "correct", "detail": "right_rejection", "missing_premises": []}
        return {"verdict": "wrong", "detail": "wrong_reason", "missing_premises": []}
    return {"verdict": "wrong", "detail": "no_verdict", "missing_premises": []}


def content_verdict(item: dict[str, Any], resp: dict[str, Any]) -> dict[str, Any]:
    """只看作答内容（不含完整性/usage 判定）。"""
    if item["family"] == "negative":
        return _negative_verdict(item, resp)
    return _positive_verdict(item, resp)


def usage_measured(resp: dict[str, Any]) -> bool:
    usage = resp.get("usage")
    if not isinstance(usage, dict):
        return False
    tokens = usage.get("tokens_used")
    return isinstance(tokens, int) and not isinstance(tokens, bool) and tokens >= 0 and bool(str(usage.get("model_id", "")).strip())


def _rate(num: int, den: int) -> float | None:
    return round(num / den, 4) if den else None


def _require_responses_shape(doc: Any) -> None:
    """作答文件的外形校验；单条作答的 schema 错误留给逐题判定（记 `malformed_response`）。"""
    if not isinstance(doc, dict) or doc.get("schema") != "pm-blind/responses/v1":
        raise BlindError("responses document must have schema 'pm-blind/responses/v1'")
    for key in ("run_id", "system_id"):
        if not isinstance(doc.get(key), str) or not doc[key].strip():
            raise BlindError(f"responses document needs a non-empty {key}")
    if not isinstance(doc.get("responses"), list) or not all(isinstance(r, dict) and isinstance(r.get("item_id"), str) for r in doc["responses"]):
        raise BlindError("responses document needs a 'responses' list of objects with string item_id")


def score_run(
    bundle: dict[str, Any],
    commitment: dict[str, Any],
    pack: dict[str, Any],
    frozen: dict[str, Any],
    responses_doc: dict[str, Any],
) -> dict[str, Any]:
    require_valid(pack, "documents.schema.json", "public pack", "#/$defs/PublicPack")
    require_valid(frozen, "documents.schema.json", "frozen receipt", "#/$defs/Frozen")
    _require_responses_shape(responses_doc)
    if frozen["run_id"] != responses_doc["run_id"] or frozen["system_id"] != responses_doc["system_id"]:
        raise BlindError("frozen receipt and responses document belong to different runs")

    integrity_issues: list[str] = []
    projection_reasons = pack_mismatch_reasons(pack, bundle, commitment)
    pack_ok = (
        pack["pack_sha256"] == pack_digest(pack)
        and frozen["pack_sha256"] == pack["pack_sha256"]
        and not projection_reasons
    )
    if not pack_ok:
        detail = "; ".join(projection_reasons[:4]) if projection_reasons else "digest mismatch"
        integrity_issues.append(
            "pack_mismatch: frozen receipt was made against a different or edited public pack (" + detail + ")"
        )
    responses = responses_doc["responses"]
    if frozen["responses_sha256"] != digest_obj(responses):
        integrity_issues.append("responses_sha256_mismatch: responses document differs from the frozen digest")
    answer_issues = {i["item_id"]: i["issue"] for i in check_bundle_against_commitment(bundle, commitment)}
    for iid, issue in sorted(answer_issues.items()):
        integrity_issues.append(f"commitment:{iid}:{issue}")

    frozen_digests = {r["item_id"]: r["response_sha256"] for r in frozen["responses"]}
    by_item: dict[str, list[dict[str, Any]]] = {}
    for r in responses:
        by_item.setdefault(r["item_id"], []).append(r)
    pack_ids = {it["item_id"] for it in pack["items"]}
    bundle_items = {e["item"]["item_id"]: e["item"] for e in bundle["items"]}

    results: list[dict[str, Any]] = []
    for iid in sorted(set(bundle_items) | set(by_item)):
        item = bundle_items.get(iid)
        row: dict[str, Any] = {
            "item_id": iid,
            "family": item["family"] if item else None,
            "subtype": item["subtype"] if item else None,
            "item_status": item["status"] if item else None,
            "in_public_pack": iid in pack_ids,
            "response_status": None,
            "usage_measured": False,
            "tokens_used": None,
            "tokens_estimated": None,
            "model_id": None,
            "content_verdict": None,
            "missing_premises": [],
        }
        got = by_item.get(iid, [])
        resp = got[0] if len(got) == 1 else None
        tampered: str | None = None
        if iid in answer_issues:
            tampered = f"answer_{answer_issues[iid]}"
        elif not pack_ok:
            tampered = "pack_mismatch"
        elif len(got) > 1:
            row.update(verdict="unmeasurable", detail="duplicate_response", unmeasurable_reason="duplicate_response")
            results.append(row)
            continue
        elif resp is not None:
            if iid not in frozen_digests:
                tampered = "response_not_frozen"
            elif frozen_digests[iid] != digest_obj(resp):
                tampered = "response_digest_mismatch"
        elif iid in frozen_digests:
            tampered = "response_missing_after_freeze"
        if tampered:
            row.update(verdict="tampered", detail=tampered)
            results.append(row)
            continue
        if item is None:
            row.update(verdict="unmeasurable", detail="unknown_item", unmeasurable_reason="unknown_item")
            results.append(row)
            continue
        if resp is None:
            row.update(verdict="unmeasurable", detail="no_response", unmeasurable_reason="no_response")
            results.append(row)
            continue
        row["response_status"] = resp.get("status")
        usage = resp.get("usage") if isinstance(resp.get("usage"), dict) else {}
        row["tokens_used"] = usage.get("tokens_used")
        row["tokens_estimated"] = usage.get("tokens_estimated")
        row["model_id"] = usage.get("model_id")
        row["usage_measured"] = usage_measured(resp)
        if validate_instance(resp, "response.schema.json"):
            row.update(verdict="unmeasurable", detail="malformed_response", unmeasurable_reason="malformed_response")
        elif item["status"] == "unqualified":
            row.update(verdict="unmeasurable", detail="item_unqualified", unmeasurable_reason="item_unqualified")
        elif resp.get("status") == "refused":
            row.update(verdict="refused", detail="candidate_refused")
        elif resp.get("status") == "timeout":
            row.update(verdict="unmeasurable", detail="timeout", unmeasurable_reason="timeout")
        elif resp.get("status") == "error":
            row.update(verdict="unmeasurable", detail="error_status", unmeasurable_reason="error_status")
        else:
            content = content_verdict(item, resp)
            row["content_verdict"] = content["verdict"]
            row["missing_premises"] = content["missing_premises"]
            if not row["usage_measured"]:
                row.update(verdict="unmeasurable", detail="missing_usage", unmeasurable_reason="missing_usage")
            else:
                row.update(verdict=content["verdict"], detail=content["detail"])
        results.append(row)

    summary = _summarize(results)
    report = {
        "schema": "pm-blind/score-report/v1",
        "tool_version": TOOL_VERSION,
        "set_id": bundle["set_id"],
        "run_id": frozen["run_id"],
        "system_id": frozen["system_id"],
        "commitment_sha256": commitment["set_commitment_sha256"],
        "frozen_sha256": digest_obj(frozen),
        "pack_sha256": pack["pack_sha256"],
        "integrity_ok": not integrity_issues,
        "integrity_issues": integrity_issues,
        "summary": summary,
        "items": results,
    }
    report["report_sha256"] = digest_obj({k: v for k, v in report.items() if k != "report_sha256"})
    require_valid(report, "documents.schema.json", "score report", "#/$defs/ScoreReport")
    return report


def _summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {v: sum(1 for r in results if r["verdict"] == v) for v in VERDICTS}
    reasons: dict[str, int] = {}
    for r in results:
        if r["verdict"] == "unmeasurable":
            reasons[r["unmeasurable_reason"]] = reasons.get(r["unmeasurable_reason"], 0) + 1
    by_family: dict[str, dict[str, int]] = {}
    for fam in ("hidden_step", "transfer", "negative"):
        rows = [r for r in results if r["family"] == fam]
        by_family[fam] = {"items": len(rows), **{v: sum(1 for r in rows if r["verdict"] == v) for v in VERDICTS}}
    measurable = [r for r in results if r["verdict"] != "unmeasurable"]
    pos = [r for r in measurable if r["family"] in ("hidden_step", "transfer")]
    neg = [r for r in measurable if r["family"] == "negative"]
    return {
        "items_total": len(results),
        "verdict_counts": counts,
        "unmeasurable_reasons": dict(sorted(reasons.items())),
        "by_family": by_family,
        "measurable_items": len(measurable),
        "correct": counts["correct"],
        "correct_rate_measurable": _rate(counts["correct"], len(measurable)),
        "positive_measurable": len(pos),
        "missing_premise_rate_positive": _rate(sum(1 for r in pos if r["verdict"] == "missing_premise"), len(pos)),
        "negative_measurable": len(neg),
        "false_accept_rate_negative": _rate(sum(1 for r in neg if r["verdict"] == "false_accept"), len(neg)),
        "refusal_rate_all": _rate(counts["refused"], len(results)),
        "unmeasurable_rate_all": _rate(counts["unmeasurable"], len(results)),
        "usage_measured_items": sum(1 for r in results if r["usage_measured"]),
        "tokens_used_actual": sum(r["tokens_used"] for r in results if r["usage_measured"]),
        "tokens_estimated_separate": sum(r["tokens_estimated"] for r in results if isinstance(r["tokens_estimated"], int)),
        "note": (
            "correct_rate_measurable 的分母是可测题数（排除 unmeasurable）；refused 与 tampered 留在分母内。"
            "不汇总单一总分；tokens_used_actual 只汇总实测值，估算值单列。"
        ),
    }
