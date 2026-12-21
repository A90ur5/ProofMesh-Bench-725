"""零表单人类入口：将 3–5 句自然语言/LaTeX 想法转译为 `Proposal IR`（最多 3 个澄清问题）。"""

from __future__ import annotations

import re
from typing import Any

from .ir import build_proposal_ir

_TACTIC_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("T3", ("frey", "weierstrass", "bsd", "sha", "abc", "vojta", "椭圆曲线", "算术几何")),
    ("T4", ("mrt", "halasz", "halász", "pretentious", "两点关联", "几乎所有", "almost all")),
    ("T2", ("kloosterman", "vaughan", "heath-brown", "delta", "δ", "type ii", "色散", "双线性", "反奇偶", "权函数")),
    ("T1", ("erh", "grh", "siegel", "零点", "相干抵消", "圆法", "次弧", "major arc", "minor arc")),
)

_ASSUMPTION_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("ERH", ("erh", "extended riemann")),
    ("GRH", ("grh", "generalized riemann")),
    ("RH", (" riemann hypothesis", " rh ")),
    ("ABC", ("abc", "effectiveabc")),
    ("BSD", ("bsd", "birch")),
    ("SiegelZeros", ("siegel",)),
    ("Vojta", ("vojta",)),
)


def _infer_tactic(text: str) -> str:
    lower = f" {text.lower()} "
    best_tag = "CUSTOM"
    best_hits = 0
    for tag, kws in _TACTIC_KEYWORDS:
        hits = sum(1 for kw in kws if kw in lower)
        if hits > best_hits:
            best_hits = hits
            best_tag = tag
    return best_tag


def _infer_assumptions(text: str) -> list[str]:
    lower = f" {text.lower()} "
    found: list[str] = []
    for tag, kws in _ASSUMPTION_KEYWORDS:
        if any(kw in lower for kw in kws):
            found.append(tag)
    return found


def _extract_candidate_refs(text: str, atlas_hits: list[dict[str, Any]] | None) -> list[str]:
    refs: list[str] = []
    # 从文本中提取形如 `OAI.NumberTheory.BSD.main` 或 `VaughanIdentity` 的标识符。
    for m in re.findall(r"\b[A-Z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+\b", text):
        refs.append(m)
    if atlas_hits:
        for hit in atlas_hits[:5]:
            qn = hit.get("qualified_name")
            if isinstance(qn, str) and qn.strip():
                refs.append(qn.strip())
    return sorted(set(refs))


def translate_zero_form(
    natural_text: str,
    *,
    atlas_hits: list[dict[str, Any]] | None = None,
    max_clarifications: int = 3,
    autonomy_level: str = "L2",
    delta_claim: str | None = None,
) -> dict[str, Any]:
    """将人类 3–5 句自然语言/LaTeX 构想转译为 `Proposal IR` 与精准澄清问题（≤ 3）。"""
    cleaned = natural_text.strip()
    if not cleaned:
        raise ValueError("natural_text must not be empty")
    if not (0 <= max_clarifications <= 3):
        raise ValueError("max_clarifications must be in [0, 3]")

    tactic_tag = _infer_tactic(cleaned)
    assumptions = _infer_assumptions(cleaned)
    candidate_refs = _extract_candidate_refs(cleaned, atlas_hits)

    # 取首句作为标题摘要。
    first_sentence = re.split(r"[。！？.!?\n]", cleaned, maxsplit=1)[0].strip()
    title = first_sentence[:72] if first_sentence else "未命名哥猜研究提案"

    clarifications: list[str] = []
    if not assumptions and ("无条件" not in cleaned and "unconditional" not in cleaned.lower()):
        clarifications.append("该路线预期按无条件推进，还是显式依赖 ERH/GRH/ABC/BSD 等条件假设？")
    if tactic_tag == "T3" and "x+(N-a)" not in cleaned.replace(" ", "") and "frey" in cleaned.lower():
        clarifications.append("请确认 Frey–Hellegouarch 曲线参数化采用 y^2 = x(x-a)(x+(N-a)) 并明确保素编码目标。")
    if tactic_tag == "T4" and ("固定" not in cleaned and "fixed" not in cleaned.lower()):
        clarifications.append("该组合预期覆盖“几乎所有偶数 N”（例外集）还是直接指向任意固定偶数 N？")
    if atlas_hits:
        slots = {str(h.get("slot_id") or "") for h in atlas_hits if h.get("slot_id")}
        if len(slots) > 1:
            clarifications.append(f"命中跨工具链槽位 {sorted(slots)}，请确认跨槽接口仅落在 Nat/Int/Rat/Real/Nat.Prime 原语层。")
    if not clarifications and not delta_claim:
        clarifications.append("相较已有死因簇，该构想的核心 Delta-Claim（打破旧障碍的具体变化）是什么？")

    return build_proposal_ir(
        title=title,
        natural_summary=cleaned,
        tactic_tag=tactic_tag,
        assumptions=assumptions,
        candidate_refs=candidate_refs,
        delta_claim=delta_claim,
        autonomy_level=autonomy_level,
        clarification_questions=clarifications[:max_clarifications],
    )
