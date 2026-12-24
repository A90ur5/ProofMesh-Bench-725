"""第 3 跳：候选记录与保管方的隐藏记录。

候选记录 `pm725.multi-premise.candidate/v1` 携带声明、槽位、版本、来源、**完整有序**的前提列表、
结论、let 绑定与回执摘要。变体（删前提、倒置、换槽、按 iff 方向拆分等）都由这里的函数显式生成，
并在 `variant` 字段写明做了什么；没有任何函数会默默丢掉前提。

文件末尾另有一种记录 `pm725.multi-premise.trajectory-audit/v1`：产生某条候选的搜索轨迹的防泄漏审计结果，
按候选摘要钉在那条候选上，由评测程序交给评分入口（`score_candidate(..., trajectory_audit=…)`）。审计本身不在本包里做。
"""

from __future__ import annotations

import re
from typing import Any

from research.amplifier.ir import normalize_statement_strict

from .common import (
    CANDIDATE_SCHEMA, HIDDEN_SCHEMA, SHA256, SOURCE_RECORD_SCHEMA, TEXT_FORMS, TRAJECTORY_AUDIT_SCHEMA, ContractError,
    HopError, digest, exact_keys, non_empty_str, seal, sealed,
)

ORIGINS = ("calibration_control", "planted", "autonomous_search")
RELATIONS = ("explicit_implication", "equivalence", "unknown")
TOOLCHAIN_KEYS = ("lean_toolchain", "lean_version", "lean_githash", "mathlib_loaded")
_RECORD_VERSION_KEYS = ("semantic_index_schema", "semantic_extractor", "atlas_generator", "atlas_schema_version",
                        "atlas_entries_sha256")
# 变体标签的词表与各自的字段。标签只会让候选更难晋升：只有 `variant is None` 的候选可能被接受。
VARIANT_KEYS = {
    "omit_premise": {"operator", "premise"},
    "converse": {"operator", "premise", "variant_id"},
    "slot_override": {"operator", "from"},
    "as_applied_in_trace": {"operator", "query_id"},
    "iff_direction": {"operator", "direction"},
}
_SOURCE_KEYS = {"rel_path", "line_no", "file_sha256", "module", "atlas_entry_id"}
_IDENT = re.compile(r"[A-Za-z_][\w']*")
# 能按记号核对的前提名：一个不带点的普通标识符（字母或下划线开头，后接字母、数字、下划线、撇号；`\w` 含 Unicode 字母与下标数字）。
_PLAIN_NAME = re.compile(r"[^\W\d][\w']*")
# 自由陈述与隐藏记录的三种绑定方式，见 `free_statement_binding`。前两个也是逐跳记录里 `aligned_by` 的取值。
BINDING_BY_TEXT, BINDING_BY_NAME, BINDING_NONE = "normalized_premise_text", "premise_name", "not_aligned"
_SPACE = re.compile(r"\s+")
_CANDIDATE_KEYS = {
    "schema", "candidate_id", "origin", "generator", "declaration", "slot_id", "text_form", "version", "source",
    "statement_withheld", "premises", "conclusion", "let_bindings", "relation", "variant", "receipts", "candidate_sha256",
}
_HIDDEN_KEYS = {
    "schema", "hidden_id", "declaration", "goal", "slot_id", "text_form", "premises", "conclusion", "let_bindings",
    "relation", "receipts", "hidden_sha256",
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


def inline_lets(text: str, let_bindings: list[dict[str, str]]) -> str:
    """把 let 绑定名整词替换为 `(取值)`，后声明的先替换，再压缩空白。结果不再依赖记录外的任何绑定。"""
    for b in reversed(let_bindings):
        text = re.sub(r"(?<![\w.'])" + re.escape(b["name"]) + r"(?![\w'])", lambda _m, v=b["value_text"]: f"({v})", text)
    return _SPACE.sub(" ", text).strip()


def self_contained(doc: dict[str, Any]) -> dict[str, Any]:
    """交给正式判据的自足陈述：完整有序的前提与结论，let 绑定全部代入。

    #58 的静态结论文本单独看含有未绑定的 `t1/t2/t3`；只比较这段文本，换掉或删掉 let 绑定的另一条陈述
    也会“逐字相同”。所以隐藏记录与候选都先代入各自的 let 绑定再比较。
    """
    lets = doc["let_bindings"]
    return {"premises": [inline_lets(p["text"], lets) for p in doc["premises"]],
            "conclusion": inline_lets(doc["conclusion"], lets)}


def statement_sha256(doc: dict[str, Any]) -> str:
    """陈述摘要：文本形态、有序的（前提名，代入 let 后按正式判据的严格归一化取键）、结论。

    用来把候选、隐藏记录与固定源复核回执绑在同一条陈述上；判等口径与 `check_full_reconstruction` 相同。
    """
    flat = self_contained(doc)
    return digest({
        "text_form": doc["text_form"],
        "premises": [{"name": p["name"], "key": normalize_statement_strict(t)} for p, t in zip(doc["premises"], flat["premises"])],
        "conclusion": normalize_statement_strict(flat["conclusion"]),
    })


def unnamed_statement_sha256(doc: dict[str, Any]) -> str:
    """不看前提名、也不看前提顺序的陈述摘要：文本形态、前提键的多重集（代入 let 后严格归一化）、结论。

    只用于没有声明的自由陈述，并且只在两边的文本都不引用任何前提名时才说明问题（`free_statement_binding` 判断这一点；
    不要绕过它直接比较这个摘要）。陈述里没有哪一处写到前提名时，前提名（binder 名）没有逻辑含义，自由陈述也没有哪份源码
    可以给它定名，所以它与隐藏记录是不是同一条陈述按这个摘要判断。一旦某条前提或结论的文本写到了前提名
    （依赖型假设，如 `h3 : P h1`，或结论 `Q h1`），把名字在前提之间对调就得到另一条陈述，而这个摘要不变。
    带声明的候选仍按 `statement_sha256` 与回执逐项绑定。
    口径与 `check_full_reconstruction` 相同：前提按集合比较。文本相同的两条前提在这里不合并（多重集），
    那种情形评分入口另按 `premise_text_collision` 记未知。
    """
    flat = self_contained(doc)
    return digest({
        "text_form": doc["text_form"],
        "premises": sorted(normalize_statement_strict(t) for t in flat["premises"]),
        "conclusion": normalize_statement_strict(flat["conclusion"]),
    })


def mentions_identifier(text: str, name: str) -> bool:
    """`name` 是否作为一个完整的标识符记号出现在 `text` 里。宁可多报：多报的代价只是一个 `unknown`。

    Lean 的标识符可以带点、撇号、下划线与 Unicode 字母，所以边界这样取：

    - 前面紧挨着字母、数字、下划线、撇号或点的不算：`h10` 里没有 `h1`，`foo.h1` 是 `foo` 的字段或别的命名空间里的名字；
    - 后面紧挨着字母、数字、下划线或撇号的不算：`h10`、`h1'`、`h₁₀` 都是别的标识符；
    - 后面是点的算：`h1.symm`、`h1.1` 是对 `h1` 取字段，引用的就是 `h1`；
    - `«h1»` 与 `h1` 是同一个标识符，比较前把两边的 `«»` 去掉；
    - `h1!`、`h1?` 在 Lean 里是别的标识符，这里仍算引用（多报）。
    """
    plain = name.replace("«", "").replace("»", "")
    if not plain:
        return True
    return re.search(r"(?<![\w.'])" + re.escape(plain) + r"(?![\w'])", text.replace("«", "").replace("»", "")) is not None


def referenced_premise_names(*docs: dict[str, Any]) -> list[str]:
    """这几条陈述（隐藏记录、候选）的前提名里，有哪些在其中任何一条的前提或结论文本里被引用了。返回排序后的名字。

    文本取 let 绑定代入之前与之后两种写法，各条陈述的名字与各条陈述的文本交叉比较：候选的前提名出现在隐藏记录的
    文本里（例如拿陈述里的自由变量名当前提名，在 Lean 里会遮住那个变量），同样算被引用。
    不是普通标识符的前提名（带点、空白、`!`、`✝` 等）没法可靠地按记号核对，一律算被引用。
    """
    names = sorted({p["name"] for doc in docs for p in doc["premises"]})
    texts: list[str] = []
    for doc in docs:
        flat = self_contained(doc)
        texts += [p["text"] for p in doc["premises"]] + [doc["conclusion"]] + flat["premises"] + [flat["conclusion"]]
    return [n for n in names
            if not _PLAIN_NAME.fullmatch(n.replace("«", "").replace("»", "")) or any(mentions_identifier(t, n) for t in texts)]


def free_statement_binding(hidden: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    """没有声明的自由陈述与隐藏记录按什么绑定。回执绑定与轨迹对齐都只认这里的结论，免得两处口径不同。

    - `normalized_premise_text`：两边的文本都不引用任何前提名。此时前提名没有逻辑含义，按不看前提名与顺序的摘要
      `unnamed_statement_sha256` 比较，轨迹按前提文本对齐。`same_statement` 是这个摘要相同与否。
    - `premise_name`：有前提名被引用，而候选的（前提名，归一化文本）与隐藏记录逐对相同、带名字的摘要
      `statement_sha256` 也相同（含顺序）。这时它与带声明的候选一样按名字绑定、按名字对齐。
    - `not_aligned`：有前提名被引用，而名字对不上。按文本比较在这里不成立（名字对调后文本不变、所指已变），
      按名字又对不上：不下结论，评分入口记 `unknown`（`free_statement_references_premise_name`）。
    """
    referenced = referenced_premise_names(hidden, candidate)
    if not referenced:
        return {"mode": BINDING_BY_TEXT, "referenced_premise_names": [],
                "same_statement": unnamed_statement_sha256(candidate) == unnamed_statement_sha256(hidden)}

    def pairs(doc: dict[str, Any]) -> list[tuple[str, str]]:
        return sorted((p["name"], normalize_statement_strict(t)) for p, t in zip(doc["premises"], self_contained(doc)["premises"]))

    exact = pairs(candidate) == pairs(hidden) and statement_sha256(candidate) == statement_sha256(hidden)
    return {"mode": BINDING_BY_NAME if exact else BINDING_NONE, "referenced_premise_names": referenced, "same_statement": exact}


def version_for(toolchain: dict[str, Any], record_origin: str | None, record_version: dict[str, Any] | None) -> dict[str, Any]:
    """候选记录的版本字段：槽位工具链，加上记录自带的抽取器与图谱版本（没有的写 None）。"""
    version = {k: toolchain[k] for k in TOOLCHAIN_KEYS} | {"record_origin": record_origin}
    if record_version is not None:
        version |= {k: record_version.get(k) for k in _RECORD_VERSION_KEYS}
    return version


def _premises(items: Any, where: str) -> list[dict[str, Any]]:
    if not isinstance(items, list):
        raise ContractError(f"{where} must be a list")
    for i, p in enumerate(items):
        exact_keys(p, f"{where}[{i}]", {"index", "name", "text"})
        if type(p["index"]) is not int or p["index"] != i:
            raise ContractError(f"{where}[{i}].index must be an integer equal to its position")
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


def _let_bindings(value: Any, where: str) -> list[dict[str, str]]:
    if not isinstance(value, list):
        raise ContractError(f"{where} must be a list")
    for i, b in enumerate(value):
        exact_keys(b, f"{where}[{i}]", {"name", "value_text"})
        if not isinstance(b["name"], str) or not _IDENT.fullmatch(b["name"]):
            raise ContractError(f"{where}[{i}].name must be an identifier")
        non_empty_str(b["value_text"], f"{where}[{i}].value_text")
    names = [b["name"] for b in value]
    if len(set(names)) != len(names):
        raise ContractError(f"{where}: duplicate let names {names}")
    return value


def _relation(value: Any, where: str) -> str:
    if value not in RELATIONS:
        raise ContractError(f"{where} must be one of {RELATIONS}")
    return value


def _version(value: Any, where: str) -> dict[str, Any]:
    exact_keys(value, where, set(TOOLCHAIN_KEYS) | {"record_origin"}, set(_RECORD_VERSION_KEYS))
    for k in ("lean_toolchain", "lean_version", "lean_githash"):
        non_empty_str(value[k], f"{where}.{k}")
    if not isinstance(value["mathlib_loaded"], bool):
        raise ContractError(f"{where}.mathlib_loaded must be a boolean")
    for k in ("record_origin", *_RECORD_VERSION_KEYS):
        v = value.get(k)
        if v is not None and (isinstance(v, bool) or not isinstance(v, (str, int))):
            raise ContractError(f"{where}.{k} must be null, a string or an integer")
    return value


def _source(value: Any, where: str) -> dict[str, Any] | None:
    if value is None:
        return None
    exact_keys(value, where, _SOURCE_KEYS, {"path_base"})
    for k in ("rel_path", "module"):
        non_empty_str(value[k], f"{where}.{k}")
    if type(value["line_no"]) is not int or value["line_no"] < 1:
        raise ContractError(f"{where}.line_no must be a positive integer")
    if not isinstance(value["file_sha256"], str) or not SHA256.fullmatch(value["file_sha256"]):
        raise ContractError(f"{where}.file_sha256 must be a lowercase SHA-256")
    if value["atlas_entry_id"] is not None:
        non_empty_str(value["atlas_entry_id"], f"{where}.atlas_entry_id")
    if value.get("path_base", "repo") != "repo":
        raise ContractError(f"{where}.path_base must be 'repo' when present")
    return value


def _variant(value: Any, where: str) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict) or value.get("operator") not in VARIANT_KEYS:
        raise ContractError(f"{where} must be null or carry an operator from {sorted(VARIANT_KEYS)}")
    exact_keys(value, where, VARIANT_KEYS[value["operator"]])
    for k, v in value.items():
        non_empty_str(v, f"{where}.{k}")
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
    _let_bindings(c["let_bindings"], "candidate.let_bindings")
    _relation(c["relation"], "candidate.relation")
    _version(c["version"], "candidate.version")
    _source(c["source"], "candidate.source")
    _variant(c["variant"], "candidate.variant")
    if c["declaration"] is None and (c["source"] is not None or any(v is not None for v in c["receipts"].values())):
        raise ContractError("candidate: a statement without a declaration cannot carry a source or receipts")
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
    _let_bindings(h["let_bindings"], "hidden.let_bindings")
    _relation(h["relation"], "hidden.relation")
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
    """保管方一侧的隐藏引理记录。只含计分需要的陈述、let 绑定、关系标签与回执摘要，不含证明。

    `goal` 是这道遮蔽题的目标声明名。补证结果必须是针对这个目标的才会被采用；填 None 时任何补证都不采用。
    关系标签（V4 取值用）只从这里读，不读候选自报的那一个。
    """
    record = _record(record)
    body = {
        "schema": HIDDEN_SCHEMA, "hidden_id": hidden_id, "declaration": record["declaration"], "goal": goal,
        "slot_id": record["slot_id"], "text_form": record["text_form"], "premises": _statement(record),
        "conclusion": record["conclusion"]["text"], "let_bindings": [dict(b) for b in record["let_bindings"]],
        "relation": record["relation"], "receipts": _receipt_ids(record, recheck),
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
    version = version_for(slot, record["origin"], record["version"])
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
        raise ContractError(f"{base.get('candidate_id') or base.get('hidden_id')} has no premise named {name!r}")
    return hit[0]


def converse_statement(doc: dict[str, Any], name: str) -> tuple[list[dict[str, Any]], str]:
    """把前提 `name` 与结论对调后的（前提列表，结论）。`doc` 可以是候选，也可以是隐藏记录。

    生成倒置候选与评分入口核对倒置标签用的是这同一个函数，所以标签与陈述对不上会被发现。
    """
    swapped = _find(doc, name)
    rest = [{"name": p["name"], "text": p["text"]} for p in doc["premises"] if p["name"] != name]
    rest.append({"name": "h_converse", "text": doc["conclusion"]})
    return [{"index": i, **p} for i, p in enumerate(rest)], swapped["text"]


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

    变体编号 `converse:<声明>:<前提名>` 与 #49 负对照的编号一致。证书按（声明，前提名）对应；
    评分入口另由隐藏记录重算这条倒置陈述，核对候选的陈述确实是标签所说的那一条。
    """
    premises, conclusion = converse_statement(base, name)
    return _derive(
        base, candidate_id, premises=premises, conclusion=conclusion, relation="unknown",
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
        "version": version_for(slot, None, None),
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
        "version": version_for(slot, None, None),
        "source": None, "statement_withheld": True, "premises": None, "conclusion": None, "let_bindings": [],
        "relation": "unknown", "variant": None,
        "receipts": {"semantic_record_sha256": None, "source_recheck_sha256": None},
    }
    return validate_candidate(seal(body, "candidate_sha256"))


# ---------------------------------------------------------------------------
# 产生候选的搜索轨迹的防泄漏审计记录
# ---------------------------------------------------------------------------

_AUDIT_KEYS = {"schema", "candidate_sha256", "auditor", "valid", "findings", "trajectory_sha256", "audit_sha256"}


def trajectory_audit_record(candidate: dict[str, Any], *, auditor: str, valid: bool, findings: dict[str, list[str]],
                            trajectory: Any) -> dict[str, Any]:
    """把一次防泄漏审计的结果钉在一条候选上，交给评分入口的 `trajectory_audit`。

    审计本身不在本包里做：`auditor` 写明是谁做的（例如 `research.amplifier.replay_bench.audit_reasoning_trajectory`），
    `valid` 与 `findings` 原样取自它的输出，`trajectory` 是它读过的那部分轨迹（只记摘要）。
    记录按 `candidate_sha256` 绑定：换一条候选（哪怕只换编号）这份审计就不再适用。
    它由构造候选的评测程序填写，与补证、回执一样是保管方一侧的受信输入。
    """
    body = {
        "schema": TRAJECTORY_AUDIT_SCHEMA, "candidate_sha256": validate_candidate(candidate)["candidate_sha256"],
        "auditor": auditor, "valid": valid, "findings": {k: list(v) for k, v in sorted(findings.items())},
        "trajectory_sha256": digest(trajectory),
    }
    return validate_trajectory_audit(seal(body, "audit_sha256"))


def validate_trajectory_audit(audit: Any) -> dict[str, Any]:
    """审计记录的形状检查。`valid` 为真却还列着发现项的记录自相矛盾，按契约错误拒收。"""
    exact_keys(audit, "trajectory audit", _AUDIT_KEYS)
    if audit["schema"] != TRAJECTORY_AUDIT_SCHEMA or not sealed(audit, "audit_sha256"):
        raise ContractError("trajectory audit: schema or self-digest mismatch")
    non_empty_str(audit["auditor"], "trajectory audit.auditor")
    for key in ("candidate_sha256", "trajectory_sha256"):
        if not isinstance(audit[key], str) or not SHA256.fullmatch(audit[key]):
            raise ContractError(f"trajectory audit.{key} must be a lowercase SHA-256")
    if not isinstance(audit["valid"], bool):
        raise ContractError("trajectory audit.valid must be a boolean")
    findings = audit["findings"]
    if not isinstance(findings, dict) or not all(
            isinstance(v, list) and all(isinstance(x, str) and x for x in v) for v in findings.values()):
        raise ContractError("trajectory audit.findings must map each finding kind to a list of non-empty strings")
    if audit["valid"] and any(findings.values()):
        raise ContractError("trajectory audit: valid is true but findings are listed")
    return audit
