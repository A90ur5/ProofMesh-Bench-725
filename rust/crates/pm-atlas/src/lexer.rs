//! Lean 4 单遍词法清理器。
//!
//! 功能：
//! - 将 CRLF/CR 归一化为 LF，保留原始行号映射；
//! - 屏蔽 `-- ...` 行注释、嵌套 `/- ... -/` 块注释、字符串字面量与字符字面量；
//! - 正确识别法式引号标识符 `«...»`，防止其中的 `--` / `/-` 误触发注释状态；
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
                masked.push(' ');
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
                    masked.push(if chars[i] == '\n' { '\n' } else { ' ' });
                    i += 1;
                }
            }
            if depth > 0 {
                unterminated_block_comment = true;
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
                        for _ in 0..6 {
                            masked.push(' ');
                        }
                        i += 6;
                        continue;
                    }
                    if chars[i + 2] == 'u' && i + 7 < n && chars[i + 7] == '\'' {
                        for _ in 0..8 {
                            masked.push(' ');
                        }
                        i += 8;
                        continue;
                    }
                    if chars[i + 3] == '\'' {
                        for _ in 0..4 {
                            masked.push(' ');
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
                    masked.push(' ');
                    masked.push(' ');
                    masked.push(' ');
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
                    masked.push(if chars[i + 1] == '\n' { '\n' } else { ' ' });
                    i += 2;
                } else if chars[i] == '"' {
                    masked.push(' ');
                    i += 1;
                    closed = true;
                    break;
                } else {
                    masked.push(if chars[i] == '\n' { '\n' } else { ' ' });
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
    fn flags_unterminated_comment() {
        let res = strip_lean_comments_and_strings("/- unclosed\ntheorem x : True := trivial");
        assert!(res.unterminated_block_comment);
        assert!(res.has_lexical_warning());
    }
}
