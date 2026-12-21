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

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from .circuit_breaker import EMBEDDED_LEDGER_REL, REPO_ROOT, CircuitBreakerRouter, load_barrier_clusters
from .contracts_bridge import load_contract
from .ir import canonical_json_bytes, load_json_bounded, sha256_hex, validate_goldbach_route_ir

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


def stripped_env_keys(environ: dict[str, str] | None = None) -> list[str]:
    adapter = load_contract("runner_adapter")
    env = dict(os.environ if environ is None else environ)
    return sorted(
        k for k in env if k in adapter.SENSITIVE_ENV_EXACT or k.startswith(adapter.SENSITIVE_ENV_PREFIXES)
    )


def build_dispatch_package(
    *,
    route_ir: dict[str, Any],
    project_id: str,
    work_id: str,
    request_id: str,
    proposal: dict[str, Any] | None = None,
    lean_targets: list[str] | None = None,
    timeout_secs: int = 3600,
) -> dict[str, Any]:
    """生成干跑作业包；任何门禁/校验失败都 fail-closed（返回 `dispatchable=False` 或抛错）。"""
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

    blocked_reason = None
    if receipt.get("v4_trivial_bridge_detected"):
        blocked_reason = "v4_trivial_bridge"
    elif receipt.get("v5_cross_slot_unaligned"):
        blocked_reason = "v5_cross_slot_unaligned"
    elif decision.startswith("blocked_"):
        blocked_reason = decision
    base = {
        "schema": PACKAGE_SCHEMA,
        "claim_sha256": claim_sha,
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
            "route_id": claim.get("route_id"),
            "proposal_id": claim.get("proposal_id"),
            "lean_targets": targets,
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


def _strip_lean_comments(src: str) -> str:
    out: list[str] = []
    i = 0
    depth = 0
    n = len(src)
    while i < n:
        if src.startswith("/-", i):
            depth += 1
            i += 2
            continue
        if depth and src.startswith("-/", i):
            depth -= 1
            i += 2
            continue
        if depth:
            i += 1
            continue
        if src.startswith("--", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
            continue
        if src[i] == '"':
            j = i + 1
            while j < n and src[j] != '"':
                j += 2 if src[j] == "\\" else 1
            out.append(" ")
            i = j + 1
            continue
        out.append(src[i])
        i += 1
    return "".join(out)


def lean_closure_sha256(source: str) -> str:
    return sha256_hex(source.replace("\r\n", "\n").encode("utf-8"))


def audit_lean_closure(source: str, axioms: list[str]) -> dict[str, Any]:
    code = _strip_lean_comments(source.replace("\r\n", "\n"))
    sorry = len(re.findall(r"(?<![A-Za-z0-9_'.])(sorry|admit)(?![A-Za-z0-9_'])", code))
    local_axioms = re.findall(r"(?m)^\s*(?:private\s+|protected\s+)?axiom\s+([^\s:(]+)", code)
    nonstd = sorted({a for a in axioms if a not in STANDARD_AXIOMS})
    return {"sorry_count": sorry, "local_axioms": local_axioms, "nonstandard_axioms": nonstd}


def _kb_draft(*, claim: dict[str, Any], claim_sha: str, closure_sha: str, decl: str, created_at: str) -> tuple[str, dict[str, Any]]:
    validate_kb = load_contract("validate_kb")
    assumptions = claim.get("explicit_assumptions") or []
    entry = {
        "schema_version": 1,
        "canonical_id": f"m3-flywheel/{claim_sha[:16]}",
        "kind": "attempt",
        "status": "draft",
        "supersedes": None,
        "dependency_tier": "unconditional" if not assumptions else "conditional_strong_theorem",
        "depends_on": [],
        "dataset_split": "explore",
        "evidence_level": "formal_pending",
        "created_at": created_at,
        "author": "pm-amplifier/flywheel-ingest",
        "author_self_check": {
            "passed": True,
            "command": "python -m research.amplifier.cli flywheel-ingest",
            "notes": "closure_sha256 绑定、零 sorry/admit、零本地 axiom、#print axioms 仅标准三公理（由回执声明，待 lake 复核）",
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
) -> dict[str, Any]:
    verify_dispatch_package(package)
    validate_goldbach_route_ir(route_ir)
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
    if audit["sorry_count"]:
        raise FlywheelError(f"closure contains sorry/admit ({audit['sorry_count']})")
    if audit["local_axioms"]:
        raise FlywheelError(f"closure declares local axioms: {audit['local_axioms']}")
    if audit["nonstandard_axioms"]:
        raise FlywheelError(f"closure depends on nonstandard axioms: {audit['nonstandard_axioms']}")
    decl = str(closure.get("decl_name") or "").strip()
    if not decl:
        raise FlywheelError("decl_name required")
    claim = route_ir["claim"]
    node = {
        "node_id": f"fw-{closure_sha[:16]}",
        "slot_id": slot_id,
        "qualified_name": decl,
        "premises": [],
        "conclusion": f"decl:{decl}",
        "assumptions": list(claim.get("explicit_assumptions") or []),
        "primitive_only": True,
        "proves_goal_statement": claim.get("goal_statement"),
        "claim_sha256": claim_sha,
        "closure_sha256": closure_sha,
    }
    patch = {"schema": PATCH_SCHEMA, "claim_sha256": claim_sha, "closure_sha256": closure_sha, "ops": [{"op": "add_node", "node": node}]}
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


def _validate_trap_row(row: Any, idx: int) -> list[str]:
    errs: list[str] = []
    if not isinstance(row, dict):
        return [f"row {idx}: must be an object"]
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
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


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
    state_path = Path(router_state_path)
    if state_path.exists() or state_path.is_symlink():
        router = CircuitBreakerRouter.from_state_file(state_path, barriers=barriers)
    else:
        router = CircuitBreakerRouter(barriers=barriers)
    submit = None
    if isinstance(package.get("proposal"), dict):
        submit = router.submit_proposal(package["proposal"], estimated_tokens=0, estimated_steps=1)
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
