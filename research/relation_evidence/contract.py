"""版本化输入输出、严格 JSON 读取与摘要。"""

from __future__ import annotations

import hashlib
import io
import json
import re
import sys
from pathlib import Path
from typing import Any

REQUEST_SCHEMA = "pm725.relation-evidence.request/v1"
RESULT_SCHEMA = "pm725.relation-evidence.result/v1"
SLOT_SCHEMA = "pm725.relation-evidence.slot/v1"
VERDICTS = ("supported", "conflict", "insufficient")
ORIGINS = ("real_corpus", "manual", "synthetic")
GOAL_KINDS = ("decl_type", "prop_def")
MAX_JSON_BYTES = 64 * 1024 * 1024
MAX_QUERIES = 20_000
MAX_DEPTH = 4
MAX_HEARTBEATS_K = 200_000
DEFAULT_BUDGET = {"max_depth": 2, "max_heartbeats_k": 20_000}

_NAME = re.compile(r"[^\W\d][\w'!?₀-₉]*(\.[^\W\d][\w'!?₀-₉]*)*")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}")


class ContractError(ValueError):
    """输入不符合契约。"""


def utf8_console() -> None:
    """Windows 控制台或重定向的默认编码写不出中文；保留各流原有的错误处理方式。"""
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors=stream.errors)


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(obj: Any) -> str:
    return hashlib.sha256(canonical(obj)).hexdigest()


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ContractError(f"duplicate JSON key {key!r}")
        out[key] = value
    return out


def _bad_constant(name: str) -> Any:
    raise ContractError(f"non-standard JSON constant {name}")


def load_json(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ContractError(f"not a regular file: {path}")
    if path.stat().st_size > MAX_JSON_BYTES:
        raise ContractError(f"file too large: {path}")
    try:
        obj = json.loads(
            path.read_text(encoding="utf-8"), object_pairs_hook=_no_duplicates, parse_constant=_bad_constant
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ContractError(f"invalid JSON in {path}: {exc}") from exc
    if not isinstance(obj, dict):
        raise ContractError("JSON root must be an object")
    return obj


def _keys(obj: Any, where: str, required: set[str], optional: set[str] = frozenset()) -> dict[str, Any]:
    if not isinstance(obj, dict):
        raise ContractError(f"{where} must be an object")
    missing, extra = required - set(obj), set(obj) - required - set(optional)
    if missing or extra:
        raise ContractError(f"{where}: missing {sorted(missing)}, unexpected {sorted(extra)}")
    return obj


def _name(value: Any, where: str) -> str:
    if not isinstance(value, str) or not _NAME.fullmatch(value):
        raise ContractError(f"{where}: invalid declaration name {value!r}")
    return value


def _ref(value: Any, where: str, extra: set[str] = frozenset()) -> dict[str, Any]:
    ref = _keys(value, where, {"name", "slot_id"} | set(extra), {"source_sha256"})
    _name(ref["name"], where)
    if not isinstance(ref["slot_id"], str) or not ref["slot_id"]:
        raise ContractError(f"{where}: slot_id must be a non-empty string")
    sha = ref.get("source_sha256")
    if sha is not None and (not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha)):
        raise ContractError(f"{where}: invalid source_sha256")
    return ref


def _note(obj: dict[str, Any], where: str) -> None:
    note = obj.get("note", "")
    if not isinstance(note, str) or len(note) > 2000 or not note.isprintable():
        raise ContractError(f"{where}.note must be a printable string of at most 2000 characters")


def _bounded_int(value: Any, where: str, high: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= high:
        raise ContractError(f"{where} must be an integer in 0..{high}")
    return value


def validate_request(req: Any) -> dict[str, Any]:
    _keys(req, "request", {"schema", "slot_id", "queries"}, {"note"})
    _note(req, "request")
    if req["schema"] != REQUEST_SCHEMA:
        raise ContractError(f"unsupported request schema {req['schema']!r}")
    if not isinstance(req["slot_id"], str) or not req["slot_id"]:
        raise ContractError("slot_id must be a non-empty string")
    queries = req["queries"]
    if not isinstance(queries, list) or not 1 <= len(queries) <= MAX_QUERIES:
        raise ContractError(f"queries must be a list of 1..{MAX_QUERIES}")
    seen: set[str] = set()
    for i, q in enumerate(queries):
        where = f"queries[{i}]"
        _keys(q, where, {"id", "origin", "goal", "candidate"}, {"evidence", "hidden", "budget", "note"})
        _note(q, where)
        if not isinstance(q["id"], str) or not _ID.fullmatch(q["id"]) or q["id"] in seen:
            raise ContractError(f"{where}: id must be unique and match {_ID.pattern}")
        seen.add(q["id"])
        if q["origin"] not in ORIGINS:
            raise ContractError(f"{where}: origin must be one of {ORIGINS}")
        goal = _ref(q["goal"], f"{where}.goal", {"kind"})
        if goal["kind"] not in GOAL_KINDS:
            raise ContractError(f"{where}.goal.kind must be one of {GOAL_KINDS}")
        _ref(q["candidate"], f"{where}.candidate")
        for key in ("evidence", "hidden"):
            if not isinstance(q.get(key, []), list):
                raise ContractError(f"{where}.{key} must be a list")
        for j, e in enumerate(q.get("evidence", [])):
            _ref(e, f"{where}.evidence[{j}]")
        for j, h in enumerate(q.get("hidden", [])):
            _name(h, f"{where}.hidden[{j}]")
        budget = _keys(q.get("budget", {}), f"{where}.budget", set(), {"max_depth", "max_heartbeats_k"})
        _bounded_int(budget.get("max_depth", 0), f"{where}.budget.max_depth", MAX_DEPTH)
        hb = _bounded_int(budget.get("max_heartbeats_k", 1), f"{where}.budget.max_heartbeats_k", MAX_HEARTBEATS_K)
        if hb == 0:  # Lean 把 0 当作“不限”
            raise ContractError(f"{where}.budget.max_heartbeats_k must be positive")
    try:
        canonical(req)
    except (ValueError, RecursionError) as exc:
        raise ContractError(f"request is not canonical JSON: {exc}") from exc
    return req


def load_slot(path: str | Path) -> dict[str, Any]:
    slot = load_json(path)
    _keys(
        slot, "slot",
        {"schema", "slot_id", "lean_toolchain", "lean_version", "lean_githash", "mathlib_loaded", "modules"},
        {"not_covered"},
    )
    if slot["schema"] != SLOT_SCHEMA:
        raise ContractError(f"unsupported slot schema {slot['schema']!r}")
    if not isinstance(slot["modules"], list) or not slot["modules"]:
        raise ContractError("slot.modules must be a non-empty list")
    seen: set[str] = set()
    for m in slot["modules"]:
        _keys(m, "slot.modules[]", {"module", "path", "sha256", "role"})
        # 模块名会成为临时目录中的文件名。
        name, path = m["module"], m["path"]
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name):
            raise ContractError(f"slot: invalid module name {name!r}")
        if name in seen or name in ("RelationEvidenceChecker", "Main", "Init", "Std", "Lean") or name.startswith("Replay"):
            raise ContractError(f"slot: duplicate or reserved module name {name!r}")
        seen.add(name)
        if not isinstance(path, str) or path.startswith("/") or "\\" in path or ".." in path.split("/"):
            raise ContractError(f"slot: module path must stay inside the repository: {path!r}")
    return slot
