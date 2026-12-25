"""Unit tests for research.antt_crosscheck (Issue #55 offline AnTT crosscheck adapter)."""

from __future__ import annotations

import ast
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from research.antt_crosscheck import (  # noqa: E402
    ANTT_STATUSES,
    CATEGORIES,
    MANIFEST_SCHEMA,
    RATTLE_COMMIT,
    RECEIPT_SCHEMA,
    SEMANTIC_EVIDENCES,
    SEMANTIC_STATUSES,
    SOURCE_LEAN_STATUSES,
    SUMMARY_SCHEMA,
    TRANSLATION_STATUSES,
    CrosscheckError,
    ManifestError,
    ReceiptError,
    build_receipt,
    canonical_json_bytes,
    load_manifest,
    load_receipts,
    manifest_sha256,
    parse_receipts_jsonl,
    record_receipt,
    strict_json_loads,
    summarize,
    validate_manifest,
    validate_receipt,
    write_receipts,
)

ADAPTER_PATH = REPO_ROOT / "research" / "antt_crosscheck" / "adapter.py"
OPTIONAL_ANTT_PREFIXES = ("research/antt_crosscheck/", "tests/test_antt")


def make_manifest() -> dict:
    samples: list[dict] = []
    types = {
        "prime": "∀ n : ℕ, Nat.Prime n → 2 ≤ n",
        "convolution": "∀ f g : ℕ → ℂ, ∑ k in Finset.range n, f k * g (n - k) = ...",
        "sieve": "∀ n : ℕ, 0 < n → Nat.card {p | p.Prime ∧ p ≤ n} ≤ sieveBound n",
        "conditional": "∀ x : ℝ, x > 0 → ∃ y, y ^ 2 = x",
        "multi_premise": "∀ a b c : ℕ, a ∣ b → b ∣ c → a ∣ c",
    }
    for category in CATEGORIES:
        for i in range(4):
            sample_id = f"{category}-{i}"
            samples.append(
                {
                    "sample_id": sample_id,
                    "category": category,
                    "declaration": f"MathBench.{category}.theorem_{i}",
                    "type": f"{types[category]} -- variant {i}",
                    "definition_dependencies": ["Nat.Prime", f"MathBench.{category}.aux_{i}"],
                    "expected_axioms": ["propext", "Classical.choice", "Quot.sound"] if i % 2 == 0 else [],
                    "source": {
                        "repo": "Example/mathlib4-snippets",
                        "commit": "0123456789abcdef0123456789abcdef01234567",
                        "path": f"MathBench/{category}/{i}.lean",
                        "sha256": hashlib.sha256(f"{category}-{i}-source".encode("utf-8")).hexdigest(),
                        "lean_toolchain": "leanprover/lean4:v4.12.0",
                        "mathlib_rev": "89abcdef0123456789abcdef0123456789abcdef",
                    },
                }
            )
    return {
        "schema": MANIFEST_SCHEMA,
        "experiment_id": "issue-55-antt-crosscheck-v1",
        "rattle_commit": RATTLE_COMMIT,
        "samples": samples,
    }


def make_receipt(
    manifest: dict,
    sample: dict,
    *,
    source_lean: object = "passed",
    translation: object = "translated",
    antt: object = "passed",
    semantic: dict | None = None,
    **stage_extra: dict,
) -> dict:
    digest = manifest_sha256(manifest)
    return build_receipt(
        sample_id=sample["sample_id"],
        manifest_sha256=digest,
        source_sha256=sample["source"]["sha256"],
        source_lean=source_lean,
        translation=translation,
        antt=antt,
        semantic=semantic,
        **stage_extra,
    )


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "research.antt_crosscheck", *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )


class ManifestValidationTests(unittest.TestCase):
    def test_valid_20_samples_and_4_per_category(self) -> None:
        manifest = make_manifest()
        digest = validate_manifest(manifest)
        self.assertEqual(digest, manifest_sha256(manifest))
        self.assertRegex(digest, r"^[0-9a-f]{64}$")
        self.assertEqual(len(manifest["samples"]), 20)
        for category in CATEGORIES:
            count = sum(1 for s in manifest["samples"] if s["category"] == category)
            self.assertEqual(count, 4)

        expected = hashlib.sha256(
            json.dumps(
                manifest,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            ).encode("utf-8")
        ).hexdigest()
        self.assertEqual(digest, expected)

        # Key insertion order and text whitespace must not change canonical hash.
        reordered = json.loads(json.dumps(manifest, sort_keys=False), object_pairs_hook=lambda p: dict(reversed(p)))
        self.assertEqual(validate_manifest(reordered), digest)
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "manifest.json"
            p.write_text(json.dumps(manifest, indent=4, ensure_ascii=False), encoding="utf-8")
            loaded = load_manifest(p)
            self.assertEqual(manifest_sha256(loaded), digest)

    def test_rejects_wrong_sample_or_category_counts_and_duplicates(self) -> None:
        m = make_manifest()

        bad = copy.deepcopy(m)
        bad["samples"] = bad["samples"][:19]
        with self.assertRaises(ManifestError):
            validate_manifest(bad)

        bad = copy.deepcopy(m)
        extra = copy.deepcopy(bad["samples"][0])
        extra["sample_id"] = "extra-1"
        extra["declaration"] = "MathBench.extra.one"
        bad["samples"].append(extra)
        with self.assertRaises(ManifestError):
            validate_manifest(bad)

        # Still 20 samples, but skewed category distribution (5 prime, 3 convolution).
        bad = copy.deepcopy(m)
        bad["samples"][4]["category"] = "prime"
        with self.assertRaises(ManifestError):
            validate_manifest(bad)

        bad = copy.deepcopy(m)
        bad["samples"][1]["sample_id"] = bad["samples"][0]["sample_id"]
        with self.assertRaises(ManifestError):
            validate_manifest(bad)

        bad = copy.deepcopy(m)
        bad["samples"][1]["declaration"] = bad["samples"][0]["declaration"]
        with self.assertRaises(ManifestError):
            validate_manifest(bad)

        bad = copy.deepcopy(m)
        bad["samples"][0]["category"] = "other"
        with self.assertRaises(ManifestError):
            validate_manifest(bad)

        bad = copy.deepcopy(m)
        bad["rattle_commit"] = "0" * 40
        with self.assertRaises(ManifestError):
            validate_manifest(bad)

        bad = copy.deepcopy(m)
        bad["schema"] = "proofmesh/antt-crosscheck-manifest/v2"
        with self.assertRaises(ManifestError):
            validate_manifest(bad)

    def test_rejects_non_posix_relative_paths_and_bad_sha256(self) -> None:
        m = make_manifest()
        bad_paths = [
            "/abs/x.lean",
            "a/b.lean/",
            "../x.lean",
            "a/../b.lean",
            "a/./b.lean",
            "./a.lean",
            "a//b.lean",
            "a\\b.lean",
            "C:/x.lean",
            "",
            "   ",
        ]
        for path in bad_paths:
            bad = copy.deepcopy(m)
            bad["samples"][0]["source"]["path"] = path
            with self.subTest(path=path), self.assertRaises(ManifestError):
                validate_manifest(bad)

        bad_hashes = [
            "A" * 64,
            "a" * 63,
            "a" * 65,
            "g" * 64,
            "a" * 64 + "\n",
            "",
        ]
        for sha in bad_hashes:
            bad = copy.deepcopy(m)
            bad["samples"][0]["source"]["sha256"] = sha
            with self.subTest(sha=sha), self.assertRaises(ManifestError):
                validate_manifest(bad)

        for key in ("repo", "commit", "path", "sha256", "lean_toolchain", "mathlib_rev"):
            bad = copy.deepcopy(m)
            del bad["samples"][0]["source"][key]
            with self.subTest(missing_source_key=key), self.assertRaises(ManifestError):
                validate_manifest(bad)

        for key in ("type", "definition_dependencies", "expected_axioms", "source"):
            bad = copy.deepcopy(m)
            del bad["samples"][0][key]
            with self.subTest(missing_sample_key=key), self.assertRaises(ManifestError):
                validate_manifest(bad)

        bad = copy.deepcopy(m)
        bad["samples"][0]["definition_dependencies"] = "Nat.Prime"
        with self.assertRaises(ManifestError):
            validate_manifest(bad)
        bad = copy.deepcopy(m)
        bad["samples"][0]["expected_axioms"] = ["propext", 123]
        with self.assertRaises(ManifestError):
            validate_manifest(bad)


class StrictJsonTests(unittest.TestCase):
    def test_rejects_duplicate_keys_and_nan_infinity(self) -> None:
        for text in (
            '{"a": 1, "a": 2}',
            '{"outer": {"x": 1, "x": 2}}',
            '{"a": NaN}',
            '{"a": Infinity}',
            '{"a": -Infinity}',
        ):
            with self.subTest(text=text), self.assertRaises(CrosscheckError):
                strict_json_loads(text)

        m = make_manifest()
        digest = manifest_sha256(m)
        with tempfile.TemporaryDirectory() as td:
            mpath = Path(td) / "m.json"
            raw = json.dumps(m)
            # Inject duplicate top-level key into raw JSON text.
            dup_raw = raw[:-1] + ', "experiment_id": "second"}'
            mpath.write_text(dup_raw, encoding="utf-8")
            with self.assertRaises(ManifestError):
                load_manifest(mpath)

            nan_raw = raw.replace('"experiment_id": "issue-55-antt-crosscheck-v1"', '"experiment_id": NaN')
            mpath.write_text(nan_raw, encoding="utf-8")
            with self.assertRaises(ManifestError):
                load_manifest(mpath)

            r = make_receipt(m, m["samples"][0], duration_ms=12)
            rline = json.dumps(r)
            rpath = Path(td) / "r.jsonl"
            dup_line = rline[:-1] + ', "sample_id": "other"}'
            rpath.write_text(dup_line + "\n", encoding="utf-8")
            with self.assertRaises(ReceiptError):
                load_receipts(rpath, m)

            nan_line = rline.replace('"duration_ms": 12', '"duration_ms": NaN')
            self.assertNotEqual(nan_line, rline)
            rpath.write_text(nan_line + "\n", encoding="utf-8")
            with self.assertRaises(ReceiptError):
                load_receipts(rpath, m)

            inf_line = rline.replace('"duration_ms": 12', '"duration_ms": Infinity')
            rpath.write_text(inf_line + "\n", encoding="utf-8")
            with self.assertRaises(ReceiptError):
                summarize(m, str(rpath))

        # In-memory non-finite floats and invalid numbers must also be rejected.
        bad_m = copy.deepcopy(m)
        bad_m["note"] = float("nan")
        with self.assertRaises(ManifestError):
            validate_manifest(bad_m)

        for bad_val in (float("inf"), float("nan"), -1, True, "10"):
            r = make_receipt(m, m["samples"][0])
            r["source_lean"]["duration_ms"] = bad_val
            with self.subTest(bad_val=bad_val), self.assertRaises(ReceiptError):
                validate_receipt(r, m)
        self.assertEqual(len(digest), 64)

        for field, bad_val in (
            ("log_sha256", "A" * 64),
            ("log_sha256", "abc"),
            ("command", [123]),
            ("command", 42),
            ("reason", ""),
            ("exit_code", True),
        ):
            r = make_receipt(m, m["samples"][0])
            r["antt"][field] = bad_val
            with self.subTest(field=field, bad_val=bad_val), self.assertRaises(ReceiptError):
                validate_receipt(r, m)

        # Valid optional stage fields pass.
        ok_r = make_receipt(m, m["samples"][0])
        ok_r["antt"].update({"log_sha256": "a" * 64, "command": ["antt", "check"], "exit_code": 0, "reason": "exit_nonzero"})
        validate_receipt(ok_r, m)


class SummarySemanticsTests(unittest.TestCase):
    def test_missing_receipts_count_unknown_and_denominator_20(self) -> None:
        m = make_manifest()
        for receipts in ([], None):
            summary = summarize(m, receipts)
            self.assertEqual(summary["schema"], SUMMARY_SCHEMA)
            self.assertEqual(summary["total"], 20)
            self.assertEqual(summary["unknown"], 20)
            self.assertEqual(summary["semantic_evidenced"], 0)
            self.assertEqual(summary["semantic_consistent"], 0)
            self.assertEqual(summary["semantic_difference"], 0)
            self.assertEqual(summary["missing_receipts"], 20)
            self.assertEqual(summary["receipts_present"], 0)
            self.assertEqual(summary["source_passed"], 0)
            self.assertEqual(summary["translatable"], 0)
            self.assertEqual(summary["target_passed"], 0)
            self.assertEqual(len(summary["samples"]), 20)
            for row in summary["samples"]:
                self.assertIs(row["receipt_present"], False)
                self.assertEqual(row["semantic_status"], "unknown")
                self.assertEqual(row["semantic_evidence"], "none")
                self.assertEqual(row["source_lean_status"], "missing")
                self.assertEqual(row["translation_status"], "missing")
                self.assertEqual(row["antt_status"], "missing")

        with tempfile.TemporaryDirectory() as td:
            empty = Path(td) / "empty.jsonl"
            empty.write_text("\n  \n", encoding="utf-8")
            summary = summarize(m, empty)
            self.assertEqual(summary["total"], 20)
            self.assertEqual(summary["unknown"], 20)

        # Partial receipts: 2 present (both kernels pass), 18 missing.
        present_ids = {m["samples"][0]["sample_id"], m["samples"][7]["sample_id"]}
        receipts = [
            make_receipt(m, s)
            for s in m["samples"]
            if s["sample_id"] in present_ids
        ]
        summary = summarize(m, receipts)
        self.assertEqual(summary["total"], 20)
        self.assertEqual(summary["receipts_present"], 2)
        self.assertEqual(summary["missing_receipts"], 18)
        self.assertEqual(summary["source_passed"], 2)
        self.assertEqual(summary["target_passed"], 2)
        self.assertEqual(summary["unknown"], 20)
        rows = {r["sample_id"]: r for r in summary["samples"]}
        self.assertEqual(set(rows), {s["sample_id"] for s in m["samples"]})
        for sid in present_ids:
            self.assertIs(rows[sid]["receipt_present"], True)
            self.assertEqual(rows[sid]["source_lean_status"], "passed")
        for sid in set(rows) - present_ids:
            self.assertIs(rows[sid]["receipt_present"], False)
            self.assertEqual(rows[sid]["semantic_status"], "unknown")

    def test_both_kernels_pass_keeps_semantic_unknown(self) -> None:
        m = make_manifest()
        receipts = [make_receipt(m, s) for s in m["samples"]]
        summary = summarize(m, receipts)
        self.assertEqual(summary["source_passed"], 20)
        self.assertEqual(summary["translatable"], 20)
        self.assertEqual(summary["target_passed"], 20)
        self.assertEqual(summary["both_kernels_passed"], 20)
        self.assertEqual(summary["semantic_consistent"], 0)
        self.assertEqual(summary["semantic_evidenced"], 0)
        self.assertEqual(summary["unknown"], 20)
        for row in summary["samples"]:
            self.assertEqual(row["semantic_status"], "unknown")
            self.assertIs(row["semantic_evidenced"], False)

        # Inconclusive formal/manual attempt with status unknown stays unknown.
        receipts[0]["semantic"] = {"status": "unknown", "evidence": "formal_proof"}
        summary2 = summarize(m, receipts)
        self.assertEqual(summary2["semantic_evidenced"], 0)
        self.assertEqual(summary2["unknown"], 20)
        self.assertEqual(summary2["semantic_evidence"]["formal_proof"], 1)

    def test_semantic_evidence_rules_enforced(self) -> None:
        m = make_manifest()
        for status in ("consistent", "difference"):
            with self.assertRaises(ReceiptError):
                make_receipt(m, m["samples"][0], semantic={"status": status, "evidence": "none"})

            # Also rejected if a hand-crafted dict bypasses build_receipt.
            bad = make_receipt(m, m["samples"][0])
            bad["semantic"] = {"status": status, "evidence": "none"}
            with self.assertRaises(ReceiptError):
                validate_receipt(bad, m)
            with self.assertRaises(ReceiptError):
                summarize(m, [bad])

        bad_ev = make_receipt(m, m["samples"][0])
        bad_ev["semantic"] = {"status": "unknown", "evidence": "bogus"}
        with self.assertRaises(ReceiptError):
            validate_receipt(bad_ev, m)

        no_ev = make_receipt(m, m["samples"][0])
        del no_ev["semantic"]["evidence"]
        with self.assertRaises(ReceiptError):
            validate_receipt(no_ev, m)

        receipts = [make_receipt(m, s) for s in m["samples"]]
        for i in range(3):
            receipts[i]["semantic"] = {"status": "consistent", "evidence": "formal_proof"}
        for i in range(3, 5):
            receipts[i]["semantic"] = {"status": "difference", "evidence": "manual_review"}
        # Only supply 5 receipts (the 5 with semantic conclusions); other 15 missing.
        summary = summarize(m, receipts[:5])
        self.assertEqual(summary["total"], 20)
        self.assertEqual(summary["semantic_consistent"], 3)
        self.assertEqual(summary["semantic_difference"], 2)
        self.assertEqual(summary["semantic_evidenced"], 5)
        self.assertEqual(summary["unknown"], 15)
        self.assertEqual(summary["semantic_consistent"] + summary["semantic_difference"] + summary["unknown"], 20)
        self.assertEqual(summary["additional_findings"], 2)
        self.assertEqual(len(summary["additional_finding_sample_ids"]), 2)

    def test_axiom_mismatch_findings(self) -> None:
        m = make_manifest()
        s0 = m["samples"][0]  # expected propext, Classical.choice, Quot.sound
        r_match = make_receipt(m, s0, source_lean={"status": "passed", "axioms": list(reversed(s0["expected_axioms"]))})
        r_mismatch = make_receipt(
            m,
            m["samples"][2],
            source_lean={"status": "passed", "axioms": ["propext", "sorryAx"]},
        )
        r_failed = make_receipt(
            m,
            m["samples"][4],
            source_lean={"status": "failed", "axioms": ["sorryAx"]},
        )
        summary = summarize(m, [r_mismatch, r_match, r_failed])
        rows = {r["sample_id"]: r for r in summary["samples"]}
        self.assertIs(rows[s0["sample_id"]]["axioms_match"], True)
        self.assertNotIn("axiom_mismatch", rows[s0["sample_id"]]["findings"])
        s2_id = m["samples"][2]["sample_id"]
        self.assertIs(rows[s2_id]["axioms_match"], False)
        self.assertIn("axiom_mismatch", rows[s2_id]["findings"])
        s4_id = m["samples"][4]["sample_id"]
        self.assertIsNone(rows[s4_id]["axioms_match"])
        self.assertEqual(rows[s4_id]["findings"], [])
        self.assertEqual(summary["additional_findings"], 1)
        self.assertEqual(summary["additional_findings_total"], 1)

    def test_binding_rejects_wrong_manifest_or_source_sha256(self) -> None:
        m = make_manifest()
        s0, s1 = m["samples"][0], m["samples"][1]

        wrong_manifest = make_receipt(m, s0)
        wrong_manifest["manifest_sha256"] = "0" * 64 if manifest_sha256(m) != "0" * 64 else "1" * 64
        with self.assertRaises(ReceiptError):
            validate_receipt(wrong_manifest, m)
        with self.assertRaises(ReceiptError):
            summarize(m, [wrong_manifest])

        # Schema-only validation allows it (no manifest context), binding rejects it.
        validate_receipt(wrong_manifest)

        wrong_source = make_receipt(m, s0)
        wrong_source["source_sha256"] = s1["source"]["sha256"]
        with self.assertRaises(ReceiptError):
            validate_receipt(wrong_source, m)
        with self.assertRaises(ReceiptError):
            summarize(m, [wrong_source])

        uppercase_sha = make_receipt(m, s0)
        uppercase_sha["source_sha256"] = s0["source"]["sha256"].upper()
        with self.assertRaises(ReceiptError):
            validate_receipt(uppercase_sha, m)

        unknown_sample = make_receipt(m, s0)
        unknown_sample["sample_id"] = "does-not-exist"
        with self.assertRaises(ReceiptError):
            summarize(m, [unknown_sample])

        # Any edit to manifest content changes canonical hash and breaks old bindings.
        tampered = copy.deepcopy(m)
        tampered["experiment_id"] = "issue-55-antt-crosscheck-tampered"
        good = make_receipt(m, s0)
        self.assertNotEqual(manifest_sha256(tampered), manifest_sha256(m))
        with self.assertRaises(ReceiptError):
            summarize(tampered, [good])

        tampered_extra = copy.deepcopy(m)
        tampered_extra["operator_note"] = "extra field changes canonical digest"
        self.assertNotEqual(manifest_sha256(tampered_extra), manifest_sha256(m))

        with tempfile.TemporaryDirectory() as td:
            rpath = Path(td) / "r.jsonl"
            rpath.write_text(json.dumps(wrong_source) + "\n", encoding="utf-8")
            with self.assertRaises(ReceiptError):
                load_receipts(rpath, m)

    def test_duplicate_and_conflicting_receipts_rejected(self) -> None:
        m = make_manifest()
        s0, s1 = m["samples"][0], m["samples"][1]
        r0 = make_receipt(m, s0)
        r0_conflict = make_receipt(m, s0, antt="failed")

        with self.assertRaises(ReceiptError):
            summarize(m, [r0, r0])
        with self.assertRaises(ReceiptError):
            summarize(m, [r0, r0_conflict])

        with tempfile.TemporaryDirectory() as td:
            rpath = Path(td) / "dup.jsonl"
            rpath.write_text(json.dumps(r0) + "\n" + json.dumps(r0) + "\n", encoding="utf-8")
            with self.assertRaises(ReceiptError):
                load_receipts(rpath, m)
            with self.assertRaises(ReceiptError):
                load_receipts(rpath)
            with self.assertRaises(ReceiptError):
                summarize(m, rpath)

            rpath.write_text(json.dumps(r0) + "\n" + json.dumps(r0_conflict) + "\n", encoding="utf-8")
            with self.assertRaises(ReceiptError):
                load_receipts(rpath, m)

            out = Path(td) / "out.jsonl"
            write_receipts(out, [r0, make_receipt(m, s1)], m)
            before = out.read_bytes()
            with self.assertRaises(ReceiptError):
                write_receipts(out, [r0, r0], m)
            self.assertEqual(out.read_bytes(), before)

            # record_receipt allows incremental recording of distinct samples, rejects repeats.
            rec_path = Path(td) / "rec.jsonl"
            record_receipt(rec_path, r0, m)
            snapshot = rec_path.read_bytes()
            with self.assertRaises(ReceiptError):
                record_receipt(rec_path, r0, m)
            with self.assertRaises(ReceiptError):
                record_receipt(rec_path, r0_conflict, m)
            self.assertEqual(rec_path.read_bytes(), snapshot)
            record_receipt(rec_path, make_receipt(m, s1), m)
            self.assertEqual(len(load_receipts(rec_path, m)), 2)

    def test_unsupported_failed_timeout_tool_missing_distinguished(self) -> None:
        m = make_manifest()
        receipts = []
        # 10 translated (of which 6 antt passed, 2 antt unsupported, 2 antt failed),
        # 4 translation unsupported, 3 translation failed, 2 translation timeout, 1 translation missing(tool_missing).
        for i, s in enumerate(m["samples"]):
            if i < 6:
                r = make_receipt(m, s, source_lean="passed", translation="translated", antt="passed")
            elif i < 8:
                r = make_receipt(m, s, source_lean="passed", translation="translated", antt="unsupported")
            elif i < 10:
                r = make_receipt(m, s, source_lean="passed", translation="translated", antt="failed")
            elif i < 14:
                r = make_receipt(m, s, source_lean="passed", translation="unsupported", antt="missing")
            elif i < 17:
                r = make_receipt(m, s, source_lean="failed", translation="failed", antt="missing")
            elif i < 19:
                r = make_receipt(
                    m,
                    s,
                    source_lean="timeout",
                    translation={"status": "timeout", "reason": "timeout"},
                    antt="missing",
                )
            else:
                r = make_receipt(
                    m,
                    s,
                    source_lean={"status": "missing", "reason": "tool_missing"},
                    translation={"status": "missing", "reason": "tool_missing"},
                    antt={"status": "missing", "reason": "not_run"},
                )
            receipts.append(r)

        summary = summarize(m, receipts)
        self.assertEqual(summary["total"], 20)
        self.assertEqual(summary["receipts_present"], 20)
        self.assertEqual(summary["missing_receipts"], 0)
        self.assertEqual(summary["source_passed"], 14)
        self.assertEqual(summary["translatable"], 10)
        self.assertEqual(summary["target_passed"], 6)
        self.assertEqual(summary["both_kernels_passed"], 6)
        # Nothing semantic is known; even 6 target passes do not give semantic consistency.
        self.assertEqual(summary["semantic_evidenced"], 0)
        self.assertEqual(summary["unknown"], 20)

        self.assertEqual(
            summary["translation_statuses"],
            {"translated": 10, "unsupported": 4, "failed": 3, "missing": 1, "timeout": 2},
        )
        self.assertEqual(
            summary["antt_statuses"],
            {"passed": 6, "failed": 2, "missing": 10, "timeout": 0, "unsupported": 2},
        )
        self.assertEqual(summary["source_lean_statuses"]["timeout"], 2)
        self.assertEqual(summary["source_lean_statuses"]["missing"], 1)
        self.assertEqual(summary["source_lean_statuses"]["failed"], 3)
        self.assertEqual(summary["tool_missing"], {"source_lean": 1, "translation": 1, "antt": 0})

        rows = {row["sample_id"]: row for row in summary["samples"]}
        self.assertEqual(len(rows), 20)
        unsupported_sample = m["samples"][11]["sample_id"]
        self.assertEqual(rows[unsupported_sample]["translation_status"], "unsupported")
        self.assertIs(rows[unsupported_sample]["translatable"], False)
        self.assertIs(rows[unsupported_sample]["receipt_present"], True)
        last_id = m["samples"][19]["sample_id"]
        self.assertEqual(rows[last_id]["reasons"]["source_lean"], "tool_missing")
        timeout_id = m["samples"][18]["sample_id"]
        self.assertEqual(rows[timeout_id]["source_lean_status"], "timeout")
        self.assertNotEqual(rows[timeout_id]["source_lean_status"], rows[last_id]["source_lean_status"])
        self.assertEqual(sum(summary["source_lean_statuses"].values()), 20)
        self.assertEqual(sum(summary["translation_statuses"].values()), 20)
        self.assertEqual(sum(summary["antt_statuses"].values()), 20)
        self.assertEqual(set(SOURCE_LEAN_STATUSES), set(summary["source_lean_statuses"]))
        self.assertEqual(set(TRANSLATION_STATUSES), set(summary["translation_statuses"]))
        self.assertEqual(set(ANTT_STATUSES), set(summary["antt_statuses"]))
        self.assertEqual(set(SEMANTIC_STATUSES), set(summary["semantic_statuses"]))
        self.assertEqual(set(SEMANTIC_EVIDENCES), set(summary["semantic_evidence"]))

    def test_summarize_ignores_nondeterministic_fields_and_order(self) -> None:
        m = make_manifest()
        receipts = []
        for i, s in enumerate(m["samples"]):
            sem = {"status": "consistent", "evidence": "formal_proof"} if i == 0 else {"status": "unknown", "evidence": "none"}
            r = make_receipt(
                m,
                s,
                source_lean={"status": "passed", "duration_ms": 10 + i, "max_rss_kb": 1000 + i},
                translation={"status": "translated", "duration_ms": 20 + i},
                antt={"status": "passed", "duration_ms": 30 + i},
                semantic=sem,
                command=["lake", "env", "lean", s["source"]["path"]],
                log_sha256="a" * 64,
            )
            r["notes"] = f"first run {i}"
            receipts.append(r)

        perturbed = copy.deepcopy(receipts)
        for i, r in enumerate(perturbed):
            r["source_lean"]["duration_ms"] = 999999 + i * 777
            r["source_lean"]["max_rss_kb"] = 555555 + i
            r["translation"]["duration_ms"] = 123456.5
            r["command"] = ["lake", "env", "lean", "/tmp/random-dir-xyz/Main.lean"]
            r["log_sha256"] = "b" * 64
            r["notes"] = f"second run with different wall time {i}"
        perturbed.reverse()

        s1 = summarize(m, receipts)
        s2 = summarize(m, perturbed)
        self.assertEqual(s1, s2)
        by_id = {r["sample_id"]: r for r in receipts}
        self.assertEqual(summarize(m, by_id), s1)
        self.assertEqual(canonical_json_bytes(s1), canonical_json_bytes(s2))
        serialized = canonical_json_bytes(s1).decode("utf-8")
        for forbidden in ("duration_ms", "max_rss_kb", "log_sha256", "second run", "random-dir-xyz"):
            self.assertNotIn(forbidden, serialized)


class CliTests(unittest.TestCase):
    def test_cli_validate_and_summarize_replay_and_atomicity(self) -> None:
        m = make_manifest()
        receipts = []
        for i, s in enumerate(m["samples"]):
            sem = {"status": "difference", "evidence": "formal_proof"} if i == 3 else {"status": "unknown", "evidence": "none"}
            receipts.append(
                make_receipt(
                    m,
                    s,
                    source_lean={"status": "passed", "duration_ms": 5},
                    translation="translated",
                    antt="passed",
                    semantic=sem,
                )
            )

        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            mpath = tdir / "manifest.json"
            mpath.write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
            rpath = tdir / "receipts.jsonl"
            rpath.write_text("\n".join(json.dumps(r) for r in receipts) + "\n", encoding="utf-8")

            vproc = run_cli("validate", "--manifest", str(mpath))
            self.assertEqual(vproc.returncode, 0, vproc.stderr)
            vjson = json.loads(vproc.stdout)
            self.assertIs(vjson["ok"], True)
            self.assertEqual(vjson["samples"], 20)
            self.assertEqual(vjson["manifest_sha256"], manifest_sha256(m))

            out1 = tdir / "nested" / "summary1.json"
            p1 = run_cli("summarize", "--manifest", str(mpath), "--receipts", str(rpath), "--out", str(out1))
            self.assertEqual(p1.returncode, 0, p1.stderr)
            self.assertTrue(out1.is_file())
            self.assertEqual(json.loads(p1.stdout), json.loads(out1.read_text(encoding="utf-8")))
            self.assertEqual(json.loads(out1.read_text(encoding="utf-8")), summarize(m, receipts))

            # Replay with reversed line order and wildly different timing values -> byte-identical output.
            perturbed_path = tdir / "receipts2.jsonl"
            lines = []
            for r in reversed(receipts):
                r2 = copy.deepcopy(r)
                r2["source_lean"]["duration_ms"] = 888888
                r2["max_rss_kb"] = 424242  # extra top-level metadata ignored by summary
                lines.append(json.dumps(r2, indent=None))
            perturbed_path.write_text("\n".join(lines) + "\n\n", encoding="utf-8")
            out2 = tdir / "summary2.json"
            p2 = run_cli("summarize", "--manifest", str(mpath), "--receipts", str(perturbed_path), "--out", str(out2))
            self.assertEqual(p2.returncode, 0, p2.stderr)
            self.assertEqual(out1.read_bytes(), out2.read_bytes())
            self.assertEqual(p1.stdout.encode("utf-8"), out2.read_bytes())

            # Atomic write on failure: existing out file is untouched and no temp files leak.
            protected = tdir / "protected.json"
            protected.write_bytes(b"SENTINEL")
            bad_receipts = copy.deepcopy(receipts)
            bad_receipts[0]["source_sha256"] = m["samples"][1]["source"]["sha256"]
            bad_rpath = tdir / "bad.jsonl"
            bad_rpath.write_text("\n".join(json.dumps(r) for r in bad_receipts) + "\n", encoding="utf-8")
            pbad = run_cli("summarize", "--manifest", str(mpath), "--receipts", str(bad_rpath), "--out", str(protected))
            self.assertNotEqual(pbad.returncode, 0)
            self.assertEqual(protected.read_bytes(), b"SENTINEL")
            self.assertEqual(list(tdir.glob(".protected.json.*.tmp")), [])

            # Duplicate receipt via CLI also fails cleanly.
            dup_rpath = tdir / "dup.jsonl"
            dup_rpath.write_text(json.dumps(receipts[0]) + "\n" + json.dumps(receipts[0]) + "\n", encoding="utf-8")
            pdup = run_cli("summarize", "--manifest", str(mpath), "--receipts", str(dup_rpath), "--out", str(protected))
            self.assertNotEqual(pdup.returncode, 0)
            self.assertEqual(protected.read_bytes(), b"SENTINEL")

            # Invalid manifest via CLI fails non-zero.
            bad_m = copy.deepcopy(m)
            bad_m["samples"][0]["source"]["path"] = "../escape.lean"
            bad_mpath = tdir / "bad_m.json"
            bad_mpath.write_text(json.dumps(bad_m), encoding="utf-8")
            pvm = run_cli("validate", "--manifest", str(bad_mpath))
            self.assertNotEqual(pvm.returncode, 0)
            self.assertTrue(pvm.stderr.strip())


class IsolationAndDependencyTests(unittest.TestCase):
    def test_adapter_uses_only_stdlib_and_never_executes_or_networks(self) -> None:
        tree = ast.parse(ADAPTER_PATH.read_text(encoding="utf-8"))
        imported_roots: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported_roots.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                if node.module and node.level == 0:
                    imported_roots.add(node.module.split(".")[0])
        self.assertTrue(imported_roots.issubset(sys.stdlib_module_names), f"non-stdlib imports: {imported_roots}")
        for forbidden in ("subprocess", "socket", "urllib", "http", "ftplib", "telnetlib", "multiprocessing"):
            self.assertNotIn(forbidden, imported_roots)

    def test_not_imported_by_any_existing_tracked_module(self) -> None:
        # Fixture and documentation paths legitimately mention the package; only
        # Python source can create a runtime dependency on it.
        proc = subprocess.run(
            ["git", "grep", "-l", "antt_crosscheck", "--", "*.py"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        self.assertIn(proc.returncode, (0, 1), proc.stderr)
        matched = {line.strip() for line in proc.stdout.splitlines() if line.strip()}
        unexpected = {path for path in matched if not path.startswith(OPTIONAL_ANTT_PREFIXES)}
        self.assertEqual(unexpected, set(), f"adapter referenced by a main module: {unexpected}")


if __name__ == "__main__":
    unittest.main()
