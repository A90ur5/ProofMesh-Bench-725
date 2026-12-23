"""Offline thin receipt adapter for Issue #55 Lean / AnTT cross-checks.

This module is intentionally **default-off**: nothing in the repository imports it unless
explicitly requested, and it uses only the Python standard library (Python 3.11+).
It never executes Lean, Rattle, AnTT, or any external command, never touches the network,
and never fabricates a verification result.  ``bridge_slot`` and ``verifier_slot`` (or the
main thread) run real external commands themselves and pass the observed outcomes here
only to **record** and **summarize** receipts.

Manifest schema (``proofmesh/antt-crosscheck-manifest/v1``)
----------------------------------------------------------
Top-level object:
  - ``schema``: exactly ``"proofmesh/antt-crosscheck-manifest/v1"``.
  - ``experiment_id``: non-blank string.
  - ``rattle_commit``: exactly ``"3237c1496bb7566637d2bacf51c67d8c984d4e56"``.
  - ``samples``: list of exactly 20 sample objects.  Each of the five categories
    ``prime``, ``convolution``, ``sieve``, ``conditional``, ``multi_premise`` must appear
    exactly 4 times.  ``sample_id`` values must be pairwise distinct and ``declaration``
    values must be pairwise distinct.

Sample object:
  - ``sample_id``: non-blank string.
  - ``category``: one of the five categories above.
  - ``declaration``: non-blank string (fully qualified Lean declaration name).
  - ``type``: non-blank string (full Lean type string).
  - ``definition_dependencies``: list of non-blank strings.
  - ``expected_axioms``: list of non-blank strings (may be empty ``[]``).
  - ``source``: object with required keys:
      * ``repo``: non-blank string.
      * ``commit``: non-blank string.
      * ``path``: relative POSIX path string: non-empty, not starting/ending with ``/``,
        no backslash or NUL, no empty/``.``/``..`` segment, no ``:`` in first segment.
      * ``sha256``: 64-character lowercase hex string (``[0-9a-f]{64}`` fullmatch).
      * ``lean_toolchain``: non-blank string.
      * ``mathlib_rev``: non-blank string.

Unlisted extra metadata keys are tolerated on manifest, sample, source, receipt, and stage
objects as long as every value is strict JSON (string keys, finite numbers, no
NaN/Infinity).  The manifest canonical hash covers *all* keys present in the manifest.

Canonical manifest SHA-256
--------------------------
``manifest_sha256(manifest)`` validates ``manifest`` and hashes::

    json.dumps(manifest, sort_keys=True, separators=(",", ":"),
               ensure_ascii=False, allow_nan=False).encode("utf-8")

with SHA-256, returned as 64 lowercase hex characters.  This is independent of dict key
insertion order and JSON text whitespace, and binds to the exact manifest content (so any
edit to ``experiment_id``, ``samples``, or extra metadata changes the digest).

Receipt JSONL schema (``proofmesh/antt-crosscheck-receipt/v1``)
--------------------------------------------------------------
A receipts file is UTF-8 JSON Lines: one strict JSON object per non-blank line (blank or
whitespace-only lines are ignored; LF or CRLF accepted).  Strict JSON parsing rejects
duplicate object keys (at any depth) and ``NaN`` / ``Infinity`` / ``-Infinity``.

Each receipt object has:
  - ``schema``: ``"proofmesh/antt-crosscheck-receipt/v1"``.
  - ``sample_id``: non-blank string, must exist in the bound manifest.
  - ``manifest_sha256``: 64 lowercase hex, must equal canonical manifest SHA-256.
  - ``source_sha256``: 64 lowercase hex, must equal that sample's ``source.sha256``.
  - ``source_lean``: object with ``status`` in ``passed | failed | missing | timeout``.
  - ``translation``: object with ``status`` in
    ``translated | unsupported | failed | missing | timeout``.
  - ``antt``: object with ``status`` in
    ``passed | failed | missing | timeout | unsupported``.
  - ``semantic``: object with ``status`` in ``consistent | difference | unknown`` and
    required ``evidence`` in ``formal_proof | manual_review | none``.
      * ``status`` ``consistent`` or ``difference`` requires ``evidence`` of
        ``formal_proof`` or ``manual_review``.
      * ``evidence == "none"`` is only allowed with ``status == "unknown"``.
      * ``status == "unknown"`` with ``formal_proof``/``manual_review`` is permitted (an
        inconclusive proof/review attempt) and still summarizes as ``unknown``, never as
        ``semantic_evidenced``.

Optional stage fields (on ``source_lean``, ``translation``, ``antt``, ``semantic``):
  - ``duration_ms``: finite number ``>= 0`` (bool rejected).
  - ``max_rss_kb``: finite number ``>= 0`` (bool rejected).
  - ``command``: string or list of strings (argv).
  - ``log_sha256``: 64 lowercase hex string.
  - ``exit_code``: integer (bool rejected).
  - ``reason``: non-blank string label.  Convention for distinguishing missing tool from
    other causes when ``status`` is ``missing`` or ``failed``: ``reason="tool_missing"``
    means the required external tool was absent, whereas ``reason="no_receipt"`` or an
    absent receipt (``receipt_present=False``) means the stage produced no receipt.
    ``timeout`` and ``unsupported`` have their own dedicated ``status`` values and are
    never conflated with missing tools or passes.
  - ``source_lean.axioms``: optional list of non-blank strings of observed ``#print axioms``
    results.  Only when ``source_lean.status == "passed"`` and ``axioms`` is present is it
    compared (as a set) against ``expected_axioms``; a mismatch produces the
    ``"axiom_mismatch"`` per-sample finding.

Uniqueness / binding rules:
  - At most one receipt per ``sample_id`` is accepted: duplicate receipts (even
    byte-identical ones) and conflicting receipts for the same sample are both rejected.
  - Receipts for unknown ``sample_id`` or with mismatched ``manifest_sha256`` or
    ``source_sha256`` are rejected; nothing is silently dropped.

Summary semantics (``summarize`` / summary ``schema`` = ``proofmesh/antt-crosscheck-summary/v1``)
----------------------------------------------------------------------------------------------
Missing receipts are never removed from the denominator: every manifest sample appears in
``summary["samples"]`` (sorted by ``sample_id``).  A sample without a receipt is represented
with ``receipt_present=False``, ``source_lean_status="missing"``,
``translation_status="missing"``, ``antt_status="missing"``,
``semantic_status="unknown"``, and ``semantic_evidence="none"``.

Both kernels passing (``source_lean="passed"`` and ``antt="passed"``) NEVER upgrades
semantic status: ``semantic_status`` is reported exactly as recorded (or ``unknown`` when
absent).  ``failed`` / ``unsupported`` / ``timeout`` / ``missing`` never count as passes.

Top-level summary fields (all deterministic, no timing/RSS/command/log-hash fields):
  - ``schema``, ``experiment_id``, ``rattle_commit``, ``manifest_sha256``.
  - ``total``: always 20 (manifest sample count).
  - ``receipts_present``, ``missing_receipts`` (sum to ``total``).
  - ``source_passed``: count with ``source_lean.status == "passed"``.
  - ``translatable``: count with ``translation.status == "translated"``.
  - ``target_passed``: count with ``antt.status == "passed"``.
  - ``both_kernels_passed``: count with both ``source_lean`` and ``antt`` passed.
  - ``semantic_consistent``, ``semantic_difference``,
    ``semantic_evidenced`` (``= semantic_consistent + semantic_difference``), and
    ``unknown`` (count with ``semantic.status == "unknown"``; ``unknown +
    semantic_evidenced == total``).
  - ``additional_findings``: number of samples having at least one entry in ``findings``
    (out of ``total``).  ``additional_findings_total`` is the total number of finding
    entries across all samples and ``additional_finding_sample_ids`` lists the sorted
    ``sample_id`` values with findings.  Findings are ``"semantic_difference"`` (semantic
    status ``difference``) and ``"axiom_mismatch"`` (passed source with observed axioms
    differing from ``expected_axioms``).
  - ``source_lean_statuses``, ``translation_statuses``, ``antt_statuses``,
    ``semantic_statuses``, ``semantic_evidence``: complete status/evidence histograms
    (every allowed key present, each histogram sums to ``total``).
  - ``tool_missing``: per non-semantic stage count of receipts whose ``reason`` is
    ``"tool_missing"``.
  - ``samples``: 20 per-sample dicts sorted by ``sample_id`` with ``sample_id``,
    ``category``, ``declaration``, ``receipt_present``, ``source_lean_status``,
    ``translation_status``, ``antt_status``, ``semantic_status``, ``semantic_evidence``,
    booleans ``source_passed``/``translatable``/``target_passed``/``semantic_evidenced``,
    ``axioms_match`` (``True``/``False``/``None``), ``reasons`` (per non-semantic stage
    ``reason`` or ``None``), and ``findings`` (list of strings).

``duration_ms``, ``max_rss_kb``, ``command``, ``log_sha256``, ``exit_code``, and arbitrary
extra metadata are validated but deliberately excluded from ``summarize`` output, so
changing timing or resource measurements never changes the summary or its serialization.

CLI
---
  python3 -m research.antt_crosscheck validate --manifest PATH
      Validates strict JSON + manifest schema; prints compact sorted JSON containing
      ``manifest_sha256`` to stdout; exit 0 on success, non-zero on failure.

  python3 -m research.antt_crosscheck summarize \
      --manifest PATH --receipts PATH --out PATH
      Validates manifest and receipts (including binding and uniqueness), computes the
      deterministic summary, atomically replaces ``--out`` (UTF-8 sorted pretty JSON with
      trailing newline) only after validation succeeds, and prints the exact same text to
      stdout.  Exit 0 on success; exit 2 on validation/binding errors; exit 1 on I/O errors.
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Iterable, Mapping
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any

__all__ = [
    "ANTT_STATUSES",
    "CATEGORIES",
    "EXPECTED_PER_CATEGORY",
    "EXPECTED_SAMPLES",
    "MANIFEST_SCHEMA",
    "RATTLE_COMMIT",
    "RECEIPT_SCHEMA",
    "SEMANTIC_EVIDENCES",
    "SEMANTIC_STATUSES",
    "SOURCE_LEAN_STATUSES",
    "SUMMARY_SCHEMA",
    "TRANSLATION_STATUSES",
    "CrosscheckError",
    "ManifestError",
    "ManifestValidationError",
    "ReceiptError",
    "ReceiptValidationError",
    "build_receipt",
    "canonical_json_bytes",
    "canonical_sha256",
    "load_manifest",
    "load_receipts",
    "main",
    "manifest_sha256",
    "parse_receipts_jsonl",
    "record_receipt",
    "strict_json_loads",
    "summarize",
    "validate_manifest",
    "validate_receipt",
    "write_receipts",
]

MANIFEST_SCHEMA = "proofmesh/antt-crosscheck-manifest/v1"
RECEIPT_SCHEMA = "proofmesh/antt-crosscheck-receipt/v1"
SUMMARY_SCHEMA = "proofmesh/antt-crosscheck-summary/v1"
RATTLE_COMMIT = "3237c1496bb7566637d2bacf51c67d8c984d4e56"

CATEGORIES = ("prime", "convolution", "sieve", "conditional", "multi_premise")
EXPECTED_SAMPLES = 20
EXPECTED_PER_CATEGORY = 4

SOURCE_LEAN_STATUSES = ("passed", "failed", "missing", "timeout")
TRANSLATION_STATUSES = ("translated", "unsupported", "failed", "missing", "timeout")
ANTT_STATUSES = ("passed", "failed", "missing", "timeout", "unsupported")
SEMANTIC_STATUSES = ("consistent", "difference", "unknown")
SEMANTIC_EVIDENCES = ("formal_proof", "manual_review", "none")

_EVIDENCED_SEMANTIC_STATUSES = frozenset(("consistent", "difference"))
_EVIDENCE_KINDS = frozenset(("formal_proof", "manual_review"))
_NON_SEMANTIC_STAGES = ("source_lean", "translation", "antt")
_SHA256_RE = re.compile(r"[0-9a-f]{64}")


class CrosscheckError(ValueError):
    """Base class for strict JSON, manifest, receipt, and binding validation errors."""


class ManifestError(CrosscheckError):
    """Manifest schema or value validation failed."""


class ReceiptError(CrosscheckError):
    """Receipt schema, semantic evidence, uniqueness, or binding validation failed."""


# Aliases so callers may use either the short or explicit name.
ManifestValidationError = ManifestError
ReceiptValidationError = ReceiptError


def _reject_constant(token: str) -> Any:
    raise ValueError(f"non-standard JSON constant forbidden: {token}")


def _no_duplicate_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON object key: {key!r}")
        obj[key] = value
    return obj


def strict_json_loads(text: str | bytes | bytearray) -> Any:
    """Parse strict JSON, rejecting duplicate keys and NaN/Infinity/-Infinity."""
    if isinstance(text, (bytes, bytearray)):
        try:
            text = bytes(text).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CrosscheckError(f"input is not valid UTF-8: {exc}") from exc
    if not isinstance(text, str):
        raise CrosscheckError(f"strict_json_loads expects str or bytes, got {type(text).__name__}")
    try:
        return json.loads(
            text,
            object_pairs_hook=_no_duplicate_object,
            parse_constant=_reject_constant,
        )
    except (json.JSONDecodeError, ValueError) as exc:
        raise CrosscheckError(f"invalid strict JSON: {exc}") from exc


def _ensure_strict_json_value(value: Any, path: str = "$") -> None:
    """Reject NaN/Infinity, non-string dict keys, lone surrogates, and non-JSON types."""
    if value is None or isinstance(value, bool):
        return
    if isinstance(value, int):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise CrosscheckError(f"non-finite JSON number at {path}: {value!r}")
        return
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise CrosscheckError(f"string at {path} is not UTF-8 encodable") from exc
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _ensure_strict_json_value(item, f"{path}[{index}]")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise CrosscheckError(f"non-string JSON key at {path}: {key!r}")
            _ensure_strict_json_value(item, f"{path}.{key}")
        return
    raise CrosscheckError(f"non-JSON value at {path}: {type(value).__name__}")


def canonical_json_bytes(obj: Any) -> bytes:
    """Canonical UTF-8 JSON bytes: sorted keys, compact separators, allow_nan=False."""
    try:
        _ensure_strict_json_value(obj)
        return json.dumps(
            obj,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except CrosscheckError:
        raise
    except (TypeError, ValueError, UnicodeEncodeError) as exc:
        raise CrosscheckError(f"cannot canonicalize JSON: {exc}") from exc


def canonical_sha256(obj: Any) -> str:
    """SHA-256 hex digest of :func:`canonical_json_bytes` (no schema validation)."""
    return hashlib.sha256(canonical_json_bytes(obj)).hexdigest()


def _is_nonblank_str(value: Any) -> bool:
    return isinstance(value, str) and value.strip() != ""


def _is_hex64(value: Any) -> bool:
    return isinstance(value, str) and _SHA256_RE.fullmatch(value) is not None


def _validate_rel_posix_path(value: Any, label: str) -> None:
    if not _is_nonblank_str(value):
        raise ManifestError(f"{label} must be a non-empty relative POSIX path string")
    assert isinstance(value, str)
    if value.startswith("/") or value.endswith("/"):
        raise ManifestError(f"{label} must be relative and have no trailing slash: {value!r}")
    if "\\" in value or "\x00" in value:
        raise ManifestError(f"{label} must use POSIX separators and contain no NUL: {value!r}")
    segments = value.split("/")
    for segment in segments:
        if segment in ("", ".", ".."):
            raise ManifestError(f"{label} contains empty, '.' or '..' segment: {value!r}")
    if ":" in segments[0]:
        raise ManifestError(f"{label} must not have a drive letter or scheme prefix: {value!r}")


def _require_keys(obj: Mapping[str, Any], keys: Iterable[str], label: str, exc: type[CrosscheckError]) -> None:
    for key in keys:
        if key not in obj:
            raise exc(f"{label} missing required key {key!r}")


def _validate_source(source: Any, label: str) -> None:
    if not isinstance(source, dict):
        raise ManifestError(f"{label} must be an object")
    _require_keys(
        source,
        ("repo", "commit", "path", "sha256", "lean_toolchain", "mathlib_rev"),
        label,
        ManifestError,
    )
    for key in ("repo", "commit", "lean_toolchain", "mathlib_rev"):
        if not _is_nonblank_str(source[key]):
            raise ManifestError(f"{label}.{key} must be a non-blank string")
    _validate_rel_posix_path(source["path"], f"{label}.path")
    if not _is_hex64(source["sha256"]):
        raise ManifestError(f"{label}.sha256 must be 64 lowercase hex characters")


def validate_manifest(manifest: Mapping[str, Any]) -> str:
    """Validate a parsed manifest and return its canonical SHA-256 hex digest.

    Raises :class:`ManifestError` (a ``ValueError`` subclass) on any violation.
    """
    try:
        _ensure_strict_json_value(manifest)
    except CrosscheckError as exc:
        raise ManifestError(f"manifest contains non-strict JSON value: {exc}") from exc
    if not isinstance(manifest, dict):
        raise ManifestError("manifest must be a JSON object")
    _require_keys(
        manifest,
        ("schema", "experiment_id", "rattle_commit", "samples"),
        "manifest",
        ManifestError,
    )
    if manifest["schema"] != MANIFEST_SCHEMA:
        raise ManifestError(f"manifest.schema must be {MANIFEST_SCHEMA!r}, got {manifest['schema']!r}")
    if not _is_nonblank_str(manifest["experiment_id"]):
        raise ManifestError("manifest.experiment_id must be a non-blank string")
    if manifest["rattle_commit"] != RATTLE_COMMIT:
        raise ManifestError(
            f"manifest.rattle_commit must be {RATTLE_COMMIT!r}, got {manifest['rattle_commit']!r}"
        )
    samples = manifest["samples"]
    if not isinstance(samples, list):
        raise ManifestError("manifest.samples must be a list")
    if len(samples) != EXPECTED_SAMPLES:
        raise ManifestError(
            f"manifest.samples must contain exactly {EXPECTED_SAMPLES} samples, got {len(samples)}"
        )

    seen_ids: set[str] = set()
    seen_declarations: set[str] = set()
    category_counts: Counter[str] = Counter()

    for index, sample in enumerate(samples):
        label = f"samples[{index}]"
        if not isinstance(sample, dict):
            raise ManifestError(f"{label} must be an object")
        _require_keys(
            sample,
            (
                "sample_id",
                "category",
                "declaration",
                "type",
                "definition_dependencies",
                "expected_axioms",
                "source",
            ),
            label,
            ManifestError,
        )
        sample_id = sample["sample_id"]
        if not _is_nonblank_str(sample_id):
            raise ManifestError(f"{label}.sample_id must be a non-blank string")
        if sample_id in seen_ids:
            raise ManifestError(f"duplicate sample_id in manifest: {sample_id!r}")
        seen_ids.add(sample_id)

        declaration = sample["declaration"]
        if not _is_nonblank_str(declaration):
            raise ManifestError(f"{label}.declaration must be a non-blank string")
        if declaration in seen_declarations:
            raise ManifestError(f"duplicate declaration in manifest: {declaration!r}")
        seen_declarations.add(declaration)

        category = sample["category"]
        if not isinstance(category, str) or category not in CATEGORIES:
            raise ManifestError(f"{label}.category must be one of {CATEGORIES}, got {category!r}")
        category_counts[category] += 1

        if not _is_nonblank_str(sample["type"]):
            raise ManifestError(f"{label}.type must be a non-blank string")
        for list_key in ("definition_dependencies", "expected_axioms"):
            values = sample[list_key]
            if not isinstance(values, list) or any(not _is_nonblank_str(v) for v in values):
                raise ManifestError(f"{label}.{list_key} must be a list of non-blank strings")
        _validate_source(sample["source"], f"{label}.source")

    for category in CATEGORIES:
        if category_counts[category] != EXPECTED_PER_CATEGORY:
            raise ManifestError(
                f"category {category!r} must have exactly {EXPECTED_PER_CATEGORY} samples, "
                f"got {category_counts[category]}"
            )

    return canonical_sha256(manifest)


def manifest_sha256(manifest: Mapping[str, Any]) -> str:
    """Validate ``manifest`` and return its canonical JSON SHA-256 hex digest."""
    return validate_manifest(manifest)


def load_manifest(path: str | os.PathLike[str]) -> dict[str, Any]:
    """Load strict JSON from ``path``, validate it as a manifest, and return it."""
    raw = Path(path).read_bytes()
    try:
        obj = strict_json_loads(raw)
    except CrosscheckError as exc:
        raise ManifestError(f"invalid manifest JSON in {path}: {exc}") from exc
    validate_manifest(obj)
    return obj


def _validate_stage_object(
    stage: Any,
    label: str,
    allowed_statuses: tuple[str, ...],
) -> None:
    if not isinstance(stage, dict):
        raise ReceiptError(f"{label} must be an object")
    _require_keys(stage, ("status",), label, ReceiptError)
    status = stage["status"]
    if not isinstance(status, str) or status not in allowed_statuses:
        raise ReceiptError(f"{label}.status must be one of {allowed_statuses}, got {status!r}")

    for num_key in ("duration_ms", "max_rss_kb"):
        if num_key in stage:
            value = stage[num_key]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ReceiptError(f"{label}.{num_key} must be a non-negative number")
            if not math.isfinite(value) or value < 0:
                raise ReceiptError(f"{label}.{num_key} must be finite and >= 0")
    if "command" in stage:
        command = stage["command"]
        if isinstance(command, str):
            pass
        elif isinstance(command, list) and all(isinstance(part, str) for part in command):
            pass
        else:
            raise ReceiptError(f"{label}.command must be a string or list of strings")
    if "log_sha256" in stage and not _is_hex64(stage["log_sha256"]):
        raise ReceiptError(f"{label}.log_sha256 must be 64 lowercase hex characters")
    if "exit_code" in stage and (isinstance(stage["exit_code"], bool) or not isinstance(stage["exit_code"], int)):
        raise ReceiptError(f"{label}.exit_code must be an integer")
    if "reason" in stage and not _is_nonblank_str(stage["reason"]):
        raise ReceiptError(f"{label}.reason must be a non-blank string when present")
    if label == "source_lean" and "axioms" in stage:
        axioms = stage["axioms"]
        if not isinstance(axioms, list) or any(not _is_nonblank_str(a) for a in axioms):
            raise ReceiptError("source_lean.axioms must be a list of non-blank strings when present")


def _validate_receipt_schema(receipt: Any) -> None:
    try:
        _ensure_strict_json_value(receipt)
    except CrosscheckError as exc:
        raise ReceiptError(f"receipt contains non-strict JSON value: {exc}") from exc
    if not isinstance(receipt, dict):
        raise ReceiptError("receipt must be a JSON object")
    _require_keys(
        receipt,
        (
            "schema",
            "sample_id",
            "manifest_sha256",
            "source_sha256",
            "source_lean",
            "translation",
            "antt",
            "semantic",
        ),
        "receipt",
        ReceiptError,
    )
    if receipt["schema"] != RECEIPT_SCHEMA:
        raise ReceiptError(f"receipt.schema must be {RECEIPT_SCHEMA!r}, got {receipt['schema']!r}")
    if not _is_nonblank_str(receipt["sample_id"]):
        raise ReceiptError("receipt.sample_id must be a non-blank string")
    if not _is_hex64(receipt["manifest_sha256"]):
        raise ReceiptError("receipt.manifest_sha256 must be 64 lowercase hex characters")
    if not _is_hex64(receipt["source_sha256"]):
        raise ReceiptError("receipt.source_sha256 must be 64 lowercase hex characters")

    _validate_stage_object(receipt["source_lean"], "source_lean", SOURCE_LEAN_STATUSES)
    _validate_stage_object(receipt["translation"], "translation", TRANSLATION_STATUSES)
    _validate_stage_object(receipt["antt"], "antt", ANTT_STATUSES)
    semantic = receipt["semantic"]
    _validate_stage_object(semantic, "semantic", SEMANTIC_STATUSES)
    _require_keys(semantic, ("evidence",), "semantic", ReceiptError)
    evidence = semantic["evidence"]
    if not isinstance(evidence, str) or evidence not in SEMANTIC_EVIDENCES:
        raise ReceiptError(
            f"semantic.evidence must be one of {SEMANTIC_EVIDENCES}, got {evidence!r}"
        )
    status = semantic["status"]
    if status in _EVIDENCED_SEMANTIC_STATUSES and evidence not in _EVIDENCE_KINDS:
        raise ReceiptError(
            f"semantic.status={status!r} requires evidence 'formal_proof' or 'manual_review', "
            f"got {evidence!r}"
        )
    if evidence == "none" and status != "unknown":
        raise ReceiptError("semantic.evidence='none' is only allowed with semantic.status='unknown'")


def _bind_one_receipt(
    receipt: Any,
    manifest_digest: str,
    samples_by_id: dict[str, dict[str, Any]],
) -> str:
    _validate_receipt_schema(receipt)
    sample_id = receipt["sample_id"]
    if sample_id not in samples_by_id:
        raise ReceiptError(f"receipt sample_id {sample_id!r} is not present in manifest")
    if receipt["manifest_sha256"] != manifest_digest:
        raise ReceiptError(
            f"receipt manifest_sha256 mismatch for sample {sample_id!r}: "
            f"expected {manifest_digest}, got {receipt['manifest_sha256']}"
        )
    expected_source = samples_by_id[sample_id]["source"]["sha256"]
    if receipt["source_sha256"] != expected_source:
        raise ReceiptError(
            f"receipt source_sha256 mismatch for sample {sample_id!r}: "
            f"expected {expected_source}, got {receipt['source_sha256']}"
        )
    return sample_id


def validate_receipt(
    receipt: Mapping[str, Any],
    manifest: Mapping[str, Any] | None = None,
) -> None:
    """Validate one receipt's schema and semantic-evidence rules.

    When ``manifest`` is given, also enforce ``sample_id`` membership and exact
    ``manifest_sha256`` / ``source_sha256`` binding.  Returns ``None`` on success and
    raises :class:`ReceiptError` on failure.
    """
    if manifest is None:
        _validate_receipt_schema(receipt)
        return
    digest = validate_manifest(manifest)
    samples_by_id = {s["sample_id"]: s for s in manifest["samples"]}
    _bind_one_receipt(receipt, digest, samples_by_id)


def _index_validated_receipts(
    receipts: Iterable[Any],
    manifest: Mapping[str, Any] | None,
) -> dict[str, dict[str, Any]]:
    manifest_digest: str | None = None
    samples_by_id: dict[str, dict[str, Any]] | None = None
    if manifest is not None:
        manifest_digest = validate_manifest(manifest)
        samples_by_id = {s["sample_id"]: s for s in manifest["samples"]}

    indexed: dict[str, dict[str, Any]] = {}
    for index, receipt in enumerate(receipts):
        if samples_by_id is not None and manifest_digest is not None:
            sample_id = _bind_one_receipt(receipt, manifest_digest, samples_by_id)
        else:
            _validate_receipt_schema(receipt)
            sample_id = receipt["sample_id"]
        if sample_id in indexed:
            raise ReceiptError(
                f"duplicate/conflicting receipt for sample_id {sample_id!r} "
                f"(second occurrence at receipt index {index}); at most one receipt per sample is allowed"
            )
        indexed[sample_id] = dict(receipt)
    return indexed


def _parse_jsonl_lines(text: str, manifest: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    raw_receipts: list[dict[str, Any]] = []
    # Split strictly on LF (JSON Lines); a raw U+2028 inside a JSON string must not split a record.
    for lineno, line in enumerate(text.split("\n"), start=1):
        if line.strip() == "":
            continue
        try:
            obj = strict_json_loads(line)
        except CrosscheckError as exc:
            raise ReceiptError(f"receipts JSONL line {lineno}: {exc}") from exc
        if not isinstance(obj, dict):
            raise ReceiptError(f"receipts JSONL line {lineno}: each line must be a JSON object")
        raw_receipts.append(obj)
    # Validate the whole batch (also rejects duplicate sample_ids across lines).
    _index_validated_receipts(raw_receipts, manifest)
    return raw_receipts


def parse_receipts_jsonl(
    text: str,
    manifest: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Parse strict JSONL text into a validated list of receipts (no duplicates)."""
    if not isinstance(text, str):
        raise ReceiptError(f"parse_receipts_jsonl expects str, got {type(text).__name__}")
    return _parse_jsonl_lines(text, manifest)


def load_receipts(
    path: str | os.PathLike[str],
    manifest: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Read a UTF-8 JSONL receipts file and validate schema/uniqueness (and binding if given)."""
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ReceiptError(f"receipts file {path} is not valid UTF-8: {exc}") from exc
    return _parse_jsonl_lines(text, manifest)


def build_receipt(
    *,
    sample_id: str,
    manifest_sha256: str,
    source_sha256: str,
    source_lean: str | Mapping[str, Any] | None = None,
    translation: str | Mapping[str, Any] | None = None,
    antt: str | Mapping[str, Any] | None = None,
    semantic: Mapping[str, Any] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """Build and validate a receipt from externally observed stage outcomes.

    ``source_lean`` / ``translation`` / ``antt`` accept a status string or a stage dict
    (with optional ``duration_ms``, ``reason``, etc.).  Omitted non-semantic stages become
    ``{"status": "missing"}`` and omitted ``semantic`` becomes
    ``{"status": "unknown", "evidence": "none"}`` — this helper never invents a pass or a
    semantic conclusion.  Pass ``semantic`` explicitly as a dict (including ``evidence``)
    to record an evidenced ``consistent`` or ``difference`` outcome.
    """
    core_keys = {
        "schema",
        "sample_id",
        "manifest_sha256",
        "source_sha256",
        "source_lean",
        "translation",
        "antt",
        "semantic",
    }
    overlap = core_keys.intersection(extra)
    if overlap:
        raise ReceiptError(f"extra fields collide with receipt core keys: {sorted(overlap)}")
    if semantic is not None and not isinstance(semantic, Mapping):
        raise ReceiptError("semantic must be a mapping with 'status' and 'evidence'")

    def _stage(value: str | Mapping[str, Any] | None, default_status: str) -> dict[str, Any]:
        if value is None:
            return {"status": default_status}
        if isinstance(value, str):
            return {"status": value}
        if isinstance(value, Mapping):
            return dict(value)
        raise ReceiptError(f"stage must be a status string or mapping, got {type(value).__name__}")

    receipt: dict[str, Any] = {
        "schema": RECEIPT_SCHEMA,
        "sample_id": sample_id,
        "manifest_sha256": manifest_sha256,
        "source_sha256": source_sha256,
        "source_lean": _stage(source_lean, "missing"),
        "translation": _stage(translation, "missing"),
        "antt": _stage(antt, "missing"),
        "semantic": dict(semantic) if semantic is not None else {"status": "unknown", "evidence": "none"},
    }
    receipt.update(extra)
    _validate_receipt_schema(receipt)
    return receipt


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    """Atomically replace ``path`` with ``data`` (symlink-safe temp file + os.replace)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise OSError(f"refusing to write through symlink: {path}")
    if path.exists() and not path.is_file():
        raise OSError(f"refusing to replace non-regular file: {path}")
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _receipts_jsonl_bytes(receipts: Iterable[Mapping[str, Any]]) -> bytes:
    lines = [
        canonical_json_bytes(dict(receipt)).decode("utf-8")
        for receipt in receipts
    ]
    text = "".join(line + "\n" for line in lines)
    return text.encode("utf-8")


def write_receipts(
    path: str | os.PathLike[str],
    receipts: Iterable[Mapping[str, Any]],
    manifest: Mapping[str, Any] | None = None,
) -> None:
    """Validate and atomically write receipts as canonical UTF-8 JSONL.

    Duplicate ``sample_id`` values in ``receipts`` are rejected before touching ``path``.
    """
    indexed = _index_validated_receipts(receipts, manifest)
    ordered = [indexed[key] for key in sorted(indexed)]
    _atomic_write_bytes(Path(path), _receipts_jsonl_bytes(ordered))


def record_receipt(
    path: str | os.PathLike[str],
    receipt: Mapping[str, Any],
    manifest: Mapping[str, Any] | None = None,
) -> None:
    """Append one externally produced receipt to ``path`` via atomic read-check-replace.

    Each file holds at most one complete four-stage receipt per ``sample_id``.  If
    ``bridge_slot`` and ``verifier_slot`` produce partial observations separately, the
    caller combines them into one ``build_receipt(...)`` call first.  If ``path`` does
    not exist it is created.  Existing receipts are strictly re-validated; if
    ``receipt['sample_id']`` is already recorded (duplicate or conflict), raises
    :class:`ReceiptError` and leaves the file unchanged.
    """
    target = Path(path)
    existing: list[dict[str, Any]] = []
    if target.exists():
        existing = load_receipts(target, manifest)
    _validate_receipt_schema(receipt)
    combined = [*existing, dict(receipt)]
    indexed = _index_validated_receipts(combined, manifest)
    ordered = [indexed[key] for key in sorted(indexed)]
    _atomic_write_bytes(target, _receipts_jsonl_bytes(ordered))


def _as_manifest(manifest: Mapping[str, Any] | str | os.PathLike[str]) -> dict[str, Any]:
    if isinstance(manifest, (str, os.PathLike)):
        return load_manifest(manifest)
    if isinstance(manifest, dict):
        validate_manifest(manifest)
        return manifest
    if isinstance(manifest, Mapping):
        copied = dict(manifest)
        validate_manifest(copied)
        return copied
    raise ManifestError(f"manifest must be a dict or path, got {type(manifest).__name__}")


def _coerce_receipts_iterable(
    receipts: Iterable[Mapping[str, Any]] | str | os.PathLike[str] | None,
    manifest: Mapping[str, Any],
) -> list[Mapping[str, Any]]:
    if receipts is None:
        return []
    if isinstance(receipts, (str, os.PathLike)):
        return load_receipts(receipts, manifest)
    if isinstance(receipts, Mapping):
        return list(receipts.values())
    if isinstance(receipts, Iterable):
        return list(receipts)
    raise ReceiptError(f"receipts must be a path, iterable of receipts, or None, got {type(receipts).__name__}")


def summarize(
    manifest: Mapping[str, Any] | str | os.PathLike[str],
    receipts: Iterable[Mapping[str, Any]] | str | os.PathLike[str] | None,
) -> dict[str, Any]:
    """Validate inputs and return the deterministic cross-check summary.

    ``manifest`` may be a manifest dict or a manifest file path.  ``receipts`` may be a
    JSONL file path, an iterable of receipt dicts, a mapping of ``sample_id -> receipt``,
    or ``None`` (all 20 samples missing).
    Binding errors, duplicate receipts, and schema violations raise ``CrosscheckError``
    rather than dropping samples.  Output contains no timing/RSS/command/log fields and
    is invariant to input receipt ordering and receipt line whitespace.
    """
    manifest_obj = _as_manifest(manifest)
    receipt_list = _coerce_receipts_iterable(receipts, manifest_obj)
    indexed = _index_validated_receipts(receipt_list, manifest_obj)
    manifest_digest = manifest_sha256(manifest_obj)

    per_sample: list[dict[str, Any]] = []
    for sample in sorted(manifest_obj["samples"], key=lambda s: s["sample_id"]):
        sample_id = sample["sample_id"]
        receipt = indexed.get(sample_id)
        receipt_present = receipt is not None
        if receipt is None:
            source_lean: dict[str, Any] = {"status": "missing"}
            translation: dict[str, Any] = {"status": "missing"}
            antt: dict[str, Any] = {"status": "missing"}
            semantic: dict[str, Any] = {"status": "unknown", "evidence": "none"}
        else:
            source_lean = receipt["source_lean"]
            translation = receipt["translation"]
            antt = receipt["antt"]
            semantic = receipt["semantic"]

        sl_status = source_lean["status"]
        tr_status = translation["status"]
        antt_status = antt["status"]
        sem_status = semantic["status"]
        sem_evidence = semantic["evidence"]

        findings: list[str] = []
        if sem_status == "difference":
            findings.append("semantic_difference")

        axioms_match: bool | None = None
        if sl_status == "passed" and "axioms" in source_lean:
            expected_set = set(sample["expected_axioms"])
            observed_set = set(source_lean["axioms"])
            axioms_match = expected_set == observed_set
            if not axioms_match:
                findings.append("axiom_mismatch")

        reasons: dict[str, str | None] = {}
        for stage_name, stage_obj in (
            ("source_lean", source_lean),
            ("translation", translation),
            ("antt", antt),
        ):
            reason = stage_obj.get("reason")
            reasons[stage_name] = reason if isinstance(reason, str) else None

        per_sample.append(
            {
                "sample_id": sample_id,
                "category": sample["category"],
                "declaration": sample["declaration"],
                "receipt_present": receipt_present,
                "source_lean_status": sl_status,
                "translation_status": tr_status,
                "antt_status": antt_status,
                "semantic_status": sem_status,
                "semantic_evidence": sem_evidence,
                "source_passed": sl_status == "passed",
                "translatable": tr_status == "translated",
                "target_passed": antt_status == "passed",
                "semantic_evidenced": sem_status in _EVIDENCED_SEMANTIC_STATUSES,
                "axioms_match": axioms_match,
                "reasons": reasons,
                "findings": findings,
            }
        )

    total = len(per_sample)
    receipts_present = sum(1 for row in per_sample if row["receipt_present"])
    source_passed = sum(1 for row in per_sample if row["source_passed"])
    translatable = sum(1 for row in per_sample if row["translatable"])
    target_passed = sum(1 for row in per_sample if row["target_passed"])
    both_kernels_passed = sum(
        1 for row in per_sample if row["source_passed"] and row["target_passed"]
    )
    semantic_consistent = sum(1 for row in per_sample if row["semantic_status"] == "consistent")
    semantic_difference = sum(1 for row in per_sample if row["semantic_status"] == "difference")
    unknown = sum(1 for row in per_sample if row["semantic_status"] == "unknown")
    semantic_evidenced = semantic_consistent + semantic_difference

    def _histogram(key: str, allowed: tuple[str, ...]) -> dict[str, int]:
        return {name: sum(1 for row in per_sample if row[key] == name) for name in allowed}

    finding_sample_ids = [row["sample_id"] for row in per_sample if row["findings"]]
    tool_missing = {
        stage: sum(1 for row in per_sample if row["reasons"][stage] == "tool_missing")
        for stage in _NON_SEMANTIC_STAGES
    }

    return {
        "schema": SUMMARY_SCHEMA,
        "experiment_id": manifest_obj["experiment_id"],
        "rattle_commit": manifest_obj["rattle_commit"],
        "manifest_sha256": manifest_digest,
        "total": total,
        "receipts_present": receipts_present,
        "missing_receipts": total - receipts_present,
        "source_passed": source_passed,
        "translatable": translatable,
        "target_passed": target_passed,
        "both_kernels_passed": both_kernels_passed,
        "semantic_consistent": semantic_consistent,
        "semantic_difference": semantic_difference,
        "semantic_evidenced": semantic_evidenced,
        "unknown": unknown,
        "additional_findings": len(finding_sample_ids),
        "additional_findings_total": sum(len(row["findings"]) for row in per_sample),
        "additional_finding_sample_ids": finding_sample_ids,
        "source_lean_statuses": _histogram("source_lean_status", SOURCE_LEAN_STATUSES),
        "translation_statuses": _histogram("translation_status", TRANSLATION_STATUSES),
        "antt_statuses": _histogram("antt_status", ANTT_STATUSES),
        "semantic_statuses": _histogram("semantic_status", SEMANTIC_STATUSES),
        "semantic_evidence": _histogram("semantic_evidence", SEMANTIC_EVIDENCES),
        "tool_missing": tool_missing,
        "samples": per_sample,
    }


def _format_summary_json(summary: Mapping[str, Any]) -> str:
    return json.dumps(
        summary,
        sort_keys=True,
        indent=2,
        ensure_ascii=False,
        allow_nan=False,
    ) + "\n"


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="antt-crosscheck-adapter",
        description="Offline receipt validation and deterministic summary for Issue #55 AnTT cross-checks.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_validate = sub.add_parser("validate", help="Validate a manifest and print its canonical SHA-256.")
    p_validate.add_argument("--manifest", required=True, help="Path to manifest JSON.")

    p_summary = sub.add_parser("summarize", help="Validate and summarize receipts against a manifest.")
    p_summary.add_argument("--manifest", required=True, help="Path to manifest JSON.")
    p_summary.add_argument("--receipts", required=True, help="Path to receipts JSONL (may be empty).")
    p_summary.add_argument("--out", required=True, help="Output summary JSON path (atomically replaced).")
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point. Returns process exit code (0 ok, 2 validation error, 1 I/O error)."""
    parser = _build_arg_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "validate":
            manifest_obj = load_manifest(args.manifest)
            digest = manifest_sha256(manifest_obj)
            payload = {
                "experiment_id": manifest_obj["experiment_id"],
                "manifest_sha256": digest,
                "ok": True,
                "samples": len(manifest_obj["samples"]),
                "schema": MANIFEST_SCHEMA,
            }
            sys.stdout.write(canonical_json_bytes(payload).decode("utf-8") + "\n")
            return 0
        if args.command == "summarize":
            summary = summarize(args.manifest, args.receipts)
            out_text = _format_summary_json(summary)
            _atomic_write_bytes(Path(args.out), out_text.encode("utf-8"))
            sys.stdout.write(out_text)
            return 0
        parser.error(f"unknown command {args.command!r}")
        return 2
    except CrosscheckError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    except (OSError, UnicodeError) as exc:
        sys.stderr.write(f"I/O error: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
