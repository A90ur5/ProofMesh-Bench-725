"""冻结回执：评分之前，把三组的有序输出与当时的发布、配置一起钉死。

每组绑定：匿名题号及其顺序、逐条候选摘要（有序）、用量摘要、没有作答的行自报的原因的摘要、k、种子、模型与版本摘要、
运行配置摘要、三组可见包摘要、发布策略、输出目录的文件清单，以及 INT-2 冻结快照的绑定
（`int2_binding`：快照摘要 `frozen_sha256` 和每条候选的元组索引，见 `int2_binding.py`）。
回执写两份：`frozen/freeze_receipt.json`（评测方）和 `custodian/freeze_receipt.json`（保管端留存）。
评分与复算只认保管端那一份；它的摘要 `freeze_receipt_sha256` 会写进每一份 pm-blind 的 `run_id` 和两份报告，
所以“先评分后冻结”或“冻结后改输出”都对不上。

一组没过冻结前的检查时有两种做法。默认是整次停下，什么都不冻结。`freeze --record-arm-rejections` 则照常冻结
过了检查的组，并在回执里给没过的那一组记一条拒收（`pm-int3/arm-freeze-rejected/v1`：检测代码，加上它当时那份
输出的文件清单；文件本身原样留在 `frozen/arms/<组>/` 作证据）。拒收记录和别的组条目一样进回执摘要，
评分时这一组不判分，整组记 `tampered`，原因就是那个检测代码；保管端另把同样的检查在证据上重做一遍（`scoring.py`）。
没有一组被拒收时，两种做法写出的回执逐字节相同。
"""

from __future__ import annotations

import re
from typing import Any

from . import int2_binding
from .arm_io import item_content_digests
from .common import ARMS, digest_obj, digest_ok, files_digest, with_digest
from .runconfig import model_version_digest

# 冻结时被拒收的组在回执里的条目。它没有逐题内容和 INT-2 绑定：这一组没有进入冻结，也不会被判分。
REJECTED_SCHEMA = "pm-int3/arm-freeze-rejected/v1"
REJECTED_STATE = "rejected_at_freeze"
# 回执里有拒收记录时，评分与复算各报一条这个代码（另报拒收的原因代码本身）。
REJECTION_ISSUE = "arm_rejected_at_freeze"
# 拒收的原因代码会进脱敏报告，所以只能是本层检测代码那种写法，不能是任意文本。
_CODE_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

# 组级字段：任何一项与保管端留存的回执不同，这一组全部题记 tampered。
ARM_LEVEL_FIELDS = (
    "arm",
    "system_id",
    "model_version_sha256",
    "status",
    "release_sha256",
    "arm_pack_sha256",
    "arm_input_sha256",
    "run_config_sha256",
    "release_policy_sha256",
    "cache_namespace",
    "k",
    "seed",
)


def build_arm_freeze(
    arm_output: dict[str, Any],
    *,
    run_config: dict[str, Any],
    release: dict[str, Any],
    output_files: dict[str, str],
    pack_view: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """返回 `(一组的冻结记录, 该组的 INT-2 冻结快照)`。调用前输出文档必须已通过 `validate_arm_output`。

    `pack_view` 是 `int2_binding.build_pack_view` 的结果：评测方由 `public/` 算，保管端由自己的材料算。
    """
    arm = arm_output["arm"]
    model_sha = model_version_digest(run_config, arm)
    snapshot = int2_binding.build_snapshot(arm_output, pack_view=pack_view, run_config=run_config)
    items = item_content_digests(arm_output)
    body = {
        "schema": "pm-int3/arm-freeze/v1",
        "arm": arm,
        "system_id": arm_output["system_id"],
        "model_version_sha256": model_sha,
        "status": arm_output["status"],
        "release_sha256": arm_output["release_sha256"],
        "arm_pack_sha256": release["arm_pack_sha256"],
        "arm_input_sha256": arm_output["arm_input_sha256"],
        "run_config_sha256": arm_output["run_config_sha256"],
        "release_policy": release["release_policy"],
        "release_policy_sha256": release["release_policy_sha256"],
        "cache_namespace": arm_output["cache_namespace"],
        "k": arm_output["k"],
        "seed": arm_output["seed"],
        "anon_ids": [it["anon_id"] for it in items],
        "items": items,
        "items_sha256": digest_obj(items),
        "arm_output_sha256": digest_obj(arm_output),
        "output_files": dict(sorted(output_files.items())),
        "output_files_sha256": files_digest(output_files),
        "int2_binding": int2_binding.binding(snapshot, status=arm_output["status"], seed=arm_output["seed"]),
    }
    return with_digest(body, "arm_freeze_sha256"), snapshot


def is_rejected(entry: Any) -> bool:
    """回执里这一组的条目是不是一条冻结时的拒收记录。"""
    return isinstance(entry, dict) and entry.get("schema") == REJECTED_SCHEMA


def rejected_arms(receipt: Any) -> tuple[str, ...]:
    """回执里记着冻结时被拒收的组；回执形状不对时返回空（形状另由 `receipt_self_issues` 报）。"""
    arms = receipt.get("arms") if isinstance(receipt, dict) else None
    if not isinstance(arms, dict):
        return ()
    return tuple(arm for arm in ARMS if is_rejected(arms.get(arm)))


def build_arm_rejection(
    arm: str, code: str, *, run_config: dict[str, Any], release: dict[str, Any], output_files: dict[str, str] | None
) -> dict[str, Any]:
    """一组在冻结时被拒收的记录。`output_files` 是它当时那份输出目录的文件清单（证据，原样留在冻结目录里）；

    目录列不出来或带符号链接时拿不到清单，传 `None`：记 `evidence_copied = false`，冻结目录里这一组是空的。
    只记检测代码，不记报错原文：原文里可能带这一组自己起的文件名或它写在输出里的字符串。
    """
    files = dict(sorted((output_files or {}).items()))
    body = {
        "schema": REJECTED_SCHEMA,
        "arm": arm,
        "state": REJECTED_STATE,
        "rejection_code": code,
        "status": release["status"],
        "release_sha256": release["release_sha256"],
        "arm_pack_sha256": release["arm_pack_sha256"],
        "run_config_sha256": release["run_config_sha256"],
        "model_version_sha256": model_version_digest(run_config, arm),
        "evidence_copied": output_files is not None,
        "output_files": files,
        "output_files_sha256": files_digest(files),
    }
    return with_digest(body, "arm_freeze_sha256")


def build_receipt(arm_freezes: dict[str, dict[str, Any]], *, frozen_at: str, release: dict[str, Any]) -> dict[str, Any]:
    body = {
        "schema": "pm-int3/freeze-receipt/v1",
        "status": release["status"],
        # 调用方给出的标签（样例里是固定值），不是可信时间戳；先后顺序靠摘要绑定证明，不靠它。
        "frozen_at": frozen_at,
        "release_sha256": release["release_sha256"],
        "run_config_sha256": release["run_config_sha256"],
        "arm_freeze_sha256": {arm: arm_freezes[arm]["arm_freeze_sha256"] for arm in ARMS},
        "arms": {arm: arm_freezes[arm] for arm in ARMS},
    }
    return with_digest(body, "freeze_receipt_sha256")


def receipt_self_issues(receipt: Any) -> list[str]:
    """回执自身的摘要是否自洽（只说明没被粗心改动；防不了连摘要一起重算，那要靠保管端留存的副本）。"""
    if not isinstance(receipt, dict) or not isinstance(receipt.get("arms"), dict) or tuple(sorted(receipt["arms"])) != ARMS:
        return ["freeze_receipt_schema: not a pm-int3 freeze receipt"]
    issues = []
    if not digest_ok(receipt, "freeze_receipt_sha256"):
        issues.append("freeze_receipt_digest_mismatch: freeze_receipt_sha256 does not match the receipt body")
    for arm in ARMS:
        entry = receipt["arms"][arm]
        if not digest_ok(entry, "arm_freeze_sha256") or receipt.get("arm_freeze_sha256", {}).get(arm) != entry.get("arm_freeze_sha256"):
            issues.append(f"freeze_receipt_digest_mismatch: arm {arm} entry does not match its digest")
        if is_rejected(entry) and not _rejection_entry_ok(arm, entry):
            issues.append(f"freeze_receipt_schema: arm {arm} rejection entry is malformed")
    return issues


_REJECTION_KEYS = frozenset(
    {
        "schema",
        "arm",
        "state",
        "rejection_code",
        "status",
        "release_sha256",
        "arm_pack_sha256",
        "run_config_sha256",
        "model_version_sha256",
        "evidence_copied",
        "output_files",
        "output_files_sha256",
        "arm_freeze_sha256",
    }
)


def _rejection_entry_ok(arm: str, entry: dict[str, Any]) -> bool:
    """拒收条目只能是 `build_arm_rejection` 写出的那个样子：键集合封闭（不带逐题内容、INT-2 绑定之类别的东西）。"""
    code, files = entry.get("rejection_code"), entry.get("output_files")
    return (
        set(entry) == _REJECTION_KEYS
        and entry.get("arm") == arm
        and entry.get("state") == REJECTED_STATE
        and isinstance(code, str)
        and bool(_CODE_RE.match(code))
        and isinstance(entry.get("evidence_copied"), bool)
        and isinstance(files, dict)
        and all(isinstance(k, str) and isinstance(v, str) for k, v in files.items())
        and (entry["evidence_copied"] or not files)
        and entry.get("output_files_sha256") == files_digest(files)
    )


def _candidate_signature(arm_freeze: dict[str, Any]) -> str:
    return digest_obj([[it["anon_id"], it["status"], it["candidate_sha256s"]] for it in arm_freeze["items"]])


# 没有自报原因的行在回执里记的摘要（`arm_io.item_content_digests` 对 `null` 求的摘要）。
_NO_STATUS_REASON_SHA256 = digest_obj(None)


def compare_with_held(arm: str, recomputed: dict[str, Any], held_receipt: dict[str, Any]) -> tuple[str | None, dict[str, str]]:
    """把“由冻结目录现存输出重算的冻结记录”与保管端留存的回执逐项比对。

    返回 `(组级代码, {匿名题号: 题级代码})`。组级代码非空时这一组全部题记 tampered。
    """
    held = held_receipt["arms"][arm]
    if recomputed["arm_freeze_sha256"] == held["arm_freeze_sha256"]:
        return None, {}
    # 混组：本组现存的有序候选与冻结时另一组的完全相同，而与本组冻结时的不同。
    # 只比候选不比用量，所以把 usage.model_id 一并改掉的换组也认得出来。
    signature = _candidate_signature(recomputed)
    if signature != _candidate_signature(held):
        for other in ARMS:
            if other == arm or is_rejected(held_receipt["arms"][other]):
                continue  # 冻结时被拒收的组没有冻结过候选，无从对调
            if signature == _candidate_signature(held_receipt["arms"][other]):
                return f"arm_outputs_swapped: slot {arm} now holds the candidates frozen for arm {other}", {}
    for field in ARM_LEVEL_FIELDS:
        if recomputed[field] != held[field]:
            return f"{field}_changed_after_freeze: {arm}", {}
    if recomputed["anon_ids"] != held["anon_ids"]:
        if sorted(recomputed["anon_ids"]) == sorted(held["anon_ids"]):
            return f"item_order_changed: {arm}", {}
        return f"item_set_changed_after_freeze: {arm}", {}
    per_item: dict[str, str] = {}
    held_items = {it["anon_id"]: it for it in held["items"]}
    for item in recomputed["items"]:
        want = held_items[item["anon_id"]]
        if item == want:
            continue
        if item["candidate_sha256s"] != want["candidate_sha256s"]:
            same_set = sorted(item["candidate_sha256s"]) == sorted(want["candidate_sha256s"])
            per_item[item["anon_id"]] = "candidate_order_changed" if same_set else "candidates_changed_after_freeze"
        elif item["status"] != want["status"]:
            per_item[item["anon_id"]] = "status_changed_after_freeze"
        elif item["status_reason_sha256"] != want.get("status_reason_sha256", _NO_STATUS_REASON_SHA256):
            # 自报的原因在冻结后被改、被去掉，或冻结时没有而后来加上。
            # 留存条目里没有这一项的，是加这个字段之前的版本做的回执：那时的输出不可能带原因，按“没有原因”比。
            per_item[item["anon_id"]] = "status_reason_changed_after_freeze"
        elif item["usage_sha256"] != want["usage_sha256"]:
            per_item[item["anon_id"]] = "usage_changed_after_freeze"
        # 其余：这一题的内容逐项相同，只是两边条目的键不一样（回执是别的版本做的）。不记到这一题头上，
        # 由下面的组级判断处理：那里一定给出一个组级代码，这一组照样整组记 tampered。
    if not per_item:
        if recomputed["int2_binding"] != held["int2_binding"]:
            # 输出逐题都没变，但回执里记的 INT-2 绑定不是这些输出给出的那一份
            # （回执是按别的题包视图、别的冻结格式版本或别的接口提交做的，或者绑定被单独改过）。
            return f"int2_binding_mismatch: {arm}", {}
        # 逐题内容都一致，但文档别处或缓存文件变了（例如冻结后往 cache/ 里塞了文件）。
        return f"output_files_changed_after_freeze: {arm}", {}
    return None, per_item
