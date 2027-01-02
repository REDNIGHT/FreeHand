//! Message attachment helpers from `attachments.py`: conversation-reference wire blocks, title
//! labels derived from them, and the model image budget.

use serde_json::Value;
use std::collections::BTreeSet;
use std::fs::File;
use std::io::Read;
use std::path::Path;

pub const INPUT_MAX: usize = 20_000_000;
pub const IMAGES_MAX: usize = 8;
pub const OUTPUT_MAX: i64 = 4_000_000;
pub const OUTPUT_MIN: i64 = 1024;
pub const REFS_OPEN: &str = "<conversation_references>";
pub const REFS_CLOSE: &str = "</conversation_references>";

fn json_string(value: &str) -> String {
    serde_json::to_string(value).unwrap_or_else(|_| "\"\"".to_string())
}

/// `attachments.read`: read at most `INPUT_MAX + 1` bytes so callers can reject oversized files
/// without loading them whole.
pub fn read(path: &Path) -> Result<Vec<u8>, String> {
    let file = File::open(path).map_err(|error| error.to_string())?;
    let mut data = Vec::new();
    file.take(INPUT_MAX as u64 + 1)
        .read_to_end(&mut data)
        .map_err(|error| error.to_string())?;
    Ok(data)
}

/// `attachments.conversation_references`: Python's default `json.dumps` spacing, keeping non-ASCII
/// text while escaping angle brackets so the wire block cannot close early.
pub fn conversation_references(refs: &[(String, String)]) -> String {    let items: Vec<String> = refs
        .iter()
        .map(|(id, title)| format!("{{\"id\": {}, \"title\": {}}}", json_string(id), json_string(title)))
        .collect();
    let data = format!("[{}]", items.join(", "));
    let data = data.replace('<', "\\u003c").replace('>', "\\u003e");
    format!("{REFS_OPEN}{data}{REFS_CLOSE}")
}

fn reference_blocks(text: &str) -> Vec<(usize, usize, &str)> {
    let mut blocks = Vec::new();
    let mut offset = 0;
    while let Some(found) = text[offset..].find(REFS_OPEN) {
        let start = offset + found;
        let body_start = start + REFS_OPEN.len();
        let rest = &text[body_start..];
        if let Some(close_at) = rest.find("]</conversation_references>") {
            let body = &rest[..close_at + 1];
            let end = body_start + close_at + 1 + REFS_CLOSE.len();
            if body.starts_with('[') && !body.contains('<') {
                blocks.push((start, end, body));
                offset = end;
                continue;
            }
        }
        offset = start + REFS_OPEN.len();
    }
    blocks
}

fn reference_label(body: &str) -> String {
    let Ok(value) = serde_json::from_str::<Value>(body) else {
        return String::new();
    };
    let Some(items) = value.as_array() else {
        return String::new();
    };
    let mut names = Vec::new();
    for item in items {
        let Some(object) = item.as_object() else {
            return String::new();
        };
        let Some(title) = object.get("title").and_then(Value::as_str) else {
            return String::new();
        };
        let Some(id) = object.get("id").and_then(Value::as_str) else {
            return String::new();
        };
        names.push(if title.is_empty() { id.to_string() } else { title.to_string() });
    }
    names.join(" · ")
}

/// `attachments.reference_titles`: a conversation label in a title never exposes the wire format.
pub fn reference_titles(text: &str) -> String {
    let mut out = String::new();
    let mut offset = 0;
    for (start, end, body) in reference_blocks(text) {
        out.push_str(&text[offset..start]);
        let label = reference_label(body);
        if label.is_empty() {
            out.push_str(&text[start..end]);
        } else {
            out.push_str(&label);
        }
        offset = end;
    }
    out.push_str(&text[offset..]);
    out
}

/// `attachments.message_title`: a references-only message keeps each chip's name.
pub fn message_title(text: &str) -> String {
    if !text.starts_with(REFS_OPEN) {
        return String::new();
    }
    let blocks = reference_blocks(text);
    let mut remaining = String::new();
    let mut offset = 0;
    let mut names = Vec::new();
    for (start, end, body) in &blocks {
        remaining.push_str(&text[offset..*start]);
        offset = *end;
        let label = reference_label(body);
        if label.is_empty() {
            return String::new();
        }
        names.push(label);
    }
    remaining.push_str(&text[offset..]);
    if !remaining.trim().is_empty() || names.is_empty() {
        return String::new();
    }
    names.join(" · ")
}

/// `attachments.budget`: a session may need a smaller copy for its model or gateway.
pub fn image_budget(cfg: &Value) -> i64 {
    match cfg.get("image_max_bytes") {
        Some(Value::Number(number)) if number.as_i64().is_some() && !number.is_f64() => {
            let limit = number.as_i64().unwrap_or(OUTPUT_MAX);
            if limit > 0 { limit.min(OUTPUT_MAX) } else { OUTPUT_MAX }
        }
        _ => OUTPUT_MAX,
    }
}

/// Unique IDs in first-seen order (`dict.fromkeys`).
pub fn unique_ids(ids: &[String]) -> Vec<String> {
    let mut seen = BTreeSet::new();
    ids.iter().filter(|id| seen.insert((*id).clone())).cloned().collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn conversation_references_escape_angles_and_keep_python_spacing() {
        let refs = vec![
            ("a".to_string(), "A <first>".to_string()),
            ("b".to_string(), "B".to_string()),
        ];
        assert_eq!(
            conversation_references(&refs),
            "<conversation_references>[{\"id\": \"a\", \"title\": \"A \\u003cfirst\\u003e\"}, \
{\"id\": \"b\", \"title\": \"B\"}]</conversation_references>"
        );
        assert_eq!(
            reference_titles(&format!("see {}", conversation_references(&refs))),
            "see A <first> · B"
        );
        let empty_title = vec![("id-1".to_string(), String::new())];
        assert_eq!(reference_titles(&conversation_references(&empty_title)), "id-1");
    }

    #[test]
    fn reference_titles_keep_malformed_blocks_and_message_title_requires_only_refs() {
        let good = conversation_references(&[("a".to_string(), "A".to_string())]);
        let bad = "<conversation_references>[{\"id\": 1}]</conversation_references>";
        let opener = "<conversation_references>[not json]</conversation_references>";
        let text = format!("x {bad} y {good} z {opener}");
        assert_eq!(reference_titles(&text), format!("x {bad} y A z {opener}"));
        assert_eq!(message_title(&good), "A");
        let two = conversation_references(&[("a".to_string(), "A".to_string()), ("b".to_string(), "B".to_string())]);
        assert_eq!(message_title(&format!("{two}\n")), "A · B");
        assert_eq!(message_title(&format!("{good} hello")), "");
        assert_eq!(message_title("hello"), "");
        assert_eq!(message_title(&format!(" {good}")), "");
        assert_eq!(message_title(&bad), "");
        assert_eq!(message_title(&format!("{good}{}", good.clone())), "A · A");
    }

    #[test]
    fn budget_clamps_positive_integer_limits_and_rejects_bool_or_float() {
        assert_eq!(image_budget(&json!({})), OUTPUT_MAX);
        assert_eq!(image_budget(&json!({"image_max_bytes": 1024})), 1024);
        assert_eq!(image_budget(&json!({"image_max_bytes": OUTPUT_MAX + 1})), OUTPUT_MAX);
        assert_eq!(image_budget(&json!({"image_max_bytes": 0})), OUTPUT_MAX);
        assert_eq!(image_budget(&json!({"image_max_bytes": -5})), OUTPUT_MAX);
        assert_eq!(image_budget(&json!({"image_max_bytes": true})), OUTPUT_MAX);
        assert_eq!(image_budget(&json!({"image_max_bytes": 1024.5})), OUTPUT_MAX);
        assert_eq!(image_budget(&json!({"image_max_bytes": "1024"})), OUTPUT_MAX);
    }

    #[test]
    fn unique_ids_keep_first_occurrence() {
        let ids = vec!["a".to_string(), "b".to_string(), "a".to_string(), "c".to_string()];
        assert_eq!(unique_ids(&ids), vec!["a".to_string(), "b".to_string(), "c".to_string()]);
    }

    #[test]
    fn read_caps_at_input_max_plus_one_and_surfaces_open_errors() {
        let dir = tempfile::tempdir().unwrap();
        let small = dir.path().join("small.bin");
        std::fs::write(&small, b"image").unwrap();
        assert_eq!(read(&small).unwrap(), b"image");
        assert!(read(&dir.path().join("missing.bin")).is_err());

        let huge = dir.path().join("huge.bin");
        let file = File::create(&huge).unwrap();
        file.set_len(INPUT_MAX as u64 + 10).unwrap();
        let bytes = read(&huge).unwrap();
        assert_eq!(bytes.len(), INPUT_MAX + 1);
    }
}
