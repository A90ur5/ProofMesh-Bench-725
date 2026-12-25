//! #35 Tier-1 静态语义抽取：把声明头拆成绑定变量、前提、let 绑定、量词与结论，并给出关系类别。
//!
//! 设计口径（与 `docs/SEMANTIC_RELATIONS_35.md` 一致）：
//! - 只读声明头（声明名之后、证明体之前），不读证明体；与既有 `signature` 字段相互独立，
//!   不改变图谱 schema v2 的任何既有字段。
//! - 关系只有三类：`explicit_implication`（声明类型本身就是“前提 ⇒ 结论”）、
//!   `equivalence`（结论顶层是 `↔`）、`unknown`（附原因码）。证明引用（`referenced_decls`）
//!   不是关系，由适配层单独标成 `proof_reference` 边。
//! - 不猜方向、不按命名习惯判前提：绑定变量的角色只在类型形态可判定时给出
//!   （逻辑连接词 / 关系符 / 已知谓词白名单 / 同文件声明的结果宇宙 / 作用域类型变量），
//!   否则记 `unknown` 并把整条记录降为 `partial`，关系一律 `unknown`。
//! - 合取、析取、蕴含、量词、实例参数、隐式约束、let 绑定一律原样保留；前提之间是合取，
//!   前提内部的 `∧`/`∨` 只记录结构，不拆成多条前提。
//! - 解析不了的结构报告原因码（`issues`），状态记 `unparsed`。

use crate::lexer::strip_lean_comments_and_strings;
use crate::scope::{
    clean_decl_name, is_valid_ident_start, split_first_word, split_in_prefix, strip_decl_modifiers,
    ParsedDecl, ASSUMPTION_PATTERNS,
};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashMap, HashSet};

/// 语义旁路文件 schema。
pub const SEMANTIC_INDEX_SCHEMA: &str = "pm-atlas/semantic-index/v1";
/// 静态抽取器版本（与图谱生成器版本分开：旁路不影响图谱条目）。
pub const SEMANTIC_EXTRACTOR: &str = "pm-atlas-semantic/0.1.0";

pub const SEMANTIC_RELATION_EXPLICIT_IMPLICATION: &str = "explicit_implication";
pub const SEMANTIC_RELATION_EQUIVALENCE: &str = "equivalence";
pub const SEMANTIC_RELATION_UNKNOWN: &str = "unknown";

pub const SEMANTIC_STATUS_PARSED: &str = "parsed";
pub const SEMANTIC_STATUS_PARTIAL: &str = "partial";
pub const SEMANTIC_STATUS_UNPARSED: &str = "unparsed";

const MAX_HEADER_LINES: usize = 400;

/// 单个声明头的声明行安全上限：超过即 `header_too_long`（fail-closed）。
const STATEMENT_KINDS: [&str; 3] = ["theorem", "lemma", "axiom"];

const OPEN_CHARS: [char; 5] = ['(', '{', '[', '⟨', '⦃'];
const CLOSE_CHARS: [char; 5] = [')', '}', ']', '⟩', '⦄'];

/// 多字符运算符（最长优先）。其余非标识符字符按单字符运算符处理。
const MULTI_OPS: &[&str] = &[
    "∃!", "⁻¹", ":=", "->", "=>", "<->", "<=>", "<=", ">=", "!=", "==", "::", "..", "...", "↔",
    "→", "←", "↦", "≃", "≈", "≡", "≤", "≥", "≠", "∧", "∨", "¬", "∀", "∃", "∈", "∉", "⊆", "⊂", "⊇",
    "⊃", "∣", "∤", "×", "⊕", "⨆", "⨅", "⋃", "⋂", "∑", "∏", "∫", "⊢", "⊨", "⟹", "⟶", "↑", "↓", "‖",
    "√", "·", "∘", "⊗", "≺", "≻", "⊏", "⊐", "⋆", "∗", "∥", "⧺", "⨁", "⨂", "⊔", "⊓", "⊎", "⋄", "△",
    "▽", "◁", "▷",
];

/// 顶层关系运算符：出现即说明该类型是命题。
const RELATION_OPS: &[&str] = &[
    "=", "≠", "<", "≤", ">", "≥", "∈", "∉", "⊆", "⊂", "⊇", "⊃", "∣", "∤", "≡", "≈", "≃", "!=",
    "<=", ">=", "⊢", "⊨",
];

/// 已知类型名白名单（绑定变量的类型头部命中即视为参数）。
const TYPE_WHITELIST: &[&str] = &[
    "Nat", "Int", "Rat", "Real", "ℕ", "ℤ", "ℚ", "ℝ", "Complex", "Bool", "String", "Char", "Unit",
    "PUnit", "List", "Array", "Option", "Fin", "Set", "Finset", "Multiset", "Prod", "Sum", "Sigma",
    "PSigma", "Subtype", "Quot", "ZMod", "ENNReal", "NNReal", "Type", "Sort", "Prop", "Function",
    "Except", "Ordering", "UInt8", "UInt16", "UInt32", "UInt64", "USize", "Float", "IO", "Id",
];

/// 已知命题值谓词白名单（Lean 核心 / Mathlib 稳定定义，返回 `Prop`）。
const PROP_HEAD_WHITELIST: &[&str] = &[
    "True",
    "False",
    "Nat.Prime",
    "Prime",
    "Even",
    "Odd",
    "Nat.Coprime",
    "Coprime",
    "Nat.Dvd",
    "Dvd",
    "Function.Injective",
    "Function.Surjective",
    "Function.Bijective",
    "Injective",
    "Surjective",
    "Bijective",
    "IsOpen",
    "IsClosed",
    "Measurable",
    "Continuous",
    "Monotone",
    "Antitone",
    "Finite",
    "Infinite",
    "Nonempty",
    "Subsingleton",
    "Irreflexive",
    "Reflexive",
    "Symmetric",
    "Transitive",
];

/// 顶层命令关键字：声明头之后出现这些词开头的非缩进行，说明声明头已经结束。
const COMMAND_KEYWORDS: &[&str] = &[
    "theorem",
    "lemma",
    "def",
    "abbrev",
    "axiom",
    "structure",
    "class",
    "inductive",
    "instance",
    "opaque",
    "example",
    "end",
    "namespace",
    "section",
    "variable",
    "variables",
    "open",
    "export",
    "universe",
    "universes",
    "import",
    "mutual",
    "set_option",
    "include",
    "omit",
    "attribute",
    "notation",
    "infix",
    "infixl",
    "infixr",
    "prefix",
    "postfix",
    "syntax",
    "macro",
    "macro_rules",
    "elab",
    "elab_rules",
    "initialize",
    "builtin_initialize",
    "declare_aesop_rule_sets",
    "noncomputable",
    "private",
    "protected",
    "partial",
    "unsafe",
    "scoped",
    "local",
    "public",
    "meta",
    "nonrec",
];

/// 解析问题（原因码 + 说明）。
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct SemanticIssue {
    pub code: String,
    pub detail: String,
}

/// 绑定变量。
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct SemanticBinder {
    pub names: Vec<String>,
    /// `explicit` / `implicit` / `instance` / `strict_implicit`。
    pub binder_kind: String,
    pub type_text: String,
    pub has_default: bool,
    /// `parameter` / `hypothesis` / `instance_constraint` / `unknown`。
    pub role: String,
    pub role_basis: String,
    /// `scope_variable` / `signature` / `type_arrow`。
    pub origin: String,
}

/// 前提（声明自身断言的假设；前提之间是合取）。
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct SemanticPremise {
    pub name: Option<String>,
    /// `binder`（`(h : P)`）/ `arrow`（`P → …` 的前件）/ `arrow_binder`（`(h : P) → …`）。
    pub form: String,
    pub text: String,
    /// `imp` / `iff` / `or` / `and` / `cmp` / `not` / `forall` / `exists` / `atomic` / `unknown`。
    pub connective: String,
    /// 顶层 `∧`/`∨`/`→`/`↔` 切出的片段（仅记录结构，不拆成多条前提）。
    pub parts: Vec<String>,
}

/// 类型区域里的 let 绑定。
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct SemanticLet {
    pub name: String,
    pub type_text: Option<String>,
    pub value_text: String,
}

/// 量词记录。
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct SemanticQuantifier {
    /// `forall` / `exists` / `exists_unique`。
    pub kind: String,
    pub binders_text: String,
    /// `type` / `premise:<i>` / `conclusion`。
    pub in_field: String,
}

/// 结论。
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct SemanticConclusion {
    pub text: String,
    pub connective: String,
    pub parts: Vec<String>,
}

/// 结构摘要。
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct SemanticStructure {
    pub premise_count: usize,
    pub premises_conjoined: bool,
    pub has_disjunction_in_premises: bool,
    pub instance_parameter_count: usize,
    pub implicit_parameter_count: usize,
    pub quantifier_count: usize,
    pub let_binding_count: usize,
}

/// 单条声明的语义记录。
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct SemanticRecord {
    pub status: String,
    pub issues: Vec<SemanticIssue>,
    /// 是否找到了证明体起点并完整取到声明头。
    pub header_complete: bool,
    /// 声明名之后的声明头全文（折叠空白）。
    pub header_text: String,
    /// 既有 `signature` 字段是否与本声明头不一致（例如在 `let` 处被截断）。
    pub legacy_signature_diverges: bool,
    pub binders: Vec<SemanticBinder>,
    pub premises: Vec<SemanticPremise>,
    pub let_bindings: Vec<SemanticLet>,
    pub quantifiers: Vec<SemanticQuantifier>,
    pub conclusion: Option<SemanticConclusion>,
    pub relation: String,
    pub relation_reason: String,
    pub structure: SemanticStructure,
}

impl SemanticRecord {
    fn empty() -> Self {
        Self {
            status: SEMANTIC_STATUS_UNPARSED.to_string(),
            issues: Vec::new(),
            header_complete: false,
            header_text: String::new(),
            legacy_signature_diverges: false,
            binders: Vec::new(),
            premises: Vec::new(),
            let_bindings: Vec::new(),
            quantifiers: Vec::new(),
            conclusion: None,
            relation: SEMANTIC_RELATION_UNKNOWN.to_string(),
            relation_reason: String::new(),
            structure: SemanticStructure {
                premise_count: 0,
                premises_conjoined: true,
                has_disjunction_in_premises: false,
                instance_parameter_count: 0,
                implicit_parameter_count: 0,
                quantifier_count: 0,
                let_binding_count: 0,
            },
        }
    }

    /// 解析失败时的记录（状态 `unparsed`，关系 `unknown`，附原因码）。
    pub fn unparsed(code: &str, detail: impl Into<String>) -> Self {
        let mut r = Self::empty();
        r.relation_reason = code.to_string();
        r.issues.push(SemanticIssue {
            code: code.to_string(),
            detail: detail.into(),
        });
        r
    }
}

/// 语义旁路里的一条记录（图谱条目 + 语义记录）。
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct SemanticIndexEntry {
    pub entry_id: String,
    pub slot_id: String,
    pub rel_path: String,
    pub line_no: u64,
    pub qualified_name: String,
    pub kind: String,
    pub file_sha256: String,
    #[serde(flatten)]
    pub record: SemanticRecord,
}

/// 语义旁路统计。
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct SemanticStats {
    pub total: u64,
    pub parsed: u64,
    pub partial: u64,
    pub unparsed: u64,
    pub explicit_implication: u64,
    pub equivalence: u64,
    pub unknown: u64,
    pub legacy_signature_diverges: u64,
    pub by_reason: BTreeMap<String, u64>,
}

/// 语义旁路文件（与同一趟索引产出的图谱绑定）。
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct SemanticIndex {
    pub schema: String,
    pub extractor: String,
    pub atlas_schema_version: u32,
    pub atlas_generator: String,
    pub atlas_entries_sha256: String,
    /// 语义载荷（`records`）的规范化摘要：sha256(serde_json::to_vec(&records))。
    /// 适配层必须复算并与此值比对，且 `records` 实际内容与摘要绑定，防止只改载荷不改定位。
    #[serde(default)]
    pub records_sha256: String,
    pub stats: SemanticStats,
    pub records: Vec<SemanticIndexEntry>,
}

/// 语义旁路的载荷摘要：对 `records` 的规范化 JSON 字节取 SHA-256。
pub fn semantic_records_sha256(records: &[SemanticIndexEntry]) -> String {
    use sha2::{Digest, Sha256};
    let bytes = serde_json::to_vec(records).unwrap_or_default();
    let digest = Sha256::digest(&bytes);
    let mut out = String::with_capacity(64);
    for b in digest {
        use std::fmt::Write;
        let _ = write!(&mut out, "{b:02x}");
    }
    out
}

/// 由记录汇总统计。
pub fn summarize(records: &[SemanticIndexEntry]) -> SemanticStats {
    let mut s = SemanticStats {
        total: records.len() as u64,
        ..SemanticStats::default()
    };
    for e in records {
        let r = &e.record;
        match r.status.as_str() {
            SEMANTIC_STATUS_PARSED => s.parsed += 1,
            SEMANTIC_STATUS_PARTIAL => s.partial += 1,
            _ => s.unparsed += 1,
        }
        match r.relation.as_str() {
            SEMANTIC_RELATION_EXPLICIT_IMPLICATION => s.explicit_implication += 1,
            SEMANTIC_RELATION_EQUIVALENCE => s.equivalence += 1,
            _ => s.unknown += 1,
        }
        if r.legacy_signature_diverges {
            s.legacy_signature_diverges += 1;
        }
        let key = format!("{}:{}", r.status, r.relation_reason);
        *s.by_reason.entry(key).or_insert(0) += 1;
    }
    s
}

// ---------------------------------------------------------------------------
// 词法
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum TokKind {
    Ident,
    Number,
    Op,
    Open,
    Close,
}

#[derive(Debug, Clone)]
struct Tok {
    kind: TokKind,
    text: String,
    depth: i32,
    start: usize,
    end: usize,
}

fn is_ident_start(c: char) -> bool {
    c.is_alphabetic() || c == '_' || c == '«'
}

fn is_ident_continue(c: char) -> bool {
    c.is_alphanumeric()
        || c == '_'
        || c == '\''
        || c == '!'
        || c == '?'
        || c == '»'
        || ('\u{2080}'..='\u{209C}').contains(&c)
}

fn tokenize(text: &str) -> Vec<Tok> {
    let chars: Vec<(usize, char)> = text.char_indices().collect();
    let mut toks = Vec::new();
    let mut depth = 0i32;
    let mut i = 0usize;
    while i < chars.len() {
        let (b, c) = chars[i];
        if c.is_whitespace() {
            i += 1;
            continue;
        }
        if OPEN_CHARS.contains(&c) {
            toks.push(Tok {
                kind: TokKind::Open,
                text: c.to_string(),
                depth,
                start: b,
                end: b + c.len_utf8(),
            });
            depth += 1;
            i += 1;
            continue;
        }
        if CLOSE_CHARS.contains(&c) {
            depth = (depth - 1).max(0);
            toks.push(Tok {
                kind: TokKind::Close,
                text: c.to_string(),
                depth,
                start: b,
                end: b + c.len_utf8(),
            });
            i += 1;
            continue;
        }
        if is_ident_start(c) {
            let mut end = i + 1;
            let mut in_quote = c == '«';
            while end < chars.len() {
                let d = chars[end].1;
                let ok = if in_quote {
                    d != '»' && d != '\n'
                } else {
                    is_ident_continue(d)
                        || d == '«'
                        || (d == '.' && end + 1 < chars.len() && is_ident_start(chars[end + 1].1))
                };
                if !ok {
                    break;
                }
                if d == '«' {
                    in_quote = true;
                } else if d == '»' {
                    in_quote = false;
                }
                end += 1;
            }
            let e = chars[end - 1].0 + chars[end - 1].1.len_utf8();
            toks.push(Tok {
                kind: TokKind::Ident,
                text: text[b..e].to_string(),
                depth,
                start: b,
                end: e,
            });
            i = end;
            continue;
        }
        if c.is_ascii_digit() {
            let mut end = i + 1;
            while end < chars.len() {
                let d = chars[end].1;
                if d.is_alphanumeric()
                    || d == '_'
                    || (d == '.' && end + 1 < chars.len() && chars[end + 1].1.is_ascii_digit())
                {
                    end += 1;
                } else {
                    break;
                }
            }
            let e = chars[end - 1].0 + chars[end - 1].1.len_utf8();
            toks.push(Tok {
                kind: TokKind::Number,
                text: text[b..e].to_string(),
                depth,
                start: b,
                end: e,
            });
            i = end;
            continue;
        }
        let op = MULTI_OPS
            .iter()
            .find(|op| text[b..].starts_with(**op))
            .map(|op| (*op).to_string())
            .unwrap_or_else(|| c.to_string());
        let n = op.chars().count();
        toks.push(Tok {
            kind: TokKind::Op,
            text: op,
            depth,
            start: b,
            end: b + c.len_utf8() * n,
        });
        i += n;
    }
    toks
}

fn normalize_ws(s: &str) -> String {
    s.split_whitespace().collect::<Vec<_>>().join(" ")
}

/// 与 [`text_between`] 相同，但保留换行与缩进（首行按起始列补空格，使列号与源码一致），
/// 供依赖排版规则的判定（类型里的 `let`）使用。
fn text_between_raw(lines: &[&str], a: Pos, b: Pos) -> String {
    if b.line < a.line || (b.line == a.line && b.col <= a.col) {
        return String::new();
    }
    let mut out = String::new();
    let last = b.line.min(lines.len().saturating_sub(1));
    for (li, line) in lines.iter().enumerate().take(last + 1).skip(a.line) {
        let s = if li == a.line { snap(line, a.col) } else { 0 };
        let e = if li == b.line {
            snap(line, b.col)
        } else {
            line.len()
        };
        let piece = line.get(s..e).unwrap_or("");
        if li == a.line {
            for _ in 0..a.col {
                out.push(' ');
            }
        }
        out.push_str(piece.trim_end());
        if li != last {
            out.push('\n');
        }
    }
    out
}

/// 类型文本以 `let` 开头时，按排版规则（值延续到缩进更深的后续行；缩进不深于 `let` 的行是类型主体）
/// 或同一行的 `;` 取出主体。只用于判定角色；产物里的类型文本仍保留完整 `let`。
fn body_after_leading_lets(text: &str) -> Option<String> {
    let lines: Vec<&str> = text.split('\n').collect();
    let mut i = 0usize;
    while i < lines.len() && lines[i].trim().is_empty() {
        i += 1;
    }
    #[allow(clippy::never_loop)]
    loop {
        if i >= lines.len() {
            return None;
        }
        let line = lines[i];
        let let_col = line.len() - line.trim_start().len();
        let t = line.trim_start();
        if !(t == "let" || t.starts_with("let ")) {
            return Some(lines[i..].join("\n"));
        }
        let assign = t.find(":=")?;
        let after = &t[assign + 2..];
        let toks = tokenize(after);
        if let Some(semi) = toks.iter().find(|x| x.depth == 0 && x.text == ";") {
            let mut rest = after[semi.end..].to_string();
            for l in &lines[i + 1..] {
                rest.push('\n');
                rest.push_str(l);
            }
            return Some(rest);
        }
        let mut j = i + 1;
        while j < lines.len() {
            let l = lines[j].trim_end();
            if l.trim().is_empty() {
                j += 1;
                continue;
            }
            let indent = l.len() - l.trim_start().len();
            if indent <= let_col {
                return Some(lines[j..].join("\n"));
            }
            j += 1;
        }
        return None;
    }
}

// ---------------------------------------------------------------------------
// 类型形态判定
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Universe {
    Prop,
    Type,
    Unknown,
}

#[derive(Debug, Clone, Default)]
struct ClassCtx {
    /// 同文件声明：名字 → 结果宇宙。
    decls: HashMap<String, Universe>,
    /// 末段名 → 结果宇宙（`None` 表示同名多个声明，无法唯一确定）。
    last: HashMap<String, Option<Universe>>,
    /// 已知是类型的变量名（`{R : Type}`、`(α : Type _)`）。
    type_vars: HashSet<String>,
    /// 已知是命题的变量名（`(P : Prop)`）。
    prop_vars: HashSet<String>,
}

impl ClassCtx {
    fn lookup_decl(&self, name: &str) -> Option<Universe> {
        if let Some(u) = self.decls.get(name) {
            return Some(*u);
        }
        let last = name.rsplit('.').next().unwrap_or(name);
        match self.last.get(last) {
            Some(Some(u)) => Some(*u),
            _ => None,
        }
    }

    fn register_decl(&mut self, name: &str, u: Universe) {
        self.decls.insert(name.to_string(), u);
        let last = name.rsplit('.').next().unwrap_or(name).to_string();
        let slot = self.last.entry(last).or_insert(Some(u));
        if *slot != Some(u) {
            *slot = None;
        }
    }
}

fn strip_root(name: &str) -> &str {
    name.strip_prefix("_root_.").unwrap_or(name)
}

fn is_assumption_name(name: &str) -> bool {
    let segments: Vec<&str> = name.split('.').collect();
    ASSUMPTION_PATTERNS.iter().any(|&(_, needles)| {
        needles
            .iter()
            .any(|&needle| name == needle || segments.contains(&needle))
    })
}

fn in_whitelist(list: &[&str], name: &str) -> bool {
    let last = name.rsplit('.').next().unwrap_or(name);
    list.contains(&name) || list.contains(&last)
}

fn is_forall_token(t: &Tok) -> bool {
    t.depth == 0 && (t.text == "∀" || (t.kind == TokKind::Ident && t.text == "forall"))
}

fn is_iff_token(t: &Tok) -> bool {
    t.depth == 0
        && (t.text == "↔"
            || t.text == "<->"
            || t.text == "<=>"
            || (t.kind == TokKind::Ident && t.text == "Iff"))
}

fn is_arrow_token(t: &Tok) -> bool {
    t.depth == 0 && (t.text == "→" || t.text == "->")
}

/// `text` 是否只由若干绑定变量组构成（`(x : T) {y : U} [C]`）。
fn is_binder_only(text: &str) -> bool {
    let toks = tokenize(text);
    if toks.len() < 2 {
        return false;
    }
    toks[0].kind == TokKind::Open
        && toks[toks.len() - 1].kind == TokKind::Close
        && toks[1..toks.len() - 1].iter().all(|t| t.depth >= 1)
}

fn starts_with_forall(text: &str) -> bool {
    tokenize(text).first().map(is_forall_token).unwrap_or(false)
}

/// 判定一段类型文本是命题、类型还是无法判定，并给出依据。
fn classify_type(text: &str, ctx: &ClassCtx) -> (Universe, String) {
    let toks = tokenize(text);
    if toks.is_empty() {
        return (Universe::Unknown, "empty_type".to_string());
    }
    let first = &toks[0];
    if first.kind == TokKind::Ident && first.text == "let" {
        return match body_after_leading_lets(text) {
            Some(body) => {
                let (u, b) = classify_type(&body, ctx);
                (u, format!("let_in_type:{b}"))
            }
            None => (Universe::Unknown, "let_in_type_unsplittable".to_string()),
        };
    }
    if first.kind == TokKind::Ident
        && matches!(
            first.text.as_str(),
            "fun" | "match" | "if" | "have" | "show" | "by" | "do" | "sorry" | "admit"
        )
    {
        return (
            Universe::Unknown,
            format!("unsupported_head:{}", first.text),
        );
    }
    if toks
        .iter()
        .any(|t| t.depth == 0 && (t.text == "←" || t.text == "<-"))
    {
        return (Universe::Unknown, "reverse_arrow_unsupported".to_string());
    }
    if let Some(t) = toks.iter().find(|t| is_arrow_token(t)) {
        let lhs = text[..t.start].trim();
        let rhs = text[t.end..].trim();
        let dep = is_binder_only(lhs) || starts_with_forall(lhs);
        let (u, _) = if dep {
            classify_type(rhs, ctx)
        } else {
            classify_type(lhs, ctx)
        };
        return match (dep, u) {
            (true, Universe::Prop) => (Universe::Prop, "dependent_arrow_to_prop".to_string()),
            (true, Universe::Type) => (Universe::Type, "dependent_arrow_to_type".to_string()),
            (true, Universe::Unknown) => (
                Universe::Unknown,
                "dependent_arrow_body_unknown".to_string(),
            ),
            (false, Universe::Prop) => (Universe::Prop, "arrow_of_prop".to_string()),
            (false, Universe::Type) => (Universe::Type, "function_type".to_string()),
            (false, Universe::Unknown) => (Universe::Unknown, "arrow_domain_unknown".to_string()),
        };
    }
    if is_forall_token(first) {
        match toks.iter().find(|t| t.depth == 0 && t.text == ",") {
            Some(c) => {
                let body = text[c.end..].trim();
                return match classify_type(body, ctx).0 {
                    Universe::Prop => (Universe::Prop, "forall_prop".to_string()),
                    Universe::Type => (Universe::Type, "forall_type".to_string()),
                    Universe::Unknown => (Universe::Unknown, "forall_body_unknown".to_string()),
                };
            }
            None => return (Universe::Unknown, "forall_without_comma".to_string()),
        }
    }
    let is_op = |t: &Tok, s: &str| t.kind == TokKind::Op && t.text == s;
    let is_word = |t: &Tok, s: &str| t.kind == TokKind::Ident && t.text == s;
    if is_op(first, "∃") || is_op(first, "∃!") || is_word(first, "Exists") {
        return (Universe::Prop, "exists".to_string());
    }
    if is_op(first, "¬") || is_word(first, "Not") {
        return (Universe::Prop, "not".to_string());
    }
    if toks.iter().any(is_iff_token) {
        return (Universe::Prop, "iff".to_string());
    }
    if toks
        .iter()
        .any(|t| t.depth == 0 && (is_op(t, "∧") || is_op(t, "∨")))
    {
        return (Universe::Prop, "and_or".to_string());
    }
    if toks
        .iter()
        .any(|t| t.depth == 0 && t.kind == TokKind::Op && RELATION_OPS.contains(&t.text.as_str()))
    {
        return (Universe::Prop, "relation".to_string());
    }
    if first.kind == TokKind::Ident {
        let name = strip_root(&first.text);
        if ctx.prop_vars.contains(name) {
            return (Universe::Prop, "prop_variable".to_string());
        }
        if ctx.type_vars.contains(name) {
            return (Universe::Type, "type_variable".to_string());
        }
        if let Some(u) = ctx.lookup_decl(name) {
            let basis = match u {
                Universe::Prop => "file_decl_prop",
                Universe::Type => "file_decl_type",
                Universe::Unknown => "file_decl_unknown",
            };
            return (u, format!("{basis}:{name}"));
        }
        if is_assumption_name(name) {
            return (Universe::Prop, format!("assumption_tag:{name}"));
        }
        if in_whitelist(PROP_HEAD_WHITELIST, name) {
            return (Universe::Prop, format!("whitelist_prop:{name}"));
        }
        if in_whitelist(TYPE_WHITELIST, name) {
            return (Universe::Type, format!("whitelist_type:{name}"));
        }
        return (Universe::Unknown, format!("unrecognized_head:{name}"));
    }
    (Universe::Unknown, "unsupported_head".to_string())
}

/// 声明结果类型的宇宙（用于同文件声明表）：`Prop` / `Type` / `Sort` 直接判定，
/// 箭头类型按余定义域判定（`Nat → Nat → Prop` 是命题值谓词）。
fn classify_result(text: &str, ctx: &ClassCtx) -> Universe {
    let mut t = text.trim();
    loop {
        let toks = tokenize(t);
        if !toks.first().map(is_forall_token).unwrap_or(false) {
            break;
        }
        match toks.iter().find(|x| x.depth == 0 && x.text == ",") {
            Some(c) => t = t[c.end..].trim(),
            None => return Universe::Unknown,
        }
    }
    let toks = tokenize(t);
    let mut start = 0usize;
    for tok in &toks {
        if is_arrow_token(tok) {
            start = tok.end;
        }
    }
    let last = t[start..].trim();
    if last == "Prop" {
        return Universe::Prop;
    }
    if last == "Type"
        || last == "Sort"
        || last.starts_with("Type ")
        || last.starts_with("Sort ")
        || last.starts_with("Type*")
    {
        return Universe::Type;
    }
    classify_type(last, ctx).0
}

/// 顶层结构：返回（连接词, 顶层片段）。
fn structure_of(text: &str) -> (String, Vec<String>) {
    let toks = tokenize(text);
    if toks.is_empty() {
        return ("unknown".to_string(), Vec::new());
    }
    let split_at = |pred: &dyn Fn(&Tok) -> bool| -> Option<Vec<String>> {
        let cuts: Vec<&Tok> = toks.iter().filter(|t| t.depth == 0 && pred(t)).collect();
        if cuts.is_empty() {
            return None;
        }
        let mut parts = Vec::new();
        let mut start = 0usize;
        for c in &cuts {
            parts.push(text[start..c.start].trim().to_string());
            start = c.end;
        }
        parts.push(text[start..].trim().to_string());
        Some(parts.into_iter().filter(|p| !p.is_empty()).collect())
    };
    if let Some(p) = split_at(&is_arrow_token) {
        return ("imp".to_string(), p);
    }
    if let Some(p) = split_at(&is_iff_token) {
        return ("iff".to_string(), p);
    }
    if let Some(p) = split_at(&|t: &Tok| t.kind == TokKind::Op && t.text == "∨") {
        return ("or".to_string(), p);
    }
    if let Some(p) = split_at(&|t: &Tok| t.kind == TokKind::Op && t.text == "∧") {
        return ("and".to_string(), p);
    }
    let first = &toks[0];
    let is_op = |s: &str| first.kind == TokKind::Op && first.text == s;
    let is_word = |s: &str| first.kind == TokKind::Ident && first.text == s;
    if is_op("¬") || is_word("Not") {
        return ("not".to_string(), Vec::new());
    }
    if is_forall_token(first) {
        return ("forall".to_string(), Vec::new());
    }
    if is_op("∃") || is_op("∃!") || is_word("Exists") {
        return ("exists".to_string(), Vec::new());
    }
    if toks
        .iter()
        .any(|t| t.depth == 0 && t.kind == TokKind::Op && RELATION_OPS.contains(&t.text.as_str()))
    {
        return ("cmp".to_string(), Vec::new());
    }
    if first.kind == TokKind::Ident {
        return ("atomic".to_string(), Vec::new());
    }
    ("unknown".to_string(), Vec::new())
}

/// 记录一段文本里的量词（任意深度）。
fn collect_quantifiers(text: &str, in_field: &str, out: &mut Vec<SemanticQuantifier>) {
    let toks = tokenize(text);
    for (i, t) in toks.iter().enumerate() {
        let kind = match (t.kind, t.text.as_str()) {
            (TokKind::Op, "∀") => "forall",
            (TokKind::Ident, "forall") | (TokKind::Ident, "Forall") => "forall",
            (TokKind::Op, "∃") => "exists",
            (TokKind::Op, "∃!") => "exists_unique",
            (TokKind::Ident, "Exists") => "exists",
            _ => continue,
        };
        let end = toks[i + 1..]
            .iter()
            .find(|x| x.depth == t.depth && x.text == ",")
            .map(|x| x.start)
            .unwrap_or(text.len());
        let binders_text = normalize_ws(&text[t.end..end]);
        let q = SemanticQuantifier {
            kind: kind.to_string(),
            binders_text,
            in_field: in_field.to_string(),
        };
        if !out.contains(&q) {
            out.push(q);
        }
    }
}

// ---------------------------------------------------------------------------
// 绑定变量
// ---------------------------------------------------------------------------

fn binder_kind_of(open: char) -> &'static str {
    match open {
        '{' => "implicit",
        '[' => "instance",
        '⦃' => "strict_implicit",
        _ => "explicit",
    }
}

/// 把绑定变量区域切成若干组（`(...)` / `{...}` / `[...]` / `⦃...⦄`），返回（开括号, 组内文本）。
fn parse_binder_groups(text: &str) -> Result<Vec<(char, String)>, String> {
    let toks = tokenize(text);
    let mut groups = Vec::new();
    let mut i = 0usize;
    while i < toks.len() {
        let t = &toks[i];
        if t.kind != TokKind::Open || t.depth != 0 {
            return Err(format!("unexpected token in binder region: {:?}", t.text));
        }
        let mut depth = 0i32;
        let mut j = i;
        let mut close = None;
        while j < toks.len() {
            match toks[j].kind {
                TokKind::Open => depth += 1,
                TokKind::Close => {
                    depth -= 1;
                    if depth == 0 {
                        close = Some(j);
                        break;
                    }
                }
                _ => {}
            }
            j += 1;
        }
        let close = close.ok_or_else(|| "unbalanced binder group".to_string())?;
        let open = t.text.chars().next().unwrap_or('(');
        let inner = text[t.end..toks[close].start].to_string();
        groups.push((open, inner));
        i = close + 1;
    }
    Ok(groups)
}

struct BinderParsed {
    open: char,
    names: Vec<String>,
    type_text: String,
    /// 未折叠空白的类型文本（保留换行与缩进），只用于角色判定。
    type_raw: String,
    has_default: bool,
}

fn parse_binder_inner(open: char, inner: &str) -> Result<BinderParsed, String> {
    let toks = tokenize(inner);
    let colon = toks
        .iter()
        .position(|t| t.depth == 0 && t.kind == TokKind::Op && t.text == ":");
    // 第一个顶层 `:=` 只有在它之前没有顶层 `let` 时才是默认值（`(x : T := d)`）；
    // `let w := v` 里的 `:=` 属于类型本身，不能把类型截断。
    let mut assign = None;
    let mut saw_let = false;
    for (i, t) in toks.iter().enumerate() {
        if colon.map(|c| i <= c).unwrap_or(true) || t.depth != 0 {
            continue;
        }
        if t.kind == TokKind::Ident && t.text == "let" {
            saw_let = true;
        }
        if t.kind == TokKind::Op && t.text == ":=" && !saw_let {
            assign = Some(i);
            break;
        }
    }
    let (names_end, type_start, type_end, has_default) = match (colon, assign) {
        (Some(c), a) => (
            toks[c].start,
            toks[c].end,
            a.map(|x| toks[x].start).unwrap_or(inner.len()),
            a.is_some(),
        ),
        (None, _) => (inner.len(), inner.len(), inner.len(), false),
    };
    let mut names = Vec::new();
    for t in &toks {
        if t.start >= names_end {
            break;
        }
        if t.kind != TokKind::Ident {
            return Err(format!(
                "binder names must be identifiers, got {:?}",
                t.text
            ));
        }
        names.push(t.text.clone());
    }
    let (type_raw, type_text) = if type_start < type_end {
        (
            inner[type_start..type_end].to_string(),
            normalize_ws(&inner[type_start..type_end]),
        )
    } else {
        (String::new(), String::new())
    };
    Ok(BinderParsed {
        open,
        names,
        type_text,
        type_raw,
        has_default,
    })
}

fn declare_universe_names(type_text: &str, names: &[String], ctx: &mut ClassCtx) {
    let t = type_text.trim();
    let is_type = t == "Type"
        || t == "Sort"
        || t.starts_with("Type ")
        || t.starts_with("Sort ")
        || t.starts_with("Type*");
    if is_type {
        for n in names {
            if n != "_" {
                ctx.type_vars.insert(n.clone());
            }
        }
    } else if t == "Prop" {
        for n in names {
            if n != "_" {
                ctx.prop_vars.insert(n.clone());
            }
        }
    }
}

fn make_binder(parsed: &BinderParsed, origin: &str, ctx: &mut ClassCtx) -> SemanticBinder {
    let (role, basis) = if parsed.type_text.is_empty() {
        ("unknown".to_string(), "untyped_binder".to_string())
    } else {
        let (u, b) = classify_type(&parsed.type_raw, ctx);
        let role = match u {
            Universe::Prop => "hypothesis",
            Universe::Type => {
                if parsed.open == '[' {
                    "instance_constraint"
                } else {
                    "parameter"
                }
            }
            Universe::Unknown => "unknown",
        };
        (role.to_string(), b)
    };
    declare_universe_names(&parsed.type_text, &parsed.names, ctx);
    SemanticBinder {
        names: parsed.names.clone(),
        binder_kind: binder_kind_of(parsed.open).to_string(),
        type_text: parsed.type_text.clone(),
        has_default: parsed.has_default,
        role,
        role_basis: basis,
        origin: origin.to_string(),
    }
}

fn premise_of(name: Option<String>, form: &str, text: &str) -> SemanticPremise {
    let (connective, parts) = structure_of(text);
    SemanticPremise {
        name,
        form: form.to_string(),
        text: text.to_string(),
        connective,
        parts,
    }
}

// ---------------------------------------------------------------------------
// 声明头定位
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct Pos {
    line: usize,
    col: usize,
}

fn snap(line: &str, i: usize) -> usize {
    let mut i = i.min(line.len());
    while i > 0 && !line.is_char_boundary(i) {
        i -= 1;
    }
    i
}

/// 取原文（未屏蔽注释的 `normalized` 行）在两个位置之间的文本，逐行去首尾空白后折叠。
fn text_between(lines: &[&str], a: Pos, b: Pos) -> String {
    if b.line < a.line || (b.line == a.line && b.col <= a.col) {
        return String::new();
    }
    let mut out = String::new();
    let last = b.line.min(lines.len().saturating_sub(1));
    for (li, line) in lines.iter().enumerate().take(last + 1).skip(a.line) {
        let s = if li == a.line { snap(line, a.col) } else { 0 };
        let e = if li == b.line {
            snap(line, b.col)
        } else {
            line.len()
        };
        let piece = line.get(s..e).unwrap_or("").trim();
        if !piece.is_empty() {
            if !out.is_empty() {
                out.push(' ');
            }
            out.push_str(piece);
        }
    }
    normalize_ws(&out)
}

struct DeclHead {
    kw: String,
    name: String,
    /// 声明名结束处的字节列。
    col: usize,
}

/// 在一行里定位声明关键字与声明名（与 `scope.rs` 的前缀链处理一致）。
fn find_decl_head(line: &str) -> Option<DeclHead> {
    let mut cur = line.trim_end();
    loop {
        let s = strip_decl_modifiers(cur);
        let (kw, rest) = split_first_word(s)?;
        match kw {
            "open" | "export" => {
                let cleaned = rest.strip_prefix("scoped ").unwrap_or(rest);
                match split_in_prefix(cleaned) {
                    Some((_, rem)) if !rem.is_empty() => {
                        cur = rem;
                        continue;
                    }
                    _ => return None,
                }
            }
            "set_option" | "include" | "omit" => match split_in_prefix(rest) {
                Some((_, rem)) if !rem.is_empty() => {
                    cur = rem;
                    continue;
                }
                _ => return None,
            },
            "theorem" | "lemma" | "def" | "abbrev" | "axiom" | "structure" | "class"
            | "inductive" | "instance" | "opaque" => {
                let mut kw_eff = kw;
                let mut rest = rest;
                if kw == "class" {
                    if let Some(("inductive", r)) = split_first_word(rest) {
                        kw_eff = "inductive";
                        rest = r;
                    }
                }
                if kw == "instance" && rest.starts_with('(') {
                    let chars: Vec<(usize, char)> = rest.char_indices().collect();
                    let mut depth = 0i32;
                    let mut close = None;
                    for (i, &(_, c)) in chars.iter().enumerate() {
                        match c {
                            '(' => depth += 1,
                            ')' => {
                                depth -= 1;
                                if depth == 0 {
                                    close = Some(i);
                                    break;
                                }
                            }
                            _ => {}
                        }
                    }
                    let close = close?;
                    rest = rest[chars[close].0 + 1..].trim_start();
                }
                let (raw_name, _) = split_first_word(rest)?;
                if !is_valid_ident_start(raw_name) {
                    return None;
                }
                let name = clean_decl_name(raw_name);
                if name.is_empty() {
                    return None;
                }
                let col = line.len() - rest.len() + name.len();
                return Some(DeclHead {
                    kw: kw_eff.to_string(),
                    name,
                    col,
                });
            }
            _ => return None,
        }
    }
}

fn starts_new_command(line: &str) -> bool {
    let t = line.trim_start();
    if t.len() == line.len() {
        // 非缩进行才可能是新命令。
    } else {
        return false;
    }
    let Some(first) = t.chars().next() else {
        return false;
    };
    if first == '#' || t.starts_with("@[") {
        return true;
    }
    if !(first.is_alphabetic() || first == '_' || first == '«') {
        return false;
    }
    let word = split_first_word(t).map(|(w, _)| w).unwrap_or("");
    COMMAND_KEYWORDS.contains(&word)
}

/// 行首 `|` 是否是模式匹配分支（深度 0 处先出现 `=>`）。
fn line_has_top_level_fat_arrow(t: &str) -> bool {
    let chars: Vec<(usize, char)> = t.char_indices().collect();
    let mut depth = 0i32;
    let mut i = 0usize;
    while i < chars.len() {
        let (b, c) = chars[i];
        match c {
            '(' | '{' | '[' | '⟨' | '⦃' => depth += 1,
            ')' | '}' | ']' | '⟩' | '⦄' if depth > 0 => depth -= 1,
            _ => {}
        }
        if depth == 0 {
            if t[b..].starts_with("=>") {
                return true;
            }
            if t[b..].starts_with(":=") {
                return false;
            }
        }
        i += 1;
    }
    false
}

#[derive(Debug, Clone)]
struct LetLoc {
    kw_pos: Pos,
    col: usize,
    name: String,
    type_colon: Option<Pos>,
    assign: Option<Pos>,
    value_start: Option<Pos>,
    value_end: Option<Pos>,
}

struct HeaderLoc {
    type_colon: Option<Pos>,
    type_start: Option<Pos>,
    header_end: Pos,
    body_found: bool,
    lets: Vec<LetLoc>,
    depth_at_end: i32,
    issues: Vec<SemanticIssue>,
}

fn issue(code: &str, detail: impl Into<String>) -> SemanticIssue {
    SemanticIssue {
        code: code.to_string(),
        detail: detail.into(),
    }
}

/// 从声明名之后扫描到证明体起点（或声明头结束），同时记录类型区域里的 let 绑定。
fn scan_header(m: &[&str], start_line: usize, after_name: Pos) -> HeaderLoc {
    let mut depth = 0i32;
    let mut in_type = false;
    let mut type_colon = None;
    let mut type_start = None;
    let mut lets: Vec<LetLoc> = Vec::new();
    let mut cur_let: Option<usize> = None;
    let mut cur_let_has_value = false;
    // 当前 let 值内部嵌套的 `let` 层数（`let x := let y := 1; y`）。
    let mut nested_lets = 0i32;
    let mut body_found = false;
    let mut issues: Vec<SemanticIssue> = Vec::new();
    let mut header_end = Pos {
        line: start_line,
        col: m[start_line].len(),
    };
    let mut last_line = start_line;

    'outer: for li in start_line..m.len() {
        if li - start_line > MAX_HEADER_LINES {
            issues.push(issue(
                "header_too_long",
                format!("声明头超过 {MAX_HEADER_LINES} 行，按 fail-closed 不再解析"),
            ));
            header_end = Pos {
                line: last_line,
                col: m[last_line].len(),
            };
            break;
        }
        let line = m[li];
        let col = if li == start_line { after_name.col } else { 0 };
        if li > start_line {
            let t = line.trim_start();
            if t.is_empty() {
                continue;
            }
            let indent = line.len() - t.len();
            if depth == 0 {
                if let Some(k) = cur_let {
                    if cur_let_has_value && indent <= lets[k].col {
                        lets[k].value_end = Some(Pos { line: li, col: 0 });
                        cur_let = None;
                        cur_let_has_value = false;
                        nested_lets = 0;
                    }
                }
                if starts_new_command(line) {
                    header_end = Pos {
                        line: last_line,
                        col: m[last_line].len(),
                    };
                    break;
                }
                if t.starts_with('|') && !t.starts_with("||") && line_has_top_level_fat_arrow(t) {
                    body_found = true;
                    header_end = Pos {
                        line: li,
                        col: indent,
                    };
                    break;
                }
            }
            last_line = li;
        }
        let chars: Vec<(usize, char)> = line.char_indices().collect();
        let mut ci = chars.partition_point(|&(b, _)| b < col);
        while ci < chars.len() {
            let (b, ch) = chars[ci];
            match ch {
                '(' | '{' | '[' | '⟨' | '⦃' => depth += 1,
                ')' | '}' | ']' | '⟩' | '⦄' => {
                    if depth > 0 {
                        depth -= 1;
                    }
                }
                ':' if depth == 0 && line[b..].starts_with(":=") => {
                    if let (true, Some(k)) = (in_type, cur_let) {
                        if !cur_let_has_value {
                            lets[k].assign = Some(Pos { line: li, col: b });
                            lets[k].value_start = Some(Pos {
                                line: li,
                                col: b + 2,
                            });
                            cur_let_has_value = true;
                            ci += 2;
                            continue;
                        }
                        // 嵌套在值里的 let：属于值文本，不单独抽取。
                    } else {
                        body_found = true;
                        header_end = Pos { line: li, col: b };
                        break 'outer;
                    }
                }
                ':' if depth == 0 => {
                    if !in_type {
                        in_type = true;
                        type_colon = Some(Pos { line: li, col: b });
                        type_start = Some(Pos {
                            line: li,
                            col: b + 1,
                        });
                    } else if let Some(k) = cur_let {
                        if !cur_let_has_value {
                            lets[k].type_colon = Some(Pos {
                                line: li,
                                col: b + 1,
                            });
                        }
                    }
                }
                ';' if depth == 0 && in_type => {
                    if let Some(k) = cur_let {
                        if cur_let_has_value {
                            if nested_lets > 0 {
                                nested_lets -= 1;
                            } else {
                                lets[k].value_end = Some(Pos { line: li, col: b });
                                cur_let = None;
                                cur_let_has_value = false;
                            }
                        }
                    }
                }
                c if depth == 0 && (c.is_alphabetic() || c == '_') => {
                    let prev_ok = ci == 0
                        || !(chars[ci - 1].1 == '.'
                            || is_ident_continue(chars[ci - 1].1)
                            || chars[ci - 1].1 == '«');
                    let mut end = ci + 1;
                    while end < chars.len()
                        && (chars[end].1.is_alphanumeric()
                            || chars[end].1 == '_'
                            || chars[end].1 == '\'')
                    {
                        end += 1;
                    }
                    let wend = chars[end - 1].0 + chars[end - 1].1.len_utf8();
                    let word = &line[b..wend];
                    if prev_ok && word == "where" {
                        if cur_let.is_some() {
                            issues.push(issue(
                                "where_inside_let",
                                "where 出现在 let 绑定内部，无法确定声明头边界",
                            ));
                        }
                        body_found = true;
                        header_end = Pos { line: li, col: b };
                        break 'outer;
                    }
                    if prev_ok && word == "let" && in_type && cur_let.is_some() && cur_let_has_value
                    {
                        nested_lets += 1;
                    }
                    if prev_ok && word == "let" && in_type && cur_let.is_none() {
                        nested_lets = 0;
                        let mut nj = end;
                        while nj < chars.len() && chars[nj].1.is_whitespace() {
                            nj += 1;
                        }
                        let mut name = String::new();
                        if nj < chars.len() && (chars[nj].1.is_alphabetic() || chars[nj].1 == '_') {
                            let mut ne = nj + 1;
                            while ne < chars.len()
                                && (chars[ne].1.is_alphanumeric()
                                    || chars[ne].1 == '_'
                                    || chars[ne].1 == '\'')
                            {
                                ne += 1;
                            }
                            name = line[chars[nj].0..chars[ne - 1].0 + chars[ne - 1].1.len_utf8()]
                                .to_string();
                        }
                        lets.push(LetLoc {
                            kw_pos: Pos { line: li, col: b },
                            col: b,
                            name,
                            type_colon: None,
                            assign: None,
                            value_start: None,
                            value_end: None,
                        });
                        cur_let = Some(lets.len() - 1);
                        cur_let_has_value = false;
                    }
                    ci = end;
                    continue;
                }
                _ => {}
            }
            ci += 1;
        }
        header_end = Pos {
            line: li,
            col: line.len(),
        };
    }

    if let Some(k) = cur_let {
        if cur_let_has_value {
            lets[k].value_end = Some(header_end);
        } else {
            issues.push(issue("let_without_value", "let 绑定没有找到 `:=`"));
        }
    }

    HeaderLoc {
        type_colon,
        type_start,
        header_end,
        body_found,
        lets,
        depth_at_end: depth,
        issues,
    }
}

// ---------------------------------------------------------------------------
// 同文件声明表
// ---------------------------------------------------------------------------

/// 粗扫整份文件，建立“声明名 → 结果宇宙”表；只用于判定绑定变量类型的角色，不进入产物。
fn build_decl_table(m: &[&str], n: &[&str]) -> ClassCtx {
    let mut ctx = ClassCtx::default();
    // 作用域里声明为 `Type` / `Sort` 的变量名。
    for (li, line) in m.iter().enumerate() {
        if line.starts_with(' ') || line.starts_with('\t') {
            continue;
        }
        let s = strip_decl_modifiers(line.trim_end());
        let Some((kw, rest)) = split_first_word(s) else {
            continue;
        };
        if kw != "variable" && kw != "variables" {
            continue;
        }
        let mut buf = rest.to_string();
        let mut depth = bracket_depth(&buf);
        let mut lj = li;
        while depth > 0 && lj + 1 < m.len() && lj - li < 16 {
            lj += 1;
            buf.push(' ');
            buf.push_str(m[lj].trim());
            depth = bracket_depth(&buf);
        }
        if let Ok(groups) = parse_binder_groups(&buf) {
            for (open, inner) in groups {
                if let Ok(p) = parse_binder_inner(open, &inner) {
                    declare_universe_names(&p.type_text, &p.names, &mut ctx);
                }
            }
        }
    }
    for (li, line) in m.iter().enumerate() {
        if line.starts_with(' ') || line.starts_with('\t') {
            continue;
        }
        let Some(head) = find_decl_head(line) else {
            continue;
        };
        let u = match head.kw.as_str() {
            "theorem" | "lemma" => Some(Universe::Prop),
            "axiom" => top_level_colon(&line[head.col..])
                .map(|pos| classify_result(&line[head.col + pos + 1..], &ctx)),
            "def" | "abbrev" | "opaque" | "instance" => {
                simple_result_type(m, n, li, head.col).map(|t| classify_result(&t, &ctx))
            }
            "structure" | "inductive" => {
                let rest = &line[head.col..];
                match top_level_colon(rest) {
                    Some(pos) => {
                        let after = &rest[pos + 1..];
                        let end = ["where", "|", "extends", "deriving", ":="]
                            .iter()
                            .filter_map(|k| after.find(k))
                            .min()
                            .unwrap_or(after.len());
                        let t = after[..end].trim();
                        if t.is_empty() {
                            Some(Universe::Type)
                        } else if t == "Prop" {
                            Some(Universe::Prop)
                        } else if t.starts_with("Type") || t.starts_with("Sort") {
                            Some(Universe::Type)
                        } else {
                            Some(classify_result(t, &ctx))
                        }
                    }
                    None => Some(Universe::Type),
                }
            }
            _ => None,
        };
        if let Some(u) = u {
            ctx.register_decl(&head.name, u);
        }
    }
    ctx
}

fn bracket_depth(text: &str) -> i32 {
    let mut depth = 0i32;
    for c in text.chars() {
        match c {
            '(' | '{' | '[' => depth += 1,
            ')' | '}' | ']' if depth > 0 => depth -= 1,
            _ => {}
        }
    }
    depth
}

/// 顶层 `:` 的字节偏移（跳过 `:=` 与括号内部）。
fn top_level_colon(text: &str) -> Option<usize> {
    let chars: Vec<(usize, char)> = text.char_indices().collect();
    let mut depth = 0i32;
    let mut i = 0usize;
    while i < chars.len() {
        let (b, c) = chars[i];
        match c {
            '(' | '{' | '[' | '⟨' | '⦃' => depth += 1,
            ')' | '}' | ']' | '⟩' | '⦄' => {
                if depth > 0 {
                    depth -= 1;
                }
            }
            ':' if depth == 0 => {
                if text[b..].starts_with(":=") {
                    return None;
                }
                return Some(b);
            }
            _ => {}
        }
        i += 1;
    }
    None
}

/// 粗取 `def` / `abbrev` 等的结果类型文本（声明头内顶层 `:` 之后、`:=` / `where` / 新命令之前）。
fn simple_result_type(m: &[&str], n: &[&str], start_line: usize, col: usize) -> Option<String> {
    let mut depth = 0i32;
    let mut type_start: Option<Pos> = None;
    for (li, line) in m
        .iter()
        .enumerate()
        .take(m.len().min(start_line + 40))
        .skip(start_line)
    {
        let from = if li == start_line { col } else { 0 };
        if li > start_line {
            let t = line.trim_start();
            if t.is_empty() {
                continue;
            }
            if depth == 0
                && (starts_new_command(line) || (t.starts_with('|') && !t.starts_with("||")))
            {
                break;
            }
        }
        let chars: Vec<(usize, char)> = line.char_indices().collect();
        let mut ci = chars.partition_point(|&(b, _)| b < from);
        while ci < chars.len() {
            let (b, c) = chars[ci];
            match c {
                '(' | '{' | '[' | '⟨' | '⦃' => depth += 1,
                ')' | '}' | ']' | '⟩' | '⦄' => {
                    if depth > 0 {
                        depth -= 1;
                    }
                }
                ':' if depth == 0 => {
                    if line[b..].starts_with(":=") {
                        let end = Pos { line: li, col: b };
                        return type_start.map(|s| text_between(n, s, end));
                    }
                    if type_start.is_none() {
                        type_start = Some(Pos {
                            line: li,
                            col: b + 1,
                        });
                    }
                }
                _ => {}
            }
            ci += 1;
        }
    }
    type_start.map(|s| {
        let last = m.len().saturating_sub(1);
        text_between(
            n,
            s,
            Pos {
                line: last,
                col: m[last].len(),
            },
        )
    })
}

// ---------------------------------------------------------------------------
// 单条声明
// ---------------------------------------------------------------------------

fn extract_one(m: &[&str], n: &[&str], d: &ParsedDecl, base: &ClassCtx) -> SemanticRecord {
    let li = (d.line_no as usize).saturating_sub(1);
    if li >= m.len() {
        return SemanticRecord::unparsed("header_not_located", "line_no 超出文件范围");
    }
    let Some(head) = find_decl_head(m[li]) else {
        return SemanticRecord::unparsed("header_not_located", "声明行上找不到声明关键字或声明名");
    };
    let after_name = Pos {
        line: li,
        col: head.col,
    };
    let loc = scan_header(m, li, after_name);
    let mut rec = SemanticRecord::empty();
    rec.header_text = text_between(n, after_name, loc.header_end);
    rec.legacy_signature_diverges =
        !rec.header_text.is_empty() && !d.signature.ends_with(&rec.header_text);
    rec.header_complete = loc.body_found && loc.issues.is_empty();

    if !STATEMENT_KINDS.contains(&d.kind.as_str()) {
        return SemanticRecord::unparsed(
            "kind_not_a_statement",
            format!("{} 不是命题声明，不抽取前提/结论关系", d.kind),
        );
    }
    if !loc.issues.is_empty() {
        let first = loc.issues[0].clone();
        rec.issues = loc.issues;
        rec.relation_reason = first.code;
        return rec;
    }
    if loc.depth_at_end != 0 {
        rec.issues.push(issue(
            "unbalanced_brackets",
            "声明头结束时括号未配平，无法确定边界",
        ));
        rec.relation_reason = "unbalanced_brackets".to_string();
        return rec;
    }
    let (Some(type_colon), Some(type_start)) = (loc.type_colon, loc.type_start) else {
        rec.issues.push(issue(
            "missing_type_colon",
            "声明头里没有顶层 `:`，没有类型",
        ));
        rec.relation_reason = "missing_type_colon".to_string();
        return rec;
    };

    let mut ctx = base.clone();
    let mut ambiguous: Vec<String> = Vec::new();

    // 作用域变量（外层）在前，签名绑定变量在后。
    for sv in &d.scope_variables {
        let groups = match parse_binder_groups(sv) {
            Ok(g) => g,
            Err(e) => {
                rec.issues
                    .push(issue("scope_binder_unparsed", format!("{e}: {sv}")));
                rec.relation_reason = "scope_binder_unparsed".to_string();
                return rec;
            }
        };
        for (open, inner) in groups {
            let parsed = match parse_binder_inner(open, &inner) {
                Ok(p) => p,
                Err(e) => {
                    rec.issues
                        .push(issue("scope_binder_unparsed", format!("{e}: {sv}")));
                    rec.relation_reason = "scope_binder_unparsed".to_string();
                    return rec;
                }
            };
            let b = make_binder(&parsed, "scope_variable", &mut ctx);
            if b.role == "unknown" {
                ambiguous.push(format!("binder:{}:{}", b.names.join(","), b.role_basis));
            }
            rec.binders.push(b);
        }
    }

    let binder_region = text_between_raw(n, after_name, type_colon);
    let groups = match parse_binder_groups(&binder_region) {
        Ok(g) => g,
        Err(e) => {
            rec.issues.push(issue("binder_region_unparsed", e));
            rec.relation_reason = "binder_region_unparsed".to_string();
            return rec;
        }
    };
    let mut signature_hypotheses: Vec<SemanticPremise> = Vec::new();
    for (open, inner) in groups {
        let parsed = match parse_binder_inner(open, &inner) {
            Ok(p) => p,
            Err(e) => {
                rec.issues.push(issue("binder_region_unparsed", e));
                rec.relation_reason = "binder_region_unparsed".to_string();
                return rec;
            }
        };
        let b = make_binder(&parsed, "signature", &mut ctx);
        if b.role == "unknown" {
            ambiguous.push(format!("binder:{}:{}", b.names.join(","), b.role_basis));
        }
        if b.role == "hypothesis" {
            let name = if b.names.len() == 1 {
                Some(b.names[0].clone())
            } else {
                None
            };
            signature_hypotheses.push(premise_of(name, "binder", &b.type_text));
        }
        rec.binders.push(b);
    }

    // let 绑定：必须从类型起点开始；否则中间出现 let，无法在不猜结构的前提下切出结论。
    if let Some(first) = loc.lets.first() {
        let before = text_between(n, type_start, first.kw_pos);
        if !before.is_empty() {
            rec.issues.push(issue(
                "let_binding_not_at_type_start",
                "let 绑定出现在类型中间，无法切出前提与结论",
            ));
            rec.relation_reason = "let_binding_not_at_type_start".to_string();
            return rec;
        }
    }
    let mut body_start = type_start;
    for l in &loc.lets {
        if l.name.is_empty() {
            rec.issues.push(issue(
                "let_pattern_unsupported",
                "let 绑定的左侧不是单个标识符",
            ));
            rec.relation_reason = "let_pattern_unsupported".to_string();
            return rec;
        }
        let (Some(assign), Some(vs)) = (l.assign, l.value_start) else {
            rec.issues
                .push(issue("let_without_value", "let 绑定没有找到 `:=`"));
            rec.relation_reason = "let_without_value".to_string();
            return rec;
        };
        let ve = l.value_end.unwrap_or(loc.header_end);
        let type_text = l
            .type_colon
            .map(|tc| text_between(n, tc, assign))
            .filter(|t| !t.is_empty());
        let value_text = text_between(n, vs, ve);
        rec.let_bindings.push(SemanticLet {
            name: l.name.clone(),
            type_text,
            value_text,
        });
        // 值在 `;` 之前结束；类型主体从 `;` 之后开始。
        body_start = Pos {
            line: ve.line,
            col: ve.col + 1,
        };
    }

    let body_text = text_between(n, body_start, loc.header_end);
    if body_text.is_empty() {
        rec.issues
            .push(issue("empty_type", "顶层 `:` 之后没有类型"));
        rec.relation_reason = "empty_type".to_string();
        return rec;
    }

    // 前导 `∀` 量词。
    let mut offset = 0usize;
    loop {
        let toks = tokenize(&body_text[offset..]);
        let Some(first) = toks.first() else { break };
        if !is_forall_token(first) {
            break;
        }
        let Some(comma) = toks.iter().find(|t| t.depth == 0 && t.text == ",") else {
            rec.issues
                .push(issue("forall_without_comma", "前导 `∀` 没有逗号"));
            rec.relation_reason = "forall_without_comma".to_string();
            return rec;
        };
        let binders_text = normalize_ws(&body_text[offset + first.end..offset + comma.start]);
        declare_universe_names(&binders_text, &binder_names_of(&binders_text), &mut ctx);
        rec.quantifiers.push(SemanticQuantifier {
            kind: "forall".to_string(),
            binders_text,
            in_field: "type".to_string(),
        });
        offset += comma.end;
    }
    let rest = body_text[offset..].trim();

    // 顶层箭头切分：除最后一段外都是前提候选。
    let quantified = offset > 0;
    let toks = tokenize(rest);
    let mut segs: Vec<String> = Vec::new();
    let mut start = 0usize;
    for t in &toks {
        if is_arrow_token(t) {
            segs.push(rest[start..t.start].trim().to_string());
            start = t.end;
        }
    }
    segs.push(rest[start..].trim().to_string());

    let mut premises: Vec<SemanticPremise> = signature_hypotheses;
    let mut quantified_premises = false;
    if quantified && segs.len() > 1 {
        // `∀ x, P x → Q x`：前提与结论共享量词变量，不是基规则；不猜实例化，关系记 unknown。
        quantified_premises = true;
    }
    for seg in &segs[..if quantified_premises {
        1
    } else {
        segs.len() - 1
    }] {
        if seg.is_empty() {
            rec.issues
                .push(issue("empty_arrow_antecedent", "箭头左侧为空"));
            rec.relation_reason = "empty_arrow_antecedent".to_string();
            return rec;
        }
        match parse_binder_groups(seg) {
            Ok(groups) if !groups.is_empty() => {
                for (open, inner) in groups {
                    let parsed = match parse_binder_inner(open, &inner) {
                        Ok(p) => p,
                        Err(e) => {
                            rec.issues.push(issue("type_binder_unparsed", e));
                            rec.relation_reason = "type_binder_unparsed".to_string();
                            return rec;
                        }
                    };
                    let b = make_binder(&parsed, "type_arrow", &mut ctx);
                    rec.quantifiers.push(SemanticQuantifier {
                        kind: "forall".to_string(),
                        binders_text: normalize_ws(&inner),
                        in_field: "type".to_string(),
                    });
                    match b.role.as_str() {
                        "hypothesis" => {
                            let name = if b.names.len() == 1 {
                                Some(b.names[0].clone())
                            } else {
                                None
                            };
                            premises.push(premise_of(name, "arrow_binder", &b.type_text));
                        }
                        "unknown" => {
                            ambiguous.push(format!("binder:{}:{}", b.names.join(","), b.role_basis))
                        }
                        _ => {}
                    }
                    rec.binders.push(b);
                }
            }
            _ => {
                let (u, basis) = classify_type(seg, &ctx);
                match u {
                    Universe::Prop => premises.push(premise_of(None, "arrow", seg)),
                    Universe::Type => ambiguous.push(format!("arrow_antecedent_is_type:{basis}")),
                    Universe::Unknown => ambiguous.push(format!("arrow_antecedent:{basis}")),
                }
            }
        }
    }

    let concl_text = segs[segs.len() - 1].clone();
    if concl_text.is_empty() {
        rec.issues.push(issue("empty_conclusion", "箭头右侧为空"));
        rec.relation_reason = "empty_conclusion".to_string();
        return rec;
    }
    // 有前导量词时结论保留完整陈述（含量词，量词另在 quantifiers 里单列）；否则结论就是最后一段。
    let statement_text = if quantified {
        body_text.clone()
    } else {
        concl_text.clone()
    };
    let (concl_u, concl_basis) = classify_type(&statement_text, &ctx);
    let (cc_full, _) = structure_of(&statement_text);
    let (cc, cp) = structure_of(&concl_text);
    rec.conclusion = Some(SemanticConclusion {
        text: statement_text.clone(),
        connective: cc_full,
        parts: cp,
    });
    if concl_u != Universe::Prop {
        ambiguous.push(format!("conclusion:{concl_basis}"));
    }
    if quantified_premises {
        ambiguous.push("quantified_premises_unsupported".to_string());
    }

    for (i, p) in premises.iter().enumerate() {
        collect_quantifiers(&p.text, &format!("premise:{i}"), &mut rec.quantifiers);
    }
    collect_quantifiers(&concl_text, "conclusion", &mut rec.quantifiers);
    for l in &rec.let_bindings {
        collect_quantifiers(&l.value_text, "let", &mut rec.quantifiers);
    }

    rec.structure = SemanticStructure {
        premise_count: premises.len(),
        premises_conjoined: true,
        has_disjunction_in_premises: premises.iter().any(|p| p.connective == "or"),
        instance_parameter_count: rec
            .binders
            .iter()
            .filter(|b| b.binder_kind == "instance")
            .count(),
        implicit_parameter_count: rec
            .binders
            .iter()
            .filter(|b| b.binder_kind == "implicit" || b.binder_kind == "strict_implicit")
            .count(),
        quantifier_count: rec.quantifiers.len(),
        let_binding_count: rec.let_bindings.len(),
    };
    rec.premises = premises;

    if !ambiguous.is_empty() {
        rec.status = SEMANTIC_STATUS_PARTIAL.to_string();
        rec.relation = SEMANTIC_RELATION_UNKNOWN.to_string();
        rec.relation_reason = format!("ambiguous:{}", ambiguous[0]);
        return rec;
    }
    rec.status = SEMANTIC_STATUS_PARSED.to_string();
    if cc == "iff" {
        rec.relation = SEMANTIC_RELATION_EQUIVALENCE.to_string();
        rec.relation_reason = "conclusion_head_is_iff".to_string();
    } else if !rec.premises.is_empty() {
        rec.relation = SEMANTIC_RELATION_EXPLICIT_IMPLICATION.to_string();
        rec.relation_reason = "premises_imply_conclusion".to_string();
    } else {
        rec.relation = SEMANTIC_RELATION_UNKNOWN.to_string();
        rec.relation_reason = "no_premises_plain_statement".to_string();
    }
    rec
}

/// 从量词绑定文本里取变量名（`x y`、`x : T`、`(x : T) (y : U)`）。
fn binder_names_of(text: &str) -> Vec<String> {
    let mut names = Vec::new();
    if let Ok(groups) = parse_binder_groups(text) {
        for (open, inner) in groups {
            if let Ok(p) = parse_binder_inner(open, &inner) {
                names.extend(p.names);
            }
        }
        return names;
    }
    let head = text.split(':').next().unwrap_or("");
    for w in head.split_whitespace() {
        if w.chars().next().map(is_ident_start).unwrap_or(false) {
            names.push(w.to_string());
        }
    }
    names
}

/// 对一份文件里的全部声明做静态语义抽取；返回顺序与 `decls` 一一对应。
pub fn extract_file_semantics(source: &str, decls: &[ParsedDecl]) -> Vec<SemanticRecord> {
    let lex = strip_lean_comments_and_strings(source);
    let m: Vec<&str> = lex.masked.split('\n').collect();
    let n: Vec<&str> = lex.normalized.split('\n').collect();
    if m.len() != n.len() {
        return decls
            .iter()
            .map(|_| SemanticRecord::unparsed("lexer_line_mismatch", "屏蔽文本与原文行数不一致"))
            .collect();
    }
    let base = build_decl_table(&m, &n);
    decls
        .iter()
        .map(|d| extract_one(&m, &n, d, &base))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::scope::parse_lean_file;

    fn sem(src: &str) -> (Vec<SemanticRecord>, Vec<String>) {
        let parsed = parse_lean_file(src);
        let names = parsed.decls.iter().map(|d| d.decl_name.clone()).collect();
        (extract_file_semantics(src, &parsed.decls), names)
    }

    fn one(src: &str, name: &str) -> SemanticRecord {
        let (recs, names) = sem(src);
        let i = names
            .iter()
            .position(|n| n == name)
            .unwrap_or_else(|| panic!("declaration {name} not indexed: {names:?}"));
        recs[i].clone()
    }

    const KIT: &str = r#"
namespace Parity725.HeathBrownKit

structure DirichletRing (R : Type) where
  zero : R
  add : R → R → R
  mul : R → R → R

variable {R : Type} (D : DirichletRing R)

def sub (a b : R) : R := D.add a (D.neg b)

theorem heath_brown_k3_identity
    (mu_le lam zeta bigL : R)
    (h_lam_zeta : D.mul lam zeta = bigL)
    (h_trunc :
      D.mul
        (D.mul (sub D D.one (D.mul mu_le zeta))
          (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta))))
        lam = D.zero) :
    let t1 := D.mul mu_le bigL
    let t2 := D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL
    let t3 := D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL
    lam = D.add (sub D (D.add (D.add t1 t1) t1) (D.add (D.add t2 t2) t2)) t3 := by
  intro t1 t2 t3
  sorry

end Parity725.HeathBrownKit
"#;

    #[test]
    fn k3_style_let_header_is_fully_extracted() {
        let r = one(KIT, "heath_brown_k3_identity");
        assert_eq!(r.status, SEMANTIC_STATUS_PARSED, "{:?}", r.issues);
        assert_eq!(r.relation, SEMANTIC_RELATION_EXPLICIT_IMPLICATION);
        assert!(r.header_complete);
        // 既有 signature 在 `let t1` 处截断，语义层取到了完整声明头。
        assert!(r.legacy_signature_diverges);
        let names: Vec<Option<&str>> = r.premises.iter().map(|p| p.name.as_deref()).collect();
        assert_eq!(names, vec![Some("h_lam_zeta"), Some("h_trunc")]);
        assert_eq!(r.premises[0].text, "D.mul lam zeta = bigL");
        assert!(r.premises[1]
            .text
            .starts_with("D.mul (D.mul (sub D D.one (D.mul mu_le zeta))"));
        assert!(r.premises[1].text.ends_with("lam = D.zero"));
        let lets: Vec<&str> = r.let_bindings.iter().map(|l| l.name.as_str()).collect();
        assert_eq!(lets, vec!["t1", "t2", "t3"]);
        assert_eq!(r.let_bindings[0].value_text, "D.mul mu_le bigL");
        let concl = r.conclusion.expect("conclusion");
        assert_eq!(
            concl.text,
            "lam = D.add (sub D (D.add (D.add t1 t1) t1) (D.add (D.add t2 t2) t2)) t3"
        );
        assert_eq!(concl.connective, "cmp");
        // 作用域变量：R 是类型参数，D 的类型是同文件 structure（Type）。
        assert_eq!(r.binders[0].names, vec!["R".to_string()]);
        assert_eq!(r.binders[0].role, "parameter");
        assert_eq!(r.binders[1].names, vec!["D".to_string()]);
        assert_eq!(r.binders[1].role, "parameter");
        assert_eq!(r.binders[1].role_basis, "file_decl_type:DirichletRing");
        assert_eq!(r.structure.premise_count, 2);
        assert_eq!(r.structure.let_binding_count, 3);
    }

    #[test]
    fn extraction_is_deterministic() {
        let a = sem(KIT).0;
        let b = sem(KIT).0;
        assert_eq!(a, b);
    }

    #[test]
    fn line_leading_pipe_in_theorem_type_is_not_a_body_start() {
        let r = one(
            "theorem psi_bound (n : Nat) :\n    |f n| ≤ n := by\n  sorry\n",
            "psi_bound",
        );
        assert_eq!(r.status, SEMANTIC_STATUS_PARSED, "{:?}", r.issues);
        assert_eq!(r.conclusion.unwrap().text, "|f n| ≤ n");
        assert_eq!(r.relation_reason, "no_premises_plain_statement");
    }

    #[test]
    fn equation_style_theorem_body_starts_at_pipe_branch() {
        let r = one(
            "theorem foo : ∀ n : Nat, n = n\n  | 0 => rfl\n  | n + 1 => rfl\n",
            "foo",
        );
        assert_eq!(r.status, SEMANTIC_STATUS_PARSED, "{:?}", r.issues);
        assert!(r.header_complete);
        assert_eq!(r.conclusion.unwrap().text, "∀ n : Nat, n = n");
    }

    #[test]
    fn unknown_binder_role_downgrades_record() {
        let r = one(
            "theorem reduction (h : FiniteObstruction) : Conjecture := sorry\n",
            "reduction",
        );
        assert_eq!(r.status, SEMANTIC_STATUS_PARTIAL);
        assert_eq!(r.relation, SEMANTIC_RELATION_UNKNOWN);
        assert!(
            r.relation_reason.starts_with("ambiguous:binder:h:"),
            "{}",
            r.relation_reason
        );
        assert!(r.premises.is_empty());
    }

    #[test]
    fn iff_conclusion_is_equivalence() {
        let r = one("theorem t (a b : Nat) : a = b ↔ b = a := sorry\n", "t");
        assert_eq!(r.status, SEMANTIC_STATUS_PARSED);
        assert_eq!(r.relation, SEMANTIC_RELATION_EQUIVALENCE);
        assert_eq!(r.conclusion.unwrap().connective, "iff");
    }

    #[test]
    fn premise_less_theorem_is_plain_statement() {
        let r = one("theorem t : 1 = 1 := rfl\n", "t");
        assert_eq!(r.status, SEMANTIC_STATUS_PARSED);
        assert_eq!(r.relation, SEMANTIC_RELATION_UNKNOWN);
        assert_eq!(r.relation_reason, "no_premises_plain_statement");
    }

    #[test]
    fn axiom_without_body_ends_before_next_command() {
        let src = "axiom A (h : P) : Q\n\ntheorem b : True := trivial\n";
        let (recs, names) = sem(src);
        assert_eq!(names, vec!["A".to_string(), "b".to_string()]);
        assert_eq!(recs[0].status, SEMANTIC_STATUS_PARTIAL);
        assert_eq!(recs[1].status, SEMANTIC_STATUS_PARSED);
        assert_eq!(recs[1].conclusion.as_ref().unwrap().text, "True");
    }

    #[test]
    fn arrow_premises_and_dependent_binders() {
        let r = one(
            "theorem t (p : Nat) : Nat.Prime p → (n : Nat) → n = n → False := sorry\n",
            "t",
        );
        assert_eq!(r.status, SEMANTIC_STATUS_PARSED, "{}", r.relation_reason);
        assert_eq!(r.relation, SEMANTIC_RELATION_EXPLICIT_IMPLICATION);
        let texts: Vec<&str> = r.premises.iter().map(|p| p.text.as_str()).collect();
        assert_eq!(texts, vec!["Nat.Prime p", "n = n"]);
        assert_eq!(r.premises[0].form, "arrow");
        assert!(r
            .binders
            .iter()
            .any(|b| b.origin == "type_arrow" && b.names == vec!["n".to_string()]));
        assert_eq!(r.conclusion.unwrap().text, "False");
    }

    #[test]
    fn conjunction_and_disjunction_are_preserved_not_split() {
        let r = one(
            "theorem t (n : Nat) (h : 0 ≤ n ∧ n ≤ 1) (h2 : n = 0 ∨ n = 1) : n = 1 := sorry\n",
            "t",
        );
        assert_eq!(r.status, SEMANTIC_STATUS_PARSED, "{}", r.relation_reason);
        assert_eq!(r.premises.len(), 2);
        assert_eq!(r.premises[0].connective, "and");
        assert_eq!(
            r.premises[0].parts,
            vec!["0 ≤ n".to_string(), "n ≤ 1".to_string()]
        );
        assert_eq!(r.premises[1].connective, "or");
        assert!(r.structure.has_disjunction_in_premises);
    }

    #[test]
    fn premise_with_internal_arrow_is_not_flattened() {
        let r = one(
            "theorem t (n : Nat) (h : n = 0 → n ≤ 1) : n ≤ 1 := sorry\n",
            "t",
        );
        assert_eq!(r.status, SEMANTIC_STATUS_PARSED, "{}", r.relation_reason);
        assert_eq!(r.premises.len(), 1);
        assert_eq!(r.premises[0].connective, "imp");
    }

    #[test]
    fn instance_and_implicit_binders_are_kept() {
        let src = "structure MyClass (n : Nat) where\n\ntheorem t [inst : MyClass k] {k : Nat} (h : k = 1) : True := sorry\n";
        let r = one(src, "t");
        assert_eq!(r.status, SEMANTIC_STATUS_PARSED, "{}", r.relation_reason);
        let inst = r
            .binders
            .iter()
            .find(|b| b.binder_kind == "instance")
            .unwrap();
        assert_eq!(inst.role, "instance_constraint");
        assert_eq!(r.structure.instance_parameter_count, 1);
        assert_eq!(r.structure.implicit_parameter_count, 1);
        assert_eq!(r.premises.len(), 1);
    }

    #[test]
    fn unbalanced_header_is_unparsed() {
        let r = one("theorem t (n : Nat) : n = (n := sorry\n", "t");
        assert_eq!(r.status, SEMANTIC_STATUS_UNPARSED);
        assert_eq!(r.relation_reason, "unbalanced_brackets");
    }

    #[test]
    fn missing_type_colon_is_unparsed() {
        let r = one("theorem t := sorry\n", "t");
        assert_eq!(r.status, SEMANTIC_STATUS_UNPARSED);
        assert_eq!(r.relation_reason, "missing_type_colon");
    }

    #[test]
    fn non_statement_kinds_are_unparsed() {
        let r = one("def f (n : Nat) : Nat := n\n", "f");
        assert_eq!(r.status, SEMANTIC_STATUS_UNPARSED);
        assert_eq!(r.relation_reason, "kind_not_a_statement");
    }

    #[test]
    fn quantified_arrow_premises_are_unknown() {
        let r = one("theorem t : ∀ n : Nat, n = 0 → n = 0 := sorry\n", "t");
        assert_eq!(r.status, SEMANTIC_STATUS_PARTIAL);
        assert_eq!(r.relation, SEMANTIC_RELATION_UNKNOWN);
        assert!(r
            .relation_reason
            .contains("quantified_premises_unsupported"));
        assert!(r.conclusion.unwrap().text.starts_with("∀ n : Nat"));
    }

    #[test]
    fn leading_forall_is_kept_in_conclusion() {
        let r = one(
            "theorem t (c : Int) : ∀ xs : List Int, xs = xs := sorry\n",
            "t",
        );
        assert_eq!(r.status, SEMANTIC_STATUS_PARSED, "{}", r.relation_reason);
        assert!(r.conclusion.unwrap().text.starts_with("∀ xs : List Int"));
        assert!(r
            .quantifiers
            .iter()
            .any(|q| q.kind == "forall" && q.in_field == "type"));
    }

    #[test]
    fn nested_let_in_value_stays_in_value() {
        let r = one("theorem t : let x := let y := 1; y; x = 1 := sorry\n", "t");
        assert_eq!(r.status, SEMANTIC_STATUS_PARSED, "{:?}", r.issues);
        assert_eq!(r.let_bindings.len(), 1);
        assert_eq!(r.let_bindings[0].name, "x");
        assert!(r.let_bindings[0].value_text.contains("let y := 1"));
        assert_eq!(r.conclusion.unwrap().text, "x = 1");
    }

    #[test]
    fn semicolon_lets_on_one_line() {
        let r = one("theorem t : let a := 1; let b := 2; a = b := sorry\n", "t");
        assert_eq!(r.status, SEMANTIC_STATUS_PARSED, "{:?}", r.issues);
        let names: Vec<&str> = r.let_bindings.iter().map(|l| l.name.as_str()).collect();
        assert_eq!(names, vec!["a", "b"]);
        assert_eq!(r.conclusion.unwrap().text, "a = b");
    }

    #[test]
    fn let_inside_binder_type_keeps_role() {
        let r = one(
            "theorem t (n : Nat) (h :\n      let w := n\n      w = n) : True := sorry\n",
            "t",
        );
        assert_eq!(r.status, SEMANTIC_STATUS_PARSED, "{}", r.relation_reason);
        assert_eq!(r.premises.len(), 1);
        assert!(r.premises[0].text.starts_with("let w := n"));
        assert_eq!(r.binders[1].role_basis, "let_in_type:relation");
    }

    #[test]
    fn prop_variable_binder_is_a_hypothesis() {
        let r = one("theorem t (P : Prop) (h : P) : P := h\n", "t");
        assert_eq!(r.status, SEMANTIC_STATUS_PARSED, "{}", r.relation_reason);
        assert_eq!(r.binders[1].role, "hypothesis");
        assert_eq!(r.binders[1].role_basis, "prop_variable");
    }

    #[test]
    fn known_conjecture_binder_is_a_hypothesis() {
        let r = one("theorem t (h : RiemannHypothesis) : True := sorry\n", "t");
        assert_eq!(r.status, SEMANTIC_STATUS_PARSED, "{}", r.relation_reason);
        assert_eq!(r.binders[0].role, "hypothesis");
        assert_eq!(r.binders[0].role_basis, "assumption_tag:RiemannHypothesis");
    }
}
