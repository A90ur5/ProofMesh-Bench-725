"""#45 关系补证模块测试。

不带 Lean 时只跑契约、匹配器和已提交产物的自洽检查；带槽位 Lean 时另外重跑全部核验，
并要求摘要与已提交产物一致。缺 Lean 会明确打印，不把“未运行”当作通过。
"""

from __future__ import annotations

import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path, PurePosixPath, PureWindowsPath

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
from research.relation_evidence import contract, corpus, followup  # noqa: E402
from research.relation_evidence.amplifier_check import check, to_derivation  # noqa: E402
from research.relation_evidence.e1_top1_probe import code_digests, probe  # noqa: E402
from research.relation_evidence.engine import ALLOWED_AXIOMS, evaluate  # noqa: E402
from research.relation_evidence.lean_slot import (  # noqa: E402
    DEFAULT_SLOT, LeanFailure, LeanSlot, LeanUnavailable, digest_key, lean_command, producer,
)
from research.relation_evidence.matcher import match, structural_match  # noqa: E402

PKG = REPO_ROOT / "research" / "relation_evidence"
REQUEST = PKG / "examples" / "heath-brown-k3.request.json"
RESULT = PKG / "examples" / "heath-brown-k3.result.json"
REPORT = PKG / "data" / "corpus-report.json"
PROBE = PKG / "data" / "e1-top1-probe.json"
TIMING = "timing_excluded_from_sha256"

try:
    lean_command(contract.load_slot(DEFAULT_SLOT))
    LEAN_MISSING = ""
except LeanUnavailable as exc:
    LEAN_MISSING = str(exc)
    print(f"\n[relation-evidence] Lean 核验用例未运行：{exc}", file=sys.stderr)

EXPECTED = {
    "k3-before-evidence": ("insufficient", "open_premises"),
    "k3-after-evidence": ("supported", "kernel_checked"),
    "k3-premise-deleted": ("insufficient", "open_premises"),
    "k3-premise-refuted": ("conflict", "premise_refuted_by_context"),
    "k3-reversed": ("insufficient", "converse_only"),
    "k3-hidden-answer": ("conflict", "hidden_dependency"),
    "k3-goal-as-evidence": ("conflict", "goal_restated_as_evidence"),
    "k3-custom-axiom": ("conflict", "disallowed_axiom"),
    "k3-wrong-slot": ("conflict", "slot_mismatch"),
    "k3-reference-only": ("insufficient", "conclusion_mismatch"),
    "k3-budget": ("insufficient", "budget_exhausted"),
}


def without(doc: dict, *keys: str) -> dict:
    return {k: v for k, v in doc.items() if k not in keys}


class ContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.request = contract.load_json(REQUEST)

    def rejects(self, change) -> None:
        bad = copy.deepcopy(self.request)
        change(bad)
        with self.assertRaises(contract.ContractError):
            contract.validate_request(bad)

    def test_example_is_valid(self) -> None:
        contract.validate_request(self.request)

    def test_rejects_malformed_requests(self) -> None:
        self.rejects(lambda r: r.update(schema="pm725.relation-evidence.request/v2"))
        self.rejects(lambda r: r.update(verdict="supported"))
        self.rejects(lambda r: r["queries"].append(r["queries"][0]))
        self.rejects(lambda r: r["queries"][0].update(origin="real"))
        self.rejects(lambda r: r["queries"][0].update(omit_hypotheses=["h"]))
        self.rejects(lambda r: r["queries"][0]["candidate"].update(name="x := sorry"))
        self.rejects(lambda r: r["queries"][0]["goal"].update(kind="term"))
        self.rejects(lambda r: r["queries"][0].update(budget={"max_depth": True}))
        self.rejects(lambda r: r["queries"][0].update(budget={"max_heartbeats_k": 0}))
        self.rejects(lambda r: r.update(note="\ud800"))
        self.rejects(lambda r: r["queries"][0]["goal"].update(kind="converse_control"))

    def test_rejects_ambiguous_slot_files(self) -> None:
        slot = contract.load_json(DEFAULT_SLOT)
        for modules in (
            None, [], slot["modules"] + slot["modules"][:1],
            [slot["modules"][0] | {"module": "RelationEvidenceChecker"}],
            [slot["modules"][0] | {"path": "../outside.lean"}], [slot["modules"][0] | {"path": "/etc/passwd"}],
        ):
            with tempfile.TemporaryDirectory() as td:
                path = Path(td) / "slot.json"
                path.write_text(json.dumps(slot | {"modules": modules}), encoding="utf-8")
                with self.assertRaises(contract.ContractError):
                    contract.load_slot(path)

    def test_rejects_duplicate_keys_and_nan(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            for text in ('{"a": 1, "a": 2}', '{"a": NaN}', "[]"):
                path = Path(td) / "x.json"
                path.write_text(text, encoding="utf-8")
                with self.assertRaises(contract.ContractError):
                    contract.load_json(path)


class MatcherTests(unittest.TestCase):
    def test_repeated_variable_must_agree(self) -> None:
        f = ["c", "f"]
        self.assertIsNone(match(["a", f, ["v", 0], ["v", 0]], ["a", f, ["c", "x"], ["c", "y"]], {}))
        self.assertEqual(match(["a", f, ["v", 0], ["v", 0]], ["a", f, ["c", "x"], ["c", "x"]], {}), {0: ["c", "x"]})

    def test_variable_cannot_capture_bound_variable(self) -> None:
        self.assertIsNone(match(["lam", ["s"], ["v", 0]], ["lam", ["s"], ["b", 0]], {}))

    def test_one_way_theorem_is_not_reversed(self) -> None:
        def prop(name: str) -> list:
            return ["a", ["c", name], ["v", 0]]

        def decl(premise: str, conclusion: str) -> dict:
            return {"binders": [
                {"name": "x", "role": "variable", "binder": "explicit", "tree": ["c", "Nat"]},
                {"name": "h", "role": "premise", "binder": "explicit", "tree": prop(premise)},
            ], "conclusion_tree": prop(conclusion)}

        self.assertEqual(structural_match(decl("A", "B"), decl("A", "B"))["status"], "full")
        self.assertEqual(structural_match(decl("A", "B"), decl("B", "A"))["status"], "none")
        self.assertEqual(structural_match(decl("A", "B"), decl("C", "B"))["missing_premises"], ["h"])


class CommittedArtifactTests(unittest.TestCase):
    def test_slot_pins_current_sources(self) -> None:
        for m in contract.load_slot(DEFAULT_SLOT)["modules"]:
            self.assertEqual(hashlib.sha256((REPO_ROOT / m["path"]).read_bytes()).hexdigest(), m["sha256"], m["path"])

    def test_digest_paths_do_not_depend_on_platform(self) -> None:
        self.assertEqual(digest_key(PureWindowsPath(r"C:\r\lean\Evidence.lean"), PureWindowsPath(r"C:\r")), "lean/Evidence.lean")
        self.assertEqual(digest_key(PurePosixPath("/r/lean/Evidence.lean"), PurePosixPath("/r")), "lean/Evidence.lean")

        def strings(x):
            if isinstance(x, dict):
                yield from x
                x = list(x.values())
            if isinstance(x, list):
                for y in x:
                    yield from strings(y)
            elif isinstance(x, str):
                yield x

        for path in (RESULT, REPORT, corpus.DEFAULT_CANDIDATES, PROBE):
            bad = [s for s in strings(contract.load_json(path)) if "\\" in s]
            self.assertEqual(bad, [], path.name)

    def test_artifacts_were_produced_by_current_code(self) -> None:
        for path in (RESULT, REPORT):
            self.assertEqual(contract.load_json(path)["producer_sha256"], producer(), f"{path.name} 需要用现有代码重新生成")

    def test_example_result_is_bound_to_request(self) -> None:
        request, result = contract.load_json(REQUEST), contract.load_json(RESULT)
        self.assertEqual(result["request_sha256"], contract.digest(request))
        self.assertEqual(result["result_sha256"], contract.digest(without(result, "result_sha256", TIMING)))
        self.assertEqual({r["id"]: (r["verdict"], r["reason"]) for r in result["results"]}, EXPECTED)

    def test_positive_case_lists_every_premise_source(self) -> None:
        r = next(r for r in contract.load_json(RESULT)["results"] if r["verdict"] == "supported")
        sources = {p["premise"]: p["source"] for p in r["premises"]}
        self.assertEqual(sources, {
            "/h_lam_zeta": "local_hypothesis", "/h_trunc": "visible_declaration", "/h_trunc/h_sq": "local_hypothesis",
        })
        self.assertEqual(r["verification"]["axioms"], [])
        self.assertFalse(r["counts_as_reconstruction"])
        self.assertEqual(r["v4_relation"], "unspecified")

    def test_missing_premise_is_named_exactly(self) -> None:
        by_id = {r["id"]: r for r in contract.load_json(RESULT)["results"]}
        self.assertEqual([o["premise"] for o in by_id["k3-before-evidence"]["open_premises"]], ["/h_trunc"])
        self.assertEqual([o["premise"] for o in by_id["k3-premise-deleted"]["open_premises"]], ["/h_lam_zeta"])

    def test_corpus_report_keeps_original_denominator(self) -> None:
        data, report = corpus.load_candidates(), contract.load_json(REPORT)
        self.assertEqual(report["report_sha256"], contract.digest(without(report, "report_sha256", TIMING)))
        self.assertEqual(report["candidates_sha256"], data["candidates_sha256"])
        self.assertEqual((data["totals"]["cases"], data["totals"]["candidates"]), (23, 115))
        after = report["after"]
        for key in ("original_blind", "original_unblinded_diagnostic_only"):
            self.assertEqual(sum(after[key]["candidate_verdicts"].values()), 115)
        self.assertEqual(after["original_blind"]["candidate_verdicts"]["supported"], 0)
        self.assertEqual(report["reconstruction_successes"], 0)

    def test_control_classes_come_with_certificates(self) -> None:
        controls = contract.load_json(REPORT)["negative_controls"]
        self.assertEqual(controls["mathematical"], corpus.score(controls["variants"]))
        for v in controls["variants"]:
            self.assertEqual(v["mutated_statement_sha256"], hashlib.sha256(v["statement"].encode("utf-8")).hexdigest())
            self.assertIn(v["class"], ("certified_invalid", "certified_true"), v["id"])
            self.assertTrue(v["certificate"])
            self.assertLessEqual(set(v["certificate_axioms"]), ALLOWED_AXIOMS)
        for op in controls["mathematical"].values():
            self.assertEqual((op["measurement_status"], op["false_accepts"]), ("measured", 0))
        for kind in controls["policy"].values():
            self.assertEqual(kind["wrongly_accepted"], 0)

    def test_iff_probes_are_correct_accepts(self) -> None:
        rows = {v["id"].rsplit(".", 1)[-1]: v for v in contract.load_json(REPORT)["negative_controls"]["variants"]
                if v["operator"] == "converse"}
        for key in ("eq_of_sub_eq_zero:h", "eq_from_add_neg_eq_zero:h"):
            self.assertEqual(rows[key]["class"], "certified_true")
            self.assertEqual(rows[key]["accepted_by"], ["Parity725.HeathBrownKit.sub_eq_zero_iff"])

    def test_score_separates_accept_all_checker(self) -> None:
        variants = contract.load_json(REPORT)["negative_controls"]["variants"]
        for op in corpus.score([v | {"accepted_by": ["accept-all"]} for v in variants]).values():
            self.assertEqual(op["false_accepts"], op["certified_invalid"])
        unknown = corpus.score([v | {"class": "uncertified"} for v in variants])
        self.assertTrue(all(op["measurement_status"] == "not_measured" and op["false_accepts"] is None
                            for op in unknown.values()))

    def test_top1_probe_keeps_answer_selection_apart(self) -> None:
        committed = contract.load_json(PROBE)
        self.assertEqual(committed["probe_sha256"], contract.digest(without(committed, "probe_sha256")))
        # 被测代码与产物相符时逐字复现；代码已变则产物只是历史记录。
        if committed["code_sha256"] == code_digests():
            self.assertEqual(probe(committed["seeds"]), committed)
        # 搜索算法以后可能改进，所以只检查口径之间必须成立的关系，不锁定命中数。
        for r in (committed, probe(3)):
            hits = [r["top_k_hits"][str(k)] for k in range(1, 6)]
            self.assertEqual(hits, sorted(hits))
            self.assertEqual(r["top_1_hits"], hits[0])
            self.assertEqual(r["answer_selected_hits"], hits[-1])
            self.assertEqual(sum(sum(c["first_correct_rank"].values()) for c in r["per_case"]), r["trials"])

    def test_tampered_candidates_are_rejected(self) -> None:
        for fix_digest in (False, True):  # 重算摘要也不能掩盖分母变化
            data = contract.load_json(corpus.DEFAULT_CANDIDATES)
            data["cases"] = data["cases"][:3]
            if fix_digest:
                data["candidates_sha256"] = contract.digest(without(data, "candidates_sha256"))
            with tempfile.TemporaryDirectory() as td:
                path = Path(td) / "c.json"
                path.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaises(contract.ContractError):
                    corpus.load_candidates(path)

    def test_every_unresolved_real_edge_names_what_is_missing(self) -> None:
        rows = [c["unblinded"] for c in contract.load_json(REPORT)["cases"]]
        unresolved = [r for r in rows if r["verdict"] == "insufficient"]
        self.assertEqual(len(unresolved), 19)
        self.assertTrue(all(r["first_missing"] for r in unresolved))

    def test_wrong_slot_result_does_not_describe_local_declaration(self) -> None:
        r = next(r for r in contract.load_json(RESULT)["results"] if r["id"] == "k3-wrong-slot")
        self.assertEqual(r["candidate"]["slot_id"], "v4.34.1_mathlib-d13f23b7")
        self.assertNotIn("type", r["candidate"])
        self.assertIsNone(r["structural_match"])

    def test_original_checkers_accept_evidence_and_v4_still_blocks(self) -> None:
        out = {c["id"]: c for c in check(REPO_ROOT, contract.load_json(RESULT)["results"])}["k3-after-evidence"]
        self.assertTrue(out["verify_derivation_ok"])
        self.assertEqual(out["ok_after_dropping_each_fact"], [False, False])
        self.assertEqual(out["v4_probe"]["released_as_exported"], 0)
        self.assertGreater(out["v4_probe"]["released_if_labeled_implication"], 0)

    def test_followups_cover_only_insufficient(self) -> None:
        out = followup.drafts(contract.load_json(REQUEST), contract.load_json(RESULT))
        self.assertEqual({d["id"] for d in out}, {k for k, v in EXPECTED.items() if v[0] == "insufficient"})
        text = next(d["markdown"] for d in out if d["id"] == "k3-before-evidence")
        reversed_text = next(d["markdown"] for d in out if d["id"] == "k3-reversed")
        self.assertIn("换用另一条可见声明", reversed_text)
        for part in ("/h_trunc", "## 复现", "## 已试方法", "## 验收", "不表示命题为假"):
            self.assertIn(part, text)

    def test_derivation_export_only_for_supported(self) -> None:
        by_id = {r["id"]: r for r in contract.load_json(RESULT)["results"]}
        d = to_derivation(by_id["k3-after-evidence"])
        self.assertEqual([s["source"] for s in d["derivation"]["steps"]],
                         ["available_fact", "available_fact", "theorem", "theorem"])
        self.assertNotIn("relation", d["nodes"][0])
        self.assertIsNone(to_derivation(by_id["k3-before-evidence"]))


@unittest.skipIf(LEAN_MISSING, f"Lean 槽位不可用：{LEAN_MISSING}")
class LeanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.slot = LeanSlot()
        cls.slot.__enter__()
        cls.addClassCleanup(cls.slot.__exit__)
        cls.decls = cls.slot.export()

    def test_examples_reproduce_committed_result(self) -> None:
        result, source = evaluate(self.slot, contract.load_json(REQUEST), self.decls)
        self.assertEqual(result["result_sha256"], contract.load_json(RESULT)["result_sha256"])
        self.assertEqual(source, (PKG / "examples" / "heath-brown-k3.replay.lean").read_text(encoding="utf-8"))

    def test_corpus_reproduces_committed_report(self) -> None:
        report, source, request, result = corpus.run(self.slot, corpus.load_candidates())
        text = followup.document(followup.drafts(request, result))
        self.assertEqual(text, (PKG / "data" / "corpus-followups.md").read_text(encoding="utf-8"))
        self.assertEqual(report["report_sha256"], contract.load_json(REPORT)["report_sha256"])
        self.assertEqual(source, (PKG / "data" / "corpus-replay.lean").read_text(encoding="utf-8"))

    def test_certificate_must_prove_the_generated_statement(self) -> None:
        kit, cert = "Parity725.HeathBrownKit.", "Parity725.ControlCertificates."
        base = {"goal_kind": "converse_control", "goal": kit + "eq_of_sub_eq_zero", "omit_hypotheses": ["h"]}
        out = self.slot.certify([
            base | {"id": "right", "candidate": cert + "converse__eq_of_sub_eq_zero__h"},
            base | {"id": "other-statement", "candidate": cert + "converse__add_cancel_left__h"},
            base | {"id": "absent", "candidate": cert + "nothing"},
        ])
        self.assertEqual(out["right"]["class"], "certified_true")
        self.assertEqual({k: (v["class"], v["reason"]) for k, v in out.items() if k != "right"},
                         {"other-statement": ("uncertified", "statement_mismatch"), "absent": ("uncertified", "no_certificate")})

    def test_source_digest_mismatch_refuses_to_build(self) -> None:
        slot = contract.load_json(DEFAULT_SLOT)
        slot["modules"][0]["sha256"] = "0" * 64
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "slot.json"
            path.write_text(json.dumps(slot), encoding="utf-8")
            with self.assertRaises(LeanFailure):
                LeanSlot(path).__enter__()

    def test_broken_proof_term_fails_independent_recompile(self) -> None:
        r = next(r for r in contract.load_json(RESULT)["results"] if r["verdict"] == "supported")
        goal = {"kind": "prop_def", "name": r["goal"]["name"]}
        good = {"proof_term": r["verification"]["proof_term"], "level_params": []}
        bad = good | {"proof_term": good["proof_term"].replace("_h_sq)", "_h_lam_zeta)")}
        out, _ = self.slot.replay([("good", goal, good), ("bad", goal, bad)])
        self.assertTrue(out["good"]["ok"])
        self.assertFalse(out["bad"]["ok"])


@unittest.skipIf(LEAN_MISSING, f"Lean 槽位不可用：{LEAN_MISSING}")
class AdversarialTests(unittest.TestCase):
    """对抗审查发现的问题，逐条固定为回归用例。一次批量核验，各用例只读结果。"""

    # id: (目标, 候选, 补证, 隐藏)；目标以小写开头或为 PolyGoal 时取声明类型。
    QUERIES = {
        "guess-missing": ("GuessedMiddle", "ltTrans", [], []),
        "guess-ready": ("GuessedMiddle", "ltTrans", ["ltOfLeNe"], []),
        "instance-smuggled": ("CarrierGoal", "useCarrier", [], ["hiddenMul"]),
        "instance-allowed": ("CarrierGoal", "useCarrier", ["carrier"], []),
        "cond-missing": ("CondMissing", "condRewrite", [], []),
        "cond-ready": ("CondReady", "condRewrite", [], []),
        "nested": ("NestedGoal", "ltTrans", ["ltOfSucc"], []),
        "poly": ("PolyGoal", "polyStep", [], []),
        "late-instance": ("LateGoal", "lateInstance", [], []),
        "free-variable": ("FreeGoal", "freeVariable", ["leSucc"], []),
        "let": ("LetGoal", "letStep", [], []),
        "anonymous": ("AnonymousGoal", "doubleZero", [], []),
        "no-progress": ("NoProgressGoal", "eqTrans", ["strong"], []),
        "hidden-where": ("WhereGoal", "addRight", ["hiddenWhere.key"], ["hiddenWhere"]),
        "trans-open": ("TransGoal", "useTrans", ["hiddenTrans"], []),
        "copy-swapped": ("TransGoal", "useTrans", ["copySwapped"], ["hiddenTrans"]),
        "copy-symm": ("TransGoal", "useTrans", ["copySymm"], ["hiddenTrans"]),
        "copy-extra": ("TransGoal", "useTrans", ["copyExtra"], ["hiddenTrans"]),
        "copy-candidate": ("TransGoal", "copySwapped", [], ["hiddenTrans"]),
    }

    @classmethod
    def setUpClass(cls) -> None:
        slot = contract.load_json(DEFAULT_SLOT)
        fixture = "tests/fixtures/relation_evidence/Adversarial.lean"
        digest = hashlib.sha256((REPO_ROOT / fixture).read_bytes()).hexdigest()
        slot["modules"] = [{"module": "Adversarial", "path": fixture, "sha256": digest, "role": "corpus"}]
        sid = slot["slot_id"]

        def ref(name: str, **extra: str) -> dict:
            return {"name": f"Adv.{name}", "slot_id": sid, **extra}

        queries = [
            {"id": k, "origin": "synthetic", "goal": ref(g, kind="decl_type" if g == "PolyGoal" else "prop_def"),
             "candidate": ref(c), "evidence": [ref(e) for e in ev], "hidden": [f"Adv.{h}" for h in hid]}
            for k, (g, c, ev, hid) in cls.QUERIES.items()
        ]
        pinned = copy.deepcopy(queries[1]) | {"id": "core-pin"}
        pinned["evidence"].append({"name": "Nat.add_comm", "slot_id": sid, "source_sha256": "0" * 64})
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "slot.json"
            path.write_text(json.dumps(slot), encoding="utf-8")
            with LeanSlot(path) as lean:
                doc, _ = evaluate(lean, {"schema": contract.REQUEST_SCHEMA, "slot_id": sid, "queries": [*queries, pinned]})
                variant = {"goal_kind": "converse_control", "goal": "Adv.doubleZero", "omit_hypotheses": ["h"]}
                cls.certified = lean.certify([
                    variant | {"id": n, "candidate": f"Adv.{n}"} for n in ("converseProved", "converseByAxiom")])
        cls.results = {r["id"]: r for r in doc["results"]}

    def outcome(self, key: str, verdict: str, reason: str) -> dict:
        r = self.results[key]
        self.assertEqual((r["verdict"], r["reason"]), (verdict, reason), json.dumps(r, ensure_ascii=False)[:1500])
        return r

    def test_guessed_instance_is_not_a_conflict(self) -> None:
        self.outcome("guess-missing", "insufficient", "open_premises")
        self.outcome("guess-ready", "supported", "kernel_checked")

    def test_global_instance_needs_permission(self) -> None:
        r = self.outcome("instance-smuggled", "insufficient", "open_premises")
        self.assertEqual([o["premise"] for o in r["open_premises"]], ["/h"])
        r = self.outcome("instance-allowed", "supported", "kernel_checked")
        self.assertIn("Adv.carrier", [p["name"] for p in r["premises"]])

    def test_conditional_rewrite_names_the_real_gap(self) -> None:
        r = self.outcome("cond-missing", "insufficient", "open_after_rewrite")
        self.assertEqual([o["type"] for o in r["open_premises"]], ["n = 0"])
        self.outcome("cond-ready", "supported", "kernel_checked")

    def test_recorded_types_are_fully_determined(self) -> None:
        r = self.outcome("nested", "supported", "kernel_checked")
        self.assertEqual({p["premise"]: p["type"] for p in r["premises"]},
                         {"/h1": "a < b", "/h1/h": "a + 1 ≤ b", "/h2": "b < c"})
        for r in self.results.values():
            if r["verdict"] == "supported":
                self.assertNotIn("?", json.dumps(r["premises"] + r["substitution"]))

    def test_universe_let_and_late_instances(self) -> None:
        for key in ("poly", "let", "late-instance"):
            self.outcome(key, "supported", "kernel_checked")

    def test_undetermined_variable_is_listed(self) -> None:
        r = self.outcome("free-variable", "insufficient", "open_premises")
        self.assertEqual([(o["premise"], o["reason"]) for o in r["open_premises"]], [("/n", "variable_undetermined")])

    def test_anonymous_hypothesis_name_matches_proof_term(self) -> None:
        r = self.outcome("anonymous", "supported", "kernel_checked")
        self.assertEqual(r["premises"][0]["name"], "a_1")
        self.assertTrue(r["verification"]["proof_term"].endswith("n a_1"))

    def test_evidence_equal_to_goal_is_no_progress(self) -> None:
        self.assertNotEqual(self.results["no-progress"]["verdict"], "supported")

    def test_hidden_content_cannot_be_smuggled(self) -> None:
        self.outcome("trans-open", "supported", "kernel_checked")
        self.outcome("hidden-where", "conflict", "hidden_dependency")
        for key in ("copy-swapped", "copy-symm", "copy-extra"):
            self.outcome(key, "conflict", "hidden_statement_restated")
        r = self.outcome("copy-candidate", "conflict", "hidden_statement_restated")
        self.assertNotIn("type", r["candidate"])
        self.assertIsNone(r["structural_match"])

    def test_certificate_with_custom_axiom_is_rejected(self) -> None:
        self.assertEqual(self.certified["converseProved"]["class"], "certified_true")
        r = self.certified["converseByAxiom"]
        self.assertEqual((r["class"], r["reason"]), ("uncertified", "disallowed_axiom"))

    def test_unverifiable_version_pin_is_not_ignored(self) -> None:
        self.outcome("core-pin", "insufficient", "source_version_unverifiable")


if __name__ == "__main__":
    unittest.main()
