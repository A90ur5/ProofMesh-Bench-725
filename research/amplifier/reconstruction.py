"""隐藏引理“完整重建”判据（E1 合成回放与后续真实图谱回放共用）。

只做纯判定，不做搜索：调用方给出隐藏引理、候选桥接与“可见图谱下可推出的事实集合”，
本模块逐项核验，返回是否构成完整重建以及失败原因。合成 E1、真实图谱 E1 与基线应复用同一判据；
只衡量“端点命中”的基线请另行命名，不得复用 `full_reconstruction` 的口径。
"""

from __future__ import annotations

from typing import Any, Iterable

from .ir import normalize_statement_strict

RECONSTRUCTION_STATUSES = (
    "full_reconstruction",
    "degenerate_hidden_lemma",  # 隐藏引理本身退化（无前提，或某前提 ≡ 结论），不可计作重建  # 完整重建：结论与完整前提集合一致、来源与推导均有效
    "partial_premise_match",  # 结论一致，但候选只覆盖隐藏引理的部分前提（不计成功）
    "conclusion_mismatch",  # 结论不一致
    "premise_mismatch",  # 结论一致，但候选前提不是隐藏前提的子集（含多余/错误前提）
    "unsupported_premise_source",  # 前提集合一致，但某前提在可见图谱中推不出
    "invalid_derivation",  # 前提与结论一致，但推导无效（V4 空心桥接 / V5 跨槽未对齐 / 轨迹核验失败）
)


def _norm(text: Any) -> str:
    return normalize_statement_strict(str(text))


def _premise_list(obj: Any) -> list[str]:
    if isinstance(obj, dict):
        prem = obj.get("premises")
        if prem is None and obj.get("premise") is not None:
            prem = [obj.get("premise")]
    else:
        prem = getattr(obj, "premises", None)
    if isinstance(prem, str) or not isinstance(prem, (list, tuple)):
        raise ValueError("premises must be a list of strings")
    if not all(isinstance(p, str) and p.strip() for p in prem):
        raise ValueError("premises must be non-empty strings")
    return list(prem)


def _conclusion(obj: Any) -> str:
    concl = obj.get("conclusion") if isinstance(obj, dict) else getattr(obj, "conclusion", None)
    if not isinstance(concl, str) or not concl.strip():
        raise ValueError("conclusion must be a non-empty string")
    return concl


def check_full_reconstruction(
    hidden: Any,
    candidate: Any,
    derivable_facts: Iterable[str],
    *,
    trajectory_ok: bool,
    v4_trivial_bridge: bool = False,
    cross_slot_unaligned: bool = False,
) -> dict[str, Any]:
    """判定候选是否完整重建了隐藏引理。

    契约（所有陈述按 `normalize_statement_strict` 严格判等，与闭合判定同口径）：

    - `hidden`：隐藏引理，`dict`（`premises` 列表 + `conclusion`）或带同名属性的对象（如 `TheoremNode`）。
    - `candidate`：候选重建，`dict`/对象，前提给 `premises` 列表或单个 `premise`；须与 `hidden` 处于
      同一命名空间（匿名化图谱须先反向映射回原名）。
    - `derivable_facts`：只用**可见图谱**（不含隐藏引理）与已知事实按严格 AND 最小不动点推出的事实集合
      （如 `discovery.derive_closure` 的结果）。不得把隐藏引理的结论或任何由它推出的事实放进来。
    - `trajectory_ok`：调用方对产生该候选的推理轨迹做的防泄漏核验结果（如 `audit_reasoning_trajectory`）。
    - `v4_trivial_bridge` / `cross_slot_unaligned`：候选桥接的 V4 / V5 判定；任一为真即推导无效。

    隐藏引理退化（前提集合为空，或某前提与结论严格键相等）时直接判 `degenerate_hidden_lemma`。

    当且仅当以下全部成立时 `ok = True`（`status = "full_reconstruction"`）：
      1. 候选结论 ≡ 隐藏结论；
      2. 候选前提集合 ≡ 隐藏前提集合（不多不少；只命中部分前提记 `partial_premise_match`）；
      3. 每个前提都 ∈ `derivable_facts`（任一前提的来源被删去即失败，列入 `missing_premises`）；
      4. 推导有效：非 V4 空心桥接、非 V5 跨槽未对齐、轨迹核验通过。

    返回 `{ok, status, reasons, missing_premises, matched_premises, unmatched_hidden_premises,
    extra_candidate_premises, hidden_arity, candidate_arity}`。输入畸形时抛 `ValueError`。
    """
    h_prem = _premise_list(hidden)
    h_concl = _conclusion(hidden)
    c_prem = _premise_list(candidate)
    c_concl = _conclusion(candidate)
    derivable = {_norm(f) for f in derivable_facts}

    h_map = {_norm(p): p for p in h_prem}
    c_map = {_norm(p): p for p in c_prem}
    matched = sorted(h_map[k] for k in h_map if k in c_map)
    unmatched_hidden = sorted(h_map[k] for k in h_map if k not in c_map)
    extra = sorted(c_map[k] for k in c_map if k not in h_map)
    missing = sorted(c_map[k] for k in c_map if k not in derivable)

    reasons: list[str] = []
    status = "full_reconstruction"
    if not h_map or _norm(h_concl) in h_map:
        status = "degenerate_hidden_lemma"
        reasons.append("隐藏引理退化（前提集合为空或某前提与结论严格相等），不构成可评测的重建目标")
    elif _norm(c_concl) != _norm(h_concl):
        status = "conclusion_mismatch"
        reasons.append("候选结论与隐藏引理结论不一致")
    elif extra:
        status = "premise_mismatch"
        reasons.append(f"候选含隐藏引理之外的前提：{extra}")
    elif unmatched_hidden:
        status = "partial_premise_match"
        reasons.append(f"只覆盖部分前提（{len(matched)}/{len(h_map)}），缺：{unmatched_hidden}")
    elif missing:
        status = "unsupported_premise_source"
        reasons.append(f"以下前提在可见图谱中推不出：{missing}")
    else:
        invalid = []
        if v4_trivial_bridge:
            invalid.append("V4 空心桥接")
        if cross_slot_unaligned:
            invalid.append("V5 跨槽未对齐")
        if not trajectory_ok:
            invalid.append("推理轨迹核验失败（未知节点或泄漏）")
        if invalid:
            status = "invalid_derivation"
            reasons.append("推导无效：" + "、".join(invalid))
    return {
        "ok": status == "full_reconstruction",
        "status": status,
        "reasons": reasons,
        "missing_premises": missing,
        "matched_premises": matched,
        "unmatched_hidden_premises": unmatched_hidden,
        "extra_candidate_premises": extra,
        "hidden_arity": len(h_map),
        "candidate_arity": len(c_map),
    }
