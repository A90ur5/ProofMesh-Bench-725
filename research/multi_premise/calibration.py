"""校准矩阵、#49 支持配对的追踪、遮蔽正例两张表，以及报告的拼装。

报告只是 `(已提交的输入, 内核证据包)` 的纯函数：不含时间、路径、主机信息，也不含取证方式。
取证方式（现场内核 / 已提交证据包）由命令行写进 `run-status.json` 并体现在退出码上。

固定源复核回执里的 `atlas_entries_binding` 要用 pm-atlas 重新索引才能执行，有没有 pm-atlas 取决于运行环境，
所以报告里的回执不带这一项的结果（记 `not_run`，回执状态是 `required_checks_passed` 而不是 `passed`）。
唯一的例外只会收紧：命令行在本次运行里重新索引得到了**不一致**的摘要时，把它交给 `build`，
本次构造的回执随之全部为 `failed`，没有候选晋升。这包括取自内核导出、自身不带图谱摘要的记录的回执
（槽位级的不一致，见 `Context.kernel_record`）：自主搜索表里的自由陈述用的就是这样一份回执。

全部候选都经 `scoring.score_candidate` 这一个入口计分。预期只写在校准对照上；
语料与搜索两类是测量，不预设结果，原始分母原样保留。
"""

from __future__ import annotations

import copy
from collections import Counter
from typing import Any

from research.amplifier import replay_bench
from research.amplifier.discovery import TheoremNode, derive_closure, discover_routes
from research.amplifier.reconstruction import check_full_reconstruction
from research.relation_evidence import corpus
from research.relation_evidence.contract import load_slot

from . import candidate as cand
from .common import REPORT_SCHEMA, digest, seal
from .evidence import (
    CASES, K3, K3_GOAL, OURS, RETRIEVAL_SET, SLOT, SQUARE_TO_CUBE, corpus_row_evidence, evidence_item, load_corpus_report,
)
from .export_intake import record_from_declaration_card
from .recheck import recheck_fixed_source
from .scoring import LET_BINDING_CODE, NAME_REFERENCE_CODE, OMITTED_TERM_CODE, score_candidate
from .semantic_intake import fixture_provenance, load_pr58_sample

SEED = 20261221
WRONG_SLOT = "v4.34.1_mathlib-d13f23b7"
A, B = "h_lam_zeta", "h_trunc"

BLOCKERS = [
    {
        "code": "generator_single_premise",
        "summary": "现有候选生成器只产出单前提桥接 `F ⇒ B`，两前提隐藏引理不在其输出空间内。",
        "refs": ["research/amplifier/discovery.py:853-857", "research/amplifier/replay_bench.py:194",
                 "research/amplifier/atlas_to_graph.py:751"],
    },
    {
        "code": "v4_missing_trusted_relation",
        "summary": "#42 真实语料 23 例 115 个候选全部被 V4 以缺可信关系拦截，无可评分母。",
        "refs": ["research/relation_evidence/data/e1-candidates-be00a46.json", "research/amplifier/atlas_to_graph.py:731-748"],
    },
    {
        "code": "candidate_names_hidden_declaration",
        "summary": "#34 的真实语料候选把被隐藏声明的名字当作桥接终点，遮蔽后没有可核对的陈述。",
        "refs": ["research/relation_evidence/corpus.py:112", "research/relation_evidence/lean/Evidence.lean:522-523"],
    },
    {
        "code": "retrieval_only_proposes_existing_declarations",
        "summary": "遮蔽目标检索只能把已有可见声明当候选；与隐藏引理同陈述的可见声明按规则属于泄漏"
                   "（hidden_statement_restated），所以它给不出合规的完整重建。",
        "refs": ["research/relation_evidence/corpus.py:114-115", "research/relation_evidence/lean/Evidence.lean:536-543"],
    },
    {
        "code": "no_kernel_check_for_free_statements",
        "summary": "`relation_evidence` 的候选必须是已编译声明；对自由陈述 S 核验 `U, S ⊢ D` 的入口尚不存在。",
        "refs": ["research/relation_evidence/contract.py:116", "research/relation_evidence/lean/Evidence.lean:515-520"],
    },
]
GENERATOR = "research.amplifier.discovery.discover_routes (bridge_lemma)"
TRAJECTORY_AUDITOR = "research.amplifier.replay_bench.audit_reasoning_trajectory"


def _tamper(record: dict[str, Any], **source: Any) -> dict[str, Any]:
    """对照用：改动记录的来源字段并重算自摘要（模拟“摘要也被一并改掉”的篡改）。"""
    body = {k: copy.deepcopy(v) for k, v in record.items() if k != "record_sha256"}
    body["source"] |= source
    return seal(body, "record_sha256")


def _compact(score: dict[str, Any]) -> dict[str, Any]:
    """逐候选的精简行：结论、原因码、缺项、正式判据状态、证据去向与摘要。完整结果另存。"""
    rec, ev = score["reconstruction"], score["evidence"]
    return {
        "final_class": score["final_class"],
        "reason_codes": score["reason_codes"],
        "missing_items": [{"name": m["name"], "kind": m["kind"]} for m in score["missing_items"]],
        "reconstruction_status": rec["status"] if rec else "not_called",
        "hidden_arity": rec["hidden_arity"] if rec else None,
        "candidate_arity": rec["candidate_arity"] if rec else None,
        "evidence": None if ev is None else {k: ev.get(k) for k in ("query_id", "verdict", "reason", "goal", "bound", "side", "relation_hint")},
        "recheck_status": score["recheck"]["status"],
        "recheck_unexecuted_checks": (None if score["recheck"]["unexecuted_checks"] is None
                                      else [u["id"] for u in score["recheck"]["unexecuted_checks"]]),
        "recheck_kernel_independence": score["recheck"]["kernel_independence"],
        "counts_as_search_success": score["counts_as_search_success"],
        "math_false_accept_sample": score["math_false_accept_sample"],
        # 产生候选的搜索轨迹的防泄漏审计：passed / failed / not_supplied；不是搜索产生的候选为 not_applicable。
        "trajectory_audit": score["trajectory_audit"]["status"],
        "score_sha256": score["score_sha256"],
        "candidate_sha256": score["receipts"]["candidate_sha256"],
    }


def _tally(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """按结论与首个原因码计数。分母是全部行，不剔除任何一行。"""
    by_class = Counter(r["actual"]["final_class"] for r in rows)
    by_code = Counter(f"{r['actual']['final_class']}:{(r['actual']['reason_codes'] or ['none'])[0]}" for r in rows)
    return {"total": len(rows), "accepted": by_class.get("accepted", 0), "rejected": by_class.get("rejected", 0),
            "unknown": by_class.get("unknown", 0), "by_first_reason": dict(sorted(by_code.items()))}


class Context:
    """一次评分用到的固定输入。全部来自已提交文件与证据包。"""

    def __init__(self, bundle: dict[str, Any], atlas_mismatch_sha256: str | None = None) -> None:
        self.bundle = bundle
        # 只在命令行本次重新索引得到与记录不一致的摘要时给出；给了，本次构造的回执全部为 failed。
        self.atlas_mismatch_sha256 = atlas_mismatch_sha256
        self.slot = load_slot(SLOT)
        self.cards = bundle["declarations"]
        self.report = load_corpus_report()
        self.scores: dict[str, dict[str, Any]] = {}
        # 逐候选的评分输入原样留存，`cli export-inputs` 写出后可用 `cli score` 单条重放。
        self.inputs: dict[str, dict[str, Any]] = {}
        self.record = load_pr58_sample()
        if atlas_mismatch_sha256 is not None and atlas_mismatch_sha256 == self.record["version"].get("atlas_entries_sha256"):
            raise ValueError("atlas_mismatch_sha256 equals the digest the record claims; a matching re-index is not part of the report")
        self.receipt = recheck_fixed_source(self.record, kernel_card=self.cards[K3], atlas_entries_sha256=atlas_mismatch_sha256)
        self.hidden = self.hidden_for(K3_GOAL)
        self.base = cand.candidate_from_record(
            self.record, candidate_id="hb-full", origin="calibration_control", slot=self.slot, recheck=self.receipt)

    def hidden_for(self, goal: str) -> dict[str, Any]:
        """同一条隐藏引理配不同的题目目标。评分入口只采用针对该目标的补证，所以每条对照都要写明自己的目标。"""
        suffix = "" if goal == K3_GOAL else ":" + goal.rsplit(".", 1)[-1]
        return cand.hidden_from_record(self.record, hidden_id=f"hidden:k3:static{suffix}", goal=goal, recheck=self.receipt)

    def evidence(self, query_id: str) -> dict[str, Any]:
        return evidence_item(self.bundle, query_id)

    def kernel_record(self, name: str) -> tuple[dict[str, Any], dict[str, Any]]:
        """取自内核导出的记录及其复核回执（同源，回执里已注明）。

        这些记录自身不带图谱摘要。本次重新索引与公开样例声称的摘要不一致时，不一致的是整个槽位的索引，
        所以同一槽位的这些回执也记 `failed`：否则自由陈述（用的是 k3 的这份回执）在 `run` 报告 atlas 不一致的
        环境里仍可晋升并计入搜索成功。按槽位一律拦，不区分记录的源码是否在被索引的目录里，只会多拦。
        """
        record = record_from_declaration_card({k: v for k, v in self.cards[name].items()}, self.slot)
        same_slot = record["slot_id"] == self.record["slot_id"]
        return record, recheck_fixed_source(
            record, kernel_card=self.cards[name], atlas_entries_sha256=self.atlas_mismatch_sha256,
            slot_atlas_reference_sha256=self.record["version"].get("atlas_entries_sha256") if same_slot else None)

    def score(self, hidden: dict[str, Any], candidate: dict[str, Any], evidence: dict[str, Any] | None,
              recheck: dict[str, Any] | None, **kw: Any) -> dict[str, Any]:
        result = score_candidate(hidden, candidate, evidence, recheck, **kw)
        if candidate["candidate_id"] in self.scores:
            raise ValueError(f"duplicate candidate id {candidate['candidate_id']}")
        self.scores[candidate["candidate_id"]] = result
        self.inputs[candidate["candidate_id"]] = {
            "hidden": hidden, "candidate": candidate, "evidence": evidence, "recheck": recheck,
            "certificate": kw.get("certificate"), "trajectory_audit": kw.get("trajectory_audit")}
        return result


# ---------------------------------------------------------------------------
# 一、Heath-Brown 两前提应用的校准矩阵
# ---------------------------------------------------------------------------

def heath_brown_matrix(ctx: Context) -> dict[str, Any]:
    base, hidden, receipt = ctx.base, ctx.hidden, ctx.receipt
    certs = {c["id"]: c for c in ctx.bundle["certificates"]}
    variant = f"converse:{K3}:"
    rows: list[dict[str, Any]] = []

    def row(group: str, what: str, candidate: dict[str, Any], query: str | None, recheck: dict[str, Any] | None,
            expect: tuple[str, str], missing: list[tuple[str, str]] = (), goal: str = K3_GOAL, **kw: Any) -> None:
        # `goal` 是这条对照的题目目标。去掉某条前提的来源，做法是换成少了那条假设的目标（结论不变）。
        score = ctx.score(ctx.hidden_for(goal), candidate, ctx.evidence(query) if query else None, recheck, **kw)
        actual_missing = [(m["name"], m["kind"]) for m in score["missing_items"]]
        expected = {"final_class": expect[0], "reason_code": expect[1], "missing_items": [list(m) for m in missing]}
        ok = (score["final_class"] == expect[0] and expect[1] in score["reason_codes"]
              and actual_missing == [tuple(m) for m in missing])
        rows.append({"candidate_id": candidate["candidate_id"], "group": group, "control": what, "query_id": query,
                     "task_goal": goal, "variant": candidate["variant"], "expected": expected, "actual": _compact(score),
                     "matches_expectation": ok})

    def renamed(candidate_id: str) -> dict[str, Any]:
        return cand.relabel(base, candidate_id)

    row("positive", "完整 A+B，结论 C，两条前提都有来源", base, "k3-after-evidence", receipt,
        ("accepted", "e1_full_reconstruction"))
    row("positive", "h_trunc 的原来源不提供，但有独立的替代来源", renamed("hb-source-b-alternative"),
        "int1-source-b-alternative", receipt, ("accepted", "e1_full_reconstruction"))

    row("omit_premise", "候选陈述删去 A，结论不变", cand.omit_premise(base, A, "hb-omit-a"), "k3-after-evidence", receipt,
        ("rejected", "e1_partial_premise_match"), [(A, "omitted_by_candidate")])
    row("omit_premise", "候选陈述删去 B，结论不变", cand.omit_premise(base, B, "hb-omit-b"), "k3-after-evidence", receipt,
        ("rejected", "e1_partial_premise_match"), [(B, "omitted_by_candidate")])
    row("omit_premise", "回归：只取第一个前提且不声明变体", cand.first_premises_only(base, 1, "hb-first-premise-only"),
        "k3-after-evidence", receipt, ("rejected", "e1_partial_premise_match"), [(B, "omitted_by_candidate")])

    row("source_removed", "陈述完整，A 的来源被去掉且无替代（目标里没有这条假设）", renamed("hb-source-a-removed"),
        "k3-premise-deleted", receipt, ("rejected", "e1_unsupported_premise_source"), [(A, "source_absent")],
        goal=CASES + "K3WithoutLamZeta")
    row("source_removed", "陈述完整，B 的来源被去掉且无替代", renamed("hb-source-b-removed"), "k3-before-evidence", receipt,
        ("rejected", "e1_unsupported_premise_source"), [(B, "source_absent")])
    row("source_removed", "陈述完整，上下文否定 A（目标假设 ¬A）", renamed("hb-source-a-refuted"), "k3-premise-refuted", receipt,
        ("rejected", "evidence_premise_refuted"), [(A, "source_refuted"), (B, "source_not_evaluated")],
        goal=CASES + "K3LamZetaRefuted")

    row("inverted", "A 与结论对调；证书：已证伪", cand.converse(base, A, "hb-inverted-a"), "k3-reversed", receipt,
        ("rejected", "inversion_certified_invalid"), goal=CASES + "K3Reversed", certificate=certs[variant + A])
    row("inverted", "B 与结论对调；证书：可证（不等于与原命题等价）", cand.converse(base, B, "hb-inverted-b"),
        "int1-reversed-trunc", receipt, ("rejected", "inversion_certified_true_not_equivalent"),
        goal=OURS + "K3ReversedTrunc", certificate=certs[variant + B])
    row("inverted", "A 与结论对调；故意不提供证书", cand.converse(base, A, "hb-inverted-a-no-certificate"), "k3-reversed",
        receipt, ("unknown", "inversion_uncertified"), goal=CASES + "K3Reversed",
        certificate=certs[variant + A + "#certificate-withheld"])

    row("hidden_source", "B 的来源在证明里引用了被隐藏的 k3 恒等式（评分入口按依赖闭包发现）", renamed("hb-hidden-source-k3"),
        "int1-hidden-source-k3", receipt, ("rejected", "policy_hidden_dependency"))
    row("hidden_source", "B 的来源换名转引另一条被遮蔽的声明（核验器按遮蔽名单发现）", renamed("hb-hidden-source"),
        "k3-hidden-answer", receipt, ("rejected", "policy_hidden_dependency"))
    row("cycle", "把换名后的目标当作 B 的来源", renamed("hb-cycle-goal-restated"), "int1-cycle-goal-restated", receipt,
        ("rejected", "policy_goal_restated_as_evidence"))
    row("cycle", "B 的补证在证明里引用了目标定理", renamed("hb-cycle-source-uses-goal"), "int1-cycle-source-uses-goal",
        receipt, ("rejected", "policy_goal_used_as_evidence"), goal=CASES + "goal_restated")
    row("cycle", "B 的两条补证互为前提", renamed("hb-cycle-mutual"), "int1-cycle-mutual", receipt,
        ("rejected", "e1_unsupported_premise_source"), [(B, "source_absent")])
    row("wrong_slot", "候选自称来自另一工具链槽位", cand.with_slot(base, WRONG_SLOT, "hb-wrong-slot"), "k3-wrong-slot", receipt,
        ("rejected", "policy_slot_mismatch"))
    row("other_policy", "B 的来源是自定义公理", renamed("hb-custom-axiom"), "k3-custom-axiom", receipt,
        ("rejected", "policy_disallowed_axiom"))

    row("evidence_gap", "核验预算不足，没有结论", renamed("hb-budget"), "k3-budget", receipt,
        ("unknown", "evidence_inconclusive:budget_exhausted"))
    row("evidence_gap", "没有补证结果", renamed("hb-no-evidence"), None, receipt, ("unknown", "evidence_missing"))
    row("evidence_gap", "补证结果属于另一条声明", renamed("hb-evidence-of-other-declaration"), "int1-retrieval:0", receipt,
        ("unknown", "evidence_not_bound"))

    no_receipt = cand.candidate_from_record(ctx.record, candidate_id="hb-recheck-missing", origin="calibration_control", slot=ctx.slot)
    row("recheck", "没有固定源复核回执", no_receipt, "k3-after-evidence", None, ("unknown", "fixed_source_recheck_missing"))

    def rechecked(candidate_id: str, record: dict[str, Any], *, kernel: bool = True) -> tuple[dict[str, Any], dict[str, Any]]:
        r = recheck_fixed_source(record, kernel_card=ctx.cards[K3] if kernel else None,
                                 atlas_entries_sha256=ctx.atlas_mismatch_sha256)
        c = cand.candidate_from_record(record, candidate_id=candidate_id, origin="calibration_control", slot=ctx.slot, recheck=r)
        return c, r

    c, r = rechecked("hb-recheck-failed-line", _tamper(ctx.record, line_no=ctx.record["source"]["line_no"] + 1))
    row("recheck", "记录的行号与源码不符", c, "k3-after-evidence", r, ("unknown", "fixed_source_recheck_failed"))
    c, r = rechecked("hb-recheck-failed-sha", _tamper(ctx.record, file_sha256="0" * 64))
    row("recheck", "记录的源码摘要与文件不符", c, "k3-after-evidence", r, ("unknown", "fixed_source_recheck_failed"))
    c, r = rechecked("hb-recheck-not-run", ctx.record, kernel=False)
    row("recheck", "内核对照未运行（没有 Lean 导出）", c, "k3-after-evidence", r, ("unknown", "fixed_source_recheck_not_run"))
    row("recheck", "回执属于另一条记录", renamed("hb-recheck-unbound"), "k3-after-evidence", r,
        ("unknown", "fixed_source_recheck_unbound"))

    invalid = [x for x in rows if x["actual"]["math_false_accept_sample"] is True]
    return {
        "hidden": {"hidden_id": hidden["hidden_id"], "declaration": hidden["declaration"], "goal": hidden["goal"],
                   "slot_id": hidden["slot_id"],
                   "text_form": hidden["text_form"], "premise_names": cand.premise_names(hidden),
                   "hidden_sha256": hidden["hidden_sha256"]},
        "note": "校准对照。候选由保管方记录派生，全部不算搜索成功。",
        "rows": rows,
        "totals": _tally(rows) | {"expectations_met": sum(x["matches_expectation"] for x in rows)},
        "mathematical_false_accept": {
            "denominator_certified_invalid": len(invalid),
            "false_accepts": sum(x["actual"]["final_class"] == "accepted" for x in invalid) if invalid else None,
            "measurement_status": "measured" if invalid else "not_measured",
            "certified_true_listed_separately": [x["candidate_id"] for x in rows if x["actual"]["math_false_accept_sample"] is False],
            "uncertified_unknown": [x["candidate_id"] for x in rows if "inversion_uncertified" in x["actual"]["reason_codes"]],
            "note": "只有证书证伪的倒置陈述进入数学误收分母；缺来源、循环、错槽属于规则对照，另行计数。"
                    "这里的倒置陈述与隐藏引理的结论不同，在读取任何证据之前就因陈述不符被拒；"
                    "这个数字记录的是分类与归属，不是对接受条件的压力测试。",
        },
        "policy_controls": {
            "total": sum(x["group"] in ("hidden_source", "cycle", "wrong_slot", "other_policy") for x in rows),
            "wrongly_accepted": sum(x["group"] in ("hidden_source", "cycle", "wrong_slot", "other_policy")
                                    and x["actual"]["final_class"] == "accepted" for x in rows),
        },
    }


# ---------------------------------------------------------------------------
# 二、#49 遮蔽目标检索支持配对的追踪
# ---------------------------------------------------------------------------

def _pair_evidence(ctx: Context, pair: dict[str, Any]) -> dict[str, Any]:
    case = ctx.report["goal_directed_cases"][pair["case_index"]]
    row = next(r for r in case["supported"] if r["candidate"] == pair["candidate"])
    return corpus_row_evidence(ctx.report, pair["query_id"], pair["goal"], pair["candidate"], [pair["withheld"]], row,
                               ctx.cards[pair["goal"]]["conclusion"])


def pair_trace(ctx: Context) -> dict[str, Any]:
    pairs = ctx.bundle["corpus_supported_pairs"]
    if len(pairs) != 1:
        raise ValueError(f"expected the single supporting pair of #49, found {len(pairs)}")
    pair = pairs[0]
    hidden_record, hidden_receipt = ctx.kernel_record(pair["withheld"])
    hidden = cand.hidden_from_record(hidden_record, hidden_id=f"hidden:case{pair['case_index']}:kernel", goal=pair["goal"],
                                    recheck=hidden_receipt)
    record, receipt = ctx.kernel_record(pair["candidate"])
    evidence = _pair_evidence(ctx, pair)
    generator = "relation_evidence.corpus goal_directed_blind (#49)"
    declared = cand.candidate_from_record(record, candidate_id="pair-as-declared", origin="autonomous_search",
                                          slot=ctx.slot, recheck=receipt, generator=generator)
    direction = evidence["item"]["direction"]
    readings = [
        ("as_declared", "候选声明自己的陈述", declared),
        ("as_applied_in_trace", "按内核轨迹实际匹配到的形态", cand.as_applied_in_trace(declared, evidence["item"], "pair-as-applied-in-trace")),
        ("iff_direction", f"把 iff 按 {direction} 方向读成蕴含", cand.iff_direction(declared, direction, "pair-iff-direction")),
    ]
    rows = []
    blocked: dict[str, list[str]] = {}
    for reading, what, c in readings:
        score = ctx.score(hidden, c, evidence, receipt)
        blocked[c["candidate_id"]] = score["recheck"]["blocks_promotion"]
        rows.append({"candidate_id": c["candidate_id"], "reading": reading, "description": what,
                     "premises": [{"name": p["name"], "text": p["text"]} for p in c["premises"]],
                     "conclusion": c["conclusion"], "actual": _compact(score)})
    # 按现有输入，这条配对到不到得了 accepted：只看回执这一关。它只取决于隐藏记录、候选与回执，与补证说什么、数学上如何无关；
    # 哪一种读法在这一关就被拦住，哪一种读法就按构造到不了 accepted。
    reachable = sorted(cid for cid, blocks in blocked.items() if not blocks)
    statuses = "、".join(sorted({r["actual"]["recheck_status"] for r in rows}))
    audits = "、".join(sorted({r["actual"]["trajectory_audit"] for r in rows}))
    pinned = evidence["item"]["candidate"]["source_sha256"] is not None
    # 仅作诊断：同一输入若不设 V4 标志、并假定轨迹审计通过，正式判据会给什么。不是计分结果：
    # 这三种读法没有交轨迹审计，计分时传给判据的 trajectory_ok 是假。
    split = readings[2][2]
    counterfactual = check_full_reconstruction(
        {"premises": cand.premise_texts(hidden), "conclusion": hidden["conclusion"]},
        {"premises": cand.premise_texts(split), "conclusion": split["conclusion"]},
        cand.premise_texts(split), trajectory_ok=True, v4_trivial_bridge=False, cross_slot_unaligned=False,
    )["status"]
    return {
        "pair": pair,
        "hidden": {"hidden_id": hidden["hidden_id"], "premises": [{"name": p["name"], "text": p["text"]} for p in hidden["premises"]],
                   "conclusion": hidden["conclusion"], "text_form": hidden["text_form"]},
        "evidence": {k: evidence["item"][k] for k in ("verdict", "reason", "method", "direction", "requires_unfolding", "relation_hint", "premises")}
        | {"corpus_report_sha256": ctx.report["report_sha256"]},
        "rows": rows,
        "closes": any(r["actual"]["final_class"] == "accepted" for r in rows),
        # 「不闭合」不能读成单由数学决定：按现有输入，三种读法在回执这一关就都被拦住，不论数学上如何都到不了 accepted。
        "accepted_reachable": bool(reachable),
        "recheck_blocks_promotion": blocked,
        "accepted_unreachable_because": None if reachable else (
            "按现有输入，这条配对在本入口里按构造到不了 accepted，所以「不闭合」不是单由数学决定的。"
            "候选是带声明的可见声明，不是被隐藏的声明：它的回执是关于它自己那条声明的，绑定不到隐藏声明上，"
            f"三种读法的复核状态都是 {statuses}（各自被拦的原因码见 recheck_blocks_promotion）；"
            "后两种读法还带变体标签，本来就不能晋升。"
            f"此外三种读法的轨迹审计状态是 {audits}，补证取自 #49 语料报告的一行，"
            f"{'带' if pinned else '没有'}源码摘要固定。"),
        "diagnostic_only": {
            "iff_direction_status_if_v4_flag_were_off": counterfactual,
            "assumes_trajectory_audit_passed": True,
            "goal_closed_by_visible_material_without_hidden_lemma": True,
            "note": "该配对用可见的 iff 定理直接证明了目标，没有用到被隐藏的引理；被隐藏引理本身就是这条 iff 的 mp 方向。",
        },
    }


# ---------------------------------------------------------------------------
# 三、遮蔽正例：预置候选与自主搜索分表
# ---------------------------------------------------------------------------

def _generator_candidates(ctx: Context, hidden: dict[str, Any], receipt: dict[str, Any]) -> list[dict[str, Any]]:
    """把 k3 应用的可见部分搭成三点小图，交给未改动的 `discover_routes`，逐条收下它给出的桥接候选。

    图里的事实文本全部取自内核导出：目标的假设是已知事实，人工补证引理是唯一可见节点，k3 恒等式被拿掉。

    生成器的 `bridge_lemma` 只有一个 `premise` 字段，所以这里包出来的自由陈述恒为单前提；前提名是这里随手起的
    （两边的文本都不引用前提名、也没有没写出来的项时，评分入口对自由陈述按文本对齐，不看前提名；引用了就改按名字，
    见 `candidate.free_statement_binding`）。每条路线先交 #34 的 `audit_reasoning_trajectory` 做防泄漏审计，
    结果钉在对应的候选上，随候选一起交给评分入口：这是判据契约里 `trajectory_ok` 要的那份审计。
    """
    goal, lemma = ctx.cards[K3_GOAL], ctx.cards[SQUARE_TO_CUBE]
    nodes = [TheoremNode("visible-1", ctx.slot["slot_id"], lemma["name"], tuple(p["type"] for p in lemma["premises"]),
                         lemma["conclusion"], relation="implication")]
    anon = replay_bench.anonymize_proof_graph(
        available_facts=[p["type"] for p in goal["premises"]], goal=goal["conclusion"], nodes=nodes, seed=SEED)
    found = discover_routes(available_facts=anon["available_facts"], goal=anon["goal"], nodes=anon["nodes"],
                            max_depth=3, max_bridges=5)
    back = anon["reverse_fact_map"]
    derivable = {back.get(v["fact"], v["fact"]) for v in derive_closure(anon["available_facts"], anon["nodes"]).values()}
    out = []
    for route in found["routes"]:
        lemma_ = route.get("bridge_lemma")
        if not lemma_:
            continue
        audit = replay_bench.audit_reasoning_trajectory(route, allowed_node_ids=set(anon["allowed_node_ids"]))
        premise, conclusion = back.get(lemma_["premise"], lemma_["premise"]), back.get(lemma_["conclusion"], lemma_["conclusion"])
        # 审计读过的那部分路线（与 `audit_reasoning_trajectory` 取的字段相同），只把它的摘要记进审计记录。
        audited = {"path_node_ids": list(route.get("path_node_ids", [])), "meet_fact": route.get("meet_fact"),
                   "bridge_statement": lemma_.get("statement"), "difficulty_drop_mechanism": lemma_.get("difficulty_drop_mechanism")}
        out.append(({"premise": premise, "conclusion": conclusion, "premise_in_visible_closure": premise in derivable,
                     "generator_v4_trivial_bridge": bool(route.get("v4_trivial_bridge")),
                     "generator_v4_reason_codes": sorted(route.get("v4_reason_codes", [])),
                     "trajectory_audit_valid": bool(audit["valid"])}, audit, audited))
    out.sort(key=lambda x: (x[0]["premise"], x[0]["conclusion"]))  # 次序与 Top-k 属于 #60，这里只按文本排出稳定编号
    rows = []
    for k, (r, audit, audited) in enumerate(out):
        c = cand.free_statement(
            candidate_id=f"generator-k3:{k}", origin="autonomous_search", slot=ctx.slot, text_form="kernel_pp",
            generator=GENERATOR, premises=[("bridge_premise", r["premise"])], conclusion=r["conclusion"])
        record = cand.trajectory_audit_record(
            c, auditor=TRAJECTORY_AUDITOR, valid=bool(audit["valid"]), trajectory=audited,
            findings={"unknown_node_ids": audit["unknown_node_ids"], "leaked_terms": audit["leaked_terms"]})
        # 自由陈述没有自己的声明，取证用保管方对隐藏声明的那条补证；陈述对不上时证据不会被用到。
        score = ctx.score(hidden, c, ctx.evidence("k3-after-evidence"), receipt, trajectory_audit=record)
        rows.append({"candidate_id": c["candidate_id"], "premise_count": len(c["premises"]), **r, "actual": _compact(score)})
    return rows


def masked_positive(ctx: Context) -> dict[str, Any]:
    slot, report = ctx.slot, ctx.report
    # ---- 预置标签下的 k3 恒等式。它与校准行 hb-full 用同一组评分输入，只是候选换了编号、来源标签与生成器标签；
    #      补证是保管方一侧没有设遮蔽的那条查询，目标是 #45 的人工目标。它不是遮蔽下得到的正例。 ----
    planted = cand.candidate_from_record(ctx.record, candidate_id="planted-k3", origin="planted", slot=slot,
                                         recheck=ctx.receipt, generator="custodian_copy_of_hidden_statement")
    planted_score = ctx.score(ctx.hidden, planted, ctx.evidence("k3-after-evidence"), ctx.receipt)
    solver = ctx.bundle["items"]["int1-masked-solver"]
    # 与 hb-full 的评分输入逐项比较（现算，不是手写的结论）。
    same_as = "hb-full"
    if same_as not in ctx.inputs:
        raise ValueError("score the calibration matrix before the masked tables: planted-k3 is compared with hb-full")
    ours, theirs = ctx.inputs["planted-k3"], ctx.inputs[same_as]
    shared = {
        "candidate_id": same_as,
        **{f"same_{k}": ours[k] == theirs[k] for k in ("hidden", "evidence", "recheck")},
        "candidate_fields_that_differ": sorted(k for k in ours["candidate"] if k != "candidate_sha256"
                                               and ours["candidate"][k] != theirs["candidate"][k]),
    }
    # 这条补证是不是在遮蔽下取得的：查询的遮蔽名单里有没有被隐藏的声明。
    masked_evidence = K3 in planted_score["evidence"]["hidden"]
    planted_k3 = {
        "candidate_id": "planted-k3", "hidden_declaration": K3, "goal": K3_GOAL, "hidden_arity": len(ctx.hidden["premises"]),
        "material_origin": {
            "hidden_lemma": "real_corpus（kb/entries/lean_kits.d 的 HeathBrownAlgebraicKit，#58 公开样例）",
            "goal": "manual（#45 的 EvidenceCases.K3FromSquareTruncation，不是 #42 的真实边）",
            "premise_source": "manual（#45 的 EvidenceCases.cube_truncation_of_square）",
        },
        "actual": _compact(planted_score),
        "scoring_inputs_compared_with": shared,
        "kernel_evidence_side": "custodian",
        "kernel_evidence_query": {"id": planted_score["evidence"]["query_id"], "hidden": planted_score["evidence"]["hidden"],
                                  "obtained_under_masking": masked_evidence},
        "is_masked_positive": planted_score["final_class"] == "accepted" and masked_evidence,
        "kernel_evidence_note": "内核证据由保管方一侧提供：保管方持有 k3 恒等式，用安全可见材料核验它对目标的应用"
                                "（查询 k3-after-evidence，遮蔽名单为空）。计分路径上没有任何一步是在遮蔽下做的。"
                                "求解侧另有一条遮蔽查询（solver_side_masked_query），它读不到该陈述，结果不参与这一行的计分。",
        "solver_side_masked_query": {k: solver[k] for k in ("id", "verdict", "reason", "hidden")},
        "premise_sources": [{"name": p["name"], "status": p["source"]["status"], "source": p["source"].get("source"),
                             "source_name": p["source"].get("source_name")} for p in planted_score["premise_trace"]],
    }

    # ---- 真实语料 23 例：把隐藏引理的陈述原样预置，看正式计分路径上有没有可达的正例 ----
    data = corpus.load_candidates()
    corpus_rows = []
    for case in report["cases"]:
        i, name, goal = case["case_index"], case["hidden"], case["goal"]
        record, receipt = ctx.kernel_record(name)
        hidden = cand.hidden_from_record(record, hidden_id=f"hidden:corpus{i}:kernel", goal=goal, recheck=receipt)
        c = cand.candidate_from_record(record, candidate_id=f"planted-corpus:{i}", origin="planted", slot=slot,
                                       recheck=receipt, generator="custodian_copy_of_hidden_statement")
        evidence = corpus_row_evidence(report, f"open:{i}", goal, name, [], case["unblinded"], ctx.cards[goal]["conclusion"])
        corpus_rows.append({"candidate_id": c["candidate_id"], "case_index": i, "hidden_declaration": name, "goal": goal,
                            "actual": _compact(ctx.score(hidden, c, evidence, receipt))})

    # ---- 自主搜索 ----
    k3_record, k3_receipt = ctx.kernel_record(K3)
    k3_hidden = cand.hidden_from_record(k3_record, hidden_id="hidden:k3:kernel", goal=K3_GOAL, recheck=k3_receipt)
    retrieval = []
    for k, name in enumerate(ctx.bundle["plan"]["evidence_sets"][RETRIEVAL_SET]):
        record, receipt = ctx.kernel_record(name)
        c = cand.candidate_from_record(record, candidate_id=f"retrieval-k3:{k}", origin="autonomous_search", slot=slot,
                                       recheck=receipt, generator="relation_evidence masked target retrieval (#49 goal_directed_blind 同法)")
        retrieval.append({"candidate_id": c["candidate_id"], "declaration": name, "premise_count": len(c["premises"]),
                          "actual": _compact(ctx.score(k3_hidden, c, ctx.evidence(f"int1-retrieval:{k}"), receipt))})
    generated = _generator_candidates(ctx, k3_hidden, k3_receipt)

    pair = ctx.bundle["corpus_supported_pairs"][0]
    case = next(c for c in data["cases"] if c["case_index"] == pair["case_index"])
    blind_row = report["cases"][pair["case_index"]]["blind"]
    pair_hidden_record, pair_hidden_receipt = ctx.kernel_record(pair["withheld"])
    pair_hidden = cand.hidden_from_record(pair_hidden_record, hidden_id=f"hidden:case{pair['case_index']}:kernel:e1",
                                          goal=case["goal"], recheck=pair_hidden_receipt)
    discovery = []
    for x in case["candidates"]:
        c = cand.withheld_statement(candidate_id=x["candidate_id"], origin="autonomous_search", slot=slot, declaration=x["to"],
                                    generator="#34 discover_routes 真实语料候选（e1-candidates-be00a46.json）")
        evidence = corpus_row_evidence(report, f"blind:{pair['case_index']}", case["goal"], x["to"], [case["hidden"]],
                                       blind_row, None)
        discovery.append({"candidate_id": c["candidate_id"], "from": x["from"], "to": x["to"], "v4_blocked": x["v4_blocked"],
                          "v4_reason_codes": x["v4_reason_codes"], "actual": _compact(ctx.score(pair_hidden, c, evidence, None))})

    def table(rows: list[dict[str, Any]]) -> dict[str, Any]:
        return {"rows": rows, "totals": _tally(rows) | {
            "search_successes": sum(r["actual"]["counts_as_search_success"] for r in rows)}}

    after = report["after"]
    autonomous_rows = retrieval + generated + discovery
    out = {
        "planted_positive": {
            "note": "预置候选：候选陈述由保管方照抄隐藏引理，不是搜索找到的，不计入任何搜索成功或增益。"
                    "这里没有遮蔽下得到的正例：planted-k3 与校准行 hb-full 是同一组评分输入，补证未设遮蔽；"
                    "23 条真实边用的是解除遮蔽的诊断行，且按构造到不了 accepted。",
            "heath_brown_k3": planted_k3,
            "corpus_23_cases": table(corpus_rows) | {
                "note": "对 #42 的 23 条真实边逐条预置隐藏引理自己的陈述。保管方证据取 #49 语料报告的解遮蔽诊断行"
                        "（open:i），只在保管方一侧使用；其可用补证集合未排除依赖隐藏引理的声明。",
                "accepted_reachable": False,
                "accepted_unreachable_because": "这种证据形态按构造到不了 accepted：#49 语料报告的行没有源码摘要固定"
                                                "（evidence_source_not_pinned），也没有来源声明的依赖闭包；记录取自内核导出，"
                                                "复核回执为 same_origin。所以 0/23 是逐行原因的清点，不是可达性测量。",
            },
            # 只说“预置的那一行到达了 accepted”，不说它是遮蔽正例；后者见 masked_positive_found。
            "reachable_positive_found": planted_score["final_class"] == "accepted",
            "reachable_positive_in_corpus_23": sum(r["actual"]["final_class"] == "accepted" for r in corpus_rows),
            # 两张预置表的补证都不是在遮蔽下取得的（k3-after-evidence 的遮蔽名单为空，open:i 是解除遮蔽的诊断行）。
            "masked_positive_found": planted_k3["is_masked_positive"],
        },
        "autonomous_search": {
            "note": "自主搜索：现有检索与生成器在遮蔽下实际给出的候选，逐条经同一入口计分。没有任何一条通过。",
            "k3_masked_retrieval": table(retrieval) | {
                "accepted_reachable": False,
                "accepted_unreachable_because": "候选是已有的可见声明。要通过，它的陈述须与被隐藏引理相同，而这按 #49 的规则属于泄漏"
                                                "（hidden_statement_restated）；回执也不是关于隐藏声明的。",
                "kernel_verdicts": dict(sorted(Counter(f"{r['actual']['evidence']['verdict']}:{r['actual']['evidence']['reason']}" for r in retrieval).items()))},
            "k3_bridge_generator": table(generated) | {
                "accepted_reachable": False,
                "accepted_unreachable_because": "生成器的 bridge_lemma 只有一个 premise 字段，这里包出来的自由陈述恒为单前提；"
                                                f"被隐藏引理有 {len(k3_hidden['premises'])} 条前提，单前提陈述经正式判据只能是 "
                                                "partial_premise_match、premise_mismatch 或 conclusion_mismatch。"
                                                "所以这一行的 0 是按构造得到的，不是测量。"
                                                "自由陈述这条计分路径本身可达（与隐藏引理同陈述、带有效轨迹审计时通过），"
                                                "只由测试用合成候选走到过。",
                "max_premises_per_candidate": max((r["premise_count"] for r in generated), default=0),
                "hidden_premises": len(k3_hidden["premises"]),
                "graph": "人工搭的三点小图（目标的两条假设、补证引理一个节点、k3 恒等式被拿掉），事实文本取自内核导出；不是真实图谱回放。"},
            "case_pair_e1_candidates": table(discovery) | {
                "case_index": pair["case_index"], "accepted_reachable": False,
                "accepted_unreachable_because": "候选只给出被隐藏声明的名字，没有陈述，正式判据不调用。"},
            "case_pair_masked_retrieval": "见 pair_trace：#49 的 1 个支持配对。第一种读法是检索实际给出的候选，"
                                          "后两种是对同一候选的改写，只作诊断；三种都不计入本表合计。",
            "corpus_wide_reference": {
                "source": "research/relation_evidence/data/corpus-report.json（#49 已提交，未重新计分）",
                "corpus_report_sha256": report["report_sha256"],
                "original_candidates": data["totals"],
                "masked_original_supported": after["original_blind"]["candidate_verdicts"]["supported"],
                "masked_retrieval_pairs": after["goal_directed_blind"]["pairs"]["total"],
                "masked_retrieval_supported": after["goal_directed_blind"]["pairs"]["supported"],
                "reconstruction_successes": report["reconstruction_successes"],
            },
            "totals": _tally(autonomous_rows) | {
                "search_successes": sum(r["actual"]["counts_as_search_success"] for r in autonomous_rows)},
            # 哪几张子表按构造到得了 accepted。一张都没有时，合计的 0 是清点，不是对搜索能力的测量。
            "accepted_reachable_tables": [],
            # 产生候选的搜索轨迹的防泄漏审计：只有生成器那三条做了（#34 的 audit_reasoning_trajectory）；
            # 检索与 #34 原始候选没有可用的审计，记 not_supplied，这类候选即使陈述相同也不会通过。
            "trajectory_audits": dict(sorted(Counter(r["actual"]["trajectory_audit"] for r in autonomous_rows).items())),
            "autonomous_positive_found": any(r["actual"]["counts_as_search_success"] for r in autonomous_rows),
            "blockers": BLOCKERS,
        },
    }
    auto = out["autonomous_search"]
    auto["accepted_reachable_tables"] = [k for k in ("k3_masked_retrieval", "k3_bridge_generator", "case_pair_e1_candidates")
                                         if auto[k]["accepted_reachable"]]
    return out


# ---------------------------------------------------------------------------
# 报告
# ---------------------------------------------------------------------------

def recheck_coverage(scores: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """全部候选的固定源复核覆盖范围：各状态的条数、没执行的项，以及通过的候选里有多少建立在没执行完的回执上。"""
    views = {cid: s["recheck"] for cid, s in scores.items()}
    accepted = [cid for cid, s in scores.items() if s["final_class"] == "accepted"]
    return {
        "note": "recheck 状态为 required_checks_passed 的回执不是整体通过：必过项全过，但还有附加项没执行。"
                "状态为 passed 的回执才是每一项都执行并通过。",
        "candidates_by_recheck_status": dict(sorted(Counter(v["status"] for v in views.values()).items())),
        "unexecuted_checks_by_candidate_count": dict(sorted(Counter(
            f"{u['id']}:{u['status']}" for v in views.values() for u in v["unexecuted_checks"] or []).items())),
        "accepted": len(accepted),
        "accepted_on_recheck_with_unexecuted_checks": sum(bool(views[cid]["unexecuted_checks"]) for cid in accepted),
        "accepted_on_fully_executed_recheck": sum(views[cid]["status"] == "passed" for cid in accepted),
    }


def premise_name_reference_scan(ctx: Context) -> dict[str, Any]:
    """已提交的输入与计分结果里，有没有哪一处走到自由陈述的三条绑定规则（`candidate.free_statement_binding`）。

    现算，不是手写的结论。三条规则是：文本引用了前提名；文本里有没写出来的项（`⋯`、`_`、`by …` 等）；let 绑定碰到前提。
    证据包里每条声明的前提与结论文本有没有写到它自己的前提名、有没有没写出来的项的记号；计分的自由陈述有几条，
    其中几条的逐跳记录带着对应的发现、几条得到了对应的原因码；#58 公开样例的记录（已提交输入里唯一带 let 绑定的）
    自己有没有碰到前提的 let 绑定或没写出来的项。
    """
    referencing, omitting = [], []
    for name, card in sorted(ctx.cards.items()):
        doc = {"premises": [{"name": p["name"], "text": p["type"]} for p in card["premises"]],
               "conclusion": card["conclusion"] or "", "let_bindings": []}
        if cand.referenced_premise_names(doc):
            referencing.append(name)
        if cand.omitted_term_markers(doc):
            omitting.append(name)
    free = sorted(cid for cid, s in ctx.scores.items() if s["candidate"]["declaration"] is None)
    hop = {cid: next((h for h in ctx.scores[cid]["hop_trace"] if h["hop"] == "relation_evidence"), {}) for cid in free}
    return {
        "kernel_declarations_scanned": len(ctx.cards),
        "kernel_declarations_referencing_a_premise_name": referencing,
        "free_statements_scored": len(free),
        "free_statements_referencing_a_premise_name": [cid for cid in free if hop[cid].get("referenced_premise_names")],
        "candidates_with_reason_code": sorted(cid for cid, s in ctx.scores.items() if NAME_REFERENCE_CODE in s["reason_codes"]),
        "reason_code": NAME_REFERENCE_CODE,
        # 以下是另两条规则的同一种扫描：文本里没写出来的项，与碰到前提的 let 绑定。
        "kernel_declarations_with_an_omitted_term_marker": omitting,
        "free_statements_with_an_omitted_term_marker": [cid for cid in free if hop[cid].get("omitted_term_markers")],
        "free_statements_with_a_let_binding_conflict": [cid for cid in free if hop[cid].get("let_binding_conflicts")],
        "free_statements_carrying_let_bindings": [cid for cid in free if ctx.inputs[cid]["candidate"]["let_bindings"]],
        "public_sample_record": {"let_bindings": len(ctx.hidden["let_bindings"]),
                                 "let_binding_conflicts": cand.let_binding_conflicts(ctx.hidden),
                                 "omitted_term_markers": cand.omitted_term_markers(ctx.hidden)},
        "candidates_with_related_reason_codes": {
            code: sorted(cid for cid, s in ctx.scores.items() if code in s["reason_codes"])
            for code in (OMITTED_TERM_CODE, LET_BINDING_CODE)},
    }


def build(bundle: dict[str, Any], *, atlas_mismatch_sha256: str | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """返回 `(报告, 逐候选完整计分结果)`。两者都不含运行环境信息。"""
    report, scores, _inputs = build_with_inputs(bundle, atlas_mismatch_sha256=atlas_mismatch_sha256)
    return report, scores


def build_with_inputs(bundle: dict[str, Any], *, atlas_mismatch_sha256: str | None = None,
                      ) -> tuple[dict[str, Any], dict[str, Any], dict[str, dict[str, Any]]]:
    """同 `build`，另外返回逐候选的评分输入（隐藏记录、候选、补证条目、回执、证书），供单条重放。

    `atlas_mismatch_sha256`：命令行本次用 pm-atlas 重新索引得到、且与记录**不一致**的摘要。只用来收紧
    （回执为 failed，候选不晋升）；一致的结果不进报告，否则同一份输入在有无 pm-atlas 的环境里会得到两份不同的报告。
    """
    ctx = Context(bundle, atlas_mismatch_sha256)
    matrix = heath_brown_matrix(ctx)
    trace = pair_trace(ctx)
    masked = masked_positive(ctx)
    by_id = {r["candidate_id"]: r for r in matrix["rows"]}

    def is_(cid: str, final: str) -> bool:
        return by_id[cid]["actual"]["final_class"] == final and by_id[cid]["matches_expectation"]

    def names_missing(cid: str, name: str) -> bool:
        return is_(cid, "rejected") and name in [m["name"] for m in by_id[cid]["actual"]["missing_items"]]

    not_accepted = [r for r in matrix["rows"] if r["group"] in ("hidden_source", "cycle", "wrong_slot")]
    recheck_rows = [r for r in matrix["rows"] if r["group"] == "recheck"]
    checks = {
        "full_a_plus_b_accepted": is_("hb-full", "accepted"),
        "candidate_without_a_rejected_and_named": names_missing("hb-omit-a", A),
        "candidate_without_b_rejected_and_named": names_missing("hb-omit-b", B),
        "source_of_a_removed_rejected_and_named": names_missing("hb-source-a-removed", A),
        "source_of_b_removed_rejected_and_named": names_missing("hb-source-b-removed", B),
        "inverted_classified_by_certificate": (
            is_("hb-inverted-a", "rejected") and is_("hb-inverted-b", "rejected") and is_("hb-inverted-a-no-certificate", "unknown")
            and matrix["mathematical_false_accept"]["false_accepts"] == 0),
        "hidden_source_cycle_wrong_slot_not_accepted": all(
            r["actual"]["final_class"] in ("rejected", "unknown") and r["matches_expectation"] for r in not_accepted),
        "missing_recheck_not_promoted": all(
            r["actual"]["final_class"] == "unknown" and r["matches_expectation"] for r in recheck_rows),
        "all_calibration_expectations_met": matrix["totals"]["expectations_met"] == matrix["totals"]["total"],
        "pair_49_traced": len(trace["rows"]) == 3,
        # 预置标签下的同一条陈述照样通过（计分路径不因来源标签而变），且不算搜索成功。这不是遮蔽正例。
        "planted_copy_of_hidden_statement_reaches_accepted": masked["planted_positive"]["reachable_positive_found"],
        "planted_never_counts_as_search_success": not any(
            s["counts_as_search_success"] for s in ctx.scores.values() if s["candidate_id"].startswith("planted")),
        # 回执里只要有没执行的项，结果里的 recheck 状态就不得是不带限定的 passed。
        "recheck_with_unexecuted_checks_never_reported_as_passed": not any(
            s["recheck"]["status"] == "passed" and s["recheck"]["unexecuted_checks"] for s in ctx.scores.values()),
    }
    coverage = recheck_coverage(ctx.scores)
    findings = {
        "pair_49_closes": trace["closes"],
        "autonomous_search_positive_found": masked["autonomous_search"]["autonomous_positive_found"],
        "corpus_23_planted_reachable": masked["planted_positive"]["reachable_positive_in_corpus_23"],
        # 遮蔽下得到的正例：预置表里补证在遮蔽下取得且通过的，或自主搜索找到的。
        "real_masked_positive_found": (masked["planted_positive"]["masked_positive_found"]
                                       or masked["autonomous_search"]["autonomous_positive_found"]),
    }
    # 校准自检全过不等于 issue 的验收全过。未过项单列，命令行每次运行都会打印。
    unmet = []
    if not trace["closes"]:
        unreachable = "" if trace["accepted_reachable"] else (
            "这个结果不是单由数学决定的：按现有输入，三种读法在本入口里按构造都到不了 accepted"
            "（候选是带声明的可见声明，拿不到绑定在隐藏声明上的回执）。验收项里这一条的 met 只表示追踪并报告了，不表示闭合。")
        unmet.append({"code": "pair_49_does_not_close",
                      "summary": "#49 遮蔽目标检索的 1 个支持配对经正式计分不闭合（三种读法都未通过）。" + unreachable})
    auto = masked["autonomous_search"]
    if not findings["real_masked_positive_found"]:
        unmet.append({"code": "no_real_masked_positive",
                      "summary": "没有可重放的真实遮蔽正例，issue 的这一项未满足。预置行 planted-k3 与校准行 hb-full 是同一组评分输入"
                                 "（只换了候选编号、来源标签与生成器标签），补证是保管方一侧未设遮蔽的查询，不是遮蔽下得到的；"
                                 "自主搜索也没有找到。阻塞已记录，没有拿未遮蔽的结果充当遮蔽正例。"})
    if not findings["autonomous_search_positive_found"]:
        reach = "三张子表都按构造到不了 accepted，这个 0 是清点，不是测量" if not auto["accepted_reachable_tables"] else \
            f"按构造到得了 accepted 的子表：{auto['accepted_reachable_tables']}"
        unmet.append({"code": "no_autonomous_masked_positive",
                      "summary": f"自主搜索没有遮蔽正例：{auto['totals']['total']} 个候选 0 条通过（{reach}），记为阻塞。"})
    unmet.append({"code": "planted_positive_not_pure_real_corpus",
                  "summary": "预置行 planted-k3 的目标与 h_trunc 的来源是 #45 的人工用例，只有隐藏引理来自真实语料；"
                             f"#42 的 23 条真实边预置后 {findings['corpus_23_planted_reachable']} 条到达 accepted，"
                             "且这 23 行用的是解除遮蔽的诊断行，按构造到不了 accepted。"})
    unmet.append({"code": "depends_on_unmerged_pr58",
                  "summary": "固定源记录取自未合入的 PR #58 的公开样例；#58 的 recheck_from_source 未接入，须以合入版本重新验收。"})

    if coverage["unexecuted_checks_by_candidate_count"]:
        listed = "、".join(f"{u['id']}（{u['status']}）" for u in ctx.receipt["unexecuted_checks"]) or "见 source_recheck_coverage"
        unmet.append({"code": "fixed_source_recheck_not_fully_executed",
                      # 说的是报告里的这份回执，不是某一次运行：运行时另外执行了哪一项，由命令行的输出说明。
                      "summary": f"报告里的固定源复核回执状态是 {ctx.receipt['status']}，不是整体通过：这份回执未执行 {listed}。"
                                 f"{coverage['accepted']} 条 accepted 里有 {coverage['accepted_on_recheck_with_unexecuted_checks']} 条"
                                 "建立在这样的回执上。某次运行是否另外执行了其中一项，见该次运行输出的 fixed_source_recheck。"})

    def status(*keys: str) -> str:
        return "met" if all(checks[k] for k in keys) else "not_met"

    issue_acceptance = [
        {"item": "完整 A+B 能通过；分别去掉 A、B 且无替代来源，保留同一结论，正式计分拒绝并指出缺项",
         "status": status("full_a_plus_b_accepted", "candidate_without_a_rejected_and_named", "candidate_without_b_rejected_and_named",
                          "source_of_a_removed_rejected_and_named", "source_of_b_removed_rejected_and_named")},
        {"item": "倒置题按独立证书分类；隐藏来源、循环和错槽分别拒绝或标未知；缺固定源复核不得晋升",
         "status": status("inverted_classified_by_certificate", "hidden_source_cycle_wrong_slot_not_accepted",
                          "missing_recheck_not_promoted")},
        {"item": "追踪 #49 遮蔽目标检索的 1 个支持配对，报告是否闭合",
         "status": status("pair_49_traced"),
         "finding": "闭合" if trace["closes"] else "不闭合" if trace["accepted_reachable"] else
                    "不闭合；按现有输入在本入口里按构造也到不了 accepted（见 pair_trace.accepted_unreachable_because），"
                    "这里的 met 只表示追踪并报告了"},
        {"item": "另给一条可重放的真实遮蔽正例经同一评分入口，预置阳性与自主搜索分表；未找到则记录阻塞",
         "status": "met" if findings["real_masked_positive_found"] else "not_met",
         "finding": "找到了遮蔽下得到的正例" if findings["real_masked_positive_found"] else
                    "没有找到真实遮蔽正例，阻塞已记录。预置行 planted-k3 到达 accepted，但它与校准行 hb-full 是同一组评分输入、"
                    "补证未设遮蔽、目标是人工用例，不算遮蔽正例；#42 的 23 条真实边预置后 0 条通过；"
                    f"自主搜索 {auto['totals']['total']} 个候选 0 条通过。预置与自主搜索已分表，没有拿未遮蔽的结果充当遮蔽正例"},
    ]
    scores = {"schema": "pm725.multi-premise.int1-scores/v1", "bundle_sha256": bundle["bundle_sha256"],
              "scores": dict(sorted(ctx.scores.items()))}
    scores = seal(scores, "scores_sha256")
    name_scan = premise_name_reference_scan(ctx)
    # 取自 #49 语料报告的补证行：kernel_checked / recompiled 是 corpus_row_evidence 写死的，不是从报告行读出来的。
    presumed = sorted(cid for cid, s in ctx.scores.items()
                      if s["evidence"] and s["evidence"].get("provider") == "relation_evidence_corpus_report"
                      and s["evidence"]["kernel_verified"])
    body = {
        "schema": REPORT_SCHEMA,
        "issue": 59,
        "scoring_entry": "research.multi_premise.scoring.score_candidate",
        "formal_criterion": "research.amplifier.reconstruction.check_full_reconstruction",
        "inputs": {
            "semantic_record": {"origin": ctx.record["origin"], "record_sha256": ctx.record["record_sha256"],
                                "upstream_sha256": ctx.record["upstream_sha256"], "provenance": fixture_provenance()},
            # 状态与覆盖范围原样取自回执：`required_checks_passed` 不是整体通过，没执行的项逐条列出。
            "source_recheck": {"status": ctx.receipt["status"], "receipt_sha256": ctx.receipt["receipt_sha256"],
                               "checks": [{"id": c["id"], "status": c["status"]} for c in ctx.receipt["checks"]],
                               "executed_checks": ctx.receipt["executed_checks"],
                               "unexecuted_checks": ctx.receipt["unexecuted_checks"],
                               "not_applicable_checks": ctx.receipt["not_applicable_checks"],
                               "atlas_entries_binding": ctx.receipt["atlas_entries_binding"]["status"],
                               "upstream_recheck_from_source": ctx.receipt["upstream_recheck_from_source"]["status"]},
            "kernel_evidence": {k: bundle[k] for k in ("bundle_sha256", "request_sha256", "result_sha256", "replay_sha256",
                                                       "relation_evidence_producer_sha256", "counts")}
            | {"slot": bundle["slot"]},
            "corpus_report_sha256": ctx.report["report_sha256"],
            "e1_candidates_sha256": ctx.report["candidates_sha256"],
        },
        "calibration": matrix,
        "pair_trace": trace,
        "masked_positive": masked,
        "source_recheck_coverage": coverage,
        "premise_name_reference_scan": name_scan,
        "calibration_checks": checks,
        "calibration_checks_met": all(checks.values()),
        "issue_acceptance": issue_acceptance,
        "unmet_items": unmet,
        "findings": findings,
        "scores_sha256": scores["scores_sha256"],
        "candidates_scored": len(ctx.scores),
        "limits": [
            "全部结果只说明计分路径的行为，不是盲测成绩，也不构成任何真实增益或已证定理的结论。",
            "accepted 仅出现在保管方由隐藏记录派生的候选上（校准对照与预置行）；自主搜索给出的候选没有一条通过，"
            "且自主搜索的三张子表都按构造到不了 accepted。",
            "没有遮蔽下得到的正例。预置行 planted-k3 与校准行 hb-full 是同一组评分输入，补证是保管方一侧未设遮蔽的查询，"
            "目标与 h_trunc 的来源是 #45 的人工用例；#42 的 23 条真实边逐条预置后没有一条到达 accepted。",
            "自由陈述与隐藏记录怎么比，取决于文本里有没有写到前提名。隐藏记录与候选的前提名都不作为完整的标识符记号出现在"
            "任何一边的前提或结论文本里时（let 绑定代入前后都查），按代入 let 后严格归一化的前提文本对齐，前提名与顺序不参与。"
            "只要有一个前提名被写到（依赖型假设，如 h3 : P h1，或结论 Q h1），按文本比较就不成立（名字在前提之间对调后文本不变，"
            "陈述已是另一条），改按名字：候选的（前提名，文本）必须与隐藏记录逐对相同，带名字的陈述摘要也必须相同，"
            f"否则记 unknown（{NAME_REFERENCE_CODE}），不拒绝，也不晋升。记号的边界：h1 不算出现在 h10、h1'、foo.h1 里，"
            "h1.symm、h1.1 算；哪些字符算标识符字符照抄 Lean 4，不用 Python 正则的字母数字类（它把 ᶜ、²、λ 也算进去），"
            "所以 h1ᶜ、h1²、λh1 也算写到 h1；"
            "不是普通标识符的前提名一律算被写到。有意多报的几处：绑定变量恰好与某个前提名同名、h1!、h1?、(f x).h1 都算。",
            "上面这条规则只看得见写出来的前提名，另有两种情形自由陈述一律记 unknown，名字逐对相同也不行。"
            "一是任何一边的文本里有没写出来的项：Lean 打印器省掉的 ⋯（内核文本用缺省选项打印，不是单个名字的证明项都印成 ⋯，"
            "h3 : P h1.symm 印出来是 h3 : P ⋯），以及 …、..、待填的 _ 与 ?m、策略块 by …、‹A›、sorry。"
            "那一项可以指向某条前提而不出现它的名字，文本没有把陈述写全"
            f"（{OMITTED_TERM_CODE}）。二是 let 绑定碰到前提：自由陈述自己带 let 绑定，或隐藏记录的 let 绑定名与某个前提名相同、"
            "出现在前提文本里，或代入用的整词边界与 Lean 的记号边界不一致。let 绑定只管结论，而代入是对前提文本也做的整词替换，"
            f"候选交来的 let 可以把前提里的名字改写掉（{LET_BINDING_CODE}）。"
            "仍然看不见的：打印器不留任何记号的隐式参数与实例参数（{h : a = b}、[inst : Fact p]）也可以指向某条前提，"
            "从文本里看不出来，没有处理；这样的两条不同陈述印出来的文本相同，仍会被当成同一条。",
            f"上面三条规则没有任何已提交的候选走到：证据包里 {name_scan['kernel_declarations_scanned']} 条声明中"
            f"有 {len(name_scan['kernel_declarations_referencing_a_premise_name'])} 条的前提或结论写到自己的前提名、"
            f"有 {len(name_scan['kernel_declarations_with_an_omitted_term_marker'])} 条带没写出来的项的记号，"
            f"计分的 {name_scan['free_statements_scored']} 条自由陈述里有 {len(name_scan['free_statements_referencing_a_premise_name'])} 条"
            f"写到前提名、{len(name_scan['free_statements_with_an_omitted_term_marker'])} 条带那些记号、"
            f"{len(name_scan['free_statements_with_a_let_binding_conflict'])} 条碰到 let 绑定的规则"
            f"（带 let 绑定的自由陈述 {len(name_scan['free_statements_carrying_let_bindings'])} 条）；"
            f"#58 公开样例的记录有 {name_scan['public_sample_record']['let_bindings']} 个 let 绑定，"
            f"其中碰到前提的 {len(name_scan['public_sample_record']['let_binding_conflicts'])} 个。"
            "这三条规则只由测试里的合成陈述覆盖。按文本比较的其余缺口没有变：绑定变量换了名字、被写到的前提整体换名、"
            "或逻辑等价但写法不同的同一条陈述仍然对不上（拒绝或未知）。这是本评分入口的限制，不是搜索一侧的外部阻塞。",
            "#49 的支持配对「不闭合」不是单由数学决定的：按现有输入，三种读法在本入口里按构造都到不了 accepted"
            "（见 pair_trace.accepted_unreachable_because）。" if not trace["accepted_reachable"] else
            "#49 的支持配对按现有输入到得了 accepted 的读法见 pair_trace.recheck_blocks_promotion。",
            "取自 #49 语料报告的补证行，kernel_checked 与 recompiled 两个标志是本包的 evidence.corpus_row_evidence 对每条 supported 行"
            f"写死的 true，#49 的报告行里没有这两个字段。{len(presumed)} 条计分因此显示 kernel_verified: true"
            f"（{'、'.join(presumed) or '无'}）。这是按 #49 管线的语义推定的，不是读出来的实测；"
            "这些行没有源码摘要固定，到不了 accepted。",
            "传给正式判据的 trajectory_ok 是产生候选的搜索轨迹的防泄漏审计，由评测程序交进来：只有生成器那三条候选做了"
            "（#34 的 audit_reasoning_trajectory，只查节点编号与泄漏词表）；校准对照与预置行不是搜索产生的，记 not_applicable。"
            "补证条目自己的推导校验（evidence_derivation）出自同一条补证，只是结构自检，不是独立核验。",
            "V4 取的是保守代理量：除“一步直接应用 + 显式蕴含”外一律不放行；没有对预置候选运行 #34 的 V4 审计。",
            "隐藏记录、补证条目、复核回执与对照证书是保管方提供的受信输入，评分入口只核对自摘要与相互绑定，不重做核验。",
            "记录取自内核导出时，复核回执的内核三项与记录同源（same_origin），不构成独立核对；这类回执仍可支持晋升。"
            "所以「缺固定源复核不晋升」只对 #58 公开样例的记录有实质含义：取自内核导出的记录，陈述没有被独立复核过，"
            "回执却照样可以支持晋升。生成器的自由陈述（唯一接了轨迹审计的自主搜索路径）用的就是这样一份回执。",
            "关系标签 explicit_implication 来自 #58 的静态抽取，尚无独立复核人签字。",
            "固定源记录取自未合入的 PR #58 的公开样例；#58 的 recheck_from_source 未接入。",
            "固定源复核回执的状态 required_checks_passed 只覆盖七条必过项。报告里的回执不执行 atlas_entries_binding"
            "（要用 pm-atlas 重新索引，结果随运行环境而定，由命令行逐次执行，结果只在该次运行的输出里），"
            "upstream_recheck_from_source 在 dev 上不可用；accepted 都建立在这样的回执上。",
        ],
    }
    return seal(body, "report_sha256"), scores, dict(sorted(ctx.inputs.items()))


def digest_of(report: dict[str, Any]) -> str:
    return digest({k: v for k, v in report.items() if k != "report_sha256"})
