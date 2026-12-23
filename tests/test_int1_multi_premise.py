"""#59 INT-1：多前提语义记录 → 候选 → 补证 → 正式 E1 计分 的逐跳测试。

不带 Lean 时：全部契约、逐跳传递、校准矩阵与报告复算都照常运行，内核证据取自已提交的证据包
（先核对自摘要、产生它的 #49 代码摘要、槽位源码摘要与查询计划）。
带槽位 Lean 时：另外现场重跑全部内核查询，要求与已提交证据包逐字节一致。
缺 Lean、缺 pm-atlas 都明确跳过并写明原因，不把“未运行”当作通过。
"""

from __future__ import annotations

import ast
import contextlib
import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
from research.amplifier import reconstruction  # noqa: E402
from research.multi_premise import calibration, candidate as cand, cli, evidence, export_intake, recheck, render  # noqa: E402
from research.multi_premise import scoring, semantic_intake  # noqa: E402
from research.multi_premise.common import ContractError, HopError, digest, file_sha256, load_json, seal, sealed  # noqa: E402
from research.relation_evidence import contract  # noqa: E402
from research.relation_evidence.lean_slot import DEFAULT_SLOT, LeanUnavailable, lean_command  # noqa: E402

PKG = REPO_ROOT / "research" / "multi_premise"
DATA = PKG / "data"
A, B = "h_lam_zeta", "h_trunc"
K3, GOAL = evidence.K3, evidence.K3_GOAL

try:
    lean_command(contract.load_slot(evidence.SLOT))
    LEAN_MISSING = ""
except LeanUnavailable as exc:
    LEAN_MISSING = str(exc)
    print(f"\n[int1-multi-premise] 现场内核核验未运行，改用已提交证据包：{exc}", file=sys.stderr)

# 校准矩阵的预期，独立写在测试里：候选 → (结论, 必含原因码, 点名的缺项)。
EXPECTED = {
    "hb-full": ("accepted", "e1_full_reconstruction", []),
    "hb-source-b-alternative": ("accepted", "e1_full_reconstruction", []),
    "hb-omit-a": ("rejected", "e1_partial_premise_match", [(A, "omitted_by_candidate")]),
    "hb-omit-b": ("rejected", "e1_partial_premise_match", [(B, "omitted_by_candidate")]),
    "hb-first-premise-only": ("rejected", "e1_partial_premise_match", [(B, "omitted_by_candidate")]),
    "hb-source-a-removed": ("rejected", "e1_unsupported_premise_source", [(A, "source_absent")]),
    "hb-source-b-removed": ("rejected", "e1_unsupported_premise_source", [(B, "source_absent")]),
    "hb-source-a-refuted": ("rejected", "evidence_premise_refuted", [(A, "source_refuted"), (B, "source_not_evaluated")]),
    "hb-inverted-a": ("rejected", "inversion_certified_invalid", []),
    "hb-inverted-b": ("rejected", "inversion_certified_true_not_equivalent", []),
    "hb-inverted-a-no-certificate": ("unknown", "inversion_uncertified", []),
    "hb-hidden-source": ("rejected", "policy_hidden_dependency", []),
    "hb-cycle-goal-restated": ("rejected", "policy_goal_restated_as_evidence", []),
    "hb-cycle-source-uses-goal": ("rejected", "policy_goal_used_as_evidence", []),
    "hb-cycle-mutual": ("rejected", "e1_unsupported_premise_source", [(B, "source_absent")]),
    "hb-wrong-slot": ("rejected", "policy_slot_mismatch", []),
    "hb-custom-axiom": ("rejected", "policy_disallowed_axiom", []),
    "hb-budget": ("unknown", "evidence_inconclusive:budget_exhausted", []),
    "hb-no-evidence": ("unknown", "evidence_missing", []),
    "hb-evidence-of-other-declaration": ("unknown", "evidence_not_bound", []),
    "hb-recheck-missing": ("unknown", "fixed_source_recheck_missing", []),
    "hb-recheck-failed-line": ("unknown", "fixed_source_recheck_failed", []),
    "hb-recheck-failed-sha": ("unknown", "fixed_source_recheck_failed", []),
    "hb-recheck-not-run": ("unknown", "fixed_source_recheck_not_run", []),
    "hb-recheck-unbound": ("unknown", "fixed_source_recheck_unbound", []),
}


def reseal(doc: dict, key: str, **changes) -> dict:
    """改动字段并重算自摘要：模拟“连摘要一起改”的篡改，看下游是否仍能发现。"""
    return seal({k: v for k, v in doc.items() if k != key} | changes, key)


class Shared(unittest.TestCase):
    """全部用例共用一份已核对的证据包与评分上下文（只读）。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.bundle = evidence.load_bundle()
        cls.ctx = calibration.Context(cls.bundle)
        cls.sample = load_json(semantic_intake.HEATH_BROWN_SAMPLE)
        cls.record, cls.receipt, cls.hidden, cls.base = cls.ctx.record, cls.ctx.receipt, cls.ctx.hidden, cls.ctx.base
        cls.full = evidence.evidence_item(cls.bundle, "k3-after-evidence")

    def score(self, candidate=None, ev="default", receipt="default", hidden=None, **kw) -> dict:
        return scoring.score_candidate(
            hidden or self.hidden, candidate or self.base, self.full if ev == "default" else ev,
            self.receipt if receipt == "default" else receipt, **kw)


class SemanticIntakeTests(Shared):
    def test_fixture_is_the_public_pr58_sample_byte_for_byte(self) -> None:
        prov = semantic_intake.fixture_provenance()
        self.assertEqual(prov["upstream_pull_request"], 58)
        self.assertEqual(prov["upstream_head_commit"], "10ff89ae473554406597bb18878c6e5874423584")
        raw = semantic_intake.HEATH_BROWN_SAMPLE.read_bytes()
        self.assertNotIn(b"\r", raw)
        self.assertEqual(file_sha256(semantic_intake.HEATH_BROWN_SAMPLE), prov["sha256"])
        self.assertEqual(self.record["upstream_sha256"], prov["sha256"])

    def test_record_carries_every_field_of_the_two_premise_statement(self) -> None:
        r = self.record
        self.assertEqual([(p["index"], p["name"]) for p in r["premises"]], [(0, A), (1, B)])
        self.assertEqual([p["text"] for p in r["premises"]], [p["text"] for p in self.sample["premises"]])
        self.assertEqual(r["conclusion"]["text"], self.sample["conclusion"]["text"])
        self.assertEqual([b["name"] for b in r["let_bindings"]], ["t1", "t2", "t3"])
        self.assertEqual(r["declaration"], K3)
        self.assertEqual(r["slot_id"], "v4.36.0_mathlib-fc4f59e5")
        self.assertEqual(r["source"]["file_sha256"], self.sample["source"]["file_sha256"])
        self.assertEqual(r["source"]["line_no"], 222)
        self.assertEqual(r["version"]["atlas_entries_sha256"], self.sample["atlas_binding"]["atlas_entries_sha256"])
        self.assertEqual(r["relation"], "explicit_implication")
        self.assertTrue(sealed(r, "record_sha256"))

    def test_strict_intake_rejects_malformed_samples(self) -> None:
        def rejects(change) -> None:
            bad = copy.deepcopy(self.sample)
            change(bad)
            with self.assertRaises(ContractError):
                semantic_intake.record_from_pr58_sample(bad)

        rejects(lambda s: s.update(schema="pm-amplifier/semantic-declaration-sample/v2"))
        rejects(lambda s: s.pop("premises"))
        rejects(lambda s: s.update(unexpected=1))
        rejects(lambda s: s.update(premises="h_lam_zeta"))
        rejects(lambda s: s["premises"][1].update(name=A))                # 前提重名
        rejects(lambda s: s["premises"][0].pop("text"))
        rejects(lambda s: s["premises"][0].update(text=""))
        rejects(lambda s: s["source"].update(file_sha256="xyz"))
        rejects(lambda s: s["source"].update(line_no=0))
        rejects(lambda s: s.update(relation="implies"))
        rejects(lambda s: s["kernel_check"].update(relation="equivalence"))
        rejects(lambda s: s["kernel_check"].update(premise_names=[B, A]))  # 顺序与内核不一致
        with self.assertRaises(ContractError):
            semantic_intake.record_from_pr58_sample([self.sample])

    def test_intake_refuses_a_sample_that_kept_only_the_first_premise(self) -> None:
        bad = copy.deepcopy(self.sample)
        bad["premises"] = bad["premises"][:1]
        with self.assertRaises(ContractError):
            semantic_intake.record_from_pr58_sample(bad)
        # 连同内核回执一起截断也不行：绑定的假设 binder 仍有两条。
        bad["kernel_check"]["premise_names"] = [A]
        bad["kernel_check"]["premise_types"] = bad["kernel_check"]["premise_types"][:1]
        with self.assertRaises(ContractError):
            semantic_intake.record_from_pr58_sample(bad)

    def test_pr58_shape_is_isolated_in_one_module(self) -> None:
        for path in sorted(PKG.glob("*.py")):
            source = path.read_text(encoding="utf-8")
            imported = {n.module or "" for n in ast.walk(ast.parse(source)) if isinstance(n, ast.ImportFrom)}
            imported |= {a.name for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Import) for a in n.names}
            self.assertFalse([m for m in imported if "semantic_adapter" in m], path.name)
            if path.name != "semantic_intake.py":
                self.assertNotIn("pm-amplifier/semantic", source, path.name)

    def test_export_intake_keeps_all_premises_and_applies_the_pr58_relation_rule(self) -> None:
        record = export_intake.record_from_declaration_card(self.bundle["declarations"][K3], self.ctx.slot)
        self.assertEqual([p["name"] for p in record["premises"]], [A, B])
        self.assertEqual((record["text_form"], record["relation"]), ("kernel_pp", "explicit_implication"))
        self.assertEqual(export_intake.relation_by_pr58_rule(0, "iff"), "equivalence")
        self.assertEqual(export_intake.relation_by_pr58_rule(0, "eq"), "unknown")
        with self.assertRaises(ContractError):
            export_intake.record_from_declaration_card(self.bundle["declarations"][K3] | {"module": "Nowhere"}, self.ctx.slot)


class HopByHopTests(Shared):
    def test_both_premises_reach_every_hop(self) -> None:
        self.assertEqual(cand.premise_names(self.hidden), [A, B])
        self.assertEqual(cand.premise_names(self.base), [A, B])
        self.assertEqual(self.receipt["premise_names"], [A, B])
        self.assertEqual([p["name"] for p in self.bundle["declarations"][K3]["premises"]], [A, B])
        sources = evidence.premise_sources([A, B], self.full["item"])
        self.assertEqual([(s["name"], s["status"]) for s in sources], [(A, "discharged"), (B, "discharged")])
        self.assertEqual(sources[1]["source_name"], evidence.SQUARE_TO_CUBE)

        with mock.patch.object(scoring, "check_full_reconstruction", wraps=reconstruction.check_full_reconstruction) as spy:
            result = self.score()
        (hidden_arg, candidate_arg, derivable), kwargs = spy.call_args
        texts = [p["text"] for p in self.record["premises"]]
        self.assertEqual(hidden_arg, {"premises": texts, "conclusion": self.record["conclusion"]["text"]})
        self.assertEqual(candidate_arg, {"premises": texts, "conclusion": self.record["conclusion"]["text"]})
        self.assertEqual(derivable, texts)
        self.assertEqual(kwargs, {"trajectory_ok": True, "v4_trivial_bridge": False, "cross_slot_unaligned": False})

        self.assertEqual(result["final_class"], "accepted")
        trace = {h["hop"]: h for h in result["hop_trace"]}
        self.assertEqual(trace["fixed_source_record"]["premise_names"], [A, B])
        self.assertEqual(trace["candidate"]["premise_names"], [A, B])
        self.assertEqual(trace["relation_evidence"]["premise_names"], [A, B])
        self.assertEqual((trace["reconstruction_input"]["hidden_premises"], trace["reconstruction_input"]["candidate_premises"],
                          trace["reconstruction_input"]["derivable_premises"]), (2, 2, 2))
        self.assertEqual((result["reconstruction"]["hidden_arity"], result["reconstruction"]["candidate_arity"]), (2, 2))
        self.assertEqual([p["name"] for p in result["premise_trace"]], [A, B])

    def test_evidence_queries_are_the_ones_the_candidate_record_generates(self) -> None:
        """第 3 → 4 跳：由候选记录生成的查询，与证据包里实际执行的查询在声明、槽位、目标、补证、遮蔽上逐项相同。"""
        planned = {q["id"]: q for q in evidence.expand_plan(self.bundle["plan"])["queries"]}
        for qid, sources, hidden in (
            ("k3-after-evidence", [evidence.SQUARE_TO_CUBE], []),
            ("k3-before-evidence", [], []),
            ("int1-source-b-alternative", [evidence.OURS + "cube_truncation_alt"], []),
            ("int1-masked-solver", [evidence.SQUARE_TO_CUBE], [K3]),
        ):
            built = evidence.query_for_candidate(self.base, query_id=qid, goal=GOAL, evidence=sources, hidden=hidden)
            for key, default in (("goal", None), ("candidate", None), ("evidence", []), ("hidden", [])):
                if qid == "k3-before-evidence" and key == "candidate":  # #49 的这条示例查询没有带源码摘要
                    self.assertEqual({k: v for k, v in built[key].items() if k != "source_sha256"}, planned[qid][key])
                    continue
                self.assertEqual(built[key], planned[qid].get(key, default), f"{qid}.{key}")
            item = self.bundle["items"][qid]
            self.assertEqual((item["candidate"]["name"], item["candidate"]["slot_id"]), (self.base["declaration"], self.base["slot_id"]))
        self.assertEqual(self.bundle["items"]["k3-after-evidence"]["candidate"]["source_sha256"], self.base["source"]["file_sha256"])
        free = cand.free_statement(candidate_id="t-free", origin="autonomous_search", generator="t", slot=self.ctx.slot,
                                   text_form="static_source", premises=[("h", "x = y")], conclusion="y = x")
        with self.assertRaises(ContractError):
            evidence.query_for_candidate(free, query_id="t", goal=GOAL)

    def test_candidate_carries_declaration_slot_version_source_and_receipts(self) -> None:
        c = self.base
        self.assertEqual((c["declaration"], c["slot_id"], c["text_form"]), (K3, self.record["slot_id"], "static_source"))
        self.assertEqual(c["source"], self.record["source"])
        self.assertEqual(c["version"]["lean_toolchain"], "leanprover/lean4:v4.36.0")
        self.assertEqual(c["version"]["atlas_entries_sha256"], self.record["version"]["atlas_entries_sha256"])
        self.assertEqual(c["let_bindings"], self.record["let_bindings"])
        self.assertEqual(c["receipts"], {"semantic_record_sha256": self.record["record_sha256"],
                                         "source_recheck_sha256": self.receipt["receipt_sha256"]})
        result = self.score()
        receipts = result["receipts"]
        self.assertEqual(receipts["candidate_sha256"], c["candidate_sha256"])
        self.assertEqual(receipts["source_recheck_sha256"], self.receipt["receipt_sha256"])
        self.assertEqual(receipts["semantic_record_sha256"], self.record["record_sha256"])
        self.assertEqual(receipts["evidence_request_sha256"], self.bundle["request_sha256"])
        self.assertEqual(receipts["evidence_result_sha256"], self.bundle["result_sha256"])
        self.assertTrue(all(receipts.values()), receipts)
        self.assertTrue(sealed(result, "score_sha256"))

    # ---- 回归：任何一跳只取第一个前提，都必须被发现 ----

    def test_first_premise_only_in_the_text_hop_aborts(self) -> None:
        with mock.patch.object(scoring, "premise_texts", lambda record: [p["text"] for p in record["premises"]][:1]):
            with self.assertRaises(HopError):
                self.score()

    def test_first_premise_only_in_the_evidence_hop_aborts(self) -> None:
        real = evidence.premise_sources
        with mock.patch.object(scoring, "premise_sources", lambda names, item: real(names, item)[:1]):
            with self.assertRaises(HopError):
                self.score()
        with mock.patch.object(scoring, "premise_sources", lambda names, item: real(names[:1], item)):
            with self.assertRaises(HopError):
                self.score()

    def test_first_premise_only_candidate_is_rejected_and_the_missing_premise_is_named(self) -> None:
        result = self.score(cand.first_premises_only(self.base, 1, "t-first-only"))
        self.assertEqual(result["final_class"], "rejected")
        self.assertEqual([(m["name"], m["kind"]) for m in result["missing_items"]], [(B, "omitted_by_candidate")])
        self.assertEqual(result["missing_items"][0]["text"], self.record["premises"][1]["text"])

    def test_first_premise_only_on_both_sides_is_not_promoted(self) -> None:
        """隐藏记录与候选被同一个缺陷一起截断时，正式判据会认为两边一致；固定源回执里的前提名拦住它。"""
        short = [self.hidden["premises"][0]]
        hidden = reseal(self.hidden, "hidden_sha256", premises=short)
        candidate = reseal(self.base, "candidate_sha256", premises=short, candidate_id="t-both-truncated")
        result = self.score(candidate, hidden=hidden)
        self.assertEqual(result["reconstruction"]["status"], "full_reconstruction")
        self.assertEqual(result["final_class"], "unknown")
        self.assertIn("candidate_premises_differ_from_fixed_source", result["reason_codes"])

    def test_first_premise_only_record_fails_the_fixed_source_recheck(self) -> None:
        record = reseal(self.record, "record_sha256", premises=self.record["premises"][:1])
        receipt = recheck.recheck_fixed_source(record, kernel_card=self.bundle["declarations"][K3])
        self.assertEqual(receipt["status"], "failed")
        self.assertEqual({c["id"]: c["status"] for c in receipt["checks"]}["kernel_premise_names"], "failed")
        hidden = cand.hidden_from_record(record, hidden_id="t-h", goal=GOAL, recheck=receipt)
        candidate = cand.candidate_from_record(record, candidate_id="t-truncated-record", origin="calibration_control",
                                               slot=self.ctx.slot, recheck=receipt)
        result = self.score(candidate, receipt=receipt, hidden=hidden)
        self.assertEqual((result["final_class"], result["recheck"]["status"]), ("unknown", "failed"))

    def test_evidence_that_covers_only_the_first_premise_is_not_promoted(self) -> None:
        item = copy.deepcopy(self.full["item"])
        item["premises"] = [p for p in item["premises"] if not p["premise"].startswith(f"/{B}")]
        ev = copy.deepcopy(self.full)
        ev["item"], ev["digests"]["item_sha256"] = item, digest(item)
        ev = reseal(ev, "evidence_sha256")
        result = self.score(ev=ev)
        self.assertEqual(result["final_class"], "unknown")
        self.assertIn("premise_not_covered_by_evidence", result["reason_codes"])
        self.assertEqual([m["name"] for m in result["missing_items"]], [B])

    def test_premises_are_joined_by_name_not_by_position(self) -> None:
        swapped = reseal(self.base, "candidate_sha256", candidate_id="t-swapped",
                         premises=[self.base["premises"][1] | {"index": 0}, self.base["premises"][0] | {"index": 1}])
        result = self.score(swapped)
        self.assertEqual([(p["name"], p["source"]["path"]) for p in result["premise_trace"]], [(B, f"/{B}"), (A, f"/{A}")])
        self.assertEqual(result["reconstruction"]["status"], "full_reconstruction")
        # 顺序与固定源不同，不晋升。
        self.assertEqual(result["final_class"], "unknown")
        self.assertIn("candidate_premises_differ_from_fixed_source", result["reason_codes"])

    def test_duplicate_or_changed_premise_lists_abort(self) -> None:
        with self.assertRaises(HopError):
            evidence.premise_sources([A, A], self.full["item"])
        with self.assertRaises(HopError):
            cand.assert_same_premises("t", [A, B], [A])
        with self.assertRaises(ContractError):
            cand.validate_candidate(reseal(self.base, "candidate_sha256",
                                           premises=[self.base["premises"][0], self.base["premises"][0] | {"index": 1}]))


class RecheckTests(Shared):
    def statuses(self, receipt: dict) -> dict:
        return {c["id"]: c["status"] for c in receipt["checks"]}

    def test_public_sample_passes_every_required_check(self) -> None:
        self.assertEqual(self.receipt["status"], "passed")
        self.assertEqual(self.statuses(self.receipt), {c: "passed" for c in recheck.REQUIRED_CHECKS})
        self.assertEqual(self.receipt["kernel_independence"], "independent_of_record")
        self.assertEqual(self.receipt["upstream_recheck_from_source"]["status"], "not_available")
        self.assertEqual(self.receipt["digests"]["source_file_sha256"], self.record["source"]["file_sha256"])
        self.assertTrue(all(p["bridge_equal"] for p in self.receipt["text_forms"]["premises"]))
        recheck.validate_receipt(self.receipt)

    def test_each_tampered_field_fails_its_own_check(self) -> None:
        card = self.bundle["declarations"][K3]

        def failing(**source) -> dict:
            record = calibration._tamper(self.record, **source)
            receipt = recheck.recheck_fixed_source(record, kernel_card=card)
            self.assertEqual(receipt["status"], "failed")
            return {k for k, v in self.statuses(receipt).items() if v == "failed"}

        self.assertEqual(failing(line_no=223), {"declaration_header_line", "kernel_declaration"})
        self.assertEqual(failing(file_sha256="0" * 64), {"source_file_sha256", "slot_pin"})
        self.assertIn("slot_binding", failing(module="CircleMethodSieveKit"))
        self.assertIn("slot_binding", failing(rel_path="../HeathBrownAlgebraicKit.lean"))

        text = reseal(self.record, "record_sha256", premises=[
            self.record["premises"][0], self.record["premises"][1] | {"text": self.record["premises"][1]["text"] + " "},
        ])
        self.assertEqual(recheck.recheck_fixed_source(text, kernel_card=card)["status"], "passed")  # 只差空白
        text = reseal(self.record, "record_sha256", premises=[
            self.record["premises"][0], self.record["premises"][1] | {"text": "D.mul lam lam = D.zero"},
        ])
        receipt = recheck.recheck_fixed_source(text, kernel_card=card)
        self.assertEqual({k for k, v in self.statuses(receipt).items() if v == "failed"}, {"kernel_text_bridge"})
        self.assertEqual([p["bridge_equal"] for p in receipt["text_forms"]["premises"]], [True, False])

    def test_without_a_kernel_export_the_recheck_is_not_run_and_not_passed(self) -> None:
        receipt = recheck.recheck_fixed_source(self.record, kernel_card=None)
        self.assertEqual(receipt["status"], "not_run")
        s = self.statuses(receipt)
        self.assertEqual([s[c] for c in ("kernel_declaration", "kernel_premise_names", "kernel_text_bridge")], ["not_run"] * 3)
        self.assertEqual([s[c] for c in ("source_file_sha256", "slot_pin", "declaration_header_line")], ["passed"] * 3)

    def test_receipt_status_cannot_be_edited_independently_of_its_checks(self) -> None:
        failed = recheck.recheck_fixed_source(calibration._tamper(self.record, line_no=223), kernel_card=self.bundle["declarations"][K3])
        with self.assertRaises(ContractError):
            recheck.validate_receipt(failed | {"status": "passed"})                       # 自摘要不符
        with self.assertRaises(ContractError):
            recheck.validate_receipt(reseal(failed, "receipt_sha256", status="passed"))   # 状态与逐项结果不符
        with self.assertRaises(ContractError):
            recheck.validate_receipt(reseal(failed, "receipt_sha256", status="passed", required_checks=["slot_binding"]))

    def test_text_bridge_is_two_exact_rewrites(self) -> None:
        lets = [{"name": "t1", "value_text": "D.mul a b"}, {"name": "t2", "value_text": "D.mul t1 c"}]
        self.assertEqual(recheck.bridge_static("D.add t2 t1", lets), "D.add (D.mul (D.mul a b) c) (D.mul a b)")
        self.assertEqual(recheck.bridge_static("t11 = t1'", lets), "t11 = t1'")          # 只替换整词
        self.assertEqual(recheck.bridge_kernel("N.M.sub D x  =\n N.Other.f x", "N.M.thm"), "sub D x = N.Other.f x")
        self.assertEqual(recheck.repo_path_of(self.record),
                         "kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean")

    def test_atlas_binding_is_reported_but_optional(self) -> None:
        self.assertEqual(self.receipt["atlas_entries_binding"]["status"], "not_run")
        card = self.bundle["declarations"][K3]
        good = recheck.recheck_fixed_source(self.record, kernel_card=card,
                                            atlas_entries_sha256=self.record["version"]["atlas_entries_sha256"])
        bad = recheck.recheck_fixed_source(self.record, kernel_card=card, atlas_entries_sha256="0" * 64)
        self.assertEqual((good["atlas_entries_binding"]["status"], bad["atlas_entries_binding"]["status"]), ("passed", "failed"))


class ScoringTests(Shared):
    def test_no_promotion_without_a_passed_bound_recheck(self) -> None:
        no_receipt = cand.candidate_from_record(self.record, candidate_id="t-none", origin="planted", slot=self.ctx.slot)
        self.assertEqual(self.score(no_receipt, receipt=None)["final_class"], "unknown")
        # 候选声称有回执，但没有交出来。
        self.assertIn("fixed_source_recheck_missing", self.score(receipt=None)["reason_codes"])
        # 候选没有登记任何回执，旁边另交一份通过的回执也不算。
        self.assertIn("fixed_source_recheck_missing", self.score(no_receipt)["reason_codes"])
        # 交了一份属于另一条记录的通过回执。
        other_record, other_receipt = self.ctx.kernel_record(K3)
        self.assertEqual(other_receipt["status"], "passed")
        self.assertIn("fixed_source_recheck_unbound", self.score(receipt=other_receipt)["reason_codes"])
        for result in (self.score(no_receipt, receipt=None), self.score(receipt=None), self.score(no_receipt),
                       self.score(receipt=other_receipt)):
            self.assertEqual(result["final_class"], "unknown")
            self.assertEqual(result["reconstruction"]["status"], "full_reconstruction")

    def test_evidence_must_be_about_this_candidate_and_this_goal(self) -> None:
        other = evidence.evidence_item(self.bundle, "int1-retrieval:0")
        self.assertIn("evidence_not_bound", self.score(ev=other)["reason_codes"])
        elsewhere = cand.hidden_from_record(self.record, hidden_id="t-goal", goal="Parity725.Other.goal", recheck=self.receipt)
        no_goal = cand.hidden_from_record(self.record, hidden_id="t-nogoal", goal=None, recheck=self.receipt)
        for hidden in (elsewhere, no_goal):
            result = self.score(hidden=hidden)
            self.assertEqual((result["final_class"], result["reason_codes"]), ("unknown", ["evidence_goal_not_bound"]))

    def test_evidence_must_be_pinned_to_the_rechecked_source(self) -> None:
        for pin in (None, "0" * 64):
            ev = copy.deepcopy(self.full)
            ev["item"]["candidate"]["source_sha256"] = pin
            ev["digests"]["item_sha256"] = digest(ev["item"])
            result = self.score(ev=reseal(ev, "evidence_sha256"))
            self.assertEqual(result["final_class"], "unknown")
            self.assertIn("evidence_source_not_pinned" if pin is None else "evidence_not_bound", result["reason_codes"])

    def test_malformed_inputs_are_contract_errors(self) -> None:
        with self.assertRaises(ContractError):
            self.score(self.base | {"candidate_id": "edited"})            # 自摘要不符
        with self.assertRaises(ContractError):
            self.score(reseal(self.base, "candidate_sha256", origin="oracle"))
        with self.assertRaises(ContractError):
            self.score(hidden=self.hidden | {"conclusion": "x"})
        with self.assertRaises(ContractError):
            self.score(ev=self.full | {"provider": "edited"})
        with self.assertRaises(ContractError):
            self.score(certificate=self.bundle["certificates"][0])        # 非倒置候选不得带证书
        with self.assertRaises(ContractError):
            self.score(cand.converse(self.base, A, "t-conv"), certificate=self.bundle["certificates"][1])  # 别的变体的证书

    def test_edited_evidence_verdict_does_not_promote(self) -> None:
        """把缺来源的结果直接改成 supported（并重算摘要）：没有两次核验记录，不算内核核验过。"""
        ev = copy.deepcopy(evidence.evidence_item(self.bundle, "k3-before-evidence"))
        ev["item"]["verdict"], ev["item"]["reason"] = "supported", "kernel_checked"
        ev["digests"]["item_sha256"] = digest(ev["item"])
        result = self.score(ev=reseal(ev, "evidence_sha256"))
        self.assertEqual(result["final_class"], "unknown")
        self.assertEqual(result["reason_codes"], ["evidence_not_kernel_verified"])

    def test_text_forms_are_never_mixed(self) -> None:
        record, receipt = self.ctx.kernel_record(K3)
        kernel = cand.candidate_from_record(record, candidate_id="t-kernel", origin="planted", slot=self.ctx.slot, recheck=receipt)
        result = self.score(kernel, receipt=receipt)
        self.assertEqual((result["final_class"], result["reason_codes"][0]), ("unknown", "text_form_mismatch"))
        self.assertIsNone(result["reconstruction"])

    def test_only_autonomous_candidates_can_count_as_search_success(self) -> None:
        """合成检查，不是测量：同一条通过的候选，只有来源标为自主搜索时才计入搜索成功。"""
        for origin, counted in (("calibration_control", False), ("planted", False), ("autonomous_search", True)):
            result = self.score(reseal(self.base, "candidate_sha256", origin=origin, candidate_id=f"t-{origin}"))
            self.assertEqual((result["final_class"], result["counts_as_search_success"]), ("accepted", counted))

    def test_v4_flag_is_fail_closed(self) -> None:
        for relation in ("unknown", "equivalence"):
            result = self.score(reseal(self.base, "candidate_sha256", relation=relation, candidate_id=f"t-{relation}"))
            self.assertTrue(result["reconstruction"]["flags"]["v4_trivial_bridge"])
            self.assertEqual((result["final_class"], result["reconstruction"]["status"]), ("rejected", "invalid_derivation"))

    def test_withheld_statement_is_unknown_and_the_criterion_is_not_called(self) -> None:
        c = cand.withheld_statement(candidate_id="t-withheld", origin="autonomous_search", slot=self.ctx.slot,
                                    declaration=K3, generator="t")
        with mock.patch.object(scoring, "check_full_reconstruction") as spy:
            result = self.score(c, ev=evidence.evidence_item(self.bundle, "int1-masked-solver"), receipt=None)
        spy.assert_not_called()
        self.assertEqual((result["final_class"], result["reason_codes"][0]), ("unknown", "candidate_statement_withheld"))


class CalibrationTests(Shared):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.report, cls.scores = calibration.build(cls.bundle)
        cls.rows = {r["candidate_id"]: r for r in cls.report["calibration"]["rows"]}

    def test_every_calibration_row_matches_the_expectation_written_here(self) -> None:
        self.assertEqual(sorted(self.rows), sorted(EXPECTED))
        for cid, (final, code, missing) in EXPECTED.items():
            with self.subTest(candidate=cid):
                actual = self.rows[cid]["actual"]
                self.assertEqual(actual["final_class"], final)
                self.assertIn(code, actual["reason_codes"])
                self.assertEqual([(m["name"], m["kind"]) for m in actual["missing_items"]], missing)
                self.assertTrue(self.rows[cid]["matches_expectation"])
                self.assertFalse(actual["counts_as_search_success"])

    def test_acceptance_item_1_full_passes_and_each_missing_premise_is_named(self) -> None:
        full = self.scores["scores"]["hb-full"]
        self.assertEqual((full["final_class"], full["reconstruction"]["status"]), ("accepted", "full_reconstruction"))
        for cid, name, kind, status in (
            ("hb-omit-a", A, "omitted_by_candidate", "partial_premise_match"),
            ("hb-omit-b", B, "omitted_by_candidate", "partial_premise_match"),
            ("hb-source-a-removed", A, "source_absent", "unsupported_premise_source"),
            ("hb-source-b-removed", B, "source_absent", "unsupported_premise_source"),
        ):
            with self.subTest(candidate=cid):
                s = self.scores["scores"][cid]
                self.assertEqual((s["final_class"], s["reconstruction"]["status"]), ("rejected", status))
                self.assertEqual([(m["name"], m["kind"]) for m in s["missing_items"]], [(name, kind)])
                text = next(p["text"] for p in self.record["premises"] if p["name"] == name)
                self.assertEqual(s["missing_items"][0]["text"], text)
                # 结论保持不变：被拒是因为缺前提，不是因为换了结论。
                self.assertEqual(s["hop_trace"][0]["premise_names"], [A, B])
                self.assertNotIn("e1_conclusion_mismatch", s["reason_codes"])
        for cid in ("hb-source-a-removed", "hb-source-b-removed"):
            self.assertEqual((self.scores["scores"][cid]["reconstruction"]["hidden_arity"],
                              self.scores["scores"][cid]["reconstruction"]["candidate_arity"]), (2, 2))
        # 去掉 B 的原来源但另有独立来源时仍可通过：被拒的是“无替代来源”，不是“换了来源”。
        alt = self.scores["scores"]["hb-source-b-alternative"]
        self.assertEqual(alt["final_class"], "accepted")
        self.assertEqual(alt["premise_trace"][1]["source"]["source_name"], evidence.OURS + "cube_truncation_alt")

    def test_acceptance_item_2_inversions_are_classified_by_certificate(self) -> None:
        classes = {cid: self.scores["scores"][cid]["control_certificate"]["class"]
                   for cid in ("hb-inverted-a", "hb-inverted-b", "hb-inverted-a-no-certificate")}
        self.assertEqual(classes, {"hb-inverted-a": "certified_invalid", "hb-inverted-b": "certified_true",
                                   "hb-inverted-a-no-certificate": "uncertified"})
        fa = self.report["calibration"]["mathematical_false_accept"]
        self.assertEqual((fa["denominator_certified_invalid"], fa["false_accepts"], fa["measurement_status"]), (1, 0, "measured"))
        self.assertEqual(fa["certified_true_listed_separately"], ["hb-inverted-b"])
        self.assertEqual(fa["uncertified_unknown"], ["hb-inverted-a-no-certificate"])
        self.assertEqual(self.report["calibration"]["policy_controls"], {"total": 6, "wrongly_accepted": 0})

    def test_certificates_agree_with_the_committed_corpus_report_of_49(self) -> None:
        variants = {v["id"]: v for v in self.ctx.report["negative_controls"]["variants"]}
        for c in self.bundle["certificates"][:2]:
            v = variants[c["id"]]
            self.assertEqual((c["class"], c["certificate"], c["mutated_statement_sha256"]),
                             (v["class"], v["certificate"], v["mutated_statement_sha256"]))
        self.assertEqual((self.bundle["certificates"][2]["class"], self.bundle["certificates"][2]["uncertified_reason"]),
                         ("uncertified", "no_certificate"))

    def test_pair_49_is_traced_and_does_not_close(self) -> None:
        trace = self.report["pair_trace"]
        self.assertEqual(trace["pair"], {
            "case_index": 11, "query_id": "search:11:28", "goal": evidence.KIT + "eq_from_add_neg_eq_zero",
            "withheld": evidence.KIT + "eq_of_sub_eq_zero", "candidate": evidence.KIT + "sub_eq_zero_iff"})
        got = {r["reading"]: (r["actual"]["final_class"], r["actual"]["reconstruction_status"]) for r in trace["rows"]}
        self.assertEqual(got, {"as_declared": ("rejected", "conclusion_mismatch"),
                               "as_applied_in_trace": ("rejected", "premise_mismatch"),
                               "iff_direction": ("rejected", "invalid_derivation")})
        self.assertFalse(trace["closes"])
        self.assertFalse(self.report["findings"]["pair_49_closes"])
        # 与 #49 语料报告一致：该用例恰有 1 个支持配对。
        case = self.ctx.report["goal_directed_cases"][11]
        self.assertEqual([h["candidate"] for h in case["supported"]], [trace["pair"]["candidate"]])
        self.assertEqual(self.ctx.report["after"]["goal_directed_blind"]["pairs"]["supported"], 1)

    def test_planted_and_autonomous_tables_are_separate_and_keep_their_denominators(self) -> None:
        masked = self.report["masked_positive"]
        planted, auto = masked["planted_positive"], masked["autonomous_search"]
        self.assertEqual(planted["heath_brown_k3"]["actual"]["final_class"], "accepted")
        self.assertFalse(planted["heath_brown_k3"]["actual"]["counts_as_search_success"])
        self.assertEqual(planted["heath_brown_k3"]["solver_side_masked_query"]["reason"], "candidate_statement_withheld")
        self.assertEqual(planted["heath_brown_k3"]["hidden_arity"], 2)

        corpus23 = planted["corpus_23_cases"]
        self.assertEqual([r["case_index"] for r in corpus23["rows"]], list(range(23)))
        self.assertEqual((corpus23["totals"]["total"], corpus23["totals"]["accepted"]), (23, 0))
        self.assertEqual(planted["reachable_positive_in_corpus_23"], 0)

        self.assertEqual(auto["k3_masked_retrieval"]["totals"]["total"], len(self.bundle["plan"]["evidence_sets"][evidence.RETRIEVAL_SET]))
        self.assertEqual(auto["case_pair_e1_candidates"]["totals"]["total"], 5)
        self.assertEqual(auto["k3_bridge_generator"]["max_premises_per_candidate"], 1)
        total = sum(auto[k]["totals"]["total"] for k in ("k3_masked_retrieval", "k3_bridge_generator", "case_pair_e1_candidates"))
        self.assertEqual(auto["totals"]["total"], total)
        self.assertEqual((auto["totals"]["accepted"], auto["totals"]["search_successes"]), (0, 0))
        self.assertFalse(auto["autonomous_positive_found"])
        self.assertEqual([b["code"] for b in auto["blockers"]], [b["code"] for b in calibration.BLOCKERS])
        # 预置与自主两张表没有共用的候选。
        ids = lambda rows: {r["candidate_id"] for r in rows}  # noqa: E731
        planted_ids = ids(corpus23["rows"]) | {"planted-k3"}
        auto_ids = ids(auto["k3_masked_retrieval"]["rows"]) | ids(auto["k3_bridge_generator"]["rows"]) | ids(auto["case_pair_e1_candidates"]["rows"])
        self.assertFalse(planted_ids & auto_ids)
        for cid, s in self.scores["scores"].items():
            if s["counts_as_search_success"]:
                self.fail(f"{cid} counted as a search success")

    def test_blocker_references_point_at_existing_lines(self) -> None:
        for blocker in calibration.BLOCKERS:
            for ref in blocker["refs"]:
                path, _, lines = ref.partition(":")
                self.assertTrue((REPO_ROOT / path).is_file(), ref)
                if lines:
                    last = int(lines.split("-")[-1])
                    self.assertLessEqual(last, len((REPO_ROOT / path).read_text(encoding="utf-8").splitlines()), ref)

    def test_every_candidate_went_through_the_single_scoring_entry(self) -> None:
        self.assertEqual(self.report["scoring_entry"], "research.multi_premise.scoring.score_candidate")
        self.assertEqual(self.report["candidates_scored"], len(self.scores["scores"]))
        with mock.patch.object(calibration, "score_candidate", wraps=scoring.score_candidate) as spy:
            report, scores = calibration.build(self.bundle)
        self.assertEqual(spy.call_count, report["candidates_scored"])
        self.assertEqual(report, self.report)
        for cid, s in scores["scores"].items():
            self.assertEqual(s["candidate_id"], cid)
            self.assertIn(s["final_class"], scoring.FINAL_CLASSES)


class CommittedArtifactTests(Shared):
    def test_slot_is_the_49_slot_plus_one_manual_module(self) -> None:
        evidence.check_slot_extends_default()
        ours, base = contract.load_slot(evidence.SLOT), contract.load_slot(DEFAULT_SLOT)
        self.assertEqual(ours["modules"][:-1], base["modules"])
        for m in ours["modules"]:
            self.assertEqual(file_sha256(REPO_ROOT / m["path"]), m["sha256"], m["path"])

    def test_reused_queries_equal_the_committed_49_example_result(self) -> None:
        """9 条沿用的查询，证据包里的结果必须等于 #49 已提交示例结果的同一投影（两份产物各自独立提交）。"""
        example = {r["id"]: r for r in load_json(evidence.EXAMPLE_RESULT)["results"]}
        for qid in evidence.REUSED_QUERIES:
            self.assertEqual(self.bundle["items"][qid], evidence.project_item(example[qid]), qid)

    def test_bundle_is_refused_when_anything_it_depends_on_changed(self) -> None:
        def refused(change) -> None:
            bad = copy.deepcopy(self.bundle)
            change(bad)
            with self.assertRaises(ContractError):
                evidence.verify_bundle(bad)
            with self.assertRaises(ContractError):
                evidence.verify_bundle(reseal(bad, "bundle_sha256"))

        refused(lambda b: b["relation_evidence_producer_sha256"].update({"engine.py": "0" * 64}))
        refused(lambda b: b["slot"]["modules"][0].update(sha256="0" * 64))
        refused(lambda b: b["plan"]["queries"][0].update(hidden=[K3]))
        refused(lambda b: b["plan"]["evidence_sets"][evidence.RETRIEVAL_SET].pop())
        refused(lambda b: b["items"].pop("k3-after-evidence"))
        refused(lambda b: b.update(extra=1))
        with self.assertRaises(ContractError):
            evidence.verify_bundle(self.bundle | {"counts": {}})

    def test_committed_report_is_rederived_exactly(self) -> None:
        report, scores = calibration.build(self.bundle)
        self.assertEqual(report, load_json(DATA / "int1-report.json"))
        self.assertEqual(scores, load_json(DATA / "int1-scores.json"))
        self.assertEqual(render.markdown(report), (DATA / "int1-report.md").read_text(encoding="utf-8"))
        self.assertTrue(report["acceptance_met"])
        self.assertTrue(all(report["acceptance"].values()), report["acceptance"])
        self.assertTrue(sealed(report, "report_sha256"))
        self.assertEqual(report["scores_sha256"], scores["scores_sha256"])
        self.assertEqual(self.bundle["replay_sha256"], file_sha256(evidence.REPLAY))

    def test_committed_files_are_portable_and_carry_no_run_environment(self) -> None:
        for path in sorted(DATA.iterdir()) + [evidence.SLOT, semantic_intake.PROVENANCE, semantic_intake.HEATH_BROWN_SAMPLE]:
            raw = path.read_bytes()
            self.assertNotIn(b"\r", raw, path.name)
            text = raw.decode("utf-8")
            for needle in ("\\\\", "/tmp/", "/home/", "C:\\", "elapsed", "duration", "timing", "evidence_mode"):
                self.assertNotIn(needle, text, f"{path.name}: {needle}")
        report = load_json(DATA / "int1-report.json")
        self.assertNotIn("live_kernel", json.dumps(report))

    def test_document_quotes_the_committed_digests_and_counts(self) -> None:
        doc = (REPO_ROOT / "docs" / "INT1_MULTI_PREMISE_E1.md").read_text(encoding="utf-8")
        report = load_json(DATA / "int1-report.json")
        for path in sorted(DATA.iterdir()):
            self.assertIn(file_sha256(path), doc, path.name)
        self.assertIn(report["report_sha256"], doc)
        self.assertIn(self.bundle["bundle_sha256"], doc)
        totals = report["calibration"]["totals"]
        self.assertIn(f"通过 {totals['accepted']}，拒绝 {totals['rejected']}，未知 {totals['unknown']}", doc)
        auto = report["masked_positive"]["autonomous_search"]["totals"]
        self.assertIn(f"| 合计 | {auto['total']} | {auto['accepted']} | {auto['rejected']} | {auto['unknown']} | {auto['search_successes']} |", doc)

    @unittest.skipIf(LEAN_MISSING, f"Lean 槽位不可用，现场内核重跑未运行：{LEAN_MISSING}")
    def test_live_kernel_run_reproduces_the_committed_bundle(self) -> None:
        bundle, replay, request, _timing = evidence.produce_bundle()
        self.assertEqual(bundle, load_json(evidence.BUNDLE))
        self.assertEqual(replay, evidence.REPLAY.read_text(encoding="utf-8"))
        self.assertEqual(digest(request), bundle["request_sha256"])
        self.assertEqual((bundle["counts"]["total"], bundle["counts"]["supported"]), (54, 2))


class CliTests(Shared):
    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(list(argv))
            except SystemExit as exc:  # argparse 的用法错误
                code = int(exc.code)
        return code, out.getvalue(), err.getvalue()

    def test_offline_run_writes_the_committed_report_and_exits_3(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            code, out, err = self.run_cli("run", "--offline", "--out-dir", td)
            self.assertEqual(code, cli.EXIT_NOT_RUN)
            self.assertIn("NOT RUN", err)
            status = json.loads(out)
            self.assertEqual((status["evidence_mode"], status["acceptance_met"], status["report_matches_committed"]),
                             ("committed_artifact", True, True))
            self.assertEqual(json.loads((Path(td) / "run-status.json").read_text(encoding="utf-8"))["exit_code"], 3)
            for name in ("int1-report.json", "int1-report.md", "int1-scores.json", "kernel-evidence.json"):
                self.assertEqual((Path(td) / name).read_bytes(), (DATA / name).read_bytes(), name)

    def test_module_entry_point_runs_in_a_fresh_interpreter(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            done = subprocess.run(
                [sys.executable, "-m", "research.multi_premise.cli", "run", "--offline", "--out-dir", td],
                cwd=REPO_ROOT, capture_output=True, timeout=120)
            self.assertEqual(done.returncode, cli.EXIT_NOT_RUN, done.stderr.decode("utf-8", "replace"))
            self.assertEqual((Path(td) / "int1-report.json").read_bytes(), (DATA / "int1-report.json").read_bytes())

    def test_stale_or_edited_bundle_is_a_contract_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "bundle.json"
            edited = copy.deepcopy(self.bundle)
            edited["items"]["k3-before-evidence"]["verdict"] = "supported"
            bad.write_text(json.dumps(edited), encoding="utf-8")
            code, _out, err = self.run_cli("run", "--offline", "--bundle", str(bad), "--out-dir", str(Path(td) / "out"))
            self.assertEqual(code, cli.EXIT_CONTRACT)
            self.assertIn("CONTRACT ERROR", err)
            self.assertFalse((Path(td) / "out").exists())

    def test_acceptance_failure_exits_1(self) -> None:
        """把完整应用的证据换成缺来源的那条：验收项不再满足，退出码必须是 1。"""
        real = evidence.evidence_item

        def swapped(bundle, query_id):
            return real(bundle, "k3-before-evidence" if query_id == "k3-after-evidence" else query_id)

        with tempfile.TemporaryDirectory() as td, mock.patch.object(calibration, "evidence_item", swapped):
            code, out, err = self.run_cli("run", "--offline", "--out-dir", td)
        self.assertEqual(code, cli.EXIT_FAILED)
        self.assertFalse(json.loads(out)["acceptance_met"])
        self.assertIn("full_a_plus_b_accepted", err)

    def test_recheck_and_score_subcommands(self) -> None:
        code, out, _err = self.run_cli("recheck")
        self.assertEqual((code, json.loads(out)["status"]), (cli.EXIT_OK, "passed"))
        with tempfile.TemporaryDirectory() as td:
            files = {}
            for name, doc in (("hidden", self.hidden), ("candidate", self.base), ("evidence", self.full), ("recheck", self.receipt)):
                files[name] = Path(td) / f"{name}.json"
                files[name].write_text(json.dumps(doc), encoding="utf-8")
            code, out, _err = self.run_cli("score", *[x for k, v in files.items() for x in (f"--{k}", str(v))])
            self.assertEqual((code, json.loads(out)["final_class"]), (cli.EXIT_OK, "accepted"))
            self.assertEqual(json.loads(out), self.score())
            files["candidate"].write_text(json.dumps(self.base | {"origin": "oracle"}), encoding="utf-8")
            code, _out, err = self.run_cli("score", "--hidden", str(files["hidden"]), "--candidate", str(files["candidate"]))
            self.assertEqual(code, cli.EXIT_CONTRACT)
        self.assertEqual(self.run_cli("run")[0], 2)  # 缺 --out-dir

    @unittest.skipIf(LEAN_MISSING, f"Lean 槽位不可用，现场内核重跑未运行：{LEAN_MISSING}")
    def test_live_run_exits_0_and_matches_committed_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            code, out, _err = self.run_cli("run", "--out-dir", td)
            status = json.loads(out)
            self.assertEqual(code, cli.EXIT_OK, status)
            self.assertEqual((status["evidence_mode"], status["bundle_matches_committed"], status["replay_matches_committed"],
                              status["report_matches_committed"]), ("live_kernel", True, True, True))
            for name in ("int1-report.json", "int1-report.md", "int1-scores.json", "kernel-evidence.json", "kernel-evidence.replay.lean"):
                self.assertEqual((Path(td) / name).read_bytes(), (DATA / name).read_bytes(), name)

    def test_atlas_check_binds_the_sample_to_a_fresh_pm_atlas_index(self) -> None:
        if not os.environ.get("PM_ATLAS_BIN"):
            code, out, err = self.run_cli("atlas-check")
            self.assertEqual((code, json.loads(out)["status"]), (cli.EXIT_NOT_RUN, "not_run"))
            self.skipTest("PM_ATLAS_BIN 未设置：未用 pm-atlas 重新索引核对样例的 atlas_entries_sha256")
        code, out, _err = self.run_cli("atlas-check")
        self.assertEqual((code, json.loads(out)["status"]), (cli.EXIT_OK, "passed"))


if __name__ == "__main__":
    unittest.main()
