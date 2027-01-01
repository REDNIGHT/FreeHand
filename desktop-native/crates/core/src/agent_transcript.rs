//! Pure transcript/agent history models from `runtime/agent.py`, `extensions/history.py` and
//! `ui.py`: offline transcript edits, tool-pair recovery, rewind/branch cut points and headless
//! checkpoint ordering. Persistence and provider calls stay in the display/backend layers.

use serde_json::{Map, Value, json};
use std::collections::BTreeSet;

pub const NO_RESULT: &str =
    "[harness] this tool call has no result: the agent process stopped before it returned";
pub const INTERRUPTED_RESULT: &str = "[interrupted by the user before this finished]";
pub const INTERRUPT_NOTE: &str = "[harness] the user interrupted your previous turn.";
pub const IMAGE_TOKENS_EST: u64 = 1500;
pub const VIEW_LABEL_CHARS: usize = 400;
pub const REWIND_CUT_ERROR: &str =
    "A context edit took this message out of the transcript; only the files can go back.";
pub const BRANCH_CUT_ERROR: &str =
    "A context edit took the next message out of the transcript, so the conversation cannot be cut after this reply.";
pub const RESUME_STALE_ERROR: &str = "This failed request is no longer current.";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ToolPairStyle {
    Responses,
    Chat,
    Anthropic,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum EditWhen {
    BeforeCall,
    MidTurn,
    BetweenTurns,
}

impl EditWhen {
    pub fn as_str(self) -> &'static str {
        match self {
            EditWhen::BeforeCall => "before the call",
            EditWhen::MidTurn => "mid-turn",
            EditWhen::BetweenTurns => "between turns",
        }
    }
}

/// Opaque content digest used to compare transcript versions in this pure model. Parity only needs
/// equality with itself; the Python side uses SHA-256 of the same bytes.
pub fn transcript_digest(raw: &[u8]) -> String {
    let mut hash: u64 = 0xcbf29ce484222325;
    for byte in raw {
        hash ^= u64::from(*byte);
        hash = hash.wrapping_mul(0x100000001b3);
    }
    format!("{hash:016x}")
}

fn parse_items(raw: &[u8]) -> Result<Vec<Value>, String> {
    let data: Value = serde_json::from_slice(raw).map_err(|error| error.to_string())?;
    let items = if let Some(object) = data.as_object() {
        object.get("items").cloned().ok_or_else(|| "expected {\"items\": [ {...}, ... ]}".to_string())?
    } else {
        data
    };
    let list = items.as_array().cloned().ok_or_else(|| "expected {\"items\": [ {...}, ... ]}".to_string())?;
    if !list.iter().all(Value::is_object) {
        return Err("expected {\"items\": [ {...}, ... ]}".to_string());
    }
    Ok(list)
}

/// `ui.user_item_text(item)`: the text of a person's message across provider formats.
pub fn user_item_text(item: &Value) -> String {
    let Some(object) = item.as_object() else { return String::new() };
    if object.get("role").and_then(Value::as_str) != Some("user") {
        return String::new();
    }
    match object.get("content") {
        Some(Value::String(text)) => text.clone(),
        Some(Value::Array(blocks)) => blocks
            .iter()
            .filter_map(|block| block.as_object())
            .map(|block| match block.get("text") {
                Some(Value::String(text)) => text.clone(),
                Some(other) => js_text(other),
                None => String::new(),
            })
            .collect::<Vec<_>>()
            .join(" "),
        _ => String::new(),
    }
}

fn js_text(value: &Value) -> String {
    match value {
        Value::Null => String::new(),
        Value::Bool(true) => "true".into(),
        Value::Bool(false) => "false".into(),
        Value::String(text) => text.clone(),
        Value::Number(number) => number.to_string(),
        other => other.to_string(),
    }
}

fn images_in(value: &Value) -> usize {
    match value {
        Value::Object(object) => {
            if matches!(object.get("type").and_then(Value::as_str), Some("input_image" | "image" | "image_url")) {
                1
            } else {
                object.values().map(images_in).sum()
            }
        }
        Value::Array(items) => items.iter().map(images_in).sum(),
        _ => 0,
    }
}

fn strip_images_for_size(value: &Value) -> Value {
    match value {
        Value::Object(object) => {
            if matches!(object.get("type").and_then(Value::as_str), Some("input_image" | "image" | "image_url")) {
                let mut out = Map::new();
                if let Some(kind) = object.get("type") {
                    out.insert("type".into(), kind.clone());
                }
                Value::Object(out)
            } else {
                Value::Object(
                    object
                        .iter()
                        .map(|(key, value)| (key.clone(), strip_images_for_size(value)))
                        .collect(),
                )
            }
        }
        Value::Array(items) => Value::Array(items.iter().map(strip_images_for_size).collect()),
        other => other.clone(),
    }
}

/// `text_size(value)`: `(characters without image data, image count)`.
pub fn text_size(value: &Value) -> (usize, usize) {
    let stripped = strip_images_for_size(value);
    let chars = serde_json::to_string(&stripped).map(|text| text.chars().count()).unwrap_or(0);
    (chars, images_in(value))
}

fn round_div(value: f64) -> u64 {
    value.round().max(0.0) as u64
}

/// `estimate_tokens(t0, before, after)`: returns `(estimate, images_before, images_after)`.
pub fn estimate_tokens(t0: Option<u64>, before: &[Value], after: &[Value]) -> (Option<u64>, u64, u64) {
    let (b, bi) = text_size(&Value::Array(before.to_vec()));
    let (a, ai) = text_size(&Value::Array(after.to_vec()));
    let bi = bi as u64;
    let ai = ai as u64;
    let Some(t0) = t0.filter(|t0| *t0 != 0) else { return (None, bi, ai) };
    if b == 0 {
        return (None, bi, ai);
    }
    let text = t0.saturating_sub(bi * IMAGE_TOKENS_EST) as f64;
    let estimate = round_div(text * a as f64 / b as f64 + (ai * IMAGE_TOKENS_EST) as f64);
    (Some(estimate), bi, ai)
}

fn flatten_tokens(value: &Value, out: &mut Vec<(char, String)>) {
    match value {
        Value::String(text) => out.push(('t', text.clone())),
        Value::Array(items) => {
            for item in items {
                flatten_tokens(item, out);
            }
        }
        Value::Object(object) => {
            let kind = object.get("type").and_then(Value::as_str);
            if matches!(kind, Some("input_image" | "image" | "image_url")) {
                let payload = match kind {
                    Some("image") => object
                        .get("source")
                        .and_then(|source| source.get("data").or_else(|| source.get("url")))
                        .and_then(Value::as_str)
                        .unwrap_or("")
                        .to_string(),
                    _ => match object.get("image_url") {
                        Some(Value::Object(url)) => {
                            url.get("url").and_then(Value::as_str).unwrap_or("").to_string()
                        }
                        Some(Value::String(url)) => url.clone(),
                        _ => String::new(),
                    },
                };
                out.push(('i', payload));
                return;
            }
            if matches!(kind, None | Some("text" | "input_text" | "output_text"))
                && object.get("text").is_some_and(Value::is_string)
                && !object.contains_key("content")
            {
                out.push(('t', object.get("text").and_then(Value::as_str).unwrap_or("").to_string()));
                return;
            }
            let mut own = Map::new();
            for (key, value) in object {
                if key != "content" {
                    own.insert(key.clone(), value.clone());
                }
            }
            let role_user = own.get("role").and_then(Value::as_str) == Some("user")
                && matches!(own.get("type").and_then(Value::as_str), None | Some("message"));
            out.push((
                if role_user { 'u' } else { 'o' },
                serde_json::to_string(&Value::Object(own)).unwrap_or_default(),
            ));
            if let Some(content) = object.get("content") {
                flatten_tokens(content, out);
            }
        }
        Value::Null => {}
        other => out.push(('o', other.to_string())),
    }
}

fn is_image_message(item: &Value) -> bool {
    let Some(object) = item.as_object() else { return false };
    if object.get("role").and_then(Value::as_str) != Some("user") {
        return false;
    }
    if !matches!(object.get("type").and_then(Value::as_str), None | Some("message")) {
        return false;
    }
    let mut tokens = Vec::new();
    flatten_tokens(item.get("content").unwrap_or(&Value::Null), &mut tokens);
    tokens.iter().any(|(kind, _)| *kind == 'i') && tokens.iter().all(|(kind, _)| matches!(kind, 'i' | 't'))
}

/// `viewed_images(before, after)`: returns the number of newly viewed images when the edit is
/// append-only image viewing (short labels allowed); `None` when anything else changed.
pub fn viewed_images(before: &[Value], after: &[Value]) -> Option<usize> {
    let mut old_tokens = Vec::new();
    flatten_tokens(&Value::Array(before.to_vec()), &mut old_tokens);
    let mut new_tokens = Vec::new();
    flatten_tokens(&Value::Array(after.to_vec()), &mut new_tokens);
    let had: BTreeSet<String> = old_tokens.iter().filter(|(k, _)| *k == 'i').map(|(_, d)| d.clone()).collect();
    let added: Vec<String> = new_tokens
        .iter()
        .filter(|(k, d)| *k == 'i' && !had.contains(d))
        .map(|(_, d)| d.clone())
        .collect();
    if added.is_empty() {
        return None;
    }
    let old_text: Vec<(char, String)> = old_tokens.drain(..).filter(|(k, _)| *k != 'i').collect();
    let new_text: Vec<(char, String)> = new_tokens.into_iter().filter(|(k, _)| *k != 'i').collect();
    let mut index = 0usize;
    let mut label_chars = 0usize;
    for token in &new_text {
        if index < old_text.len() && *token == old_text[index] {
            index += 1;
        } else if token.0 == 't' {
            label_chars += token.1.chars().count();
        } else if token.0 != 'u' {
            return None;
        }
    }
    if index < old_text.len() || label_chars > VIEW_LABEL_CHARS {
        return None;
    }
    Some(added.len())
}

/// The full transcript bookkeeping held by an `Agent`.
#[derive(Debug, Clone, Default)]
pub struct TranscriptBook {
    pub items: Vec<Value>,
    pub meta: Map<String, Value>,
    pub edited_pending: bool,
    pub edit_tail: Vec<Value>,
    pub saved_len: usize,
    pub saved_bytes: usize,
    pub transcript_sha: String,
    pub last_good: Option<Vec<Value>>,
    pub context_est: Option<u64>,
    pub step_len: Option<usize>,
    pub notes: Vec<String>,
    pub journal: Vec<Value>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TranscriptSave {
    pub raw: Vec<u8>,
    pub saved_bytes: usize,
    pub saved_len: usize,
    pub transcript_sha: String,
    pub saved_good: bool,
}

impl TranscriptBook {
    pub fn new() -> Self {
        Self::default()
    }

    fn serialize_items(items: &[Value]) -> Vec<u8> {
        serde_json::to_vec(&json!({"items": items})).unwrap_or_default()
    }

    /// `save_transcript(good=True)`: persist items, record hash/counters and meta edit state; only
    /// `good && !edited_pending` updates `last_good`.
    pub fn save_transcript(&mut self, good: bool) -> TranscriptSave {
        self.meta.insert("transcript_edit_pending".into(), Value::Bool(self.edited_pending));
        if self.edited_pending && !self.edit_tail.is_empty() {
            self.meta.insert("transcript_edit_tail".into(), Value::Array(self.edit_tail.clone()));
        } else {
            self.meta.remove("transcript_edit_tail");
        }
        let raw = Self::serialize_items(&self.items);
        let sha = transcript_digest(&raw);
        self.saved_bytes = raw.len();
        self.saved_len = self.items.len();
        self.transcript_sha = sha.clone();
        self.meta.insert("transcript_sha".into(), Value::String(sha.clone()));
        let saved_good = good && !self.edited_pending;
        if saved_good {
            self.last_good = Some(self.items.clone());
        }
        TranscriptSave {
            raw,
            saved_bytes: self.saved_bytes,
            saved_len: self.saved_len,
            transcript_sha: sha,
            saved_good,
        }
    }

    pub fn save_meta(&self) -> Value {
        Value::Object(self.meta.clone())
    }

    pub fn journal(&mut self, kind: &str, fields: Value) {
        let mut entry = Map::new();
        entry.insert("kind".into(), Value::String(kind.to_string()));
        if let Value::Object(fields) = fields {
            for (key, value) in fields {
                entry.insert(key, value);
            }
        }
        self.journal.push(Value::Object(entry));
    }

    fn append_note(&mut self, note: String) {
        self.notes.push(note);
    }

    /// Adopt an edited `transcript.json` from disk (`load_transcript_if_edited`).
    pub fn load_transcript_if_edited(
        &mut self,
        raw: &[u8],
        when: EditWhen,
    ) -> Result<Option<TranscriptEdit>, String> {
        let disk_sha = transcript_digest(raw);
        if disk_sha == self.transcript_sha {
            return Ok(None);
        }
        let start = if when == EditWhen::MidTurn {
            self.step_len.unwrap_or(self.saved_len)
        } else {
            self.saved_len
        };
        let tail: Vec<Value> = if start < self.items.len() { self.items[start..].to_vec() } else { Vec::new() };
        let items = match parse_items(raw) {
            Ok(items) => items,
            Err(error) => {
                self.append_note(format!(
                    "[harness] transcript.json was edited but could not be loaded ({error}); the previous transcript is used."
                ));
                self.transcript_sha = disk_sha;
                return Err(error);
            }
        };
        let before = self.saved_len;
        let bytes_before = self.saved_bytes;
        let old: Vec<Value> = self.items.iter().take(before).cloned().collect();
        let viewed = if when != EditWhen::BetweenTurns { viewed_images(&old, &items) } else { None };
        let extra: Vec<Value> = items.iter().skip(before).cloned().collect();
        let append_view = when == EditWhen::MidTurn
            && !extra.is_empty()
            && items.iter().take(before).cloned().collect::<Vec<_>>() == old
            && extra.iter().all(is_image_message);
        if !self.edited_pending {
            self.edit_tail = tail.clone();
        }
        let kept_tail: Vec<Value> = tail.into_iter().filter(|item| !items.contains(item)).collect();
        let kept_count = kept_tail.len();
        self.items = if append_view {
            let mut combined = self.items.clone();
            combined.extend(extra.iter().cloned());
            combined
        } else {
            let mut combined = items.clone();
            combined.extend(kept_tail);
            combined
        };
        self.transcript_sha = disk_sha;
        if !append_view {
            self.saved_len = items.len();
            self.saved_bytes = raw.len();
        }
        self.edited_pending = true;
        let edits = self.meta.get("transcript_edits").and_then(Value::as_u64).unwrap_or(0) + 1;
        self.meta.insert("transcript_edits".into(), Value::from(edits));
        let kept_suffix = if kept_count > 0 && !append_view {
            format!("; the {kept_count} items of the current turn were appended after them")
        } else {
            String::new()
        };
        self.append_note(format!(
            "[harness] loaded your edited transcript.json ({before} -> {} items{kept_suffix}).",
            items.len()
        ));
        let t0 = self
            .context_est
            .or_else(|| self.meta.get("last_context_tokens").and_then(Value::as_u64))
            .unwrap_or(0);
        let (t1, i0, i1) = estimate_tokens(Some(t0), &old, &items);
        self.context_est = t1;
        self.journal(
            "transcript_edit",
            json!({
                "when": when.as_str(),
                "items_before": before,
                "items_after": items.len(),
                "tail": kept_count,
                "bytes_before": bytes_before,
                "bytes_after": raw.len(),
                "tokens_before": (t0 != 0).then_some(t0),
                "tokens_after_est": t1,
                "images_before": i0,
                "images_after": i1,
                "viewed": viewed,
            }),
        );
        Ok(Some(TranscriptEdit {
            when,
            items_before: before,
            items_after: items.len(),
            tail: kept_count,
            appended_view: append_view,
            bytes_before,
            bytes_after: raw.len(),
            tokens_before: (t0 != 0).then_some(t0),
            tokens_after_est: t1,
            images_before: i0,
            images_after: i1,
            viewed_images: viewed,
            note: self.notes.last().cloned().unwrap_or_default(),
        }))
    }

    /// `save_mid_turn`: adopt edits with `when='mid-turn'`, write with `good=False`, and persist meta.
    pub fn save_mid_turn(&mut self, disk_raw: Option<&[u8]>) -> TranscriptSave {
        if let Some(raw) = disk_raw {
            let _ = self.load_transcript_if_edited(raw, EditWhen::MidTurn);
        }
        self.save_transcript(false)
    }

    /// `load_state`: restore the accepted transcript, preferring `last_good` when the disk edit's
    /// hash no longer matches meta. The edited disk file itself is left untouched for the live edit path.
    pub fn load_state(&mut self, meta: &Value, raw: Option<&[u8]>, good_raw: Option<&[u8]>) {
        if let Some(object) = meta.as_object() {
            for (key, value) in object {
                self.meta.insert(key.clone(), value.clone());
            }
        }
        self.edited_pending = meta.get("transcript_edit_pending").is_some_and(|value| crate::checkout::js_truthy(Some(value)));
        self.edit_tail = if self.edited_pending {
            meta.get("transcript_edit_tail")
                .and_then(Value::as_array)
                .cloned()
                .unwrap_or_default()
        } else {
            Vec::new()
        };
        let Some(raw) = raw else { return };
        let saved_sha = meta.get("transcript_sha").and_then(Value::as_str).unwrap_or("");
        let mut chosen = raw;
        let mut sha = transcript_digest(chosen);
        if !saved_sha.is_empty() && saved_sha != sha {
            if let Some(good) = good_raw {
                chosen = good;
                sha = transcript_digest(chosen);
            }
        }
        let (items, final_sha) = match parse_items(chosen) {
            Ok(items) => (items, sha),
            Err(_) => match good_raw.and_then(|good| parse_items(good).ok()) {
                Some(items) => (items, String::new()),
                None => (Vec::new(), String::new()),
            },
        };
        self.items = items;
        self.transcript_sha = final_sha;
        self.saved_bytes = chosen.len();
        self.saved_len = self.items.len();
        if let Some(good) = good_raw.and_then(|good| parse_items(good).ok()) {
            self.last_good = Some(good);
        }
    }

    /// `sync()`: adopt another process's save when meta's transcript hash matches the disk file.
    pub fn sync(&mut self, disk_meta: &Value, disk_raw: &[u8], good_raw: Option<&[u8]>) -> bool {
        let theirs = disk_meta.get("transcript_sha").and_then(Value::as_str).unwrap_or("");
        if theirs.is_empty() || theirs == self.transcript_sha {
            return false;
        }
        if transcript_digest(disk_raw) != theirs {
            return false;
        }
        self.load_state(disk_meta, Some(disk_raw), good_raw);
        self.context_est = None;
        true
    }

    /// `submit()`: validate resume before any mutation, capture `before`, flush notes, append the user
    /// message (or resume journal), set running, save transcript and edited meta. The headless
    /// checkpoint starts only after this returns.
    pub fn begin_submit(
        &mut self,
        input: SubmitInput,
        can_resume: bool,
    ) -> Result<SubmitBegin, String> {
        if let SubmitInput::Resume { .. } = input {
            if !can_resume {
                return Err(RESUME_STALE_ERROR.to_string());
            }
        }
        let before = self.items.len();
        self.flush_notes();
        let kind = match input {
            SubmitInput::Resume { .. } => {
                self.journal("turn_resume", json!({}));
                "resume"
            }
            SubmitInput::User { item } => {
                let text = user_item_text(&item);
                self.append_user(item);
                self.journal("user", json!({"text": text, "images": 0}));
                "user"
            }
        };
        self.meta.insert("status".into(), Value::String("running".into()));
        self.save_transcript(true);
        if self.edited_pending {
            self.save_meta();
        }
        Ok(SubmitBegin { before, kind, started: true })
    }

    fn flush_notes(&mut self) {
        if self.notes.is_empty() {
            return;
        }
        let text = self.notes.join("\n");
        self.notes.clear();
        self.items.push(json!({"role": "developer", "content": text}));
    }

    pub fn append_user(&mut self, item: Value) {
        if self.edited_pending {
            self.edit_tail.push(item.clone());
        }
        self.items.push(item);
    }

    /// After the API accepted the request: clear pending edit state.
    pub fn accept_edit(&mut self) {
        self.edited_pending = false;
        self.edit_tail.clear();
    }

    /// API rejects the edited transcript: restore `last_good + edit_tail`, clear pending so the next
    /// request does not restore again, save transcript/meta and record the journal entry.
    pub fn reject_edited_transcript(&mut self, reason: &str, error_body: &str) -> bool {
        if !self.edited_pending {
            return false;
        }
        let Some(good) = self.last_good.clone() else { return false };
        let mut items = good;
        items.append(&mut self.edit_tail);
        self.edit_tail.clear();
        self.items = items;
        self.append_note(format!(
            "[harness] the API rejected your edited transcript ({reason}); the last accepted transcript was restored. Error: {error_body}"
        ));
        self.journal("transcript_revert", json!({"error": error_body}));
        self.edited_pending = false;
        self.save_transcript(true);
        self.save_meta();
        true
    }

    /// `finish` of a submit: map headless `done` to `replied`, persist meta.
    pub fn finish_submit(&mut self, status: &str, summary: &str) -> (String, String) {
        let status = if status == "done" { "replied" } else { status };
        let status = status.to_string();
        let idle = matches!(status.as_str(), "replied" | "done");
        self.meta.insert("status".into(), Value::String(if idle { "idle".into() } else { status.clone() }));
        self.meta.insert(
            "finish_summary".into(),
            if idle { Value::Null } else { Value::String(summary.to_string()) },
        );
        if status == "error" {
            self.journal("turn_end", json!({"status": status, "summary": summary}));
        }
        self.save_meta();
        (status, summary.to_string())
    }

    /// A setup error before `started` must not overwrite the previous turn's result.
    pub fn submit_setup_error(started: bool, summary: &str) -> Result<(String, String), String> {
        if started {
            Ok(("error".to_string(), format!("The turn failed unexpectedly ({summary}).")))
        } else {
            Err(summary.to_string())
        }
    }

    /// `run()` non-resumed startup: user item, user journal, then save transcript — all before the
    /// checkpoint opens.
    pub fn start_headless_run(&mut self, resumed: bool, task: &str) -> RunStart {
        if resumed {
            return RunStart { initialized: false, order: vec!["start"] };
        }
        self.items = vec![json!({"role": "user", "content": task})];
        self.journal("user", json!({"text": task}));
        self.save_transcript(true);
        RunStart { initialized: true, order: vec!["user_item", "journal_user", "save_transcript", "checkpoint"] }
    }

    /// `interrupted()`: close open tool calls with the interrupted result, record the note/journal,
    /// set idle and save transcript/meta.
    pub fn interrupted(&mut self, style: ToolPairStyle) -> usize {
        let open = open_calls(&self.items, style);
        for call_id in &open {
            self.items.push(tool_result_item(style, call_id, INTERRUPTED_RESULT));
        }
        self.append_note(INTERRUPT_NOTE.to_string());
        self.journal("interrupt", json!({}));
        self.meta.insert("status".into(), Value::String("idle".into()));
        self.save_transcript(true);
        self.save_meta();
        open.len()
    }

    /// `repair_tool_pairs()`: add an error result for every call missing one; only called on `start()`
    /// when `resumed` and not `locked_elsewhere`.
    pub fn repair_tool_pairs(&mut self, style: ToolPairStyle) -> usize {
        let added = pair_calls(&mut self.items, style, NO_RESULT);
        if added > 0 {
            self.append_note(format!(
                "[harness] {added} tool call(s) had no result because the agent process stopped before they returned; each got an error result. Re-run them if still needed."
            ));
            self.journal("tool_result_repair", json!({"added": added}));
            self.save_transcript(true);
            self.save_meta();
        }
        added
    }

    /// `cut_items(cut)`: truncate active items and drop matching tail entries from the end.
    pub fn cut_items(&mut self, cut: usize) {
        let cut = cut.min(self.items.len());
        for item in self.items.drain(cut..).collect::<Vec<_>>().into_iter().rev() {
            if self.edit_tail.last() == Some(&item) {
                self.edit_tail.pop();
            }
        }
    }

    /// `rewind`: truncate the active transcript before message `nth`'s cut point.
    pub fn rewind_to_message(
        &mut self,
        record: Option<&Value>,
        text: &str,
        nth: usize,
    ) -> Result<usize, &'static str> {
        let cut = cut_point(&self.items, record, text, nth).ok_or(REWIND_CUT_ERROR)?;
        self.cut_items(cut);
        self.save_transcript(true);
        Ok(cut)
    }

    /// `branch`: copy items cut after the reply before the next message; workspace is not touched.
    pub fn branch_items(
        &self,
        shown_next: Option<(&Value, &str, usize)>,
    ) -> Result<Vec<Value>, &'static str> {
        match shown_next {
            None => Ok(self.items.clone()),
            Some((record, text, nth)) => {
                let cut = cut_point(&self.items, Some(record), text, nth).ok_or(BRANCH_CUT_ERROR)?;
                Ok(self.items.iter().take(cut).cloned().collect())
            }
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TranscriptEdit {
    pub when: EditWhen,
    pub items_before: usize,
    pub items_after: usize,
    pub tail: usize,
    pub appended_view: bool,
    pub bytes_before: usize,
    pub bytes_after: usize,
    pub tokens_before: Option<u64>,
    pub tokens_after_est: Option<u64>,
    pub images_before: u64,
    pub images_after: u64,
    pub viewed_images: Option<usize>,
    pub note: String,
}

#[derive(Debug, Clone)]
pub enum SubmitInput {
    User { item: Value },
    Resume { turn: u64 },
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SubmitBegin {
    pub before: usize,
    pub kind: &'static str,
    pub started: bool,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RunStart {
    pub initialized: bool,
    pub order: Vec<&'static str>,
}

/// `start()`: only resume repairs tool pairs, and only when no other process locks the session.
pub fn start_should_repair(resumed: bool, locked_elsewhere: bool) -> bool {
    resumed && !locked_elsewhere
}

fn open_calls(items: &[Value], style: ToolPairStyle) -> Vec<String> {
    match style {
        ToolPairStyle::Responses => {
            let answered: BTreeSet<&str> = items
                .iter()
                .filter(|item| item.get("type").and_then(Value::as_str) == Some("function_call_output"))
                .filter_map(|item| item.get("call_id").and_then(Value::as_str))
                .collect();
            items
                .iter()
                .filter(|item| item.get("type").and_then(Value::as_str) == Some("function_call"))
                .filter_map(|item| item.get("call_id").and_then(Value::as_str))
                .filter(|id| !answered.contains(id))
                .map(str::to_string)
                .collect()
        }
        ToolPairStyle::Chat => {
            let answered: BTreeSet<&str> = items
                .iter()
                .filter(|item| item.get("role").and_then(Value::as_str) == Some("tool"))
                .filter_map(|item| item.get("tool_call_id").and_then(Value::as_str))
                .collect();
            items
                .iter()
                .filter(|item| item.get("role").and_then(Value::as_str) == Some("assistant"))
                .flat_map(|item| {
                    item.get("tool_calls")
                        .and_then(Value::as_array)
                        .cloned()
                        .unwrap_or_default()
                })
                .filter_map(|call| call.get("id").and_then(Value::as_str).map(str::to_string))
                .filter(|id| !answered.contains(id.as_str()))
                .collect()
        }
        ToolPairStyle::Anthropic => {
            let answered: BTreeSet<&str> = items
                .iter()
                .filter(|item| item.get("role").and_then(Value::as_str) == Some("user"))
                .filter_map(|item| item.get("content").and_then(Value::as_array))
                .flatten()
                .filter(|block| block.get("type").and_then(Value::as_str) == Some("tool_result"))
                .filter_map(|block| block.get("tool_use_id").and_then(Value::as_str))
                .collect();
            items
                .iter()
                .filter(|item| item.get("role").and_then(Value::as_str) == Some("assistant"))
                .filter_map(|item| item.get("content").and_then(Value::as_array))
                .flatten()
                .filter(|block| block.get("type").and_then(Value::as_str) == Some("tool_use"))
                .filter_map(|block| block.get("id").and_then(Value::as_str))
                .filter(|id| !answered.contains(id))
                .map(str::to_string)
                .collect()
        }
    }
}

fn tool_result_item(style: ToolPairStyle, call_id: &str, output: &str) -> Value {
    match style {
        ToolPairStyle::Responses => {
            json!({"type": "function_call_output", "call_id": call_id, "output": output})
        }
        ToolPairStyle::Chat => json!({"role": "tool", "tool_call_id": call_id, "content": output}),
        ToolPairStyle::Anthropic => json!({
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": call_id, "content": output}]
        }),
    }
}

/// Provider `pair_calls` variants. Adds an error result only for calls that have no result; existing
/// pairs are never archived or rewritten.
pub fn pair_calls(items: &mut Vec<Value>, style: ToolPairStyle, text: &str) -> usize {
    match style {
        ToolPairStyle::Responses => {
            let answered: BTreeSet<String> = items
                .iter()
                .filter(|item| item.get("type").and_then(Value::as_str) == Some("function_call_output"))
                .filter_map(|item| item.get("call_id").and_then(Value::as_str).map(str::to_string))
                .collect();
            let mut out = Vec::with_capacity(items.len());
            let mut pending: Vec<String> = Vec::new();
            let mut added = 0usize;
            let push_pending = |out: &mut Vec<Value>, pending: &mut Vec<String>, added: &mut usize| {
                for call_id in pending.drain(..) {
                    out.push(json!({"type": "function_call_output", "call_id": call_id, "output": text}));
                    *added += 1;
                }
            };
            let source = std::mem::take(items);
            let total = source.len();
            for (index, item) in source.into_iter().enumerate() {
                let kind = item.get("type").and_then(Value::as_str).unwrap_or("");
                if !pending.is_empty() && !matches!(kind, "function_call" | "function_call_output") {
                    push_pending(&mut out, &mut pending, &mut added);
                }
                let call_id = (kind == "function_call")
                    .then(|| item.get("call_id").and_then(Value::as_str).map(str::to_string))
                    .flatten();
                out.push(item);
                if let Some(call_id) = call_id {
                    if !answered.contains(&call_id) {
                        pending.push(call_id);
                    }
                }
                if index + 1 == total && !pending.is_empty() {
                    push_pending(&mut out, &mut pending, &mut added);
                }
            }
            if total == 0 && !pending.is_empty() {
                push_pending(&mut out, &mut pending, &mut added);
            }
            *items = out;
            added
        }
        ToolPairStyle::Chat => {
            let missing: BTreeSet<String> = open_calls(items, style).into_iter().collect();
            let source = std::mem::take(items);
            let mut out = Vec::new();
            let mut added = 0usize;
            for item in source {
                let ids: Vec<String> = if item.get("role").and_then(Value::as_str) == Some("assistant") {
                    item.get("tool_calls")
                        .and_then(Value::as_array)
                        .cloned()
                        .unwrap_or_default()
                        .iter()
                        .filter_map(|call| call.get("id").and_then(Value::as_str).map(str::to_string))
                        .filter(|id| missing.contains(id))
                        .collect()
                } else {
                    Vec::new()
                };
                out.push(item);
                for id in ids {
                    out.push(tool_result_item(style, &id, text));
                    added += 1;
                }
            }
            *items = out;
            added
        }
        ToolPairStyle::Anthropic => {
            let missing: BTreeSet<String> = open_calls(items, style).into_iter().collect();
            let source = std::mem::take(items);
            let mut out = Vec::new();
            let mut added = 0usize;
            for item in source {
                let ids: Vec<String> = if item.get("role").and_then(Value::as_str) == Some("assistant") {
                    item.get("content")
                        .and_then(Value::as_array)
                        .cloned()
                        .unwrap_or_default()
                        .iter()
                        .filter(|block| block.get("type").and_then(Value::as_str) == Some("tool_use"))
                        .filter_map(|block| block.get("id").and_then(Value::as_str).map(str::to_string))
                        .filter(|id| missing.contains(id))
                        .collect()
                } else {
                    Vec::new()
                };
                out.push(item);
                if !ids.is_empty() {
                    let blocks: Vec<Value> = ids
                        .iter()
                        .map(|id| {
                            json!({"type": "tool_result", "tool_use_id": id, "content": text, "is_error": true})
                        })
                        .collect();
                    added += blocks.len();
                    out.push(json!({"role": "user", "content": blocks}));
                }
            }
            *items = out;
            added
        }
    }
}

/// `cut_point(record, text, nth)`: search the *active* transcript for the message snippet; a record
/// whose `items` offset falls within `[at, at + 2]` of a found item returns `at`; otherwise the
/// `nth` occurrence (clamped to the last match). Empty snippet or no match returns `None`.
pub fn cut_point(items: &[Value], record: Option<&Value>, text: &str, nth: usize) -> Option<usize> {
    let snippet: String = text.trim().chars().take(200).collect();
    if snippet.is_empty() {
        return None;
    }
    let found: Vec<usize> = items
        .iter()
        .enumerate()
        .filter(|(_, item)| user_item_text(item).contains(&snippet))
        .map(|(index, _)| index)
        .collect();
    if found.is_empty() {
        return None;
    }
    if let Some(record) = record {
        let at = record.get("items").and_then(Value::as_u64).unwrap_or(0) as usize;
        if found.iter().any(|index| *index >= at && *index <= at + 2) {
            return Some(at);
        }
    }
    Some(found[nth.min(found.len() - 1)])
}

/// `export.user_text(text)`: strip the first-message project context prelude and surrounding space.
pub fn export_user_text(text: &str) -> String {
    let text = if text.starts_with("<context>") {
        text.split_once("</context>").map(|(_, rest)| rest).unwrap_or("")
    } else {
        text
    };
    text.trim().to_string()
}

/// `_headless_record` label: first line of the user text, at most 80 characters, or "headless task".
pub fn headless_record_label(text: &str) -> String {
    let user = export_user_text(text);
    let first = user.lines().next().unwrap_or("");
    let label: String = first.chars().take(80).collect();
    if first.is_empty() { "headless task".to_string() } else { label }
}

/// `_headless_message(...)`: `{items, commit, text, time}` appended after the commit is computed.
pub fn headless_message(text: &str, at: usize, commit: Option<&str>, when: f64) -> Value {
    let body: String = export_user_text(text).chars().take(4000).collect();
    json!({
        "items": at,
        "commit": commit,
        "text": body,
        "time": when,
    })
}

/// The checkpoint's ordered phase: compute the snapshot commit, then write the message record in
/// the session lock, and always finish the snapshot in `finally` even when the turn fails.
#[derive(Debug, Clone, PartialEq)]
pub struct HeadlessCheckpoint {
    pub label: String,
    pub at: usize,
    pub commit: Option<String>,
    pub message: Value,
}

pub fn headless_checkpoint_prepare(
    records: &mut Vec<Value>,
    text: &str,
    at: usize,
    commit: Option<&str>,
    when: f64,
) -> HeadlessCheckpoint {
    let message = headless_message(text, at, commit, when);
    records.push(message.clone());
    HeadlessCheckpoint {
        label: headless_record_label(text),
        at,
        commit: commit.map(str::to_string),
        message,
    }
}

/// `_headless_finish(snaps, commit)`: only an existing checkpoint commit is finished/diffed.
pub fn headless_finish_commit(commit: Option<&str>) -> Option<String> {
    commit.filter(|commit| !commit.is_empty()).map(str::to_string)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn user(text: &str) -> Value {
        json!({"role": "user", "content": text})
    }

    fn assistant(text: &str) -> Value {
        json!({"role": "assistant", "content": text})
    }

    fn image(data: &str) -> Value {
        json!({"type": "input_image", "image_url": format!("data:image/png;base64,{data}")})
    }

    #[test]
    fn save_transcript_edit_tail_and_load_state_last_good() {
        let mut book = TranscriptBook::new();
        book.items = vec![user("q1"), assistant("a1")];
        let saved = book.save_transcript(true);
        assert!(saved.saved_good);
        assert_eq!(book.last_good.as_ref().unwrap().len(), 2);
        let old_sha = book.transcript_sha.clone();

        // A rejected-not-yet-accepted edit keeps pending meta and does not replace last_good.
        book.items.push(user("q2"));
        book.edited_pending = true;
        book.edit_tail = vec![assistant("live tail")];
        let pending = book.save_transcript(true);
        assert!(!pending.saved_good);
        assert_eq!(book.meta["transcript_edit_pending"], true);
        assert_eq!(book.meta["transcript_edit_tail"].as_array().unwrap().len(), 1);
        assert_eq!(book.last_good.as_ref().unwrap().len(), 2);

        // Offline edit: meta hash old, raw changed, good exists => load_state restores last_good.
        let mut state = TranscriptBook::new();
        let mut meta = Map::new();
        meta.insert("transcript_sha".into(), Value::String(old_sha.clone()));
        meta.insert("transcript_edit_pending".into(), Value::Bool(true));
        meta.insert("transcript_edit_tail".into(), json!([assistant("tail")]));
        let edited = serde_json::to_vec(&json!({"items": [user("edited")]})).unwrap();
        let good = serde_json::to_vec(&json!({"items": [user("q1"), assistant("a1")]})).unwrap();
        state.load_state(&Value::Object(meta), Some(&edited), Some(&good));
        assert_eq!(state.items.len(), 2);
        assert_eq!(state.transcript_sha, transcript_digest(&good));
        assert!(state.edited_pending);
        assert_eq!(state.edit_tail.len(), 1);
        // Without a last_good file the edited disk transcript loads with its own hash.
        let mut only = TranscriptBook::new();
        only.load_state(&json!({"transcript_sha": "other"}), Some(&edited), None);
        assert_eq!(only.items.len(), 1);
        assert_eq!(only.transcript_sha, transcript_digest(&edited));
        // Unparseable transcript falls back to last_good with an empty hash.
        let mut broken = TranscriptBook::new();
        broken.load_state(&json!({}), Some(b"not json"), Some(&good));
        assert_eq!(broken.items.len(), 2);
        assert!(broken.transcript_sha.is_empty());
    }

    #[test]
    fn load_transcript_if_edited_keeps_mid_turn_tail_and_viewed_images() {
        let mut book = TranscriptBook::new();
        book.items = vec![user("old"), assistant("done")];
        book.save_transcript(true);
        book.items.push(assistant("live tail"));
        book.step_len = Some(2);
        let raw = serde_json::to_vec(&json!({"items": [user("old"), assistant("done"), user("live tail")]})).unwrap();
        let edit = book.load_transcript_if_edited(&raw, EditWhen::MidTurn).unwrap().unwrap();
        assert_eq!(edit.items_before, 2);
        assert_eq!(edit.items_after, 3);
        // The unsaved live tail is a different item from the edited user turn, so it is appended.
        assert_eq!(edit.tail, 1);
        assert_eq!(book.items.len(), 4);
        assert_eq!(book.items.last().unwrap(), &assistant("live tail"));
        assert!(book.edited_pending);
        assert_eq!(book.edit_tail, vec![assistant("live tail")]);
        assert!(edit.note.contains("2 -> 3 items"));
        assert!(edit.note.contains("1 items of the current turn were appended"));
        // A second edit while pending keeps the original rejection tail.
        assert_eq!(book.edit_tail, vec![assistant("live tail")]);
        // Unchanged bytes are ignored.
        assert!(book.load_transcript_if_edited(&raw, EditWhen::BeforeCall).unwrap().is_none());
        // Unreadable bytes record the error and keep the previous items.
        let previous = book.items.clone();
        assert!(book.load_transcript_if_edited(b"bad", EditWhen::BeforeCall).is_err());
        assert_eq!(book.items, previous);
        assert!(book.notes.last().unwrap().contains("could not be loaded"));

        // Mid-turn append-only image viewing follows the generated prefix.
        let mut viewing = TranscriptBook::new();
        viewing.items = vec![user("q")];
        viewing.save_transcript(true);
        viewing.items.push(assistant("generated"));
        viewing.step_len = Some(1);
        let mut file_items = vec![user("q")];
        file_items.push(json!({"role": "user", "content": [{"type": "text", "text": "look"}, image("abc")]}));
        let raw = serde_json::to_vec(&json!({"items": file_items})).unwrap();
        let edit = viewing.load_transcript_if_edited(&raw, EditWhen::MidTurn).unwrap().unwrap();
        assert!(edit.appended_view);
        assert_eq!(edit.viewed_images, Some(1));
        assert_eq!(viewing.items[1], assistant("generated"));
        assert_eq!(viewing.items[2], file_items[1]);
        assert_eq!(viewing.items.len(), 3);
        assert_eq!(viewing.saved_len, 1);
        assert!(edit.images_after >= 1);
    }

    #[test]
    fn sync_and_reject_edit_restores_once() {
        let mut book = TranscriptBook::new();
        book.items = vec![user("q1")];
        book.save_transcript(true);
        let good = book.last_good.clone().unwrap();
        book.items.push(user("q2"));
        book.edited_pending = true;
        book.edit_tail = vec![assistant("after")];
        book.save_transcript(false);

        let raw = serde_json::to_vec(&json!({"items": [user("q1"), user("bad edit")]})).unwrap();
        let sha = transcript_digest(&raw);
        let meta = json!({"transcript_sha": sha});
        // Disk meta hash matches disk file and differs from ours => sync adopts it via load_state.
        assert!(book.sync(&meta, &raw, None));
        assert_eq!(book.items.last().unwrap(), &user("bad edit"));
        // Now simulate preparing a fresh book accepting API rejection restore.
        let mut reject = TranscriptBook::new();
        reject.items = vec![user("q1")];
        reject.save_transcript(true);
        reject.items.push(user("q2"));
        reject.edited_pending = true;
        reject.edit_tail = vec![assistant("tail")];
        assert!(reject.reject_edited_transcript("HTTP 400", "bad tool pair"));
        assert_eq!(reject.items, vec![user("q1"), assistant("tail")]);
        assert!(!reject.edited_pending && reject.edit_tail.is_empty());
        assert!(reject.notes.last().unwrap().contains("last accepted transcript was restored"));
        // Next request does not restore again (pending is cleared).
        assert!(!reject.reject_edited_transcript("HTTP 400", "again"));
        assert!(good.len() == 1);
        // sync refuses when disk file hash does not match meta's sha.
        let mut other = TranscriptBook::new();
        other.transcript_sha = "old".into();
        assert!(!other.sync(&meta, b"different", None));
    }

    #[test]
    fn submit_order_flushes_notes_and_saves_before_checkpoint() {
        let mut book = TranscriptBook::new();
        book.notes.push("note".into());
        let started = book.begin_submit(SubmitInput::User { item: user("hello") }, false).unwrap();
        assert_eq!(started.before, 0);
        assert_eq!(started.kind, "user");
        assert_eq!(book.items[0], json!({"role": "developer", "content": "note"}));
        assert_eq!(book.items[1], user("hello"));
        assert_eq!(book.journal.last().unwrap()["kind"], "user");
        assert_eq!(book.meta["status"], "running");
        assert_eq!(book.saved_len, 2);
        // Resume validation fails before touching anything.
        let before = book.items.clone();
        assert_eq!(
            book.begin_submit(SubmitInput::Resume { turn: 1 }, false),
            Err(RESUME_STALE_ERROR.to_string())
        );
        assert_eq!(book.items, before);
        // Resume journal and finish mapping.
        let resume = book.begin_submit(SubmitInput::Resume { turn: 1 }, true).unwrap();
        assert_eq!(resume.kind, "resume");
        assert_eq!(book.journal.last().unwrap()["kind"], "turn_resume");
        assert_eq!(book.finish_submit("done", "ok"), ("replied".to_string(), "ok".to_string()));
        assert_eq!(book.meta["status"], "idle");
        assert_eq!(book.meta["finish_summary"], Value::Null);
        assert_eq!(book.finish_submit("error", "boom").0, "error");
        assert_eq!(book.meta["status"], "error");
        assert_eq!(book.journal.last().unwrap()["kind"], "turn_end");
        // Failed setup does not overwrite previous result; started error becomes an error result.
        assert!(TranscriptBook::submit_setup_error(false, "setup").is_err());
        assert_eq!(TranscriptBook::submit_setup_error(true, "boom").unwrap().0, "error");
        // Run non-resumed saves user journal/transcript before checkpoint.
        let mut run = TranscriptBook::new();
        let start = run.start_headless_run(false, "task body");
        assert!(start.initialized);
        assert_eq!(start.order.last(), Some(&"checkpoint"));
        assert_eq!(run.journal[0]["kind"], "user");
        assert_eq!(run.saved_len, 1);
        assert!(!run.start_headless_run(true, "ignored").initialized);
    }

    #[test]
    fn repair_and_interrupt_tool_pairs_all_providers() {
        // Responses: missing result goes after the run of calls/outputs.
        let mut items = vec![
            json!({"type": "message", "role": "assistant"}),
            json!({"type": "function_call", "call_id": "a"}),
            json!({"type": "function_call", "call_id": "b"}),
            json!({"type": "function_call_output", "call_id": "a", "output": "ok"}),
            json!({"type": "message", "role": "user"}),
        ];
        assert_eq!(pair_calls(&mut items, ToolPairStyle::Responses, NO_RESULT), 1);
        assert_eq!(items[4]["call_id"], "b");
        assert_eq!(items[4]["output"], NO_RESULT);
        assert_eq!(pair_calls(&mut items, ToolPairStyle::Responses, NO_RESULT), 0);

        // Chat: result inserted right after the assistant message.
        let mut chat = vec![
            json!({"role": "assistant", "tool_calls": [{"id": "x"}, {"id": "y"}]}),
            json!({"role": "tool", "tool_call_id": "x", "content": "ok"}),
        ];
        assert_eq!(pair_calls(&mut chat, ToolPairStyle::Chat, NO_RESULT), 1);
        assert_eq!(chat[1]["tool_call_id"], "y");
        assert_eq!(chat[2]["role"], "tool");

        // Anthropic: one user message with tool_result blocks is inserted after the assistant.
        let mut anthropic = vec![
            json!({"role": "assistant", "content": [{"type": "tool_use", "id": "u"}]}),
            json!({"role": "user", "content": "next"}),
        ];
        assert_eq!(pair_calls(&mut anthropic, ToolPairStyle::Anthropic, NO_RESULT), 1);
        assert_eq!(anthropic[1]["content"][0]["tool_result"], Value::Null);
        assert_eq!(anthropic[1]["content"][0]["tool_use_id"], "u");
        assert_eq!(anthropic[1]["content"][0]["is_error"], true);

        // Agent repair only adds meta/notes when something was fixed.
        let mut book = TranscriptBook::new();
        book.items = vec![json!({"type": "function_call", "call_id": "open"})];
        assert!(start_should_repair(true, false));
        assert!(!start_should_repair(true, true));
        assert!(!start_should_repair(false, false));
        assert_eq!(book.repair_tool_pairs(ToolPairStyle::Responses), 1);
        assert!(book.notes.last().unwrap().contains("1 tool call(s) had no result"));
        assert_eq!(book.journal.last().unwrap()["kind"], "tool_result_repair");
        assert_eq!(book.repair_tool_pairs(ToolPairStyle::Responses), 0);

        // Interrupted closes open calls and records the idle status.
        let mut open = TranscriptBook::new();
        open.items = vec![json!({"role": "assistant", "tool_calls": [{"id": "z"}]})];
        assert_eq!(open.interrupted(ToolPairStyle::Chat), 1);
        assert_eq!(open.items[1]["content"], INTERRUPTED_RESULT);
        assert_eq!(open.meta["status"], "idle");
        assert_eq!(open.notes.last().unwrap(), INTERRUPT_NOTE);
        assert_eq!(open.journal.last().unwrap()["kind"], "interrupt");
    }

    #[test]
    fn cut_point_uses_active_items_and_record_window() {
        let items = vec![
            user("first question"),
            assistant("answer"),
            user("first question"),
            assistant("other"),
            user("\"quoted\" message"),
        ];
        assert_eq!(user_item_text(&items[0]), "first question");
        assert_eq!(user_item_text(&json!({"role": "assistant", "content": "x"})), "");
        assert_eq!(
            user_item_text(&json!({"role": "user", "content": [{"text": "a"}, {"text": "b"}]})),
            "a b"
        );
        // Without a matching record, nth picks the occurrence clamped to the last.
        assert_eq!(cut_point(&items, None, "first question", 0), Some(0));
        assert_eq!(cut_point(&items, None, "first question", 1), Some(2));
        assert_eq!(cut_point(&items, None, "first question", 9), Some(2));
        // A record offset within [at, at+2] returns the record's item count.
        assert_eq!(cut_point(&items, Some(&json!({"items": 1})), "first question", 0), Some(1));
        assert_eq!(cut_point(&items, Some(&json!({"items": 4})), "first question", 1), Some(2));
        assert_eq!(cut_point(&items, Some(&json!({"items": 2})), "first question", 0), Some(2));
        // Snippet is strip()[:200] and empty snippets never match.
        assert_eq!(cut_point(&items, None, "\"quoted\" message", 0), Some(4));
        assert_eq!(cut_point(&items, None, "   ", 0), None);
        assert_eq!(cut_point(&items, None, "missing", 0), None);
        let long = format!("  {}  ", "x".repeat(300));
        let long_item = vec![user(&long)];
        assert_eq!(cut_point(&long_item, None, &long, 0), Some(0));
        // A context edit removed the message from active items => None (no disk fallback).
        assert_eq!(cut_point(&[assistant("only")], None, "first question", 0), None);

        let mut book = TranscriptBook::new();
        book.items = items.clone();
        assert_eq!(book.rewind_to_message(None, "first question", 1), Ok(2));
        assert_eq!(book.items.len(), 2);
        assert_eq!(book.rewind_to_message(None, "missing", 0), Err(REWIND_CUT_ERROR));
        // Branch cuts after the reply without touching the source book.
        let branch = book.branch_items(Some((&json!({"items": 0}), "first question", 0))).unwrap();
        assert_eq!(branch.len(), 0);
        assert_eq!(book.items.len(), 2);
        assert_eq!(book.branch_items(None).unwrap().len(), 2);
        assert_eq!(book.branch_items(Some((&json!({}), "missing", 0))), Err(BRANCH_CUT_ERROR));
        // cut_items drops matching edit tail entries from the end.
        let mut edited = TranscriptBook::new();
        edited.items = vec![user("a"), assistant("b")];
        edited.edit_tail = vec![assistant("b")];
        edited.cut_items(1);
        assert_eq!(edited.items, vec![user("a")]);
        assert!(edited.edit_tail.is_empty());
    }

    #[test]
    fn headless_label_message_and_checkpoint_order() {
        assert_eq!(headless_record_label("<context>prelude</context>  Task title\nsecond"), "Task title");
        assert_eq!(headless_record_label("   \n"), "headless task");
        assert_eq!(headless_record_label(&"x".repeat(200)), "x".repeat(80));
        assert_eq!(export_user_text("<context>x</context> hello "), "hello");
        assert_eq!(export_user_text("plain "), "plain");
        let msg = headless_message("<context>x</context> hello", 2, Some("abc"), 12.5);
        assert_eq!(msg["items"], 2);
        assert_eq!(msg["commit"], "abc");
        assert_eq!(msg["text"], "hello");
        assert_eq!(msg["time"], 12.5);
        assert_eq!(headless_message(&"t".repeat(5000), 0, None, 1.0)["text"].as_str().unwrap().chars().count(), 4000);
        let mut records = vec![];
        let checkpoint = headless_checkpoint_prepare(&mut records, "one\ntwo", 3, Some("sha"), 99.0);
        assert_eq!(checkpoint.label, "one");
        assert_eq!(checkpoint.at, 3);
        assert_eq!(checkpoint.commit.as_deref(), Some("sha"));
        assert_eq!(records.len(), 1);
        assert_eq!(records[0]["items"], 3);
        assert_eq!(checkpoint.message, records[0]);
        assert_eq!(headless_finish_commit(Some("sha")).as_deref(), Some("sha"));
        assert_eq!(headless_finish_commit(None), None);
        assert_eq!(headless_finish_commit(Some("")), None);
        // Unreadable image view detection still returns none for changed text.
        assert_eq!(viewed_images(&[user("a")], &[user("b")]), None);
        assert_eq!(text_size(&json!([image("data")])).1, 1);
        assert_eq!(estimate_tokens(None, &[], &[]), (None, 0, 0));
    }
}
