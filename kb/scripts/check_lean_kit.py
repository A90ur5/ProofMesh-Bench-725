#!/usr/bin/env python3
"""Offline static checker for #828-style Lean kit entries.

Enforces two gates that `#print axioms` alone CANNOT catch:
1. Standard-axiom-only check on recorded axioms output;
2. Constant reachability check: scans consumer `.lean` source and declared
   imports so a theorem imported from `openai/math` (e.g. `EffectiveABC`,
   `ClassicalABC`, `SharpHigherABC`, `ERH`) cannot masquerade as
   `dependency_tier: "unconditional"`.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ALLOWED_AXIOMS = {"propext", "Classical.choice", "Quot.sound"}
DEFAULT_CONDITIONAL_CONSTANTS = (
    "EffectiveABC",
    "ClassicalABC",
    "SharpHigherABC",
    "ERH",
)


def _strip_lean_comments(source: str) -> str:
    # Remove block comments /- ... -/ and line comments -- ...
    source = re.sub(r"/-.*?-/", "", source, flags=re.S)
    source = re.sub(r"--[^\n]*", "", source)
    return source


def check_meta_and_consumer(meta_path: Path) -> list[str]:
    errs: list[str] = []
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    label = str(meta_path.name)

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

    # Skip strict consumer source checks on template skeleton files.
    if str(meta.get("kit_name", "")).startswith("TEMPLATE-"):
        return errs

    tier = meta.get("dependency_tier")
    forbidden = tuple(meta.get("forbidden_conditional_constants") or DEFAULT_CONDITIONAL_CONSTANTS)
    checks = meta.get("checks_required") or {}

    # 1. Standard-axioms check (if reported).
    axioms_used = meta.get("axioms_observed")
    if isinstance(axioms_used, list):
        bad_axioms = [a for a in axioms_used if a not in ALLOWED_AXIOMS]
        if bad_axioms:
            errs.append(f"{label}: non-standard axioms detected: {bad_axioms}")

    # 2. Constant dependency reachability scan across consumer file and declared deps.
    consumer_rel = meta.get("consumer_file")
    hits: set[str] = set()
    for dep in meta.get("declared_constants", []):
        for c in forbidden:
            if c in str(dep):
                hits.add(c)
    if consumer_rel:
        consumer_path = meta_path.parent / consumer_rel
        if not consumer_path.is_file():
            errs.append(f"{label}: consumer_file not found: {consumer_rel}")
        else:
            cleaned = _strip_lean_comments(consumer_path.read_text(encoding="utf-8"))
            for c in forbidden:
                if re.search(rf"\b{re.escape(c)}\b", cleaned):
                    hits.add(c)

    if tier == "unconditional" and hits:
        errs.append(
            f"{label}: dependency_tier='unconditional' violated! Reachable conditional constants: {sorted(hits)}"
        )

    # 3. Promotion guard: cannot claim expert_reviewed without scope audit ref.
    if meta.get("status") == "expert_reviewed":
        if not checks.get("statement_scope_audit_ref"):
            errs.append(f"{label}: status='expert_reviewed' requires statement_scope_audit_ref")
        if not checks.get("constant_reachability_check"):
            errs.append(f"{label}: status='expert_reviewed' requires constant_reachability_check=true")
        if not checks.get("downstream_import_and_call"):
            errs.append(f"{label}: status='expert_reviewed' requires downstream_import_and_call=true")

    return errs


def check_all_kits(kb_root: Path) -> list[str]:
    errs: list[str] = []
    kits_root = kb_root / "entries" / "lean_kits.d"
    if not kits_root.is_dir():
        return [f"missing directory: {kits_root}"]
    metas = sorted(kits_root.rglob("*meta.json"))
    if not metas:
        return ["no lean kit *meta.json files found"]
    for m in metas:
        errs.extend(check_meta_and_consumer(m))
    return errs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Static Lean kit & constant reachability checker (#828)")
    parser.add_argument("--kb-root", type=Path, default=REPO_ROOT / "kb")
    args = parser.parse_args(argv)
    errs = check_all_kits(args.kb_root)
    if errs:
        print("LEAN KIT CHECK FAILED:", file=sys.stderr)
        for e in errs:
            print(f"  - {e}", file=sys.stderr)
        return 1
    print("OK lean kit checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
