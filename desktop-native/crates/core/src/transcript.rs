//! Conversation model: folds history entries and live SSE events into turns, tool calls and queued input.
//! Mirrors the event handling of `web/app.js` without any DOM or rendering concerns.

use crate::model::{QueuedMessage, SessionState, event_kind};
use serde::{Deserialize, Serialize};
use serde_json::Value;

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct ToolCall {
    pub name: String,
    #[serde(default)]
    pub args: Value,
    #[serde(default)]
    pub output: String,
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub status: String,
    #[serde(default)]
    pub running: bool,
    /// Key of a lazily stored output (`_file` in history); read via `GET .../tool-output?key=`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub file: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub enum Content {
    Text(String),
    Thought(String),
    Tool(ToolCall),
    Shell {
        command: String,
        output: String,
        rc: Option<i64>,
        shared: bool,
    },
    Note(String),
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct UserMessage {
    pub n: Option<u64>,
    pub text: String,
    pub images: u64,
    pub pictures: Vec<String>,
    pub queued: bool,
    pub command: Value,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct TurnEnd {
    pub status: String,
    pub summary: String,
    pub turn: Option<u64>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct Turn {
    pub n: Option<u64>,
    pub user: Option<UserMessage>,
    /// Steered messages delivered inside this turn, in arrival order.
    pub followups: Vec<UserMessage>,
    pub items: Vec<Content>,
    pub end: Option<TurnEnd>,
}

impl Turn {
    pub fn text(&self) -> String {
        let mut out = String::new();
        for item in &self.items {
            if let Content::Text(text) = item {
                out.push_str(text);
            }
        }
        out
    }

    pub fn finished(&self) -> bool {
        self.end.is_some()
    }

    pub fn running_tools(&self) -> usize {
        self.items
            .iter()
            .filter(|item| matches!(item, Content::Tool(tool) if tool.running))
            .count()
    }
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct Transcript {
    pub turns: Vec<Turn>,
    pub busy: bool,
    pub stopping: bool,
    pub title: String,
    pub queued: Vec<QueuedMessage>,
    pub retry: Option<Value>,
    pub transport_notice: Option<Value>,
    pub problem: Option<String>,
    pub state: Option<SessionState>,
    pub last_seq: Option<u64>,
    pub last_event: Option<String>,
    /// The session was deleted in another window (`deleted` event).
    pub deleted: bool,
    /// Latest `shared` note text shown to the model.
    pub shared: Option<String>,
    /// Context edits (`context_edit`) applied to the conversation in order.
    pub context_edits: Vec<Value>,
    /// Files changed payload from `changes` events (for the changed-files chip).
    pub changes: Option<Value>,
    /// Latest `workflow_changed` payload (tasks changed in a project).
    pub workflow_changed: Option<Value>,
    /// Latest `workflow_queue` payload (queue state changed).
    pub workflow_queue: Option<Value>,
    /// Latest receipt from a remote pull/push action (`remote_result`).
    pub remote_result: Option<Value>,
}

impl Transcript {
    pub fn new() -> Self {
        Self::default()
    }

    /// Build a transcript from a history page or replay (entries carry `type`, not `kind`).
    pub fn from_history(events: &[Value]) -> Self {
        let mut transcript = Self::new();
        for event in events {
            transcript.apply(event);
        }
        transcript.busy = false;
        transcript
    }

    /// Rebuild from a complete history slice (e.g. after older pages were prepended).
    pub fn rebuild(&mut self, events: &[Value]) {
        let title = std::mem::take(&mut self.title);
        let queued = std::mem::take(&mut self.queued);
        let state = self.state.clone();
        *self = Self::from_history(events);
        self.title = title;
        self.queued = queued;
        self.state = state;
    }

    pub fn active_turn(&self) -> Option<&Turn> {
        self.turns.last().filter(|turn| turn.end.is_none())
    }

    pub fn active_turn_mut(&mut self) -> &mut Turn {
        if self
            .turns
            .last()
            .map(|turn| turn.end.is_some())
            .unwrap_or(true)
        {
            self.turns.push(Turn::default());
        }
        self.turns.last_mut().unwrap()
    }

    fn refresh_state(&mut self, event: &Value) {
        if let Some(state) = event.get("state") {
            if let Ok(parsed) = serde_json::from_value::<SessionState>(state.clone()) {
                self.busy = parsed.at_work();
                self.stopping = parsed.stopping;
                self.title = parsed.title.clone();
                self.queued = parsed.queued_messages.clone();
                self.retry = parsed.retry.clone();
                self.transport_notice = parsed.transport_notice.clone();
                self.state = Some(parsed);
            }
        }
    }

    /// Apply one history entry or live event.
    pub fn apply(&mut self, event: &Value) {
        let kind = event_kind(event);
        if let Some(seq) = event.get("seq").and_then(Value::as_u64) {
            self.last_seq = Some(seq);
        }
        self.last_event = Some(kind.to_string());
        match kind {
            "user" => {
                let message = user_from(event);
                if message.queued {
                    if let Some(turn) = self.turns.last_mut().filter(|turn| turn.end.is_none()) {
                        turn.followups.push(message);
                    } else {
                        let mut turn = Turn::default();
                        turn.user = Some(message);
                        self.turns.push(turn);
                    }
                } else {
                    if let Some(turn) = self.turns.last_mut() {
                        if turn.end.is_none() && turn.user.is_none() && turn.items.is_empty() {
                            turn.user = Some(message);
                            turn.n = turn.user.as_ref().and_then(|user| user.n);
                            return;
                        }
                    }
                    let mut turn = Turn {
                        n: message.n,
                        user: Some(message),
                        ..Turn::default()
                    };
                    turn.n = turn.user.as_ref().and_then(|user| user.n);
                    self.turns.push(turn);
                }
            }
            "assistant" | "text" => {
                let delta = event
                    .get("text")
                    .and_then(Value::as_str)
                    .or_else(|| event.get("delta").and_then(Value::as_str))
                    .unwrap_or("");
                if delta.is_empty() {
                    return;
                }
                let turn = self.active_turn_mut();
                match turn.items.last_mut() {
                    Some(Content::Text(existing)) => existing.push_str(delta),
                    _ => turn.items.push(Content::Text(delta.to_string())),
                }
                if kind == "text" {
                    self.busy = true;
                }
            }
            "thought" | "reasoning" => {
                let delta = event
                    .get("text")
                    .and_then(Value::as_str)
                    .or_else(|| event.get("delta").and_then(Value::as_str))
                    .unwrap_or("");
                if delta.is_empty() {
                    return;
                }
                let turn = self.active_turn_mut();
                match turn.items.last_mut() {
                    Some(Content::Thought(existing)) => existing.push_str(delta),
                    _ => turn.items.push(Content::Thought(delta.to_string())),
                }
                if kind == "reasoning" {
                    self.busy = true;
                }
            }
            "tool_start" => {
                let turn = self.active_turn_mut();
                turn.items.push(Content::Tool(ToolCall {
                    name: event
                        .get("name")
                        .and_then(Value::as_str)
                        .unwrap_or("")
                        .to_string(),
                    args: event.get("args").cloned().unwrap_or(Value::Null),
                    running: true,
                    ok: true,
                    ..ToolCall::default()
                }));
                self.busy = true;
            }
            "tool_output" => {
                let delta = event.get("delta").and_then(Value::as_str).unwrap_or("");
                for item in self.active_turn_mut().items.iter_mut().rev() {
                    if let Content::Tool(tool) = item {
                        if tool.running {
                            tool.output.push_str(delta);
                            break;
                        }
                    }
                }
            }
            "tool_end" => {
                let name = event.get("name").and_then(Value::as_str).unwrap_or("");
                for item in self.active_turn_mut().items.iter_mut().rev() {
                    if let Content::Tool(tool) = item {
                        if tool.running && (name.is_empty() || tool.name == name) {
                            tool.output = event
                                .get("output")
                                .and_then(Value::as_str)
                                .map(str::to_string)
                                .unwrap_or_else(|| std::mem::take(&mut tool.output));
                            tool.ok = event.get("ok").and_then(Value::as_bool).unwrap_or(true);
                            tool.status = event
                                .get("status")
                                .and_then(Value::as_str)
                                .unwrap_or("")
                                .to_string();
                            tool.running = false;
                            break;
                        }
                    }
                }
            }
            "tool" => {
                // History entries: {type:"tool", name, args, done, ok, status, output}
                let call = ToolCall {
                    name: event
                        .get("name")
                        .and_then(Value::as_str)
                        .unwrap_or("")
                        .to_string(),
                    args: event.get("args").cloned().unwrap_or(Value::Null),
                    output: event
                        .get("output")
                        .and_then(Value::as_str)
                        .unwrap_or("")
                        .to_string(),
                    ok: event.get("ok").and_then(Value::as_bool).unwrap_or(true),
                    status: event
                        .get("status")
                        .and_then(Value::as_str)
                        .unwrap_or("")
                        .to_string(),
                    running: !event.get("done").and_then(Value::as_bool).unwrap_or(false),
                    file: event
                        .get("_file")
                        .and_then(Value::as_str)
                        .map(str::to_string),
                };
                self.active_turn_mut().items.push(Content::Tool(call));
            }
            "shell_start" => {
                let command = event
                    .get("command")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_string();
                self.active_turn_mut().items.push(Content::Shell {
                    command,
                    output: String::new(),
                    rc: None,
                    shared: true,
                });
            }
            "shell" => {
                let command = event
                    .get("command")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_string();
                let output = event
                    .get("output")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_string();
                let rc = event.get("rc").and_then(Value::as_i64);
                let shared = event.get("shared").and_then(Value::as_bool).unwrap_or(true);
                let turn = self.active_turn_mut();
                if let Some(Content::Shell {
                    command: existing,
                    output: existing_output,
                    rc: existing_rc,
                    ..
                }) = turn
                    .items
                    .iter_mut()
                    .rev()
                    .find(|item| matches!(item, Content::Shell { rc: None, .. }))
                {
                    if existing.is_empty() {
                        *existing = command;
                    }
                    *existing_output = output;
                    *existing_rc = rc;
                } else {
                    turn.items.push(Content::Shell {
                        command,
                        output,
                        rc,
                        shared,
                    });
                }
            }
            "finish" => {
                let summary = event
                    .get("summary")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_string();
                self.active_turn_mut()
                    .items
                    .push(Content::Note(format!("finish: {summary}")));
            }
            "compaction" | "compaction_failed" => {
                let note = event
                    .get("note")
                    .and_then(Value::as_str)
                    .unwrap_or(kind)
                    .to_string();
                self.active_turn_mut().items.push(Content::Note(note));
            }
            "refusal" => {
                let note = event
                    .get("note")
                    .or_else(|| event.get("details"))
                    .and_then(Value::as_str)
                    .unwrap_or(kind)
                    .to_string();
                self.active_turn_mut().items.push(Content::Note(note));
            }
            "turn_end" => {
                let status = event
                    .get("status")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_string();
                let summary = event
                    .get("summary")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_string();
                let turn_number = event.get("turn").and_then(Value::as_u64);
                let turn = self.active_turn_mut();
                turn.end = Some(TurnEnd {
                    status,
                    summary,
                    turn: turn_number,
                });
                self.busy = false;
                self.stopping = false;
                self.retry = None;
            }
            "retry" => {
                self.retry = Some(event.clone());
                self.busy = true;
                // A retried call streams the whole reply again.
                if let Some(turn) = self.turns.last_mut() {
                    while matches!(
                        turn.items.last(),
                        Some(Content::Text(_)) | Some(Content::Thought(_))
                    ) {
                        turn.items.pop();
                    }
                }
            }
            "retry_end" => self.retry = None,
            "model_call" => self.busy = true,
            "stopping" => self.stopping = true,
            "queue_changed" => self.refresh_state(event),
            "unqueued" => {
                if let Some(state) = event.get("state") {
                    self.refresh_state(event);
                    let _ = state;
                }
                let id = event.get("queue_id").and_then(Value::as_str).unwrap_or("");
                let text = event.get("text").and_then(Value::as_str).unwrap_or("");
                if !id.is_empty() {
                    self.queued.retain(|entry| entry.id != id);
                } else if !text.is_empty() {
                    if let Some(index) = self.queued.iter().rposition(|entry| entry.text == text) {
                        self.queued.remove(index);
                    }
                }
            }
            "hello" => {
                if let Some(state) = event.get("state") {
                    self.refresh_state(&serde_json::json!({"state": state}));
                }
                if event.get("snapshot").is_some() {
                    // The server sends a replacement snapshot when events were missed.
                    if let Some(history) = event
                        .get("snapshot")
                        .and_then(|s| s.get("history"))
                        .and_then(Value::as_array)
                    {
                        let state = self.state.clone();
                        let last_seq = self.last_seq;
                        *self = Self::from_history(history);
                        self.last_seq = last_seq;
                        self.state = state;
                        self.busy = self.state.as_ref().map(|s| s.at_work()).unwrap_or(false);
                        self.title = self
                            .state
                            .as_ref()
                            .map(|s| s.title.clone())
                            .unwrap_or_default();
                        self.queued = self
                            .state
                            .as_ref()
                            .map(|s| s.queued_messages.clone())
                            .unwrap_or_default();
                    }
                } else if let Some(state) = &self.state {
                    self.busy = state.at_work();
                    self.stopping = state.stopping;
                }
            }
            "idle" => {
                self.busy = false;
                self.stopping = false;
                if let Some(problem) = event.get("problem").and_then(Value::as_str) {
                    self.problem = Some(problem.to_string());
                }
                if event.get("state").is_some() {
                    self.refresh_state(event);
                }
            }
            "external" => {
                // Another interface changed the session: synchronise with the page it sent.
                if let Some(history) = event.get("history").and_then(Value::as_array) {
                    let state = event.get("state").cloned();
                    *self = Self::from_history(history);
                    if let Some(state) = state {
                        self.refresh_state(&serde_json::json!({"state": state}));
                    }
                }
            }
            "title" => {
                if let Some(title) = event.get("title").and_then(Value::as_str) {
                    self.title = title.to_string();
                }
            }
            "flags" | "input_mode" | "questions_changed" | "worktree" | "config_changed" => {
                if event.get("state").is_some() || kind == "worktree" {
                    self.refresh_state(event);
                }
            }
            "stored_images" => {
                // Attach stored picture names to the matching user message.
                if let (Some(n), Some(pictures)) = (
                    event.get("n").and_then(Value::as_u64),
                    event.get("pictures").and_then(Value::as_array),
                ) {
                    let names: Vec<String> = pictures
                        .iter()
                        .filter_map(|p| p.as_str().map(str::to_string))
                        .collect();
                    for turn in &mut self.turns {
                        if let Some(user) = &mut turn.user {
                            if user.n == Some(n) {
                                user.pictures = names.clone();
                            }
                        }
                    }
                }
            }
            "deleted" => {
                self.deleted = true;
                self.busy = false;
                self.stopping = false;
            }
            "shared" => {
                let text = event.get("text").and_then(Value::as_str).unwrap_or("");
                let line = text.lines().nth(1).or_else(|| text.lines().next()).unwrap_or("");
                self.shared = Some(line.to_string());
                self.active_turn_mut()
                    .items
                    .push(Content::Note(format!("Shared with the model: {line}")));
            }
            "turn_resume" => {
                if self.state.as_ref().map(|s| !s.busy).unwrap_or(true) {
                    self.busy = true;
                    self.stopping = false;
                }
            }
            "compaction_start" => {
                self.active_turn_mut()
                    .items
                    .push(Content::Note("Compacting context…".into()));
            }
            "context_edit" => {
                self.context_edits.push(event.clone());
                let note = event.get("note").and_then(Value::as_str).unwrap_or("");
                let viewed = event.get("viewed").and_then(Value::as_bool).unwrap_or(false);
                let you = event.get("you").and_then(Value::as_bool).unwrap_or(false);
                let line = if viewed {
                    format!("The model looked at {note}")
                } else if you {
                    format!("You edited the context: {note}")
                } else {
                    format!("The model edited its context: {note}")
                };
                self.active_turn_mut().items.push(Content::Note(line));
                if event.get("state").is_some() {
                    self.refresh_state(event);
                }
            }
            "changes" => {
                self.changes = Some(event.clone());
                let count = event
                    .get("files")
                    .and_then(Value::as_array)
                    .map(Vec::len)
                    .or_else(|| event.get("count").and_then(Value::as_u64).map(|n| n as usize))
                    .unwrap_or(0);
                self.active_turn_mut()
                    .items
                    .push(Content::Note(format!("Changes: {count} files")));
            }
            "interrupt" => {
                self.active_turn_mut()
                    .items
                    .push(Content::Note("Stopped".into()));
            }
            "transport_fallback" => {
                self.retry = None;
                self.transport_notice = Some(event.clone());
                self.busy = true;
            }
            "workflow" => {
                let stage = event.get("stage").and_then(Value::as_str);
                let locked = event.get("locked").and_then(Value::as_bool).unwrap_or(false);
                if let Some(state) = &mut self.state {
                    state.workflow_stage = stage.map(str::to_string);
                    state.workflow_locked = locked;
                }
            }
            "workflow_changed" => {
                self.workflow_changed = Some(event.clone());
            }
            "workflow_queue" => {
                if let Some(locked) = event.get("locked").and_then(Value::as_bool) {
                    if let Some(state) = &mut self.state {
                        if state.workflow_stage.as_deref() == Some("queued") {
                            state.workflow_locked = locked;
                        }
                    }
                }
                self.workflow_queue = Some(event.clone());
            }
            "merge_success" => {
                let note = event
                    .get("merge")
                    .and_then(|merge| merge.get("note"))
                    .and_then(Value::as_str)
                    .unwrap_or("Merged");
                self.active_turn_mut()
                    .items
                    .push(Content::Note(note.to_string()));
            }
            "remote_result" => {
                self.remote_result = Some(event.clone());
                let note = event
                    .get("transfer")
                    .map(crate::merge::remote_result_note)
                    .unwrap_or_else(|| "Remote result".into());
                self.active_turn_mut().items.push(Content::Note(note));
            }
            _ => {}
        }
    }

    pub fn queued_ids(&self) -> Vec<String> {
        self.queued.iter().map(|entry| entry.id.clone()).collect()
    }
}

fn user_from(event: &Value) -> UserMessage {
    UserMessage {
        n: event.get("n").and_then(Value::as_u64),
        text: event
            .get("text")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_string(),
        images: event.get("images").and_then(Value::as_u64).unwrap_or(0),
        pictures: event
            .get("pictures")
            .and_then(Value::as_array)
            .map(|items| {
                items
                    .iter()
                    .filter_map(|v| v.as_str().map(str::to_string))
                    .collect()
            })
            .unwrap_or_default(),
        queued: event
            .get("queued")
            .and_then(Value::as_bool)
            .unwrap_or(false),
        command: event.get("command").cloned().unwrap_or(Value::Null),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn folds_history_into_turns_and_tools() {
        let history = vec![
            json!({"type": "user", "text": "hello", "n": 0, "images": 0, "queued": false}),
            json!({"type": "thought", "text": "thinking"}),
            json!({"type": "tool", "name": "bash", "args": {"command": "ls"}, "done": true, "ok": true, "status": "ok"}),
            json!({"type": "assistant", "text": "done"}),
            json!({"type": "turn_end", "status": "completed", "summary": ""}),
            json!({"type": "user", "text": "next", "n": 1, "queued": false}),
            json!({"type": "assistant", "text": "answer"}),
        ];
        let transcript = Transcript::from_history(&history);
        assert_eq!(transcript.turns.len(), 2);
        assert_eq!(transcript.turns[0].n, Some(0));
        assert_eq!(transcript.turns[0].text(), "done");
        assert_eq!(transcript.turns[0].items.len(), 3);
        assert!(
            matches!(&transcript.turns[0].items[1], Content::Tool(tool) if tool.name == "bash" && tool.ok)
        );
        let lazy = Transcript::from_history(&[json!({
            "type": "tool", "name": "bash", "args": {"command": "ls"}, "done": true, "_file": "abc123"
        })]);
        assert!(matches!(
            &lazy.turns[0].items[0],
            Content::Tool(tool) if tool.file.as_deref() == Some("abc123")
        ));
        assert!(transcript.turns[0].finished());
        assert_eq!(transcript.turns[1].text(), "answer");
        assert!(transcript.active_turn().is_some());
    }

    #[test]
    fn streams_deltas_and_tracks_tools_queue_and_retries() {
        let mut transcript = Transcript::new();
        transcript.apply(&json!({"type": "hello", "state": {"id": "s", "busy": false}}));
        transcript.apply(&json!({"type": "user", "text": "do it", "n": 0}));
        transcript.apply(&json!({"type": "text", "delta": "Hel"}));
        transcript.apply(&json!({"type": "text", "delta": "lo"}));
        assert_eq!(transcript.turns[0].text(), "Hello");
        assert!(transcript.busy);
        transcript
            .apply(&json!({"type": "tool_start", "name": "bash", "args": {"command": "pwd"}}));
        transcript.apply(&json!({"type": "tool_output", "delta": "/tmp"}));
        transcript.apply(&json!({"type": "tool_end", "name": "bash", "output": "/tmp\n", "ok": true, "status": "ok"}));
        assert!(
            matches!(&transcript.turns[0].items[1], Content::Tool(tool) if tool.output == "/tmp\n" && !tool.running)
        );
        transcript.apply(&json!({"type": "text", "delta": "second"}));
        assert_eq!(transcript.turns[0].text(), "Hellosecond");

        transcript.apply(&json!({"type": "user", "text": "steer", "queued": true}));
        assert_eq!(transcript.turns[0].followups.len(), 1);

        transcript.apply(&json!({"type": "queue_changed", "state": {
            "id": "s", "busy": true, "queued": ["later"], "queued_messages": [{"id": "q1", "text": "later", "mode": "queue"}]
        }}));
        assert_eq!(transcript.queued_ids(), vec!["q1"]);
        transcript.apply(&json!({"type": "unqueued", "queue_id": "q1", "text": "later"}));
        assert!(transcript.queued.is_empty());

        transcript.apply(&json!({"type": "retry", "attempt": 1}));
        assert!(transcript.retry.is_some());
        // Only the streaming reply of the failed call is cleared; completed blocks stay.
        assert_eq!(transcript.turns[0].text(), "Hello");
        transcript.apply(&json!({"type": "retry_end"}));
        assert!(transcript.retry.is_none());

        transcript.apply(&json!({"type": "turn_end", "status": "completed", "summary": ""}));
        assert!(!transcript.busy);
        assert!(transcript.turns[0].finished());
    }

    #[test]
    fn hello_snapshot_replaces_local_transcript() {
        let mut transcript =
            Transcript::from_history(&[json!({"type": "user", "text": "stale", "n": 0})]);
        transcript.apply(&json!({
            "type": "hello", "resumed": true, "seq": 12,
            "state": {"id": "s", "busy": true, "title": "T"},
            "snapshot": {"history": [{"type": "user", "text": "fresh", "n": 0}, {"type": "assistant", "text": "ok"}]}
        }));
        assert_eq!(transcript.turns.len(), 1);
        assert_eq!(transcript.turns[0].user.as_ref().unwrap().text, "fresh");
        assert!(transcript.busy);
        assert_eq!(transcript.last_seq, Some(12));
    }
}
