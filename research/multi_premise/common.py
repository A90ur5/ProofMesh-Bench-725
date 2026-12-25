"""各跳共用的常量、摘要与校验工具。规范 JSON 与严格读取直接复用 #49 的 `contract`。"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from research.relation_evidence.contract import ContractError, canonical, digest, load_json, utf8_console

__all__ = [
    "BUNDLE_SCHEMA", "CANDIDATE_SCHEMA", "EVIDENCE_SCHEMA", "HIDDEN_SCHEMA", "RECHECK_SCHEMA", "REPORT_SCHEMA",
    "SCORE_SCHEMA", "SOURCE_RECORD_SCHEMA", "TEXT_FORMS", "TRAJECTORY_AUDIT_SCHEMA", "ContractError", "HopError", "PKG",
    "REPO_ROOT", "SHA256",
    "canonical", "digest", "exact_keys", "file_sha256", "load_json", "non_empty_str", "seal", "sealed", "text_sha256",
    "utf8_console", "write_json", "write_text",
]

PKG = Path(__file__).resolve().parent
REPO_ROOT = PKG.parents[1]
SHA256 = re.compile(r"[0-9a-f]{64}")

SOURCE_RECORD_SCHEMA = "pm725.multi-premise.source-record/v1"
CANDIDATE_SCHEMA = "pm725.multi-premise.candidate/v1"
HIDDEN_SCHEMA = "pm725.multi-premise.hidden/v1"
RECHECK_SCHEMA = "pm725.multi-premise.source-recheck/v1"
EVIDENCE_SCHEMA = "pm725.multi-premise.evidence-item/v1"
BUNDLE_SCHEMA = "pm725.multi-premise.kernel-evidence/v1"
SCORE_SCHEMA = "pm725.multi-premise.score/v1"
TRAJECTORY_AUDIT_SCHEMA = "pm725.multi-premise.trajectory-audit/v1"
REPORT_SCHEMA = "pm725.multi-premise.int1-report/v1"

# 同一次计分调用里，隐藏记录与候选必须用同一种文本形态；不同形态之间不做模糊比较。
TEXT_FORMS = ("static_source", "kernel_pp")


class HopError(RuntimeError):
    """某一跳丢失、重复或调换了前提。属于管线缺陷，不是数学结论，一律中止而不是降级计分。"""


def exact_keys(obj: Any, where: str, required: set[str], optional: set[str] = frozenset()) -> dict[str, Any]:
    """字段必须恰好是约定的集合：缺字段与未知字段都报错并点名。"""
    if not isinstance(obj, dict):
        raise ContractError(f"{where} must be an object")
    missing, extra = sorted(required - set(obj)), sorted(set(obj) - required - set(optional))
    if missing or extra:
        raise ContractError(f"{where}: missing {missing}, unexpected {extra}")
    return obj


def non_empty_str(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ContractError(f"{where} must be a non-empty string")
    return value


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def seal(body: dict[str, Any], key: str) -> dict[str, Any]:
    """在 `body` 上追加自摘要字段 `key`（对其余全部字段的规范 JSON 取 SHA-256）。"""
    if key in body:
        raise ValueError(f"{key} is already present")
    return body | {key: digest(body)}


def sealed(doc: dict[str, Any], key: str) -> bool:
    return isinstance(doc.get(key), str) and doc[key] == digest({k: v for k, v in doc.items() if k != key})


def write_json(path: Path, obj: Any) -> None:
    """LF、UTF-8、键排序；文件内容只由 `obj` 决定。"""
    write_text(path, json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True, allow_nan=False) + "\n")


def write_text(path: Path, text: str) -> None:
    """LF、UTF-8 写文件。用 `open(newline=)` 而不是 `Path.write_text(newline=)`，后者要 Python 3.10。"""
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
