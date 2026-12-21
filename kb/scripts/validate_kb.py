#!/usr/bin/env python3
"""Zero-dependency, offline, zero-execution KB shard validator (v4.2).

Enforces:
- No symlinks, no path traversal, single file <= 256 KiB;
- Strict filename pattern YYYY-MM-DD-<hash8>-<slug>.json where <hash8> is the
  first 8 hex chars of SHA-256 over the file's LF UTF-8 bytes;
- Directory permission separation:
  - kb/entries/auto_data.d/: ONLY kind in {attempt, upstream_index_note} and
    status in {draft, machine_checked} (forbids expert_reviewed);
  - kb/entries/reviewed.d/: ONLY kind in {gap, barrier, operator, counterexample,
    statement_scope_audit};
- Unique canonical_id across shards;
- Monotonic dependency_tier propagation: tier(node) >= max(tier(dep));
- Optional --git-base <ref> strict append-only check on kb/entries/.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
MAX_FILE_BYTES = 256 * 1024

FILENAME_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}-([0-9a-f]{8})-[a-z0-9][a-z0-9-]*\.json$")
CANONICAL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/@-]{2,159}$")
ISO_UTC_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SHA1_RE = re.compile(r"^[0-9a-f]{40}$")
SLOT_ID_RE = re.compile(r"^v[0-9]+\.[0-9]+\.[0-9]+_[a-z0-9]+-[0-9a-f]{8}$")

AUTO_DATA_KINDS = {"attempt", "upstream_index_note"}
AUTO_DATA_STATUSES = {"draft", "machine_checked"}
REVIEWED_KINDS = {
    "gap",
    "barrier",
    "operator",
    "counterexample",
    "statement_scope_audit",
}
ALL_STATUSES = {
    "draft",
    "machine_checked",
    "expert_reviewed",
    "disputed",
    "refuted",
    "retracted",
    "machine_verified_statement_pending",
}
DATASET_SPLITS = {"explore", "val", "blind_holdout", "regression_seed"}
EVIDENCE_LEVELS = {
    "metadata",
    "numerical",
    "heuristic",
    "formal_pending",
    "formal_verified",
}
DEPENDENCY_TIER_RANK = {
    "unconditional": 0,
    "conditional_strong_theorem": 1,
    "conjectural": 2,
}

REQUIRED_ENTRY_KEYS = {
    "schema_version",
    "canonical_id",
    "kind",
    "status",
    "supersedes",
    "dependency_tier",
    "depends_on",
    "dataset_split",
    "evidence_level",
    "created_at",
    "author",
    "author_self_check",
    "independent_review",
    "summary",
    "evidence_refs",
}
ALLOWED_ENTRY_KEYS = REQUIRED_ENTRY_KEYS | {"gap_bounds", "metrics", "refutes"}
ALLOWED_EXTERNAL_PREFIXES = ("ext:", "upstream:")
ALLOWED_N0_KINDS = {"explicit", "effective_unspecified", "ineffective"}


def validate_no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for k, v in pairs:
        if k in obj:
            raise ValueError(f"duplicate JSON key: {k!r}")
        obj[k] = v
    return obj


def read_strict_lf_json(path: Path) -> tuple[bytes, Any]:
    if path.is_symlink():
        raise ValueError("symlink files are forbidden")
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode):
        raise ValueError("only regular files are allowed")
    if st.st_size > MAX_FILE_BYTES:
        raise ValueError(f"file size {st.st_size} exceeds limit {MAX_FILE_BYTES} bytes")
    with path.open("rb") as f:
        raw = f.read(MAX_FILE_BYTES + 1)
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError(f"file size {len(raw)} exceeds limit {MAX_FILE_BYTES} bytes")
    if b"\r" in raw:
        raise ValueError("CRLF line endings forbidden; use LF UTF-8")
    data = json.loads(
        raw.decode("utf-8"),
        object_pairs_hook=validate_no_duplicate_keys,
        parse_constant=lambda c: (_ for _ in ()).throw(
            ValueError(f"non-standard JSON constant forbidden: {c}")
        ),
    )
    return raw, data


def validate_snapshots(kb_root: Path) -> list[str]:
    errs: list[str] = []
    snap_dir = kb_root / "snapshots"
    if snap_dir.is_symlink():
        return ["kb/snapshots/ must not be a symlink"]
    if not snap_dir.is_dir():
        return ["missing kb/snapshots/ directory"]
    files: list[Path] = []
    for p in sorted(snap_dir.iterdir()):
        if p.name.startswith("."):
            errs.append(f"snapshots/{p.name}: hidden dotfiles are forbidden")
            continue
        if p.is_symlink() or not p.is_file():
            errs.append(f"snapshots/{p.name}: only regular files allowed")
            continue
        if p.suffix == ".json":
            files.append(p)
    if not files:
        errs.append("kb/snapshots/ contains no snapshot JSON files")
        return errs
    for p in files:
        try:
            _, data = read_strict_lf_json(p)
        except Exception as exc:
            errs.append(f"{p.name}: {exc}")
            continue
        if not isinstance(data, dict):
            errs.append(f"{p.name}: snapshot must be a JSON object")
            continue
        for key in ("schema_version", "source_id", "repo", "commit", "license", "slot_id", "mathlib_rev", "files"):
            if key not in data:
                errs.append(f"{p.name}: missing required key {key!r}")
        if data.get("schema_version") != 1:
            errs.append(f"{p.name}: schema_version must be 1")
        if not isinstance(data.get("commit"), str) or not SHA1_RE.match(data["commit"]):
            errs.append(f"{p.name}: commit must be a 40-char lowercase git SHA")
        if not isinstance(data.get("slot_id"), str) or not SLOT_ID_RE.match(data["slot_id"]):
            errs.append(f"{p.name}: slot_id must match vX.Y.Z_mathlib-<rev8>")
        files_list = data.get("files")
        if not isinstance(files_list, list) or not files_list:
            errs.append(f"{p.name}: files must be a non-empty list")
        else:
            for idx, item in enumerate(files_list):
                if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                    errs.append(f"{p.name}: files[{idx}] invalid entry")
                    continue
                if ".." in item["path"] or item["path"].startswith("/") or "\\" in item["path"]:
                    errs.append(f"{p.name}: files[{idx}].path unsafe: {item['path']!r}")
                if not isinstance(item.get("blob_sha"), str) or not SHA1_RE.match(item["blob_sha"]):
                    errs.append(f"{p.name}: files[{idx}].blob_sha invalid")
    return errs


def validate_entry_object(label: str, bucket: str, data: Any) -> list[str]:
    errs: list[str] = []
    if not isinstance(data, dict):
        return [f"{label}: entry must be a JSON object"]
    extra = set(data.keys()) - ALLOWED_ENTRY_KEYS
    if extra:
        errs.append(f"{label}: unexpected keys {sorted(extra)}")
    missing = REQUIRED_ENTRY_KEYS - set(data.keys())
    if missing:
        errs.append(f"{label}: missing required keys {sorted(missing)}")
    if data.get("schema_version") != 1 or isinstance(data.get("schema_version"), bool):
        errs.append(f"{label}: schema_version must be integer 1")
    cid = data.get("canonical_id")
    if not isinstance(cid, str) or not CANONICAL_ID_RE.match(cid):
        errs.append(f"{label}: invalid canonical_id")
    kind = data.get("kind")
    status = data.get("status")
    if bucket == "auto_data.d":
        if kind not in AUTO_DATA_KINDS:
            errs.append(f"{label}: kind {kind!r} forbidden in auto_data.d/ (move to reviewed.d/)")
        if status not in AUTO_DATA_STATUSES:
            errs.append(f"{label}: status {status!r} forbidden in auto_data.d/ (only draft/machine_checked)")
    elif bucket == "reviewed.d":
        if kind not in REVIEWED_KINDS:
            errs.append(f"{label}: kind {kind!r} should live in auto_data.d/, not reviewed.d/")
        if status not in ALL_STATUSES:
            errs.append(f"{label}: invalid status {status!r}")
    if data.get("supersedes") is not None and (
        not isinstance(data.get("supersedes"), str) or not CANONICAL_ID_RE.match(data["supersedes"])
    ):
        errs.append(f"{label}: supersedes must be null or valid canonical_id")
    if data.get("refutes") is not None and (
        not isinstance(data.get("refutes"), str) or not CANONICAL_ID_RE.match(data["refutes"])
    ):
        errs.append(f"{label}: refutes must be null or valid canonical_id")
    if status in {"retracted", "refuted"} and data.get("supersedes") is None and kind != "counterexample":
        errs.append(f"{label}: tombstone status {status!r} requires non-null supersedes (except counterexample)")
    if data.get("dependency_tier") not in DEPENDENCY_TIER_RANK:
        errs.append(f"{label}: invalid dependency_tier {data.get('dependency_tier')!r}")
    deps = data.get("depends_on")
    if not isinstance(deps, list) or not all(isinstance(d, str) and CANONICAL_ID_RE.match(d) for d in deps):
        errs.append(f"{label}: depends_on must be a list of valid canonical_ids")
    elif len(set(deps)) != len(deps):
        errs.append(f"{label}: depends_on contains duplicates")
    if data.get("dataset_split") not in DATASET_SPLITS:
        errs.append(f"{label}: invalid dataset_split {data.get('dataset_split')!r}")
    if data.get("evidence_level") not in EVIDENCE_LEVELS:
        errs.append(f"{label}: invalid evidence_level {data.get('evidence_level')!r}")
    if not isinstance(data.get("created_at"), str) or not ISO_UTC_RE.match(data["created_at"]):
        errs.append(f"{label}: created_at must be ISO UTC timestamp YYYY-MM-DDTHH:MM:SSZ")
    if not isinstance(data.get("author"), str) or not data["author"].strip():
        errs.append(f"{label}: author must be non-empty string")
    asc = data.get("author_self_check")
    if not isinstance(asc, dict) or not {"passed", "command", "notes"}.issubset(asc.keys()) or not isinstance(asc.get("passed"), bool):
        errs.append(f"{label}: invalid author_self_check")
    rev = data.get("independent_review")
    if rev is not None:
        if not isinstance(rev, dict) or not {"reviewer", "verdict", "reviewed_at", "notes"}.issubset(rev.keys()):
            errs.append(f"{label}: invalid independent_review")
        else:
            reviewer = rev.get("reviewer")
            if reviewer == data.get("author"):
                errs.append(f"{label}: independent_review.reviewer must differ from author")
            excluded = rev.get("excluded_parties")
            if excluded is not None:
                if not isinstance(excluded, list) or not all(isinstance(x, str) and x.strip() for x in excluded):
                    errs.append(f"{label}: independent_review.excluded_parties must be a list of non-empty strings")
                elif reviewer in excluded:
                    errs.append(f"{label}: independent_review.reviewer {reviewer!r} is in excluded_parties")
            a_holder = rev.get("author_holder")
            r_holder = rev.get("reviewer_holder")
            if a_holder and r_holder and a_holder == r_holder:
                errs.append(f"{label}: independent_review reviewer_holder must differ from author_holder")
    if status == "expert_reviewed" and (not isinstance(rev, dict) or rev.get("verdict") != "approved"):
        errs.append(f"{label}: status='expert_reviewed' requires approved independent_review")
    if not isinstance(data.get("summary"), str) or not data["summary"].strip():
        errs.append(f"{label}: summary must be non-empty string")
    if not isinstance(data.get("evidence_refs"), list) or not all(isinstance(r, str) and r.strip() for r in data["evidence_refs"]):
        errs.append(f"{label}: evidence_refs must be a list of non-empty strings")
    gb = data.get("gap_bounds")
    if gb is not None:
        if not isinstance(gb, dict):
            errs.append(f"{label}: gap_bounds must be an object")
        else:
            if gb.get("baseline_script_sha256") is not None:
                if not isinstance(gb["baseline_script_sha256"], str) or not SHA256_RE.match(gb["baseline_script_sha256"]):
                    errs.append(f"{label}: gap_bounds.baseline_script_sha256 invalid")
            if gb.get("n0_kind") is not None and gb["n0_kind"] not in ALLOWED_N0_KINDS:
                errs.append(f"{label}: gap_bounds.n0_kind invalid: {gb['n0_kind']!r}")
            if gb.get("hypotheses_used") is not None and (
                not isinstance(gb["hypotheses_used"], list)
                or not all(isinstance(h, str) and h.strip() for h in gb["hypotheses_used"])
            ):
                errs.append(f"{label}: gap_bounds.hypotheses_used must be list of non-empty strings")
    return errs


def validate_kb(kb_root: Path) -> list[str]:
    errs: list[str] = []
    if kb_root.is_symlink():
        return [f"KB root must not be a symlink: {kb_root}"]
    if not kb_root.is_dir():
        return [f"KB root not found: {kb_root}"]
    errs.extend(validate_snapshots(kb_root))

    entries_dir = kb_root / "entries"
    if entries_dir.is_symlink():
        errs.append("kb/entries/ must not be a symlink")
        return errs
    if not entries_dir.is_dir():
        errs.append("missing kb/entries/ directory")
        return errs

    entries_by_id: dict[str, tuple[str, dict[str, Any]]] = {}
    for bucket in ("auto_data.d", "reviewed.d"):
        bucket_dir = entries_dir / bucket
        if bucket_dir.is_symlink():
            errs.append(f"kb/entries/{bucket}/ must not be a symlink")
            continue
        if not bucket_dir.is_dir():
            errs.append(f"missing kb/entries/{bucket}/ directory")
            continue
        for p in sorted(bucket_dir.iterdir()):
            label = f"entries/{bucket}/{p.name}"
            if p.is_symlink():
                errs.append(f"{label}: symlinks are forbidden")
                continue
            if p.name.startswith("."):
                errs.append(f"{label}: hidden dotfiles are forbidden")
                continue
            if not p.is_file():
                errs.append(f"{label}: only regular files allowed")
                continue
            m = FILENAME_RE.match(p.name)
            if not m:
                errs.append(f"{label}: filename must match YYYY-MM-DD-<hash8>-<slug>.json")
                continue
            expected_hash8 = m.group(1)
            try:
                raw, data = read_strict_lf_json(p)
            except Exception as exc:
                errs.append(f"{label}: {exc}")
                continue
            actual_hash8 = hashlib.sha256(raw).hexdigest()[:8]
            if actual_hash8 != expected_hash8:
                errs.append(f"{label}: hash8 mismatch (filename={expected_hash8}, content={actual_hash8})")
            entry_errs = validate_entry_object(label, bucket, data)
            errs.extend(entry_errs)
            if isinstance(data, dict) and isinstance(data.get("canonical_id"), str):
                cid = data["canonical_id"]
                if cid in entries_by_id:
                    errs.append(f"{label}: duplicate canonical_id {cid!r} (already in {entries_by_id[cid][0]})")
                else:
                    entries_by_id[cid] = (label, data)

    # Dangling reference checks & monotonic dependency_tier propagation.
    for cid, (label, data) in entries_by_id.items():
        tier = data.get("dependency_tier")
        node_rank = DEPENDENCY_TIER_RANK.get(tier)
        for ref_key in ("supersedes", "refutes"):
            target = data.get(ref_key)
            if isinstance(target, str) and not target.startswith(ALLOWED_EXTERNAL_PREFIXES):
                if target not in entries_by_id:
                    errs.append(f"{label}: dangling {ref_key} reference {target!r}")
        raw_deps = data.get("depends_on", [])
        if isinstance(raw_deps, list):
            for dep in raw_deps:
                if not isinstance(dep, str):
                    continue
                if dep.startswith(ALLOWED_EXTERNAL_PREFIXES):
                    continue
                if dep not in entries_by_id:
                    errs.append(f"{label}: dangling depends_on reference {dep!r}")
                    continue
                dep_tier = entries_by_id[dep][1].get("dependency_tier")
                if node_rank is not None and dep_tier in DEPENDENCY_TIER_RANK and DEPENDENCY_TIER_RANK[dep_tier] > node_rank:
                    errs.append(
                        f"{label}: dependency_tier downgrade forbidden ({cid}={tier} depends on {dep}={dep_tier})"
                    )
    return errs


def check_append_only(repo_root: Path, git_base: str) -> list[str]:
    errs: list[str] = []
    if (
        not isinstance(git_base, str)
        or not git_base
        or git_base.startswith("-")
        or any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in git_base)
        or ".." in git_base
    ):
        return [f"invalid git_base ref: {git_base!r}"]
    try:
        proc = subprocess.run(
            [
                "git",
                "-C",
                str(repo_root),
                "diff",
                "--name-status",
                "--end-of-options",
                f"{git_base}...HEAD",
                "--",
                "kb/entries/",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
    except subprocess.TimeoutExpired:
        return ["git diff --name-status timed out after 30s"]
    if proc.returncode != 0:
        return [f"git diff --name-status failed: {proc.stderr.strip()}"]
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split("\t")
        status = parts[0]
        if not status.startswith("A"):
            errs.append(f"append-only violation in kb/entries/: {line}")
    return errs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate ProofMesh 725 KB shards (offline, zero-execution)")
    parser.add_argument("--kb-root", type=Path, default=REPO_ROOT / "kb")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--git-base", default=None, help="Verify append-only kb/entries/ against this git ref")
    args = parser.parse_args(argv)

    errs = validate_kb(args.kb_root)
    if args.git_base:
        errs.extend(check_append_only(args.repo_root, args.git_base))

    if errs:
        print("KB VALIDATION FAILED:", file=sys.stderr)
        for e in errs:
            print(f"  - {e}", file=sys.stderr)
        return 1
    print("OK kb validation passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
