//! Application state for the desktop logic layer: owns the overview, the open session transcript,
//! history window, drafts, sidebar/tree models and workbench summaries, and drives the API client.

use crate::api::{ApiError, EventMessage, EventStream, Service};
use crate::drafts::{Draft, DraftStore};
use crate::history::{HistoryWindow, ReadingBookmarks, ReadingPosition};
use crate::model::{Overview, SessionPage, SessionState, event_kind};
use crate::models::{self, ModelPickerState, NextSelection};
use crate::sidebar::SidebarModel;
use crate::transcript::Transcript;
use crate::tree::TreeState;
use crate::workbench::WorkbenchState;
use serde_json::{Value, json};
use std::fmt;
use std::time::Duration;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum InputMode {
    Normal,
    ReadOnly,
    InputLocked,
}

#[derive(Debug)]
pub enum LogicError {
    Api(ApiError),
    Message(String),
}

impl fmt::Display for LogicError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            LogicError::Api(error) => error.fmt(f),
            LogicError::Message(message) => write!(f, "{message}"),
        }
    }
}

impl std::error::Error for LogicError {}

impl From<ApiError> for LogicError {
    fn from(error: ApiError) -> Self {
        LogicError::Api(error)
    }
}

pub type LogicResult<T> = std::result::Result<T, LogicError>;

/// The kind of destructive/state-changing action a remote session may receive.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MessageMode {
    Steer,
    Queue,
}

impl MessageMode {
    pub fn as_str(self) -> &'static str {
        match self {
            MessageMode::Steer => "steer",
            MessageMode::Queue => "queue",
        }
    }

    pub fn parse(value: &str) -> Option<Self> {
        match value {
            "steer" => Some(MessageMode::Steer),
            "queue" => Some(MessageMode::Queue),
            _ => None,
        }
    }
}

#[derive(Default)]
pub struct AppState {
    pub overview: Option<Overview>,
    pub selected: Option<String>,
    pub state: Option<SessionState>,
    pub history: HistoryWindow,
    pub transcript: Transcript,
    pub drafts: DraftStore,
    pub sidebar: SidebarModel,
    pub tree: TreeState,
    pub picker: ModelPickerState,
    pub workbench: WorkbenchState,
    pub next: NextSelection,
    pub input_mode: InputMode,
    pub reading: ReadingBookmarks,
    pub error: Option<String>,
    pub loading: bool,
    pub stream: Option<EventStream>,
    pub stream_open: bool,
    /// Items returned to the input after stopping or a failed turn, and after unqueue.
    pub returned_inputs: Vec<String>,
}

impl Default for InputMode {
    fn default() -> Self {
        InputMode::Normal
    }
}

impl AppState {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn refresh_overview(&mut self, service: &Service) -> LogicResult<()> {
        let overview = service.overview()?;
        self.next.model = overview.model.clone();
        self.next.reasoning_effort = overview.reasoning_effort.clone();
        self.next.connection = overview.connection.clone();
        if self.picker.model.is_none() {
            self.picker.model = overview.model.clone();
            self.picker.effort = overview.reasoning_effort.clone();
        }
        if let Some(connection) = &overview.connection {
            self.picker.connection = connection.clone();
        }
        self.overview = Some(overview);
        self.error = None;
        Ok(())
    }

    pub fn selected_row(&self) -> Option<crate::model::SessionRow> {
        let id = self.selected.as_deref()?;
        self.overview.as_ref()?.find_session(id)
    }

    /// Open a session the way `session-open.js` does: fetch `page=recent`, then swap the view in one step.
    /// On failure the previous selection and transcript stay intact.
    pub fn open_session(&mut self, service: &Service, id: &str, now: u64) -> LogicResult<()> {
        if !crate::api::identifier(id) {
            return Err(LogicError::Message("Invalid session ID.".into()));
        }
        self.loading = true;
        let page = service.session(id, true);
        self.loading = false;
        let page = match page {
            Ok(page) => page,
            Err(error) => {
                self.error = Some(error.to_string());
                return Err(error.into());
            }
        };
        if page.unloaded {
            return Err(LogicError::Message("This project is unloaded.".into()));
        }
        self.apply_page(id, page, now);
        Ok(())
    }

    /// Apply an already fetched session page.
    pub fn apply_page(&mut self, id: &str, page: SessionPage, now: u64) {
        self.selected = Some(id.to_string());
        self.state = page.state.clone();
        self.input_mode = page
            .state
            .as_ref()
            .map(SessionState::input_mode)
            .unwrap_or_default();
        self.history = HistoryWindow::default();
        self.history.load_recent(page.clone());
        self.transcript = Transcript::from_history(&self.history.events);
        if let Some(state) = &page.state {
            self.transcript.title = state.title.clone();
            self.transcript.busy = state.busy;
            self.transcript.queued = state.queued_messages.clone();
            self.transcript.state = Some(state.clone());
            if let Some(model) = &state.model {
                self.picker.model = Some(model.clone());
            }
            if let Some(effort) = &state.reasoning_effort {
                self.picker.effort = Some(effort.clone());
            }
            if let Some(connection) = &state.connection {
                self.picker.connection = connection.clone();
            }
        }
        self.sidebar.mark_seen(id, now);
        self.drafts.seen = self.sidebar.seen.clone();
        let rows: Vec<_> = self
            .overview
            .as_ref()
            .map(Overview::all_sessions)
            .unwrap_or_default();
        self.tree.reveal(id, &rows);
        // The server may include reading bookmarks on the recent page.
        if let Some(bookmark) = page.extra.get("bookmark") {
            if let Ok(anchor) = serde_json::from_value::<Value>(bookmark.clone()) {
                self.reading.remember(ReadingPosition {
                    session: id.to_string(),
                    anchor,
                    offset: page
                        .extra
                        .get("scroll_offset")
                        .and_then(Value::as_f64)
                        .unwrap_or(0.0),
                    updated: now,
                });
            }
        }
        self.error = None;
    }

    /// Fetch the next older history page and prepend it. Returns whether anything was loaded.
    pub fn load_older(&mut self, service: &Service) -> LogicResult<bool> {
        let Some(id) = self.selected.clone() else {
            return Err(LogicError::Message("No conversation is open.".into()));
        };
        let Some(cursor) = self.history.before.clone() else {
            return Ok(false);
        };
        if !self.history.has_older {
            return Ok(false);
        }
        let older = service.history_before(&id, &cursor)?;
        self.history.merge_older(older);
        self.transcript.rebuild(&self.history.events);
        if let Some(state) = &self.state {
            self.transcript.busy = state.busy || self.transcript.busy;
            self.transcript.title = state.title.clone();
            self.transcript.state = Some(state.clone());
            self.transcript.queued = state.queued_messages.clone();
        }
        Ok(true)
    }

    /// Apply one live SSE event (or a replayed event) to the state and transcript.
    pub fn apply_event(&mut self, event: Value) {
        let kind = event_kind(&event).to_string();
        match kind.as_str() {
            "hello" => {
                if let Some(snapshot) = event.get("snapshot") {
                    if let Some(history) = snapshot.get("history").and_then(Value::as_array) {
                        let history: Vec<Value> = history.clone();
                        self.history.events = history;
                        self.transcript.rebuild(&self.history.events);
                    }
                }
                self.transcript.apply(&event);
                if let Some(state) = event.get("state") {
                    self.apply_state_json(state);
                }
            }
            "external" => {
                if let Some(history) = event.get("history").and_then(Value::as_array) {
                    self.history.events = history.clone();
                    self.transcript.rebuild(&self.history.events);
                }
                if let Some(page) = event.get("before") {
                    self.history.before = page.as_str().map(str::to_string);
                    self.history.has_older = self.history.before.is_some();
                }
                if let Some(state) = event.get("state") {
                    self.apply_state_json(state);
                }
                self.transcript.apply(&event);
            }
            "idle" | "flags" | "queue_changed" | "unqueued" | "input_mode"
            | "questions_changed" | "worktree" | "config_changed" => {
                self.transcript.apply(&event);
                if let Some(state) = event.get("state") {
                    self.apply_state_json(state);
                }
                if kind == "idle" {
                    if let Some(problem) = event.get("problem").and_then(Value::as_str) {
                        self.error = Some(problem.to_string());
                    }
                }
            }
            "returned" => {
                if let Some(texts) = event.get("texts").and_then(Value::as_array) {
                    for text in texts {
                        if let Some(text) = text.as_str() {
                            self.returned_inputs.push(text.to_string());
                        }
                    }
                }
                self.transcript.apply(&event);
            }
            "turn_end" => {
                if event.get("status").and_then(Value::as_str) == Some("error") {
                    if let Some(give_back) = event.get("give_back").and_then(Value::as_array) {
                        for text in give_back {
                            if let Some(text) = text.as_str() {
                                self.returned_inputs.push(text.to_string());
                            }
                        }
                    }
                }
                self.transcript.apply(&event);
                if let Some(state) = &mut self.state {
                    state.busy = false;
                    state.stopping = false;
                }
            }
            "user" | "text" | "reasoning" | "thought" | "assistant" | "tool" | "tool_start"
            | "tool_output" | "tool_end" | "finish" | "retry" | "retry_end" | "model_call"
            | "stopping" | "shell_start" | "shell" | "compaction" | "compaction_failed"
            | "tool_pair_warning" | "refusal" | "title" | "stored_images" | "block_end"
            | "merge_success" | "dispatch_changed" | "suggestion" | "transcript_edit" => {
                if let Some(state) = event.get("state") {
                    self.apply_state_json(state);
                }
                if kind == "title" {
                    if let (Some(state), Some(title)) =
                        (&mut self.state, event.get("title").and_then(Value::as_str))
                    {
                        state.title = title.to_string();
                    }
                }
                if kind == "stopping" {
                    if let Some(state) = &mut self.state {
                        state.stopping = true;
                    }
                }
                self.transcript.apply(&event);
            }
            _ => self.transcript.apply(&event),
        }
    }

    fn apply_state_json(&mut self, state: &Value) {
        if let Ok(parsed) = serde_json::from_value::<SessionState>(state.clone()) {
            self.input_mode = parsed.input_mode();
            if let Some(model) = &parsed.model {
                self.picker.model = Some(model.clone());
            }
            if let Some(effort) = &parsed.reasoning_effort {
                self.picker.effort = Some(effort.clone());
            }
            if let Some(connection) = &parsed.connection {
                self.picker.connection = connection.clone();
            }
            self.state = Some(parsed.clone());
            self.transcript.state = Some(parsed.clone());
            self.transcript.busy = parsed.busy;
            self.transcript.stopping = parsed.stopping;
            self.transcript.title = parsed.title.clone();
            self.transcript.queued = parsed.queued_messages.clone();
        }
    }

    /// Start listening to the selected session's event stream.
    pub fn connect_stream(&mut self, service: &Service, after: Option<u64>) -> LogicResult<()> {
        let Some(id) = self.selected.clone() else {
            return Err(LogicError::Message("No conversation is open.".into()));
        };
        let stream = service.subscribe_events(&id, after)?;
        self.stream = Some(stream);
        self.stream_open = false;
        Ok(())
    }

    /// Consume at most one stream message and apply it. Returns whether a message arrived.
    pub fn poll_stream(&mut self, timeout: Duration) -> bool {
        let Some(stream) = &self.stream else {
            return false;
        };
        match stream.next(timeout) {
            Some(message) => {
                match message {
                    EventMessage::Open => self.stream_open = true,
                    EventMessage::Event(event) => self.apply_event(event),
                    EventMessage::Error(message) => self.error = Some(message),
                    EventMessage::Closed => {
                        self.stream_open = false;
                        self.stream = None;
                    }
                }
                true
            }
            None => false,
        }
    }

    pub fn disconnect_stream(&mut self) {
        if let Some(stream) = self.stream.take() {
            stream.stop();
        }
        self.stream_open = false;
    }

    // ---- composer / drafts ----

    pub fn draft(&self, key: &str) -> Option<&Draft> {
        self.drafts.draft(key)
    }

    /// Validate and send the draft text. On success the draft is consumed. The server's SSE
    /// stream delivers the `user` event that adds the message to the transcript.
    pub fn send_text(
        &mut self,
        service: &Service,
        key: &str,
        text: &str,
        mode: MessageMode,
    ) -> LogicResult<Value> {
        let Some(id) = self.selected.clone() else {
            return Err(LogicError::Message(
                "Open or create a conversation first.".into(),
            ));
        };
        if self.input_mode != InputMode::Normal {
            return Err(LogicError::Message(
                "The input is locked or read-only.".into(),
            ));
        }
        let trimmed = text.trim();
        if trimmed.is_empty() {
            return Err(LogicError::Message("The message is empty.".into()));
        }
        let reply = service.send_message(&id, trimmed, mode.as_str())?;
        // Only clear the draft if it still holds what was sent.
        if let Some(draft) = self.drafts.draft(key) {
            if draft.text.trim() == trimmed {
                self.drafts.take(key);
            }
        }
        if let Some(state) = &mut self.state {
            state.busy = true;
        }
        self.error = None;
        Ok(reply)
    }

    pub fn unqueue(&mut self, service: &Service, text: &str, queue_id: &str) -> LogicResult<Value> {
        let Some(id) = self.selected.clone() else {
            return Err(LogicError::Message("No conversation is open.".into()));
        };
        let reply = service.unqueue(&id, text, queue_id)?;
        self.transcript.queued.retain(|entry| {
            !(entry.id == queue_id && !queue_id.is_empty())
                && !(queue_id.is_empty() && entry.text == text)
        });
        if let Some(state) = reply.get("state") {
            self.apply_state_json(state);
        }
        Ok(reply)
    }

    pub fn interrupt(&mut self, service: &Service) -> LogicResult<Value> {
        let Some(id) = self.selected.clone() else {
            return Err(LogicError::Message("No conversation is open.".into()));
        };
        let reply = service.interrupt(&id)?;
        if let Some(state) = &mut self.state {
            state.stopping = true;
        }
        self.transcript.stopping = true;
        Ok(reply)
    }

    pub fn set_config(&mut self, service: &Service, key: &str, value: Value) -> LogicResult<Value> {
        let Some(id) = self.selected.clone() else {
            return Err(LogicError::Message("No conversation is open.".into()));
        };
        models::config_payload(key, value.clone()).map_err(LogicError::Message)?;
        if matches!(key, "read_only" | "input_locked") {
            if self
                .state
                .as_ref()
                .and_then(|s| s.waterfall_stage.as_ref())
                .is_some()
            {
                return Err(LogicError::Message(
                    "The flow controls the input mode.".into(),
                ));
            }
        }
        let reply = service.set_config(&id, key, value)?;
        if let Some(state) = reply.get("state") {
            self.apply_state_json(state);
        }
        Ok(reply)
    }

    pub fn set_flag(
        &mut self,
        service: &Service,
        id: &str,
        name: &str,
        on: bool,
    ) -> LogicResult<Value> {
        if !matches!(name, "pinned" | "archived") {
            return Err(LogicError::Message(
                "A session is pinned or archived.".into(),
            ));
        }
        let reply = service.set_flag(id, name, on)?;
        if self.selected.as_deref() == Some(id) {
            if let Some(state) = reply.get("state") {
                self.apply_state_json(state);
            }
        }
        Ok(reply)
    }

    pub fn create_session(
        &mut self,
        service: &Service,
        project: Option<&str>,
        title: Option<&str>,
        now: u64,
    ) -> LogicResult<String> {
        let body = crate::workbench::create_session_payload(project, None, title);
        let id = service.create_session(body)?;
        self.open_session(service, &id, now)?;
        Ok(id)
    }

    pub fn search(
        &mut self,
        service: &Service,
        query: &str,
        cwd: Option<&str>,
    ) -> LogicResult<Value> {
        self.sidebar.query = query.to_string();
        Ok(service.search(query, cwd)?)
    }

    pub fn save_reading_position(
        &mut self,
        path: &std::path::Path,
        anchor: Value,
        offset: f64,
        now: u64,
    ) {
        let Some(id) = self.selected.clone() else {
            return;
        };
        self.reading.remember(ReadingPosition {
            session: id,
            anchor,
            offset,
            updated: now,
        });
        let _ = self.reading.save(path);
    }

    pub fn reading_position(&self) -> Option<&ReadingPosition> {
        self.reading.get(self.selected.as_deref()?)
    }

    /// Model selection applies to the open conversation (or the next one when none is open).
    pub fn choose_model(
        &mut self,
        service: Option<&Service>,
        model: &str,
        efforts: &std::collections::BTreeMap<String, Vec<String>>,
    ) -> LogicResult<String> {
        let effort = self.picker.choose(model, efforts);
        if let Some(service) = service {
            if self.selected.is_some() {
                self.set_config(service, "model", json!(model))?;
                self.set_config(service, "reasoning_effort", json!(effort.clone()))?;
            }
        }
        self.next.model = Some(model.to_string());
        self.next.reasoning_effort = Some(effort.clone());
        Ok(effort)
    }

    /// One-line description of the model shown in the composer header.
    pub fn model_label(&self) -> String {
        self.picker
            .model
            .clone()
            .or_else(|| self.next.model.clone())
            .unwrap_or_else(|| "Model".into())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::api::test_server::{ScriptedServer, json_response};
    use crate::models::parse_efforts;
    use crate::sidebar::sidebar_groups;
    use serde_json::json;
    use std::sync::{Arc, Mutex};

    fn session_state(busy: bool) -> Value {
        json!({
            "id": "s1", "title": "First", "cwd": "/p", "busy": busy,
            "model": "gpt-5", "reasoning_effort": "high", "connection": "current",
            "read_only": false, "input_locked": false, "queued": [], "queued_messages": []
        })
    }

    fn fixture() -> (ScriptedServer, Arc<Mutex<Vec<(String, String, String)>>>) {
        let chosen_model = Arc::new(Mutex::new("gpt-5".to_string()));
        let handler_model = Arc::clone(&chosen_model);
        let server = ScriptedServer::start(move |method, target, body| {
            if target.starts_with("/api/state") {
                json_response(
                    200,
                    &json!({
                        "model": "gpt-5", "reasoning_effort": "high", "connection": "current",
                        "efforts": {"gpt-5": ["low", "high"]},
                        "no_project": {"path": null, "name": "No project", "sessions": [], "count": 0},
                        "projects": [{"path": "/p", "name": "P", "count": 1, "sessions": [
                            {"id": "s1", "title": "First", "project": "P", "updated": 10, "pinned": false, "busy": false}
                        ]}],
                        "pinned": [], "activity": []
                    }),
                )
            } else if target.starts_with("/api/sessions/s1/history") {
                json_response(
                    200,
                    &json!({
                        "history": [
                            {"type": "user", "text": "old", "n": 0},
                            {"type": "assistant", "text": "old reply"}
                        ],
                        "before": null, "total": 2
                    }),
                )
            } else if target.starts_with("/api/sessions/s1?page=recent") {
                json_response(
                    200,
                    &json!({
                        "history": [
                            {"type": "user", "text": "hi", "n": 1},
                            {"type": "assistant", "text": "hello"}
                        ],
                        "before": "0:1", "total": 2, "state": session_state(false),
                        "asset_ticket": "ticket"
                    }),
                )
            } else if target.ends_with("/events") {
                let stream = concat!(
                    "data: {\"type\":\"hello\",\"seq\":1,\"state\":",
                    "{\"id\":\"s1\",\"title\":\"First\",\"cwd\":\"/p\",\"busy\":false,\"queued\":[],\"queued_messages\":[]}",
                    "}\n\n",
                    "id: 2\ndata: {\"type\":\"user\",\"text\":\"run\",\"n\":2,\"seq\":2}\n\n",
                    "id: 3\ndata: {\"type\":\"text\",\"delta\":\"wor\",\"seq\":3}\n\n",
                    "id: 4\ndata: {\"type\":\"text\",\"delta\":\"ld\",\"seq\":4}\n\n",
                    "id: 5\ndata: {\"type\":\"turn_end\",\"status\":\"completed\",\"summary\":\"\",\"seq\":5}\n\n"
                );
                format!("HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n{stream}")
                    .into_bytes()
            } else if target.ends_with("/message") {
                json_response(200, &json!({"result": "started"}))
            } else if target.ends_with("/config") {
                let mut state = session_state(true);
                state["model"] = json!(*handler_model.lock().unwrap());
                if body.contains("\"read_only\"") {
                    state["read_only"] = json!(true);
                }
                if let Ok(Value::Object(map)) = serde_json::from_str::<Value>(body) {
                    if map.get("key").and_then(Value::as_str) == Some("model") {
                        if let Some(model) = map.get("value").and_then(Value::as_str) {
                            *handler_model.lock().unwrap() = model.to_string();
                            state["model"] = json!(model);
                        }
                    }
                    if map.get("key").and_then(Value::as_str) == Some("reasoning_effort") {
                        if let Some(effort) = map.get("value").and_then(Value::as_str) {
                            state["reasoning_effort"] = json!(effort);
                        }
                    }
                }
                json_response(200, &json!({"state": state}))
            } else if target.ends_with("/unqueue") {
                let mut state = session_state(true);
                state["queued"] = json!([]);
                state["queued_messages"] = json!([]);
                json_response(200, &json!({"state": state}))
            } else if method == "POST" && target == "/api/sessions" {
                json_response(200, &json!({"id": "s1"}))
            } else {
                json_response(404, &json!({"error": "not found"}))
            }
        });
        let requests = Arc::clone(&server.requests);
        (server, requests)
    }

    #[test]
    fn opens_reads_and_pages_a_session_against_a_scripted_service() {
        let (server, _requests) = fixture();
        let service = Service::from_url(&server.url()).unwrap();
        let mut app = AppState::new();
        app.refresh_overview(&service).unwrap();
        let overview = app.overview.as_ref().unwrap();
        let groups = sidebar_groups(overview, &app.sidebar);
        assert_eq!(groups[1].sessions[0].id, "s1");
        assert_eq!(app.next.model.as_deref(), Some("gpt-5"));

        app.open_session(&service, "s1", 100).unwrap();
        assert_eq!(app.selected.as_deref(), Some("s1"));
        assert_eq!(app.transcript.turns.len(), 1);
        assert_eq!(app.transcript.turns[0].text(), "hello");
        assert_eq!(app.transcript.title, "First");
        assert_eq!(app.sidebar.seen_at("s1"), Some(100));
        assert_eq!(app.input_mode, InputMode::Normal);
        assert!(app.state.as_ref().unwrap().busy == false);

        // Page backwards: older entries are prepended and the transcript is rebuilt.
        assert!(app.load_older(&service).unwrap());
        assert_eq!(app.history.turn_count(), 2);
        assert_eq!(app.transcript.turns.len(), 2);
        assert_eq!(app.transcript.turns[0].user.as_ref().unwrap().text, "old");
        assert_eq!(app.transcript.turns[1].text(), "hello");
        assert!(!app.load_older(&service).unwrap());
    }

    #[test]
    fn drafts_send_with_mode_and_stream_updates_transcript() {
        let (server, requests) = fixture();
        let service = Service::from_url(&server.url()).unwrap();
        let mut app = AppState::new();
        app.refresh_overview(&service).unwrap();
        app.open_session(&service, "s1", 100).unwrap();

        app.drafts.set_text("s1", "run");
        app.send_text(&service, "s1", "run", MessageMode::Queue)
            .unwrap();
        assert!(app.draft("s1").is_none());
        let posted = requests
            .lock()
            .unwrap()
            .iter()
            .find(|(method, target, _)| method == "POST" && target.ends_with("/message"))
            .cloned()
            .unwrap();
        let body: Value = serde_json::from_str(&posted.2).unwrap();
        assert_eq!(body["text"], "run");
        assert_eq!(body["mode"], "queue");
        assert_eq!(body["text"].as_str(), Some("run"));

        app.connect_stream(&service, None).unwrap();
        for _ in 0..50 {
            app.poll_stream(Duration::from_millis(100));
            if app.transcript.turns.len() == 2 && app.transcript.turns[1].end.is_some() {
                break;
            }
        }
        app.disconnect_stream();
        assert_eq!(app.transcript.turns.len(), 2);
        assert_eq!(app.transcript.turns[1].user.as_ref().unwrap().text, "run");
        assert_eq!(app.transcript.turns[1].text(), "world");
        assert!(!app.transcript.busy);
        assert_eq!(app.transcript.last_seq, Some(5));
    }

    #[test]
    fn config_changes_input_mode_and_locks_sending() {
        let (server, _requests) = fixture();
        let service = Service::from_url(&server.url()).unwrap();
        let mut app = AppState::new();
        app.refresh_overview(&service).unwrap();
        app.open_session(&service, "s1", 100).unwrap();
        app.set_config(&service, "read_only", json!(true)).unwrap();
        assert_eq!(app.input_mode, InputMode::ReadOnly);
        let error = app
            .send_text(&service, "s1", "nope", MessageMode::Steer)
            .unwrap_err();
        assert!(matches!(error, LogicError::Message(_)));
        assert!(app.set_config(&service, "not-a-key", json!(1)).is_err());
    }

    #[test]
    fn model_choice_updates_picker_and_next_session() {
        let (server, requests) = fixture();
        let service = Service::from_url(&server.url()).unwrap();
        let mut app = AppState::new();
        app.refresh_overview(&service).unwrap();
        app.open_session(&service, "s1", 100).unwrap();
        let efforts = parse_efforts(&json!({"gpt-5": ["low", "high"], "gpt-6": ["none", "high"]}));
        let effort = app.choose_model(Some(&service), "gpt-6", &efforts).unwrap();
        assert_eq!(effort, "high");
        assert_eq!(app.picker.model.as_deref(), Some("gpt-6"));
        assert_eq!(app.next.model.as_deref(), Some("gpt-6"));
        let posts: Vec<_> = requests
            .lock()
            .unwrap()
            .iter()
            .filter(|(method, target, _)| method == "POST" && target.ends_with("/config"))
            .cloned()
            .collect();
        assert_eq!(posts.len(), 2);
        assert!(posts[0].2.contains("gpt-6"));
        assert_eq!(app.model_label(), "gpt-6");
    }
}
