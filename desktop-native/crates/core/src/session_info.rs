//! Session metadata and title fallback from `session.py`: `info` / `_details`, sidebar
//! visibility and scanning, first user text with context and conversation-reference handling,
//! and `clip_title`.

use crate::attachments;
use serde_json::{Map, Value, json};
use std::cmp::Ordering;
use std::collections::HashMap;
use std::fs;
use std::io::ErrorKind;
use std::path::{Path, PathBuf};
use std::sync::Mutex;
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

/// `session._details`: enrich a parsed header object with meta/messages state, timestamps, title
/// and path. Unlike `info`, an empty header is still detailed (used by the sidebar cache).
pub fn details_with_header(path: &Path, mut data: Value, with_title: bool) -> Result<Value, String> {
    if !data.is_object() {
        data = json!({});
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

/// `session._details` with a freshly read header.
pub fn info_with_title(path: &Path, with_title: bool) -> Result<Value, String> {
    let data = parse_header(path)?;
    if data.as_object().is_none_or(|object| object.is_empty()) {
        return Ok(json!({}));
    }
    details_with_header(path, data, with_title)
}

/// `session.info(d)`: missing or non-object `session.json` returns `{}`; otherwise the header
/// enriched with turns, updated/asked timestamps, message visibility, title and meta.
pub fn info(path: &Path) -> Result<Value, String> {
    info_with_title(path, true)
}

/// `session.sidebar_visible`: retained conversations, messages or flow tasks stay in the sidebar.
pub fn sidebar_visible(home: &Path, session: &Value) -> bool {
    if python_truthy(session.get("turns"))
        || python_truthy(session.get("has_messages"))
        || python_truthy(session.get("keep_empty"))
    {
        return true;
    }
    let Some(parent) = session.get("tree_parent").and_then(Value::as_str) else {
        return false;
    };
    if !parent.starts_with("empty-") {
        return false;
    }
    if let Some(path) = session.get("path").and_then(Value::as_str)
        && Path::new(path).join("waterfall.json").exists()
    {
        return true;
    }
    let archived = python_truthy(session.get("archived"));
    let Some(id) = session.get("id").and_then(Value::as_str) else {
        return false;
    };
    crate::conversation_tree::registered_archive(home, archived, Some(parent), id).unwrap_or(false)
}

/// `session.all_sessions`: every visible session, most recently asked first.
pub fn all_sessions(home: &Path) -> Result<Vec<Value>, String> {
    let root = sessions_dir(home);
    if !root.is_dir() {
        return Ok(Vec::new());
    }
    let mut found = Vec::new();
    for entry in fs::read_dir(&root).map_err(|error| error.to_string())? {
        let entry = entry.map_err(|error| error.to_string())?;
        let path = entry.path();
        if !path.is_dir() || !path.join("session.json").exists() {
            continue;
        }
        let item = info(&path)?;
        if sidebar_visible(home, &item) {
            found.push(item);
        }
    }
    found.sort_by(|left, right| {
        let left = left.get("asked").and_then(Value::as_f64).unwrap_or(0.0);
        let right = right.get("asked").and_then(Value::as_f64).unwrap_or(0.0);
        right.partial_cmp(&left).unwrap_or(Ordering::Equal)
    });
    Ok(found)
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct FileStamp {
    inode: u64,
    size: u64,
    mtime_ns: i128,
    ctime_ns: i128,
}

#[cfg(unix)]
fn file_stamp(path: &Path) -> Result<Option<FileStamp>, String> {
    use std::os::unix::fs::MetadataExt;
    match fs::metadata(path) {
        Ok(meta) => Ok(Some(FileStamp {
            inode: meta.ino(),
            size: meta.size(),
            mtime_ns: i128::from(meta.mtime()) * 1_000_000_000 + i128::from(meta.mtime_nsec()),
            ctime_ns: i128::from(meta.ctime()) * 1_000_000_000 + i128::from(meta.ctime_nsec()),
        })),
        Err(error) if error.kind() == ErrorKind::NotFound => Ok(None),
        Err(error) => Err(error.to_string()),
    }
}

#[cfg(not(unix))]
fn file_stamp(path: &Path) -> Result<Option<FileStamp>, String> {
    match fs::metadata(path) {
        Ok(meta) => {
            let modified = meta
                .modified()
                .ok()
                .and_then(|time| time.duration_since(UNIX_EPOCH).ok())
                .map(|duration| duration.as_nanos() as i128)
                .unwrap_or(0);
            Ok(Some(FileStamp {
                inode: 0,
                size: meta.len(),
                mtime_ns: modified,
                ctime_ns: 0,
            }))
        }
        Err(error) if error.kind() == ErrorKind::NotFound => Ok(None),
        Err(error) => Err(error.to_string()),
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
struct FileStamps {
    meta: Option<FileStamp>,
    messages: Option<FileStamp>,
    transcript: Option<FileStamp>,
}

#[derive(Clone)]
struct SidebarEntry {
    stamp: FileStamp,
    header: Value,
    files: Option<FileStamps>,
    summary: Option<Value>,
}

impl SidebarEntry {
    fn new(path: &Path, stamp: FileStamp) -> Result<Self, String> {
        Ok(Self {
            stamp,
            header: parse_header(path)?,
            files: None,
            summary: None,
        })
    }

    fn read(&mut self, path: &Path) -> Result<Value, String> {
        let transcript = if python_truthy(self.header.get("title")) {
            None
        } else {
            file_stamp(&path.join("transcript.json"))?
        };
        let files = FileStamps {
            meta: file_stamp(&path.join(".state").join("meta.json"))?,
            messages: file_stamp(&path.join("messages.json"))?,
            transcript,
        };
        if self.files.as_ref() != Some(&files) {
            let mut summary = details_with_header(path, self.header.clone(), true)?;
            if let Some(meta) = summary.get("meta").and_then(Value::as_object) {
                let mut kept = Map::new();
                for key in ["status", "model_calls", "bash_calls"] {
                    if let Some(value) = meta.get(key) {
                        kept.insert(key.to_string(), value.clone());
                    }
                }
                if let Some(object) = summary.as_object_mut() {
                    object.insert("meta".to_string(), Value::Object(kept));
                }
            }
            self.summary = Some(summary);
            self.files = Some(files);
        }
        Ok(self.summary.clone().unwrap_or_else(|| json!({})))
    }
}

/// Per-server `session.SidebarIndex`: cache session summaries by file stamps, re-reading only
/// when `session.json` (or meta/messages/needed transcript) changes.
pub struct SidebarIndex {
    home: PathBuf,
    entries: Mutex<HashMap<PathBuf, SidebarEntry>>,
}

impl SidebarIndex {
    pub fn new(home: &Path) -> Self {
        Self {
            home: home.to_path_buf(),
            entries: Mutex::new(HashMap::new()),
        }
    }

    /// `SidebarIndex.unload`: release cached summaries for one project while keeping headers.
    pub fn unload(&self, project: &str) {
        let mut entries = self.entries.lock().unwrap_or_else(|error| error.into_inner());
        for entry in entries.values_mut() {
            if project_path(&entry.header) == Some(project) {
                entry.summary = None;
                entry.files = None;
            }
        }
    }

    /// `SidebarIndex.read`: scan session directories, applying `include` to each header before
    /// loading its details, and keep only sidebar-visible sessions.
    pub fn read(&self, include: &dyn Fn(&Value) -> bool) -> Result<Vec<Value>, String> {
        let mut guard = self.entries.lock().unwrap_or_else(|error| error.into_inner());
        let root = sessions_dir(&self.home);
        if !root.is_dir() {
            guard.clear();
            return Ok(Vec::new());
        }
        let mut paths = Vec::new();
        for item in fs::read_dir(&root).map_err(|error| error.to_string())? {
            let item = item.map_err(|error| error.to_string())?;
            let path = item.path();
            if path.is_dir() {
                paths.push(path);
            }
        }
        let previous = guard.clone();
        let mut entries = HashMap::new();
        let mut found = Vec::new();
        for path in paths {
            let Some(stamp) = file_stamp(&path.join("session.json"))? else {
                continue;
            };
            let entry = match previous.get(&path) {
                Some(entry) if entry.stamp == stamp => entry.clone(),
                _ => SidebarEntry::new(&path, stamp)?,
            };
            let include_entry = include(&entry.header);
            entries.insert(path.clone(), entry);
            if !include_entry {
                continue;
            }
            let result = entries
                .get_mut(&path)
                .ok_or_else(|| "sidebar entry vanished".to_string())
                .and_then(|entry| entry.read(&path));
            match result {
                Ok(summary) => {
                    if sidebar_visible(&self.home, &summary) {
                        found.push(summary);
                    }
                }
                Err(error) => {
                    if !path.join("session.json").exists() {
                        continue;
                    }
                    return Err(error);
                }
            }
        }
        *guard = entries;
        Ok(found)
    }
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

    fn write_messages(dir: &Path, records: &str) {
        fs::create_dir_all(dir).unwrap();
        fs::write(dir.join("messages.json"), records).unwrap();
    }

    #[test]
    fn all_sessions_filters_visible_rows_and_sorts_by_asked_desc() {
        let dir = tempfile::tempdir().unwrap();
        let home = dir.path();
        let base = sessions_dir(home);
        let older = base.join("older");
        write_session(&older, json!({"id": "older", "project": "/p"}));
        write_messages(&older, r#"[{"time": 2000000000}]"#);
        let newer = base.join("newer");
        write_session(&newer, json!({"id": "newer", "project": "/p"}));
        write_messages(&newer, r#"[{"time": 3000000000}]"#);

        let draft = base.join("draft");
        write_session(&draft, json!({"id": "draft", "project": "/p"}));
        let kept = base.join("kept");
        write_session(&kept, json!({"id": "kept", "project": "/p", "keep_empty": true}));

        let archived = base.join("archived");
        write_session(
            &archived,
            json!({"id": "archived", "project": "/p", "tree_parent": "empty-flow", "archived": true}),
        );
        let unregistered = base.join("unregistered");
        write_session(
            &unregistered,
            json!({"id": "unregistered", "tree_parent": "empty-flow", "archived": true}),
        );
        let flow_task = base.join("flow_task");
        write_session(
            &flow_task,
            json!({"id": "flow_task", "tree_parent": "empty-other"}),
        );
        fs::write(flow_task.join("waterfall.json"), "{}").unwrap();

        fs::write(
            crate::conversation_tree::tree_path(home),
            json!({
                "revision": 2,
                "projects": ["/p"],
                "children": {"": ["empty-flow"], "empty-flow": ["archived"], "archived": []},
                "promoted": {},
                "empty_nodes": {
                    "empty-flow": {
                        "project": "/p",
                        "title": "Flow",
                        "flow": {"order": ["archived"]}
                    }
                }
            })
            .to_string(),
        )
        .unwrap();

        let broken = base.join("broken");
        fs::create_dir_all(&broken).unwrap();
        fs::write(broken.join("session.json"), "[]").unwrap();
        write_messages(&broken, r#"[{"time": 4000000000}]"#);

        let rows = all_sessions(home).unwrap();
        let ids: Vec<&str> = rows.iter().filter_map(|row| row["id"].as_str()).collect();
        assert_eq!(&ids[..2], &["newer", "older"]);
        assert!(ids.contains(&"kept"));
        assert!(ids.contains(&"archived"));
        assert!(ids.contains(&"flow_task"));
        assert!(!ids.contains(&"draft"));
        assert!(!ids.contains(&"unregistered"));
        assert!(!ids.contains(&"broken"));
        assert!(rows.windows(2).all(|pair| {
            pair[0]["asked"].as_f64().unwrap() >= pair[1]["asked"].as_f64().unwrap()
        }));
        assert!(all_sessions(&home.join("missing")).unwrap().is_empty());
    }

    #[test]
    fn sidebar_index_caches_filters_invalidates_and_unloads_projects() {
        let dir = tempfile::tempdir().unwrap();
        let home = dir.path();
        let base = sessions_dir(home);
        let one = base.join("s1");
        write_session(&one, json!({"id": "s1", "project": "/p"}));
        fs::write(
            one.join("transcript.json"),
            json!({"items": [{"role": "user", "content": "Needle"}]}).to_string(),
        )
        .unwrap();
        write_messages(&one, r#"[{"time": 10}]"#);
        fs::write(
            one.join(".state").join("meta.json"),
            r#"{"turn": 1, "status": "idle", "model_calls": 2, "bash_calls": 3, "extra": 9}"#,
        )
        .unwrap();
        let two = base.join("s2");
        write_session(&two, json!({"id": "s2", "project": "/q"}));
        write_messages(&two, r#"[{"time": 20}]"#);
        let broken = base.join("broken");
        fs::create_dir_all(&broken).unwrap();
        fs::write(broken.join("session.json"), "[]").unwrap();
        write_messages(&broken, r#"[{"time": 5}]"#);
        let no_header = base.join("no_header");
        fs::create_dir_all(&no_header).unwrap();

        let index = SidebarIndex::new(home);
        let rows = index.read(&|_| true).unwrap();
        assert_eq!(rows.len(), 3);
        let one_row = rows.iter().find(|row| row["id"] == "s1").unwrap();
        assert_eq!(one_row["title"], "Needle");
        assert_eq!(one_row["meta"], json!({"status": "idle", "model_calls": 2, "bash_calls": 3}));
        let broken_row = rows.iter().find(|row| row["has_messages"] == true && row.get("id").is_none()).unwrap();
        assert_eq!(broken_row["asked"], 5.0);
        {
            let entries = index.entries.lock().unwrap();
            assert!(entries.get(&one).unwrap().summary.is_some());
            assert!(entries.get(&one).unwrap().files.is_some());
            assert!(entries.get(&two).unwrap().summary.is_some());
        }

        index.unload("/p");
        {
            let entries = index.entries.lock().unwrap();
            assert!(entries.get(&one).unwrap().summary.is_none());
            assert!(entries.get(&one).unwrap().files.is_none());
            assert!(entries.get(&two).unwrap().summary.is_some());
        }

        fs::write(
            one.join("transcript.json"),
            json!({"items": [{"role": "user", "content": "Changed longer"}]}).to_string(),
        )
        .unwrap();
        let only_q = index.read(&|header| header["project"] == "/q").unwrap();
        assert_eq!(only_q.len(), 1);
        assert_eq!(only_q[0]["id"], "s2");
        let rows = index.read(&|_| true).unwrap();
        let one_row = rows.iter().find(|row| row["id"] == "s1").unwrap();
        assert_eq!(one_row["title"], "Changed longer");

        fs::remove_dir_all(&two).unwrap();
        let rows = index.read(&|_| true).unwrap();
        assert!(rows.iter().all(|row| row.get("id") != Some(&json!("s2"))));
        let entries = index.entries.lock().unwrap();
        assert!(!entries.contains_key(&two));
        assert!(!entries.contains_key(&no_header));
    }
}
