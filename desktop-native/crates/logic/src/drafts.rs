//! Drafts, attachments and preference synchronisation (the logic behind `localStorage` + `web/state.js`).

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use std::collections::{BTreeMap, BTreeSet};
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


// ---------------------------------------------------------------------------
// Browser-storage compatible shapes (`freehand.drafts`, `freehand.draftImages`, ...)
// ---------------------------------------------------------------------------

pub const STORAGE_KEYS: [&str; 6] = [
    "freehand.drafts",
    "freehand.draftImages",
    "freehand.draftFiles",
    "freehand.seen",
    "freehand.treePendingMerge",
    "freehand.hgMainlines",
];

pub fn is_known_storage_key(key: &str) -> bool {
    key.starts_with("freehand.") || matches!(key, "folded" | "next" | "noside")
}

/// The text/image/file/seen view kept in localStorage (attachments on disk live on the service).
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct BrowserDrafts {
    /// session key -> draft text
    #[serde(default)]
    pub drafts: BTreeMap<String, String>,
    /// draft key -> image attachment JSON values
    #[serde(default, rename = "draft_images")]
    pub draft_images: BTreeMap<String, Vec<Value>>,
    #[serde(default, rename = "draft_files")]
    pub draft_files: BTreeMap<String, Vec<Value>>,
    #[serde(default)]
    pub seen: BTreeMap<String, u64>,
}

impl BrowserDrafts {
    /// Project the logic-layer store into the browser's localStorage JSON shape.
    pub fn from_store(store: &DraftStore) -> Self {
        let mut out = Self::default();
        for (key, draft) in &store.drafts {
            if !draft.text.is_empty() {
                out.drafts.insert(key.clone(), draft.text.clone());
            }
            let mut images = Vec::new();
            let mut files = Vec::new();
            for attachment in &draft.attachments {
                let value = serde_json::to_value(attachment).unwrap_or(Value::Null);
                if attachment.kind == "image" {
                    images.push(value);
                } else {
                    files.push(value);
                }
            }
            for file in &draft.files {
                files.push(Value::String(file.clone()));
            }
            if !images.is_empty() {
                out.draft_images.insert(key.clone(), images);
            }
            if !files.is_empty() {
                out.draft_files.insert(key.clone(), files);
            }
        }
        out.seen = store.seen.iter().map(|(k, v)| (k.clone(), *v)).collect();
        out
    }

    /// Rebuild the logic-layer store from browser-storage values. Empty texts are dropped.
    pub fn to_store(&self) -> DraftStore {
        let mut store = DraftStore::default();
        for (key, text) in &self.drafts {
            if !text.is_empty() {
                store.drafts.entry(key.clone()).or_default().text = text.clone();
            }
        }
        for (key, values) in self.draft_images.iter().chain(self.draft_files.iter()) {
            for value in values {
                let attachment: Attachment = match value {
                    Value::String(path) => Attachment {
                        name: base_file_name(path),
                        kind: "file".into(),
                        size: 0,
                        original_size: 0,
                        path: Some(path.clone()),
                        data: None,
                    },
                    other => match serde_json::from_value(other.clone()) {
                        Ok(attachment) => attachment,
                        Err(_) => continue,
                    },
                };
                let draft = store.drafts.entry(key.clone()).or_default();
                if draft.attachments.len() < MAX_IMAGES {
                    draft.attachments.push(attachment);
                }
            }
        }
        store.seen = self.seen.clone();
        store
    }

    /// Encode the four localStorage entries as strings.
    pub fn to_local_storage(&self) -> BTreeMap<String, String> {
        let mut out = BTreeMap::new();
        out.insert("freehand.drafts".into(), serde_json::to_string(&self.drafts).unwrap_or_default());
        out.insert(
            "freehand.draftImages".into(),
            serde_json::to_string(&self.draft_images).unwrap_or_default(),
        );
        out.insert(
            "freehand.draftFiles".into(),
            serde_json::to_string(&self.draft_files).unwrap_or_default(),
        );
        out.insert("freehand.seen".into(), serde_json::to_string(&self.seen).unwrap_or_default());
        out
    }

    /// Read legacy/browser localStorage entries, tolerating malformed individual keys.
    pub fn from_local_storage(values: &BTreeMap<String, String>) -> Self {
        fn parse<T: serde::de::DeserializeOwned + Default>(values: &BTreeMap<String, String>, key: &str) -> T {
            values
                .get(key)
                .and_then(|text| serde_json::from_str(text).ok())
                .unwrap_or_default()
        }
        Self {
            drafts: parse(values, "freehand.drafts"),
            draft_images: parse(values, "freehand.draftImages"),
            draft_files: parse(values, "freehand.draftFiles"),
            seen: parse(values, "freehand.seen"),
        }
    }
}

fn base_file_name(path: &str) -> String {
    path.replace('\\', "/")
        .split('/')
        .filter(|part| !part.is_empty())
        .next_back()
        .unwrap_or("file")
        .to_string()
}

// ---------------------------------------------------------------------------
// Image budget planning and attachment read state machine
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ResizeStep {
    pub max_side: u32,
    pub quality: f32,
    pub estimated_bytes: u64,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ImagePlan {
    pub original_bytes: u64,
    pub budget: u64,
    pub steps: Vec<ResizeStep>,
}

/// Produce the decode/re-encode ladder for an oversized image. `None` means it fits as-is.
pub fn plan_image_resize(size: u64, width: u32, height: u32, budget: u64) -> Option<ImagePlan> {
    let budget = image_budget(Some(budget));
    if size <= budget {
        return None;
    }
    let mut longest = width.max(height).max(1);
    let mut quality = 0.9f32;
    let mut estimate;
    let mut steps = Vec::new();
    for _ in 0..8 {
        longest = ((longest as f64 * 0.8).round() as u32).max(64);
        quality = (quality - 0.1).max(0.45);
        // JPEG bytes grow roughly linearly with pixels once quality plateaus; keep a safety factor.
        let scale = (longest as f64 / width.max(height).max(1) as f64).powi(2);
        estimate = ((size as f64) * scale * (quality as f64 / 0.9)) as u64;
        steps.push(ResizeStep {
            max_side: longest,
            quality,
            estimated_bytes: estimate,
        });
        if estimate <= budget {
            break;
        }
    }
    Some(ImagePlan {
        original_bytes: size,
        budget,
        steps,
    })
}

/// Apply a step outcome: the resized attachment replaces the original in place.
pub fn apply_resize(attachment: &mut Attachment, resized: Attachment) {
    attachment.size = resized.size;
    attachment.original_size = resized.original_size.max(attachment.original_size);
    attachment.data = resized.data;
    attachment.path = resized.path;
}

#[derive(Debug, Clone, PartialEq)]
pub enum ReadStatus {
    Reading,
    Ready(Attachment),
    Failed(String),
}

#[derive(Debug, Clone, PartialEq)]
pub struct AttachmentRead {
    pub key: String,
    pub name: String,
    pub status: ReadStatus,
}

/// Pending attachment reads for the composer (`attachmentReads` in app.js).
#[derive(Debug, Clone, Default)]
pub struct AttachmentReads {
    pub reads: Vec<AttachmentRead>,
}

impl AttachmentReads {
    pub fn start(&mut self, key: &str, name: &str) {
        self.reads.push(AttachmentRead {
            key: key.to_string(),
            name: name.to_string(),
            status: ReadStatus::Reading,
        });
    }

    pub fn finish(&mut self, key: &str, name: &str, attachment: Attachment) {
        if let Some(read) = self.find(key, name) {
            read.status = ReadStatus::Ready(attachment);
        } else {
            self.reads.push(AttachmentRead {
                key: key.to_string(),
                name: name.to_string(),
                status: ReadStatus::Ready(attachment),
            });
        }
    }

    pub fn fail(&mut self, key: &str, name: &str, message: impl Into<String>) {
        let message = message.into();
        if let Some(read) = self.find(key, name) {
            read.status = ReadStatus::Failed(message);
        } else {
            self.reads.push(AttachmentRead {
                key: key.to_string(),
                name: name.to_string(),
                status: ReadStatus::Failed(message),
            });
        }
    }

    fn find(&mut self, key: &str, name: &str) -> Option<&mut AttachmentRead> {
        self.reads.iter_mut().find(|read| read.key == key && read.name == name)
    }

    pub fn pending(&self, key: &str) -> bool {
        self.reads
            .iter()
            .any(|read| read.key == key && matches!(read.status, ReadStatus::Reading))
    }

    pub fn error(&self, key: &str) -> Option<&str> {
        self.reads.iter().find_map(|read| match &read.status {
            ReadStatus::Failed(message) if read.key == key => Some(message.as_str()),
            _ => None,
        })
    }

    /// Why sending is blocked for this draft key, if at all.
    pub fn send_block(&self, key: &str) -> Option<String> {
        if let Some(message) = self.error(key) {
            return Some(format!("Attachment could not be read: {message}"));
        }
        if self.pending(key) {
            return Some("Wait for attachments to finish reading.".into());
        }
        None
    }

    pub fn clear_key(&mut self, key: &str) {
        self.reads.retain(|read| read.key != key);
    }
}

// ---------------------------------------------------------------------------
// Storage sync handshake (`state.js`: returns / ackReturns / flush)
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Default)]
pub struct UiSync {
    pub client: String,
    pub seq: u64,
    pub pending: BTreeMap<String, Value>,
    pub sending: BTreeMap<String, Value>,
    pub returns: BTreeMap<String, String>,
    pub imported: BTreeSet<String>,
    pub received: BTreeSet<String>,
    /// localStorage `draftReturn:<id>` entries (list of keys that were imported).
    pub draft_returns: BTreeMap<String, Vec<String>>,
    /// Current values of the known keys (mirrors `values` in state.js).
    pub values: BTreeMap<String, String>,
    pub last_error: String,
}

fn parse_json_or_string(text: &str) -> Value {
    serde_json::from_str(text).unwrap_or_else(|_| Value::String(text.to_string()))
}

fn dictionary_delta(
    key: &str,
    before: &Value,
    after: &Value,
    pending: &mut BTreeMap<String, Value>,
) {
    if let (Some(before_map), Some(after_map)) = (before.as_object(), after.as_object()) {
        let delta = pending
            .entry(key.to_string())
            .or_insert_with(|| Value::Object(Default::default()));
        let Some(delta_map) = delta.as_object_mut() else {
            *delta = after.clone();
            return;
        };
        let mut names: BTreeSet<&String> = before_map.keys().collect();
        names.extend(after_map.keys());
        for name in names {
            if before_map.get(name) == after_map.get(name) {
                continue;
            }
            if key == "freehand.drafts" {
                // Keep edit order: a later save of the same draft replaces the earlier pending entry.
                delta_map.remove(name);
            }
            let value = after_map.get(name).cloned().unwrap_or(Value::Null);
            delta_map.insert(name.clone(), value);
        }
    } else {
        pending.insert(key.to_string(), after.clone());
    }
}

impl UiSync {
    pub fn new(client: impl Into<String>) -> Self {
        Self {
            client: client.into(),
            ..Self::default()
        }
    }

    /// Track a localStorage write/remove; dictionary keys store per-entry deltas.
    pub fn enqueue(&mut self, key: &str, value: Option<&str>, old: Option<&str>) {
        if !is_known_storage_key(key) || old == value {
            return;
        }
        let Some(value) = value else {
            self.pending.insert(key.to_string(), Value::Null);
            return;
        };
        let after = parse_json_or_string(value);
        if matches!(key, "freehand.drafts" | "freehand.draftImages" | "freehand.draftFiles" | "freehand.seen") {
            let before = old.map(parse_json_or_string).unwrap_or_else(|| Value::Object(Default::default()));
            if before.is_object() && after.is_object() {
                dictionary_delta(key, &before, &after, &mut self.pending);
                if let Some(delta) = self.pending.get(key) {
                    if delta.as_object().map(|m| m.is_empty()).unwrap_or(false) {
                        self.pending.remove(key);
                    }
                }
                return;
            }
        }
        self.pending.insert(key.to_string(), after);
    }

    /// Set a local value and enqueue the change, keeping the latest copy for comparisons.
    pub fn set_local(&mut self, key: &str, value: Option<&str>) {
        let old = self.values.get(key).cloned();
        if let Some(value) = value {
            self.values.insert(key.to_string(), value.to_string());
        } else {
            self.values.remove(key);
        }
        self.enqueue(key, value, old.as_deref());
    }

    pub fn merge_changes(
        older: BTreeMap<String, Value>,
        newer: &BTreeMap<String, Value>,
    ) -> BTreeMap<String, Value> {
        let mut result = older;
        for (key, value) in newer {
            let dictionary = matches!(
                key.as_str(),
                "freehand.drafts" | "freehand.draftImages" | "freehand.draftFiles" | "freehand.seen"
            );
            if dictionary && value.is_object() {
                if let Some(Value::Object(previous)) = result.get_mut(key) {
                    let mut merged = previous.clone();
                    if key == "freehand.drafts" {
                        // Edits are reinserted last so retry order is preserved.
                        if let Some(map) = value.as_object() {
                            for name in map.keys() {
                                merged.remove(name);
                            }
                        }
                    }
                    if let Some(map) = value.as_object() {
                        for (name, item) in map {
                            merged.insert(name.clone(), item.clone());
                        }
                    }
                    *previous = merged;
                    continue;
                }
            }
            result.insert(key.clone(), value.clone());
        }
        result
    }

    /// Prepare a flush body. `leaving` folds any in-flight changes into pending with a newer revision.
    pub fn begin_flush(&mut self, leaving: bool) -> Option<Value> {
        if !self.pending.is_empty() && leaving {
            let pending = std::mem::take(&mut self.pending);
            let sending = std::mem::take(&mut self.sending);
            let merged = Self::merge_changes(sending, &pending);
            self.pending = merged;
        }
        if self.pending.is_empty() && self.returns.is_empty() {
            return None;
        }
        self.sending = std::mem::take(&mut self.pending);
        self.seq += 1;
        let returns = if self.returns.is_empty() {
            None
        } else {
            Some(
                self.returns
                    .iter()
                    .map(|(id, sid)| (id.clone(), Value::String(sid.clone())))
                    .collect::<serde_json::Map<_, _>>(),
            )
        };
        let mut body = serde_json::Map::new();
        body.insert(
            "changes".into(),
            serde_json::to_value(&self.sending).unwrap_or(Value::Null),
        );
        body.insert("client".into(), Value::String(self.client.clone()));
        body.insert("seq".into(), Value::from(self.seq));
        if let Some(returns) = returns {
            body.insert("returns".into(), Value::Object(returns));
        }
        Some(Value::Object(body))
    }

    /// Successful response: drop the acknowledged receipts and clear the error for the latest seq.
    pub fn acknowledge(&mut self, sent_seq: u64, acknowledgements: &[String]) {
        if sent_seq == self.seq {
            self.sending.clear();
            self.last_error.clear();
        }
        for id in acknowledgements {
            self.returns.remove(id);
            self.draft_returns.remove(id);
        }
    }

    /// Failed response: only the latest attempt restores pending changes and reports an error.
    pub fn fail(&mut self, sent_seq: u64, message: &str, abort: bool) {
        if sent_seq != self.seq {
            return;
        }
        let sending = std::mem::take(&mut self.sending);
        let pending = std::mem::take(&mut self.pending);
        self.pending = Self::merge_changes(sending, &pending);
        let why = if abort { "the local service did not respond" } else { message };
        self.last_error = format!(
            "Changes have not synced to the local service: {why}. Retrying automatically; keep this window open or export your draft."
        );
    }

    /// Whether a server return of `sid` is already present locally and should be skipped.
    pub fn imported_return(&self, id: &str, key: &str, sid: Option<&str>, current: &Value) -> bool {
        let Some(keys) = self.draft_returns.get(id) else { return false };
        if !keys.iter().any(|k| k == key) {
            return false;
        }
        if self.imported.contains(key) {
            return true;
        }
        let Some(sid) = sid else { return false };
        if !self.received.contains(key) {
            return false;
        }
        let Some(Value::Object(map)) = self.values.get(key).map(|v| parse_json_or_string(v)) else {
            return false;
        };
        map.get(sid) == Some(current)
    }

    /// Record return receipts: persist local copies if another tab's save may still be in flight.
    pub fn ack_returns(&mut self, sid: &str, ids: &[String], draft: &BTreeMap<String, Vec<String>>) {
        for (key, values) in draft {
            if !values.is_empty() && self.received.contains(key) {
                let has_pending = self
                    .pending
                    .get(key)
                    .and_then(Value::as_object)
                    .map(|m| m.contains_key(sid))
                    .unwrap_or(false);
                if !has_pending {
                    if let Ok(text) = serde_json::to_string(&serde_json::json!({ sid: values })) {
                        let old = self.values.get(key).cloned();
                        self.values.insert(key.clone(), text.clone());
                        self.enqueue(key, Some(&text), old.as_deref());
                    }
                }
            }
        }
        for id in ids {
            self.returns.insert(id.clone(), sid.to_string());
            let keys: Vec<String> = ["freehand.drafts", "freehand.draftImages"]
                .into_iter()
                .filter(|key| self.values.contains_key(*key))
                .map(str::to_string)
                .collect();
            self.draft_returns.insert(id.clone(), keys);
        }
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
