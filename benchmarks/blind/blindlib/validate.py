"""只用标准库的 JSON Schema 子集校验器 + 盲测文档的语义校验。

支持的子集：`type`（含类型数组）、`const`、`enum`、`required`、`properties`、
`additionalProperties`（布尔或子 schema）、`items`、`minItems`/`maxItems`/`uniqueItems`、
`minLength`/`maxLength`、`pattern`、`minimum`/`maximum`、`anyOf`/`oneOf`、`$defs`，
以及 `$ref`（本地 `#/...` 或同目录的兄弟 schema 文件 `file.schema.json[#/...]`）。
遇到子集之外的关键字一律报错（fail-closed），避免“schema 写了但没校验”。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .canonical import BlindError, ISO_UTC_RE, load_json

SCHEMA_DIR = Path(__file__).resolve().parents[1] / "schema"
_SUPPORTED = {
    "$schema",
    "$id",
    "title",
    "description",
    "type",
    "const",
    "enum",
    "required",
    "properties",
    "additionalProperties",
    "items",
    "minItems",
    "maxItems",
    "uniqueItems",
    "minLength",
    "maxLength",
    "pattern",
    "minimum",
    "maximum",
    "anyOf",
    "oneOf",
    "$defs",
    "$ref",
}
_TYPE_CHECKS = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}
_SCHEMA_CACHE: dict[str, dict[str, Any]] = {}


def load_schema(name: str) -> dict[str, Any]:
    if name not in _SCHEMA_CACHE:
        if "/" in name or "\\" in name or name.startswith("."):
            raise BlindError(f"schema name must be a plain file name: {name!r}")
        schema = load_json(SCHEMA_DIR / name)
        if not isinstance(schema, dict):
            raise BlindError(f"schema {name} must be a JSON object")
        _SCHEMA_CACHE[name] = schema
    return _SCHEMA_CACHE[name]


def _resolve(ref: str, root: dict[str, Any], base: str) -> tuple[dict[str, Any], dict[str, Any], str]:
    """返回 `(目标 schema, 所在文件的根 schema, 所在文件名)`。"""
    file_part, _, pointer = ref.partition("#")
    if file_part:
        if "/" in file_part or "\\" in file_part or not file_part.endswith(".json"):
            raise BlindError(f"only sibling schema files are supported in $ref: {ref!r}")
        root = load_schema(file_part)
        base = file_part
    if pointer and not pointer.startswith("/"):
        raise BlindError(f"unsupported $ref pointer: {ref!r}")
    node: Any = root
    for part in pointer.lstrip("/").split("/") if pointer else []:
        if not isinstance(node, dict) or part not in node:
            raise BlindError(f"unresolvable $ref: {ref!r} (from {base})")
        node = node[part]
    if not isinstance(node, dict):
        raise BlindError(f"$ref target is not a schema: {ref!r}")
    return node, root, base


def _check_type(value: Any, expected: Any, path: str, errors: list[str]) -> None:
    types = expected if isinstance(expected, list) else [expected]
    for t in types:
        if t not in _TYPE_CHECKS:
            raise BlindError(f"unsupported type {t!r} at {path}")
        if _TYPE_CHECKS[t](value):
            return
    errors.append(f"{path}: expected type {expected!r}, got {type(value).__name__}")


def _validate(value: Any, schema: dict[str, Any], root: dict[str, Any], base: str, path: str, errors: list[str]) -> None:
    unknown = set(schema) - _SUPPORTED
    if unknown:
        raise BlindError(f"schema at {path} uses unsupported keywords: {sorted(unknown)}")
    if "$ref" in schema:
        target, new_root, new_base = _resolve(schema["$ref"], root, base)
        _validate(value, target, new_root, new_base, path, errors)
        return
    if "type" in schema:
        before = len(errors)
        _check_type(value, schema["type"], path, errors)
        if len(errors) > before:
            return
    if "const" in schema and value != schema["const"]:
        errors.append(f"{path}: expected const {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} not in enum {schema['enum']!r}")
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{path}: string shorter than {schema['minLength']}")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"{path}: string longer than {schema['maxLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{path}: {value!r} does not match pattern {schema['pattern']!r}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: {value} < minimum {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: {value} > maximum {schema['maximum']}")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{path}: fewer than {schema['minItems']} items")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{path}: more than {schema['maxItems']} items")
        if schema.get("uniqueItems") and len({repr(v) for v in value}) != len(value):
            errors.append(f"{path}: items are not unique")
        if "items" in schema:
            for i, item in enumerate(value):
                _validate(item, schema["items"], root, base, f"{path}[{i}]", errors)
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}: missing required property {key!r}")
        props = schema.get("properties", {})
        for key, sub in props.items():
            if key in value:
                _validate(value[key], sub, root, base, f"{path}.{key}", errors)
        extra = schema.get("additionalProperties", True)
        if extra is not True:
            for key in value:
                if key in props:
                    continue
                if extra is False:
                    errors.append(f"{path}: unexpected property {key!r}")
                else:
                    _validate(value[key], extra, root, base, f"{path}.{key}", errors)
    if "anyOf" in schema:
        if not any(not _collect(value, sub, root, base, path) for sub in schema["anyOf"]):
            errors.append(f"{path}: does not match anyOf")
    if "oneOf" in schema:
        matches = sum(1 for sub in schema["oneOf"] if not _collect(value, sub, root, base, path))
        if matches != 1:
            errors.append(f"{path}: matched {matches} oneOf branches, expected exactly 1")


def _collect(value: Any, schema: dict[str, Any], root: dict[str, Any], base: str, path: str) -> list[str]:
    errors: list[str] = []
    _validate(value, schema, root, base, path, errors)
    return errors


def validate_instance(instance: Any, schema_name: str, pointer: str | None = None) -> list[str]:
    """返回错误列表（空 = 通过）。`pointer` 形如 `#/$defs/PublicPack`（须在 `schema_name` 文件内）。"""
    schema = load_schema(schema_name)
    if pointer:
        schema, root, base = _resolve(pointer, schema, schema_name)
    else:
        root, base = schema, schema_name
    return _collect(instance, schema, root, base, "$")


def require_valid(instance: Any, schema_name: str, what: str, pointer: str | None = None) -> None:
    errors = validate_instance(instance, schema_name, pointer)
    if errors:
        raise BlindError(f"{what} failed schema {schema_name}{pointer or ''}: " + "; ".join(errors[:8]))


# ---------------------------------------------------------------------------
# 语义校验（schema 之外的交叉字段规则）
# ---------------------------------------------------------------------------

FAMILIES = ("hidden_step", "transfer", "negative")
FAMILY_SUBTYPES = {
    "hidden_step": ("hidden_lemma", "hidden_intermediate_step"),
    "transfer": ("condition_change", "parameter_change", "range_change"),
    "negative": ("missing_premise", "equivalence_bypass", "circular", "cross_version", "invalid_generalization"),
}
REASON_CODES = ("missing_premise", "equivalence_bypass", "circular", "cross_version", "invalid_generalization", "other")
SPLITS = ("synthetic", "calibration", "formal")
ITEM_STATUSES = ("draft_unreviewed", "reviewed", "unqualified")
QUESTION_IDS = ("bridge-v1")


def validate_item_semantics(item: dict[str, Any]) -> list[str]:
    """单题交叉字段规则（题号唯一性、分布与去重由 `profiles.py` 检查）。"""
    errors: list[str] = []
    iid = item.get("item_id", "?")
    fam, sub = item.get("family"), item.get("subtype")
    if fam in FAMILY_SUBTYPES and sub not in FAMILY_SUBTYPES[fam]:
        errors.append(f"{iid}: subtype {sub!r} does not belong to family {fam!r}")
    if item.get("task", {}).get("question_id") not in QUESTION_IDS:
        errors.append(f"{iid}: unknown question_id")
    ans = item.get("answer", {})
    verdict = ans.get("verdict")
    if fam == "negative":
        if verdict != "not_derivable":
            errors.append(f"{iid}: negative item must have answer.verdict='not_derivable'")
        if ans.get("reason_code") not in REASON_CODES or ans.get("reason_code") == "other":
            errors.append(f"{iid}: negative item needs a specific reason_code")
        elif ans.get("reason_code") != sub:
            errors.append(f"{iid}: negative subtype {sub!r} must equal answer.reason_code")
    else:
        if verdict != "derivable":
            errors.append(f"{iid}: positive item must have answer.verdict='derivable'")
        bridge = ans.get("bridge")
        if not isinstance(bridge, dict) or not bridge.get("premises") or not str(bridge.get("conclusion", "")).strip():
            errors.append(f"{iid}: positive item needs a non-empty answer.bridge")
    review = item.get("review", {})
    second = review.get("second_review")
    if item.get("status") == "reviewed":
        if not isinstance(second, dict):
            errors.append(f"{iid}: status='reviewed' requires review.second_review")
        else:
            if second.get("verdict") != "approved":
                errors.append(f"{iid}: status='reviewed' requires second_review.verdict='approved'")
            if str(second.get("reviewer", "")).strip().casefold() == str(review.get("author", "")).strip().casefold():
                errors.append(f"{iid}: second reviewer must differ from author")
            if not ISO_UTC_RE.match(str(second.get("reviewed_at", ""))):
                errors.append(f"{iid}: second_review.reviewed_at must be ISO UTC")
    if item.get("status") == "draft_unreviewed" and second is not None:
        errors.append(f"{iid}: draft_unreviewed item must not carry a second_review record")
    return errors


def validate_master(master: Any) -> list[str]:
    """母版文档（`pm-blind/master/v1`）的 schema + 语义校验。"""
    errors = validate_instance(master, "documents.schema.json")
    if errors:
        return errors
    out: list[str] = []
    seen: set[str] = set()
    for item in master["items"]:
        iid = item["item_id"]
        if iid in seen:
            out.append(f"duplicate item_id {iid!r}")
        seen.add(iid)
        out.extend(validate_item_semantics(item))
        if item["split"] != master["split"]:
            out.append(f"{iid}: item split {item['split']!r} differs from master split {master['split']!r}")
    return out


def require_valid_master(master: Any) -> None:
    errors = validate_master(master)
    if errors:
        raise BlindError("master validation failed: " + "; ".join(errors[:12]))
