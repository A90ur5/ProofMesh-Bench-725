"""在 #42 的同一公开语料上做前后对照，并对真实正例跑负对照。

三组结果分开报告，互不相加：
- `original_blind`：#34 的原始候选，保持遮蔽；分母与 #42 相同。
- `original_unblinded`：同一批候选，解除对隐藏声明陈述的遮蔽。仅作诊断，不是盲重建。
- `goal_directed_blind`：保持遮蔽，只用安全可见声明为同一批目标检索可用定理。候选集不同，单列。
"""

from __future__ import annotations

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
    controls, control_seconds = _controls(slot, decls, corpus, cases, result["results"])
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
        "manual_inputs": {"annotations": 0, "lemmas": 0},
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


def _controls(slot: LeanSlot, decls: dict, corpus: set[str], cases: list[dict], results: list[dict]) -> tuple[dict, float]:
    """两类对照，任何一条仍为 `supported` 都是误收。

    一类对每个真实正例逐一破坏一个必要条件；另一类把语料中带前提的定理逐条反转，检验方向。
    """
    start = time.monotonic()
    slot_id = slot.slot["slot_id"]
    positives = [r for r in results if r["verdict"] == "supported"]
    raw, contract, kind = [], [], {}
    for k, r in enumerate(positives):
        goal, cand = r["goal"]["name"], r["candidate"]["name"]
        base = {
            "goal_kind": "decl_type", "goal": goal, "candidate": cand,
            "evidence": r["evidence_allowed"], "hidden": r["hidden"], **BUDGET,
        }
        for p in {p["name"] for p in r["premises"] if p["source"] == "local_hypothesis"}:
            raw.append(base | {"id": f"drop_premise:{k}:{p}", "omit_hypotheses": [p]})
        for p in {p["name"] for p in r["premises"] if p["source"] == "visible_declaration"}:
            # 连同传递依赖它的声明一起移除，模拟补证缺失。
            rest = [e for e in base["evidence"] if e != p and p not in decls[e]["module_closure"]]
            raw.append(base | {"id": f"drop_evidence:{k}:{p}", "evidence": rest})
        inner = sorted(set(decls[cand]["module_closure"]) & corpus)
        if inner:
            raw.append(base | {"id": f"hidden_dependency:{k}", "hidden": [inner[0]], "evidence": []})
        q = _query(slot_id, f"wrong_slot:{k}", goal, cand, r["evidence_allowed"], r["hidden"])
        q["candidate"]["slot_id"] = "v4.34.1_mathlib-d13f23b7"
        contract.append(q)
    # 反转 `P → C` 得到目标 `C → P`，再试图用原定理去证。目标名就是候选名，因此不走目标依赖检查。
    for n in sorted(corpus):
        for p in [b["name"] for b in decls[n].get("binders", []) if b["role"] == "premise"]:
            raw.append({
                "id": f"converse:{n}:{p}", "goal_kind": "converse_control", "goal": n, "candidate": n,
                "omit_hypotheses": [p], "evidence": [], "hidden": [], **BUDGET,
            })
    checked = slot.check(raw) if raw else {}
    if contract:
        doc, _ = evaluate(slot, {"schema": REQUEST_SCHEMA, "slot_id": slot_id, "queries": contract}, decls)
        checked |= {r["id"]: r for r in doc["results"]}
    for qid, r in checked.items():
        kind.setdefault(qid.split(":")[0], []).append((qid, r))
    broken = sorted(q for q, r in checked.items() if r["reason"] in ("checker_error", "process_timeout", "budget_exhausted"))
    if broken:
        raise RuntimeError(f"controls did not reach a verdict and prove nothing: {broken[:5]}")
    out = {
        name: {
            "total": len(rs), "false_accepts": sum(r["verdict"] == "supported" for _, r in rs),
            "reasons": dict(sorted(Counter(f"{r['verdict']}:{r['reason']}" for _, r in rs).items())),
            "accepted_ids": sorted(q for q, r in rs if r["verdict"] == "supported"),
        }
        for name, rs in sorted(kind.items())
    }
    total = {"total": len(checked), "false_accepts": sum(v["false_accepts"] for v in out.values())}
    by_group = Counter("diagnostic" if r["id"].startswith("open:") else "blind" for r in positives)
    return {"positives": len(positives), "positives_by_group": dict(sorted(by_group.items())), **total, "by_kind": out}, time.monotonic() - start
