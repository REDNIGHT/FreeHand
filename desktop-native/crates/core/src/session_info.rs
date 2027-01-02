//! Session metadata and title fallback from `session.py`: `info` / `_details`, first user text
//! with context and conversation-reference handling, and `clip_title`.

use crate::attachments;
use serde_json::{Value, json};
use std::fs;
use std::io::ErrorKind;
use std::path::{Path, PathBuf};
use std::time::UNIX_EPOCH;

fn python_truthy(value: Option<&Value>) -> bool {
    match value {
        None | Some(Value::Null) => false,
        Some(Value::Bool(flag)) => *flag,
        Some(Value::Number(number)) => number.as_f64().is_some_and(|value| value != 0.0 && !value.is_nan()),
        Some(Value::String(text)) => !text.is_empty(),
        Some(Value::Array(items)) => !items.is_empty(),
        Some(Value::Object(map)) => !map.is_empty(),
    }
}

pub fn sessions_dir(home: &Path) -> PathBuf {
    home.join("sessions")
}

/// `session.project_path`: the selected folder, falling back to `cwd` only when `project` is absent
/// (a present null `project` stays `None`).
pub fn project_path(info: &Value) -> Option<&str> {
    let object = info.as_object()?;
    match object.get("project") {
        Some(value) => value.as_str(),
        None => object.get("cwd").and_then(Value::as_str),
    }
}

fn read_text(path: &Path) -> Result<Vec<u8>, std::io::Error> {
    fs::read(path)
}

fn parse_header(path: &Path) -> Result<Value, String> {
    let bytes = match read_text(&path.join("session.json")) {
        Ok(bytes) => bytes,
        Err(error) if error.kind() == ErrorKind::NotFound => return Ok(json!({})),
        Err(error) => return Err(error.to_string()),
    };
    let data = match serde_json::from_slice::<Value>(&bytes) {
        Ok(value) => value,
        Err(_) => return Ok(json!({})),
    };
    if data.as_object().is_some_and(|object| !object.is_empty()) {
        Ok(data)
    } else {
        Ok(json!({}))
    }
}

fn read_meta(path: &Path) -> Result<Value, String> {
    let meta_path = path.join(".state").join("meta.json");
    let bytes = match read_text(&meta_path) {
        Ok(bytes) => bytes,
        Err(error) if error.kind() == ErrorKind::NotFound => return Ok(json!({})),
        Err(error) => return Err(error.to_string()),
    };
    match serde_json::from_slice::<Value>(&bytes) {
        Ok(value @ Value::Object(_)) => Ok(value),
        _ => Ok(json!({})),
    }
}

fn file_mtime(path: &Path) -> Result<f64, String> {
    let metadata = fs::metadata(path).map_err(|error| error.to_string())?;
    let modified = metadata.modified().map_err(|error| error.to_string())?;
    Ok(modified
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_secs_f64())
        .unwrap_or(0.0))
}

fn python_float(value: &Value) -> Option<f64> {
    match value {
        Value::Number(number) => number.as_f64(),
        Value::Bool(flag) => Some(if *flag { 1.0 } else { 0.0 }),
        Value::String(text) => text.trim().parse::<f64>().ok(),
        _ => None,
    }
}

fn splitlines_first(text: &str) -> &str {
    for (index, ch) in text.char_indices() {
        if matches!(
            ch,
            '\n' | '\r' | '\x0b' | '\x0c' | '\x1c' | '\x1d' | '\x1e' | '\u{0085}' | '\u{2028}' | '\u{2029}'
        ) {
            return &text[..index];
        }
    }
    text
}

/// `session.clip_title`: cut a too-long first line at a word when possible, trim trailing
/// punctuation and append an ellipsis.
pub fn clip_title(line: &str, limit: usize) -> String {
    if limit == 0 || line.chars().count() <= limit {
        return line.to_string();
    }
    let chars: Vec<char> = line.chars().collect();
    let mut cut: String = chars[..limit - 1].iter().collect();
    if let Some(space) = cut.rfind(' ') {
        let space_index = cut[..space].chars().count();
        if space_index > limit / 2 {
            cut.truncate(space);
        }
    }
    let trimmed = cut.trim_end_matches([' ', ',', ';', ':', '-']);
    format!("{trimmed}…")
}

fn transcript_items(path: &Path) -> Vec<Value> {
    let Ok(bytes) = read_text(&path.join("transcript.json")) else {
        return Vec::new();
    };
    let Ok(data) = serde_json::from_slice::<Value>(&bytes) else {
        return Vec::new();
    };
    let items = match &data {
        Value::Object(object) => object.get("items"),
        other => Some(other),
    };
    let Some(Value::Array(items)) = items else {
        return Vec::new();
    };
    items.iter().filter(|item| item.is_object()).cloned().collect()
}

fn fallback_title(path: &Path) -> String {
    for item in transcript_items(path) {
        if item.get("role").and_then(Value::as_str) != Some("user") {
            continue;
        }
        let content = item.get("content").filter(|value| python_truthy(Some(value)));
        let text = match content {
            Some(Value::String(text)) => text.clone(),
            Some(Value::Array(parts)) => parts
                .iter()
                .filter_map(|part| {
                    let part = part.as_object()?;
                    part.get("text").and_then(Value::as_str).map(str::to_string)
                })
                .collect::<String>(),
            _ => String::new(),
        };
        let after_context = text.rsplit_once("</context>").map(|(_, rest)| rest).unwrap_or(text.as_str());
        let text = after_context.trim();
        let title = attachments::message_title(text);
        if !title.is_empty() || text.is_empty() {
            return title;
        }
        let rendered = attachments::reference_titles(text);
        let first = splitlines_first(&rendered);
        return clip_title(first, 80);
    }
    String::new()
}

/// `session.first_user_text`: the first user message's title-worthy text, without a leading
/// `<context>` block; missing or unreadable transcripts yield an empty title.
pub fn first_user_text(path: &Path) -> String {
    if fs::metadata(path.join("transcript.json")).is_err() {
        return String::new();
    }
    fallback_title(path)
}

/// `session._details` with the optional title fallback toggled.
pub fn info_with_title(path: &Path, with_title: bool) -> Result<Value, String> {
    let mut data = parse_header(path)?;
    if data.as_object().is_none_or(|object| object.is_empty()) {
        return Ok(json!({}));
    }
    let meta = read_meta(path)?;
    let meta_filled = python_truthy(Some(&meta));
    let named = python_truthy(data.get("title"));
    let turns = meta.get("turn").cloned().unwrap_or_else(|| json!(0));
    let updated = if meta_filled {
        file_mtime(&path.join(".state").join("meta.json"))?
    } else {
        file_mtime(&path.join("session.json"))?
    };
    let object = data.as_object_mut().ok_or_else(|| "session header is not an object".to_string())?;
    object.insert("turns".to_string(), turns);
    object.insert("updated".to_string(), json!(updated));

    let mut asked = 0.0f64;
    let mut has_messages = false;
    if let Ok(bytes) = read_text(&path.join("messages.json")) {
        if let Ok(Value::Array(records)) = serde_json::from_slice::<Value>(&bytes) {
            if let Some(time) = records
                .last()
                .and_then(Value::as_object)
                .and_then(|record| record.get("time"))
                .and_then(python_float)
            {
                asked = time;
                has_messages = true;
                let command_title = records
                    .first()
                    .and_then(Value::as_object)
                    .and_then(|record| record.get("command_title"))
                    .filter(|title| python_truthy(Some(title)));
                if !python_truthy(object.get("title"))
                    && let Some(title) = command_title
                {
                    object.insert("title".to_string(), title.clone());
                }
            }
        }
    }
    object.insert("asked".to_string(), json!(if asked == 0.0 { updated } else { asked }));
    object.insert("has_messages".to_string(), json!(has_messages));
    if with_title {
        let existing = object.get("title").filter(|title| python_truthy(Some(title))).cloned();
        let title = existing.unwrap_or_else(|| json!(first_user_text(path)));
        let quoted = !named && title.as_str().is_some_and(|text| text.contains("<q>"));
        object.insert("title".to_string(), title);
        if quoted {
            object.insert("quoted_title".to_string(), json!(true));
        }
    }
    object.insert("path".to_string(), json!(path.to_string_lossy()));
    object.insert("meta".to_string(), meta);
    Ok(data)
}

/// `session.info(d)`: missing or non-object `session.json` returns `{}`; otherwise the header
/// enriched with turns, updated/asked timestamps, message visibility, title and meta.
pub fn info(path: &Path) -> Result<Value, String> {
    info_with_title(path, true)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::fs;

    fn write_session(dir: &Path, header: Value) {
        fs::create_dir_all(dir.join(".state")).unwrap();
        fs::write(dir.join("session.json"), header.to_string()).unwrap();
    }

    #[test]
    fn info_reads_meta_messages_and_transcript_title_fallback() {
        let dir = tempfile::tempdir().unwrap();
        let home = dir.path();
        let session = sessions_dir(home).join("s1");
        write_session(
            &session,
            json!({"id": "s1", "interactive": true, "project": "/work/a"}),
        );
        fs::write(session.join(".state").join("meta.json"), r#"{"turn": 3, "status": "idle"}"#).unwrap();
        fs::write(
            session.join("messages.json"),
            r#"[{"time": 100.0}, {"time": 1700.5}]"#,
        )
        .unwrap();
        fs::write(
            session.join("transcript.json"),
            json!({"items": [
                {"role": "assistant", "content": "ignored"},
                {"role": "user", "content": "ctx</context>  Hello <q>world?</q>  "}
            ]})
            .to_string(),
        )
        .unwrap();
        let got = info(&session).unwrap();
        assert_eq!(got["id"], "s1");
        assert_eq!(got["turns"], 3);
        assert_eq!(got["asked"], 1700.5);
        assert_eq!(got["has_messages"], true);
        assert_eq!(got["title"], "Hello <q>world?</q>");
        assert_eq!(got["quoted_title"], true);
        assert_eq!(got["path"], json!(session.to_string_lossy()));
        assert_eq!(got["meta"]["status"], "idle");
        let without_title = info_with_title(&session, false).unwrap();
        assert!(without_title.get("title").is_none());
        assert!(without_title.get("quoted_title").is_none());

        let none = info(&sessions_dir(home).join("missing")).unwrap();
        assert_eq!(none, json!({}));
        let not_object = sessions_dir(home).join("list");
        fs::create_dir_all(&not_object).unwrap();
        fs::write(not_object.join("session.json"), "[]").unwrap();
        assert_eq!(info(&not_object).unwrap(), json!({}));
    }

    #[test]
    fn info_reads_reference_and_part_content_titles_and_named_titles() {
        let dir = tempfile::tempdir().unwrap();
        let base = sessions_dir(dir.path());
        let refs_session = base.join("refs");
        write_session(&refs_session, json!({"id": "refs", "interactive": true, "cwd": "/p"}));
        let refs = attachments::conversation_references(&[("id-1".to_string(), "Alpha".to_string())]);
        fs::write(
            refs_session.join("transcript.json"),
            json!({"items": [{"role": "user", "content": refs}]}).to_string(),
        )
        .unwrap();
        let got = info(&refs_session).unwrap();
        assert_eq!(got["title"], "Alpha");
        assert!(got.get("quoted_title").is_none());
        assert_eq!(project_path(&got), Some("/p"));

        let named = base.join("named");
        write_session(&named, json!({"id": "named", "interactive": true, "project": "/p",
                                     "title": "Named <q>tag</q>"}));
        fs::write(
            named.join("transcript.json"),
            json!({"items": [{"role": "user", "content": [{"text": "Other"}]}]}).to_string(),
        )
        .unwrap();
        let got = info(&named).unwrap();
        assert_eq!(got["title"], "Named <q>tag</q>");
        assert!(got.get("quoted_title").is_none());
        assert_eq!(got["asked"], got["updated"]);
        assert_eq!(got["has_messages"], false);

        let parts = base.join("parts");
        write_session(&parts, json!({"id": "parts", "interactive": true, "project": "/p"}));
        fs::write(
            parts.join("transcript.json"),
            json!({"items": [{"role": "user", "content": [
                {"text": "ctx</context> "},
                {"text": "Part "},
                {"text": "title"},
                {"image": "x"}
            ]}]})
            .to_string(),
        )
        .unwrap();
        assert_eq!(info(&parts).unwrap()["title"], "Part title");
    }

    #[test]
    fn info_uses_command_title_and_recovers_from_invalid_messages() {
        let dir = tempfile::tempdir().unwrap();
        let session = sessions_dir(dir.path()).join("s1");
        write_session(&session, json!({"id": "s1", "interactive": true, "project": "/p"}));
        fs::write(
            session.join("messages.json"),
            r#"[{"time": 1, "command_title": "Command Q"}, {"time": "2.5"}]"#,
        )
        .unwrap();
        let got = info(&session).unwrap();
        assert_eq!(got["title"], "Command Q");
        assert_eq!(got["asked"], 2.5);
        assert_eq!(got["has_messages"], true);

        fs::write(session.join("messages.json"), r#"[{"time": 1}, {"time": "bad"}]"#).unwrap();
        let got = info(&session).unwrap();
        assert_eq!(got["has_messages"], false);
        assert_eq!(got["asked"], got["updated"]);
        assert_eq!(got["title"], "");

        fs::write(session.join("messages.json"), "{bad").unwrap();
        fs::write(session.join("transcript.json"), "{bad").unwrap();
        let got = info(&session).unwrap();
        assert_eq!(got["has_messages"], false);
        assert_eq!(got["title"], "");
        assert!(got.get("quoted_title").is_none());
    }

    #[test]
    fn clip_title_breaks_at_words_and_trims_punctuation() {
        let no_space = "x".repeat(50) + " " + &"y".repeat(40);
        assert_eq!(clip_title(&no_space, 80), "x".repeat(50) + "…");
        let early_space = "a b".to_string() + &"z".repeat(100);
        assert_eq!(clip_title(&early_space, 20), "a b".to_string() + &"z".repeat(16) + "…");
        let punctuation = "x".repeat(50) + "," + &"y".repeat(40);
        assert_eq!(clip_title(&punctuation, 52), "x".repeat(50) + "…");
        assert_eq!(clip_title("一二三四五六七八九十十一", 10), "一二三四五六七八九…");
        assert_eq!(clip_title("short", 80), "short");
        assert_eq!(clip_title("exact", 5), "exact");
    }
}
