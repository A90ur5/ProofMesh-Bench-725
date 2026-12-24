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
# Lean 4 的标识符字符，取自槽位工具链（v4.36.0）的 `Lean.isLetterLike` 与 `Lean.isSubScriptAlnum`，按码位区间逐个照抄。
# 不用 Python 的 `\w`：它把 `ᶜ`、`ᵀ`、`ᵒᵖ`、`²`、`λ`、`Π`、`Σ` 也算成字母数字，而 Lean 不把它们当标识符字符
# （`h1ᶜ` 是对 `h1` 取补，`λh1` 里的 `h1` 是单独的记号），按 `\w` 取边界会把这些写法漏掉。
LEAN_LETTER_LIKE = ((0xC0, 0xD6), (0xD8, 0xF6), (0xF8, 0x17F), (0x391, 0x39F), (0x3A1, 0x3A2), (0x3A4, 0x3A9),
                    (0x3B1, 0x3BA), (0x3BC, 0x3FB), (0x1F00, 0x1FFE), (0x2100, 0x214F), (0x1D49C, 0x1D59F))
LEAN_SUBSCRIPT_ALNUM = ((0x1D62, 0x1D6A), (0x2080, 0x2089), (0x2090, 0x209C), (0x2C7C, 0x2C7C))
_ASCII_ALPHA, _ASCII_DIGIT, _UNDERSCORE = ((0x41, 0x5A), (0x61, 0x7A)), ((0x30, 0x39),), ((0x5F, 0x5F),)
# `Lean.isIdFirst` 与 `Lean.isIdRest` 的全部码位区间（后者含撇号、`!`、`?`），排好序，供与工具链对照。
LEAN_ID_FIRST = tuple(sorted(_ASCII_ALPHA + _UNDERSCORE + LEAN_LETTER_LIKE))
LEAN_ID_REST = tuple(sorted(LEAN_ID_FIRST + _ASCII_DIGIT + LEAN_SUBSCRIPT_ALNUM + ((0x21, 0x21), (0x27, 0x27), (0x3F, 0x3F))))


def _char_class(ranges: tuple[tuple[int, int], ...]) -> str:
    return "".join(f"\\U{a:08x}" if a == b else f"\\U{a:08x}-\\U{b:08x}" for a, b in ranges)


# 取记号边界用的字符集：`isIdRest` 去掉 `!` 与 `?`。`h1!`、`h1?` 在 Lean 里是别的标识符，这里故意仍算写到 `h1`（多报）。
_ID_FIRST = _char_class(LEAN_ID_FIRST)
_ID_REST = _char_class(tuple(r for r in LEAN_ID_REST if r not in ((0x21, 0x21), (0x3F, 0x3F))))
# 能按记号核对的前提名：一个不带点的普通标识符（`isIdFirst` 开头，后接上面的字符集）。
_PLAIN_NAME = re.compile(f"[{_ID_FIRST}][{_ID_REST}]*")
# 前面紧挨着标识符字符的不算；前面是点、而点又紧跟在标识符字符之后的（`foo.h1`）也不算。后面紧挨着标识符字符的不算。
_TOKEN_BEFORE, _TOKEN_AFTER = f"(?<![{_ID_REST}])(?<![{_ID_REST}]\\.)", f"(?![{_ID_REST}])"
# 文本里表示「这里有一项没有写出来」的记号，见 `omitted_term_markers`。
_WORD_BEFORE, _WORD_AFTER = f"(?<![{_ID_REST}!?.])", f"(?![{_ID_REST}!?])"
_OMITTED_TERM = (
    ("⋯", re.compile("⋯")),  # Lean 的打印器省掉的项：证明项（pp.proofs 缺省为假）、过深的项、超出步数的项
    ("…", re.compile("…")),
    ("..", re.compile(r"\.\.")),  # 也盖住 `...`
    ("_", re.compile(_WORD_BEFORE + "_" + _WORD_AFTER)),  # 待填的洞
    ("?", re.compile(f"(?<![{_ID_REST}!?])\\?(?=[{_ID_FIRST}])")),  # 元变量、具名的洞：`?m.5`、`?_`、`?a`
    ("by", re.compile(_WORD_BEFORE + "by" + _WORD_AFTER)),  # 策略块：`by assumption`、`by simp [*]`
    ("sorry", re.compile(_WORD_BEFORE + "sorry" + _WORD_AFTER)),
    ("‹›", re.compile("[‹›]")),  # `‹A›`：按类型在上下文里找一条假设
)
# 自由陈述与隐藏记录的三种绑定方式，见 `free_statement_binding`。前两个也是逐跳记录里 `aligned_by` 的取值。
BINDING_BY_TEXT, BINDING_BY_NAME, BINDING_NONE = "normalized_premise_text", "premise_name", "not_aligned"
# 绑定不了（`not_aligned`）时是哪一条规则拦下的，见 `free_statement_binding` 的 `blocked_by`。
BLOCKED_BY_LET, BLOCKED_BY_OMITTED_TERM, BLOCKED_BY_NAME = "let_binding", "omitted_term", "premise_name_reference"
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


def _whole_word(name: str) -> str:
    """`inline_lets` 认出绑定名的整词边界（Python 的 `\\w`）。与 Lean 的记号边界不完全一致，见 `let_binding_conflicts`。"""
    return r"(?<![\w.'])" + re.escape(name) + r"(?![\w'])"


def inline_lets(text: str, let_bindings: list[dict[str, str]]) -> str:
    """把 let 绑定名整词替换为 `(取值)`，后声明的先替换，再压缩空白。结果不再依赖记录外的任何绑定。"""
    for b in reversed(let_bindings):
        text = re.sub(_whole_word(b["name"]), lambda _m, v=b["value_text"]: f"({v})", text)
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

    只用于没有声明的自由陈述，并且只在两边的文本都不引用任何前提名、没有省掉的项、let 绑定也不碰前提时才说明问题
    （`free_statement_binding` 判断这几点；不要绕过它直接比较这个摘要）。陈述里没有哪一处写到前提名时，前提名（binder 名）
    没有逻辑含义，自由陈述也没有哪份源码可以给它定名，所以它与隐藏记录是不是同一条陈述按这个摘要判断。一旦某条前提或结论的
    文本写到了前提名（依赖型假设，如 `h3 : P h1`，或结论 `Q h1`），把名字在前提之间对调就得到另一条陈述，而这个摘要不变。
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


def _unquoted(text: str) -> str:
    return text.replace("«", "").replace("»", "")


def mentions_identifier(text: str, name: str) -> bool:
    """`name` 是否作为一个完整的标识符记号出现在 `text` 里。

    哪些字符算标识符字符，照抄 Lean 4（`LEAN_ID_REST`），不用 Python 的 `\\w`。边界这样取：

    - 前面紧挨着标识符字符的不算：`h10`、`xh1`、`αh1` 里没有 `h1`；
    - 前面是点、而点紧跟在标识符字符之后的不算：`foo.h1` 是 `foo` 的字段或别的命名空间里的名字。
      点前面不是标识符字符的仍算（`(f x).h1`、`.h1`、`a...h1`）：那里说不准，多报；
    - 后面紧挨着标识符字符的不算：`h10`、`h1'`、`h₁₀` 都是别的标识符；
    - 后面是点的算：`h1.symm`、`h1.1` 是对 `h1` 取字段，引用的就是 `h1`；
    - 后面是 Lean 不当作标识符字符的记号的算：`h1ᶜ`、`h1ᵀ`、`h1²`、`h1⁻¹`、`λh1`；
    - `«h1»` 与 `h1` 是同一个标识符，比较前把两边的 `«»` 去掉；
    - `h1!`、`h1?` 在 Lean 里是别的标识符，这里仍算引用（多报）。

    只看得见写出来的记号。文本里省掉的项（`⋯`、`_`、`by …`）可以指向某条前提而不写它的名字，
    那由 `omitted_term_markers` 另行处理；打印器不留任何记号的隐式参数与实例参数，这里和那里都看不见。
    """
    plain = _unquoted(name)
    if not plain:
        return True
    return re.search(_TOKEN_BEFORE + re.escape(plain) + _TOKEN_AFTER, _unquoted(text)) is not None


def _statement_texts(docs: tuple[dict[str, Any], ...]) -> list[str]:
    """这几条陈述的全部前提文本与结论文本，let 绑定代入之前与之后两种写法都要。"""
    texts: list[str] = []
    for doc in docs:
        flat = self_contained(doc)
        texts += [p["text"] for p in doc["premises"]] + [doc["conclusion"]] + flat["premises"] + [flat["conclusion"]]
    return texts


def referenced_premise_names(*docs: dict[str, Any]) -> list[str]:
    """这几条陈述（隐藏记录、候选）的前提名里，有哪些在其中任何一条的前提或结论文本里被引用了。返回排序后的名字。

    文本取 let 绑定代入之前与之后两种写法，各条陈述的名字与各条陈述的文本交叉比较：候选的前提名出现在隐藏记录的
    文本里（例如拿陈述里的自由变量名当前提名，在 Lean 里会遮住那个变量），同样算被引用。
    不是普通标识符的前提名（带点、空白、`!`、`✝`、上标等）没法可靠地按记号核对，一律算被引用。
    """
    names = sorted({p["name"] for doc in docs for p in doc["premises"]})
    texts = _statement_texts(docs)
    return [n for n in names if not _PLAIN_NAME.fullmatch(_unquoted(n)) or any(mentions_identifier(t, n) for t in texts)]


def omitted_term_markers(*docs: dict[str, Any]) -> list[str]:
    """这几条陈述的前提或结论文本里，有哪些表示「这里有一项没有写出来」的记号。返回 `_OMITTED_TERM` 里的记号名。

    没写出来的那一项可以指向某条前提而不出现它的名字，按记号查前提名（`mentions_identifier`）查不到：

    - `⋯`：Lean 的打印器省掉的项。内核文本（`kernel_pp`）用缺省选项打印，`pp.proofs` 为假，凡不是单个名字的证明项
      都印成 `⋯`：`h3 : P h1.symm` 印出来是 `h3 : P ⋯`。过深的项、超出步数的项也印成 `⋯`。`…`、`..`（含 `...`）同样当作省略；
    - `_`、`?m.5`、`?_`：待填的洞与元变量，由合一或上下文填上；
    - `by …`、`‹A›`：策略块与按类型找假设，取到哪一条前提由上下文里前提的类型与顺序决定；
    - `sorry`：没有给出的项。

    有这些记号时，文本没有把陈述写全：文本与前提名都相同的两段文本也可以是两条不同的陈述（`P ⋯` 里省掉的可以是
    `h1.symm`，也可以是 `h2.symm`）。所以自由陈述遇到它们一律绑定不了，不退回按名字比较。
    只按记号判断，有意多报的有：`fun _ => 0` 里的 `_`、区间记法 `a...b`。
    """
    texts = _statement_texts(docs)
    return [label for label, pattern in _OMITTED_TERM if any(pattern.search(t) for t in texts)]


def let_binding_conflicts(hidden: dict[str, Any], candidate: dict[str, Any] | None = None) -> list[str]:
    """自由陈述与隐藏记录相比时，哪些 let 绑定会让按文本的比较不可靠。返回排序后的说明，格式为 `<情形>:<绑定名>`。

    let 绑定写在陈述的冒号之后，只管结论，管不到前提；而 `self_contained` 是整词文本替换，对前提文本也照样替换。
    候选的 let 绑定是候选自己交来的改写规则：前提 `h3 : P h1` 加上 `let h1 := h2`，代入后成了 `P (h2)`，
    与隐藏记录的 `h3 : P h2` 逐字相同，而它本来说的是 `P h1`。所以：

    - `candidate_let`：自由陈述带了 let 绑定（任何一条）。自由陈述应当把陈述写全，不带 let；
    - `hidden_let_named_like_a_premise`：隐藏记录的 let 绑定名与某个前提名（两边的都算）相同；
    - `hidden_let_in_premise_text`：隐藏记录的 let 绑定名出现在它自己的前提文本里（按 Lean 的记号边界），
      或代入确实改动了某条前提的文本；
    - `hidden_let_token_boundary_unclear`：隐藏记录的结论或 let 取值里，`inline_lets` 的整词边界（Python 的 `\\w`）认出的
      绑定名位置，与按 Lean 的记号边界认出的不一致。`tᶜ` 不会被替换，而 Lean 里它是对 `t` 取补；`t?` 会被替换，
      而 Lean 里它是另一个标识符；`«t»` 替换后引号还留着。两种边界一致时代入才没有疑义。

    `candidate` 为 None 时只查隐藏记录一侧的三种（用来扫描单条记录）。
    """
    docs = [hidden] if candidate is None else [hidden, candidate]
    found = [] if candidate is None else [f"candidate_let:{b['name']}" for b in candidate["let_bindings"]]
    names = {_unquoted(p["name"]) for doc in docs for p in doc["premises"]}
    scoped = [hidden["conclusion"]] + [b["value_text"] for b in hidden["let_bindings"]]
    for b in hidden["let_bindings"]:
        name = b["name"]
        if name in names:
            found.append(f"hidden_let_named_like_a_premise:{name}")
        if any(mentions_identifier(p["text"], name) or inline_lets(p["text"], [b]) != inline_lets(p["text"], [])
               for p in hidden["premises"]):
            found.append(f"hidden_let_in_premise_text:{name}")
        lean_token = f"(?<![{_ID_REST}!?.«])" + re.escape(name) + f"(?![{_ID_REST}!?»])"
        if any([m.span() for m in re.finditer(_whole_word(name), t)] != [m.span() for m in re.finditer(lean_token, t)] for t in scoped):
            found.append(f"hidden_let_token_boundary_unclear:{name}")
    return sorted(found)


def free_statement_binding(hidden: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    """没有声明的自由陈述与隐藏记录按什么绑定。回执绑定与轨迹对齐都只认这里的结论，免得两处口径不同。

    先看两种一律绑定不了的情形（`mode` 为 `not_aligned`，评分入口记 `unknown`）：

    - `blocked_by: let_binding`：let 绑定碰到前提（`let_binding_conflicts`），包括自由陈述自己带 let 绑定。
      原因码 `free_statement_let_binding_not_comparable`；
    - `blocked_by: omitted_term`：任何一边的文本里有没写出来的项（`omitted_term_markers`，如 `⋯`、`_`、`by …`）。
      文本没有把陈述写全，名字逐对相同也不说明是同一条。原因码 `free_statement_text_omits_a_term`。

    两者都没有时，按文本有没有写到前提名分三种：

    - `normalized_premise_text`：两边的文本都不引用任何前提名。此时前提名没有逻辑含义，按不看前提名与顺序的摘要
      `unnamed_statement_sha256` 比较，轨迹按前提文本对齐。`same_statement` 是这个摘要相同与否。
    - `premise_name`：有前提名被引用，而候选的（前提名，归一化文本）与隐藏记录逐对相同、带名字的摘要
      `statement_sha256` 也相同（含顺序）。这时它与带声明的候选一样按名字绑定、按名字对齐。
    - `not_aligned`，`blocked_by: premise_name_reference`：有前提名被引用，而名字对不上。按文本比较在这里不成立
      （名字对调后文本不变、所指已变），按名字又对不上：不下结论（`free_statement_references_premise_name`）。

    三份清单（`referenced_premise_names`、`omitted_term_markers`、`let_binding_conflicts`）每次都给全，不管是哪一条拦下的。
    """
    found = {"referenced_premise_names": referenced_premise_names(hidden, candidate),
             "omitted_term_markers": omitted_term_markers(hidden, candidate),
             "let_binding_conflicts": let_binding_conflicts(hidden, candidate)}
    if found["let_binding_conflicts"] or found["omitted_term_markers"]:
        blocked = BLOCKED_BY_LET if found["let_binding_conflicts"] else BLOCKED_BY_OMITTED_TERM
        return {"mode": BINDING_NONE, "same_statement": False, "blocked_by": blocked, **found}
    if not found["referenced_premise_names"]:
        same = unnamed_statement_sha256(candidate) == unnamed_statement_sha256(hidden)
        return {"mode": BINDING_BY_TEXT, "same_statement": same, "blocked_by": None, **found}

    def pairs(doc: dict[str, Any]) -> list[tuple[str, str]]:
        return sorted((p["name"], normalize_statement_strict(t)) for p, t in zip(doc["premises"], self_contained(doc)["premises"]))

    exact = pairs(candidate) == pairs(hidden) and statement_sha256(candidate) == statement_sha256(hidden)
    return {"mode": BINDING_BY_NAME if exact else BINDING_NONE, "same_statement": exact,
            "blocked_by": None if exact else BLOCKED_BY_NAME, **found}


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
    """没有对应声明的自由陈述候选（例如生成器给出的桥接引理）。没有来源，也就没有固定源回执。

    不带 let 绑定：陈述要写全。经别的途径交来、带着 let 绑定的自由陈述通得过形状检查，但评分入口不拿它与隐藏记录比较
    （`let_binding_conflicts`）。
    """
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
