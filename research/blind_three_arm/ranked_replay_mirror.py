"""`research/ranked_replay/freeze.py` 结构校验规则的本地镜像。#63 合入 dev 后删除本文件。

镜像对象：PR #63（对应 #60，作者另有其人）在提交 `353b662f27813138d7ca23ffbe23e670967dfe74` 上的
`research/ranked_replay/freeze.py`，冻结格式 `pm725.ranked-replay/frozen/v1`。该 PR 在写本文件时
未复核、未合入，格式可能再变。

为什么要有镜像：#63 不在 dev 上，本适配层必须在没有它的 dev 上照样能跑。`int2_binding.py` 的做法是
能导入 `research.ranked_replay.freeze` 就同时用它校验，导入不了就只用这里的镜像。

镜像只含冻结快照的结构规则（键集合、状态词表、题目清单、候选外形），按那份文件逐条对照后用本包的
写法重写，不是原文件的拷贝。判分、简单基线、U/S 实验都不在这里，本包也没有实现它们。
`tests/test_int3_blind_three_arm.py` 里有一组用例，在 `research.ranked_replay` 可导入时
逐个篡改样例快照，断言镜像与真实校验函数的接受/拒收结论一致；不可导入时这组用例跳过并说明原因。
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from .common import digest_obj, is_hex64

MIRRORED_COMMIT = "353b662f27813138d7ca23ffbe23e670967dfe74"
SCHEMA = "pm725.ranked-replay/frozen/v1"
STATUSES = frozenset({"answered", "empty", "refused", "timeout", "unmeasurable", "verification_pending"})
SNAPSHOT_KEYS = frozenset({"schema", "pack_sha256", "run_id", "model_id", "version_sha256", "k", "rows"})
ROW_KEYS = frozenset({"item_id", "seed", "status", "candidates", "simple"})
CANDIDATE_KEYS = frozenset(
    {"candidate_id", "premises", "conclusion", "path_node_ids", "v4_trivial_bridge", "cross_slot_unaligned"}
)
_LIST_FIELDS = ("premises", "path_node_ids")
_FLAG_FIELDS = ("v4_trivial_bridge", "cross_slot_unaligned")


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _check_candidate(candidate: Any) -> None:
    if not isinstance(candidate, dict) or set(candidate) != CANDIDATE_KEYS:
        raise ValueError("candidate keys must be exactly the published six")
    if not _text(candidate["candidate_id"]) or not _text(candidate["conclusion"]):
        raise ValueError("candidate_id and conclusion must be non-blank text")
    for field in _LIST_FIELDS:
        values = candidate[field]
        if not isinstance(values, list) or not all(_text(v) for v in values) or len(set(values)) != len(values):
            raise ValueError(f"{field} must be a list of distinct non-blank strings")
    if not all(type(candidate[field]) is bool for field in _FLAG_FIELDS):
        raise ValueError("audit flags must be booleans")


def trial_id(entry: Any) -> tuple[str, int]:
    """`(item_id, seed)`：题包清单与快照行共用的试次标识。种子必须是整数（布尔值不算）。"""
    if not isinstance(entry, dict):
        raise ValueError("a roster entry must be an object")
    item_id, seed = entry.get("item_id"), entry.get("seed")
    if not _text(item_id) or type(seed) is not int:
        raise ValueError("a roster entry needs a non-blank item_id and an integer seed")
    return item_id, seed


def validate(pack: Any, frozen: Any) -> None:
    """通过则无返回值；任何不符抛 `ValueError`。只查结构，不判对错。"""
    if not isinstance(frozen, dict) or set(frozen) != SNAPSHOT_KEYS:
        raise ValueError("snapshot keys must be exactly the published seven")
    if frozen["schema"] != SCHEMA or frozen["pack_sha256"] != digest_obj(pack):
        raise ValueError("wrong schema, or the snapshot was not made against this pack")
    if not _text(frozen["run_id"]) or not _text(frozen["model_id"]):
        raise ValueError("run_id and model_id must be non-blank text")
    if not is_hex64(frozen["version_sha256"]):
        raise ValueError("version_sha256 must be 64 lowercase hex characters")
    if type(frozen["k"]) is not int or frozen["k"] < 1:
        raise ValueError("k must be a positive integer")
    if not isinstance(pack, dict) or not isinstance(pack.get("items"), list) or not isinstance(frozen["rows"], list):
        raise ValueError("pack items and snapshot rows must be lists")
    roster = [trial_id(item) for item in pack["items"]]
    if not roster or len(set(roster)) != len(roster):
        raise ValueError("the pack roster is empty or repeats a trial")
    if [trial_id(row) for row in frozen["rows"]] != roster:
        raise ValueError("rows do not match the pack roster: a trial is missing, repeated or exchanged")
    for row in frozen["rows"]:
        if set(row) != ROW_KEYS or not isinstance(row["status"], str) or row["status"] not in STATUSES:
            raise ValueError("row keys or status are not the published ones")
        candidates = row["candidates"]
        if not isinstance(candidates, list) or bool(candidates) != (row["status"] == "answered"):
            raise ValueError("only an answered row carries candidates, and an answered row carries at least one")
        for candidate in candidates:
            _check_candidate(candidate)
        if len({c["candidate_id"] for c in candidates}) != len(candidates):
            raise ValueError("candidate_id repeats inside one trial")
        if row["simple"] is not None:
            _check_candidate(row["simple"])


def freeze_ranked(pack: Any, rows: Any, *, k: Any, run_id: Any, model_id: Any, version_sha256: Any) -> dict[str, Any]:
    """组装快照并校验。名次就是 `candidates` 的数组下标（从 1 起），快照里没有任何自报分数。"""
    snapshot = {
        "schema": SCHEMA,
        "pack_sha256": digest_obj(pack),
        "run_id": run_id,
        "model_id": model_id,
        "version_sha256": version_sha256,
        "k": k,
        "rows": deepcopy(rows),
    }
    validate(pack, snapshot)
    return snapshot
