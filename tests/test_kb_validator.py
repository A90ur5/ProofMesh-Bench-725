"""Unit tests for kb/scripts/validate_kb.py."""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "kb" / "scripts"))
import validate_kb  # noqa: E402


def _write_hashed(dir_path: Path, date_str: str, slug: str, obj: dict) -> Path:
    raw = (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    h8 = hashlib.sha256(raw).hexdigest()[:8]
    dir_path.mkdir(parents=True, exist_ok=True)
    p = dir_path / f"{date_str}-{h8}-{slug}.json"
    p.write_bytes(raw)
    return p


def _base_entry(**overrides: object) -> dict:
    entry = {
        "schema_version": 1,
        "canonical_id": "attempt:2026-12-20/test-entry",
        "kind": "attempt",
        "status": "machine_checked",
        "supersedes": None,
        "dependency_tier": "unconditional",
        "depends_on": [],
        "dataset_split": "explore",
        "evidence_level": "numerical",
        "created_at": "2026-12-20T12:00:00Z",
        "author": "alice",
        "author_self_check": {"passed": True, "command": "test", "notes": "ok"},
        "independent_review": None,
        "summary": "unit test entry",
        "evidence_refs": ["ref:1"],
    }
    entry.update(overrides)
    return entry


class KbValidatorTests(unittest.TestCase):
    def test_repo_kb_is_valid(self) -> None:
        errs = validate_kb.validate_kb(REPO_ROOT / "kb")
        self.assertEqual(errs, [], "\n".join(errs))

    def _make_minimal_kb(self, td: str) -> Path:
        kb = Path(td) / "kb"
        (kb / "snapshots").mkdir(parents=True)
        (kb / "entries" / "auto_data.d").mkdir(parents=True)
        (kb / "entries" / "reviewed.d").mkdir(parents=True)
        snap = {
            "schema_version": 1,
            "source_id": "demo",
            "repo": "org/repo",
            "commit": "a" * 40,
            "license": "Apache-2.0",
            "slot_id": "v4.36.0_mathlib-fc4f59e5",
            "mathlib_rev": "b" * 40,
            "files": [{"path": "lean/Foo.lean", "blob_sha": "c" * 40}],
        }
        (kb / "snapshots" / "demo.json").write_bytes((json.dumps(snap) + "\n").encode("utf-8"))
        return kb

    def test_forbids_barrier_in_auto_data(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            kb = self._make_minimal_kb(td)
            _write_hashed(
                kb / "entries" / "auto_data.d",
                "2026-12-20",
                "bad-barrier",
                _base_entry(canonical_id="barrier:2026-12-20/bad", kind="barrier"),
            )
            errs = validate_kb.validate_kb(kb)
            self.assertTrue(any("forbidden in auto_data.d" in e for e in errs), errs)

    def test_forbids_expert_reviewed_in_auto_data(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            kb = self._make_minimal_kb(td)
            _write_hashed(
                kb / "entries" / "auto_data.d",
                "2026-12-20",
                "bad-status",
                _base_entry(
                    status="expert_reviewed",
                    independent_review={
                        "reviewer": "bob",
                        "verdict": "approved",
                        "reviewed_at": "2026-12-20T12:05:00Z",
                        "notes": "ok",
                    },
                ),
            )
            errs = validate_kb.validate_kb(kb)
            self.assertTrue(any("status 'expert_reviewed' forbidden" in e for e in errs), errs)

    def test_forbids_dependency_tier_downgrade(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            kb = self._make_minimal_kb(td)
            _write_hashed(
                kb / "entries" / "reviewed.d",
                "2026-12-20",
                "strong-gap",
                _base_entry(
                    canonical_id="gap:2026-12-20/strong",
                    kind="gap",
                    status="draft",
                    dependency_tier="conditional_strong_theorem",
                ),
            )
            _write_hashed(
                kb / "entries" / "auto_data.d",
                "2026-12-20",
                "downgraded-attempt",
                _base_entry(
                    canonical_id="attempt:2026-12-20/down",
                    dependency_tier="unconditional",
                    depends_on=["gap:2026-12-20/strong"],
                ),
            )
            errs = validate_kb.validate_kb(kb)
            self.assertTrue(any("dependency_tier downgrade forbidden" in e for e in errs), errs)

    def test_rejects_hash8_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            kb = self._make_minimal_kb(td)
            p = kb / "entries" / "auto_data.d" / "2026-12-20-00000000-bad-hash.json"
            p.write_bytes((json.dumps(_base_entry()) + "\n").encode("utf-8"))
            errs = validate_kb.validate_kb(kb)
            self.assertTrue(any("hash8 mismatch" in e for e in errs), errs)

    def test_rejects_dangling_ref_and_excluded_reviewer(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            kb = self._make_minimal_kb(td)
            _write_hashed(
                kb / "entries" / "reviewed.d",
                "2026-12-20",
                "dangling-ref",
                _base_entry(
                    canonical_id="counterexample:2026-12-20/dangling",
                    kind="counterexample",
                    status="expert_reviewed",
                    refutes="seed:does-not-exist",
                    independent_review={
                        "reviewer": "bob",
                        "verdict": "approved",
                        "reviewed_at": "2026-12-20T12:05:00Z",
                        "notes": "bad recusal",
                        "excluded_parties": ["bob"],
                    },
                ),
            )
            errs = validate_kb.validate_kb(kb)
            self.assertTrue(any("dangling refutes" in e for e in errs), errs)
            self.assertTrue(any("excluded_parties" in e for e in errs), errs)

    def test_rejects_malformed_depends_on_dotfiles_oversize_and_git_flag_injection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            kb = self._make_minimal_kb(td)
            # Non-string depends_on must produce clean validation error instead of AttributeError.
            _write_hashed(
                kb / "entries" / "auto_data.d",
                "2026-12-20",
                "bad-deps",
                _base_entry(canonical_id="attempt:2026-12-20/bad-deps", depends_on=[123, None]),
            )
            # Hidden dotfile in entries/ must be rejected, not silently skipped.
            (kb / "entries" / "auto_data.d" / ".sneaky.json").write_bytes(b"{}\n")
            # Oversized entry (>256 KiB) must be rejected before loading full bytes.
            big_raw = b"{" + b" " * (validate_kb.MAX_FILE_BYTES + 32) + b"}\n"
            big_h8 = hashlib.sha256(big_raw).hexdigest()[:8]
            (kb / "entries" / "auto_data.d" / f"2026-12-20-{big_h8}-oversized.json").write_bytes(big_raw)

            errs = validate_kb.validate_kb(kb)
            self.assertTrue(any("depends_on must be a list" in e for e in errs), errs)
            self.assertTrue(any("hidden dotfiles are forbidden" in e for e in errs), errs)
            self.assertTrue(any("exceeds limit" in e for e in errs), errs)

        # git_base flag injection must be rejected before invoking git.
        for bad_ref in ("--output=/tmp/pwn", "-p", "main..HEAD", ""):
            g_errs = validate_kb.check_append_only(REPO_ROOT, bad_ref)
            self.assertTrue(any("invalid git_base" in e for e in g_errs), (bad_ref, g_errs))


if __name__ == "__main__":
    unittest.main()
