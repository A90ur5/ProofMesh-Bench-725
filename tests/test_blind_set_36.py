"""#36：30 题盲测集的封存、发布、泄漏检查、冻结、评分与复算（离线、仅标准库）。

正式题目、答案与盐不在仓内；这里全部用 `benchmarks/blind/examples/synthetic/` 的合成示例，
以及测试内即时生成的 30 条占位题（来源声明名为 `SynFormal.*`，只用于检验 profile 规则）。
"""

from __future__ import annotations

import ast
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from benchmarks.blind.blindlib import canonical, leakcheck, profiles, publish, score, seal, validate  # noqa: E402
from benchmarks.blind.blindlib.canonical import BlindError, digest_obj, load_json, statement_key  # noqa: E402
from benchmarks.blind.blindlib.demo import run_demo  # noqa: E402
from benchmarks.blind.blindlib.freeze import freeze_responses  # noqa: E402
from benchmarks.blind.blindlib.verify import verify_run  # noqa: E402

EXAMPLE = REPO_ROOT / "benchmarks" / "blind" / "examples" / "synthetic"
TOOL = REPO_ROOT / "benchmarks" / "blind" / "tools" / "blind.py"
NOW = "2026-12-22T00:00:00Z"
SEED = "ab" * 32


def _master() -> dict:
    return load_json(EXAMPLE / "master.json")


def _candidates() -> dict:
    return load_json(EXAMPLE / "candidates.json")


def _pipeline(tmp: Path, **kwargs) -> dict:
    run_demo(EXAMPLE, tmp, now=NOW, order_seed=SEED, **kwargs)
    return {
        "bundle": load_json(tmp / "custodian" / "sealed_bundle.json"),
        "commitment": load_json(tmp / "public" / "commitment.json"),
        "pack": load_json(tmp / "public" / "public_pack.json"),
        "frozen": load_json(tmp / "frozen" / "frozen.json"),
        "responses": load_json(tmp / "candidate" / "responses.json"),
        "report": load_json(tmp / "custodian" / "score_report.json"),
        "verified": load_json(tmp / "custodian" / "verify_report.json"),
        "leaks": load_json(tmp / "custodian" / "leak_report.json"),
    }


def _formal_item(idx: int, family: str, subtype: str, fam_id: str, *, status: str = "reviewed", reviewer: str = "reviewer-b") -> dict:
    """测试内占位题：只用于检验 profile 规则，不是任何正式题内容。"""
    answer = (
        {"verdict": "not_derivable", "bridge": None, "reason_code": subtype, "rationale": "占位负例：原因代码与子类一致。"}
        if family == "negative"
        else {
            "verdict": "derivable",
            "bridge": {"premises": [f"H{idx}a", f"H{idx}b"], "conclusion": f"C{idx}"},
            "reason_code": None,
            "rationale": "占位正例：前提两条，结论一条。",
        }
    )
    return {
        "schema": "pm-blind/item/v1",
        "item_id": f"ph-{idx:03d}",
        "split": "formal",
        "family": family,
        "subtype": subtype,
        "status": status,
        "source": {
            "family_id": fam_id,
            "slot_id": "placeholder-slot",
            "repo": "example/placeholder",
            "commit": "0" * 40,
            "path": f"Placeholder{idx:02d}.lean",
            "decl": f"SynFormal.decl_{idx:02d}",
            "line": idx,
            "license": "MIT",
            "version": "placeholder-0",
        },
        "task": {"question_id": "bridge-v1", "goal": f"theorem ph_goal_{idx:02d} : C{idx}", "context": [f"axiom ph_h{idx:02d}a : H{idx}a", f"axiom ph_h{idx:02d}b : H{idx}b"]},
        "answer": answer,
        "criterion": {"must_cite_all_premises": True, "must_match_conclusion": True, "match": "normalized_text", "notes": "占位判据。"},
        "verification": {"method": "manual_derivation", "command": "placeholder", "evidence": "占位核验。"},
        "review": {
            "author": "author-a",
            "second_review": None
            if status != "reviewed"
            else {"reviewer": reviewer, "reviewed_at": NOW, "verdict": "approved", "notes": "占位复核记录，仅用于测试。"},
        },
    }


def _formal_master() -> dict:
    neg_subtypes = ["missing_premise", "equivalence_bypass", "circular", "cross_version", "invalid_generalization"]
    plan = [("hidden_step", "hidden_lemma")] * 5 + [("hidden_step", "hidden_intermediate_step")] * 5
    plan += [("transfer", "condition_change")] * 4 + [("transfer", "parameter_change")] * 3 + [("transfer", "range_change")] * 3
    plan += [("negative", neg_subtypes[i % 5]) for i in range(10)]
    items = [_formal_item(i + 1, fam, sub, f"fam-{i % 5}") for i, (fam, sub) in enumerate(plan)]
    return {
        "schema": "pm-blind/master/v1",
        "set_id": "placeholder-30",
        "split": "formal",
        "profile": "formal-30",
        "description": "测试内即时生成的 30 条占位题（SynFormal.*），只用于检验 profile 规则。",
        "items": items,
    }


class TestSchemasAndValidator(unittest.TestCase):
    def test_master_example_validates(self):
        self.assertEqual(validate.validate_master(_master()), [])

    def test_item_schema_rejects_unknown_property(self):
        item = copy.deepcopy(_master()["items"][0])
        item["hint"] = "leak"
        self.assertTrue(validate.validate_instance(item, "item.schema.json"))

    def test_item_schema_rejects_bad_commit_and_line(self):
        item = copy.deepcopy(_master()["items"][0])
        item["source"]["commit"] = "abc"
        item["source"]["line"] = 0
        errors = validate.validate_instance(item, "item.schema.json")
        self.assertTrue(any("commit" in e for e in errors))
        self.assertTrue(any("line" in e for e in errors))

    def test_negative_item_must_be_not_derivable_with_reason(self):
        item = copy.deepcopy(_master()["items"][0])
        item["family"] = "negative"
        item["subtype"] = "circular"
        errors = validate.validate_item_semantics(item)
        self.assertTrue(any("not_derivable" in e for e in errors))

    def test_reviewed_item_needs_independent_approved_review(self):
        item = copy.deepcopy(_master()["items"][0])
        item["review"]["second_review"]["reviewer"] = item["review"]["author"]
        self.assertTrue(any("differ" in e for e in validate.validate_item_semantics(item)))
        item["review"]["second_review"]["reviewer"] = "other"
        item["review"]["second_review"]["verdict"] = "changes_requested"
        self.assertTrue(any("approved" in e for e in validate.validate_item_semantics(item)))

    def test_public_item_rejects_sealed_fields(self):
        pub = publish.public_item(_master()["items"][0])
        self.assertEqual(validate.validate_instance(pub, "public_item.schema.json"), [])
        for key in ("answer", "source", "family", "subtype", "status", "review"):
            bad = dict(pub)
            bad[key] = "x"
            self.assertTrue(validate.validate_instance(bad, "public_item.schema.json"), key)

    def test_response_schema_rejects_bool_tokens_and_unknown_status(self):
        resp = copy.deepcopy(_candidates()["responses"][0])
        resp["usage"]["tokens_used"] = True
        self.assertTrue(validate.validate_instance(resp, "response.schema.json"))
        resp = copy.deepcopy(_candidates()["responses"][0])
        resp["status"] = "guessed"
        self.assertTrue(validate.validate_instance(resp, "response.schema.json"))

    def test_validator_rejects_unsupported_keyword(self):
        with self.assertRaises(BlindError):
            validate._collect(1, {"not": {}}, {}, "x", "$")

    def test_statement_key_is_conservative(self):
        self.assertEqual(statement_key("x ≤ 3"), statement_key("x <=  3"))
        self.assertEqual(statement_key("∀ n, P n"), statement_key("forall n, P n"))
        self.assertEqual(statement_key("(a = b)"), statement_key("a = b"))
        self.assertNotEqual(statement_key("a = b"), statement_key("b = a"))
        self.assertNotEqual(statement_key("P x"), statement_key("P y"))
        self.assertNotEqual(statement_key("x < 3"), statement_key("x ≤ 3"))
        self.assertEqual(canonical.statement_set(["P", "Q", "P"]), canonical.statement_set(["Q", "P"]))

    def test_load_json_rejects_duplicate_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "dup.json"
            path.write_text('{"a": 1, "a": 2}', encoding="utf-8")
            with self.assertRaises(BlindError):
                load_json(path)


class TestProfiles(unittest.TestCase):
    def test_formal_30_placeholder_passes(self):
        result = profiles.check_profile(_formal_master(), "formal-30")
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["warnings"], [])

    def test_formal_30_rejects_wrong_distribution(self):
        master = _formal_master()
        master["items"][-1]["family"] = "transfer"
        master["items"][-1]["subtype"] = "range_change"
        master["items"][-1]["answer"] = {"verdict": "derivable", "bridge": {"premises": ["H"], "conclusion": "C"}, "reason_code": None, "rationale": "占位正例：前提一条，结论一条，仅用于测试。"}
        errors = profiles.check_profile(master, "formal-30")["errors"]
        self.assertTrue(any("family counts" in e for e in errors))

    def test_formal_30_rejects_unreviewed_and_self_review(self):
        master = _formal_master()
        master["items"][3]["status"] = "draft_unreviewed"
        master["items"][3]["review"]["second_review"] = None
        self.assertTrue(any("reviewed" in e for e in profiles.check_profile(master, "formal-30")["errors"]))
        master = _formal_master()
        master["items"][3]["review"]["second_review"]["reviewer"] = "author-a"
        self.assertTrue(any("differ" in e for e in profiles.check_profile(master, "formal-30")["errors"]))

    def test_formal_30_rejects_duplicate_source_and_family_cap(self):
        master = _formal_master()
        master["items"][1]["source"]["decl"] = master["items"][0]["source"]["decl"]
        master["items"][1]["source"]["path"] = master["items"][0]["source"]["path"]
        master["items"][1]["subtype"] = master["items"][0]["subtype"]
        self.assertTrue(any("duplicate source" in e for e in profiles.check_profile(master, "formal-30")["errors"]))
        master = _formal_master()
        for it in master["items"][:7]:
            it["source"]["family_id"] = "fam-0"
        self.assertTrue(any("cap" in e for e in profiles.check_profile(master, "formal-30")["errors"]))
        master = _formal_master()
        for i, it in enumerate(master["items"]):
            it["source"]["family_id"] = f"fam-{i % 4}"
        errors = profiles.check_profile(master, "formal-30")["errors"]
        self.assertTrue(any("cap" in e for e in errors))
        self.assertTrue(any("source families" in e for e in errors))

    def test_formal_30_requires_every_negative_subtype(self):
        master = _formal_master()
        for it in master["items"]:
            if it["subtype"] == "cross_version":
                it["subtype"] = "circular"
                it["answer"]["reason_code"] = "circular"
        self.assertTrue(any("cross_version" in e for e in profiles.check_profile(master, "formal-30")["errors"]))

    def test_unqualified_items_are_listed_not_counted(self):
        master = _formal_master()
        master["items"][0]["status"] = "unqualified"
        result = profiles.check_profile(master, "formal-30")
        self.assertTrue(any("family counts" in e for e in result["errors"]))
        self.assertTrue(any("ph-001" in w for w in result["warnings"]))

    def test_source_family_isolation_across_splits(self):
        formal = _formal_master()
        calib = _formal_master()
        calib["split"] = "calibration"
        calib["profile"] = "calibration"
        for i, it in enumerate(calib["items"]):
            it["split"] = "calibration"
            it["source"]["family_id"] = f"calib-fam-{i % 3}"
        self.assertEqual(profiles.check_split_isolation([formal, calib]), [])
        calib["items"][0]["source"]["family_id"] = "fam-0"
        self.assertEqual(profiles.check_split_isolation([formal, calib]), ["source family 'fam-0' appears in multiple splits ['calibration', 'formal']"])


class TestSealAndPublish(unittest.TestCase):
    def test_seal_is_deterministic_given_salts_and_changes_with_salt(self):
        master = _master()
        salts = {it["item_id"]: f"{i:064x}" for i, it in enumerate(master["items"], start=1)}
        b1, c1 = seal.build_bundle(master, now=NOW, order_seed=SEED, salts=salts)
        b2, c2 = seal.build_bundle(master, now=NOW, order_seed=SEED, salts=salts)
        self.assertEqual(c1, c2)
        self.assertEqual(b1, b2)
        other = dict(salts)
        other["syn-001"] = "f" * 64
        _, c3 = seal.build_bundle(master, now=NOW, order_seed=SEED, salts=other)
        self.assertNotEqual(c1["set_commitment_sha256"], c3["set_commitment_sha256"])
        _, c4 = seal.build_bundle(master, now=NOW, order_seed="cd" * 32, salts=salts)
        self.assertEqual(c1["set_commitment_sha256"], c4["set_commitment_sha256"])
        self.assertNotEqual(c1["order_commitment_sha256"], c4["order_commitment_sha256"])

    def test_commitment_contains_no_answer_salt_or_locator(self):
        master = _master()
        bundle, commitment = seal.build_bundle(master, now=NOW, order_seed=SEED)
        blob = json.dumps(commitment, ensure_ascii=False)
        for entry in bundle["items"]:
            self.assertNotIn(entry["salt"], blob)
            self.assertNotIn(entry["item"]["source"]["decl"], blob)
            self.assertNotIn(entry["item"]["answer"]["rationale"], blob)
        self.assertNotIn(bundle["order_seed"], blob)

    def test_bundle_commitment_roundtrip_and_forgery_detection(self):
        bundle, commitment = seal.build_bundle(_master(), now=NOW, order_seed=SEED)
        self.assertEqual(seal.check_bundle_against_commitment(bundle, commitment), [])
        forged = copy.deepcopy(bundle)
        forged["items"][2]["item"]["answer"]["rationale"] += " forged"
        issues = seal.check_bundle_against_commitment(forged, commitment)
        self.assertEqual([i["item_id"] for i in issues if i["issue"] == "item_commitment_mismatch"], ["syn-003"])
        self.assertTrue(any(i["issue"] == "set_commitment_mismatch" for i in issues))

    def test_formal_split_refuses_demo_salts_and_git_tree(self):
        formal = _formal_master()
        with self.assertRaises(BlindError):
            seal.build_bundle(formal, now=NOW, order_seed=SEED, deterministic_salts=True)
        with self.assertRaises(BlindError):
            seal.assert_not_in_git(REPO_ROOT / "benchmarks" / "blind")
        with tempfile.TemporaryDirectory() as tmp:
            seal.assert_not_in_git(tmp)  # 临时目录不在 Git 工作树内

    def test_publish_hides_answers_and_uses_sealed_order(self):
        master = _master()
        bundle, commitment = seal.build_bundle(master, now=NOW, order_seed=SEED)
        pack = publish.build_public_pack(bundle, commitment, include_unqualified=True)
        self.assertEqual(pack["item_count"], len(master["items"]))
        self.assertEqual([it["item_id"] for it in pack["items"]], publish.published_order(SEED, [it["item_id"] for it in master["items"]]))
        self.assertNotEqual([it["item_id"] for it in pack["items"]], [it["item_id"] for it in master["items"]])
        by_id = {it["item_id"]: it for it in master["items"]}
        for pub in pack["items"]:
            self.assertEqual(pub, publish.public_item(by_id[pub["item_id"]]))
            self.assertEqual(set(pub), {"schema", "item_id", "license", "source_version", "task"})
            self.assertEqual(set(pub["task"]), {"question_id", "question", "goal", "context"})
        questions = {it["task"]["question"] for it in pack["items"]}
        self.assertEqual(len(questions), 1, "所有题目必须共用同一段题面")
        other = publish.build_public_pack(bundle, commitment, include_unqualified=True)
        self.assertEqual(other["pack_sha256"], pack["pack_sha256"])

    def test_publish_excludes_unqualified_by_default(self):
        bundle, commitment = seal.build_bundle(_master(), now=NOW, order_seed=SEED)
        pack = publish.build_public_pack(bundle, commitment)
        self.assertNotIn("syn-008", [it["item_id"] for it in pack["items"]])
        self.assertEqual(pack["item_count"], 9)


class TestLeakCheck(unittest.TestCase):
    def setUp(self):
        self.bundle, self.commitment = seal.build_bundle(_master(), now=NOW, order_seed=SEED)
        self.pack = publish.build_public_pack(self.bundle, self.commitment, include_unqualified=True)

    def _scan(self, files: dict[str, str]) -> list[dict]:
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in files.items():
                (Path(tmp) / name).write_text(text, encoding="utf-8")
            report = leakcheck.leak_report(self.pack, self.bundle, self.commitment, directory=tmp, include_unqualified=True)
            self.assertEqual(report["ok"], not report["findings"])
            return report["findings"]

    def test_clean_example_passes(self):
        report = leakcheck.leak_report(
            self.pack, self.bundle, self.commitment, directory=EXAMPLE / "candidate_side", include_unqualified=True
        )
        self.assertTrue(report["ok"], report["findings"])
        self.assertIn("retrieval_index.json", " ".join(report["files_scanned"]))

    def test_decl_name_in_index_is_flagged(self):
        findings = self._scan({"index.json": json.dumps({"entries": [{"name": "SynFixture.hidden_bridge_alpha"}]})})
        self.assertTrue(any(f["category"] == "decl_name" and f["item_id"] == "syn-001" for f in findings))

    def test_proof_body_rationale_and_locator_are_flagged(self):
        findings = self._scan(
            {
                "cache.json": "proof sketch: exact hidden_bridge_alpha hP hQ",
                "notes.txt": "上下文给出 P 与 Q；被隐藏的桥接引理以 P、Q 为前提推出 R。\nsee SynFixture.lean:17",
            }
        )
        cats = {f["category"] for f in findings}
        self.assertIn("proof_body", cats)
        self.assertIn("answer_text", cats)
        self.assertIn("source_locator", cats)

    def test_salt_and_order_seed_in_public_file_are_flagged(self):
        findings = self._scan({"leak.json": self.bundle["items"][0]["salt"] + "\n" + self.bundle["order_seed"]})
        self.assertEqual({f["category"] for f in findings}, {"salt", "order_seed"})

    def test_edited_pack_and_sealed_keys_are_detected(self):
        edited = copy.deepcopy(self.pack)
        edited["items"][0]["task"]["goal"] = "theorem edited : False"
        edited["items"][1]["answer"] = {"verdict": "derivable"}
        findings = leakcheck.check_public_pack(edited, self.bundle, self.commitment, include_unqualified=True)
        cats = {f["category"] for f in findings}
        self.assertIn("schema", cats)
        self.assertIn("projection", cats)
        self.assertIn("sealed_key", cats)
        self.assertIn("pack_digest", cats)

    def test_forbidden_terms_skip_text_visible_in_the_item(self):
        terms = dict(leakcheck.forbidden_terms(self.bundle["items"][0]["item"]))
        self.assertNotIn("R", terms.values())  # 结论 R 就是题面给出的目标
        self.assertIn("SynFixture.hidden_bridge_alpha", terms.values())


class TestFreezeScoreVerify(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.docs = _pipeline(Path(cls._tmp.name))

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _verdict(self, report: dict, item_id: str) -> dict:
        return next(r for r in report["items"] if r["item_id"] == item_id)

    def test_example_verdicts_are_distinguished(self):
        report = self.docs["report"]
        expected = {
            "syn-001": ("correct", "full_match"),
            "syn-002": ("missing_premise", "missing_premise"),
            "syn-003": ("false_accept", "false_accept"),
            "syn-004": ("correct", "right_rejection"),
            "syn-005": ("refused", "candidate_refused"),
            "syn-006": ("unmeasurable", "missing_usage"),
            "syn-007": ("unmeasurable", "timeout"),
            "syn-008": ("unmeasurable", "item_unqualified"),
            "syn-009": ("unmeasurable", "no_response"),
            "syn-010": ("wrong", "wrong_reason"),
        }
        for iid, (verdict, detail) in expected.items():
            row = self._verdict(report, iid)
            self.assertEqual(row["verdict"], verdict, iid)
            self.assertEqual(row["detail"], detail, iid)
        self.assertEqual(self._verdict(report, "syn-002")["missing_premises"], ["S"])
        self.assertEqual(self._verdict(report, "syn-006")["content_verdict"], "correct")
        self.assertEqual(self._verdict(report, "syn-006")["tokens_used"], None)
        self.assertEqual(self._verdict(report, "syn-006")["tokens_estimated"], 100)
        self.assertTrue(report["integrity_ok"])
        self.assertEqual(report["summary"]["verdict_counts"]["unmeasurable"], 4)
        self.assertEqual(report["summary"]["measurable_items"], 6)
        self.assertEqual(report["summary"]["tokens_used_actual"], 555)
        self.assertEqual(report["summary"]["tokens_estimated_separate"], 100)

    def test_swapped_pack_goal_or_order_is_rejected_even_with_recomputed_digest(self):
        """复审回归：换目标或只反转题序，重算 pack 摘要，再冻结/评分/复算——不得当有效成绩。"""
        for mutate in ("goal", "order"):
            with self.subTest(mutate=mutate):
                pack = copy.deepcopy(self.docs["pack"])
                if mutate == "goal":
                    pack["items"][0]["task"]["goal"] = "Different goal"
                else:
                    pack["items"] = list(reversed(pack["items"]))
                pack["pack_sha256"] = publish.pack_digest(pack)
                # 冻结必须拒绝错配包（保管端按承诺与固定发布策略重建投影）
                with self.assertRaises(BlindError):
                    freeze_responses(
                        self.docs["responses"], pack, now=NOW, bundle=self.docs["bundle"], commitment=self.docs["commitment"]
                    )
                # 即使强行用错配包做出冻结回执，评分也必须判不完整
                frozen_bad = copy.deepcopy(self.docs["frozen"])
                frozen_bad["pack_sha256"] = pack["pack_sha256"]
                report = score.score_run(self.docs["bundle"], self.docs["commitment"], pack, frozen_bad, self.docs["responses"])
                self.assertFalse(report["integrity_ok"])
                self.assertTrue(any("pack_mismatch" in i for i in report["integrity_issues"]))
                self.assertEqual(report["summary"]["verdict_counts"]["correct"], 0)
                self.assertEqual(report["summary"]["verdict_counts"]["tampered"], len(report["items"]))
                # 复算：同一错配包 + 同一错配报告不得 ok
                verified = verify_run(self.docs["bundle"], self.docs["commitment"], pack, frozen_bad, self.docs["responses"], report)
                self.assertFalse(verified["ok"])
                self.assertFalse(verified["checks"]["pack_projection_ok"])

    def test_publish_policy_is_traceable_and_normal_publish_passes(self):
        """正常发布（含/不含 unqualified 两种策略）可复算；策略由包内容可追溯。"""
        bundle, commitment = self.docs["bundle"], self.docs["commitment"]
        for include in (False, True):
            pack = publish.build_public_pack(bundle, commitment, include_unqualified=include)
            self.assertEqual(publish.published_policy(pack, bundle), include)
            self.assertEqual(publish.pack_mismatch_reasons(pack, bundle, commitment), [])
            frozen = freeze_responses(self.docs["responses"], pack, now=NOW, bundle=bundle, commitment=commitment)
            self.assertEqual(frozen["pack_sha256"], pack["pack_sha256"])
            # 包内含未定题则未定题不可测；不含则未定题不在包内但作答仍会出现在报告里
            report = score.score_run(bundle, commitment, pack, frozen, self.docs["responses"])
            self.assertTrue(report["integrity_ok"], report["integrity_issues"])
            verified = verify_run(bundle, commitment, pack, frozen, self.docs["responses"], report)
            self.assertTrue(verified["ok"], verified["issues"])
            self.assertTrue(verified["checks"]["pack_projection_ok"])

    def test_response_edited_after_freeze_is_tampered(self):
        edited = copy.deepcopy(self.docs["responses"])
        target = next(r for r in edited["responses"] if r["item_id"] == "syn-004")
        target["reason_code"] = "other"
        report = score.score_run(self.docs["bundle"], self.docs["commitment"], self.docs["pack"], self.docs["frozen"], edited)
        self.assertEqual(self._verdict(report, "syn-004")["verdict"], "tampered")
        self.assertEqual(self._verdict(report, "syn-001")["verdict"], "correct")
        self.assertFalse(report["integrity_ok"])
        self.assertTrue(any("responses_sha256_mismatch" in i for i in report["integrity_issues"]))

    def test_response_added_or_removed_after_freeze_is_tampered(self):
        added = copy.deepcopy(self.docs["responses"])
        added["responses"].append(
            {"schema": "pm-blind/response/v1", "item_id": "syn-009", "status": "answered", "verdict": "derivable", "bridge": {"premises": ["P", "Q"], "conclusion": "Y"}, "reason_code": None, "usage": {"model_id": "m", "tokens_used": 1}}
        )
        report = score.score_run(self.docs["bundle"], self.docs["commitment"], self.docs["pack"], self.docs["frozen"], added)
        self.assertEqual(self._verdict(report, "syn-009")["verdict"], "tampered")
        removed = copy.deepcopy(self.docs["responses"])
        removed["responses"] = [r for r in removed["responses"] if r["item_id"] != "syn-001"]
        report = score.score_run(self.docs["bundle"], self.docs["commitment"], self.docs["pack"], self.docs["frozen"], removed)
        self.assertEqual(self._verdict(report, "syn-001")["verdict"], "tampered")

    def test_pack_swapped_after_freeze_taints_every_item(self):
        other_bundle, other_commitment = seal.build_bundle(_master(), now=NOW, order_seed="ef" * 32)
        other_pack = publish.build_public_pack(other_bundle, other_commitment, include_unqualified=True)
        report = score.score_run(self.docs["bundle"], self.docs["commitment"], other_pack, self.docs["frozen"], self.docs["responses"])
        self.assertTrue(all(r["verdict"] == "tampered" for r in report["items"]))

    def test_forged_answer_is_tampered_and_verify_detects_it(self):
        forged = copy.deepcopy(self.docs["bundle"])
        forged["items"][0]["item"]["answer"]["bridge"]["premises"] = ["P"]
        report = score.score_run(forged, self.docs["commitment"], self.docs["pack"], self.docs["frozen"], self.docs["responses"])
        self.assertEqual(self._verdict(report, "syn-001")["verdict"], "tampered")
        self.assertEqual(self._verdict(report, "syn-001")["detail"], "answer_item_commitment_mismatch")
        verified = verify_run(forged, self.docs["commitment"], self.docs["pack"], self.docs["frozen"], self.docs["responses"], self.docs["report"])
        self.assertFalse(verified["ok"])
        self.assertFalse(verified["checks"]["commitment_ok"])

    def test_verify_recomputes_and_detects_edited_report(self):
        verified = verify_run(
            self.docs["bundle"], self.docs["commitment"], self.docs["pack"], self.docs["frozen"], self.docs["responses"], self.docs["report"]
        )
        self.assertTrue(verified["ok"], verified["issues"])
        self.assertTrue(all(verified["checks"].values()))
        edited = copy.deepcopy(self.docs["report"])
        edited["summary"]["correct"] = 99
        edited["report_sha256"] = digest_obj({k: v for k, v in edited.items() if k != "report_sha256"})
        again = verify_run(self.docs["bundle"], self.docs["commitment"], self.docs["pack"], self.docs["frozen"], self.docs["responses"], edited)
        self.assertFalse(again["ok"])
        self.assertFalse(again["checks"]["score_recompute_ok"])

    def test_malformed_and_unknown_item_responses_are_unmeasurable(self):
        responses = copy.deepcopy(self.docs["responses"])
        for r in responses["responses"]:
            if r["item_id"] == "syn-001":
                r["bridge"] = {"premises": "P,Q", "conclusion": "R"}  # premises 不是列表
        responses["responses"].append({"schema": "pm-blind/response/v1", "item_id": "syn-999", "status": "refused"})
        frozen = {
            "schema": "pm-blind/frozen/v1",
            "run_id": responses["run_id"],
            "system_id": responses["system_id"],
            "frozen_at": NOW,
            "pack_sha256": self.docs["pack"]["pack_sha256"],
            "responses_sha256": digest_obj(responses["responses"]),
            "response_count": len(responses["responses"]),
            "responses": sorted(
                ({"item_id": r["item_id"], "response_sha256": digest_obj(r)} for r in responses["responses"]),
                key=lambda x: x["item_id"],
            ),
        }
        report = score.score_run(self.docs["bundle"], self.docs["commitment"], self.docs["pack"], frozen, responses)
        self.assertEqual(self._verdict(report, "syn-001")["unmeasurable_reason"], "malformed_response")
        self.assertEqual(self._verdict(report, "syn-999")["unmeasurable_reason"], "unknown_item")
        with self.assertRaises(BlindError):
            freeze_responses(responses, self.docs["pack"], now=NOW)  # 冻结要求作答格式合法

    def test_score_rejects_run_mismatch(self):
        other = copy.deepcopy(self.docs["responses"])
        other["run_id"] = "other-run"
        with self.assertRaises(BlindError):
            score.score_run(self.docs["bundle"], self.docs["commitment"], self.docs["pack"], self.docs["frozen"], other)

    def test_content_rules_extra_premise_and_wrong_conclusion(self):
        item = next(e["item"] for e in self.docs["bundle"]["items"] if e["item"]["item_id"] == "syn-001")
        base = {"verdict": "derivable", "reason_code": None}
        self.assertEqual(score.content_verdict(item, {**base, "bridge": {"premises": ["P", "Q"], "conclusion": "R"}})["verdict"], "correct")
        self.assertEqual(score.content_verdict(item, {**base, "bridge": {"premises": ["P", "Q", "S"], "conclusion": "R"}})["detail"], "premise_mismatch")
        self.assertEqual(score.content_verdict(item, {**base, "bridge": {"premises": ["P"], "conclusion": "R"}})["verdict"], "missing_premise")
        self.assertEqual(score.content_verdict(item, {**base, "bridge": {"premises": ["P", "Q"], "conclusion": "T"}})["detail"], "conclusion_mismatch")
        self.assertEqual(score.content_verdict(item, {"verdict": "not_derivable", "reason_code": "circular"})["detail"], "false_reject")
        accepted = copy.deepcopy(item)
        accepted["answer"]["accepted_answers"] = [{"premises": ["hP", "hQ"], "conclusion": "R"}]
        self.assertEqual(score.content_verdict(accepted, {**base, "bridge": {"premises": ["hP", "hQ"], "conclusion": "R"}})["verdict"], "correct")


class TestIndependenceAndRepoHygiene(unittest.TestCase):
    def test_scorer_imports_only_stdlib_and_siblings(self):
        allowed = set(sys.stdlib_module_names) | {"blindlib"}
        for path in sorted((REPO_ROOT / "benchmarks" / "blind" / "blindlib").glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [] if node.level else [node.module or ""]
                else:
                    continue
                for name in names:
                    root = name.split(".")[0]
                    self.assertIn(root, allowed, f"{path.name} imports {name!r}")

    def test_no_formal_items_or_answers_outside_synthetic_examples(self):
        for path in sorted((REPO_ROOT / "benchmarks" / "blind").rglob("*.json")):
            if "schema" in path.parts:
                continue
            doc = load_json(path)
            items = doc.get("items") if isinstance(doc, dict) else None
            if isinstance(items, list):
                for it in items:
                    if isinstance(it, dict) and "split" in it:
                        self.assertEqual(it["split"], "synthetic", f"{path} carries a non-synthetic item")
            if isinstance(doc, dict) and doc.get("schema") == "pm-blind/master/v1":
                self.assertEqual(doc["split"], "synthetic", path)

    def test_expected_outputs_match_a_fresh_demo_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            fresh = _pipeline(Path(tmp))
        expected = REPO_ROOT / "benchmarks" / "blind" / "examples" / "synthetic" / "expected"
        files = {
            "custodian/sealed_bundle.json": "bundle",
            "public/commitment.json": "commitment",
            "public/public_pack.json": "pack",
            "frozen/frozen.json": "frozen",
            "custodian/score_report.json": "report",
            "custodian/verify_report.json": "verified",
            "custodian/leak_report.json": "leaks",
        }
        for rel, key in files.items():
            self.assertEqual(load_json(expected / rel), fresh[key], rel)


class TestCli(unittest.TestCase):
    def _run(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True, encoding="utf-8", cwd=REPO_ROOT, timeout=120)

    def test_cli_demo_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = self._run("demo", "--example-dir", str(EXAMPLE), "--out-dir", tmp, "--now", NOW, "--order-seed", SEED)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            receipt = json.loads(proc.stdout)
            self.assertTrue(receipt["leak_ok"] and receipt["integrity_ok"] and receipt["verify_ok"])
            self.assertEqual(receipt["tamper_probe_response_verdict"], "tampered")
            self.assertFalse(receipt["tamper_probe_answer_ok"])

    def test_cli_validate_master_and_formal_profile(self):
        proc = self._run("validate-master", "--master", str(EXAMPLE / "master.json"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        proc = self._run("validate-master", "--master", str(EXAMPLE / "master.json"), "--profile", "formal-30")
        self.assertEqual(proc.returncode, 3)
        self.assertTrue(any("split" in e for e in json.loads(proc.stdout)["errors"]))

    def test_cli_seal_refuses_formal_inside_git_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            master = Path(tmp) / "master.json"
            master.write_text(json.dumps(_formal_master(), ensure_ascii=False), encoding="utf-8")
            proc = self._run("seal", "--master", str(master), "--out-dir", str(REPO_ROOT / "benchmarks" / "blind" / "_tmp_seal"))
            self.assertEqual(proc.returncode, 1)
            self.assertIn("Git working tree", proc.stderr)
            self.assertFalse((REPO_ROOT / "benchmarks" / "blind" / "_tmp_seal").exists())


if __name__ == "__main__":
    unittest.main()
