#!/usr/bin/env python3
"""Offline metadata and source preflight, plus opt-in trusted .olean audit.

Static checks alone cannot establish transitive reachability. For a trusted
compiled consumer, use --audit-olean MODULE THEOREM in its own Lean slot.
"""

from __future__ import annotations

import argparse
import hashlib
import subprocess
import json
import re
import stat
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
MAX_FILE_BYTES = 256 * 1024
ALLOWED_AXIOMS = {"propext", "Classical.choice", "Quot.sound"}
DEFAULT_CONDITIONAL_CONSTANTS = (
    "EffectiveABC",
    "ClassicalABC",
    "SharpHigherABC",
    "ERH",
    "GRH",
)


def _reject_nonstandard_json_constant(const: str) -> Any:
    raise ValueError(f"non-standard JSON constant forbidden: {const}")


def _validate_no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for k, v in pairs:
        if k in obj:
            raise ValueError(f"duplicate JSON key: {k!r}")
        obj[k] = v
    return obj


def _check_no_symlinks_under(root: Path, target: Path) -> None:
    if root.is_symlink():
        raise ValueError(f"symlink root forbidden: {root}")
    try:
        rel = target.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"path escapes root {root}: {target}") from exc
    cur = root
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"symlink component forbidden: {cur}")


def _read_bounded_utf8(path: Path, max_bytes: int = MAX_FILE_BYTES) -> str:
    if path.is_symlink():
        raise ValueError(f"symlink file forbidden: {path.name}")
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode):
        raise ValueError(f"only regular files allowed: {path.name}")
    if st.st_size > max_bytes:
        raise ValueError(f"file size {st.st_size} exceeds {max_bytes} bytes limit")
    with path.open("rb") as f:
        raw = f.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError(f"file size exceeds {max_bytes} bytes limit")
    return raw.decode("utf-8")


def _load_meta_json_bounded(meta_path: Path) -> dict[str, Any]:
    text = _read_bounded_utf8(meta_path, MAX_FILE_BYTES)
    parsed = json.loads(
        text,
        object_pairs_hook=_validate_no_duplicate_keys,
        parse_constant=_reject_nonstandard_json_constant,
    )
    if not isinstance(parsed, dict):
        raise ValueError("meta JSON must be an object")
    return parsed


def _resolve_safe_consumer_path(meta_dir: Path, consumer_rel: Any) -> Path:
    if not isinstance(consumer_rel, str) or not consumer_rel:
        raise ValueError(f"consumer_file must be a non-empty relative path string: {consumer_rel!r}")
    if "\\" in consumer_rel or ":" in consumer_rel or consumer_rel.startswith("/"):
        raise ValueError(f"consumer_file unsafe path: {consumer_rel!r}")
    rel_path = Path(consumer_rel)
    if rel_path.is_absolute():
        raise ValueError(f"consumer_file must be relative: {consumer_rel!r}")
    if any(part in ("", ".", "..") for part in rel_path.parts):
        raise ValueError(f"consumer_file contains path traversal component: {consumer_rel!r}")

    if meta_dir.is_symlink():
        raise ValueError(f"kit directory must not be a symlink: {meta_dir}")
    cur = meta_dir
    for part in rel_path.parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"consumer_file symlink component forbidden: {consumer_rel!r}")

    resolved_parent = meta_dir.resolve()
    resolved_consumer = cur.resolve()
    if resolved_consumer == resolved_parent or resolved_parent not in resolved_consumer.parents:
        raise ValueError(f"consumer_file escapes kit directory: {consumer_rel!r}")
    return cur


def _strip_lean_comments(source: str) -> str:
    """Strip Lean 4 line (`-- ...`) and nested block (`/- ... -/`) comments safely.

    Single-pass scanner that respects string literals, char literals (`'"'`, `'\\'`),
    French-quoted identifiers (`«...»`), and Lean 4 comment nesting rules so `-- /-`,
    char literals, or `«/-»` cannot desync string/comment state, and fails closed
    on unterminated comments, strings, or quoted identifiers.
    """
    out: list[str] = []
    i = 0
    n = len(source)
    block_depth = 0
    in_string = False

    while i < n:
        if block_depth > 0:
            if source[i : i + 2] == "/-":
                block_depth += 1
                i += 2
            elif source[i : i + 2] == "-/":
                block_depth -= 1
                i += 2
                if block_depth == 0:
                    out.append(" ")
            else:
                if source[i] == "\n":
                    out.append("\n")
                i += 1
        elif in_string:
            ch = source[i]
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(source[i + 1])
                i += 2
            elif ch == '"':
                in_string = False
                i += 1
            else:
                i += 1
        else:
            if source[i : i + 2] == "--":
                i += 2
                while i < n and source[i] != "\n":
                    i += 1
            elif source[i : i + 2] == "/-":
                block_depth = 1
                i += 2
            elif source[i] == "«":
                end = source.find("»", i + 1)
                if end == -1 or "\n" in source[i + 1 : end]:
                    raise ValueError("unterminated Lean comment or string literal")
                out.append(source[i : end + 1])
                i = end + 1
            elif source[i] == "'":
                prev_is_ident = i > 0 and (
                    source[i - 1].isalnum() or source[i - 1] in ("_", "'", "»")
                )
                if not prev_is_ident:
                    if i + 3 < n and source[i + 1] == "\\" and source[i + 2] != "\n":
                        if source[i + 2] == "x" and i + 5 < n and source[i + 5] == "'":
                            out.append(source[i : i + 6])
                            i += 6
                            continue
                        if source[i + 2] == "u" and i + 7 < n and source[i + 7] == "'":
                            out.append(source[i : i + 8])
                            i += 8
                            continue
                        if source[i + 3] == "'":
                            out.append(source[i : i + 4])
                            i += 4
                            continue
                    elif (
                        i + 2 < n
                        and source[i + 1] not in ("'", "\\", "\n")
                        and source[i + 2] == "'"
                    ):
                        out.append(source[i : i + 3])
                        i += 3
                        continue
                out.append("'")
                i += 1
            elif source[i] == '"':
                in_string = True
                out.append('"')
                i += 1
            else:
                out.append(source[i])
                i += 1

    if block_depth != 0 or in_string:
        raise ValueError("unterminated Lean comment or string literal")

    return "".join(out)


def check_meta_and_consumer(meta_path: Path, *, root_dir: Path | None = None) -> list[str]:
    errs: list[str] = []
    label = str(meta_path.name)

    try:
        if root_dir is not None:
            _check_no_symlinks_under(root_dir, meta_path)
        elif meta_path.parent.is_symlink() or meta_path.is_symlink():
            raise ValueError("symlink component forbidden")
        meta = _load_meta_json_bounded(meta_path)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        return [f"{label}: {exc}"]

    for key in (
        "schema_version",
        "kit_name",
        "status",
        "upstream_repo",
        "commit_sha",
        "slot_id",
        "dependency_tier",
    ):
        if key not in meta:
            errs.append(f"{label}: missing required key {key!r}")

    # Allow skipping strict consumer checks ONLY for explicit template-meta.json with status='template'.
    if meta_path.name == "template-meta.json" and meta.get("status") == "template":
        return errs

    tier = meta.get("dependency_tier")
    forbidden_set = set(DEFAULT_CONDITIONAL_CONSTANTS)
    extra_forbidden = meta.get("forbidden_conditional_constants")
    if extra_forbidden is not None:
        if not isinstance(extra_forbidden, list) or not all(
            isinstance(c, str) and c for c in extra_forbidden
        ):
            errs.append(f"{label}: forbidden_conditional_constants must be a list of non-empty strings")
        else:
            forbidden_set.update(extra_forbidden)
    forbidden = tuple(sorted(forbidden_set))

    checks = meta.get("checks_required") or {}
    if not isinstance(checks, dict):
        errs.append(f"{label}: checks_required must be an object")
        checks = {}

    # 1. Standard-axioms check (if reported).
    axioms_used = meta.get("axioms_observed")
    if isinstance(axioms_used, list):
        bad_axioms = [a for a in axioms_used if a not in ALLOWED_AXIOMS]
        if bad_axioms:
            errs.append(f"{label}: non-standard axioms detected: {bad_axioms}")
    elif axioms_used is not None:
        errs.append(f"{label}: axioms_observed must be a list")

    # 2. Constant dependency reachability scan across consumer file and declared deps.
    consumer_rel = meta.get("consumer_file")
    hits: set[str] = set()
    declared_consts = meta.get("declared_constants", [])
    if isinstance(declared_consts, list):
        for dep in declared_consts:
            for c in forbidden:
                if c in str(dep):
                    hits.add(c)
    else:
        errs.append(f"{label}: declared_constants must be a list")

    if consumer_rel is not None:
        try:
            consumer_path = _resolve_safe_consumer_path(meta_path.parent, consumer_rel)
            if not consumer_path.exists():
                errs.append(f"{label}: consumer_file not found: {consumer_rel}")
            else:
                consumer_text = _read_bounded_utf8(consumer_path, MAX_FILE_BYTES)
                if consumer_path.suffix.lower() == ".json":
                    json.loads(
                        consumer_text,
                        object_pairs_hook=_validate_no_duplicate_keys,
                        parse_constant=_reject_nonstandard_json_constant,
                    )
                cleaned = _strip_lean_comments(consumer_text)
                for c in forbidden:
                    if re.search(rf"\b{re.escape(c)}\b", cleaned):
                        hits.add(c)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            errs.append(f"{label}: invalid consumer_file {consumer_rel!r}: {exc}")

    if tier == "unconditional" and hits:
        errs.append(
            f"{label}: dependency_tier='unconditional' violated! Reachable conditional constants: {sorted(hits)}"
        )

    # 3. Promotion guard: cannot claim expert_reviewed without scope audit ref.
    if meta.get("status") == "expert_reviewed":
        audit_ref = checks.get("statement_scope_audit_ref")
        if not isinstance(audit_ref, str) or not audit_ref.strip():
            errs.append(f"{label}: status='expert_reviewed' requires statement_scope_audit_ref")
        if checks.get("constant_reachability_check") is not True:
            errs.append(f"{label}: status='expert_reviewed' requires constant_reachability_check=true")
        if checks.get("downstream_import_and_call") is not True:
            errs.append(f"{label}: status='expert_reviewed' requires downstream_import_and_call=true")

    return errs


def check_all_kits(kb_root: Path) -> list[str]:
    errs: list[str] = []
    if kb_root.is_symlink():
        return [f"kb root must not be a symlink: {kb_root}"]
    entries_dir = kb_root / "entries"
    if entries_dir.is_symlink():
        return [f"kb/entries must not be a symlink: {entries_dir}"]
    kits_root = entries_dir / "lean_kits.d"
    if kits_root.is_symlink():
        return [f"kb/entries/lean_kits.d must not be a symlink: {kits_root}"]
    if not kits_root.is_dir():
        return [f"missing directory: {kits_root}"]

    # Reject symlinks anywhere under lean_kits.d before scanning metas.
    metas: list[Path] = []
    for p in sorted(kits_root.rglob("*")):
        if p.is_symlink():
            errs.append(f"{p.relative_to(kits_root)}: symlink forbidden under lean_kits.d")
            continue
        if p.name.endswith("meta.json"):
            metas.append(p)

    if not metas:
        errs.append("no lean kit *meta.json files found")
        return errs
    for m in metas:
        errs.extend(check_meta_and_consumer(m, root_dir=kits_root))
    return errs


def audit_olean(lean: str, module: str, theorem: str, forbidden: set[str]) -> dict[str, Any]:
    """Run only in a trusted, already-built slot. No source compilation or promotion here."""
    tool = Path(__file__).with_name("extract_transitive_deps.lean").resolve()
    run = subprocess.run([lean, "--run", str(tool), module, theorem], check=True,
                         capture_output=True, encoding="utf-8", timeout=180)
    result = json.loads(run.stdout, object_pairs_hook=_validate_no_duplicate_keys)
    deps, axioms = result["dependencies"], result["axioms"]
    if (result["root"] != theorem or result["module"] != module
            or not isinstance(deps, list) or not isinstance(axioms, list)
            or not all(isinstance(n, str) for n in deps + axioms)
            or theorem not in deps or not set(axioms).issubset(deps)):
        raise ValueError("invalid closure report")
    result["unexpected_axioms"] = sorted(set(axioms) - ALLOWED_AXIOMS)
    result["conditional_hits"] = sorted(n for n in deps if any(
        f".{c}." in f".{n}." for c in forbidden | set(DEFAULT_CONDITIONAL_CONSTANTS)))
    result["closure_sha256"] = hashlib.sha256(
        json.dumps(sorted(deps), separators=(",", ":")).encode()).hexdigest()
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Static Lean kit & constant reachability checker (#828)")
    parser.add_argument("--kb-root", type=Path, default=REPO_ROOT / "kb")
    parser.add_argument("--audit-olean", nargs=2, metavar=("MODULE", "THEOREM"),
                        help="additional unconditional dependency audit in trusted Lean slot")
    parser.add_argument("--lean", default="lean")
    parser.add_argument("--forbid", action="append", default=[])
    args = parser.parse_args(argv)
    errs = check_all_kits(args.kb_root)
    if errs:
        print("LEAN KIT CHECK FAILED:", file=sys.stderr)
        for e in errs:
            print(f"  - {e}", file=sys.stderr)
        return 1
    if args.audit_olean:
        try:
            report = audit_olean(args.lean, *args.audit_olean, set(args.forbid))
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            print(f"Lean dependency audit failed: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(report, sort_keys=True))
        return int(bool(report["unexpected_axioms"] or report["conditional_hits"]))
    print("OK static Lean kit checks passed (no compiled dependency audit)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
