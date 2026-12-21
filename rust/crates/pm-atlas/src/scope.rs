//! 轻量 Lean 4 作用域栈解析器。
//!
//! 在不启动 Lean 编译器的前提下维护：
//! - `namespace` / `section` / `end` 栈帧；
//! - `variable` 多行绑定器（`(...)` / `{...}` / `[...]`）；
//! - `open` / `open scoped` / `universe` / `include` / `omit` 状态；
//! - 区分显式假设、作用域隐式假设与证明体假设；
//! - 底层原语类型层（`primitive_only` vs `non_primitive`）静态判定。

use crate::lexer::strip_lean_comments_and_strings;
use crate::refs::extract_referenced_decls;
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

/// 诊断定位行号最多记录条数。
const MAX_ISSUE_LINES: usize = 8;

/// 单个文件解析出的诊断信息。
///
/// 口径说明（M3-1）：Lean 4 允许 `namespace` / `section`（含 `noncomputable section`、
/// `public section`）在文件末尾隐式关闭，因此 `unclosed_frames`（文件末尾仍打开的全部
/// 作用域帧数，字段语义保持不变）只作信息统计；真正计入告警的是未闭合的 `mutual` 块
/// （`unclosed_mutual_frames`）、找不到匹配帧的 `end`（`unmatched_end_count`）与名称
/// 不匹配但可在更深栈帧中恢复的 `end`（`end_name_mismatch_count`），见 [`Self::has_warning`]。
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct ScopeDiagnostic {
    pub unterminated_block_comment: bool,
    pub unterminated_string: bool,
    pub unterminated_french_quote: bool,
    pub unmatched_end_count: usize,
    pub unclosed_frames: usize,
    #[serde(default)]
    pub unclosed_mutual_frames: usize,
    #[serde(default)]
    pub end_name_mismatch_count: usize,
    /// 触发作用域告警的行号（1 起，最多 8 条），便于定位。
    #[serde(default)]
    pub issue_lines: Vec<u64>,
}

impl ScopeDiagnostic {
    /// 是否存在需要人工关注的词法/作用域告警。
    pub fn has_warning(&self) -> bool {
        self.unterminated_block_comment
            || self.unterminated_string
            || self.unterminated_french_quote
            || self.unmatched_end_count > 0
            || self.end_name_mismatch_count > 0
            || self.unclosed_mutual_frames > 0
    }

    fn note_line(&mut self, line_no: usize) {
        if self.issue_lines.len() < MAX_ISSUE_LINES {
            self.issue_lines.push(line_no as u64);
        }
    }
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
    /// 签名与证明体（非注释/非字符串区）中引用的标识符，去重排序；规则见 `refs` 模块。
    #[serde(default)]
    pub referenced_decls: Vec<String>,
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
            "private"
                | "protected"
                | "noncomputable"
                | "partial"
                | "unsafe"
                | "scoped"
                | "local"
                | "public"
                | "meta"
                | "nonrec"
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
/// 不会出现在“新顶层命令”行首、而是延续上一条声明的关键字。
const CONTINUATION_WORDS: &[&str] = &[
    "where",
    "deriving",
    "extends",
    "with",
    "then",
    "else",
    "by",
    "fun",
    "from",
    "at",
    "using",
    "termination_by",
    "decreasing_by",
];

/// 判断一行（已屏蔽注释/字符串）是否开启了新的顶层命令：
/// 非缩进，且以字母 / `_` / `@` / `#` / `«` 开头，且不是声明延续关键字。
fn is_new_command_line(line: &str) -> bool {
    if line.starts_with(' ') || line.starts_with('\t') {
        return false;
    }
    let Some(first) = line.chars().next() else {
        return false;
    };
    if !(first.is_alphabetic() || first == '_' || first == '@' || first == '#' || first == '«') {
        return false;
    }
    let word = split_first_word(line).map(|(w, _)| w).unwrap_or("");
    !CONTINUATION_WORDS.contains(&word)
}

/// 查找顶层声明头结束位置（`:=`、`where` 或行首 `|` 模式分支）。
///
/// 返回 `(行号, 列字节偏移)`；列为 `None` 表示无体声明（如 `axiom`），签名止于该行行尾。
fn find_decl_body_start(lines: &[&str], start_line: usize) -> (usize, Option<usize>) {
    let mut depth = 0i32;
    for (offset, &line) in lines[start_line..].iter().enumerate() {
        let abs_line = start_line + offset;
        // 续行首个非空字符为 `|`：模式匹配定义 / 归纳构造子的体从此开始。
        if offset > 0 && depth == 0 {
            let t = line.trim_start();
            if t.starts_with('|') && !t.starts_with("||") {
                return (abs_line, Some(line.len() - t.len()));
            }
        }
        let chars: Vec<(usize, char)> = line.char_indices().collect();
        let mut i = 0;
        while i < chars.len() {
            let (byte_idx, ch) = chars[i];
            match ch {
                '(' | '{' | '[' | '⟨' | '⦃' => depth += 1,
                ')' | '}' | ']' | '⟩' | '⦄' if depth > 0 => {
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
        // 无体声明（如 `axiom`）：下一行若开启新顶层命令则签名到此为止（含首行）。
        if let Some(next_line) = lines.get(abs_line + 1) {
            if is_new_command_line(next_line) {
                return (abs_line, None);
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

fn new_frame(kind: FrameKind, name: Option<String>) -> ScopeFrame {
    ScopeFrame {
        kind,
        name,
        variables: Vec::new(),
        opens: Vec::new(),
        universes: Vec::new(),
        included: Vec::new(),
        omitted: Vec::new(),
    }
}

/// 把 `A.B.C` 拆为名称分量（`«»` 内的点不拆分）。
fn split_name_components(name: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut cur = String::new();
    let mut in_quote = false;
    for ch in name.chars() {
        match ch {
            '«' => {
                in_quote = true;
                cur.push(ch);
            }
            '»' => {
                in_quote = false;
                cur.push(ch);
            }
            '.' if !in_quote => {
                if !cur.is_empty() {
                    out.push(std::mem::take(&mut cur));
                }
            }
            _ => cur.push(ch),
        }
    }
    if !cur.is_empty() {
        out.push(cur);
    }
    out
}

/// 按 Lean 4 语义压入 `namespace A.B` / `section A.B`：每个名称分量一帧。
fn push_named_frames(stack: &mut Vec<ScopeFrame>, kind: FrameKind, name: Option<&str>) {
    match name.map(split_name_components) {
        Some(comps) if !comps.is_empty() => {
            for c in comps {
                stack.push(new_frame(kind, Some(c)));
            }
        }
        _ => stack.push(new_frame(kind, None)),
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum EndOutcome {
    /// 与栈顶帧精确匹配（Lean 4 合法）。
    Exact,
    /// 名称不匹配栈顶，但在更深处找到匹配帧并恢复（Lean 4 会报错；记告警）。
    Recovered,
    /// 找不到可关闭的帧。
    Unmatched,
}

fn pop_scope_frame(stack: &mut Vec<ScopeFrame>, end_name: Option<&str>) -> EndOutcome {
    let Some(name) = end_name else {
        return match stack.last() {
            None => EndOutcome::Unmatched,
            Some(f) if f.name.is_none() => {
                stack.pop();
                EndOutcome::Exact
            }
            Some(_) => {
                // 匿名 `end` 关闭具名帧：Lean 4 报错，但仍弹出以继续解析。
                stack.pop();
                EndOutcome::Recovered
            }
        };
    };
    let comps = split_name_components(name);
    let k = comps.len();
    if k == 0 {
        return EndOutcome::Unmatched;
    }
    let matches_at = |stack: &[ScopeFrame], pos: usize| {
        stack[pos..pos + k]
            .iter()
            .zip(comps.iter())
            .all(|(f, c)| f.name.as_deref() == Some(c.as_str()) && f.kind != FrameKind::Mutual)
    };
    if stack.len() >= k && matches_at(stack, stack.len() - k) {
        stack.truncate(stack.len() - k);
        return EndOutcome::Exact;
    }
    if stack.len() > k {
        if let Some(pos) = (0..stack.len() - k).rev().find(|&p| matches_at(stack, p)) {
            stack.truncate(pos);
            return EndOutcome::Recovered;
        }
    }
    EndOutcome::Unmatched
}

/// 收集两行位置之间的证明体文本（用于识别 `sorry`、证明体条件假设与引用标识符）。
fn collect_body_slice(
    lines: &[&str],
    body_start_line: usize,
    body_start_col: Option<usize>,
) -> String {
    let mut buf = String::new();
    let Some(col) = body_start_col else {
        return buf;
    };
    if let Some(first) = lines.get(body_start_line) {
        buf.push_str(first.get(col.min(first.len())..).unwrap_or(""));
        buf.push('\n');
    }
    for &line in lines.iter().skip(body_start_line + 1) {
        if is_new_command_line(line) {
            break;
        }
        buf.push_str(line);
        buf.push('\n');
        if buf.len() > 32 * 1024 {
            break;
        }
    }
    buf
}

/// 若行（去修饰后）形如 `KW ... in REST`，返回 `(KW 与 in 之间的部分, REST)`。
fn split_in_prefix(rest: &str) -> Option<(&str, &str)> {
    let mut search_from = 0usize;
    while let Some(rel) = rest[search_from..].find("in") {
        let pos = search_from + rel;
        let before_ok = pos == 0 || rest[..pos].ends_with(char::is_whitespace);
        let after = &rest[pos + 2..];
        let after_ok = after.is_empty() || after.starts_with(char::is_whitespace);
        if before_ok && after_ok {
            return Some((&rest[..pos], after.trim_start()));
        }
        search_from = pos + 2;
    }
    None
}

fn ident_tokens(text: &str) -> Vec<String> {
    text.split_whitespace()
        .filter(|t| is_valid_ident_start(t))
        .map(str::to_string)
        .collect()
}

/// 截取声明名：允许字母数字、`_`、`'`、`!`、`?`、下标、`.` 与 `«...»` 段；
/// 遇到 `.{`（universe 参数）、括号或冒号即止。
fn clean_decl_name(word: &str) -> String {
    let mut out = String::new();
    let mut in_quote = false;
    let chars: Vec<char> = word.chars().collect();
    for (i, &c) in chars.iter().enumerate() {
        if in_quote {
            out.push(c);
            if c == '»' {
                in_quote = false;
            }
            continue;
        }
        if c == '«' {
            in_quote = true;
            out.push(c);
            continue;
        }
        let ok = c.is_alphanumeric()
            || matches!(c, '_' | '\'' | '!' | '?')
            || ('\u{2080}'..='\u{209C}').contains(&c)
            || (c == '.' && chars.get(i + 1).map(|n| *n != '{').unwrap_or(false));
        if !ok {
            break;
        }
        out.push(c);
    }
    out.trim_end_matches('.').to_string()
}

/// 支持索引的声明关键字。
fn is_decl_keyword(kw: &str) -> bool {
    matches!(
        kw,
        "theorem"
            | "lemma"
            | "def"
            | "abbrev"
            | "axiom"
            | "structure"
            | "class"
            | "inductive"
            | "instance"
            | "opaque"
    )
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
    let mut file_frame = new_frame(FrameKind::Section, None);
    // `omit x in` / `include x in` / `open X in` 仅作用于紧随其后的单个命令。
    let mut pending_included: Vec<String> = Vec::new();
    let mut pending_omitted: Vec<String> = Vec::new();
    let mut pending_opens: Vec<String> = Vec::new();

    let mut idx = 0usize;
    while idx < masked_lines.len() {
        let raw_line = masked_lines[idx];
        // 仅在非缩进（顶层）行处理作用域与声明关键字，避免误把证明体 `have`/`let` 当声明。
        if raw_line.trim().is_empty() || raw_line.starts_with(' ') || raw_line.starts_with('\t') {
            idx += 1;
            continue;
        }
        let mut next_idx = idx + 1;
        let mut cur: &str = raw_line.trim_end();
        // 同一行内的 `open X in` / `set_option o v in` / `omit x in` 前缀链。
        loop {
            let line_no_mod = strip_decl_modifiers(cur);
            let Some((kw, rest)) = split_first_word(line_no_mod) else {
                break;
            };
            match kw {
                "import" => {
                    if let Some((mod_name, _)) = split_first_word(rest) {
                        parsed.imports.push(mod_name.to_string());
                    }
                }
                "namespace" => {
                    let ns_name = split_first_word(rest).map(|(w, _)| w);
                    push_named_frames(&mut stack, FrameKind::Namespace, ns_name);
                }
                "section" => {
                    let sec_name = split_first_word(rest).map(|(w, _)| w);
                    push_named_frames(&mut stack, FrameKind::Section, sec_name);
                }
                "mutual" => {
                    stack.push(new_frame(FrameKind::Mutual, None));
                }
                "end" => {
                    let end_name = split_first_word(rest).map(|(w, _)| w);
                    match pop_scope_frame(&mut stack, end_name) {
                        EndOutcome::Exact => {}
                        EndOutcome::Recovered => {
                            parsed.diagnostic.end_name_mismatch_count += 1;
                            parsed.diagnostic.note_line(idx + 1);
                        }
                        EndOutcome::Unmatched => {
                            parsed.diagnostic.unmatched_end_count += 1;
                            parsed.diagnostic.note_line(idx + 1);
                        }
                    }
                    pending_included.clear();
                    pending_omitted.clear();
                    pending_opens.clear();
                }
                "variable" | "variables" => {
                    let (stmt, end_idx) = collect_multiline_statement(&masked_lines, idx, rest);
                    let binders = split_top_level_binders(&stmt);
                    let target = stack.last_mut().unwrap_or(&mut file_frame);
                    target.variables.extend(binders);
                    next_idx = end_idx + 1;
                }
                "open" | "export" => {
                    let cleaned = rest.strip_prefix("scoped ").unwrap_or(rest);
                    if let Some((names, remainder)) = split_in_prefix(cleaned) {
                        pending_opens.extend(ident_tokens(names));
                        if !remainder.is_empty() {
                            cur = remainder;
                            continue;
                        }
                    } else {
                        let target = stack.last_mut().unwrap_or(&mut file_frame);
                        for tok in cleaned.split_whitespace() {
                            if tok == "hiding" || tok == "renaming" {
                                break;
                            }
                            if is_valid_ident_start(tok) {
                                target.opens.push(tok.to_string());
                            }
                        }
                    }
                }
                "set_option" => {
                    if let Some((_, remainder)) = split_in_prefix(rest) {
                        if !remainder.is_empty() {
                            cur = remainder;
                            continue;
                        }
                    }
                }
                "universe" | "universes" => {
                    let target = stack.last_mut().unwrap_or(&mut file_frame);
                    target.universes.extend(ident_tokens(rest));
                }
                "include" | "omit" => {
                    let (names, remainder) = match split_in_prefix(rest) {
                        Some((names, remainder)) => (ident_tokens(names), Some(remainder)),
                        None => (ident_tokens(rest), None),
                    };
                    match (kw, remainder) {
                        ("include", Some(_)) => pending_included.extend(names),
                        ("omit", Some(_)) => pending_omitted.extend(names),
                        ("include", None) => stack
                            .last_mut()
                            .unwrap_or(&mut file_frame)
                            .included
                            .extend(names),
                        _ => stack
                            .last_mut()
                            .unwrap_or(&mut file_frame)
                            .omitted
                            .extend(names),
                    }
                    if let Some(rem) = remainder {
                        if !rem.is_empty() {
                            cur = rem;
                            continue;
                        }
                    }
                }
                kw if is_decl_keyword(kw) => {
                    let mut rest = rest;
                    if kw == "class" {
                        if let Some(("inductive", r)) = split_first_word(rest) {
                            rest = r;
                        }
                    }
                    if kw == "instance" {
                        // 跳过 `instance (priority := n)`。
                        if rest.starts_with('(') {
                            let close = rest.find(')').map(|p| p + 1).unwrap_or(rest.len());
                            rest = rest[close..].trim_start();
                        }
                    }
                    let Some((raw_name, after_name)) = split_first_word(rest) else {
                        break;
                    };
                    // 匿名实例（`instance : C` / `instance [..] : C`）无稳定名称，不建条目。
                    if !is_valid_ident_start(raw_name) {
                        break;
                    }
                    let mut decl_name = clean_decl_name(raw_name);
                    if decl_name.is_empty() {
                        break;
                    }
                    // 名称后紧跟的 `.{u}` / `(x` 等残余文本也属于签名。
                    let name_tail = &raw_name[decl_name.len()..];
                    let after_name_masked = format!("{name_tail} {after_name}");
                    let is_root = decl_name.starts_with("_root_.");
                    if is_root {
                        decl_name = decl_name["_root_.".len()..].to_string();
                    }

                    let (sig_end_line, body_col) = find_decl_body_start(&masked_lines, idx);
                    // 签名从当前命令（去掉 `open .. in` 前缀后）起始处摘录原文。
                    let head_off = cur.as_ptr() as usize - raw_line.as_ptr() as usize;
                    let mut raw_sig = String::new();
                    let mut masked_sig = after_name_masked.clone();
                    for ln in idx..=sig_end_line {
                        let src_ln = norm_lines.get(ln).copied().unwrap_or("");
                        let m_ln = masked_lines.get(ln).copied().unwrap_or("");
                        let start = if ln == idx { head_off } else { 0 };
                        let end = if ln == sig_end_line {
                            body_col.unwrap_or(src_ln.len())
                        } else {
                            src_ln.len()
                        };
                        let slice = src_ln.get(start.min(end)..end).unwrap_or("");
                        if !raw_sig.is_empty() {
                            raw_sig.push(' ');
                        }
                        raw_sig.push_str(slice.trim());
                        if ln > idx {
                            masked_sig.push('\n');
                            masked_sig.push_str(m_ln.get(..end.min(m_ln.len())).unwrap_or(""));
                        } else if ln == sig_end_line && body_col.is_some() {
                            // 首行即含 `:=`：截掉体部分。
                            let line_end = m_ln.get(body_col.unwrap_or(0)..).unwrap_or("");
                            if let Some(stripped) = masked_sig.strip_suffix(line_end) {
                                masked_sig = stripped.to_string();
                            }
                        }
                    }
                    let signature = collapse_whitespace(&raw_sig);
                    let body_text = collect_body_slice(&masked_lines, sig_end_line, body_col);

                    // 组合根文件作用域与当前栈帧。
                    let mut full_stack = Vec::with_capacity(stack.len() + 1);
                    full_stack.push(file_frame.clone());
                    full_stack.extend(stack.iter().cloned());

                    let ns = current_namespace(&stack);
                    let qualified_name = if ns.is_empty() || is_root {
                        decl_name.clone()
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
                    let mut opens = collect_opens(&full_stack);
                    opens.append(&mut pending_opens);
                    opens.sort();
                    opens.dedup();
                    let universes = collect_universes(&full_stack);

                    let explicit_set = detect_assumptions(&signature);
                    let scope_joined = scope_variables.join(" ");
                    let mut implicit_set = detect_assumptions(&scope_joined);
                    // 避免在显式与隐式列表中混淆来源：隐式单独记录，全集取并集。
                    let mut body_set = detect_assumptions(&body_text);
                    for ex in &explicit_set {
                        body_set.remove(ex);
                    }
                    let mut all_set: BTreeSet<String> = BTreeSet::new();
                    all_set.extend(explicit_set.iter().cloned());
                    all_set.extend(implicit_set.iter().cloned());
                    all_set.extend(body_set.iter().cloned());
                    // 若本文件声明为 `axiom ERH`，该声明自身应被标为显式假设源。
                    if kw == "axiom" {
                        let ax_self = detect_assumptions(&decl_name);
                        implicit_set.extend(ax_self.iter().cloned());
                        all_set.extend(ax_self);
                    }

                    let (primitive_only, non_primitive_symbols) =
                        classify_primitive_layer(&signature, &scope_variables);
                    let has_sorry = has_sorry_token(&body_text);

                    let scope_binder_names: Vec<String> = scope_variables
                        .iter()
                        .flat_map(|v| extract_binder_names(v))
                        .collect();
                    let referenced_decls = extract_referenced_decls(
                        &masked_sig,
                        &body_text,
                        &[decl_name.as_str(), qualified_name.as_str()],
                        &scope_binder_names,
                        &universes,
                    );

                    parsed.decls.push(ParsedDecl {
                        qualified_name,
                        decl_name,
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
                        referenced_decls,
                    });

                    next_idx = sig_end_line + 1;
                }
                _ => {}
            }
            break;
        }
        idx = next_idx;
    }

    parsed.diagnostic.unclosed_frames = stack.len();
    parsed.diagnostic.unclosed_mutual_frames =
        stack.iter().filter(|f| f.kind == FrameKind::Mutual).count();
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

    fn names(parsed: &ParsedFile) -> Vec<&str> {
        parsed
            .decls
            .iter()
            .map(|d| d.qualified_name.as_str())
            .collect()
    }

    #[test]
    fn eof_open_public_and_noncomputable_sections_are_not_warnings() {
        // Lean 4 允许文件末尾不关闭 section / namespace；`public` / `@[expose]` 修饰需剥离。
        let src = r#"
module
@[expose] public section
noncomputable section
namespace Foo.Bar
theorem t (n : Nat) : n = n := rfl
"#;
        let parsed = parse_lean_file(src);
        assert_eq!(names(&parsed), vec!["Foo.Bar.t"]);
        assert_eq!(parsed.diagnostic.unclosed_frames, 4);
        assert_eq!(parsed.diagnostic.unmatched_end_count, 0);
        assert!(!parsed.diagnostic.has_warning());
    }

    #[test]
    fn multi_component_end_and_mismatch_and_unmatched_are_reported() {
        let ok = parse_lean_file(
            "namespace Batteries.BinaryHeap\ndef x : Nat := 1\nend Batteries.BinaryHeap\n",
        );
        assert_eq!(ok.diagnostic.unclosed_frames, 0);
        assert!(!ok.diagnostic.has_warning());
        assert_eq!(names(&ok), vec!["Batteries.BinaryHeap.x"]);

        // `end A` 跳过了内层 `section S`：Lean 4 报错，这里记为可恢复的名称不匹配。
        let mism = parse_lean_file("namespace A\nsection S\nend A\ndef y : Nat := 1\n");
        assert_eq!(mism.diagnostic.end_name_mismatch_count, 1);
        assert_eq!(mism.diagnostic.issue_lines, vec![3]);
        assert!(mism.diagnostic.has_warning());
        assert_eq!(names(&mism), vec!["y"]);

        let unmatched = parse_lean_file("def z : Nat := 1\nend Nope\n");
        assert_eq!(unmatched.diagnostic.unmatched_end_count, 1);
        assert!(unmatched.diagnostic.has_warning());

        let open_mutual = parse_lean_file("mutual\ndef a : Nat := 1\n");
        assert_eq!(open_mutual.diagnostic.unclosed_mutual_frames, 1);
        assert!(open_mutual.diagnostic.has_warning());
    }

    #[test]
    fn inductive_structure_instance_and_anonymous_end_keep_scope() {
        let src = r#"
namespace N
inductive Color where
  | red
  | green
  deriving Repr
structure P where
  x : Nat
class inductive Good : Nat → Prop
  | zero : Good 0
instance (priority := 100) instNamed : Inhabited Color := ⟨Color.red⟩
instance : Inhabited P := ⟨⟨0⟩⟩
opaque secret : Nat
section
theorem inner : True := trivial
end
theorem outer : True := trivial
end N
"#;
        let parsed = parse_lean_file(src);
        assert!(!parsed.diagnostic.has_warning());
        assert_eq!(parsed.diagnostic.unclosed_frames, 0);
        assert_eq!(
            names(&parsed),
            vec![
                "N.Color",
                "N.P",
                "N.Good",
                "N.instNamed",
                "N.secret",
                "N.inner",
                "N.outer"
            ]
        );
        let kinds: Vec<&str> = parsed.decls.iter().map(|d| d.kind.as_str()).collect();
        assert_eq!(kinds[0], "inductive");
        assert_eq!(kinds[2], "class");
    }

    #[test]
    fn comments_strings_and_doc_comments_do_not_affect_scope() {
        let src = r##"
/-! 模块文档：namespace Fake
end Fake -/
/-- 文档注释里的 `end` 与 /- 嵌套 -/ 注释
end Other -/
theorem a (s : String := "end Q\nnamespace R") : True := trivial
/- 外层 /- 内层 end X -/ 仍在注释中 namespace Y -/
def b : String := r#"section Z"# ++ "«end»"
"##;
        let parsed = parse_lean_file(src);
        assert!(!parsed.diagnostic.has_warning());
        assert_eq!(parsed.diagnostic.unclosed_frames, 0);
        assert_eq!(names(&parsed), vec!["a", "b"]);
    }

    #[test]
    fn bodyless_axiom_does_not_swallow_next_decl_and_open_in_is_local() {
        let src = r#"
axiom ERH : Prop
theorem uses (h : ERH) : True := trivial
open Real in
theorem with_open : True := trivial
open Nat in theorem same_line : True := trivial
theorem no_open.{u} (α : Sort u) : True := trivial
"#;
        let parsed = parse_lean_file(src);
        assert_eq!(
            names(&parsed),
            vec!["ERH", "uses", "with_open", "same_line", "no_open"]
        );
        assert_eq!(parsed.decls[2].opens, vec!["Real".to_string()]);
        assert_eq!(parsed.decls[3].opens, vec!["Nat".to_string()]);
        assert!(parsed.decls[4].opens.is_empty());
        assert!(parsed.decls[1]
            .explicit_assumptions
            .contains(&"ERH".to_string()));
    }

    #[test]
    fn referenced_decls_are_extracted_from_code_only() {
        let src = r#"
theorem foo (n : Nat) (h : 0 < n) : Nat.succ n ≠ 0 := by
  -- 注释里的 Fake.lemma 不应出现
  have hx : n ≠ 0 := Nat.pos_iff_ne_zero.mp h
  exact Nat.succ_ne_zero «weird.name» "String.length"
"#;
        let parsed = parse_lean_file(src);
        let refs = &parsed.decls[0].referenced_decls;
        assert!(refs.contains(&"Nat.succ".to_string()));
        assert!(refs.contains(&"Nat.pos_iff_ne_zero.mp".to_string()));
        assert!(refs.contains(&"Nat.succ_ne_zero".to_string()));
        assert!(refs.contains(&"«weird.name»".to_string()));
        assert!(!refs
            .iter()
            .any(|r| r.contains("Fake") || r == "String.length"));
        assert!(!refs
            .iter()
            .any(|r| r == "hx" || r == "n" || r == "h" || r == "foo"));
        let mut sorted = refs.clone();
        sorted.sort();
        sorted.dedup();
        assert_eq!(&sorted, refs);
    }
}
