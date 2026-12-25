"""第 1 跳：固定源语义记录的接入（#35 / PR #58 的形状只在本文件出现）。

PR #58 尚未合入 `dev`，这里只按它公开的单声明样例
`pm-amplifier/semantic-declaration-sample/v1` 做严格读取，不导入 `semantic_adapter`。
#58 合入后若字段有变，只需改本文件；下游各跳只认 `SOURCE_RECORD_SCHEMA` 这一种内部形状。

严格的含义：字段集合必须恰好一致，缺字段、未知字段、类型不符、前提重名、
静态抽取与样例自带的内核核对在前提名上不一致，都会报错并指出位置。
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from .common import (
    SHA256, SOURCE_RECORD_SCHEMA, ContractError, exact_keys, file_sha256, load_json, non_empty_str, seal,
)

PR58_SAMPLE_SCHEMA = "pm-amplifier/semantic-declaration-sample/v1"
PR58_INDEX_SCHEMA = "pm-atlas/semantic-index/v1"
FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "pr58"
HEATH_BROWN_SAMPLE = FIXTURE_DIR / "sample_heath_brown_k3.json"
PROVENANCE = FIXTURE_DIR / "PROVENANCE.json"

_SAMPLE_KEYS = {
    "atlas_binding", "binders", "conclusion", "declaration", "field_origins", "for_issues", "kernel_check",
    "let_bindings", "manual_judgment_needed", "premises", "quantifiers", "relation", "relation_origin",
    "relation_reason", "relation_source", "sample_id", "schema", "slot_id", "source",
}
_RELATIONS = ("explicit_implication", "equivalence", "unknown")
_PREMISE_FORMS = ("binder", "arrow", "arrow_binder")


def _str_list(value: Any, where: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
        raise ContractError(f"{where} must be a list of non-empty strings")
    return value


def record_from_pr58_sample(sample: Any, *, upstream_sha256: str | None = None) -> dict[str, Any]:
    """把 #58 的单声明样例转成内部固定源记录。前提保持原顺序，一条不少。"""
    exact_keys(sample, "sample", _SAMPLE_KEYS)
    if sample["schema"] != PR58_SAMPLE_SCHEMA:
        raise ContractError(f"unsupported semantic sample schema {sample['schema']!r}")
    declaration = non_empty_str(sample["declaration"], "sample.declaration")
    slot_id = non_empty_str(sample["slot_id"], "sample.slot_id")
    if sample["relation"] not in _RELATIONS:
        raise ContractError(f"sample.relation must be one of {_RELATIONS}")

    source = exact_keys(sample["source"], "sample.source", {"atlas_entry_id", "file_sha256", "line_no", "module", "rel_path"})
    for key in ("atlas_entry_id", "module", "rel_path"):
        non_empty_str(source[key], f"sample.source.{key}")
    if not isinstance(source["file_sha256"], str) or not SHA256.fullmatch(source["file_sha256"]):
        raise ContractError("sample.source.file_sha256 must be a lowercase SHA-256")
    line_no = source["line_no"]
    if not isinstance(line_no, int) or isinstance(line_no, bool) or line_no < 1:
        raise ContractError("sample.source.line_no must be a positive integer")
    rel_path = source["rel_path"]
    if rel_path.startswith("/") or "\\" in rel_path or ".." in rel_path.split("/"):
        raise ContractError(f"sample.source.rel_path must be a POSIX path inside the slot root: {rel_path!r}")

    binding = exact_keys(
        sample["atlas_binding"], "sample.atlas_binding",
        {"atlas_entries_sha256", "atlas_generator", "atlas_schema_version", "semantic_extractor", "semantic_index_schema"},
    )
    if binding["semantic_index_schema"] != PR58_INDEX_SCHEMA:
        raise ContractError(f"unsupported semantic index schema {binding['semantic_index_schema']!r}")
    if not isinstance(binding["atlas_entries_sha256"], str) or not SHA256.fullmatch(binding["atlas_entries_sha256"]):
        raise ContractError("sample.atlas_binding.atlas_entries_sha256 must be a lowercase SHA-256")

    if not isinstance(sample["premises"], list):
        raise ContractError("sample.premises must be a list")
    premises = []
    for i, p in enumerate(sample["premises"]):
        exact_keys(p, f"sample.premises[{i}]", {"connective", "form", "name", "text"})
        if p["form"] not in _PREMISE_FORMS:
            raise ContractError(f"sample.premises[{i}].form must be one of {_PREMISE_FORMS}")
        premises.append({
            "index": i, "name": non_empty_str(p["name"], f"sample.premises[{i}].name"),
            "text": non_empty_str(p["text"], f"sample.premises[{i}].text"), "form": p["form"],
        })
    names = [p["name"] for p in premises]
    if len(set(names)) != len(names):
        raise ContractError(f"sample.premises: duplicate premise names {names}")

    conclusion = exact_keys(sample["conclusion"], "sample.conclusion", {"connective", "parts", "text"})
    non_empty_str(conclusion["text"], "sample.conclusion.text")

    if not isinstance(sample["let_bindings"], list):
        raise ContractError("sample.let_bindings must be a list")
    lets = []
    for i, b in enumerate(sample["let_bindings"]):
        exact_keys(b, f"sample.let_bindings[{i}]", {"name", "type_text", "value_text"})
        lets.append({"name": non_empty_str(b["name"], f"sample.let_bindings[{i}].name"),
                     "value_text": non_empty_str(b["value_text"], f"sample.let_bindings[{i}].value_text")})

    if not isinstance(sample["binders"], list):
        raise ContractError("sample.binders must be a list")
    hypotheses: list[str] = []
    for i, b in enumerate(sample["binders"]):
        exact_keys(b, f"sample.binders[{i}]", {"binder_kind", "names", "origin", "role", "role_basis", "type_text"})
        if b["role"] == "hypothesis":
            hypotheses += _str_list(b["names"], f"sample.binders[{i}].names")
    binder_form = [p["name"] for p in premises if p["form"] == "binder"]
    if hypotheses != binder_form:
        raise ContractError(f"sample: hypothesis binders {hypotheses} do not match binder-form premises {binder_form}")

    kernel = exact_keys(
        sample["kernel_check"], "sample.kernel_check",
        {"axioms", "conclusion_head", "conclusion_text", "premise_names", "premise_types", "relation", "source"},
    )
    kernel_names = _str_list(kernel["premise_names"], "sample.kernel_check.premise_names")
    kernel_types = _str_list(kernel["premise_types"], "sample.kernel_check.premise_types")
    if kernel_names != names or len(kernel_types) != len(names):
        raise ContractError(
            f"sample: static premises {names} disagree with the sample's own kernel check {kernel_names}"
            f" ({len(kernel_types)} types)"
        )
    if kernel["relation"] != sample["relation"]:
        raise ContractError("sample: static relation disagrees with the sample's own kernel check")

    body = {
        "schema": SOURCE_RECORD_SCHEMA,
        "origin": "pr58_semantic_sample",
        "text_form": "static_source",
        "declaration": declaration,
        "slot_id": slot_id,
        "source": {
            "rel_path": rel_path, "line_no": line_no, "file_sha256": source["file_sha256"],
            "module": source["module"], "atlas_entry_id": source["atlas_entry_id"],
        },
        "version": {
            "upstream_schema": sample["schema"], "upstream_sample_id": non_empty_str(sample["sample_id"], "sample.sample_id"),
            "semantic_index_schema": binding["semantic_index_schema"],
            "semantic_extractor": non_empty_str(binding["semantic_extractor"], "sample.atlas_binding.semantic_extractor"),
            "atlas_generator": non_empty_str(binding["atlas_generator"], "sample.atlas_binding.atlas_generator"),
            "atlas_schema_version": binding["atlas_schema_version"],
            "atlas_entries_sha256": binding["atlas_entries_sha256"],
        },
        "premises": premises,
        "conclusion": {"text": conclusion["text"]},
        "let_bindings": lets,
        "relation": sample["relation"],
        "relation_origin": non_empty_str(sample["relation_origin"], "sample.relation_origin"),
        # 样例自带的内核核对只作诊断留存；本仓的固定源复核见 recheck.py，不采信这里的自报结果。
        "upstream_kernel_check": {
            "premise_names": kernel_names, "premise_types": kernel_types,
            "conclusion_text": kernel["conclusion_text"], "conclusion_head": kernel["conclusion_head"],
        },
        "upstream_sha256": upstream_sha256,
    }
    return seal(body, "record_sha256")


def load_pr58_sample(path: Path = HEATH_BROWN_SAMPLE) -> dict[str, Any]:
    """读取样例文件并记下其原始字节摘要。"""
    return record_from_pr58_sample(load_json(path), upstream_sha256=file_sha256(Path(path)))


def fixture_provenance() -> dict[str, Any]:
    """夹具来源说明，并核对夹具字节仍与说明一致。"""
    info = load_json(PROVENANCE)
    exact_keys(info, "provenance", {
        "schema", "upstream_pull_request", "upstream_issue", "upstream_branch", "upstream_head_commit",
        "upstream_path", "git_blob_sha1", "sha256", "bytes", "state_when_copied", "note",
    })
    raw = HEATH_BROWN_SAMPLE.read_bytes()
    blob = hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest()  # 与 `git hash-object` 同算法
    if (file_sha256(HEATH_BROWN_SAMPLE), len(raw), blob) != (info["sha256"], info["bytes"], info["git_blob_sha1"]) or b"\r" in raw:
        raise ContractError("PR #58 fixture bytes do not match PROVENANCE.json")
    return info
