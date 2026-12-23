"""第 5 跳：统一评分入口 `score_candidate`。

校准对照、#49 支持配对的追踪、预置阳性与自主搜索的候选都走这一个函数。它不自己判定重建，
而是把**完整的**前提列表交给未改动的 `research.amplifier.reconstruction.check_full_reconstruction`
（正式 E1 判据），再结合补证结果、固定源复核与对照证书给出三分类：

- `accepted`：正式判据为 `full_reconstruction`，且每条前提都有内核核验过的来源、来源不依赖被隐藏声明、
  固定源复核通过并与候选绑定；
- `rejected`：有确定的不成立理由（陈述不符、点名缺来源、来源违规、推导无效、陈述已被证伪）；
- `unknown`：证据不足以下任何结论，并用原因码指出缺口在哪。

传给正式判据的三个布尔量的取法（理由见 docs/INT1_MULTI_PREMISE_E1.md）：

- `trajectory_ok`：补证结果为 `supported`、两次内核核验俱在，且由它导出的推导能通过 #34 的
  `verify_derivation`；出现隐藏依赖、目标自证等规则冲突，或根本没有完成的推导时为假。
- `cross_slot_unaligned`：候选槽位与隐藏记录槽位不同，或补证报告 `slot_mismatch` /
  `source_version_mismatch`。
- `v4_trivial_bridge`：按 `ir.py` 的 fail-closed 口径，只有「补证是一步直接应用
  （`one_step_application`）且候选关系为显式蕴含」才为假；iff 方向、定义展开、等式改写、
  关系未知一律为真。
"""

from __future__ import annotations

from typing import Any

from research.amplifier.derivation_check import verify_derivation
from research.amplifier.ir import normalize_statement_strict
from research.amplifier.reconstruction import check_full_reconstruction
from research.relation_evidence.amplifier_check import to_derivation

from .candidate import assert_same_premises, premise_names, premise_texts, validate_candidate, validate_hidden
from .common import SCORE_SCHEMA, ContractError, HopError, digest, seal
from .evidence import (
    CYCLE_REASONS, FACT_SOURCES, INCONCLUSIVE_REASONS, LEAK_REASONS, SLOT_REASONS, extra_trace_paths, kernel_verified,
    premise_sources, validate_evidence,
)
from .recheck import validate_receipt

FINAL_CLASSES = ("accepted", "rejected", "unknown")
STATEMENT_MISMATCH = ("conclusion_mismatch", "premise_mismatch", "partial_premise_match")
# 这些变体改动了陈述本身，或只是诊断用的改写，不能凭它们晋升。
NON_PROMOTABLE_VARIANTS = ("omit_premise", "converse", "slot_override", "as_applied_in_trace")
_OPEN_KIND = {"premise_unproved": "source_absent", "refuted_by_context": "source_refuted"}


def _flags(hidden: dict[str, Any], candidate: dict[str, Any], item: dict[str, Any] | None) -> tuple[dict[str, bool], dict[str, Any]]:
    """由补证结果推出传给正式判据的三个布尔量，并记下各自的依据。"""
    basis: dict[str, Any] = {}
    cross = candidate["slot_id"] != hidden["slot_id"]
    basis["cross_slot_unaligned"] = "candidate_slot_differs_from_hidden" if cross else "same_slot"
    if item is not None and item["reason"] in SLOT_REASONS:
        cross, basis["cross_slot_unaligned"] = True, f"relation_evidence:{item['reason']}"

    if item is None:
        trajectory, basis["trajectory_ok"] = False, "no_evidence"
    elif item["verdict"] == "conflict" and item["reason"] in LEAK_REASONS + CYCLE_REASONS:
        trajectory, basis["trajectory_ok"] = False, f"relation_evidence:{item['reason']}"
    elif not kernel_verified(item):
        trajectory, basis["trajectory_ok"] = False, f"no_kernel_verified_derivation:{item['verdict']}:{item['reason']}"
    else:
        derivation = to_derivation(item) if item.get("conclusion") else None
        if derivation is None:
            trajectory, basis["trajectory_ok"] = False, "derivation_not_representable"
        else:
            checked = verify_derivation(derivation["derivation"], goal=derivation["goal"],
                                        available_facts=derivation["facts"], nodes=derivation["nodes"])
            trajectory = bool(checked["ok"])
            basis["trajectory_ok"] = "verify_derivation_ok" if trajectory else "verify_derivation_failed"

    hint = item.get("relation_hint") if item is not None and item["verdict"] == "supported" else None
    released = hint == "one_step_application" and candidate["relation"] == "explicit_implication"
    basis["v4_trivial_bridge"] = {"relation_hint": hint, "candidate_relation": candidate["relation"],
                                  "rule": "fail_closed_unless_one_step_application_of_explicit_implication"}
    return {"trajectory_ok": trajectory, "v4_trivial_bridge": not released, "cross_slot_unaligned": cross}, basis


def _evidence_binding(hidden: dict[str, Any], candidate: dict[str, Any], item: dict[str, Any]) -> tuple[bool, str]:
    """证据必须是关于这条候选的：声明名、槽位、（有固定时）源码摘要都要对上。"""
    expected = candidate["declaration"] or hidden["declaration"]
    if item["candidate"]["name"] != expected:
        return False, f"evidence is about {item['candidate']['name']}, not {expected}"
    if item["candidate"]["slot_id"] != candidate["slot_id"]:
        return False, f"evidence slot {item['candidate']['slot_id']} differs from candidate slot {candidate['slot_id']}"
    pinned, source = item["candidate"].get("source_sha256"), candidate["source"]
    if pinned and source and pinned != source["file_sha256"]:
        return False, "evidence was checked against a different source digest"
    return True, "declaration, slot and source digest agree"


def _recheck_gate(hidden: dict[str, Any], candidate: dict[str, Any], recheck: dict[str, Any] | None) -> tuple[str, str | None]:
    """固定源复核是否足以支持晋升。返回 `(状态, 原因码)`；原因码为 None 表示可以晋升。"""
    owner = candidate if candidate["declaration"] is not None else hidden
    expected = owner["receipts"]
    if recheck is None or expected["source_recheck_sha256"] is None:
        return "missing", "fixed_source_recheck_missing"
    validate_receipt(recheck)
    if (
        recheck["receipt_sha256"] != expected["source_recheck_sha256"]
        or recheck["record_sha256"] != expected["semantic_record_sha256"]
        or recheck["declaration"] != owner["declaration"] or recheck["slot_id"] != owner["slot_id"]
    ):
        return "unbound", "fixed_source_recheck_unbound"
    if recheck["status"] != "passed":
        return recheck["status"], f"fixed_source_recheck_{recheck['status']}"
    if candidate["source"] is not None and recheck["digests"]["source_file_sha256"] != candidate["source"]["file_sha256"]:
        return "unbound", "fixed_source_recheck_unbound"
    variant = (candidate["variant"] or {}).get("operator")
    if variant in NON_PROMOTABLE_VARIANTS:
        return "passed", "candidate_variant_not_fixed_source"
    if variant is None and candidate["declaration"] is not None and premise_names(candidate) != recheck["premise_names"]:
        return "passed", "candidate_premises_differ_from_fixed_source"
    return "passed", None


def _certificate(candidate: dict[str, Any], certificate: dict[str, Any] | None) -> dict[str, Any] | None:
    """倒置变体的证书类别。证书按（声明，被对调的前提）对应，类别来自 `LeanSlot.certify` 的内核检查。"""
    variant = candidate["variant"] or {}
    if variant.get("operator") != "converse":
        if certificate is not None:
            raise ContractError("a control certificate was supplied for a candidate that is not a converse variant")
        return None
    if certificate is None:
        return {"class": "uncertified", "reason": "no_certificate_supplied", "id": None, "certificate": None,
                "mutated_statement_sha256": None}
    bound = (
        certificate["operator"] == "converse" and certificate["source_declaration"] == candidate["declaration"]
        and certificate["changed_premise"] == variant["premise"]
    )
    if not bound:
        raise ContractError("the control certificate is about a different variant")
    if certificate["class"] not in ("certified_invalid", "certified_true", "uncertified"):
        raise ContractError(f"unknown certificate class {certificate['class']!r}")
    return {"class": certificate["class"], "reason": certificate.get("uncertified_reason"), "id": certificate["id"],
            "certificate": certificate.get("certificate"), "mutated_statement_sha256": certificate["mutated_statement_sha256"]}


def score_candidate(
    hidden: dict[str, Any], candidate: dict[str, Any], evidence: dict[str, Any] | None = None,
    recheck: dict[str, Any] | None = None, *, certificate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """对一条候选计分。输入畸形时抛 `ContractError`；管线丢前提时抛 `HopError`。

    - `hidden`：保管方的隐藏记录（`candidate.hidden_from_record`）。
    - `candidate`：候选记录（`pm725.multi-premise.candidate/v1`）。
    - `evidence`：`evidence.evidence_item` / `corpus_row_evidence` 给出的补证条目，可为 None。
    - `recheck`：`recheck.recheck_fixed_source` 的回执，可为 None。
    - `certificate`：倒置变体的对照证书（证据包 `certificates` 中的一项），其余候选不得提供。
    """
    hidden, candidate = validate_hidden(hidden), validate_candidate(candidate)
    item = validate_evidence(evidence)["item"] if evidence is not None else None
    cert = _certificate(candidate, certificate)
    codes: list[str] = []
    missing: list[dict[str, Any]] = []
    recheck_status, recheck_code = _recheck_gate(hidden, candidate, recheck)
    hop_trace: list[dict[str, Any]] = [
        {"hop": "fixed_source_record", "premise_names": recheck["premise_names"] if recheck is not None else None},
        {"hop": "candidate", "premise_names": None if candidate["statement_withheld"] else premise_names(candidate)},
    ]

    def finish(final_class: str, reconstruction: dict[str, Any] | None, premise_trace: list[dict[str, Any]],
               evidence_view: dict[str, Any] | None) -> dict[str, Any]:
        final, false_accept_sample = final_class, None
        if cert is not None:
            # 倒置对照按证书分类：已证伪的进数学误收分母；可证的单列；没有证书的不下结论。
            if cert["class"] == "certified_invalid":
                codes.append("inversion_certified_invalid")
                false_accept_sample = True
            elif cert["class"] == "certified_true":
                codes.append("inversion_certified_true_not_equivalent")
                false_accept_sample = False
            else:
                codes.insert(0, "inversion_uncertified")
                final = "unknown"
        # 结论为未知时，若固定源复核本身也不成立，一并写出，免得只看到排在前面的那个缺口。
        if final == "unknown" and recheck_code and recheck_code.startswith("fixed_source_recheck_") and recheck_code not in codes:
            codes.append(recheck_code)
        body = {
            "schema": SCORE_SCHEMA,
            "candidate_id": candidate["candidate_id"],
            "hidden_id": hidden["hidden_id"],
            "final_class": final,
            "reason_codes": codes,
            "missing_items": missing,
            "reconstruction": reconstruction,
            "premise_trace": premise_trace,
            "evidence": evidence_view,
            "recheck": {"present": recheck is not None, "status": recheck_status, "blocks_promotion": recheck_code},
            "control_certificate": cert,
            "math_false_accept_sample": false_accept_sample,
            # 只有搜索自己给出、事先未见答案的候选通过，才算搜索成功；预置与校准对照永远不算。
            "counts_as_search_success": final == "accepted" and candidate["origin"] == "autonomous_search",
            "hop_trace": hop_trace,
            "receipts": {
                "candidate_sha256": candidate["candidate_sha256"], "hidden_sha256": hidden["hidden_sha256"],
                "semantic_record_sha256": candidate["receipts"]["semantic_record_sha256"],
                "source_recheck_sha256": recheck["receipt_sha256"] if recheck is not None else None,
                "evidence_sha256": evidence["evidence_sha256"] if evidence is not None else None,
                "evidence_request_sha256": evidence["digests"].get("request_sha256") if evidence is not None else None,
                "evidence_result_sha256": evidence["digests"].get("result_sha256") if evidence is not None else None,
                "evidence_dependencies_sha256": evidence["digests"].get("dependencies_sha256") if evidence is not None else None,
                "reconstruction_sha256": digest(reconstruction) if reconstruction is not None else None,
            },
        }
        return seal(body, "score_sha256")

    # 候选没有给出陈述（只写了被遮蔽声明的名字）：没有可比较的东西，正式判据不调用。
    if candidate["statement_withheld"]:
        codes.append("candidate_statement_withheld")
        view = None if item is None else {"query_id": item["id"], "verdict": item["verdict"], "reason": item["reason"]}
        return finish("unknown", None, [], view)
    if candidate["text_form"] != hidden["text_form"]:
        codes.append("text_form_mismatch")
        return finish("unknown", None, [], None)

    names = premise_names(candidate)
    bound, binding_detail = (False, "no evidence") if item is None else _evidence_binding(hidden, candidate, item)
    usable = item if bound else None
    sources = premise_sources(names, usable)
    assert_same_premises("candidate -> relation_evidence", names, [s["name"] for s in sources])
    hop_trace.append({"hop": "relation_evidence", "premise_names": [s["name"] for s in sources],
                      "statuses": [s["status"] for s in sources]})

    # 只有带事实来源的前提才进入“可见材料可推出”的集合；文本一律取候选记录自己的形态。
    hidden_texts, candidate_texts = premise_texts(hidden), premise_texts(candidate)
    if hidden_texts != [p["text"] for p in hidden["premises"]] or candidate_texts != [p["text"] for p in candidate["premises"]]:
        raise HopError("the full premise list did not reach the formal criterion")
    derivable = [p["text"] for p, s in zip(candidate["premises"], sources)
                 if s["status"] == "discharged" and s["source"] in FACT_SOURCES]
    flags, basis = _flags(hidden, candidate, usable)
    hop_trace.append({"hop": "reconstruction_input", "hidden_premises": len(hidden_texts),
                      "candidate_premises": len(candidate_texts), "derivable_premises": len(derivable)})
    raw = check_full_reconstruction(
        {"premises": hidden_texts, "conclusion": hidden["conclusion"]},
        {"premises": candidate_texts, "conclusion": candidate["conclusion"]},
        derivable, **flags,
    )
    hop_trace.append({"hop": "reconstruction_result", "hidden_arity": raw["hidden_arity"], "candidate_arity": raw["candidate_arity"]})
    reconstruction = {"criterion": "research.amplifier.reconstruction.check_full_reconstruction", **raw,
                      "flags": flags, "flag_basis": basis}
    in_hidden = {normalize_statement_strict(t) for t in hidden_texts}
    premise_trace = [
        {"index": p["index"], "name": p["name"], "text": p["text"],
         "in_hidden": normalize_statement_strict(p["text"]) in in_hidden, "source": s}
        for p, s in zip(candidate["premises"], sources)
    ]
    evidence_view = None if item is None else {
        "query_id": item["id"], "provider": evidence["provider"], "verdict": item["verdict"], "reason": item["reason"],
        "conflict_kind": item["conflict_kind"], "detail": item["detail"], "bound": bound, "binding_detail": binding_detail,
        "side": "custodian" if item["candidate"]["name"] == hidden["declaration"] and hidden["declaration"] not in item["hidden"] else "solver",
        "hidden": item["hidden"], "relation_hint": item.get("relation_hint"), "direction": item.get("direction"),
        "kernel_verified": kernel_verified(item), "extra_trace_paths": extra_trace_paths(names, usable),
    }

    def done(final_class: str) -> dict[str, Any]:
        return finish(final_class, reconstruction, premise_trace, evidence_view)

    status = raw["status"]
    # 文本严格相同的两条前提会被判据的集合比较合并，此时无法保证逐条核对。
    if raw["hidden_arity"] != len(hidden_texts) or raw["candidate_arity"] != len(candidate_texts):
        codes.append("premise_text_collision")
        return done("unknown")
    if status == "degenerate_hidden_lemma":
        codes.append("hidden_degenerate")
        return done("unknown")
    slot_conflict = flags["cross_slot_unaligned"]
    if status in STATEMENT_MISMATCH:
        codes.append(f"e1_{status}")
        if slot_conflict:
            codes.append("policy_slot_mismatch")
        if status != "conclusion_mismatch":  # 结论都不同时是另一条陈述，逐条列缺项没有意义
            by_text = {normalize_statement_strict(p["text"]): p for p in hidden["premises"]}
            for text in raw["unmatched_hidden_premises"]:
                p = by_text[normalize_statement_strict(text)]
                missing.append({"name": p["name"], "text": p["text"], "kind": "omitted_by_candidate", "detail": None})
        return done("rejected")

    # 以下：候选陈述与隐藏引理逐条相同，看来源与推导。
    if slot_conflict:
        codes.extend(["policy_slot_mismatch", f"e1_{status}"])
        return done("rejected")
    if item is None:
        codes.append("evidence_missing")
        return done("unknown")
    if not bound:
        codes.append("evidence_not_bound")
        return done("unknown")
    if item["verdict"] == "conflict" and item["conflict_kind"] == "policy":
        codes.extend([f"policy_{item['reason']}", f"e1_{status}"])
        return done("rejected")

    named_gaps = [(p, s) for p, s in zip(candidate["premises"], sources) if s["status"] == "open"]
    unevaluated = [(p, s) for p, s in zip(candidate["premises"], sources) if s["status"] != "discharged" and s["status"] != "open"]
    if item["verdict"] != "supported":
        if named_gaps:
            refuted = any(s["open_reason"] == "refuted_by_context" for _, s in named_gaps)
            codes.extend((["evidence_premise_refuted"] if refuted else []) + [f"e1_{status}"])
            for p, s in named_gaps:
                missing.append({"name": p["name"], "text": p["text"],
                                "kind": _OPEN_KIND.get(s["open_reason"], "source_absent"), "detail": s["open_reason"]})
            for p, _ in unevaluated:
                missing.append({"name": p["name"], "text": p["text"], "kind": "source_not_evaluated", "detail": None})
            return done("rejected")
        if item["reason"] == "premise_restates_goal":
            codes.extend(["policy_premise_restates_goal", f"e1_{status}"])
            return done("rejected")
        known = item["reason"] in INCONCLUSIVE_REASONS
        codes.append(f"evidence_inconclusive:{item['reason']}" if known else f"evidence_insufficient:{item['reason']}")
        return done("unknown")

    # 补证为 supported。
    if not kernel_verified(item):
        codes.append("evidence_not_kernel_verified")
        return done("unknown")
    if named_gaps or unevaluated:
        codes.append("premise_not_covered_by_evidence")
        for p, _ in named_gaps + unevaluated:
            missing.append({"name": p["name"], "text": p["text"], "kind": "source_not_evaluated", "detail": None})
        return done("unknown")
    if any(s["source"] not in FACT_SOURCES for s in sources):
        codes.append("premise_source_kind_unsupported")
        return done("unknown")
    # 来源声明（含嵌套来源）不得是被隐藏声明，也不得传递依赖它。
    for name in sorted({p["name"] for p in item["premises"] if p["source"] == "visible_declaration"}):
        deps = evidence["source_dependencies"].get(name)
        if name == hidden["declaration"] or (deps is not None and hidden["declaration"] in deps):
            codes.extend(["policy_hidden_dependency", f"e1_{status}"])
            return done("rejected")
        if deps is None:
            codes.append("premise_source_isolation_unverified")
            return done("unknown")
    if status == "invalid_derivation":
        codes.append("e1_invalid_derivation")
        if flags["v4_trivial_bridge"]:
            codes.append("relation_equivalence_only" if item.get("relation_hint") != "one_step_application"
                         else "relation_not_explicit_implication")
        if not flags["trajectory_ok"]:
            codes.append("trajectory_not_verified")
        return done("rejected")
    if status != "full_reconstruction":
        # 走到这里说明判据与来源整理不一致，不能猜测，交人工看。
        codes.append(f"unexpected_reconstruction_status:{status}")
        return done("unknown")
    # 补证必须是针对这道题的目标做的；针对别的目标的核验不能用来晋升。
    if hidden["goal"] is None or item["goal"]["name"] != hidden["goal"]:
        codes.append("evidence_goal_not_bound")
        return done("unknown")
    if recheck_code is not None:
        codes.append(recheck_code)
        return done("unknown")
    # 补证必须钉在回执核对过的那份源码上（请求里带 source_sha256，由核验器与槽位固定摘要比较）。
    if item["candidate"]["source_sha256"] != recheck["digests"]["source_file_sha256"]:
        codes.append("evidence_source_not_pinned")
        return done("unknown")
    codes.append("e1_full_reconstruction")
    return done("accepted")
