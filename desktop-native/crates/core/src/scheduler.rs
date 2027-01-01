//! Scheduled wakes (`web/scheduler.js`) and Bot mode panel (`web/bot-panel.js`) state and payloads.

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use std::collections::BTreeMap;

/// Status strings shared by scheduler rows and notices.
pub fn wake_status(status: &str) -> &str {
    match status {
        "queued" => "Waiting for an idle conversation",
        "running" => "Running",
        "success" => "Completed",
        "failed" => "Failed",
        "interrupted" => "Interrupted",
        "unsaved" => "Result not saved",
        "skip" => "Skipped",
        "busy" => "Busy · skipped",
        "stopped" => "Stopped",
        "wake" => "Next wake scheduled",
        "pause" => "Needs input",
        "complete" => "Goal reached",
        "invalid" => "Missing or invalid decision",
        _ => "—",
    }
}

pub fn notice_ok(status: &str) -> bool {
    matches!(status, "success" | "complete" | "wake")
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct WakeSpec {
    #[serde(default)]
    pub prompt: String,
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub interval: f64,
    #[serde(default)]
    pub at: i64,
    #[serde(default)]
    pub skip: bool,
    #[serde(default)]
    pub auto: bool,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct WakeRun {
    #[serde(default)]
    pub queued: i64,
    #[serde(default)]
    pub status: String,
    #[serde(default)]
    pub finished: bool,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct WakePlan {
    #[serde(default)]
    pub state: String,
    #[serde(default)]
    pub due: i64,
    #[serde(default)]
    pub reason: String,
    #[serde(default)]
    pub revision: u64,
    #[serde(default)]
    pub spec: WakeSpec,
    #[serde(default)]
    pub runs: Vec<WakeRun>,
    #[serde(default)]
    pub active: String,
    #[serde(default)]
    pub unavailable: bool,
    #[serde(default)]
    pub error: String,
}

impl WakePlan {
    pub fn latest(&self) -> Option<&WakeRun> {
        self.runs.first()
    }

    pub fn running(&self) -> bool {
        self.latest().map(|run| !run.finished).unwrap_or(false)
    }

    /// Status label used on the plan card.
    pub fn status_label(&self) -> &str {
        if self.state == "paused" {
            return "Paused";
        }
        if !self.active.is_empty() {
            return wake_status(&self.active);
        }
        if self.due == 0 {
            return "Completed";
        }
        "Waiting for next wake"
    }

    /// Buttons the card shows: (wake_now, pause, edit/delete).
    pub fn actions(&self, locked: bool) -> (bool, bool, bool) {
        let running = self.running();
        let wake_now = !locked && !running;
        let pause = self.due != 0 || (running && self.state != "paused");
        let manage = !locked && !running;
        (wake_now, pause, manage)
    }

    /// Auto refresh interval: 1.5s while running or due within 10s, else 10s.
    pub fn refresh_delay_ms(&self, now_ms: i64) -> u64 {
        let soon = self.due != 0 && self.due * 1000 < now_ms + 10_000;
        if self.running() || soon { 1500 } else { 10_000 }
    }
}

/// `planStatus(plan, active)`.
pub fn plan_status(plan: &WakePlan, active: Option<&str>) -> String {
    if plan.state == "paused" {
        return "Paused".into();
    }
    if let Some(active) = active.filter(|s| !s.is_empty()) {
        return wake_status(active).to_string();
    }
    if plan.due == 0 {
        return "Completed".into();
    }
    "Waiting for next wake".into()
}

/// Request body for `/api/scheduler/{action}`.
pub fn scheduler_payload(session: &str, revision: Option<u64>, data: Value) -> Value {
    let mut body = data.as_object().cloned().unwrap_or_default();
    body.insert("session".into(), Value::String(session.to_string()));
    if let Some(revision) = revision {
        body.insert("revision".into(), json!(revision));
    }
    Value::Object(body)
}

/// Snapshot string used to skip redundant redraws: `[locked, state]`.
pub fn scheduler_snapshot(locked: bool, state: &Value) -> String {
    serde_json::to_string(&json!([locked, state])).unwrap_or_default()
}

/// Wake marker title: `Next wake: <localized date>`; date formatting is locale-specific in UI.
pub fn marker_title_local(date_text: &str) -> String {
    format!("Next wake: {date_text}")
}

/// Edit form defaults derived from the existing spec.
pub fn edit_form_defaults(spec: Option<&WakeSpec>) -> Value {
    let spec = spec.cloned().unwrap_or_default();
    let kind = if spec.kind.is_empty() { "delay".to_string() } else { spec.kind.clone() };
    let interval = if kind == "delay" { spec.interval / 60.0 } else { 30.0 };
    json!({
        "prompt": spec.prompt,
        "kind": kind,
        "interval": interval,
        "at": spec.at,
        "skip": if spec.prompt.is_empty() { true } else { spec.skip },
        "auto": if spec.prompt.is_empty() { true } else { spec.auto },
    })
}

/// `visibility`: which field is shown and the behavior hint.
pub fn edit_visibility(kind: &str, skip: bool) -> (bool, bool, &'static str) {
    let delay = kind == "delay";
    let once = kind == "once";
    let hint = if !skip {
        "Wait for up to 10 minutes."
    } else if once {
        "Skip once, then pause."
    } else {
        "Check again after one interval."
    };
    (delay, once, hint)
}

/// `save` body from the edit form. `at` is epoch seconds; invalid local time is rejected for `once`.
pub fn save_wake_payload(
    kind: &str,
    prompt: &str,
    auto: bool,
    skip: bool,
    interval_minutes: f64,
    at_seconds: i64,
    at_hour_matches: bool,
    language: &str,
) -> Result<Value, String> {
    if kind == "once" && !at_hour_matches {
        return Err("Invalid local time".into());
    }
    Ok(json!({
        "kind": kind,
        "prompt": prompt,
        "auto": auto,
        "skip": skip,
        "interval": 60.0 * interval_minutes,
        "at": at_seconds,
        "language": if language.starts_with("zh") { "zh" } else { "en" },
        "confirm": "conversation",
    }))
}

/// Options shown in the scheduler editor: kind choices.
pub fn wake_kind_options() -> Vec<(&'static str, &'static str)> {
    vec![("delay", "After a delay"), ("once", "At a time")]
}

/// Notice drawn from the heartbeat result.
#[derive(Debug, Clone, PartialEq)]
pub struct WakeNotice {
    pub sid: String,
    pub status: String,
    pub ok: bool,
    pub foreground: bool,
}

/// `notices`: compare markers, then decide which notices surface as toast vs OS notification.
pub fn collect_notices(result: &Value, markers: &mut Value, focused: bool) -> Vec<WakeNotice> {
    if let Some(next) = result.get("markers") {
        if *markers != *next {
            *markers = next.clone();
        }
    }
    result
        .get("notices")
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .map(|item| {
                    let status = item.get("status").and_then(Value::as_str).unwrap_or("").to_string();
                    WakeNotice {
                        sid: item.get("sid").and_then(Value::as_str).unwrap_or("").to_string(),
                        ok: notice_ok(&status),
                        foreground: focused,
                        status,
                    }
                })
                .collect()
        })
        .unwrap_or_default()
}

/// A pending bot editor write keyed by `sid:module`.
#[derive(Debug, Clone, PartialEq)]
pub struct BotEdit {
    pub sid: String,
    pub key: String,
    pub url: String,
    pub params: Map<String, Value>,
    pub text: String,
    pub dirty: bool,
    pub error: String,
}

impl BotEdit {
    pub fn module_id(&self) -> String {
        format!("{}:{}", self.sid, self.key)
    }

    pub fn body(&self) -> Value {
        let mut body = self.params.clone();
        body.insert("text".into(), Value::String(self.text.clone()));
        Value::Object(body)
    }
}

/// Edit queue mirroring `pending`/`save`/`flush` from bot-panel.js.
#[derive(Debug, Default)]
pub struct BotEdits {
    edits: BTreeMap<String, BotEdit>,
}

impl BotEdits {
    pub fn edit(&mut self, sid: &str, key: &str, url: &str, value: &str) {
        let id = format!("{sid}:{key}");
        let edit = self.edits.entry(id.clone()).or_insert_with(|| BotEdit {
            sid: sid.to_string(),
            key: key.to_string(),
            url: url.to_string(),
            params: {
                let mut params = Map::new();
                params.insert("action".into(), Value::String(key.to_string()));
                params
            },
            text: value.to_string(),
            dirty: true,
            error: String::new(),
        });
        edit.text = value.to_string();
        edit.dirty = true;
    }

    pub fn dirty(&self, sid: &str, key: &str) -> bool {
        self.edits.get(&format!("{sid}:{key}")).map(|e| e.dirty).unwrap_or(false)
    }

    pub fn pending_text(&self, sid: &str, key: &str) -> Option<&str> {
        self.edits.get(&format!("{sid}:{key}")).map(|e| e.text.as_str())
    }

    pub fn entry(&self, sid: &str, key: &str) -> Option<&BotEdit> {
        self.edits.get(&format!("{sid}:{key}"))
    }

    /// Start a save: clears dirty before the request; returns the edit to POST.
    pub fn begin_save(&mut self, sid: &str, key: &str) -> Option<BotEdit> {
        let edit = self.edits.get_mut(&format!("{sid}:{key}"))?;
        if !edit.dirty {
            return None;
        }
        edit.dirty = false;
        Some(edit.clone())
    }

    pub fn finish_save(&mut self, sid: &str, key: &str, result: Result<(), String>) {
        let id = format!("{sid}:{key}");
        match result {
            Ok(()) => {
                if !self.edits.get(&id).map(|e| e.dirty).unwrap_or(false) {
                    self.edits.remove(&id);
                }
            }
            Err(message) => {
                if let Some(edit) = self.edits.get_mut(&id) {
                    edit.error = format!("Not saved: {message}");
                }
            }
        }
    }

    /// Edits belonging to one session (or all when `sid` is None) that still need saving.
    pub fn flush_ids(&self, sid: Option<&str>) -> Vec<String> {
        self.edits
            .values()
            .filter(|e| sid.map(|sid| e.sid == sid).unwrap_or(true) && e.dirty)
            .map(BotEdit::module_id)
            .collect()
    }
}

/// `/api/sessions/{sid}/bot` request bodies.
pub fn bot_payload(action: &str) -> Value {
    json!({"action": action})
}

pub fn bot_save_payload(key: &str, text: &str) -> Value {
    json!({"action": key, "text": text})
}

pub fn bot_enabled_payload(enabled: bool) -> Value {
    json!({"action": "set-enabled", "enabled": enabled})
}

pub fn bot_organize_payload(original: &str) -> Value {
    json!({"action": "organize", "original": original})
}

pub fn bot_apply_memory_payload(original: &str, text: &str) -> Value {
    json!({"action": "apply-memory", "original": original, "text": text})
}

/// Memory editor counters: (char count, over limit, apply enabled).
pub fn memory_counter(text: &str, max: u32, preview: bool) -> (usize, bool, bool) {
    let n = text.chars().count();
    let over = n > max as usize;
    let apply = !over && !text.trim().is_empty();
    let _ = preview;
    (n, over, apply)
}

/// Size hint text shown in the memory editor footer.
pub fn memory_size_text(text: &str, max: u32, preview_original: Option<&str>) -> String {
    let n = text.chars().count();
    let over = n > max as usize;
    let head = match preview_original {
        Some(original) => format!("Preview · {} → ", original.chars().count()),
        None => String::new(),
    };
    let mut out = format!("{head}{n} / {max}");
    if over && preview_original.is_none() {
        out.push_str(" · Over limit. Memory is stored but not sent.");
    }
    out
}

/// Routine task row label in bot mode.
pub fn bot_schedule_label(schedule: Option<&WakePlan>) -> String {
    match schedule {
        None => "Not set".into(),
        Some(s) if s.unavailable => "Temporarily unavailable".into(),
        Some(s) => plan_status(s, Some(&s.active)),
    }
}

/// `syncInput`: organize button disabled while memory is read-only or the workflow stage locks input.
pub fn bot_sync_input_disabled(memory_read_only: bool, input_disabled: bool) -> bool {
    memory_read_only || input_disabled
}

/// `scheduler.js::lockReason`: an unpinned workflow conversation cannot schedule tasks; the
/// manual input lock has separate editing/sending messages.
pub fn scheduler_lock_reason(
    workflow_stage: Option<&str>,
    workflow_pinned: bool,
    input_locked: bool,
    editing: bool,
) -> &'static str {
    if workflow_stage.is_some_and(|stage| !stage.is_empty()) && !workflow_pinned {
        return "Only pinned conversations can schedule tasks in a workflow.";
    }
    if !input_locked {
        return "";
    }
    if editing {
        "Scheduling is unavailable while sending is disabled."
    } else {
        "Sending disabled. Allow sending before re-enabling scheduled tasks."
    }
}

/// Decide whether a state-driven bot title refresh applies.
pub fn bot_title_refresh(current_title: &str, state_title: Option<&str>) -> String {
    state_title.filter(|t| !t.is_empty()).unwrap_or(current_title).to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn plan_status_and_actions() {
        let plan = WakePlan {
            state: "active".into(),
            due: 100,
            active: "running".into(),
            runs: vec![WakeRun { queued: 1, status: "running".into(), finished: false }],
            ..Default::default()
        };
        assert_eq!(plan.status_label(), "Running");
        assert_eq!(plan.actions(false), (false, true, false));
        assert_eq!(plan.refresh_delay_ms(50_000), 1500);
        let paused = WakePlan { state: "paused".into(), ..Default::default() };
        assert_eq!(plan_status(&paused, None), "Paused");
        let done = WakePlan { due: 0, ..Default::default() };
        assert_eq!(plan_status(&done, None), "Completed");
        assert_eq!(wake_status("unsaved"), "Result not saved");
        assert!(notice_ok("complete"));
    }

    #[test]
    fn payloads_and_edit_form() {
        let body = scheduler_payload("s1", Some(3), json!({"action": "save"}));
        assert_eq!(body["session"], "s1");
        assert_eq!(body["revision"], 3);
        let defaults = edit_form_defaults(Some(&WakeSpec { kind: "delay".into(), interval: 120.0, prompt: "x".into(), skip: false, ..Default::default() }));
        assert_eq!(defaults["interval"], 2.0);
        assert_eq!(defaults["skip"], false);
        assert_eq!(edit_visibility("delay", false).2, "Wait for up to 10 minutes.");
        assert!(save_wake_payload("once", "p", true, true, 30.0, 100, false, "zh").is_err());
        let ok = save_wake_payload("once", "p", true, true, 30.0, 100, true, "zh-CN").unwrap();
        assert_eq!(ok["language"], "zh");
        assert_eq!(ok["confirm"], "conversation");
        let mut markers = json!({});
        let notices = collect_notices(&json!({"markers": {"s": 1}, "notices": [{"sid": "s", "status": "wake"}]}), &mut markers, true);
        assert_eq!(notices.len(), 1);
        assert!(notices[0].ok);
        assert_eq!(markers["s"], 1);
    }

    #[test]
    fn bot_edits_and_memory() {
        let mut edits = BotEdits::default();
        edits.edit("s1", "memory", "/api/sessions/s1/bot", "hello");
        assert!(edits.dirty("s1", "memory"));
        let started = edits.begin_save("s1", "memory").unwrap();
        assert_eq!(started.body()["text"], "hello");
        assert_eq!(started.body()["action"], "memory");
        assert!(edits.begin_save("s1", "memory").is_none());
        edits.finish_save("s1", "memory", Err("offline".into()));
        assert_eq!(edits.entry("s1", "memory").unwrap().error, "Not saved: offline");
        edits.edit("s1", "memory", "/api/sessions/s1/bot", "again");
        assert_eq!(edits.flush_ids(Some("s1")), vec!["s1:memory"]);
        assert!(edits.flush_ids(Some("s2")).is_empty());
        let (n, over, apply) = memory_counter("abcd", 3, false);
        assert_eq!((n, over, apply), (4, true, false));
        assert!(memory_size_text("abcd", 3, None).contains("Over limit"));
        assert!(memory_size_text("ab", 5, Some("abcd")).starts_with("Preview · 4 → 2 / 5"));
        assert!(bot_sync_input_disabled(true, false));
        assert_eq!(
            scheduler_lock_reason(Some("running"), false, false, false),
            "Only pinned conversations can schedule tasks in a workflow."
        );
        assert_eq!(scheduler_lock_reason(Some("running"), true, false, false), "");
        assert_eq!(
            scheduler_lock_reason(Some("running"), true, true, true),
            "Scheduling is unavailable while sending is disabled."
        );
        assert_eq!(
            scheduler_lock_reason(None, false, true, false),
            "Sending disabled. Allow sending before re-enabling scheduled tasks."
        );
        assert_eq!(scheduler_lock_reason(None, false, false, false), "");
        assert_eq!(bot_schedule_label(None), "Not set");
        assert_eq!(bot_title_refresh("old", Some("new")), "new");
        assert_eq!(bot_save_payload("duty", "x")["action"], "duty");
        assert_eq!(bot_enabled_payload(true)["enabled"], true);
    }
}
