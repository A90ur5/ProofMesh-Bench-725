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
import re
import os
import random
import subprocess
import tempfile
from collections import deque
from pathlib import Path
from typing import Any

from .core_metrics import make_metric
from .discovery import TheoremNode, derive_closure, discover_routes
from .reconstruction import check_full_reconstruction
from .ir import (
    RELATION_UNSPECIFIED,
    THEOREM_RELATIONS,
    V4_REASON_STRENGTHENED_GOAL,
    V4_REASON_STRUCTURAL_BUDGET,
    audit_bridge_lemmas_trusted_index,
    canonical_json_bytes,
    load_json_bounded,
    sha256_hex,
)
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
                relation=str(d.get("relation") or RELATION_UNSPECIFIED),
                triple=d.get("triple") or {},
            )
        )
    return out


_REVIEW_FIELDS = ("reviewer", "verdict", "reviewed_at", "notes")
# rev4：拒绝敷衍值（source="."、空泛复核说明）；阈值只挡明显敷衍，不证明内容真实
MIN_HUMAN_SOURCE_CHARS = 12
MIN_REVIEW_NOTES_CHARS = 12
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def _validate_independent_review(annotations: dict[str, Any]) -> dict[str, Any]:
    """human_curated 标注的独立复核记录（与 kb/scripts/validate_kb.py 的 independent_review 同口径）。"""
    author = annotations.get("author")
    rev = annotations.get("independent_review")
    if not isinstance(author, str) or not author.strip():
        raise AtlasGraphError("human_curated relation annotations require non-empty 'author'")
    if not isinstance(rev, dict) or not all(isinstance(rev.get(k), str) and rev[k].strip() for k in _REVIEW_FIELDS):
        raise AtlasGraphError(
            "human_curated relation annotations require independent_review with non-empty reviewer/verdict/reviewed_at/notes"
        )
    if rev["reviewer"].strip().casefold() == author.strip().casefold():
        raise AtlasGraphError("independent_review.reviewer must differ from annotations author")
    if not _ISO_UTC_RE.match(rev["reviewed_at"]):
        raise AtlasGraphError("independent_review.reviewed_at must be ISO UTC YYYY-MM-DDTHH:MM:SSZ")
    if len(rev["notes"].strip()) < MIN_REVIEW_NOTES_CHARS:
        raise AtlasGraphError(f"independent_review.notes too short (< {MIN_REVIEW_NOTES_CHARS} chars)")
    if rev["verdict"] != "approved":
        raise AtlasGraphError("independent_review.verdict must be 'approved'")
    excluded = rev.get("excluded_parties")
    if excluded is not None and (not isinstance(excluded, list) or rev["reviewer"] in excluded):
        raise AtlasGraphError("independent_review.reviewer is excluded or excluded_parties is malformed")
    return {"author": author, **{k: rev[k] for k in _REVIEW_FIELDS}}


def relation_provenance(graph: dict[str, Any]) -> dict[str, Any]:
    """判定图上的非 unspecified 关系能否支撑 measured_real_corpus（rev3：防 test-only / 裸改关系洗白）。

    要求：每个关系非 unspecified 的节点都带 `relation_fixture_kind=human_curated`、非空 `relation_source`，
    且其 `relation_annotations_sha256` 与图上唯一的、带独立复核记录的 human_curated 标注记录一致。
    这只是记录一致性检查，不证明复核真实发生（图 JSON 可被整体伪造）。
    """
    rec = graph.get("relation_annotations") or {}
    if not isinstance(rec, dict):
        rec = {}
    rec_ok = (
        isinstance(rec, dict)
        and rec.get("fixture_kind") == "human_curated"
        and isinstance(rec.get("independent_review"), dict)
        and all(isinstance(rec["independent_review"].get(k), str) and rec["independent_review"][k].strip() for k in _REVIEW_FIELDS)
        and rec["independent_review"].get("verdict") == "approved"
    )
    labeled = [n for n in graph.get("nodes", []) if (n.get("relation") or RELATION_UNSPECIFIED) != RELATION_UNSPECIFIED]
    test_only = [n for n in labeled if n.get("relation_fixture_kind") == "test_only_fixture"]
    unrecorded = [
        n
        for n in labeled
        if n.get("relation_fixture_kind") not in RELATION_FIXTURE_KINDS
        or not str(n.get("relation_source") or "").strip()
        or not rec.get("annotations_sha256")
        or n.get("relation_annotations_sha256") != rec.get("annotations_sha256")
    ]
    reasons: list[str] = []
    if test_only or (labeled and rec.get("fixture_kind") == "test_only_fixture"):
        reasons.append("使用了 test_only_fixture 关系标注")
    if unrecorded:
        reasons.append(f"{len(unrecorded)} 个节点的关系无对应标注记录（疑似直接改写 relation）")
    if labeled and not test_only and not rec_ok:
        reasons.append("human_curated 标注缺少合格的独立复核记录")
    return {
        "labeled_nodes": len(labeled),
        "test_only_nodes": len(test_only),
        "unrecorded_nodes": len(unrecorded),
        "record_fixture_kind": rec.get("fixture_kind") if isinstance(rec, dict) else None,
        "independent_review_ok": bool(rec_ok),
        "real_eligible": not reasons,
        "reasons": reasons,
    }


# ---------------------------------------------------------------------------
# 关系标注（pm-atlas 只给引用边，不给蕴含/等价方向；标注须带可核对来源）
# ---------------------------------------------------------------------------

RELATION_ANNOTATIONS_SCHEMA = "pm-amplifier/relation-annotations/v1"
RELATION_FIXTURE_KINDS = ("test_only_fixture", "human_curated")


def apply_relation_annotations(graph: dict[str, Any], annotations: dict[str, Any]) -> dict[str, Any]:
    """按显式标注给图谱节点写入 relation（返回新图，不改原图）。

    #34 复审：严禁把引用边默认标成 implication。每条标注必须给出 `qualified_name`、合法 `relation`
    与非空 `source`（人工核对依据）；`fixture_kind=test_only_fixture` 的标注只用于证明计分路径可达，
    E1_real_atlas 遇到它一律不记 measured_real_corpus。未知声明名或重复标注 fail-closed。

    rev3 复审（标注洗白）：图上已有标注记录或已有非 unspecified 关系时拒绝再次标注（防止 test-only 标注
    叠一条 human_curated 后整体冒充人工标注）；每个被标注节点记录 `relation_fixture_kind` 与
    `relation_annotations_sha256`；`human_curated` 须附与 kb `independent_review` 同口径的独立复核记录
    （`author` 非空；`independent_review.{reviewer, verdict, reviewed_at, notes}` 非空、`verdict=approved`、
    复核人 ≠ 作者），仅有非空 `source` 不够。
    """
    if not isinstance(annotations, dict) or annotations.get("schema") != RELATION_ANNOTATIONS_SCHEMA:
        raise AtlasGraphError(f"relation annotations schema must be {RELATION_ANNOTATIONS_SCHEMA}")
    kind = annotations.get("fixture_kind")
    if kind not in RELATION_FIXTURE_KINDS:
        raise AtlasGraphError(f"relation annotations fixture_kind must be one of {RELATION_FIXTURE_KINDS}")
    entries = annotations.get("entries")
    if not isinstance(entries, list) or not entries:
        raise AtlasGraphError("relation annotations entries must be a non-empty list")
    review = None
    if kind == "human_curated":
        review = _validate_independent_review(annotations)
    if graph.get("relation_annotations"):
        raise AtlasGraphError("graph already carries relation_annotations; re-annotation rejected (merge annotations upstream)")
    pre = [n.get("qualified_name") for n in graph.get("nodes", []) if (n.get("relation") or RELATION_UNSPECIFIED) != RELATION_UNSPECIFIED]
    if pre:
        raise AtlasGraphError(f"graph nodes already carry non-unspecified relations without annotation record: {pre[:3]!r}")
    ann_sha = sha256_hex(canonical_json_bytes(annotations))
    out = json.loads(json.dumps(graph))
    by_name = {n["qualified_name"]: n for n in out["nodes"]}
    seen: set[str] = set()
    for e in entries:
        if not isinstance(e, dict):
            raise AtlasGraphError("relation annotation entry must be an object")
        q, rel, src = e.get("qualified_name"), e.get("relation"), e.get("source")
        if not isinstance(q, str) or q not in by_name:
            raise AtlasGraphError(f"relation annotation for unknown declaration: {q!r}")
        if q in seen:
            raise AtlasGraphError(f"duplicate relation annotation: {q!r}")
        if rel not in THEOREM_RELATIONS or rel == RELATION_UNSPECIFIED:
            raise AtlasGraphError(f"relation annotation {q!r}: relation must be one of implication/iff/definitional_unfolding")
        if not isinstance(src, str) or not src.strip():
            raise AtlasGraphError(f"relation annotation {q!r}: non-empty 'source' is required")
        if kind == "human_curated" and len(src.strip()) < MIN_HUMAN_SOURCE_CHARS:
            raise AtlasGraphError(
                f"relation annotation {q!r}: human_curated 'source' too short (< {MIN_HUMAN_SOURCE_CHARS} chars)"
            )
        seen.add(q)
        by_name[q]["relation"] = rel
        by_name[q]["relation_source"] = src
        by_name[q]["relation_fixture_kind"] = kind
        by_name[q]["relation_annotations_sha256"] = ann_sha
    out.pop("graph_sha256", None)
    out["relation_annotations"] = {
        "schema": RELATION_ANNOTATIONS_SCHEMA,
        "fixture_kind": kind,
        "count": len(entries),
        "annotations_sha256": ann_sha,
        "independent_review": review,
    }
    out["graph_sha256"] = sha256_hex(canonical_json_bytes(out))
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
    derivable: list[str],
    *,
    max_depth: int,
) -> dict[str, Any]:
    """无搜索基线（与被测系统同一去标识化输入）。

    正式基线与被测系统同一判据 `check_full_reconstruction`（完整前提集合、结论、前提来源）：
    - `random_pair_full_expected_hit`：正/反向前沿事实对均匀随机取一对，构成完整重建的期望；
    - `dangling_oracle_full_hit`：“悬空事实”启发式（无消费者的正向事实 + 首个“补上即闭合”的反向事实）。
    基线不经搜索、无推理轨迹，也不做 V4/V5 判定（按 trajectory_ok=True、非空心、已对齐计），对基线偏宽。
    只看端点（前提 ∈ 隐藏前提、结论 = 隐藏结论）的旧口径单列为 `endpoint_hit_*`，仅作诊断，不进正式比率。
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

    def endpoint(fk: str, bk: str) -> bool:
        return rev.get(fwd[fk]["fact"]) in hidden_prem and rev.get(bwd[bk]["fact"]) == hidden.conclusion

    def full(fk: str, bk: str) -> bool:
        pf, cf = fwd[fk]["fact"], bwd[bk]["fact"]
        cand = {"premises": [rev.get(pf, pf)], "conclusion": rev.get(cf, cf)}
        return check_full_reconstruction(hidden, cand, derivable, trajectory_ok=True)["ok"]

    pairs = [(fk, bk) for fk in fwd for bk in bwd if fk != bk]
    endpoint_hits = [pr for pr in pairs if endpoint(*pr)]
    full_hits = [pr for pr in endpoint_hits if full(*pr)]  # 完整重建必为端点命中
    consumed = {_norm(p) for n in nodes for p in n.premises}
    dangling = sorted(fk for fk in fwd if fk not in consumed and fk != goal_norm)
    closing = sorted(
        bk for bk, bs in bwd.items() if bk != goal_norm and _backward_chain_closes(bs, fwd_keys, goal_norm, node_by_id)
    )
    oracle_endpoint = oracle_full = False
    if dangling and closing:
        oracle_endpoint = endpoint(dangling[0], closing[0])
        oracle_full = oracle_endpoint and full(dangling[0], closing[0])
    n_pairs = len(pairs)
    return {
        "forward_frontier": len(fwd),
        "backward_frontier": len(bwd),
        "random_pair_full_expected_hit": (len(full_hits) / n_pairs) if n_pairs else 0.0,
        "dangling_oracle_full_hit": bool(oracle_full),
        "dangling_forward_facts": len(dangling),
        "endpoint_hit_random_pair_expected": (len(endpoint_hits) / n_pairs) if n_pairs else 0.0,
        "endpoint_hit_dangling_oracle": bool(oracle_endpoint),
    }


# 候选阻断原因（#34 复审 P1-2：按候选记录实际原因，分开统计，只有证据充分时才归因“缺少可信关系”）
BLOCK_RELATION_MISSING = "v4_missing_trusted_relation"
BLOCK_HOLLOW = "v4_hollow_bridge"
BLOCK_EQUIVALENCE = "v4_equivalence_rewrite"
BLOCK_STRENGTHENED = "v4_strengthened_goal"
BLOCK_BUDGET = "v4_structural_budget"
BLOCK_V4_OTHER = "v4_other"
BLOCK_V5 = "v5_cross_slot_unaligned"
BLOCK_AUDIT = "trajectory_audit_leak"
BLOCK_CATEGORIES = (
    BLOCK_RELATION_MISSING,
    BLOCK_HOLLOW,
    BLOCK_EQUIVALENCE,
    BLOCK_STRENGTHENED,
    BLOCK_BUDGET,
    BLOCK_V4_OTHER,
    BLOCK_V5,
    BLOCK_AUDIT,
)
NOT_MEASURED_MISSING_RELATION = "v4_blocked_missing_trusted_relation"
# discover_routes 的桥接候选只有单个前提；多前提隐藏声明超出生成器能力（单列覆盖率，不计成功）
E1_REAL_CANDIDATE_MAX_PREMISES = 1
_STATUS_ORDER = (
    "full_reconstruction",
    "degenerate_hidden_lemma",  # #33：隐藏引理退化（无前提或前提 ≡ 结论），整个用例不可计作重建
    "invalid_derivation",
    "unsupported_premise_source",
    "partial_premise_match",
    "premise_mismatch",
    "conclusion_mismatch",
)


def _best_status(candidates: list[dict[str, Any]]) -> str:
    """用例内最接近完整重建的候选状态（仅诊断）；未知状态排在最后。"""
    if not candidates:
        return "no_candidate"
    rank = {st: i for i, st in enumerate(_STATUS_ORDER)}
    return min((c["reconstruction_status"] for c in candidates), key=lambda st: rank.get(st, len(rank)))
_HOLLOW_CODES = frozenset({"unreduced_forward_chain_to_goal", "direct_goal_equivalence", "vacuous_drop_mechanism"})


def _counterfactual_nodes(nodes: list[TheoremNode]) -> list[TheoremNode]:
    """仅供诊断：把“未标注”关系假设为 implication，其余（显式 iff/定义展开）不动。"""
    import dataclasses

    return [
        dataclasses.replace(n, relation="implication") if n.relation == RELATION_UNSPECIFIED else n for n in nodes
    ]


def classify_v4_block(
    route: dict[str, Any],
    *,
    goal: str,
    nodes: list[TheoremNode],
    known_facts: list[str],
) -> str:
    """对被 V4 拦截的桥接候选判定实际阻断原因。

    - 无降难证据（反向零拆解/含 G）或原因码属于“正向链直达 G/直接等价/空洞机制” → `v4_hollow_bridge`；
    - 否则做**仅诊断用**的反事实复核：把图中未标注关系假设为 implication 后重跑同一 V4 审计。
      若因此放行 → 阻断仅源于缺少可信关系（`v4_missing_trusted_relation`）；
      仍被拦 → 按剩余原因码归为等价改写/加强版目标/预算/其他（真实失败，不是“不可测”）。
    反事实结果**从不**用于计分。
    """
    lemma = route.get("bridge_lemma") or {}
    codes = set(route.get("v4_reason_codes") or [])
    if not lemma.get("difficulty_drop_evidence") or route.get("bridge_rhs_goal_equivalent") or codes & _HOLLOW_CODES:
        return BLOCK_HOLLOW
    cf_nodes = _counterfactual_nodes(nodes)
    from .discovery import _theorem_index

    audit = audit_bridge_lemmas_trusted_index(
        goal_statement=goal,
        bridge_lemmas=[lemma],
        theorem_index=_theorem_index(cf_nodes),
        known_facts=known_facts,
    )
    if not any(a["trivial"] for a in audit):
        return BLOCK_RELATION_MISSING
    cf_codes = {c for a in audit for c in a["reason_codes"]}
    if cf_codes & _HOLLOW_CODES:
        return BLOCK_HOLLOW
    if V4_REASON_STRENGTHENED_GOAL in cf_codes:
        return BLOCK_STRENGTHENED
    if V4_REASON_STRUCTURAL_BUDGET in cf_codes:
        return BLOCK_BUDGET
    if "equivalence_only_reduction" in cf_codes:
        return BLOCK_EQUIVALENCE
    return BLOCK_V4_OTHER


def _rate(num: int, den: int) -> float | None:
    return round(num / den, 4) if den else None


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

    计分（#34 复审）：候选必须同时满足非 V4 空心、非 V5 跨槽未对齐、轨迹审计通过，且所在用例整体
    轨迹审计通过，才可计为命中。用例“可评”当且仅当没有任何候选**仅因缺少可信关系**被 V4 拦截
    （否则该候选若关系可信也可能命中/排第一，结论不确定）。正式比率只在可评用例上计算；
    无可评用例时为 not_measured，正式比率一律 null，原始计数放在 `diagnostics`。
    只有 `corpus_kind == "real"`、来源核验通过且未使用 test-only 关系标注时才记 `measured_real_corpus`。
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

    annotations = graph.get("relation_annotations")
    rel_prov = relation_provenance(graph)
    test_only_relations = rel_prov["test_only_nodes"] > 0 or (
        bool(annotations) and annotations.get("fixture_kind") == "test_only_fixture"
    )
    sample = sample_hidden_step_chains(graph, max_cases=max_cases, seed=seed)
    nodes = theorem_nodes_from_graph(graph)
    by_id = {n.node_id: n for n in nodes}
    rel_of = {n["node_id"]: n.get("rel_path") for n in graph["nodes"]}
    results: list[dict[str, Any]] = []
    block_counts = {k: 0 for k in BLOCK_CATEGORIES}
    candidates_total = 0
    candidates_scorable = 0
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
        rev = anon["reverse_fact_map"]
        # 前提来源：只用可见图谱（宇宙已去掉隐藏节点）推出的事实；匿名名映射回原名供完整判据使用
        known_facts = [ent["fact"] for ent in derive_closure(anon["available_facts"], anon["nodes"]).values()]
        derivable = [rev.get(f, f) for f in known_facts]
        base = _baselines_for_case(anon, hidden, derivable, max_depth=max_depth)
        hidden_arity = len(set(hidden.premises))
        generator_supported = hidden_arity <= E1_REAL_CANDIDATE_MAX_PREMISES
        forbidden = tuple(DEFAULT_FORBIDDEN_LEAK_TERMS) + tuple(
            t.lower()
            for t in {hidden.qualified_name, hidden.qualified_name.split(".")[-1], goal_node.qualified_name}
        )
        case_audit_ok = True
        leaked: set[str] = set()
        candidates: list[dict[str, Any]] = []
        for rank, r in enumerate(disc["routes"]):
            audit = audit_reasoning_trajectory(r, allowed_node_ids=set(anon["allowed_node_ids"]), forbidden_terms=forbidden)
            if not audit["valid"]:
                case_audit_ok = False
                leaked.update(audit["leaked_terms"])
            lemma = r.get("bridge_lemma")
            if not lemma:
                continue
            blocks: list[str] = []
            if r.get("v4_trivial_bridge"):
                blocks.append(classify_v4_block(r, goal=anon["goal"], nodes=anon["nodes"], known_facts=known_facts))
            if r.get("cross_slot_unaligned"):
                blocks.append(BLOCK_V5)
            if not audit["valid"]:
                blocks.append(BLOCK_AUDIT)
            prem, concl = str(lemma.get("premise", "")), str(lemma.get("conclusion", ""))
            cand = {"premises": [rev.get(prem, prem)], "conclusion": rev.get(concl, concl)}
            # 与合成 E1 同一完整判据（#33）：完整前提集合、结论、前提来源、V4/V5、轨迹
            check = check_full_reconstruction(
                hidden,
                cand,
                derivable,
                trajectory_ok=bool(audit["valid"]),
                v4_trivial_bridge=bool(r.get("v4_trivial_bridge")),
                cross_slot_unaligned=bool(r.get("cross_slot_unaligned")),
            )
            candidates.append(
                {
                    "rank": rank,
                    "blocks": blocks,
                    "v4_reason_codes": list(r.get("v4_reason_codes") or []),
                    "reconstruction_status": check["status"],
                    "full_reconstruction": bool(check["ok"]),
                    "unmatched_hidden_premises": sorted(check.get("unmatched_hidden_premises") or []),
                    # 仅诊断：只看端点（前提 ∈ 隐藏前提、结论 = 隐藏结论），不计分
                    "endpoint_hit": bool(check["matched_premises"]) and check["status"] != "conclusion_mismatch",
                    "closes_goal_if_proved": bool(r.get("bridge_closes_goal_if_proved")),
                }
            )
        for c in candidates:
            for b in c["blocks"]:
                block_counts[b] += 1
        candidates_total += len(candidates)
        scorable = [c for c in candidates if not c["blocks"]]
        candidates_scorable += len(scorable)
        relation_unknown = any(BLOCK_RELATION_MISSING in c["blocks"] for c in candidates)
        hits = [c for c in scorable if c["full_reconstruction"] and c["closes_goal_if_proved"]]
        # 轨迹审计不通过的用例一律不计命中（#34 复审 P1-1）
        hit_any = case_audit_ok and bool(hits)
        hit_top1 = case_audit_ok and bool(hits) and bool(scorable) and hits[0] is scorable[0]
        evaluable = not relation_unknown
        results.append(
            {
                "case_index": idx,
                "hidden_node_id": hidden.node_id,
                "goal_node_id": goal_node.node_id,
                "hidden_rel_path": rel_of.get(hidden.node_id),
                "hidden_qualified_name_sha256": sha256_hex(hidden.qualified_name.encode("utf-8"))[:16],
                "hidden_arity": hidden_arity,
                "generator_supported": generator_supported,
                "best_reconstruction_status": _best_status(candidates),
                "universe_mode": case["universe_mode"],
                "universe_size": len(universe),
                "available_leaf_facts": len(leaves),
                "has_closed_route": disc["has_closed_route"],
                "evaluable": evaluable,
                "rebuilt_top1": hit_top1 if evaluable else None,
                "rebuilt_in_candidates": hit_any if evaluable else None,
                "candidate_routes": len(disc["routes"]),
                "bridge_candidates": candidates,
                "trajectory_audit_valid": case_audit_ok,
                "leaked_terms": sorted(leaked),
                "baselines": base,
            }
        )
    n = len(results)
    ev = [r for r in results if r["evaluable"]]
    n_ev = len(ev)
    top1 = sum(1 for r in ev if r["rebuilt_top1"])
    any_hits = sum(1 for r in ev if r["rebuilt_in_candidates"])
    real_ok = corpus_kind == "real" and bool(prov.get("verified")) and rel_prov["real_eligible"]
    blocked_total = sum(1 for r in results for c in r["bridge_candidates"] if c["blocks"])
    v4_blocked = sum(1 for r in results for c in r["bridge_candidates"] if any(b.startswith("v4_") for b in c["blocks"]))
    all_v4_relation_missing = v4_blocked > 0 and all(
        BLOCK_RELATION_MISSING in c["blocks"]
        for r in results
        for c in r["bridge_candidates"]
        if any(b.startswith("v4_") for b in c["blocks"])
    )
    not_measured_reason = None
    if n == 0:
        status = "not_measured"
        not_measured_reason = "no_sampled_chains"
    elif n_ev == 0:
        status = "not_measured"
        not_measured_reason = NOT_MEASURED_MISSING_RELATION
    else:
        status = "measured_real_corpus" if real_ok else "measured_offline_synthetic"
    downgrade_reason = None
    if n and corpus_kind == "real" and not real_ok:
        why = list(prov.get("reasons") or []) if not prov.get("verified") else []
        why.extend(rel_prov["reasons"])
        downgrade_reason = "请求 real 但不满足真实语料条件：" + "; ".join(why or ["unknown"])
    measured = status != "not_measured"
    composition: dict[str, dict[str, int]] = {}
    for nd in graph["nodes"]:
        composition.setdefault(str(nd.get("rel_path")), {"nodes": 0, "cases_hidden_here": 0, "top1_hits": 0})
        composition[str(nd.get("rel_path"))]["nodes"] += 1
    for res in results:
        slot = composition.setdefault(str(res["hidden_rel_path"]), {"nodes": 0, "cases_hidden_here": 0, "top1_hits": 0})
        slot["cases_hidden_here"] += 1
        slot["top1_hits"] += int(bool(res["rebuilt_top1"]))
    random_ev = sum(r["baselines"]["random_pair_full_expected_hit"] for r in ev)
    oracle_ev = sum(int(r["baselines"]["dangling_oracle_full_hit"]) for r in ev)
    ep_random_ev = sum(r["baselines"]["endpoint_hit_random_pair_expected"] for r in ev)
    ep_oracle_ev = sum(int(r["baselines"]["endpoint_hit_dangling_oracle"]) for r in ev)
    sup_ev = [r for r in ev if r["generator_supported"]]
    sup_top1 = sum(1 for r in sup_ev if r["rebuilt_top1"])
    status_counts: dict[str, int] = {}
    for r in results:
        status_counts[r["best_reconstruction_status"]] = status_counts.get(r["best_reconstruction_status"], 0) + 1
    if not_measured_reason == NOT_MEASURED_MISSING_RELATION:
        note = (
            f"E1_real_atlas 不可测：{n} 个用例均含“仅因缺少可信关系被 V4 拦截”的候选（反事实诊断：把未标注关系"
            "假设为 implication 后同一 V4 审计放行），用例结论不确定；正式比率为 null。阻断原因分布见 "
            "diagnostics.blocked_reason_counts"
            + ("（全部 V4 拦截候选均属缺少可信关系）" if all_v4_relation_missing else "（V4 拦截候选中另有其他原因，见计数）")
        )
    elif not measured:
        note = "无可抽样依赖链或语料为空，未计量"
    else:
        note = (
            "E1_real_atlas：pm-atlas 图谱自动抽样 B->C->D，隐藏 C；宇宙不由答案结构决定，α-等价去标识化后盲搜；"
            f"分子 = 排名第一的可计分桥接（非 V4 拦截、非 V5 未对齐、轨迹审计通过）补上即闭合且按 check_full_reconstruction "
            "完整重建 C（完整前提集合、结论、前提来源）的用例数；多前提 C 超出单前提生成器能力，计为未重建（覆盖率见 "
            "generator_arity_coverage）；"
            f"分母 = 可评用例 {n_ev}/{n}（排除含仅因缺少可信关系被拦候选的用例）。"
            + (f" 降级原因：{downgrade_reason}" if downgrade_reason else "")
            + (" 使用 test_only_fixture 关系标注，仅证明计分路径可达。" if test_only_relations else "")
        )
    metric = make_metric(
        numerator=top1 if measured else None,
        denominator=n_ev if measured else None,
        dataset_id=dataset_id if measured else None,
        measurement_status=status,
        is_real_corpus=status == "measured_real_corpus",
        note=note,
        sample_size=n_ev if measured else None,
    )
    return {
        "level": "E1_real_atlas",
        "corpus_kind": corpus_kind,
        "corpus_label": corpus_label,
        "measurement_status": status,
        "not_measured_reason": not_measured_reason,
        "downgrade_reason": downgrade_reason,
        "provenance": prov,
        "relation_annotations": annotations,
        "relation_provenance": rel_prov,
        "graph_sha256": graph.get("graph_sha256"),
        "corpus_composition": composition,
        "eligible_chains": sample["eligible_chains"],
        "rejected_chains": sample["rejected"],
        "total_cases": n,
        "evaluable_cases": n_ev,
        "evaluable_coverage": _rate(n_ev, n),
        # 正式比率：仅在可测时给出（分母 = 可评用例）
        "reconstruction_rate_top1": _rate(top1, n_ev) if measured else None,
        "reconstruction_rate_any": _rate(any_hits, n_ev) if measured else None,
        "trajectory_clean_rate": _rate(sum(1 for r in ev if r["trajectory_audit_valid"]), n_ev) if measured else None,
        "criterion": "check_full_reconstruction",
        "candidate_max_premises": E1_REAL_CANDIDATE_MAX_PREMISES,
        "generator_supported_cases": len(sup_ev) if measured else None,
        "generator_arity_coverage": _rate(len(sup_ev), n_ev) if measured else None,
        "reconstruction_rate_supported": _rate(sup_top1, len(sup_ev)) if measured else None,
        "partial_premise_match_count": status_counts.get("partial_premise_match", 0),
        # 基线与系统同一完整判据；不做搜索、无轨迹、不做 V4/V5（对基线偏宽）
        "baselines": {
            "random_pair_full_expected_rate": _rate(random_ev, n_ev) if measured else None,
            "dangling_oracle_full_rate": _rate(oracle_ev, n_ev) if measured else None,
        },
        # 只看端点的旧口径：单列，仅诊断，不进正式比率
        "endpoint_hit_baseline": {
            "random_pair_expected_rate": _rate(ep_random_ev, n_ev) if measured else None,
            "dangling_oracle_rate": _rate(ep_oracle_ev, n_ev) if measured else None,
            "note": "只比对端点（单前提 ∈ 隐藏前提、结论 = 隐藏结论），多前提部分命中也算；不是完整重建，不进正式比率",
        },
        "diagnostics": {
            "relation_provenance_reasons": list(rel_prov["reasons"]),
            "bridge_candidates_total": candidates_total,
            "bridge_candidates_scorable": candidates_scorable,
            "bridge_candidates_blocked": blocked_total,
            "bridge_candidates_v4_blocked": v4_blocked,
            "blocked_reason_counts": block_counts,
            "all_v4_blocked_are_missing_relation": all_v4_relation_missing,
            "unevaluable_cases": n - n_ev,
            "rebuilt_top1_evaluable": top1,
            "rebuilt_any_evaluable": any_hits,
            "best_reconstruction_status_counts": dict(sorted(status_counts.items())),
            "hidden_arity_counts": {
                str(k): sum(1 for r in results if r["hidden_arity"] == k) for k in sorted({r["hidden_arity"] for r in results})
            },
            "generator_supported_cases_all": sum(1 for r in results if r["generator_supported"]),
            "endpoint_hit_candidates": sum(1 for r in results for c in r["bridge_candidates"] if c["endpoint_hit"]),
            "full_reconstruction_candidates": sum(
                1 for r in results for c in r["bridge_candidates"] if c["full_reconstruction"]
            ),
            "random_pair_full_expected_hits_all_cases": round(
                sum(r["baselines"]["random_pair_full_expected_hit"] for r in results), 4
            ),
            "dangling_oracle_full_hits_all_cases": sum(int(r["baselines"]["dangling_oracle_full_hit"]) for r in results),
            "endpoint_hit_random_pair_expected_all_cases": round(
                sum(r["baselines"]["endpoint_hit_random_pair_expected"] for r in results), 4
            ),
            "endpoint_hit_dangling_oracle_all_cases": sum(
                int(r["baselines"]["endpoint_hit_dangling_oracle"]) for r in results
            ),
            "counterfactual_note": (
                "v4_missing_trusted_relation 由仅诊断用的反事实复核判定（未标注关系假设为 implication 后同一 V4 审计放行）；"
                "反事实从不计分，也不改写图谱关系。"
            ),
        },
        "tokens_used_actual": 0,
        "metric": metric,
        "cases": results,
    }
