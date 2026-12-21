"""#26 M3-2：把真实 `pm-atlas` 图谱 JSON 转为可供双向组合搜索的 `TheoremNode` 有向图，并在真实语料上运行
`E1_real_atlas` 隐藏中间声明盲重建。

依赖字段：`pm-atlas` schema v2 的 `AtlasEntry.referenced_decls`（去重排序的源码表层标识符，未做名字解析）。

- 名字解析（确定性，仅用图谱自身信息）：按 Lean 词法作用域近似依次尝试
  “当前命名空间由长到短的前缀 + 标识符”→“`open` 命名空间 + 标识符”→“原样全名”；
  仍未命中时逐段剥离尾部投影（如 `foo.mpr`、`h.symm`）。自身引用剔除；解析不到的记为外部引用。
- 缺失 `referenced_decls` 字段（旧 schema v1 图谱）时默认 fail-closed 抛出 `AtlasGraphError`；
  仅在显式 `allow_missing_references=True` 时降级，并在输出中标记 `degraded=True`，
  降级图谱不得用于 `E1_real_atlas` 计量（不会被静默当作“无依赖”）。
- 每个节点保留 `slot_id`、显式/隐式假设、`primitive_only`、`non_primitive_symbols` 与签名三元组；
  所有跨槽依赖边自动运行 `V5`（`check_cross_slot_bridge`），`cross_slot_unaligned` 的边显式标记阻断。
"""

from __future__ import annotations

import random
from collections import deque
from pathlib import Path
from typing import Any

from .core_metrics import make_metric
from .discovery import TheoremNode, discover_routes
from .ir import canonical_json_bytes, load_json_bounded, sha256_hex
from .replay_bench import DEFAULT_FORBIDDEN_LEAK_TERMS, anonymize_proof_graph, audit_reasoning_trajectory
from .tier2_audit import check_cross_slot_bridge

GRAPH_SCHEMA = "pm-amplifier/atlas-graph/v1"
E1_REAL_ATLAS_DATASET_PREFIX = "E1_real_atlas"
MAX_ATLAS_BYTES = 256 * 1024 * 1024
SUPPORTED_ATLAS_SCHEMAS = (1, 2)
FACT_PREFIX = "decl:"
HIDEABLE_KINDS = ("theorem", "lemma")
CORPUS_KINDS = ("real", "synthetic")


class AtlasGraphError(ValueError):
    """图谱输入不合法或缺失必要字段（fail-closed）。"""


def fact_of(qualified_name: str) -> str:
    return FACT_PREFIX + qualified_name


def _str_list(entry: dict[str, Any], key: str) -> list[str]:
    val = entry.get(key, [])
    if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
        raise AtlasGraphError(f"atlas entry {entry.get('id')!r} field {key!r} must be a list of strings")
    return list(val)


def _validate_atlas(atlas: Any) -> list[dict[str, Any]]:
    if not isinstance(atlas, dict):
        raise AtlasGraphError("atlas root must be a JSON object")
    sv = atlas.get("schema_version")
    if sv not in SUPPORTED_ATLAS_SCHEMAS:
        raise AtlasGraphError(f"unsupported atlas schema_version: {sv!r}")
    entries = atlas.get("entries")
    if not isinstance(entries, list):
        raise AtlasGraphError("atlas.entries must be a list")
    seen_ids: set[str] = set()
    for e in entries:
        if not isinstance(e, dict):
            raise AtlasGraphError("atlas entry must be an object")
        for key in ("id", "slot_id", "qualified_name", "decl_name", "kind"):
            if not isinstance(e.get(key), str) or not e.get(key):
                raise AtlasGraphError(f"atlas entry missing string field {key!r}")
        if e["id"] in seen_ids:
            raise AtlasGraphError(f"duplicate atlas entry id {e['id']!r}")
        seen_ids.add(e["id"])
        if not isinstance(e.get("primitive_only"), bool):
            raise AtlasGraphError(f"atlas entry {e['id']!r} primitive_only must be bool")
    return entries


def load_atlas(path: str | Path, *, max_bytes: int = MAX_ATLAS_BYTES) -> dict[str, Any]:
    """严格加载图谱 JSON（拒绝符号链接、超限、重复键、NaN/Infinity）。"""
    return load_json_bounded(Path(path), max_bytes=max_bytes)


def _resolve_ref(
    ref: str,
    entry: dict[str, Any],
    qual_index: dict[str, list[dict[str, Any]]],
) -> dict[str, Any] | None:
    namespace = entry.get("namespace") or ""
    opens = [o for o in (entry.get("opens") or []) if isinstance(o, str)]
    ns_parts = [p for p in namespace.split(".") if p]
    ref_parts = [p for p in ref.split(".") if p]
    # 尾部投影逐段剥离：先尝试完整标识符，再尝试去掉末段。
    for cut in range(len(ref_parts), 0, -1):
        base = ".".join(ref_parts[:cut])
        candidates: list[str] = []
        for i in range(len(ns_parts), 0, -1):
            candidates.append(".".join(ns_parts[:i]) + "." + base)
        for o in opens:
            candidates.append(o + "." + base)
        candidates.append(base)
        for cand in candidates:
            hits = qual_index.get(cand)
            if not hits:
                continue
            same_slot = [h for h in hits if h["slot_id"] == entry["slot_id"]]
            pool = same_slot or hits
            if len(pool) == 1:
                return pool[0]
            # 同名多义（跨槽或同槽重复声明）无法唯一解析 → 视为外部引用，不臆造依赖。
            return None
    return None


def build_theorem_graph(
    atlas: dict[str, Any],
    *,
    allow_missing_references: bool = False,
    slots: list[str] | None = None,
) -> dict[str, Any]:
    """生成有向依赖图：节点 = 声明，边 = “被引用声明 → 引用者”；跨槽边自动运行 `V5`。"""
    entries = _validate_atlas(atlas)
    if slots:
        wanted = set(slots)
        entries = [e for e in entries if e["slot_id"] in wanted]
    missing = [e["id"] for e in entries if "referenced_decls" not in e]
    degraded = False
    if missing:
        if not allow_missing_references:
            raise AtlasGraphError(
                f"{len(missing)} atlas entries lack referenced_decls (atlas schema v1?); "
                "rebuild with pm-atlas >= 0.2.0 or pass allow_missing_references=True to degrade explicitly"
            )
        degraded = True

    qual_index: dict[str, list[dict[str, Any]]] = {}
    for e in entries:
        qual_index.setdefault(e["qualified_name"], []).append(e)

    deps: dict[str, list[str]] = {}
    externals: dict[str, list[str]] = {}
    for e in entries:
        resolved: set[str] = set()
        ext: set[str] = set()
        refs = _str_list(e, "referenced_decls") if "referenced_decls" in e else []
        for ref in refs:
            hit = _resolve_ref(ref, e, qual_index)
            if hit is None:
                ext.add(ref)
            elif hit["id"] != e["id"]:
                resolved.add(hit["id"])
        deps[e["id"]] = sorted(resolved)
        externals[e["id"]] = sorted(ext)

    by_id = {e["id"]: e for e in entries}
    nodes: list[dict[str, Any]] = []
    theorem_nodes: list[TheoremNode] = []
    for e in sorted(entries, key=lambda x: x["id"]):
        triple = e.get("triple") if isinstance(e.get("triple"), dict) else {}
        nps = _str_list(e, "non_primitive_symbols")
        triple = dict(triple)
        triple.setdefault("non_primitive_symbols", nps)
        tn = TheoremNode(
            node_id=e["id"],
            slot_id=e["slot_id"],
            qualified_name=e["qualified_name"],
            premises=tuple(sorted(fact_of(by_id[d]["qualified_name"]) for d in deps[e["id"]])),
            conclusion=fact_of(e["qualified_name"]),
            assumptions=tuple(_str_list(e, "all_assumptions")),
            primitive_only=bool(e["primitive_only"]),
            triple=triple,
        )
        theorem_nodes.append(tn)
        d = tn.to_dict()
        d.update(
            {
                "kind": e["kind"],
                "rel_path": e.get("rel_path"),
                "line_no": e.get("line_no"),
                "explicit_assumptions": _str_list(e, "explicit_assumptions"),
                "implicit_scope_assumptions": _str_list(e, "implicit_scope_assumptions"),
                "non_primitive_symbols": nps,
                "has_sorry": bool(e.get("has_sorry", False)),
                "dependency_node_ids": deps[e["id"]],
                "external_refs": externals[e["id"]],
                "references_available": "referenced_decls" in e,
            }
        )
        nodes.append(d)

    edges: list[dict[str, Any]] = []
    for e in sorted(entries, key=lambda x: x["id"]):
        for dep in deps[e["id"]]:
            src = by_id[dep]
            edge: dict[str, Any] = {"from": dep, "to": e["id"], "cross_slot": src["slot_id"] != e["slot_id"]}
            if edge["cross_slot"]:
                v5 = check_cross_slot_bridge(src, e)
                edge["v5"] = v5
                edge["v5_blocked"] = bool(v5["cross_slot_unaligned"])
            edges.append(edge)

    graph = {
        "schema": GRAPH_SCHEMA,
        "atlas_schema_version": atlas.get("schema_version"),
        "atlas_generator": atlas.get("generator"),
        "atlas_entries_sha256": atlas.get("entries_sha256"),
        "degraded": degraded,
        "degraded_reason": (
            f"{len(missing)} entries lack referenced_decls; dependency edges incomplete" if degraded else None
        ),
        "slots": sorted({e["slot_id"] for e in entries}),
        "nodes": nodes,
        "edges": edges,
        "stats": {
            "nodes": len(nodes),
            "edges": len(edges),
            "cross_slot_edges": sum(1 for x in edges if x["cross_slot"]),
            "v5_blocked_edges": sum(1 for x in edges if x.get("v5_blocked")),
            "external_refs_total": sum(len(v) for v in externals.values()),
            "leaf_nodes": sum(1 for v in deps.values() if not v),
        },
    }
    graph["graph_sha256"] = sha256_hex(canonical_json_bytes(graph))
    return graph


def theorem_nodes_from_graph(graph: dict[str, Any]) -> list[TheoremNode]:
    out: list[TheoremNode] = []
    for d in graph["nodes"]:
        out.append(
            TheoremNode(
                node_id=d["node_id"],
                slot_id=d["slot_id"],
                qualified_name=d["qualified_name"],
                premises=tuple(d["premises"]),
                conclusion=d["conclusion"],
                assumptions=tuple(d["assumptions"]),
                primitive_only=bool(d["primitive_only"]),
                cost=float(d["cost"]),
                tactic_tag=d["tactic_tag"],
                triple=d.get("triple") or {},
            )
        )
    return out


# ---------------------------------------------------------------------------
# E1_real_atlas
# ---------------------------------------------------------------------------


def _ancestors(start: str, deps: dict[str, list[str]], *, skip: str | None = None) -> set[str]:
    seen: set[str] = set()
    q = deque([start])
    while q:
        cur = q.popleft()
        for d in deps.get(cur, []):
            if d == skip or d in seen:
                continue
            seen.add(d)
            q.append(d)
    return seen


def _forward_closure(universe: set[str], deps: dict[str, list[str]]) -> set[str]:
    """在 universe 内仅用合取前提可推出的节点集合（叶子直接可得）。"""
    derived: set[str] = set()
    changed = True
    while changed:
        changed = False
        for nid in universe:
            if nid in derived:
                continue
            if all(d in derived for d in deps.get(nid, []) if d in universe) and all(
                d in universe for d in deps.get(nid, [])
            ):
                derived.add(nid)
                changed = True
    return derived


def sample_hidden_step_chains(
    graph: dict[str, Any],
    *,
    max_cases: int = 24,
    seed: int = 20261221,
    max_universe: int = 40,
) -> dict[str, Any]:
    """从真实图谱结构自动抽样多步依赖链 `B -> C -> D`（隐藏中间声明 `C`）。

    抽样只用图结构做可解性预筛（与被测系统输出无关）：`C`、`D` 为定理；`C` 至少有一个图内前提 `B`；
    `D` 的除 `C` 外的全部前提在去掉 `C` 后仍可由叶子正向推出（否则任何方法都不可能闭合）。
    """
    deps = {n["node_id"]: list(n["dependency_node_ids"]) for n in graph["nodes"]}
    kind = {n["node_id"]: n["kind"] for n in graph["nodes"]}
    users: dict[str, list[str]] = {}
    for nid, ds in deps.items():
        for d in ds:
            users.setdefault(d, []).append(nid)

    eligible: list[dict[str, Any]] = []
    rejected = {"too_large": 0, "unreachable_siblings": 0}
    for c in sorted(deps):
        if kind[c] not in HIDEABLE_KINDS or not deps[c]:
            continue
        for d in sorted(users.get(c, [])):
            if kind[d] not in HIDEABLE_KINDS:
                continue
            universe = (_ancestors(d, deps) | {d}) - {c}
            if len(universe) > max_universe:
                rejected["too_large"] += 1
                continue
            closure = _forward_closure(universe - {d}, {k: [x for x in v if x != c] for k, v in deps.items()})
            siblings = [x for x in deps[d] if x != c]
            if not all(s in closure for s in siblings) or not all(b in closure for b in deps[c]):
                rejected["unreachable_siblings"] += 1
                continue
            eligible.append({"hidden": c, "goal": d, "universe": sorted(universe)})
    rng = random.Random(seed)
    picked = list(eligible)
    rng.shuffle(picked)
    picked = sorted(picked[:max_cases], key=lambda x: (x["hidden"], x["goal"]))
    return {"eligible_chains": len(eligible), "rejected": rejected, "cases": picked}


def run_e1_real_atlas(
    graph: dict[str, Any],
    *,
    corpus_kind: str,
    corpus_label: str,
    seed: int = 20261221,
    max_cases: int = 24,
) -> dict[str, Any]:
    """在真实图谱上执行隐藏中间声明盲重建；只有真实语料 + 完整引用时才计为 `measured_real_corpus`。"""
    if corpus_kind not in CORPUS_KINDS:
        raise AtlasGraphError(f"corpus_kind must be one of {CORPUS_KINDS}")
    dataset_id = f"{E1_REAL_ATLAS_DATASET_PREFIX}:{corpus_label}:{(graph.get('graph_sha256') or '')[:12]}"
    if graph.get("degraded"):
        metric = make_metric(
            numerator=None,
            denominator=None,
            dataset_id=None,
            measurement_status="not_measured",
            is_real_corpus=False,
            note="图谱缺失 referenced_decls（降级），依赖边不完整，拒绝计量 E1_real_atlas",
        )
        return {"level": "E1_real_atlas", "measurement_status": "not_measured", "metric": metric, "cases": []}

    sample = sample_hidden_step_chains(graph, max_cases=max_cases, seed=seed)
    nodes = theorem_nodes_from_graph(graph)
    by_id = {n.node_id: n for n in nodes}
    results: list[dict[str, Any]] = []
    rebuilt_top1 = 0
    rebuilt_any = 0
    clean = 0
    for idx, case in enumerate(sample["cases"]):
        hidden = by_id[case["hidden"]]
        goal_node = by_id[case["goal"]]
        universe = [by_id[u] for u in case["universe"]]
        leaves = sorted(n.conclusion for n in universe if not n.premises)
        anon = anonymize_proof_graph(
            available_facts=leaves,
            goal=goal_node.conclusion,
            nodes=universe,
            seed=seed + idx,
        )
        disc = discover_routes(
            available_facts=anon["available_facts"],
            goal=anon["goal"],
            nodes=anon["nodes"],
            max_depth=8,
            max_bridges=5,
        )
        rev = anon["reverse_fact_map"]
        # 去标识化轨迹审计：禁止文献名，也禁止隐藏声明/目标的真实名字出现在轨迹文本里。
        forbidden = tuple(DEFAULT_FORBIDDEN_LEAK_TERMS) + tuple(
            t.lower()
            for t in {hidden.qualified_name, hidden.qualified_name.split(".")[-1], goal_node.qualified_name}
        )
        audit_ok = True
        leaked: set[str] = set()
        matched_rank: int | None = None
        v4_routes = 0
        for rank, r in enumerate(disc["routes"]):
            audit = audit_reasoning_trajectory(r, allowed_node_ids=set(anon["allowed_node_ids"]), forbidden_terms=forbidden)
            if not audit["valid"]:
                audit_ok = False
                leaked.update(audit["leaked_terms"])
            if r.get("v4_trivial_bridge"):
                v4_routes += 1
            lemma = r.get("bridge_lemma")
            if matched_rank is None and lemma and not r.get("v4_trivial_bridge"):
                if rev.get(lemma["conclusion"]) == hidden.conclusion and rev.get(lemma["premise"]) in set(hidden.premises):
                    matched_rank = rank
        bridge_routes = [r for r in disc["routes"] if r.get("bridge_lemma") and not r.get("v4_trivial_bridge")]
        top1 = bool(bridge_routes) and matched_rank is not None and disc["routes"][matched_rank] is bridge_routes[0]
        rebuilt_top1 += int(top1)
        rebuilt_any += int(matched_rank is not None)
        clean += int(audit_ok)
        results.append(
            {
                "case_index": idx,
                "hidden_node_id": hidden.node_id,
                "goal_node_id": goal_node.node_id,
                "hidden_qualified_name_sha256": sha256_hex(hidden.qualified_name.encode("utf-8"))[:16],
                "universe_size": len(universe),
                "available_leaf_facts": len(leaves),
                "has_closed_route": disc["has_closed_route"],
                "rebuilt_top1": top1,
                "rebuilt_in_candidates": matched_rank is not None,
                "matched_rank": matched_rank,
                "candidate_routes": len(disc["routes"]),
                "trajectory_audit_valid": audit_ok,
                "leaked_terms": sorted(leaked),
                "v4_trivial_routes_rejected": v4_routes,
                "reconstruction_triggered_v4": False,
            }
        )
    n = len(results)
    measured = n > 0
    status = "not_measured"
    if measured:
        status = "measured_real_corpus" if corpus_kind == "real" else "measured_offline_synthetic"
    metric = make_metric(
        numerator=rebuilt_top1 if measured else None,
        denominator=n if measured else None,
        dataset_id=dataset_id if measured else None,
        measurement_status=status,
        is_real_corpus=status == "measured_real_corpus",
        note=(
            "E1_real_atlas：真实 pm-atlas 图谱自动抽样 B->C->D 依赖链，隐藏中间声明 C，α-等价去标识化后盲搜；"
            "分子 = 排名第一的非空心桥接恰好重建 C（前提∈C 前提且结论=C）的用例数。"
            if measured
            else "无可抽样依赖链或语料为空，未计量"
        ),
        sample_size=n if measured else None,
    )
    out = {
        "level": "E1_real_atlas",
        "corpus_kind": corpus_kind,
        "corpus_label": corpus_label,
        "measurement_status": status,
        "graph_sha256": graph.get("graph_sha256"),
        "eligible_chains": sample["eligible_chains"],
        "rejected_chains": sample["rejected"],
        "total_cases": n,
        "rebuilt_top1": rebuilt_top1,
        "rebuilt_in_candidates": rebuilt_any,
        "reconstruction_rate_top1": round(rebuilt_top1 / n, 4) if n else None,
        "reconstruction_rate_any": round(rebuilt_any / n, 4) if n else None,
        "trajectory_clean_rate": round(clean / n, 4) if n else None,
        "reconstruction_triggered_v4": 0,
        "tokens_used_actual": 0,
        "metric": metric,
        "cases": results,
    }
    return out
