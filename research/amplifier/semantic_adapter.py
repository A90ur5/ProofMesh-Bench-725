"""#35 独立适配层：把 `pm-atlas` 语义旁路（`pm-atlas/semantic-index/v1`）接到组合搜索图谱。

为什么单独一层：

- `atlas_to_graph.py`（#34）只消费引用边，节点关系一律 `unspecified`。本模块**不改它的判定**，
  只在它产出的基础图上按语义旁路重建“前提 ⇒ 结论”节点，并把引用边单独标成 `proof_reference`。
  证明引用不是蕴含关系：它只说明“谁的证明用了谁”，不进入搜索节点的前提。
- 关系来源是程序抽取（`program_extracted_static`），不是人工标注。#34 的
  `relation_provenance` 仍会把这类节点判为“无对应标注记录”，所以本层产出的 E1 一律不会记成
  `measured_real_corpus`；人工标注与自动抽取的结果在报告里分开列。
- fail-closed：旁路与图谱摘要不一致、记录缺失、状态不是 `parsed`、声明含 `sorry`、
  不是 `theorem` / `lemma`，一律不进搜索图，只进 `excluded_nodes` 并附原因。

本模块不猜方向：语义旁路只有 `explicit_implication` / `equivalence` / `unknown` 三类关系，
`unknown` 节点的结论可以是无前提的已证陈述（叶事实），其余 `unknown` 一律排除。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

from .atlas_to_graph import (
    BLOCK_AUDIT,
    BLOCK_V5,
    GRAPH_SCHEMA,
    build_theorem_graph,
    classify_v4_block,
    recompute_entries_sha256,
    run_e1_real_atlas,
)
from .discovery import TheoremNode, derive_closure, discover_routes
from .ir import RELATION_UNSPECIFIED, canonical_json_bytes, load_json_bounded, sha256_hex
from .reconstruction import check_full_reconstruction
from .replay_bench import (
    DEFAULT_FORBIDDEN_LEAK_TERMS,
    anonymize_proof_graph,
    audit_reasoning_trajectory,
)
from .tier2_audit import check_cross_slot_bridge

SEMANTIC_INDEX_SCHEMA = "pm-atlas/semantic-index/v1"
SEMANTIC_GRAPH_SCHEMA = "pm-amplifier/semantic-graph/v1"
SEMANTIC_REPORT_SCHEMA = "pm-amplifier/semantic-report/v1"
SEMANTIC_CORPUS_SCHEMA = "pm-amplifier/semantic-corpus/v1"
KERNEL_RECORD_SCHEMA = "pm-atlas/semantic-kernel-record/v1"
MANUAL_CHECK_SCHEMA = "pm-amplifier/semantic-manual-check/v1"

RELATION_ORIGIN_STATIC = "program_extracted_static"
RELATION_ORIGIN_KERNEL = "program_extracted_kernel"
RELATION_ORIGIN_HUMAN = "human_curated"

SEMANTIC_STATUSES = ("parsed", "partial", "unparsed")
SEMANTIC_RELATIONS = ("explicit_implication", "equivalence", "unknown")
SEMANTIC_TO_GRAPH_RELATION = {"explicit_implication": "implication", "equivalence": "iff"}
STATEMENT_KINDS = ("theorem", "lemma")
PLAIN_STATEMENT_REASON = "no_premises_plain_statement"
MAX_SEMANTIC_BYTES = 256 * 1024 * 1024

_TOKEN_RE = re.compile(r"[^\W\d][\w'!?.\u2080-\u209c]*|\d+|[^\s\w]", re.UNICODE)
_ATOM_RE = re.compile(r"[^\W\d][\w'!?.\u2080-\u209c]*|\d+", re.UNICODE)
_PREFIX_HEADS = {"Eq": "=", "Ne": "≠", "Iff": "↔", "And": "∧", "Or": "∨"}


class SemanticAdapterError(ValueError):
    """语义旁路不合法或与图谱不对应（fail-closed）。"""


def load_semantic_index(path: str | Path, *, max_bytes: int = MAX_SEMANTIC_BYTES) -> dict[str, Any]:
    """严格加载语义旁路 JSON（拒绝符号链接、超限、重复键、NaN/Infinity）。"""
    data = load_json_bounded(Path(path), max_bytes=max_bytes)
    if not isinstance(data, dict) or data.get("schema") != SEMANTIC_INDEX_SCHEMA:
        raise SemanticAdapterError(f"semantic index schema must be {SEMANTIC_INDEX_SCHEMA}")
    if not isinstance(data.get("records"), list):
        raise SemanticAdapterError("semantic index records must be a list")
    return data


def _record_problems(entry: dict[str, Any], rec: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    eid = entry.get("id")
    if rec.get("entry_id") != eid:
        problems.append(f"{eid}: field 'entry_id' differs between atlas and semantic index")
    for key in ("slot_id", "rel_path", "qualified_name", "kind", "file_sha256"):
        if rec.get(key) != entry.get(key):
            problems.append(f"{eid}: field {key!r} differs between atlas and semantic index")
    if rec.get("line_no") != entry.get("line_no"):
        problems.append(f"{eid}: line_no differs between atlas and semantic index")
    status, relation = rec.get("status"), rec.get("relation")
    if status not in SEMANTIC_STATUSES:
        problems.append(f"{eid}: invalid status {status!r}")
    if relation not in SEMANTIC_RELATIONS:
        problems.append(f"{eid}: invalid relation {relation!r}")
    premises = rec.get("premises")
    conclusion = rec.get("conclusion")
    if not isinstance(premises, list) or any(
        not isinstance(p, dict) or not str(p.get("text") or "").strip() for p in premises
    ):
        problems.append(f"{eid}: premises must be a list of objects with non-empty text")
        premises = []
    has_conclusion = isinstance(conclusion, dict) and bool(str(conclusion.get("text") or "").strip())
    if status == "parsed":
        if relation == "explicit_implication" and (not premises or not has_conclusion):
            problems.append(f"{eid}: parsed explicit_implication record lacks premises or conclusion")
        elif relation == "equivalence" and not has_conclusion:
            problems.append(f"{eid}: parsed equivalence record lacks conclusion")
        elif relation == "unknown" and (premises or rec.get("relation_reason") != PLAIN_STATEMENT_REASON):
            problems.append(f"{eid}: parsed unknown record must be a premise-less plain statement")
    elif relation != "unknown" or premises:
        problems.append(f"{eid}: non-parsed record must be relation=unknown with no premises")
    return problems


def semantic_records_sha256(records: list[dict[str, Any]]) -> str:
    """语义载荷摘要：与生成端 `semantic_records_sha256` 同口径（`serde_json::to_vec` 紧凑序列化、
    保持字段顺序、非 ASCII 原样 UTF-8）。"""
    blob = json.dumps(records, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    return sha256_hex(blob)


def validate_semantic_binding(
    atlas: dict[str, Any],
    semantic_index: dict[str, Any],
    *,
    source_recheck: dict[str, str],
) -> None:
    """语义旁路必须与同一趟索引产出的图谱逐条对应，且语义载荷本身与摘要绑定；任何不一致都拒绝（fail-closed）。

    - 位置字段（entry_id/slot_id/rel_path/line_no/qualified_name/kind/file_sha256）逐条与 atlas 对应；
    - `records_sha256` 必须等于对 `records` 实际内容的复算值（只改结论/前提/关系/绑定变量/量词/let 都会被发现）；
    - `source_recheck`：必填，从固定源重新抽取得到的 `{atlas_entries_sha256, records_sha256}`（见
      `recheck_from_source`）。缺失、`None`、类型或摘要无效、或与旁路不一致一律拒绝——即使攻击者把载荷
      和摘要一起重算，也会被固定源比对拦下。
    """
    if not isinstance(atlas, dict) or not isinstance(atlas.get("entries"), list):
        raise SemanticAdapterError("atlas must be an object with an entries list")
    entries = atlas["entries"]
    recomputed = recompute_entries_sha256(atlas)
    problems: list[str] = []
    if semantic_index.get("atlas_entries_sha256") != recomputed:
        problems.append("semantic index atlas_entries_sha256 does not match the atlas entries")
    if atlas.get("entries_sha256") != recomputed:
        problems.append("atlas entries_sha256 does not match its entries")
    records = semantic_index.get("records")
    if not isinstance(records, list) or len(records) != len(entries):
        raise SemanticAdapterError(
            f"semantic index has {len(records) if isinstance(records, list) else 'no'} records "
            f"for {len(entries)} atlas entries"
        )
    if not all(isinstance(r, dict) for r in records):
        raise SemanticAdapterError("semantic index records must be objects")
    declared = semantic_index.get("records_sha256")
    if not isinstance(declared, str) or len(declared) != 64:
        problems.append("semantic index lacks records_sha256 (payload not bound)")
    elif semantic_records_sha256(records) != declared:
        problems.append("semantic index records_sha256 does not match its records (semantic payload edited)")
    if not isinstance(source_recheck, dict):
        problems.append("source_recheck must be a dict containing atlas_entries_sha256 and records_sha256")
    else:
        recheck_atlas = source_recheck.get("atlas_entries_sha256")
        recheck_records = source_recheck.get("records_sha256")
        if not isinstance(recheck_atlas, str) or re.fullmatch(r"[0-9a-fA-F]{64}", recheck_atlas) is None:
            problems.append("source re-extraction lacks valid atlas_entries_sha256")
        elif recheck_atlas.lower() != recomputed.lower():
            problems.append("source re-extraction atlas_entries_sha256 differs from atlas")
        if not isinstance(recheck_records, str) or re.fullmatch(r"[0-9a-fA-F]{64}", recheck_records) is None:
            problems.append("source re-extraction lacks valid records_sha256")
        elif not isinstance(declared, str) or recheck_records.lower() != declared.lower():
            problems.append("source re-extraction records_sha256 differs from semantic index (not from fixed source)")
    for entry, rec in zip(entries, records):
        if not isinstance(entry, dict):
            problems.append("atlas entry must be an object")
            continue
        problems.extend(_record_problems(entry, rec))
    if problems:
        raise SemanticAdapterError("; ".join(problems[:8]) + (f" (+{len(problems) - 8} more)" if len(problems) > 8 else ""))


def recheck_from_source(
    corpus: dict[str, Any],
    pm_atlas_bin: str | Path,
    repo_root: str | Path,
    atlas: dict[str, Any],
    semantic_index: dict[str, Any],
) -> dict[str, str]:
    """从固定语料清单重新运行 pm-atlas，返回 `{atlas_entries_sha256, records_sha256}` 供绑定比对。

    重新抽取写进临时目录，不读调用方传入的旁路文件；语料根必须来自固定清单。
    """
    roots = [(s["slot_id"], str(Path(repo_root) / s["root"])) for s in corpus["slots"]]
    with tempfile.TemporaryDirectory(prefix="pm35-recheck-") as tmp:
        atlas_path = Path(tmp) / "atlas.json"
        sem_path = Path(tmp) / "semantic.json"
        _run_pm_atlas(str(pm_atlas_bin), roots, atlas_path, sem_path)
        fresh_atlas = load_json_bounded(atlas_path, max_bytes=MAX_SEMANTIC_BYTES)
        fresh_sem = load_semantic_index(sem_path)
    return {
        "atlas_entries_sha256": recompute_entries_sha256(fresh_atlas),
        "records_sha256": semantic_records_sha256(fresh_sem["records"]),
    }


def _v5_entry(node: dict[str, Any]) -> dict[str, Any]:
    triple = node.get("triple") if isinstance(node.get("triple"), dict) else {}
    syms = triple.get("non_primitive_symbols")
    return {
        "slot_id": node["slot_id"],
        "qualified_name": node["qualified_name"],
        "primitive_only": bool(node["primitive_only"]),
        "non_primitive_symbols": list(syms) if isinstance(syms, list) else list(node.get("non_primitive_symbols") or []),
        "triple": triple,
    }


def build_semantic_graph(
    atlas: dict[str, Any],
    semantic_index: dict[str, Any],
    *,
    slots: list[str] | None = None,
    exclude_rel_paths: list[str] | tuple[str, ...] | None = None,
    source_recheck: dict[str, str],
) -> dict[str, Any]:
    """在 #34 基础图上按语义旁路重建搜索节点；返回新图，不改输入。

    节点前提 = 声明自身的假设（合取）；节点结论 = 声明的结论陈述；关系来自旁路。
    引用边保留为 `proof_reference` 类型的边（跨槽仍跑 V5），不作为任何节点的前提。
    `source_recheck` 必须来自固定源重新抽取，旁路的载荷摘要必须与之相等。
    """
    validate_semantic_binding(atlas, semantic_index, source_recheck=source_recheck)
    base = build_theorem_graph(atlas, slots=slots, exclude_rel_paths=exclude_rel_paths)
    rec_by_id = {r["entry_id"]: r for r in semantic_index["records"]}
    nodes: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    for n in base["nodes"]:
        rec = rec_by_id.get(n["node_id"])
        common = {
            "node_id": n["node_id"],
            "qualified_name": n["qualified_name"],
            "slot_id": n["slot_id"],
            "kind": n["kind"],
            "rel_path": n.get("rel_path"),
            "line_no": n.get("line_no"),
        }
        if rec is None:
            excluded.append({**common, "reason": "semantic_record_missing"})
        elif n["kind"] not in STATEMENT_KINDS:
            excluded.append({**common, "reason": f"kind_{n['kind']}_not_a_statement"})
        elif n.get("has_sorry"):
            excluded.append({**common, "reason": "has_sorry"})
        elif rec["status"] != "parsed":
            excluded.append({**common, "reason": f"semantic_{rec['status']}:{rec.get('relation_reason')}"})
        else:
            d = dict(n)
            d["premises"] = [p["text"] for p in rec["premises"]]
            d["conclusion"] = rec["conclusion"]["text"]
            d["relation"] = SEMANTIC_TO_GRAPH_RELATION.get(rec["relation"], RELATION_UNSPECIFIED)
            d["relation_origin"] = RELATION_ORIGIN_STATIC
            d["relation_fixture_kind"] = RELATION_ORIGIN_STATIC
            d["relation_source"] = (
                f"pm-atlas semantic-index v1: {rec['relation']} ({rec.get('relation_reason')})"
            )
            d["semantic"] = {
                "status": rec["status"],
                "relation": rec["relation"],
                "relation_reason": rec.get("relation_reason"),
                "binders": rec.get("binders", []),
                "premises": rec["premises"],
                "conclusion": rec["conclusion"],
                "let_bindings": rec.get("let_bindings", []),
                "quantifiers": rec.get("quantifiers", []),
                "structure": rec.get("structure", {}),
                "header_complete": rec.get("header_complete"),
                "legacy_signature_diverges": rec.get("legacy_signature_diverges"),
            }
            nodes.append(d)
    keep = {n["node_id"] for n in nodes}
    for n in nodes:
        refs = list(n.get("dependency_node_ids") or [])
        n["proof_reference_node_ids"] = refs
        n["dependency_node_ids"] = [r for r in refs if r in keep]
    edges: list[dict[str, Any]] = []
    for e in base["edges"]:
        if e["from"] in keep and e["to"] in keep:
            edges.append({**e, "relation": "proof_reference"})
    reasons = Counter(x["reason"] for x in excluded)
    relations = Counter(n["relation"] for n in nodes)
    graph = {
        "schema": SEMANTIC_GRAPH_SCHEMA,
        "base_graph_schema": GRAPH_SCHEMA,
        "atlas_schema_version": atlas.get("schema_version"),
        "atlas_generator": atlas.get("generator"),
        "atlas_entries_sha256": atlas.get("entries_sha256"),
        "semantic_records_sha256": semantic_index.get("records_sha256"),
        "semantic_extractor": semantic_index.get("extractor"),
        "relation_origin": RELATION_ORIGIN_STATIC,
        "excluded_rel_paths": base.get("excluded_rel_paths", []),
        "slots": base.get("slots", []),
        "nodes": nodes,
        "edges": edges,
        "excluded_nodes": excluded,
        "stats": {
            "nodes": len(nodes),
            "edges": len(edges),
            "excluded_nodes": len(excluded),
            "excluded_by_reason": dict(sorted(reasons.items())),
            "relations": dict(sorted(relations.items())),
            "proof_reference_edges": len(edges),
            "cross_slot_edges": sum(1 for e in edges if e.get("cross_slot")),
            "v5_blocked_edges": sum(1 for e in edges if e.get("v5_blocked")),
        },
    }
    graph["graph_sha256"] = sha256_hex(canonical_json_bytes(graph))
    return graph


def same_name_cross_slot_probe(graph: dict[str, Any]) -> list[dict[str, Any]]:
    """同名声明出现在多个槽位时，逐对运行 V5：跨版本未对齐必须显式阻断，不得当成同一条。"""
    by_name: dict[str, list[dict[str, Any]]] = {}
    for n in graph["nodes"]:
        by_name.setdefault(n["qualified_name"], []).append(n)
    out: list[dict[str, Any]] = []
    for name, ns in sorted(by_name.items()):
        for i in range(len(ns)):
            for j in range(i + 1, len(ns)):
                a, b = ns[i], ns[j]
                if a["slot_id"] == b["slot_id"]:
                    continue
                v5 = check_cross_slot_bridge(_v5_entry(a), _v5_entry(b))
                out.append(
                    {
                        "qualified_name": name,
                        "slot_a": a["slot_id"],
                        "slot_b": b["slot_id"],
                        "same_statement_text": a["premises"] == b["premises"] and a["conclusion"] == b["conclusion"],
                        **v5,
                    }
                )
    return out


def run_semantic_e1(
    graph: dict[str, Any],
    *,
    corpus_label: str,
    provenance: dict[str, Any] | None = None,
    seed: int = 20261221,
    max_cases: int = 24,
    max_depth: int = 8,
) -> dict[str, Any]:
    """在语义图上跑 #34 的 `E1_real_atlas`（同一评分函数、同一 V4/V5、同一轨迹审计）。

    结果原样返回，只补两个字段说明关系来源；`measurement_status` 由 #34 的规则决定，
    程序抽取的关系不会让它变成 `measured_real_corpus`。
    """
    e1 = run_e1_real_atlas(
        graph,
        corpus_kind="real",
        corpus_label=corpus_label,
        seed=seed,
        max_cases=max_cases,
        provenance=provenance,
        max_depth=max_depth,
    )
    e1["relation_origin"] = RELATION_ORIGIN_STATIC
    e1["adapter_note"] = (
        "关系来自程序抽取（pm-atlas 语义旁路），不是人工标注：#34 的 relation_provenance 仍判为"
        "无对应标注记录，因此不会记为 measured_real_corpus；自动抽取结果与人工标注结果分开报告。"
    )
    return e1


def _node_to_theorem(n: dict[str, Any]) -> TheoremNode:
    return TheoremNode(
        node_id=n["node_id"],
        slot_id=n["slot_id"],
        qualified_name=n["qualified_name"],
        premises=tuple(n["premises"]),
        conclusion=n["conclusion"],
        assumptions=tuple(n.get("assumptions") or ()),
        primitive_only=bool(n["primitive_only"]),
        triple=n.get("triple") or {},
        relation=str(n.get("relation") or RELATION_UNSPECIFIED),
    )


def _control(
    name: str,
    expected: str,
    hidden: TheoremNode,
    premises: list[str],
    conclusion: str,
    derivable: list[str],
    **flags: Any,
) -> dict[str, Any]:
    check = check_full_reconstruction(
        hidden,
        {"premises": premises, "conclusion": conclusion},
        derivable,
        trajectory_ok=bool(flags.get("trajectory_ok", True)),
        v4_trivial_bridge=bool(flags.get("v4_trivial_bridge", False)),
        cross_slot_unaligned=bool(flags.get("cross_slot_unaligned", False)),
    )
    return {
        "name": name,
        "expected": expected,
        "status": check["status"],
        "ok": bool(check["ok"]),
        "as_expected": check["status"] == expected,
        "unmatched_hidden_premises": check.get("unmatched_hidden_premises", []),
        "missing_premises": check.get("missing_premises", []),
    }


def walkthrough_declaration(
    graph: dict[str, Any],
    qualified_name: str,
    *,
    slot_id: str | None = None,
    seed: int = 20261221,
    max_depth: int = 8,
    max_bridges: int = 5,
) -> dict[str, Any]:
    """对一条真实多前提声明走通 提取 → 遮蔽 → 重建 → 核对。

    1. 提取：语义图节点（前提、结论、关系、来源）。
    2. 遮蔽：把该节点从搜索宇宙里去掉，α-去标识化，隐藏声明名进入泄漏词表。
    3. 重建：只用可见图与叶事实（无前提定理的结论）做双向搜索，逐候选过 V4 / V5 / 轨迹审计，
       再交给正式判据 `check_full_reconstruction`。
    4. 核对：另把一组**手工构造的对照候选**直接送进同一个正式判据（完整匹配作阳性对照，
       缺前提 / 反向推理 / 等价改写 / 循环 / 跨槽未对齐 / 轨迹泄漏 / 前提来源被删作反例）。
       对照候选不是搜索结果，只用来证明判据在真实多前提数据上分得开。
    """
    by_name: dict[str, list[dict[str, Any]]] = {}
    for n in graph["nodes"]:
        by_name.setdefault(n["qualified_name"], []).append(n)
    if qualified_name not in by_name:
        raise SemanticAdapterError(f"declaration {qualified_name!r} is not a searchable node of the semantic graph")
    matches = by_name[qualified_name]
    same_name_slots = sorted({n["slot_id"] for n in matches})
    if slot_id is not None:
        matches = [n for n in matches if n["slot_id"] == slot_id]
        if not matches:
            raise SemanticAdapterError(
                f"declaration {qualified_name!r} has no node in slot {slot_id!r}; slots: {same_name_slots}"
            )
    if len(matches) != 1:
        raise SemanticAdapterError(
            f"declaration {qualified_name!r} is ambiguous across slots {same_name_slots}; pass slot_id explicitly"
        )
    target = matches[0]
    hidden = _node_to_theorem(target)
    visible = [_node_to_theorem(n) for n in graph["nodes"] if n["node_id"] != target["node_id"]]
    leaves = sorted({n.conclusion for n in visible if not n.premises})
    forbidden = tuple(DEFAULT_FORBIDDEN_LEAK_TERMS) + tuple(
        t.lower() for t in {target["qualified_name"], target["qualified_name"].split(".")[-1]}
    )

    anon = anonymize_proof_graph(
        available_facts=leaves,
        goal=target["conclusion"],
        nodes=visible,
        seed=seed,
    )
    disc = discover_routes(
        available_facts=anon["available_facts"],
        goal=anon["goal"],
        nodes=anon["nodes"],
        max_depth=max_depth,
        max_bridges=max_bridges,
    )
    rev = anon["reverse_fact_map"]
    known_facts = [ent["fact"] for ent in derive_closure(anon["available_facts"], anon["nodes"]).values()]
    derivable = [rev.get(f, f) for f in known_facts]
    candidates: list[dict[str, Any]] = []
    case_audit_ok = True
    for rank, r in enumerate(disc["routes"]):
        audit = audit_reasoning_trajectory(r, allowed_node_ids=set(anon["allowed_node_ids"]), forbidden_terms=forbidden)
        if not audit["valid"]:
            case_audit_ok = False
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
                "closes_goal_if_proved": bool(r.get("bridge_closes_goal_if_proved")),
                "trajectory_audit_valid": bool(audit["valid"]),
            }
        )
    hits = [c for c in candidates if c["full_reconstruction"] and not c["blocks"] and c["closes_goal_if_proved"]]

    premises = list(hidden.premises)
    conclusion = hidden.conclusion
    context = sorted(set(premises) | set(leaves))
    controls: list[dict[str, Any]] = [
        _control("full_match", "full_reconstruction", hidden, premises, conclusion, context),
        _control("reverse_inference", "conclusion_mismatch", hidden, [conclusion], premises[0], context),
        _control("equivalence_rewrite", "conclusion_mismatch", hidden, premises, f"({conclusion}) ↔ ({conclusion})", context),
        _control("circular_premise", "premise_mismatch", hidden, premises + [conclusion], conclusion, context),
        _control("extra_premise", "premise_mismatch", hidden, premises + ["0 = 0"], conclusion, context),
        _control("v4_trivial_bridge", "invalid_derivation", hidden, premises, conclusion, context, v4_trivial_bridge=True),
        _control("v5_cross_slot_unaligned", "invalid_derivation", hidden, premises, conclusion, context, cross_slot_unaligned=True),
        _control("trajectory_leak", "invalid_derivation", hidden, premises, conclusion, context, trajectory_ok=False),
        _control("premise_source_removed", "unsupported_premise_source", hidden, premises, conclusion, leaves),
    ]
    if len(premises) >= 2:
        controls.append(_control("missing_first_premise", "partial_premise_match", hidden, premises[1:], conclusion, context))
        controls.append(_control("missing_second_premise", "partial_premise_match", hidden, premises[:1], conclusion, context))
    controls.sort(key=lambda c: c["name"])
    return {
        "declaration": qualified_name,
        "slot_id": target["slot_id"],
        "same_name_slots": same_name_slots,
        "extraction": {
            "relation": target.get("relation"),
            "relation_origin": target.get("relation_origin"),
            "relation_source": target.get("relation_source"),
            "semantic": target.get("semantic"),
        },
        "masking": {
            "hidden_node_id": target["node_id"],
            "visible_nodes": len(visible),
            "leaf_facts": len(leaves),
            "forbidden_terms": sorted(set(forbidden)),
        },
        "reconstruction": {
            "has_closed_route": bool(disc["has_closed_route"]),
            "candidate_routes": len(disc["routes"]),
            "bridge_candidates": len(candidates),
            "blocked_candidates": sum(1 for c in candidates if c["blocks"]),
            "full_reconstruction_hits": len(hits) if case_audit_ok else 0,
            "trajectory_audit_valid": case_audit_ok,
            "best_status": min((c["reconstruction_status"] for c in candidates), default="no_candidate"),
            "candidates": candidates,
        },
        "controls": controls,
        "controls_all_as_expected": all(c["as_expected"] for c in controls),
        "note": (
            "reconstruction 是搜索在真实可见图上的结果；controls 是手工构造、直接送进正式判据 "
            "check_full_reconstruction 的对照候选（阳性对照 + 反例），不是搜索输出。"
        ),
    }


# ---------------------------------------------------------------------------
# 与 Tier-2 内核抽取、人工核对表的对照
# ---------------------------------------------------------------------------

def _take_args(toks: list[str], start: int, n: int) -> tuple[list[list[str]], int]:
    args: list[list[str]] = []
    i = start
    for _ in range(n):
        if i >= len(toks):
            break
        if toks[i] == "(":
            depth = 0
            j = i
            while j < len(toks):
                if toks[j] == "(":
                    depth += 1
                elif toks[j] == ")":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            args.append(toks[i + 1 : j])
            i = j + 1
        else:
            # 内核前缀写法的实参：括号组或单个原子（多个实参靠空白分隔），不合并相邻原子。
            if not _ATOM_RE.fullmatch(toks[i]):
                break
            args.append([toks[i]])
            i += 1
    return args, i


# 内核 pretty printer 的前缀写法 → 中缀/前缀记号（仅用于比较，不参与搜索或计分）。
# 绑定词：`∀ (a : V), body`、`∃ (a : V), body`、`fun (a : V) => body`；lambda 形量词记为 `∀`。
_BINDER_PREFIXES = {"∀": "∀", "∃": "∃", "fun": "∀"}
_BINDER_OPEN = {"(": ")", "⦃": "⦄", "{": "}", "[": "]", "⟨": "⟩"}
_OPERATOR_ALIASES = {
    "Int.instLEInt.le": "≤",
    "Int.instLTInt.lt": "<",
    "Nat.instLENat.le": "≤",
    "Nat.instLTNat.lt": "<",
    "instLE.le": "≤",
    "instLT.lt": "<",
    "LE.le": "≤",
    "LT.lt": "<",
    "GE.ge": "≥",
    "GT.gt": ">",
    "instHAdd.hAdd": "+",
    "HAdd.hAdd": "+",
    "instHSub.hSub": "-",
    "HSub.hSub": "-",
    "instHMul.hMul": "*",
    "HMul.hMul": "*",
    "instHDiv.hDiv": "/",
    "HDiv.hDiv": "/",
    "instHMod.hMod": "%",
    "HMod.hMod": "%",
    "instHPow.hPow": "^",
    "HPow.hPow": "^",
    "List.instMembership.mem": "∈",
    "Membership.mem": "∈",
    "List.instHAppend.hAppend": "++",
    "HAppend.hAppend": "++",
    "List.cons": "::",
}
_CMP_OPERATORS = {"≤", "<", "≥", ">", "∈", "=", "≠", "↔"}
_BIN_OPERATORS = {"+", "-", "*", "/", "%", "^", "++", "::"}
_PREFIX_ARG_COUNT = {
    "≤": 2, "<": 2, "≥": 2, ">": 2, "∈": 2, "=": 2, "≠": 2, "↔": 2,
    "+": 2, "-": 2, "*": 2, "/": 2, "%": 2, "^": 2, "++": 2, "::": 2,
    "Not": 1, "¬": 1, "And": 2, "Or": 2, "∧": 2, "∨": 2,
    "Prod.mk": 2, "Prod.fst": 1, "Prod.snd": 1,
}
_PREFIX_HEADS = {"Eq": "=", "Ne": "≠", "Iff": "↔", "And": "∧", "Or": "∨", "Not": "¬"}


def _atom_base(tok: str) -> str:
    return tok.rsplit(".", 1)[-1] if _ATOM_RE.fullmatch(tok) and not tok[0].isdigit() else tok


def _rewrite_prefix(toks: list[str]) -> list[str]:
    """把内核 pretty printer 的前缀/实例写法改写成与源码一致的中缀记号（仅供形状比较）。

    - 前缀：`Eq a b` → `a = b`、`Not p` → `¬ p`、`And p q` → `p ∧ q`；
    - 实例算子：`Int.instLEInt.le a b` → `a ≤ b`、`instHAdd.hAdd a b` → `a + b`、`List.instMembership.mem xs x` → `xs ∈ x`；
    - 量词：`∀ (a : V), body` / `fun (a : V) => body` → `∀ a, body`（类型注解丢弃，只比较形状）；
    - 投影：`Prod.fst p` / `p.fst` / `p.1` → `p.1`，`Prod.snd` → `p.2`；`Prod.mk a b` → `⟨a, b⟩`；
    - cast 后缀：`xs.length.cast` → `xs.length`。
    """
    out: list[str] = []
    i = 0
    n = len(toks)
    while i < n:
        t = toks[i]
        if t in _BINDER_PREFIXES:
            j = i + 1
            names: list[str] = []
            while j < n:
                tj = toks[j]
                if tj in (",", "=>"):
                    j += 1
                    break
                if tj in _BINDER_OPEN:
                    close = _BINDER_OPEN.get(tj)
                    depth = 0
                    k = j
                    while k < n:
                        if toks[k] == tj:
                            depth += 1
                        elif toks[k] == close:
                            depth -= 1
                            if depth == 0:
                                break
                        k += 1
                    inner = toks[j + 1 : k]
                    # 只保留冒号前的名字（丢弃类型注解）
                    colon = inner.index(":") if ":" in inner else len(inner)
                    names.extend(x for x in inner[:colon] if _ATOM_RE.fullmatch(x))
                    j = k + 1
                    continue
                if _ATOM_RE.fullmatch(tj):
                    names.append(tj)
                    j += 1
                    continue
                break
            out.append(_BINDER_PREFIXES[t])
            out.extend(names)
            out.append(",")
            i = j
            continue
        op = _OPERATOR_ALIASES.get(t)
        if op is None and t in _PREFIX_HEADS:
            op = _PREFIX_HEADS[t]
        if op is not None and op in _PREFIX_ARG_COUNT:
            argc = _PREFIX_ARG_COUNT[op]
            args, j = _take_args(toks, i + 1, argc)
            if len(args) == argc:
                if argc == 1:
                    out.append("¬" if op in ("Not", "¬") else op)
                    out.extend(_rewrite_prefix(args[0]))
                elif op == "∈":
                    # `Membership.mem list elem` → `elem ∈ list`（与源码写法一致）
                    out.extend(_rewrite_prefix(args[1]))
                    out.append(op)
                    out.extend(_rewrite_prefix(args[0]))
                elif op == "::":
                    out.extend(_rewrite_prefix(args[0]))
                    out.append(op)
                    out.extend(_rewrite_prefix(args[1]))
                elif op in _CMP_OPERATORS:
                    out.extend(_rewrite_prefix(args[0]))
                    out.append(op)
                    out.extend(_rewrite_prefix(args[1]))
                else:
                    out.extend(_rewrite_prefix(args[0]))
                    out.append(op)
                    out.extend(_rewrite_prefix(args[1]))
                i = j
                continue
        if t == "Prod.mk":
            args, j = _take_args(toks, i + 1, 2)
            if len(args) == 2:
                out.append("⟨")
                out.extend(_rewrite_prefix(args[0]))
                out.append(",")
                out.extend(_rewrite_prefix(args[1]))
                out.append("⟩")
                i = j
                continue
        if t.endswith(".cast") and _ATOM_RE.fullmatch(t):
            out.append(t[: -len(".cast")])
            i += 1
            continue
        if t.endswith(".fst") and _ATOM_RE.fullmatch(t) and t != "Prod.fst":
            out.append(t[: -len(".fst")])
            out.append(".1")
            i += 1
            continue
        if t.endswith(".snd") and _ATOM_RE.fullmatch(t) and t != "Prod.snd":
            out.append(t[: -len(".snd")])
            out.append(".2")
            i += 1
            continue
        out.append(t)
        i += 1
    return out


_ASCRIPTION_SKIP = {"let", "have", ":=", ";"}
_MEMBERSHIP_RE = re.compile(r"∀\s*([^\s,]+)\s+∈\s+((?:[^,()]|\([^()]*\))+),")


def _desugar_bounded_forall(text: str) -> str:
    """`∀ x ∈ s, P` 与内核的 `∀ x, x ∈ s → P` 同形（仅用于比较）。"""
    return _MEMBERSHIP_RE.sub(lambda m: f"∀ {m.group(1)}, {m.group(1)} ∈ {m.group(2)} →", str(text))


def _strip_ascriptions(toks: list[str]) -> list[str]:
    """去掉 `(term : Type)` 类型标注组，只保留 term（内核输出不含源码里的标注）。"""
    out: list[str] = []
    i = 0
    n = len(toks)
    while i < n:
        if toks[i] == "(":
            depth = 0
            j = i
            while j < n:
                if toks[j] == "(":
                    depth += 1
                elif toks[j] == ")":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            inner = toks[i + 1 : j]
            # 顶层冒号（不在嵌套括号内）
            d = 0
            colon = None
            for k, tk in enumerate(inner):
                if tk == "(":
                    d += 1
                elif tk == ")":
                    d -= 1
                elif tk == ":" and d == 0:
                    # `::` 记号在源码侧被切成两个 `:`，不是类型标注
                    if (k + 1 < len(inner) and inner[k + 1] == ":") or (k > 0 and inner[k - 1] == ":"):
                        continue
                    colon = k
                    break
            if colon is not None:
                out.extend(_strip_ascriptions(inner[:colon]))
                i = j + 1
                continue
        out.append(toks[i])
        i += 1
    return out


def _split_projections(toks: list[str]) -> list[str]:
    """`p.1` / `p.2` 拆成 `p` `.1`，与内核的 `p.fst`/`p.snd` 归一后一致。"""
    out: list[str] = []
    for t in toks:
        if _ATOM_RE.fullmatch(t) and len(t) > 2 and t[-2] == "." and t[-1] in "12":
            out.extend([t[:-2], t[-2:]])
        else:
            out.append(t)
    return out


def _strip_leading_forall(text: str) -> str:
    """内核把结论前的 `∀ xs : T,` 记为绑定变量（不是前提），比较结论时去掉同一前缀。"""
    s = str(text).strip()
    while s.startswith("∀"):
        comma = s.find(",")
        if comma < 0:
            break
        s = s[comma + 1 :].strip()
    return s


def statement_shape(text: str) -> dict[str, Any]:
    """比较用的形状：去命名空间前缀的记号序列，以及去掉括号后的记号多重集。

    内核输出与源码的括号位置不同（pretty printer 会补括号），所以判定用多重集；
    记号序列只作参考。形状只用于核对抽取是否漏项/截断，不参与任何搜索或计分。
    """
    toks = _rewrite_prefix(_TOKEN_RE.findall(_desugar_bounded_forall(str(text))))
    toks = _strip_ascriptions(toks)
    merged: list[str] = []
    for t in toks:
        if t == ":" and merged and merged[-1] == ":":
            merged[-1] = "::"
        else:
            merged.append(t)
    toks = [t for t in merged if t not in _ASCRIPTION_SKIP]
    stripped = [_atom_base(t) for t in _split_projections(toks)]
    bag = Counter(t for t in stripped if t not in ("(", ")"))
    return {"tokens": stripped, "bag": bag}


def _shape_equal(a: str, b: str) -> bool:
    return statement_shape(a)["bag"] == statement_shape(b)["bag"]


def compare_with_kernel(
    semantic_index: dict[str, Any],
    kernel_records: list[dict[str, Any]],
) -> dict[str, Any]:
    """逐声明对照 Tier-1 静态记录与 Tier-2 内核记录。

    判定：
    - `match`：关系一致、前提条数一致、前提与结论的记号多重集一致；
    - `static_conservative`：静态记 `unknown` 而内核给出关系（fail-closed，不算错）；
    - `false_accept`：静态给出关系但与内核不一致（关系、前提条数或形状）；
    - `kernel_unavailable`：没有对应的内核记录（例如模块需要 Mathlib，未编译）。
    """
    by_name = {r["qualified_name"]: r for r in semantic_index["records"]}
    rows: list[dict[str, Any]] = []
    counts = Counter()
    for k in kernel_records:
        if not isinstance(k, dict) or k.get("schema") != KERNEL_RECORD_SCHEMA:
            raise SemanticAdapterError(f"kernel record schema must be {KERNEL_RECORD_SCHEMA}")
        name = k.get("decl")
        s = by_name.get(name)
        if s is None:
            counts["static_record_missing"] += 1
            rows.append({"declaration": name, "verdict": "static_record_missing"})
            continue
        s_rel = s["relation"] if s["status"] == "parsed" else "unknown"
        k_rel = k.get("relation")
        s_prem = [p["text"] for p in s.get("premises", [])]
        k_prem = [p.get("type", "") for p in k.get("premises", [])]
        k_concl = str((k.get("conclusion") or {}).get("text") or "")
        s_concl = str((s.get("conclusion") or {}).get("text") or "")
        details: list[str] = []
        if s_rel != k_rel:
            details.append(f"relation static={s_rel} kernel={k_rel}")
        if len(s_prem) != len(k_prem):
            details.append(f"premise_count static={len(s_prem)} kernel={len(k_prem)}")
        for i, (a, b) in enumerate(zip(s_prem, k_prem)):
            if not _shape_equal(a, b):
                details.append(f"premise[{i}] shape differs")
        if s_concl and k_concl and not _shape_equal(_strip_leading_forall(s_concl), k_concl):
            details.append("conclusion shape differs")
        if s_rel == "unknown" and k_rel != "unknown":
            verdict = "static_conservative"
        elif details:
            verdict = "false_accept"
        else:
            verdict = "match"
        counts[verdict] += 1
        rows.append(
            {
                "declaration": name,
                "verdict": verdict,
                "static_relation": s_rel,
                "kernel_relation": k_rel,
                "static_status": s["status"],
                "static_premise_count": len(s_prem),
                "kernel_premise_count": len(k_prem),
                "kernel_premise_names": [p.get("name") for p in k.get("premises", [])],
                "static_premise_names": [p.get("name") for p in s.get("premises", [])],
                "kernel_axioms": k.get("axioms", []),
                "details": details,
                "static_premises": s_prem if details else [],
                "kernel_premises": k_prem if details else [],
                "static_conclusion": s_concl if details else "",
                "kernel_conclusion": k_concl if details else "",
            }
        )
    kernel_names = {k.get("decl") for k in kernel_records}
    for r in semantic_index["records"]:
        if r["kind"] in STATEMENT_KINDS and r["qualified_name"] not in kernel_names:
            counts["kernel_unavailable"] += 1
            rows.append(
                {
                    "declaration": r["qualified_name"],
                    "verdict": "kernel_unavailable",
                    "static_relation": r["relation"] if r["status"] == "parsed" else "unknown",
                    "static_status": r["status"],
                    "static_premise_count": len(r.get("premises", [])),
                }
            )
    return {
        "kernel_records": len(kernel_records),
        "counts": dict(sorted(counts.items())),
        "rows": sorted(rows, key=lambda r: str(r["declaration"])),
        "note": "形状比较用去括号后的记号多重集；记号写法差异（pretty printer 记法）会落到 false_accept 并附原文，供人工复核。",
    }


def compare_with_manual(semantic_index: dict[str, Any], manual: dict[str, Any]) -> dict[str, Any]:
    """人工核对表（作者自检）与自动抽取逐声明对照；人工标注与自动结果分开列。"""
    if manual.get("schema") != MANUAL_CHECK_SCHEMA:
        raise SemanticAdapterError(f"manual check schema must be {MANUAL_CHECK_SCHEMA}")
    by_name = {r["qualified_name"]: r for r in semantic_index["records"]}
    rows: list[dict[str, Any]] = []
    counts = Counter()
    for item in manual.get("entries", []):
        name = item.get("declaration")
        s = by_name.get(name)
        if s is None:
            counts["static_record_missing"] += 1
            continue
        s_rel = s["relation"] if s["status"] == "parsed" else "unknown"
        h_rel = item.get("relation")
        h_names = list(item.get("premise_names") or [])
        s_names = [p.get("name") for p in s.get("premises", [])]
        agree = s_rel == h_rel and s_names == h_names
        counts["agree" if agree else "disagree"] += 1
        rows.append(
            {
                "declaration": name,
                "agree": agree,
                "human_relation": h_rel,
                "static_relation": s_rel,
                "human_premise_names": h_names,
                "static_premise_names": s_names,
                "human_source": item.get("judged_by"),
                "independent_review": item.get("independent_review"),
            }
        )
    return {
        "entries": len(manual.get("entries", [])),
        "counts": dict(sorted(counts.items())),
        "rows": rows,
        "note": "人工列是作者自检（读源码判读），不是独立复核；独立复核记录一律为空。",
    }


# ---------------------------------------------------------------------------
# 报告与命令行
# ---------------------------------------------------------------------------

def build_report(
    *,
    corpus: dict[str, Any],
    atlas: dict[str, Any],
    semantic_index: dict[str, Any],
    graph: dict[str, Any],
    e1: dict[str, Any],
    walkthrough: dict[str, Any] | None,
    comparison: dict[str, Any] | None,
    manual: dict[str, Any] | None,
    cross_slot_probe: list[dict[str, Any]],
    provenance: dict[str, Any] | None,
    source_recheck: dict[str, str],
) -> dict[str, Any]:
    records = semantic_index["records"]
    statements = [r for r in records if r["kind"] in STATEMENT_KINDS]
    status_counts = Counter(r["status"] for r in statements)
    relation_counts = Counter(r["relation"] for r in statements)
    unknown_reasons = Counter(r["relation_reason"] for r in statements if r["relation"] == "unknown")
    kc = (comparison or {}).get("counts", {})
    mc = (manual or {}).get("counts", {})
    e1_diag = e1.get("diagnostics", {})
    report = {
        "schema": SEMANTIC_REPORT_SCHEMA,
        "corpus_id": corpus.get("corpus_id"),
        "atlas_entries_sha256": atlas.get("entries_sha256"),
        "semantic_records_sha256": semantic_index.get("records_sha256"),
        "semantic_source_recheck": source_recheck,
        "semantic_extractor": semantic_index.get("extractor"),
        "graph_sha256": graph.get("graph_sha256"),
        "counts": {
            "declarations_total": len(records),
            "statement_declarations": len(statements),
            "non_statement_declarations": len(records) - len(statements),
            "parsed": status_counts.get("parsed", 0),
            "partial": status_counts.get("partial", 0),
            "unparsed": status_counts.get("unparsed", 0),
            "relation_explicit_implication": relation_counts.get("explicit_implication", 0),
            "relation_equivalence": relation_counts.get("equivalence", 0),
            "relation_unknown": relation_counts.get("unknown", 0),
            "legacy_signature_diverges": sum(1 for r in records if r.get("legacy_signature_diverges")),
            "searchable_nodes": len(graph["nodes"]),
            "excluded_nodes": len(graph["excluded_nodes"]),
            "e1_total_cases": e1.get("total_cases"),
            "e1_evaluable_cases": e1.get("evaluable_cases"),
            "kernel_correct": kc.get("match"),
            "kernel_false_accept": kc.get("false_accept"),
            "kernel_static_conservative": kc.get("static_conservative"),
            "kernel_unavailable": kc.get("kernel_unavailable"),
            "manual_agree": mc.get("agree"),
            "manual_disagree": mc.get("disagree"),
        },
        "auto_extracted": {
            "origin": RELATION_ORIGIN_STATIC,
            "status_counts": dict(sorted(status_counts.items())),
            "relation_counts": dict(sorted(relation_counts.items())),
            "unknown_by_reason": dict(sorted(unknown_reasons.items())),
            "graph_stats": graph.get("stats"),
            "e1": {
                "measurement_status": e1.get("measurement_status"),
                "not_measured_reason": e1.get("not_measured_reason"),
                "downgrade_reason": e1.get("downgrade_reason"),
                "total_cases": e1.get("total_cases"),
                "evaluable_cases": e1.get("evaluable_cases"),
                "reconstruction_rate_top1": e1.get("reconstruction_rate_top1"),
                "reconstruction_rate_any": e1.get("reconstruction_rate_any"),
                "generator_supported_cases": e1.get("generator_supported_cases"),
                "blocked_reason_counts": e1_diag.get("blocked_reason_counts"),
                "best_reconstruction_status_counts": e1_diag.get("best_reconstruction_status_counts"),
                "bridge_candidates_total": e1_diag.get("bridge_candidates_total"),
                "bridge_candidates_scorable": e1_diag.get("bridge_candidates_scorable"),
            },
            "walkthrough": walkthrough,
            "kernel_comparison": comparison,
            "cross_slot_same_name": cross_slot_probe,
        },
        "human_annotated": {
            "relation_annotations_in_graph": 0,
            "e1_with_human_annotations": "not_run",
            "manual_check": manual,
            "note": "本次没有人工标注的关系进入图谱；人工核对表只用于对照自动抽取，不参与计分。",
        },
        "provenance": provenance,
    }
    report["report_sha256"] = sha256_hex(canonical_json_bytes(report))
    return report


def _run_pm_atlas(binary: str, roots: list[tuple[str, str]], out_atlas: Path, out_semantic: Path) -> None:
    cmd = [binary, "index"]
    for slot, root in roots:
        cmd += ["--root", f"{slot}={root}"]
    cmd += ["--out", str(out_atlas), "--semantic-out", str(out_semantic)]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise SemanticAdapterError(f"pm-atlas index failed ({proc.returncode}): {proc.stderr.strip()[:400]}")


def _load_corpus(path: Path) -> dict[str, Any]:
    corpus = load_json_bounded(path, max_bytes=4 * 1024 * 1024)
    if corpus.get("schema") != SEMANTIC_CORPUS_SCHEMA:
        raise SemanticAdapterError(f"corpus schema must be {SEMANTIC_CORPUS_SCHEMA}")
    return corpus


def _cmd_report(args: argparse.Namespace) -> int:
    repo_root = Path(__file__).resolve().parents[2]
    corpus = _load_corpus(Path(args.corpus))
    roots = [(s["slot_id"], str(repo_root / s["root"])) for s in corpus["slots"]]
    with tempfile.TemporaryDirectory(prefix="pm35-report-") as tmp:
        atlas_path = Path(tmp) / "atlas.json"
        sem_path = Path(tmp) / "semantic.json"
        _run_pm_atlas(args.pm_atlas_bin, roots, atlas_path, sem_path)
        atlas = load_json_bounded(atlas_path, max_bytes=MAX_SEMANTIC_BYTES)
        semantic_index = load_semantic_index(sem_path)
        # 固定源重提取比对：旁路的载荷摘要必须等于对固定语料清单重新抽取的结果。
        recheck = recheck_from_source(corpus, args.pm_atlas_bin, repo_root, atlas, semantic_index)
        graph = build_semantic_graph(atlas, semantic_index, source_recheck=recheck)
        provenance = {
            "verified": False,
            "reasons": ["本报告不重跑来源核验；需要时用 #34 的 verify_atlas_provenance 另行核验"],
            "semantic_recheck_from_source": recheck,
            "semantic_recheck_note": "旁路载荷摘要已与对固定语料清单重新抽取的结果比对一致（records_sha256）；这不替代 #34 的来源核验。",
        }
        e1 = run_semantic_e1(graph, corpus_label=corpus["corpus_id"], provenance=provenance)
        walk = walkthrough_declaration(graph, args.declaration, slot_id=args.slot) if args.declaration else None
        comparison = None
        if args.kernel:
            kernel = load_json_bounded(Path(args.kernel), max_bytes=64 * 1024 * 1024)
            comparison = compare_with_kernel(semantic_index, kernel.get("records", []))
        manual = None
        if args.manual:
            manual_doc = load_json_bounded(Path(args.manual), max_bytes=4 * 1024 * 1024)
            manual = compare_with_manual(semantic_index, manual_doc)
        report = build_report(
            corpus=corpus,
            atlas=atlas,
            semantic_index=semantic_index,
            graph=graph,
            e1=e1,
            walkthrough=walk,
            comparison=comparison,
            manual=manual,
            cross_slot_probe=same_name_cross_slot_probe(graph),
            provenance=provenance,
            source_recheck=recheck,
        )
    text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8", newline="\n")
    else:
        sys.stdout.write(text + "\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m research.amplifier.semantic_adapter")
    sub = parser.add_subparsers(dest="cmd", required=True)
    rep = sub.add_parser("report", help="索引固定语料、构建语义图、跑 E1 与单声明走通，并输出报告")
    rep.add_argument("--corpus", required=True, help="固定语料清单 JSON")
    rep.add_argument("--pm-atlas-bin", required=True, help="pm-atlas 可执行文件路径")
    rep.add_argument("--kernel", help="Tier-2 内核记录 JSON")
    rep.add_argument("--manual", help="人工核对表 JSON")
    rep.add_argument("--declaration", help="要做提取→遮蔽→重建→核对走通的声明全名")
    rep.add_argument("--slot", help="声明所在槽位（同名声明跨槽时必须显式指定）")
    rep.add_argument("--out", help="报告输出路径（缺省写到 stdout）")
    rep.set_defaults(func=_cmd_report)
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (SemanticAdapterError, ValueError, OSError) as exc:
        sys.stderr.write(f"semantic_adapter error: {exc}\n")
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
