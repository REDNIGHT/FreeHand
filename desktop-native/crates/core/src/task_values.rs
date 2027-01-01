//! Python-compatible task values from `task_panel.py`: SHA-256 digests over sorted JSON,
//! Unicode title normalisation (`title_key`, `title_hint`, `task_name`) and task file text.

use crate::task_casefold::casefold;
use crate::task_records::short_id;
use icu_normalizer::ComposingNormalizerBorrowed;
use serde_json::Value;
use sha2::{Digest as Sha2Digest, Sha256};

fn python_is_space(ch: char) -> bool {
    ch.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&ch)
}

pub fn normalize_nfc(text: &str) -> String {
    ComposingNormalizerBorrowed::new_nfc().normalize(text).into_owned()
}

pub fn normalize_nfkc(text: &str) -> String {
    ComposingNormalizerBorrowed::new_nfkc().normalize(text).into_owned()
}

fn write_escaped(out: &mut String, text: &str, ensure_ascii: bool) {
    out.push('"');
    for ch in text.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\u{08}' => out.push_str("\\b"),
            '\u{0c}' => out.push_str("\\f"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            ch if (ch as u32) < 0x20 => {
                use std::fmt::Write;
                let _ = write!(out, "\\u{:04x}", ch as u32);
            }
            ch if ensure_ascii && (ch as u32) >= 0x7f => {
                use std::fmt::Write;
                let code = ch as u32;
                if code <= 0xffff {
                    let _ = write!(out, "\\u{:04x}", code);
                } else {
                    let offset = code - 0x10000;
                    let high = 0xd800 + (offset >> 10);
                    let low = 0xdc00 + (offset & 0x3ff);
                    let _ = write!(out, "\\u{:04x}\\u{:04x}", high, low);
                }
            }
            ch => out.push(ch),
        }
    }
    out.push('"');
}

fn format_python_float(value: f64) -> String {
    if value.is_nan() {
        return "NaN".to_string();
    }
    if value.is_infinite() {
        return if value.is_sign_negative() {
            "-Infinity".to_string()
        } else {
            "Infinity".to_string()
        };
    }
    let text = format!("{value:?}");
    if let Some((mantissa, exponent)) = text.split_once('e') {
        let exp: i32 = exponent.parse().unwrap_or(0);
        let mantissa = mantissa.strip_suffix(".0").unwrap_or(mantissa);
        let sign = if exp < 0 { '-' } else { '+' };
        format!("{mantissa}e{sign}{:02}", exp.abs())
    } else if !text.contains('.') {
        format!("{text}.0")
    } else {
        text
    }
}

fn write_canonical(out: &mut String, value: &Value, ensure_ascii: bool) {
    match value {
        Value::Null => out.push_str("null"),
        Value::Bool(true) => out.push_str("true"),
        Value::Bool(false) => out.push_str("false"),
        Value::Number(number) => {
            if let Some(integer) = number.as_i64() {
                out.push_str(&integer.to_string());
            } else if let Some(integer) = number.as_u64() {
                out.push_str(&integer.to_string());
            } else if let Some(float) = number.as_f64() {
                out.push_str(&format_python_float(float));
            } else {
                out.push_str(&number.to_string());
            }
        }
        Value::String(text) => write_escaped(out, text, ensure_ascii),
        Value::Array(items) => {
            out.push('[');
            for (index, item) in items.iter().enumerate() {
                if index > 0 {
                    out.push_str(", ");
                }
                write_canonical(out, item, ensure_ascii);
            }
            out.push(']');
        }
        Value::Object(object) => {
            let mut entries: Vec<(&String, &Value)> = object.iter().collect();
            entries.sort_by(|left, right| left.0.cmp(right.0));
            out.push('{');
            for (index, (key, item)) in entries.into_iter().enumerate() {
                if index > 0 {
                    out.push_str(", ");
                }
                write_escaped(out, key, ensure_ascii);
                out.push_str(": ");
                write_canonical(out, item, ensure_ascii);
            }
            out.push('}');
        }
    }
}

/// `json.dumps(value, sort_keys=True)` with Python's default `ensure_ascii=True` and separators.
pub fn canonical_json(value: &Value) -> String {
    let mut out = String::new();
    write_canonical(&mut out, value, true);
    out
}

/// `task_panel.digest(value)`: SHA-256 of the sorted default JSON encoding, lowercase hex.
pub fn digest(value: &Value) -> String {
    let hasher = Sha256::digest(canonical_json(value).as_bytes());
    let mut hex = String::with_capacity(64);
    for byte in hasher {
        use std::fmt::Write;
        let _ = write!(hex, "{byte:02x}");
    }
    hex
}

/// `task_panel.title_key`: NFKC, full casefold, then remove all Python whitespace.
pub fn title_key(title: &str) -> String {
    let normalized = normalize_nfkc(title);
    casefold(&normalized)
        .chars()
        .filter(|ch| !python_is_space(*ch))
        .collect()
}

/// `task_panel.title_hint`: NFKC, casefold, then remove filename-hostile punctuation and
/// whitespace; empty titles fall back to `任务`.
pub fn title_hint(title: &str) -> String {
    let normalized = normalize_nfkc(title);
    let folded = casefold(&normalized);
    let mut hint = String::new();
    for ch in folded.chars() {
        let forbidden = matches!(ch, '<' | '>' | ':' | '"' | '/' | '\\' | '|' | '?' | '*' | '.' | '-')
            || (ch as u32) <= 0x1f
            || python_is_space(ch);
        if !forbidden {
            hint.push(ch);
        }
    }
    if hint.is_empty() { "任务".to_string() } else { hint }
}

fn write_pretty(out: &mut String, value: &Value, depth: usize) {
    match value {
        Value::Array(items) if !items.is_empty() => {
            out.push_str("[\n");
            for (index, item) in items.iter().enumerate() {
                if index > 0 {
                    out.push_str(",\n");
                }
                out.push_str(&" ".repeat(depth + 1));
                write_pretty(out, item, depth + 1);
            }
            out.push('\n');
            out.push_str(&" ".repeat(depth));
            out.push(']');
        }
        Value::Object(object) if !object.is_empty() => {
            out.push_str("{\n");
            for (index, (key, item)) in object.iter().enumerate() {
                if index > 0 {
                    out.push_str(",\n");
                }
                out.push_str(&" ".repeat(depth + 1));
                write_escaped(out, key, false);
                out.push_str(": ");
                write_pretty(out, item, depth + 1);
            }
            out.push('\n');
            out.push_str(&" ".repeat(depth));
            out.push('}');
        }
        Value::Array(_) => out.push_str("[]"),
        Value::Object(_) => out.push_str("{}"),
        _ => write_canonical(out, value, false),
    }
}

/// `json.dumps(item, ensure_ascii=False, indent=1) + "\n"` as written by `create_task` and
/// `session._atomic_write_json`.
pub fn task_file_text(value: &Value) -> String {
    let mut out = String::new();
    write_pretty(&mut out, value, 0);
    out.push('\n');
    out
}

/// `task_panel.task_name`: NFC title, forbidden filename characters replaced by `-`, outer
/// spaces/dots trimmed, UTF-8 byte limit 200 (197 bytes plus an ellipsis), then `-short.json`.
pub fn task_name(item: &Value) -> String {
    let title = item.get("title").and_then(Value::as_str).unwrap_or("");
    let id = item.get("id").and_then(Value::as_str).unwrap_or("");
    let normalized = normalize_nfc(title);
    let mut name = String::with_capacity(normalized.len());
    for ch in normalized.chars() {
        let forbidden = matches!(ch, '<' | '>' | ':' | '"' | '/' | '\\' | '|' | '?' | '*')
            || (ch as u32) <= 0x1f;
        name.push(if forbidden { '-' } else { ch });
    }
    let trimmed = name.trim_matches(|ch| ch == ' ' || ch == '.');
    let mut title_part = if trimmed.is_empty() {
        "任务".to_string()
    } else {
        trimmed.to_string()
    };
    if title_part.len() > 200 {
        let mut limit = 197;
        while !title_part.is_char_boundary(limit) {
            limit -= 1;
        }
        title_part.truncate(limit);
        title_part.push('…');
    }
    format!("{title_part}-{}.json", short_id(id))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn digest_matches_python_sorted_ascii_json() {
        let value = json!({
            "title": "测试",
            "id": "T-abcdef012345",
            "priority": null,
            "items": [1, true, "a\n\"b"],
            "nested": {"β": "x", "a": 2},
        });
        assert_eq!(
            canonical_json(&value),
            "{\"id\": \"T-abcdef012345\", \"items\": [1, true, \"a\\n\\\"b\"], \
             \"nested\": {\"a\": 2, \"\\u03b2\": \"x\"}, \"priority\": null, \
             \"title\": \"\\u6d4b\\u8bd5\"}"
        );
        assert_eq!(digest(&value), "ba1abc2403b9a4d29e98d4070e01fc7a68aca62c79454ab1df95e33aea1a6772");

        let floats = json!({"title": "Straße", "status": "todo", "value": 1.5, "x": 1.0,
            "y": 1e20, "z": 1e-5});
        assert_eq!(
            canonical_json(&floats),
            "{\"status\": \"todo\", \"title\": \"Stra\\u00dfe\", \"value\": 1.5, \
             \"x\": 1.0, \"y\": 1e+20, \"z\": 1e-05}"
        );
        assert_eq!(
            digest(&floats),
            "1a471c6d30d3b2d1a7393d11bea624f3f15ffcc5d12895317380b1f11d76d72b"
        );
    }

    #[test]
    fn title_normalisation_matches_python_nfkc_casefold_and_filtering() {
        assert_eq!(title_key("  Ａ\u{a0}B\tStraße  "), "abstrasse");
        assert_eq!(title_key("Straße Σς İ ﬃ"), "strasseσσi\u{307}ffi");
        assert_eq!(title_key("a\u{1f}b"), "ab");
        assert_eq!(title_hint("A B-C/D.E:F"), "abcdef");
        assert_eq!(title_hint("  "), "任务");
        assert_eq!(title_hint("Straße Σς İ ﬃ"), "strasseσσi\u{307}ffi");
    }

    #[test]
    fn task_name_sanitizes_trims_and_truncates_utf8_bytes() {
        let item = json!({"id": "T-abcdef012345", "title": "A/B:C*D?E\"F<G>H|I\\J\u{1}K . "});
        assert_eq!(task_name(&item), "A-B-C-D-E-F-G-H-I-J-K-abcdef01.json");
        assert_eq!(task_name(&json!({"id": "T-abcdef012345", "title": "   .  "})), "任务-abcdef01.json");

        let title = "😀".repeat(60);
        let name = task_name(&json!({"id": "T-abcdef012345", "title": title}));
        assert_eq!(name, format!("{}-abcdef01.json", "😀".repeat(49) + "…"));
        assert_eq!(name.trim_end_matches("-abcdef01.json").len(), 199);
    }

    #[test]
    fn task_file_text_matches_python_indent_one_json() {
        let item = json!({
            "id": "T-abcdef012345",
            "title": "测试",
            "priority": "P0",
            "tags": ["a", "b"],
            "empty": {},
            "nested": {"k": "值", "flag": true, "n": null},
        });
        assert_eq!(
            task_file_text(&item),
            "{\n \"empty\": {},\n \"id\": \"T-abcdef012345\",\n \"nested\": {\n  \
             \"flag\": true,\n  \"k\": \"值\",\n  \"n\": null\n },\n \"priority\": \"P0\",\n \
             \"tags\": [\n  \"a\",\n  \"b\"\n ],\n \"title\": \"测试\"\n}\n"
        );
    }
}
