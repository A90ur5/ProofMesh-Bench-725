"""#26 v2.1 两级 IR（Proposal IR / GoldbachRoute IR）、四态分流与 V4 反退化校验。

严格继承仓内安全标准：
- 禁 NaN/Infinity、禁重复键、禁符号链接、有界读取；
- GoldbachRoute IR 分离不可变 `claim`（含 `claim_sha256`）与独立 `verifier_receipt`；
- 四态 `arbiter_state` 允许“不确定”，`STRUCTURAL_LIMIT_EVIDENCED` 强制携带实证依据；
- `detect_trivial_bridge_reduction` 拦截典型的 `F => G` 空心桥接归约。
"""

from __future__ import annotations

import hashlib
import json
import re
import stat
from pathlib import Path
from typing import Any

MAX_JSON_BYTES = 512 * 1024

TACTIC_TAGS = ("T1", "T2", "T3", "T4", "CUSTOM")
AUTONOMY_LEVELS = ("L0", "L1", "L2", "L3", "L4")
ARBITER_STATES = (
    "TOOL_FOUND",
    "MISSING_BRIDGE_LEMMA",
    "STRUCTURAL_LIMIT_EVIDENCED",
    "INSUFFICIENT_INFO_EXPLORE",
)
# 默认随机抽查率：3%（处于 #26 规定的 2%–5% 区间内）。
DEFAULT_RANDOM_AUDIT_RATE = 0.03


def _reject_nonstandard_constant(const: str) -> Any:
    raise ValueError(f"forbidden non-standard JSON constant: {const}")


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ValueError(f"duplicate JSON key forbidden: {k!r}")
        out[k] = v
    return out


def canonical_json_bytes(obj: Any) -> bytes:
    """规范化 JSON 字节串（键排序、无多余空白、禁 NaN/Infinity）。"""
    return json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_json_bounded(path: Path, max_bytes: int = MAX_JSON_BYTES) -> dict[str, Any]:
    """安全有界读取非符号链接 JSON 对象文件。"""
    if path.is_symlink():
        raise ValueError(f"symlink forbidden: {path}")
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode):
        raise ValueError(f"expected regular file: {path}")
    if st.st_size > max_bytes:
        raise ValueError(f"file size {st.st_size} exceeds {max_bytes} bytes")
    with path.open("rb") as f:
        raw = f.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError(f"file size exceeds {max_bytes} bytes")
    parsed = json.loads(
        raw.decode("utf-8"),
        object_pairs_hook=_reject_duplicate_keys,
        parse_constant=_reject_nonstandard_constant,
    )
    if not isinstance(parsed, dict):
        raise ValueError(f"expected JSON object in {path}")
    return parsed


def _normalize_statement(text: str) -> str:
    """对数学陈述做轻量归一化（去空白与标点），用于空心桥接和指纹比对。"""
    return re.sub(r"\s+", " ", text.strip().lower()).strip(".;, ")


def compute_structure_fingerprint(
    *,
    tactic_tag: str,
    target_statement: str,
    assumptions: list[str],
    candidate_refs: list[str],
) -> str:
    """计算忽略父血统来源的结构指纹（复用 MathSwarm F1 提示去重思想）。"""
    payload = {
        "tactic_tag": tactic_tag,
        "target_norm": _normalize_statement(target_statement),
        "assumptions": sorted({a.strip() for a in assumptions if a.strip()}),
        "candidate_refs": sorted({r.strip() for r in candidate_refs if r.strip()}),
    }
    return sha256_hex(canonical_json_bytes(payload))


def build_proposal_ir(
    *,
    title: str,
    natural_summary: str,
    tactic_tag: str,
    target_statement: str = "forall N : Nat, Even N -> N >= 4 -> exists p q : Nat, Nat.Prime p /\\ Nat.Prime q /\\ N = p + q",
    assumptions: list[str] | None = None,
    candidate_refs: list[str] | None = None,
    delta_claim: str | None = None,
    autonomy_level: str = "L2",
    clarification_questions: list[str] | None = None,
    proposal_id: str | None = None,
) -> dict[str, Any]:
    """构建并通过校验的轻量 `Proposal IR`。"""
    assump = sorted({a.strip() for a in (assumptions or []) if a.strip()})
    refs = sorted({r.strip() for r in (candidate_refs or []) if r.strip()})
    clarifications = [q.strip() for q in (clarification_questions or []) if q.strip()]
    fp = compute_structure_fingerprint(
        tactic_tag=tactic_tag,
        target_statement=target_statement,
        assumptions=assump,
        candidate_refs=refs,
    )
    pid = proposal_id or f"prop-{fp[:12]}"
    proposal = {
        "schema_version": 1,
        "ir_kind": "proposal_ir",
        "proposal_id": pid,
        "title": title.strip(),
        "natural_summary": natural_summary.strip(),
        "tactic_tag": tactic_tag,
        "target_statement": target_statement.strip(),
        "assumptions": assump,
        "candidate_refs": refs,
        "delta_claim": delta_claim.strip() if isinstance(delta_claim, str) and delta_claim.strip() else None,
        "autonomy_level": autonomy_level,
        "clarification_questions": clarifications,
        "structure_fingerprint": fp,
    }
    validate_proposal_ir(proposal)
    return proposal


def validate_proposal_ir(proposal: dict[str, Any]) -> None:
    """校验 `Proposal IR` 字段合法性与硬上限（澄清问题 ≤ 3）。"""
    if proposal.get("ir_kind") != "proposal_ir":
        raise ValueError("ir_kind must be 'proposal_ir'")
    if not isinstance(proposal.get("proposal_id"), str) or not proposal["proposal_id"].strip():
        raise ValueError("proposal_id must be a non-empty string")
    if not isinstance(proposal.get("title"), str) or not proposal["title"].strip():
        raise ValueError("title must be a non-empty string")
    if not isinstance(proposal.get("natural_summary"), str) or not proposal["natural_summary"].strip():
        raise ValueError("natural_summary must be a non-empty string")
    if proposal.get("tactic_tag") not in TACTIC_TAGS:
        raise ValueError(f"invalid tactic_tag: {proposal.get('tactic_tag')!r}")
    if proposal.get("autonomy_level") not in AUTONOMY_LEVELS:
        raise ValueError(f"invalid autonomy_level: {proposal.get('autonomy_level')!r}")
    qs = proposal.get("clarification_questions", [])
    if not isinstance(qs, list) or not all(isinstance(q, str) for q in qs):
        raise ValueError("clarification_questions must be a list of strings")
    if len(qs) > 3:
        raise ValueError(f"clarification_questions count {len(qs)} exceeds limit 3")
    fp = proposal.get("structure_fingerprint", "")
    if not isinstance(fp, str) or len(fp) != 64:
        raise ValueError("structure_fingerprint must be a 64-char sha256 hex string")


def detect_trivial_bridge_reduction(
    *,
    goal_statement: str,
    bridge_lemmas: list[dict[str, Any]],
) -> tuple[bool, list[str]]:
    """V4 反退化检查：拦截典型的 `F => G` 空心桥接归约。

    判据：
    1. 若桥接引理缺失非空的 `difficulty_drop_mechanism`（未说明实质降难机制）；
    2. 或桥接引理结论与最终目标归一化后完全相同，且未声明可验证的降阶/局部化类别；
    3. 或其声明文本直接表现为 `F => G` / `F -> G` 形式且右侧退化为原目标。
    """
    goal_norm = _normalize_statement(goal_statement)
    reasons: list[str] = []

    for idx, lemma in enumerate(bridge_lemmas):
        if not isinstance(lemma, dict):
            reasons.append(f"bridge[{idx}]: invalid lemma object")
            continue
        lid = str(lemma.get("id") or f"bridge[{idx}]")
        stmt = str(lemma.get("statement") or "")
        conclusion = str(lemma.get("conclusion") or "")
        drop_mech = str(lemma.get("difficulty_drop_mechanism") or "").strip()
        drop_kind = str(lemma.get("difficulty_drop_kind") or "").strip()

        if not drop_mech:
            reasons.append(
                f"{lid}: 缺少 difficulty_drop_mechanism，无法证明该桥接实质降低了数学难度"
            )
            continue

        # 提取 `=>` 或 `->` 蕴含右侧，检查是否直接等于原目标。
        stmt_norm = _normalize_statement(stmt)
        conc_norm = _normalize_statement(conclusion)
        rhs_norm = conc_norm
        for sep in ("=>", "⇒", "implies", "->"):
            if sep in stmt_norm:
                rhs_norm = stmt_norm.rsplit(sep, 1)[-1].strip()
                break

        trivial_keywords = ("todo", "tbd", "direct", "trivial", "assume", "same as goal")
        has_valid_drop_kind = drop_kind in {
            "parity_eliminated",
            "dimension_reduced",
            "shift_localized",
            "exceptional_set_shrunk",
            "classical_tool_reducible",
        }
        if rhs_norm and goal_norm and rhs_norm == goal_norm and not has_valid_drop_kind:
            reasons.append(
                f"{lid}: 桥接结论与最终目标等价（疑似 F ⇒ G 空心归约），且未声明有效降难类别"
            )
        elif any(tk == drop_mech.lower() for tk in trivial_keywords) and not has_valid_drop_kind:
            reasons.append(f"{lid}: difficulty_drop_mechanism 过于空泛 ({drop_mech!r})")

    return (bool(reasons), reasons)


def evaluate_autonomy_gate(
    *,
    route_id: str,
    autonomy_level: str,
    v4_trivial_bridge: bool,
    cross_slot_unaligned: bool,
    budget_ok: bool = True,
    audit_rate: float = DEFAULT_RANDOM_AUDIT_RATE,
    appeal_reason: str | None = None,
) -> dict[str, Any]:
    """按 #26 v2.1 `L0`–`L4` 分级自治规则计算放行结果与抽查/申诉护栏。"""
    if autonomy_level not in AUTONOMY_LEVELS:
        raise ValueError(f"invalid autonomy_level: {autonomy_level!r}")
    if not (0.0 <= audit_rate <= 1.0):
        raise ValueError("audit_rate must be in [0.0, 1.0]")

    bucket = int(sha256_hex(route_id.encode("utf-8"))[:8], 16) / 0x100000000
    random_audit_selected = bucket < audit_rate
    appeal_active = isinstance(appeal_reason, str) and bool(appeal_reason.strip())

    if v4_trivial_bridge:
        decision = "blocked_v4_trivial_bridge"
        requires_human = appeal_active
    elif cross_slot_unaligned and autonomy_level in ("L3", "L4"):
        decision = "blocked_v5_cross_slot_unaligned"
        requires_human = True
    elif appeal_active:
        decision = "escalated_appeal_to_l3"
        requires_human = True
    elif autonomy_level in ("L0", "L1"):
        decision = "auto_approved"
        requires_human = random_audit_selected
    elif autonomy_level == "L2":
        decision = "auto_approved_within_budget" if budget_ok else "paused_budget_exceeded"
        requires_human = random_audit_selected or not budget_ok
    elif autonomy_level == "L3":
        decision = "pending_human_decision_brief"
        requires_human = True
    else:
        decision = "pending_human_review_and_formal_verification"
        requires_human = True

    return {
        "autonomy_level": autonomy_level,
        "decision": decision,
        "requires_human": requires_human,
        "random_audit_selected": random_audit_selected,
        "audit_rate": audit_rate,
        "appeal_reason": appeal_reason.strip() if appeal_active else None,
    }


def build_goldbach_route_ir(
    *,
    route_id: str,
    proposal_id: str,
    tactic_tag: str,
    goal_statement: str,
    explicit_assumptions: list[str],
    theorem_triples: list[dict[str, Any]],
    bridge_lemmas: list[dict[str, Any]],
    arbiter_state: str,
    structural_evidence: list[str] | None = None,
    delta_claim: str | None = None,
    autonomy_level: str = "L3",
    cross_slot_unaligned: bool = False,
    killer_point: str | None = None,
    v1_ok: bool = True,
    v2_ok: bool = True,
    v3_ok: bool = True,
    budget_ok: bool = True,
    appeal_reason: str | None = None,
) -> dict[str, Any]:
    """构建严格分离不可变 `claim` 与独立 `verifier_receipt` 的 `GoldbachRoute IR`。"""
    claim = {
        "route_id": route_id.strip(),
        "proposal_id": proposal_id.strip(),
        "tactic_tag": tactic_tag,
        "goal_statement": goal_statement.strip(),
        "explicit_assumptions": sorted({a.strip() for a in explicit_assumptions if a.strip()}),
        "theorem_triples": theorem_triples,
        "bridge_lemmas": bridge_lemmas,
        "delta_claim": delta_claim.strip() if isinstance(delta_claim, str) and delta_claim.strip() else None,
    }
    claim_sha256 = sha256_hex(canonical_json_bytes(claim))

    trivial_hit, trivial_reasons = detect_trivial_bridge_reduction(
        goal_statement=goal_statement,
        bridge_lemmas=bridge_lemmas,
    )
    ev_list = [e.strip() for e in (structural_evidence or []) if e.strip()]
    gate = evaluate_autonomy_gate(
        route_id=claim["route_id"],
        autonomy_level=autonomy_level,
        v4_trivial_bridge=trivial_hit,
        cross_slot_unaligned=cross_slot_unaligned,
        budget_ok=budget_ok,
        appeal_reason=appeal_reason,
    )

    receipt = {
        "bound_claim_sha256": claim_sha256,
        "arbiter_state": arbiter_state,
        "structural_evidence": ev_list,
        "tool_discovery_allowed": arbiter_state == "STRUCTURAL_LIMIT_EVIDENCED" and bool(ev_list),
        "v1_scope_audit_ok": v1_ok,
        "v2_counterexample_ok": v2_ok,
        "v3_parity_constant_ok": v3_ok,
        "v4_trivial_bridge_detected": trivial_hit,
        "v4_reasons": trivial_reasons,
        "v5_cross_slot_unaligned": cross_slot_unaligned,
        "killer_point": killer_point.strip() if isinstance(killer_point, str) and killer_point.strip() else None,
        "autonomy_gate": gate,
    }

    route_ir = {
        "schema_version": 1,
        "ir_kind": "goldbach_route_ir",
        "claim_sha256": claim_sha256,
        "claim": claim,
        "verifier_receipt": receipt,
    }
    validate_goldbach_route_ir(route_ir)
    return route_ir


def validate_goldbach_route_ir(route_ir: dict[str, Any]) -> None:
    """校验 `claim` 完整性、绑定摘要与四态分流合法性。"""
    if route_ir.get("ir_kind") != "goldbach_route_ir":
        raise ValueError("ir_kind must be 'goldbach_route_ir'")
    claim = route_ir.get("claim")
    receipt = route_ir.get("verifier_receipt")
    if not isinstance(claim, dict) or not isinstance(receipt, dict):
        raise ValueError("claim and verifier_receipt must be JSON objects")
    expected_sha = sha256_hex(canonical_json_bytes(claim))
    if route_ir.get("claim_sha256") != expected_sha:
        raise ValueError("claim_sha256 mismatch: claim appears tampered")
    if receipt.get("bound_claim_sha256") != expected_sha:
        raise ValueError("verifier_receipt.bound_claim_sha256 mismatch")
    if claim.get("tactic_tag") not in TACTIC_TAGS:
        raise ValueError(f"invalid tactic_tag: {claim.get('tactic_tag')!r}")
    state = receipt.get("arbiter_state")
    if state not in ARBITER_STATES:
        raise ValueError(f"invalid arbiter_state: {state!r}")
    if state == "STRUCTURAL_LIMIT_EVIDENCED":
        ev = receipt.get("structural_evidence")
        if not isinstance(ev, list) or not any(isinstance(x, str) and x.strip() for x in ev):
            raise ValueError(
                "STRUCTURAL_LIMIT_EVIDENCED requires non-empty structural_evidence"
            )
