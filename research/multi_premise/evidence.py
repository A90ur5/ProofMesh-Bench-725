"""第 4 跳：把候选交给 #49 的 `relation_evidence`，并把结果整理成逐条前提的来源。

本文件不含任何核验逻辑：内核核验、独立重编译、隔离规则与证书分类全部调用
`research.relation_evidence` 的现有实现（`LeanSlot`、`engine.evaluate`、`LeanSlot.certify`）。

两种取证方式，评分内容相同，只是来源不同：

- `live_kernel`：本机有槽位 Lean，现场重跑全部查询，并要求与已提交的证据包逐字节一致；
- `committed_artifact`：本机没有 Lean，读取已提交的证据包 `data/kernel-evidence.json`，
  先核对自摘要、产生它的 `relation_evidence` 代码摘要、槽位源码摘要与查询计划，再使用。
  命令行的 `--bundle` 指向内容不同的证据包文件时，核对照旧，但标注是 `supplied_bundle_file`（见 cli.py）。

前提与轨迹的对齐：补证轨迹的路径用的是被核验声明自己的前提名（`/前提名`）。候选带声明时，补证就是关于这条声明的，
按前提名对齐，不按位置。没有声明的自由陈述借用的是保管方对隐藏声明的补证，它自己的前提名与轨迹无关，
由评分入口按代入 let 后严格归一化的前提文本找到隐藏记录里的同一条前提，再用那条前提的名字取轨迹（`premise_sources` 的 `trace_names`）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from research.relation_evidence import corpus
from research.relation_evidence.contract import REQUEST_SCHEMA, load_slot, validate_request
from research.relation_evidence.engine import ALLOWED_AXIOMS, evaluate
from research.relation_evidence.lean_slot import LeanSlot, producer

from .candidate import candidate_from_record
from .common import (
    BUNDLE_SCHEMA, EVIDENCE_SCHEMA, PKG, REPO_ROOT, ContractError, HopError, digest, exact_keys, file_sha256,
    load_json, non_empty_str, seal, sealed, text_sha256,
)

from .semantic_intake import load_pr58_sample

SLOT = PKG / "slot.json"
BUNDLE = PKG / "data" / "kernel-evidence.json"
REPLAY = PKG / "data" / "kernel-evidence.replay.lean"
EXAMPLE_REQUEST = REPO_ROOT / "research" / "relation_evidence" / "examples" / "heath-brown-k3.request.json"
EXAMPLE_RESULT = REPO_ROOT / "research" / "relation_evidence" / "examples" / "heath-brown-k3.result.json"
CORPUS_REPORT = REPO_ROOT / "research" / "relation_evidence" / "data" / "corpus-report.json"

KIT = "Parity725.HeathBrownKit."
CASES = "Parity725.EvidenceCases."
OURS = "Parity725.MultiPremiseCases."
CERTIFICATES = corpus.CERTIFICATES
K3 = KIT + "heath_brown_k3_identity"
K3_GOAL = CASES + "K3FromSquareTruncation"
SQUARE_TO_CUBE = CASES + "cube_truncation_of_square"
RETRIEVAL_SET = "k3_masked_visible"

# 直接沿用 #49 示例请求里的查询（逐字复制，不改写），用于完整应用与各类对照。
REUSED_QUERIES = (
    "k3-after-evidence", "k3-before-evidence", "k3-premise-deleted", "k3-premise-refuted", "k3-reversed",
    "k3-hidden-answer", "k3-custom-axiom", "k3-wrong-slot", "k3-budget",
)
# 原因 → 含义。只有这些 `conflict` 属于来源或隔离规则被破坏（泄漏 / 循环 / 错槽 / 非白名单公理）。
LEAK_REASONS = ("hidden_dependency", "hidden_statement_restated")
CYCLE_REASONS = ("goal_used_as_evidence", "goal_restated_as_evidence", "goal_already_assumed")
SLOT_REASONS = ("slot_mismatch", "source_version_mismatch")
# `insufficient` 中表示“没有得出结论”的原因：不得当作拒绝，也不得当作通过。
INCONCLUSIVE_REASONS = (
    "budget_exhausted", "process_timeout", "checker_error", "universe_undetermined", "kernel_rejected",
    "replay_failed", "replay_axiom_mismatch", "unknown_declaration", "not_a_proposition", "candidate_unused",
    "undeclared_dependency", "source_version_unverifiable", "candidate_statement_withheld",
)
# 能直接算作“该前提在可见材料中有来源”的来源种类。其余种类（如由结论匹配确定的证明项、类型类实例）
# 不是事实来源，遇到时标未知。
FACT_SOURCES = ("local_hypothesis", "visible_declaration", "reflexivity")


# ---------------------------------------------------------------------------
# 查询计划
# ---------------------------------------------------------------------------

def _ref(name: str, slot_id: str) -> dict[str, str]:
    return {"name": name, "slot_id": slot_id}


def query_for_candidate(candidate: dict[str, Any], *, query_id: str, goal: str, goal_kind: str = "prop_def",
                        evidence: list[str] = (), hidden: list[str] = (), note: str = "",
                        budget: dict[str, int] | None = None) -> dict[str, Any]:
    """第 3 → 4 跳：由候选记录生成一条 `relation_evidence` 查询。

    `relation_evidence` 的请求只接受声明名与槽位，陈述由它自己从内核读取，所以这里传过去的是候选的
    声明、槽位与源码摘要（`source_sha256`，核验器会拿它与槽位固定的源码摘要比较）；
    “候选记录里的前提文本就是内核里的那条陈述”由固定源复核的回执担保，返回的轨迹再按前提名对回候选
    （见 `premise_sources`）。没有声明的自由陈述无法提交，直接报错。
    """
    if not candidate.get("declaration"):
        raise ContractError(f"candidate {candidate['candidate_id']} names no declaration; relation_evidence cannot check it")
    slot_id = candidate["slot_id"]
    ref = _ref(candidate["declaration"], slot_id)
    if candidate["source"] is not None:
        ref["source_sha256"] = candidate["source"]["file_sha256"]
    q: dict[str, Any] = {
        "id": query_id, "origin": "manual", "note": note,
        "goal": {"kind": goal_kind, "name": goal, "slot_id": slot_id},
        "candidate": ref, "evidence": [_ref(e, slot_id) for e in evidence], "hidden": list(hidden),
    }
    if budget:
        q["budget"] = budget
    return q


def corpus_propositions(decls: dict[str, Any], slot: dict[str, Any]) -> set[str]:
    """与 `corpus.run` 相同的语料口径：语料模块中带源码行号的命题。"""
    role = {m["module"]: m["role"] for m in slot["modules"]}
    return {n for n, d in decls.items() if d["is_prop"] and d["line"] is not None and role[d["module"]] == "corpus"}


def build_plan(decls: dict[str, Any], slot: dict[str, Any]) -> dict[str, Any]:
    """生成查询计划。检索集合依赖 Lean 导出的依赖闭包，所以只能在有 Lean 时生成；离线时读证据包里的计划。"""
    slot_id = slot["slot_id"]
    example = {q["id"]: q for q in load_json(EXAMPLE_REQUEST)["queries"]}
    queries = [example[qid] for qid in REUSED_QUERIES]
    # 新增的对照查询由候选记录生成：声明、槽位、源码摘要都取自由 #58 样例得到的候选。
    base = candidate_from_record(load_pr58_sample(), candidate_id="query-plan", origin="calibration_control", slot=slot)

    def k3(qid: str, note: str, goal: str, evidence: list[str], hidden: list[str] = (), **kw: Any) -> dict[str, Any]:
        return query_for_candidate(base, query_id=qid, goal=goal, evidence=evidence, hidden=hidden, note=note, **kw)

    queries += [
        k3("int1-source-b-alternative", "h_trunc 的原来源不提供，改用独立的替代来源", K3_GOAL, [OURS + "cube_truncation_alt"]),
        k3("int1-cycle-mutual", "h_trunc 的两条补证互为前提，都没有独立来源", K3_GOAL,
           [OURS + "cube_truncation_from_left_assoc", OURS + "left_assoc_from_cube_truncation"], budget={"max_depth": 4}),
        k3("int1-cycle-goal-restated", "把换名后的目标当作 h_trunc 的来源", K3_GOAL, [CASES + "goal_restated"]),
        k3("int1-cycle-source-uses-goal", "h_trunc 的补证在证明里引用了目标定理", CASES + "goal_restated",
           [OURS + "cube_truncation_via_goal"], goal_kind="decl_type"),
        k3("int1-reversed-trunc", "对调 h_trunc：反向使用单向定理", OURS + "K3ReversedTrunc", [SQUARE_TO_CUBE]),
        k3("int1-masked-solver", "遮蔽 k3 恒等式后，求解侧读不到它的陈述", K3_GOAL, [SQUARE_TO_CUBE], [K3]),
        # 保管方一侧的查询不设遮蔽，核验器不会替我们查来源是否依赖被隐藏的 k3 恒等式；这一条专门用来
        # 检验评分入口自己的依赖闭包检查：h_trunc 的来源在证明里引用了 k3 恒等式。
        k3("int1-hidden-source-k3", "h_trunc 的来源在证明里引用了被隐藏的 k3 恒等式（核验器一侧不设遮蔽）", K3_GOAL,
           [OURS + "cube_truncation_via_hidden"]),
    ]
    # 遮蔽目标检索（#49 `goal_directed_blind` 的同一做法）：遮蔽 k3 恒等式，
    # 把全部安全可见命题逐条当候选去试同一目标；人工补证引理属于该目标的可见材料，一并列入。
    safe = corpus.visible(decls, corpus_propositions(decls, slot), K3)
    visible = sorted(set(safe) | {SQUARE_TO_CUBE})
    for k, name in enumerate(visible):
        queries.append({
            "id": f"int1-retrieval:{k}", "origin": "real_corpus",
            "goal": {"kind": "prop_def", "name": K3_GOAL, "slot_id": slot_id},
            "candidate": _ref(name, slot_id), "evidence": {"set": RETRIEVAL_SET}, "hidden": [K3],
            "budget": dict(corpus.BUDGET),
        })
    return {"slot_id": slot_id, "evidence_sets": {RETRIEVAL_SET: visible}, "queries": queries}


def expand_plan(plan: dict[str, Any]) -> dict[str, Any]:
    """把计划展开成 `relation_evidence` 的请求。计划里只有 `evidence` 可以写成具名集合。"""
    exact_keys(plan, "plan", {"slot_id", "evidence_sets", "queries"})
    slot_id = plan["slot_id"]
    queries = []
    for q in plan["queries"]:
        q = dict(q)
        ev = q.get("evidence")
        if isinstance(ev, dict):
            exact_keys(ev, f"plan query {q['id']}.evidence", {"set"})
            q["evidence"] = [_ref(n, slot_id) for n in plan["evidence_sets"][ev["set"]]]
        queries.append(q)
    return validate_request({
        "schema": REQUEST_SCHEMA, "slot_id": slot_id,
        "note": "#59 INT-1：Heath-Brown 两前提应用的校准、对照与遮蔽检索。人工用例不计入真实语料增益。",
        "queries": queries,
    })


def certificate_queries() -> list[dict[str, Any]]:
    """倒置对照的证书查询，命名规则与 `corpus._controls` 相同。第三条故意不提供证书，用来走未认证路径。"""
    def one(premise: str, suffix: str = "", certificate: str | None = None) -> dict[str, Any]:
        cert = certificate or f"{CERTIFICATES}.converse__{K3.rsplit('.', 1)[-1]}__{premise}"
        return {"id": f"converse:{K3}:{premise}{suffix}", "goal_kind": "converse_control", "goal": K3,
                "candidate": cert, "omit_hypotheses": [premise]}

    return [
        one("h_lam_zeta"), one("h_trunc"),
        one("h_lam_zeta", "#certificate-withheld", f"{CERTIFICATES}.int1_no_such_certificate"),
    ]


# ---------------------------------------------------------------------------
# 投影：只保留评分需要的字段，体积可控且与取证方式无关
# ---------------------------------------------------------------------------

def declaration_card(decl: dict[str, Any], *, with_dependencies: bool) -> dict[str, Any]:
    """Lean 导出声明的精简形态：有序的前提（名与类型）、结论、位置。"""
    binders = decl.get("binders", [])
    card = {
        "name": decl["name"], "kind": decl["kind"], "module": decl["module"], "line": decl["line"],
        "is_prop": decl["is_prop"], "is_prop_def": decl["is_prop_def"],
        "variables": [b["name"] for b in binders if b["role"] == "variable"],
        "premises": [{"name": b["name"], "binder": b["binder"], "type": b["type"]} for b in binders if b["role"] == "premise"],
        "conclusion": decl.get("conclusion"), "conclusion_shape": decl.get("conclusion_shape"),
    }
    if with_dependencies:
        card["depends_on"] = list(decl["module_closure"])
    return card


def project_item(item: dict[str, Any]) -> dict[str, Any]:
    """`relation_evidence` 单条结果的评分用投影。轨迹（已有来源与仍缺的前提）完整保留。"""
    allowed = item["evidence_allowed"]
    out: dict[str, Any] = {
        "id": item["id"], "origin": item["origin"], "verdict": item["verdict"], "reason": item["reason"],
        "conflict_kind": item["conflict_kind"], "detail": item["detail"],
        "goal": {k: item["goal"][k] for k in ("name", "slot_id", "goal_kind")},
        "candidate": {"name": item["candidate"]["name"], "slot_id": item["candidate"]["slot_id"],
                      "withheld": bool(item["candidate"].get("withheld")),
                      "source_sha256": item["candidate"].get("source_sha256")},
        "evidence_allowed": {"count": len(allowed), "sha256": digest(allowed), "names": allowed if len(allowed) <= 8 else None},
        "hidden": item["hidden"],
        "premises": [{k: p[k] for k in ("premise", "name", "source", "type")} for p in item["premises"]],
        "open_premises": [{k: o[k] for k in ("premise", "reason", "type")} for o in item["open_premises"]],
    }
    if item["verdict"] == "supported":
        v = item["verification"]
        out |= {
            "conclusion": item["conclusion"], "method": item["method"], "direction": item["direction"],
            "requires_unfolding": item["requires_unfolding"], "relation_hint": item["relation_hint"],
            "verification": {
                "kernel_checked": v["kernel_checked"], "recompiled": v["recompiled"], "theorem": v["theorem"],
                "axioms": v["axioms"], "dependencies_sha256": v["dependencies_sha256"],
                "proof_term_sha256": text_sha256(v["proof_term"]),
            },
        }
    return out


# ---------------------------------------------------------------------------
# 证据包：现场生成、读取与核对
# ---------------------------------------------------------------------------

def _slot_view(slot: dict[str, Any]) -> dict[str, Any]:
    keys = ("slot_id", "lean_toolchain", "lean_version", "lean_githash", "mathlib_loaded")
    return {k: slot[k] for k in keys} | {"modules": [{k: m[k] for k in ("module", "path", "sha256", "role")} for m in slot["modules"]]}


def produce_bundle(slot_path: Path = SLOT, *, timeout: int = 300) -> tuple[dict[str, Any], str, dict[str, Any], dict[str, float]]:
    """现场重跑。返回 `(证据包, 可独立编译的复核源码, 展开后的请求, 计时)`；计时不进入任何摘要。

    没有槽位 Lean 时由 `LeanSlot` 抛出 `LeanUnavailable`。
    """
    with LeanSlot(slot_path, timeout=timeout) as slot:
        decls = slot.export()
        plan = build_plan(decls, slot.slot)
        request = expand_plan(plan)
        result, replay = evaluate(slot, request, decls)
        certified = slot.certify(certificate_queries())
        timing = dict(slot.timing)
        # #49 遮蔽目标检索的支持配对：按 `corpus.run` 的同一排序算出它的查询编号，供追踪时引用。
        pairs = []
        for case in load_corpus_report()["goal_directed_cases"]:
            safe = corpus.visible(decls, corpus_propositions(decls, slot.slot), case["goal"], case["withheld"])
            for hit in case["supported"]:
                pairs.append({"case_index": case["case_index"], "goal": case["goal"], "withheld": case["withheld"],
                              "candidate": hit["candidate"],
                              "query_id": f"search:{case['case_index']}:{safe.index(hit['candidate'])}"})
    items = {r["id"]: project_item(r) for r in result["results"]}

    # 需要记下陈述的声明：全部查询的目标与候选，以及轨迹里作为来源出现的可见声明。
    sources = {p["name"] for r in items.values() for p in r["premises"] if p["source"] == "visible_declaration"}
    named = {q["goal"]["name"] for q in request["queries"]} | {q["candidate"]["name"] for q in request["queries"]} | sources
    named |= {n for pair in pairs for n in (pair["goal"], pair["withheld"], pair["candidate"])}
    cards = {n: declaration_card(decls[n], with_dependencies=n in sources) for n in sorted(named) if n in decls}

    certificates = []
    for q in certificate_queries():
        c = certified[q["id"]]
        certificates.append(seal({
            "id": q["id"], "operator": "converse", "source_declaration": q["goal"], "changed_premise": q["omit_hypotheses"][0],
            "certificate_requested": q["candidate"], "class": c["class"], "certificate": c.get("certificate"),
            "certificate_axioms": c.get("axioms"), "uncertified_reason": c.get("reason"),
            "statement": c["statement"], "mutated_statement_sha256": text_sha256(c["statement"]),
        }, "certificate_sha256"))
    body = {
        "schema": BUNDLE_SCHEMA,
        "slot": _slot_view(load_slot(slot_path)),
        "relation_evidence_producer_sha256": producer(),
        "plan": plan,
        "request_sha256": digest(request),
        "result_sha256": result["result_sha256"],
        "counts": result["counts"],
        "items": items,
        "declarations": cards,
        "certificates": certificates,
        "corpus_supported_pairs": pairs,
        "replay_sha256": text_sha256(replay),
    }
    return seal(body, "bundle_sha256"), replay, request, timing


def verify_bundle(bundle: Any, slot_path: Path = SLOT) -> dict[str, Any]:
    """离线使用已提交证据包之前的全部核对。任何一项不符都拒绝使用，而不是带病评分。"""
    exact_keys(bundle, "kernel evidence bundle", {
        "schema", "slot", "relation_evidence_producer_sha256", "plan", "request_sha256", "result_sha256", "counts",
        "items", "declarations", "certificates", "corpus_supported_pairs", "replay_sha256", "bundle_sha256",
    })
    if bundle["schema"] != BUNDLE_SCHEMA or not sealed(bundle, "bundle_sha256"):
        raise ContractError("kernel evidence bundle: schema or self-digest mismatch")
    if bundle["relation_evidence_producer_sha256"] != producer():
        raise ContractError("kernel evidence bundle was produced by a different relation_evidence checker; regenerate it")
    slot = load_slot(slot_path)
    if bundle["slot"] != _slot_view(slot):
        raise ContractError("kernel evidence bundle: slot does not match research/multi_premise/slot.json")
    for m in slot["modules"]:
        if file_sha256(REPO_ROOT / m["path"]) != m["sha256"]:
            raise ContractError(f"source digest mismatch for {m['path']}; the committed kernel evidence no longer applies")
    request = expand_plan(bundle["plan"])
    if digest(request) != bundle["request_sha256"]:
        raise ContractError("kernel evidence bundle: plan does not expand to the recorded request")
    if {q["id"] for q in request["queries"]} != set(bundle["items"]):
        raise ContractError("kernel evidence bundle: results do not cover the plan")
    example = {q["id"]: q for q in load_json(EXAMPLE_REQUEST)["queries"]}
    planned = {q["id"]: q for q in bundle["plan"]["queries"]}
    for qid in REUSED_QUERIES:
        if planned.get(qid) != example[qid]:
            raise ContractError(f"kernel evidence bundle: query {qid} differs from the #49 example request")
    if not isinstance(bundle["certificates"], list):
        raise ContractError("kernel evidence bundle: certificates must be a list")
    for certificate in bundle["certificates"]:
        validate_certificate(certificate)
    return bundle


def load_bundle(path: Path = BUNDLE, slot_path: Path = SLOT) -> dict[str, Any]:
    return verify_bundle(load_json(path), slot_path)


def check_slot_extends_default(slot_path: Path = SLOT) -> None:
    """本包的槽位只在 #49 的槽位后面追加一个人工对照模块，其余固定项必须逐字相同。"""
    from research.relation_evidence.lean_slot import DEFAULT_SLOT

    ours, base = load_slot(slot_path), load_slot(DEFAULT_SLOT)
    same = all(ours[k] == base[k] for k in ("schema", "slot_id", "lean_toolchain", "lean_version", "lean_githash", "mathlib_loaded"))
    extra = ours["modules"][len(base["modules"]):]
    if not same or ours["modules"][: len(base["modules"])] != base["modules"] or [m["role"] for m in extra] != ["manual_cases"]:
        raise ContractError("research/multi_premise/slot.json must be the #49 slot plus exactly one manual_cases module")


# ---------------------------------------------------------------------------
# 评分入口使用的证据条目
# ---------------------------------------------------------------------------

def evidence_item(bundle: dict[str, Any], query_id: str) -> dict[str, Any]:
    """从证据包取一条查询的证据，并附上摘要与来源声明的依赖闭包。"""
    if query_id not in bundle["items"]:
        raise ContractError(f"no kernel evidence for query {query_id!r}")
    item = bundle["items"][query_id]
    deps = {
        p["name"]: bundle["declarations"][p["name"]]["depends_on"]
        for p in item["premises"]
        if p["source"] == "visible_declaration" and "depends_on" in bundle["declarations"].get(p["name"], {})
    }
    body = {
        "schema": EVIDENCE_SCHEMA, "provider": "relation_evidence", "item": item, "source_dependencies": deps,
        "digests": {
            "request_sha256": bundle["request_sha256"], "result_sha256": bundle["result_sha256"],
            "bundle_sha256": bundle["bundle_sha256"], "item_sha256": digest(item),
            "dependencies_sha256": item.get("verification", {}).get("dependencies_sha256"),
        },
    }
    return seal(body, "evidence_sha256")


def load_corpus_report(path: Path = CORPUS_REPORT) -> dict[str, Any]:
    """#49 已提交的语料报告。只核对自摘要与产生它的代码摘要，内容原样使用。"""
    report = load_json(path)
    body = {k: v for k, v in report.items() if k not in ("report_sha256", "timing_excluded_from_sha256")}
    if digest(body) != report.get("report_sha256"):
        raise ContractError("corpus-report.json: self-digest mismatch")
    if report.get("producer_sha256") != producer():
        raise ContractError("corpus-report.json was produced by a different relation_evidence checker")
    return report


def corpus_row_evidence(report: dict[str, Any], query_id: str, goal: str, candidate: str, hidden: list[str],
                        row: dict[str, Any], goal_conclusion: str | None) -> dict[str, Any]:
    """把 #49 语料报告里的一行（`corpus._row` 的形状）转成同一种证据条目。报告没有记录的字段写 None。

    报告行不含目标结论；`goal_conclusion` 取自同一槽位导出里目标声明的结论（目标为 `decl_type` 时
    两者是同一个表达式的打印）。
    """
    slot_id = report["slot_id"]
    item: dict[str, Any] = {
        "id": query_id, "origin": "real_corpus", "verdict": row["verdict"], "reason": row["reason"],
        "conflict_kind": None, "detail": None,
        "goal": {"name": goal, "slot_id": slot_id, "goal_kind": "decl_type"},
        "candidate": {"name": candidate, "slot_id": slot_id, "withheld": candidate in hidden, "source_sha256": None},
        "evidence_allowed": None, "hidden": hidden,
        "premises": [{k: p[k] for k in ("premise", "name", "source", "type")} for p in row.get("premises", [])],
        "open_premises": [{k: o[k] for k in ("premise", "reason", "type")} for o in row.get("open_premises", [])],
    }
    if row["verdict"] == "supported":
        item |= {
            "conclusion": goal_conclusion, "method": row["method"], "direction": row["direction"],
            "requires_unfolding": row["requires_unfolding"], "relation_hint": row["relation_hint"],
            "verification": {"kernel_checked": True, "recompiled": True, "theorem": None, "axioms": row["axioms"],
                             "dependencies_sha256": row["dependencies_sha256"], "proof_term_sha256": None},
        }
    body = {
        "schema": EVIDENCE_SCHEMA, "provider": "relation_evidence_corpus_report", "item": item, "source_dependencies": {},
        "digests": {
            "request_sha256": None, "result_sha256": None, "corpus_report_sha256": report["report_sha256"],
            "item_sha256": digest(item), "dependencies_sha256": row.get("dependencies_sha256"),
        },
    }
    return seal(body, "evidence_sha256")


CERTIFICATE_CLASSES = ("certified_invalid", "certified_true", "uncertified")
_CERTIFICATE_KEYS = {
    "id", "operator", "source_declaration", "changed_premise", "certificate_requested", "class", "certificate",
    "certificate_axioms", "uncertified_reason", "statement", "mutated_statement_sha256", "certificate_sha256",
}
_ITEM_KEYS = {"id", "origin", "verdict", "reason", "conflict_kind", "detail", "goal", "candidate", "evidence_allowed",
              "hidden", "premises", "open_premises"}
_SUPPORTED_KEYS = {"conclusion", "method", "direction", "requires_unfolding", "relation_hint", "verification"}


def _strings(value: Any, where: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
        raise ContractError(f"{where} must be a list of non-empty strings")
    return value


def validate_certificate(certificate: Any) -> dict[str, Any]:
    """倒置对照证书（证据包 `certificates` 中的一项）。字段齐全、自摘要相符、陈述摘要与陈述一致。"""
    exact_keys(certificate, "control certificate", _CERTIFICATE_KEYS)
    if not sealed(certificate, "certificate_sha256"):
        raise ContractError("control certificate: self-digest mismatch")
    if certificate["class"] not in CERTIFICATE_CLASSES:
        raise ContractError(f"control certificate: unknown class {certificate['class']!r}")
    for key in ("id", "operator", "source_declaration", "changed_premise", "statement"):
        non_empty_str(certificate[key], f"control certificate.{key}")
    if certificate["mutated_statement_sha256"] != text_sha256(certificate["statement"]):
        raise ContractError("control certificate: statement digest does not match its statement")
    return certificate


def validate_evidence(evidence: Any) -> dict[str, Any]:
    """证据条目的形状检查。字段缺失或类型不符一律 `ContractError`，不让它们在评分中途变成别的异常。"""
    exact_keys(evidence, "evidence", {"schema", "provider", "item", "source_dependencies", "digests", "evidence_sha256"})
    if evidence["schema"] != EVIDENCE_SCHEMA or not sealed(evidence, "evidence_sha256"):
        raise ContractError("evidence: schema or self-digest mismatch")
    non_empty_str(evidence["provider"], "evidence.provider")
    digests = evidence["digests"]
    if not isinstance(digests, dict) or not all(v is None or isinstance(v, str) for v in digests.values()):
        raise ContractError("evidence.digests must be an object of digests")
    item = exact_keys(evidence["item"], "evidence.item", _ITEM_KEYS, _SUPPORTED_KEYS)
    if digests.get("item_sha256") != digest(item):
        raise ContractError("evidence: item digest mismatch")
    non_empty_str(item["id"], "evidence.item.id")
    if item["verdict"] not in ("supported", "conflict", "insufficient"):
        raise ContractError(f"evidence.item.verdict {item['verdict']!r} is not a relation_evidence verdict")
    non_empty_str(item["reason"], "evidence.item.reason")
    if item["conflict_kind"] is not None and not isinstance(item["conflict_kind"], str):
        raise ContractError("evidence.item.conflict_kind must be null or a string")
    goal = exact_keys(item["goal"], "evidence.item.goal", {"name", "slot_id", "goal_kind"})
    candidate = exact_keys(item["candidate"], "evidence.item.candidate", {"name", "slot_id", "withheld", "source_sha256"})
    for where, ref in (("goal", goal), ("candidate", candidate)):
        non_empty_str(ref["name"], f"evidence.item.{where}.name")
        non_empty_str(ref["slot_id"], f"evidence.item.{where}.slot_id")
    if candidate["source_sha256"] is not None and not isinstance(candidate["source_sha256"], str):
        raise ContractError("evidence.item.candidate.source_sha256 must be null or a digest")
    _strings(item["hidden"], "evidence.item.hidden")
    for key, fields in (("premises", {"premise", "name", "source", "type"}), ("open_premises", {"premise", "reason", "type"})):
        if not isinstance(item[key], list):
            raise ContractError(f"evidence.item.{key} must be a list")
        for i, row in enumerate(item[key]):
            exact_keys(row, f"evidence.item.{key}[{i}]", fields)
            if not all(isinstance(row[f], str) for f in fields) or not row["premise"].startswith("/"):
                raise ContractError(f"evidence.item.{key}[{i}] must hold strings and a trace path starting with '/'")
    if "verification" in item and not isinstance(item["verification"], dict):
        raise ContractError("evidence.item.verification must be an object")
    for key in ("conclusion", "relation_hint", "direction", "method"):
        if item.get(key) is not None and not isinstance(item[key], str):
            raise ContractError(f"evidence.item.{key} must be a string")
    deps = evidence["source_dependencies"]
    if not isinstance(deps, dict):
        raise ContractError("evidence.source_dependencies must be an object")
    for name, closure in deps.items():
        _strings(closure, f"evidence.source_dependencies[{name}]")
    return evidence


def kernel_verified(item: dict[str, Any]) -> bool:
    """`supported` 且两次核验（内核检查、独立重编译）都在，公理只含白名单。"""
    v = item.get("verification") or {}
    return (
        item["verdict"] == "supported" and v.get("kernel_checked") is True and v.get("recompiled") is True
        and isinstance(v.get("axioms"), list) and set(v["axioms"]) <= ALLOWED_AXIOMS
    )


def premise_sources(premise_names: list[str], item: dict[str, Any] | None,
                    trace_names: list[str | None] | None = None) -> list[dict[str, Any]]:
    """逐条前提的来源，输出条数恒等于输入条数、顺序不变。

    `trace_names`：每条前提在轨迹里用的前提名，缺省就是它自己的名字（候选带声明、补证关于这条声明时）。
    自由陈述由评分入口按文本对出隐藏声明的前提名后传进来；对不出的那一条为 None，没有轨迹路径（`path` 为 None），
    有证据条目时记 `not_evaluated`。

    状态：`discharged`（有来源，附来源种类、名称与嵌套子前提）、`open`（核验器点名仍缺）、
    `not_evaluated`（核验器在别处停下，没有给出这条前提的结论）、`no_evidence`（没有证据条目）。
    """
    if len(set(premise_names)) != len(premise_names):
        raise HopError(f"duplicate premise names {premise_names}")
    if trace_names is None:
        trace_names = list(premise_names)
    used = [t for t in trace_names if t is not None]
    if len(trace_names) != len(premise_names) or len(set(used)) != len(used):
        raise HopError(f"premises {premise_names} do not map one-to-one onto trace names {trace_names}")
    out = []
    for name, trace in zip(premise_names, trace_names):
        path = None if trace is None else f"/{trace}"
        row: dict[str, Any] = {"name": name, "path": path, "status": "no_evidence"}
        if item is not None and path is None:
            row["status"] = "not_evaluated"
        elif item is not None:
            hit = [p for p in item["premises"] if p["premise"] == path]
            opened = [o for o in item["open_premises"] if o["premise"] == path]
            if len(hit) > 1 or len(opened) > 1 or (hit and opened):
                raise HopError(f"evidence {item['id']} lists premise {path} more than once")
            if hit:
                row |= {
                    "status": "discharged", "source": hit[0]["source"], "source_name": hit[0]["name"],
                    "kernel_type": hit[0]["type"],
                    "nested": [{k: p[k] for k in ("premise", "name", "source")} for p in item["premises"]
                               if p["premise"].startswith(path + "/")],
                }
            elif opened:
                row |= {"status": "open", "open_reason": opened[0]["reason"], "kernel_type": opened[0]["type"]}
            else:
                row["status"] = "not_evaluated"
        out.append(row)
    if [r["name"] for r in out] != premise_names:
        raise HopError("premise list changed while reading evidence")
    return out


def extra_trace_paths(trace_names: list[str | None], item: dict[str, Any] | None) -> list[str]:
    """轨迹里没有任何候选前提对上的顶层路径（如 iff 方向的 `/iff_lhs`、改写后的 `/after_rewrite`）。

    `trace_names` 与 `premise_sources` 的同名参数是同一份：候选前提各自在轨迹里用的前提名，对不出的为 None。
    """
    if item is None:
        return []
    top = {p["premise"] for p in item["premises"] + item["open_premises"] if p["premise"].count("/") == 1}
    return sorted(top - {f"/{n}" for n in trace_names if n is not None})
