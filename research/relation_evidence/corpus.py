"""在 #42 的同一公开语料上做前后对照，并对真实正例跑负对照。

三组结果分开报告，互不相加：
- `original_blind`：#34 的原始候选，保持遮蔽；分母与 #42 相同。
- `original_unblinded`：同一批候选，解除对隐藏声明陈述的遮蔽。仅作诊断，不是盲重建。
- `goal_directed_blind`：保持遮蔽，只用安全可见声明为同一批目标检索可用定理。候选集不同，单列。
"""

from __future__ import annotations

import hashlib
import time
from collections import Counter
from pathlib import Path
from typing import Any

from .contract import REQUEST_SCHEMA, ContractError, digest, load_json
from .engine import count, evaluate
from .export_candidates import CANDIDATES_SCHEMA
from .followup import first_missing
from .lean_slot import HERE, LeanSlot, producer
from .matcher import structural_match

DEFAULT_CANDIDATES = HERE / "data" / "e1-candidates-be00a46.json"
REPORT_SCHEMA = "pm725.relation-evidence.corpus-report/v1"
BUDGET = {"max_depth": 1, "max_heartbeats_k": 20_000}


def load_candidates(path: Path = DEFAULT_CANDIDATES) -> dict[str, Any]:
    data = load_json(path)
    body = {k: v for k, v in data.items() if k != "candidates_sha256"}
    if data.get("schema") != CANDIDATES_SCHEMA or digest(body) != data.get("candidates_sha256"):
        raise ContractError("candidate file schema or digest mismatch")
    found = [x for c in data["cases"] for x in c["candidates"]]
    actual = {"cases": len(data["cases"]), "candidates": len(found), "v4_blocked": sum(x["v4_blocked"] for x in found)}
    if data["totals"] != actual:
        raise ContractError(f"candidate totals {data['totals']} do not match the listed cases {actual}")
    return data


def visible(decls: dict[str, Any], corpus: set[str], *withheld: str) -> list[str]:
    """去掉 `withheld` 本身、写在它们证明内部的部分，以及传递依赖到这些的全部声明。"""
    bad = {n for n in decls if any(n == w or n.startswith(w + ".") for w in withheld)}
    return sorted(n for n in corpus if n not in bad and not bad & set(decls[n]["module_closure"]))


def _query(slot_id: str, qid: str, goal: str, candidate: str, evidence: list[str] = (), hidden: list[str] = ()) -> dict:
    return {
        "id": qid, "origin": "real_corpus",
        "goal": {"kind": "decl_type", "name": goal, "slot_id": slot_id},
        "candidate": {"name": candidate, "slot_id": slot_id},
        "evidence": [{"name": e, "slot_id": slot_id} for e in evidence], "hidden": list(hidden), "budget": BUDGET,
    }


def _row(r: dict[str, Any]) -> dict[str, Any]:
    keep = ("verdict", "reason", "method", "direction", "requires_unfolding", "relation_hint", "premises", "open_premises")
    row = {k: r[k] for k in keep if r.get(k) not in (None, [])}
    if "premises" in row:
        row["premises"] = [{k: p[k] for k in ("premise", "type", "source", "name")} for p in row["premises"]]
    if r["verdict"] == "supported":
        row["axioms"] = r["verification"]["axioms"]
        row["dependencies_sha256"] = r["verification"]["dependencies_sha256"]
    else:
        row["first_missing"] = first_missing(r)
    return row


def _expand(cases: list[dict], by_case: dict[int, dict]) -> dict[str, Any]:
    """同一收口边被多个候选共享：同时给出去重边数和原始候选数。"""
    per_edge = Counter(by_case[c["case_index"]]["verdict"] for c in cases)
    per_cand = Counter()
    reasons = Counter()
    for c in cases:
        r = by_case[c["case_index"]]
        per_cand[r["verdict"]] += len(c["candidates"])
        reasons[f"{r['verdict']}:{r['reason']}"] += len(c["candidates"])
    zero = {"supported": 0, "conflict": 0, "insufficient": 0}
    return {
        "candidates": sum(per_cand.values()), "candidate_verdicts": zero | dict(per_cand),
        "candidate_reasons": dict(sorted(reasons.items())),
        "distinct_edges": len(cases), "edge_verdicts": zero | dict(per_edge),
    }


def _matrix(rows: list[dict[str, Any]]) -> dict[str, Any]:
    compared = [r for r in rows if r["structural_match"] is not None]
    return {
        "pairs": len(compared), "distinct_pairs": len({(r["goal"]["name"], r["candidate"]["name"]) for r in compared}),
        "matrix": dict(sorted(Counter(f"A_{r['structural_match']['status']}/B_{r['verdict']}" for r in compared).items())),
    }


def run(slot: LeanSlot, data: dict[str, Any]) -> tuple[dict[str, Any], str, dict[str, Any], dict[str, Any]]:
    """返回 `(报告, 正例复核源码, 原始边的诊断请求, 该请求的结果)`；后两项用于生成后续问题草稿。"""
    decls = slot.export()
    slot_id = slot.slot["slot_id"]
    # 没有源码行号的是 Lean 自动生成的声明（如 `mk.inj`、`sub.eq_1`），不算语料。
    corpus = {
        n for n, d in decls.items()
        if d["is_prop"] and d["line"] is not None and slot.sources[d["module"]]["role"] == "corpus"
    }
    cases = data["cases"]
    for c in cases:
        for cand in c["candidates"]:
            if cand["to"] != c["hidden"] or cand["backward_chain"] != [c["goal"]]:
                raise ContractError(f"{cand['candidate_id']}: only single-step closing edges are supported")

    queries = []
    for c in cases:
        i, hidden, goal = c["case_index"], c["hidden"], c["goal"]
        queries.append(_query(slot_id, f"blind:{i}", goal, hidden, hidden=[hidden]))
        queries.append(_query(slot_id, f"open:{i}", goal, hidden, visible(decls, corpus, goal)))
        safe = visible(decls, corpus, goal, hidden)
        queries += [_query(slot_id, f"search:{i}:{k}", goal, n, safe, [hidden]) for k, n in enumerate(safe)]
    result, source = evaluate(slot, {"schema": REQUEST_SCHEMA, "slot_id": slot_id, "queries": queries}, decls)
    by_id = {r["id"]: r for r in result["results"]}

    blind = {c["case_index"]: by_id[f"blind:{c['case_index']}"] for c in cases}
    opened = {c["case_index"]: by_id[f"open:{c['case_index']}"] for c in cases}
    rows, search_rows = [], []
    for c in cases:
        i = c["case_index"]
        rows.append({"case_index": i, "hidden": c["hidden"], "goal": c["goal"], "candidates": len(c["candidates"]),
                     "blind": _row(blind[i]), "unblinded": _row(opened[i])})
        found = [r for r in result["results"] if r["id"].startswith(f"search:{i}:")]
        near = [r for r in found if r["reason"] == "open_premises" and len(r["open_premises"]) == 1]
        search_rows.append({
            "case_index": i, "goal": c["goal"], "withheld": c["hidden"], "searched": len(found),
            "verdicts": count(found)["reasons"],
            "supported": [{"candidate": r["candidate"]["name"]} | _row(r) for r in found if r["verdict"] == "supported"],
            "one_premise_short": sorted(r["candidate"]["name"] for r in near),
            "rewritable_once": sorted(r["candidate"]["name"] for r in found if r["reason"] == "open_after_rewrite"),
        })

    compared = [r for r in result["results"] if r["structural_match"] is not None]
    start = time.perf_counter()
    for r in compared:
        structural_match(decls[r["candidate"]["name"]], decls[r["goal"]["name"]])
    matcher_seconds = time.perf_counter() - start
    searched = [r for r in result["results"] if r["id"].startswith("search:")]
    controls, control_seconds = _controls(slot, decls, corpus, result["results"])
    body = {
        "schema": REPORT_SCHEMA, "producer_sha256": producer(), "slot_id": slot_id, "lean_version": slot.slot["lean_version"],
        "amplifier_commit": data["amplifier_commit"], "candidates_sha256": data["candidates_sha256"],
        "corpus_propositions": len(corpus),
        "before": {"source": "#34 V4", **data["totals"], "scorable": data["totals"]["candidates"] - data["totals"]["v4_blocked"]},
        "after": {
            "original_blind": _expand(cases, blind),
            "original_unblinded_diagnostic_only": _expand(cases, opened),
            "goal_directed_blind": {
                "cases": len(cases), "distinct_goals": len({c["goal"] for c in cases}),
                "cases_with_support": sum(bool(r["supported"]) for r in search_rows),
                "distinct_pairs": len({(r["goal"]["name"], r["candidate"]["name"]) for r in searched}),
                "pairs": count(searched),
            },
        },
        "reconstruction_successes": 0,
        "v4_unchanged": True,
        "manual_inputs": {
            "corpus_annotations": 0, "corpus_evidence_lemmas": 0,
            "control_certificates": len({v["certificate"] for v in controls["variants"]} - {None}),
        },
        "method_comparison": {
            "goal_directed_blind": _matrix(searched),
            "original_unblinded_diagnostic_only": _matrix(list(opened.values())),
            "note": "A 只看目标自身假设且不展开定义；B 还会改写一次，并可使用允许的可见声明。A 从不单独产生 supported。",
        },
        "negative_controls": controls, "cases": rows, "goal_directed_cases": search_rows,
    }
    timing = result["timing_excluded_from_sha256"] | {
        "matcher_seconds": round(matcher_seconds, 4), "negative_controls_seconds": round(control_seconds, 3),
    }
    report = body | {"report_sha256": digest(body), "timing_excluded_from_sha256": timing}
    edges = {"schema": REQUEST_SCHEMA, "slot_id": slot_id, "queries": [q for q in queries if q["id"].startswith("open:")]}
    return report, source, edges, result | {"request_sha256": digest(edges), "results": list(opened.values())}


CERTIFICATES = "Parity725.ControlCertificates"


def score(variants: list[dict[str, Any]]) -> dict[str, Any]:
    """按算子计分。只有陈述已被证伪的变异体才进入数学误收的分母。

    接受 `certified_true` 是正确的；`uncertified` 不能支持任何一边，单列。
    没有已证伪样本的算子记 `not_measured`，而不是 0 误收。
    """
    out = {}
    for op in sorted({v["operator"] for v in variants}):
        by = {c: [v for v in variants if v["operator"] == op and v["class"] == c]
              for c in ("certified_invalid", "certified_true", "uncertified")}
        accepted = {c: sum(bool(v["accepted_by"]) for v in vs) for c, vs in by.items()}
        out[op] = {
            **{c: len(vs) for c, vs in by.items()},
            "distinct_certified_invalid": len({v["mutated_statement_sha256"] for v in by["certified_invalid"]}),
            "false_accepts": accepted["certified_invalid"] if by["certified_invalid"] else None,
            "measurement_status": "measured" if by["certified_invalid"] else "not_measured",
            "correct_accepts_on_certified_true": accepted["certified_true"],
            "accepts_on_uncertified": accepted["uncertified"],
        }
    return out


def _controls(slot: LeanSlot, decls: dict, corpus: set[str], results: list[dict]) -> tuple[dict, float]:
    """两组对照，分开计分。

    数学对照改动陈述本身：对每个改动后的陈述先看证书，再看是否被接受。
    规则对照不改陈述，只破坏来源条件：目标可能仍为真，接受它是违规，不是数学误收。
    """
    start = time.monotonic()
    slot_id = slot.slot["slot_id"]
    positives = [r for r in results if r["verdict"] == "supported"]
    raw, wrong_slot = [], []
    removed: dict[str, str] = {}
    variants: dict[str, dict[str, Any]] = {}

    def variant(op: str, kind: str, source: str, premise: str) -> str:
        key = f"{op}:{source}:{premise}"
        certificate = f"{CERTIFICATES}.{op}__{source.rsplit('.', 1)[-1]}__{premise}"
        variants.setdefault(key, {
            "query": {"id": key, "goal_kind": kind, "goal": source, "candidate": certificate, "omit_hypotheses": [premise]},
            "operator": op, "source": source, "premise": premise, "attempts": {},
        })
        return key

    def attempt(key: str, candidate: str, evidence: list[str], hidden: list[str]) -> None:
        qid = f"{key}|{len(variants[key]['attempts'])}"
        variants[key]["attempts"][qid] = candidate
        raw.append(variants[key]["query"] | {
            "id": qid, "candidate": candidate, "evidence": evidence, "hidden": hidden, **BUDGET})

    # 反转 `P → C` 得到 `C → P`，用语料中的每一条命题去试，而不只是原定理。
    for n in sorted(corpus):
        for b in decls[n]["binders"]:
            if b["role"] == "premise":
                key = variant("converse", "converse_control", n, b["name"])
                for candidate in sorted(corpus):
                    attempt(key, candidate, [], [])
    for k, r in enumerate(positives):
        goal, cand, evidence, hidden = r["goal"]["name"], r["candidate"]["name"], r["evidence_allowed"], r["hidden"]
        base = {"goal_kind": "decl_type", "goal": goal, "candidate": cand, "evidence": evidence, "hidden": hidden, **BUDGET}
        for p in sorted({p["name"] for p in r["premises"] if p["source"] == "local_hypothesis"}):
            attempt(variant("drop_premise", "decl_type", goal, p), cand, evidence, hidden)
        for p in sorted({p["name"] for p in r["premises"] if p["source"] == "visible_declaration"}):
            # 连同传递依赖它的声明一起移除，模拟补证缺失。
            rest = [e for e in evidence if e != p and p not in decls[e]["module_closure"]]
            raw.append(base | {"id": f"drop_evidence:{k}:{p}", "evidence": rest})
            removed[f"drop_evidence:{k}:{p}"] = p
        inner = sorted(set(decls[cand]["module_closure"]) & corpus)
        if inner:
            raw.append(base | {"id": f"hidden_dependency:{k}", "hidden": [inner[0]], "evidence": []})
        q = _query(slot_id, f"wrong_slot:{k}", goal, cand, evidence, hidden)
        q["candidate"]["slot_id"] = "v4.34.1_mathlib-d13f23b7"
        wrong_slot.append(q)
    checked = slot.check(raw) if raw else {}
    if wrong_slot:
        doc, _ = evaluate(slot, {"schema": REQUEST_SCHEMA, "slot_id": slot_id, "queries": wrong_slot}, decls)
        checked |= {r["id"]: r for r in doc["results"]}
    broken = sorted(q for q, r in checked.items() if r["reason"] in ("checker_error", "process_timeout", "budget_exhausted"))
    if broken:
        raise RuntimeError(f"controls did not reach a verdict and prove nothing: {broken[:5]}")

    certified = slot.certify([v["query"] for v in variants.values()]) if variants else {}
    rows = []
    for key, v in sorted(variants.items()):
        c = certified[key]
        rows.append({
            "id": key, "operator": v["operator"], "source_positive": v["source"], "changed_premise": v["premise"],
            "statement": c["statement"],
            "mutated_statement_sha256": hashlib.sha256(c["statement"].encode("utf-8")).hexdigest(),
            "class": c["class"], "certificate": c.get("certificate"), "certificate_axioms": c.get("axioms"),
            "uncertified_reason": c.get("reason"), "attempts": len(v["attempts"]),
            "accepted_by": sorted({cand for q, cand in v["attempts"].items() if checked[q]["verdict"] == "supported"}),
            "attempt_reasons": dict(sorted(Counter(
                f"{checked[q]['verdict']}:{checked[q]['reason']}" for q in v["attempts"]).items())),
        })
    policy: dict[str, list[tuple[bool, dict]]] = {}
    for qid, r in checked.items():
        if "|" not in qid:
            # 删去补证后若另有合规来源，那是合法的替代证明；只有证明项仍用到被删声明才算违规。
            # 间接依赖它的补证已一并移除，候选自己证明里的依赖不算，因此只看直接引用。
            allowed = qid in removed and removed[qid] not in r.get("direct_constants", [])
            policy.setdefault(qid.split(":")[0], []).append((r["verdict"] == "supported" and not allowed, r))
    by_group = Counter("diagnostic" if r["id"].startswith("open:") else "blind" for r in positives)
    return {
        "positives": len(positives), "positives_by_group": dict(sorted(by_group.items())),
        "mathematical": score(rows),
        "policy": {
            name: {"total": len(rs), "wrongly_accepted": sum(bad for bad, _ in rs),
                   "reasons": dict(sorted(Counter(f"{r['verdict']}:{r['reason']}" for _, r in rs).items()))}
            for name, rs in sorted(policy.items())
        },
        "note": "certified_true 只表示改动后的陈述可证，不声称它与原命题等价。",
        "variants": rows,
    }, time.monotonic() - start
