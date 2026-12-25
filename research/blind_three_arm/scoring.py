"""保管端评分：把每组“名次 r 的候选”投影成一份标准的 pm-blind 作答文件，再交给 pm-blind 冻结、评分、复算。

`derive_scores` 是纯函数：输入只有保管端持有的材料、保管端留存的冻结回执和冻结目录里的三组输出，
输出是全部评分产物（逐名次的 pm-blind 文档、保管端报告、脱敏报告）。评分与复算调用同一个函数，
所以复算天然只依赖“保管端输入 + 冻结产物”。

判分只有一处：`blindlib.score.score_run`。本模块不比较陈述，也不排序。
INT-2（#60 / PR #63）只提供冻结格式、绑定元组和信任锚规则（`int2_binding.py`）；它的判分只对合成 E1 蕴含图有定义，
这里没有导入也没有重写。保管端报告里逐条判定都挂着元组
`(frozen_sha256, item_id, seed, "candidates", candidate_id)`，其中 `frozen_sha256` 取自保管端留存的冻结回执。

脱敏报告的逐题部分只有各组自己交上来的东西（状态、用量）：它是冻结输出的函数，算它时不看封存的答案
（`public_item_row`）。逐题的对错类别、原因、首个正确名次只在保管端报告里（`arms.<组>.items`）：
每一组都知道自己每个名次写的是什么，公开“第 r 名是对的”就等于把这道题的答案（进而题型、子类）告诉它。
脱敏报告里关于对错的只有各组的汇总数。

留存回执里记着“冻结时被拒收”的组（`freeze.py`）不判分：整组记 `tampered`，原因是回执里的检测代码；
保管端另在留作证据的那份输出上把同样的检查重做一遍（`_rejection_review`），做不出同一个代码就另报一条。
"""

from __future__ import annotations

import re
from typing import Any

from benchmarks.blind.blindlib.canonical import TOOL_VERSION as BLIND_TOOL_VERSION
from benchmarks.blind.blindlib.freeze import freeze_responses
from benchmarks.blind.blindlib.score import VERDICTS as BLIND_VERDICTS
from benchmarks.blind.blindlib.score import score_run
from benchmarks.blind.blindlib.verify import verify_run
from research.three_arm_replay import paired, summarize

from . import int2_binding, int2_standin
from .arm_io import (
    STATUS_REASON_KEY,
    check_no_replay,
    cross_arm_overlap,
    leak_counts,
    replay_comparable,
    replayed_pairs,
    shared_artifacts,
    status_reason_of,
    validate_arm_output,
)
from .billing import NOT_MEASURED, arm_billing, has_complete_usage
from .common import ARMS, SIMULATION_STATUS, TOOL_VERSION, BlindError, Int3Error, digest_obj, issue_code, with_digest
from .freeze import REJECTION_ISSUE, build_arm_freeze, compare_with_held, is_rejected, receipt_self_issues, rejected_arms

SIMULATION_STATEMENT = (
    "本报告由冻结的规则模拟输出回放得到，没有调用任何模型。"
    "数字只说明适配链路能区分各类结果，不代表任何模型或系统的能力，也不能用来比较三组的优劣。"
)
SEALED_RUN_STATEMENT = (
    "本报告只含匿名题号、各组自己交上来的逐题状态与用量、以及各组的汇总数；"
    "逐题的对错与首个正确名次、答案、题型与原题号留在保管端。汇总数本身仍是关于答案的部分信息。"
)
# 脱敏报告逐题部分的范围说明（写进报告）。
PER_ITEM_SCOPE = {
    "public_fields": "arm_reported_status_and_usage_only",
    "outcomes_and_ranks": "custodian_report_only",
    "reason": "一组知道自己每个名次写的是什么；逐题公开对错或首个正确名次，就等于把那道题的答案告诉它。",
    # 汇总数没有拿掉，也拿不掉：它们仍是关于答案的部分信息，极端情形下能定位到题（文档第 8 节）。
    "aggregates": "partial_information_about_answers",
    "aggregates_note": "各组的命中数与类别计数由答案算出；全部命中、零命中或某个计数只有一题对得上时，能由它们定位到题。",
}
# 脱敏报告逐题行里允许出现的键：全部取自该组自己的冻结输出（经计费口径算出），与封存的答案无关。
# `status_reason`（没有作答的行自报的原因）不在其中，只进保管端报告：它同样是该组自报、与答案无关，
# 但它是由该组控制的自由文本，而公开侧不回显任何由三组控制的文本（`public_issue` 同一条规矩）。
PUBLIC_ITEM_KEYS = (
    "status",
    "billed_tokens",
    "billed_ms",
    "tokens_estimated",
    "attempts",
    "usage_measurement_status",
    "not_measured_fields",
)
_THREE_ARM_LABELS = {
    "hit": "valid_solution",
    "refused": "refusal",
    "timeout": "timeout",
    "error": "error",
    "unmeasurable": "unmeasurable",
    "tampered": "tampered",
}


def blind_run_id(study_id: str, arm: str, rank: int, freeze_receipt_sha256: str) -> str:
    """pm-blind 的 `run_id` 里带冻结回执摘要前 16 位：这份评分只能产生在冻结之后。"""
    return f"int3/{study_id}/{arm}/rank{rank}/{freeze_receipt_sha256[:16]}"


def _blind_usage(item: dict[str, Any], bill: dict[str, Any]) -> dict[str, Any] | None:
    """pm-blind 的 usage 只有一个 tokens_used：整行用量都实测时填含开销的计费合计，否则填 null。

    pm-blind 只凭 `tokens_used` 判断“有没有实测用量”。本层的计费还包括耗时和各项开销，
    而单题上限同时管 token 和耗时，所以任何一项未实测（哪怕只是 `duration_ms`）都算整行未实测：
    交给 pm-blind 的 `tokens_used` 是 null，它据此判 `unmeasurable/missing_usage` 并保留内容判定。
    已实测的那部分数字仍在计费行里（`billed_tokens` / `billed_ms`），不会丢。

    合成模拟运行里数字齐全的行状态是 `simulated`，不是 `measured`；它同样算“数字齐全”，照填。
    pm-blind 的格式只有 `tokens_used` 这一个位置，分不出实测和模拟：这一点由本层的计费行和两份报告标明。
    """
    usage = item["usage"]
    if usage is None:
        return None
    measured = has_complete_usage(bill)
    return {
        "model_id": usage["model_id"],
        "tokens_used": bill["billed_tokens"] if measured else None,
        "tokens_estimated": usage["tokens_estimated"],
        "duration_ms": bill["billed_ms"],
    }


def project_rank(
    arm_output: dict[str, Any], rank: int, *, to_item: dict[str, str], billing_rows: list[dict[str, Any]], run_id: str
) -> dict[str, Any]:
    """名次 `rank` 的 pm-blind 作答文件（严格符合 `response.schema.json`，题号换回原题号，只在保管端）。

    - 已作答且有第 rank 条候选：投影该候选；
    - 已作答但一条候选都没有：名次 1 投影为 `verdict=null` 的空答（pm-blind 判 wrong），其余名次不出行；
    - 已作答但候选不足 rank 条：该名次不出行（pm-blind 记 no_response，本层视为“该名次无候选”）；
    - 拒答、超时、报错：每个名次都投影同一条状态行。
    """
    responses = []
    for item, bill in zip(arm_output["items"], billing_rows):
        base = {"schema": "pm-blind/response/v1", "item_id": to_item[item["anon_id"]], "status": item["status"]}
        usage = _blind_usage(item, bill)
        candidates = item["candidates"]
        if item["status"] != "answered":
            responses.append({**base, "usage": usage})
        elif len(candidates) >= rank:
            cand = candidates[rank - 1]
            responses.append(
                {
                    **base,
                    "verdict": cand["verdict"],
                    "bridge": cand["bridge"],
                    "reason_code": cand["reason_code"],
                    "explanation": cand["explanation"],
                    "usage": usage,
                }
            )
        elif rank == 1:
            responses.append({**base, "verdict": None, "bridge": None, "reason_code": None, "explanation": "", "usage": usage})
    responses.sort(key=lambda r: r["item_id"])
    return {
        "schema": "pm-blind/responses/v1",
        "run_id": run_id,
        "system_id": arm_output["system_id"],
        "responses": responses,
    }


def _score_rank(custody: dict[str, Any], responses_doc: dict[str, Any], frozen_at: str) -> dict[str, Any]:
    bundle, commitment, pack = custody["bundle"], custody["commitment"], custody["stored_pack"]
    frozen = freeze_responses(responses_doc, pack, now=frozen_at)
    report = score_run(bundle, commitment, pack, frozen, responses_doc)
    verified = verify_run(bundle, commitment, pack, frozen, responses_doc, report)
    return {"responses": responses_doc, "frozen": frozen, "score_report": report, "verify_report": verified}


def _three_arm_row(anon_id: str, outcome: dict[str, Any], rank1: dict[str, Any] | None, bill: dict[str, Any] | None) -> dict[str, Any]:
    """#47 的行形状（Top-1 口径），只为调用它的 `summarize` / `paired`。"""
    category = outcome["top1"]
    label = _THREE_ARM_LABELS.get(category)
    if category == "zero_hit":
        if rank1 is not None and rank1["verdict"] == "false_accept":
            label = "false_accept"
        elif rank1 is not None and rank1.get("detail") == "false_reject":
            label = "wrong_rejection"
        else:
            label = "invalid_solution"  # #47 词表里没有“给了解但不对”，这是本层的扩展值
    overhead = bill["overhead"] if bill else {}
    return {
        "case_id": anon_id,
        "outcome": label,
        "valid_solution": category == "hit",
        "error_accepted": label == "false_accept",
        "tokens": bill["billed_tokens"] if bill else None,
        "duration_ms": bill["billed_ms"] if bill else None,
        "scheduler_retry_tokens": _add_known(overhead.get("scheduler_tokens"), overhead.get("retry_tokens")),
        "review_ms": overhead.get("review_ms"),
    }


def _add_known(a: Any, b: Any) -> int | None:
    return None if a is None or b is None else a + b


# 没给另行留存的冻结摘要时，`int2_snapshot_invalid` 的保管端原文后面补的一句（只在保管端报告里；公开侧只留代码和组）。
NOT_ANCHORED_HINT = (
    "the frozen output is exactly what the held receipt binds, so unless that receipt was replaced this is INT-2 or the adapter "
    "having changed since the freeze, not this arm; no out-of-band freeze digest was supplied, so the tool cannot tell"
)


def _bound_by_receipt(doc: Any, held_entry: dict[str, Any], pack_view: dict[str, Any]) -> bool:
    """冻结目录里这一组的输出是不是留存回执钉住的那一份，回执里的快照是不是对着同一份题包视图做的。

    两条都成立时，冻结那一步拿到的输入与现在逐字相同：那时组出了快照（回执里有它的摘要），现在的结论就应当一样。
    """
    binding = held_entry.get("int2_binding")
    return (
        isinstance(binding, dict)
        and digest_obj(doc) == held_entry.get("arm_output_sha256")
        and binding.get("pack_sha256") == digest_obj(pack_view)
    )


def _arm_scoped(code: str, arm: str, detail: str) -> str:
    """`代码: 组: 细节`。细节本来就以组名开头的（`int2_binding.build_snapshot` 的拒收）不再重复一遍组名。"""
    return f"{code}: {detail}" if detail.startswith(f"{arm}: ") else f"{code}: {arm}: {detail}"


def _score_arm(
    arm: str, custody: dict[str, Any], held: dict[str, Any], frozen_arm: dict[str, Any], global_code: str | None, anchored: bool = False
) -> dict[str, Any]:
    pub = custody["publication"]
    run_config = custody["run_config"]
    anon_ids = [it["anon_id"] for it in pub["arm_pack"]["items"]]
    result: dict[str, Any] = {
        "arm": arm,
        "arm_code": global_code,
        "item_codes": {},
        "ranks": {},
        "billing": None,
        "int2_snapshot": None,
        "arm_freeze_recomputed_sha256": None,
        "extra_issues": [],
        "freeze_rejection": None,
    }
    doc = frozen_arm.get("doc")
    held_entry = held["arms"][arm]
    if is_rejected(held_entry):
        # 留存回执里记着这一组在冻结时被拒收：不判分，整组记 tampered，原因就是回执里的检测代码。
        # 冻结目录里现在放着什么都不改变这一点（哪怕换上一份合规的输出）。
        result["extra_issues"].append(f"{REJECTION_ISSUE}: {arm}")
        if result["arm_code"] is None:
            code = held_entry["rejection_code"]
            result["arm_code"] = f"{code}: {arm}: rejected at freeze as recorded in the held receipt; nothing of this arm is scored"
    if result["arm_code"] is None and frozen_arm.get("load_error"):
        result["arm_code"] = frozen_arm["load_error"]
    if result["arm_code"] is None:
        try:
            validate_arm_output(
                doc,
                arm,
                run_config=run_config,
                release=pub["release"],
                arm_pack=pub["arm_pack"],
                arm_input_sha256=pub["custody_record"]["arm_input_sha256"],
            )
            result["billing"] = arm_billing(arm, doc, run_config)
            # 题包视图用保管端自己由封存材料重建的那一份，不读 frozen/int2/pack.json。
            arm_freeze, snapshot = build_arm_freeze(
                doc, run_config=run_config, release=pub["release"], output_files=frozen_arm["files"], pack_view=pub["int2_pack_view"]
            )
            result["int2_snapshot"] = snapshot
            result["arm_freeze_recomputed_sha256"] = arm_freeze["arm_freeze_sha256"]
            result["arm_code"], result["item_codes"] = compare_with_held(arm, arm_freeze, held)
        except Int3Error as exc:
            if exc.code == "int2_interface_drift":
                raise  # 接口变了不是哪一组的问题：整次评分停下，不把它记成 tampered
            result["arm_code"] = _arm_scoped(exc.code, arm, exc.detail)
            if exc.code == "int2_snapshot_invalid" and _bound_by_receipt(doc, held_entry, pub["int2_pack_view"]):
                # INT-2 拒收的是由“回执钉住的那份输出”重建的快照。同一份输入在冻结时组出了快照，所以变的不是这一组。
                # 回执对上了另行留存的摘要时，这一点站得住：整次停下，和接口自检不过时一样，不出把三组记成 tampered 的报告。
                # 没给摘要时站不住（留存回执可以连输出一起被重做），照旧记到这一组头上，原文里写明工具分辨不了。
                if anchored:
                    raise int2_binding.drift_at_score(arm, exc.detail) from exc
                result["arm_code"] += f"; {NOT_ANCHORED_HINT}"
        except (KeyError, TypeError, AttributeError, IndexError) as exc:
            result["arm_code"] = f"frozen_output_unreadable: {arm}: {exc.__class__.__name__}"
    # 保管端对冻结目录重做隔离检查（别组的缓存命名空间、缓存以外的文件、两组共用的字节）：
    # 回执自洽不代表评测方做过这项检查。违反时整组记 tampered。
    isolation = frozen_arm.get("isolation_error")
    if isolation:
        if result["arm_code"] is None:
            result["arm_code"], result["item_codes"], result["ranks"] = isolation, {}, {}
        else:
            result["extra_issues"].append(isolation)
    if result["arm_code"] is None:
        to_item = {p["anon_id"]: p["item_id"] for p in pub["anon_map"]["pairs"]}
        try:
            for rank in range(1, run_config["max_candidates"] + 1):
                run_id = blind_run_id(run_config["study_id"], arm, rank, held["freeze_receipt_sha256"])
                responses = project_rank(doc, rank, to_item=to_item, billing_rows=result["billing"]["rows"], run_id=run_id)
                result["ranks"][rank] = _score_rank(custody, responses, held["frozen_at"])
        except BlindError as exc:
            result["ranks"] = {}
            result["arm_code"] = f"blind_tool_rejected: {arm}: {exc}"

    to_item = {p["anon_id"]: p["item_id"] for p in pub["anon_map"]["pairs"]}
    rows_by_rank = {
        rank: {r["item_id"]: r for r in docs["score_report"]["items"]} for rank, docs in result["ranks"].items()
    }
    bills = {r["anon_id"]: r for r in result["billing"]["rows"]} if result["billing"] else {}
    # 各行自报的原因：与 `status` 同一个来历（冻结目录里现存、过了格式校验的输出）；输出被拒收时没有。
    reasons = {it["anon_id"]: status_reason_of(it) for it in doc["items"]} if result["billing"] else {}
    submitted = {}
    if result["arm_code"] is None:
        submitted = {it["anon_id"]: [c["verdict"] for c in it["candidates"]] for it in doc["items"]}
    outcomes, three_rows, items = [], [], []
    held_binding = held_entry.get("int2_binding")  # 冻结时被拒收的组没有绑定，也不会有正确名次
    for anon in anon_ids:
        rank_rows = [rows_by_rank[rank].get(to_item[anon]) for rank in sorted(rows_by_rank)]
        tamper = issue_code(result["arm_code"]) if result["arm_code"] else result["item_codes"].get(anon)
        outcome = int2_standin.classify(rank_rows, run_config["k"], tamper, submitted.get(anon))
        bill = bills.get(anon)
        first_correct = outcome["first_correct_rank"]
        outcomes.append(outcome)
        three_rows.append(_three_arm_row(anon, outcome, rank_rows[0] if rank_rows else None, bill))
        items.append(
            {
                "anon_id": anon,
                # 这一行只进保管端报告；脱敏报告的逐题行由 `public_item_row` 从中取各组自报的那几项。
                "status": bill["status"] if bill else None,
                # 没有作答的行自报的原因，原样照抄；没给或输出被拒收时为 null。不参与判分、分母和计费，不进脱敏报告。
                STATUS_REASON_KEY: reasons.get(anon),
                "top1": outcome["top1"],
                "topk": outcome["topk"],
                "reason": outcome["reason"],
                "first_correct_rank": first_correct,
                # 首个正确候选在 INT-2 快照里的位置（摘要取自保管端留存的回执）；没有正确候选或该题记 tampered 时为 null。
                # 这里是绑定元组的前四项加名次；带 candidate_id 的完整元组挂在同一份报告的逐名次判定上。
                "int2_first_correct": None if first_correct is None else int2_binding.rank_ref(held_binding, anon, first_correct),
                "billed_tokens": bill["billed_tokens"] if bill else None,
                "billed_ms": bill["billed_ms"] if bill else None,
                "tokens_estimated": bill["tokens_estimated"] if bill else None,
                "attempts": bill["attempts"] if bill else None,
                "usage_measurement_status": bill["measurement_status"] if bill else NOT_MEASURED,
                "not_measured_fields": bill["not_measured_fields"] if bill else ["arm_output_rejected"],
            }
        )
    result["outcomes"] = outcomes
    result["three_arm_rows"] = three_rows
    result["items"] = items
    # 逐名次判定挂元组时要用：冻结目录里现存的逐题输出（整组被拒收时为空）。
    result["frozen_items"] = {it["anon_id"]: it for it in doc["items"]} if result["arm_code"] is None else {}
    return result


def _billing_totals(result: dict[str, Any]) -> dict[str, Any]:
    if result["billing"] is not None:
        return result["billing"]["totals"]
    # 输出被拒收时没有可信的用量：合计记 null，不写 0。
    return {
        "billed_tokens_total": None,
        "billed_ms_total": None,
        "tokens_measurement_status": NOT_MEASURED,
        "ms_measurement_status": NOT_MEASURED,
        "cap_check": NOT_MEASURED,
        "reason": "arm_output_rejected",
    }


def _rank1_verdict_counts(result: dict[str, Any], published_item_ids: list[str]) -> dict[str, int] | None:
    """名次 1 的 pm-blind 判定计数（只数已发布的题；误收数 false_accept 在这里）。只给汇总，不给逐题。"""
    docs = result["ranks"].get(1)
    if not docs:
        return None
    rows = {r["item_id"]: r["verdict"] for r in docs["score_report"]["items"]}
    return {v: sum(1 for iid in published_item_ids if rows.get(iid) == v) for v in BLIND_VERDICTS}


_RATE_KEYS = ("success_rate", "wilson95", "difference")
_PUBLIC_SCOPE_RE = re.compile(r":\s*([ABC])(?:/(q-[0-9a-f]{20}|rank[0-9]+))?(?=:|$)")


def three_arm_public(doc: dict[str, Any], status: str) -> dict[str, Any]:
    """#47 的 `summarize` / `paired` 输出进脱敏报告之前的处理：标明来源和分母；模拟回放下去掉比率、差值和区间。

    #47 的比率以“观察到的行”为分母（排除不可测），与本层主报的固定分母不同。
    规则模拟输出上的差值和置信区间没有含义，还会引人去比较三组，所以 `synthetic_offline_only` 下只留计数。
    """
    out = {
        "denominator_rule": "three_arm_observed_excludes_unmeasurable",
        "status": status,
        **{k: v for k, v in doc.items() if status != SIMULATION_STATUS or k not in _RATE_KEYS},
    }
    if status == SIMULATION_STATUS:
        out["rates_and_intervals"] = "omitted_for_synthetic_offline_only"
    return out


def public_issue(text: str) -> str:
    """脱敏报告里的完整性问题只留 `代码`、`代码: 组`、`代码: 组/匿名题号` 或 `代码: 组/rank<r>`。

    完整文本里可能带一组自己起的文件名、它写在输出里的字符串或 pm-blind 的报错原文，
    这些留在保管端报告；公开侧不回显任何由三组控制的文本。
    """
    code = issue_code(text)
    match = _PUBLIC_SCOPE_RE.match(text[len(code) :])
    if not match:
        return code
    return f"{code}: {match.group(1)}" + (f"/{match.group(2)}" if match.group(2) else "")


def public_item_row(row: dict[str, Any]) -> dict[str, Any]:
    """脱敏报告里一组一题的行：只取该组自己交上来的状态与用量（`PUBLIC_ITEM_KEYS`）。

    对错类别、原因、首个正确名次不在其中：它们取决于封存的答案，只进保管端报告。
    """
    return {key: row[key] for key in PUBLIC_ITEM_KEYS}


def _rejection_review(arm: str, custody: dict[str, Any], held: dict[str, Any], frozen: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """保管端对“冻结时被拒收”这条记录的核对：不假定评测方的拒收有道理，也不假定证据没被动过。

    - 证据：冻结目录里这一组的文件清单要与回执钉住的 `output_files` 相同；没留证据的，目录应当是空的。
    - 重做：在证据上把冻结时的检查照样做一遍（只看这一组的那几步，加上跨组的两项），看得不得出回执里的那个代码。
      做不出（评测方记了一条站不住的拒收）另报 `freeze_rejection_not_reproduced`。
    哪种结果都不改变“这一组不判分”：回执里的拒收一经留存就撤不掉。
    """
    pub, run_config = custody["publication"], custody["run_config"]
    rejection, entry = held["arms"][arm], frozen[arm]
    code = rejection["rejection_code"]
    review = {"state": rejection["state"], "code": code, "evidence": "frozen_copy" if rejection["evidence_copied"] else "not_copied"}
    issues: list[str] = []
    if entry.get("int2_snapshot_present"):
        issues.append(f"int2_unexpected_file: {arm}")  # 被拒收的组不建快照
    if entry.get("files", {}) != rejection["output_files"]:
        review["custodian_recheck"] = "not_possible_evidence_changed"
        issues.append(f"rejection_evidence_changed_after_freeze: {arm}")
        return {"review": review, "issues": issues}
    if not rejection["evidence_copied"]:
        review["custodian_recheck"] = "not_possible_evidence_not_copied"
        return {"review": review, "issues": issues}
    found: list[str] = []
    own, doc = entry.get("precheck"), entry.get("doc")
    if own is None and doc is not None:
        try:
            validate_arm_output(
                doc,
                arm,
                run_config=run_config,
                release=pub["release"],
                arm_pack=pub["arm_pack"],
                arm_input_sha256=pub["custody_record"]["arm_input_sha256"],
            )
            arm_billing(arm, doc, run_config)
            build_arm_freeze(doc, run_config=run_config, release=pub["release"], output_files=entry["files"], pack_view=pub["int2_pack_view"])
        except Int3Error as exc:
            if exc.code == "int2_interface_drift":
                raise
            own = exc.code
        except (KeyError, TypeError, AttributeError, IndexError, UnicodeError):
            own = "malformed_document"
    if own is not None:
        found.append(own)
    if any(arm in (a, b) for a, _, b, _ in shared_artifacts({x: frozen[x].get("files", {}) for x in ARMS})):
        found.append("cross_arm_shared_artifact")
    # 形状不够比的文档（它自己的那一步检查已经记在 found 里）不参加重放比较，其余的照比。
    docs = {x: frozen[x]["doc"] for x in ARMS if replay_comparable(frozen[x].get("doc"))}
    if any(arm in pair for pair in replayed_pairs(docs)):
        found.append("cross_arm_replayed_output")
    review["custodian_recheck"] = "reproduced" if code in found else "not_reproduced"
    if code not in found:
        issues.append(f"freeze_rejection_not_reproduced: {arm}")
    return {"review": review, "issues": issues}


def derive_scores(
    custody: dict[str, Any], held: dict[str, Any], frozen: dict[str, dict[str, Any]], *, anchored: bool = False
) -> dict[str, Any]:
    """由保管端材料 + 留存回执 + 冻结输出重建全部评分产物。返回 `{"files": {相对路径: 文档}, "issues": [...]}`。

    `anchored` 是调用方核对过的事实：留存回执的摘要等于另行留存的那一个。它不进任何产物，同一批输入给不给它，
    写出的文件逐字节相同；它只决定一种情形怎么收场：INT-2 拒收由“回执钉住的那份输出”重建的快照时，
    有锚就整次停下（`int2_interface_drift`），没有锚就照旧记到那一组头上（`_score_arm`）。
    """
    pub = custody["publication"]
    run_config = custody["run_config"]
    release = pub["release"]
    issues: list[str] = list(receipt_self_issues(held))
    if issues:
        # 留存回执自身不自洽时无从比对，直接终止（这属于保管端自己的材料损坏）。
        raise Int3Error("held_freeze_receipt_invalid", "; ".join(issues))
    global_code = None
    if held["release_sha256"] != release["release_sha256"]:
        global_code = "release_mismatch: the freeze receipt was made against a release the custodian did not publish"
    elif held["run_config_sha256"] != release["run_config_sha256"]:
        global_code = "run_config_mismatch: the freeze receipt was made under a different run config"
    if custody["stored_pack"] != pub["pack"]:
        issues.append("blind_pack_mismatch: custodian/public_pack.json is not the sealed bundle's published projection")
    # 发布内容本身（由保管端材料重建的三组输入）带泄漏：不依赖 public/ 或 arms/ 还在不在，评分与复算都要报。
    release_leaks = dict(custody.get("release_leak_counts") or {})
    for category, count in sorted(release_leaks.items()):
        issues.append(f"leak_in_arm_input: release as rebuilt from custody: {category} x{count}")
    # 整份重放：没被拒收的组都读得出来时才比（读不出来的组另有代码）。冻结时被拒收的组留作证据的输出，
    # 形状够比的也放进来；形状不够比的不参加，不因为它让另外的组比不成。
    turned_away = set(rejected_arms(held))
    if global_code is None and all(frozen[arm].get("doc") is not None for arm in ARMS if arm not in turned_away):
        replay_docs = {
            arm: frozen[arm]["doc"] for arm in ARMS if arm not in turned_away or replay_comparable(frozen[arm].get("doc"))
        }
        try:
            check_no_replay(replay_docs)
        except (Int3Error, KeyError, TypeError) as exc:
            issues.append(str(exc) if isinstance(exc, Int3Error) else f"frozen_output_unreadable: {exc.__class__.__name__}")
    if global_code:
        issues.append(global_code)
    issues.extend(int2_file_issues(custody, held, frozen))

    results = {arm: _score_arm(arm, custody, held, frozen[arm], global_code, anchored) for arm in ARMS}
    files: dict[str, Any] = {}
    for arm in ARMS:
        res = results[arm]
        if is_rejected(held["arms"][arm]):
            reviewed = _rejection_review(arm, custody, held, frozen)
            res["freeze_rejection"] = reviewed["review"]
            res["extra_issues"].extend(reviewed["issues"])
        if res["arm_code"] and res["arm_code"] != global_code:
            issues.append(res["arm_code"])
        issues.extend(res["extra_issues"])
        for anon, code in sorted(res["item_codes"].items()):
            issues.append(f"{code}: {arm}/{anon}")
        for rank, docs in sorted(res["ranks"].items()):
            for name, doc in docs.items():
                files[f"custodian/blind/{arm}/rank{rank}/{name}.json"] = doc
            if not docs["score_report"]["integrity_ok"]:
                issues.append(f"blind_integrity_issue: {arm}/rank{rank}")
            if not docs["verify_report"]["ok"]:
                issues.append(f"blind_verify_failed: {arm}/rank{rank}")
        counts = leak_counts(frozen[arm].get("leaks", []))
        if counts:
            # 每组一行、按类别计数；逐条发现（文件、词）只在保管端报告里。
            issues.append(f"leak_in_arm_output: {arm}: " + ", ".join(f"{category} x{n}" for category, n in counts.items()))

    issues = sorted(set(issues))
    k, max_rank = run_config["k"], run_config["max_candidates"]
    arms_public: dict[str, Any] = {}
    for arm in ARMS:
        res = results[arm]
        totals = _billing_totals(res)
        arms_public[arm] = {
            "system_id": run_config["arms"][arm]["system_id"],
            "model_version_sha256": release["arms"][arm]["model_version_sha256"],
            "arm_freeze_sha256": held["arms"][arm]["arm_freeze_sha256"],
            # 冻结时被拒收的组没有 INT-2 快照，绑定记 null。
            "int2_binding": None if res["freeze_rejection"] else int2_binding.public_binding(held["arms"][arm]["int2_binding"]),
            "tamper_code": issue_code(res["arm_code"]) if res["arm_code"] else None,
            # 这一组是不是在冻结时就被拒收了（留存回执里的记录）：没有就是 null；有的话给检测代码、证据留没留、
            # 保管端在证据上重做检查的结果。被拒收的组不判分，上面的 tamper_code 就是拒收的代码。
            "freeze_rejection": res["freeze_rejection"],
            # 这一组的冻结产出（含缓存）里有没有扫到泄漏。有的话本层不改它的计数，只在这里标出来，
            # 同时整份报告 integrity_ok = false；该组成绩作废与否由维护者决定。
            "output_leak": {
                "flagged": bool(frozen[arm].get("leaks")),
                "counts_by_category": leak_counts(frozen[arm].get("leaks", [])),
            },
            **int2_standin.summarize_arm(res["outcomes"], k, max_rank),
            "rank1_blind_verdict_counts": _rank1_verdict_counts(res, [p["item_id"] for p in pub["anon_map"]["pairs"]]),
            "billing": totals,
            "three_arm_summary": {
                "source": "research.three_arm_replay.summarize",
                **three_arm_public(
                    summarize(res["three_arm_rows"], totals["billed_tokens_total"], totals["billed_ms_total"]), release["status"]
                ),
            },
        }
    three_arm = {arm: {"rows": results[arm]["three_arm_rows"]} for arm in ARMS}
    report = {
        "schema": "pm-int3/deidentified-report/v1",
        "tool_version": TOOL_VERSION,
        "blind_tool_version": BLIND_TOOL_VERSION,
        "status": release["status"],
        "statement": SIMULATION_STATEMENT if release["status"] == SIMULATION_STATUS else SEALED_RUN_STATEMENT,
        "integrity_ok": not issues,
        "integrity_issues": sorted({public_issue(i) for i in issues}),
        "release_leak_check": {
            "scope": "arm_inputs_rebuilt_from_custody",
            "ok": not release_leaks,
            "counts_by_category": release_leaks,
        },
        "cross_arm_overlap": cross_arm_overlap({arm: frozen[arm].get("doc") if results[arm]["arm_code"] is None else None for arm in ARMS}),
        "question_count": release["question_count"],
        "bindings": {
            "release_sha256": release["release_sha256"],
            "release_policy": release["release_policy"],
            "release_policy_sha256": release["release_policy_sha256"],
            "blind_commitment": release["blind_commitment"],
            "anon_map_commitment_sha256": release["anon_map_commitment_sha256"],
            "arm_pack_sha256": release["arm_pack_sha256"],
            "arm_input_sha256": pub["custody_record"]["arm_input_sha256"],
            "run_config_sha256": release["run_config_sha256"],
            "freeze_receipt_sha256": held["freeze_receipt_sha256"],
            "frozen_at": held["frozen_at"],
        },
        "run_config": run_config,
        "per_item_scope": dict(PER_ITEM_SCOPE),
        "arms": arms_public,
        "three_arm_paired_top1": {
            "source": "research.three_arm_replay.paired",
            "note": "成对计数，直接由 #47 的函数给出；合成回放下只是流程数据，不给差值。",
            "A_vs_B": three_arm_public(paired(three_arm["A"], three_arm["B"]), release["status"]),
            "A_vs_C": three_arm_public(paired(three_arm["A"], three_arm["C"]), release["status"]),
            "B_vs_C": three_arm_public(paired(three_arm["B"], three_arm["C"]), release["status"]),
        },
        "items": [
            {"anon_id": anon, "arms": {arm: public_item_row(results[arm]["items"][i]) for arm in ARMS}}
            for i, anon in enumerate(it["anon_id"] for it in pub["arm_pack"]["items"])
        ],
    }
    report = with_digest(report, "report_sha256")
    files["report/deidentified_report.json"] = report

    to_anon = {p["item_id"]: p["anon_id"] for p in pub["anon_map"]["pairs"]}
    custodian_report = {
        "schema": "pm-int3/custodian-report/v1",
        "tool_version": TOOL_VERSION,
        "status": release["status"],
        "set_id": custody["bundle"]["set_id"],
        "deidentified_report_sha256": report["report_sha256"],
        "freeze_receipt_sha256": held["freeze_receipt_sha256"],
        "pack_sha256": pub["pack"]["pack_sha256"],
        "stored_pack_matches_bundle": custody["stored_pack"] == pub["pack"],
        "anon_pairs": pub["anon_map"]["pairs"],
        "integrity_issues": issues,
        "release_leak_counts": release_leaks,
        "arms": {
            arm: {
                "arm_code": results[arm]["arm_code"],
                "arm_freeze_recomputed_sha256": results[arm]["arm_freeze_recomputed_sha256"],
                # 由冻结目录里现存的输出重建的快照摘要；与留存回执里的信任锚并列，二者不同说明输出在冻结后变了。
                "int2_frozen_sha256_held": None if results[arm]["freeze_rejection"] else held["arms"][arm]["int2_binding"]["frozen_sha256"],
                "freeze_rejection": results[arm]["freeze_rejection"],
                # 逐题的对错类别、原因、首个正确名次（只在这里，不进脱敏报告）。
                "items": results[arm]["items"],
                "int2_frozen_sha256_recomputed": digest_obj(results[arm]["int2_snapshot"]) if results[arm]["int2_snapshot"] else None,
                "three_arm_rows": results[arm]["three_arm_rows"],
                "ranks": {
                    str(rank): {
                        "run_id": docs["responses"]["run_id"],
                        "blind_frozen_sha256": docs["score_report"]["frozen_sha256"],
                        "blind_report_sha256": docs["score_report"]["report_sha256"],
                        "blind_integrity_ok": docs["score_report"]["integrity_ok"],
                        "blind_verify_ok": docs["verify_report"]["ok"],
                        # 逐条判定按 INT-2 元组挂接。判定是对冻结目录里现存的输出做的；只有所判候选确实是
                        # 留存绑定里冻结时的那一条，`int2_candidate` 才给出元组，否则为 null，
                        # 原因写在 `int2_candidate_state`（取值见 `int2_binding.judged_ref`）。
                        "verdicts": {
                            r["item_id"]: _verdict_entry(r, results[arm], held["arms"][arm]["int2_binding"], to_anon.get(r["item_id"]), rank)
                            for r in docs["score_report"]["items"]
                        },
                    }
                    for rank, docs in sorted(results[arm]["ranks"].items())
                },
            }
            for arm in ARMS
        },
        "output_leak_findings": {arm: frozen[arm].get("leaks", []) for arm in ARMS},
    }
    files["custodian/custodian_report.json"] = with_digest(custodian_report, "custodian_report_sha256")
    return {"files": files, "issues": issues, "report": report}


def _verdict_entry(
    row: dict[str, Any], result: dict[str, Any], held_binding: dict[str, Any], anon_id: str | None, rank: int
) -> dict[str, Any]:
    """保管端报告里的一条逐名次判定。冻结后被改过的题，判定照记，但不挂留存的元组。"""
    if anon_id is None:
        # 发布策略没有发布的题（未定题）：pm-blind 的评分报告对封存包里每道题都出行，这一行没有对应的冻结试次。
        ref, state = None, int2_binding.CANDIDATE_NOT_RELEASED
    else:
        ref, state = int2_binding.judged_ref(
            held_binding, result["frozen_items"].get(anon_id), anon_id, rank, result["item_codes"].get(anon_id)
        )
    return {"verdict": row["verdict"], "detail": row["detail"], "int2_candidate": ref, "int2_candidate_state": state}


def int2_file_issues(custody: dict[str, Any], held: dict[str, Any], frozen: dict[str, dict[str, Any]]) -> list[str]:
    """`frozen/int2/` 下的快照与题包视图对不对得上保管端另行留存的摘要。

    信任锚只取自保管端：快照的锚是留存回执里的 `int2_binding.frozen_sha256`，题包视图的锚是保管记录里的
    `int2_pack_sha256`（发布时由封存材料算出）。待检文件里没有自带摘要，也不从它们重建锚。
    对不上不改各组的计数：判分读的是冻结目录里的三组输出，它们另由留存回执逐题钉住；
    但整份报告 `integrity_ok = false`，按元组去 `frozen/int2/` 解析候选也会被 `int2_binding.resolve` 拒绝。
    """
    # 冻结目录是封闭的：多出来的文件、被重写过字节的快照（`pipeline.frozen_layout_issues`）一并在这里报。
    found: list[str] = list(frozen.get("layout_issues", []))
    pack_anchor = custody["publication"]["custody_record"]["int2_pack_sha256"]
    pack_view = frozen[ARMS[0]].get("int2_pack_view")
    if pack_view is None or digest_obj(pack_view) != pack_anchor:
        found.append("int2_pack_mismatch: frozen/int2 pack view is not the one the custodian recorded at publication")
    for arm in ARMS:
        if is_rejected(held["arms"][arm]):
            continue  # 冻结时被拒收的组没有快照；多出来的快照由 `_rejection_review` 报
        snapshot = frozen[arm].get("int2_snapshot")
        if snapshot is None or digest_obj(snapshot) != held["arms"][arm]["int2_binding"]["frozen_sha256"]:
            found.append(f"int2_frozen_mismatch: {arm}")
            continue
        try:
            # 摘要对得上锚之后再做一遍结构校验（INT-2 的 `validate`）。
            int2_binding.validate_snapshot(custody["publication"]["int2_pack_view"], snapshot)
        except Int3Error as exc:
            if exc.code == "int2_interface_drift":
                raise
            found.append(f"{exc.code}: {arm}")
    return found
