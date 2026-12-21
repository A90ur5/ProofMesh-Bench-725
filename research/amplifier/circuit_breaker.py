"""#26 v2.1 M2 独立模块：F1 结构指纹去重、死因簇 `Delta-Claim` 熔断与 `L0`–`L4` 调度。"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .ir import DEFAULT_RANDOM_AUDIT_RATE, evaluate_autonomy_gate, sha256_hex

REPO_ROOT = Path(__file__).resolve().parents[2]
EMBEDDED_LEDGER_REL = "rust/crates/pm-barrier-ledger/snapshot/goldbach_frontier_failures.json"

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
