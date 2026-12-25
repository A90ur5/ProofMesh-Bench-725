"""第 5 跳：统一评分入口 `score_candidate`。

校准对照、#49 支持配对的追踪、预置候选与自主搜索的候选都走这一个函数。它不自己判定重建，
而是把**完整的**前提列表交给未改动的 `research.amplifier.reconstruction.check_full_reconstruction`
（正式 E1 判据），再结合补证结果、固定源复核与对照证书给出三分类：

- `accepted`：正式判据为 `full_reconstruction`，并且下面「晋升条件」全部成立；
- `rejected`：有确定的不成立理由（陈述不符、点名缺来源、来源违规、按 V4 口径只是等价改写）；
- `unknown`：证据不足以下任何结论，并用原因码指出缺口在哪。

晋升条件（缺任何一条都停在 `unknown`，默认不晋升）：

1. 候选不是变体（`variant is None`）；
2. 固定源复核回执的必过项全过、执行了的附加项没有失败（状态为 `required_checks_passed` 或 `passed`），
   且**按内容**绑定：回执里被复核陈述的摘要、来源、版本，与隐藏记录、候选逐项相同。
   `required_checks_passed` 不是整体通过：回执里没执行的项原样写进结果的 `recheck.unexecuted_checks`；
3. 补证是关于这条声明、这个槽位、这份源码摘要、这道题的目标的；
4. 每条前提都有内核核验过的事实来源，轨迹里没有候选没列出的顶层前提，也没有任何仍缺的前提；
5. 来源声明不是被隐藏声明，也不传递依赖它；
6. 补证钉在回执核对过的那份源码摘要上；
7. 补证轨迹能表示成 #34 的推导并通过 `verify_derivation`（`reconstruction.evidence_derivation`，见下）。

陈述怎么比：隐藏记录与候选都先把自己的 let 绑定代入文本（`candidate.self_contained`），再交给正式判据。
只比较未代入的文本时，换掉或删掉 let 绑定的另一条陈述会被当成同一条。

前提与补证轨迹怎么对齐：轨迹路径用的是被核验声明自己的前提名。候选带声明时按前提名对齐。
没有声明的自由陈述借用保管方对隐藏声明的补证，也没有源码可以给它的前提定名。它与隐藏记录怎么绑定由
`candidate.free_statement_binding` 一处决定，回执绑定与轨迹对齐用同一个结论：

- 两边的前提与结论文本都不引用任何前提名时，前提名没有逻辑含义：按代入 let 后严格归一化的前提文本对到隐藏记录里的
  同一条前提，再用那条前提的名字取轨迹，前提名与前提顺序都不参与（正式判据本来就按集合比较前提）。
  它与回执的绑定相应地分两段：自由陈述与隐藏记录按 `candidate.unnamed_statement_sha256` 相同，
  隐藏记录与回执按 `statement_sha256` 逐项相同。
- 只要有一个前提名（隐藏记录的或候选的）作为完整的标识符记号出现在任何一边的前提或结论文本里（依赖型假设，
  如 `h3 : P h1`，或结论 `Q h1`），按文本比较就不成立：把名字在前提之间对调，文本不变，陈述已是另一条。
  这时退回按名字的精确绑定：候选的（前提名，归一化文本）必须与隐藏记录逐对相同，带名字的陈述摘要 `statement_sha256`
  也必须相同，然后按前提名对齐。对不上的一律 `unknown`（`free_statement_references_premise_name`），不拒绝，也不晋升。
- 上面两条只看得见写出来的前提名。任何一边的文本里有没写出来的项时（Lean 打印器省掉的 `⋯`，待填的 `_`、`?m`，
  策略块 `by …`，`‹A›`，`sorry`），那一项可以指向某条前提而不出现它的名字，文本没有把陈述写全：
  一律 `unknown`（`free_statement_text_omits_a_term`），名字逐对相同也不行。
- 自由陈述自己带 let 绑定，或隐藏记录的 let 绑定碰到前提（绑定名与前提名相同、出现在前提文本里），或代入用的整词边界与 Lean 的记号边界不一致时，
  代入 let 会改写前提文本，上面的比较都不可靠：一律 `unknown`（`free_statement_let_binding_not_comparable`）。
- 打印器不留任何记号的隐式参数与实例参数（`{h : a = b}`、`[inst : Fact p]`）从文本里看不出来，这里没有处理。

传给正式判据的三个布尔量（理由见 docs/INT1_MULTI_PREMISE_E1.md）：

- `trajectory_ok`：**产生这条候选的搜索轨迹**的防泄漏审计结果（判据契约里的原意，如 `audit_reasoning_trajectory`），
  由调用方经 `trajectory_audit` 交进来，本函数不自己做审计。标为自主搜索（`origin = autonomous_search`）的候选
  必须带一份钉在这条候选上、结论为有效的审计才为真；没有交审计为假（记未知），审计无效为假（拒绝）。
  校准对照与预置候选不是搜索产生的，没有可审计的轨迹：这一项记 `not_applicable`，按约定取真，
  这类候选即使通过也永远不计入搜索成功。
- `cross_slot_unaligned`：候选槽位与隐藏记录槽位不同，或补证报告 `slot_mismatch` /
  `source_version_mismatch`。
- `v4_trivial_bridge`：fail-closed。只有「补证是一步直接应用（`one_step_application`），且**隐藏记录**
  的关系标签为显式蕴含」才为假。候选自报的关系标签不参与。

`evidence_derivation` 不是上面的轨迹审计，也不传给判据：它把补证条目自己的轨迹转成 #34 的推导
（`to_derivation`），再交 `verify_derivation`。推导、已知事实与节点都出自同一条补证，所以这只是对补证条目的
结构自检（能不能表示成推导、节点有没有重号、步数有没有超限），**不是独立核验**；它不通过时不晋升
（`evidence_derivation_not_verified`）。补证报告隐藏依赖、目标自证等规则冲突，或没有完成的推导时，这一项也为假。

信任边界：隐藏记录、补证条目、复核回执、对照证书与轨迹审计由保管方提供，本函数只核对它们的自摘要与相互绑定，
不重新做核验；自摘要防的是无意的改动，不防有意伪造。候选记录不受信，凡是会放宽结论的字段
（关系标签、变体标签、回执编号）都不单独采信。`origin` 由构造候选的评测程序填写：标成自主搜索不会单凭这个标签
计入搜索成功（还要有上面那份审计）；标成预置或校准对照则永远不计入。
"""

from __future__ import annotations

from typing import Any

from research.amplifier.derivation_check import verify_derivation
from research.amplifier.ir import normalize_statement_strict
from research.amplifier.reconstruction import check_full_reconstruction
from research.relation_evidence.amplifier_check import to_derivation

from .candidate import (
    BINDING_BY_NAME, BINDING_BY_TEXT, BINDING_NONE, BLOCKED_BY_LET, BLOCKED_BY_NAME, BLOCKED_BY_OMITTED_TERM, TOOLCHAIN_KEYS,
    assert_same_premises, converse_statement,
    free_statement_binding, inline_lets, premise_names, premise_texts, statement_sha256, validate_candidate, validate_hidden,
    validate_trajectory_audit,
)
from .common import SCORE_SCHEMA, ContractError, HopError, digest, seal
from .evidence import (
    CYCLE_REASONS, FACT_SOURCES, INCONCLUSIVE_REASONS, LEAK_REASONS, SLOT_REASONS, extra_trace_paths, kernel_verified,
    premise_sources, validate_certificate, validate_evidence,
)
from .recheck import PROMOTABLE_STATUSES, validate_receipt

FINAL_CLASSES = ("accepted", "rejected", "unknown")
STATEMENT_MISMATCH = ("conclusion_mismatch", "premise_mismatch", "partial_premise_match")
# 自由陈述或隐藏记录的文本引用了前提名，而候选的（前提名，文本）与隐藏记录不逐对相同：按文本、按名字都绑定不了。
NAME_REFERENCE_CODE = "free_statement_references_premise_name"
# 自由陈述或隐藏记录的文本里有没写出来的项（`⋯`、`_`、`by …` 等）：文本没有把陈述写全，按文本、按名字都绑定不了。
OMITTED_TERM_CODE = "free_statement_text_omits_a_term"
# 自由陈述自己带 let 绑定，或隐藏记录的 let 绑定碰到前提：代入 let 会改写前提文本，比较不可靠。
LET_BINDING_CODE = "free_statement_let_binding_not_comparable"
# `candidate.free_statement_binding` 的 `blocked_by` → 原因码。三种都是 `unknown`，都不拒绝、不晋升。
FREE_BINDING_CODES = {BLOCKED_BY_NAME: NAME_REFERENCE_CODE, BLOCKED_BY_OMITTED_TERM: OMITTED_TERM_CODE,
                      BLOCKED_BY_LET: LET_BINDING_CODE}
_OPEN_KIND = {"premise_unproved": "source_absent", "refuted_by_context": "source_refuted"}
# `ir.py` 的 EQUIVALENCE_RELATIONS = {iff, definitional_unfolding}：只是把陈述换一种写法，按 V4 口径确定不算降难。
# 其余没有放行的情形（等式改写、对称、关系未标注）V4 代理量判断不了，记未知而不是拒绝。
_EQUIVALENCE_HINTS = {
    "iff_direction": "relation_equivalence_only",
    "definitional_unfolding": "relation_definitional_unfolding_only",
}


def _raw_code(status: str) -> list[str]:
    """正式判据的原始状态码。`e1_full_reconstruction` 只留给最终被接受的候选，免得在拒绝行里被误读。"""
    return [] if status == "full_reconstruction" else [f"e1_{status}"]


def _v4(hidden: dict[str, Any], candidate: dict[str, Any], item: dict[str, Any] | None) -> dict[str, Any]:
    """V4 代理量。关系标签取保管方隐藏记录里的那一个；候选自报的只留作对照，不参与判断。"""
    hint = item.get("relation_hint") if item is not None and item["verdict"] == "supported" else None
    relation = hidden["relation"]
    if hint in _EQUIVALENCE_HINTS:
        decision, code = "equivalence", _EQUIVALENCE_HINTS[hint]
    elif relation == "equivalence":
        decision, code = "equivalence", "relation_equivalence_only"
    elif hint == "one_step_application" and relation == "explicit_implication":
        decision, code = "released", None
    elif relation != "explicit_implication":
        decision, code = "undecided", "v4_proxy_not_released:relation_unlabelled"
    else:
        decision, code = "undecided", f"v4_proxy_not_released:{hint or 'no_supported_application'}"
    return {"relation_hint": hint, "hidden_relation": relation, "candidate_relation_not_used": candidate["relation"],
            "decision": decision, "code": code,
            "rule": "fail_closed_unless_one_step_application_of_explicit_implication"}


def _trajectory_audit(candidate: dict[str, Any], audit: dict[str, Any] | None) -> dict[str, Any]:
    """产生这条候选的搜索轨迹的防泄漏审计：只有标为自主搜索的候选需要，也只有它可以带。

    审计由调用方（构造候选的评测程序）做好交进来，按 `candidate_sha256` 钉在这条候选上。
    状态：`passed` / `failed`（交了，结论有效 / 无效）、`not_supplied`（自主搜索候选没有交）、
    `not_applicable`（校准对照、预置候选不是搜索产生的，没有可审计的轨迹）。
    """
    searched = candidate["origin"] == "autonomous_search"
    view: dict[str, Any] = {"required": searched, "status": "not_supplied" if searched else "not_applicable",
                            "auditor": None, "findings": None, "trajectory_sha256": None, "audit_sha256": None}
    if audit is None:
        return view
    validate_trajectory_audit(audit)
    if not searched:
        raise ContractError("a trajectory audit was supplied for a candidate that is not labelled autonomous_search")
    if audit["candidate_sha256"] != candidate["candidate_sha256"]:
        raise ContractError("the trajectory audit is about a different candidate")
    return view | {"status": "passed" if audit["valid"] else "failed",
                   **{k: audit[k] for k in ("auditor", "findings", "trajectory_sha256", "audit_sha256")}}


def _evidence_derivation(item: dict[str, Any] | None) -> dict[str, Any]:
    """补证条目自己的轨迹能否表示成 #34 的推导并通过 `verify_derivation`。

    推导、已知事实与节点都由同一条补证生成，所以这是对补证条目的结构自检，不是独立核验，
    也不是判据要的轨迹审计（那是 `_trajectory_audit`）。它不通过时不晋升。
    """
    if item is None:
        return {"ok": False, "basis": "no_evidence"}
    if item["verdict"] == "conflict" and item["reason"] in LEAK_REASONS + CYCLE_REASONS:
        return {"ok": False, "basis": f"relation_evidence:{item['reason']}"}
    if not kernel_verified(item):
        return {"ok": False, "basis": f"no_kernel_verified_derivation:{item['verdict']}:{item['reason']}"}
    derivation = to_derivation(item) if item.get("conclusion") else None
    if derivation is None:
        return {"ok": False, "basis": "derivation_not_representable"}
    checked = verify_derivation(derivation["derivation"], goal=derivation["goal"],
                                available_facts=derivation["facts"], nodes=derivation["nodes"])
    ok = bool(checked["ok"])
    return {"ok": ok, "basis": "verify_derivation_ok" if ok else "verify_derivation_failed"}


def _flags(hidden: dict[str, Any], candidate: dict[str, Any], item: dict[str, Any] | None,
           audit: dict[str, Any]) -> tuple[dict[str, bool], dict[str, Any]]:
    """传给正式判据的三个布尔量，并记下各自的依据。`audit` 是 `_trajectory_audit` 的结果。"""
    basis: dict[str, Any] = {}
    cross = candidate["slot_id"] != hidden["slot_id"]
    basis["cross_slot_unaligned"] = "candidate_slot_differs_from_hidden" if cross else "same_slot"
    if item is not None and item["reason"] in SLOT_REASONS:
        cross, basis["cross_slot_unaligned"] = True, f"relation_evidence:{item['reason']}"

    # 判据契约里的 `trajectory_ok`：产生候选的轨迹的防泄漏审计。不是搜索产生的候选没有这样的轨迹，按约定取真。
    trajectory = audit["status"] in ("passed", "not_applicable")
    basis["trajectory_ok"] = f"producing_trajectory_audit:{audit['status']}"

    basis["v4_trivial_bridge"] = _v4(hidden, candidate, item)
    released = basis["v4_trivial_bridge"]["decision"] == "released"
    return {"trajectory_ok": trajectory, "v4_trivial_bridge": not released, "cross_slot_unaligned": cross}, basis


def _trace_names(hidden: dict[str, Any], candidate: dict[str, Any], formal_hidden: dict[str, Any],
                 formal_candidate: dict[str, Any], free_binding: dict[str, Any] | None) -> tuple[list[str | None], str]:
    """每条候选前提在补证轨迹里用的前提名，以及对齐的依据。

    带声明的候选：补证是关于它自己这条声明的，轨迹路径用的就是它的前提名。
    自由陈述：可用的补证只能是保管方对隐藏声明的那一条，轨迹路径用的是隐藏声明的前提名。怎么对由 `free_binding`
    （`candidate.free_statement_binding` 的结论，与回执绑定用的是同一份）决定：

    - 文本不引用前提名：候选自己的前提名没有逻辑含义，按代入 let 后严格归一化的文本找到隐藏记录里的同一条前提。
      文本在任一侧有重复时无法一一对应，全部记 None（随后按 `premise_text_collision` 记未知）；隐藏记录里没有的文本也记 None。
    - 文本引用了前提名、候选的（前提名，文本）与隐藏记录逐对相同：按前提名对齐，与带声明的候选一样。
    - 文本引用了前提名、名字对不上：不对齐，全部记 None。同文本的那条隐藏前提所指可能已经不同，不能借它的来源。
    - 文本里有没写出来的项，或 let 绑定碰到前提：同样不对齐，全部记 None。
    """
    if candidate["declaration"] is not None:
        return premise_names(candidate), BINDING_BY_NAME
    if free_binding["mode"] == BINDING_BY_NAME:
        return premise_names(candidate), BINDING_BY_NAME
    if free_binding["mode"] == BINDING_NONE:
        return [None] * len(candidate["premises"]), BINDING_NONE
    hidden_keys = [normalize_statement_strict(t) for t in formal_hidden["premises"]]
    keys = [normalize_statement_strict(t) for t in formal_candidate["premises"]]
    if len(set(hidden_keys)) != len(hidden_keys) or len(set(keys)) != len(keys):
        return [None] * len(keys), BINDING_BY_TEXT
    by_key = dict(zip(hidden_keys, premise_names(hidden)))
    return [by_key.get(k) for k in keys], BINDING_BY_TEXT


def _evidence_binding(hidden: dict[str, Any], candidate: dict[str, Any], item: dict[str, Any]) -> tuple[str | None, str]:
    """证据必须是关于这条候选、这道题的：声明名、槽位、源码摘要（有固定时）、目标都要对上。

    返回 `(原因码, 说明)`；原因码为 None 表示可用。不可用的证据不参与任何结论，包括拒绝。
    """
    expected = candidate["declaration"] or hidden["declaration"]
    if item["candidate"]["name"] != expected:
        return "evidence_not_bound", f"evidence is about {item['candidate']['name']}, not {expected}"
    if item["candidate"]["slot_id"] != candidate["slot_id"]:
        return "evidence_not_bound", f"evidence slot {item['candidate']['slot_id']} differs from candidate slot {candidate['slot_id']}"
    pinned, source = item["candidate"]["source_sha256"], candidate["source"]
    if pinned and source and pinned != source["file_sha256"]:
        return "evidence_not_bound", "evidence was checked against a different source digest"
    if hidden["goal"] is None or item["goal"]["name"] != hidden["goal"]:
        return "evidence_goal_not_bound", f"evidence is about goal {item['goal']['name']}, the task goal is {hidden['goal']}"
    return None, "declaration, slot, source digest and goal agree"


def _recheck_gate(hidden: dict[str, Any], candidate: dict[str, Any], recheck: dict[str, Any] | None,
                  free_binding: dict[str, Any] | None) -> tuple[str, list[str]]:
    """固定源复核是否足以支持晋升。返回 `(状态, 阻止晋升的原因码)`；列表为空才可以晋升。

    回执编号要对得上（逐跳传递），但绑定靠的是内容：回执写下的陈述摘要、来源、版本、关系标签，
    必须与隐藏记录和候选的实际内容相同。只把候选的回执编号改成一份必过项全过的回执，过不了这里。

    没有声明的自由陈述用的是隐藏声明的回执。它与回执的绑定分两段：隐藏记录与回执逐项相同（含前提名与顺序），
    自由陈述与隐藏记录按 `free_binding`（`candidate.free_statement_binding` 的结论）相同：文本不引用前提名时按不看前提名
    与顺序的陈述摘要；引用了前提名时按带名字的陈述摘要，名字对不上就不绑定（`free_statement_references_premise_name`）。
    文本里有没写出来的项、或 let 绑定碰到前提时一律不绑定（`free_statement_text_omits_a_term`、
    `free_statement_let_binding_not_comparable`）。
    """
    declared = candidate["declaration"] is not None
    owner = candidate if declared else hidden
    expected = owner["receipts"]
    if recheck is None or expected["source_recheck_sha256"] is None:
        return "missing", ["fixed_source_recheck_missing"]
    if (
        recheck["receipt_sha256"] != expected["source_recheck_sha256"]
        or recheck["record_sha256"] != expected["semantic_record_sha256"]
        or recheck["declaration"] != owner["declaration"] or recheck["slot_id"] != owner["slot_id"]
    ):
        return "unbound", ["fixed_source_recheck_unbound"]
    # 只有必过项全过、且执行了的附加项没有失败的回执可以支持晋升（`failed` / `not_run` 都不行）。
    if recheck["status"] not in PROMOTABLE_STATUSES:
        return recheck["status"], [f"fixed_source_recheck_{recheck['status']}"]

    blocks: list[str] = []
    binding = recheck["binding"]
    ids = {"semantic_record_sha256": recheck["record_sha256"], "source_recheck_sha256": recheck["receipt_sha256"]}
    # 被复核的必须就是隐藏声明的那条陈述：截断、改写过的隐藏记录在这里被发现。
    if recheck["declaration"] != hidden["declaration"] or recheck["slot_id"] != hidden["slot_id"] or hidden["receipts"] != ids:
        blocks.append("fixed_source_recheck_unbound")
    elif (
        hidden["text_form"] != recheck["text_form"] or premise_names(hidden) != recheck["premise_names"]
        or statement_sha256(hidden) != binding["statement_sha256"] or hidden["relation"] != binding["relation"]
    ):
        blocks.append("hidden_statement_differs_from_fixed_source")
    # 只有原样的固定源陈述可以晋升；任何变体标签都不行（白名单只有 None）。
    if candidate["variant"] is not None:
        blocks.append("candidate_variant_not_fixed_source")
    if not candidate["statement_withheld"]:
        if not declared:
            # 两种摘要里都含文本形态；隐藏记录自己与回执的逐项比较在上面。
            if free_binding["mode"] == BINDING_NONE:
                blocks.append(FREE_BINDING_CODES[free_binding["blocked_by"]])
            elif not free_binding["same_statement"]:
                blocks.append("candidate_statement_differs_from_fixed_source")
        elif premise_names(candidate) != recheck["premise_names"]:
            blocks.append("candidate_premises_differ_from_fixed_source")
        elif candidate["text_form"] != recheck["text_form"] or statement_sha256(candidate) != binding["statement_sha256"]:
            blocks.append("candidate_statement_differs_from_fixed_source")
    # 候选槽位不必在这里再比：与隐藏记录槽位不同的候选已按跨槽拒绝，而回执的槽位上面已与隐藏记录对过。
    if declared:
        if candidate["source"] != binding["source"] or candidate["source"]["file_sha256"] != recheck["digests"]["source_file_sha256"]:
            blocks.append("candidate_source_differs_from_fixed_source")
        if candidate["version"] != binding["version"]:
            blocks.append("candidate_version_differs_from_fixed_source")
    elif {k: candidate["version"][k] for k in TOOLCHAIN_KEYS} != {k: binding["version"][k] for k in TOOLCHAIN_KEYS}:
        blocks.append("candidate_version_differs_from_fixed_source")
    # 状态原样取回执的：`required_checks_passed` 不改写成 `passed`，免得把没执行的附加项读成通过。
    return ("unbound" if "fixed_source_recheck_unbound" in blocks else recheck["status"]), blocks


def _certificate(hidden: dict[str, Any], candidate: dict[str, Any], certificate: dict[str, Any] | None) -> dict[str, Any] | None:
    """倒置变体的证书类别。类别来自 `LeanSlot.certify` 的内核检查。

    绑定分两段：候选的陈述必须正是「隐藏记录对调该前提」得到的那一条（这里重算并比较）；
    证书按（隐藏声明，被对调的前提）对应。证书里的内核陈述与候选的静态文本不直接比较。
    """
    variant = candidate["variant"] or {}
    if variant.get("operator") != "converse":
        if certificate is not None:
            raise ContractError("a control certificate was supplied for a candidate that is not a converse variant")
        return None
    premise = variant["premise"]
    described = False
    if (not candidate["statement_withheld"] and candidate["declaration"] == hidden["declaration"]
            and candidate["text_form"] == hidden["text_form"]
            and variant["variant_id"] == f"converse:{hidden['declaration']}:{premise}"
            and premise in premise_names(hidden)):
        premises, conclusion = converse_statement(hidden, premise)
        expected = {"text_form": hidden["text_form"], "premises": premises, "conclusion": conclusion,
                    "let_bindings": hidden["let_bindings"]}
        described = premise_names(candidate) == [p["name"] for p in premises] and statement_sha256(candidate) == statement_sha256(expected)
    if not described:
        raise ContractError("the converse label does not describe the candidate's statement")
    if certificate is None:
        return {"class": "uncertified", "reason": "no_certificate_supplied", "id": None, "certificate": None,
                "mutated_statement_sha256": None, "certificate_sha256": None}
    validate_certificate(certificate)
    bound = (
        certificate["operator"] == "converse" and certificate["source_declaration"] == hidden["declaration"]
        and certificate["changed_premise"] == premise
    )
    if not bound:
        raise ContractError("the control certificate is about a different variant")
    return {"class": certificate["class"], "reason": certificate["uncertified_reason"], "id": certificate["id"],
            "certificate": certificate["certificate"], "mutated_statement_sha256": certificate["mutated_statement_sha256"],
            "certificate_sha256": certificate["certificate_sha256"]}


def _formal_input(doc: dict[str, Any]) -> dict[str, Any]:
    """交给正式判据的陈述：完整有序的前提（一条不少）与结论，let 绑定已代入。"""
    texts = premise_texts(doc)
    if texts != [p["text"] for p in doc["premises"]]:
        raise HopError("the full premise list did not reach the formal criterion")
    lets = doc["let_bindings"]
    return {"premises": [inline_lets(t, lets) for t in texts], "conclusion": inline_lets(doc["conclusion"], lets)}


def score_candidate(
    hidden: dict[str, Any], candidate: dict[str, Any], evidence: dict[str, Any] | None = None,
    recheck: dict[str, Any] | None = None, *, certificate: dict[str, Any] | None = None,
    trajectory_audit: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """对一条候选计分。输入畸形时抛 `ContractError`；管线丢前提时抛 `HopError`。

    - `hidden`：保管方的隐藏记录（`candidate.hidden_from_record`）。
    - `candidate`：候选记录（`pm725.multi-premise.candidate/v1`）。
    - `evidence`：`evidence.evidence_item` / `corpus_row_evidence` 给出的补证条目，可为 None。
    - `recheck`：`recheck.recheck_fixed_source` 的回执，可为 None。
    - `certificate`：倒置变体的对照证书（证据包 `certificates` 中的一项），其余候选不得提供。
    - `trajectory_audit`：产生这条候选的搜索轨迹的防泄漏审计（`candidate.trajectory_audit_record`）。
      标为自主搜索的候选没有它不会通过，也不会计入搜索成功；其余候选不得提供。
    """
    hidden, candidate = validate_hidden(hidden), validate_candidate(candidate)
    item = validate_evidence(evidence)["item"] if evidence is not None else None
    if recheck is not None:
        validate_receipt(recheck)
    cert = _certificate(hidden, candidate, certificate)
    audit = _trajectory_audit(candidate, trajectory_audit)
    withheld = candidate["statement_withheld"]
    codes: list[str] = []
    missing: list[dict[str, Any]] = []
    # 自由陈述与隐藏记录按什么绑定（按文本、按名字，或绑定不了）。回执绑定与轨迹对齐用同一个结论。
    free_binding = free_statement_binding(hidden, candidate) if candidate["declaration"] is None and not withheld else None
    recheck_status, recheck_blocks = _recheck_gate(hidden, candidate, recheck, free_binding)
    hop_trace: list[dict[str, Any]] = [
        {"hop": "fixed_source_record", "premise_names": recheck["premise_names"] if recheck is not None else None},
        {"hop": "candidate", "premise_names": None if withheld else premise_names(candidate)},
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
        if final == "unknown":
            codes.extend(c for c in recheck_blocks if c.startswith("fixed_source_recheck_") and c not in codes)
        if ("e1_full_reconstruction" in codes) != (final == "accepted"):
            raise HopError("e1_full_reconstruction must be reported exactly for accepted candidates")
        body = {
            "schema": SCORE_SCHEMA,
            "candidate_id": candidate["candidate_id"],
            "hidden_id": hidden["hidden_id"],
            "final_class": final,
            "reason_codes": codes,
            "missing_items": missing,
            # 候选与隐藏记录的身份字段原样带出，结果单独拿出来也能看出它算的是哪条声明、哪个槽位、哪份源码。
            "candidate": {
                **{k: candidate[k] for k in ("declaration", "slot_id", "origin", "generator", "text_form", "version",
                                             "source", "variant", "relation")},
                "statement_sha256": None if withheld else statement_sha256(candidate),
            },
            "hidden": {**{k: hidden[k] for k in ("declaration", "goal", "slot_id", "text_form", "relation")},
                       "statement_sha256": statement_sha256(hidden)},
            "reconstruction": reconstruction,
            "premise_trace": premise_trace,
            "evidence": evidence_view,
            # `status` 为 `required_checks_passed` 时回执不是整体通过：哪些项执行了、哪些没有，原样取自回执。
            "recheck": {"present": recheck is not None, "status": recheck_status,
                        "executed_checks": recheck["executed_checks"] if recheck is not None else None,
                        "unexecuted_checks": ([{"id": u["id"], "status": u["status"]} for u in recheck["unexecuted_checks"]]
                                              if recheck is not None else None),
                        "not_applicable_checks": recheck["not_applicable_checks"] if recheck is not None else None,
                        "kernel_independence": recheck["kernel_independence"] if recheck is not None else None,
                        "blocks_promotion": recheck_blocks},
            "control_certificate": cert,
            "math_false_accept_sample": false_accept_sample,
            # 产生这条候选的搜索轨迹的防泄漏审计：交没交、谁做的、结论。不是搜索产生的候选记 not_applicable。
            "trajectory_audit": audit,
            # 只有搜索自己给出、事先未见答案的候选通过，才算搜索成功；预置与校准对照永远不算。
            # `origin` 由构造候选记录的评测程序填写，单凭它不算数：还要有一份钉在这条候选上、结论有效的轨迹审计。
            # 与标签矛盾的情形（自主搜索却就是被隐藏声明）在下面拒绝。
            "counts_as_search_success": (final == "accepted" and candidate["origin"] == "autonomous_search"
                                         and audit["status"] == "passed"),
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
    if withheld:
        codes.append("candidate_statement_withheld")
        view = None if item is None else {"query_id": item["id"], "verdict": item["verdict"], "reason": item["reason"]}
        return finish("unknown", None, [], view)
    # 标为自主搜索的候选不能就是被隐藏的声明，也不能出自保管方那条记录：那是照抄答案，不是搜索结果。
    same_record = candidate["receipts"]["semantic_record_sha256"]
    if candidate["origin"] == "autonomous_search" and (
        candidate["declaration"] == hidden["declaration"]
        or (same_record is not None and same_record == hidden["receipts"]["semantic_record_sha256"])
    ):
        codes.append("policy_candidate_is_hidden_declaration")
        return finish("rejected", None, [], None)
    if candidate["text_form"] != hidden["text_form"]:
        codes.append("text_form_mismatch")
        return finish("unknown", None, [], None)

    names = premise_names(candidate)
    binding_code, binding_detail = ("evidence_missing", "no evidence") if item is None else _evidence_binding(hidden, candidate, item)
    usable = item if binding_code is None else None
    formal_hidden, formal_candidate = _formal_input(hidden), _formal_input(candidate)
    trace_names, aligned_by = _trace_names(hidden, candidate, formal_hidden, formal_candidate, free_binding)
    sources = premise_sources(names, usable, trace_names)
    assert_same_premises("candidate -> relation_evidence", names, [s["name"] for s in sources])
    hop_trace.append({"hop": "relation_evidence", "premise_names": [s["name"] for s in sources],
                      "statuses": [s["status"] for s in sources],
                      # 候选前提与轨迹路径怎么对上的：带声明的按前提名；自由陈述按归一化后的前提文本，
                      # 文本引用了前提名时按前提名（名字对不上、文本有没写出来的项、let 绑定碰到前提时为 not_aligned，没有轨迹路径）。
                      "aligned_by": aligned_by, "trace_paths": [s["path"] for s in sources]})
    if free_binding is not None:
        # 只在自由陈述、且确有发现时才有这几项：被引用的前提名，文本里没写出来的项的记号，碰到前提的 let 绑定。
        for key in ("referenced_premise_names", "omitted_term_markers", "let_binding_conflicts"):
            if free_binding[key]:
                hop_trace[-1][key] = free_binding[key]

    # 只有带事实来源的前提才进入“可见材料可推出”的集合。
    derivable = [t for t, s in zip(formal_candidate["premises"], sources)
                 if s["status"] == "discharged" and s["source"] in FACT_SOURCES]
    flags, basis = _flags(hidden, candidate, usable, audit)
    derivation = _evidence_derivation(usable)
    hop_trace.append({"hop": "reconstruction_input", "hidden_premises": len(formal_hidden["premises"]),
                      "candidate_premises": len(formal_candidate["premises"]), "derivable_premises": len(derivable)})
    raw = check_full_reconstruction(formal_hidden, formal_candidate, derivable, **flags)
    hop_trace.append({"hop": "reconstruction_result", "hidden_arity": raw["hidden_arity"], "candidate_arity": raw["candidate_arity"]})
    reconstruction = {"criterion": "research.amplifier.reconstruction.check_full_reconstruction", **raw,
                      "flags": flags, "flag_basis": basis,
                      # 不传给判据：补证条目自己的结构自检，单列，免得与上面的轨迹审计混为一谈。
                      "evidence_derivation": derivation}
    hidden_by_key = {normalize_statement_strict(t): p for t, p in zip(formal_hidden["premises"], hidden["premises"])}
    premise_trace = [
        {"index": p["index"], "name": p["name"], "text": p["text"],
         "in_hidden": normalize_statement_strict(t) in hidden_by_key, "source": s}
        for p, t, s in zip(candidate["premises"], formal_candidate["premises"], sources)
    ]
    evidence_view = None if item is None else {
        "query_id": item["id"], "provider": evidence["provider"], "verdict": item["verdict"], "reason": item["reason"],
        "conflict_kind": item["conflict_kind"], "detail": item["detail"], "goal": item["goal"]["name"],
        "bound": binding_code is None, "binding_detail": binding_detail,
        "side": "custodian" if item["candidate"]["name"] == hidden["declaration"] and hidden["declaration"] not in item["hidden"] else "solver",
        "hidden": item["hidden"], "relation_hint": item.get("relation_hint"), "direction": item.get("direction"),
        "kernel_verified": kernel_verified(item), "extra_trace_paths": extra_trace_paths(trace_names, usable),
    }

    def done(final_class: str) -> dict[str, Any]:
        return finish(final_class, reconstruction, premise_trace, evidence_view)

    status = raw["status"]
    # 自由陈述的文本引用了前提名，而（前提名，文本）与隐藏记录不逐对相同：文本相同不说明是同一条陈述
    # （名字对调后所指已变），文本不同也不说明不是（把被引用的前提整体换名，写出来的文本就不同）。不下结论。
    # 文本里有没写出来的项、或 let 绑定会改写前提文本时也一样：文本相同与否都说明不了问题。
    if free_binding is not None and free_binding["mode"] == BINDING_NONE:
        codes.append(FREE_BINDING_CODES[free_binding["blocked_by"]])
        return done("unknown")
    # 文本严格相同的两条前提会被判据的集合比较合并，此时无法保证逐条核对。
    if raw["hidden_arity"] != len(hidden["premises"]) or raw["candidate_arity"] != len(candidate["premises"]):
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
            for text in raw["unmatched_hidden_premises"]:
                p = hidden_by_key[normalize_statement_strict(text)]
                missing.append({"name": p["name"], "text": p["text"], "kind": "omitted_by_candidate", "detail": None})
        return done("rejected")

    # 以下：候选陈述与隐藏引理逐条相同，看来源与推导。只有绑定到本候选、本题目标的证据才参与结论。
    if slot_conflict:
        codes.extend(["policy_slot_mismatch", *_raw_code(status)])
        return done("rejected")
    if binding_code is not None:
        codes.append(binding_code)
        return done("unknown")
    if item["verdict"] == "conflict" and item["conflict_kind"] == "policy":
        codes.extend([f"policy_{item['reason']}", *_raw_code(status)])
        return done("rejected")
    # 带声明的候选按前提名对轨迹。证据是关于隐藏声明的时候，轨迹路径用的是隐藏声明的前提名，
    # 所以候选的（前提名，文本）必须与隐藏记录逐对相同，否则按名字对回来的来源会张冠李戴。
    if candidate["declaration"] is not None and item["candidate"]["name"] == hidden["declaration"]:
        paired = {(p["name"], normalize_statement_strict(t)) for p, t in zip(hidden["premises"], formal_hidden["premises"])}
        if {(p["name"], normalize_statement_strict(t)) for p, t in zip(candidate["premises"], formal_candidate["premises"])} != paired:
            codes.append("premise_names_differ_from_hidden")
            return done("unknown")
    # 自由陈述按文本（文本引用了前提名时按名字）对轨迹。走到这里陈述已与隐藏引理逐条相同、文本没有相撞，
    # 名字对不上的也已在上面记未知，所以每条前提都对得上；对不上就是管线缺陷。
    if candidate["declaration"] is None and None in trace_names:
        raise HopError("a free statement that matches the hidden lemma has a premise without a trace name")

    named_gaps = [(p, s) for p, s in zip(candidate["premises"], sources) if s["status"] == "open"]
    unevaluated = [(p, s) for p, s in zip(candidate["premises"], sources) if s["status"] != "discharged" and s["status"] != "open"]
    if item["verdict"] != "supported":
        if named_gaps:
            refuted = any(s["open_reason"] == "refuted_by_context" for _, s in named_gaps)
            codes.extend((["evidence_premise_refuted"] if refuted else []) + _raw_code(status))
            for p, s in named_gaps:
                missing.append({"name": p["name"], "text": p["text"],
                                "kind": _OPEN_KIND.get(s["open_reason"], "source_absent"), "detail": s["open_reason"]})
            for p, _ in unevaluated:
                missing.append({"name": p["name"], "text": p["text"], "kind": "source_not_evaluated", "detail": None})
            return done("rejected")
        if item["reason"] == "premise_restates_goal":
            codes.extend(["policy_premise_restates_goal", *_raw_code(status)])
            return done("rejected")
        known = item["reason"] in INCONCLUSIVE_REASONS
        codes.append(f"evidence_inconclusive:{item['reason']}" if known else f"evidence_insufficient:{item['reason']}")
        return done("unknown")

    # 补证为 supported。
    if not kernel_verified(item):
        codes.append("evidence_not_kernel_verified")
        return done("unknown")
    if item["open_premises"]:
        # 标为支持却还列着没有来源的前提（包括嵌套的子前提）：自相矛盾，不采用。
        codes.append("evidence_supported_with_open_premises")
        return done("unknown")
    if named_gaps or unevaluated:
        codes.append("premise_not_covered_by_evidence")
        for p, _ in named_gaps + unevaluated:
            missing.append({"name": p["name"], "text": p["text"], "kind": "source_not_evaluated", "detail": None})
        return done("unknown")
    if any(s["source"] not in FACT_SOURCES for s in sources):
        codes.append("premise_source_kind_unsupported")
        return done("unknown")
    # 来源声明（含嵌套来源）不得是被隐藏声明，也不得传递依赖它。保管方一侧的查询不设遮蔽，
    # 核验器不会替我们查这一条，所以这里是唯一的把关处。
    for name in sorted({p["name"] for p in item["premises"] if p["source"] == "visible_declaration"}):
        deps = evidence["source_dependencies"].get(name)
        if name == hidden["declaration"] or (deps is not None and hidden["declaration"] in deps):
            codes.extend(["policy_hidden_dependency", *_raw_code(status)])
            return done("rejected")
        if deps is None:
            codes.append("premise_source_isolation_unverified")
            return done("unknown")
    if status == "invalid_derivation":
        v4 = basis["v4_trivial_bridge"]
        if v4["decision"] == "equivalence":
            codes.extend(["e1_invalid_derivation", v4["code"]])
            return done("rejected")
        # 产生这条候选的轨迹没过防泄漏审计（未知节点或泄漏）：确定的违规，拒绝。
        if audit["status"] == "failed":
            codes.extend(["e1_invalid_derivation", "policy_trajectory_audit_failed"])
            return done("rejected")
        # V4 代理量放不了行，或自主搜索候选没有交轨迹审计：说明不了推导无效，只说明没有得到确认。
        if v4["decision"] == "undecided":
            codes.append(v4["code"])
        if not flags["trajectory_ok"]:
            codes.append("trajectory_not_verified")
        if not derivation["ok"]:
            codes.append("evidence_derivation_not_verified")
        return done("unknown")
    if status != "full_reconstruction":
        # 走到这里说明判据与来源整理不一致，不能猜测，交人工看。
        codes.append(f"unexpected_reconstruction_status:{status}")
        return done("unknown")
    # 晋升条件逐条检查，不满足的全部写出（不只写第一条）。
    blockers: list[str] = []
    # 补证轨迹表示不成 #34 的推导，或表示出来通不过它的校验：补证条目的结构自检没过。
    if not derivation["ok"]:
        blockers.append("evidence_derivation_not_verified")
    # 轨迹里有候选没列出的顶层前提：候选没有覆盖核验器实际用到的全部前提。
    if evidence_view["extra_trace_paths"]:
        blockers.append("evidence_trace_not_covered_by_candidate")
    blockers.extend(recheck_blocks)
    # 补证必须钉在回执核对过的那份源码上（请求里带 source_sha256，由核验器与槽位固定摘要比较）。
    if recheck is not None and recheck["status"] in PROMOTABLE_STATUSES and (
            item["candidate"]["source_sha256"] != recheck["digests"]["source_file_sha256"]):
        blockers.append("evidence_source_not_pinned")
    if blockers:
        codes.extend(blockers)
        return done("unknown")
    codes.append("e1_full_reconstruction")
    return done("accepted")
