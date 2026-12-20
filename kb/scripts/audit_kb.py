#!/usr/bin/env python3
"""Read-only KB auditor (#830 reverse-invalidation, anti-flood, derived index).

Strictly read-only (never modifies shards, never reverts git history, zero network).
Outputs:
- `needs_review_targets`: downstream entries transitively affected by
  `retracted`/`refuted` tombstones or explicit `refutes` edges;
- `flood_warnings`: authors exceeding daily `auto_data.d/` quota or duplicate
  `metrics.runner_result_sha256` entries;
- optional derived index JSON (`--emit-index <FILE>`) sorted by trust tier.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
TRUST_ORDER = {
    "expert_reviewed": 0,
    "machine_checked": 1,
    "machine_verified_statement_pending": 2,
    "draft": 3,
    "disputed": 4,
    "refuted": 5,
    "retracted": 6,
}


def load_entries(kb_root: Path) -> dict[str, dict[str, Any]]:
    entries: dict[str, dict[str, Any]] = {}
    for bucket in ("auto_data.d", "reviewed.d"):
        bdir = kb_root / "entries" / bucket
        if not bdir.is_dir():
            continue
        for p in sorted(bdir.iterdir()):
            if not p.is_file() or p.suffix != ".json" or p.name.startswith("."):
                continue
            data = json.loads(p.read_text(encoding="utf-8"))
            cid = data.get("canonical_id")
            if isinstance(cid, str):
                entries[cid] = {
                    "bucket": bucket,
                    "path": f"kb/entries/{bucket}/{p.name}",
                    "data": data,
                }
    return entries


def audit_kb(kb_root: Path, max_per_author_day: int = 20) -> dict[str, Any]:
    entries = load_entries(kb_root)

    # Reverse graph: target_id -> list of dependent canonical_ids.
    rev_deps: dict[str, list[str]] = defaultdict(list)
    seeds: dict[str, str] = {}
    for cid, meta in entries.items():
        d = meta["data"]
        for dep in d.get("depends_on", []):
            rev_deps[dep].append(cid)
        if d.get("status") in ("retracted", "refuted"):
            seeds[cid] = f"status={d.get('status')}"
            sup = d.get("supersedes")
            if isinstance(sup, str):
                seeds.setdefault(sup, f"superseded_by_tombstone:{cid}")
        refutes = d.get("refutes")
        if isinstance(refutes, str) and refutes in entries:
            seeds.setdefault(refutes, f"refuted_by:{cid}")

    # BFS over reverse dependency graph to collect downstream needs-review targets.
    affected: dict[str, str] = {}
    queue: deque[tuple[str, str]] = deque(seeds.items())
    while queue:
        cur, reason = queue.popleft()
        if cur in affected:
            continue
        affected[cur] = reason
        for child in sorted(rev_deps.get(cur, [])):
            if child not in affected:
                queue.append((child, f"depends_on_affected:{cur}"))

    needs_review_targets = [
        {
            "canonical_id": cid,
            "path": entries[cid]["path"] if cid in entries else None,
            "reason": reason,
            "recommended_labels": ["needs-review"],
        }
        for cid, reason in sorted(affected.items())
    ]

    # Anti-flood checks on auto_data.d/.
    author_day_counts: dict[tuple[str, str], int] = defaultdict(int)
    seen_result_shas: dict[str, list[str]] = defaultdict(list)
    for cid, meta in entries.items():
        if meta["bucket"] != "auto_data.d":
            continue
        d = meta["data"]
        day = str(d.get("created_at", ""))[:10]
        author = str(d.get("author", "unknown"))
        author_day_counts[(author, day)] += 1
        metrics = d.get("metrics") or {}
        rsha = metrics.get("runner_result_sha256")
        if isinstance(rsha, str) and rsha:
            seen_result_shas[rsha].append(cid)

    flood_warnings: list[dict[str, Any]] = []
    for (author, day), cnt in sorted(author_day_counts.items()):
        if cnt > max_per_author_day:
            flood_warnings.append(
                {
                    "kind": "author_daily_quota_exceeded",
                    "author": author,
                    "day": day,
                    "count": cnt,
                    "limit": max_per_author_day,
                }
            )
    for rsha, cids in sorted(seen_result_shas.items()):
        if len(cids) > 1:
            flood_warnings.append(
                {
                    "kind": "duplicate_runner_result_sha256",
                    "runner_result_sha256": rsha,
                    "canonical_ids": sorted(cids),
                }
            )

    derived_index = []
    for cid, meta in entries.items():
        d = meta["data"]
        derived_index.append(
            {
                "canonical_id": cid,
                "kind": d.get("kind"),
                "status": d.get("status"),
                "dependency_tier": d.get("dependency_tier"),
                "dataset_split": d.get("dataset_split"),
                "bucket": meta["bucket"],
                "path": meta["path"],
                "needs_review": cid in affected,
            }
        )
    derived_index.sort(key=lambda r: (TRUST_ORDER.get(str(r["status"]), 9), str(r["canonical_id"])))

    return {
        "schema_version": 1,
        "entry_count": len(entries),
        "needs_review_targets": needs_review_targets,
        "flood_warnings": flood_warnings,
        "derived_index": derived_index,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only KB auditor (#830)")
    parser.add_argument("--kb-root", type=Path, default=REPO_ROOT / "kb")
    parser.add_argument("--max-per-author-day", type=int, default=20)
    parser.add_argument("--emit-index", type=Path, default=None)
    parser.add_argument("--strict", action="store_true", help="Exit 1 on flood warnings")
    args = parser.parse_args(argv)

    rep = audit_kb(args.kb_root, max_per_author_day=args.max_per_author_day)
    if args.emit_index is not None:
        args.emit_index.parent.mkdir(parents=True, exist_ok=True)
        args.emit_index.write_bytes(
            (json.dumps(rep["derived_index"], indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        )
    summary = {k: v for k, v in rep.items() if k != "derived_index"}
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    if args.strict and rep["flood_warnings"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
