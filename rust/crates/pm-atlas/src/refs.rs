//! 声明引用标识符提取（`referenced_decls`）。
//!
//! 输入必须是词法清理后的文本（注释与字符串已被屏蔽为空格），因此注释/字符串中的
//! 伪标识符天然不会进入结果。提取规则（静态近似，**不做** Lean 名称解析）：
//! - 标识符按 Lean 4 词法切分：首字符为字母或 `_`，后续允许字母数字、`_`、`'`、`!`、`?`
//!   与下标数字；以 `.` 连接的多段限定名（如 `Nat.Prime`、`Foo.«bar baz»`）整体保留原写法；
//!   `«...»` 转义段原样保留；`_root_.` 前缀被剥离。
//! - 排除：Lean 关键字与常见战术名、单字符标识符（多为绑定变量或记号如 `ℕ`）、
//!   紧跟在 `.` 之后的点记号/投影（`h.le`、`.inl`）、`?x` 命名洞、
//!   `(x := e)` 形式的命名实参/结构体字段名、声明自身名、作用域 universe 名。
//! - 绑定变量近似：签名 binder 名（括号组内 `:` 之前）、作用域 `variable` binder 名、
//!   `fun`/`∀`/`∃`/`intro`/`obtain`/`have`/`let`/`set`/`with` 等引入的名称、行首或
//!   `fun`/`with` 之后 `|` 模式分支中的名称、`where` 体中行首的字段/辅助定义名。
//!   绑定名只抑制同名的**单段**标识符，以及以该名开头的点投影（`h.symm`）。
//! - 结果去重并按字节序排序，保证与线程数无关的确定性。
//!
//! 已知边界：不解析 `open`/命名空间（`foo` 可能指 `Nat.foo`），不区分投影与命名空间
//! 限定名（`Nat.succ_le_iff.mpr` 原样保留），也不保证覆盖记号（`+`、`∑`）展开出的常量；
//! 与 Tier-2 `.olean` 的 `getUsedConstants` 相比属于“表层写法”近似。

use std::collections::BTreeSet;

const LEAN_KEYWORDS: &[&str] = &[
    "theorem",
    "lemma",
    "def",
    "abbrev",
    "axiom",
    "structure",
    "class",
    "inductive",
    "instance",
    "example",
    "opaque",
    "where",
    "extends",
    "deriving",
    "fun",
    "let",
    "in",
    "have",
    "show",
    "from",
    "by",
    "at",
    "if",
    "then",
    "else",
    "match",
    "with",
    "do",
    "return",
    "for",
    "unless",
    "mut",
    "calc",
    "suffices",
    "obtain",
    "Type",
    "Sort",
    "Prop",
    "this",
    "sorry",
    "admit",
    "only",
    "using",
    "generalizing",
    "says",
    "namespace",
    "section",
    "end",
    "variable",
    "universe",
    "open",
    "export",
    "private",
    "protected",
    "noncomputable",
    "partial",
    "unsafe",
    "public",
    "meta",
    "local",
    "scoped",
    "attribute",
    "mutual",
    "termination_by",
    "decreasing_by",
    "nomatch",
    "nofun",
    "forall",
    "haveI",
    "letI",
    "set_option",
    "macro",
    "syntax",
    "notation",
    "infix",
    "infixl",
    "infixr",
    "prefix",
    "postfix",
    "elab",
    "macro_rules",
    "nonrec",
    "include",
    "omit",
    "hiding",
    "renaming",
    "try",
    "catch",
    "finally",
    "break",
    "continue",
    "assume",
];

const TACTIC_NAMES: &[&str] = &[
    "exact",
    "apply",
    "refine",
    "refine'",
    "intro",
    "intros",
    "rintro",
    "simp",
    "simp_all",
    "simpa",
    "dsimp",
    "simp_rw",
    "rw",
    "rwa",
    "erw",
    "rewrite",
    "nth_rewrite",
    "nth_rw",
    "norm_num",
    "ring",
    "ring_nf",
    "field_simp",
    "linarith",
    "nlinarith",
    "positivity",
    "omega",
    "norm_cast",
    "push_cast",
    "exact_mod_cast",
    "aesop",
    "tauto",
    "constructor",
    "use",
    "exists",
    "existsi",
    "rcases",
    "cases",
    "cases'",
    "induction",
    "induction'",
    "by_contra",
    "by_contra!",
    "by_cases",
    "contradiction",
    "exfalso",
    "assumption",
    "gcongr",
    "ext",
    "funext",
    "specialize",
    "subst",
    "left",
    "right",
    "split",
    "split_ifs",
    "unfold",
    "delta",
    "change",
    "convert",
    "convert_to",
    "filter_upwards",
    "choose",
    "lift",
    "set",
    "generalize",
    "revert",
    "clear",
    "rename_i",
    "next",
    "case",
    "all_goals",
    "any_goals",
    "first",
    "repeat",
    "iterate",
    "focus",
    "on_goal",
    "swap",
    "rotate_left",
    "rotate_right",
    "pick_goal",
    "infer_instance",
    "nontriviality",
    "measurability",
    "continuity",
    "fun_prop",
    "interval_cases",
    "fin_cases",
    "mod_cases",
    "zify",
    "qify",
    "push_neg",
    "contrapose",
    "contrapose!",
    "bound",
    "decide",
    "native_decide",
    "rfl'",
    "trans",
    "symm",
    "calc",
    "conv",
    "congr!",
    "congrm",
    "refine_lift",
    "apply_fun",
    "rel",
    "abel",
    "group",
    "noncomm_ring",
    "module",
    "linear_combination",
    "polyrith",
    "norm_num1",
    "simp_intro",
    "exacts",
    "constructorm",
    "casesm",
    "rcongr",
    "peel",
    "wlog",
    "induction_on",
    "obtain",
    "exact?",
    "apply?",
    "simp?",
    "rw?",
    "aesop?",
    "positivity_ext",
    "field_simp",
    "compute_degree",
    "monicity",
    "reduce",
    "whnf",
    "dsimp_only",
    "simp_arith",
    "split_ands",
    "and_intros",
    "exists_intro",
    "fconstructor",
    "econstructor",
    "injection",
    "injections",
    "trivial'",
    "tfae_have",
    "tfae_finish",
];

/// 引入局部绑定名的关键字（其后直到终止符的标识符视为绑定名）。
const BINDER_INTRO: &[&str] = &[
    "fun",
    "λ",
    "∀",
    "∃",
    "∃!",
    "forall",
    "exists",
    "Π",
    "Σ",
    "intro",
    "intros",
    "rintro",
    "obtain",
    "have",
    "haveI",
    "let",
    "letI",
    "set",
    "generalize",
    "by_cases",
    "by_contra",
    "by_contra!",
    "choose",
    "ext",
    "funext",
    "rename_i",
    "next",
    "case",
    "suffices",
    "with",
    "using",
    "induction'",
    "cases'",
];

#[derive(Debug, Clone, PartialEq, Eq)]
enum Tok {
    Ident {
        text: String,
        after_dot: bool,
        after_question: bool,
    },
    Sym(String),
    /// 换行，携带下一行缩进宽度。
    Newline(usize),
}

fn is_ident_start(c: char) -> bool {
    (c.is_alphabetic() && !matches!(c, 'λ' | 'Π' | 'Σ')) || c == '_'
}

fn is_ident_rest(c: char) -> bool {
    c.is_alphanumeric()
        || c == '_'
        || c == '\''
        || c == '!'
        || c == '?'
        || ('\u{2080}'..='\u{209C}').contains(&c)
        || ('\u{1D62}'..='\u{1D6A}').contains(&c)
}

fn tokenize(text: &str) -> Vec<Tok> {
    let chars: Vec<char> = text.chars().collect();
    let n = chars.len();
    let mut out = Vec::new();
    let mut i = 0;
    while i < n {
        let c = chars[i];
        if c == '\n' {
            let mut j = i + 1;
            let mut indent = 0;
            while j < n && (chars[j] == ' ' || chars[j] == '\t') {
                indent += 1;
                j += 1;
            }
            out.push(Tok::Newline(indent));
            i = j;
            continue;
        }
        if c.is_whitespace() {
            i += 1;
            continue;
        }
        if c.is_ascii_digit() {
            // 数字字面量（含 0x1F、2.5、1e10）整体跳过。
            while i < n && (chars[i].is_alphanumeric() || chars[i] == '_') {
                i += 1;
            }
            if i + 1 < n && chars[i] == '.' && chars[i + 1].is_ascii_digit() {
                i += 1;
                while i < n && chars[i].is_alphanumeric() {
                    i += 1;
                }
            }
            continue;
        }
        if is_ident_start(c) || c == '«' {
            let after_dot = i > 0 && chars[i - 1] == '.';
            let after_question = i > 0 && chars[i - 1] == '?';
            let start = i;
            loop {
                // 一个名称段
                if i < n && chars[i] == '«' {
                    i += 1;
                    while i < n && chars[i] != '»' && chars[i] != '\n' {
                        i += 1;
                    }
                    if i < n && chars[i] == '»' {
                        i += 1;
                    }
                } else if i < n && is_ident_start(chars[i]) {
                    i += 1;
                    while i < n && is_ident_rest(chars[i]) {
                        i += 1;
                    }
                } else {
                    break;
                }
                // 仅当 `.` 后紧跟新的名称段时继续拼接限定名。
                if i + 1 < n
                    && chars[i] == '.'
                    && (is_ident_start(chars[i + 1]) || chars[i + 1] == '«')
                {
                    i += 1;
                    continue;
                }
                break;
            }
            if i == start {
                i += 1;
                continue;
            }
            let text: String = chars[start..i].iter().collect();
            out.push(Tok::Ident {
                text,
                after_dot,
                after_question,
            });
            continue;
        }
        // 多字符符号
        let two: String = chars[i..(i + 2).min(n)].iter().collect();
        if matches!(two.as_str(), ":=" | "=>" | "::" | "<;>") {
            out.push(Tok::Sym(two));
            i += 2;
            continue;
        }
        if i + 2 < n && chars[i] == '<' && chars[i + 1] == ';' && chars[i + 2] == '>' {
            out.push(Tok::Sym("<;>".to_string()));
            i += 3;
            continue;
        }
        out.push(Tok::Sym(c.to_string()));
        i += 1;
    }
    out
}

fn is_open(s: &str) -> bool {
    matches!(s, "(" | "[" | "{" | "⟨" | "⦃" | "⟪")
}

fn is_close(s: &str) -> bool {
    matches!(s, ")" | "]" | "}" | "⟩" | "⦄" | "⟫")
}

fn is_excluded_word(w: &str) -> bool {
    LEAN_KEYWORDS.contains(&w) || TACTIC_NAMES.contains(&w)
}

fn single_segment(text: &str) -> bool {
    !text.contains('.')
}

/// 收集签名 binder 名：顶层括号组内、组内 `:` 之前的标识符。
fn collect_signature_binders(toks: &[Tok], bound: &mut BTreeSet<String>) {
    let mut depth = 0usize;
    let mut pending: Vec<String> = Vec::new();
    let mut colon_seen = false;
    for t in toks {
        match t {
            Tok::Sym(s) if is_open(s) => {
                depth += 1;
                if depth == 1 {
                    pending.clear();
                    colon_seen = false;
                }
            }
            Tok::Sym(s) if is_close(s) => {
                if depth == 1 {
                    pending.clear();
                }
                depth = depth.saturating_sub(1);
            }
            Tok::Sym(s) if s == ":" && depth == 1 && !colon_seen => {
                colon_seen = true;
                bound.extend(pending.drain(..));
            }
            Tok::Sym(s) if s == ":" && depth == 0 => break,
            Tok::Sym(s) if s == ":=" && depth == 0 => break,
            Tok::Ident {
                text, after_dot, ..
            } if depth == 1 && !colon_seen && !after_dot && single_segment(text) => {
                pending.push(text.clone());
            }
            _ => {}
        }
    }
}

/// 收集正文中由 `fun`/`intro`/`|` 等引入的绑定名（近似）。
fn collect_local_binders(toks: &[Tok], bound: &mut BTreeSet<String>) {
    #[derive(Clone, Copy, PartialEq)]
    enum Mode {
        Off,
        Intro,
        Bar,
        WhereField,
    }
    let mut mode = Mode::Off;
    let mut depth: i32 = 0;
    let mut base_depth: i32 = 0;
    // >= 0 时表示在该深度看到了 `:`，直到括号回落前跳过类型部分。
    let mut type_skip_depth: i32 = -1;
    let mut where_indent: Option<usize> = None;
    let mut where_seen = false;
    let mut at_line_start = true;
    let mut cur_indent = 0usize;
    let mut prev_ident: Option<&str> = None;
    // `generalize h : e = x`：`=` 之后紧跟的名称是新引入的局部名。
    let mut generalize_active = false;
    let mut bind_next_ident = false;

    for t in toks {
        let line_start_now = at_line_start;
        at_line_start = false;
        match t {
            Tok::Newline(ind) => {
                at_line_start = true;
                cur_indent = *ind;
                generalize_active = false;
                bind_next_ident = false;
                if depth <= base_depth && matches!(mode, Mode::Intro | Mode::Bar | Mode::WhereField)
                {
                    mode = Mode::Off;
                    type_skip_depth = -1;
                }
                prev_ident = None;
                continue;
            }
            Tok::Sym(s) => {
                let s = s.as_str();
                if generalize_active && s == "=" {
                    bind_next_ident = true;
                } else if matches!(s, ";" | "<;>") {
                    generalize_active = false;
                    bind_next_ident = false;
                }
                if is_open(s) {
                    depth += 1;
                } else if is_close(s) {
                    depth -= 1;
                    if type_skip_depth >= 0 && depth < type_skip_depth {
                        type_skip_depth = -1;
                    }
                    if depth < base_depth {
                        mode = Mode::Off;
                        type_skip_depth = -1;
                    }
                }
                if matches!(
                    s,
                    "∀" | "∃"
                        | "λ"
                        | "Π"
                        | "Σ"
                        | "∑"
                        | "∏"
                        | "⨆"
                        | "⨅"
                        | "⋃"
                        | "⋂"
                        | "∫"
                        | "∮"
                ) {
                    mode = Mode::Intro;
                    base_depth = depth;
                    type_skip_depth = -1;
                } else if s == "|"
                    && (line_start_now
                        || matches!(prev_ident, Some("fun" | "λ" | "with" | "match")))
                {
                    mode = Mode::Bar;
                    base_depth = depth;
                    type_skip_depth = -1;
                } else if mode != Mode::Off {
                    let at_base = depth <= base_depth;
                    match s {
                        ":=" | "=>" | "↦" | ";" | "<;>" if at_base => mode = Mode::Off,
                        ":" if at_base => mode = Mode::Off,
                        "," if at_base && mode == Mode::Intro => mode = Mode::Off,
                        ":" => {
                            if type_skip_depth < 0 {
                                type_skip_depth = depth;
                            }
                        }
                        _ => {
                            if at_base
                                && mode == Mode::Intro
                                && !is_open(s)
                                && !is_close(s)
                                && !matches!(s, "|" | "_" | "-" | "@" | "*" | "!" | "·")
                            {
                                // `∃ x ∈ s, ...` 之类：遇到运算符即停止收集。
                                mode = Mode::Off;
                            }
                        }
                    }
                }
                prev_ident = None;
            }
            Tok::Ident {
                text, after_dot, ..
            } => {
                let w = text.as_str();
                if bind_next_ident && !after_dot && single_segment(w) {
                    bound.insert(w.to_string());
                }
                bind_next_ident = false;
                if w == "generalize" && !after_dot {
                    generalize_active = true;
                }
                // `where` 体：同一字段缩进的行首名称为字段/辅助定义名。
                if line_start_now && where_seen && depth <= 0 {
                    let fi = *where_indent.get_or_insert(cur_indent);
                    if cur_indent == fi && mode == Mode::Off {
                        mode = Mode::WhereField;
                        base_depth = depth;
                        type_skip_depth = -1;
                    }
                }
                if w == "where" && depth == 0 {
                    where_seen = true;
                    where_indent = None;
                }
                if BINDER_INTRO.contains(&w) && !after_dot {
                    mode = Mode::Intro;
                    base_depth = depth;
                    type_skip_depth = -1;
                } else if mode != Mode::Off
                    && type_skip_depth < 0
                    && !after_dot
                    && single_segment(w)
                    && !is_excluded_word(w)
                {
                    bound.insert(w.to_string());
                }
                prev_ident = Some(w);
            }
        }
    }
}

/// 接口符号提取（供原语层判定使用，fail-closed）。
///
/// 与 [`extract_referenced_decls`] 不同：**不**丢弃单字符标识符（`Λ`、`μ`、`ℕ` 等记号
/// 必须参与判定），也不丢弃战术名以外的任何名称；只剔除关键字、绑定名、命名实参与
/// `?x` 命名洞。以已绑定变量开头的点记号（`p.Prime`）与 `.foo` 形式的匿名点记号
/// 统一返回为 `.<字段>`，由调用方按 `Nat./Int./Rat./Real.` 白名单判定。
pub(crate) fn interface_symbols(
    texts: &[&str],
    binder_texts: &[&str],
    extra_bound: &[String],
    self_names: &[&str],
) -> BTreeSet<String> {
    let toks: Vec<Vec<Tok>> = texts.iter().map(|t| tokenize(t)).collect();
    let mut bound: BTreeSet<String> = extra_bound.iter().cloned().collect();
    for bt in binder_texts {
        collect_signature_binders(&tokenize(bt), &mut bound);
    }
    for t in &toks {
        collect_signature_binders(t, &mut bound);
        collect_local_binders(t, &mut bound);
    }
    let mut out = BTreeSet::new();
    for t in &toks {
        for (k, tok) in t.iter().enumerate() {
            let Tok::Ident {
                text,
                after_dot,
                after_question,
            } = tok
            else {
                continue;
            };
            if *after_question {
                continue;
            }
            if matches!(t.get(k + 1), Some(Tok::Sym(s)) if s == ":=")
                && matches!(t.get(k.wrapping_sub(1)), Some(Tok::Sym(s)) if s == "(" || s == "{" || s == ",")
            {
                continue;
            }
            let name = text.strip_prefix("_root_.").unwrap_or(text);
            if *after_dot {
                out.insert(format!(".{name}"));
                continue;
            }
            let head = name.split('.').next().unwrap_or(name);
            if head == "_" || LEAN_KEYWORDS.contains(&name) || TACTIC_NAMES.contains(&name) {
                continue;
            }
            if self_names.contains(&name) {
                continue;
            }
            if single_segment(name) {
                if bound.contains(name) {
                    continue;
                }
            } else if bound.contains(head) || head == "this" {
                let rest = &name[head.len() + 1..];
                out.insert(format!(".{rest}"));
                continue;
            }
            out.insert(name.to_string());
        }
    }
    out
}

/// 从签名（已去除声明关键字与声明名）与证明体的屏蔽文本中提取引用标识符。
pub fn extract_referenced_decls(
    masked_signature: &str,
    masked_body: &str,
    self_names: &[&str],
    scope_binder_names: &[String],
    universes: &[String],
) -> Vec<String> {
    let sig_toks = tokenize(masked_signature);
    let body_toks = tokenize(masked_body);
    let mut bound: BTreeSet<String> = BTreeSet::new();
    collect_signature_binders(&sig_toks, &mut bound);
    collect_local_binders(&sig_toks, &mut bound);
    collect_local_binders(&body_toks, &mut bound);
    bound.extend(scope_binder_names.iter().cloned());
    bound.extend(universes.iter().cloned());

    let mut out = BTreeSet::new();
    for toks in [&sig_toks, &body_toks] {
        for (k, t) in toks.iter().enumerate() {
            let Tok::Ident {
                text,
                after_dot,
                after_question,
            } = t
            else {
                continue;
            };
            if *after_dot || *after_question {
                continue;
            }
            // `(x := e)` / `{ x := e }` 中的命名实参或字段名。
            if matches!(toks.get(k + 1), Some(Tok::Sym(s)) if s == ":=")
                && matches!(toks.get(k.wrapping_sub(1)), Some(Tok::Sym(s)) if s == "(" || s == "{" || s == ",")
            {
                continue;
            }
            let name = text.strip_prefix("_root_.").unwrap_or(text);
            let head = name.split('.').next().unwrap_or(name);
            if name.chars().count() <= 1 || head == "_" {
                continue;
            }
            if is_excluded_word(name) || self_names.contains(&name) {
                continue;
            }
            if single_segment(name) {
                if bound.contains(name) {
                    continue;
                }
            } else if bound.contains(head) || head == "this" {
                continue;
            }
            out.insert(name.to_string());
        }
    }
    out.into_iter().collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn refs(sig: &str, body: &str) -> Vec<String> {
        extract_referenced_decls(sig, body, &["self_thm"], &[], &[])
    }

    #[test]
    fn extracts_qualified_and_escaped_names_and_skips_binders() {
        let r = refs(
            " (n : Nat) (hp : Nat.Prime n) [inst : Fact (1 < n)] : Foo.«bar baz» n",
            ":= by\n  intro x hx\n  exact Nat.Prime.two_le hp |>.trans (le_refl x) |> _root_.id\n",
        );
        assert!(r.contains(&"Nat".to_string()));
        assert!(r.contains(&"Nat.Prime".to_string()));
        assert!(r.contains(&"Nat.Prime.two_le".to_string()));
        assert!(r.contains(&"Foo.«bar baz»".to_string()));
        assert!(r.contains(&"Fact".to_string()));
        assert!(r.contains(&"le_refl".to_string()));
        assert!(r.contains(&"id".to_string()));
        for bad in ["n", "hp", "inst", "x", "hx", "intro", "exact", "by"] {
            assert!(!r.contains(&bad.to_string()), "unexpected {bad} in {r:?}");
        }
        let mut sorted = r.clone();
        sorted.sort();
        sorted.dedup();
        assert_eq!(r, sorted);
    }

    #[test]
    fn skips_projections_named_args_holes_and_local_patterns() {
        let r = refs(
            " (h : a ≤ b) : P",
            ":= by\n  obtain ⟨c, hc⟩ := exists_foo (k := 3) h.le\n  rcases hc with ⟨d, hd⟩ | he\n  refine ?goal\n  exact (bar c).baz\n  · simp [helper_lemma, hd.symm]\n",
        );
        assert!(r.contains(&"exists_foo".to_string()));
        assert!(r.contains(&"bar".to_string()));
        assert!(r.contains(&"helper_lemma".to_string()));
        for bad in [
            "h.le", "hc", "hd", "hd.symm", "he", "goal", "baz", "k", "le",
        ] {
            assert!(!r.contains(&bad.to_string()), "unexpected {bad} in {r:?}");
        }
    }

    #[test]
    fn fun_forall_match_arms_and_where_fields_are_bound() {
        let r = refs(
            " : ∀ m k, m + k = k + m",
            ":= fun m k => by\n  induction m with\n  | zero => simp\n  | succ q ih => omega\n",
        );
        assert!(!r
            .iter()
            .any(|s| s == "m" || s == "ih" || s == "q" || s == "zero"));
        let s = refs(
            " : Monoid Foo",
            " where\n  mul a b := Foo.mk (a.val * b.val)\n  one := Foo.one\n  mul_one x := by simp [Foo.ext_iff]\n",
        );
        assert!(s.contains(&"Monoid".to_string()));
        assert!(s.contains(&"Foo.mk".to_string()));
        assert!(s.contains(&"Foo.ext_iff".to_string()));
        for bad in ["mul", "one", "mul_one", "a.val"] {
            assert!(!s.contains(&bad.to_string()), "unexpected {bad} in {s:?}");
        }
    }

    #[test]
    fn excludes_self_numbers_and_universes() {
        let r = extract_referenced_decls(
            " (x : Sort u_1) : 0x1F = 31 ∧ 2.5 = 2.5",
            ":= self_thm.helper ▸ self_thm",
            &["self_thm"],
            &["sectionVar".to_string()],
            &["u_1".to_string()],
        );
        assert!(!r.contains(&"self_thm".to_string()));
        assert!(r.contains(&"self_thm.helper".to_string()));
        assert!(!r.iter().any(|s| s.starts_with('x') && s.len() > 1));
        assert!(!r.contains(&"u_1".to_string()));
    }

    #[test]
    fn big_operator_and_generalize_binders_are_not_references() {
        let r = refs(
            " (s : Finset ℕ) : ∑ helper ∈ s, helper = ∑ k ∈ s, k",
            ":= by\n  generalize hg : s.card + 1 = other_helper\n  exact real_lemma other_helper\n",
        );
        assert!(r.contains(&"real_lemma".to_string()));
        assert!(r.contains(&"Finset".to_string()));
        for bad in ["helper", "other_helper", "hg"] {
            assert!(!r.contains(&bad.to_string()), "unexpected {bad} in {r:?}");
        }
    }

    #[test]
    fn interface_symbols_keep_notation_letters_and_fields() {
        let s = interface_symbols(
            &[" (n : ℕ) (p : ℕ) (hp : p.Prime) : 0 ≤ Λ n ∧ |μ n| ≤ 1 ∧ ∀ m : ℕ, m = m"],
            &[],
            &[],
            &["self_thm"],
        );
        for want in ["ℕ", "Λ", "μ", ".Prime"] {
            assert!(s.contains(want), "missing {want} in {s:?}");
        }
        for bad in ["n", "p", "hp", "m"] {
            assert!(!s.contains(bad), "unexpected {bad} in {s:?}");
        }
    }
}
