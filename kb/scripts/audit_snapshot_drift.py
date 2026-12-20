#!/usr/bin/env python3
"""Read-only #830-style Upstream Snapshot Drift & Tombstone Invalidation Auditor.

Strictly obeys ProofMesh-Bench-725 v4.2 §4.2 threat model:
- Zero external dependencies (Python stdlib only);
- Zero network calls;
- Zero execution of PR or upstream code;
- Strictly read-only (never mutates KB files, never touches write tokens).

Compares `kb/snapshots/*.json` against `kb/entries/{auto_data.d,reviewed.d,lean_kits.d}` to detect:
1. Upstream commit SHA drift, blob SHA drift, missing snapshot paths, or unknown upstream sources;
2. Toolchain/Mathlib `slot_id` mismatches (directory slot vs meta `slot_id` vs snapshot `slot_id`);
3. Retracted/refuted `supersedes` tombstones and `refutes` links that transitively invalidate
   active downstream entries (`depends_on`, `references`, `evidence_refs`, `statement_scope_audit_ref`).

Outputs a deterministic JSON and/or Markdown `needs-review` action report with
#830-style idempotency keys so downstream issue/label workflows can deduplicate cleanly.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
MAX_FILE_BYTES = 256 * 1024

UPSTREAM_REF_RE = re.compile(r"^upstream:([A-Za-z0-9_.-]+)@([0-9a-f]{7,40})(?:/(.+))?$")
TOMBSTONE_STATUSES = {"retracted", "refuted"}


def canonical_json_bytes(obj: Any) -> bytes:
    return json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _reject_nonstandard_json_constant(const: str) -> Any:
    raise ValueError(f"non-standard JSON constant forbidden: {const}")


def _check_no_symlink_components(path: Path, root: Path) -> None:
    try:
        rel_parts = path.relative_to(root).parts
    except ValueError as exc:
        raise ValueError(f"path escapes kb_root: {path}") from exc
    cur = root
    for part in rel_parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"symlink component forbidden: {cur}")


def _read_safe_json(path: Path, root: Path) -> Any:
    _check_no_symlink_components(path, root)
    if path.is_symlink():
        raise ValueError(f"symlink forbidden: {path}")
    resolved_root = root.resolve()
    resolved_path = path.resolve()
    if resolved_root not in resolved_path.parents:
        raise ValueError(f"path escapes kb_root: {path}")
    st = path.lstat()
    if st.st_size > MAX_FILE_BYTES:
        raise ValueError(f"file exceeds {MAX_FILE_BYTES} bytes: {path}")
    with resolved_path.open("rb") as f:
        raw = f.read(MAX_FILE_BYTES + 1)
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError(f"file exceeds {MAX_FILE_BYTES} bytes: {path}")
    return json.loads(raw.decode("utf-8"), parse_constant=_reject_nonstandard_json_constant)


def _make_finding(
    *,
    category: str,
    severity: str,
    target_id: str,
    target_path: str,
    source_ref: str,
    reason: str,
    labels: list[str],
    issue_title: str,
) -> dict[str, Any]:
    dedup_payload = f"{category}|{target_id}|{source_ref}|{reason}"
    finding_id = sha256_hex(dedup_payload.encode("utf-8"))[:16]
    ordered_labels = sorted(set(["needs-review", *labels]))
    return {
        "finding_id": finding_id,
        "category": category,
        "severity": severity,
        "target_id": target_id,
        "target_path": target_path,
        "source_ref": source_ref,
        "reason": reason,
        "suggested_labels": ordered_labels,
        "suggested_issue_title": issue_title,
    }


def load_snapshots(
    kb_root: Path,
    malformed_findings: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Load `kb/snapshots/*.json` indexed by both `source_id` and `repo`."""
    snap_dir = kb_root / "snapshots"
    by_source_id: dict[str, dict[str, Any]] = {}
    by_repo: dict[str, dict[str, Any]] = {}
    if not snap_dir.is_dir():
        return by_source_id, by_repo
    for p in sorted(snap_dir.iterdir()):
        if p.suffix != ".json" or p.name.startswith("."):
            continue
        rel = f"snapshots/{p.name}"
        try:
            data = _read_safe_json(p, kb_root)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            if malformed_findings is not None:
                malformed_findings.append(
                    _make_finding(
                        category="malformed_kb_file",
                        severity="high",
                        target_id=f"file:{rel}",
                        target_path=rel,
                        source_ref=rel,
                        reason=f"failed to parse snapshot JSON: {exc}",
                        labels=["malformed-file", "snapshot-drift"],
                        issue_title=f"[#830 Audit] Malformed snapshot file {rel}",
                    )
                )
            continue
        if not isinstance(data, dict):
            if malformed_findings is not None:
                malformed_findings.append(
                    _make_finding(
                        category="malformed_kb_file",
                        severity="high",
                        target_id=f"file:{rel}",
                        target_path=rel,
                        source_ref=rel,
                        reason="snapshot JSON root must be an object",
                        labels=["malformed-file", "snapshot-drift"],
                        issue_title=f"[#830 Audit] Non-object snapshot file {rel}",
                    )
                )
            continue
        files_by_path: dict[str, str] = {}
        files_raw = data.get("files")
        if isinstance(files_raw, list):
            for item in files_raw:
                if isinstance(item, dict) and isinstance(item.get("path"), str) and isinstance(item.get("blob_sha"), str):
                    files_by_path[item["path"]] = item["blob_sha"]
        elif files_raw is not None and malformed_findings is not None:
            malformed_findings.append(
                _make_finding(
                    category="malformed_kb_file",
                    severity="medium",
                    target_id=f"file:{rel}",
                    target_path=rel,
                    source_ref=rel,
                    reason="snapshot 'files' field must be a list",
                    labels=["malformed-file", "snapshot-drift"],
                    issue_title=f"[#830 Audit] Malformed 'files' list in {rel}",
                )
            )
        enriched = dict(data)
        enriched["_filename"] = p.name
        enriched["_files_by_path"] = files_by_path
        sid = data.get("source_id")
        repo = data.get("repo")
        if isinstance(sid, str):
            by_source_id[sid] = enriched
        if isinstance(repo, str):
            by_repo[repo] = enriched
    return by_source_id, by_repo


def _path_in_snapshot(rel_path: str, files_by_path: dict[str, str]) -> bool:
    if rel_path in files_by_path:
        return True
    prefix = rel_path.rstrip("/") + "/"
    return any(fp.startswith(prefix) for fp in files_by_path)


def _is_tombstone_status(data: dict[str, Any]) -> bool:
    st = data.get("status")
    return isinstance(st, str) and st in TOMBSTONE_STATUSES


def audit_kb(kb_root: Path) -> dict[str, Any]:
    """Run read-only snapshot drift and tombstone invalidation audit on `kb_root`."""
    findings: list[dict[str, Any]] = []
    by_source_id, by_repo = load_snapshots(kb_root, malformed_findings=findings)

    entries_by_id: dict[str, dict[str, Any]] = {}
    entry_paths: dict[str, str] = {}
    entries_checked = 0

    # 1. Load all shard entries from auto_data.d and reviewed.d.
    for bucket in ("auto_data.d", "reviewed.d"):
        bucket_dir = kb_root / "entries" / bucket
        if not bucket_dir.is_dir():
            continue
        for p in sorted(bucket_dir.iterdir()):
            if p.suffix != ".json" or p.name.startswith("."):
                continue
            rel = f"entries/{bucket}/{p.name}"
            try:
                data = _read_safe_json(p, kb_root)
            except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                findings.append(
                    _make_finding(
                        category="malformed_kb_file",
                        severity="high",
                        target_id=f"file:{rel}",
                        target_path=rel,
                        source_ref=rel,
                        reason=f"failed to parse KB shard JSON: {exc}",
                        labels=["malformed-file"],
                        issue_title=f"[#830 Audit] Malformed KB shard {rel}",
                    )
                )
                continue
            if not isinstance(data, dict):
                findings.append(
                    _make_finding(
                        category="malformed_kb_file",
                        severity="high",
                        target_id=f"file:{rel}",
                        target_path=rel,
                        source_ref=rel,
                        reason="KB shard JSON root must be an object",
                        labels=["malformed-file"],
                        issue_title=f"[#830 Audit] Non-object KB shard {rel}",
                    )
                )
                continue
            entries_checked += 1
            cid = str(data.get("canonical_id", rel))
            entries_by_id[cid] = data
            entry_paths[cid] = rel

    # 2. Check upstream snapshot references on auto_data.d / reviewed.d entries.
    for cid in sorted(entries_by_id.keys()):
        data = entries_by_id[cid]
        rel = entry_paths[cid]
        if _is_tombstone_status(data):
            continue

        # Scan depends_on, references (if present), and evidence_refs for upstream:<source>@<rev>/...
        all_refs: list[str] = []
        for field in ("depends_on", "references", "evidence_refs"):
            vals = data.get(field)
            if isinstance(vals, list):
                all_refs.extend(str(x) for x in vals)

        for ref in sorted(set(all_refs)):
            m = UPSTREAM_REF_RE.match(ref)
            if not m:
                continue
            src_id, rev, sub_path = m.group(1), m.group(2), m.group(3)
            snap = by_source_id.get(src_id)
            if snap is None:
                findings.append(
                    _make_finding(
                        category="unknown_upstream_source",
                        severity="high",
                        target_id=cid,
                        target_path=rel,
                        source_ref=ref,
                        reason=f"upstream source {src_id!r} not found in kb/snapshots/",
                        labels=["snapshot-drift", "upstream-missing"],
                        issue_title=f"[#830 Drift] Unknown upstream snapshot {src_id!r} referenced by {cid}",
                    )
                )
                continue
            pinned_commit = str(snap.get("commit", ""))
            if not pinned_commit.startswith(rev):
                findings.append(
                    _make_finding(
                        category="upstream_commit_drift",
                        severity="high",
                        target_id=cid,
                        target_path=rel,
                        source_ref=ref,
                        reason=(
                            f"entry pins {src_id}@{rev} but snapshot {snap['_filename']} "
                            f"is pinned at {pinned_commit[:12]}"
                        ),
                        labels=["snapshot-drift", "upstream-upgrade"],
                        issue_title=f"[#830 Drift] Re-audit {cid} after {src_id} commit update ({rev} -> {pinned_commit[:8]})",
                    )
                )
            if sub_path and not _path_in_snapshot(sub_path, snap["_files_by_path"]):
                findings.append(
                    _make_finding(
                        category="missing_upstream_path",
                        severity="medium",
                        target_id=cid,
                        target_path=rel,
                        source_ref=ref,
                        reason=f"path {sub_path!r} absent from snapshot {snap['_filename']}",
                        labels=["snapshot-drift", "upstream-path-missing"],
                        issue_title=f"[#830 Drift] Missing path {sub_path} in snapshot {src_id} for {cid}",
                    )
                )

        # Optional structured metrics pinning upstream commit / blob_sha / slot_id.
        metrics = data.get("metrics")
        if isinstance(metrics, dict):
            src_id = metrics.get("source_id")
            if isinstance(src_id, str) and src_id in by_source_id:
                snap = by_source_id[src_id]
                up_commit = metrics.get("upstream_commit")
                if isinstance(up_commit, str) and not str(snap.get("commit", "")).startswith(up_commit):
                    findings.append(
                        _make_finding(
                            category="upstream_commit_drift",
                            severity="high",
                            target_id=cid,
                            target_path=rel,
                            source_ref=f"snapshot:{src_id}",
                            reason=(
                                f"metrics.upstream_commit={up_commit} drifts from "
                                f"snapshot commit={snap.get('commit')}"
                            ),
                            labels=["snapshot-drift", "upstream-upgrade"],
                            issue_title=f"[#830 Drift] Commit drift on {cid} ({src_id})",
                        )
                    )
                up_slot = metrics.get("slot_id")
                if isinstance(up_slot, str) and up_slot != snap.get("slot_id"):
                    findings.append(
                        _make_finding(
                            category="slot_mismatch",
                            severity="high",
                            target_id=cid,
                            target_path=rel,
                            source_ref=f"snapshot:{src_id}",
                            reason=f"metrics.slot_id={up_slot!r} != snapshot slot_id={snap.get('slot_id')!r}",
                            labels=["snapshot-drift", "slot-mismatch"],
                            issue_title=f"[#830 Drift] Slot mismatch on {cid} ({up_slot} vs {snap.get('slot_id')})",
                        )
                    )
                up_file = metrics.get("upstream_file_path")
                up_blob = metrics.get("upstream_blob_sha")
                if isinstance(up_file, str) and isinstance(up_blob, str):
                    snap_blob = snap["_files_by_path"].get(up_file)
                    if snap_blob is None:
                        findings.append(
                            _make_finding(
                                category="missing_upstream_path",
                                severity="medium",
                                target_id=cid,
                                target_path=rel,
                                source_ref=f"snapshot:{src_id}:{up_file}",
                                reason=f"metrics.upstream_file_path={up_file!r} not in snapshot {snap['_filename']}",
                                labels=["snapshot-drift"],
                                issue_title=f"[#830 Drift] Missing snapshot file {up_file} for {cid}",
                            )
                        )
                    elif snap_blob != up_blob:
                        findings.append(
                            _make_finding(
                                category="upstream_blob_sha_drift",
                                severity="high",
                                target_id=cid,
                                target_path=rel,
                                source_ref=f"snapshot:{src_id}:{up_file}",
                                reason=(
                                    f"metrics.upstream_blob_sha={up_blob[:12]} != "
                                    f"snapshot blob_sha={snap_blob[:12]} for {up_file}"
                                ),
                                labels=["snapshot-drift", "blob-sha-drift"],
                                issue_title=f"[#830 Drift] Blob SHA drift on {up_file} affecting {cid}",
                            )
                        )

    # 3. Check Lean kits in kb/entries/lean_kits.d/<slot_dir>/*meta.json.
    kits_root = kb_root / "entries" / "lean_kits.d"
    lean_kits_checked = 0
    lean_kit_audit_refs: list[tuple[str, str, str]] = []  # (kit_id, rel, audit_ref)
    if kits_root.is_dir():
        for meta_path in sorted(kits_root.rglob("*meta.json")):
            rel = str(meta_path.relative_to(kb_root).as_posix())
            try:
                meta = _read_safe_json(meta_path, kb_root)
            except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                findings.append(
                    _make_finding(
                        category="malformed_kb_file",
                        severity="high",
                        target_id=f"file:{rel}",
                        target_path=rel,
                        source_ref=rel,
                        reason=f"failed to parse Lean kit meta JSON: {exc}",
                        labels=["malformed-file", "lean-kit-review"],
                        issue_title=f"[#830 Audit] Malformed Lean kit metadata {rel}",
                    )
                )
                continue
            if not isinstance(meta, dict):
                findings.append(
                    _make_finding(
                        category="malformed_kb_file",
                        severity="high",
                        target_id=f"file:{rel}",
                        target_path=rel,
                        source_ref=rel,
                        reason="Lean kit meta JSON root must be an object",
                        labels=["malformed-file", "lean-kit-review"],
                        issue_title=f"[#830 Audit] Non-object Lean kit metadata {rel}",
                    )
                )
                continue
            kit_name = str(meta.get("kit_name", rel))
            if kit_name.startswith("TEMPLATE-"):
                continue
            lean_kits_checked += 1
            kit_id = f"lean_kit:{kit_name}"
            slot_dir = meta_path.parent.name
            meta_slot = str(meta.get("slot_id", ""))
            up_repo = str(meta.get("upstream_repo", ""))
            commit_sha = str(meta.get("commit_sha", ""))

            # Directory slot vs meta.slot_id check.
            if meta_slot and slot_dir != meta_slot:
                findings.append(
                    _make_finding(
                        category="slot_mismatch",
                        severity="high",
                        target_id=kit_id,
                        target_path=rel,
                        source_ref=f"dir:{slot_dir}",
                        reason=f"lean kit directory {slot_dir!r} != meta.slot_id {meta_slot!r}",
                        labels=["snapshot-drift", "slot-mismatch"],
                        issue_title=f"[#830 Drift] Lean kit {kit_name} directory slot mismatch ({slot_dir} vs {meta_slot})",
                    )
                )

            snap = by_repo.get(up_repo) or by_source_id.get(up_repo)
            if snap is None:
                findings.append(
                    _make_finding(
                        category="unknown_upstream_source",
                        severity="high",
                        target_id=kit_id,
                        target_path=rel,
                        source_ref=f"repo:{up_repo}",
                        reason=f"upstream_repo {up_repo!r} has no matching snapshot in kb/snapshots/",
                        labels=["snapshot-drift", "upstream-missing"],
                        issue_title=f"[#830 Drift] Lean kit {kit_name} references unpinned repo {up_repo}",
                    )
                )
            else:
                snap_label = str(snap.get("source_id") or snap.get("repo") or "<unknown>")
                snap_commit = str(snap.get("commit", ""))
                if commit_sha and commit_sha != snap_commit:
                    findings.append(
                        _make_finding(
                            category="upstream_commit_drift",
                            severity="high",
                            target_id=kit_id,
                            target_path=rel,
                            source_ref=f"snapshot:{snap_label}",
                            reason=(
                                f"lean kit commit_sha={commit_sha[:12]} != "
                                f"snapshot commit={snap_commit[:12]}"
                            ),
                            labels=["snapshot-drift", "upstream-upgrade"],
                            issue_title=f"[#830 Drift] Re-verify Lean kit {kit_name} after {snap_label} commit update",
                        )
                    )
                if meta_slot and meta_slot != snap.get("slot_id"):
                    findings.append(
                        _make_finding(
                            category="slot_mismatch",
                            severity="high",
                            target_id=kit_id,
                            target_path=rel,
                            source_ref=f"snapshot:{snap_label}",
                            reason=f"lean kit slot_id={meta_slot!r} != snapshot slot_id={snap.get('slot_id')!r}",
                            labels=["snapshot-drift", "slot-mismatch"],
                            issue_title=f"[#830 Drift] Lean kit {kit_name} slot_id differs from snapshot {snap_label}",
                        )
                    )
                if meta.get("mathlib_rev") and meta["mathlib_rev"] != snap.get("mathlib_rev"):
                    findings.append(
                        _make_finding(
                            category="slot_mismatch",
                            severity="high",
                            target_id=kit_id,
                            target_path=rel,
                            source_ref=f"snapshot:{snap_label}",
                            reason=(
                                f"lean kit mathlib_rev={str(meta['mathlib_rev'])[:12]} != "
                                f"snapshot mathlib_rev={str(snap.get('mathlib_rev', ''))[:12]}"
                            ),
                            labels=["snapshot-drift", "slot-mismatch"],
                            issue_title=f"[#830 Drift] Mathlib rev mismatch on Lean kit {kit_name}",
                        )
                    )
                # Optional pinned upstream_files blob SHA checks.
                pinned_files = meta.get("upstream_files")
                if isinstance(pinned_files, list):
                    for item in pinned_files:
                        if not isinstance(item, dict):
                            continue
                        fpath = item.get("path")
                        fblob = item.get("blob_sha")
                        if not isinstance(fpath, str) or not isinstance(fblob, str):
                            continue
                        snap_blob = snap["_files_by_path"].get(fpath)
                        if snap_blob is None:
                            findings.append(
                                _make_finding(
                                    category="missing_upstream_path",
                                    severity="medium",
                                    target_id=kit_id,
                                    target_path=rel,
                                    source_ref=f"snapshot:{snap_label}:{fpath}",
                                    reason=f"pinned upstream file {fpath!r} missing from snapshot {snap['_filename']}",
                                    labels=["snapshot-drift"],
                                    issue_title=f"[#830 Drift] Upstream file {fpath} removed from snapshot for {kit_name}",
                                )
                            )
                        elif snap_blob != fblob:
                            findings.append(
                                _make_finding(
                                    category="upstream_blob_sha_drift",
                                    severity="high",
                                    target_id=kit_id,
                                    target_path=rel,
                                    source_ref=f"snapshot:{snap_label}:{fpath}",
                                    reason=(
                                        f"blob_sha drift for {fpath}: kit={fblob[:12]} vs snapshot={snap_blob[:12]}"
                                    ),
                                    labels=["snapshot-drift", "blob-sha-drift"],
                                    issue_title=f"[#830 Drift] Blob SHA drift in {fpath} for Lean kit {kit_name}",
                                )
                            )

            checks = meta.get("checks_required")
            if isinstance(checks, dict) and isinstance(checks.get("statement_scope_audit_ref"), str):
                lean_kit_audit_refs.append((kit_id, rel, checks["statement_scope_audit_ref"]))

    # 4. Build tombstone invalidation set from retracted/refuted supersedes & refutes links.
    # Map invalidated_cid -> (tombstone_cid, reason_kind)
    invalidated_roots: dict[str, tuple[str, str]] = {}
    for cid, data in sorted(entries_by_id.items()):
        status = data.get("status")
        sup = data.get("supersedes")
        ref = data.get("refutes")
        if isinstance(status, str) and status in TOMBSTONE_STATUSES:
            invalidated_roots[cid] = (cid, f"status={status}")
            if isinstance(sup, str):
                invalidated_roots[sup] = (cid, f"superseded_by_{status}_tombstone")
        if isinstance(ref, str):
            invalidated_roots[ref] = (cid, "refuted_by_counterexample")

    # Transitive propagation along depends_on / references / evidence_refs.
    def _direct_internal_deps(entry: dict[str, Any]) -> list[str]:
        deps: list[str] = []
        for field in ("depends_on", "references", "evidence_refs"):
            vals = entry.get(field)
            if isinstance(vals, list):
                for v in vals:
                    s = str(v)
                    if s in entries_by_id or s in invalidated_roots:
                        deps.append(s)
        return sorted(set(deps))

    # BFS/fixed-point to find every active entry transitively dependent on an invalidated root.
    taint_source: dict[str, tuple[str, str, list[str]]] = {}
    for root_cid, (tomb_cid, kind) in invalidated_roots.items():
        taint_source[root_cid] = (tomb_cid, kind, [root_cid])

    changed = True
    while changed:
        changed = False
        for cid in sorted(entries_by_id.keys()):
            if cid in taint_source:
                continue
            for dep in _direct_internal_deps(entries_by_id[cid]):
                if dep in taint_source:
                    tomb_cid, kind, chain = taint_source[dep]
                    taint_source[cid] = (tomb_cid, kind, [*chain, cid])
                    changed = True
                    break

    # Emit findings for every ACTIVE entry transitively invalidated (and Lean kits referencing one).
    for cid in sorted(entries_by_id.keys()):
        data = entries_by_id[cid]
        if _is_tombstone_status(data):
            continue
        if cid in taint_source:
            tomb_cid, kind, chain = taint_source[cid]
            # Do not flag a historical counterexample seed that is already an archived negative control
            # when it has no further active dependents — only flag direct active non-counterexample entries
            # or ANY downstream entry with chain length >= 2!
            is_downstream = len(chain) >= 2
            is_active_target = (
                len(chain) == 1
                and data.get("kind") != "counterexample"
                and data.get("dataset_split") != "regression_seed"
            )
            if is_downstream or is_active_target:
                chain_str = " -> ".join(chain)
                findings.append(
                    _make_finding(
                        category="downstream_tombstone_invalidation" if is_downstream else "entry_invalidated_by_tombstone",
                        severity="high",
                        target_id=cid,
                        target_path=entry_paths[cid],
                        source_ref=tomb_cid,
                        reason=f"invalidated via {kind} (chain: {chain_str})",
                        labels=["tombstone-invalidation", "reverse-invalidation"],
                        issue_title=f"[#830 Invalidation] Re-audit {cid} affected by tombstone {tomb_cid}",
                    )
                )

    for kit_id, rel, audit_ref in sorted(lean_kit_audit_refs):
        if audit_ref in taint_source:
            tomb_cid, kind, chain = taint_source[audit_ref]
            findings.append(
                _make_finding(
                    category="downstream_tombstone_invalidation",
                    severity="high",
                    target_id=kit_id,
                    target_path=rel,
                    source_ref=tomb_cid,
                    reason=(
                        f"statement_scope_audit_ref={audit_ref} invalidated via {kind} "
                        f"(chain: {' -> '.join(chain)})"
                    ),
                    labels=["tombstone-invalidation", "lean-kit-review"],
                    issue_title=f"[#830 Invalidation] Re-audit {kit_id} after scope audit {audit_ref} invalidated",
                )
            )

    # Sort and deduplicate findings deterministically by finding_id.
    dedup_map: dict[str, dict[str, Any]] = {}
    for f in findings:
        dedup_map[f["finding_id"]] = f
    ordered_findings = sorted(
        dedup_map.values(),
        key=lambda f: (f["category"], f["target_id"], f["source_ref"], f["finding_id"]),
    )
    affected_ids = sorted({f["target_id"] for f in ordered_findings})

    suggested_actions = [
        {
            "idempotency_key": f["finding_id"],
            "action": "label_and_open_review_issue",
            "target_id": f["target_id"],
            "target_path": f["target_path"],
            "labels": f["suggested_labels"],
            "issue_title": f["suggested_issue_title"],
            "reason": f["reason"],
        }
        for f in ordered_findings
    ]

    report: dict[str, Any] = {
        "schema_version": 1,
        "auditor": "kb_snapshot_drift_audit_830",
        "read_only": True,
        "network_access": False,
        "code_execution": False,
        "mutated_files": [],
        "snapshots_checked": sorted(by_source_id.keys()),
        "entries_checked": entries_checked,
        "lean_kits_checked": lean_kits_checked,
        "has_findings": len(ordered_findings) > 0,
        "finding_count": len(ordered_findings),
        "affected_canonical_ids": affected_ids,
        "findings": ordered_findings,
        "suggested_actions": suggested_actions,
    }
    report["report_sha256"] = sha256_hex(canonical_json_bytes(report))
    return report


def render_markdown_report(report: dict[str, Any]) -> str:
    lines = [
        "# Upstream Snapshot Drift & Tombstone Invalidation Audit (`#830` Read-Only Report)",
        "",
        f"- **Read-only**: `{report['read_only']}` (no files mutated, no write tokens touched)",
        f"- **Snapshots checked**: {', '.join(f'`{s}`' for s in report['snapshots_checked']) or '(none)'}",
        f"- **KB shards checked**: `{report['entries_checked']}` | **Lean kits checked**: `{report['lean_kits_checked']}`",
        f"- **Findings**: `{report['finding_count']}` | **Report SHA-256**: `{report['report_sha256']}`",
        "",
    ]
    if not report["findings"]:
        lines.append("Status: **CLEAN** — No upstream snapshot drift, slot mismatch, or downstream tombstone invalidation detected.")
        lines.append("")
        return "\n".join(lines)

    lines.extend(
        [
            "## Affected Entries (`needs-review`)",
            "",
            "| Finding ID | Category | Target | Source Ref | Suggested Labels | Reason |",
            "| :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
    )
    for f in report["findings"]:
        labels_str = ", ".join(f"`{lbl}`" for lbl in f["suggested_labels"])
        lines.append(
            f"| `{f['finding_id']}` | `{f['category']}` | `{f['target_id']}` | `{f['source_ref']}` | {labels_str} | {f['reason']} |"
        )
    lines.extend(
        [
            "",
            "## Suggested Read-Only Governance Actions (Never Auto-Mutate)",
            "",
        ]
    )
    for act in report["suggested_actions"]:
        lines.append(
            f"- `[{act['idempotency_key']}]` Open/update review issue **{act['issue_title']}** "
            f"with labels `{', '.join(act['labels'])}` (target `{act['target_path']}`)."
        )
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only #830 upstream snapshot drift & tombstone invalidation auditor"
    )
    parser.add_argument("--kb-root", type=Path, default=REPO_ROOT / "kb")
    parser.add_argument("--format", choices=["json", "markdown"], default="json")
    parser.add_argument("--out-json", type=Path, default=None, help="Optional path to write JSON report")
    parser.add_argument("--out-md", type=Path, default=None, help="Optional path to write Markdown report")
    parser.add_argument(
        "--fail-on-drift",
        action="store_true",
        help="Exit with code 1 if any drift or tombstone invalidation finding is detected",
    )
    args = parser.parse_args(argv)

    report = audit_kb(args.kb_root)
    json_text = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    md_text = render_markdown_report(report)

    if args.out_json:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_bytes(json_text.encode("utf-8"))
    if args.out_md:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_bytes(md_text.encode("utf-8"))

    if not args.out_json and not args.out_md:
        sys.stdout.write(md_text if args.format == "markdown" else json_text)

    if args.fail_on_drift and report["has_findings"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
