"""把请求变成带证据的结果：版本检查 → 方案 A 诊断 → 方案 B 内核核验 → 独立重编译。"""

from __future__ import annotations

from collections import Counter
from typing import Any

from .contract import DEFAULT_BUDGET, RESULT_SCHEMA, digest, validate_request
from .lean_slot import LeanSlot, producer
from .matcher import structural_match

ALLOWED_AXIOMS = {"propext", "Classical.choice", "Quot.sound"}


def relation_hint(method: str, direction: str, requires_unfolding: bool) -> str:
    """仅供人工和 #35 参考。不会写回图谱，V4 看到的关系仍是 unspecified。"""
    if method == "rewrite":
        return "equational_rewrite"
    if direction in ("iff_mp", "iff_mpr"):
        return "iff_direction"
    if requires_unfolding:
        return "definitional_unfolding"
    if direction == "eq_symm":
        return "equality_symmetry"
    return "one_step_application"


def _location(slot: LeanSlot, decls: dict[str, Any], name: str) -> dict[str, Any]:
    d = decls.get(name)
    if d is None:
        # 不在槽位模块中的声明来自 Lean 自带库，其版本由工具链提交哈希固定。
        return {"name": name, "slot_id": slot.slot["slot_id"], "known": False, "toolchain_githash": slot.slot["lean_githash"]}
    m = slot.sources[d["module"]]
    return {
        "name": name, "slot_id": slot.slot["slot_id"], "known": True, "kind": d["kind"], "module": d["module"],
        "path": m["path"], "line": d["line"], "source_sha256": m["sha256"], "type": d["type"],
    }


# 命中这些原因时不输出候选的陈述、位置，也不做结构匹配：
# 前两类来自别的版本，后两类会把隐藏答案的陈述印出来。
UNREADABLE = {
    "slot_mismatch", "source_version_mismatch", "source_version_unverifiable",
    "candidate_statement_withheld", "hidden_dependency", "hidden_statement_restated",
}


def _version_problem(slot: LeanSlot, decls: dict[str, Any], q: dict[str, Any], slot_id: str) -> tuple[str, str, list] | None:
    refs = [q["goal"], q["candidate"], *q.get("evidence", [])]
    want = slot.slot["slot_id"]
    bad = sorted({f"{r['name']}@{r['slot_id']}" for r in refs if r["slot_id"] != want})
    if slot_id != want:
        bad.insert(0, f"request@{slot_id}")
    if bad:
        return "conflict", "slot_mismatch", bad
    for r in refs:
        if not r.get("source_sha256"):
            continue
        d = decls.get(r["name"])
        if d is None:
            return "insufficient", "source_version_unverifiable", [r["name"]]
        if r["source_sha256"] != slot.sources[d["module"]]["sha256"]:
            return "conflict", "source_version_mismatch", [r["name"]]
    return None


def evaluate(slot: LeanSlot, request: dict[str, Any], decls: dict[str, Any] | None = None) -> tuple[dict[str, Any], str]:
    """返回 `(结果文档, 可独立编译的 Lean 复核源码)`。"""
    validate_request(request)
    decls = decls if decls is not None else slot.export()
    raw: dict[str, dict[str, Any]] = {}
    to_check = []
    for q in request["queries"]:
        problem = _version_problem(slot, decls, q, request["slot_id"])
        if problem:
            verdict, reason, detail = problem
            raw[q["id"]] = {"verdict": verdict, "reason": reason, "detail": detail,
                            "conflict_kind": "policy" if verdict == "conflict" else None}
            continue
        to_check.append({
            "id": q["id"], "goal_kind": q["goal"]["kind"], "goal": q["goal"]["name"],
            "candidate": q["candidate"]["name"], "evidence": [e["name"] for e in q.get("evidence", [])],
            "hidden": q.get("hidden", []), **DEFAULT_BUDGET, **q.get("budget", {}),
        })
    if to_check:
        raw.update(slot.check(to_check))
    ok = [(q["id"], q["goal"], raw[q["id"]]) for q in request["queries"]
          if raw[q["id"]]["verdict"] == "supported"]
    replayed, source = slot.replay(ok)

    results = []
    for q in request["queries"]:
        r = raw[q["id"]]
        verdict, reason = r["verdict"], r["reason"]
        replay = replayed.get(q["id"])
        if verdict == "supported":
            # 两次核验都通过、公理集合一致且在白名单内，才算有证据支持。
            if not replay["ok"]:
                verdict, reason = "insufficient", "replay_failed"
            elif sorted(replay["axioms"]) != r["axioms"] or not set(r["axioms"]) <= ALLOWED_AXIOMS:
                verdict, reason = "insufficient", "replay_axiom_mismatch"
        withheld = reason in UNREADABLE or q["candidate"]["name"] in q.get("hidden", [])
        cand, goal = decls.get(q["candidate"]["name"]), decls.get(q["goal"]["name"])
        structural = None
        readable = goal and goal["is_prop" if q["goal"]["kind"] == "decl_type" else "is_prop_def"]
        if not withheld and cand and cand["is_prop"] and readable:
            structural = structural_match(cand, goal)
        candidate = _location(slot, decls, q["candidate"]["name"])
        if withheld:
            candidate = {k: q["candidate"][k] for k in ("name", "slot_id", "source_sha256") if k in q["candidate"]}
            candidate["withheld"] = True
        item: dict[str, Any] = {
            "id": q["id"], "origin": q["origin"], "verdict": verdict, "reason": reason,
            "conflict_kind": r.get("conflict_kind"), "detail": r.get("detail"),
            "goal": _location(slot, decls, q["goal"]["name"]) | {"goal_kind": q["goal"]["kind"]},
            "candidate": candidate,
            "evidence_allowed": [e["name"] for e in q.get("evidence", [])],
            "hidden": q.get("hidden", []),
            "substitution": r.get("substitution", []),
            "conclusion": r.get("conclusion") or r.get("goal_conclusion"),
            "candidate_conclusion": r.get("candidate_conclusion"),
            "premises": [
                p | ({"location": _location(slot, decls, p["name"])} if p["source"] == "visible_declaration" else {})
                for p in r.get("premises", [])
            ],
            "open_premises": r.get("open_premises", []),
            "structural_match": structural,
            # 局部应用成立不等于降难；V4/V5 由 #34 原检查器决定。
            "v4_relation": "unspecified",
            "counts_as_reconstruction": False,
        }
        if verdict == "supported":
            item["relation_hint"] = relation_hint(r["method"], r["direction"], r["requires_unfolding"])
            item |= {k: r[k] for k in ("method", "direction", "requires_unfolding")}
            item["verification"] = {
                "kernel_checked": True, "recompiled": True, "theorem": replay["theorem"], "axioms": r["axioms"],
                "direct_constants": r["direct_constants"], "dependencies": r["dependencies"],
                "dependencies_sha256": digest(r["dependencies"]), "proof_term": r["proof_term"],
            }
        results.append(item)
    body = {
        "schema": RESULT_SCHEMA, "request_sha256": digest(request), "producer_sha256": producer(),
        "slot": {k: slot.slot[k] for k in ("slot_id", "lean_toolchain", "lean_version", "lean_githash", "mathlib_loaded")}
        | {"modules": [{k: m[k] for k in ("module", "path", "sha256", "role")} for m in slot.slot["modules"]]},
        "counts": count(results), "results": results,
    }
    timing = dict(slot.timing) | {"max_heartbeats": max((r.get("heartbeats") or 0 for r in raw.values()), default=0)}
    return body | {"result_sha256": digest(body), "timing_excluded_from_sha256": timing}, source


def count(results: list[dict[str, Any]]) -> dict[str, Any]:
    by = Counter(r["verdict"] for r in results)
    return {
        "total": len(results),
        **{v: by.get(v, 0) for v in ("supported", "conflict", "insufficient")},
        "reasons": dict(sorted(Counter(f"{r['verdict']}:{r['reason']}" for r in results).items())),
    }
