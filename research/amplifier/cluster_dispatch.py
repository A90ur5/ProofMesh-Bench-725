"""#26 M3-4：集群作业包分发（dry-run）与证毕/失败双向飞轮回流。

分发（`build_dispatch_package`）：
- 仅接受通过 `validate_goldbach_route_ir` 完整性校验的路线 IR；自治门禁为 `blocked_*`（V4 空心桥接、
  V5 跨槽未对齐）时拒绝出包；
- 作业对接 `contracts/runner-v1/adapter.py`：`validate_job` 校验、`compute_config_sha256` 配置摘要，
  `input_content_sha256 = claim_sha256` 绑定被验证的不可变 claim；
- 交接对接 `contracts/pm-bridge/e6_handoff.py`：按 11 键固定摘录构造 probe 报告，经
  `PMBridgeClient(dry_run=True, outbox_dir=None)` 走 prepare/submit 干跑，不发网络、不落盘；
- 环境变量只记录被剥离的**键名**（复用 adapter `build_clean_env`），绝不写入任何值。

回流（`ingest_flywheel`）：
- 证毕：校验 `claim_sha256` 绑定、`closure_sha256`（LF 归一化 Lean 源 SHA-256）、零 `sorry`/`admit`、
  零本地 `axiom`、`#print axioms` 结果仅含 {propext, Classical.choice, Quot.sound}；
  输出图谱补丁 + 通过 `kb/scripts/validate_kb.py` 的 `auto_data.d` 草稿条目（`status=draft`）；
- 失败：输出 `pm-barrier-ledger` JSONL 陷阱包（CRLF 归一化 SHA-256、ID 不得覆盖内置账本、
  行数/单行/总大小上限），并以“内置账本 + 陷阱包”刷新 `CircuitBreakerRouter` 后持久化状态。
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any

from .circuit_breaker import (
    EMBEDDED_LEDGER_REL,
    REPO_ROOT,
    CircuitBreakerRouter,
    RouterStateError,
    load_barrier_clusters,
    router_state_lock,
)
from .contracts_bridge import load_contract
from .derivation_check import verify_derivation
from .ir import (
    STRUCTURAL_CHECK_BUDGET_STEPS,
    canonical_json_bytes,
    detect_trivial_bridge_reduction,
    load_json_bounded,
    normalize_statement_strict,
    sha256_hex,
    structural_check_scope,
    validate_goldbach_route_ir,
)
from .tier2_audit import KNOWN_DRIFT_SYMBOLS, check_cross_slot_bridge

PACKAGE_SCHEMA = "pm-amplifier/cluster-dispatch/v1"
CLOSURE_SCHEMA = "pm-amplifier/flywheel-closure/v1"
FAILURE_SCHEMA = "pm-amplifier/flywheel-failure/v1"
PATCH_SCHEMA = "pm-amplifier/atlas-graph-patch/v1"
DISPATCH_RUNNER_KIND = "amplifier_route_verify"
STANDARD_AXIOMS = frozenset({"propext", "Classical.choice", "Quot.sound"})
TRAP_STATUSES = ("BARRIER", "FALSE", "LOSS")
TRAP_MAX_PACK_BYTES = 1024 * 1024
TRAP_MAX_LINE_BYTES = 16384
TRAP_MAX_ROWS = 512
MAX_LEAN_SOURCE_BYTES = 2 * 1024 * 1024
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class DispatchError(ValueError):
    pass


class FlywheelError(ValueError):
    pass


# ---------------------------------------------------------------------------
# 分发
# ---------------------------------------------------------------------------


# #26 M3 复审 F7：runner-v1 adapter 的精确名单之外，再按后缀/子串规则保守剥离（只记录键名）。
SENSITIVE_ENV_SUFFIXES = ("_TOKEN", "_KEY", "_SECRET", "_PASSWORD", "_PASSWD", "_PAT", "_CREDENTIALS")
SENSITIVE_ENV_SUBSTRINGS = ("SECRET", "PASSWORD", "PASSWD", "CREDENTIAL", "TOKEN", "PRIVATE_KEY", "API_KEY", "ACCESS_KEY")


def is_sensitive_env_key(key: str) -> bool:
    adapter = load_contract("runner_adapter")
    up = key.upper()
    return (
        key in adapter.SENSITIVE_ENV_EXACT
        or key.startswith(adapter.SENSITIVE_ENV_PREFIXES)
        or up.endswith(SENSITIVE_ENV_SUFFIXES)
        or any(s in up for s in SENSITIVE_ENV_SUBSTRINGS)
    )


def stripped_env_keys(environ: dict[str, str] | None = None) -> list[str]:
    env = dict(os.environ if environ is None else environ)
    return sorted(k for k in env if is_sensitive_env_key(k))


def clean_dispatch_env(environ: dict[str, str] | None = None) -> dict[str, str]:
    """作业运行环境：去掉全部敏感键（adapter 精确名单 + 后缀/子串规则）。"""
    env = dict(os.environ if environ is None else environ)
    return {k: v for k, v in env.items() if not is_sensitive_env_key(k)}


def recompute_route_gates(route_ir: dict[str, Any]) -> dict[str, Any]:
    """在共享结构判定预算作用域内重算（外层已有作用域时复用外层预算）。"""
    with structural_check_scope(STRUCTURAL_CHECK_BUDGET_STEPS):
        return _recompute_route_gates(route_ir)


def _recompute_route_gates(route_ir: dict[str, Any]) -> dict[str, Any]:
    """#26 M3 复审 P1-3：分发门禁不信任 verifier_receipt 中的自报布尔值，按 claim 内容重算 V4/V5。

    - V4：对 `claim.bridge_lemmas` 重跑 `detect_trivial_bridge_reduction`；
    - V5：对 `claim.theorem_triples` 两两（不同槽位）重跑 `check_cross_slot_bridge`；缺 `slot_id` 的三元组
      归入 `<unknown_slot>`（与任何已知槽位都算跨槽，从而必须原语对齐）。
    """
    claim = route_ir["claim"]
    lemmas = [b for b in (claim.get("bridge_lemmas") or []) if isinstance(b, dict)]
    v4_hit, v4_reasons = detect_trivial_bridge_reduction(
        goal_statement=str(claim.get("goal_statement") or ""), bridge_lemmas=lemmas, theorem_index=None
    )
    triples = []
    for t in claim.get("theorem_triples") or []:
        if isinstance(t, dict):
            tt = dict(t)
            if not isinstance(tt.get("slot_id"), str) or not tt.get("slot_id"):
                tt["slot_id"] = "<unknown_slot>"
            if not isinstance(tt.get("primitive_only"), bool):
                tt["primitive_only"] = False
            triples.append(tt)
    v5_checks = []
    for i in range(len(triples)):
        for j in range(i + 1, len(triples)):
            if triples[i]["slot_id"] != triples[j]["slot_id"]:
                v5_checks.append(check_cross_slot_bridge(triples[i], triples[j]))
    v5_unaligned = any(c.get("cross_slot_unaligned") for c in v5_checks)
    return {
        "v4_trivial_bridge": bool(v4_hit),
        "v4_reasons": v4_reasons,
        "v5_cross_slot_unaligned": v5_unaligned,
        "v5_pair_checks": len(v5_checks),
        "v5_blocking_symbols": sorted({s for c in v5_checks for s in c.get("blocking_symbols") or []}),
    }


# 复审第 4 轮 P2：叶子/推导节点的 kind 用白名单（只接受 theorem/lemma），def/instance/structure/abbrev/
# class/inductive/example/axiom/opaque 一律不能充当“已证结论”。
_PROVED_ATLAS_KINDS = frozenset({"theorem", "lemma"})
ATLAS_PROVENANCE_UNVERIFIED = "atlas_provenance_unverified"


def check_route_derivation(
    route_derivation: dict[str, Any],
    *,
    claim_goal: str | None = None,
    claim_assumptions: list[str] | tuple[str, ...] = (),
    pm_atlas_bin: str | Path | None = None,
) -> dict[str, Any]:
    """闭合路线的推导树复核（第一战役 `derivation_check.verify_derivation`，与搜索代码路径分离）。

    `route_derivation = {route, goal, available_facts, atlas[, corpus_roots]}`：
    - `atlas` 是 pm-atlas JSON；**定理节点由本函数从 atlas 重建**（`build_theorem_graph`），调用方给的
      `nodes` 一律拒绝（复审 P1-A：防止伪造图谱外的 `(A)→G` 节点）。
    - 推导树实际用到的叶子事实必须是 atlas 中的“叶子已证声明”（无图谱内依赖、非 sorry、非 axiom/opaque）
      或 Route IR `claim.explicit_assumptions`；目标本身不得作叶子；其余一律拒绝（防止把缺失前提写成事实）。
    - 推导树用到的全部 atlas 节点两两重跑 V5 `check_cross_slot_bridge`（复审 P1-B）。
    - `derivation_sha256` 覆盖 (derivation, goal, available_facts, atlas entries_sha256 重算值, graph_sha256)。
    - 推导树节点与叶子声明的 kind 必须是 theorem/lemma（白名单）；同一归一化结论在 atlas 中出现多次
      （例如不同槽位同名声明）且被推导触及时直接拒绝，不按“后写覆盖”择一（复审第 4 轮 P2）。
    - **来源核验是硬门槛**（复审第 4 轮 P1 / rev4 P2-1）：必须给出 `corpus_roots`，且
      `verify_atlas_provenance(...).verified=True`（含 pm-atlas 重新索引比对）；否则 `ok=False`，
      错误以 `atlas_provenance_unverified` 开头。注意：核验只证明 atlas 是给定目录的索引，不证明该目录是 Mathlib。
    """
    from .atlas_to_graph import AtlasGraphError, build_theorem_graph, recompute_entries_sha256, theorem_nodes_from_graph
    from .atlas_to_graph import verify_atlas_provenance

    def fail(errs: list[str]) -> dict[str, Any]:
        return {"ok": False, "errors": errs, "derivation_sha256": None, "theorem_node_ids": [], "leaf_facts": [],
                "assumption_leaves": [], "v5_checks": [], "cross_slot_unaligned": False,
                "atlas_entries_sha256": None, "graph_sha256": None, "atlas_provenance": None,
                "verifier": "derivation_check.verify_derivation"}

    errors: list[str] = []
    rd = route_derivation if isinstance(route_derivation, dict) else {}
    route, goal, facts, atlas = rd.get("route"), rd.get("goal"), rd.get("available_facts"), rd.get("atlas")
    if "nodes" in rd:
        errors.append("route_derivation.nodes 不被接受：定理节点必须由校验方从 atlas 重建（不信任调用方）")
    if not isinstance(route, dict) or not isinstance(goal, str) or not goal.strip():
        errors.append("route_derivation 需要 route（对象）与非空 goal")
    if not isinstance(facts, list) or not all(isinstance(f, str) for f in facts):
        errors.append("route_derivation.available_facts 必须是字符串列表")
    if not isinstance(atlas, dict):
        errors.append("route_derivation.atlas（pm-atlas JSON）必需")
    if errors:
        return fail(errors)
    assert isinstance(route, dict) and isinstance(goal, str) and isinstance(facts, list) and isinstance(atlas, dict)
    try:
        graph = build_theorem_graph(atlas)
    except (AtlasGraphError, KeyError, TypeError, ValueError) as exc:
        return fail([f"atlas 无法重建图谱: {exc}"])
    nodes = theorem_nodes_from_graph(graph)
    gnodes = {d["node_id"]: d for d in graph["nodes"]}
    by_fact: dict[str, dict[str, Any]] = {}
    ambiguous: set[str] = set()
    for d in graph["nodes"]:
        k = normalize_statement_strict(d["conclusion"])
        if k in by_fact:
            ambiguous.add(k)
        else:
            by_fact[k] = d
    entries_sha = recompute_entries_sha256(atlas)

    if route.get("closed") is not True:
        errors.append("路线不是闭合路线（closed!=true），不能按闭合派发")
    deriv = route.get("derivation")
    chk = verify_derivation(deriv, goal=goal, available_facts=facts, nodes=nodes)
    errors.extend(chk["errors"])
    if chk["ok"] and sorted(set(route.get("path_node_ids") or [])) != sorted(set(chk["theorem_node_ids"])):
        errors.append("path_node_ids 与推导树实际使用的定理不一致")
    if claim_goal is not None and normalize_statement_strict(goal) != normalize_statement_strict(claim_goal):
        errors.append("推导目标与 Route IR claim.goal_statement 不一致（严格归一化）")

    goal_key = normalize_statement_strict(goal)
    assumption_keys = {normalize_statement_strict(a) for a in claim_assumptions if isinstance(a, str)}
    leaf_nodes: list[dict[str, Any]] = []
    assumption_leaves: list[str] = []
    for leaf in chk["leaf_facts"]:
        key = normalize_statement_strict(leaf)
        if key == goal_key:
            errors.append(f"目标本身被当作叶子事实: {leaf!r}")
            continue
        if key in ambiguous:
            errors.append(f"叶子事实 {leaf!r} 在 atlas 中对应多个同名声明（可能跨槽顶替），拒绝择一")
            continue
        hit = by_fact.get(key)
        if hit is not None:
            if hit["dependency_node_ids"]:
                errors.append(f"叶子事实 {leaf!r} 在 atlas 中仍有未展开的图谱内依赖（缺失前提不能写成已知事实）")
            elif hit.get("has_sorry"):
                errors.append(f"叶子事实 {leaf!r} 对应声明含 sorry")
            elif str(hit.get("kind")) not in _PROVED_ATLAS_KINDS:
                errors.append(f"叶子事实 {leaf!r} 对应 {hit.get('kind')} 声明，不是 theorem/lemma 已证结论")
            else:
                leaf_nodes.append(hit)
        elif key in assumption_keys:
            assumption_leaves.append(leaf)
        else:
            errors.append(f"叶子事实 {leaf!r} 既不是 atlas 已证叶子声明，也不是 claim.explicit_assumptions")
    used = [gnodes[n] for n in chk["theorem_node_ids"] if n in gnodes]
    if goal_key in ambiguous:
        errors.append("目标在 atlas 中对应多个同名声明（可能跨槽顶替），拒绝择一")
    for d in used:
        if d.get("has_sorry"):
            errors.append(f"推导用到的声明 {d['qualified_name']} 含 sorry")
        if str(d.get("kind")) not in _PROVED_ATLAS_KINDS:
            errors.append(f"推导用到的声明 {d['qualified_name']} 的 kind={d.get('kind')!r} 不是 theorem/lemma")
        if normalize_statement_strict(d["conclusion"]) in ambiguous:
            errors.append(f"推导用到的声明 {d['qualified_name']} 在 atlas 中有同名声明（可能跨槽顶替），拒绝择一")
    tree_nodes = {d["node_id"]: d for d in used + leaf_nodes}
    ids = sorted(tree_nodes)
    v5_checks = []
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            x, y = tree_nodes[ids[i]], tree_nodes[ids[j]]
            if x["slot_id"] != y["slot_id"]:
                v5_checks.append(check_cross_slot_bridge(x, y))
    unaligned = any(c.get("cross_slot_unaligned") for c in v5_checks)
    if unaligned:
        errors.append("推导树跨槽且含非原语符号（V5 cross_slot_unaligned）")
    provenance = None
    roots = rd.get("corpus_roots")
    if isinstance(roots, dict) and roots:
        provenance = verify_atlas_provenance(atlas, corpus_roots=roots, pm_atlas_bin=pm_atlas_bin)
        if not provenance["verified"]:
            errors.append(f"{ATLAS_PROVENANCE_UNVERIFIED}: " + "; ".join(provenance.get("reasons") or ["verified=False"]))
    else:
        errors.append(f"{ATLAS_PROVENANCE_UNVERIFIED}: 未提供 corpus_roots，无法核验 atlas 是语料目录的真实索引")
    bound = {
        "derivation": deriv,
        "goal": goal,
        "available_facts": sorted(facts),
        "atlas_entries_sha256": entries_sha,
        "graph_sha256": graph["graph_sha256"],
    }
    return {
        "ok": not errors,
        "errors": errors,
        "derivation_sha256": sha256_hex(canonical_json_bytes(bound)) if isinstance(deriv, dict) else None,
        "theorem_node_ids": list(chk["theorem_node_ids"]),
        "leaf_facts": list(chk["leaf_facts"]),
        "assumption_leaves": assumption_leaves,
        "tree_primitive_only": bool(tree_nodes) and all(d.get("primitive_only") is True for d in tree_nodes.values()),
        "v5_checks": v5_checks,
        "cross_slot_unaligned": unaligned,
        "atlas_entries_sha256": entries_sha,
        "graph_sha256": graph["graph_sha256"],
        "atlas_provenance": None if provenance is None else {
            "verified": provenance["verified"], "reasons": provenance.get("reasons", [])},
        "verifier": "derivation_check.verify_derivation",
    }


def build_dispatch_package(
    *,
    route_ir: dict[str, Any],
    project_id: str,
    work_id: str,
    request_id: str,
    proposal: dict[str, Any] | None = None,
    lean_targets: list[str] | None = None,
    timeout_secs: int = 3600,
    route_derivation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """生成干跑作业包；任何门禁/校验失败都 fail-closed（返回 `dispatchable=False` 或抛错）。

    给出 `route_derivation` 时按“闭合路线”派发：推导树必须通过 `check_route_derivation`，否则
    `blocked_reason=derivation_check_failed`。V4/V5 重算与推导复核在同一个 `structural_check_scope`
    共享预算内执行（预算耗尽 fail-closed）。
    """
    with structural_check_scope(STRUCTURAL_CHECK_BUDGET_STEPS):
        return _build_dispatch_package(
            route_ir=route_ir,
            project_id=project_id,
            work_id=work_id,
            request_id=request_id,
            proposal=proposal,
            lean_targets=lean_targets,
            timeout_secs=timeout_secs,
            route_derivation=route_derivation,
        )


def _build_dispatch_package(
    *,
    route_ir: dict[str, Any],
    project_id: str,
    work_id: str,
    request_id: str,
    proposal: dict[str, Any] | None,
    lean_targets: list[str] | None,
    timeout_secs: int,
    route_derivation: dict[str, Any] | None,
) -> dict[str, Any]:
    try:
        validate_goldbach_route_ir(route_ir)
    except ValueError as exc:
        raise DispatchError(f"route IR rejected: {exc}") from exc
    adapter = load_contract("runner_adapter")
    e6 = load_contract("e6_handoff")
    claim_sha = route_ir["claim_sha256"]
    claim = route_ir["claim"]
    receipt = route_ir["verifier_receipt"]
    gate = receipt.get("autonomy_gate") or {}
    decision = str(gate.get("decision") or "")
    targets = sorted({t for t in (lean_targets or []) if isinstance(t, str) and t})
    for t in targets:
        if not adapter.is_safe_relative_path(t):
            raise DispatchError(f"unsafe lean target path: {t!r}")

    # 重算门禁（只增不减：自报的阻断仍然生效，自报的“通过”不被采信）。
    recomputed = recompute_route_gates(route_ir)
    blocked_reason = None
    if recomputed["v4_trivial_bridge"]:
        blocked_reason = "v4_trivial_bridge_recomputed"
    elif recomputed["v5_cross_slot_unaligned"]:
        blocked_reason = "v5_cross_slot_unaligned_recomputed"
    elif receipt.get("v4_trivial_bridge_detected"):
        blocked_reason = "v4_trivial_bridge"
    elif receipt.get("v5_cross_slot_unaligned"):
        blocked_reason = "v5_cross_slot_unaligned"
    elif decision.startswith("blocked_") or decision.startswith("paused_"):
        blocked_reason = decision
    derivation_check = None
    blocked_detail = None
    if route_derivation is not None:
        derivation_check = check_route_derivation(
            route_derivation,
            claim_goal=str(claim.get("goal_statement") or ""),
            claim_assumptions=list(claim.get("explicit_assumptions") or []),
        )
        if blocked_reason is None and not derivation_check["ok"]:
            blocked_reason = "derivation_check_failed"
            if any(str(e).startswith(ATLAS_PROVENANCE_UNVERIFIED) for e in derivation_check["errors"]):
                blocked_detail = ATLAS_PROVENANCE_UNVERIFIED
    receipt_sha = sha256_hex(canonical_json_bytes(receipt))
    base = {
        "schema": PACKAGE_SCHEMA,
        "claim_sha256": claim_sha,
        "verifier_receipt_sha256": receipt_sha,
        "recomputed_gates": recomputed,
        "route_kind": "closed_derivation" if route_derivation is not None else "open_claim",
        "derivation_check": derivation_check,
        "blocked_detail": blocked_detail,
        "route_id": claim.get("route_id"),
        "gate_decision": decision,
        "env_policy": {
            "stripped_sensitive_env_keys": stripped_env_keys(),
            "values_recorded": False,
        },
        "dry_run": True,
        "proposal": proposal,
    }
    if blocked_reason:
        pkg = {**base, "dispatchable": False, "blocked_reason": blocked_reason, "runner_job": None, "handoff": None}
        pkg["package_sha256"] = sha256_hex(canonical_json_bytes(pkg))
        return pkg

    job = {
        "schema_version": 1,
        "job_id": f"m3-{claim_sha[:24]}",
        "runner_kind": DISPATCH_RUNNER_KIND,
        "timeout_secs": int(timeout_secs),
        "resource_limits": {"max_memory_mb": 8192, "max_cpus": 4, "max_output_bytes": 4 * 1024 * 1024, "network": "none"},
        "params": {
            "claim_sha256": claim_sha,
            "verifier_receipt_sha256": receipt_sha,
            "route_id": claim.get("route_id"),
            "proposal_id": claim.get("proposal_id"),
            "lean_targets": targets,
            "derivation_sha256": derivation_check["derivation_sha256"] if derivation_check else None,
            "require_zero_sorry": True,
            "allowed_axioms": sorted(STANDARD_AXIOMS),
        },
        "project_id": project_id,
        "work_id": work_id,
        "request_id": request_id,
        "input_content_sha256": claim_sha,
    }
    errs = adapter.validate_job(job)
    if errs:
        raise DispatchError("runner job invalid: " + "; ".join(errs))
    cfg_sha = adapter.compute_config_sha256(job)

    report = {
        "candidate_id": str(claim.get("route_id")),
        "config_sha256": cfg_sha,
        "control_precondition_match": False,
        "deduction": "pending_cluster_formal_verification",
        "missing_inputs": ["lean_closure"],
        "proof_status": "unverified",
        "report_sha256": sha256_hex(canonical_json_bytes({"claim_sha256": claim_sha, "config_sha256": cfg_sha})),
        "rough_control_verdict": "not_run",
        "samples": [],
        "source_sha256": claim_sha,
        "split": "explore",
    }
    excerpt_text, excerpt_sha = e6.build_probe_report_excerpt(report)
    client = e6.PMBridgeClient(base_url="http://127.0.0.1:0", token=None, outbox_dir=None, dry_run=True)
    record = client.prepare_delivery(
        project_id=project_id,
        work_id=work_id,
        work_version=1,
        lease_epoch=1,
        request_id=request_id,
        kind="probe_report",
        config_sha256=cfg_sha,
        evidence_level="numerical",
        content_text=excerpt_text,
        input_fingerprint=f"sha256:{claim_sha}",
    )
    resp = client.submit_delivery(record)
    pkg = {
        **base,
        "dispatchable": True,
        "blocked_reason": None,
        "runner_job": job,
        "config_sha256": cfg_sha,
        "handoff": {
            "stage": "dry-run",
            "excerpt_keys": list(e6.EXCERPT_KEYS),
            "excerpt_sha256": excerpt_sha,
            "expected_content_sha256": record["expected_content_sha256"],
            "dry_run_response_is_dry_run": bool(resp.get("dry_run")),
        },
    }
    pkg["package_sha256"] = sha256_hex(canonical_json_bytes(pkg))
    return pkg


def verify_dispatch_package(pkg: dict[str, Any]) -> None:
    body = {k: v for k, v in pkg.items() if k != "package_sha256"}
    if pkg.get("schema") != PACKAGE_SCHEMA or pkg.get("package_sha256") != sha256_hex(canonical_json_bytes(body)):
        raise FlywheelError("dispatch package digest mismatch (tampered)")
    job = pkg.get("runner_job")
    if pkg.get("dispatchable") and (not isinstance(job, dict) or job.get("input_content_sha256") != pkg.get("claim_sha256")):
        raise FlywheelError("dispatch package runner job not bound to claim_sha256")


# ---------------------------------------------------------------------------
# 证毕回流
# ---------------------------------------------------------------------------


_IDENT_CHARS = re.compile(r"[A-Za-z0-9_'!?\u00c0-\u1fff\u2100-\u214f\U0001d400-\U0001d7ff.]")
_CHAR_LIT = re.compile(r"'(?:\\(?:x[0-9a-fA-F]{2}|u\{[0-9a-fA-F]+\}|.)|[^\\'\n])'")


def strip_lean_noncode(src: str) -> str:
    """Lean 词法近似：剔除（嵌套）块注释、行注释、普通/原始字符串与字符字面量，只保留代码 token。

    #26 M3 复审 P1-4/F2：旧实现不识别字符字面量 `'"'` 与原始字符串 `r#"…"#`，可借此把
    `sorry` 藏进“伪字符串”。字面量均被替换为空格，标识符中的撇号（`h'`）不当作字符字面量。
    """
    out: list[str] = []
    i = 0
    n = len(src)
    while i < n:
        if src.startswith("/-", i):
            depth = 1
            i += 2
            while i < n and depth:
                if src.startswith("/-", i):
                    depth += 1
                    i += 2
                elif src.startswith("-/", i):
                    depth -= 1
                    i += 2
                else:
                    i += 1
            out.append(" ")
            continue
        if src.startswith("--", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
            continue
        prev = src[i - 1] if i else " "
        prev_is_ident = bool(_IDENT_CHARS.match(prev))
        m_raw = re.match(r'r(#*)"', src[i:]) if src[i] == "r" and not prev_is_ident else None
        if m_raw:
            hashes = m_raw.group(1)
            end = src.find('"' + hashes, i + len(m_raw.group(0)))
            i = n if end < 0 else end + 1 + len(hashes)
            out.append(" ")
            continue
        if src[i] == '"':
            j = i + 1
            while j < n and src[j] != '"':
                j += 2 if src[j] == "\\" else 1
            out.append(" ")
            i = j + 1
            continue
        if src[i] == "'" and not prev_is_ident:
            m = _CHAR_LIT.match(src, i)
            if m:
                out.append(" ")
                i = m.end()
                continue
        out.append(src[i])
        i += 1
    return "".join(out)


def lean_closure_sha256(source: str) -> str:
    return sha256_hex(source.replace("\r\n", "\n").encode("utf-8"))


_FORBIDDEN_PROOF_TOKENS = ("sorry", "admit", "sorryAx", "native_decide", "ofReduceBool", "ofReduceNat", "implemented_by", "extern")
_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_'.])([A-Za-z_][A-Za-z0-9_']*)")
# #26 M3 复审 P1-D / rev4 P2-1：元编程/内核旁路。按“点分标识符的任一分量”匹配（词边界），
# 正常证明不会用到这些名字；一旦出现，静态审计无法保证内核实际检查了目标声明，一律拒绝。
_META_PROOF_COMPONENTS = frozenset(
    {
        "run_cmd", "run_elab", "run_meta", "run_tac", "elab", "elab_rules", "macro", "macro_rules", "syntax",
        "addDecl", "addAndCompile", "addDeclarationRanges", "initialize", "builtin_initialize",
        "skipKernelTC", "Elab", "CoreM", "MetaM", "TermElabM", "command_elab", "term_elab", "builtin_command_elab",
        "builtin_term_elab", "builtin_tactic",
        "CommandElabM", "TacticM", "liftCoreM", "liftTermElabM", "liftCommandElabM", "modifyEnv", "setEnv",
        "evalExpr", "evalConst", "unsafeCast", "unsafeEvalExpr", "trustCompiler",
    }
)
# 复审第 4 轮 P2 / rev4 P3-3：Kernel/Meta/Environment 是常见数学命名空间分量（如 ProbabilityTheory.Kernel），
# 只在限定名 Lean.Kernel / Lean.Meta / Lean.Environment（及其子名）出现时拒绝。
_LEAN_QUALIFIED_ONLY = frozenset({"Kernel", "Meta", "Environment"})
# 复审第 4 轮 rev4 P3-4：闭包 import 白名单（Init/Std/Mathlib 及仓库内 Lean 工具包模块）。
_IMPORT_ROOTS = ("Init", "Std", "Mathlib")
# 复审第 4 轮 rev4 P3：`import` 与模块名之间允许换行（含注释剥离后留下的换行），用 \s+ 而非 [ \t]+。
_IMPORT_RE = re.compile(r"^[ \t]*(?:(?:public|private|meta)\s+)*import\s+([^\n]+)$", re.MULTILINE)
_GUILLEMET_RE = re.compile(r"«([^»\n]*)»")


def _repo_lean_kit_modules() -> frozenset[str]:
    kits = Path(__file__).resolve().parents[2] / "kb" / "entries" / "lean_kits.d"
    if not kits.is_dir():
        return frozenset()
    return frozenset(f.stem for f in kits.glob("*/*.lean") if f.is_file() and not f.is_symlink())


def _import_allowed(mod: str) -> bool:
    if any(mod == r or mod.startswith(r + ".") for r in _IMPORT_ROOTS):
        return True
    return mod in _repo_lean_kit_modules()


_DOTTED_RE = re.compile(r"(?<![A-Za-z0-9_'.])([A-Za-z_][A-Za-z0-9_']*(?:\.[A-Za-z_][A-Za-z0-9_']*)*)")
_HASH_CMD_RE = re.compile(r"(?<![A-Za-z0-9_'])#(eval!?|exit|reduce_cmd|guard_cmd)(?![A-Za-z0-9_'])")
_SET_OPTION_DEBUG_RE = re.compile(r"(?<![A-Za-z0-9_'.])set_option\s+(debug\.[A-Za-z0-9_.']+|trust\b|maxRecDepth\b)")


def audit_lean_closure(source: str, axioms: list[str]) -> dict[str, Any]:
    """静态词法审计（不替代 Lean 内核）：禁用证明 token、任何修饰/属性前缀下的 `axiom` 声明、非标准公理。"""
    code = strip_lean_noncode(source.replace("\r\n", "\n"))
    toks = [m.group(1) for m in _TOKEN_RE.finditer(code)]
    forbidden_set = {t for t in toks if t in _FORBIDDEN_PROOF_TOKENS}
    # 书名号转义标识符（Lean.«Elab»、«addDecl»）先去掉书名号再按分量匹配（复审 rev3 Cheat2.lean）。
    plain = _GUILLEMET_RE.sub(lambda m: m.group(1), code)
    for m in _DOTTED_RE.finditer(plain):
        comps = m.group(1).split(".")
        for i, comp in enumerate(comps):
            if comp in _META_PROOF_COMPONENTS:
                forbidden_set.add(comp)
            elif comp in _LEAN_QUALIFIED_ONLY and i > 0 and comps[i - 1] == "Lean":
                forbidden_set.add("Lean." + comp)
    imports = [mod for m in _IMPORT_RE.finditer(code) for mod in m.group(1).split()]
    disallowed_imports = sorted({mod for mod in imports if not _import_allowed(mod)})
    forbidden_set.update("#" + m.group(1) for m in _HASH_CMD_RE.finditer(code))
    forbidden_set.update("set_option " + m.group(1) for m in _SET_OPTION_DEBUG_RE.finditer(code))
    forbidden = sorted(forbidden_set)
    sorry = sum(1 for t in toks if t in ("sorry", "admit", "sorryAx"))
    local_axioms = re.findall(r"(?<![A-Za-z0-9_'.])axiom\s+([^\s:(\[{]+)", code)
    unsafe = sum(1 for t in toks if t == "unsafe")
    nonstd = sorted({a for a in axioms if a not in STANDARD_AXIOMS})
    drift = sorted({s for s in KNOWN_DRIFT_SYMBOLS if re.search(rf"(?<![A-Za-z0-9_']){re.escape(s)}(?![A-Za-z0-9_'])", code)})
    return {
        "sorry_count": sorry,
        "forbidden_tokens": forbidden,
        "imports": imports,
        "disallowed_imports": disallowed_imports,
        "local_axioms": local_axioms,
        "unsafe_count": unsafe,
        "nonstandard_axioms": nonstd,
        "axioms_source": "self_reported_print_axioms",
        "source_drift_symbols": drift,
    }


def _kb_draft(*, claim: dict[str, Any], claim_sha: str, closure_sha: str, decl: str, created_at: str) -> tuple[str, dict[str, Any]]:
    validate_kb = load_contract("validate_kb")
    entry = {
        "schema_version": 1,
        "canonical_id": f"m3-flywheel/{claim_sha[:16]}",
        "kind": "attempt",
        "status": "draft",
        "supersedes": None,
        # 公理列表为自报、无可信内核复跑回执：不得标 unconditional（复审 P1-D），统一记为最弱档。
        "dependency_tier": "conjectural",
        "depends_on": [],
        "dataset_split": "explore",
        "evidence_level": "formal_pending",
        "created_at": created_at,
        "author": "pm-amplifier/flywheel-ingest",
        "author_self_check": {
            "passed": False,
            "command": "python -m research.amplifier.cli flywheel-ingest",
            "notes": (
                "仅完成静态词法审计（closure_sha256 绑定、无 sorry/admit/native_decide、无任意修饰下的本地 axiom）；"
                "#print axioms 列表为回执自报、未经本工具以 Lean 内核复核；Lean 陈述与目标陈述一致性未核验。"
                "因此自检不记为通过，dependency_tier 记为 conjectural，待可信 lake/内核复跑回执与人工复核。"
            ),
        },
        "independent_review": None,
        "summary": f"集群回流证毕草稿：{decl}（route {claim.get('route_id')}），待人工复核与 lake 下游编译回执。",
        "evidence_refs": [f"claim_sha256:{claim_sha}", f"closure_sha256:{closure_sha}"],
    }
    errs = validate_kb.validate_entry_object("flywheel-draft", "auto_data.d", entry)
    if errs:
        raise FlywheelError("kb draft invalid: " + "; ".join(errs))
    text = json.dumps(entry, ensure_ascii=False, indent=2) + "\n"
    h8 = sha256_hex(text.encode("utf-8"))[:8]
    slug = "m3-flywheel-" + claim_sha[:12]
    fname = f"{created_at[:10]}-{h8}-{slug}.json"
    if not validate_kb.FILENAME_RE.match(fname):
        raise FlywheelError(f"kb draft filename invalid: {fname}")
    return fname, entry


def ingest_closure(
    *,
    package: dict[str, Any],
    route_ir: dict[str, Any],
    closure: dict[str, Any],
    created_at: str,
    slot_id: str = "flywheel",
    route_derivation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """证毕回流。闭合派发的作业包（`route_kind=closed_derivation`）必须再次提供 `route_derivation`，
    回流端独立重跑推导树复核并核对 `derivation_sha256`，不信任作业包里记录的复核结论。"""
    with structural_check_scope(STRUCTURAL_CHECK_BUDGET_STEPS):
        return _ingest_closure(
            package=package,
            route_ir=route_ir,
            closure=closure,
            created_at=created_at,
            slot_id=slot_id,
            route_derivation=route_derivation,
        )


def _ingest_closure(
    *,
    package: dict[str, Any],
    route_ir: dict[str, Any],
    closure: dict[str, Any],
    created_at: str,
    slot_id: str,
    route_derivation: dict[str, Any] | None,
) -> dict[str, Any]:
    verify_dispatch_package(package)
    validate_goldbach_route_ir(route_ir)
    if not package.get("dispatchable"):
        raise FlywheelError("package was not dispatchable; closure ingest refused")
    if package.get("verifier_receipt_sha256") != sha256_hex(canonical_json_bytes(route_ir["verifier_receipt"])):
        raise FlywheelError("verifier_receipt differs from the one bound at dispatch (tampered)")
    derivation_recheck = None
    if package.get("route_kind") == "closed_derivation":
        if route_derivation is None:
            raise FlywheelError("closed-derivation package requires route_derivation for independent re-verification")
        derivation_recheck = check_route_derivation(
            route_derivation,
            claim_goal=str(route_ir["claim"].get("goal_statement") or ""),
            claim_assumptions=list(route_ir["claim"].get("explicit_assumptions") or []),
        )
        if not derivation_recheck["ok"]:
            raise FlywheelError(f"derivation re-verification failed: {derivation_recheck['errors'][:3]}")
        recorded = (package.get("derivation_check") or {}).get("derivation_sha256")
        if recorded != derivation_recheck["derivation_sha256"]:
            raise FlywheelError("derivation differs from the one verified at dispatch (tampered)")
    elif route_derivation is not None:
        raise FlywheelError("route_derivation given but package was not dispatched as a closed derivation")
    if closure.get("schema") != CLOSURE_SCHEMA or closure.get("outcome") != "proved":
        raise FlywheelError("closure record schema/outcome invalid")
    claim_sha = route_ir["claim_sha256"]
    if closure.get("claim_sha256") != claim_sha or package.get("claim_sha256") != claim_sha:
        raise FlywheelError("claim_sha256 binding mismatch between package / route IR / closure")
    src = closure.get("lean_source")
    if not isinstance(src, str) or not src.strip() or len(src.encode("utf-8")) > MAX_LEAN_SOURCE_BYTES:
        raise FlywheelError("lean_source missing or too large")
    closure_sha = closure.get("closure_sha256")
    if not isinstance(closure_sha, str) or not SHA256_RE.match(closure_sha) or closure_sha != lean_closure_sha256(src):
        raise FlywheelError("closure_sha256 mismatch")
    axioms = closure.get("axioms")
    if not isinstance(axioms, list) or not all(isinstance(a, str) for a in axioms):
        raise FlywheelError("axioms must be the #print axioms list")
    audit = audit_lean_closure(src, axioms)
    if audit["sorry_count"] or audit["forbidden_tokens"]:
        raise FlywheelError(
            f"closure contains forbidden proof tokens {audit['forbidden_tokens']} (sorry/admit={audit['sorry_count']})"
        )
    if audit["disallowed_imports"]:
        raise FlywheelError(f"closure imports outside whitelist (Init/Std/Mathlib/repo kits): {audit['disallowed_imports']}")
    if audit["unsafe_count"]:
        raise FlywheelError("closure uses unsafe declarations")
    if audit["local_axioms"]:
        raise FlywheelError(f"closure declares local axioms: {audit['local_axioms']}")
    if audit["nonstandard_axioms"]:
        raise FlywheelError(f"closure depends on nonstandard axioms: {audit['nonstandard_axioms']}")
    decl = str(closure.get("decl_name") or "").strip()
    if not decl:
        raise FlywheelError("decl_name required")
    claim = route_ir["claim"]
    # primitive_only 由 claim 三元组 + 源码漂移符号扫描计算，不再硬编码 True。
    triples = [t for t in (claim.get("theorem_triples") or []) if isinstance(t, dict)]
    # 空三元组不得推出 primitive_only=True（复审 P1-B：all([]) 恒真）。
    triples_primitive = bool(triples) and all(
        t.get("primitive_only") is True and not (t.get("non_primitive_symbols") or []) for t in triples
    )
    if derivation_recheck is not None:
        # 闭合派发：以从 atlas 重建的推导树节点为准（树上所有节点 primitive_only 且 V5 已通过）。
        triples_primitive = bool(derivation_recheck.get("tree_primitive_only")) and (
            not triples or triples_primitive
        )
    primitive_only = bool(triples_primitive and not audit["source_drift_symbols"])
    node = {
        "node_id": f"fw-{closure_sha[:16]}",
        "slot_id": slot_id,
        "qualified_name": decl,
        "premises": [],
        "conclusion": f"decl:{decl}",
        "assumptions": list(claim.get("explicit_assumptions") or []),
        "primitive_only": primitive_only,
        "primitive_only_basis": (
            "atlas derivation-tree nodes + claim.theorem_triples + source drift-symbol scan (static, not kernel-checked)"
            if derivation_recheck is not None
            else "claim.theorem_triples (non-empty required) + source drift-symbol scan (static, not kernel-checked)"
        ),
        # 无可信内核复跑回执：节点只是“待复核”，不是已证结论。
        "verification_status": "pending_kernel_recheck",
        "trusted_kernel_receipt": None,
        # 不声称“证明了目标陈述”：Lean 陈述与 goal_statement 的一致性尚未核验，须人工复核。
        "claimed_goal_statement": claim.get("goal_statement"),
        "claimed_lean_statement": closure.get("lean_statement") if isinstance(closure.get("lean_statement"), str) else None,
        "statement_match_status": "pending_human_review",
        "axioms_source": audit["axioms_source"],
        "claim_sha256": claim_sha,
        "closure_sha256": closure_sha,
        "derivation_sha256": derivation_recheck["derivation_sha256"] if derivation_recheck else None,
        "derivation_verified": bool(derivation_recheck and derivation_recheck["ok"]),
    }
    patch = {
        "schema": PATCH_SCHEMA,
        "status": "pending_kernel_recheck",
        "apply_policy": "do_not_merge_into_trusted_graph_without_kernel_receipt_and_human_review",
        "claim_sha256": claim_sha,
        "closure_sha256": closure_sha,
        "ops": [{"op": "add_node", "node": node}],
    }
    patch["patch_sha256"] = sha256_hex(canonical_json_bytes(patch))
    fname, entry = _kb_draft(claim=claim, claim_sha=claim_sha, closure_sha=closure_sha, decl=decl, created_at=created_at)
    return {"outcome": "proved", "audit": audit, "graph_patch": patch, "kb_draft_filename": fname, "kb_draft": entry}


# ---------------------------------------------------------------------------
# 失败回流：pm-barrier-ledger 陷阱包
# ---------------------------------------------------------------------------


def normalized_sha256_hex(data: bytes) -> str:
    """与 `pm-barrier-ledger::normalized_sha256_hex` 一致：仅把 CRLF 归一化为 LF 后求 SHA-256。"""
    return sha256_hex(data.replace(b"\r\n", b"\n"))


def _embedded_ledger_ids() -> set[str]:
    data = json.loads((REPO_ROOT / EMBEDDED_LEDGER_REL).read_text(encoding="utf-8"))
    entries = data if isinstance(data, list) else (data.get("entries") or data.get("failures") or [])
    return {str(e.get("id", "")).strip().lower() for e in entries if isinstance(e, dict)}


_SURROGATE_RE = re.compile("[\ud800-\udfff]")


def _has_lone_surrogate(obj: Any) -> bool:
    if isinstance(obj, str):
        return bool(_SURROGATE_RE.search(obj))
    if isinstance(obj, dict):
        return any(_has_lone_surrogate(k) or _has_lone_surrogate(v) for k, v in obj.items())
    if isinstance(obj, list):
        return any(_has_lone_surrogate(v) for v in obj)
    return False


def _validate_trap_row(row: Any, idx: int) -> list[str]:
    errs: list[str] = []
    if not isinstance(row, dict):
        return [f"row {idx}: must be an object"]
    if _has_lone_surrogate(row):
        # 与 Rust serde_json 一致：孤立代理项（如 "\ud800"）不是合法 Unicode 标量值。
        return [f"row {idx}: lone UTF-16 surrogate escapes are not valid Unicode"]
    rid = row.get("id")
    if not isinstance(rid, str) or not rid or rid != rid.strip() or not rid.isascii():
        errs.append(f"row {idx}: id must be non-empty trimmed ASCII")
    if row.get("status") not in TRAP_STATUSES:
        errs.append(f"row {idx}: status must be one of {TRAP_STATUSES}")
    for k in ("track", "name", "keywords"):
        if not isinstance(row.get(k), str) or not row[k].strip():
            errs.append(f"row {idx}: {k} must be a non-empty string")
    tags = row.get("tags")
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        errs.append(f"row {idx}: tags must be an array of strings")
    return errs


def parse_trap_pack(data: bytes, *, expected_sha256: str | None = None) -> list[dict[str, Any]]:
    """按 `check_with_traps` 规则严格解析陷阱包；任何违规都抛 `FlywheelError`。"""
    if len(data) > TRAP_MAX_PACK_BYTES:
        raise FlywheelError(f"trap pack exceeds {TRAP_MAX_PACK_BYTES} bytes")
    if expected_sha256 is not None and normalized_sha256_hex(data) != expected_sha256:
        raise FlywheelError("trap pack digest mismatch (CRLF-normalized SHA-256)")
    text = data.decode("utf-8").replace("\r\n", "\n")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if not lines:
        raise FlywheelError("trap pack is empty")
    if len(lines) > TRAP_MAX_ROWS:
        raise FlywheelError(f"trap pack exceeds {TRAP_MAX_ROWS} rows")
    builtin = _embedded_ledger_ids()
    seen: set[str] = set()
    rows: list[dict[str, Any]] = []
    errs: list[str] = []
    for i, line in enumerate(lines):
        if len(line.encode("utf-8")) > TRAP_MAX_LINE_BYTES:
            raise FlywheelError(f"row {i}: line exceeds {TRAP_MAX_LINE_BYTES} bytes")
        if not line.strip():
            raise FlywheelError(f"row {i}: blank line")
        try:
            row = json.loads(
                line,
                object_pairs_hook=_no_dup,
                parse_constant=_no_const,
            )
        except ValueError as exc:
            raise FlywheelError(f"row {i}: invalid JSON: {exc}") from exc
        errs.extend(_validate_trap_row(row, i))
        rid = str(row.get("id", "")).lower() if isinstance(row, dict) else ""
        if rid in builtin:
            errs.append(f"row {i}: id {row.get('id')!r} would shadow a built-in ledger id")
        if rid in seen:
            errs.append(f"row {i}: duplicate id {row.get('id')!r}")
        seen.add(rid)
        rows.append(row)
    if errs:
        raise FlywheelError("; ".join(errs))
    return rows


def _no_dup(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ValueError(f"duplicate key {k!r}")
        out[k] = v
    return out


def _no_const(c: str) -> Any:
    raise ValueError(f"non-standard JSON constant {c}")


def serialize_trap_pack(rows: list[dict[str, Any]]) -> bytes:
    data = "".join(json.dumps(r, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n" for r in rows).encode("utf-8")
    parse_trap_pack(data)
    return data


def trap_rows_as_barriers(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """陷阱行 keywords 为字符串，熔断器关键词匹配需要列表：转换后只喂 BARRIER/FALSE。"""
    out = []
    for r in rows:
        if r["status"] not in ("BARRIER", "FALSE"):
            continue
        toks = sorted({t for t in re.findall(r"[a-z0-9_-]+", r["keywords"].lower()) if len(t) >= 3})
        out.append({**r, "keywords": toks, "source": "trap_pack"})
    return out


def _replace_with_retry(tmp: str, path: Path, *, attempts: int = 50, delay_s: float = 0.02) -> None:
    """Windows 上目标文件被其他进程短暂只读打开（读者、杀毒/索引扫描）时 `os.replace` 会报 WinError 5/32；
    在已持有飞轮锁的前提下做有界重试（≤1 s），仍失败则如实抛出。POSIX 上一次即成功。"""
    for i in range(attempts):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if os.name != "nt" or i == attempts - 1:
                raise
            time.sleep(delay_s)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    if path.is_symlink():
        raise FlywheelError(f"symlink target forbidden: {path}")
    if path.exists() and not path.is_file():
        raise FlywheelError(f"target is not a regular file: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=path.suffix)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        _replace_with_retry(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


LOCK_TIMEOUT_SECS = 30.0


@contextlib.contextmanager
def _flywheel_locks(state_path: Path, pack_path: Path, *, timeout: float = LOCK_TIMEOUT_SECS):
    """#26 M3 复审 F3：复用第一战役内核咨询锁 `circuit_breaker.router_state_lock`（fcntl/msvcrt）。

    加锁顺序按解析后绝对路径排序；状态文件与陷阱包为同一文件时直接拒绝；
    避免死锁；锁由内核随描述符释放，无过期抢锁逻辑。超时/路径链含链接 → `FlywheelError`。
    """
    if state_path.resolve() == pack_path.resolve():
        raise FlywheelError("router state file and trap pack must be different files")
    # 全局一致的加锁顺序：按解析后的绝对路径排序（复审 rev4 P3-1，避免两进程交叉持锁）。
    ordered = sorted([state_path, pack_path], key=lambda x: str(x.resolve()))
    try:
        with contextlib.ExitStack() as stack:
            for target in ordered:
                stack.enter_context(router_state_lock(target, timeout_s=timeout))
            yield
    except RouterStateError as exc:
        raise FlywheelError(f"flywheel lock/state error: {exc}") from exc


def ingest_failure(
    *,
    package: dict[str, Any],
    failure: dict[str, Any],
    trap_pack_path: str | Path,
    router_state_path: str | Path,
    expected_trap_pack_sha256: str | None = None,
) -> dict[str, Any]:
    verify_dispatch_package(package)
    if failure.get("schema") != FAILURE_SCHEMA or failure.get("outcome") != "failed":
        raise FlywheelError("failure record schema/outcome invalid")
    if failure.get("claim_sha256") != package.get("claim_sha256"):
        raise FlywheelError("claim_sha256 binding mismatch between package and failure record")
    trap = failure.get("trap")
    row_errs = _validate_trap_row(trap, 0)
    if row_errs:
        raise FlywheelError("; ".join(row_errs))
    row = {k: trap[k] for k in ("id", "status", "track", "name", "keywords", "tags")}
    row["claim_sha256"] = package["claim_sha256"]
    pack_path = Path(trap_pack_path)
    state_path = Path(router_state_path)
    # #26 M3 复审 F3：整个“读陷阱包 → 合并 → 原子替换 → 读熔断器状态 → 提交 → 保存”在同一把锁内完成，
    # 锁内重新读取最新内容再合并，避免并发回流丢更新。
    with _flywheel_locks(state_path, pack_path):
        existing: list[dict[str, Any]] = []
        if pack_path.exists() or pack_path.is_symlink():
            if pack_path.is_symlink() or not pack_path.is_file():
                raise FlywheelError("trap pack path must be a regular non-symlink file")
            existing = parse_trap_pack(pack_path.read_bytes(), expected_sha256=expected_trap_pack_sha256)
        data = serialize_trap_pack(existing + [row])
        _atomic_write_bytes(pack_path, data)
        pack_sha = normalized_sha256_hex(data)

        rows = parse_trap_pack(data, expected_sha256=pack_sha)
        barriers = load_barrier_clusters() + trap_rows_as_barriers(rows)
        if state_path.exists() or state_path.is_symlink():
            router = CircuitBreakerRouter.from_state_file(state_path, barriers=barriers)
        else:
            router = CircuitBreakerRouter(barriers=barriers)
        submit = None
        if isinstance(package.get("proposal"), dict):
            submit = router.submit_proposal(package["proposal"], estimated_tokens=0, estimated_steps=1)
        # save_state 自带 CAS：盘上 state_sha256 必须仍等于本次锁内加载时的摘要（防锁外写者）。
        state_sha = router.save_state(state_path)
    return {
        "outcome": "failed",
        "trap_row": row,
        "trap_pack_rows": len(rows),
        "trap_pack_sha256": pack_sha,
        "router_barriers": len(barriers),
        "router_submit_action": (submit or {}).get("action"),
        "router_state_sha256": state_sha,
        "router_summary": router.summary(),
    }


def load_record(path: str | Path) -> dict[str, Any]:
    return load_json_bounded(Path(path), max_bytes=4 * 1024 * 1024)
