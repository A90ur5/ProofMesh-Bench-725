"""复算与承诺核对：重算封存承诺、冻结摘要与评分报告，逐项比对。"""

from __future__ import annotations

from typing import Any

from .canonical import TOOL_VERSION, digest_obj
from .freeze import freeze_responses
from .publish import build_public_pack, pack_mismatch_reasons, published_policy
from .score import score_run
from .seal import check_bundle_against_commitment
from .validate import require_valid


def verify_run(
    bundle: dict[str, Any],
    commitment: dict[str, Any],
    pack: dict[str, Any],
    frozen: dict[str, Any],
    responses_doc: dict[str, Any],
    report: dict[str, Any],
) -> dict[str, Any]:
    """返回复算报告；`ok=True` 当且仅当承诺、冻结与评分复算全部一致。"""
    require_valid(report, "documents.schema.json", "score report", "#/$defs/ScoreReport")
    issues: list[str] = []

    commitment_issues = check_bundle_against_commitment(bundle, commitment)
    for i in commitment_issues:
        issues.append(f"commitment:{i['item_id']}:{i['issue']}")

    # 保管端重建：按承诺与固定发布策略从封存包重建候选可见包，逐项核对实际包（题面、题集、题序、摘要）。
    projection_ok = False
    projection_reasons: list[str] = []
    if not commitment_issues:
        include_unqualified = published_policy(pack, bundle)
        try:
            expected_pack = build_public_pack(bundle, commitment, include_unqualified=include_unqualified)
            if expected_pack == pack:
                projection_ok = True
            else:
                projection_reasons.extend(
                    pack_mismatch_reasons(pack, bundle, commitment, include_unqualified=include_unqualified)
                )
        except Exception as exc:  # noqa: BLE001 - 重建失败一律记为不一致
            projection_reasons.append(f"rebuild_error:{exc.__class__.__name__}")
        if not projection_ok:
            issues.append(
                "pack_projection_mismatch: public pack is not the sealed bundle's published projection ("
                + ("; ".join(projection_reasons[:4]) or "differs from rebuilt pack")
                + ")"
            )

    frozen_ok = True
    try:
        recomputed_frozen = freeze_responses(
            responses_doc,
            pack,
            now=frozen["frozen_at"],
            bundle=bundle if projection_ok else None,
            commitment=commitment if projection_ok else None,
        )
        frozen_ok = recomputed_frozen == frozen
    except Exception as exc:  # noqa: BLE001 - 复算失败一律记为不一致
        frozen_ok = False
        issues.append(f"frozen_recompute_error:{exc.__class__.__name__}")
    if not frozen_ok:
        issues.append("frozen_mismatch: responses or pack differ from the frozen receipt")

    body = {k: v for k, v in report.items() if k != "report_sha256"}
    report_self_ok = digest_obj(body) == report["report_sha256"]
    if not report_self_ok:
        issues.append("report_digest_mismatch")
    refs_ok = (
        report["commitment_sha256"] == commitment["set_commitment_sha256"]
        and report["frozen_sha256"] == digest_obj(frozen)
        and report["pack_sha256"] == pack["pack_sha256"]
    )
    if not refs_ok:
        issues.append("report_references_mismatch")

    recompute_ok = False
    recomputed_verdicts: dict[str, str] = {}
    if report_self_ok:
        try:
            recomputed = score_run(bundle, commitment, pack, frozen, responses_doc)
            recompute_ok = recomputed == report
            recomputed_verdicts = {r["item_id"]: r["verdict"] for r in recomputed["items"]}
        except Exception as exc:  # noqa: BLE001
            issues.append(f"score_recompute_error:{exc.__class__.__name__}")
    if report_self_ok and not recompute_ok:
        issues.append("score_recompute_mismatch")

    return {
        "schema": "pm-blind/verify-report/v1",
        "tool_version": TOOL_VERSION,
        "set_id": bundle["set_id"],
        "run_id": frozen["run_id"],
        "checks": {
            "commitment_ok": not commitment_issues,
            "pack_projection_ok": projection_ok,
            "frozen_ok": frozen_ok,
            "report_digest_ok": report_self_ok,
            "report_references_ok": refs_ok,
            "score_recompute_ok": recompute_ok,
        },
        "ok": not issues,
        "issues": issues,
        "recomputed_verdicts": recomputed_verdicts,
    }
