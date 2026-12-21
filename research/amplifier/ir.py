"""#26 v2.1 两级 IR（Proposal IR / GoldbachRoute IR）、四态分流与 V4 反退化校验。

严格继承仓内安全标准：
- 禁 NaN/Infinity、禁重复键、禁符号链接、有界读取；
- GoldbachRoute IR 分离不可变 `claim`（含 `claim_sha256`）与独立 `verifier_receipt`；
- 四态 `arbiter_state` 允许“不确定”，`STRUCTURAL_LIMIT_EVIDENCED` 强制携带实证依据；
- `detect_trivial_bridge_reduction` 拦截典型的 `F => G` 空心桥接归约。
"""

from __future__ import annotations

import contextlib
import contextvars
import functools
import hashlib
import itertools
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
    try:
        parsed = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_nonstandard_constant,
        )
    except RecursionError as exc:
        # 深度嵌套 JSON 会让解析器栈溢出：统一按输入非法处理（复审 rev4 P3-3）。
        raise ValueError(f"JSON nesting too deep in {path}") from exc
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
V4_REASON_EQUIVALENCE_ONLY = "equivalence_only_reduction"
V4_REASON_STRENGTHENED_GOAL = "strengthened_goal_subgoal"
V4_REASON_STRUCTURAL_BUDGET = "structural_check_budget_exhausted"

# 图谱定理索引：由图谱节点生成并带摘要封装，V4 复核与 GoldbachRoute IR 只接受该形态。
THEOREM_INDEX_KIND = "pm725.theorem_index.v1"
THEOREM_RELATIONS = frozenset({"implication", "iff", "definitional_unfolding", "unspecified"})
# 只是把陈述换一种写法（iff 的一个方向 / 定义展开）的步骤不构成降难。
EQUIVALENCE_RELATIONS = frozenset({"iff", "definitional_unfolding"})
# 未标注关系的节点按 fail-closed 处理：可能是单向改名/定义展开，不能单独构成非平凡降难。
RELATION_UNSPECIFIED = "unspecified"
POSSIBLY_EQUIVALENT_RELATIONS = EQUIVALENCE_RELATIONS | {RELATION_UNSPECIFIED}
# 搜索（derive_closure）与验真（verify_derivation）共用：无前提定理不视为已证。
REQUIRE_NONEMPTY_PREMISES = True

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
# 机制描述的最小信息量：去掉空话词后至少要有这么多实义词（或等量 CJK 字符）。
_MECHANISM_FILLER_WORDS = frozenset(
    {
        "todo", "tbd", "direct", "directly", "trivial", "trivially", "obvious", "obviously", "clearly", "clear",
        "assume", "assumed", "same", "as", "goal", "follows", "follow", "see", "above", "below", "n", "a", "na",
        "here", "ok", "okay", "it", "is", "the", "this", "that", "by", "from", "of", "and", "then", "so", "thus",
        "hence", "we", "done", "qed", "easy", "standard", "routine", "immediate", "immediately", "just", "etc",
        "lemma", "theorem", "proof", "step", "steps", "argument", "apply", "applies", "use", "uses", "using",
    }
)
_MECHANISM_CJK_FILLERS = ("显然", "平凡", "直接", "易见", "易得", "同上", "见上", "如上", "略", "待定", "待补", "成立", "可得")
_MECHANISM_MIN_CONTENT = 3

# 统一 Unicode/ASCII 数学记号，再做结构化解析、逻辑化简与 de Bruijn 式 α-重命名。
_SYMBOL_ALIASES = (
    ("⟹", " => "),
    ("⇒", " => "),
    ("⊢", " => "),
    ("⟶", " -> "),
    ("→", " -> "),
    ("⟸", " <== "),
    ("⇐", " <== "),
    ("←", " <- "),
    ("⟷", " <-> "),
    ("⇔", " <-> "),
    ("↔", " <-> "),
    ("∀", " forall "),
    ("∃!", " exists! "),
    ("∃", " exists "),
    ("λ", " fun "),
    ("∧", " /\\ "),
    ("∨", " \\/ "),
    ("¬", " not "),
    ("⊤", " true "),
    ("⊥", " false "),
    ("≥", " >= "),
    ("≤", " <= "),
    ("≠", " != "),
    ("ℕ", " Nat "),
    ("ℤ", " Int "),
    ("ℚ", " Rat "),
    ("ℝ", " Real "),
    ("ℂ", " Complex "),
    ("∉", " ∉ "),
    ("∈", " ∈ "),
    ("↦", " => "),
)
_EQUIV_TOKEN_RE = re.compile(
    r"[A-Za-z_][A-Za-z0-9_.'!?]*|\d+|<->|<=>|<==|<-|=>|->|>=|<=|!=|/\\|\\/|:=|\S"
)
# 严格模式：标识符可含 Unicode 字母/下标（`lam₁` 是一个整体记号，不拆成 `lam` + `₁`）。
_STRICT_TOKEN_RE = re.compile(
    r"(?:[^\W\d]|[_])[\w.'!?₀-₉ᵢ-ᵥ]*|\d+|<->|<=>|<==|<-|=>|->|>=|<=|!=|/\\|\\/|:=|\S"
)
_QUANTIFIERS = frozenset({"forall", "exists", "exists!", "fun"})
_IMP_TOKENS = frozenset({"=>", "->", "implies"})
_REV_IMP_TOKENS = frozenset({"<-", "<=="})
_IFF_TOKENS = frozenset({"<->", "<=>", "iff"})
_AND_TOKENS = frozenset({"/\\", "and"})
_OR_TOKENS = frozenset({"\\/", "or"})
_NOT_TOKENS = frozenset({"not", "~", "!"})
_CMP_TOKENS = frozenset({"<", ">", "<=", ">=", "=", "!="})
_TERM_STOP = (
    _IMP_TOKENS | _REV_IMP_TOKENS | _IFF_TOKENS | _AND_TOKENS | _OR_TOKENS | _CMP_TOKENS
    | {",", ")", "]", "}", "then", "else"}
)
_LOGIC_WORDS = _QUANTIFIERS | _IMP_TOKENS | _IFF_TOKENS | _AND_TOKENS | _OR_TOKENS | _NOT_TOKENS | {
    "if", "then", "else", "true", "false",
}
# 严格模式（闭合判定/事实匹配）只把下列逻辑关键词做大小写统一（Lean 的 True/False 等），
# 其余标识符保持大小写敏感。
_STRICT_KEYWORDS = frozenset(
    {"forall", "exists", "exists!", "fun", "and", "or", "not", "iff", "implies", "if", "then", "else",
     "true", "false", "in"}
)
# 量词绑定谓词：`∀ x ∈ S, P`、`∀ n > 2, P`、`∃ x ≤ k, P`。
_BINDER_GUARD_TOKENS = frozenset({"∈", "∉", "in", "<", ">", "<=", ">=", "!="})
# 大型算子绑定：`∑ i in range n, f i`、`∏ p ∈ P, p`。
_BIGOP_TOKENS = frozenset({"∑", "∏"})
_MAX_PARSE_TOKENS = 4096
# 绑定变量的规范名使用输入中不可能出现的名字空间：`_clean_text` 会剔除全部控制字符（含 NUL），
# 因此任何自由变量（包括字面量 `_v0`）都不可能与 `\x00v0` 相撞，杜绝 α-捕获。
_BOUND_VAR_PREFIX = "\x00v"
_MAX_PARSE_DEPTH = 200


def _clean_text(text: str) -> str:
    """剔除零宽/控制/私用字符，把各类空白统一为普通空格。"""
    out: list[str] = []
    for ch in str(text):
        cat = unicodedata.category(ch)
        if ch in "\t\n\r\f\v" or cat in ("Zs", "Zl", "Zp"):
            out.append(" ")
        elif cat in ("Cf", "Cc", "Co", "Cs", "Cn"):
            continue
        else:
            out.append(ch)
    return "".join(out)


def split_string_literals(text: str) -> list[tuple[bool, str]] | None:
    """把文本切成 [(是否字符串字面量, 片段)]；字面量为 `"…"`（支持 `\\` 转义），内容原样保留。
    存在未闭合的引号时返回 `None`（调用方须回退为逐字比较）。"""
    parts: list[tuple[bool, str]] = []
    buf: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch != '"':
            buf.append(ch)
            i += 1
            continue
        j = i + 1
        while j < n and text[j] != '"':
            j += 2 if text[j] == "\\" else 1
        if j >= n:
            return None
        if buf:
            parts.append((False, "".join(buf)))
            buf = []
        parts.append((True, text[i : j + 1]))
        i = j + 1
    if buf:
        parts.append((False, "".join(buf)))
    return parts


def _equiv_tokens(text: str, strict: bool = False) -> list[str]:
    raw = str(text).strip()
    if '"' in raw:
        # 字符串字面量内容（含空白、大小写、转义）原样作为单个记号保留，只归一化字面量之外的部分；
        # 引号未闭合时整体回退为逐字比较。
        parts = split_string_literals(raw.rstrip(".;, ") if not raw.endswith('"') else raw)
        if parts is None:
            return ["quoted_raw:" + raw]
        toks: list[str] = []
        for is_lit, seg in parts:
            toks.extend([seg] if is_lit else _equiv_tokens_plain(seg, strict, trim=False))
        return toks
    return _equiv_tokens_plain(raw, strict)


def _equiv_tokens_plain(text: str, strict: bool, trim: bool = True) -> list[str]:
    s = _clean_text(text)
    for src, dst in _SYMBOL_ALIASES:
        s = s.replace(src, dst)
    if strict:
        # 严格模式：不做 NFKC（会把下标 ₁ 折成 1、ℓ 折成 l）、不做大小写折叠。
        s = s.strip()
        if trim:
            s = s.rstrip(".;, ")
        toks = _STRICT_TOKEN_RE.findall(s)
        return [t.lower() if t.lower() in _STRICT_KEYWORDS else t for t in toks]
    s = _clean_text(unicodedata.normalize("NFKC", s))
    s = s.lower().strip()
    if trim:
        s = s.rstrip(".;, ")
    return _EQUIV_TOKEN_RE.findall(s)


class _ParseError(ValueError):
    pass


# 规范 AST（全部为可哈希元组）：
#   ("term", items)  ("true",)  ("false",)  ("not", x)  ("and", xs)  ("or", xs)
#   ("imp", premises, conclusion)  ("iff", a, b)  ("cmp", op, lhs, rhs)  ("q", kind, binders, body)
def _render(node: Any) -> str:
    if isinstance(node, str):
        return node
    tag = node[0]
    if tag == "term":
        return " ".join(i if isinstance(i, str) else f"({_render(i)})" for i in node[1])
    if tag in ("true", "false"):
        return tag
    if tag == "not":
        return f"not({_render(node[1])})"
    if tag in ("and", "or"):
        return f"{tag}(" + ",".join(_render(x) for x in node[1]) + ")"
    if tag == "imp":
        return "imp([" + ";".join(_render(x) for x in node[1]) + "]," + _render(node[2]) + ")"
    if tag == "iff":
        return f"iff({_render(node[1])},{_render(node[2])})"
    if tag == "cmp":
        return f"{node[1]}({_render(node[2])},{_render(node[3])})"
    if tag == "q":
        binders = ";".join(f"{n}:{t}" for n, t in node[2])
        return f"{node[1]}[{binders}]({_render(node[3])})"
    if tag == "bigop":
        binders = ";".join(f"{n}:{t}" for n, t in node[2])
        return f"{node[1]}[{binders}|{_render(node[3])}]({_render(node[4])})"
    raise _ParseError(f"unknown node {tag!r}")


def _sorted_unique(xs: list[Any]) -> tuple[Any, ...]:
    seen: dict[str, Any] = {}
    for x in xs:
        seen.setdefault(_render(x), x)
    return tuple(seen[k] for k in sorted(seen))


def _mk_and(xs: list[Any]) -> Any:
    flat: list[Any] = []
    for x in xs:
        if x[0] == "and":
            flat.extend(x[1])
        elif x[0] == "false":
            return ("false",)
        elif x[0] != "true":
            flat.append(x)
    items = _sorted_unique(flat)
    if not items:
        return ("true",)
    return items[0] if len(items) == 1 else ("and", items)


def _mk_or(xs: list[Any]) -> Any:
    flat: list[Any] = []
    for x in xs:
        if x[0] == "or":
            flat.extend(x[1])
        elif x[0] == "true":
            return ("true",)
        elif x[0] != "false":
            flat.append(x)
    items = _sorted_unique(flat)
    if not items:
        return ("false",)
    return items[0] if len(items) == 1 else ("or", items)


def _mk_not(x: Any) -> Any:
    if x[0] == "not":
        return x[1]
    if x[0] == "true":
        return ("false",)
    if x[0] == "false":
        return ("true",)
    return ("not", x)


def _mk_imp(a: Any, b: Any) -> Any:
    """柯里化/前提集合化：`A ∧ B → C`、`A → B → C`、`B → A → C` 归一为同一 `imp({A,B}, C)`。"""
    prem: list[Any] = []
    for x in (a[1] if a[0] == "and" else (a,)):
        if x[0] == "false":
            return ("true",)
        if x[0] != "true":
            prem.append(x)
    if b[0] == "true":
        return ("true",)
    if b[0] == "imp":
        prem.extend(b[1])
        concl = b[2]
    else:
        concl = b
    items = _sorted_unique(prem)
    if any(_render(p) == _render(concl) for p in items):
        return ("true",)
    if not items:
        return concl
    return ("imp", items, concl)


def _int_literal(node: Any) -> int | None:
    if node[0] == "term" and len(node[1]) == 1 and isinstance(node[1][0], str) and node[1][0].isdigit():
        return int(node[1][0])
    return None


def _lit(n: int) -> Any:
    return ("term", (str(n),))


def _flat_term(items: list[Any]) -> Any:
    if len(items) == 1 and not isinstance(items[0], str):
        return items[0]
    flat: list[Any] = []
    for it in items:
        if not isinstance(it, str) and it[0] == "term" and len(it[1]) == 1:
            flat.append(it[1][0])
        else:
            flat.append(it)
    return ("term", tuple(flat))


def _mk_cmp(op: str, lhs: Any, rhs: Any, int_merge: bool = True) -> Any:
    """`a > b ↔ b < a`、`a ≥ b ↔ b ≤ a`（纯语法方向翻转，任意全序/偏序上都成立）。

    `int_merge=True`（仅 V4 宽松判等）时另把整数字面量边界 `x ≤ k` 并成 `x < k+1`——这只在整数论域成立
    （ℝ/ℚ 上 x = 3.5 是反例），因此闭合判定/事实匹配所用的严格归一化必须关闭它。
    """
    if op == ">":
        op, lhs, rhs = "<", rhs, lhs
    elif op == ">=":
        op, lhs, rhs = "<=", rhs, lhs
    if op == "<=" and int_merge:
        k = _int_literal(rhs)
        if k is not None:
            return ("cmp", "<", lhs, _lit(k + 1))
        k = _int_literal(lhs)
        if k is not None:
            return ("cmp", "<", _lit(k - 1), rhs)
    if op == "!=":
        return _mk_not(_mk_cmp("=", lhs, rhs, int_merge))
    if op == "=":
        a, b = sorted((lhs, rhs), key=_render)
        return ("cmp", "=", a, b)
    return ("cmp", op, lhs, rhs)


def _mk_q(kind: str, binders: tuple[tuple[str, str], ...], body: Any) -> Any:
    if not binders:
        return body
    if kind == "forall" and body[0] == "true":
        return body
    if kind in ("forall", "exists") and body[0] == "q" and body[1] == kind:
        return ("q", kind, binders + body[2], body[3])
    return ("q", kind, binders, body)


class _Parser:
    def __init__(self, tokens: list[str], strict: bool = False) -> None:
        if len(tokens) > _MAX_PARSE_TOKENS:
            raise _ParseError("statement too long")
        self.strict = strict
        self.binder_re = re.compile(r"(?:[^\W\d]|_)[\w.'!?₀-₉]*" if strict else r"[a-z_][a-z0-9_.'!?]*")
        self.t = tokens
        self.i = 0
        self.scopes: list[dict[str, str]] = []
        self.bound = 0
        self.depth = 0

    def peek(self) -> str | None:
        return self.t[self.i] if self.i < len(self.t) else None

    def eat(self, expected: str | None = None) -> str:
        tok = self.peek()
        if tok is None or (expected is not None and tok != expected):
            raise _ParseError(f"expected {expected!r}, got {tok!r}")
        self.i += 1
        return tok

    def _enter(self) -> None:
        self.depth += 1
        if self.depth > _MAX_PARSE_DEPTH:
            raise _ParseError("nesting too deep")

    def lookup(self, tok: str) -> str:
        for scope in reversed(self.scopes):
            if tok in scope:
                return scope[tok]
        return tok

    def parse(self) -> Any:
        node = self.iff()
        if self.peek() is not None:
            raise _ParseError(f"trailing token {self.peek()!r}")
        return node

    def iff(self) -> Any:
        left = self.imp()
        if self.peek() in _IFF_TOKENS:
            self.eat()
            right = self.iff()
            a, b = sorted((left, right), key=_render)
            return ("iff", a, b)
        return left

    def imp(self) -> Any:
        left = self.rev()
        if self.peek() in _IMP_TOKENS:
            self.eat()
            return _mk_imp(left, self.imp())
        return left

    def rev(self) -> Any:
        left = self.or_()
        while self.peek() in _REV_IMP_TOKENS:
            self.eat()
            left = _mk_imp(self.or_(), left)
        return left

    def or_(self) -> Any:
        items = [self.and_()]
        while self.peek() in _OR_TOKENS:
            self.eat()
            items.append(self.and_())
        return items[0] if len(items) == 1 else _mk_or(items)

    def and_(self) -> Any:
        items = [self.unary()]
        while self.peek() in _AND_TOKENS:
            self.eat()
            items.append(self.unary())
        return items[0] if len(items) == 1 else _mk_and(items)

    def unary(self) -> Any:
        self._enter()
        try:
            tok = self.peek()
            if tok in _NOT_TOKENS:
                self.eat()
                return _mk_not(self.unary())
            if tok in _QUANTIFIERS:
                return self.quant()
            if tok == "if":
                self.eat()
                cond = self.iff()
                self.eat("then")
                then = self.iff()
                if self.peek() == "else":
                    self.eat()
                    other = self.iff()
                    return _mk_and([_mk_imp(cond, then), _mk_imp(_mk_not(cond), other)])
                return _mk_imp(cond, then)
            return self.cmp()
        finally:
            self.depth -= 1

    def quant(self) -> Any:
        kind = self.eat()
        stops = {",", "=>"} if kind == "fun" else {","}
        groups: list[tuple[list[str], str, tuple[str, Any] | None]] = []
        while self.peek() is not None and self.peek() not in stops:
            tok = self.peek()
            if tok in ("(", "{", "["):
                close = {"(": ")", "{": "}", "[": "]"}[tok]
                self.eat()
                names: list[str] = []
                while self.peek() is not None and self.peek() not in (":", close):
                    names.append(self.eat())
                typ: list[str] = []
                if self.peek() == ":":
                    self.eat()
                    depth = 0
                    while self.peek() is not None and not (depth == 0 and self.peek() == close):
                        t = self.eat()
                        depth += t in ("(", "{", "[")
                        depth -= t in (")", "}", "]")
                        typ.append(t)
                self.eat(close)
                groups.append((names, " ".join(typ), None))
            else:
                names = []
                while (
                    self.peek() is not None
                    and self.peek() not in stops
                    and self.peek() not in (":", "(", "{", "[")
                    and self.peek() not in _BINDER_GUARD_TOKENS
                ):
                    nxt = self.eat()
                    if not self.binder_re.fullmatch(nxt):
                        raise _ParseError(f"unsupported binder token {nxt!r}")
                    names.append(nxt)
                typ = []
                guard: tuple[str, Any] | None = None
                if self.peek() == ":":
                    self.eat()
                    while self.peek() is not None and self.peek() not in stops and self.peek() not in _BINDER_GUARD_TOKENS:
                        typ.append(self.eat())
                if self.peek() in _BINDER_GUARD_TOKENS:
                    if kind == "fun":
                        raise _ParseError("binder predicate not supported for fun")
                    op = self.eat()
                    # 绑定谓词右侧引用外层作用域（不含本组绑定变量）。
                    guard = (op, self.term())
                groups.append((names, " ".join(typ), guard))
        self.eat()  # ',' 或 '=>'
        scope: dict[str, str] = {}
        binders: list[tuple[str, str]] = []
        guards: list[Any] = []
        for names, typ, guard in groups:
            typ_r = " ".join(self.lookup(t) for t in typ.split())
            for name in names:
                canon = f"{_BOUND_VAR_PREFIX}{self.bound}"
                self.bound += 1
                scope[name] = canon
                binders.append((canon, typ_r))
                if guard is not None:
                    guards.append(self._guard_node(canon, guard))
        if not binders:
            raise _ParseError("quantifier without binders")
        self.scopes.append(scope)
        try:
            body = self.iff()
        finally:
            self.scopes.pop()
            self.bound -= len(binders)
        if guards:
            # `∀ x ∈ S, P ≡ ∀ x, x ∈ S → P`；`∃ x ∈ S, P ≡ ∃ x, x ∈ S ∧ P`。
            body = _mk_imp(_mk_and(guards), body) if kind == "forall" else _mk_and(guards + [body])
        return _mk_q(kind, tuple(binders), body)

    def _guard_node(self, canon: str, guard: tuple[str, Any]) -> Any:
        op, bound = guard
        var = ("term", (canon,))
        if op in ("∈", "in"):
            return _flat_term([canon, "∈", bound])
        if op == "∉":
            return _mk_not(_flat_term([canon, "∈", bound]))
        return _mk_cmp(op, var, bound, not self.strict)

    def bigop(self) -> Any:
        kind = self.eat()
        names: list[str] = []
        while self.peek() is not None and self.peek() not in (",", ":", "in", "∈"):
            nxt = self.eat()
            if not self.binder_re.fullmatch(nxt):
                raise _ParseError(f"unsupported big-operator binder {nxt!r}")
            names.append(nxt)
        typ: list[str] = []
        if self.peek() == ":":
            self.eat()
            while self.peek() is not None and self.peek() not in (",", "in", "∈"):
                typ.append(self.eat())
        dom: Any = ("true",)
        if self.peek() in ("in", "∈"):
            self.eat()
            dom = self.term()
        self.eat(",")
        if not names:
            raise _ParseError("big operator without binders")
        typ_r = " ".join(self.lookup(t) for t in typ)
        scope: dict[str, str] = {}
        binders: list[tuple[str, str]] = []
        for name in names:
            canon = f"{_BOUND_VAR_PREFIX}{self.bound}"
            self.bound += 1
            scope[name] = canon
            binders.append((canon, typ_r))
        self.scopes.append(scope)
        try:
            body = self.term()
        finally:
            self.scopes.pop()
            self.bound -= len(binders)
        return ("bigop", kind, tuple(binders), dom, body)

    def cmp(self) -> Any:
        left = self.term()
        parts: list[Any] = []
        while self.peek() in _CMP_TOKENS:
            op = self.eat()
            right = self.term()
            parts.append(_mk_cmp(op, left, right, not self.strict))
            left = right
        if not parts:
            return left
        return parts[0] if len(parts) == 1 else _mk_and(parts)

    def term(self) -> Any:
        self._enter()
        try:
            items: list[Any] = []
            while self.peek() is not None and self.peek() not in _TERM_STOP:
                tok = self.peek()
                if tok in ("(", "[", "{"):
                    close = {"(": ")", "[": "]", "{": "}"}[tok]
                    self.eat()
                    inner = self.iff()
                    self.eat(close)
                    items.append(inner if tok == "(" else ("term", (tok, inner, close)))
                elif tok in _QUANTIFIERS or tok in _NOT_TOKENS or tok == "if":
                    items.append(self.unary())
                elif tok in _BIGOP_TOKENS:
                    items.append(self.bigop())
                elif tok == "true" and not items:
                    self.eat()
                    items.append(("true",))
                elif tok == "false" and not items:
                    self.eat()
                    items.append(("false",))
                else:
                    items.append(self.lookup(self.eat()))
            if not items:
                raise _ParseError(f"empty term before {self.peek()!r}")
            return _flat_term(items)
        finally:
            self.depth -= 1


def parse_statement(text: str, strict: bool = False) -> Any | None:
    """把陈述解析为规范 AST；无法解析时返回 `None`（调用方须按保守路径处理）。

    AST 由不可变元组构成，按 (文本, 模式) 做有界 LRU 缓存，避免同一陈述在一次审计中被反复解析；
    超过 `PARSE_CACHE_MAX_TEXT_CHARS` 的长文本不进缓存（直接解析），限制长驻进程的缓存内存。"""
    text = str(text)
    if len(text) > PARSE_CACHE_MAX_TEXT_CHARS:
        return _parse_statement_uncached(text, bool(strict))
    return _parse_statement_cached(text, bool(strict))


PARSE_CACHE_MAX_TEXT_CHARS = 16 * 1024
PARSE_CACHE_MAX_ENTRIES = 1024


@functools.lru_cache(maxsize=PARSE_CACHE_MAX_ENTRIES)
def _parse_statement_cached(text: str, strict: bool) -> Any | None:
    return _parse_statement_uncached(text, strict)


def _parse_statement_uncached(text: str, strict: bool) -> Any | None:
    tokens = _equiv_tokens(text, strict)
    if not tokens:
        return None
    try:
        return _Parser(tokens, strict).parse()
    except (_ParseError, RecursionError):
        return None


def normalize_statement_strict(text: str) -> str:
    """闭合判定 / 事实匹配专用的严格归一化：只做纯语法等价，宁可匹配不上，不可虚构闭合。

    保留：空白/零宽字符、冗余括号、箭头与逻辑记号别名、`>`/`<` 方向翻转、等式两侧排序、
    合取/前提集合排序与柯里化、绑定变量 α-重命名、绑定谓词 `∀ x ∈ S` 展开。
    不做：大小写折叠（Lean 名区分大小写）、NFKC（下标 ₁ ≠ 1）、整数字面量边界合并（`x ≤ 3` ≠ `x < 4`）。
    `decl:` 前缀的图谱声明事实一律逐字精确匹配（仅去首尾空白）。
    """
    raw = str(text).strip()
    if raw.startswith("decl:"):
        return "decl:" + raw[len("decl:"):]
    if "--" in raw:
        # Lean 行注释记号：其后的内容在 Lean 中被忽略，而记号化会把它读成 `- -`；
        # 严格判等 fail-closed，只与逐字相同的输入相等（`a - -b` ≠ `a --b`）。
        return "lean_comment_raw:" + raw
    node = parse_statement(raw, strict=True)
    if node is None:
        return "raw:" + " ".join(_equiv_tokens(raw, strict=True))
    return _render(node)


def normalize_statement_for_equivalence(text: str) -> str:
    """语义保守的等价归一化（仅用于 V4 判等，宁可多拦截，不可漏拦截）。

    覆盖：大小写/空白/零宽与控制字符/Unicode 记号（含 ⟶ ⊢ ⟸ ← if-then）、Lean 带括号绑定、
    冗余括号、绑定变量 de Bruijn 式 α-重命名、`∧ True`/`True →`/`¬¬` 化简、前提集合排序与柯里化、
    比较方向（`a > b ↔ b < a`）与整数字面量边界（`n ≥ 3 ↔ n > 2`）。无法解析时退化为记号串。
    """
    node = parse_statement(text)
    if node is None:
        return "raw:" + " ".join(_equiv_tokens(text))
    return _render(node)


def _children(node: Any) -> list[Any]:
    tag = node[0]
    if tag == "term":
        return [i for i in node[1] if not isinstance(i, str)]
    if tag == "not":
        return [node[1]]
    if tag in ("and", "or"):
        return list(node[1])
    if tag == "imp":
        return list(node[1]) + [node[2]]
    if tag == "iff":
        return [node[1], node[2]]
    if tag == "cmp":
        return [node[2], node[3]]
    if tag == "q":
        return [node[3]]
    if tag == "bigop":
        return [node[3], node[4]]
    return []


def _weakening_of(node: Any, goal: Any) -> bool:
    """`node` 是否等于 G，或只是在 G 上加前提/外层同型量词的弱改写。"""
    if _render(node) == _render(goal):
        return True
    if goal[0] == "imp" and node[0] == "imp":
        gp = {_render(p) for p in goal[1]}
        np_ = {_render(p) for p in node[1]}
        if _render(node[2]) == _render(goal[2]) and gp <= np_:
            return True
    if goal[0] != "imp" and node[0] == "imp" and _render(node[2]) == _render(goal):
        return True
    if goal[0] == "q" and node[0] == "q" and node[1] == goal[1] and node[2][: len(goal[2])] == goal[2]:
        inner = node[3] if len(node[2]) == len(goal[2]) else ("q", node[1], node[2][len(goal[2]) :], node[3])
        return _weakening_of(inner, goal[3])
    return False


def _contains_goal_node(node: Any, goal: Any) -> bool:
    stack = [node]
    seen = 0
    while stack:
        cur = stack.pop()
        seen += 1
        if seen > 20000:
            return True
        if _weakening_of(cur, goal):
            return True
        stack.extend(_children(cur))
    return False


def statement_contains_goal(statement: str, goal_statement: str) -> bool:
    """保守判定：陈述（或其任一子式）等价于 G、以 G 为合取项/结论、或是 G 加前提的弱改写。"""
    goal = parse_statement(goal_statement)
    node = parse_statement(statement)
    if goal is None or node is None:
        g = normalize_statement_for_equivalence(goal_statement)
        return bool(g) and g == normalize_statement_for_equivalence(statement)
    return _contains_goal_node(node, goal)


def _atom_key(tok: str) -> str:
    tok = tok.rsplit(".", 1)[-1]
    # 仅剥去撇号/标点后缀（G' 与 G 视为同源）；不剥数字编号，否则 Sym_001 与 Sym_002 会被误并。
    return re.sub(r"['!?]+$", "", tok)


def _content_atoms(node: Any) -> set[str]:
    out: set[str] = set()
    stack = [node]
    while stack:
        cur = stack.pop()
        if cur[0] == "term":
            for it in cur[1]:
                if isinstance(it, str):
                    if re.fullmatch(r"[a-z_][a-z0-9_.'!?]*", it) and not it.startswith(_BOUND_VAR_PREFIX) and it not in _LOGIC_WORDS:
                        key = _atom_key(it)
                        if key:
                            out.add(key)
        stack.extend(_children(cur))
    return out


def is_structural_weakening(premises: list[str], conclusion: str) -> bool:
    """结构性弱化步骤（即使标注 implication 也不构成降难），只做纯结构判定：
    ∧-消去（结论是某前提或其合取项）、∨-引入（某前提是结论的析取项）、
    ∃-引入（结论为存在式，其主体即某前提或其合取项，或主体原子全部来自该前提）、
    →-弱化（结论为 `X → C`，C 是某前提或其合取项）。不再使用“结论原子不增”这类启发式，
    以免误杀归纳、参数收紧等诚实经典步骤。无法解析时返回 False。
    """
    budget = _current_budget()
    cache_key = (tuple(str(p) for p in premises), str(conclusion))
    if budget is not None and cache_key in budget.weakening_cache:
        return budget.weakening_cache[cache_key]
    with structural_check_scope() as scope:
        try:
            verdict = _is_structural_weakening(premises, conclusion, scope)
        except _StructuralBudgetExhausted:
            verdict = True  # 预算耗尽 fail-closed：视为弱化（不计入降难）
        scope.weakening_cache[cache_key] = verdict
    return verdict


def _is_structural_weakening(premises: list[str], conclusion: str, scope: "_StructuralBudget") -> bool:
    concl = parse_statement(conclusion)
    prems = [parse_statement(p) for p in premises]
    if concl is None or not prems or any(p is None for p in prems):
        return False

    def parts(node: Any) -> list[Any]:
        return [node, *(node[1] if node[0] == "and" else ())]

    for p in prems:
        pp = parts(p)
        if concl in pp:
            return True  # ∧-消去 / 恒等
        if concl[0] == "or" and any(x in concl[1] for x in pp):
            return True  # ∨-引入
        if concl[0] == "imp" and concl[2] in pp:
            return True  # →-弱化
        if concl[0] == "q" and concl[1] == "exists":
            body = concl[3]
            if body in pp or (_content_atoms(body) and _content_atoms(body) <= _content_atoms(p)):
                return True  # ∃-引入
        # 第七轮：同一结构蕴含（交换律、∃/∀ 绑定顺序、∃ 内 ∧-消去、假设集合包含）下前提单独蕴含结论
        if _structurally_implies(p, {}, concl, {}, [], _ImpliesCtx()):
            return True
    return False


def _strict_conjunct_norms(text: str) -> list[str]:
    """陈述顶层合取项的严格归一化（非合取式返回空列表）。"""
    node = parse_statement(str(text).strip(), strict=True)
    if node is None or node[0] != "and":
        return []
    return [_render(x) for x in node[1]]


# ---- 加强版判定用的结构蕴含（仅用于“拦截”方向：只会多拦，不会放过；不得用于闭合匹配） ----
_COMMUTATIVE_CMP = frozenset({"=", "≠", "!="})
_MAX_BINDER_PERMUTATION = 4


def _coarse_term_items(items: list[str], env: dict[str, str], depth: int) -> str:
    rendered = [env.get(i, i) if isinstance(i, str) else f"({_coarse_key(i, env, depth)})" for i in items]

    def split(seq: list[str], sep: str) -> list[list[str]]:
        parts: list[list[str]] = [[]]
        for tok in seq:
            if tok == sep:
                parts.append([])
            else:
                parts[-1].append(tok)
        return parts

    summands = []
    for summand in split(rendered, "+"):
        factors = split(summand, "*")
        summands.append(" * ".join(sorted(" ".join(f) for f in factors)) if len(factors) > 1 else " ".join(summand))
    return " + ".join(sorted(summands)) if len(summands) > 1 else summands[0]


def _coarse_key(node: Any, env: dict[str, str], depth: int = 0) -> str:
    """粗键：α-无关（绑定变量按出现位置编号）+ 对 + * = ≠ ∧ ∨ ↔ 的操作数做交换规范化。"""
    tag = node[0]
    if tag == "term":
        return _coarse_term_items(list(node[1]), env, depth)
    if tag in ("true", "false"):
        return tag
    if tag == "not":
        return f"not({_coarse_key(node[1], env, depth)})"
    if tag in ("and", "or"):
        return f"{tag}(" + ",".join(sorted({_coarse_key(x, env, depth) for x in node[1]})) + ")"
    if tag == "imp":
        prem = ",".join(sorted({_coarse_key(x, env, depth) for x in node[1]}))
        return f"imp([{prem}],{_coarse_key(node[2], env, depth)})"
    if tag == "iff":
        a, b = sorted((_coarse_key(node[1], env, depth), _coarse_key(node[2], env, depth)))
        return f"iff({a},{b})"
    if tag == "cmp":
        lhs, rhs = _coarse_key(node[2], env, depth), _coarse_key(node[3], env, depth)
        if node[1] in _COMMUTATIVE_CMP:
            lhs, rhs = sorted((lhs, rhs))
        return f"{node[1]}({lhs},{rhs})"
    if tag in ("q", "bigop"):
        inner = dict(env)
        labels = []
        for i, (name, _typ) in enumerate(node[2]):
            inner[name] = f"@{depth}.{i}"
            labels.append(inner[name])
        if tag == "q":
            return f"{node[1]}[{len(labels)}]({_coarse_key(node[3], inner, depth + 1)})"
        return f"{node[1]}[{len(labels)}|{_coarse_key(node[3], inner, depth + 1)}]({_coarse_key(node[4], inner, depth + 1)})"
    return _render(node)


# 结构判定的共享预算：一次 discover_routes / V4 审计调用内的全部结构蕴含与弱化判定共用一个
# “访问步数”预算（每次递归一步），粗键按 (节点对象, 绑定环境) 记忆化。预算耗尽时 fail-closed：
# 加强版判定视为“加强”（拦截），弱化判定视为“弱化”（不计降难），并记 structural_check_budget_exhausted。
STRUCTURAL_CHECK_BUDGET_STEPS = 200_000
STANDALONE_CHECK_BUDGET_STEPS = 20_000


class _StructuralBudgetExhausted(Exception):
    pass


class _StructuralBudget:
    def __init__(self, steps: int) -> None:
        self.remaining = steps
        self.exhausted = False
        self.weakening_cache: dict[Any, bool] = {}

    def spend(self) -> None:
        self.remaining -= 1
        if self.remaining < 0:
            self.exhausted = True
            raise _StructuralBudgetExhausted()


_STRUCTURAL_BUDGET: contextvars.ContextVar["_StructuralBudget | None"] = contextvars.ContextVar(
    "pm725_structural_budget", default=None
)


def _current_budget() -> "_StructuralBudget | None":
    return _STRUCTURAL_BUDGET.get()


@contextlib.contextmanager
def structural_check_scope(steps: int | None = None):
    """进入（或复用外层的）结构判定预算作用域；顶层作用域默认 STANDALONE_CHECK_BUDGET_STEPS 步。"""
    current = _STRUCTURAL_BUDGET.get()
    if current is not None:
        yield current
        return
    scope = _StructuralBudget(STANDALONE_CHECK_BUDGET_STEPS if steps is None else steps)
    token = _STRUCTURAL_BUDGET.set(scope)
    try:
        yield scope
    finally:
        _STRUCTURAL_BUDGET.reset(token)


class _ImpliesCtx:
    def __init__(self, scope: _StructuralBudget | None = None) -> None:
        self.fresh = 0
        # 未显式给出时挂到当前作用域（无作用域时用独立的小预算）
        self.scope = scope or _current_budget() or _StructuralBudget(STANDALONE_CHECK_BUDGET_STEPS)
        self.keys: dict[Any, str] = {}

    @property
    def budget(self) -> int:
        """共享预算剩余步数（只读，便于诊断）。"""
        return self.scope.remaining

    def key(self, node: Any, env: dict[str, str]) -> str:
        ck = (id(node), tuple(sorted(env.items())))
        got = self.keys.get(ck)
        if got is None:
            got = self.keys[ck] = _coarse_key(node, env)
        return got

    def label(self) -> str:
        self.fresh += 1
        return f"@x{self.fresh}"


def _bind(binders: Any, env: dict[str, str], labels: list[str]) -> dict[str, str]:
    out = dict(env)
    for (name, _typ), lab in zip(binders, labels):
        out[name] = lab
    return out


def _structurally_implies(
    c: Any, ce: dict[str, str], k: Any, ke: dict[str, str], hyps: list[tuple[Any, dict[str, str]]], cx: _ImpliesCtx
) -> bool:
    """小型结构蕴含 C ⊢ K（hyps 为 K 侧已引入的假设）。只覆盖：粗键相等、∧/∨ 引入消去、
    同类量词（绑定变量全排列对齐，≤4 个时穷举）、∀ 特化为新变量 / ∃ 消去为新变量、
    → 的假设集合包含（C 的每个假设须由 K 的某个假设蕴含）。不做 De Morgan、¬¬ 之外的逻辑等价。"""
    cx.scope.spend()
    if cx.key(c, ce) == cx.key(k, ke):
        return True
    ct, kt = c[0], k[0]
    if kt == "and" and all(_structurally_implies(c, ce, x, ke, hyps, cx) for x in k[1]):
        return True
    if kt == "imp":
        return _structurally_implies(c, ce, k[2], ke, hyps + [(h, ke) for h in k[1]], cx)
    if kt == "q" and k[1] == "forall" and not (ct == "q" and c[1] == "forall" and len(c[2]) == len(k[2])):
        # ∀ 引入：K 的绑定变量取新变量（之后 C 的 ∀ 可特化到它们）
        return _structurally_implies(c, ce, k[3], _bind(k[2], ke, [cx.label() for _ in k[2]]), hyps, cx)
    if ct == "and" and any(_structurally_implies(x, ce, k, ke, hyps, cx) for x in c[1]):
        return True
    if kt == "or" and any(_structurally_implies(c, ce, x, ke, hyps, cx) for x in k[1]):
        return True
    if ct == "imp":
        # C = H_C → B_C 要强于 K：H_C 的每个假设都须由 K 侧已有假设之一蕴含
        if all(any(_structurally_implies(h, he, x, ce, [], cx) for h, he in hyps) for x in c[1]):
            return _structurally_implies(c[2], ce, k, ke, hyps, cx)
        return False
    if ct == "q" and kt == "q" and c[1] == k[1] and len(c[2]) == len(k[2]):
        labels = [cx.label() for _ in c[2]]
        ce2 = _bind(c[2], ce, labels)
        perms = (
            itertools.permutations(labels) if len(labels) <= _MAX_BINDER_PERMUTATION else [tuple(labels)]
        )
        for perm in perms:
            if _structurally_implies(c[3], ce2, k[3], _bind(k[2], ke, list(perm)), hyps, cx):
                return True
        return False
    if ct == "q" and c[1] == "forall":
        # ∀ 特化：只实例化为 K 侧作用域内的绑定变量或一个新变量（不做项级合一，偏保守）
        cands = sorted(set(ke.values())) + [cx.label()]
        combos = itertools.islice(itertools.product(cands, repeat=len(c[2])), 64)
        return any(_structurally_implies(c[3], _bind(c[2], ce, list(combo)), k, ke, hyps, cx) for combo in combos)
    if ct == "q" and c[1] == "exists":
        return _structurally_implies(c[3], _bind(c[2], ce, [cx.label() for _ in c[2]]), k, ke, hyps, cx)
    return False


def structurally_implies(stronger: str, weaker: str) -> bool:
    """字符串入口：`stronger` 在上述小型结构规则下蕴含 `weaker`。无法解析时返回 False。"""
    c, k = parse_statement(stronger, strict=True), parse_statement(weaker, strict=True)
    if c is None or k is None:
        return False
    with structural_check_scope() as scope:
        try:
            return _structurally_implies(c, {}, k, {}, [], _ImpliesCtx())
        except _StructuralBudgetExhausted:
            return True  # 预算耗尽 fail-closed（该函数只用于拦截方向）


def goal_core_bodies(goal_statement: str, equivalent_statements: list[str]) -> list[Any]:
    """G 的等价核：G 及其可能等价陈述（解析后的完整陈述，保留量词与假设）。"""
    out: list[Any] = []
    for text in [goal_statement, *equivalent_statements]:
        node = parse_statement(text, strict=True)
        if node is not None:
            out.append(node)
    return out


def subgoal_strengthens_goal(subgoal: str, core_bodies: list[Any], known_facts: list[str] | None = None) -> bool:
    """子目标结构蕴含 G 等价核中的某个陈述（交换律、∃/∀ 绑定顺序、∃ 内 ∧-消去、假设集合包含均已考虑）：
    子目标是 G 的加强版。子目标带 G 没有的额外假设（如有限验证分段的 `n > 1000`）时不判为加强。"""
    node = parse_statement(subgoal, strict=True)
    if node is None:
        return False
    # 已知事实可用来消去子目标的额外假设（如 `aux → G'` 且 aux 已知），因此作为 K 侧初始假设。
    facts = [(f, {}) for f in (parse_statement(x, strict=True) for x in (known_facts or [])) if f is not None]
    with structural_check_scope() as scope:
        try:
            return any(_structurally_implies(node, {}, k, {}, list(facts), _ImpliesCtx()) for k in core_bodies)
        except _StructuralBudgetExhausted:
            return True  # 预算耗尽 fail-closed：视为加强版（拦截）


def statement_resembles_goal(statement: str, goal_statement: str) -> bool:
    """保守“弱改写”嫌疑判定：陈述的非逻辑原子（去命名空间/尾部撇号与编号）覆盖 G 的全部原子，
    或任一方无法解析。命中者必须给出与桥接绑定的证据才可能放行。"""
    goal = parse_statement(goal_statement)
    node = parse_statement(statement)
    if goal is None or node is None:
        return True
    return _content_atoms(goal) <= _content_atoms(node)


def build_theorem_index(entries: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """把图谱定理 `node_id -> {premises, conclusion, relation}` 封装为带摘要的定理索引。"""
    canon: dict[str, dict[str, Any]] = {}
    for nid in sorted(entries):
        e = entries[nid]
        relation = str(e.get("relation") or RELATION_UNSPECIFIED)
        if relation not in THEOREM_RELATIONS:
            raise ValueError(f"invalid theorem relation for {nid!r}: {relation!r}")
        canon[str(nid)] = {
            "premises": [str(p) for p in e.get("premises", [])],
            "conclusion": str(e["conclusion"]),
            "relation": relation,
        }
    body = {"index_kind": THEOREM_INDEX_KIND, "entries": canon}
    return {**body, "index_sha256": sha256_hex(canonical_json_bytes(body))}


def unwrap_theorem_index(index: Any, *, require_sealed: bool = False) -> dict[str, dict[str, Any]] | None:
    """校验并取出定理索引条目；封装形态须摘要一致。`require_sealed` 时拒绝裸字典（fail-closed 抛错）。"""
    if index is None:
        return None
    if not isinstance(index, dict):
        raise ValueError("theorem_index must be a JSON object")
    if index.get("index_kind") == THEOREM_INDEX_KIND or "index_sha256" in index:
        if set(index) != {"index_kind", "entries", "index_sha256"} or not isinstance(index.get("entries"), dict):
            raise ValueError("sealed theorem_index has unexpected structure")
        body = {"index_kind": index["index_kind"], "entries": index["entries"]}
        if index["index_kind"] != THEOREM_INDEX_KIND or sha256_hex(canonical_json_bytes(body)) != index["index_sha256"]:
            # 无密钥摘要只能发现损坏/不一致，不能防伪造（任何人都能对自建索引重算摘要）。
            raise ValueError("theorem_index digest mismatch (corrupted or inconsistent index)")
        return index["entries"]
    if require_sealed:
        raise ValueError("theorem_index must be produced by build_theorem_index (sealed with index_sha256)")
    return index


def validate_theorem_node_fields(node: Any) -> tuple[str, list[str], str, str]:
    """校验图谱节点形状，返回 `(node_id, premises, conclusion, relation)`；任何畸形一律抛 `ValueError`。

    接受 `TheoremNode` 式对象或 dict：`node_id` 为非空 str，`premises` 为 str 的 list/tuple
    （字符串本身不会被静默拆成字符），`conclusion` 为 str，`relation` 缺省为 `unspecified`。
    """
    if isinstance(node, dict):
        fields = node
    elif node is not None and not isinstance(node, (str, bytes)) and hasattr(node, "node_id"):
        fields = {k: getattr(node, k, None) for k in ("node_id", "premises", "conclusion", "relation")}
        if fields["premises"] is None:
            fields["premises"] = ()
    else:
        raise ValueError(f"theorem node must be an object with node_id/premises/conclusion, got {type(node).__name__}")
    nid = fields.get("node_id")
    if not isinstance(nid, str) or not nid.strip():
        raise ValueError("theorem node_id must be a non-empty string")
    prem = fields.get("premises", [])
    if not isinstance(prem, (list, tuple)) or not all(isinstance(p, str) for p in prem):
        raise ValueError(f"theorem node {nid!r}: premises must be a list of strings")
    conc = fields.get("conclusion")
    if not isinstance(conc, str):
        raise ValueError(f"theorem node {nid!r}: conclusion must be a string")
    rel = fields.get("relation")
    if rel is None:
        rel = RELATION_UNSPECIFIED
    if not isinstance(rel, str) or rel not in THEOREM_RELATIONS:
        raise ValueError(f"theorem node {nid!r}: invalid relation {rel!r}")
    return nid, list(prem), conc, rel


def _theorem_node_entry(node: Any) -> tuple[str, dict[str, Any]]:
    nid, prem, conc, rel = validate_theorem_node_fields(node)
    return nid, {"premises": prem, "conclusion": conc, "relation": rel}


def theorem_index_from_nodes(theorem_nodes: list[Any]) -> dict[str, Any]:
    """由图谱源节点（`TheoremNode` 或 `{node_id, premises, conclusion, relation}`）内部重算封装索引。

    `node_id` 重复即拒绝；缺省 `relation` 记为 `unspecified`（fail-closed，见 `POSSIBLY_EQUIVALENT_RELATIONS`）。
    """
    entries: dict[str, dict[str, Any]] = {}
    for node in theorem_nodes:
        nid, entry = _theorem_node_entry(node)
        # 轻量约束自报标签：结构性弱化步骤标 implication 时降为 unspecified。
        if entry["relation"] == "implication" and is_structural_weakening(entry["premises"], entry["conclusion"]):
            entry["relation"] = RELATION_UNSPECIFIED
        if nid in entries:
            raise ValueError(f"duplicate theorem node_id {nid!r} in graph source")
        entries[nid] = entry
    return build_theorem_index(entries)


def bind_theorem_index(theorem_index: Any, theorem_nodes: list[Any] | None) -> dict[str, Any] | None:
    """不信任调用方自报的索引摘要：只用图谱源节点重算索引；若同时给出索引则必须与重算结果一致。

    - 未给 `theorem_nodes`：返回 `None`（下游证据核验 fail-closed）；
    - 给了 `theorem_nodes`：返回重算的封装索引；调用方另给的 `theorem_index` 摘要不一致即抛 `ValueError`。
    注意：这只把索引绑定到调用方提供的图谱源，不能证明图谱源本身可信（无密钥，非防伪造）。
    """
    if theorem_nodes is None:
        return None
    recomputed = theorem_index_from_nodes(list(theorem_nodes))
    if theorem_index is not None:
        unwrap_theorem_index(theorem_index, require_sealed=True)
        if theorem_index["index_sha256"] != recomputed["index_sha256"]:
            raise ValueError("theorem_index is inconsistent with the supplied theorem_nodes graph source")
    return recomputed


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


def _verify_drop_evidence(
    evidence: Any,
    *,
    goal_statement: str,
    drop_kind: str,
    premise_norms: list[str],
    conclusion_norm: str | None,
    theorem_index: dict[str, dict[str, Any]] | None,
    require_nontrivial_kind: bool,
    known_facts: list[str] | None,
) -> list[str]:
    errors: list[str] = []
    if not isinstance(evidence, dict) or not evidence:
        return ["difficulty_drop_evidence 缺失或不是结构化对象（口号/字符串不构成证据）"]
    allowed_kinds = NONTRIVIAL_DROP_KINDS if require_nontrivial_kind else VALID_DROP_KINDS
    kind = evidence.get("kind")
    if kind not in allowed_kinds:
        errors.append(f"evidence.kind={kind!r} 不属于合法降难类别")
    if kind != drop_kind:
        errors.append(f"evidence.kind={kind!r} 与 difficulty_drop_kind={drop_kind!r} 不一致")
    sub = evidence.get("reduced_subgoal")
    steps = evidence.get("reduction_steps")
    if not isinstance(sub, str) or not sub.strip():
        errors.append("evidence.reduced_subgoal 必须为非空陈述")
        return errors
    sub_eq = normalize_statement_for_equivalence(sub)
    if statement_contains_goal(sub, goal_statement):
        errors.append("evidence.reduced_subgoal 等价于/包含原目标 G（或为其弱改写），未发生任何降难")
    if conclusion_norm is None:
        errors.append("缺少桥接结论，证据无法与桥接本身绑定（fail-closed）")
    elif sub_eq != conclusion_norm:
        errors.append("evidence.reduced_subgoal 与桥接结论不一致：证据未绑定该桥接")
    if sub_eq in premise_norms:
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
    try:
        entries = unwrap_theorem_index(theorem_index)
    except ValueError as exc:
        return errors + [f"theorem_index 无效: {exc}"]
    if entries is None:
        errors.append("缺少与图谱源绑定的 theorem_index（须提供 theorem_nodes 由内部重算），无法独立复核 reduction_steps（fail-closed）")
        return errors
    # 链条逐环匹配用严格归一化（不合并整数边界、不折叠大小写），避免宽松判等虚构“已知前提”。
    known = {normalize_statement_strict(f) for f in (known_facts or [])}
    goal_strict = normalize_statement_strict(goal_statement)
    relations: list[str] = []
    drop_steps = 0  # 显式 implication 且非结构性弱化的步骤数
    weak_steps = 0  # 显式 implication 但属结构性弱化的步骤数

    current = normalize_statement_strict(sub)
    for pos, step in enumerate(steps):
        if not isinstance(step, dict):
            errors.append(f"reduction_steps[{pos}] 不是对象")
            return errors
        nid = str(step.get("node_id", ""))
        ref = entries.get(nid)
        if not isinstance(ref, dict):
            errors.append(f"reduction_steps[{pos}].node_id={nid!r} 不在图谱定理索引中")
            return errors
        ref_prem_raw = [str(p) for p in ref.get("premises", [])]
        ref_prem = [normalize_statement_strict(p) for p in ref_prem_raw]
        ref_conc = normalize_statement_strict(str(ref.get("conclusion", "")))
        step_prem = [normalize_statement_strict(str(p)) for p in step.get("premises", [])]
        step_conc = normalize_statement_strict(str(step.get("conclusion", "")))
        rel = str(ref.get("relation") or RELATION_UNSPECIFIED)
        relations.append(rel)
        if rel == "implication":
            if is_structural_weakening(ref_prem_raw, str(ref.get("conclusion", ""))):
                weak_steps += 1
            else:
                drop_steps += 1
        if step_prem != ref_prem or step_conc != ref_conc:
            errors.append(f"reduction_steps[{pos}] 与图谱定理 {nid} 的前提/结论不一致")
            return errors
        if any(statement_contains_goal(p, goal_statement) for p in ref_prem_raw):
            errors.append(f"reduction_steps[{pos}] ({nid}) 的前提等价于/包含原目标 G（自引用或表面包装定理）")
            return errors
        if current not in ref_prem:
            errors.append(f"reduction_steps[{pos}] ({nid}) 的前提不含上一环节结论，链条断裂")
            return errors
        missing = [p for p in ref_prem if p != current and p not in known]
        if missing:
            errors.append(f"reduction_steps[{pos}] ({nid}) 的其余前提不是已知事实/已证节点: {missing}")
            return errors
        current = ref_conc
    if current != goal_strict:
        errors.append("reduction_steps 末端结论不等价于原目标 G")
    if relations and drop_steps == 0:
        errors.append(
            f"[{V4_REASON_EQUIVALENCE_ONLY}] reduction_steps 中没有“显式 relation=implication 且非结构性弱化”的步骤"
            f"（relations={relations}，其中显式 implication 但属结构性弱化（∧-消去/∨-引入/∃-引入/→-弱化）的 "
            f"{weak_steps} 步；未标注/iff/定义展开按可能的等价改写 fail-closed），不构成降难"
        )
    # 结构判定：若图谱中能从 G 回推到 reduced_subgoal（G ⇒ … ⇒ sub），则 sub ⇔ G，只是改写。
    sub_strict = normalize_statement_strict(sub)
    edges: list[tuple[list[str], str, bool]] = []
    for e in entries.values():
        if not isinstance(e, dict):
            continue
        prem_raw = [str(p) for p in e.get("premises", [])]
        conc_raw = str(e.get("conclusion", ""))
        trivial_edge = str(e.get("relation") or RELATION_UNSPECIFIED) in POSSIBLY_EQUIVALENT_RELATIONS or (
            is_structural_weakening(prem_raw, conc_raw)
        )
        edges.append(([normalize_statement_strict(p) for p in prem_raw], normalize_statement_strict(conc_raw), trivial_edge))
    # 子目标（或其任一合取项）只经“可能等价/结构弱化”步骤（其余前提须为已知事实）即可到达 G：
    # 子目标只是 G 的改写或加强版（如 (G 的定义展开) ∧ extra），拦截。
    weak_reached = {sub_strict, *_strict_conjunct_norms(sub)}
    changed = True
    while changed and goal_strict not in weak_reached:
        changed = False
        for prem, conc, trivial_edge in edges:
            if trivial_edge and conc not in weak_reached and prem and all(p in weak_reached or p in known for p in prem):
                weak_reached.add(conc)
                changed = True
    if goal_strict in weak_reached:
        errors.append(
            f"[{V4_REASON_EQUIVALENCE_ONLY}] reduced_subgoal（或其合取项）仅经可能等价改写（未标注/iff/定义展开）"
            "或结构性弱化（∧-消去/∨-引入/∃-引入/→-弱化）步骤即可到达 G，只是 G 的改写或加强版"
        )
    # 子目标本身的结构判定（不依赖证据链如何标注）：G 的等价核 = G + 沿“可能等价/结构弱化”边
    # 反向可达的全部陈述；子目标任一正位置合取项等于某个核结论体即为加强版 G。
    core_norms = {goal_strict}
    core_texts: list[str] = []
    changed = True
    while changed:
        changed = False
        for e in entries.values():
            if not isinstance(e, dict):
                continue
            prem_raw = [str(p) for p in e.get("premises", [])]
            conc_raw = str(e.get("conclusion", ""))
            if normalize_statement_strict(conc_raw) not in core_norms:
                continue
            # 结构性弱化：只有真正承载弱化的那个前提（单独即可弱化出结论）进入等价核，
            # 其余并列前提（如自引用节点 (B, G) ⇒ G 中的 B）不受牵连；
            # 否则若为可能的等价改写（未标注/iff/定义展开），全部前提都可能只是 G 的改写。
            carriers = [p for p in prem_raw if is_structural_weakening([p], conc_raw)]
            if not carriers and str(e.get("relation") or RELATION_UNSPECIFIED) in POSSIBLY_EQUIVALENT_RELATIONS:
                carriers = prem_raw
            if carriers:
                for p in carriers:
                    pn = normalize_statement_strict(p)
                    if pn not in core_norms and pn not in known:
                        core_norms.add(pn)
                        core_texts.append(p)
                        changed = True
    if subgoal_strengthens_goal(sub, goal_core_bodies(goal_statement, core_texts), list(known_facts or [])):
        errors.append(
            f"[{V4_REASON_STRENGTHENED_GOAL}] reduced_subgoal 的某个正位置合取项就是 G（或其等价改写/定义展开）"
            "的结论体：子目标是 G 的加强版，不构成降难"
        )
    reached = {goal_strict}
    changed = True
    while changed and sub_strict not in reached:
        changed = False
        for prem, conc, _ in edges:
            # AND 语义：全部前提都须由 G 推出或为已知事实（例如 (G, Hard_extra) ⇒ sub 不构成 G ⇒ sub）。
            if conc not in reached and prem and all(p in reached or p in known for p in prem):
                reached.add(conc)
                changed = True
    if sub_strict in reached:
        errors.append(
            f"[{V4_REASON_EQUIVALENCE_ONLY}] 图谱中存在 G ⇒ … ⇒ reduced_subgoal 的回推路径（全部前提由 G 推出或为已知事实），"
            "reduced_subgoal 与 G 互推，只是等价改写"
        )
    scope = _current_budget()
    if scope is not None and scope.exhausted:
        errors.append(
            f"[{V4_REASON_STRUCTURAL_BUDGET}] 结构判定预算已耗尽（本次调用共享 {STRUCTURAL_CHECK_BUDGET_STEPS} 步），"
            "按 fail-closed 拦截：不认可为非平凡降难"
        )
    return errors


def verify_drop_evidence(
    evidence: Any,
    *,
    goal_statement: str,
    drop_kind: str,
    bridge_premise: str | None,
    theorem_index: dict[str, dict[str, Any]] | None,
    require_nontrivial_kind: bool,
    bridge_conclusion: str | None = None,
    known_facts: list[str] | None = None,
) -> list[str]:
    """独立核验 `difficulty_drop_evidence`；返回错误列表（空列表 = 通过）。

    口号/关键词字符串一律视为无效：证据必须是结构化对象，并且
    1. 与桥接本身绑定：`reduced_subgoal` 必须正是桥接结论 `bridge_conclusion`（缺失即 fail-closed）；
    2. `reduced_subgoal` 不得等价于/包含 G，也不得是 G 加前提的弱改写，且不得等于桥接前提；
    3. 每一步都能在 `theorem_index` 中逐条复核（索引应由图谱本身生成，如 `discover_routes`；
       若调用方自行伪造索引，本函数无法察觉，须由上游保证索引来源）；
    4. 每一步除上一环节结论外的其余前提必须属于 `known_facts`（已知事实/已证节点），
       且任何前提都不得等价于或包含 G（拒绝自引用定理与 `G ∧ True ⇒ G` 式包装定理）。
    """
    return _verify_drop_evidence(
        evidence,
        goal_statement=goal_statement,
        drop_kind=drop_kind,
        premise_norms=[normalize_statement_for_equivalence(bridge_premise)] if bridge_premise else [],
        conclusion_norm=normalize_statement_for_equivalence(bridge_conclusion) if bridge_conclusion else None,
        theorem_index=theorem_index,
        require_nontrivial_kind=require_nontrivial_kind,
        known_facts=known_facts,
    )


def _is_vacuous_mechanism(mech: str) -> bool:
    """最小信息量要求：去掉空话词（trivially/see above/n/a/ok …）后实义词不足即视为空泛。"""
    low = mech.lower()
    words = re.findall(r"[a-z][a-z0-9_]*", low)
    content = [w for w in words if len(w) >= 3 and w not in _MECHANISM_FILLER_WORDS]
    cjk_text = low
    for filler in _MECHANISM_CJK_FILLERS:
        cjk_text = cjk_text.replace(filler, "")
    cjk = len(re.findall(r"[\u4e00-\u9fff]", cjk_text))
    score = len(set(content)) + cjk // 2
    if score < _MECHANISM_MIN_CONTENT:
        return True
    text = " ".join(re.sub(r"[\W_]+", " ", low).split())
    return any(text == k for k in _TRIVIAL_MECHANISM_KEYWORDS)


def audit_bridge_lemmas(
    *,
    goal_statement: str,
    bridge_lemmas: list[dict[str, Any]],
    theorem_nodes: list[Any] | None = None,
    theorem_index: dict[str, Any] | None = None,
    known_facts: list[str] | None = None,
) -> list[dict[str, Any]]:
    """公开入口：索引只由 `theorem_nodes`（图谱源）内部重算（`bind_theorem_index`），调用方自报的
    `theorem_index` 仅作一致性比对；只给索引不给图谱源时按缺索引 fail-closed。判据见
    `audit_bridge_lemmas_trusted_index`。"""
    return audit_bridge_lemmas_trusted_index(
        goal_statement=goal_statement,
        bridge_lemmas=bridge_lemmas,
        theorem_index=bind_theorem_index(theorem_index, theorem_nodes),
        known_facts=known_facts,
    )


def audit_bridge_lemmas_trusted_index(**kwargs: Any) -> list[dict[str, Any]]:
    """见 `_audit_bridge_lemmas_trusted_index`；整个审计共享一个结构判定预算。"""
    with structural_check_scope(STRUCTURAL_CHECK_BUDGET_STEPS):
        return _audit_bridge_lemmas_trusted_index(**kwargs)


def _audit_bridge_lemmas_trusted_index(
    *,
    goal_statement: str,
    bridge_lemmas: list[dict[str, Any]],
    theorem_index: dict[str, dict[str, Any]] | None = None,
    known_facts: list[str] | None = None,
) -> list[dict[str, Any]]:
    """（内部）索引由调用方自行从图谱生成时使用，例如 `discover_routes`。逐条 V4 审计桥接引理，返回 `{lemma_id, trivial, reason_codes, reasons}` 明细。

    1. 桥接结论（`conclusion` 字段或陈述解析出的结论，支持 ⟶ ⊢ ⟸ ← if-then 等写法）等价于/包含 G
       或只是 G 加前提的弱改写：一律拦截，不论附带何种证据——真正的降难必须把桥接写成
       `F ⇒ reduced_subgoal`；
    2. 桥接前提等价于/包含 G：`direct_goal_equivalence`；
    3. 所有未闭合桥接：必须通过与桥接绑定的证据核验（`verify_drop_evidence`），否则
       `missing_drop_evidence`；子目标的正位置合取项落入 G 的等价核时追加
       `strengthened_goal_subgoal`，证据链无显式非弱化 implication 步骤时追加 `equivalence_only_reduction`；
    4. 其余（结论明显不同于 G）：要求合法 `difficulty_drop_kind` 与非空泛 `difficulty_drop_mechanism`
       （`trivial`/`direct`/`TODO` 等口号一律视为空泛，与 kind 无关）。
    """
    goal_node = parse_statement(goal_statement)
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
        stmt = str(lemma.get("statement") or "").strip()
        conclusion = str(lemma.get("conclusion") or "").strip()
        premise_raw = lemma.get("premise")
        premise = str(premise_raw).strip() if isinstance(premise_raw, str) and premise_raw.strip() else None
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

        if not stmt and not conclusion:
            add(V4_REASON_INVALID_LEMMA, "桥接缺少陈述与结论")
            results.append({"lemma_id": lid, "trivial": True, "reason_codes": codes, "reasons": reasons})
            continue

        stmt_node = parse_statement(stmt) if stmt else None
        conc_node = parse_statement(conclusion) if conclusion else None
        prem_nodes: list[Any] = []
        if premise is not None:
            pn = parse_statement(premise)
            if pn is not None:
                prem_nodes = list(pn[1]) if pn[0] == "and" else [pn]
        if stmt_node is not None and stmt_node[0] == "imp":
            if not prem_nodes:
                prem_nodes = list(stmt_node[1])
            if conc_node is None and not conclusion:
                conc_node = stmt_node[2]
        elif stmt_node is not None and conc_node is None and not conclusion:
            conc_node = stmt_node
        parse_failed = (bool(stmt) and stmt_node is None) or (bool(conclusion) and conc_node is None)

        if goal_node is None:
            # 目标本身无法解析：无法做任何结构判定，保守地一律拦截。
            add(V4_REASON_MISSING_DROP_EVIDENCE, "原目标 G 无法解析，V4 无法核验桥接（fail-closed）")
            results.append({"lemma_id": lid, "trivial": True, "reason_codes": codes, "reasons": reasons})
            continue

        prem_goal = any(_contains_goal_node(p, goal_node) for p in prem_nodes)
        conc_goal = (conc_node is not None and _contains_goal_node(conc_node, goal_node)) or (
            stmt_node is not None and _contains_goal_node(stmt_node, goal_node)
        )
        if parse_failed:
            raw_goal = normalize_statement_for_equivalence(goal_statement)
            for text in (stmt, conclusion):
                if text and raw_goal in normalize_statement_for_equivalence(text):
                    conc_goal = True

        if prem_goal:
            add(V4_REASON_DIRECT_GOAL_EQUIVALENCE, "桥接前提已等价于/包含原目标 G（G ⇒ … 循环/同义反复）")

        if conc_goal:
            if fwd_steps > 0:
                add(
                    V4_REASON_UNREDUCED_FORWARD_CHAIN,
                    f"正向推进 {fwd_steps} 步后桥接右侧仍等价于/包含原目标 G（F ⇒ G 空心归约）",
                )
            else:
                add(V4_REASON_DIRECT_GOAL_EQUIVALENCE, "桥接结论等价于/包含最终目标 G（S ⇒ G 空心归约）")
            add(
                V4_REASON_MISSING_DROP_EVIDENCE,
                "结论仍为 G：任何证据都不能为 F ⇒ G 背书，真正的降难须把桥接写成 F ⇒ reduced_subgoal",
            )
        else:
            resembles = parse_failed or conc_node is None or _content_atoms(goal_node) <= _content_atoms(conc_node)
            if not drop_mech:
                add(V4_REASON_MISSING_MECHANISM, "缺少 difficulty_drop_mechanism，无法证明该桥接实质降低了数学难度")
            elif _is_vacuous_mechanism(drop_mech):
                add(V4_REASON_VACUOUS_MECHANISM, f"difficulty_drop_mechanism 过于空泛 ({drop_mech!r})")
            if drop_kind not in VALID_DROP_KINDS:
                add(V4_REASON_MISSING_DROP_EVIDENCE, f"difficulty_drop_kind={drop_kind!r} 不是合法降难类别")
            # 所有未闭合桥接都必须附带与桥接绑定、可在图谱定理索引中逐条复核到 G 的证据；
            # 否则改名（goldbach_v2 n）/定义展开（∃ p q, …）即可绕过结论侧判等。
            ev_errors = _verify_drop_evidence(
                evidence,
                goal_statement=goal_statement,
                drop_kind=drop_kind,
                premise_norms=[_render(p) for p in prem_nodes],
                conclusion_norm=_render(conc_node) if conc_node is not None else None,
                theorem_index=theorem_index,
                # 第六轮：表面相近（原子超集）只是启发式，不再据此强制“非平凡类别标签”；
                # 是否为 G 的加强/改写由证据链上的结构判定（strengthened_goal_subgoal、
                # equivalence_only_reduction、显式非弱化 implication 步数）决定。
                require_nontrivial_kind=False,
                known_facts=known_facts,
            )
            if ev_errors:
                prefix = (
                    "结论与 G 表面相近（疑似弱改写），须提供与桥接绑定的可核验证据："
                    if resembles
                    else "未闭合桥接须提供与桥接绑定、可在图谱定理索引中复核到 G 的证据："
                )
                if any(e.startswith(f"[{V4_REASON_EQUIVALENCE_ONLY}]") for e in ev_errors):
                    add(V4_REASON_EQUIVALENCE_ONLY, "降难证据链只由可能等价改写/结构性弱化步骤构成")
                if any(e.startswith(f"[{V4_REASON_STRENGTHENED_GOAL}]") for e in ev_errors):
                    add(V4_REASON_STRENGTHENED_GOAL, "reduced_subgoal 是 G（或其等价核）的加强版")
                if any(e.startswith(f"[{V4_REASON_STRUCTURAL_BUDGET}]") for e in ev_errors):
                    add(V4_REASON_STRUCTURAL_BUDGET, "结构判定预算耗尽，fail-closed")
                add(V4_REASON_MISSING_DROP_EVIDENCE, prefix + "；".join(ev_errors))

        results.append({"lemma_id": lid, "trivial": bool(codes), "reason_codes": codes, "reasons": reasons})
    return results


def detect_trivial_bridge_reduction(
    *,
    goal_statement: str,
    bridge_lemmas: list[dict[str, Any]],
    theorem_index: dict[str, dict[str, Any]] | None = None,
    known_facts: list[str] | None = None,
    theorem_nodes: list[Any] | None = None,
) -> tuple[bool, list[str]]:
    """V4 反退化检查：拦截 `S ⇒ G` / 多步正向链 `F_k ⇒ G` 及其等价改写的空心桥接归约。

    判据见 `audit_bridge_lemmas`（宁可多拦截，不可漏拦截）。定理索引只由 `theorem_nodes`
    （图谱源）内部重算；只传 `theorem_index` 而不传图谱源时不信任其自报摘要，证据核验 fail-closed。
    返回 `(trivial_detected, reasons)`；原因文本以 `[reason_code]` 标注拦截类别。
    """
    audits = audit_bridge_lemmas(
        goal_statement=goal_statement,
        bridge_lemmas=bridge_lemmas,
        theorem_nodes=theorem_nodes,
        theorem_index=theorem_index,
        known_facts=known_facts,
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
    theorem_nodes: list[Any] | None = None,
) -> dict[str, Any]:
    """构建严格分离不可变 `claim` 与独立 `verifier_receipt` 的 `GoldbachRoute IR`。

    定理索引只由 `theorem_nodes`（图谱源）内部重算；另给的 `theorem_index` 必须是封装形态且与重算一致。
    只给索引不给图谱源直接拒绝（自报摘要无密钥，不可信）。
    """
    if theorem_index is not None and theorem_nodes is None:
        raise ValueError("theorem_index must be accompanied by theorem_nodes (graph source) to be recomputed")
    theorem_index = bind_theorem_index(theorem_index, theorem_nodes)
    claim = {
        "route_id": route_id.strip(),
        "proposal_id": proposal_id.strip(),
        "tactic_tag": tactic_tag,
        "goal_statement": goal_statement.strip(),
        "explicit_assumptions": sorted({a.strip() for a in explicit_assumptions if a.strip()}),
        "theorem_triples": theorem_triples,
        "bridge_lemmas": bridge_lemmas,
        "delta_claim": delta_claim.strip() if isinstance(delta_claim, str) and delta_claim.strip() else None,
        "theorem_index_sha256": theorem_index["index_sha256"] if theorem_index is not None else None,
    }
    claim_sha256 = sha256_hex(canonical_json_bytes(claim))

    trivial_hit, trivial_reasons = detect_trivial_bridge_reduction(
        goal_statement=goal_statement,
        bridge_lemmas=bridge_lemmas,
        theorem_index=theorem_index,
        theorem_nodes=theorem_nodes,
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
