"""第 1 跳的另一个入口：把 #49 `LeanSlot.export()` 导出的声明读成同一种内部固定源记录。

#58 目前只公开了 Heath-Brown k = 3 一条样例；真实语料里其余声明的陈述取自 #49 已有的内核导出
（证据包中的 `declarations`），文本形态记为 `kernel_pp`，与 #58 的静态文本形态分开，互不比较。
本文件不抽取任何东西，只做字段改写。
"""

from __future__ import annotations

from typing import Any

from .common import SOURCE_RECORD_SCHEMA, ContractError, exact_keys, seal

_CARD_KEYS = {"name", "kind", "module", "line", "is_prop", "is_prop_def", "variables", "premises", "conclusion", "conclusion_shape"}


def relation_by_pr58_rule(premise_count: int, conclusion_shape: str | None) -> str:
    """沿用 #58 的静态规则：结论头为 iff 记等价；否则有前提记显式蕴含；否则未知。"""
    if conclusion_shape == "iff":
        return "equivalence"
    return "explicit_implication" if premise_count else "unknown"


def record_from_declaration_card(card: Any, slot: dict[str, Any]) -> dict[str, Any]:
    exact_keys(card, "declaration card", _CARD_KEYS, {"depends_on"})
    if not (card["is_prop"] or card["is_prop_def"]) or card["conclusion"] is None or card["line"] is None:
        raise ContractError(f"{card['name']} is not a located proposition")
    module = next((m for m in slot["modules"] if m["module"] == card["module"]), None)
    if module is None:
        raise ContractError(f"{card['name']}: module {card['module']!r} is not in the slot")
    names = [p["name"] for p in card["premises"]]
    if len(set(names)) != len(names):
        raise ContractError(f"{card['name']}: duplicate premise names {names}")
    body = {
        "schema": SOURCE_RECORD_SCHEMA,
        "origin": "relation_evidence_export",
        "text_form": "kernel_pp",
        "declaration": card["name"],
        "slot_id": slot["slot_id"],
        # 这里的 rel_path 是仓库相对路径（#58 样例的 rel_path 相对槽位根目录），用 path_base 区分。
        "source": {"rel_path": module["path"], "path_base": "repo", "line_no": card["line"],
                   "file_sha256": module["sha256"], "module": card["module"], "atlas_entry_id": None},
        "version": {"upstream_schema": "pm725.relation-evidence export (Evidence.lean exportDecl)"},
        "premises": [{"index": i, "name": p["name"], "text": p["type"], "form": "binder"} for i, p in enumerate(card["premises"])],
        "conclusion": {"text": card["conclusion"]},
        "let_bindings": [],
        "relation": relation_by_pr58_rule(len(names), card["conclusion_shape"]),
        "relation_origin": "pr58_static_rule_applied_to_kernel_export",
        "upstream_kernel_check": None,
        "upstream_sha256": None,
    }
    return seal(body, "record_sha256")
