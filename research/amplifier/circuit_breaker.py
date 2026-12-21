"""#26 v2.1 M2 独立模块：F1 结构指纹去重、死因簇 `Delta-Claim` 熔断与 `L0`–`L4` 调度。"""

from __future__ import annotations

import json
import math
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from .ir import (
    DEFAULT_RANDOM_AUDIT_RATE,
    canonical_json_bytes,
    evaluate_autonomy_gate,
    load_json_bounded,
    sha256_hex,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
EMBEDDED_LEDGER_REL = "rust/crates/pm-barrier-ledger/snapshot/goldbach_frontier_failures.json"

# 跨进程持久化状态文件格式。
ROUTER_STATE_SCHEMA_VERSION = 1
ROUTER_STATE_KIND = "pm725.circuit_breaker_router.state"
MAX_ROUTER_STATE_BYTES = 16 * 1024 * 1024

_TRIVIAL_DELTA_PHRASES = {"none", "n/a", "tbd", "todo", "retry", "same", "无", "重试", "优化"}


def load_barrier_clusters(ledger_path: Path | None = None) -> list[dict[str, Any]]:
    """只读加载内置死因账本快照，提取 `BARRIER` / `FALSE` 阻断条目。"""
    path = ledger_path or (REPO_ROOT / EMBEDDED_LEDGER_REL)
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        entries = data
    elif isinstance(data, dict):
        entries = data.get("entries") or data.get("failures") or []
    else:
        raise ValueError(f"unexpected barrier ledger format: {path}")
    return [
        e
        for e in entries
        if isinstance(e, dict) and str(e.get("status", "")).upper() in ("BARRIER", "FALSE")
    ]


def _match_ledger_barriers(proposal: dict[str, Any], barriers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按精确 ID 或全词关键词命中已知死因簇。"""
    hay_raw = " ".join(
        [
            str(proposal.get("title", "")),
            str(proposal.get("natural_summary", "")),
            " ".join(str(x) for x in proposal.get("candidate_refs", [])),
        ]
    ).lower()
    hay_tokens = set(re.findall(r"[a-z0-9_-]+", hay_raw))

    hits: list[dict[str, Any]] = []
    for entry in barriers:
        eid = str(entry.get("id", "")).strip()
        if eid and eid.lower() in hay_raw:
            hits.append(entry)
            continue
        kws = entry.get("keywords") or []
        if not isinstance(kws, list) or len(kws) < 2:
            continue
        matched_kws = [str(k).lower() for k in kws if str(k).strip() and str(k).lower() in hay_tokens]
        # 至少命中 2 个关键词（避免单词误伤）。
        if len(matched_kws) >= 2:
            hits.append(entry)
    return hits


def _is_substantive_delta_claim(delta_claim: str | None) -> bool:
    if not isinstance(delta_claim, str):
        return False
    cleaned = delta_claim.strip()
    if len(cleaned) < 8:
        return False
    return cleaned.lower() not in _TRIVIAL_DELTA_PHRASES


class RouterStateError(ValueError):
    """路由器状态文件损坏、摘要不符、版本未知或结构非法（fail-closed）。"""


def _state_digest(state_without_digest: dict[str, Any]) -> str:
    return sha256_hex(canonical_json_bytes(state_without_digest))


def _require_nonneg_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise RouterStateError(f"state field {name} must be a non-negative integer")
    return value


def _validate_state_payload(state: dict[str, Any]) -> None:
    """对已通过摘要校验的状态做结构校验；任何异常形态一律拒绝。"""
    expected_keys = {
        "schema_version",
        "state_kind",
        "config",
        "seen_fingerprints",
        "l2_tokens_used",
        "l2_steps_used",
        "records",
        "appeals",
    }
    if set(state.keys()) != expected_keys:
        raise RouterStateError(f"state keys mismatch: {sorted(state.keys())}")
    if state["state_kind"] != ROUTER_STATE_KIND:
        raise RouterStateError("unexpected state_kind")
    cfg = state["config"]
    if not isinstance(cfg, dict) or set(cfg.keys()) != {"l2_token_budget", "l2_step_budget", "audit_rate"}:
        raise RouterStateError("state config malformed")
    _require_nonneg_int(cfg["l2_token_budget"], "config.l2_token_budget")
    _require_nonneg_int(cfg["l2_step_budget"], "config.l2_step_budget")
    rate = cfg["audit_rate"]
    if isinstance(rate, bool) or not isinstance(rate, (int, float)) or not math.isfinite(rate) or not 0 <= rate <= 1:
        raise RouterStateError("config.audit_rate must be a finite number in [0, 1]")
    _require_nonneg_int(state["l2_tokens_used"], "l2_tokens_used")
    _require_nonneg_int(state["l2_steps_used"], "l2_steps_used")
    seen = state["seen_fingerprints"]
    if not isinstance(seen, dict):
        raise RouterStateError("seen_fingerprints must be an object")
    for fp, entry in seen.items():
        if (
            not isinstance(entry, dict)
            or set(entry.keys()) != {"canonical_proposal_id", "folded_count", "folded_ids"}
            or not isinstance(entry["canonical_proposal_id"], str)
            or not isinstance(entry["folded_ids"], list)
            or not all(isinstance(x, str) for x in entry["folded_ids"])
        ):
            raise RouterStateError(f"seen_fingerprints[{fp!r}] malformed")
        if _require_nonneg_int(entry["folded_count"], "folded_count") != len(entry["folded_ids"]):
            raise RouterStateError(f"seen_fingerprints[{fp!r}] folded_count != len(folded_ids)")
    records = state["records"]
    if not isinstance(records, dict) or not all(
        isinstance(v, dict) and v.get("proposal_id") == k and isinstance(v.get("action"), str)
        for k, v in records.items()
    ):
        raise RouterStateError("records malformed")
    appeals = state["appeals"]
    if not isinstance(appeals, list) or not all(
        isinstance(a, dict) and isinstance(a.get("proposal_id"), str) for a in appeals
    ):
        raise RouterStateError("appeals malformed")


class CircuitBreakerRouter:
    """结合 F1 结构指纹去重、死因簇 `Delta-Claim` 熔断与 `L0`–`L4` 预算/抽查/申诉路由。"""

    def __init__(
        self,
        *,
        barriers: list[dict[str, Any]] | None = None,
        l2_token_budget: int = 200_000,
        l2_step_budget: int = 50,
        audit_rate: float = DEFAULT_RANDOM_AUDIT_RATE,
    ) -> None:
        self.barriers = barriers if barriers is not None else []
        self.l2_token_budget = l2_token_budget
        self.l2_step_budget = l2_step_budget
        self.audit_rate = audit_rate
        self.seen_fingerprints: dict[str, dict[str, Any]] = {}
        self.l2_tokens_used = 0
        self.l2_steps_used = 0
        self.records: dict[str, dict[str, Any]] = {}
        self.appeals: list[dict[str, Any]] = []

    def submit_proposal(
        self,
        proposal: dict[str, Any],
        *,
        estimated_tokens: int = 0,
        estimated_steps: int = 1,
        v4_trivial_bridge: bool = False,
        cross_slot_unaligned: bool = False,
        appeal_reason: str | None = None,
    ) -> dict[str, Any]:
        """提交提案并依次执行：F1 指纹去重 → 死因簇 `Delta-Claim` 熔断 → `L0`–`L4` 放行。"""
        pid = str(proposal["proposal_id"])
        fp = str(proposal["structure_fingerprint"])
        level = str(proposal.get("autonomy_level", "L2"))
        delta_claim = proposal.get("delta_claim")

        # 1. F1 结构指纹去重（除非显式申诉，否则静默折叠）。
        if fp in self.seen_fingerprints and not appeal_reason:
            seen = self.seen_fingerprints[fp]
            seen["folded_count"] += 1
            seen["folded_ids"].append(pid)
            res = {
                "proposal_id": pid,
                "structure_fingerprint": fp,
                "action": "folded_duplicate_fingerprint",
                "canonical_proposal_id": seen["canonical_proposal_id"],
                "folded_count": seen["folded_count"],
                "ledger_hits": [],
                "requires_human": False,
                "random_audit_selected": False,
            }
            self.records[pid] = res
            return res

        # 2. 死因簇熔断：命中 BARRIER/FALSE 且无实质 Delta-Claim 时静默折叠。
        ledger_hits = _match_ledger_barriers(proposal, self.barriers)
        if ledger_hits and not _is_substantive_delta_claim(delta_claim) and not appeal_reason:
            bucket = int(sha256_hex(pid.encode("utf-8"))[:8], 16) / 0x100000000
            random_audit = bucket < self.audit_rate
            res = {
                "proposal_id": pid,
                "structure_fingerprint": fp,
                "action": "tripped_barrier_cluster_no_delta",
                "ledger_hits": [str(h.get("id")) for h in ledger_hits],
                "requires_human": random_audit,
                "random_audit_selected": random_audit,
            }
            self.records[pid] = res
            return res

        # 3. `L2` 预算硬上限检查。
        budget_ok = True
        if level == "L2":
            if (
                self.l2_tokens_used + max(estimated_tokens, 0) > self.l2_token_budget
                or self.l2_steps_used + max(estimated_steps, 0) > self.l2_step_budget
            ):
                budget_ok = False
            else:
                self.l2_tokens_used += max(estimated_tokens, 0)
                self.l2_steps_used += max(estimated_steps, 0)

        gate = evaluate_autonomy_gate(
            route_id=pid,
            autonomy_level=level,
            v4_trivial_bridge=v4_trivial_bridge,
            cross_slot_unaligned=cross_slot_unaligned,
            budget_ok=budget_ok,
            audit_rate=self.audit_rate,
            appeal_reason=appeal_reason,
        )
        self.seen_fingerprints.setdefault(
            fp,
            {"canonical_proposal_id": pid, "folded_count": 0, "folded_ids": []},
        )
        res = {
            "proposal_id": pid,
            "structure_fingerprint": fp,
            "action": gate["decision"],
            "ledger_hits": [str(h.get("id")) for h in ledger_hits],
            "delta_claim_accepted": bool(ledger_hits and _is_substantive_delta_claim(delta_claim)),
            "requires_human": gate["requires_human"],
            "random_audit_selected": gate["random_audit_selected"],
            "autonomy_gate": gate,
            "l2_tokens_used": self.l2_tokens_used,
            "l2_steps_used": self.l2_steps_used,
        }
        self.records[pid] = res
        return res

    def submit_appeal(self, proposal_id: str, reason: str) -> dict[str, Any]:
        """申诉通道：强制将自动折叠/淘汰路线升格至 `L3` 一页纸决策卡复核。"""
        cleaned = reason.strip()
        if len(cleaned) < 6:
            raise ValueError("appeal reason must be at least 6 characters")
        prev = self.records.get(proposal_id)
        if prev is None:
            raise KeyError(f"unknown proposal_id: {proposal_id}")
        appeal = {
            "proposal_id": proposal_id,
            "previous_action": prev["action"],
            "new_action": "escalated_appeal_to_l3",
            "requires_human": True,
            "reason": cleaned,
        }
        prev["action"] = "escalated_appeal_to_l3"
        prev["requires_human"] = True
        self.appeals.append(appeal)
        return appeal

    # ---- 跨进程持久化（单写者；并发写入需由调用方串行化） ----

    def to_state(self) -> dict[str, Any]:
        """导出完整可持久化状态（含 `state_sha256`，不含死因账本本身）。"""
        body = {
            "schema_version": ROUTER_STATE_SCHEMA_VERSION,
            "state_kind": ROUTER_STATE_KIND,
            "config": {
                "l2_token_budget": self.l2_token_budget,
                "l2_step_budget": self.l2_step_budget,
                "audit_rate": self.audit_rate,
            },
            "seen_fingerprints": self.seen_fingerprints,
            "l2_tokens_used": self.l2_tokens_used,
            "l2_steps_used": self.l2_steps_used,
            "records": self.records,
            "appeals": self.appeals,
        }
        # 通过规范化往返做深拷贝，同时提前暴露 NaN/Infinity 等不可序列化值。
        body = json.loads(canonical_json_bytes(body).decode("utf-8"))
        return {**body, "state_sha256": _state_digest(body)}

    def save_state(self, path: str | os.PathLike[str]) -> str:
        """原子写入状态文件：拒绝符号链接目标，同目录临时文件 + `os.replace`。返回 `state_sha256`。"""
        target = Path(path)
        if target.is_symlink():
            raise RouterStateError(f"symlink state file forbidden: {target}")
        if target.exists() and not target.is_file():
            raise RouterStateError(f"state path is not a regular file: {target}")
        parent = target.parent if str(target.parent) else Path(".")
        if parent.is_symlink():
            raise RouterStateError(f"symlink state directory forbidden: {parent}")
        state = self.to_state()
        data = json.dumps(state, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8") + b"\n"
        if len(data) > MAX_ROUTER_STATE_BYTES:
            raise RouterStateError(f"state size {len(data)} exceeds {MAX_ROUTER_STATE_BYTES} bytes")
        fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(parent))
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_name, target)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except FileNotFoundError:
                pass
            raise
        return str(state["state_sha256"])

    def load_state(self, path: str | os.PathLike[str]) -> None:
        """从状态文件恢复；损坏、摘要不符、未知版本、NaN/Infinity、重复键一律 fail-closed。"""
        target = Path(path)
        try:
            raw = load_json_bounded(target, max_bytes=MAX_ROUTER_STATE_BYTES)
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            raise RouterStateError(f"cannot load router state {target}: {exc}") from exc
        version = raw.get("schema_version")
        if isinstance(version, bool) or version != ROUTER_STATE_SCHEMA_VERSION:
            raise RouterStateError(f"unknown router state schema_version: {version!r}")
        digest = raw.get("state_sha256")
        body = {k: v for k, v in raw.items() if k != "state_sha256"}
        if not isinstance(digest, str) or _state_digest(body) != digest:
            raise RouterStateError("router state_sha256 mismatch (corrupted or tampered)")
        _validate_state_payload(body)
        cfg = body["config"]
        self.l2_token_budget = cfg["l2_token_budget"]
        self.l2_step_budget = cfg["l2_step_budget"]
        self.audit_rate = cfg["audit_rate"]
        self.seen_fingerprints = body["seen_fingerprints"]
        self.l2_tokens_used = body["l2_tokens_used"]
        self.l2_steps_used = body["l2_steps_used"]
        self.records = body["records"]
        self.appeals = body["appeals"]

    @classmethod
    def from_state_file(
        cls,
        path: str | os.PathLike[str],
        *,
        barriers: list[dict[str, Any]] | None = None,
    ) -> CircuitBreakerRouter:
        router = cls(barriers=barriers)
        router.load_state(path)
        return router

    def summary(self) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for rec in self.records.values():
            act = str(rec["action"])
            counts[act] = counts.get(act, 0) + 1
        return {
            "total_submitted": len(self.records),
            "unique_fingerprints": len(self.seen_fingerprints),
            "action_counts": counts,
            "l2_tokens_used": self.l2_tokens_used,
            "l2_token_budget": self.l2_token_budget,
            "l2_steps_used": self.l2_steps_used,
            "l2_step_budget": self.l2_step_budget,
            "appeals_count": len(self.appeals),
        }
