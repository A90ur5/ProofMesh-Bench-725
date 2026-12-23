//! Lean 4 单遍词法清理器。
//!
//! 功能：
//! - 将 CRLF/CR 归一化为 LF，保留原始行号映射；
//! - 屏蔽 `-- ...` 行注释、嵌套 `/- ... -/` 块注释、字符串字面量与字符字面量；
//! - 正确识别法式引号标识符 `«...»`，防止其中的 `--` / `/-` 误触发注释状态；
//! - 识别原始字符串 `r"..."` / `r#"..."#`，防止其中的引号与伪关键字污染后续扫描；
//! - 被屏蔽字符按其 UTF-8 字节长度替换为等长空格，保证 `masked` 与 `normalized`
//!   逐行字节偏移完全对齐（下游按列切片时不会落在多字节字符中间而 panic）；
//! - 遇到未闭合注释、字符串或法式引号时记录诊断标志，绝不 panic。

/// 词法清理结果。
#[derive(Debug, Clone)]
pub struct LexResult {
    /// 与输入行号完全一致、注释与字符串被替换为空格的文本。
    pub masked: String,
    /// 仅做 CRLF 归一化、保留原文供签名摘录的文本。
    pub normalized: String,
    /// 是否检测到未闭合块注释。
    pub unterminated_block_comment: bool,
    /// 是否检测到未闭合字符串字面量。
    pub unterminated_string: bool,
    /// 是否检测到未闭合 `«...»` 标识符。
    pub unterminated_french_quote: bool,
}

impl LexResult {
    /// 是否存在任何词法异常。
    pub fn has_lexical_warning(&self) -> bool {
        self.unterminated_block_comment
            || self.unterminated_string
            || self.unterminated_french_quote
    }
}

/// 将 `\r\n` 与孤立 `\r` 统一归一化为 `\n`。
pub fn normalize_crlf(source: &str) -> String {
    if !source.contains('\r') {
        return source.to_string();
    }
    let mut out = String::with_capacity(source.len());
    let bytes = source.as_bytes();
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'\r' {
            out.push('\n');
            if i + 1 < bytes.len() && bytes[i + 1] == b'\n' {
                i += 2;
            } else {
                i += 1;
            }
        } else {
            let ch = source[i..].chars().next().unwrap_or('\0');
            out.push(ch);
            i += ch.len_utf8();
        }
    }
    out
}

/// 以等字节长度空格屏蔽单个字符（换行保留）。
fn push_masked(out: &mut String, ch: char) {
    if ch == '\n' {
        out.push('\n');
    } else {
        for _ in 0..ch.len_utf8() {
            out.push(' ');
        }
    }
}

/// 若 `i` 处为原始字符串起点 `r"` / `r#..#"`，返回 `#` 个数。
fn raw_string_hashes(chars: &[char], i: usize) -> Option<usize> {
    if chars[i] != 'r' || (i > 0 && is_ident_prev(chars[i - 1])) {
        return None;
    }
    let mut j = i + 1;
    while j < chars.len() && chars[j] == '#' {
        j += 1;
    }
    if j < chars.len() && chars[j] == '"' {
        Some(j - i - 1)
    } else {
        None
    }
}

fn is_ident_prev(ch: char) -> bool {
    ch.is_alphanumeric() || ch == '_' || ch == '\'' || ch == '»'
}

/// 屏蔽 Lean 4 注释与字符串字面量并保持换行结构严格一致。
pub fn strip_lean_comments_and_strings(source: &str) -> LexResult {
    let normalized = normalize_crlf(source);
    let chars: Vec<char> = normalized.chars().collect();
    let n = chars.len();
    let mut masked = String::with_capacity(normalized.len());
    let mut i = 0;
    let mut unterminated_block_comment = false;
    let mut unterminated_string = false;
    let mut unterminated_french_quote = false;

    while i < n {
        let c = chars[i];
        if c == '-' && i + 1 < n && chars[i + 1] == '-' {
            masked.push(' ');
            masked.push(' ');
            i += 2;
            while i < n && chars[i] != '\n' {
                push_masked(&mut masked, chars[i]);
                i += 1;
            }
        } else if c == '/' && i + 1 < n && chars[i + 1] == '-' {
            let mut depth = 1usize;
            masked.push(' ');
            masked.push(' ');
            i += 2;
            while i < n && depth > 0 {
                if chars[i] == '/' && i + 1 < n && chars[i + 1] == '-' {
                    depth += 1;
                    masked.push(' ');
                    masked.push(' ');
                    i += 2;
                } else if chars[i] == '-' && i + 1 < n && chars[i + 1] == '/' {
                    depth -= 1;
                    masked.push(' ');
                    masked.push(' ');
                    i += 2;
                } else {
                    push_masked(&mut masked, chars[i]);
                    i += 1;
                }
            }
            if depth > 0 {
                unterminated_block_comment = true;
            }
        } else if let Some(hashes) = raw_string_hashes(&chars, i) {
            // 原始字符串：无转义，直到 `"` 后紧跟同样数量的 `#`。
            let head = 2 + hashes;
            for _ in 0..head {
                masked.push(' ');
            }
            i += head;
            let mut closed = false;
            while i < n {
                if chars[i] == '"' && (1..=hashes).all(|k| i + k < n && chars[i + k] == '#') {
                    for _ in 0..=hashes {
                        masked.push(' ');
                    }
                    i += 1 + hashes;
                    closed = true;
                    break;
                }
                push_masked(&mut masked, chars[i]);
                i += 1;
            }
            if !closed {
                unterminated_string = true;
            }
        } else if c == '«' {
            masked.push(c);
            i += 1;
            let mut closed = false;
            while i < n {
                let ch = chars[i];
                masked.push(ch);
                i += 1;
                if ch == '»' {
                    closed = true;
                    break;
                }
                if ch == '\n' {
                    break;
                }
            }
            if !closed {
                unterminated_french_quote = true;
            }
        } else if c == '\'' {
            let prev_is_ident = i > 0 && is_ident_prev(chars[i - 1]);
            if !prev_is_ident {
                if i + 3 < n && chars[i + 1] == '\\' && chars[i + 2] != '\n' {
                    if chars[i + 2] == 'x' && i + 5 < n && chars[i + 5] == '\'' {
                        for &ch in &chars[i..i + 6] {
                            push_masked(&mut masked, ch);
                        }
                        i += 6;
                        continue;
                    }
                    if chars[i + 2] == 'u' && i + 7 < n && chars[i + 7] == '\'' {
                        for &ch in &chars[i..i + 8] {
                            push_masked(&mut masked, ch);
                        }
                        i += 8;
                        continue;
                    }
                    if chars[i + 3] == '\'' {
                        for &ch in &chars[i..i + 4] {
                            push_masked(&mut masked, ch);
                        }
                        i += 4;
                        continue;
                    }
                } else if i + 2 < n
                    && chars[i + 1] != '\''
                    && chars[i + 1] != '\\'
                    && chars[i + 1] != '\n'
                    && chars[i + 2] == '\''
                {
                    for &ch in &chars[i..i + 3] {
                        push_masked(&mut masked, ch);
                    }
                    i += 3;
                    continue;
                }
            }
            masked.push(c);
            i += 1;
        } else if c == '"' {
            masked.push(' ');
            i += 1;
            let mut closed = false;
            while i < n {
                if chars[i] == '\\' && i + 1 < n {
                    masked.push(' ');
                    push_masked(&mut masked, chars[i + 1]);
                    i += 2;
                } else if chars[i] == '"' {
                    masked.push(' ');
                    i += 1;
                    closed = true;
                    break;
                } else {
                    push_masked(&mut masked, chars[i]);
                    i += 1;
                }
            }
            if !closed {
                unterminated_string = true;
            }
        } else {
            masked.push(c);
            i += 1;
        }
    }

    LexResult {
        masked,
        normalized,
        unterminated_block_comment,
        unterminated_string,
        unterminated_french_quote,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalizes_crlf_and_preserves_lines() {
        let src = "import Mathlib\r\n-- /- fake\r\ntheorem a : True := by\r\n  trivial\r\n";
        let res = strip_lean_comments_and_strings(src);
        assert!(!res.has_lexical_warning());
        assert_eq!(res.normalized.matches('\n').count(), 4);
        assert_eq!(res.masked.matches('\n').count(), 4);
        assert!(res.masked.contains("theorem a : True"));
        assert!(!res.masked.contains("fake"));
    }

    #[test]
    fn handles_nested_block_comments_and_char_literals() {
        let src = "/- outer /- inner -/ still outer -/ def c := '\"' ; def s := \"/- sorry -/\"";
        let res = strip_lean_comments_and_strings(src);
        assert!(!res.has_lexical_warning());
        assert!(!res.masked.contains("outer"));
        assert!(!res.masked.contains("sorry"));
        assert!(res.masked.contains("def c :="));
        assert!(res.masked.contains("def s :="));
    }

    #[test]
    fn masked_lines_keep_byte_offsets_aligned() {
        let src = "theorem «αβ» (h : \"ℕ∑\") : True := -- ζ注释\n  trivial /- 中文 -/\n";
        let res = strip_lean_comments_and_strings(src);
        let m: Vec<&str> = res.masked.split('\n').collect();
        let o: Vec<&str> = res.normalized.split('\n').collect();
        assert_eq!(m.len(), o.len());
        for (a, b) in m.iter().zip(o.iter()) {
            assert_eq!(a.len(), b.len());
        }
        let col = m[0].find(":=").unwrap();
        assert!(o[0].is_char_boundary(col));
        assert_eq!(&o[0][col..col + 2], ":=");
    }

    #[test]
    fn masks_raw_strings_and_pseudo_keywords_in_strings() {
        let src = "def a := r#\"quote \" inside\nend Foo\"#\ndef b := \"\nnamespace X\n\"\ndef c := r\"plain\"\n";
        let res = strip_lean_comments_and_strings(src);
        assert!(!res.has_lexical_warning());
        assert!(!res.masked.contains("end Foo"));
        assert!(!res.masked.contains("namespace X"));
        assert!(!res.masked.contains("plain"));
        assert!(res.masked.contains("def c :="));
        // 标识符尾部的 `r` 不应被误判为原始字符串前缀。
        let res2 = strip_lean_comments_and_strings("def xr := 1\ndef s := \"ok\"\n");
        assert!(res2.masked.contains("def xr := 1"));
    }

    #[test]
    fn nested_and_doc_comment_boundaries() {
        let src = "/-- doc /- nested -/ still doc --/\ntheorem t : True := trivial\n/-! module doc -/\nend\n";
        let res = strip_lean_comments_and_strings(src);
        assert!(!res.has_lexical_warning());
        assert!(!res.masked.contains("doc"));
        assert!(res.masked.contains("theorem t : True"));
        assert!(res.masked.contains("\nend"));
    }

    #[test]
    fn flags_unterminated_comment() {
        let res = strip_lean_comments_and_strings("/- unclosed\ntheorem x : True := trivial");
        assert!(res.unterminated_block_comment);
        assert!(res.has_lexical_warning());
    }
}
