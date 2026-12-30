//! Drafts, attachments and preference synchronisation (the logic behind `localStorage` + `web/state.js`).

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use std::collections::BTreeMap;
use std::path::Path;

pub const MAX_IMAGES: usize = 8;
pub const MAX_IMAGE_BYTES: u64 = 20_000_000;
pub const DEFAULT_IMAGE_BUDGET: u64 = 4_000_000;
pub const MIN_IMAGE_BUDGET: u64 = 1_024;
pub const MAX_IMAGE_BUDGET: u64 = 4_000_000;

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct Attachment {
    pub name: String,
    /// MIME type, e.g. `image/png` or `image/jpeg`.
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub size: u64,
    #[serde(default)]
    pub original_size: u64,
    #[serde(default)]
    pub path: Option<String>,
    /// Base64 image data once the file has been read (what the web client sends as `images[].data`).
    #[serde(default)]
    pub data: Option<String>,
}

pub const IMAGE_ONLY_TEXT: &str = "(see the image)";

/// Quote a path containing whitespace the same way `quotePath()` does.
pub fn quote_path(path: &str) -> String {
    if path.chars().any(char::is_whitespace) {
        serde_json::to_string(path).unwrap_or_else(|_| path.to_string())
    } else {
        path.to_string()
    }
}

/// Append attached file paths to the typed text (`withFiles()`).
pub fn with_files(text: &str, files: &[String]) -> String {
    let mut parts = vec![text.to_string()];
    parts.extend(files.iter().map(|path| quote_path(path)));
    parts
        .into_iter()
        .filter(|part| !part.is_empty())
        .collect::<Vec<_>>()
        .join("\n\n")
}

/// The text actually posted for a draft: attached files joined in, `(see the image)` for image-only drafts.
pub fn message_text(draft: &Draft) -> String {
    let text = with_files(draft.text.trim(), &draft.files);
    if text.is_empty() && !draft.attachments.is_empty() {
        IMAGE_ONLY_TEXT.into()
    } else {
        text
    }
}

/// Validate an attachment before reading it; mirrors the browser's accepted image list.
pub fn validate_attachment(name: &str, kind: &str, size: u64) -> Result<(), String> {
    const ACCEPTED: [&str; 4] = ["image/png", "image/jpeg", "image/gif", "image/webp"];
    if !ACCEPTED.contains(&kind) {
        return Err(format!(
            "{name}: only PNG, JPEG, GIF and WebP images are supported."
        ));
    }
    if size > MAX_IMAGE_BYTES {
        return Err(format!("{name}: the image is larger than 20 MB."));
    }
    Ok(())
}

pub fn validate_attachment_count(count: usize) -> Result<(), String> {
    if count > MAX_IMAGES {
        return Err(format!("Attach at most {MAX_IMAGES} images per message."));
    }
    Ok(())
}

/// Sending budget for images: the session's `image_max_bytes`, clamped to the documented range.
pub fn image_budget(configured: Option<u64>) -> u64 {
    configured
        .unwrap_or(DEFAULT_IMAGE_BUDGET)
        .clamp(MIN_IMAGE_BUDGET, MAX_IMAGE_BUDGET)
}

pub fn needs_resize(size: u64, budget: u64) -> bool {
    size > budget
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct Draft {
    #[serde(default)]
    pub text: String,
    #[serde(default)]
    pub attachments: Vec<Attachment>,
    #[serde(default)]
    pub files: Vec<String>,
}

impl Draft {
    pub fn is_empty(&self) -> bool {
        self.text.trim().is_empty() && self.attachments.is_empty() && self.files.is_empty()
    }
}

/// Draft key shared by the recent list and the new-session page.
pub fn draft_key(session: Option<&str>, new_parent: Option<&str>, project: Option<&str>) -> String {
    if let Some(session) = session {
        session.to_string()
    } else if let Some(parent) = new_parent {
        format!("new:{parent}")
    } else if let Some(project) = project {
        format!("new-project:{project}")
    } else {
        "new".into()
    }
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct DraftStore {
    #[serde(default)]
    pub drafts: BTreeMap<String, Draft>,
    /// Last timestamp each session was read (0 means marked manually unread).
    #[serde(default)]
    pub seen: BTreeMap<String, u64>,
    #[serde(default)]
    pub prefs: BTreeMap<String, Value>,
}

impl DraftStore {
    pub fn load(path: &Path) -> Self {
        std::fs::read_to_string(path)
            .ok()
            .and_then(|text| serde_json::from_str(&text).ok())
            .unwrap_or_default()
    }

    pub fn save(&self, path: &Path) -> std::io::Result<()> {
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent)?;
        }
        let text = serde_json::to_string(self).unwrap_or_else(|_| "{}".into());
        std::fs::write(path, text)
    }

    pub fn draft(&self, key: &str) -> Option<&Draft> {
        self.drafts.get(key).filter(|draft| !draft.is_empty())
    }

    pub fn draft_mut(&mut self, key: &str) -> &mut Draft {
        self.drafts.entry(key.to_string()).or_default()
    }

    pub fn set_text(&mut self, key: &str, text: impl Into<String>) {
        let text = text.into();
        if text.is_empty() {
            if let Some(draft) = self.drafts.get_mut(key) {
                draft.text.clear();
                if draft.is_empty() {
                    self.drafts.remove(key);
                }
            }
        } else {
            self.draft_mut(key).text = text;
        }
    }

    pub fn attach(&mut self, key: &str, attachment: Attachment) -> Result<(), String> {
        validate_attachment(&attachment.name, &attachment.kind, attachment.size)?;
        let draft = self.draft_mut(key);
        validate_attachment_count(draft.attachments.len() + 1)?;
        draft.attachments.push(attachment);
        Ok(())
    }

    pub fn remove_attachment(&mut self, key: &str, name: &str) {
        if let Some(draft) = self.drafts.get_mut(key) {
            draft.attachments.retain(|item| item.name != name);
            if draft.is_empty() {
                self.drafts.remove(key);
            }
        }
    }

    /// Take the draft when a session is sent, leaving the store empty for that key.
    pub fn take(&mut self, key: &str) -> Option<Draft> {
        self.drafts.remove(key).filter(|draft| !draft.is_empty())
    }

    pub fn has_draft(&self, key: &str) -> bool {
        self.draft(key).is_some()
    }

    pub fn mark_seen(&mut self, session: &str, at: u64) {
        let current = self.seen.get(session).copied().unwrap_or(0);
        self.seen.insert(session.to_string(), current.max(at));
    }

    pub fn mark_unread(&mut self, session: &str) {
        self.seen.insert(session.to_string(), 0);
    }

    pub fn seen_at(&self, session: &str) -> Option<u64> {
        self.seen.get(session).copied()
    }
}

/// Keys whose contents are merged per entry instead of replaced wholesale (see `state.js`).
pub const DICTIONARY_KEYS: [&str; 6] = [
    "freehand.drafts",
    "freehand.draftImages",
    "freehand.draftFiles",
    "freehand.seen",
    "freehand.treePendingMerge",
    "freehand.hgMainlines",
];

pub fn known_preference_key(key: &str) -> bool {
    key.starts_with("freehand.") || matches!(key, "folded" | "next" | "noside")
}

fn merge_dictionary(older: &Value, newer: &Value) -> Value {
    match (older, newer) {
        (Value::Object(old), Value::Object(new)) => {
            let mut merged = old.clone();
            for (name, value) in new {
                if value.is_null() {
                    merged.remove(name);
                } else {
                    merged.insert(name.clone(), value.clone());
                }
            }
            Value::Object(merged)
        }
        (_, other) => other.clone(),
    }
}

/// What `state.js` does for browser preferences: queue key changes, merge dictionary keys, send
/// one batch at a time to `/api/workbench/state`, and put the batch back on failure.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PreferenceSync {
    pub client: String,
    pub seq: u64,
    #[serde(default)]
    pub values: BTreeMap<String, Value>,
    #[serde(default)]
    pub pending: BTreeMap<String, Value>,
    #[serde(default)]
    pub sending: BTreeMap<String, Value>,
    pub in_flight: bool,
    pub last_error: Option<String>,
}

impl PreferenceSync {
    pub fn new(client: impl Into<String>, saved: BTreeMap<String, Value>) -> Self {
        Self {
            client: client.into(),
            seq: 0,
            values: saved,
            pending: BTreeMap::new(),
            sending: BTreeMap::new(),
            in_flight: false,
            last_error: None,
        }
    }

    pub fn get(&self, key: &str) -> Option<&Value> {
        self.values.get(key)
    }

    pub fn set(&mut self, key: &str, value: Value) {
        if !known_preference_key(key) {
            return;
        }
        let old = self.values.get(key).cloned().unwrap_or(Value::Null);
        let same = old == value || (old.is_null() && value == Value::Null);
        self.values.insert(key.to_string(), value.clone());
        if same {
            return;
        }
        if DICTIONARY_KEYS.contains(&key) {
            if let (Value::Object(before), Value::Object(after)) = (&old, &value) {
                let mut delta = match self.pending.remove(key) {
                    Some(Value::Object(map)) => map,
                    _ => Map::new(),
                };
                let names: std::collections::BTreeSet<String> =
                    before.keys().chain(after.keys()).cloned().collect();
                for name in names {
                    if before.get(&name) == after.get(&name) {
                        continue;
                    }
                    if key == "freehand.drafts" {
                        delta.remove(&name);
                    }
                    delta.insert(
                        name.clone(),
                        after.get(&name).cloned().unwrap_or(Value::Null),
                    );
                }
                if !delta.is_empty() {
                    self.pending.insert(key.to_string(), Value::Object(delta));
                }
                return;
            }
        }
        self.pending.insert(key.to_string(), value);
    }

    pub fn has_pending(&self) -> bool {
        !self.pending.is_empty()
    }

    /// Start one request batch. Returns `None` when there is nothing to send.
    pub fn begin_batch(&mut self) -> Option<(u64, Value)> {
        if self.in_flight {
            return None;
        }
        if self.pending.is_empty() {
            return None;
        }
        self.sending = std::mem::take(&mut self.pending);
        self.seq += 1;
        self.in_flight = true;
        let changes: Map<String, Value> = self
            .sending
            .iter()
            .map(|(key, value)| (key.clone(), value.clone()))
            .collect();
        Some((
            self.seq,
            json!({"changes": changes, "client": self.client, "seq": self.seq}),
        ))
    }

    pub fn acknowledge(&mut self, seq: u64) {
        if seq == self.seq {
            self.sending.clear();
            self.in_flight = false;
            self.last_error = None;
        }
    }

    pub fn fail(&mut self, seq: u64, message: impl Into<String>) {
        if seq != self.seq {
            return;
        }
        self.in_flight = false;
        // Keep the failed changes and re-apply any newer pending edits on top.
        let failed = std::mem::take(&mut self.sending);
        let mut merged = failed;
        for (key, value) in std::mem::take(&mut self.pending) {
            if DICTIONARY_KEYS.contains(&key.as_str()) {
                if let Some(previous) = merged.get(&key) {
                    merged.insert(key, merge_dictionary(previous, &value));
                } else {
                    merged.insert(key, value);
                }
            } else {
                merged.insert(key, value);
            }
        }
        self.pending = merged;
        self.last_error = Some(message.into());
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn drafts_validate_attachments_and_persist() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("drafts.json");
        let mut store = DraftStore::default();
        let key = draft_key(None, None, Some("/p"));
        store.set_text(&key, "hello");
        store
            .attach(
                &key,
                Attachment {
                    name: "a.png".into(),
                    kind: "image/png".into(),
                    size: 100,
                    original_size: 100,
                    path: None,
                    data: Some("aGVsbG8=".into()),
                },
            )
            .unwrap();
        assert_eq!(quote_path("/plain/path"), "/plain/path");
        assert_eq!(quote_path("/with space/a.txt"), "\"/with space/a.txt\"");
        assert_eq!(
            message_text(&Draft {
                text: "  look  ".into(),
                files: vec!["/a.rs".into(), "/b c.rs".into()],
                ..Default::default()
            }),
            "look\n\n/a.rs\n\n\"/b c.rs\""
        );
        let mut only_image = Draft::default();
        only_image.attachments.push(Attachment {
            name: "x.png".into(),
            data: Some("ZGF0YQ==".into()),
            ..Default::default()
        });
        assert_eq!(message_text(&only_image), IMAGE_ONLY_TEXT);
        assert!(
            store
                .attach(
                    &key,
                    Attachment {
                        name: "b.txt".into(),
                        kind: "text/plain".into(),
                        size: 1,
                        ..Default::default()
                    }
                )
                .is_err()
        );
        assert!(
            store
                .attach(
                    &key,
                    Attachment {
                        name: "huge.png".into(),
                        kind: "image/png".into(),
                        size: 20_000_001,
                        ..Default::default()
                    }
                )
                .is_err()
        );
        store
            .attach(
                &key,
                Attachment {
                    name: "same.png".into(),
                    kind: "image/png".into(),
                    size: 20_000_000,
                    ..Default::default()
                },
            )
            .unwrap();
        assert!(store.has_draft(&key));
        store.save(&path).unwrap();

        let mut loaded = DraftStore::load(&path);
        assert_eq!(loaded.draft(&key).unwrap().text, "hello");
        assert_eq!(loaded.draft(&key).unwrap().attachments.len(), 2);
        assert!(loaded.take(&key).is_some());
        assert!(!loaded.has_draft(&key));
    }

    #[test]
    fn eight_image_limit_and_budget_clamp() {
        let mut store = DraftStore::default();
        for i in 0..MAX_IMAGES {
            store
                .attach(
                    "k",
                    Attachment {
                        name: format!("{i}.png"),
                        kind: "image/png".into(),
                        size: 10,
                        ..Default::default()
                    },
                )
                .unwrap();
        }
        assert!(
            store
                .attach(
                    "k",
                    Attachment {
                        name: "9.png".into(),
                        kind: "image/png".into(),
                        size: 10,
                        ..Default::default()
                    }
                )
                .is_err()
        );
        assert_eq!(image_budget(None), DEFAULT_IMAGE_BUDGET);
        assert_eq!(image_budget(Some(100)), MIN_IMAGE_BUDGET);
        assert_eq!(image_budget(Some(99_000_000)), MAX_IMAGE_BUDGET);
        assert!(needs_resize(4_000_001, 4_000_000));
        assert!(!needs_resize(4_000_000, 4_000_000));
    }

    #[test]
    fn preferences_batch_dictionary_deltas_and_retry() {
        let mut saved = BTreeMap::new();
        saved.insert("freehand.drafts".into(), json!({"a": {"text": "old"}}));
        let mut sync = PreferenceSync::new("client-1", saved);
        sync.set("freehand.theme", json!("dark"));
        sync.set(
            "freehand.drafts",
            json!({"a": {"text": "new"}, "b": {"text": "added"}}),
        );
        sync.set(
            "freehand.drafts",
            json!({"a": {"text": "newest"}, "b": {"text": "added"}}),
        );
        sync.set("unrelated", json!(1));
        let (seq, body) = sync.begin_batch().unwrap();
        assert_eq!(seq, 1);
        assert_eq!(body["changes"]["freehand.theme"], "dark");
        assert_eq!(body["changes"]["freehand.drafts"]["a"]["text"], "newest");
        assert_eq!(body["changes"]["freehand.drafts"]["b"]["text"], "added");
        assert!(body["changes"].get("unrelated").is_none());
        assert!(sync.begin_batch().is_none());

        sync.set("freehand.theme", json!("light"));
        sync.fail(seq, "offline");
        assert_eq!(sync.pending.len(), 2);
        assert_eq!(sync.get("freehand.theme").unwrap(), "light");
        let (seq2, body2) = sync.begin_batch().unwrap();
        assert_eq!(seq2, 2);
        assert_eq!(body2["changes"]["freehand.theme"], "light");
        assert_eq!(body2["changes"]["freehand.drafts"]["a"]["text"], "newest");
        sync.acknowledge(seq2);
        assert!(sync.last_error.is_none());

        // A dictionary change that removes an entry sends an explicit null.
        sync.set("freehand.drafts", json!({"b": {"text": "added"}}));
        let (_, body3) = sync.begin_batch().unwrap();
        assert!(body3["changes"]["freehand.drafts"]["a"].is_null());
        assert!(body3["changes"]["freehand.drafts"].get("b").is_none());
    }
}
