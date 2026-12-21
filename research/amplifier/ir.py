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
import unicodedata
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


# V4 拦截原因代码（写入 verifier_receipt.v4_reason_codes 与原因文本前缀）。
V4_REASON_DIRECT_GOAL_EQUIVALENCE = "direct_goal_equivalence"
V4_REASON_MISSING_DROP_EVIDENCE = "missing_drop_evidence"
V4_REASON_UNREDUCED_FORWARD_CHAIN = "unreduced_forward_chain_to_goal"
V4_REASON_MISSING_MECHANISM = "missing_drop_mechanism"
V4_REASON_VACUOUS_MECHANISM = "vacuous_drop_mechanism"
V4_REASON_INVALID_LEMMA = "invalid_lemma_object"

# 结论侧仍等价于原目标 G 时，仅允许下列“非平凡”降难类别配合可核验证据放行；
# `classical_tool_reducible` 语义过泛，不足以单独支撑“F ⇒ G”型桥接。
NONTRIVIAL_DROP_KINDS = frozenset(
    {
        "parity_eliminated",
        "dimension_reduced",
        "shift_localized",
        "exceptional_set_shrunk",
    }
)
# 结论侧已是不同于 G 的子目标时沿用的合法类别（向后兼容 M1）。
VALID_DROP_KINDS = NONTRIVIAL_DROP_KINDS | {"classical_tool_reducible"}

_TRIVIAL_MECHANISM_KEYWORDS = ("todo", "tbd", "direct", "trivial", "assume", "same as goal")

# 统一 Unicode/ASCII 数学记号，再做 α-等价重命名与冗余外层括号剥离。
_SYMBOL_ALIASES = (
    ("⟹", " => "),
    ("⇒", " => "),
    ("→", " -> "),
    ("↔", " <-> "),
    ("∀", " forall "),
    ("∃", " exists "),
    ("λ", " fun "),
    ("∧", " /\\ "),
    ("∨", " \\/ "),
    ("¬", " not "),
    ("≥", " >= "),
    ("≤", " <= "),
    ("≠", " != "),
    ("ℕ", " nat "),
    ("ℤ", " int "),
    ("ℚ", " rat "),
    ("ℝ", " real "),
    ("ℂ", " complex "),
    ("↦", " => "),
)
_EQUIV_TOKEN_RE = re.compile(
    r"[A-Za-z_][A-Za-z0-9_.'!?]*|\d+|<->|=>|->|>=|<=|!=|/\\|\\/|:=|\S"
)
_BINDER_KEYWORDS = frozenset({"forall", "exists", "exists!", "fun"})
_BINDER_STOP = frozenset({",", "=>"})
_IMPLICATION_TOKENS = frozenset({"=>", "->", "implies"})


def _equiv_tokens(text: str) -> list[str]:
    s = str(text)
    for src, dst in _SYMBOL_ALIASES:
        s = s.replace(src, dst)
    s = unicodedata.normalize("NFKC", s)
    s = s.lower().strip().rstrip(".;, ")
    return _EQUIV_TOKEN_RE.findall(s)


def _alpha_rename(tokens: list[str]) -> list[str]:
    """把 `forall/exists/fun` 绑定变量按出现顺序重命名为 `_v0, _v1, ...`（α-等价）。"""
    mapping: dict[str, str] = {}
    out: list[str] = []
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok in _BINDER_KEYWORDS:
            out.append(tok)
            i += 1
            in_type = False
            depth = 0
            while i < n:
                t = tokens[i]
                if depth == 0 and t in _BINDER_STOP:
                    break
                if t in ("(", "{", "["):
                    depth += 1
                    in_type = False
                    out.append(t)
                elif t in (")", "}", "]"):
                    depth = max(depth - 1, 0)
                    in_type = False
                    out.append(t)
                elif t == ":":
                    in_type = True
                    out.append(t)
                elif not in_type and re.fullmatch(r"[a-z_][a-z0-9_']*", t):
                    if t not in mapping:
                        mapping[t] = f"_v{len(mapping)}"
                    out.append(mapping[t])
                else:
                    out.append(mapping.get(t, t))
                i += 1
            continue
        out.append(mapping.get(tok, tok))
        i += 1
    return out


def _strip_outer_parens(tokens: list[str]) -> list[str]:
    while len(tokens) >= 2 and tokens[0] == "(" and tokens[-1] == ")":
        depth = 0
        encloses_all = True
        for idx, t in enumerate(tokens):
            if t == "(":
                depth += 1
            elif t == ")":
                depth -= 1
                if depth == 0 and idx != len(tokens) - 1:
                    encloses_all = False
                    break
        if not encloses_all:
            break
        tokens = tokens[1:-1]
    return tokens


def normalize_statement_for_equivalence(text: str) -> str:
    """语义保守的等价归一化：大小写/空白/Unicode 记号/冗余外层括号/绑定变量 α-重命名。

    仅用于 V4 判等（宁可多拦截，不可漏拦截）。
    """
    tokens = _strip_outer_parens(_alpha_rename(_equiv_tokens(text)))
    return " ".join(tokens)


def _implication_suffixes(statement: str) -> list[str]:
    """返回陈述中每个顶层/内层蕴含记号右侧后缀的归一化形式（用于检测 `... ⇒ G`）。"""
    tokens = _alpha_rename(_equiv_tokens(statement))
    out: list[str] = []
    for idx, tok in enumerate(tokens):
        if tok in _IMPLICATION_TOKENS and idx + 1 < len(tokens):
            suffix = _strip_outer_parens(_alpha_rename(tokens[idx + 1 :]))
            out.append(" ".join(suffix))
    return out


def _implication_prefixes(statement: str) -> list[str]:
    tokens = _alpha_rename(_equiv_tokens(statement))
    out: list[str] = []
    for idx, tok in enumerate(tokens):
        if tok in _IMPLICATION_TOKENS and idx > 0:
            out.append(" ".join(_strip_outer_parens(_alpha_rename(tokens[:idx]))))
    return out


def build_drop_evidence(
    *,
    kind: str,
    reduced_subgoal: str,
    reduction_steps: list[dict[str, Any]],
) -> dict[str, Any]:
    """构造可核验降难证据：`reduction_steps` 必须是从 `reduced_subgoal` 串到 G 的图谱定理链。"""
    steps = [
        {
            "node_id": str(s["node_id"]),
            "premises": [str(p) for p in s.get("premises", [])],
            "conclusion": str(s["conclusion"]),
        }
        for s in reduction_steps
    ]
    body = {"kind": kind, "reduced_subgoal": reduced_subgoal, "reduction_steps": steps}
    return {**body, "evidence_sha256": sha256_hex(canonical_json_bytes(body))}


def verify_drop_evidence(
    evidence: Any,
    *,
    goal_statement: str,
    drop_kind: str,
    bridge_premise: str | None,
    theorem_index: dict[str, dict[str, Any]] | None,
    require_nontrivial_kind: bool,
) -> list[str]:
    """独立核验 `difficulty_drop_evidence`；返回错误列表（空列表 = 通过）。

    口号/关键词字符串一律视为无效：证据必须是结构化对象，且其中每一步都能在
    调用方提供的 `theorem_index`（图谱定理 `node_id -> {premises, conclusion}`）中逐条复核。
    """
    errors: list[str] = []
    if not isinstance(evidence, dict) or not evidence:
        return ["difficulty_drop_evidence 缺失或不是结构化对象（口号/字符串不构成证据）"]
    allowed_kinds = NONTRIVIAL_DROP_KINDS if require_nontrivial_kind else VALID_DROP_KINDS
    kind = evidence.get("kind")
    if kind not in allowed_kinds:
        errors.append(f"evidence.kind={kind!r} 不属于合法非平凡降难类别")
    if kind != drop_kind:
        errors.append(f"evidence.kind={kind!r} 与 difficulty_drop_kind={drop_kind!r} 不一致")
    sub = evidence.get("reduced_subgoal")
    steps = evidence.get("reduction_steps")
    if not isinstance(sub, str) or not sub.strip():
        errors.append("evidence.reduced_subgoal 必须为非空陈述")
        return errors
    goal_eq = normalize_statement_for_equivalence(goal_statement)
    sub_eq = normalize_statement_for_equivalence(sub)
    if sub_eq == goal_eq or goal_eq in _implication_suffixes(sub):
        errors.append("evidence.reduced_subgoal 与原目标 G 等价，未发生任何降难")
    if bridge_premise is not None and sub_eq == normalize_statement_for_equivalence(bridge_premise):
        errors.append("evidence.reduced_subgoal 与桥接前提相同，属于循环论证")
    if not isinstance(steps, list) or not steps:
        errors.append("evidence.reduction_steps 必须为非空定理链")
        return errors
    body = {
        "kind": kind,
        "reduced_subgoal": sub,
        "reduction_steps": steps,
    }
    try:
        digest = sha256_hex(canonical_json_bytes(body))
    except (TypeError, ValueError) as exc:
        return errors + [f"evidence 无法规范化: {exc}"]
    if evidence.get("evidence_sha256") != digest:
        errors.append("evidence_sha256 与证据内容不符（疑似篡改或伪造）")
    if theorem_index is None:
        errors.append("缺少 theorem_index，无法独立复核 reduction_steps（fail-closed）")
        return errors

    current = sub_eq
    for pos, step in enumerate(steps):
        if not isinstance(step, dict):
            errors.append(f"reduction_steps[{pos}] 不是对象")
            return errors
        nid = str(step.get("node_id", ""))
        ref = theorem_index.get(nid)
        if ref is None:
            errors.append(f"reduction_steps[{pos}].node_id={nid!r} 不在图谱定理索引中")
            return errors
        ref_prem = [normalize_statement_for_equivalence(p) for p in ref.get("premises", [])]
        ref_conc = normalize_statement_for_equivalence(str(ref.get("conclusion", "")))
        step_prem = [normalize_statement_for_equivalence(str(p)) for p in step.get("premises", [])]
        step_conc = normalize_statement_for_equivalence(str(step.get("conclusion", "")))
        if step_prem != ref_prem or step_conc != ref_conc:
            errors.append(f"reduction_steps[{pos}] 与图谱定理 {nid} 的前提/结论不一致")
            return errors
        if current not in ref_prem:
            errors.append(f"reduction_steps[{pos}] ({nid}) 的前提不含上一环节结论，链条断裂")
            return errors
        current = ref_conc
    if current != goal_eq:
        errors.append("reduction_steps 末端结论不等价于原目标 G")
    return errors


def audit_bridge_lemmas(
    *,
    goal_statement: str,
    bridge_lemmas: list[dict[str, Any]],
    theorem_index: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """逐条 V4 审计桥接引理，返回 `{lemma_id, trivial, reason_codes, reasons}` 明细。"""
    goal_eq = normalize_statement_for_equivalence(goal_statement)
    results: list[dict[str, Any]] = []
    for idx, lemma in enumerate(bridge_lemmas):
        if not isinstance(lemma, dict):
            results.append(
                {
                    "lemma_id": f"bridge[{idx}]",
                    "trivial": True,
                    "reason_codes": [V4_REASON_INVALID_LEMMA],
                    "reasons": [f"bridge[{idx}]: invalid lemma object"],
                }
            )
            continue
        lid = str(lemma.get("id") or f"bridge[{idx}]")
        stmt = str(lemma.get("statement") or "")
        conclusion = str(lemma.get("conclusion") or "")
        premise_raw = lemma.get("premise")
        premise = str(premise_raw) if isinstance(premise_raw, str) and premise_raw.strip() else None
        drop_mech = str(lemma.get("difficulty_drop_mechanism") or "").strip()
        drop_kind = str(lemma.get("difficulty_drop_kind") or "").strip()
        evidence = lemma.get("difficulty_drop_evidence")
        fwd_steps_raw = lemma.get("forward_steps", 0)
        fwd_steps = fwd_steps_raw if isinstance(fwd_steps_raw, int) and not isinstance(fwd_steps_raw, bool) else 0

        codes: list[str] = []
        reasons: list[str] = []

        def add(code: str, msg: str) -> None:
            if code not in codes:
                codes.append(code)
            reasons.append(f"{lid}: [{code}] {msg}")

        suffixes = _implication_suffixes(stmt)
        prefixes = _implication_prefixes(stmt)
        if premise is None and prefixes:
            premise = prefixes[0]
        conc_goal_equiv = bool(goal_eq) and bool(
            (conclusion.strip() and normalize_statement_for_equivalence(conclusion) == goal_eq)
            or goal_eq in suffixes
            or (stmt.strip() and normalize_statement_for_equivalence(stmt) == goal_eq)
        )
        prem_goal_equiv = bool(goal_eq) and bool(
            (premise is not None and normalize_statement_for_equivalence(premise) == goal_eq)
            or goal_eq in prefixes
        )

        if prem_goal_equiv:
            add(V4_REASON_DIRECT_GOAL_EQUIVALENCE, "桥接前提已等价于原目标 G（G ⇒ … 循环/同义反复）")

        if conc_goal_equiv:
            ev_errors = verify_drop_evidence(
                evidence,
                goal_statement=goal_statement,
                drop_kind=drop_kind,
                bridge_premise=premise,
                theorem_index=theorem_index,
                require_nontrivial_kind=True,
            )
            if not drop_mech:
                ev_errors.append("缺少 difficulty_drop_mechanism")
            if ev_errors:
                if fwd_steps > 0:
                    add(
                        V4_REASON_UNREDUCED_FORWARD_CHAIN,
                        f"正向推进 {fwd_steps} 步后桥接右侧仍等价于原目标 G（F ⇒ G 空心归约）",
                    )
                else:
                    add(V4_REASON_DIRECT_GOAL_EQUIVALENCE, "桥接结论与最终目标等价（疑似 S ⇒ G 空心归约）")
                add(V4_REASON_MISSING_DROP_EVIDENCE, "缺少可核验 difficulty_drop_evidence：" + "；".join(ev_errors))
        else:
            if not drop_mech:
                add(V4_REASON_MISSING_MECHANISM, "缺少 difficulty_drop_mechanism，无法证明该桥接实质降低了数学难度")
            elif drop_kind not in VALID_DROP_KINDS and any(tk == drop_mech.lower() for tk in _TRIVIAL_MECHANISM_KEYWORDS):
                add(V4_REASON_VACUOUS_MECHANISM, f"difficulty_drop_mechanism 过于空泛 ({drop_mech!r})")
            elif drop_kind not in VALID_DROP_KINDS:
                add(V4_REASON_MISSING_DROP_EVIDENCE, f"difficulty_drop_kind={drop_kind!r} 不是合法降难类别")
            if evidence is not None and not codes:
                ev_errors = verify_drop_evidence(
                    evidence,
                    goal_statement=goal_statement,
                    drop_kind=drop_kind,
                    bridge_premise=premise,
                    theorem_index=theorem_index,
                    require_nontrivial_kind=False,
                )
                # 结论侧非 G 时，证据中的子目标须与桥接结论一致。
                if not ev_errors and conclusion.strip():
                    if normalize_statement_for_equivalence(str(evidence.get("reduced_subgoal"))) != (
                        normalize_statement_for_equivalence(conclusion)
                    ):
                        ev_errors.append("evidence.reduced_subgoal 与桥接结论不一致")
                if ev_errors:
                    add(V4_REASON_MISSING_DROP_EVIDENCE, "附带的 difficulty_drop_evidence 核验失败：" + "；".join(ev_errors))

        results.append({"lemma_id": lid, "trivial": bool(codes), "reason_codes": codes, "reasons": reasons})
    return results


def detect_trivial_bridge_reduction(
    *,
    goal_statement: str,
    bridge_lemmas: list[dict[str, Any]],
    theorem_index: dict[str, dict[str, Any]] | None = None,
) -> tuple[bool, list[str]]:
    """V4 反退化检查：拦截 `S ⇒ G` / 多步正向链 `F_k ⇒ G` 空心桥接归约。

    判据（宁可多拦截，不可漏拦截）：
    1. 桥接结论（`conclusion` 字段或陈述中任一蕴含记号右侧）在大小写/空白/Unicode/
       冗余括号/α-重命名归一化后等价于目标 G 时，仅当同时给出合法非平凡
       `difficulty_drop_kind` 与可在 `theorem_index` 中逐条复核的结构化
       `difficulty_drop_evidence` 才放行；否则按
       `direct_goal_equivalence` / `unreduced_forward_chain_to_goal` + `missing_drop_evidence` 拦截；
    2. 桥接前提已等价于 G 一律按 `direct_goal_equivalence` 拦截；
    3. 结论侧为不同于 G 的子目标时，仍要求非空、非口号的降难机制与合法类别。

    返回 `(trivial_detected, reasons)`；原因文本以 `[reason_code]` 标注拦截类别。
    """
    audits = audit_bridge_lemmas(
        goal_statement=goal_statement,
        bridge_lemmas=bridge_lemmas,
        theorem_index=theorem_index,
    )
    reasons = [r for a in audits for r in a["reasons"]]
    return (any(a["trivial"] for a in audits), reasons)


def v4_reason_codes(reasons: list[str]) -> list[str]:
    """从 V4 原因文本中提取去重排序的原因代码。"""
    return sorted({m.group(1) for r in reasons for m in [re.search(r"\[([a-z_]+)\]", r)] if m})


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
    theorem_index: dict[str, dict[str, Any]] | None = None,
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
        theorem_index=theorem_index,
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
        "v4_reason_codes": v4_reason_codes(trivial_reasons),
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
