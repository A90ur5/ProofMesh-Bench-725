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

import hashlib
import json
import os
import random
import subprocess
import tempfile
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
# 本 PR 自建的样例工具包文件：默认不计入 E1_real_atlas（防“自己出题自己评”，复审 P2-E）。
DEFAULT_E1_EXCLUDED_REL_PATHS = ("PrimitiveBridgeSample.lean",)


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


PM_ATLAS_GENERATOR_PREFIX = "pm-atlas/"


def recompute_entries_sha256(atlas: dict[str, Any]) -> str:
    """按 pm-atlas 口径重算 `entries_sha256`（serde_json 紧凑序列化，非 ASCII 原样 UTF-8）。"""
    blob = json.dumps(atlas.get("entries"), separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


REINDEX_TIMEOUT_SECS = 900
# 来源核验逐文件重算摘要时的单文件上限（复审第 4 轮 rev4 P3-2）；Mathlib 单文件远小于此值。
MAX_SOURCE_FILE_BYTES = 8 * 1024 * 1024


def _safe_rel_path(rel: str) -> bool:
    from .contracts_bridge import load_contract

    return bool(rel) and load_contract("runner_adapter").is_safe_relative_path(rel)


def resolve_pm_atlas_bin(explicit: str | Path | None = None) -> Path | None:
    """只认显式参数 → `PM_ATLAS_BIN`；不做 PATH 搜索（复审第 4 轮 rev4 P3-1：防 PATH/当前目录劫持）。
    找不到返回 None（来源核验随之失败，不降级为“信任”）。"""
    for cand in (explicit, os.environ.get("PM_ATLAS_BIN")):
        if cand:
            path = Path(cand)
            return path if path.is_file() else None
    return None


def reindex_entries_sha256(
    corpus_roots: dict[str, str | Path], *, pm_atlas_bin: str | Path | None = None
) -> tuple[str | None, str | None]:
    """用 pm-atlas 在语料根上重新索引，返回 (entries_sha256, error)。只读语料；输出写入临时目录。"""
    binary = resolve_pm_atlas_bin(pm_atlas_bin)
    if binary is None:
        return None, "pm-atlas binary unavailable (--pm-atlas-bin / PM_ATLAS_BIN; no PATH lookup); cannot re-index corpus"
    with tempfile.TemporaryDirectory(prefix="pm-atlas-reindex-") as tmp:
        out = Path(tmp) / "atlas.json"
        cmd = [str(binary), "index"]
        for slot, root in sorted(corpus_roots.items()):
            cmd += ["--root", f"{slot}={Path(root)}"]
        cmd += ["--out", str(out)]
        keep = {"PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "USERPROFILE"}
        env = {k: v for k, v in os.environ.items() if k.upper() in keep}
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=REINDEX_TIMEOUT_SECS, env=env, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return None, f"pm-atlas re-index failed: {exc.__class__.__name__}"
        if proc.returncode != 0 or not out.is_file():
            return None, f"pm-atlas re-index exit {proc.returncode}"
        try:
            fresh = load_json_bounded(out, max_bytes=MAX_ATLAS_BYTES)
        except ValueError as exc:
            return None, f"pm-atlas re-index output unreadable: {exc}"
        return recompute_entries_sha256(fresh), None


def verify_atlas_provenance(
    atlas: dict[str, Any],
    *,
    corpus_roots: dict[str, str | Path] | None = None,
    pm_atlas_bin: str | Path | None = None,
    reindex: bool = True,
) -> dict[str, Any]:
    """#26 M3 复审 P1-1：真实语料来源核验（只读）。

    `verified=True` 当且仅当：生成器为 `pm-atlas/*`；重算 `entries_sha256` 与图谱声明一致；
    提供了每个槽位的语料根目录，且所有被引用源文件（`rel_path`）在根目录下存在、非符号链接、
    字节 SHA-256 与条目 `file_sha256` 一致。此外（复审 P1-C）必须能用 pm-atlas 在同一语料根上**重新索引**，且重新索引的 entries_sha256
    与给定图谱一致——否则删条目/伪造 referenced_decls 后重算摘要即可冒充真实语料；
    找不到 pm-atlas 二进制时 `verified=False`。任何一项缺失都不允许把结果标为 `measured_real_corpus`。
    """
    reasons: list[str] = []
    gen = atlas.get("generator")
    generator_ok = isinstance(gen, str) and gen.startswith(PM_ATLAS_GENERATOR_PREFIX)
    if not generator_ok:
        reasons.append(f"generator {gen!r} is not pm-atlas/*")
    recomputed = recompute_entries_sha256(atlas)
    digest_ok = recomputed == atlas.get("entries_sha256")
    if not digest_ok:
        reasons.append("entries_sha256 mismatch on recompute")
    entries = atlas.get("entries") if isinstance(atlas.get("entries"), list) else []
    files: dict[tuple[str, str], str] = {}
    for e in entries:
        if isinstance(e, dict):
            files[(str(e.get("slot_id")), str(e.get("rel_path")))] = str(e.get("file_sha256") or "")
    checked: list[dict[str, Any]] = []
    roots = {k: Path(v) for k, v in (corpus_roots or {}).items()}
    if not roots:
        reasons.append("no corpus root supplied; source files not re-hashed")
    else:
        for (slot, rel), want in sorted(files.items()):
            root = roots.get(slot)
            item: dict[str, Any] = {"slot_id": slot, "rel_path": rel, "ok": False}
            if root is None:
                item["error"] = "no root for slot"
            elif not _safe_rel_path(rel):
                item["error"] = "unsafe rel_path (absolute / drive / backslash / '.' or '..' segment)"
            else:
                path = root / rel
                try:
                    root_real = root.resolve()
                    real = path.resolve()
                    if real != root_real and root_real not in real.parents:
                        item["error"] = "rel_path resolves outside corpus root"
                    elif path.is_symlink() or not path.is_file():
                        item["error"] = "missing or not a regular file"
                    elif path.stat().st_size > MAX_SOURCE_FILE_BYTES:
                        item["error"] = f"source file larger than {MAX_SOURCE_FILE_BYTES} bytes"
                    else:
                        got = hashlib.sha256(path.read_bytes()).hexdigest()
                        item["ok"] = got == want
                        if not item["ok"]:
                            item["error"] = "file_sha256 mismatch"
                except OSError as exc:  # pragma: no cover - 只读 I/O 错误
                    item["error"] = f"io error: {exc.__class__.__name__}"
            checked.append(item)
        bad = [c for c in checked if not c["ok"]]
        if bad:
            reasons.append(f"{len(bad)} source files failed digest check")
    reindexed_sha: str | None = None
    reindex_ok = False
    if roots and reindex:
        reindexed_sha, err = reindex_entries_sha256(roots, pm_atlas_bin=pm_atlas_bin)
        if err:
            reasons.append(err)
        else:
            reindex_ok = reindexed_sha == recomputed
            if not reindex_ok:
                reasons.append("pm-atlas re-index of corpus roots yields different entries_sha256 (atlas edited?)")
    elif roots and not reindex:
        reasons.append("re-index disabled; provenance cannot be verified")
    verified = (
        generator_ok and digest_ok and bool(roots) and all(c["ok"] for c in checked) and bool(checked) and reindex_ok
    )
    return {
        "verified": verified,
        "generator": gen,
        "generator_ok": generator_ok,
        "entries_sha256_declared": atlas.get("entries_sha256"),
        "entries_sha256_recomputed": recomputed,
        "entries_sha256_ok": digest_ok,
        "entries_sha256_reindexed": reindexed_sha,
        "reindex_ok": reindex_ok,
        "corpus_roots": {k: str(v) for k, v in roots.items()},
        "source_files": checked,
        "reasons": reasons,
    }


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
    exclude_rel_paths: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """生成有向依赖图：节点 = 声明，边 = “被引用声明 → 引用者”；跨槽边自动运行 `V5`。

    `exclude_rel_paths`：在名字解析之前剔除指定源文件的全部声明（例如本 PR 自建的样例文件，
    避免“自己出题自己评”）；被剔除文件的声明在其余条目中视为外部引用。
    """
    entries = _validate_atlas(atlas)
    if slots:
        wanted = set(slots)
        entries = [e for e in entries if e["slot_id"] in wanted]
    excluded = sorted(set(exclude_rel_paths or ()))
    if excluded:
        entries = [e for e in entries if e.get("rel_path") not in set(excluded)]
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
        "excluded_rel_paths": excluded,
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
    """在 universe 内仅用合取前提可推出的节点集合（叶子直接可得；前提落在 universe 外则不可推）。"""
    derived: set[str] = set()
    changed = True
    while changed:
        changed = False
        for nid in sorted(universe):
            if nid in derived:
                continue
            ds = deps.get(nid, [])
            if all(d in universe for d in ds) and all(d in derived for d in ds):
                derived.add(nid)
                changed = True
    return derived


def sample_hidden_step_chains(
    graph: dict[str, Any],
    *,
    max_cases: int = 24,
    seed: int = 20261221,
    max_universe: int = 120,
) -> dict[str, Any]:
    """从真实图谱结构自动抽样多步依赖链 `B -> C -> D`（隐藏中间声明 `C`）。

    #26 M3 复审 P0-1：搜索宇宙不得由隐藏答案结构决定。宇宙 = 整张图去掉 `C`（规模不超过
    `max_universe` 时）；超限时取 `D` 的祖先闭包（跳过 `C`，因此 `C` 的前提不会作为“悬空事实”
    被单独带入）并用确定性随机干扰节点（连同其祖先闭包，同样跳过 `C`）补足至上限。
    可解性预筛只用图结构（与被测系统输出无关）：`D` 的其余前提与 `C` 的全部前提在宇宙内可由叶子正向推出。
    """
    deps = {n["node_id"]: list(n["dependency_node_ids"]) for n in graph["nodes"]}
    kind = {n["node_id"]: n["kind"] for n in graph["nodes"]}
    all_ids = sorted(deps)
    users: dict[str, list[str]] = {}
    for nid, ds in deps.items():
        for d in ds:
            users.setdefault(d, []).append(nid)

    eligible: list[dict[str, Any]] = []
    rejected = {"unsolvable_in_universe": 0}
    for c in all_ids:
        if kind[c] not in HIDEABLE_KINDS or not deps[c]:
            continue
        for d in sorted(users.get(c, [])):
            if kind[d] not in HIDEABLE_KINDS:
                continue
            if len(all_ids) - 1 <= max_universe:
                universe = set(all_ids) - {c}
                universe_mode = "whole_graph_minus_hidden"
            else:
                universe = (_ancestors(d, deps, skip=c) | {d}) - {c}
                rng_u = random.Random(f"{seed}:{c}:{d}")
                pool = [x for x in all_ids if x != c and x not in universe]
                rng_u.shuffle(pool)
                for x in pool:
                    if len(universe) >= max_universe:
                        break
                    add = (_ancestors(x, deps, skip=c) | {x}) - {c}
                    if len(universe | add) <= max_universe:
                        universe |= add
                universe_mode = "goal_ancestors_plus_random_distractors"
            closure = _forward_closure(universe - {d}, deps)
            siblings = [x for x in deps[d] if x != c]
            if not all(s in closure for s in siblings) or not all(b in closure for b in deps[c]):
                rejected["unsolvable_in_universe"] += 1
                continue
            eligible.append({"hidden": c, "goal": d, "universe": sorted(universe), "universe_mode": universe_mode})
    rng = random.Random(seed)
    picked = list(eligible)
    rng.shuffle(picked)
    picked = sorted(picked[:max_cases], key=lambda x: (x["hidden"], x["goal"]))
    return {"eligible_chains": len(eligible), "rejected": rejected, "cases": picked}


def _norm(fact: str) -> str:
    from .discovery import _norm_fact

    return _norm_fact(fact)


def _baselines_for_case(
    anon: dict[str, Any],
    hidden: TheoremNode,
    *,
    max_depth: int,
) -> dict[str, Any]:
    """无搜索基线（与被测系统同一去标识化输入）：
    - `random_pair_expected_hit`：在正/反向前沿事实对中均匀随机取一对的精确命中期望；
    - `dangling_oracle_hit`：复审提出的“悬空事实”启发式——取无消费者的正向事实与首个“补上即闭合”的反向事实。
    """
    from .discovery import _backward_chain_closes, backward_expand, forward_expand

    nodes = anon["nodes"]
    rev = anon["reverse_fact_map"]
    node_by_id = {n.node_id: n for n in nodes}
    goal_norm = _norm(anon["goal"])
    fwd = forward_expand(anon["available_facts"], nodes, max_depth=max_depth)
    bwd = backward_expand(anon["goal"], nodes, max_depth=max_depth)
    fwd_keys = set(fwd)
    hidden_prem = set(hidden.premises)
    pairs = [(fk, bk) for fk in fwd for bk in bwd if fk != bk]
    hits = [
        (fk, bk)
        for fk, bk in pairs
        if rev.get(fwd[fk]["fact"]) in hidden_prem and rev.get(bwd[bk]["fact"]) == hidden.conclusion
    ]
    random_expected = (len(hits) / len(pairs)) if pairs else 0.0
    consumed = {_norm(p) for n in nodes for p in n.premises}
    dangling = sorted(fk for fk, fs in fwd.items() if fk not in consumed and fk != goal_norm)
    closing = sorted(
        bk for bk, bs in bwd.items() if bk != goal_norm and _backward_chain_closes(bs, fwd_keys, goal_norm, node_by_id)
    )
    oracle_hit = False
    if dangling and closing:
        fk, bk = dangling[0], closing[0]
        oracle_hit = rev.get(fwd[fk]["fact"]) in hidden_prem and rev.get(bwd[bk]["fact"]) == hidden.conclusion
    return {
        "forward_frontier": len(fwd),
        "backward_frontier": len(bwd),
        "random_pair_expected_hit": random_expected,
        "dangling_forward_facts": len(dangling),
        "dangling_oracle_hit": bool(oracle_hit),
    }


def run_e1_real_atlas(
    graph: dict[str, Any],
    *,
    corpus_kind: str,
    corpus_label: str,
    seed: int = 20261221,
    max_cases: int = 24,
    provenance: dict[str, Any] | None = None,
    max_depth: int = 8,
) -> dict[str, Any]:
    """在 pm-atlas 图谱上执行隐藏中间声明盲重建。

    只有 `corpus_kind == "real"` 且 `provenance["verified"]`（生成器为 pm-atlas、重算 entries_sha256 一致、
    语料根下源文件摘要逐一复核一致）时才计为 `measured_real_corpus`；否则一律 `measured_offline_synthetic`
    并在输出中写明原因。
    """
    if corpus_kind not in CORPUS_KINDS:
        raise AtlasGraphError(f"corpus_kind must be one of {CORPUS_KINDS}")
    dataset_id = f"{E1_REAL_ATLAS_DATASET_PREFIX}:{corpus_label}:{(graph.get('graph_sha256') or '')[:12]}"
    prov = provenance or {"verified": False, "reasons": ["no provenance check supplied"]}
    if graph.get("degraded"):
        metric = make_metric(
            numerator=None,
            denominator=None,
            dataset_id=None,
            measurement_status="not_measured",
            is_real_corpus=False,
            note="图谱缺失 referenced_decls（降级），依赖边不完整，拒绝计量 E1_real_atlas",
        )
        return {
            "level": "E1_real_atlas",
            "measurement_status": "not_measured",
            "provenance": prov,
            "metric": metric,
            "cases": [],
        }

    sample = sample_hidden_step_chains(graph, max_cases=max_cases, seed=seed)
    nodes = theorem_nodes_from_graph(graph)
    by_id = {n.node_id: n for n in nodes}
    rel_of = {n["node_id"]: n.get("rel_path") for n in graph["nodes"]}
    results: list[dict[str, Any]] = []
    rebuilt_top1 = 0
    rebuilt_any = 0
    clean = 0
    triggered_v4 = 0
    random_expected_total = 0.0
    oracle_hits = 0
    bridge_candidates_total = 0
    bridge_candidates_v4_blocked = 0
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
            max_depth=max_depth,
            max_bridges=5,
        )
        base = _baselines_for_case(anon, hidden, max_depth=max_depth)
        random_expected_total += base["random_pair_expected_hit"]
        oracle_hits += int(base["dangling_oracle_hit"])
        rev = anon["reverse_fact_map"]
        forbidden = tuple(DEFAULT_FORBIDDEN_LEAK_TERMS) + tuple(
            t.lower()
            for t in {hidden.qualified_name, hidden.qualified_name.split(".")[-1], goal_node.qualified_name}
        )
        audit_ok = True
        leaked: set[str] = set()
        matched_rank: int | None = None
        case_triggered_v4 = False
        v4_routes = 0
        for rank, r in enumerate(disc["routes"]):
            audit = audit_reasoning_trajectory(r, allowed_node_ids=set(anon["allowed_node_ids"]), forbidden_terms=forbidden)
            if not audit["valid"]:
                audit_ok = False
                leaked.update(audit["leaked_terms"])
            if r.get("v4_trivial_bridge"):
                v4_routes += 1
            lemma = r.get("bridge_lemma")
            if not lemma:
                continue
            rebuilds_c = rev.get(lemma["conclusion"]) == hidden.conclusion and rev.get(lemma["premise"]) in set(
                hidden.premises
            )
            if not rebuilds_c:
                continue
            if r.get("v4_trivial_bridge"):
                case_triggered_v4 = True
                continue
            if matched_rank is None and r.get("bridge_closes_goal_if_proved"):
                matched_rank = rank
        bridge_routes = [r for r in disc["routes"] if r.get("bridge_lemma") and not r.get("v4_trivial_bridge")]
        bridge_candidates_total += sum(1 for r in disc["routes"] if r.get("bridge_lemma"))
        bridge_candidates_v4_blocked += sum(1 for r in disc["routes"] if r.get("bridge_lemma") and r.get("v4_trivial_bridge"))
        top1 = bool(bridge_routes) and matched_rank is not None and disc["routes"][matched_rank] is bridge_routes[0]
        rebuilt_top1 += int(top1)
        rebuilt_any += int(matched_rank is not None)
        clean += int(audit_ok)
        triggered_v4 += int(case_triggered_v4)
        results.append(
            {
                "case_index": idx,
                "hidden_node_id": hidden.node_id,
                "goal_node_id": goal_node.node_id,
                "hidden_rel_path": rel_of.get(hidden.node_id),
                "hidden_qualified_name_sha256": sha256_hex(hidden.qualified_name.encode("utf-8"))[:16],
                "universe_mode": case["universe_mode"],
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
                "reconstruction_triggered_v4": case_triggered_v4,
                "baselines": base,
            }
        )
    n = len(results)
    measured = n > 0
    real_ok = corpus_kind == "real" and bool(prov.get("verified"))
    status = "not_measured"
    if measured:
        status = "measured_real_corpus" if real_ok else "measured_offline_synthetic"
    # 复审 P2-E：若全部桥接候选都被 V4 结构性拦截（atlas 边 relation=unspecified），分子恒为 0，
    # 这不是“测得 0 增益”，而是当前无法测量——显式 not_measured 并给出被拦截候选数。
    structurally_blocked = (
        measured and bridge_candidates_total > 0 and bridge_candidates_v4_blocked == bridge_candidates_total
    )
    not_measured_reason = None
    if structurally_blocked:
        status = "not_measured"
        not_measured_reason = "v4_structurally_blocked_unspecified_relation"
    downgrade_reason = None
    if measured and corpus_kind == "real" and not real_ok:
        downgrade_reason = "请求 real 但来源核验未通过：" + "; ".join(prov.get("reasons") or ["unknown"])
    composition: dict[str, dict[str, int]] = {}
    for nd in graph["nodes"]:
        composition.setdefault(str(nd.get("rel_path")), {"nodes": 0, "cases_hidden_here": 0, "top1_hits": 0})
        composition[str(nd.get("rel_path"))]["nodes"] += 1
    for res in results:
        slot = composition.setdefault(str(res["hidden_rel_path"]), {"nodes": 0, "cases_hidden_here": 0, "top1_hits": 0})
        slot["cases_hidden_here"] += 1
        slot["top1_hits"] += int(res["rebuilt_top1"])
    countable = measured and not structurally_blocked
    metric = make_metric(
        numerator=rebuilt_top1 if countable else None,
        denominator=n if countable else None,
        dataset_id=dataset_id if countable else None,
        measurement_status=status,
        is_real_corpus=status == "measured_real_corpus",
        note=(
            (
                "E1_real_atlas 当前无法测得增益：v4_structurally_blocked_unspecified_relation——"
                f"{n} 个用例的全部 {bridge_candidates_total} 个桥接候选均因 atlas 边 relation=unspecified 被 V4 "
                f"fail-closed 拦截（其中 {triggered_v4} 个用例的桥接本可重建隐藏步骤），分子结构性恒为 0，不计量。"
            )
            if structurally_blocked
            else None
        )
        or (
            (
                "E1_real_atlas：pm-atlas 图谱自动抽样 B->C->D，隐藏 C；宇宙不由答案结构决定（整图去 C 或祖先闭包+随机干扰），"
                "α-等价去标识化后盲搜；分子 = 排名第一的非空心、补上即闭合的桥接恰好重建 C 的用例数。"
            )
            + (f" 降级原因：{downgrade_reason}" if downgrade_reason else "")
            if measured
            else "无可抽样依赖链或语料为空，未计量"
        ),
        sample_size=n if countable else None,
    )
    return {
        "level": "E1_real_atlas",
        "corpus_kind": corpus_kind,
        "corpus_label": corpus_label,
        "measurement_status": status,
        "not_measured_reason": not_measured_reason,
        "bridge_candidates_total": bridge_candidates_total,
        "blocked_candidates": bridge_candidates_v4_blocked,
        "downgrade_reason": downgrade_reason,
        "provenance": prov,
        "graph_sha256": graph.get("graph_sha256"),
        "corpus_composition": composition,
        "eligible_chains": sample["eligible_chains"],
        "rejected_chains": sample["rejected"],
        "total_cases": n,
        "rebuilt_top1": rebuilt_top1,
        "rebuilt_in_candidates": rebuilt_any,
        "reconstruction_rate_top1": round(rebuilt_top1 / n, 4) if n else None,
        "reconstruction_rate_any": round(rebuilt_any / n, 4) if n else None,
        "baselines": {
            "random_pair_expected_hits": round(random_expected_total, 4),
            "random_pair_expected_rate": round(random_expected_total / n, 4) if n else None,
            "dangling_oracle_hits": oracle_hits,
            "dangling_oracle_rate": round(oracle_hits / n, 4) if n else None,
        },
        "trajectory_clean_rate": round(clean / n, 4) if n else None,
        "reconstruction_triggered_v4": triggered_v4,
        # 第一战役 V4：图谱边的 relation 未标注（pm-atlas 只给出引用关系，不给蕴含/等价方向）时
        # 按“可能的等价改写” fail-closed，正确重建出隐藏步骤的桥接也会被拦截且不计分。
        "v4_note": (
            "atlas 边 relation=unspecified：V4 对未标注关系 fail-closed（equivalence_only_reduction），"
            "reconstruction_triggered_v4 计数的是“桥接命中隐藏步骤但被 V4 拦截、不计分”的用例数。"
        ),
        "tokens_used_actual": 0,
        "metric": metric,
        "cases": results,
    }
