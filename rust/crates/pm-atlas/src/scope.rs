//! 轻量 Lean 4 作用域栈解析器。
//!
//! 在不启动 Lean 编译器的前提下维护：
//! - `namespace` / `section` / `end` 栈帧；
//! - `variable` 多行绑定器（`(...)` / `{...}` / `[...]`）；
//! - `open` / `open scoped` / `universe` / `include` / `omit` 状态；
//! - 区分显式假设、作用域隐式假设与证明体假设；
//! - 底层原语类型层（`primitive_only` vs `non_primitive`）静态判定。

use crate::lexer::strip_lean_comments_and_strings;
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;

/// 已知条件假设/重型猜想标签与匹配标识符（按严格词边界匹配）。
pub const ASSUMPTION_PATTERNS: &[(&str, &[&str])] = &[
    (
        "ERH",
        &[
            "ERH",
            "ExtendedRiemannHypothesis",
            "extendedRiemannHypothesis",
        ],
    ),
    (
        "GRH",
        &[
            "GRH",
            "GeneralizedRiemannHypothesis",
            "generalizedRiemannHypothesis",
        ],
    ),
    ("RH", &["RH", "RiemannHypothesis", "riemannHypothesis"]),
    ("EffectiveABC", &["EffectiveABC", "effectiveABC"]),
    ("ClassicalABC", &["ClassicalABC", "classicalABC"]),
    ("SharpHigherABC", &["SharpHigherABC", "sharpHigherABC"]),
    ("ABC", &["ABC", "abc_conjecture", "abcConjecture"]),
    (
        "SiegelZeros",
        &["SiegelZeros", "SiegelZero", "NoSiegelZero"],
    ),
    ("BSD", &["BSD", "BirchSwinnertonDyer"]),
    ("EffectiveVojta", &["EffectiveVojta"]),
    ("Vojta", &["Vojta", "VojtaConjecture"]),
    ("EH", &["EH", "ElliottHalberstam", "elliottHalberstam"]),
    ("StrongArtin", &["StrongArtin"]),
    ("ShaFiniteness", &["ShaFiniteness"]),
];

/// 稳定原语类型/逻辑构造符白名单（跨 Lean 工具链桥接允许）。
const PRIMITIVE_SYMBOLS: &[&str] = &[
    // Lean/Std 基础类型与逻辑
    "Nat",
    "Int",
    "Rat",
    "Real",
    "Complex",
    "Bool",
    "Char",
    "String",
    "Unit",
    "PUnit",
    "Empty",
    "PEmpty",
    "Prop",
    "Type",
    "Sort",
    "True",
    "False",
    "And",
    "Or",
    "Not",
    "Iff",
    "Eq",
    "Ne",
    "HEq",
    "LT",
    "LE",
    "GT",
    "GE",
    "Exists",
    "Nonempty",
    "Decidable",
    "DecidableEq",
    "Subsingleton",
    "Option",
    "List",
    "Array",
    "Prod",
    "Sum",
    "Sigma",
    "Subtype",
    "Fin",
    "ULift",
    "PLift",
    // 基础算术与集合代数
    "Even",
    "Odd",
    "Prime",
    "Coprime",
    "Dvd",
    "Nat.Prime",
    "Nat.Coprime",
    "Nat.gcd",
    "Nat.lcm",
    "Nat.succ",
    "Nat.zero",
    "Nat.add",
    "Nat.mul",
    "Nat.sub",
    "Nat.pow",
    "Nat.mod",
    "Nat.div",
    "Nat.log",
    "Nat.sqrt",
    "Nat.cast",
    "Int.cast",
    "Rat.cast",
    "ZMod",
    "Set",
    "Finset",
    "Multiset",
    "Fintype",
    "Card",
    "Finset.range",
    "Finset.filter",
    "Finset.sum",
    "Finset.prod",
    "Finset.card",
    "BigOperators",
    "Function",
    "Injective",
    "Surjective",
    "Bijective",
    // 常用类型类
    "Add",
    "Sub",
    "Mul",
    "Div",
    "Pow",
    "Neg",
    "Inv",
    "Mod",
    "Zero",
    "One",
    "OfNat",
    "Coe",
    "CoeOut",
    "CoeTC",
    "AddCommGroup",
    "AddCommMonoid",
    "CommMonoid",
    "CommRing",
    "CommSemiring",
    "Ring",
    "Semiring",
    "Field",
    "LinearOrder",
    "PartialOrder",
    "Preorder",
    "OrderedSemiring",
    "OrderedCommRing",
    "OrderedRing",
    "OrderedAddCommGroup",
    "IsOrderedRing",
    "Module",
    "Norm",
    "Abs",
    "Max",
    "Min",
    "Inhabited",
    "Nontrivial",
    "CharZero",
    "IsDomain",
    "Algebra",
    // 通用数学符号名与证明连接词
    "forall",
    "exists",
    "fun",
    "let",
    "in",
    "by",
    "if",
    "then",
    "else",
    "match",
    "with",
    "do",
    "have",
    "show",
    "from",
    "where",
    "extends",
    "deriving",
    "Set.Icc",
    "Set.Ico",
    "Set.Ioc",
    "Set.Ioo",
    "Set.Ici",
    "Set.Ioi",
    "Set.univ",
    "Set.Finite",
    "Set.Infinite",
];

/// 明确的高阶领域常量（跨工具链定义极易漂移，禁止直接跨槽桥接）。
const KNOWN_NON_PRIMITIVE_SYMBOLS: &[&str] = &[
    "vonMangoldt",
    "ArithmeticFunction.vonMangoldt",
    "ArithmeticFunction",
    "DirichletCharacter",
    "LSeries",
    "LSeries.term",
    "completedLFunction",
    "RiemannZeta",
    "riemannZeta",
    "completedRiemannZeta",
    "WeierstrassCurve",
    "EllipticCurve",
    "ModularForm",
    "CuspForm",
    "HeckeOperator",
    "LFunction",
    "SelmerGroup",
    "TateShafarevich",
    "Sha",
    "Frobenius",
    "EtaleCohomology",
    "PretentiousDistance",
    "MultiplicativeFunction",
    "DirichletSeries",
    "RamanujanSum",
    "Kloosterman",
    "Mellin",
    "FourierTransform",
    "MajorArc",
    "MinorArc",
    "SingularSeries",
    "ExponentialSum",
    "ChebyshevPsi",
    "ChebyshevTheta",
    "Liouville",
    "Mobius",
    "moebius",
    "omega",
    "Omega",
    "Lambda",
];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum FrameKind {
    Namespace,
    Section,
    Mutual,
}

#[derive(Debug, Clone)]
struct ScopeFrame {
    kind: FrameKind,
    name: Option<String>,
    variables: Vec<String>,
    opens: Vec<String>,
    universes: Vec<String>,
    included: Vec<String>,
    omitted: Vec<String>,
}

/// 单个文件解析出的诊断信息。
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct ScopeDiagnostic {
    pub unterminated_block_comment: bool,
    pub unterminated_string: bool,
    pub unterminated_french_quote: bool,
    pub unmatched_end_count: usize,
    pub unclosed_frames: usize,
}

/// 单个 Lean 声明的静态解析结果（含作用域展开）。
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ParsedDecl {
    pub qualified_name: String,
    pub decl_name: String,
    pub namespace: String,
    pub kind: String,
    pub line_no: u64,
    pub signature: String,
    pub scope_variables: Vec<String>,
    pub opens: Vec<String>,
    pub universes: Vec<String>,
    pub imports: Vec<String>,
    pub explicit_assumptions: Vec<String>,
    pub implicit_scope_assumptions: Vec<String>,
    pub body_assumptions: Vec<String>,
    pub all_assumptions: Vec<String>,
    pub unconditional: bool,
    pub primitive_only: bool,
    pub non_primitive_symbols: Vec<String>,
    pub has_sorry: bool,
    pub local_axioms: Vec<String>,
}

/// 单文件解析总结果。
#[derive(Debug, Clone, Default)]
pub struct ParsedFile {
    pub imports: Vec<String>,
    pub decls: Vec<ParsedDecl>,
    pub file_has_sorry: bool,
    pub file_axioms: Vec<String>,
    pub diagnostic: ScopeDiagnostic,
}

/// 从文本中提取连续的带点标识符，如 `Nat.Prime`、`OAI.NumberTheory.ABC`。
fn extract_dotted_idents(text: &str) -> Vec<&str> {
    let mut out = Vec::new();
    let bytes = text.as_bytes();
    let mut i = 0;
    while i < bytes.len() {
        let ch = text[i..].chars().next().unwrap_or('\0');
        if ch.is_alphabetic() || ch == '_' {
            let start = i;
            i += ch.len_utf8();
            while i < bytes.len() {
                let c = text[i..].chars().next().unwrap_or('\0');
                if c.is_alphanumeric() || c == '_' || c == '\'' || c == '.' {
                    i += c.len_utf8();
                } else {
                    break;
                }
            }
            let raw = text[start..i].trim_end_matches('.');
            if !raw.is_empty() {
                out.push(raw);
            }
        } else {
            i += ch.len_utf8();
        }
    }
    out
}

/// 检测文本中的条件假设标签（严格按词边界或点分段匹配）。
pub fn detect_assumptions(text: &str) -> BTreeSet<String> {
    let mut found = BTreeSet::new();
    for ident in extract_dotted_idents(text) {
        let segments: Vec<&str> = ident.split('.').collect();
        for &(tag, needles) in ASSUMPTION_PATTERNS {
            if needles
                .iter()
                .any(|&needle| ident == needle || segments.contains(&needle))
            {
                found.insert(tag.to_string());
            }
        }
    }
    found
}

/// 提取 binder（如 `(h : ERH)` 或 `{p : Nat}`）的名称列表。
fn extract_binder_names(binder: &str) -> Vec<String> {
    let trimmed = binder.trim();
    if trimmed.len() < 2 {
        return Vec::new();
    }
    let inner = &trimmed[1..trimmed.len() - 1];
    let Some((lhs, _rhs)) = inner.split_once(':') else {
        return Vec::new();
    };
    lhs.split_whitespace()
        .filter(|s| {
            s.chars()
                .next()
                .map(|c| c.is_alphabetic() || c == '_')
                .unwrap_or(false)
        })
        .map(str::to_string)
        .collect()
}

/// 解析多行括号平衡的 binder 列表，返回每个 `(...)` / `{...}` / `[...]` 片段。
fn split_top_level_binders(text: &str) -> Vec<String> {
    let mut out = Vec::new();
    let chars: Vec<char> = text.chars().collect();
    let mut i = 0;
    while i < chars.len() {
        let open = chars[i];
        let close = match open {
            '(' => ')',
            '{' => '}',
            '[' => ']',
            _ => {
                i += 1;
                continue;
            }
        };
        let start = i;
        let mut stack = vec![close];
        i += 1;
        while i < chars.len() && !stack.is_empty() {
            let c = chars[i];
            match c {
                '(' => stack.push(')'),
                '{' => stack.push('}'),
                '[' => stack.push(']'),
                ')' | '}' | ']' if stack.last().copied() == Some(c) => {
                    stack.pop();
                }
                _ => {}
            }
            i += 1;
        }
        let seg: String = chars[start..i].iter().collect();
        let compact = collapse_whitespace(&seg);
        if !compact.is_empty() {
            out.push(compact);
        }
    }
    out
}

fn collapse_whitespace(s: &str) -> String {
    s.split_whitespace().collect::<Vec<_>>().join(" ")
}

fn current_namespace(stack: &[ScopeFrame]) -> String {
    let parts: Vec<&str> = stack
        .iter()
        .filter(|f| f.kind == FrameKind::Namespace)
        .filter_map(|f| f.name.as_deref())
        .filter(|s| !s.is_empty())
        .collect();
    parts.join(".")
}

fn is_valid_ident_start(word: &str) -> bool {
    let Some(c) = word.chars().next() else {
        return false;
    };
    c.is_alphabetic() || c == '_' || c == '«'
}

fn strip_decl_modifiers(mut line: &str) -> &str {
    // 跳过行内前置属性 `@[...]`
    loop {
        let trimmed = line.trim_start();
        if trimmed.starts_with("@[") {
            let mut depth = 0i32;
            let mut end_idx = None;
            for (idx, ch) in trimmed.char_indices() {
                if ch == '[' {
                    depth += 1;
                } else if ch == ']' {
                    depth -= 1;
                    if depth == 0 {
                        end_idx = Some(idx + 1);
                        break;
                    }
                }
            }
            if let Some(ei) = end_idx {
                line = &trimmed[ei..];
                continue;
            }
            return trimmed;
        }
        let Some((first, rest)) = split_first_word(trimmed) else {
            return "";
        };
        if matches!(
            first,
            "private" | "protected" | "noncomputable" | "partial" | "unsafe" | "scoped" | "local"
        ) {
            line = rest;
            continue;
        }
        return trimmed;
    }
}

fn split_first_word(s: &str) -> Option<(&str, &str)> {
    let trimmed = s.trim_start();
    if trimmed.is_empty() {
        return None;
    }
    let end = trimmed
        .find(|c: char| c.is_whitespace())
        .unwrap_or(trimmed.len());
    Some((&trimmed[..end], trimmed[end..].trim_start()))
}

fn has_sorry_token(text: &str) -> bool {
    extract_dotted_idents(text)
        .into_iter()
        .any(|tok| tok == "sorry" || tok == "admit")
}

/// 收集作用域变量（按栈顺序，并遵循 `omit` / `include` 指示）。
fn collect_scope_vars(
    stack: &[ScopeFrame],
    pending_included: &[String],
    pending_omitted: &[String],
) -> Vec<String> {
    let mut omitted: BTreeSet<String> = BTreeSet::new();
    let mut included: BTreeSet<String> = BTreeSet::new();
    for frame in stack {
        for o in &frame.omitted {
            omitted.insert(o.clone());
            included.remove(o);
        }
        for inc in &frame.included {
            included.insert(inc.clone());
            omitted.remove(inc);
        }
    }
    for o in pending_omitted {
        omitted.insert(o.clone());
        included.remove(o);
    }
    for inc in pending_included {
        included.insert(inc.clone());
        omitted.remove(inc);
    }
    let mut vars = Vec::new();
    for frame in stack {
        for v in &frame.variables {
            let names = extract_binder_names(v);
            if !names.is_empty()
                && names.iter().all(|nm| omitted.contains(nm))
                && !names.iter().any(|nm| included.contains(nm))
            {
                continue;
            }
            vars.push(v.clone());
        }
    }
    vars
}

fn collect_opens(stack: &[ScopeFrame]) -> Vec<String> {
    let mut out = BTreeSet::new();
    for frame in stack {
        for o in &frame.opens {
            out.insert(o.clone());
        }
    }
    out.into_iter().collect()
}

fn collect_universes(stack: &[ScopeFrame]) -> Vec<String> {
    let mut out = BTreeSet::new();
    for frame in stack {
        for u in &frame.universes {
            out.insert(u.clone());
        }
    }
    out.into_iter().collect()
}

/// 收集签名类型表达式中的类型引用常量，并判定是否全部落在稳定原语层。
fn classify_primitive_layer(sig: &str, scope_vars: &[String]) -> (bool, Vec<String>) {
    let primitive_set: BTreeSet<&str> = PRIMITIVE_SYMBOLS.iter().copied().collect();
    let non_prim_set: BTreeSet<&str> = KNOWN_NON_PRIMITIVE_SYMBOLS.iter().copied().collect();

    let mut non_primitives = BTreeSet::new();
    let mut combined_type_text = String::new();
    for v in scope_vars {
        if let Some((_lhs, rhs)) = v.split_once(':') {
            combined_type_text.push_str(rhs.trim_end_matches(&[')', '}', ']'][..]));
            combined_type_text.push(' ');
        }
    }
    // 从签名中提取冒号之后的类型部分与绑定器冒号右侧类型部分。
    for b in split_top_level_binders(sig) {
        if let Some((_lhs, rhs)) = b.split_once(':') {
            combined_type_text.push_str(rhs.trim_end_matches(&[')', '}', ']'][..]));
            combined_type_text.push(' ');
        }
    }
    if let Some((_head, ret)) = find_top_level_colon(sig) {
        combined_type_text.push_str(ret);
    } else {
        combined_type_text.push_str(sig);
    }

    for ident in extract_dotted_idents(&combined_type_text) {
        let last = ident.rsplit('.').next().unwrap_or(ident);
        if non_prim_set.contains(ident) || non_prim_set.contains(last) {
            non_primitives.insert(ident.to_string());
            continue;
        }
        // 大写开头或带点的高阶领域类型，若不在基础原语集合中，保守标为非原语。
        if primitive_set.contains(ident) || primitive_set.contains(last) {
            continue;
        }
        if ident.contains('.') && !ident.starts_with("Nat.") && !ident.starts_with("Int.") {
            // 检查是否为已知基础前缀。
            let head = ident.split('.').next().unwrap_or(ident);
            if matches!(
                head,
                "Set" | "Finset" | "List" | "Array" | "Option" | "Function" | "Rat" | "Real"
            ) {
                continue;
            }
            non_primitives.insert(ident.to_string());
        }
    }

    let list: Vec<String> = non_primitives.into_iter().collect();
    (list.is_empty(), list)
}

/// 查找顶层（括号深度为 0）的 `:` 分隔符位置。
fn find_top_level_colon(text: &str) -> Option<(&str, &str)> {
    let mut depth = 0i32;
    let chars: Vec<(usize, char)> = text.char_indices().collect();
    for i in 0..chars.len() {
        let (byte_idx, ch) = chars[i];
        match ch {
            '(' | '{' | '[' => depth += 1,
            ')' | '}' | ']' if depth > 0 => {
                depth -= 1;
            }
            ':' if depth == 0 => {
                let next = chars.get(i + 1).map(|&(_, c)| c);
                if next != Some('=') {
                    return Some((&text[..byte_idx], &text[byte_idx + 1..]));
                }
            }
            _ => {}
        }
    }
    None
}

/// 查找顶层声明头结束位置（`:=`、`where` 或 `|`）。
fn find_decl_body_start(lines: &[&str], start_line: usize) -> (usize, Option<usize>) {
    let mut depth = 0i32;
    for (offset, &line) in lines[start_line..].iter().enumerate() {
        let abs_line = start_line + offset;
        let chars: Vec<(usize, char)> = line.char_indices().collect();
        let mut i = 0;
        while i < chars.len() {
            let (byte_idx, ch) = chars[i];
            match ch {
                '(' | '{' | '[' => depth += 1,
                ')' | '}' | ']' if depth > 0 => {
                    depth -= 1;
                }
                ':' if depth == 0 && chars.get(i + 1).map(|&(_, c)| c) == Some('=') => {
                    return (abs_line, Some(byte_idx));
                }
                _ => {}
            }
            if depth == 0 && ch == 'w' && line[byte_idx..].starts_with("where") {
                let prev_ok = i == 0 || chars[i - 1].1.is_whitespace();
                let after = line[byte_idx + 5..].chars().next();
                let next_ok = after.map(|c| c.is_whitespace()).unwrap_or(true);
                if prev_ok && next_ok {
                    return (abs_line, Some(byte_idx));
                }
            }
            i += 1;
        }
        // 避免无体声明（如 axiom）无限吞行：下一行若遇到新顶层关键字则停止。
        if offset > 0 {
            let next_opt = lines.get(abs_line + 1);
            if let Some(next_line) = next_opt {
                let t = strip_decl_modifiers(next_line);
                if let Some((w, _)) = split_first_word(t) {
                    if matches!(
                        w,
                        "theorem"
                            | "lemma"
                            | "def"
                            | "abbrev"
                            | "axiom"
                            | "structure"
                            | "class"
                            | "inductive"
                            | "instance"
                            | "section"
                            | "namespace"
                            | "end"
                            | "variable"
                            | "variables"
                            | "open"
                            | "universe"
                            | "universes"
                            | "include"
                            | "omit"
                            | "import"
                    ) {
                        return (abs_line, None);
                    }
                }
            }
        }
        // 单声明头部安全上限，避免异常文件造成超大字符串。
        if offset >= 32 {
            return (abs_line, None);
        }
    }
    (lines.len().saturating_sub(1), None)
}

/// 收集一个 `variable` 语句（支持跨多行的 `(...)` / `{...}` / `[...]`）。
fn collect_multiline_statement(lines: &[&str], start_line: usize, rest: &str) -> (String, usize) {
    let mut buf = rest.to_string();
    let mut end_line = start_line;
    let mut depth = bracket_balance(&buf);
    while depth > 0 && end_line + 1 < lines.len() && end_line - start_line < 16 {
        end_line += 1;
        buf.push(' ');
        buf.push_str(lines[end_line].trim());
        depth = bracket_balance(&buf);
    }
    (buf, end_line)
}

fn bracket_balance(text: &str) -> i32 {
    let mut depth = 0i32;
    for ch in text.chars() {
        match ch {
            '(' | '{' | '[' => depth += 1,
            ')' | '}' | ']' if depth > 0 => {
                depth -= 1;
            }
            _ => {}
        }
    }
    depth
}

fn pop_scope_frame(stack: &mut Vec<ScopeFrame>, end_name: Option<&str>) -> bool {
    let Some(name) = end_name else {
        return stack.pop().is_some();
    };
    // 1. 优先精确匹配最近同名帧；
    if let Some(pos) = stack.iter().rposition(|f| f.name.as_deref() == Some(name)) {
        stack.truncate(pos);
        return true;
    }
    // 2. 兼容 Lean 4 分段关闭 `namespace A.B.C`（如 `end C` 或 `end B.C`）。
    let suffix = format!(".{name}");
    if let Some(pos) = stack.iter().rposition(|f| {
        f.kind == FrameKind::Namespace
            && f.name
                .as_deref()
                .map(|n| n.ends_with(&suffix))
                .unwrap_or(false)
    }) {
        if let Some(full) = stack[pos].name.clone() {
            if let Some(prefix) = full.strip_suffix(&suffix) {
                stack.truncate(pos + 1);
                stack[pos].name = Some(prefix.to_string());
                return true;
            }
        }
        stack.truncate(pos);
        return true;
    }
    false
}

/// 收集两行位置之间的证明体文本（用于识别 `sorry` 与证明体条件假设）。
fn collect_body_slice(
    lines: &[&str],
    body_start_line: usize,
    body_start_col: Option<usize>,
) -> String {
    let mut buf = String::new();
    if let Some(col) = body_start_col {
        if let Some(first) = lines.get(body_start_line) {
            let safe_col = col.min(first.len());
            buf.push_str(&first[safe_col..]);
            buf.push('\n');
        }
    }
    for &line in lines.iter().skip(body_start_line + 1) {
        let stripped = strip_decl_modifiers(line);
        let is_top_level = !line.starts_with(' ') && !line.starts_with('\t');
        if is_top_level {
            if let Some((w, _)) = split_first_word(stripped) {
                if matches!(
                    w,
                    "theorem"
                        | "lemma"
                        | "def"
                        | "abbrev"
                        | "axiom"
                        | "structure"
                        | "class"
                        | "inductive"
                        | "instance"
                        | "section"
                        | "namespace"
                        | "end"
                        | "variable"
                        | "variables"
                        | "open"
                        | "universe"
                        | "universes"
                        | "include"
                        | "omit"
                        | "import"
                        | "example"
                ) {
                    break;
                }
            }
        }
        buf.push_str(line);
        buf.push('\n');
        if buf.len() > 32 * 1024 {
            break;
        }
    }
    buf
}

/// 对单个 Lean 4 文件执行作用域感知静态解析。
pub fn parse_lean_file(source: &str) -> ParsedFile {
    let lex = strip_lean_comments_and_strings(source);
    let masked_lines: Vec<&str> = lex.masked.split('\n').collect();
    let norm_lines: Vec<&str> = lex.normalized.split('\n').collect();

    let mut parsed = ParsedFile::default();
    parsed.diagnostic.unterminated_block_comment = lex.unterminated_block_comment;
    parsed.diagnostic.unterminated_string = lex.unterminated_string;
    parsed.diagnostic.unterminated_french_quote = lex.unterminated_french_quote;
    parsed.file_has_sorry = has_sorry_token(&lex.masked);

    // 根文件级隐式作用域帧。
    let mut stack: Vec<ScopeFrame> = Vec::new();
    let mut file_frame = ScopeFrame {
        kind: FrameKind::Section,
        name: None,
        variables: Vec::new(),
        opens: Vec::new(),
        universes: Vec::new(),
        included: Vec::new(),
        omitted: Vec::new(),
    };
    // `omit x in` / `include x in` 仅作用于紧随其后的单个声明。
    let mut pending_included: Vec<String> = Vec::new();
    let mut pending_omitted: Vec<String> = Vec::new();

    let mut idx = 0usize;
    while idx < masked_lines.len() {
        let raw_line = masked_lines[idx];
        let trimmed = raw_line.trim();
        if trimmed.is_empty() {
            idx += 1;
            continue;
        }
        let is_indented = raw_line.starts_with(' ') || raw_line.starts_with('\t');
        let line_no_mod = strip_decl_modifiers(trimmed);
        let Some((kw, rest)) = split_first_word(line_no_mod) else {
            idx += 1;
            continue;
        };

        // 仅在非缩进（顶层）行处理作用域与声明关键字，避免误把证明体 `have`/`let` 当声明。
        if is_indented {
            idx += 1;
            continue;
        }

        match kw {
            "import" => {
                if let Some((mod_name, _)) = split_first_word(rest) {
                    parsed.imports.push(mod_name.to_string());
                }
                idx += 1;
            }
            "namespace" => {
                let ns_name = split_first_word(rest).map(|(w, _)| w.to_string());
                stack.push(ScopeFrame {
                    kind: FrameKind::Namespace,
                    name: ns_name,
                    variables: Vec::new(),
                    opens: Vec::new(),
                    universes: Vec::new(),
                    included: Vec::new(),
                    omitted: Vec::new(),
                });
                idx += 1;
            }
            "section" => {
                let sec_name = split_first_word(rest).map(|(w, _)| w.to_string());
                stack.push(ScopeFrame {
                    kind: FrameKind::Section,
                    name: sec_name,
                    variables: Vec::new(),
                    opens: Vec::new(),
                    universes: Vec::new(),
                    included: Vec::new(),
                    omitted: Vec::new(),
                });
                idx += 1;
            }
            "mutual" => {
                stack.push(ScopeFrame {
                    kind: FrameKind::Mutual,
                    name: None,
                    variables: Vec::new(),
                    opens: Vec::new(),
                    universes: Vec::new(),
                    included: Vec::new(),
                    omitted: Vec::new(),
                });
                idx += 1;
            }
            "end" => {
                let end_name = split_first_word(rest).map(|(w, _)| w);
                if !pop_scope_frame(&mut stack, end_name) {
                    parsed.diagnostic.unmatched_end_count += 1;
                }
                pending_included.clear();
                pending_omitted.clear();
                idx += 1;
            }
            "variable" | "variables" => {
                let (stmt, end_idx) = collect_multiline_statement(&masked_lines, idx, rest);
                let binders = split_top_level_binders(&stmt);
                let target = stack.last_mut().unwrap_or(&mut file_frame);
                for b in binders {
                    target.variables.push(b);
                }
                idx = end_idx + 1;
            }
            "open" => {
                let cleaned = rest.strip_prefix("scoped ").unwrap_or(rest);
                let target = stack.last_mut().unwrap_or(&mut file_frame);
                for tok in cleaned.split_whitespace() {
                    if tok == "in" || tok == "hiding" || tok == "renaming" {
                        break;
                    }
                    if is_valid_ident_start(tok) {
                        target.opens.push(tok.to_string());
                    }
                }
                idx += 1;
            }
            "universe" | "universes" => {
                let target = stack.last_mut().unwrap_or(&mut file_frame);
                for tok in rest.split_whitespace() {
                    if is_valid_ident_start(tok) {
                        target.universes.push(tok.to_string());
                    }
                }
                idx += 1;
            }
            "include" => {
                let mut names = Vec::new();
                let mut is_single_decl = false;
                for tok in rest.split_whitespace() {
                    if tok == "in" {
                        is_single_decl = true;
                        break;
                    }
                    if is_valid_ident_start(tok) {
                        names.push(tok.to_string());
                    }
                }
                if is_single_decl {
                    pending_included.extend(names);
                } else {
                    let target = stack.last_mut().unwrap_or(&mut file_frame);
                    target.included.extend(names);
                }
                idx += 1;
            }
            "omit" => {
                let mut names = Vec::new();
                let mut is_single_decl = false;
                for tok in rest.split_whitespace() {
                    if tok == "in" {
                        is_single_decl = true;
                        break;
                    }
                    if is_valid_ident_start(tok) {
                        names.push(tok.to_string());
                    }
                }
                if is_single_decl {
                    pending_omitted.extend(names);
                } else {
                    let target = stack.last_mut().unwrap_or(&mut file_frame);
                    target.omitted.extend(names);
                }
                idx += 1;
            }
            "theorem" | "lemma" | "def" | "abbrev" | "axiom" | "structure" | "class" => {
                let Some((decl_name, _after_name)) = split_first_word(rest) else {
                    idx += 1;
                    continue;
                };
                if !is_valid_ident_start(decl_name) {
                    idx += 1;
                    continue;
                }
                let (sig_end_line, body_col) = find_decl_body_start(&masked_lines, idx);
                let mut raw_sig = String::new();
                for ln in idx..=sig_end_line {
                    let src_ln = norm_lines.get(ln).copied().unwrap_or("");
                    let slice = if ln == sig_end_line {
                        if let Some(col) = body_col {
                            let safe = col.min(src_ln.len());
                            &src_ln[..safe]
                        } else {
                            src_ln
                        }
                    } else {
                        src_ln
                    };
                    if !raw_sig.is_empty() {
                        raw_sig.push(' ');
                    }
                    raw_sig.push_str(slice.trim());
                }
                let signature = collapse_whitespace(&raw_sig);
                let body_text = collect_body_slice(&masked_lines, sig_end_line, body_col);

                // 组合根文件作用域与当前栈帧。
                let mut full_stack = Vec::with_capacity(stack.len() + 1);
                full_stack.push(file_frame.clone());
                full_stack.extend(stack.iter().cloned());

                let ns = current_namespace(&stack);
                let qualified_name = if ns.is_empty() {
                    decl_name.to_string()
                } else {
                    format!("{ns}.{decl_name}")
                };
                if kw == "axiom" {
                    parsed.file_axioms.push(qualified_name.clone());
                }

                let scope_variables =
                    collect_scope_vars(&full_stack, &pending_included, &pending_omitted);
                pending_included.clear();
                pending_omitted.clear();
                let opens = collect_opens(&full_stack);
                let universes = collect_universes(&full_stack);

                let explicit_set = detect_assumptions(&signature);
                let scope_joined = scope_variables.join(" ");
                let mut implicit_set = detect_assumptions(&scope_joined);
                // 避免在显式与隐式列表中混淆来源：隐式单独记录，全集取并集。
                let mut body_set = detect_assumptions(&body_text);
                // 若变量本身就在显式签名里出现且是假设标签，已在 explicit 中记录。
                for ex in &explicit_set {
                    body_set.remove(ex);
                }
                let mut all_set: BTreeSet<String> = BTreeSet::new();
                all_set.extend(explicit_set.iter().cloned());
                all_set.extend(implicit_set.iter().cloned());
                all_set.extend(body_set.iter().cloned());
                // 若本文件声明为 `axiom ERH`，该声明自身应被标为显式假设源。
                if kw == "axiom" {
                    let ax_self = detect_assumptions(decl_name);
                    implicit_set.extend(ax_self.iter().cloned());
                    all_set.extend(ax_self);
                }

                let (primitive_only, non_primitive_symbols) =
                    classify_primitive_layer(&signature, &scope_variables);
                let has_sorry = has_sorry_token(&body_text);

                parsed.decls.push(ParsedDecl {
                    qualified_name,
                    decl_name: decl_name.to_string(),
                    namespace: ns,
                    kind: kw.to_string(),
                    line_no: (idx + 1) as u64,
                    signature,
                    scope_variables,
                    opens,
                    universes,
                    imports: parsed.imports.clone(),
                    explicit_assumptions: explicit_set.into_iter().collect(),
                    implicit_scope_assumptions: implicit_set.into_iter().collect(),
                    body_assumptions: body_set.into_iter().collect(),
                    unconditional: all_set.is_empty() && !has_sorry && kw != "axiom",
                    all_assumptions: all_set.into_iter().collect(),
                    primitive_only,
                    non_primitive_symbols,
                    has_sorry,
                    local_axioms: Vec::new(),
                });

                idx = sig_end_line + 1;
            }
            _ => {
                idx += 1;
            }
        }
    }

    parsed.diagnostic.unclosed_frames = stack.len();
    let file_axioms_snapshot = parsed.file_axioms.clone();
    if !file_axioms_snapshot.is_empty() {
        for d in &mut parsed.decls {
            d.local_axioms = file_axioms_snapshot.clone();
        }
    }
    parsed
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn scope_stack_attaches_and_pops_section_variables() {
        let src = r#"
import Mathlib

namespace OAI.NumberTheory

section ConditionalBlock
variable (hERH : ERH)
variable {N : Nat}
open Real

theorem cond_bound (hN : Even N) :
    N >= 4 := by
  omega

end ConditionalBlock

theorem uncond_after_end (n : Nat) : n = n := rfl

end OAI.NumberTheory
"#;
        let parsed = parse_lean_file(src);
        assert_eq!(parsed.decls.len(), 2);
        assert_eq!(parsed.diagnostic.unclosed_frames, 0);
        assert_eq!(parsed.diagnostic.unmatched_end_count, 0);

        let cond = &parsed.decls[0];
        assert_eq!(cond.qualified_name, "OAI.NumberTheory.cond_bound");
        assert!(cond.implicit_scope_assumptions.contains(&"ERH".to_string()));
        assert!(!cond.unconditional);
        assert!(cond.scope_variables.iter().any(|v| v.contains("hERH")));
        assert!(cond.opens.contains(&"Real".to_string()));

        let uncond = &parsed.decls[1];
        assert_eq!(uncond.qualified_name, "OAI.NumberTheory.uncond_after_end");
        assert!(uncond.implicit_scope_assumptions.is_empty());
        assert!(uncond.scope_variables.is_empty());
        assert!(uncond.opens.is_empty());
        assert!(uncond.unconditional);
        assert!(uncond.primitive_only);
    }

    #[test]
    fn omit_suppresses_section_variable_and_detects_non_primitive() {
        let src = r#"
section Test
variable (hGRH : GRH)
omit hGRH in
theorem omit_check (n : Nat) : n + 0 = n := by rfl

theorem uses_mangoldt (n : Nat) : vonMangoldt n >= 0 := by positivity
end Test
"#;
        let parsed = parse_lean_file(src);
        assert_eq!(parsed.decls.len(), 2);
        let first = &parsed.decls[0];
        assert!(first.scope_variables.is_empty());
        assert!(first.unconditional);

        let second = &parsed.decls[1];
        assert!(second
            .implicit_scope_assumptions
            .contains(&"GRH".to_string()));
        assert!(!second.primitive_only);
        assert!(second
            .non_primitive_symbols
            .iter()
            .any(|s| s.contains("vonMangoldt")));
    }

    #[test]
    fn detects_multiline_signature_and_crlf() {
        let src =
            "theorem foo\r\n  (h : EffectiveABC)\r\n  (n : Nat)\r\n  : n = n := by\r\n  rfl\r\n";
        let parsed = parse_lean_file(src);
        assert_eq!(parsed.decls.len(), 1);
        let d = &parsed.decls[0];
        assert!(d.explicit_assumptions.contains(&"EffectiveABC".to_string()));
        assert!(!d.unconditional);
        assert!(d.signature.contains("(h : EffectiveABC)"));
    }

    #[test]
    fn handles_mutual_noncomputable_section_and_segmented_end() {
        let src = r#"
noncomputable section MainSec
namespace A.B.C
variable (hERH : ERH)
mutual
def f : Nat -> Nat := fun n => n
end
theorem inside_abc (n : Nat) : n = n := rfl
end C
theorem inside_ab (n : Nat) : n = n := rfl
end A.B
end MainSec
theorem after_all (n : Nat) : n = n := rfl
"#;
        let parsed = parse_lean_file(src);
        assert_eq!(parsed.diagnostic.unmatched_end_count, 0);
        assert_eq!(parsed.diagnostic.unclosed_frames, 0);
        let names: Vec<&str> = parsed
            .decls
            .iter()
            .map(|d| d.qualified_name.as_str())
            .collect();
        assert!(names.contains(&"A.B.C.inside_abc"));
        assert!(names.contains(&"A.B.inside_ab"));
        assert!(names.contains(&"after_all"));
        let after = parsed
            .decls
            .iter()
            .find(|d| d.qualified_name == "after_all")
            .unwrap();
        assert!(after.unconditional);
    }
}
