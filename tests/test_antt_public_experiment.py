"""Integrity checks for the frozen public Issue #55 experiment artifacts."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import unittest

from research.antt_crosscheck import load_manifest, load_receipts, manifest_sha256, summarize


REPO_ROOT = Path(__file__).resolve().parents[1]
EXPERIMENT_ROOT = REPO_ROOT / "research" / "antt_crosscheck"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


class PublicExperimentIntegrityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.manifest = load_manifest(EXPERIMENT_ROOT / "public_20.json")
        cls.source_summary = load_json(
            EXPERIMENT_ROOT / "evidence" / "source_lean_4.36.0" / "summary.json"
        )
        cls.groups = {
            ("prime" if group["sample_group"] == "primitive" else group["sample_group"]): group
            for group in cls.source_summary["groups"]
        }

    def test_frozen_sources_and_source_receipts_match(self) -> None:
        self.assertEqual(len(self.manifest["samples"]), 20)
        self.assertEqual(self.manifest["blind_set_access"], "none")
        self.assertTrue(self.manifest["selection_frozen_before_antt_run"])
        self.assertRegex(manifest_sha256(self.manifest), r"^[0-9a-f]{64}$")
        self.assertEqual(set(self.groups), {"prime", "convolution", "sieve", "conditional", "multi_premise"})

        for sample in self.manifest["samples"]:
            with self.subTest(sample_id=sample["sample_id"]):
                source = sample["source"]
                source_path = REPO_ROOT / source["path"]
                self.assertEqual(sha256(source_path), source["sha256"])
                group = self.groups[sample["category"]]
                self.assertEqual(group["status"], "passed")
                self.assertEqual(group["exit_code"], 0)
                self.assertEqual(group["source_path"], source["path"])
                self.assertEqual(group["source_sha256"], source["sha256"])
                self.assertIn(sample["declaration"], group["declarations"])
                log = EXPERIMENT_ROOT / "evidence" / "source_lean_4.36.0" / f"{self.groups[sample['category']]['sample_group']}.stdout.log"
                self.assertEqual(sha256(log), group["stdout_sha256"])

    def test_every_sample_has_type_and_matching_axiom_receipt(self) -> None:
        for sample in self.manifest["samples"]:
            with self.subTest(sample_id=sample["sample_id"]):
                declaration = re.escape(sample["declaration"])
                log = (
                    EXPERIMENT_ROOT
                    / "evidence"
                    / "source_lean_4.36.0"
                    / f"{self.groups[sample['category']]['sample_group']}.stdout.log"
                ).read_text(encoding="utf-8")
                match = re.search(
                    rf"^{declaration}\s+.*?^'{declaration}'\s+"
                    rf"(?:does not depend on any axioms|depends on axioms:\s*\[(?P<body>.*?)\])",
                    log,
                    re.MULTILINE | re.DOTALL,
                )
                self.assertIsNotNone(match)
                body = match.group("body")
                observed = [] if body is None or not body.strip() else [
                    item.strip() for item in body.split(",")
                ]
                self.assertEqual(observed, sample["expected_axioms"])
                self.assertTrue(sample["type"].strip())

    def test_receipts_and_deterministic_summary_replay(self) -> None:
        receipts = load_receipts(EXPERIMENT_ROOT / "receipts.jsonl", self.manifest)
        replayed = summarize(self.manifest, receipts)
        recorded = load_json(EXPERIMENT_ROOT / "summary.json")
        self.assertEqual(recorded, replayed)
        self.assertEqual(replayed["total"], 20)
        self.assertEqual(replayed["receipts_present"], 20)
        self.assertEqual(replayed["missing_receipts"], 0)
        self.assertEqual(replayed["source_passed"], 20)
        self.assertEqual(replayed["translatable"], 20)
        self.assertEqual(replayed["target_passed"], 20)
        self.assertEqual(replayed["both_kernels_passed"], 20)
        self.assertEqual(replayed["unknown"], 20)
        self.assertEqual(replayed["semantic_evidenced"], 0)
        self.assertEqual(replayed["additional_findings"], 0)
        upstream = EXPERIMENT_ROOT / "evidence" / "upstream"
        for receipt in receipts:
            self.assertEqual(receipt["source_435"]["status"], "passed")
            self.assertEqual(receipt["antt"]["kernel"], "new+proved")
            self.assertNotIn("Prim.Axiom.ac", receipt["antt"]["axioms"])
            statement = receipt["target_statement"]
            self.assertEqual(sha256(upstream / statement["path"]), statement["sha256"])
        for row in replayed["samples"]:
            self.assertNotIn("axiom_mismatch", row["findings"])
            self.assertTrue(row["source_passed"])
            self.assertTrue(row["translatable"])
            self.assertTrue(row["target_passed"])
            self.assertFalse(row["semantic_evidenced"])

    def test_source_only_replay_summary_remains_separate(self) -> None:
        receipts = load_receipts(EXPERIMENT_ROOT / "source_only_receipts.jsonl", self.manifest)
        replayed = summarize(self.manifest, receipts)
        self.assertEqual(load_json(EXPERIMENT_ROOT / "source_only_summary.json"), replayed)
        self.assertEqual(replayed["source_passed"], 20)
        self.assertEqual(replayed["translatable"], 0)
        self.assertEqual(replayed["target_passed"], 0)
        self.assertEqual(replayed["unknown"], 20)

    def test_upstream_evidence_hash_manifest_and_key_outcomes(self) -> None:
        upstream = EXPERIMENT_ROOT / "evidence" / "upstream"
        for name, count in (
            ("SHA256SUMS.txt", 67),
            ("SHA256SUMS_PM20.txt", 224),
            ("SHA256SUMS_PM20_STATEMENTS.txt", 28),
        ):
            lines = (upstream / "logs" / name).read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), count)
            for line in lines:
                digest, rel = line.split("  ", 1)
                self.assertEqual(sha256(upstream / rel), digest, rel)
        metrics = load_json(upstream / "logs" / "summary_metrics.json")
        self.assertEqual(metrics["rattle_commit"], self.manifest["rattle_commit"])
        runs = metrics["runs"]
        self.assertEqual(runs["small_4_35_0_official"]["exit_code"], 0)
        self.assertEqual(runs["new_pos_4_35_0_check_py"]["exit_code"], 0)
        self.assertEqual(runs["run_sh_4_36_0_default_gate"]["exit_code"], 2)
        self.assertEqual(metrics["small_left_out_lines"], 0)

        licenses = EXPERIMENT_ROOT / "licenses"
        license_manifest = load_json(licenses / "license_manifest.json")
        self.assertEqual(len(license_manifest["files"]), 37)
        for record in license_manifest["files"]:
            self.assertEqual(sha256(licenses / record["path"]), record["sha256"], record["path"])
        lines = (licenses / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 38)
        for line in lines:
            digest, rel = line.split("  ", 1)
            self.assertEqual(sha256(licenses / rel), digest, rel)

    def test_controls_match_expected_and_observed_results(self) -> None:
        controls = load_json(EXPERIMENT_ROOT / "controls.json")["controls"]
        observed = load_json(EXPERIMENT_ROOT / "control_results.json")
        run_summary = load_json(EXPERIMENT_ROOT / "evidence" / "controls_lean_4.36.0" / "summary.json")
        runs = {Path(item["source"]).stem: item for item in run_summary["results"]}
        results = {item["control_id"]: item for item in observed["results"]}
        self.assertEqual(len(controls), 4)
        self.assertTrue(observed["antt_receipts_present"])
        self.assertTrue(observed["all_target_expectations_matched"])
        self.assertTrue(observed["target_semantics_all_unknown"])
        self.assertFalse(observed["promotion_allowed"])
        self.assertTrue(observed["all_source_expectations_matched"])
        self.assertEqual(observed["independent_human_review_items"], 0)
        manual_count = sum(
            item["semantic_evidence"] == "manual_review" for item in observed["results"]
        )
        self.assertEqual(observed["agent_manual_review_items"], manual_count)

        for control in controls:
            with self.subTest(control_id=control["control_id"]):
                result = results[control["control_id"]]
                source = REPO_ROOT / control["source"]
                run = runs[source.stem]
                self.assertEqual(sha256(source), run["source_sha256"])
                self.assertTrue(run["control_passed"])
                self.assertEqual(result["source_status"], control["expected_source_status"])
                self.assertEqual(result["semantic_status"], control["expected_semantic_status"])
                self.assertEqual(result["semantic_evidence"], control["semantic_evidence"])
                self.assertEqual(result["target_semantic_status"], "unknown")
                self.assertEqual(result["target_semantic_evidence"], "none")
                if control["expected_source_status"] == "rejected_at_variant":
                    self.assertEqual(result["source_435"], "failed")
                    self.assertEqual(result["translation_status"], "missing")
                    self.assertEqual(result["antt_status"], "missing")
                    self.assertIsNone(result["target_statement"])
                else:
                    self.assertEqual(result["source_435"], "passed")
                    self.assertEqual(result["translation_status"], "translated")
                    self.assertEqual(result["antt_status"], "passed")
                    statement = result["target_statement"]
                    upstream = EXPERIMENT_ROOT / "evidence" / "upstream"
                    self.assertEqual(sha256(upstream / statement["path"]), statement["sha256"])
                self.assertTrue(result["expectation_matched"])
                log = REPO_ROOT / result["stdout_log"]
                self.assertEqual(sha256(log), result["stdout_sha256"])
                self.assertEqual(sha256(log), run["stdout_sha256"])


if __name__ == "__main__":
    unittest.main()
