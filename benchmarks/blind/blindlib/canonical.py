"""规范化 JSON、摘要与严格读取（仅标准库）。

所有封存承诺、冻结摘要与评分报告都建立在同一套规范化口径上：
`canonical_bytes`（键排序、紧凑分隔符、非 ASCII 原样 UTF-8、拒绝 NaN/Infinity）。
陈述判等用 `statement_key`：只做记号级归一化（Unicode NFC、空白折叠、纯记号别名、
剥最外层冗余括号），不做 α-改名、交换律或比较方向翻转。
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

TOOL_VERSION = "pm-blind-tools/0.1.0"
MAX_JSON_BYTES = 64 * 1024 * 1024
ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


class BlindError(ValueError):
    """盲测工具的输入/流程错误（fail-closed）。"""


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise BlindError(f"duplicate JSON key: {key!r}")
        out[key] = value
    return out


def _reject_nonfinite(constant: str) -> Any:
    raise BlindError(f"non-finite JSON constant not allowed: {constant}")


def canonical_bytes(obj: Any) -> bytes:
    try:
        text = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise BlindError(f"object is not canonicalizable: {exc}") from exc
    return text.encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def digest_obj(obj: Any) -> str:
    return sha256_hex(canonical_bytes(obj))


def load_json(path: str | Path, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    p = Path(path)
    try:
        if p.is_symlink():
            raise BlindError(f"refusing to read symlink: {p}")
        raw = p.read_bytes()
    except OSError as exc:
        raise BlindError(f"cannot read {p}: {exc.__class__.__name__}") from exc
    if len(raw) > max_bytes:
        raise BlindError(f"{p} exceeds {max_bytes} bytes")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise BlindError(f"{p} is not valid UTF-8") from exc
    try:
        return json.loads(text, object_pairs_hook=_reject_duplicate_keys, parse_constant=_reject_nonfinite)
    except json.JSONDecodeError as exc:
        raise BlindError(f"{p} is not valid JSON: {exc}") from exc


def dump_json(path: str | Path, obj: Any) -> None:
    """写出稳定排序、LF 换行的 UTF-8 JSON（便于复算与人工审阅）。"""
    try:
        text = json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    except (TypeError, ValueError) as exc:
        raise BlindError(f"object is not serializable: {exc}") from exc
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text.encode("utf-8"))


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def require_iso_utc(value: Any, what: str) -> str:
    if not isinstance(value, str) or not ISO_UTC_RE.match(value):
        raise BlindError(f"{what} must be ISO UTC YYYY-MM-DDTHH:MM:SSZ, got {value!r}")
    return value


def normalize_text(text: Any) -> str:
    """NFC + 剔除控制/格式字符 + 空白折叠。"""
    s = unicodedata.normalize("NFC", str(text))
    s = "".join(" " if ch.isspace() else ch for ch in s if unicodedata.category(ch) not in ("Cc", "Cf", "Co", "Cs", "Cn"))
    return " ".join(s.split())


_TOKEN_RE = re.compile(
    r"<->|<=>|->|=>|<=|>=|!=|:=|/\\|\\/|∀|∃!|∃|[^\W\d][\w'!?₀-₉]*(?:\.[^\W\d][\w'!?₀-₉]*)*|\d+|[^\s]",
    re.UNICODE,
)
# 纯记号别名：只统一同一记号的不同写法，不改变结构。
_TOKEN_ALIASES = {
    "→": "->",
    "⟶": "->",
    "↔": "<->",
    "⟷": "<->",
    "≤": "<=",
    "≥": ">=",
    "≠": "!=",
    "∧": "/\\",
    "∨": "\\/",
    "¬": "~",
    "∀": "forall",
    "∃": "exists",
    "∃!": "exists!",
    "ℕ": "Nat",
    "ℤ": "Int",
    "ℚ": "Rat",
    "ℝ": "Real",
}


def _strip_outer_parens(tokens: list[str]) -> list[str]:
    while len(tokens) >= 2 and tokens[0] == "(" and tokens[-1] == ")":
        depth = 0
        for i, tok in enumerate(tokens):
            depth += tok == "("
            depth -= tok == ")"
            if depth == 0 and i < len(tokens) - 1:
                return tokens
        tokens = tokens[1:-1]
    return tokens


def statement_key(text: Any) -> str:
    """陈述的记号级判等键（保守：宁可判不等，不可虚构相等）。"""
    s = normalize_text(text)
    if not s:
        return ""
    if "--" in s or '"' in s:
        # 行注释记号与字符串字面量：只与逐字相同（经 NFC/空白折叠）的输入相等。
        return "raw:" + s
    tokens = [_TOKEN_ALIASES.get(t, t) for t in _TOKEN_RE.findall(s)]
    return " ".join(_strip_outer_parens(tokens))


def statement_set(texts: Any) -> tuple[str, ...]:
    """前提集合的判等键：去重后排序，顺序无关。"""
    if not isinstance(texts, (list, tuple)):
        raise BlindError("premises must be a list of strings")
    keys = {statement_key(t) for t in texts}
    keys.discard("")
    return tuple(sorted(keys))
