"""第 3 跳：候选记录与保管方的隐藏记录。

候选记录 `pm725.multi-premise.candidate/v1` 携带声明、槽位、版本、来源、**完整有序**的前提列表、
结论、let 绑定与回执摘要。变体（删前提、倒置、换槽、按 iff 方向拆分等）都由这里的函数显式生成，
并在 `variant` 字段写明做了什么；没有任何函数会默默丢掉前提。
"""

from __future__ import annotations

from typing import Any

from .common import (
    CANDIDATE_SCHEMA, HIDDEN_SCHEMA, SHA256, SOURCE_RECORD_SCHEMA, TEXT_FORMS, ContractError, HopError, exact_keys,
    non_empty_str, seal, sealed,
)

ORIGINS = ("calibration_control", "planted", "autonomous_search")
_CANDIDATE_KEYS = {
    "schema", "candidate_id", "origin", "generator", "declaration", "slot_id", "text_form", "version", "source",
    "statement_withheld", "premises", "conclusion", "let_bindings", "relation", "variant", "receipts", "candidate_sha256",
}
_HIDDEN_KEYS = {
    "schema", "hidden_id", "declaration", "goal", "slot_id", "text_form", "premises", "conclusion", "receipts",
    "hidden_sha256",
}


def assert_same_premises(hop: str, expected: list[str], actual: list[str]) -> None:
    """逐跳断言：前提名的个数、顺序、内容都不变。只取第一个前提会在这里直接报错。"""
    if list(expected) != list(actual):
        raise HopError(f"{hop}: premise list changed from {list(expected)} to {list(actual)}")


def premise_names(record: dict[str, Any]) -> list[str]:
    return [p["name"] for p in record["premises"]]


def premise_texts(record: dict[str, Any]) -> list[str]:
    """交给正式判据的前提文本：完整列表，保持顺序。"""
    return [p["text"] for p in record["premises"]]


def _premises(items: Any, where: str) -> list[dict[str, Any]]:
    if not isinstance(items, list):
        raise ContractError(f"{where} must be a list")
    for i, p in enumerate(items):
        exact_keys(p, f"{where}[{i}]", {"index", "name", "text"})
        if p["index"] != i:
            raise ContractError(f"{where}[{i}].index must equal its position")
        non_empty_str(p["name"], f"{where}[{i}].name")
        non_empty_str(p["text"], f"{where}[{i}].text")
    names = [p["name"] for p in items]
    if len(set(names)) != len(names):
        raise ContractError(f"{where}: duplicate premise names {names}")
    return items


def _receipts(value: Any, where: str) -> dict[str, Any]:
    exact_keys(value, where, {"semantic_record_sha256", "source_recheck_sha256"})
    for k, v in value.items():
        if v is not None and (not isinstance(v, str) or not SHA256.fullmatch(v)):
            raise ContractError(f"{where}.{k} must be null or a lowercase SHA-256")
    return value


def validate_candidate(c: Any) -> dict[str, Any]:
    exact_keys(c, "candidate", _CANDIDATE_KEYS)
    if c["schema"] != CANDIDATE_SCHEMA or not sealed(c, "candidate_sha256"):
        raise ContractError("candidate: schema or self-digest mismatch")
    non_empty_str(c["candidate_id"], "candidate.candidate_id")
    non_empty_str(c["slot_id"], "candidate.slot_id")
    non_empty_str(c["generator"], "candidate.generator")
    if c["origin"] not in ORIGINS:
        raise ContractError(f"candidate.origin must be one of {ORIGINS}")
    if c["text_form"] not in TEXT_FORMS:
        raise ContractError(f"candidate.text_form must be one of {TEXT_FORMS}")
    if c["declaration"] is not None:
        non_empty_str(c["declaration"], "candidate.declaration")
    _receipts(c["receipts"], "candidate.receipts")
    if c["statement_withheld"] is True:
        if c["premises"] is not None or c["conclusion"] is not None:
            raise ContractError("candidate: a withheld statement cannot carry premises or a conclusion")
    elif c["statement_withheld"] is False:
        _premises(c["premises"], "candidate.premises")
        non_empty_str(c["conclusion"], "candidate.conclusion")
    else:
        raise ContractError("candidate.statement_withheld must be a boolean")
    return c


def validate_hidden(h: Any) -> dict[str, Any]:
    exact_keys(h, "hidden", _HIDDEN_KEYS)
    if h["schema"] != HIDDEN_SCHEMA or not sealed(h, "hidden_sha256"):
        raise ContractError("hidden: schema or self-digest mismatch")
    non_empty_str(h["hidden_id"], "hidden.hidden_id")
    non_empty_str(h["declaration"], "hidden.declaration")
    if h["goal"] is not None:
        non_empty_str(h["goal"], "hidden.goal")
    non_empty_str(h["slot_id"], "hidden.slot_id")
    if h["text_form"] not in TEXT_FORMS:
        raise ContractError(f"hidden.text_form must be one of {TEXT_FORMS}")
    _premises(h["premises"], "hidden.premises")
    non_empty_str(h["conclusion"], "hidden.conclusion")
    _receipts(h["receipts"], "hidden.receipts")
    return h


def _record(record: Any) -> dict[str, Any]:
    if not isinstance(record, dict) or record.get("schema") != SOURCE_RECORD_SCHEMA or not sealed(record, "record_sha256"):
        raise ContractError("source record: schema or self-digest mismatch")
    return record


def _statement(record: dict[str, Any]) -> list[dict[str, Any]]:
    out = [{"index": i, "name": p["name"], "text": p["text"]} for i, p in enumerate(record["premises"])]
    assert_same_premises("fixed_source_record -> statement", premise_names(record), [p["name"] for p in out])
    return out


def _receipt_ids(record: dict[str, Any], recheck: dict[str, Any] | None) -> dict[str, Any]:
    if recheck is not None and recheck.get("record_sha256") != record["record_sha256"]:
        raise ContractError("the source recheck receipt belongs to a different record")
    return {"semantic_record_sha256": record["record_sha256"],
            "source_recheck_sha256": recheck["receipt_sha256"] if recheck else None}


def hidden_from_record(record: dict[str, Any], *, hidden_id: str, goal: str | None,
                       recheck: dict[str, Any] | None = None) -> dict[str, Any]:
    """保管方一侧的隐藏引理记录。只含计分需要的陈述与回执摘要，不含证明。

    `goal` 是这道遮蔽题的目标声明名。补证结果必须是针对这个目标的，才可能晋升；填 None 时不可能晋升。
    """
    record = _record(record)
    body = {
        "schema": HIDDEN_SCHEMA, "hidden_id": hidden_id, "declaration": record["declaration"], "goal": goal,
        "slot_id": record["slot_id"], "text_form": record["text_form"], "premises": _statement(record),
        "conclusion": record["conclusion"]["text"], "receipts": _receipt_ids(record, recheck),
    }
    return validate_hidden(seal(body, "hidden_sha256"))


def candidate_from_record(
    record: dict[str, Any], *, candidate_id: str, origin: str, slot: dict[str, Any],
    recheck: dict[str, Any] | None = None, generator: str = "fixed_source_record",
) -> dict[str, Any]:
    """由固定源记录生成候选：全部前提原样带上。`slot` 是槽位文件内容，用来写工具链版本。"""
    record = _record(record)
    if slot["slot_id"] != record["slot_id"]:
        raise ContractError(f"record slot {record['slot_id']!r} is not the slot in use {slot['slot_id']!r}")
    version = {k: slot[k] for k in ("lean_toolchain", "lean_version", "lean_githash", "mathlib_loaded")}
    version |= {"record_origin": record["origin"]}
    version |= {k: record["version"].get(k) for k in
                ("semantic_index_schema", "semantic_extractor", "atlas_generator", "atlas_schema_version", "atlas_entries_sha256")}
    body = {
        "schema": CANDIDATE_SCHEMA, "candidate_id": candidate_id, "origin": origin, "generator": generator,
        "declaration": record["declaration"], "slot_id": record["slot_id"], "text_form": record["text_form"],
        "version": version, "source": dict(record["source"]), "statement_withheld": False,
        "premises": _statement(record), "conclusion": record["conclusion"]["text"],
        "let_bindings": [dict(b) for b in record["let_bindings"]], "relation": record["relation"],
        "variant": None, "receipts": _receipt_ids(record, recheck),
    }
    return validate_candidate(seal(body, "candidate_sha256"))


def _derive(base: dict[str, Any], candidate_id: str, **changes: Any) -> dict[str, Any]:
    body = {k: v for k, v in validate_candidate(base).items() if k != "candidate_sha256"} | {"candidate_id": candidate_id} | changes
    if not body["statement_withheld"]:
        body["premises"] = [{"index": i, "name": p["name"], "text": p["text"]} for i, p in enumerate(body["premises"])]
    return validate_candidate(seal(body, "candidate_sha256"))


def relabel(base: dict[str, Any], candidate_id: str) -> dict[str, Any]:
    """同一条候选换一个编号（同一陈述配不同的补证场景时使用）。"""
    return _derive(base, candidate_id)


def _find(base: dict[str, Any], name: str) -> dict[str, Any]:
    hit = [p for p in base["premises"] if p["name"] == name]
    if len(hit) != 1:
        raise ContractError(f"candidate {base['candidate_id']} has no premise named {name!r}")
    return hit[0]


def omit_premise(base: dict[str, Any], name: str, candidate_id: str) -> dict[str, Any]:
    """对照：结论不变，候选陈述里删去一条前提。"""
    _find(base, name)
    rest = [p for p in base["premises"] if p["name"] != name]
    return _derive(base, candidate_id, premises=rest, variant={"operator": "omit_premise", "premise": name})


def first_premises_only(base: dict[str, Any], count: int, candidate_id: str) -> dict[str, Any]:
    """回归对照：模拟“只取前 `count` 个前提”的缺陷，且不声明任何变体。正式计分必须点名缺了哪条。"""
    if not 0 < count < len(base["premises"]):
        raise ContractError("count must drop at least one premise and keep at least one")
    return _derive(base, candidate_id, premises=base["premises"][:count])


def converse(base: dict[str, Any], name: str, candidate_id: str) -> dict[str, Any]:
    """对照：把前提 `name` 与结论对调，其余前提保留（与 `Evidence.lean` 的 `controlGoal` 同一做法）。

    变体编号 `converse:<声明>:<前提名>` 与 #49 负对照的编号一致，证书按这个编号对应，不比较文本。
    """
    swapped = _find(base, name)
    rest = [p for p in base["premises"] if p["name"] != name]
    rest.append({"index": len(rest), "name": "h_converse", "text": base["conclusion"]})
    return _derive(
        base, candidate_id, premises=rest, conclusion=swapped["text"], relation="unknown",
        variant={"operator": "converse", "premise": name, "variant_id": f"converse:{base['declaration']}:{name}"},
    )


def with_slot(base: dict[str, Any], slot_id: str, candidate_id: str) -> dict[str, Any]:
    """对照：陈述不变，候选自称来自另一个槽位。"""
    return _derive(base, candidate_id, slot_id=slot_id, variant={"operator": "slot_override", "from": base["slot_id"]})


def split_top_level_iff(text: str) -> tuple[str, str]:
    """把 `L ↔ R` 在最外层拆成两边。只接受恰好一个顶层 `↔`，否则报错，不猜。"""
    depth, cuts = 0, []
    for i, ch in enumerate(text):
        if ch in "([{⟨":
            depth += 1
        elif ch in ")]}⟩":
            depth -= 1
        elif ch == "↔" and depth == 0:
            cuts.append(i)
    if depth != 0 or len(cuts) != 1:
        raise ContractError(f"not a single top-level iff: {text!r}")
    left, right = text[: cuts[0]].strip(), text[cuts[0] + 1 :].strip()
    if not left or not right:
        raise ContractError(f"empty side in iff: {text!r}")
    return left, right


def iff_direction(base: dict[str, Any], direction: str, candidate_id: str) -> dict[str, Any]:
    """把 iff 声明按一个方向读成蕴含：`iff_mp` 为 `L ⇒ R`，`iff_mpr` 为 `R ⇒ L`。

    新增前提的名字取 `relation_evidence` 轨迹里的路径名（`iff_lhs` / `iff_rhs`），以便按名对齐。
    """
    if direction not in ("iff_mp", "iff_mpr"):
        raise ContractError(f"unknown iff direction {direction!r}")
    left, right = split_top_level_iff(base["conclusion"])
    name, premise, conclusion = ("iff_lhs", left, right) if direction == "iff_mp" else ("iff_rhs", right, left)
    premises = list(base["premises"]) + [{"index": len(base["premises"]), "name": name, "text": premise}]
    return _derive(base, candidate_id, premises=premises, conclusion=conclusion,
                   variant={"operator": "iff_direction", "direction": direction})


def as_applied_in_trace(base: dict[str, Any], item: dict[str, Any], candidate_id: str) -> dict[str, Any]:
    """按内核轨迹记录的样子重写候选：前提取轨迹里顶层各条的类型，结论取轨迹的结论。

    只用于诊断「按核验器实际匹配到的形态去比，会得到什么」，不代表候选自己的陈述。
    """
    if item["verdict"] != "supported" or not item.get("conclusion"):
        raise ContractError("the trace form needs a supported evidence item with a conclusion")
    top = [p for p in item["premises"] if p["premise"].count("/") == 1]
    premises = [{"index": i, "name": p["premise"][1:], "text": p["type"]} for i, p in enumerate(top)]
    return _derive(base, candidate_id, premises=premises, conclusion=item["conclusion"],
                   variant={"operator": "as_applied_in_trace", "query_id": item["id"]})


def free_statement(
    *, candidate_id: str, origin: str, generator: str, slot: dict[str, Any], text_form: str,
    premises: list[tuple[str, str]], conclusion: str, relation: str = "unknown",
) -> dict[str, Any]:
    """没有对应声明的自由陈述候选（例如生成器给出的桥接引理）。没有来源，也就没有固定源回执。"""
    body = {
        "schema": CANDIDATE_SCHEMA, "candidate_id": candidate_id, "origin": origin, "generator": generator,
        "declaration": None, "slot_id": slot["slot_id"], "text_form": text_form,
        "version": {k: slot[k] for k in ("lean_toolchain", "lean_version", "lean_githash", "mathlib_loaded")}
        | {"record_origin": None},
        "source": None, "statement_withheld": False,
        "premises": [{"index": i, "name": n, "text": t} for i, (n, t) in enumerate(premises)],
        "conclusion": conclusion, "let_bindings": [], "relation": relation, "variant": None,
        "receipts": {"semantic_record_sha256": None, "source_recheck_sha256": None},
    }
    return validate_candidate(seal(body, "candidate_sha256"))


def withheld_statement(*, candidate_id: str, origin: str, generator: str, slot: dict[str, Any], declaration: str) -> dict[str, Any]:
    """候选只给出了被遮蔽声明的名字，没有给出陈述。"""
    body = {
        "schema": CANDIDATE_SCHEMA, "candidate_id": candidate_id, "origin": origin, "generator": generator,
        "declaration": declaration, "slot_id": slot["slot_id"], "text_form": "kernel_pp",
        "version": {k: slot[k] for k in ("lean_toolchain", "lean_version", "lean_githash", "mathlib_loaded")}
        | {"record_origin": None},
        "source": None, "statement_withheld": True, "premises": None, "conclusion": None, "let_bindings": [],
        "relation": "unknown", "variant": None,
        "receipts": {"semantic_record_sha256": None, "source_recheck_sha256": None},
    }
    return validate_candidate(seal(body, "candidate_sha256"))
