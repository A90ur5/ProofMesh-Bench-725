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
from research.amplifier import reconstruction, replay_bench  # noqa: E402
from research.multi_premise import calibration, candidate as cand, cli, evidence, export_intake, recheck, render  # noqa: E402
from research.multi_premise import scoring, semantic_intake  # noqa: E402
from research.multi_premise.common import ContractError, HopError, digest, file_sha256, load_json, seal, sealed  # noqa: E402
from research.relation_evidence import contract  # noqa: E402
from research.relation_evidence.lean_slot import DEFAULT_SLOT, LeanSlot, LeanUnavailable, lean_command  # noqa: E402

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
    "hb-hidden-source-k3": ("rejected", "policy_hidden_dependency", []),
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


# `candidate.free_statement_binding` 在“三条规则都没有发现、按文本比较且相同”时的结论。用例里也拿它冒充“没有把关”的结论。
BY_TEXT_UNGUARDED = {"mode": "normalized_premise_text", "same_statement": True, "blocked_by": None,
                     "referenced_premise_names": [], "omitted_term_markers": [], "let_binding_conflicts": []}


def reseal(doc: dict, key: str, **changes) -> dict:
    """改动字段并重算自摘要：模拟“连摘要一起改”的篡改，看下游是否仍能发现。"""
    return seal({k: v for k, v in doc.items() if k != key} | changes, key)


def edited_evidence(ev: dict, change) -> dict:
    """改动补证条目并把两层摘要都重算：合成的证据，只用来走到真实语料走不到的分支。"""
    ev = copy.deepcopy(ev)
    change(ev)
    ev["digests"]["item_sha256"] = digest(ev["item"])
    return reseal(ev, "evidence_sha256")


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

    def free(self, candidate_id: str, premises=None, conclusion=None, origin="autonomous_search", **kw) -> dict:
        """与隐藏引理同陈述的自由陈述（let 绑定已代入结论）；可换掉前提或结论做对照。"""
        lets = self.record["let_bindings"]
        return cand.free_statement(
            candidate_id=candidate_id, origin=origin, generator="test", slot=self.ctx.slot, text_form="static_source",
            premises=premises if premises is not None else [(p["name"], p["text"]) for p in self.record["premises"]],
            conclusion=conclusion or cand.inline_lets(self.record["conclusion"]["text"], lets), **kw)

    def audit(self, candidate: dict, valid: bool = True, **findings) -> dict:
        """合成的轨迹审计记录，钉在这条候选上。只用来走评分入口里与审计有关的分支，不代表真的审计过哪条轨迹。"""
        return cand.trajectory_audit_record(
            candidate, auditor="test", valid=valid, trajectory={"synthetic": candidate["candidate_id"]},
            findings={"unknown_node_ids": [], "leaked_terms": []} | findings)

    def dependent(self, premises=(("h1", "A"), ("h2", "B"), ("h3", "P h1")), conclusion="Q h1", lets=()) -> tuple[dict, dict, dict]:
        """合成的隐藏记录、回执与补证：前提或结论的文本写到了前提名（依赖型假设）。真实语料里没有这样的声明。

        回执与补证是保管方的受信输入，这里连摘要一起改成关于这条合成陈述的，其余各关都放行，
        所以下面的结论只取决于自由陈述与隐藏记录怎么绑定。`lets` 是这条合成陈述的 let 绑定（缺省没有）。
        """
        listed = [{"index": i, "name": n, "text": t} for i, (n, t) in enumerate(premises)]
        statement = {"text_form": self.hidden["text_form"], "premises": listed, "conclusion": conclusion, "let_bindings": list(lets)}
        receipt = reseal(self.receipt, "receipt_sha256", premise_names=[n for n, _ in premises],
                         binding=self.receipt["binding"] | {"statement_sha256": cand.statement_sha256(statement)})
        hidden = reseal(self.hidden, "hidden_sha256", premises=listed, conclusion=conclusion, let_bindings=list(lets),
                        receipts=self.hidden["receipts"] | {"source_recheck_sha256": receipt["receipt_sha256"]})
        ev = edited_evidence(self.full, lambda e: e["item"].update(premises=[
            {"premise": f"/{n}", "name": f"_{n}", "source": "local_hypothesis", "type": t} for n, t in premises]))
        return hidden, receipt, ev

    def free_like(self, candidate_id: str, premises, conclusion: str, origin: str = "planted", lets=()) -> dict:
        """合成的自由陈述。`lets` 不为空时把 let 绑定连摘要一起写进候选：`free_statement` 自己不写，但交来的文件可以带。"""
        free = cand.free_statement(candidate_id=candidate_id, origin=origin, generator="test", slot=self.ctx.slot,
                                   text_form="static_source", premises=list(premises), conclusion=conclusion)
        return cand.validate_candidate(reseal(free, "candidate_sha256", let_bindings=list(lets))) if lets else free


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
        # 结论里的 t1/t2/t3 已代入 let 绑定的取值：交给判据的陈述是自足的。
        conclusion = cand.inline_lets(self.record["conclusion"]["text"], self.record["let_bindings"])
        self.assertNotRegex(conclusion, r"\bt[123]\b")
        self.assertIn("D.mul mu_le bigL", conclusion)
        self.assertEqual(hidden_arg, {"premises": texts, "conclusion": conclusion})
        self.assertEqual(candidate_arg, {"premises": texts, "conclusion": conclusion})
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
        with mock.patch.object(scoring, "premise_sources", lambda names, item, trace: real(names, item, trace)[:1]):
            with self.assertRaises(HopError):
                self.score()
        with mock.patch.object(scoring, "premise_sources", lambda names, item, trace: real(names[:1], item, trace[:1])):
            with self.assertRaises(HopError):
                self.score()
        # 自由陈述按文本对轨迹的那条路径也一样。
        free = self.free("t-free-first-only", origin="planted")
        with mock.patch.object(scoring, "premise_sources", lambda names, item, trace: real(names[:1], item, trace[:1])):
            with self.assertRaises(HopError):
                self.score(free)
        with self.assertRaises(HopError):  # 前提与轨迹名的条数对不上
            real([A, B], self.full["item"], [A])

    def test_first_premise_only_candidate_is_rejected_and_the_missing_premise_is_named(self) -> None:
        result = self.score(cand.first_premises_only(self.base, 1, "t-first-only"))
        self.assertEqual(result["final_class"], "rejected")
        self.assertEqual([(m["name"], m["kind"]) for m in result["missing_items"]], [(B, "omitted_by_candidate")])
        self.assertEqual(result["missing_items"][0]["text"], self.record["premises"][1]["text"])

    def test_first_premise_only_on_both_sides_is_not_promoted(self) -> None:
        """隐藏记录与候选被同一个缺陷一起截断时，正式判据会认为两边一致；回执里被复核的陈述拦住它。

        不论候选是原样、带任何变体标签，还是不带声明的自由陈述，都一样拦住。
        """
        for keep in (0, 1):  # 只剩 A，或只剩 B
            short = [self.hidden["premises"][keep] | {"index": 0}]
            hidden = reseal(self.hidden, "hidden_sha256", premises=short)
            plain = reseal(self.base, "candidate_sha256", premises=short, candidate_id="t-both-truncated")
            labelled = reseal(plain, "candidate_sha256", variant={"operator": "iff_direction", "direction": "iff_mp"})
            free = self.free("t-both-truncated-free", premises=[(short[0]["name"], short[0]["text"])])
            # 自由陈述与隐藏记录一致（它本来就只同隐藏记录比），拦住它的是“隐藏记录与回执里被复核的陈述不同”这一条。
            for candidate, code in ((plain, "candidate_premises_differ_from_fixed_source"),
                                    (labelled, "candidate_variant_not_fixed_source"),
                                    (free, "hidden_statement_differs_from_fixed_source")):
                with self.subTest(keep=keep, candidate=candidate["candidate_id"], variant=candidate["variant"]):
                    audit = self.audit(candidate) if candidate["origin"] == "autonomous_search" else None
                    result = self.score(candidate, hidden=hidden, trajectory_audit=audit)
                    self.assertEqual(result["reconstruction"]["status"], "full_reconstruction")
                    self.assertEqual((result["reconstruction"]["hidden_arity"], result["reconstruction"]["candidate_arity"]), (1, 1))
                    self.assertEqual(result["final_class"], "unknown")
                    self.assertFalse(result["counts_as_search_success"])
                    self.assertIn("hidden_statement_differs_from_fixed_source", result["reason_codes"])
                    self.assertIn(code, result["reason_codes"])
                    # 结果自己的逐跳记录也看得出两条变成了一条。
                    self.assertEqual(result["hop_trace"][0]["premise_names"], [A, B])
                    self.assertEqual(len(result["hop_trace"][1]["premise_names"]), 1)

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
        # 顺序与固定源不同，不晋升；带上变体标签也一样。
        self.assertEqual(result["final_class"], "unknown")
        self.assertIn("candidate_premises_differ_from_fixed_source", result["reason_codes"])
        labelled = self.score(reseal(swapped, "candidate_sha256", variant={"operator": "slot_override", "from": "x"}))
        self.assertEqual(labelled["final_class"], "unknown")
        self.assertIn("candidate_variant_not_fixed_source", labelled["reason_codes"])

    def test_names_must_pair_with_the_same_texts_as_in_the_hidden_record(self) -> None:
        """前提名不变、文本互换：按名字对回来的来源会张冠李戴，所以不采用，也不点名任何缺项。"""
        a, b = self.base["premises"]
        crossed = reseal(self.base, "candidate_sha256", candidate_id="t-crossed",
                         premises=[a | {"text": b["text"]}, b | {"text": a["text"]}])
        for ev in (self.full, evidence.evidence_item(self.bundle, "k3-before-evidence")):
            result = self.score(crossed, ev=ev)
            self.assertEqual(result["reconstruction"]["status"] in ("full_reconstruction", "unsupported_premise_source"), True)
            self.assertEqual((result["final_class"], result["reason_codes"]), ("unknown", ["premise_names_differ_from_hidden"]))
            self.assertEqual(result["missing_items"], [])
        # 带声明的候选只把前提名换掉也一样：它的名字应当就是这条声明的 binder 名，对不上就不采用。
        renamed = reseal(self.base, "candidate_sha256", candidate_id="t-declared-renamed",
                         premises=[a | {"name": "p0"}, b | {"name": "p1"}])
        result = self.score(renamed)
        self.assertEqual((result["final_class"], result["reason_codes"]), ("unknown", ["premise_names_differ_from_hidden"]))
        self.assertEqual({h["hop"]: h for h in result["hop_trace"]}["relation_evidence"]["aligned_by"], "premise_name")

    def test_free_statements_are_aligned_by_premise_text_not_by_binder_name(self) -> None:
        """回归（复核意见 F2）：没有声明的自由陈述按前提文本对到隐藏记录的前提，前提名与顺序不参与。

        原来只按前提名取轨迹：与隐藏引理逐字相同、只是 binder 名不同的自由陈述，交给正式判据的“可推出”集合是空的，
        判据的原始状态成了 `unsupported_premise_source`，结论停在 `unknown`。这里的自由陈述都是合成的。
        """
        texts = [p["text"] for p in self.record["premises"]]
        cases = {
            "hidden-names": [(A, texts[0]), (B, texts[1])],
            "other-names": [("bridge_premise_0", texts[0]), ("bridge_premise_1", texts[1])],
            "hidden-names-on-the-other-texts": [(B, texts[0]), (A, texts[1])],
            "other-order": [("q", texts[1]), ("p", texts[0])],
        }
        for label, premises in cases.items():
            with self.subTest(names=label):
                result = self.score(self.free(f"t-free-{label}", premises=premises, origin="planted"))
                self.assertEqual((result["final_class"], result["reason_codes"]), ("accepted", ["e1_full_reconstruction"]))
                self.assertEqual(result["reconstruction"]["status"], "full_reconstruction")
                self.assertEqual(result["reconstruction"]["missing_premises"], [])
                hop = {h["hop"]: h for h in result["hop_trace"]}
                self.assertEqual(hop["relation_evidence"]["aligned_by"], "normalized_premise_text")
                self.assertEqual(hop["relation_evidence"]["premise_names"], [name for name, _ in premises])
                self.assertEqual(hop["reconstruction_input"]["derivable_premises"], 2)
                # 每条前提取到的是与它同文本的那条隐藏前提的轨迹，不是与它同名的那条。
                by_text = {p["text"]: p["source"] for p in result["premise_trace"]}
                self.assertEqual((by_text[texts[0]]["path"], by_text[texts[0]]["source"]), (f"/{A}", "local_hypothesis"))
                self.assertEqual((by_text[texts[1]]["path"], by_text[texts[1]]["source_name"]), (f"/{B}", evidence.SQUARE_TO_CUBE))
                self.assertEqual(result["evidence"]["extra_trace_paths"], [])
                self.assertEqual(result["recheck"]["blocks_promotion"], [])
                self.assertFalse(result["counts_as_search_success"])  # 预置标签，永远不算搜索成功
        # 来源缺失时，判据的原始状态与点名的缺项也不再受前提名影响：缺的那条按候选自己的名字点名。
        gap = self.score(self.free("t-free-gap", premises=cases["other-names"], origin="planted"),
                         ev=evidence.evidence_item(self.bundle, "k3-before-evidence"))
        self.assertEqual((gap["final_class"], gap["reconstruction"]["status"]), ("rejected", "unsupported_premise_source"))
        self.assertEqual([(m["name"], m["kind"]) for m in gap["missing_items"]], [("bridge_premise_1", "source_absent")])
        self.assertEqual(len(gap["reconstruction"]["missing_premises"]), 1)

        # 没有放宽别的：文本不同的自由陈述照旧被正式判据拒绝，对不上的那条前提没有轨迹路径。
        wrong = self.score(self.free("t-free-wrong-text", origin="planted",
                                     premises=[("p0", texts[0]), ("p1", "D.mul lam lam = D.zero")]))
        self.assertEqual((wrong["final_class"], wrong["reason_codes"]), ("rejected", ["e1_premise_mismatch"]))
        self.assertEqual([(p["source"]["path"], p["source"]["status"]) for p in wrong["premise_trace"]],
                         [(f"/{A}", "discharged"), (None, "not_evaluated")])
        # 与回执的绑定也照旧拦着它（自由陈述与隐藏记录按不看前提名的陈述摘要比较）。
        self.assertEqual(wrong["recheck"]["blocks_promotion"], ["candidate_statement_differs_from_fixed_source"])
        single = self.score(self.free("t-free-single", premises=[("only", texts[0])], origin="planted"))
        self.assertEqual((single["final_class"], single["reason_codes"]), ("rejected", ["e1_partial_premise_match"]))
        self.assertEqual([(m["name"], m["kind"]) for m in single["missing_items"]], [(B, "omitted_by_candidate")])
        self.assertEqual(single["recheck"]["blocks_promotion"], ["candidate_statement_differs_from_fixed_source"])
        # 两条前提文本相同时对不出一一对应：不猜，记未知。
        twin = self.score(self.free("t-free-twin", premises=[("p0", texts[0]), ("p1", texts[0])], origin="planted"))
        self.assertEqual((twin["final_class"], twin["reason_codes"]), ("unknown", ["premise_text_collision"]))
        self.assertEqual([p["source"]["path"] for p in twin["premise_trace"]], [None, None])
        # 不看前提名的摘要只用在自由陈述上：它不分前提名与顺序，带名字的摘要分。
        swapped = self.free("t-free-digest", premises=cases["other-order"])
        self.assertEqual(cand.unnamed_statement_sha256(swapped), cand.unnamed_statement_sha256(self.hidden))
        self.assertNotEqual(cand.statement_sha256(swapped), cand.statement_sha256(self.hidden))
        self.assertNotEqual(cand.unnamed_statement_sha256(self.free("t-free-digest-2", premises=[("p0", texts[0])])),
                            cand.unnamed_statement_sha256(self.hidden))
        with self.assertRaises(HopError):  # 两条候选前提不能对到同一条轨迹路径
            evidence.premise_sources(["p0", "p1"], self.full["item"], [A, A])

    def test_identifier_matcher_finds_whole_lean_identifiers_only(self) -> None:
        """前提名有没有被文本引用，按完整的标识符记号判断。Lean 的标识符可以带点、撇号、下划线与 Unicode 字母。"""
        cases = {
            # 文本 → 是不是引用了 `h1`
            "h1": True, "P h1": True, "(h1)": True, "Q h1 x": True, "¬h1": True, "@h1 x": True, "f (g h1)": True,
            "h1.symm": True, "h1.1": True, "(h1).2": True, "h1.symm ▸ rfl": True, "a ∧ h1": True, "«h1»": True,
            "h1!": True, "h1?": True,  # 在 Lean 里是别的标识符；宁可多报
            # 回归（复核意见 F3）：Python 的 `\w` 把下面这些字符当字母数字，Lean 不把它们当标识符字符，引用的就是 `h1`。
            "Q h1ᶜ": True, "Q h1ᵀ": True, "Q h1²": True, "Q h1ᵒᵖ": True, "Q h1ᵒᵈ": True, "Q h1ᴴ": True, "Q h1ˣ": True,
            "Q λh1": True, "Πh1": True, "Σh1": True, "h1⁻¹": True, "h1ⁿ": True, "h1я": True, "h1✝": True,
            # 前面是点、但点不跟在标识符字符之后：说不准，多报。
            ".h1": True, "(f x).h1": True, "a...h1": True, "⟨a, b⟩.h1": True,
            "h1é": False, "h1ₐ": False, "ℓh1": False, "h1ⱼ": False, "x1.h1": False,  # 这些在 Lean 里确是标识符字符
            "h10": False, "h1'": False, "h1''": False, "h1_x": False, "xh1": False, "x_h1": False, "x'h1": False,
            "foo.h1": False, "Foo.Bar.h1": False, "x.h1.symm": False, "αh1": False, "h1α": False, "h1₂": False,
            "h 1": False, "": False, "P h2": False,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertIs(cand.mentions_identifier(text, "h1"), expected)
        # Unicode 名字同理：下标数字是标识符的一部分。
        self.assertTrue(cand.mentions_identifier("P h₁ ∧ q", "h₁"))
        self.assertFalse(cand.mentions_identifier("P h₁₀ ∧ q", "h₁"))
        self.assertTrue(cand.mentions_identifier("f hα.le", "hα"))
        self.assertFalse(cand.mentions_identifier("f hαβ", "hα"))
        self.assertTrue(cand.mentions_identifier("P h1", "«h1»"))  # `«h1»` 与 `h1` 是同一个标识符
        self.assertTrue(cand.mentions_identifier("P x", "«»"))  # 去掉引号后是空名字：没法核对，算引用

        def doc(premises, conclusion, lets=()):
            return {"premises": [{"name": n, "text": t} for n, t in premises], "conclusion": conclusion, "let_bindings": list(lets)}

        # 交叉比较：一边的名字出现在另一边的文本里也算；let 绑定代入之前、之后的文本都查。
        self.assertEqual(cand.referenced_premise_names(doc([("h1", "A"), ("h2", "B")], "C")), [])
        self.assertEqual(cand.referenced_premise_names(doc([("h1", "A"), ("h2", "P h1")], "C")), ["h1"])
        self.assertEqual(cand.referenced_premise_names(doc([("h1", "A"), ("h2", "B")], "Q h2.symm h1")), ["h1", "h2"])
        self.assertEqual(cand.referenced_premise_names(doc([("h1", "A")], "C"), doc([("p", "A")], "R h1")), ["h1"])
        self.assertEqual(cand.referenced_premise_names(doc([("h1", "A")], "C"), doc([("A", "A")], "C")), ["A"])
        self.assertEqual(cand.referenced_premise_names(doc([("h1", "A")], "R t", [{"name": "t", "value_text": "g h1"}])), ["h1"])
        self.assertEqual(cand.referenced_premise_names(doc([("t", "A")], "R t", [{"name": "t", "value_text": "c"}])), ["t"])
        # 不是普通标识符的前提名没法按记号核对：一律算被引用。
        for odd in ("h 1", "h1.symm", "h1!", "a✝", "1h", " h1", "h1 ", "«h 1»", "h1ᶜ", "h²", "λh", "hя"):
            with self.subTest(name=odd):
                self.assertEqual(cand.referenced_premise_names(doc([(odd, "A")], "C")), [odd])
        for plain in ("h1", "h_lam_zeta", "_h", "h'", "hα", "h₁", "«h1»", "bridge_premise_0"):
            with self.subTest(name=plain):
                self.assertEqual(cand.referenced_premise_names(doc([(plain, "A")], "C")), [])

    def test_free_statement_whose_text_refers_to_a_premise_name_is_bound_by_name(self) -> None:
        """回归：文本写到前提名时，不看前提名的比较不成立，自由陈述退回按名字的精确绑定。

        隐藏引理 `(h1 : A) (h2 : B) (h3 : P h1) : Q h1` 与 `(h1 : B) (h2 : A) (h3 : P h1) : Q h1` 是两条不同的陈述，
        而前提文本的多重集与结论文本逐字相同。原来自由陈述只按文本比较，后一条会被当成隐藏引理通过。全部是合成输入。
        """
        code = scoring.NAME_REFERENCE_CODE
        self.assertEqual(code, "free_statement_references_premise_name")
        hidden, receipt, ev = self.dependent()
        named = [("h1", "A"), ("h2", "B"), ("h3", "P h1")]
        permuted = [("h1", "B"), ("h2", "A"), ("h3", "P h1")]

        def score(candidate: dict, **kw) -> dict:
            return scoring.score_candidate(hidden, candidate, ev, receipt, **kw)

        def hop(result: dict) -> dict:
            return {h["hop"]: h for h in result["hop_trace"]}["relation_evidence"]

        # 名字与隐藏记录逐对相同：按名字绑定、按名字对齐，照常通过。
        same = score(self.free_like("t-dep-same", named, "Q h1"))
        self.assertEqual((same["final_class"], same["reason_codes"]), ("accepted", ["e1_full_reconstruction"]))
        self.assertEqual((hop(same)["aligned_by"], hop(same)["trace_paths"], hop(same)["referenced_premise_names"]),
                         ("premise_name", ["/h1", "/h2", "/h3"], ["h1"]))
        self.assertEqual(same["recheck"]["blocks_promotion"], [])

        # 名字在前提之间对调：文本的多重集与结论不变，不看前提名的摘要相同，陈述已是另一条。不通过，原因码点明。
        swapped = self.free_like("t-dep-permuted", permuted, "Q h1")
        self.assertEqual(cand.unnamed_statement_sha256(swapped), cand.unnamed_statement_sha256(hidden))
        self.assertNotEqual(cand.statement_sha256(swapped), cand.statement_sha256(hidden))
        self.assertEqual(cand.free_statement_binding(hidden, swapped),
                         {"mode": "not_aligned", "referenced_premise_names": ["h1"], "same_statement": False,
                          "blocked_by": "premise_name_reference", "omitted_term_markers": [], "let_binding_conflicts": []})
        result = score(swapped)
        self.assertEqual((result["final_class"], result["reason_codes"]), ("unknown", [code]))
        self.assertEqual(result["recheck"]["blocks_promotion"], [code])
        self.assertEqual((hop(result)["aligned_by"], hop(result)["trace_paths"], hop(result)["referenced_premise_names"]),
                         ("not_aligned", [None, None, None], ["h1"]))
        self.assertEqual([p["source"]["status"] for p in result["premise_trace"]], ["not_evaluated"] * 3)
        self.assertEqual(result["missing_items"], [])
        # 标成自主搜索并带上有效的轨迹审计也一样，不计入搜索成功。
        searched = self.free_like("t-dep-permuted-searched", permuted, "Q h1", origin="autonomous_search")
        audited = score(searched, trajectory_audit=self.audit(searched))
        self.assertEqual((audited["final_class"], audited["reason_codes"], audited["counts_as_search_success"]), ("unknown", [code], False))

        # 这条用例守着的就是那个误收：把“有没有引用前提名”的判断换成恒为没有，对调后的陈述在别的各关都通过。
        with mock.patch.object(cand, "referenced_premise_names", lambda *_docs: []):
            unguarded = score(swapped)
            unguarded_searched = score(searched, trajectory_audit=self.audit(searched))
        self.assertEqual((unguarded["final_class"], unguarded["reason_codes"]), ("accepted", ["e1_full_reconstruction"]))
        self.assertTrue(unguarded_searched["counts_as_search_success"])
        # 两处各自拦得住：只去掉计分主路径上的那一处，回执绑定仍不放行；反过来也一样。
        gate = scoring._recheck_gate
        with mock.patch.object(scoring, "_recheck_gate", lambda h, c, r, _b: gate(h, c, r, cand.free_statement_binding(h, c))), \
                mock.patch.object(scoring, "free_statement_binding",
                                  lambda h, c: dict(BY_TEXT_UNGUARDED)):
            by_gate = score(swapped)
        self.assertEqual((by_gate["final_class"], by_gate["reason_codes"]), ("unknown", [code]))
        with mock.patch.object(scoring, "_recheck_gate", lambda h, c, r, _b: gate(h, c, r, dict(BY_TEXT_UNGUARDED))):
            by_main = score(swapped)
        self.assertEqual((by_main["final_class"], by_main["reason_codes"], by_main["recheck"]["blocks_promotion"]), ("unknown", [code], []))

        # 顺序也算：依赖型假设只能引用排在它前面的前提，名字与文本逐对相同而顺序不同的不是同一条。
        reordered = score(self.free_like("t-dep-reordered", [named[1], named[0], named[2]], "Q h1"))
        self.assertEqual((reordered["final_class"], reordered["reason_codes"]), ("unknown", [code]))
        # 文本不同时也不拒绝：把被引用的前提整体换名，得到的是同一条陈述，写出来的文本却不同。不下结论。
        renamed = score(self.free_like("t-dep-alpha", [("x", "A"), ("y", "B"), ("z", "P x")], "Q x"))
        self.assertEqual((renamed["final_class"], renamed["reason_codes"], renamed["missing_items"]), ("unknown", [code], []))
        self.assertEqual(hop(renamed)["referenced_premise_names"], ["h1", "x"])
        shorter = score(self.free_like("t-dep-shorter", [("h1", "A"), ("h3", "P h1")], "Q h1"))
        self.assertEqual((shorter["final_class"], shorter["reason_codes"]), ("unknown", [code]))
        other = score(self.free_like("t-dep-other-conclusion", named, "Q h2"))
        self.assertEqual((other["final_class"], other["reason_codes"]), ("unknown", [code]))
        # 没有回执时，结论仍是这个原因码，另把回执的缺口一并写出。
        bare = scoring.score_candidate(hidden, swapped, ev, None)
        self.assertEqual((bare["final_class"], bare["reason_codes"]), ("unknown", [code, "fixed_source_recheck_missing"]))

        # 引用可以只出现在结论里，也可以写成取字段的样子。
        # 后四种是回归（复核意见 F3）：`ᶜ`、`ᵀ`、`²`、`λ` 在 Python 的 `\w` 里算字母数字，原来因此看不出 `h1` 被写到，对调后的陈述会通过。
        for label, premises, conclusion in (("conclusion-only", (("h1", "A"), ("h2", "B")), "Q h1"),
                                            ("projection", (("h1", "A"), ("h2", "B"), ("h3", "P h1.symm")), "C"),
                                            ("nested", (("h1", "A"), ("h2", "B"), ("h3", "P (f h2.1)")), "C"),
                                            ("postfix-complement", (("h1", "A"), ("h2", "B")), "Q h1ᶜ"),
                                            ("postfix-transpose", (("h1", "A"), ("h2", "B"), ("h3", "P h1ᵀ")), "C"),
                                            ("superscript", (("h1", "A"), ("h2", "B")), "Q h1²"),
                                            ("lambda", (("h1", "A"), ("h2", "B")), "Q λh1")):
            with self.subTest(reference=label):
                h, r, e = self.dependent(premises, conclusion)
                exact = scoring.score_candidate(h, self.free_like(f"t-dep-{label}-same", premises, conclusion), e, r)
                self.assertEqual((exact["final_class"], hop(exact)["aligned_by"]), ("accepted", "premise_name"))
                crossed = [(premises[1][0], premises[0][1]), (premises[0][0], premises[1][1]), *premises[2:]]
                wrong = scoring.score_candidate(h, self.free_like(f"t-dep-{label}-crossed", crossed, conclusion), e, r)
                self.assertEqual((wrong["final_class"], wrong["reason_codes"]), ("unknown", [code]))

    def test_free_statement_without_a_name_reference_is_still_aligned_by_text(self) -> None:
        """没有放过头，也没有收过头：文本不引用任何前提名时，前提名与顺序照旧不参与；候选自己起的名字撞上文本里的标识符时按引用处理。"""
        code = scoring.NAME_REFERENCE_CODE
        # 文本里只有形似前提名的别的标识符（`h10`、`h1'`、`foo.h1`）：不算引用，换了名字与顺序的自由陈述照旧通过。
        premises = (("h1", "A"), ("h2", "R h10 h1' foo.h1"))
        hidden, receipt, ev = self.dependent(premises, "C")
        self.assertEqual(cand.referenced_premise_names(hidden), [])
        result = scoring.score_candidate(hidden, self.free_like("t-lookalike", [("q", premises[1][1]), ("p", "A")], "C"), ev, receipt)
        self.assertEqual((result["final_class"], result["reason_codes"]), ("accepted", ["e1_full_reconstruction"]))
        hop = {h["hop"]: h for h in result["hop_trace"]}["relation_evidence"]
        self.assertEqual((hop["aligned_by"], hop["trace_paths"]), ("normalized_premise_text", ["/h2", "/h1"]))
        self.assertNotIn("referenced_premise_names", hop)

        # 真实的 k3 隐藏记录（文本不写前提名）：换名字、换顺序的自由陈述照旧通过，逐跳记录里没有引用这一项。
        texts = [p["text"] for p in self.record["premises"]]
        self.assertEqual(cand.referenced_premise_names(self.hidden), [])
        for label, names in {"other-names": ("bridge_premise_0", "bridge_premise_1"), "hidden-names-crossed": (B, A),
                             "primed": ("h'", "h''"), "unicode": ("hα", "h₁")}.items():
            with self.subTest(names=label):
                free = self.free(f"t-noref-{label}", premises=list(zip(names, texts)))
                self.assertEqual(cand.free_statement_binding(self.hidden, free), BY_TEXT_UNGUARDED)
                accepted = self.score(free, trajectory_audit=self.audit(free))
                self.assertEqual((accepted["final_class"], accepted["reason_codes"], accepted["counts_as_search_success"]),
                                 ("accepted", ["e1_full_reconstruction"], True))
                hop = {h["hop"]: h for h in accepted["hop_trace"]}["relation_evidence"]
                self.assertEqual(hop["aligned_by"], "normalized_premise_text")
                self.assertNotIn("referenced_premise_names", hop)
        # 候选拿陈述里出现的标识符当前提名（在 Lean 里这个前提会遮住后面文本里的同名变量）：按引用处理，不通过。
        for label, name in {"free-variable": "lam", "quoted-free-variable": "«lam»", "structure-variable": "D",
                            "not-an-identifier": "h 1", "dotted": "D.mul"}.items():
            with self.subTest(candidate_name=label):
                free = self.free(f"t-shadow-{label}", premises=[(name, texts[0]), ("q", texts[1])], origin="planted")
                shadowed = self.score(free)
                self.assertEqual((shadowed["final_class"], shadowed["reason_codes"]), ("unknown", [code]))
                self.assertEqual(shadowed["recheck"]["blocks_promotion"], [code])
        # 带声明的候选不走这条规则：它本来就按名字与回执逐项绑定。
        declared = self.score()
        self.assertEqual(declared["final_class"], "accepted")
        self.assertNotIn("referenced_premise_names", {h["hop"]: h for h in declared["hop_trace"]}["relation_evidence"])

    def test_free_statement_with_a_term_the_text_does_not_spell_out_is_never_bound(self) -> None:
        """回归（复核意见 F1）：文本里有没写出来的项时，自由陈述一律不下结论，名字逐对相同也不行。

        内核文本用 Lean 的缺省选项打印，不是单个名字的证明项都印成 `⋯`：`h3 : P h1.symm` 印出来是 `h3 : P ⋯`
        （槽位工具链上的实际输出见 `test_slot_lean_agrees_on_identifier_characters_and_elides_proof_terms`）。
        文本里没有前提名，按记号查不到引用；把名字在前提之间对调后的另一条陈述原来会被当成隐藏引理通过。全部是合成输入。
        """
        code = scoring.OMITTED_TERM_CODE
        self.assertEqual(code, "free_statement_text_omits_a_term")
        named = (("h1", "1 = 2"), ("h2", "3 = 4"), ("h3", "P ⋯"))
        permuted = [("h1", "3 = 4"), ("h2", "1 = 2"), ("h3", "P ⋯")]
        hidden, receipt, ev = self.dependent(named, "Q ⋯")

        def score(candidate: dict, **kw) -> dict:
            return scoring.score_candidate(hidden, candidate, ev, receipt, **kw)

        def hop(result: dict) -> dict:
            return {h["hop"]: h for h in result["hop_trace"]}["relation_evidence"]

        # 按记号查，文本里确实没有任何前提名；不看前提名的摘要也相同。原来就凭这两点通过。
        swapped = self.free_like("t-elided-permuted", permuted, "Q ⋯")
        self.assertEqual(cand.referenced_premise_names(hidden, swapped), [])
        self.assertEqual(cand.unnamed_statement_sha256(swapped), cand.unnamed_statement_sha256(hidden))
        self.assertEqual(cand.free_statement_binding(hidden, swapped), {
            "mode": "not_aligned", "same_statement": False, "blocked_by": "omitted_term", "referenced_premise_names": [],
            "omitted_term_markers": ["⋯"], "let_binding_conflicts": []})
        result = score(swapped)
        self.assertEqual((result["final_class"], result["reason_codes"]), ("unknown", [code]))
        self.assertEqual(result["recheck"]["blocks_promotion"], [code])
        self.assertEqual((hop(result)["aligned_by"], hop(result)["trace_paths"], hop(result)["omitted_term_markers"]),
                         ("not_aligned", [None, None, None], ["⋯"]))
        self.assertNotIn("referenced_premise_names", hop(result))
        self.assertEqual([p["source"]["status"] for p in result["premise_trace"]], ["not_evaluated"] * 3)
        searched = self.free_like("t-elided-permuted-searched", permuted, "Q ⋯", origin="autonomous_search")
        audited = score(searched, trajectory_audit=self.audit(searched))
        self.assertEqual((audited["final_class"], audited["reason_codes"], audited["counts_as_search_success"]), ("unknown", [code], False))
        # 这条用例守着的就是那个误收：把“有没有没写出来的项”换成恒为没有，对调后的陈述在别的各关都通过。
        with mock.patch.object(cand, "omitted_term_markers", lambda *_docs: []):
            unguarded = score(swapped)
            unguarded_searched = score(searched, trajectory_audit=self.audit(searched))
        self.assertEqual((unguarded["final_class"], unguarded["reason_codes"]), ("accepted", ["e1_full_reconstruction"]))
        self.assertTrue(unguarded_searched["counts_as_search_success"])
        # 回执绑定与计分主路径各自拦得住。
        gate = scoring._recheck_gate
        with mock.patch.object(scoring, "_recheck_gate", lambda h, c, r, _b: gate(h, c, r, cand.free_statement_binding(h, c))), \
                mock.patch.object(scoring, "free_statement_binding", lambda h, c: dict(BY_TEXT_UNGUARDED)):
            by_gate = score(swapped)
        self.assertEqual((by_gate["final_class"], by_gate["reason_codes"]), ("unknown", [code]))
        with mock.patch.object(scoring, "_recheck_gate", lambda h, c, r, _b: gate(h, c, r, dict(BY_TEXT_UNGUARDED))):
            by_main = score(swapped)
        self.assertEqual((by_main["final_class"], by_main["reason_codes"], by_main["recheck"]["blocks_promotion"]), ("unknown", [code], []))

        # 名字、文本、顺序都与隐藏记录相同也不通过：`P ⋯` 里省掉的可以是 `h1.symm`，也可以是 `h2.symm`，文本分不出来。
        same = score(self.free_like("t-elided-same", named, "Q ⋯"))
        self.assertEqual((same["final_class"], same["reason_codes"]), ("unknown", [code]))
        # 只有一边带记号也一样（另一边把那一项写了出来，这时前提名也被写到；先报没写出来的项）。文本不同，但不拒绝。
        spelled = score(self.free_like("t-elided-spelled-out", (("h1", "1 = 2"), ("h2", "3 = 4"), ("h3", "P h1.symm")), "Q h1.symm"))
        self.assertEqual((spelled["final_class"], spelled["reason_codes"], spelled["missing_items"]), ("unknown", [code], []))
        self.assertEqual((hop(spelled)["omitted_term_markers"], hop(spelled)["referenced_premise_names"]), (["⋯"], ["h1"]))
        h, r, e = self.dependent((("h1", "1 = 2"), ("h2", "3 = 4"), ("h3", "P h1")), "C")
        one_sided = scoring.score_candidate(h, self.free_like("t-elided-candidate-only", named, "C"), e, r)
        self.assertEqual((one_sided["final_class"], one_sided["reason_codes"]), ("unknown", [code]))
        # 没有回执时，结论仍是这个原因码，另把回执的缺口一并写出。
        bare = scoring.score_candidate(hidden, swapped, ev, None)
        self.assertEqual((bare["final_class"], bare["reason_codes"]), ("unknown", [code, "fixed_source_recheck_missing"]))

        # 其余几种“没写出来的项”：待填的洞、元变量、策略块、按类型找假设、sorry、省略号。各自去掉把关就会误收。
        markers = {"P …": "…", "P a ... b": "..", "{ s with .. }": "..", "P _": "_", "P ⟨_, rfl⟩": "_", "P ?m.5": "?", "P ?_": "?",
                   "P (by assumption)": "by", "P (by simp [*])": "by", "P ‹1 = 2›": "‹›", "P sorry": "sorry"}
        for text, marker in markers.items():
            with self.subTest(text=text):
                premises = (("h1", "1 = 2"), ("h2", "3 = 4"), ("h3", text))
                h, r, e = self.dependent(premises, "C")
                self.assertEqual((cand.omitted_term_markers(h), cand.referenced_premise_names(h)), ([marker], []))
                crossed = self.free_like(f"t-omitted-{marker}", [("h1", "3 = 4"), ("h2", "1 = 2"), ("h3", text)], "C")
                wrong = scoring.score_candidate(h, crossed, e, r)
                self.assertEqual((wrong["final_class"], wrong["reason_codes"]), ("unknown", [code]))
                with mock.patch.object(cand, "omitted_term_markers", lambda *_docs: []):
                    self.assertEqual(scoring.score_candidate(h, crossed, e, r)["final_class"], "accepted")
        # 没有收过头：形似这些记号的普通写法不算，换了名字与顺序的自由陈述照旧按文本通过。
        plain = "R x_1 _y y_ (xs.get? i) xs[i]? by_parts x.by sorry_x standby (a.b c)"
        premises = (("h1", "A"), ("h2", plain))
        h, r, e = self.dependent(premises, "C")
        self.assertEqual(cand.omitted_term_markers(h), [])
        accepted = scoring.score_candidate(h, self.free_like("t-omitted-lookalike", [("q", plain), ("p", "A")], "C"), e, r)
        self.assertEqual((accepted["final_class"], hop(accepted)["aligned_by"]), ("accepted", "normalized_premise_text"))
        self.assertNotIn("omitted_term_markers", hop(accepted))
        # 真实的 k3 隐藏记录与证据包里的声明都没有这些记号（报告里另有现算的扫描）。
        self.assertEqual(cand.omitted_term_markers(self.hidden), [])
        self.assertNotIn("⋯", json.dumps(self.bundle, ensure_ascii=False))

    def test_free_statement_is_not_compared_through_let_bindings_that_touch_premises(self) -> None:
        """回归（复核意见 F2）：自由陈述自己带的 let 绑定不参与比较；隐藏记录的 let 绑定碰到前提时也不比较。

        let 绑定写在陈述的冒号之后，只管结论。`self_contained` 是整词文本替换，对前提文本也照样替换：
        候选的前提 `h3 : P h1` 加上 `let h1 := h2`，代入后与隐藏记录的 `h3 : P h2` 逐字相同、带名字的摘要也相同，
        原来就这样按名字绑定通过了，而它说的是 `P h1`。全部是合成输入。
        """
        code = scoring.LET_BINDING_CODE
        self.assertEqual(code, "free_statement_let_binding_not_comparable")

        def hop(result: dict) -> dict:
            return {h["hop"]: h for h in result["hop_trace"]}["relation_evidence"]

        def unguarded(hidden: dict, candidate: dict, ev: dict, receipt: dict) -> str:
            with mock.patch.object(cand, "let_binding_conflicts", lambda *_docs: []):
                return scoring.score_candidate(hidden, candidate, ev, receipt)["final_class"]

        # 1. 候选的 let 绑定名与前提名相同，把前提文本里的 `h1` 改写成了 `(h2)`。
        hidden, receipt, ev = self.dependent((("h1", "A"), ("h2", "B"), ("h3", "P h2")), "C")
        shadow = self.free_like("t-let-shadow", [("h1", "A"), ("h2", "B"), ("h3", "P h1")], "C", lets=[{"name": "h1", "value_text": "h2"}])
        self.assertEqual(cand.self_contained(shadow)["premises"][2], "P (h2)")
        self.assertEqual(cand.statement_sha256(shadow), cand.statement_sha256(hidden))  # 原来凭这个通过
        self.assertEqual(cand.free_statement_binding(hidden, shadow), {
            "mode": "not_aligned", "same_statement": False, "blocked_by": "let_binding", "referenced_premise_names": ["h1", "h2"],
            "omitted_term_markers": [], "let_binding_conflicts": ["candidate_let:h1"]})
        result = scoring.score_candidate(hidden, shadow, ev, receipt)
        self.assertEqual((result["final_class"], result["reason_codes"]), ("unknown", [code]))
        self.assertEqual(result["recheck"]["blocks_promotion"], [code])
        self.assertEqual((hop(result)["aligned_by"], hop(result)["trace_paths"], hop(result)["let_binding_conflicts"]),
                         ("not_aligned", [None, None, None], ["candidate_let:h1"]))
        self.assertEqual(unguarded(hidden, shadow, ev, receipt), "accepted")
        searched = self.free_like("t-let-shadow-searched", [("h1", "A"), ("h2", "B"), ("h3", "P h1")], "C",
                                  origin="autonomous_search", lets=[{"name": "h1", "value_text": "h2"}])
        audited = scoring.score_candidate(hidden, searched, ev, receipt, trajectory_audit=self.audit(searched))
        self.assertEqual((audited["final_class"], audited["reason_codes"], audited["counts_as_search_success"]), ("unknown", [code], False))
        # 回执绑定与计分主路径各自拦得住。
        gate = scoring._recheck_gate
        with mock.patch.object(scoring, "_recheck_gate", lambda h, c, r, _b: gate(h, c, r, cand.free_statement_binding(h, c))), \
                mock.patch.object(scoring, "free_statement_binding", lambda h, c: dict(BY_TEXT_UNGUARDED)):
            by_gate = scoring.score_candidate(hidden, shadow, ev, receipt)
        self.assertEqual((by_gate["final_class"], by_gate["reason_codes"]), ("unknown", [code]))
        with mock.patch.object(scoring, "_recheck_gate", lambda h, c, r, _b: gate(h, c, r, dict(BY_TEXT_UNGUARDED))):
            by_main = scoring.score_candidate(hidden, shadow, ev, receipt)
        self.assertEqual((by_main["final_class"], by_main["reason_codes"], by_main["recheck"]["blocks_promotion"]), ("unknown", [code], []))

        # 2. 没有任何前提名被写到时也一样：候选的 let 把前提 `X t` 改写成 `X (c)`，与隐藏记录的 `X c` 归一化后相同。
        hidden, receipt, ev = self.dependent((("p", "X c"),), "C")
        rewritten = self.free_like("t-let-in-premise", [("p", "X t")], "C", lets=[{"name": "t", "value_text": "c"}])
        self.assertEqual(cand.referenced_premise_names(hidden, rewritten), [])
        self.assertEqual(cand.unnamed_statement_sha256(rewritten), cand.unnamed_statement_sha256(hidden))
        result = scoring.score_candidate(hidden, rewritten, ev, receipt)
        self.assertEqual((result["final_class"], result["reason_codes"], hop(result)["let_binding_conflicts"]),
                         ("unknown", [code], ["candidate_let:t"]))
        self.assertEqual(unguarded(hidden, rewritten, ev, receipt), "accepted")
        # 3. 自由陈述带的 let 只碰结论、甚至根本没用上，也不比较：它是候选自己交来的改写规则，陈述应当写全。
        hidden, receipt, ev = self.dependent((("h1", "A"), ("h2", "B")), "Q c")
        for label, conclusion, lets in (("conclusion-only", "Q t", [{"name": "t", "value_text": "c"}]),
                                        ("unused", "Q c", [{"name": "t", "value_text": "d"}])):
            with self.subTest(candidate_let=label):
                free = self.free_like(f"t-let-{label}", [("h1", "A"), ("h2", "B")], conclusion, lets=lets)
                result = scoring.score_candidate(hidden, free, ev, receipt)
                self.assertEqual((result["final_class"], result["reason_codes"]), ("unknown", [code]))
        # 真实的 k3 隐藏记录，自由陈述把它的三个 let 绑定与未代入的结论原样照抄：同样不比较。写全的那一条照旧通过。
        copied = cand.validate_candidate(reseal(self.free("t-let-copied", conclusion=self.record["conclusion"]["text"], origin="planted"),
                                                "candidate_sha256", let_bindings=self.record["let_bindings"]))
        self.assertEqual(cand.statement_sha256(copied), cand.statement_sha256(self.hidden))
        self.assertEqual((self.score(copied)["final_class"], self.score(copied)["reason_codes"]), ("unknown", [code]))
        self.assertEqual(self.score(self.free("t-let-written-out", origin="planted"))["final_class"], "accepted")
        # `free_statement` 自己从不写 let 绑定；带 let 绑定的自由陈述仍通得过形状检查（不是契约错误，结论是未知）。
        self.assertEqual(self.free_like("t-let-none", [("h1", "A")], "C")["let_bindings"], [])

        # 4. 隐藏记录一侧：let 绑定不碰前提时照常代入后比较，自由陈述把结论写全就通过。
        harmless = [{"name": "t", "value_text": "c"}]
        hidden, receipt, ev = self.dependent((("h1", "A"), ("h2", "B")), "Q t", lets=harmless)
        self.assertEqual(cand.let_binding_conflicts(hidden), [])
        written_out = scoring.score_candidate(hidden, self.free_like("t-hidden-let-ok", [("y", "B"), ("x", "A")], "Q (c)"), ev, receipt)
        self.assertEqual((written_out["final_class"], hop(written_out)["aligned_by"]), ("accepted", "normalized_premise_text"))
        self.assertNotIn("let_binding_conflicts", hop(written_out))
        self.assertEqual((cand.let_binding_conflicts(self.hidden), [b["name"] for b in self.hidden["let_bindings"]]), ([], ["t1", "t2", "t3"]))
        #    碰到前提的三种情形都不比较。去掉把关，写成“代入后的样子”的自由陈述就会通过，而它与隐藏引理不是同一条。
        touching = {
            # 绑定名出现在前提文本里：隐藏引理的前提说的是 `X t`（这个 t 不是冒号后面的 let），代入却把它写成 `X (c)`。
            "in-premise-text": ((("p", "X t"), ("q", "B")), "Q t", [("a", "X (c)"), ("b", "B")], "Q (c)",
                                ["hidden_let_in_premise_text:t"]),
            # 绑定名与前提名相同。
            "named-like-a-premise": ((("t", "A"), ("q", "B")), "C", [("a", "A"), ("b", "B")], "C",
                                     ["hidden_let_named_like_a_premise:t"]),
            # 整词替换的边界与 Lean 的记号边界不一致。`tᶜ` 在 Lean 里是对 t 取补，整词替换却把它当成一个词没有动：
            "postfix-not-replaced": ((("p", "A"), ("q", "B")), "Q tᶜ", [("a", "A"), ("b", "B")], "Q tᶜ",
                                     ["hidden_let_token_boundary_unclear:t"]),
            # `t?` 在 Lean 里是另一个标识符，整词替换却把里面的 t 换掉了：
            "other-identifier-replaced": ((("p", "A"), ("q", "B")), "Q t? t", [("a", "A"), ("b", "B")], "Q (c)? (c)",
                                          ["hidden_let_token_boundary_unclear:t"]),
            # 加引号的 `«t»` 与 t 是同一个标识符，替换之后引号还留着：
            "quoted": ((("p", "A"), ("q", "B")), "Q «t»", [("a", "A"), ("b", "B")], "Q «(c)»",
                       ["hidden_let_token_boundary_unclear:t"]),
        }
        self.assertEqual(cand.let_binding_conflicts({"premises": [], "conclusion": "Q u", "let_bindings": [
            {"name": "t", "value_text": "c"}, {"name": "u", "value_text": "g t t'"}, {"name": "v", "value_text": "h tᵀ"}]}),
            ["hidden_let_token_boundary_unclear:t"])  # 取值里的也查：`tᵀ` 不会被替换
        for label, (premises, conclusion, free_premises, free_conclusion, conflicts) in touching.items():
            with self.subTest(hidden_let=label):
                hidden, receipt, ev = self.dependent(premises, conclusion, lets=harmless)
                free = self.free_like(f"t-hidden-let-{label}", free_premises, free_conclusion)
                self.assertEqual(cand.let_binding_conflicts(hidden, free), conflicts)
                self.assertEqual(cand.let_binding_conflicts(hidden), conflicts)
                result = scoring.score_candidate(hidden, free, ev, receipt)
                self.assertEqual((result["final_class"], result["reason_codes"], hop(result)["let_binding_conflicts"]),
                                 ("unknown", [code], conflicts))
                self.assertEqual(unguarded(hidden, free, ev, receipt), "accepted")
        # 带声明的候选不走这条规则：它按声明、来源与回执逐项绑定，k3 的校准行带着三个 let 绑定照常通过。
        declared = self.score()
        self.assertEqual((declared["final_class"], len(self.base["let_bindings"])), ("accepted", 3))
        self.assertNotIn("let_binding_conflicts", hop(declared))

    @unittest.skipIf(LEAN_MISSING, f"Lean 槽位不可用，标识符字符与打印器省略的现场对照未运行：{LEAN_MISSING}")
    def test_slot_lean_agrees_on_identifier_characters_and_elides_proof_terms(self) -> None:
        """两条规则依据的 Lean 行为，在槽位工具链上现场核对（不读入任何模块，只用 `import Lean`）。

        - `candidate.LEAN_ID_FIRST` / `LEAN_ID_REST` 与 `Lean.isIdFirst` / `Lean.isIdRest` 在全部码位上相同；
        - 缺省选项的 `ppExpr`（内核文本就是这样打印的）把不是单个名字的证明项印成 `⋯`，单个名字照印；
        - 隐式的证明参数不留任何记号：这是仍然看不见的那一类，文档与报告里写明没有处理。
        """
        source = """import Lean
def ranges (p : Char → Bool) : String := Id.run do
  let mut out : Array String := #[]
  let mut start : Option Nat := none
  for i in [0:0x110001] do
    let ok := i < 0x110000 && !(0xD800 ≤ i && i ≤ 0xDFFF) && p (Char.ofNat i)
    match start, ok with
    | none, true => start := some i
    | some s, false => out := out.push s!"{s}-{i - 1}"; start := none
    | _, _ => pure ()
  return " ".intercalate out.toList
#eval IO.println s!"first: {ranges Lean.isIdFirst}"
#eval IO.println s!"rest: {ranges Lean.isIdRest}"
def P {a b : Nat} (_h : a = b) : Prop := True
def R {a b : Nat} {_h : a = b} : Prop := True
theorem probe (h1 : 1 = 2) (h2 : 3 = 4) (_h3 : P h1.symm) (_h4 : P h2) (_h5 : @R 1 2 h1) : P (Eq.trans h1 rfl) := trivial
open Lean Meta in
#eval show MetaM Unit from do
  forallTelescope (← getConstInfo ``probe).type fun xs c => do
    for x in xs do
      IO.println s!"{(← x.fvarId!.getDecl).userName} : {(← ppExpr (← inferType x)).pretty (width := 100000)}"
    IO.println s!"conclusion : {(← ppExpr c).pretty (width := 100000)}"
"""
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "Probe.lean").write_text(source, encoding="utf-8")
            done = subprocess.run([*lean_command(contract.load_slot(evidence.SLOT)), "Probe.lean"], cwd=td, capture_output=True,
                                  encoding="utf-8", timeout=600)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        lines = dict(line.split(" : " if " : " in line else ": ", 1) for line in done.stdout.splitlines() if ": " in line)

        def listed(ranges) -> str:
            return " ".join(f"{a}-{b}" for a, b in ranges)

        self.assertEqual(lines["first"], listed(cand.LEAN_ID_FIRST))
        self.assertEqual(lines["rest"], listed(cand.LEAN_ID_REST))
        self.assertEqual({k: lines[k] for k in ("h1", "h2", "_h3", "_h4", "_h5", "conclusion")}, {
            "h1": "1 = 2", "h2": "3 = 4", "_h3": "P ⋯", "_h4": "P h2", "_h5": "R", "conclusion": "P ⋯"})
        # 印出来的这几段文本交给两个检查：省掉的证明项有记号可查；隐式参数那一条没有，文本里也没有前提名。
        doc = {"premises": [{"name": k, "text": lines[k]} for k in ("h1", "h2", "_h3", "_h5")], "conclusion": lines["conclusion"],
               "let_bindings": []}
        self.assertEqual((cand.omitted_term_markers(doc), cand.referenced_premise_names(doc)), (["⋯"], []))
        implicit = {"premises": [{"name": k, "text": lines[k]} for k in ("h1", "h2", "_h5")], "conclusion": "C", "let_bindings": []}
        self.assertEqual((cand.omitted_term_markers(implicit), cand.referenced_premise_names(implicit)), ([], []))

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
        # 七条必过项全过；两个附加项没执行，所以整体状态是 required_checks_passed，不是 passed。
        self.assertEqual(self.receipt["status"], "required_checks_passed")
        self.assertEqual(self.statuses(self.receipt), {c: "passed" for c in recheck.REQUIRED_CHECKS})
        self.assertEqual(self.receipt["executed_checks"], list(recheck.REQUIRED_CHECKS))
        self.assertEqual([(u["id"], u["status"]) for u in self.receipt["unexecuted_checks"]],
                         [("atlas_entries_binding", "not_run"), ("upstream_recheck_from_source", "not_available")])
        self.assertTrue(all(u["reason"] for u in self.receipt["unexecuted_checks"]))
        self.assertEqual(self.receipt["not_applicable_checks"], [])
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
        self.assertEqual(recheck.recheck_fixed_source(text, kernel_card=card)["status"], "required_checks_passed")  # 只差空白
        text = reseal(self.record, "record_sha256", premises=[
            self.record["premises"][0], self.record["premises"][1] | {"text": "D.mul lam lam = D.zero"},
        ])
        receipt = recheck.recheck_fixed_source(text, kernel_card=card)
        self.assertEqual({k for k, v in self.statuses(receipt).items() if v == "failed"}, {"kernel_text_bridge"})
        self.assertEqual([p["bridge_equal"] for p in receipt["text_forms"]["premises"]], [True, False])
        # 只改结论，或只改 let 绑定（结论文本不动）：前提全部对得上，仍然不过。
        lets = self.record["let_bindings"]
        for change in ({"conclusion": {"text": "lam = D.zero"}},
                       {"let_bindings": [lets[0] | {"value_text": lets[1]["value_text"]}, lets[1] | {"value_text": lets[0]["value_text"]}, lets[2]]},
                       {"let_bindings": []}):
            with self.subTest(change=sorted(change)):
                receipt = recheck.recheck_fixed_source(reseal(self.record, "record_sha256", **change), kernel_card=card)
                self.assertEqual({k for k, v in self.statuses(receipt).items() if v == "failed"}, {"kernel_text_bridge"})
                self.assertEqual([p["bridge_equal"] for p in receipt["text_forms"]["premises"]], [True, True])
                self.assertFalse(receipt["text_forms"]["conclusion"]["bridge_equal"])
                self.assertNotEqual(receipt["binding"]["statement_sha256"], self.receipt["binding"]["statement_sha256"])

    def test_receipt_records_what_was_rechecked(self) -> None:
        binding = self.receipt["binding"]
        self.assertEqual(binding["source"], self.record["source"])
        self.assertEqual(binding["version"], self.base["version"])
        self.assertEqual(binding["relation"], self.record["relation"])
        self.assertEqual(binding["statement_sha256"], cand.statement_sha256(self.base))
        # 陈述摘要随前提名、顺序、文本、let 绑定而变；只差空白或多余括号不变（与正式判据同一判等口径）。
        a, b = self.base["premises"]
        same = reseal(self.base, "candidate_sha256", premises=[a | {"text": f"({a['text']})"}, b | {"text": b["text"].replace(" ", "  ")}])
        self.assertEqual(cand.statement_sha256(same), binding["statement_sha256"])
        for change in ({"premises": [b | {"index": 0}, a | {"index": 1}]}, {"premises": [a]},
                       {"premises": [a | {"name": "h"}, b]}, {"conclusion": "lam = D.zero"}, {"text_form": "kernel_pp"}):
            self.assertNotEqual(cand.statement_sha256(reseal(self.base, "candidate_sha256", **change)), binding["statement_sha256"], change)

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

    def test_atlas_binding_is_not_required_but_a_mismatch_fails_the_receipt(self) -> None:
        self.assertEqual(self.receipt["atlas_entries_binding"]["status"], "not_run")
        card = self.bundle["declarations"][K3]
        good = recheck.recheck_fixed_source(self.record, kernel_card=card,
                                            atlas_entries_sha256=self.record["version"]["atlas_entries_sha256"])
        bad = recheck.recheck_fixed_source(self.record, kernel_card=card, atlas_entries_sha256="0" * 64)
        self.assertEqual((good["atlas_entries_binding"]["status"], bad["atlas_entries_binding"]["status"]), ("passed", "failed"))
        # 执行了且一致：atlas 进入已执行清单，但上游复核仍不可用，整体还不是 passed。
        self.assertEqual(good["status"], "required_checks_passed")
        self.assertIn("atlas_entries_binding", good["executed_checks"])
        self.assertEqual([u["id"] for u in good["unexecuted_checks"]], ["upstream_recheck_from_source"])
        # 执行了且不一致：七条必过项全过也不行，回执整体 failed，候选不晋升。
        self.assertEqual(self.statuses(bad), {c: "passed" for c in recheck.REQUIRED_CHECKS})
        self.assertEqual(bad["status"], "failed")
        recheck.validate_receipt(bad)
        hidden = cand.hidden_from_record(self.record, hidden_id="t-atlas", goal=GOAL, recheck=bad)
        own = cand.candidate_from_record(self.record, candidate_id="t-atlas", origin="planted", slot=self.ctx.slot, recheck=bad)
        result = self.score(own, receipt=bad, hidden=hidden)
        self.assertEqual(result["reconstruction"]["status"], "full_reconstruction")
        self.assertEqual((result["final_class"], result["reason_codes"]), ("unknown", ["fixed_source_recheck_failed"]))
        self.assertEqual(result["recheck"]["status"], "failed")
        # 同一条候选配一致的那份回执可以晋升：拦住上面那条的只是 atlas 不一致。
        hidden = cand.hidden_from_record(self.record, hidden_id="t-atlas", goal=GOAL, recheck=good)
        own = cand.candidate_from_record(self.record, candidate_id="t-atlas", origin="planted", slot=self.ctx.slot, recheck=good)
        self.assertEqual(self.score(own, receipt=good, hidden=hidden)["final_class"], "accepted")

    def test_a_receipt_with_unexecuted_items_is_never_a_plain_pass(self) -> None:
        """回归：只要有一项没执行，回执状态就不是不带限定的 passed；状态与清单都必须能由逐项结果推出。"""
        card = self.bundle["declarations"][K3]
        atlas_ok = recheck.recheck_fixed_source(self.record, kernel_card=card,
                                                atlas_entries_sha256=self.record["version"]["atlas_entries_sha256"])
        _kernel_record, same_origin = self.ctx.kernel_record(K3)
        self.assertEqual(same_origin["not_applicable_checks"], ["atlas_entries_binding"])
        for name, receipt in (("public sample", self.receipt), ("atlas executed", atlas_ok), ("kernel export record", same_origin)):
            with self.subTest(receipt=name):
                self.assertTrue(receipt["unexecuted_checks"])
                self.assertNotEqual(receipt["status"], "passed")
                self.assertEqual(receipt["status"], "required_checks_passed")
                recheck.validate_receipt(receipt)
                # 把状态改成 passed、把没执行的项从清单里拿掉、或把它挪进已执行清单：重算自摘要也过不了校验。
                unexecuted = [u["id"] for u in receipt["unexecuted_checks"]]
                for forged in (
                    {"status": "passed"},
                    {"unexecuted_checks": []},
                    {"status": "passed", "unexecuted_checks": []},
                    {"status": "passed", "unexecuted_checks": [], "executed_checks": receipt["executed_checks"] + unexecuted},
                    {"unexecuted_checks": receipt["unexecuted_checks"][:-1]},
                    {"not_applicable_checks": unexecuted},
                ):
                    with self.assertRaises(ContractError, msg=forged):
                        recheck.validate_receipt(reseal(receipt, "receipt_sha256", **forged))
        # 状态规则本身：枚举一条必过项与两个附加项的全部取值。
        base = [c | {"status": "passed"} for c in self.receipt["checks"]]
        seen = set()
        for first in ("passed", "failed", "not_run"):
            for atlas in ("passed", "failed", "not_run", "not_applicable"):
                for upstream in ("passed", "failed", "not_run", "not_available"):
                    checks = [base[0] | {"status": first}] + base[1:]
                    summary = recheck.execution_summary(checks, {"status": atlas, "detail": "d"},
                                                        {"status": upstream, "reason": "r"})
                    values = (first, atlas, upstream)
                    seen.add(summary["status"])
                    self.assertEqual(summary["status"] == "passed", bool(
                        "failed" not in values and "not_run" not in values and "not_available" not in values), values)
                    if summary["status"] == "passed":
                        self.assertEqual(summary["unexecuted_checks"], [], values)
                    if "failed" in values:
                        self.assertEqual(summary["status"], "failed", values)
                    elif first == "not_run":
                        self.assertEqual(summary["status"], "not_run", values)
                    self.assertEqual(len(summary["executed_checks"]) + len(summary["unexecuted_checks"])
                                     + len(summary["not_applicable_checks"]), len(checks) + 2, values)
        self.assertEqual(seen, set(recheck.RECEIPT_STATUSES))
        self.assertEqual(recheck.PROMOTABLE_STATUSES, ("passed", "required_checks_passed"))
        # 附加项的状态只能取约定的值。
        with self.assertRaises(ContractError):
            recheck.validate_receipt(reseal(self.receipt, "receipt_sha256",
                                            atlas_entries_binding=self.receipt["atlas_entries_binding"] | {"status": "skipped"}))

    def consistent(self, receipt: dict, *, atlas: dict | None = None, upstream: dict | None = None) -> dict:
        """改掉附加项，再把状态与三张清单按规则重推、自摘要重算：一份内部自洽的回执，只有附加项与其余内容对不上。"""
        atlas = receipt["atlas_entries_binding"] if atlas is None else atlas
        upstream = receipt["upstream_recheck_from_source"] if upstream is None else upstream
        return reseal(receipt, "receipt_sha256", atlas_entries_binding=atlas, upstream_recheck_from_source=upstream,
                      **recheck.execution_summary(receipt["checks"], atlas, upstream))

    def test_additional_items_must_agree_with_the_rest_of_the_receipt(self) -> None:
        """回归：把一个附加项改成“不适用”或“已通过”，再把状态与清单一起重推，得到的回执自洽但与自身内容矛盾，必须拒收。

        否则公开样例的回执可以这样变成不带限定的 passed：atlas 记不适用（回执里明明写着图谱摘要），上游复核记通过（两个摘要都空）。
        """
        card = self.bundle["declarations"][K3]
        expected = self.record["version"]["atlas_entries_sha256"]
        self.assertEqual(self.receipt["binding"]["version"]["atlas_entries_sha256"], expected)
        atlas_ok = recheck.recheck_fixed_source(self.record, kernel_card=card, atlas_entries_sha256=expected)
        atlas_bad = recheck.recheck_fixed_source(self.record, kernel_card=card, atlas_entries_sha256="0" * 64)
        kernel_record, same_origin = self.ctx.kernel_record(K3)
        upstream = self.receipt["upstream_recheck_from_source"]
        # 槽位级的不一致：记录自身不带图谱摘要，本次重新索引与同槽位的参照摘要不同。只可能是 failed。
        slot_bad = recheck.recheck_fixed_source(kernel_record, kernel_card=card, atlas_entries_sha256="0" * 64,
                                                slot_atlas_reference_sha256=expected)
        self.assertEqual((slot_bad["status"], slot_bad["atlas_entries_binding"]), ("failed", {
            "status": "failed", "detail": f"slot re-index {'0' * 64}, slot reference {expected}; the record itself carries no atlas digest"}))
        self.assertIsNone(slot_bad["binding"]["version"]["atlas_entries_sha256"])
        for honest in (self.receipt, atlas_ok, atlas_bad, same_origin, slot_bad):  # 本包产生的回执都过得了
            recheck.validate_receipt(honest)
            self.assertEqual(self.consistent(honest), honest)
        # 这个参数只能收紧：两个摘要相同、或只给了其中一个时，回执与不给时逐字相同。
        for kw in ({"atlas_entries_sha256": expected, "slot_atlas_reference_sha256": expected},
                   {"atlas_entries_sha256": "0" * 64}, {"slot_atlas_reference_sha256": expected}):
            self.assertEqual(recheck.recheck_fixed_source(kernel_record, kernel_card=card, **kw), same_origin, kw)
        # 记录自己带图谱摘要时，槽位参照不参与：结果只看记录声称的那个。
        self.assertEqual(recheck.recheck_fixed_source(self.record, kernel_card=card, atlas_entries_sha256=expected,
                                                      slot_atlas_reference_sha256="1" * 64), atlas_ok)
        with self.assertRaises(ContractError):
            recheck.recheck_fixed_source(kernel_record, kernel_card=card, atlas_entries_sha256="not-a-digest",
                                         slot_atlas_reference_sha256=expected)

        not_applicable = {"status": "not_applicable", "detail": "the record carries no atlas binding"}
        ran = {"status": "passed", "reason": "claimed", "atlas_entries_sha256": "1" * 64, "records_sha256": "2" * 64}
        forged = {
            # 复核意见里的那一份：两处一起改，状态推出来正是 passed、未执行清单为空。
            "atlas not_applicable + upstream passed": self.consistent(
                self.receipt, atlas=not_applicable, upstream=upstream | {"status": "passed"}),
            "atlas not_applicable although the record carries a digest": self.consistent(self.receipt, atlas=not_applicable),
            "upstream passed without digests": self.consistent(self.receipt, upstream=upstream | {"status": "passed"}),
            # 本版本执行不了上游复核：带着两个摘要声称执行过，也不是本版本产生的回执。
            "upstream passed with digests": self.consistent(atlas_ok, upstream=ran),
            "upstream failed": self.consistent(self.receipt, upstream=ran | {"status": "failed"}),
            "upstream not_run": self.consistent(self.receipt, upstream=upstream | {"status": "not_run"}),
            "upstream not_available but with a digest": self.consistent(self.receipt, upstream=upstream | {"records_sha256": "2" * 64}),
            # atlas 记通过，写的却是别的摘要，或根本没写摘要。
            "atlas passed, detail shows a different re-index": self.consistent(
                self.receipt, atlas={"status": "passed", "detail": f"re-index {'0' * 64}, record {expected}"}),
            "atlas passed, detail names another record digest": self.consistent(
                self.receipt, atlas={"status": "passed", "detail": f"re-index {'0' * 64}, record {'0' * 64}"}),
            "atlas passed, free-text detail": self.consistent(self.receipt, atlas={"status": "passed", "detail": "synthetic"}),
            "atlas failed although the digests agree": self.consistent(
                self.receipt, atlas={"status": "failed", "detail": f"re-index {expected}, record {expected}"}),
            # 反方向：记录没有图谱摘要，却声称执行过或只是“没执行”。
            "no atlas digest but atlas passed": self.consistent(
                same_origin, atlas={"status": "passed", "detail": f"re-index {expected}, record {expected}"}),
            "no atlas digest but atlas not_run": self.consistent(same_origin, atlas={"status": "not_run", "detail": "d"}),
            # 槽位级的写法只接受 failed 且两个摘要不同；也不能套在带图谱摘要的记录上。
            "no atlas digest, failed with a record-level detail": self.consistent(
                same_origin, atlas={"status": "failed", "detail": f"re-index {'0' * 64}, record {expected}"}),
            "no atlas digest, failed with a free-text detail": self.consistent(same_origin, atlas={"status": "failed", "detail": "d"}),
            "slot-level failed although the digests agree": self.consistent(same_origin, atlas={
                "status": "failed", "detail": f"slot re-index {expected}, slot reference {expected}; the record itself carries no atlas digest"}),
            "slot-level detail claimed as passed": self.consistent(same_origin, atlas={
                "status": "passed", "detail": f"slot re-index {expected}, slot reference {expected}; the record itself carries no atlas digest"}),
            "slot-level detail on a record that carries a digest": self.consistent(self.receipt, atlas={
                "status": "failed", "detail": f"slot re-index {'0' * 64}, slot reference {expected}; the record itself carries no atlas digest"}),
        }
        self.assertEqual((forged["atlas not_applicable + upstream passed"]["status"],
                          forged["atlas not_applicable + upstream passed"]["unexecuted_checks"]), ("passed", []))
        for label, receipt in forged.items():
            with self.subTest(forged=label):
                self.assertTrue(sealed(receipt, "receipt_sha256"))  # 自摘要是对的，拦住它的是内容
                with self.assertRaises(ContractError):
                    recheck.validate_receipt(receipt)
        # 评分入口同样拒收，不会给出 accepted。
        whole = forged["atlas not_applicable + upstream passed"]
        hidden = cand.hidden_from_record(self.record, hidden_id="t-forged", goal=GOAL, recheck=whole)
        own = cand.candidate_from_record(self.record, candidate_id="t-forged", origin="planted", slot=self.ctx.slot, recheck=whole)
        with self.assertRaises(ContractError):
            self.score(own, receipt=whole, hidden=hidden)
        # 所以本版本校验得过的回执，状态不会是 passed：上游复核只能是 not_available，它恒在未执行清单里。
        self.assertEqual(recheck.UPSTREAM_STATUS_IN_THIS_VERSION, "not_available")
        for honest in (self.receipt, atlas_ok, atlas_bad, same_origin, slot_bad):
            self.assertNotEqual(honest["status"], "passed")
            self.assertIn("upstream_recheck_from_source", [u["id"] for u in honest["unexecuted_checks"]])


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
        self.assertEqual(other_receipt["status"], "required_checks_passed")
        self.assertIn("fixed_source_recheck_unbound", self.score(receipt=other_receipt)["reason_codes"])
        for result in (self.score(no_receipt, receipt=None), self.score(receipt=None), self.score(no_receipt),
                       self.score(receipt=other_receipt)):
            self.assertEqual(result["final_class"], "unknown")
            self.assertEqual(result["reconstruction"]["status"], "full_reconstruction")

    def test_score_states_which_recheck_items_ran_and_never_reports_a_plain_pass(self) -> None:
        """回归：评分结果原样带出回执的覆盖范围；有未执行项的回执在结果里不会被写成不带限定的 passed。"""
        result = self.score()
        self.assertEqual(result["final_class"], "accepted")
        view = result["recheck"]
        self.assertEqual(view["status"], "required_checks_passed")
        self.assertNotEqual(view["status"], "passed")
        self.assertEqual(view["executed_checks"], list(recheck.REQUIRED_CHECKS))
        self.assertEqual(view["unexecuted_checks"], [{"id": "atlas_entries_binding", "status": "not_run"},
                                                     {"id": "upstream_recheck_from_source", "status": "not_available"}])
        self.assertEqual(view["not_applicable_checks"], [])
        # 没有回执时三张清单是 None，不是空表（空表会被读成“没有未执行项”）。
        none = self.score(receipt=None)["recheck"]
        self.assertEqual((none["status"], none["executed_checks"], none["unexecuted_checks"]), ("missing", None, None))
        # 结果里的 passed 只能来自每一项都执行了的回执，而本版本执行不了上游复核：
        # 合成一份“两个附加项都通过”的回执（atlas 的摘要是对的，上游复核带着两个摘要），评分入口按契约错误拒收，不给结论。
        expected = self.record["version"]["atlas_entries_sha256"]
        upstream = {"status": "passed", "reason": "synthetic", "atlas_entries_sha256": expected, "records_sha256": "2" * 64}
        atlas = {"status": "passed", "detail": f"re-index {expected}, record {expected}"}
        whole = reseal(self.receipt, "receipt_sha256", atlas_entries_binding=atlas, upstream_recheck_from_source=upstream,
                       **recheck.execution_summary(self.receipt["checks"], atlas, upstream))
        self.assertEqual((whole["status"], whole["unexecuted_checks"]), ("passed", []))
        hidden = cand.hidden_from_record(self.record, hidden_id="t-whole", goal=GOAL, recheck=whole)
        own = cand.candidate_from_record(self.record, candidate_id="t-whole", origin="planted", slot=self.ctx.slot, recheck=whole)
        with self.assertRaisesRegex(ContractError, "upstream_recheck_from_source"):
            self.score(own, receipt=whole, hidden=hidden)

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

    def test_every_malformed_field_is_a_contract_error_not_a_crash(self) -> None:
        """形状不对的字段（连同重算过的自摘要）都报 `ContractError`，不会在评分中途变成 KeyError / TypeError。"""
        first = self.base["premises"][0]
        bad_candidates = {
            "variant is a string": {"variant": "omit_premise"},
            "variant operator unknown": {"variant": {"operator": "note"}},
            "variant with extra field": {"variant": {"operator": "omit_premise", "premise": A, "why": "x"}},
            "variant empty": {"variant": {}},
            "source empty": {"source": {}},
            "source line_no bool": {"source": self.base["source"] | {"line_no": True}},
            "source digest malformed": {"source": self.base["source"] | {"file_sha256": "xyz"}},
            "version missing": {"version": None},
            "version without toolchain": {"version": {"record_origin": None}},
            "version field of wrong type": {"version": self.base["version"] | {"lean_version": 4.36}},
            "let_bindings is a string": {"let_bindings": "oops"},
            "let_bindings entry malformed": {"let_bindings": [{"name": "t1"}]},
            "let name is not an identifier": {"let_bindings": [{"name": "t 1", "value_text": "x"}]},
            "duplicate let names": {"let_bindings": [{"name": "t1", "value_text": "x"}, {"name": "t1", "value_text": "y"}]},
            "relation unknown word": {"relation": "implies"},
            "premise index bool": {"premises": [first | {"index": False}]},
            "premise index float": {"premises": [first | {"index": 0.0}]},
            "receipts malformed": {"receipts": {"semantic_record_sha256": 1, "source_recheck_sha256": None}},
        }
        for label, change in bad_candidates.items():
            with self.subTest(candidate=label), self.assertRaises(ContractError):
                self.score(reseal(self.base, "candidate_sha256", **change))
        with self.assertRaises(ContractError):  # 不带声明的陈述不能自带来源或回执
            self.score(reseal(self.free("t-free-with-source"), "candidate_sha256", source=self.base["source"]))
        for label, change in {"let_bindings missing": {"let_bindings": None}, "relation missing": {"relation": None}}.items():
            with self.subTest(hidden=label), self.assertRaises(ContractError):
                self.score(hidden=reseal(self.hidden, "hidden_sha256", **change))

        bad_evidence = {
            "item reduced to an id": lambda e: e.update(item={"id": "x"}),
            "item without premises": lambda e: e["item"].pop("premises"),
            "goal missing": lambda e: e["item"].update(goal=None),
            "premise row incomplete": lambda e: e["item"]["premises"][0].pop("source"),
            "open premise row incomplete": lambda e: e["item"]["open_premises"].append({"premise": "/x"}),
            "verdict unknown word": lambda e: e["item"].update(verdict="proved"),
            "verification not an object": lambda e: e["item"].update(verification="yes"),
            "digests missing": lambda e: e.update(digests=None),
            "dependencies not a list": lambda e: e["source_dependencies"].update({evidence.SQUARE_TO_CUBE: "all"}),
            "unexpected item field": lambda e: e["item"].update(extra=1),
        }
        for label, change in bad_evidence.items():
            with self.subTest(evidence=label), self.assertRaises(ContractError):
                ev = copy.deepcopy(self.full)
                change(ev)
                if isinstance(ev.get("digests"), dict):
                    ev["digests"]["item_sha256"] = digest(ev["item"])
                self.score(ev=reseal(ev, "evidence_sha256"))

        bad_receipts = {
            "checks missing": {"checks": None},
            "check row incomplete": {"checks": [{"id": "slot_binding"}]},
            "digests missing": {"digests": None},
            "binding missing": {"binding": None},
            "binding without statement digest": {"binding": {k: v for k, v in self.receipt["binding"].items() if k != "statement_sha256"}},
            "binding statement digest not a digest": {"binding": self.receipt["binding"] | {"statement_sha256": "abc"}},
            "binding source not an object": {"binding": self.receipt["binding"] | {"source": "HeathBrownKit.lean"}},
            "binding version without toolchain": {"binding": self.receipt["binding"] | {"version": {}}},
            "premise_names not a list": {"premise_names": A},
            "kernel_independence unknown word": {"kernel_independence": "trusted"},
        }
        for label, change in bad_receipts.items():
            with self.subTest(receipt=label), self.assertRaises(ContractError):
                self.score(receipt=reseal(self.receipt, "receipt_sha256", **change))

        converse = cand.converse(self.base, A, "t-conv-cert")
        hidden = self.ctx.hidden_for(evidence.CASES + "K3Reversed")
        good = self.bundle["certificates"][0]
        for label, cert in {
            "empty": {}, "operator only": {"operator": "converse"},
            "class edited without resealing": good | {"class": "certified_true"},
            "unknown class": reseal(good, "certificate_sha256", **{"class": "proved"}),
            "statement digest stale": reseal(good, "certificate_sha256", statement="1 = 1"),
        }.items():
            with self.subTest(certificate=label), self.assertRaises(ContractError):
                self.score(converse, hidden=hidden, certificate=cert)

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

    def test_search_success_needs_a_free_statement_not_a_relabelled_copy_of_the_hidden_record(self) -> None:
        """合成检查，不是测量。保管方那条记录改标成“自主搜索”不算搜索结果；与隐藏引理逐项相同的自由陈述才算。"""
        for origin in ("calibration_control", "planted"):
            result = self.score(reseal(self.base, "candidate_sha256", origin=origin, candidate_id=f"t-{origin}"))
            self.assertEqual((result["final_class"], result["counts_as_search_success"]), ("accepted", False))
        # 同一条记录标成自主搜索：它就是被隐藏的声明，照抄答案，拒绝且不计入搜索成功。
        relabelled = self.score(reseal(self.base, "candidate_sha256", origin="autonomous_search", candidate_id="t-relabelled"))
        self.assertEqual((relabelled["final_class"], relabelled["reason_codes"], relabelled["counts_as_search_success"]),
                         ("rejected", ["policy_candidate_is_hidden_declaration"], False))
        self.assertIsNone(relabelled["reconstruction"])
        # 换一个声明名但仍带着保管方记录的回执编号：同样拒绝。
        renamed = self.score(reseal(self.base, "candidate_sha256", origin="autonomous_search", candidate_id="t-renamed",
                                    declaration="Parity725.Other.copy"))
        self.assertEqual(renamed["reason_codes"], ["policy_candidate_is_hidden_declaration"])
        # 取自内核导出的同一条声明（另一种文本形态）也一样。
        record, receipt = self.ctx.kernel_record(K3)
        hidden = cand.hidden_from_record(record, hidden_id="t-k3-kernel", goal=GOAL, recheck=receipt)
        copied = cand.candidate_from_record(record, candidate_id="t-kernel-copy", origin="autonomous_search",
                                            slot=self.ctx.slot, recheck=receipt)
        result = self.score(copied, receipt=receipt, hidden=hidden)
        self.assertEqual((result["final_class"], result["counts_as_search_success"]), ("rejected", False))

        # 路径可达：自由陈述逐项等于隐藏引理（let 绑定已代入），取证用保管方对隐藏声明的补证，
        # 并带一份钉在这条候选上、结论有效的轨迹审计（见下一个测试）。
        exact = self.free("t-free-exact")
        reachable = self.score(exact, trajectory_audit=self.audit(exact))
        self.assertEqual((reachable["final_class"], reachable["reason_codes"], reachable["counts_as_search_success"]),
                         ("accepted", ["e1_full_reconstruction"], True))
        self.assertEqual(reachable["evidence"]["side"], "custodian")
        self.assertEqual(self.score(self.free("t-free-planted", origin="planted"))["counts_as_search_success"], False)
        # 照抄隐藏记录的候选带上审计也一样被拒：审计放宽不了这一条。
        copy_ = reseal(self.base, "candidate_sha256", origin="autonomous_search", candidate_id="t-relabelled-audited")
        audited = self.score(copy_, trajectory_audit=self.audit(copy_))
        self.assertEqual((audited["final_class"], audited["reason_codes"], audited["counts_as_search_success"]),
                         ("rejected", ["policy_candidate_is_hidden_declaration"], False))

    def test_search_success_needs_an_audit_of_the_trajectory_that_produced_the_candidate(self) -> None:
        """回归（复核意见 F4）：传给正式判据的 `trajectory_ok` 是产生候选的搜索轨迹的防泄漏审计，由调用方交进来。

        原来这个量是对补证条目自己导出的推导做 `verify_derivation`，真正的轨迹审计没有入口；一条照抄隐藏陈述、
        只把来源标成自主搜索的自由陈述就能通过并计入搜索成功。这里的自由陈述与审计记录都是合成的。
        """
        free = self.free("t-free-audit")
        with mock.patch.object(scoring, "check_full_reconstruction", wraps=reconstruction.check_full_reconstruction) as spy:
            none = self.score(free)
        self.assertIs(spy.call_args.kwargs["trajectory_ok"], False)
        self.assertEqual((none["final_class"], none["reason_codes"], none["counts_as_search_success"]),
                         ("unknown", ["trajectory_not_verified"], False))
        self.assertEqual((none["reconstruction"]["status"], none["reconstruction"]["flags"]["trajectory_ok"]), ("invalid_derivation", False))
        self.assertEqual(none["reconstruction"]["flag_basis"]["trajectory_ok"], "producing_trajectory_audit:not_supplied")
        self.assertEqual((none["trajectory_audit"]["required"], none["trajectory_audit"]["status"]), (True, "not_supplied"))
        # 别的条件都满足：拦住它的只有这一项。
        self.assertEqual((none["reconstruction"]["evidence_derivation"], none["recheck"]["blocks_promotion"]),
                         ({"ok": True, "basis": "verify_derivation_ok"}, []))

        good = self.audit(free)
        ok = self.score(free, trajectory_audit=good)
        self.assertEqual((ok["final_class"], ok["reason_codes"], ok["counts_as_search_success"]),
                         ("accepted", ["e1_full_reconstruction"], True))
        self.assertEqual((ok["reconstruction"]["flags"]["trajectory_ok"], ok["trajectory_audit"]["status"]), (True, "passed"))
        self.assertEqual((ok["trajectory_audit"]["audit_sha256"], ok["trajectory_audit"]["trajectory_sha256"]),
                         (good["audit_sha256"], good["trajectory_sha256"]))

        # 审计结论为无效：确定的违规，拒绝。用 #34 的审计器现场审一条带未知节点的路线、一条带泄漏词的路线。
        leaky_routes = {
            "unknown node": {"path_node_ids": ["n-not-in-the-anonymised-graph"]},
            "leaked term": {"path_node_ids": ["n1"], "bridge_lemma": {"statement": f"{replay_bench.DEFAULT_FORBIDDEN_LEAK_TERMS[0]} => x"}},
        }
        for label, route in leaky_routes.items():
            with self.subTest(route=label):
                verdict = replay_bench.audit_reasoning_trajectory(route, allowed_node_ids={"n1"})
                self.assertFalse(verdict["valid"])
                record = cand.trajectory_audit_record(
                    free, auditor=calibration.TRAJECTORY_AUDITOR, valid=verdict["valid"], trajectory=route,
                    findings={"unknown_node_ids": verdict["unknown_node_ids"], "leaked_terms": verdict["leaked_terms"]})
                with mock.patch.object(scoring, "check_full_reconstruction", wraps=reconstruction.check_full_reconstruction) as spy:
                    bad = self.score(free, trajectory_audit=record)
                self.assertIs(spy.call_args.kwargs["trajectory_ok"], False)
                self.assertEqual((bad["final_class"], bad["reason_codes"], bad["counts_as_search_success"]),
                                 ("rejected", ["e1_invalid_derivation", "policy_trajectory_audit_failed"], False))
                self.assertEqual((bad["trajectory_audit"]["status"], bad["trajectory_audit"]["auditor"]),
                                 ("failed", calibration.TRAJECTORY_AUDITOR))
                self.assertTrue(any(bad["trajectory_audit"]["findings"].values()))
        self.assertTrue(replay_bench.audit_reasoning_trajectory({"path_node_ids": ["n1"]}, allowed_node_ids={"n1"})["valid"])

        # 审计按内容钉在一条候选上：换一条候选（哪怕只换编号）就不适用。
        other = self.free("t-free-audit-other")
        with self.assertRaisesRegex(ContractError, "different candidate"):
            self.score(other, trajectory_audit=good)
        # 不是搜索产生的候选没有可审计的轨迹：这一项记不适用，候选可以通过，但永远不计入搜索成功；硬塞一份审计是契约错误。
        planted = self.free("t-free-audit-planted", origin="planted")
        result = self.score(planted)
        self.assertEqual((result["final_class"], result["counts_as_search_success"]), ("accepted", False))
        self.assertEqual((result["trajectory_audit"]["required"], result["trajectory_audit"]["status"]), (False, "not_applicable"))
        self.assertEqual(result["reconstruction"]["flag_basis"]["trajectory_ok"], "producing_trajectory_audit:not_applicable")
        with self.assertRaisesRegex(ContractError, "not labelled autonomous_search"):
            self.score(planted, trajectory_audit=self.audit(planted))
        with self.assertRaisesRegex(ContractError, "not labelled autonomous_search"):
            self.score(trajectory_audit=self.audit(self.base))
        # 形状不对或自相矛盾的审计记录不给结论。
        malformed = {
            "edited without resealing": good | {"valid": False},
            "valid is not a boolean": reseal(good, "audit_sha256", valid="yes"),
            "valid although findings are listed": reseal(good, "audit_sha256", findings={"leaked_terms": ["x"], "unknown_node_ids": []}),
            "findings not lists": reseal(good, "audit_sha256", findings={"leaked_terms": "x"}),
            "auditor missing": reseal(good, "audit_sha256", auditor=""),
            "candidate digest malformed": reseal(good, "audit_sha256", candidate_sha256="abc"),
            "unexpected field": reseal(good, "audit_sha256", note="x"),
            "not an object": [good],
        }
        for label, bad_audit in malformed.items():
            with self.subTest(audit=label), self.assertRaises(ContractError):
                self.score(free, trajectory_audit=bad_audit)
        # 有效的审计放宽不了别的条件：陈述不符照旧拒绝，没有回执照旧未知。
        wrong = self.free("t-free-audit-wrong", conclusion="lam = D.zero")
        self.assertEqual(self.score(wrong, trajectory_audit=self.audit(wrong))["final_class"], "rejected")
        unbacked = self.score(free, receipt=None, trajectory_audit=good)
        self.assertEqual((unbacked["final_class"], unbacked["counts_as_search_success"]), ("unknown", False))
        self.assertIn("fixed_source_recheck_missing", unbacked["reason_codes"])

    def test_evidence_derivation_check_is_reported_separately_and_blocks_promotion(self) -> None:
        """回归（复核意见 F4）：补证条目自己的推导校验不再冒充轨迹审计，单列为 `evidence_derivation`，不通过就不晋升。

        原来把 `verify_derivation` 的结果直接换成真，没有一条测试失败。这里用合成证据让它真的不通过：
        同一个嵌套来源在轨迹里列了两次，`to_derivation` 生成两个同号节点，#34 的校验拒收。
        """
        def nested_source(copies: int):
            def change(e: dict) -> None:
                row = next(p for p in e["item"]["premises"] if p["premise"] == f"/{B}/h_sq")
                row.update(source="visible_declaration", name="Vis.nested")
                e["item"]["premises"] += [dict(row)] * (copies - 1)
                e["item"]["premises"].append({"premise": f"/{B}/h_sq/h", "name": "_h", "source": "local_hypothesis", "type": "x"})
                e["source_dependencies"]["Vis.nested"] = ["Vis.base"]
            return edited_evidence(self.full, change)

        once = self.score(ev=nested_source(1))
        self.assertEqual((once["final_class"], once["reconstruction"]["evidence_derivation"]),
                         ("accepted", {"ok": True, "basis": "verify_derivation_ok"}))
        twice = self.score(ev=nested_source(2))
        self.assertEqual(twice["reconstruction"]["evidence_derivation"], {"ok": False, "basis": "verify_derivation_failed"})
        self.assertEqual((twice["final_class"], twice["reason_codes"]), ("unknown", ["evidence_derivation_not_verified"]))
        # 判据给的是 full_reconstruction，轨迹那一项也没有问题：拦住它的只有这一条。
        self.assertEqual((twice["reconstruction"]["status"], twice["reconstruction"]["flags"]["trajectory_ok"]),
                         ("full_reconstruction", True))
        self.assertEqual(twice["recheck"]["blocks_promotion"], [])
        # 自主搜索候选带着有效的轨迹审计也一样：两项各管各的。
        free = self.free("t-free-derivation")
        result = self.score(free, ev=nested_source(2), trajectory_audit=self.audit(free))
        self.assertEqual((result["final_class"], result["reason_codes"], result["counts_as_search_success"]),
                         ("unknown", ["evidence_derivation_not_verified"], False))
        # 两项都不成立时都写出。
        both = self.score(free, ev=nested_source(2))
        self.assertEqual((both["final_class"], both["reason_codes"]),
                         ("unknown", ["trajectory_not_verified", "evidence_derivation_not_verified"]))

    def test_hidden_record_must_be_the_statement_and_relation_the_receipt_rechecked(self) -> None:
        """回归（复核意见 F5）：隐藏记录的陈述或关系标签与回执里被复核的不同，不晋升。

        V4 只读隐藏记录里的关系标签；去掉这项比较后，保管方记录里被改过的标签别处都发现不了。
        原来删掉这项比较没有一条测试失败。
        """
        # 关系标签：被复核的记录标的是 unknown，隐藏记录被改成 explicit_implication（重算了自摘要）。
        relabelled = reseal(self.record, "record_sha256", relation="unknown")
        receipt = recheck.recheck_fixed_source(relabelled, kernel_card=self.bundle["declarations"][K3])
        self.assertEqual((receipt["status"], receipt["binding"]["relation"]), ("required_checks_passed", "unknown"))
        honest = cand.hidden_from_record(relabelled, hidden_id="t-f5", goal=GOAL, recheck=receipt)
        candidate = cand.candidate_from_record(relabelled, candidate_id="t-f5", origin="planted", slot=self.ctx.slot, recheck=receipt)
        # 对照：标签如实为 unknown 时，V4 代理量不放行。
        self.assertEqual(self.score(candidate, receipt=receipt, hidden=honest)["reason_codes"],
                         ["v4_proxy_not_released:relation_unlabelled"])
        edited = reseal(honest, "hidden_sha256", relation="explicit_implication")
        result = self.score(candidate, receipt=receipt, hidden=edited)
        self.assertEqual((result["final_class"], result["reason_codes"]), ("unknown", ["hidden_statement_differs_from_fixed_source"]))
        self.assertEqual(result["recheck"]["blocks_promotion"], ["hidden_statement_differs_from_fixed_source"])
        # 改过的标签骗过了 V4 代理量，判据给的是 full_reconstruction：拦住它的只有这一项比较。
        self.assertEqual((result["reconstruction"]["status"], result["reconstruction"]["flag_basis"]["v4_trivial_bridge"]["decision"]),
                         ("full_reconstruction", "released"))

        # 陈述：隐藏记录的结论或一条前提的文本被改过，候选原样（与回执一致）。判据因陈述不符拒绝，这项比较同时记下。
        changes = {
            "conclusion": {"conclusion": "lam = D.zero"},
            "premise text": {"premises": [self.hidden["premises"][0], self.hidden["premises"][1] | {"text": "D.mul lam lam = D.zero"}]},
        }
        for label, change in changes.items():
            with self.subTest(edited=label):
                hidden = reseal(self.hidden, "hidden_sha256", **change)
                result = self.score(hidden=hidden)
                self.assertEqual(result["final_class"], "rejected")
                self.assertEqual(result["recheck"]["blocks_promotion"], ["hidden_statement_differs_from_fixed_source"])
                # 自由陈述跟着改过的隐藏记录走（两边一致，判据通过，自由陈述自己与回执没有逐项绑定）：只剩这项比较拦着。
                free = self.free(f"t-f5-{label.replace(' ', '-')}", origin="planted",
                                 premises=[(p["name"], p["text"]) for p in hidden["premises"]],
                                 conclusion=cand.inline_lets(hidden["conclusion"], hidden["let_bindings"]))
                decided = self.score(free, hidden=hidden)
                self.assertEqual(decided["reconstruction"]["status"], "full_reconstruction")
                self.assertEqual((decided["final_class"], decided["reason_codes"]),
                                 ("unknown", ["hidden_statement_differs_from_fixed_source"]))
        # 对照：隐藏记录原样时，同样构造的自由陈述通过。
        self.assertEqual(self.score(self.free("t-f5-control", origin="planted"))["final_class"], "accepted")

    def test_let_bindings_are_part_of_the_statement(self) -> None:
        """结论文本里的 t1/t2/t3 由 let 绑定定义。绑定不同就是另一条陈述，哪怕未代入的文本逐字相同。"""
        lets = self.base["let_bindings"]
        self.assertEqual([b["name"] for b in lets], ["t1", "t2", "t3"])
        changed = {
            "t1 and t2 swapped": [lets[0] | {"value_text": lets[1]["value_text"]}, lets[1] | {"value_text": lets[0]["value_text"]}, lets[2]],
            "all set to zero": [b | {"value_text": "D.zero"} for b in lets],
            "removed": [],
            "one removed": lets[:2],
        }
        for label, value in changed.items():
            with self.subTest(let_bindings=label):
                candidate = reseal(self.base, "candidate_sha256", let_bindings=value, candidate_id="t-lets")
                self.assertEqual(candidate["conclusion"], self.base["conclusion"])  # 未代入的文本没有变
                result = self.score(candidate)
                self.assertEqual((result["final_class"], result["reconstruction"]["status"]), ("rejected", "conclusion_mismatch"))
                self.assertEqual(result["reason_codes"], ["e1_conclusion_mismatch"])
        # 自由陈述照抄未代入的结论文本、不给 let 绑定：t1/t2/t3 没有定义，同样不是这条陈述。
        unbound = self.free("t-free-unbound", conclusion=self.record["conclusion"]["text"])
        self.assertEqual(unbound["let_bindings"], [])
        result = self.score(unbound)
        self.assertEqual((result["final_class"], result["counts_as_search_success"]), ("rejected", False))
        # 隐藏记录一侧同理；绑定原样时两边一致。
        hidden = reseal(self.hidden, "hidden_sha256", let_bindings=[])
        self.assertEqual(self.score(hidden=hidden)["reconstruction"]["status"], "conclusion_mismatch")
        self.assertEqual(cand.statement_sha256(self.base), self.receipt["binding"]["statement_sha256"])
        self.assertEqual(cand.statement_sha256(self.hidden), self.receipt["binding"]["statement_sha256"])
        self.assertNotEqual(cand.statement_sha256(reseal(self.base, "candidate_sha256", let_bindings=changed["all set to zero"])),
                            self.receipt["binding"]["statement_sha256"])

    def test_let_substitution_is_textual_and_not_scope_aware(self) -> None:
        """写明一个没有处理的限制，不是保证：let 绑定按整词文本代入，不做作用域分析。

        取值里的变量在使用处被别的绑定遮住时，代入后的文本说的不再是原来那条陈述，两条含义不同的陈述会得到同一个陈述摘要。
        文档原先说这类情形“对不上”；这里把实际行为记下来，免得再被写成保证。已提交结果不受影响（见下）。
        """
        def statement(conclusion: str, lets: list) -> dict:
            return {"text_form": "static_source", "premises": [{"index": 0, "name": "p", "text": "X"}],
                    "conclusion": conclusion, "let_bindings": lets}

        outer = statement("∀ c, f t c", [{"name": "t", "value_text": "c"}])  # `t` 指外层的 c，不是被 ∀ 绑定的那个
        captured = statement("∀ c, f (c) c", [])
        self.assertEqual(cand.self_contained(outer)["conclusion"], "∀ c, f (c) c")
        self.assertEqual(cand.statement_sha256(outer), cand.statement_sha256(captured))
        # 已提交的输入里只有 #58 样例的记录带 let 绑定；它的前提、结论与绑定取值里都没有绑定变量的写法。
        inputs = calibration.build_with_inputs(self.bundle)[2]
        with_lets = {digest(i["hidden"]["let_bindings"]) for i in inputs.values() if i["hidden"]["let_bindings"]}
        with_lets |= {digest(i["candidate"]["let_bindings"]) for i in inputs.values() if i["candidate"]["let_bindings"]}
        self.assertEqual(with_lets, {digest(self.record["let_bindings"])})
        texts = [p["text"] for p in self.record["premises"]] + [self.record["conclusion"]["text"]]
        texts += [b["value_text"] for b in self.record["let_bindings"]]
        for text in texts:
            self.assertFalse([w for w in ("∀", "∃", "fun", "λ", "Σ", "∑", "∏", "=>", "↦", "let ") if w in text], text)
        doc = (REPO_ROOT / "docs" / "INT1_MULTI_PREMISE_E1.md").read_text(encoding="utf-8")
        self.assertIn("test_let_substitution_is_textual_and_not_scope_aware", doc)

    def test_candidate_is_bound_to_the_rechecked_record_by_content(self) -> None:
        """只把候选登记的回执编号指向一份通过的回执不够：来源、版本、陈述都要与回执里被复核的那条相同。"""
        tampered = calibration._tamper(self.record, line_no=self.record["source"]["line_no"] + 1)
        failed = recheck.recheck_fixed_source(tampered, kernel_card=self.bundle["declarations"][K3])
        own = cand.candidate_from_record(tampered, candidate_id="t-own-failed", origin="calibration_control",
                                         slot=self.ctx.slot, recheck=failed)
        self.assertIn("fixed_source_recheck_failed", self.score(own, receipt=failed)["reason_codes"])
        repointed = reseal(own, "candidate_sha256", receipts=self.base["receipts"], candidate_id="t-repointed")
        result = self.score(repointed)
        self.assertEqual(result["reconstruction"]["status"], "full_reconstruction")
        self.assertEqual((result["final_class"], result["reason_codes"]), ("unknown", ["candidate_source_differs_from_fixed_source"]))

        cases = {
            "candidate_source_differs_from_fixed_source": [
                {"source": self.base["source"] | {"rel_path": "Other.lean"}},
                {"source": self.base["source"] | {"module": "Other"}},
                {"source": self.base["source"] | {"atlas_entry_id": "bogus"}},
                {"source": None},
            ],
            "candidate_version_differs_from_fixed_source": [
                {"version": self.base["version"] | {"lean_githash": "bogus"}},
                {"version": self.base["version"] | {"semantic_extractor": "bogus"}},
                {"version": {k: v for k, v in self.base["version"].items() if k != "atlas_entries_sha256"}},
            ],
            "candidate_statement_differs_from_fixed_source": [
                {"conclusion": "lam = D.zero"},
                {"premises": [self.base["premises"][0], self.base["premises"][1] | {"text": "D.mul lam lam = D.zero"}]},
            ],
        }
        for code, changes in cases.items():
            for change in changes:
                with self.subTest(code=code, change=sorted(change)):
                    hidden = self.hidden
                    if code.startswith("candidate_statement"):  # 隐藏记录跟着改，正式判据与按名对齐都过，只剩回执里的陈述摘要能发现
                        hidden = reseal(self.hidden, "hidden_sha256", **change)
                    result = self.score(reseal(self.base, "candidate_sha256", candidate_id="t-bound", **change), hidden=hidden)
                    self.assertEqual(result["final_class"], "unknown")
                    self.assertIn(code, result["reason_codes"])
        # 自由陈述的工具链版本也要与回执一致。
        free = self.free("t-free-version")
        other = reseal(free, "candidate_sha256", version=free["version"] | {"lean_githash": "bogus"})
        result = self.score(other, trajectory_audit=self.audit(other))
        self.assertEqual((result["final_class"], result["reason_codes"]), ("unknown", ["candidate_version_differs_from_fixed_source"]))
        # 结果里带出声明、槽位、版本、来源，单看结果也知道算的是哪一条。
        echoed = self.score()["candidate"]
        self.assertEqual((echoed["declaration"], echoed["slot_id"], echoed["source"], echoed["version"]),
                         (K3, self.base["slot_id"], self.base["source"], self.base["version"]))
        self.assertEqual(echoed["statement_sha256"], self.receipt["binding"]["statement_sha256"])

    def test_only_unlabelled_candidates_can_be_promoted(self) -> None:
        """变体是白名单：只有 `variant is None` 能晋升。词表里的每个标签都拦住，词表外的标签直接是契约错误。"""
        for operator, keys in cand.VARIANT_KEYS.items():
            variant = {k: operator if k == "operator" else A for k in keys}
            if operator == "converse":
                continue  # 倒置标签另有陈述核对，见下一个测试
            with self.subTest(operator=operator):
                result = self.score(reseal(self.base, "candidate_sha256", variant=variant, candidate_id=f"t-{operator}"))
                self.assertEqual(result["reconstruction"]["status"], "full_reconstruction")
                self.assertEqual((result["final_class"], result["reason_codes"]), ("unknown", ["candidate_variant_not_fixed_source"]))

    def test_converse_label_must_describe_the_candidate_and_match_its_certificate(self) -> None:
        hidden = self.ctx.hidden_for(evidence.CASES + "K3Reversed")
        cert_a, cert_b, _withheld = self.bundle["certificates"]
        conv_a, conv_b = cand.converse(self.base, A, "t-conv-a"), cand.converse(self.base, B, "t-conv-b")
        ok = self.score(conv_a, hidden=hidden, certificate=cert_a)
        self.assertEqual((ok["final_class"], ok["math_false_accept_sample"]), ("rejected", True))
        self.assertEqual(ok["control_certificate"]["certificate_sha256"], cert_a["certificate_sha256"])
        mislabelled = {
            "converse-A statement labelled as converse-B": (reseal(conv_a, "candidate_sha256", variant=conv_b["variant"]), cert_b),
            "full true statement labelled as converse-A": (reseal(self.base, "candidate_sha256", variant=conv_a["variant"]), cert_a),
            "unrelated conclusion under the converse-A label": (reseal(conv_a, "candidate_sha256", conclusion="D.one = D.one"), cert_a),
            "label names a premise the hidden lemma does not have": (
                reseal(conv_a, "candidate_sha256", variant=conv_a["variant"] | {"premise": "h_none"}), cert_a),
            "variant id of another declaration": (
                reseal(conv_a, "candidate_sha256", variant=conv_a["variant"] | {"variant_id": "converse:Other.decl:" + A}), cert_a),
        }
        for label, (candidate, cert) in mislabelled.items():
            with self.subTest(case=label), self.assertRaises(ContractError):
                self.score(candidate, hidden=hidden, certificate=cert)
        with self.assertRaises(ContractError):  # 证书是另一条前提的
            self.score(conv_a, hidden=hidden, certificate=cert_b)

    def test_v4_flag_is_fail_closed_and_reads_the_custodian_side_relation(self) -> None:
        # 候选自报的关系标签不参与：改成什么都不影响结果。
        for relation in ("unknown", "equivalence"):
            result = self.score(reseal(self.base, "candidate_sha256", relation=relation, candidate_id=f"t-{relation}"))
            self.assertEqual(result["final_class"], "accepted")
            self.assertEqual(result["reconstruction"]["flag_basis"]["v4_trivial_bridge"]["candidate_relation_not_used"], relation)
        # 隐藏记录一侧的标签才算数。未标注：代理量判断不了，记未知；标为等价：按 V4 口径确定是换一种写法，拒绝。
        unlabelled = self.score(hidden=reseal(self.hidden, "hidden_sha256", relation="unknown"))
        self.assertTrue(unlabelled["reconstruction"]["flags"]["v4_trivial_bridge"])
        self.assertEqual((unlabelled["final_class"], unlabelled["reconstruction"]["status"], unlabelled["reason_codes"]),
                         ("unknown", "invalid_derivation", ["v4_proxy_not_released:relation_unlabelled"]))
        equivalence = self.score(hidden=reseal(self.hidden, "hidden_sha256", relation="equivalence"))
        self.assertEqual((equivalence["final_class"], equivalence["reason_codes"]),
                         ("rejected", ["e1_invalid_derivation", "relation_equivalence_only"]))
        # 补证不是一步直接应用时同样不放行；按 ir.py 的 EQUIVALENCE_RELATIONS，iff 方向与定义展开是确定的等价改写。
        for hint, final, codes in (
            ("iff_direction", "rejected", ["e1_invalid_derivation", "relation_equivalence_only"]),
            ("definitional_unfolding", "rejected", ["e1_invalid_derivation", "relation_definitional_unfolding_only"]),
            ("equational_rewrite", "unknown", ["v4_proxy_not_released:equational_rewrite"]),
            ("equality_symmetry", "unknown", ["v4_proxy_not_released:equality_symmetry"]),
        ):
            with self.subTest(relation_hint=hint):
                result = self.score(ev=edited_evidence(self.full, lambda e, h=hint: e["item"].update(relation_hint=h)))
                self.assertEqual((result["final_class"], result["reason_codes"]), (final, codes))
        from research.amplifier.ir import EQUIVALENCE_RELATIONS
        self.assertEqual(EQUIVALENCE_RELATIONS, {"iff", "definitional_unfolding"})

    def test_sources_must_not_depend_on_the_hidden_declaration(self) -> None:
        """保管方一侧的查询不设遮蔽，核验器不查这一条；评分入口自己按依赖闭包查，直接依赖、传递依赖、嵌套来源都算。"""
        kernel = self.score(cand.relabel(self.base, "t-hidden-source"), ev=evidence.evidence_item(self.bundle, "int1-hidden-source-k3"))
        self.assertEqual(kernel["evidence"]["verdict"], "supported")          # 核验器一侧没有发现问题
        self.assertEqual(kernel["evidence"]["hidden"], [])
        self.assertEqual((kernel["final_class"], kernel["reason_codes"]), ("rejected", ["policy_hidden_dependency"]))
        self.assertEqual(kernel["reconstruction"]["status"], "full_reconstruction")
        self.assertIn(K3, self.bundle["declarations"][evidence.OURS + "cube_truncation_via_hidden"]["depends_on"])
        self.assertNotIn(K3, self.bundle["declarations"][evidence.OURS + "cube_truncation_alt"]["depends_on"])

        source = evidence.SQUARE_TO_CUBE
        self.assertNotIn(K3, self.full["source_dependencies"][source])

        def with_first_premise_from(name: str, deps) -> dict:
            """让第一条前提也来自一个可见声明，其依赖闭包为 `deps`（None 表示没有闭包）。"""
            def change(e: dict) -> None:
                row = next(p for p in e["item"]["premises"] if p["premise"] == f"/{A}")
                row.update(source="visible_declaration", name=name)
                if deps is not None:
                    e["source_dependencies"][name] = deps
            return edited_evidence(self.full, change)

        def nested_from(name: str, deps) -> dict:
            def change(e: dict) -> None:
                row = next(p for p in e["item"]["premises"] if p["premise"] == f"/{B}/h_sq")
                row.update(source="visible_declaration", name=name)
                if deps is not None:
                    e["source_dependencies"][name] = deps
            return edited_evidence(self.full, change)

        rejected = {
            "second source depends on it transitively": edited_evidence(
                self.full, lambda e: e["source_dependencies"][source].append(K3)),
            "first source depends on it": with_first_premise_from("Vis.first", ["Vis.base", K3]),
            "source is the hidden declaration itself": with_first_premise_from(K3, []),
            "nested source depends on it": nested_from("Vis.nested", [K3]),
        }
        for label, ev in rejected.items():
            with self.subTest(case=label):
                result = self.score(ev=ev)
                self.assertEqual((result["final_class"], result["reason_codes"][0]), ("rejected", "policy_hidden_dependency"))
                self.assertNotIn("e1_full_reconstruction", result["reason_codes"])
        unknown = {
            "closure missing for the only source": edited_evidence(self.full, lambda e: e["source_dependencies"].pop(source)),
            "closure missing for the first source": with_first_premise_from("Vis.first", None),
            "closure missing for a nested source": nested_from("Vis.nested", None),
        }
        for label, ev in unknown.items():
            with self.subTest(case=label):
                result = self.score(ev=ev)
                self.assertEqual((result["final_class"], result["reason_codes"]), ("unknown", ["premise_source_isolation_unverified"]))
        # 对照：闭包齐全且不含隐藏声明时，这一关放行（合成的来源没有子前提，#34 的推导校验表达不了，停在未知）。
        clean = self.score(ev=with_first_premise_from("Vis.first", ["Vis.base"]))
        self.assertEqual((clean["final_class"], clean["reason_codes"]), ("unknown", ["evidence_derivation_not_verified"]))
        self.assertEqual(clean["reconstruction"]["evidence_derivation"], {"ok": False, "basis": "derivation_not_representable"})

    def test_evidence_gaps_and_inconsistencies_are_never_promoted(self) -> None:
        def edit(change, base=None) -> dict:
            return self.score(ev=edited_evidence(base or self.full, change))

        def first(e: dict) -> dict:
            return next(p for p in e["item"]["premises"] if p["premise"] == f"/{A}")

        def second(e: dict) -> dict:
            return next(p for p in e["item"]["premises"] if p["premise"] == f"/{B}")

        cases = {
            "non-whitelisted axiom": (lambda e: e["item"]["verification"]["axioms"].append("sorryAx"), "evidence_not_kernel_verified"),
            "not recompiled": (lambda e: e["item"]["verification"].update(recompiled=False), "evidence_not_kernel_verified"),
            "not kernel checked": (lambda e: e["item"]["verification"].update(kernel_checked=False), "evidence_not_kernel_verified"),
            "axioms missing": (lambda e: e["item"]["verification"].update(axioms=None), "evidence_not_kernel_verified"),
            "first source is not a fact": (lambda e: first(e).update(source="instance"), "premise_source_kind_unsupported"),
            "second source is not a fact": (lambda e: second(e).update(source="instance"), "premise_source_kind_unsupported"),
            "nested premise still open": (
                lambda e: e["item"]["open_premises"].append({"premise": f"/{B}/h_sq", "reason": "premise_unproved", "type": "x"}),
                "evidence_supported_with_open_premises"),
            "trace has a top-level premise the candidate lacks": (
                lambda e: e["item"]["premises"].append({"premise": "/h_extra", "name": "_h", "source": "local_hypothesis", "type": "x"}),
                "evidence_trace_not_covered_by_candidate"),
            "evidence checked in another slot": (lambda e: e["item"]["candidate"].update(slot_id="other-slot"), "evidence_not_bound"),
            "derivation not representable": (lambda e: e["item"].update(conclusion=None), "evidence_derivation_not_verified"),
        }
        for label, (change, code) in cases.items():
            with self.subTest(case=label):
                result = edit(change)
                self.assertEqual(result["final_class"], "unknown")
                self.assertIn(code, result["reason_codes"])
        # 两条前提同时没有来源：两条都点名，不只写第一条。
        both_open = evidence.evidence_item(self.bundle, "k3-before-evidence")
        result = edit(lambda e: (e["item"].update(premises=[]), e["item"]["open_premises"].insert(
            0, {"premise": f"/{A}", "reason": "premise_unproved", "type": "x"})), base=both_open)
        self.assertEqual(result["final_class"], "rejected")
        self.assertEqual([(m["name"], m["kind"]) for m in result["missing_items"]], [(A, "source_absent"), (B, "source_absent")])
        # 支持，但两条前提都不在轨迹里：两条都列为未核验。
        result = edit(lambda e: e["item"].update(premises=[]))
        self.assertEqual((result["final_class"], [m["name"] for m in result["missing_items"]]), ("unknown", [A, B]))

    def test_policy_conflicts_and_remaining_reason_codes(self) -> None:
        """核验器报告的每一种规则冲突都拒绝并原样带出原因。这些分支真实语料没有走到，用合成证据逐个走一遍。"""
        def conflict(reason: str) -> dict:
            return edited_evidence(evidence.evidence_item(self.bundle, "k3-hidden-answer"), lambda e: e["item"].update(reason=reason))

        for reason in ("hidden_dependency", "hidden_statement_restated", "goal_used_as_evidence", "goal_restated_as_evidence",
                       "goal_already_assumed", "disallowed_axiom"):
            with self.subTest(reason=reason):
                result = self.score(ev=conflict(reason))
                self.assertEqual((result["final_class"], result["reason_codes"][0]), ("rejected", f"policy_{reason}"))
                # 核验器报告的冲突记在补证条目的自检里；传给判据的轨迹那一项说的是产生候选的轨迹，校准对照不适用。
                self.assertFalse(result["reconstruction"]["evidence_derivation"]["ok"])
                self.assertEqual(result["reconstruction"]["flag_basis"]["trajectory_ok"], "producing_trajectory_audit:not_applicable")
        for reason in ("slot_mismatch", "source_version_mismatch"):
            with self.subTest(reason=reason):
                result = self.score(ev=conflict(reason))
                self.assertEqual((result["final_class"], result["reason_codes"][0]), ("rejected", "policy_slot_mismatch"))
                self.assertTrue(result["reconstruction"]["flags"]["cross_slot_unaligned"])
        restated = edited_evidence(evidence.evidence_item(self.bundle, "k3-budget"),
                                   lambda e: e["item"].update(reason="premise_restates_goal"))
        self.assertEqual(self.score(ev=restated)["reason_codes"][0], "policy_premise_restates_goal")
        # 候选槽位与隐藏记录不同：即使补证本身没有报告槽位问题，也按跨槽拒绝。
        elsewhere = cand.with_slot(self.base, "v4.34.1_mathlib-d13f23b7", "t-slot")
        same_slot_evidence = edited_evidence(self.full, lambda e: e["item"]["candidate"].update(slot_id=elsewhere["slot_id"]))
        for ev in (self.full, same_slot_evidence):
            result = self.score(elsewhere, ev=ev)
            self.assertEqual((result["final_class"], result["reason_codes"][0]), ("rejected", "policy_slot_mismatch"))
            self.assertEqual(result["reconstruction"]["flag_basis"]["cross_slot_unaligned"], "candidate_slot_differs_from_hidden")
        # 两条前提文本相同：判据的集合比较会把它们合并，无法逐条核对。
        twin = [self.hidden["premises"][0], self.hidden["premises"][1] | {"text": self.hidden["premises"][0]["text"]}]
        result = self.score(reseal(self.base, "candidate_sha256", premises=twin, candidate_id="t-twin"),
                            hidden=reseal(self.hidden, "hidden_sha256", premises=twin))
        self.assertEqual((result["final_class"], result["reason_codes"]), ("unknown", ["premise_text_collision"]))

    def test_evidence_about_another_goal_decides_nothing(self) -> None:
        """针对别的目标的补证既不能用来晋升，也不能用来拒绝：结论是未知，不点名任何缺项。"""
        for query in ("k3-premise-deleted", "k3-premise-refuted", "int1-cycle-source-uses-goal"):
            with self.subTest(query=query):
                ev = evidence.evidence_item(self.bundle, query)
                self.assertNotEqual(ev["item"]["goal"]["name"], GOAL)
                result = self.score(ev=ev)
                self.assertEqual((result["final_class"], result["reason_codes"], result["missing_items"]),
                                 ("unknown", ["evidence_goal_not_bound"], []))
                self.assertFalse(result["evidence"]["bound"])
                # 题目目标写成证据的那个目标时，同一条证据才给出确定的拒绝。
                bound = self.score(ev=ev, hidden=self.ctx.hidden_for(ev["item"]["goal"]["name"]))
                self.assertEqual(bound["final_class"], "rejected")

    def test_accepted_code_is_reported_only_for_accepted_candidates(self) -> None:
        _report, scores = calibration.build(self.bundle)
        for cid, s in scores["scores"].items():
            self.assertEqual("e1_full_reconstruction" in s["reason_codes"], s["final_class"] == "accepted", cid)
        self.assertEqual(sorted(c for c, s in scores["scores"].items() if s["final_class"] == "accepted"),
                         ["hb-full", "hb-source-b-alternative", "planted-k3"])
        # 入口自己也守着这条：哪条分支若把通过码写进非通过的结果，直接报错而不是输出。
        given = calibration.build_with_inputs(self.bundle)[2]["hb-hidden-source-k3"]  # 被拒，而原始状态是 full_reconstruction
        self.assertEqual(scores["scores"]["hb-hidden-source-k3"]["reconstruction"]["status"], "full_reconstruction")
        with mock.patch.object(scoring, "_raw_code", lambda status: [f"e1_{status}"]), self.assertRaises(HopError):
            scoring.score_candidate(given["hidden"], given["candidate"], given["evidence"], given["recheck"])

    def test_receipts_and_evidence_are_trusted_custodian_inputs(self) -> None:
        """写明信任边界，不是安全保证：连逐项结果一起改并重算自摘要的回执，评分入口发现不了。"""
        not_run = recheck.recheck_fixed_source(self.record, kernel_card=None)
        self.assertEqual(self.score(cand.candidate_from_record(
            self.record, candidate_id="t-not-run", origin="planted", slot=self.ctx.slot, recheck=not_run),
            receipt=not_run, hidden=cand.hidden_from_record(self.record, hidden_id="t", goal=GOAL, recheck=not_run))["final_class"], "unknown")
        checks = [c | {"status": "passed"} for c in not_run["checks"]]
        forged = reseal(not_run, "receipt_sha256", checks=checks, **recheck.execution_summary(
            checks, not_run["atlas_entries_binding"], not_run["upstream_recheck_from_source"]))
        self.assertEqual(forged["status"], "required_checks_passed")
        recheck.validate_receipt(forged)  # 形状与自洽性检查都过
        result = self.score(
            cand.candidate_from_record(self.record, candidate_id="t-forged", origin="planted", slot=self.ctx.slot, recheck=forged),
            receipt=forged, hidden=cand.hidden_from_record(self.record, hidden_id="t", goal=GOAL, recheck=forged))
        self.assertEqual(result["final_class"], "accepted")
        doc = (REPO_ROOT / "docs" / "INT1_MULTI_PREMISE_E1.md").read_text(encoding="utf-8")
        self.assertTrue("信任边界" in doc, "the document must state the trust boundary")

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
        self.assertEqual(self.report["calibration"]["policy_controls"], {"total": 7, "wrongly_accepted": 0})
        # 证伪的倒置陈述在读取证据之前就因结论不同被拒：这个分母记录分类，不是对接受条件的压力测试。
        for cid in ("hb-inverted-a", "hb-inverted-b", "hb-inverted-a-no-certificate"):
            self.assertEqual(self.scores["scores"][cid]["reconstruction"]["status"], "conclusion_mismatch")
        self.assertIn("不是对接受条件的压力测试", fa["note"])

    def test_every_control_states_its_task_goal_and_uses_evidence_about_that_goal(self) -> None:
        """对照的题目目标写在行里；用到补证的行，补证必须正是针对该目标的（否则评分入口不采用）。"""
        other_goals = {}
        for cid, row in self.rows.items():
            score = self.scores["scores"][cid]
            self.assertEqual(score["hidden"]["goal"], row["task_goal"], cid)
            if score["evidence"] is not None and cid not in ("hb-evidence-of-other-declaration", "hb-recheck-failed-sha"):
                self.assertTrue(score["evidence"]["bound"], cid)
                self.assertEqual(score["evidence"]["goal"], row["task_goal"], cid)
                self.assertEqual(row["actual"]["evidence"]["goal"], row["task_goal"], cid)
            if row["task_goal"] != GOAL:
                other_goals[cid] = row["task_goal"].rsplit(".", 1)[-1]
        self.assertEqual(other_goals, {
            "hb-source-a-removed": "K3WithoutLamZeta", "hb-source-a-refuted": "K3LamZetaRefuted",
            "hb-inverted-a": "K3Reversed", "hb-inverted-a-no-certificate": "K3Reversed", "hb-inverted-b": "K3ReversedTrunc",
            "hb-cycle-source-uses-goal": "goal_restated"})
        # 去掉 A 的来源用的目标与默认目标结论相同，只是少了 A 这条假设。
        full, without = self.bundle["declarations"][GOAL], self.bundle["declarations"][evidence.CASES + "K3WithoutLamZeta"]
        self.assertEqual(without["conclusion"], full["conclusion"])
        self.assertEqual(len(without["premises"]), len(full["premises"]) - 1)

    def test_hidden_source_controls_cover_both_detectors(self) -> None:
        by_closure, by_checker = self.scores["scores"]["hb-hidden-source-k3"], self.scores["scores"]["hb-hidden-source"]
        # 一条由评分入口按依赖闭包发现（核验器一侧为 supported）；一条由核验器按遮蔽名单发现。
        self.assertEqual((by_closure["evidence"]["verdict"], by_closure["evidence"]["hidden"]), ("supported", []))
        self.assertEqual(by_closure["reason_codes"], ["policy_hidden_dependency"])
        self.assertEqual(by_closure["premise_trace"][1]["source"]["source_name"], evidence.OURS + "cube_truncation_via_hidden")
        self.assertEqual((by_checker["evidence"]["verdict"], by_checker["evidence"]["reason"]), ("conflict", "hidden_dependency"))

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
        # 三种读法标为自主搜索，都没有轨迹审计；第三种被拒的确定理由是等价改写。诊断里的反事实写明它假定审计通过。
        self.assertEqual({r["actual"]["trajectory_audit"] for r in trace["rows"]}, {"not_supplied"})
        third = self.scores["scores"]["pair-iff-direction"]
        self.assertEqual((third["reason_codes"], third["reconstruction"]["flags"]["trajectory_ok"]),
                         (["e1_invalid_derivation", "relation_equivalence_only"], False))
        self.assertEqual((trace["diagnostic_only"]["iff_direction_status_if_v4_flag_were_off"],
                          trace["diagnostic_only"]["assumes_trajectory_audit_passed"]), ("full_reconstruction", True))
        # 「不闭合」不是单由数学决定的：按现有输入，三种读法在回执这一关就都被拦住，按构造到不了 accepted。报告里写明，现算。
        self.assertIs(trace["accepted_reachable"], False)
        self.assertEqual(list(trace["recheck_blocks_promotion"]), [r["candidate_id"] for r in trace["rows"]])
        for row in trace["rows"]:
            full = self.scores["scores"][row["candidate_id"]]
            self.assertEqual(trace["recheck_blocks_promotion"][row["candidate_id"]], full["recheck"]["blocks_promotion"])
            self.assertIn("fixed_source_recheck_unbound", full["recheck"]["blocks_promotion"])
            self.assertEqual((row["actual"]["recheck_status"], full["evidence"]["provider"]), ("unbound", "relation_evidence_corpus_report"))
            # 候选是带声明的可见声明，不是被隐藏的声明：它的回执是关于它自己的，绑定不到隐藏声明上。
            self.assertEqual((full["candidate"]["declaration"], full["hidden"]["declaration"]),
                             (trace["pair"]["candidate"], trace["pair"]["withheld"]))
        self.assertEqual([bool(self.scores["scores"][r["candidate_id"]]["candidate"]["variant"]) for r in trace["rows"]], [False, True, True])
        for needle in ("按构造到不了 accepted", "不是单由数学决定的", "unbound", "not_supplied", "没有源码摘要固定"):
            self.assertIn(needle, trace["accepted_unreachable_because"])
        unmet = {x["code"]: x["summary"] for x in self.report["unmet_items"]}
        self.assertIn("按构造都到不了 accepted", unmet["pair_49_does_not_close"])
        self.assertIn("不表示闭合", unmet["pair_49_does_not_close"])
        self.assertTrue(any("pair_trace.accepted_unreachable_because" in x for x in self.report["limits"]))
        summary = render.markdown(self.report)
        self.assertIn("**按构造到不了通过。** " + trace["accepted_unreachable_because"], summary)
        # 换成带声明的候选能拿到的最好的输入也一样：回执只能是它自己的，过不了“被复核的必须是隐藏声明”这一条。
        given = calibration.build_with_inputs(self.bundle)[2]["pair-as-declared"]
        own = scoring._recheck_gate(given["hidden"], given["candidate"], given["recheck"], None)
        self.assertEqual(own, ("unbound", ["fixed_source_recheck_unbound"]))
        hidden_receipt = self.ctx.kernel_record(trace["pair"]["withheld"])[1]
        self.assertEqual(scoring._recheck_gate(given["hidden"], given["candidate"], hidden_receipt, None),
                         ("unbound", ["fixed_source_recheck_unbound"]))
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
        # 回归（复核意见 F3）：planted-k3 不是遮蔽正例。它与校准行 hb-full 是同一组评分输入，只换了三个标签；
        # 计分用的补证是保管方一侧没有设遮蔽的查询。报告里这些都是现算的，这里再独立核一遍。
        k3 = planted["heath_brown_k3"]
        self.assertEqual(k3["scoring_inputs_compared_with"], {
            "candidate_id": "hb-full", "same_hidden": True, "same_evidence": True, "same_recheck": True,
            "candidate_fields_that_differ": ["candidate_id", "generator", "origin"]})
        self.assertEqual(k3["kernel_evidence_query"], {"id": "k3-after-evidence", "hidden": [], "obtained_under_masking": False})
        self.assertIs(k3["is_masked_positive"], False)
        self.assertIs(planted["masked_positive_found"], False)
        self.assertIs(self.report["findings"]["real_masked_positive_found"], False)

        def leaves(doc, path=""):
            if isinstance(doc, dict):
                for key, value in doc.items():
                    yield from leaves(value, f"{path}/{key}")
            else:
                yield path, doc

        full_row, planted_row = (dict(leaves(self.scores["scores"][cid])) for cid in ("hb-full", "planted-k3"))
        self.assertEqual(sorted(k for k in full_row if full_row[k] != planted_row[k]), [
            "/candidate/generator", "/candidate/origin", "/candidate_id", "/receipts/candidate_sha256", "/score_sha256"])
        self.assertEqual(self.scores["scores"]["planted-k3"]["evidence"]["hidden"], [])
        summary = render.markdown(self.report)
        self.assertIn("遮蔽下得到的正例：**没有**", summary)
        self.assertIn("是否遮蔽正例：**否**", summary)
        self.assertIn("它与校准行 `hb-full` 的评分输入逐项比较：隐藏记录、补证条目、复核回执相同", summary)
        self.assertNotIn(f"`planted-k3`：遮蔽 `{K3}`", summary)
        self.assertNotIn("### 表 1 预置阳性", summary)
        self.assertIn("planted_copy_of_hidden_statement_reaches_accepted", self.report["calibration_checks"])
        self.assertNotIn("planted_masked_positive_reaches_accepted", self.report["calibration_checks"])
        # 先算遮蔽表、后算校准矩阵没有可比较的 hb-full：直接报错，不留一个没算的字段。
        with self.assertRaises(ValueError):
            calibration.masked_positive(calibration.Context(self.bundle))

        corpus23 = planted["corpus_23_cases"]
        self.assertEqual([r["case_index"] for r in corpus23["rows"]], list(range(23)))
        self.assertEqual((corpus23["totals"]["total"], corpus23["totals"]["accepted"]), (23, 0))
        self.assertEqual(planted["reachable_positive_in_corpus_23"], 0)
        # 这张表按构造到不了 accepted，报告里写明，不把 0/23 当作可达性测量。
        self.assertIs(corpus23["accepted_reachable"], False)
        self.assertIn("不是可达性测量", corpus23["accepted_unreachable_because"])
        case11 = self.scores["scores"]["planted-corpus:11"]
        self.assertEqual((case11["final_class"], case11["reason_codes"]),
                         ("rejected", ["e1_invalid_derivation", "relation_definitional_unfolding_only"]))
        self.assertEqual(case11["evidence"]["relation_hint"], "definitional_unfolding")
        self.assertEqual({r["actual"]["recheck_kernel_independence"] for r in corpus23["rows"]}, {"same_origin"})
        # 把这一行的 V4 代理量强行放开，后面仍被“补证没有源码摘要固定”拦住：结构上到不了 accepted。
        inputs = calibration.build_with_inputs(self.bundle)[2]["planted-corpus:11"]
        with mock.patch.dict(scoring._EQUIVALENCE_HINTS, clear=True), \
                mock.patch.object(scoring, "_v4", lambda *_a: {"decision": "released", "code": None}):
            forced = scoring.score_candidate(inputs["hidden"], inputs["candidate"], inputs["evidence"], inputs["recheck"])
        self.assertEqual((forced["final_class"], forced["reason_codes"]), ("unknown", ["evidence_source_not_pinned"]))
        # 回归（复核意见 F1）：自主搜索的三张子表都按构造到不了 accepted，生成器那一张也不例外。
        self.assertEqual({k: auto[k]["accepted_reachable"] for k in ("k3_masked_retrieval", "k3_bridge_generator", "case_pair_e1_candidates")},
                         {"k3_masked_retrieval": False, "k3_bridge_generator": False, "case_pair_e1_candidates": False})
        self.assertEqual(auto["accepted_reachable_tables"], [])
        generator = auto["k3_bridge_generator"]
        self.assertNotIn("accepted_reachable_note", generator)
        self.assertEqual((generator["max_premises_per_candidate"], generator["hidden_premises"]), (1, 2))
        for needle in ("恒为单前提", "不是测量"):
            self.assertIn(needle, generator["accepted_unreachable_because"])
        # 生成器的候选拿到了保管方的补证、回执与有效的轨迹审计，挡住它们的是陈述本身：只有一条前提。
        for row in generator["rows"]:
            score = self.scores["scores"][row["candidate_id"]]
            self.assertEqual((score["recheck"]["present"], score["evidence"]["query_id"]), (True, "k3-after-evidence"))
            self.assertIn(score["reconstruction"]["status"], ("partial_premise_match", "premise_mismatch"))
            self.assertEqual((row["premise_count"], len(score["premise_trace"])), (1, 1))
            self.assertEqual((row["trajectory_audit_valid"], row["actual"]["trajectory_audit"], score["trajectory_audit"]["auditor"]),
                             (True, "passed", calibration.TRAJECTORY_AUDITOR))
            self.assertTrue(score["reconstruction"]["flags"]["trajectory_ok"])
        # 检索与 #34 原始候选没有可用的轨迹审计，如实记 not_supplied。
        self.assertEqual(auto["trajectory_audits"], {"not_supplied": 44, "passed": 3})
        self.assertEqual({r["actual"]["trajectory_audit"] for r in auto["k3_masked_retrieval"]["rows"] + auto["case_pair_e1_candidates"]["rows"]},
                         {"not_supplied"})

        self.assertEqual(auto["k3_masked_retrieval"]["totals"]["total"], len(self.bundle["plan"]["evidence_sets"][evidence.RETRIEVAL_SET]))
        self.assertEqual(auto["case_pair_e1_candidates"]["totals"]["total"], 5)
        self.assertEqual(auto["k3_bridge_generator"]["max_premises_per_candidate"], 1)
        total = sum(auto[k]["totals"]["total"] for k in ("k3_masked_retrieval", "k3_bridge_generator", "case_pair_e1_candidates"))
        self.assertEqual(auto["totals"]["total"], total)
        self.assertEqual((auto["totals"]["accepted"], auto["totals"]["search_successes"]), (0, 0))
        self.assertFalse(auto["autonomous_positive_found"])
        self.assertEqual([b["code"] for b in auto["blockers"]], [b["code"] for b in calibration.BLOCKERS])
        # 回归（复核意见 F2）：阻塞清单只列搜索一侧与上游的限制。评分入口自己的规则不在里面，引用也不指向本包。
        self.assertEqual([b["code"] for b in auto["blockers"]], [
            "generator_single_premise", "v4_missing_trusted_relation", "candidate_names_hidden_declaration",
            "retrieval_only_proposes_existing_declarations", "no_kernel_check_for_free_statements"])
        for blocker in auto["blockers"]:
            self.assertFalse([ref for ref in blocker["refs"] if ref.startswith("research/multi_premise/")], blocker["code"])
        self.assertTrue(any("本评分入口的限制" in x for x in self.report["limits"]))
        # 回归：报告不再说“文本里写到前提名的陈述不会误通过”。写的是实际的规则，以及已提交结果有没有走到它（现算）。
        limits = self.report["limits"]
        self.assertFalse([x for x in limits if "不会误通过" in x])
        rule = next(x for x in limits if scoring.NAME_REFERENCE_CODE in x)
        for needle in ("完整的标识符记号", "（前提名，文本）必须与隐藏记录逐对相同", "带名字的陈述摘要也必须相同", "记 unknown",
                       "h1 不算出现在 h10、h1'、foo.h1 里", "h1.symm、h1.1 算"):
            self.assertIn(needle, rule)
        scan = self.report["premise_name_reference_scan"]
        self.assertEqual(scan, {
            "kernel_declarations_scanned": len(self.bundle["declarations"]), "kernel_declarations_referencing_a_premise_name": [],
            "free_statements_scored": 3, "free_statements_referencing_a_premise_name": [], "candidates_with_reason_code": [],
            "reason_code": "free_statement_references_premise_name",
            # 另两条规则的同一种扫描（新增的项）：文本里没写出来的项，与碰到前提的 let 绑定。
            "kernel_declarations_with_an_omitted_term_marker": [], "free_statements_with_an_omitted_term_marker": [],
            "free_statements_with_a_let_binding_conflict": [], "free_statements_carrying_let_bindings": [],
            "public_sample_record": {"let_bindings": 3, "let_binding_conflicts": [], "omitted_term_markers": []},
            "candidates_with_related_reason_codes": {"free_statement_text_omits_a_term": [],
                                                     "free_statement_let_binding_not_comparable": []}})
        self.assertEqual(scan["kernel_declarations_scanned"], 48)
        self.assertTrue(any(f"证据包里 {scan['kernel_declarations_scanned']} 条声明中有 0 条" in x and "3 条自由陈述里有 0 条" in x for x in limits))
        # 回归（复核意见 F1 至 F3）：报告不再说这条规则“宁可多报”，写明另两条规则、有意多报的几处与仍然看不见的那一类。
        self.assertFalse([x for x in limits if "宁可多报" in x])
        for needle in ("照抄 Lean 4", "h1ᶜ、h1²、λh1 也算写到 h1", "有意多报的几处"):
            self.assertIn(needle, rule)
        others = next(x for x in limits if scoring.OMITTED_TERM_CODE in x)
        for needle in (scoring.LET_BINDING_CODE, "h3 : P h1.symm 印出来是 h3 : P ⋯", "名字逐对相同也不行", "自由陈述自己带 let 绑定",
                       "隐式参数与实例参数", "没有处理", "仍会被当成同一条"):
            self.assertIn(needle, others)
        self.assertTrue(any("有 0 条带没写出来的项的记号" in x and "带 let 绑定的自由陈述 0 条" in x and "其中碰到前提的 0 个" in x for x in limits))
        # 独立再数一遍：证据包里没有哪条声明的前提或结论写到它自己的前提名；计分的自由陈述只有生成器的三条。
        for name, card in self.bundle["declarations"].items():
            texts = [p["type"] for p in card["premises"]] + [card["conclusion"] or ""]
            self.assertFalse([p["name"] for p in card["premises"] if any(cand.mentions_identifier(t, p["name"]) for t in texts)], name)
        self.assertEqual(sorted(cid for cid, s in self.scores["scores"].items() if s["candidate"]["declaration"] is None),
                         [f"generator-k3:{k}" for k in range(3)])
        self.assertFalse([cid for cid, s in self.scores["scores"].items() if scoring.NAME_REFERENCE_CODE in s["reason_codes"]])
        # 另两条规则同样独立再数一遍：证据包的声明里没有那些记号，三条自由陈述都不带 let 绑定，没有候选得到这两个原因码。
        inputs = calibration.build_with_inputs(self.bundle)[2]
        for name, card in self.bundle["declarations"].items():
            for text in [p["type"] for p in card["premises"]] + [card["conclusion"] or ""]:
                self.assertFalse([m for m in ("⋯", "…", "..", "?", "‹", "›", "sorry") if m in text], name)
                self.assertFalse([w for w in text.replace("(", " ").replace(")", " ").split() if w in ("_", "by")], name)
        self.assertEqual([inputs[f"generator-k3:{k}"]["candidate"]["let_bindings"] for k in range(3)], [[], [], []])
        self.assertEqual([inputs[f"generator-k3:{k}"]["hidden"]["let_bindings"] for k in range(3)], [[], [], []])
        self.assertFalse([cid for cid, s in self.scores["scores"].items()
                          if {scoring.OMITTED_TERM_CODE, scoring.LET_BINDING_CODE} & set(s["reason_codes"])])
        # 取自 #49 语料报告的补证行：两个核验标志是本包写死的，报告里明说，条数现算。
        presumed = sorted(cid for cid, s in self.scores["scores"].items()
                          if s["evidence"] and s["evidence"].get("provider") == "relation_evidence_corpus_report" and s["evidence"]["kernel_verified"])
        self.assertEqual(len(presumed), 7)
        flags = next(x for x in limits if "写死的 true" in x)
        self.assertIn(f"{len(presumed)} 条计分因此显示 kernel_verified: true（{'、'.join(presumed)}）", flags)
        self.assertIn("不是读出来的实测", flags)
        row = self.ctx.report["goal_directed_cases"][11]["supported"][0]
        self.assertFalse({"kernel_checked", "recompiled"} & set(row))
        # 预置与自主两张表没有共用的候选。
        ids = lambda rows: {r["candidate_id"] for r in rows}  # noqa: E731
        planted_ids = ids(corpus23["rows"]) | {"planted-k3"}
        auto_ids = ids(auto["k3_masked_retrieval"]["rows"]) | ids(auto["k3_bridge_generator"]["rows"]) | ids(auto["case_pair_e1_candidates"]["rows"])
        self.assertFalse(planted_ids & auto_ids)
        for cid, s in self.scores["scores"].items():
            if s["counts_as_search_success"]:
                self.fail(f"{cid} counted as a search success")

    def test_generator_shaped_free_statement_is_stopped_only_by_having_one_premise(self) -> None:
        """合成检查，不是测量（复核意见 F1 / F2）。生成器那张表到不了 accepted 的原因是适配器只能包出单前提陈述，不是前提名。

        按适配器的样子（内核文本、随手起的前提名、有效的轨迹审计）合成候选：单前提的每一种都被拒，
        两条前提都带上的那一条在同一入口通过。后者不是生成器给出的，不进任何表。
        """
        record, receipt = self.ctx.kernel_record(K3)
        hidden = cand.hidden_from_record(record, hidden_id="t-f1", goal=GOAL, recheck=receipt)
        self.assertEqual(len(hidden["premises"]), self.report["masked_positive"]["autonomous_search"]["k3_bridge_generator"]["hidden_premises"])

        def shaped(candidate_id: str, premises: list) -> dict:
            free = cand.free_statement(candidate_id=candidate_id, origin="autonomous_search", generator=calibration.GENERATOR,
                                       slot=self.ctx.slot, text_form="kernel_pp", premises=premises, conclusion=record["conclusion"]["text"])
            return scoring.score_candidate(hidden, free, self.ctx.evidence("k3-after-evidence"), receipt, trajectory_audit=self.audit(free))

        for i, premise in enumerate(record["premises"]):
            one = shaped(f"t-f1-one-{i}", [("bridge_premise", premise["text"])])
            self.assertEqual((one["final_class"], one["reason_codes"], one["trajectory_audit"]["status"]),
                             ("rejected", ["e1_partial_premise_match"], "passed"))
        # 已提交的三条生成器候选里有两条正是这个样子：各自命中隐藏引理的一条前提，缺另一条。
        committed = [self.scores["scores"][f"generator-k3:{k}"] for k in range(3)]
        self.assertEqual(sorted(s["reconstruction"]["status"] for s in committed),
                         ["partial_premise_match", "partial_premise_match", "premise_mismatch"])
        two = shaped("t-f1-two", [(f"bridge_premise_{i}", p["text"]) for i, p in enumerate(record["premises"])])
        self.assertEqual((two["final_class"], two["reason_codes"], two["counts_as_search_success"]),
                         ("accepted", ["e1_full_reconstruction"], True))

    def test_blocker_references_point_at_existing_lines(self) -> None:
        for blocker in calibration.BLOCKERS:
            for ref in blocker["refs"]:
                path, _, lines = ref.partition(":")
                self.assertTrue((REPO_ROOT / path).is_file(), ref)
                if lines:
                    last = int(lines.split("-")[-1])
                    self.assertLessEqual(last, len((REPO_ROOT / path).read_text(encoding="utf-8").splitlines()), ref)

    def test_calibration_checks_are_not_the_issue_acceptance(self) -> None:
        """机器可读的结果里，校准自检与 issue 验收分开：自检全过时，未过项照样列出。"""
        report = self.report
        self.assertNotIn("acceptance_met", report)
        self.assertNotIn("acceptance", report)
        self.assertTrue(report["calibration_checks_met"])
        # 回归（复核意见 F3）：第四项是“未满足”，不是“部分满足”：没有遮蔽下得到的正例，预置行不能充数。
        self.assertEqual([x["status"] for x in report["issue_acceptance"]], ["met", "met", "met", "not_met"])
        # 第三项的 met 只表示追踪并报告了；结论是不闭合，并且按现有输入按构造也到不了 accepted。
        self.assertTrue(report["issue_acceptance"][2]["finding"].startswith("不闭合；按现有输入在本入口里按构造也到不了 accepted"))
        self.assertIn("met 只表示追踪并报告了", report["issue_acceptance"][2]["finding"])
        self.assertIn("没有找到真实遮蔽正例", report["issue_acceptance"][3]["finding"])
        self.assertEqual([x["code"] for x in report["unmet_items"]], [
            "pair_49_does_not_close", "no_real_masked_positive", "no_autonomous_masked_positive",
            "planted_positive_not_pure_real_corpus", "depends_on_unmerged_pr58", "fixed_source_recheck_not_fully_executed"])
        summary = render.markdown(report)
        for item in report["unmet_items"]:
            self.assertIn(f"`{item['code']}`", summary)
        self.assertIn("校准自检（不是 issue 验收）", summary)
        self.assertNotIn("| partial |", summary)
        self.assertIn("| not_met |", summary)

    def test_report_never_summarises_a_partially_executed_recheck_as_a_plain_pass(self) -> None:
        """回归：报告、摘要与逐候选结果里，凡是回执有未执行项的地方，状态都不是不带限定的 passed。"""
        report, scores = self.report, self.scores["scores"]
        top = report["inputs"]["source_recheck"]
        self.assertEqual(top["status"], self.receipt["status"])
        self.assertNotEqual(top["status"], "passed")
        self.assertEqual((top["executed_checks"], top["unexecuted_checks"], top["not_applicable_checks"]),
                         (self.receipt["executed_checks"], self.receipt["unexecuted_checks"], self.receipt["not_applicable_checks"]))
        self.assertEqual([u["id"] for u in top["unexecuted_checks"]], ["atlas_entries_binding", "upstream_recheck_from_source"])
        compact = {r["candidate_id"]: r["actual"] for r in CommittedArtifactTests._compact_rows(report)}
        self.assertEqual(sorted(compact), sorted(scores))
        for cid, score in scores.items():
            view = score["recheck"]
            if view["unexecuted_checks"] or not view["present"]:
                self.assertNotEqual(view["status"], "passed", cid)
            self.assertEqual(compact[cid]["recheck_status"], view["status"], cid)
            self.assertEqual(compact[cid]["recheck_unexecuted_checks"],
                             None if view["unexecuted_checks"] is None else [u["id"] for u in view["unexecuted_checks"]], cid)
            if score["final_class"] == "accepted":  # 晋升只发生在必过项全过的回执上
                self.assertIn(view["status"], recheck.PROMOTABLE_STATUSES, cid)
        self.assertNotIn("passed", {s["recheck"]["status"] for s in scores.values()})
        self.assertTrue(report["calibration_checks"]["recheck_with_unexecuted_checks_never_reported_as_passed"])
        # 覆盖范围的汇总：3 条通过全部建立在有未执行项的回执上，没有一条建立在全部执行了的回执上。
        coverage = report["source_recheck_coverage"]
        accepted = sorted(cid for cid, s in scores.items() if s["final_class"] == "accepted")
        self.assertEqual(accepted, ["hb-full", "hb-source-b-alternative", "planted-k3"])
        self.assertEqual((coverage["accepted"], coverage["accepted_on_recheck_with_unexecuted_checks"],
                          coverage["accepted_on_fully_executed_recheck"]), (3, 3, 0))
        self.assertEqual(sum(coverage["candidates_by_recheck_status"].values()), report["candidates_scored"])
        self.assertNotIn("passed", coverage["candidates_by_recheck_status"])
        # 没执行的项按候选计数：上游复核对每一份回执都不可用；内核三项只在用到“内核对照未运行”那份回执的两条对照上没执行；
        # atlas 只对带图谱摘要的记录（#58 样例）适用，取自内核导出的记录记不适用。
        present = sum(s["recheck"]["present"] for s in scores.values())
        no_kernel = sorted(cid for cid, c in compact.items() if "kernel_declaration" in (c["recheck_unexecuted_checks"] or []))
        self.assertEqual(no_kernel, ["hb-recheck-not-run", "hb-recheck-unbound"])
        self.assertEqual(coverage["unexecuted_checks_by_candidate_count"], {
            "atlas_entries_binding:not_run": sum(
                "atlas_entries_binding" in (c["recheck_unexecuted_checks"] or []) for c in compact.values()),
            "kernel_declaration:not_run": 2, "kernel_premise_names:not_run": 2, "kernel_text_bridge:not_run": 2,
            "upstream_recheck_from_source:not_available": present})
        self.assertEqual((present, coverage["unexecuted_checks_by_candidate_count"]["atlas_entries_binding:not_run"]), (94, 26))
        # 未过项与限制里都写着。
        unmet = {x["code"]: x["summary"] for x in report["unmet_items"]}
        for needle in ("required_checks_passed", "不是整体通过", "atlas_entries_binding（not_run）",
                       "upstream_recheck_from_source（not_available）"):
            self.assertIn(needle, unmet["fixed_source_recheck_not_fully_executed"])
        # 这一条说的是报告里的回执，不是某一次运行（某次运行可能另外执行了 atlas 核对）。
        self.assertTrue(unmet["fixed_source_recheck_not_fully_executed"].startswith("报告里的固定源复核回执"))
        self.assertIn("该次运行输出的 fixed_source_recheck", unmet["fixed_source_recheck_not_fully_executed"])
        self.assertTrue(any("required_checks_passed" in x for x in report["limits"]))
        # Markdown 摘要：单独一节，写明不是整体通过，逐条列出没执行的项。
        summary = render.markdown(report)
        self.assertIn("## 固定源复核的覆盖范围", summary)
        self.assertIn("状态 `required_checks_passed`。**这不是整体通过**", summary)
        self.assertNotIn("状态 `passed`", summary)
        for u in top["unexecuted_checks"]:
            self.assertIn(f"- 未执行 `{u['id']}`（`{u['status']}`）", summary)
        # 每次运行的 atlas 结果在哪里：只有 `cli run` 写 run-status.json，`export-inputs` 写清单，另外两个只打印。
        self.assertIn("`cli run` 的结果写进 `run-status.json`，`cli export-inputs` 的写进 `inputs-manifest.json`，"
                      "`cli recheck` / `cli atlas-check` 的只在各自的输出里", summary)
        self.assertNotIn("`cli atlas-check` 逐次执行，结果见 `run-status.json`", summary)
        # 渲染器只在回执状态确为 passed 时才写“每一项都执行并通过”。
        whole = copy.deepcopy(report)
        whole["inputs"]["source_recheck"] |= {"status": "passed", "unexecuted_checks": []}
        self.assertIn("每一项都执行并通过", render.markdown(whole))
        self.assertNotIn("每一项都执行并通过", summary)

    def test_a_mismatching_atlas_reindex_blocks_every_promotion_that_rests_on_the_receipt(self) -> None:
        """本次运行重新索引得到的摘要与记录不一致时，报告按 failed 的回执重算：依赖它的候选一条都不晋升。"""
        report, scores = calibration.build(self.bundle, atlas_mismatch_sha256="0" * 64)
        self.assertEqual(report["inputs"]["source_recheck"]["status"], "failed")
        self.assertEqual(report["inputs"]["source_recheck"]["atlas_entries_binding"], "failed")
        self.assertEqual([cid for cid, s in scores["scores"].items() if s["final_class"] == "accepted"], [])
        for cid in ("hb-full", "hb-source-b-alternative", "planted-k3"):
            s = scores["scores"][cid]
            self.assertEqual((s["final_class"], s["reason_codes"]), ("unknown", ["fixed_source_recheck_failed"]), cid)
        self.assertFalse(report["calibration_checks_met"])
        self.assertFalse(report["calibration_checks"]["full_a_plus_b_accepted"])
        # 收紧只有一个方向：原来被拒绝或未知的候选，没有一条因此变成通过或换了类别。
        for cid, s in scores["scores"].items():
            before = self.scores["scores"][cid]["final_class"]
            self.assertEqual(s["final_class"], "unknown" if before == "accepted" else before, cid)
        self.assertIn("本次运行里执行了，结果 `failed`", render.markdown(report))
        # 一致的重新索引结果不属于报告（否则有无 pm-atlas 会得到两份报告），传进来是用法错误。
        with self.assertRaises(ValueError):
            calibration.build(self.bundle, atlas_mismatch_sha256=self.record["version"]["atlas_entries_sha256"])

    def test_a_mismatching_atlas_reindex_also_blocks_receipts_of_records_without_an_atlas_digest(self) -> None:
        """回归（复核意见 S1）：重新索引不一致时，取自内核导出的记录（自身不带图谱摘要）的回执也是 failed。

        自主搜索表里的自由陈述用的是 k3 的这样一份回执。原来它在不一致时仍是 `required_checks_passed`，
        一条与隐藏引理逐项相同的自由陈述照样 `accepted` 并计入搜索成功，而同一次 `run` 报告的是 atlas 不一致。
        这里的自由陈述是合成的（已提交的 100 个候选里没有这样一条），只用来走这条路径。
        """
        def free_statement_through(ctx) -> tuple[dict, dict]:
            record, receipt = ctx.kernel_record(K3)
            hidden = cand.hidden_from_record(record, hidden_id="t-s1", goal=GOAL, recheck=receipt)
            free = cand.free_statement(
                candidate_id="t-s1-free", origin="autonomous_search", generator="test", slot=ctx.slot, text_form="kernel_pp",
                premises=[(p["name"], p["text"]) for p in record["premises"]], conclusion=record["conclusion"]["text"])
            audit = cand.trajectory_audit_record(free, auditor="test", valid=True, trajectory="synthetic",
                                                 findings={"unknown_node_ids": [], "leaked_terms": []})
            return receipt, scoring.score_candidate(hidden, free, ctx.evidence("k3-after-evidence"), receipt, trajectory_audit=audit)

        # 对照：没有不一致时这条路径可达（回执 same_origin，atlas 不适用）。
        receipt, result = free_statement_through(self.ctx)
        self.assertEqual((receipt["status"], receipt["atlas_entries_binding"]["status"], receipt["kernel_independence"]),
                         ("required_checks_passed", "not_applicable", "same_origin"))
        self.assertEqual((result["final_class"], result["counts_as_search_success"]), ("accepted", True))

        expected = self.record["version"]["atlas_entries_sha256"]
        ctx = calibration.Context(self.bundle, "0" * 64)
        receipt, result = free_statement_through(ctx)
        self.assertEqual((receipt["status"], receipt["atlas_entries_binding"]["status"]), ("failed", "failed"))
        self.assertIn(f"slot re-index {'0' * 64}, slot reference {expected}", receipt["atlas_entries_binding"]["detail"])
        self.assertIn("atlas_entries_binding", receipt["executed_checks"])
        self.assertEqual((result["final_class"], result["reason_codes"], result["counts_as_search_success"]),
                         ("unknown", ["fixed_source_recheck_failed"], False))
        self.assertEqual(result["reconstruction"]["status"], "full_reconstruction")  # 拦住它的只有回执

        # 整次构造：没有一份回执还能支持晋升，没有一条候选的复核状态还是可晋升的。
        _report, scores, inputs = calibration.build_with_inputs(self.bundle, atlas_mismatch_sha256="0" * 64)
        receipts = [given["recheck"] for given in inputs.values() if given["recheck"] is not None]
        self.assertEqual(len(receipts), 94)
        self.assertEqual({r["status"] for r in receipts}, {"failed"})
        self.assertEqual({r["atlas_entries_binding"]["status"] for r in receipts}, {"failed"})
        statuses = {s["recheck"]["status"] for s in scores["scores"].values()}
        self.assertFalse(statuses & set(recheck.PROMOTABLE_STATUSES), statuses)
        self.assertEqual(statuses, {"failed", "unbound", "missing"})
        # 生成器那张表的三条候选：陈述本来就对不上（rejected 不变），现在连回执也不是可晋升的。
        for cid in ("generator-k3:0", "generator-k3:1", "generator-k3:2"):
            self.assertEqual((scores["scores"][cid]["final_class"], scores["scores"][cid]["recheck"]["status"],
                              self.scores["scores"][cid]["recheck"]["status"]), ("rejected", "failed", "required_checks_passed"), cid)
        # 没有不一致时什么都不变：槽位参照只在不一致时起作用。
        self.assertEqual(calibration.build_with_inputs(self.bundle)[0], self.report)

    def test_every_candidate_can_be_replayed_from_its_exported_inputs(self) -> None:
        _report, scores, inputs = calibration.build_with_inputs(self.bundle)
        self.assertEqual(sorted(inputs), sorted(scores["scores"]))
        for cid, given in inputs.items():
            again = scoring.score_candidate(given["hidden"], given["candidate"], given["evidence"], given["recheck"],
                                            certificate=given["certificate"], trajectory_audit=given["trajectory_audit"])
            self.assertEqual(again, scores["scores"][cid], cid)
        # 轨迹审计随候选一起留存：只有生成器那三条有，各自钉在自己的候选上。
        audited = {cid: given["trajectory_audit"] for cid, given in inputs.items() if given["trajectory_audit"] is not None}
        self.assertEqual(sorted(audited), ["generator-k3:0", "generator-k3:1", "generator-k3:2"])
        for cid, audit in audited.items():
            self.assertEqual((audit["candidate_sha256"], audit["valid"], audit["auditor"]),
                             (inputs[cid]["candidate"]["candidate_sha256"], True, calibration.TRAJECTORY_AUDITOR))
            # 不带这份审计重放同一条候选，轨迹那一项就不成立（这三条本来就因陈述不符被拒，类别不变）。
            without = scoring.score_candidate(inputs[cid]["hidden"], inputs[cid]["candidate"], inputs[cid]["evidence"], inputs[cid]["recheck"])
            self.assertEqual((without["reconstruction"]["flags"]["trajectory_ok"], without["final_class"]), (False, "rejected"))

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
        refused(lambda b: b["certificates"][0].update({"class": "certified_true"}))
        with self.assertRaises(ContractError):
            evidence.verify_bundle(self.bundle | {"counts": {}})

    def test_bundle_is_refused_when_a_slot_source_or_a_reused_query_changed(self) -> None:
        """两道各自独立的门：槽位源码文件的实际摘要，与沿用查询同 #49 示例请求的逐字比较。"""
        evidence.verify_bundle(self.bundle)
        real = evidence.file_sha256
        lean = REPO_ROOT / "research" / "multi_premise" / "lean" / "MultiPremiseCases.lean"
        with mock.patch.object(evidence, "file_sha256", lambda path: "0" * 64 if Path(path) == lean else real(path)):
            with self.assertRaisesRegex(ContractError, "source digest mismatch"):
                evidence.verify_bundle(self.bundle)
        example = load_json(evidence.EXAMPLE_REQUEST)
        changed = copy.deepcopy(example)
        next(q for q in changed["queries"] if q["id"] == "k3-after-evidence")["note"] = "edited upstream"
        with mock.patch.object(evidence, "load_json", lambda path: changed if Path(path) == evidence.EXAMPLE_REQUEST else load_json(path)):
            with self.assertRaisesRegex(ContractError, "differs from the #49 example request"):
                evidence.verify_bundle(self.bundle)

    def test_committed_report_is_rederived_exactly(self) -> None:
        report, scores = calibration.build(self.bundle)
        self.assertEqual(report, load_json(DATA / "int1-report.json"))
        self.assertEqual(render.markdown(report), (DATA / "int1-report.md").read_text(encoding="utf-8"))
        self.assertTrue(report["calibration_checks_met"])
        self.assertTrue(all(report["calibration_checks"].values()), report["calibration_checks"])
        self.assertTrue(sealed(report, "report_sha256"))
        # 逐候选的完整计分结果不入库（体积大，可逐字节重新生成），报告里记着它的摘要与每条的摘要。
        self.assertFalse((DATA / "int1-scores.json").exists())
        self.assertTrue(sealed(scores, "scores_sha256"))
        self.assertEqual(report["scores_sha256"], scores["scores_sha256"])
        compact = {r["candidate_id"]: r["actual"] for r in self._compact_rows(report)}
        self.assertEqual(sorted(compact), sorted(scores["scores"]))
        for cid, score in scores["scores"].items():
            self.assertEqual((compact[cid]["score_sha256"], compact[cid]["final_class"], compact[cid]["reason_codes"]),
                             (score["score_sha256"], score["final_class"], score["reason_codes"]), cid)
        self.assertEqual(self.bundle["replay_sha256"], file_sha256(evidence.REPLAY))

    @staticmethod
    def _compact_rows(report: dict) -> list:
        masked = report["masked_positive"]
        planted, auto = masked["planted_positive"], masked["autonomous_search"]
        return (report["calibration"]["rows"] + report["pair_trace"]["rows"] + [planted["heath_brown_k3"]]
                + planted["corpus_23_cases"]["rows"] + auto["k3_masked_retrieval"]["rows"]
                + auto["k3_bridge_generator"]["rows"] + auto["case_pair_e1_candidates"]["rows"])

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
        def quoted(needle: str, what: str) -> None:
            self.assertTrue(needle in doc, f"docs/INT1_MULTI_PREMISE_E1.md does not quote {what}: {needle}")

        for path in sorted(DATA.iterdir()):
            quoted(file_sha256(path), path.name)
        quoted(report["report_sha256"], "report_sha256")
        quoted(report["scores_sha256"], "scores_sha256")
        quoted(self.bundle["bundle_sha256"], "bundle_sha256")
        totals = report["calibration"]["totals"]
        quoted(f"（{totals['total']} 条）", "the calibration row count")
        quoted(f"通过 {totals['accepted']}，拒绝 {totals['rejected']}，未知 {totals['unknown']}", "the calibration totals")
        quoted(f"与预期一致 {totals['expectations_met']}/{totals['total']}", "the expectation count")
        auto = report["masked_positive"]["autonomous_search"]["totals"]
        quoted(f"| 合计 | {auto['total']} | {auto['accepted']} | {auto['rejected']} | {auto['unknown']} | {auto['search_successes']} |", "the autonomous totals")
        counts = self.bundle["counts"]
        quoted(f"{counts['total']} 条内核查询", "the kernel query count")
        quoted(f"共 {report['candidates_scored']} 个候选", "the number of scored candidates")
        # 文档列出的原因码都是评分入口实际会给出的：逐个在测试文件或已提交结果里出现过。
        for item in report["unmet_items"]:
            quoted(item["code"], "an unmet item")
        # 原因码表里有“文本引用了前提名”这一行，结论一栏是 unknown。
        table = doc[doc.index("## 结论与原因码"):doc.index("## 复跑")]
        rows = [line for line in table.splitlines() if line.startswith(f"| `{scoring.NAME_REFERENCE_CODE}` |")]
        self.assertEqual(len(rows), 1, "the reason-code table must list the name-reference code exactly once")
        self.assertEqual(rows[0].split("|")[2].strip(), "unknown")
        # 评分入口里写成字面量的原因码，文档的原因码表逐个提到。
        source = (PKG / "scoring.py").read_text(encoding="utf-8")
        literal = {n.value for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        for reason in ("premise_text_collision", "hidden_degenerate", "premise_names_differ_from_hidden", "text_form_mismatch",
                       "candidate_statement_withheld", "trajectory_not_verified", "evidence_derivation_not_verified",
                       scoring.NAME_REFERENCE_CODE, scoring.OMITTED_TERM_CODE, scoring.LET_BINDING_CODE):
            self.assertIn(reason, literal)
            self.assertIn(f"`{reason}`", table, f"the reason-code table does not list {reason}")
        # 另两条自由陈述规则的原因码各占一行，结论一栏也是 unknown。
        for reason in (scoring.OMITTED_TERM_CODE, scoring.LET_BINDING_CODE):
            rows = [line for line in table.splitlines() if line.startswith(f"| `{reason}` |")]
            self.assertEqual((len(rows), rows[0].split("|")[2].strip() if rows else None), (1, "unknown"), reason)
        # 回归：文档不再对“文本里写到前提名”的情形说不会误通过，也不再对 let 代入作这个保证；未过项里有说明书列出的各条。
        self.assertNotIn("不会误通过", doc)
        for needle in ("按构造也到不了 `accepted`", "`kernel_checked: true`、`recompiled: true`", "只对 #58 公开样例的记录有实质含义",
                       "`free_statement_references_premise_name`", "完整的标识符记号", "变量被别的绑定遮住"):
            quoted(needle, "a point of the unmet / limits list")
        # 回归（复核意见 F1 至 F3）：文档不再说这条规则“宁可多报”；写明打印器省掉的项、候选自带的 let、标识符字符的来源，
        # 以及仍然看不见的隐式参数与实例参数。提到的用例确实存在。
        self.assertNotIn("宁可多报", doc)
        for needle in ("`h3 : P h1.symm` 印出来是 `h3 : P ⋯`", "名字逐对相同也不行", "自由陈述自己带 let 绑定", "`candidate_let`",
                       "`Lean.isIdRest`", "隐式参数与实例参数", "`omitted_term_markers`", "`let_binding_conflicts`",
                       "test_free_statement_with_a_term_the_text_does_not_spell_out_is_never_bound",
                       "test_free_statement_is_not_compared_through_let_bindings_that_touch_premises",
                       "test_slot_lean_agrees_on_identifier_characters_and_elides_proof_terms"):
            quoted(needle, "a point of the free-statement rules")
        defined = {n.name for n in ast.walk(ast.parse(Path(__file__).read_text(encoding="utf-8"))) if isinstance(n, ast.FunctionDef)}
        for name in ("test_free_statement_with_a_term_the_text_does_not_spell_out_is_never_bound",
                     "test_free_statement_is_not_compared_through_let_bindings_that_touch_premises",
                     "test_slot_lean_agrees_on_identifier_characters_and_elides_proof_terms"):
            self.assertIn(name, defined)

    @unittest.skipIf(LEAN_MISSING, f"Lean 槽位不可用，内核里的依赖型假设扫描未运行：{LEAN_MISSING}")
    def test_no_committed_declaration_has_a_hypothesis_that_its_statement_depends_on(self) -> None:
        """证据包里的 48 条声明没有依赖型假设：在内核里直接查表达式，不看打印出来的文本。

        报告里的扫描按文本查，查不到打印器不留记号的隐式参数与实例参数，也查不到印成 `⋯` 的证明项。
        这里在槽位工具链里把每条声明的类型展开（与 `Evidence.lean` 的 `telescopeJson` 同样先做 zeta 约化），
        数一数有没有哪条前提（类型是命题的 binder）出现在别的 binder 的类型或结论里。
        """
        cards = self.bundle["declarations"]
        rows = ", ".join(f'("{name}", {"true" if card["is_prop_def"] and not card["is_prop"] else "false"})'
                         for name, card in sorted(cards.items()))
        with LeanSlot(evidence.SLOT) as slot:
            source = "import Lean\n" + "".join(f"import {m}\n" for m in slot.modules) + f"""open Lean Meta in
#eval show MetaM Unit from do
  for (s, useValue) in [{rows}] do
    let some ci := (← getEnv).find? s.toName | throwError "missing {{s}}"
    let type ← zetaReduce (if useValue then ci.value?.get! else ci.type)
    forallTelescope type fun xs c => do
      let mut premises := 0
      let mut uses := 0
      for x in xs do
        if ← isProp (← inferType x) then
          premises := premises + 1
          for y in xs do
            if (← inferType y).containsFVar x.fvarId! then uses := uses + 1
          if c.containsFVar x.fvarId! then uses := uses + 1
      IO.println s!"{{s}}\\t{{premises}}\\t{{uses}}"
"""
            (slot.dir / "DependentScan.lean").write_text(source, encoding="utf-8")
            done = subprocess.run([*slot.cmd, "-R", ".", "DependentScan.lean"], cwd=slot.dir, capture_output=True, encoding="utf-8",
                                  timeout=600, env=dict(os.environ, LEAN_PATH=str(slot.dir)))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        seen = {line.split("\t")[0]: tuple(int(x) for x in line.split("\t")[1:]) for line in done.stdout.splitlines() if "\t" in line}
        self.assertEqual(sorted(seen), sorted(cards))
        self.assertEqual(len(seen), 48)
        for name, card in cards.items():
            # 数到的前提条数与证据包里的相同（看的是同一个展开），没有一条前提被别处用到。
            self.assertEqual(seen[name], (len(card["premises"]), 0), name)

    @unittest.skipIf(LEAN_MISSING, f"Lean 槽位不可用，现场内核重跑未运行：{LEAN_MISSING}")
    def test_live_kernel_run_reproduces_the_committed_bundle(self) -> None:
        bundle, replay, request, _timing = evidence.produce_bundle()
        self.assertEqual(bundle, load_json(evidence.BUNDLE))
        self.assertEqual(replay, evidence.REPLAY.read_text(encoding="utf-8"))
        self.assertEqual(digest(request), bundle["request_sha256"])
        self.assertEqual((bundle["counts"]["total"], bundle["counts"]["supported"]), (55, 3))


def env_without_pm_atlas() -> dict:
    return {k: v for k, v in os.environ.items() if k != "PM_ATLAS_BIN"}


class CliTests(Shared):
    def run_cli(self, *argv: str, ambient_pm_atlas: bool = False) -> tuple[int, str, str]:
        """在本进程里跑一次命令行。

        `run` / `recheck` / `export-inputs` 只要环境里有 `PM_ATLAS_BIN` 就会调用它，结果会改变退出码。
        与 atlas 无关的用例不该随本机装的是哪个 pm-atlas 而变，所以这里默认把这个环境变量拿掉（该项如实记 `not_run`）；
        要测 atlas 的用例要么替换掉 `reindex_entries_sha256`，要么显式传 `ambient_pm_atlas=True` 用真实二进制。
        """
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            if not ambient_pm_atlas:
                os.environ.pop("PM_ATLAS_BIN", None)
            try:
                code = cli.main(list(argv))
            except SystemExit as exc:  # argparse 的用法错误
                code = int(exc.code)
        return code, out.getvalue(), err.getvalue()

    def test_cli_tests_do_not_inherit_the_ambient_pm_atlas(self) -> None:
        """回归：环境里指着任何 pm-atlas（这里是一个不存在的路径），默认的 `run_cli` 都看不到它。"""
        from research.amplifier import atlas_to_graph

        real, seen = atlas_to_graph.reindex_entries_sha256, []

        def spy(roots, *, pm_atlas_bin=None):
            seen.append((os.environ.get("PM_ATLAS_BIN"), pm_atlas_bin))
            return real(roots, pm_atlas_bin=pm_atlas_bin)

        with tempfile.TemporaryDirectory() as td, mock.patch.dict(os.environ, {"PM_ATLAS_BIN": str(Path(td) / "ambient-pm-atlas")}), \
                mock.patch.object(atlas_to_graph, "reindex_entries_sha256", spy):
            ambient = os.environ["PM_ATLAS_BIN"]
            for argv in (("recheck", "--offline"), ("run", "--offline", "--out-dir", str(Path(td) / "run")),
                         ("export-inputs", "--out-dir", str(Path(td) / "inp"), "--candidate-id", "hb-full")):
                code, out, err = self.run_cli(*argv)
                shown = json.loads(out)
                self.assertEqual(shown["fixed_source_recheck"]["atlas_entries_binding_this_run"]["status"], "not_run", argv)
                # 前缀写明说的是哪一份回执：`recheck` 的是它打印的那一份，另外两个的是公开样例的。
                which = "" if argv[0] == "recheck" else ", public sample receipt"
                self.assertEqual(shown["fixed_source_recheck"]["describes"],
                                 "receipt_in_this_output" if argv[0] == "recheck" else "public_sample_receipt")
                self.assertIn(f"NOT EXECUTED (fixed-source recheck{which}): atlas_entries_binding（not_run）", err)
            self.assertEqual(seen, [(None, None)] * 3)
            self.assertEqual(os.environ["PM_ATLAS_BIN"], ambient)  # 用完即还原
            self.run_cli("recheck", "--offline", ambient_pm_atlas=True)
            self.assertEqual(seen[-1], (ambient, None))
        self.assertNotIn("PM_ATLAS_BIN", env_without_pm_atlas())

    def test_offline_run_writes_the_committed_report_and_exits_3(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            code, out, err = self.run_cli("run", "--offline", "--out-dir", td)
            self.assertEqual(code, cli.EXIT_NOT_RUN)
            self.assertIn("NOT RUN", err)
            status = json.loads(out)
            self.assertEqual((status["evidence_mode"], status["calibration_checks_met"], status["report_matches_committed"]),
                             ("committed_artifact", True, True))
            self.assertEqual(json.loads((Path(td) / "run-status.json").read_text(encoding="utf-8"))["exit_code"], 3)
            for name in ("int1-report.json", "int1-report.md", "kernel-evidence.json"):
                self.assertEqual((Path(td) / name).read_bytes(), (DATA / name).read_bytes(), name)
            scores = load_json(Path(td) / "int1-scores.json")
            self.assertEqual((scores["scores_sha256"], len(scores["scores"])),
                             (load_json(DATA / "int1-report.json")["scores_sha256"], status["candidates_scored"]))
            # 校准自检全过也照样把未过项打印出来，退出码与状态文件都不会被读成“验收全过”。
            self.assertNotIn("acceptance_met", status)
            self.assertEqual(status["unmet_items"][:3], ["pair_49_does_not_close", "no_real_masked_positive", "no_autonomous_masked_positive"])
            self.assertEqual([x["status"] for x in status["issue_acceptance"]], ["met", "met", "met", "not_met"])
            for code in status["unmet_items"]:
                self.assertIn(f"UNMET (#59): {code}", err)
            # 固定源复核的覆盖范围写在运行状态里，没执行的项每次都打印。
            scope = status["fixed_source_recheck"]
            self.assertEqual((scope["receipt_status"], scope["receipt_sha256"]), ("required_checks_passed", self.receipt["receipt_sha256"]))
            self.assertIs(scope["every_check_executed_this_run"], False)
            self.assertEqual([u["id"] for u in scope["unexecuted_this_run"]], ["atlas_entries_binding", "upstream_recheck_from_source"])
            self.assertEqual(scope["describes"], "public_sample_receipt")
            self.assertIn("NOT EXECUTED (fixed-source recheck, public sample receipt): atlas_entries_binding（not_run）", err)
            self.assertIn("NOT EXECUTED (fixed-source recheck, public sample receipt): upstream_recheck_from_source（not_available）", err)
            self.assertNotIn("NOT EXECUTED (fixed-source recheck): ", err)  # 不带“哪一份回执”的前缀只属于 `recheck`
            self.assertNotIn("EXECUTED IN THIS RUN ONLY", err)
            # “已提交”的参照取自仓库目录里的证据包与报告两处，且写明没有对照 git 历史。
            self.assertEqual(status["committed_reference"], {
                "in_tree_bundle_sha256": self.bundle["bundle_sha256"], "in_tree_report_records_bundle_sha256": self.bundle["bundle_sha256"],
                "in_tree_files_agree": True, "checked_against_git": "not_run"})

    def test_run_executes_the_atlas_binding_and_a_mismatch_blocks_promotion(self) -> None:
        """`run` 现场执行 atlas 核对（这里替换掉对二进制的调用，只测三种结果的处理）。

        一致或没有 pm-atlas：报告与已提交的逐字节相同，差别只在运行状态里。不一致：回执 failed，没有候选晋升，退出码 1。
        """
        from research.amplifier import atlas_to_graph

        expected = self.record["version"]["atlas_entries_sha256"]
        committed = (DATA / "int1-report.json").read_bytes()
        outcomes = {}
        for label, returned in (("passed", (expected, None)), ("not_run", (None, "pm-atlas binary unavailable in this test")),
                                ("failed", ("0" * 64, None))):
            with tempfile.TemporaryDirectory() as td, \
                    mock.patch.object(atlas_to_graph, "reindex_entries_sha256", return_value=returned) as spy:
                code, out, err = self.run_cli("run", "--offline", "--out-dir", td)
                spy.assert_called_once()
                status = json.loads(out)
                outcomes[label] = (code, status, err, (Path(td) / "int1-report.json").read_bytes(),
                                   load_json(Path(td) / "int1-scores.json"))
            scope = status["fixed_source_recheck"]
            self.assertEqual(scope["atlas_entries_binding_this_run"]["status"], label)
            self.assertIs(scope["every_check_executed_this_run"], False)  # 上游复核在 dev 上执行不了

        code, status, err, report_bytes, _scores = outcomes["passed"]
        scope = status["fixed_source_recheck"]
        self.assertEqual((code, report_bytes == committed, status["report_matches_committed"]), (cli.EXIT_NOT_RUN, True, True))
        self.assertEqual([u["id"] for u in scope["unexecuted_this_run"]], ["upstream_recheck_from_source"])
        # 回执（与报告）仍记 atlas 未执行：一致的结果只写在运行状态里，状态也不因此变成 passed。
        self.assertEqual([u["id"] for u in scope["unexecuted_in_receipt"]], ["atlas_entries_binding", "upstream_recheck_from_source"])
        self.assertEqual(scope["receipt_status"], "required_checks_passed")
        self.assertNotIn("NOT EXECUTED (fixed-source recheck, public sample receipt): atlas_entries_binding", err)
        self.assertIn("NOT EXECUTED (fixed-source recheck, public sample receipt): upstream_recheck_from_source", err)
        # 未过项那一行说的是报告里的回执（那里 atlas 记 not_run）；本次运行执行了这一项，另有一行说明，两处不互相矛盾。
        unmet = next(x for x in err.splitlines() if x.startswith("UNMET (#59): fixed_source_recheck_not_fully_executed"))
        self.assertIn("报告里的固定源复核回执", unmet)
        self.assertIn("这份回执未执行 atlas_entries_binding（not_run）", unmet)
        self.assertIn("EXECUTED IN THIS RUN ONLY (fixed-source recheck): atlas_entries_binding（passed）", err)
        self.assertNotIn("EXECUTED IN THIS RUN ONLY", outcomes["not_run"][2] + outcomes["failed"][2])

        code, status, err, report_bytes, _scores = outcomes["not_run"]
        scope = status["fixed_source_recheck"]
        self.assertEqual((code, report_bytes == committed), (cli.EXIT_NOT_RUN, True))
        self.assertEqual([(u["id"], u["status"]) for u in scope["unexecuted_this_run"]],
                         [("atlas_entries_binding", "not_run"), ("upstream_recheck_from_source", "not_available")])
        self.assertIn("NOT EXECUTED (fixed-source recheck, public sample receipt): atlas_entries_binding（not_run）：pm-atlas binary unavailable in this test", err)

        code, status, err, report_bytes, scores = outcomes["failed"]
        scope = status["fixed_source_recheck"]
        self.assertEqual((code, status["exit_code"], status["calibration_checks_met"], status["report_matches_committed"]),
                         (cli.EXIT_FAILED, 1, False, False))
        self.assertEqual(scope["receipt_status"], "failed")
        self.assertIn("atlas_entries_binding", scope["executed_in_receipt"])
        self.assertIn("FAILED: atlas_entries_binding", err)
        self.assertNotEqual(report_bytes, committed)
        self.assertEqual([cid for cid, s in scores["scores"].items() if s["final_class"] == "accepted"], [])
        self.assertIn("fixed_source_recheck_failed", scores["scores"]["hb-full"]["reason_codes"])

    def test_recheck_states_what_ran_and_a_mismatching_atlas_fails_it(self) -> None:
        from research.amplifier import atlas_to_graph

        expected = self.record["version"]["atlas_entries_sha256"]
        with mock.patch.object(atlas_to_graph, "reindex_entries_sha256", return_value=(expected, None)):
            code, out, err = self.run_cli("recheck", "--offline")
        shown = json.loads(out)
        scope = shown["fixed_source_recheck"]
        self.assertEqual(code, cli.EXIT_NOT_RUN)  # 内核导出取自证据包文件
        self.assertEqual((scope["receipt_status"], shown["receipt"]["status"]), ("required_checks_passed", "required_checks_passed"))
        self.assertEqual(shown["receipt"], self.receipt)  # 一致的重新索引结果不改回执
        self.assertEqual(scope["atlas_entries_binding_this_run"]["status"], "passed")
        self.assertEqual([u["id"] for u in scope["unexecuted_this_run"]], ["upstream_recheck_from_source"])
        self.assertIn("NOT EXECUTED (fixed-source recheck): upstream_recheck_from_source", err)

        with mock.patch.object(atlas_to_graph, "reindex_entries_sha256", return_value=(None, "no pm-atlas in this test")):
            code, out, err = self.run_cli("recheck", "--offline")
        scope = json.loads(out)["fixed_source_recheck"]
        self.assertEqual([u["id"] for u in scope["unexecuted_this_run"]], ["atlas_entries_binding", "upstream_recheck_from_source"])
        self.assertIn("NOT EXECUTED (fixed-source recheck): atlas_entries_binding（not_run）：no pm-atlas in this test", err)
        self.assertEqual(json.loads(out)["receipt"], self.receipt)

        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(atlas_to_graph, "reindex_entries_sha256", return_value=("0" * 64, None)):
            saved = Path(td) / "receipt.json"
            code, out, err = self.run_cli("recheck", "--offline", "--out", str(saved))
            shown = json.loads(out)
            self.assertEqual((code, shown["receipt"]["status"], shown["fixed_source_recheck"]["receipt_status"]),
                             (cli.EXIT_FAILED, "failed", "failed"))
            self.assertEqual(shown["receipt"]["atlas_entries_binding"]["status"], "failed")
            self.assertIn("FAILED: atlas_entries_binding", err)
            # 写出的这份回执不能拿去晋升任何候选。
            bad = load_json(saved)
            hidden = cand.hidden_from_record(self.record, hidden_id="t-cli-atlas", goal=GOAL, recheck=bad)
            own = cand.candidate_from_record(self.record, candidate_id="t-cli-atlas", origin="planted", slot=self.ctx.slot, recheck=bad)
            self.assertEqual(self.score(own, receipt=bad, hidden=hidden)["final_class"], "unknown")
            self.assertIn("fixed_source_recheck_unbound", self.score(receipt=bad)["reason_codes"])

    def test_module_entry_point_runs_in_a_fresh_interpreter(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            done = subprocess.run(  # 不带环境里的 PM_ATLAS_BIN：这条用例测的是入口，不是 atlas
                [sys.executable, "-m", "research.multi_premise.cli", "run", "--offline", "--out-dir", td],
                cwd=REPO_ROOT, capture_output=True, timeout=120, env=env_without_pm_atlas())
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
        self.assertFalse(json.loads(out)["calibration_checks_met"])
        self.assertIn("full_a_plus_b_accepted", err)

    def test_drift_from_the_committed_artifacts_exits_1(self) -> None:
        """证据包自洽但与已提交的不同（这里改一个计数并重算自摘要）：报告随之不同，退出码必须是 1。"""
        with tempfile.TemporaryDirectory() as td:
            other = Path(td) / "bundle.json"
            counts = self.bundle["counts"] | {"total": self.bundle["counts"]["total"] + 1}
            other.write_text(json.dumps(reseal(self.bundle, "bundle_sha256", counts=counts)), encoding="utf-8")
            code, out, err = self.run_cli("run", "--offline", "--bundle", str(other), "--out-dir", str(Path(td) / "out"))
        status = json.loads(out)
        self.assertEqual((code, status["exit_code"], status["report_matches_committed"], status["calibration_checks_met"]),
                         (cli.EXIT_FAILED, 1, False, True))
        self.assertIn("不一致", err)
        # 读入的不是已提交的那一份证据包：不标 committed_artifact，“已提交的摘要”也不取自它。
        self.assertEqual((status["evidence_mode"], status["bundle_matches_committed"], status["committed_bundle_sha256"]),
                         ("supplied_bundle_file", False, self.bundle["bundle_sha256"]))
        self.assertNotEqual(status["bundle_sha256"], self.bundle["bundle_sha256"])

    def test_recheck_without_lean_is_labelled_and_does_not_exit_0(self) -> None:
        """没有现场内核导出时，回执照常给出，但输出与退出码都写明内核对照的对象来自已提交证据包。"""
        with tempfile.TemporaryDirectory() as td:
            saved = Path(td) / "receipt.json"
            code, out, err = self.run_cli("recheck", "--offline", "--out", str(saved))
            shown = json.loads(out)
            self.assertEqual(code, cli.EXIT_NOT_RUN)
            self.assertEqual((shown["kernel_card_source"], shown["bundle_sha256"]), ("committed_artifact", self.bundle["bundle_sha256"]))
            self.assertEqual(shown["receipt"]["status"], "required_checks_passed")
            self.assertIs(shown["bundle_matches_committed"], True)
            self.assertIn("NOT RUN (live kernel)", err)
            self.assertIn("committed_artifact", err)
            # 回执本身与取法无关，可直接交给 score。
            self.assertEqual(load_json(saved), self.receipt)
            self.assertEqual(shown["receipt"], self.receipt)

            # 已提交证据包过不了核对：契约错误，不降格成“未运行”。
            bad = Path(td) / "bundle.json"
            edited = copy.deepcopy(self.bundle)
            edited["items"]["k3-before-evidence"]["verdict"] = "supported"
            bad.write_text(json.dumps(edited), encoding="utf-8")
            code, out, err = self.run_cli("recheck", "--offline", "--bundle", str(bad))
            self.assertEqual((code, out), (cli.EXIT_CONTRACT, ""))
            self.assertIn("CONTRACT ERROR", err)

            # 记录与源码对不上：回执 failed，退出码 1。
            sample = copy.deepcopy(self.sample)
            sample["source"]["line_no"] += 1
            record = Path(td) / "sample.json"
            record.write_text(json.dumps(sample), encoding="utf-8")
            code, out, err = self.run_cli("recheck", "--offline", "--record", str(record))
            self.assertEqual((code, json.loads(out)["receipt"]["status"]), (cli.EXIT_FAILED, "failed"))

            # 证据包文件自洽但不是已提交的那一份：照常使用，但不标 committed_artifact。
            other = Path(td) / "other.json"
            counts = self.bundle["counts"] | {"total": self.bundle["counts"]["total"] + 1}
            other.write_text(json.dumps(reseal(self.bundle, "bundle_sha256", counts=counts)), encoding="utf-8")
            code, out, err = self.run_cli("recheck", "--offline", "--bundle", str(other))
            shown = json.loads(out)
            self.assertEqual((code, shown["kernel_card_source"], shown["bundle_matches_committed"]),
                             (cli.EXIT_NOT_RUN, "supplied_bundle_file", False))
            self.assertIn("supplied_bundle_file", err)
            self.assertNotIn("committed_artifact", err)

            # 证据包里没有这条声明的导出：内核三项 not_run，退出码 3。
            without = copy.deepcopy(self.bundle)
            with mock.patch.object(evidence, "load_bundle", lambda *_a, **_k: without | {"declarations": {}}):
                code, out, err = self.run_cli("recheck", "--offline")
            self.assertEqual((code, json.loads(out)["receipt"]["status"]), (cli.EXIT_NOT_RUN, "not_run"))

    def test_recheck_falls_back_and_says_so_when_lean_is_unavailable(self) -> None:
        """不加 --offline 而本机没有 Lean，与显式离线同样处理。"""
        class NoLean:
            def __init__(self, *_a, **_k) -> None:
                raise LeanUnavailable("no lean in this test")

        with mock.patch.object(cli, "LeanSlot", NoLean):
            code, out, err = self.run_cli("recheck")
        self.assertEqual((code, json.loads(out)["kernel_card_source"]), (cli.EXIT_NOT_RUN, "committed_artifact"))
        self.assertEqual(json.loads(out)["lean_not_run_reason"], "no lean in this test")
        self.assertIn("NOT RUN (live kernel): no lean in this test", err)

    @unittest.skipIf(LEAN_MISSING, f"Lean 槽位不可用，现场固定源复核未运行：{LEAN_MISSING}")
    def test_live_recheck_exits_0_and_gives_the_same_receipt(self) -> None:
        code, out, err = self.run_cli("recheck")
        shown = json.loads(out)
        self.assertEqual((code, shown["kernel_card_source"], shown["bundle_sha256"]), (cli.EXIT_OK, "live_kernel", None))
        self.assertEqual(shown["receipt"], self.receipt)
        # 退出码 0 不表示每一项都执行了：回执状态是 required_checks_passed，没执行的项照样打印。
        self.assertEqual(shown["fixed_source_recheck"]["receipt_status"], "required_checks_passed")
        self.assertIs(shown["fixed_source_recheck"]["every_check_executed_this_run"], False)
        lines = err.splitlines()
        self.assertTrue(lines and all(x.startswith("NOT EXECUTED (fixed-source recheck): ") for x in lines), err)
        self.assertIn("upstream_recheck_from_source", err)

    @unittest.skipIf(LEAN_MISSING, f"Lean 槽位不可用，现场内核取证未运行：{LEAN_MISSING}")
    def test_evidence_subcommand_reproduces_the_committed_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            code, out, _err = self.run_cli("evidence", "--out-dir", td)
            shown = json.loads(out)
            self.assertEqual((code, shown["evidence_mode"], shown["bundle_matches_committed"], shown["replay_matches_committed"]),
                             (cli.EXIT_OK, "live_kernel", True, True))
            self.assertEqual((Path(td) / "kernel-evidence.json").read_bytes(), evidence.BUNDLE.read_bytes())
            self.assertEqual(digest(load_json(Path(td) / "kernel-evidence.request.json")), self.bundle["request_sha256"])

    def test_evidence_subcommand_without_lean_exits_3(self) -> None:
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(evidence, "produce_bundle", side_effect=LeanUnavailable("no lean in this test")):
            code, out, err = self.run_cli("evidence", "--out-dir", str(Path(td) / "out"))
            self.assertEqual((code, out), (cli.EXIT_NOT_RUN, ""))
            self.assertIn("NOT RUN: no lean in this test", err)
            self.assertFalse((Path(td) / "out").exists())
        drifted = (reseal(self.bundle, "bundle_sha256", counts={}), evidence.REPLAY.read_text(encoding="utf-8"), {}, {})
        with tempfile.TemporaryDirectory() as td, mock.patch.object(evidence, "produce_bundle", return_value=drifted):
            self.assertEqual(self.run_cli("evidence", "--out-dir", td)[0], cli.EXIT_FAILED)

    def test_exported_inputs_replay_through_the_score_subcommand(self) -> None:
        """文档里的 `score` 命令可以照着跑：先导出一条候选的输入文件，再单条重放，得到报告里记的同一个结果摘要。"""
        report = load_json(DATA / "int1-report.json")
        expected = {r["candidate_id"]: r["actual"] for r in report["calibration"]["rows"]}
        with tempfile.TemporaryDirectory() as td:
            for cid in ("hb-full", "hb-source-a-removed", "hb-inverted-a", "hb-recheck-missing"):
                code, out, _err = self.run_cli("export-inputs", "--out-dir", td, "--candidate-id", cid)
                manifest = json.loads(out)
                self.assertEqual((code, manifest["evidence_mode"], manifest["bundle_matches_committed"], manifest["live_kernel_run"]),
                                 (cli.EXIT_OK, "committed_artifact", True, "not_run"))
                entry = manifest["candidates"][0]
                self.assertEqual(entry["expected_score_sha256"], expected[cid]["score_sha256"])
                unexecuted = entry["expected_recheck_unexecuted_checks"]
                self.assertEqual((entry["expected_recheck_status"], None if unexecuted is None else [u["id"] for u in unexecuted]),
                                 (expected[cid]["recheck_status"], expected[cid]["recheck_unexecuted_checks"]))
                argv = [a if a.startswith("--") else str(Path(td) / a) for a in entry["score_arguments"]]
                code, out, err = self.run_cli("score", *argv)
                result = json.loads(out)
                self.assertEqual(code, cli.EXIT_OK)
                self.assertEqual((result["score_sha256"], result["final_class"]), (expected[cid]["score_sha256"], expected[cid]["final_class"]))
                # `score` 把交来的回执里没执行的项逐条打印，结论是 accepted 时也一样；没交回执就没有这些行。
                lines = [x for x in err.splitlines() if x.startswith("NOT EXECUTED (fixed-source recheck, per the supplied receipt): ")]
                self.assertEqual(len(lines), len(result["recheck"]["unexecuted_checks"] or []) if result["recheck"]["present"] else 0, cid)
                if cid == "hb-full":
                    self.assertEqual((result["final_class"], len(lines)), ("accepted", 2))
                    self.assertIn("atlas_entries_binding（not_run）", lines[0])
                    self.assertIn("upstream_recheck_from_source（not_available）", lines[1])
            # 带轨迹审计的候选：审计记录一并导出，清单里的参数带着它；照着重放得到同一个结果摘要。
            auto = {r["candidate_id"]: r["actual"] for r in report["masked_positive"]["autonomous_search"]["k3_bridge_generator"]["rows"]}
            cid = "generator-k3:0"
            code, out, _err = self.run_cli("export-inputs", "--out-dir", td, "--candidate-id", cid)
            entry = json.loads(out)["candidates"][0]
            self.assertEqual((code, entry["expected_score_sha256"]), (cli.EXIT_OK, auto[cid]["score_sha256"]))
            self.assertEqual(entry["score_arguments"][-2:], ["--trajectory-audit", f"{entry['directory']}/trajectory_audit.json"])
            argv = [a if a.startswith("--") else str(Path(td) / a) for a in entry["score_arguments"]]
            code, out, _err = self.run_cli("score", *argv)
            result = json.loads(out)
            self.assertEqual((code, result["score_sha256"], result["trajectory_audit"]["status"]),
                             (cli.EXIT_OK, auto[cid]["score_sha256"], "passed"))
            # 少交这一份文件，结果就不是清单里记的那一个：轨迹那一项记未提交。
            code, out, _err = self.run_cli("score", *argv[:-2])
            result = json.loads(out)
            self.assertEqual((code, result["trajectory_audit"]["status"], result["reconstruction"]["flags"]["trajectory_ok"]),
                             (cli.EXIT_OK, "not_supplied", False))
            self.assertNotEqual(result["score_sha256"], auto[cid]["score_sha256"])
            # 给不是搜索产生的候选硬塞一份审计是契约错误（退出码 2）。
            code, _out, err = self.run_cli("score", "--hidden", str(Path(td) / "hb-full" / "hidden.json"),
                                           "--candidate", str(Path(td) / "hb-full" / "candidate.json"), "--trajectory-audit", argv[-1])
            self.assertEqual(code, cli.EXIT_CONTRACT)
            self.assertIn("CONTRACT ERROR", err)
            self.assertEqual(self.run_cli("export-inputs", "--out-dir", td, "--candidate-id", "no-such")[0], cli.EXIT_CONTRACT)
            code, out, _err = self.run_cli("export-inputs", "--out-dir", str(Path(td) / "all"))
            self.assertEqual((code, json.loads(out)["candidates"]), (cli.EXIT_OK, report["candidates_scored"]))
            listed = load_json(Path(td) / "all" / "inputs-manifest.json")["candidates"]
            self.assertEqual(len({c["directory"] for c in listed}), report["candidates_scored"])
            for c in listed:  # 目录名在 Windows 上也合法
                self.assertRegex(c["directory"], r"^[A-Za-z0-9._-]+$")

    def test_export_inputs_never_calls_lean_and_labels_the_bundle_file_it_read(self) -> None:
        """`export-inputs` 只读 `--bundle` 指向的文件。标 `committed_artifact` 的前提是内容与已提交证据包相同。"""
        class Forbidden:
            def __init__(self, *_a, **_k) -> None:
                raise AssertionError("export-inputs must not start Lean")

        with tempfile.TemporaryDirectory() as td, mock.patch.object(cli, "LeanSlot", Forbidden), \
                mock.patch.object(evidence, "LeanSlot", Forbidden), \
                mock.patch.object(evidence, "produce_bundle", side_effect=AssertionError("export-inputs must not run the kernel")):
            td = Path(td)
            # 缺省：读已提交的证据包。本机有没有 Lean 都一样，标注都是 committed_artifact / live_kernel_run not_run。
            code, out, _err = self.run_cli("export-inputs", "--out-dir", str(td / "a"), "--candidate-id", "hb-full")
            default = json.loads(out)
            self.assertEqual((code, default["evidence_mode"], default["bundle_matches_committed"], default["live_kernel_run"]),
                             (cli.EXIT_OK, "committed_artifact", True, "not_run"))
            self.assertEqual((default["bundle_sha256"], default["committed_bundle_sha256"]),
                             (self.bundle["bundle_sha256"], self.bundle["bundle_sha256"]))
            self.assertEqual(default["committed_reference"]["checked_against_git"], "not_run")
            self.assertEqual(load_json(td / "a" / "inputs-manifest.json"), default)
            # 另一处的逐字节副本（例如现场运行写出的 kernel-evidence.json）：内容相同，标注不变。
            copy_ = td / "copy.json"
            copy_.write_bytes(evidence.BUNDLE.read_bytes())
            code, out, _err = self.run_cli("export-inputs", "--out-dir", str(td / "b"), "--candidate-id", "hb-full", "--bundle", str(copy_))
            self.assertEqual((code, json.loads(out)["evidence_mode"], json.loads(out)["candidates"]),
                             (cli.EXIT_OK, "committed_artifact", default["candidates"]))
            # 自洽但内容不同的证据包文件：不是已提交的那一份，不得标 committed_artifact。
            other = td / "other.json"
            counts = self.bundle["counts"] | {"total": self.bundle["counts"]["total"] + 1}
            other.write_text(json.dumps(reseal(self.bundle, "bundle_sha256", counts=counts)), encoding="utf-8")
            code, out, _err = self.run_cli("export-inputs", "--out-dir", str(td / "c"), "--candidate-id", "hb-full", "--bundle", str(other))
            supplied = json.loads(out)
            self.assertEqual((code, supplied["evidence_mode"], supplied["bundle_matches_committed"], supplied["live_kernel_run"]),
                             (cli.EXIT_OK, "supplied_bundle_file", False, "not_run"))
            self.assertEqual(supplied["committed_bundle_sha256"], self.bundle["bundle_sha256"])
            self.assertNotEqual(supplied["bundle_sha256"], self.bundle["bundle_sha256"])
            self.assertIn("NOT VERIFIED", _err)
            self.assertIn("supplied_bundle_file", _err)
            # 已提交的那份文件不在（或自摘要不符）时无从比较：同样不标 committed_artifact。
            with mock.patch.object(evidence, "BUNDLE", td / "absent.json"):
                code, out, _err = self.run_cli("export-inputs", "--out-dir", str(td / "d"), "--candidate-id", "hb-full", "--bundle", str(copy_))
            self.assertEqual((code, json.loads(out)["evidence_mode"], json.loads(out)["bundle_matches_committed"]),
                             (cli.EXIT_OK, "supplied_bundle_file", None))
            self.assertIsNone(json.loads(out)["committed_bundle_sha256"])
        # 帮助文本与文档都写明它读的是什么。
        with self.assertRaises(SystemExit), contextlib.redirect_stdout(io.StringIO()) as shown, \
                mock.patch.dict(os.environ, {"COLUMNS": "200"}):
            cli.main(["export-inputs", "--help"])
        for needle in ("--bundle", "supplied_bundle_file", "data/kernel-evidence.json", "data/int1-report.json", "不对照 git 历史",
                       "从不调用 Lean", "--pm-atlas-bin", "atlas_entries_binding"):
            self.assertIn(needle, shown.getvalue())
        for needle in ("从不调用 Lean", "没有对照 git 历史", "checked_against_git: not_run"):
            self.assertIn(needle, cli.__doc__)
        doc = (REPO_ROOT / "docs" / "INT1_MULTI_PREMISE_E1.md").read_text(encoding="utf-8")
        for needle in ("supplied_bundle_file", "live_kernel_run", "checked_against_git", "没有对照 git 历史"):
            self.assertTrue(needle in doc, f"docs/INT1_MULTI_PREMISE_E1.md does not explain {needle}")

    def test_committed_artifact_label_is_not_a_comparison_of_the_bundle_file_with_itself(self) -> None:
        """回归：缺省的 `--bundle` 就是仓库目录里的证据包。它被改过（自洽，自摘要重算过）时不得标 `committed_artifact`。

        参照取自仓库目录里的两个文件：证据包自己的摘要，与报告记下的证据包摘要。两者对不上就没有参照。
        """
        def labels(out: str) -> tuple:
            shown = json.loads(out)
            return (shown.get("evidence_mode", shown.get("kernel_card_source")), shown["bundle_matches_committed"],
                    shown["committed_reference"]["in_tree_files_agree"], shown["committed_reference"]["checked_against_git"])

        true_digest = self.bundle["bundle_sha256"]
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            edited = td / "kernel-evidence.json"
            counts = self.bundle["counts"] | {"total": self.bundle["counts"]["total"] + 1}
            changed = reseal(self.bundle, "bundle_sha256", counts=counts)
            edited.write_text(json.dumps(changed), encoding="utf-8")
            with mock.patch.object(evidence, "BUNDLE", edited):  # 仓库目录里的证据包被改了，命令不带 --bundle
                code, out, err = self.run_cli("export-inputs", "--out-dir", str(td / "a"), "--candidate-id", "hb-full")
                shown = json.loads(out)
                self.assertEqual((code, labels(out)), (cli.EXIT_OK, ("supplied_bundle_file", None, False, "not_run")))
                self.assertEqual((shown["bundle_sha256"], shown["committed_bundle_sha256"]), (changed["bundle_sha256"], None))
                self.assertEqual(shown["committed_reference"]["in_tree_report_records_bundle_sha256"], true_digest)
                self.assertIn("NOT VERIFIED", err)
                self.assertNotIn("committed_artifact", err)

                code, out, err = self.run_cli("recheck", "--offline")
                self.assertEqual((code, labels(out)), (cli.EXIT_NOT_RUN, ("supplied_bundle_file", None, False, "not_run")))
                self.assertNotIn("committed_artifact", err)

                code, out, err = self.run_cli("run", "--offline", "--out-dir", str(td / "run"))
                self.assertEqual((code, labels(out), json.loads(out)["report_matches_committed"]),
                                 (cli.EXIT_FAILED, ("supplied_bundle_file", None, False, "not_run"), False))
                self.assertNotIn("committed_artifact", err)

                # 把真正已提交的那一份用 --bundle 交进来也不标：仓库目录里的两个文件对不上，没有可信的参照。
                code, out, _err = self.run_cli("export-inputs", "--out-dir", str(td / "b"), "--candidate-id", "hb-full",
                                               "--bundle", str(DATA / "kernel-evidence.json"))
                self.assertEqual(labels(out), ("supplied_bundle_file", None, False, "not_run"))

                # 这个标注的边界：证据包与报告两个文件一起改、各自重算自摘要，就对得上了。它不对照 git 历史，
                # 输出里如实写着 checked_against_git: not_run；这种改动要靠 git status / git diff 发现。
                report = td / "int1-report.json"
                both = load_json(DATA / "int1-report.json")
                both["inputs"]["kernel_evidence"]["bundle_sha256"] = changed["bundle_sha256"]
                report.write_text(json.dumps(reseal(both, "report_sha256")), encoding="utf-8")
                with mock.patch.object(cli, "REPORT", report):
                    code, out, _err = self.run_cli("export-inputs", "--out-dir", str(td / "c"), "--candidate-id", "hb-full")
                    self.assertEqual(labels(out), ("committed_artifact", True, True, "not_run"))

            # 报告读不到，或报告自摘要不符：同样没有参照。
            for label, text in (("absent", None), ("unsealed", json.dumps(load_json(DATA / "int1-report.json") | {"issue": 0})),
                                ("not json", "{")):
                other = td / f"report-{label.replace(' ', '-')}.json"
                if text is not None:
                    other.write_text(text, encoding="utf-8")
                with self.subTest(report=label), mock.patch.object(cli, "REPORT", other):
                    code, out, _err = self.run_cli("export-inputs", "--out-dir", str(td / "d"), "--candidate-id", "hb-full")
                    self.assertEqual((code, labels(out)), (cli.EXIT_OK, ("supplied_bundle_file", None, None, "not_run")))

    def test_export_inputs_executes_the_atlas_binding_like_run_and_says_what_did_not_run(self) -> None:
        """回归：`export-inputs` 与 `run` 对固定源复核的处理相同（这里替换掉对二进制的调用，只测三种结果的处理）。

        一致或没有 pm-atlas：导出的回执就是报告里的那一份，没执行的项写进清单并打印。
        不一致：导出 failed 的回执，清单里没有 accepted 的预期，退出码 1，导出的输入交给 `score` 也不晋升。
        """
        from research.amplifier import atlas_to_graph

        expected = self.record["version"]["atlas_entries_sha256"]
        seen = {}
        for label, returned in (("passed", (expected, None)), ("not_run", (None, "pm-atlas binary unavailable in this test")),
                                ("failed", ("0" * 64, None))):
            with tempfile.TemporaryDirectory() as td, \
                    mock.patch.object(atlas_to_graph, "reindex_entries_sha256", return_value=returned) as spy:
                code, out, err = self.run_cli("export-inputs", "--out-dir", td, "--candidate-id", "hb-full")
                spy.assert_called_once()
                manifest = json.loads(out)
                self.assertEqual(load_json(Path(td) / "inputs-manifest.json"), manifest)
                entry = manifest["candidates"][0]
                argv = [a if a.startswith("--") else str(Path(td) / a) for a in entry["score_arguments"]]
                _code, scored, score_err = self.run_cli("score", *argv)
                seen[label] = (code, manifest, err, load_json(Path(td) / "hb-full" / "recheck.json"), json.loads(scored), score_err)
            scope = manifest["fixed_source_recheck"]
            self.assertEqual(scope["atlas_entries_binding_this_run"]["status"], label)
            self.assertIs(scope["every_check_executed_this_run"], False)
            self.assertEqual(scope["describes"], "public_sample_receipt")
            self.assertIn("NOT EXECUTED (fixed-source recheck, public sample receipt): upstream_recheck_from_source（not_available）", err)
            # 重放的结果与清单里的预期相同，三种情形都是。
            self.assertEqual((json.loads(scored)["final_class"], json.loads(scored)["score_sha256"]),
                             (entry["expected_final_class"], entry["expected_score_sha256"]))

        for label in ("passed", "not_run"):
            code, manifest, err, receipt, scored, _score_err = seen[label]
            entry = manifest["candidates"][0]
            self.assertEqual((code, receipt, entry["expected_final_class"], entry["expected_recheck_status"]),
                             (cli.EXIT_OK, self.receipt, "accepted", "required_checks_passed"))
            # 清单不把这条 accepted 说成建立在整体通过的复核上。
            self.assertEqual(manifest["fixed_source_recheck"]["receipt_status"], "required_checks_passed")
            self.assertEqual([u["id"] for u in entry["expected_recheck_unexecuted_checks"]],
                             ["atlas_entries_binding", "upstream_recheck_from_source"])
            self.assertEqual(scored["final_class"], "accepted")
        self.assertEqual([u["id"] for u in seen["passed"][1]["fixed_source_recheck"]["unexecuted_this_run"]],
                         ["upstream_recheck_from_source"])
        self.assertIn("EXECUTED IN THIS RUN ONLY (fixed-source recheck): atlas_entries_binding（passed）", seen["passed"][2])
        self.assertEqual([u["id"] for u in seen["not_run"][1]["fixed_source_recheck"]["unexecuted_this_run"]],
                         ["atlas_entries_binding", "upstream_recheck_from_source"])
        self.assertIn("NOT EXECUTED (fixed-source recheck, public sample receipt): atlas_entries_binding（not_run）：pm-atlas binary unavailable in this test",
                      seen["not_run"][2])

        code, manifest, err, receipt, scored, score_err = seen["failed"]
        entry = manifest["candidates"][0]
        self.assertEqual((code, receipt["status"], receipt["atlas_entries_binding"]["status"]), (cli.EXIT_FAILED, "failed", "failed"))
        self.assertEqual((entry["expected_final_class"], entry["expected_recheck_status"]), ("unknown", "failed"))
        self.assertEqual(manifest["fixed_source_recheck"]["receipt_status"], "failed")
        self.assertEqual((scored["final_class"], scored["reason_codes"]), ("unknown", ["fixed_source_recheck_failed"]))
        self.assertIn("FAILED: atlas_entries_binding", err)
        self.assertIn("清单里没有 accepted 的预期", err)
        self.assertNotIn("atlas_entries_binding", score_err)  # 在这份回执里它执行了（且失败），不属于未执行项
        # 导出全部候选时也一样：没有一条预期是 accepted。
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(atlas_to_graph, "reindex_entries_sha256", return_value=("0" * 64, None)):
            code, _out, _err = self.run_cli("export-inputs", "--out-dir", td)
            listed = load_json(Path(td) / "inputs-manifest.json")["candidates"]
        self.assertEqual((code, len(listed), [c["candidate_id"] for c in listed if c["expected_final_class"] == "accepted"]),
                         (cli.EXIT_FAILED, self.report_candidates(), []))

    @staticmethod
    def report_candidates() -> int:
        return load_json(DATA / "int1-report.json")["candidates_scored"]

    def test_export_inputs_says_which_receipt_each_block_describes(self) -> None:
        """回归（复核意见 S2）：清单顶层的 `fixed_source_recheck` 与标准错误说的是公开样例的回执，并且写明了这一点。

        导出的候选用另一份回执（或没有回执）时，清单与标准错误另外说这条候选自己的那一份，
        只读顶层或标准错误的人不会把公开样例回执的状态当成导出目录里那份 recheck.json 的。
        """
        public = "NOT EXECUTED (fixed-source recheck, public sample receipt): "
        sample_sha = self.receipt["receipt_sha256"]
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)

            def export(cid: str) -> tuple[dict, dict | None, list[str]]:
                code, out, err = self.run_cli("export-inputs", "--out-dir", str(td), "--candidate-id", cid)
                self.assertEqual(code, cli.EXIT_OK, cid)
                manifest = json.loads(out)
                self.assertEqual(load_json(td / "inputs-manifest.json"), manifest)
                # 顶层这一块恒指公开样例的回执，三种情形都一样。
                top = manifest["fixed_source_recheck"]
                self.assertEqual((top["describes"], top["receipt_sha256"], top["receipt_status"]),
                                 ("public_sample_receipt", sample_sha, "required_checks_passed"), cid)
                saved = td / manifest["candidates"][0]["directory"] / "recheck.json"
                return manifest, load_json(saved) if saved.is_file() else None, err.splitlines()

            # 1) 导出的就是公开样例的回执：说明是同一份，不重复列。
            manifest, exported, lines = export("hb-full")
            entry, own = manifest["candidates"][0], manifest["exported_candidate_recheck"]
            self.assertEqual(exported, self.receipt)
            self.assertEqual((entry["recheck_receipt"], entry["recheck_receipt_sha256"]), ("public_sample_receipt", sample_sha))
            self.assertEqual((own["candidate_id"], own["recheck_receipt"], own["fixed_source_recheck"]["describes"],
                              own["fixed_source_recheck"]["receipt_sha256"]),
                             ("hb-full", "public_sample_receipt", "receipt_exported_for:hb-full", sample_sha))
            self.assertEqual(sum(x.startswith("NOT EXECUTED") for x in lines), 2)
            self.assertTrue(all(x.startswith(public) for x in lines if x.startswith("NOT EXECUTED")), lines)
            self.assertEqual(sum(x.startswith("SAME RECEIPT (fixed-source recheck, candidate hb-full)") for x in lines), 1)

            # 2) 导出的是另一份回执（内核对照未运行，五项没执行）：顶层仍是公开样例的两项，这条候选自己的五项另列。
            manifest, exported, lines = export("hb-recheck-not-run")
            entry, own = manifest["candidates"][0], manifest["exported_candidate_recheck"]
            five = ["kernel_declaration", "kernel_premise_names", "kernel_text_bridge", "atlas_entries_binding",
                    "upstream_recheck_from_source"]
            self.assertEqual((exported["status"], [u["id"] for u in exported["unexecuted_checks"]]), ("not_run", five))
            self.assertNotEqual(exported["receipt_sha256"], sample_sha)
            self.assertEqual((entry["recheck_receipt"], entry["recheck_receipt_sha256"], entry["expected_recheck_status"]),
                             ("other_receipt", exported["receipt_sha256"], "not_run"))
            self.assertEqual([u["id"] for u in entry["expected_recheck_unexecuted_checks"]], five)
            scope = own["fixed_source_recheck"]
            self.assertEqual((own["recheck_receipt"], scope["describes"], scope["receipt_sha256"], scope["receipt_status"]),
                             ("other_receipt", "receipt_exported_for:hb-recheck-not-run", exported["receipt_sha256"], "not_run"))
            self.assertEqual([u["id"] for u in scope["unexecuted_this_run"]], five)
            self.assertEqual([u["id"] for u in manifest["fixed_source_recheck"]["unexecuted_this_run"]], five[3:])
            mine = "NOT EXECUTED (fixed-source recheck, receipt exported for hb-recheck-not-run): "
            self.assertEqual([x[len(mine):].split("（")[0] for x in lines if x.startswith(mine)], five)
            self.assertEqual(sum(x.startswith(public) for x in lines), 2)
            other = next(x for x in lines if x.startswith("OTHER RECEIPT (fixed-source recheck, candidate hb-recheck-not-run)"))
            self.assertIn(exported["receipt_sha256"], other)
            self.assertIn("状态 not_run", other)
            self.assertLess(lines.index(other), min(i for i, x in enumerate(lines) if x.startswith(mine)))
            # 没有一行不带“哪一份回执”：那个前缀只属于 `recheck`。
            self.assertFalse([x for x in lines if x.startswith("NOT EXECUTED (fixed-source recheck): ")])

            # 3) 另一份回执，状态是 failed（记录的源码摘要与文件不符）：顶层的 required_checks_passed 不是它的。
            manifest, exported, lines = export("hb-recheck-failed-sha")
            own = manifest["exported_candidate_recheck"]
            self.assertEqual((exported["status"], own["recheck_receipt"], own["fixed_source_recheck"]["receipt_status"]),
                             ("failed", "other_receipt", "failed"))
            self.assertTrue(any(x.startswith("OTHER RECEIPT") and "状态 failed" in x for x in lines), lines)

            # 4) 取自内核导出的记录的回执：atlas 对它不适用，没执行的只有上游复核。
            manifest, exported, lines = export("planted-corpus:0")
            own = manifest["exported_candidate_recheck"]
            self.assertEqual((exported["kernel_independence"], own["recheck_receipt"],
                              own["fixed_source_recheck"]["not_applicable_in_receipt"],
                              [u["id"] for u in own["fixed_source_recheck"]["unexecuted_this_run"]]),
                             ("same_origin", "other_receipt", ["atlas_entries_binding"], ["upstream_recheck_from_source"]))
            mine = "NOT EXECUTED (fixed-source recheck, receipt exported for planted-corpus:0): "
            self.assertEqual(sum(x.startswith(mine) for x in lines), 1)

            # 5) 没有回执：导出目录里没有 recheck.json，照实说，不拿公开样例的顶替。
            manifest, exported, lines = export("hb-recheck-missing")
            entry, own = manifest["candidates"][0], manifest["exported_candidate_recheck"]
            self.assertIsNone(exported)
            self.assertEqual((entry["recheck_receipt"], entry["recheck_receipt_sha256"], entry["expected_recheck_status"],
                              entry["expected_recheck_unexecuted_checks"]), ("no_receipt", None, "missing", None))
            self.assertEqual((own["recheck_receipt"], own["fixed_source_recheck"]), ("no_receipt", None))
            self.assertEqual(sum(x.startswith("NO RECEIPT (fixed-source recheck, candidate hb-recheck-missing)") for x in lines), 1)

            # 导出全部：每条候选写着自己用的是哪一份，标准错误给出三类各多少条。
            code, out, err = self.run_cli("export-inputs", "--out-dir", str(td / "all"))
            shown, listed = json.loads(out), load_json(td / "all" / "inputs-manifest.json")
            self.assertNotIn("exported_candidate_recheck", listed)
            counts = listed["candidates_by_recheck_receipt"]
            self.assertEqual((code, shown["candidates_by_recheck_receipt"], sum(counts.values())),
                             (cli.EXIT_OK, counts, self.report_candidates()))
            self.assertEqual(counts, {"public_sample_receipt": 22, "other_receipt": 72, "no_receipt": 6})
            for c in listed["candidates"]:
                given = load_json(td / "all" / c["directory"] / "recheck.json") if "--recheck" in c["score_arguments"] else None
                self.assertEqual(c["recheck_receipt_sha256"], given["receipt_sha256"] if given else None, c["candidate_id"])
                self.assertEqual(c["recheck_receipt"], "no_receipt" if given is None else
                                 "public_sample_receipt" if given["receipt_sha256"] == sample_sha else "other_receipt", c["candidate_id"])
            note = next(x for x in err.splitlines() if x.startswith("NOTE (fixed-source recheck): "))
            for needle in ("公开样例的回执", "100 条候选", "22 条用的是它", "72 条用的是另一份回执", "6 条没有回执", "recheck_receipt"):
                self.assertIn(needle, note)

        # 一致的重新索引结果对“内核对照未运行”那份回执同样适用（记录声称的是同一个图谱摘要）：atlas 不再列为没执行。
        from research.amplifier import atlas_to_graph

        expected = self.record["version"]["atlas_entries_sha256"]
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(atlas_to_graph, "reindex_entries_sha256", return_value=(expected, None)):
            _code, out, err = self.run_cli("export-inputs", "--out-dir", td, "--candidate-id", "hb-recheck-not-run")
        own = json.loads(out)["exported_candidate_recheck"]["fixed_source_recheck"]
        self.assertEqual([u["id"] for u in own["unexecuted_this_run"]], five[:3] + five[4:])
        self.assertEqual([u["id"] for u in own["unexecuted_in_receipt"]], five)
        self.assertEqual(err.count("EXECUTED IN THIS RUN ONLY"), 1)  # 本次运行的 atlas 结果只说一遍
        # 帮助文本与模块说明都写着顶层这一块指的是哪一份回执。
        with self.assertRaises(SystemExit), contextlib.redirect_stdout(io.StringIO()) as shown, \
                mock.patch.dict(os.environ, {"COLUMNS": "200"}):
            cli.main(["export-inputs", "--help"])
        for needle in ("公开样例的回执", "recheck_receipt", "exported_candidate_recheck"):
            self.assertIn(needle, shown.getvalue())
        for needle in ("public_sample_receipt", "receipt_in_this_output", "exported_candidate_recheck"):
            self.assertIn(needle, cli.__doc__)

    @unittest.skipIf(os.name == "nt", "用带 #! 行的脚本充当 pm-atlas，Windows 上不能直接执行；该路径未在 Windows 上运行")
    def test_a_pm_atlas_that_is_present_but_does_not_complete_is_not_run_with_a_portable_reason(self) -> None:
        """回归（复核意见 S3）：有 pm-atlas 但重新索引没有跑成，该项记 `not_run` 并写明原因，不算通过也不算失败。

        三个假可执行文件各走上游的一条出错分支（经真实的子进程调用）：退出码非零、输出不是 JSON 对象、文件不可执行。
        原因里不带临时目录的路径，所以同一环境里两次运行写出的 `run-status.json` 除耗时外相同。
        """
        py = f"#!{sys.executable}\nimport sys\n"
        doubles = {
            "exits 7": (py + "sys.exit(7)\n", 0o755, "pm-atlas re-index exit 7"),
            "writes a JSON list": (py + "open(sys.argv[sys.argv.index('--out') + 1], 'w').write('[]')\n", 0o755,
                                   "pm-atlas re-index output unreadable: expected JSON object in <tmp>/pm-atlas-reindex-*/atlas.json"),
            "is not executable": ("not a program\n", 0o644, "pm-atlas re-index failed: PermissionError"),
        }
        tmp_roots = {tempfile.gettempdir(), os.path.realpath(tempfile.gettempdir())}
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            for n, (label, (text, mode, reason)) in enumerate(doubles.items()):
                fake = td / f"pm-atlas-broken-{n}"
                fake.write_text(text, encoding="utf-8")
                fake.chmod(mode)
                with self.subTest(pm_atlas=label):
                    statuses = []
                    for attempt in ("a", "b"):
                        out_dir = td / f"run-{n}-{attempt}"
                        code, out, err = self.run_cli("run", "--offline", "--pm-atlas-bin", str(fake), "--out-dir", str(out_dir))
                        status = json.loads(out)
                        atlas = status["fixed_source_recheck"]["atlas_entries_binding_this_run"]
                        self.assertEqual((atlas["status"], atlas["reindexed_atlas_entries_sha256"], atlas["error"]),
                                         ("not_run", None, reason))
                        # 退出码与没有 pm-atlas 时相同，报告不变，三条晋升照旧；这一项列在没执行的清单里，原因打印出来。
                        self.assertEqual((code, status["report_matches_committed"], status["calibration_checks_met"]),
                                         (cli.EXIT_NOT_RUN, True, True))
                        self.assertEqual((out_dir / "int1-report.json").read_bytes(), (DATA / "int1-report.json").read_bytes())
                        self.assertEqual([(u["id"], u["status"], u["reason"]) for u in status["fixed_source_recheck"]["unexecuted_this_run"]][0],
                                         ("atlas_entries_binding", "not_run", reason))
                        self.assertIn(f"NOT EXECUTED (fixed-source recheck, public sample receipt): atlas_entries_binding（not_run）：{reason}", err)
                        self.assertNotIn("EXECUTED IN THIS RUN ONLY", err)
                        self.assertNotIn("FAILED: atlas_entries_binding", err)
                        saved = (out_dir / "run-status.json").read_text(encoding="utf-8")
                        for root in tmp_roots:
                            self.assertNotIn(root, saved)
                        statuses.append({k: v for k, v in load_json(out_dir / "run-status.json").items() if k != "elapsed_seconds"})
                    self.assertEqual(statuses[0], statuses[1])
                    # `export-inputs`、`recheck` 与 `atlas-check` 同样处理：没执行，不是失败。
                    code, out, _err = self.run_cli("export-inputs", "--pm-atlas-bin", str(fake), "--out-dir", str(td / f"inp-{n}"),
                                                   "--candidate-id", "hb-full")
                    manifest = json.loads(out)
                    self.assertEqual((code, manifest["fixed_source_recheck"]["atlas_entries_binding_this_run"]["error"],
                                      manifest["candidates"][0]["expected_final_class"]), (cli.EXIT_OK, reason, "accepted"))
                    for root in tmp_roots:
                        self.assertNotIn(root, (td / f"inp-{n}" / "inputs-manifest.json").read_text(encoding="utf-8"))
                    code, out, _err = self.run_cli("recheck", "--offline", "--pm-atlas-bin", str(fake))
                    self.assertEqual((code, json.loads(out)["receipt"]), (cli.EXIT_NOT_RUN, self.receipt))
                    code, out, err = self.run_cli("atlas-check", "--pm-atlas-bin", str(fake))
                    self.assertEqual((code, json.loads(out)["status"], json.loads(out)["error"]), (cli.EXIT_NOT_RUN, "not_run", reason))
                    self.assertIn(f"NOT RUN: {reason}", err)
        # 换掉路径的函数本身：临时目录与上游临时子目录的名字都不留，别的文字原样。
        root = tempfile.gettempdir()
        self.assertEqual(cli._portable_reason(f"unreadable: {os.path.join(root, 'pm-atlas-reindex-ab_12', 'atlas.json')}"),
                         "unreadable: " + os.path.join("<tmp>", "pm-atlas-reindex-*", "atlas.json"))
        self.assertEqual(cli._portable_reason("pm-atlas re-index exit 7"), "pm-atlas re-index exit 7")
        self.assertIsNone(cli._portable_reason(None))

    @unittest.skipIf(os.name == "nt", "用带 #! 行的脚本充当 pm-atlas，Windows 上不能直接执行；该路径未在 Windows 上运行")
    def test_a_disagreeing_pm_atlas_binary_gives_the_same_answer_through_run_export_and_recheck(self) -> None:
        """回归（复核意见 R1）：同一台机器上，`run` 说不晋升时，`export-inputs` + `score` 不得给出 accepted。

        这里不替换任何函数：`PM_ATLAS_BIN` 指向一个真的可执行文件，它写出一份空索引（与记录声称的摘要不同）。
        它不是真实的 pm-atlas，只用来让“重新索引不一致”这条路径经过真实的子进程调用。
        """
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            fake = td / "pm-atlas-disagrees"
            fake.write_text(
                f"#!{sys.executable}\nimport json, sys\nout = sys.argv[sys.argv.index('--out') + 1]\n"
                "json.dump({'schema_version': 2, 'generator': 'pm-atlas/test-double', 'entries': []}, open(out, 'w'))\n",
                encoding="utf-8")
            fake.chmod(0o755)
            with mock.patch.dict(os.environ, {"PM_ATLAS_BIN": str(fake)}):
                run_code, run_out, run_err = self.run_cli("run", "--offline", "--out-dir", str(td / "run"), ambient_pm_atlas=True)
                exp_code, exp_out, exp_err = self.run_cli("export-inputs", "--out-dir", str(td / "inp"), "--candidate-id", "hb-full",
                                                          ambient_pm_atlas=True)
                rec_code, rec_out, _rec_err = self.run_cli("recheck", "--offline", "--out", str(td / "receipt.json"),
                                                           ambient_pm_atlas=True)
                chk_code, _chk_out, _chk_err = self.run_cli("atlas-check", ambient_pm_atlas=True)
                # 导出的输入在同一环境里重放。
                entry = json.loads(exp_out)["candidates"][0]
                argv = [a if a.startswith("--") else str(td / "inp" / a) for a in entry["score_arguments"]]
                _code, scored, _err = self.run_cli("score", *argv, ambient_pm_atlas=True)
            self.assertEqual((run_code, exp_code, rec_code, chk_code), (cli.EXIT_FAILED,) * 4)
            scores = load_json(td / "run" / "int1-scores.json")["scores"]
            self.assertEqual([cid for cid, s in scores.items() if s["final_class"] == "accepted"], [])
            self.assertEqual((entry["expected_final_class"], json.loads(scored)["final_class"]), ("unknown", "unknown"))
            self.assertEqual(json.loads(scored)["score_sha256"], scores["hb-full"]["score_sha256"])
            self.assertEqual(load_json(td / "inp" / "hb-full" / "recheck.json"), load_json(td / "receipt.json"))
            self.assertEqual(json.loads(rec_out)["receipt"]["status"], "failed")
            for err in (run_err, exp_err):
                self.assertIn("FAILED: atlas_entries_binding", err)
                self.assertIn("本次构造的回执全部为 failed", err)
            self.assertEqual(json.loads(run_out)["fixed_source_recheck"]["atlas_entries_binding_this_run"],
                             json.loads(exp_out)["fixed_source_recheck"]["atlas_entries_binding_this_run"])
            # 复核意见 S1：不带图谱摘要的记录的回执（自主搜索表的自由陈述用的那一份）在同一环境里也是 failed，
            # `run` 与 `export-inputs` 里都没有一条候选的复核状态还是可晋升的。
            self.assertFalse({s["recheck"]["status"] for s in scores.values()} & set(recheck.PROMOTABLE_STATUSES))
            with mock.patch.dict(os.environ, {"PM_ATLAS_BIN": str(fake)}):
                gen_code, gen_out, gen_err = self.run_cli("export-inputs", "--out-dir", str(td / "gen"),
                                                          "--candidate-id", "generator-k3:0", ambient_pm_atlas=True)
                all_code, _out, _err = self.run_cli("export-inputs", "--out-dir", str(td / "all"), ambient_pm_atlas=True)
            generated = load_json(td / "gen" / "generator-k3_0" / "recheck.json")
            self.assertEqual((gen_code, all_code), (cli.EXIT_FAILED, cli.EXIT_FAILED))
            self.assertEqual((generated["status"], generated["atlas_entries_binding"]["status"], generated["kernel_independence"],
                              generated["binding"]["version"]["atlas_entries_sha256"]), ("failed", "failed", "same_origin", None))
            self.assertIn("slot re-index", generated["atlas_entries_binding"]["detail"])
            own = json.loads(gen_out)["exported_candidate_recheck"]
            self.assertEqual((own["recheck_receipt"], own["fixed_source_recheck"]["receipt_status"]), ("other_receipt", "failed"))
            self.assertTrue(any(x.startswith("OTHER RECEIPT") and "状态 failed" in x for x in gen_err.splitlines()), gen_err)
            listed = load_json(td / "all" / "inputs-manifest.json")["candidates"]
            self.assertFalse({c["expected_recheck_status"] for c in listed} & set(recheck.PROMOTABLE_STATUSES))
            self.assertEqual({load_json(td / "all" / c["directory"] / "recheck.json")["status"]
                              for c in listed if c["recheck_receipt"] != "no_receipt"}, {"failed"})

    def test_real_pm_atlas_agrees_and_leaves_the_report_and_the_exported_receipt_unchanged(self) -> None:
        """有真实的 pm-atlas（`PM_ATLAS_BIN`）时：`run` / `recheck` / `export-inputs` 都现场执行 atlas 核对且一致。"""
        if not os.environ.get("PM_ATLAS_BIN"):
            self.skipTest("PM_ATLAS_BIN 未设置：run / recheck / export-inputs 里的 atlas_entries_binding 未用真实 pm-atlas 执行")
        expected = self.record["version"]["atlas_entries_sha256"]
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            for argv in (("run", "--offline", "--out-dir", str(td / "run")), ("recheck", "--offline"),
                         ("export-inputs", "--out-dir", str(td / "inp"), "--candidate-id", "hb-full")):
                code, out, err = self.run_cli(*argv, ambient_pm_atlas=True)
                scope = json.loads(out)["fixed_source_recheck"]
                self.assertEqual((scope["atlas_entries_binding_this_run"]["status"],
                                  scope["atlas_entries_binding_this_run"]["reindexed_atlas_entries_sha256"]), ("passed", expected),
                                 f"{argv[0]}：环境变量 PM_ATLAS_BIN 指向的 pm-atlas 重新索引的结果与样例不一致或没有跑成："
                                 f"{scope['atlas_entries_binding_this_run']}")
                self.assertEqual(code, cli.EXIT_OK if argv[0] == "export-inputs" else cli.EXIT_NOT_RUN, argv)
                self.assertEqual(([u["id"] for u in scope["unexecuted_this_run"]], scope["receipt_status"]),
                                 (["upstream_recheck_from_source"], "required_checks_passed"), argv)
                self.assertIn("EXECUTED IN THIS RUN ONLY (fixed-source recheck): atlas_entries_binding（passed）", err)
            self.assertEqual((td / "run" / "int1-report.json").read_bytes(), (DATA / "int1-report.json").read_bytes())
            self.assertEqual(load_json(td / "inp" / "hb-full" / "recheck.json"), self.receipt)

    def test_malformed_documents_exit_2_not_1(self) -> None:
        """契约错误与“计分未通过”用不同的退出码；畸形文件不会以回溯和退出码 1 结束。"""
        with tempfile.TemporaryDirectory() as td:
            def write(name: str, doc) -> str:
                path = Path(td) / f"{name}.json"
                path.write_text(json.dumps(doc), encoding="utf-8")
                return str(path)

            hidden, candidate = write("hidden", self.hidden), write("candidate", self.base)
            ev, receipt = write("evidence", self.full), write("recheck", self.receipt)
            broken_item = copy.deepcopy(self.full)
            broken_item["item"] = {"id": "x"}
            broken_item["digests"]["item_sha256"] = digest(broken_item["item"])
            conv = cand.converse(self.base, A, "t-cli-conv")
            hidden_rev = write("hidden-rev", self.ctx.hidden_for(evidence.CASES + "K3Reversed"))
            cases = {
                "variant is a string": ["--hidden", hidden, "--candidate", write("c1", reseal(self.base, "candidate_sha256", variant="x"))],
                "source is empty": ["--hidden", hidden, "--candidate", write("c2", reseal(self.base, "candidate_sha256", source={}))],
                "evidence item incomplete": ["--hidden", hidden, "--candidate", candidate,
                                             "--evidence", write("e1", reseal(broken_item, "evidence_sha256"))],
                "evidence without premises": ["--hidden", hidden, "--candidate", candidate, "--evidence", write(
                    "e2", edited_evidence(self.full, lambda e: e["item"].pop("premises")))],
                "receipt checks missing": ["--hidden", hidden, "--candidate", candidate, "--evidence", ev,
                                           "--recheck", write("r1", reseal(self.receipt, "receipt_sha256", checks=None))],
                "certificate incomplete": ["--hidden", hidden_rev, "--candidate", write("c3", conv),
                                           "--certificate", write("k1", {"operator": "converse"})],
                "not an object": ["--hidden", hidden, "--candidate", write("c4", [1, 2])],
                "file missing": ["--hidden", hidden, "--candidate", str(Path(td) / "no-such.json")],
                "not JSON": ["--hidden", hidden, "--candidate", candidate, "--evidence", __file__],
            }
            for label, argv in cases.items():
                with self.subTest(case=label):
                    code, out, err = self.run_cli("score", *argv)
                    self.assertEqual((code, out), (cli.EXIT_CONTRACT, ""))
                    self.assertIn("CONTRACT ERROR", err)
                    self.assertNotIn("Traceback", err)
            # 漏过形状检查的异常也归到契约错误。
            with mock.patch.object(cli, "score_candidate", side_effect=KeyError("candidate")):
                code, _out, err = self.run_cli("score", "--hidden", hidden, "--candidate", candidate)
            self.assertEqual(code, cli.EXIT_CONTRACT)
            self.assertIn("malformed input document", err)
            # 对照：同样的文件完好时照常计分；结论是拒绝或未知时退出码仍是 0。
            code, out, _err = self.run_cli("score", "--hidden", hidden, "--candidate", candidate, "--recheck", receipt)
            self.assertEqual((code, json.loads(out)["final_class"]), (cli.EXIT_OK, "unknown"))

    def test_score_subcommand(self) -> None:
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

    def test_score_subcommand_does_not_accept_the_three_reviewed_free_statements(self) -> None:
        """回归（复核意见 F1 至 F3）：三种原来会误收的自由陈述，从文件经 `score` 子命令得到的也是 unknown，与直接调用逐字相同。

        候选文件是交来的输入：`free_statement` 不写 let 绑定，但文件里可以带。退出码照旧是 0（计分完成）。
        """
        lets = [{"name": "h1", "value_text": "h2"}]
        cases = {
            # 标签: (隐藏引理的前提, 结论, 自由陈述的前提, 结论, 自由陈述带的 let, 原因码)
            "elided-proof": ((("h1", "1 = 2"), ("h2", "3 = 4"), ("h3", "P ⋯")), "Q ⋯",
                             [("h1", "3 = 4"), ("h2", "1 = 2"), ("h3", "P ⋯")], "Q ⋯", (), scoring.OMITTED_TERM_CODE),
            "candidate-let": ((("h1", "A"), ("h2", "B"), ("h3", "P h2")), "C",
                              [("h1", "A"), ("h2", "B"), ("h3", "P h1")], "C", lets, scoring.LET_BINDING_CODE),
            "candidate-let-no-name": ((("p", "X c"),), "C", [("p", "X t")], "C", [{"name": "t", "value_text": "c"}],
                                      scoring.LET_BINDING_CODE),
            "postfix-token": ((("h1", "A"), ("h2", "B")), "Q h1ᶜ", [("h1", "B"), ("h2", "A")], "Q h1ᶜ", (), scoring.NAME_REFERENCE_CODE),
        }
        with tempfile.TemporaryDirectory() as td:
            for label, (premises, conclusion, free_premises, free_conclusion, free_lets, code) in cases.items():
                with self.subTest(case=label):
                    hidden, receipt, ev = self.dependent(premises, conclusion)
                    free = self.free_like(f"t-cli-{label}", free_premises, free_conclusion, lets=free_lets)
                    argv = []
                    for name, doc in (("hidden", hidden), ("candidate", free), ("evidence", ev), ("recheck", receipt)):
                        path = Path(td) / f"{label}-{name}.json"
                        path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
                        argv += [f"--{name}", str(path)]
                    exit_code, out, _err = self.run_cli("score", *argv)
                    shown = json.loads(out)
                    self.assertEqual((exit_code, shown["final_class"], shown["reason_codes"]), (cli.EXIT_OK, "unknown", [code]))
                    self.assertEqual(shown["recheck"]["blocks_promotion"], [code])
                    self.assertEqual(shown, scoring.score_candidate(hidden, free, ev, receipt))

    @unittest.skipIf(LEAN_MISSING, f"Lean 槽位不可用，现场内核重跑未运行：{LEAN_MISSING}")
    def test_live_run_exits_0_and_matches_committed_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            code, out, _err = self.run_cli("run", "--out-dir", td)
            status = json.loads(out)
            self.assertEqual(code, cli.EXIT_OK, status)
            self.assertEqual((status["evidence_mode"], status["bundle_matches_committed"], status["replay_matches_committed"],
                              status["report_matches_committed"]), ("live_kernel", True, True, True))
            for name in ("int1-report.json", "int1-report.md", "kernel-evidence.json", "kernel-evidence.replay.lean"):
                self.assertEqual((Path(td) / name).read_bytes(), (DATA / name).read_bytes(), name)
            self.assertEqual(load_json(Path(td) / "int1-scores.json")["scores_sha256"],
                             load_json(DATA / "int1-report.json")["scores_sha256"])

    def test_atlas_check_exit_codes(self) -> None:
        """重新索引得到别的摘要时退出码 1，没有 pm-atlas 时退出码 3（这里替换掉对二进制的调用，只测判定）。"""
        from research.amplifier import atlas_to_graph

        expected = self.record["version"]["atlas_entries_sha256"]
        for returned, code, status in (((expected, None), cli.EXIT_OK, "passed"), (("0" * 64, None), cli.EXIT_FAILED, "failed"),
                                       ((None, "pm-atlas not found"), cli.EXIT_NOT_RUN, "not_run")):
            with mock.patch.object(atlas_to_graph, "reindex_entries_sha256", return_value=returned):
                got, out, _err = self.run_cli("atlas-check")
            self.assertEqual((got, json.loads(out)["status"]), (code, status))

    def test_atlas_check_binds_the_sample_to_a_fresh_pm_atlas_index(self) -> None:
        if not os.environ.get("PM_ATLAS_BIN"):
            code, out, err = self.run_cli("atlas-check")
            self.assertEqual((code, json.loads(out)["status"]), (cli.EXIT_NOT_RUN, "not_run"))
            self.skipTest("PM_ATLAS_BIN 未设置：未用 pm-atlas 重新索引核对样例的 atlas_entries_sha256")
        code, out, _err = self.run_cli("atlas-check", ambient_pm_atlas=True)
        self.assertEqual((code, json.loads(out)["status"]), (cli.EXIT_OK, "passed"),
                         f"环境变量 PM_ATLAS_BIN 指向的 pm-atlas 重新索引的结果与样例不一致或没有跑成：{out}")


if __name__ == "__main__":
    unittest.main()
