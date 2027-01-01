//! Application state for the desktop core layer: owns the overview, the open session transcript,
//! history window, drafts, sidebar/tree models and workbench summaries, and drives the API client.

use crate::api::{ApiError, EventMessage, EventStream, Location, Service};
use crate::command::{InputKind, classify_input, trim_payload};
use crate::drafts::{AttachmentReads, Draft, DraftStore, with_files};
use crate::quotes::{QuoteBook, conversation_refs, reference_payload};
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
    /// Live conversation phase (`view.phase`) and working-line state.
    pub live: crate::live::LiveStatus,
    pub input_mode: InputMode,
    pub reading: ReadingBookmarks,
    pub error: Option<String>,
    pub loading: bool,
    pub stream: Option<EventStream>,
    pub stream_open: bool,
    /// Incremented for every open request so a stale response never replaces a newer selection.
    pub open_generation: u64,
    /// Session whose history is currently being fetched (`pendingSession` in `session-open.js`).
    pub pending_open: Option<String>,
    /// Last unloaded-project refusal, so the display layer can switch to the project view.
    pub unloaded_project: Option<String>,
    /// Items returned to the input after stopping or a failed turn, and after unqueue.
    pub returned_inputs: Vec<String>,
    /// Commands advertised by `/api/commands` (`view.commands`).
    pub commands: Vec<Value>,
    /// Network skill names usable as `//name`.
    pub net_skills: Vec<String>,
    /// The pending `/trim` preview: the session it belongs to and its plan.
    pub trim_preview: Option<(String, Value)>,
    /// Short quote labels in the composer mapped back to full quote/reference values.
    pub quote_book: QuoteBook,
    /// Pending or failed attachment reads for the composer.
    pub reads: AttachmentReads,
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
        self.open_session_inner(service, id, false, now)
    }

    /// Reopen the current session after a reconnect; sends `restore=1` when the overview has unloaded projects.
    pub fn open_session_restore(&mut self, service: &Service, id: &str, now: u64) -> LogicResult<()> {
        self.open_session_inner(service, id, true, now)
    }

    /// Abort a pending open (its response is ignored because the generation moved on).
    pub fn cancel_open(&mut self) {
        if self.pending_open.take().is_some() {
            self.open_generation = self.open_generation.wrapping_add(1);
        }
    }

    fn open_session_inner(
        &mut self,
        service: &Service,
        id: &str,
        restoring: bool,
        now: u64,
    ) -> LogicResult<()> {
        if !crate::api::identifier(id) {
            return Err(LogicError::Message("Invalid session ID.".into()));
        }
        self.open_generation = self.open_generation.wrapping_add(1);
        let generation = self.open_generation;
        self.pending_open = Some(id.to_string());
        self.unloaded_project = None;
        self.loading = true;
        let restore = restoring
            && self
                .overview
                .as_ref()
                .map(|overview| !overview.unloaded.is_empty())
                .unwrap_or(false);
        let query = if restore {
            "page=recent&restore=1"
        } else {
            "page=recent"
        };
        let page = service.session_query(id, query);
        if generation != self.open_generation {
            return Ok(());
        }
        self.loading = false;
        let page = match page {
            Ok(page) => page,
            Err(error) => {
                self.pending_open = None;
                self.error = Some(error.to_string());
                return Err(error.into());
            }
        };
        if page.unloaded {
            self.pending_open = None;
            self.unloaded_project = Some(id.to_string());
            return Err(LogicError::Message("This project is unloaded.".into()));
        }
        if let Some(state) = &page.state {
            if state.id != id {
                self.pending_open = None;
                let error = LogicError::Message("The request failed.".into());
                self.error = Some(error.to_string());
                return Err(error);
            }
            let project = state.project.clone();
            if let Some(project) = project {
                let unloaded = self
                    .overview
                    .as_ref()
                    .map(|overview| overview.unloaded.iter().any(|p| p == &project))
                    .unwrap_or(false);
                if unloaded {
                    service.project_load(&project, true)?;
                    self.refresh_overview(service)?;
                }
            }
        }
        self.pending_open = None;
        self.apply_page(id, page, now);
        Ok(())
    }

    /// `watchServer` recovery: ping the service and reload the selected session when it answers.
    pub fn ping_and_recover(&mut self, service: &Service, now: u64) -> LogicResult<Value> {
        let ping = service.ping()?;
        if let Some(id) = self.selected.clone() {
            if self.pending_open.is_none() {
                self.open_session_restore(service, &id, now)?;
            }
        }
        Ok(ping)
    }

    /// Apply an already fetched session page.
    pub fn apply_page(&mut self, id: &str, page: SessionPage, now: u64) {
        self.selected = Some(id.to_string());
        self.state = page.state.clone();
        self.live = crate::live::LiveStatus::for_opening(page.state.as_ref());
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
            self.transcript.busy = state.at_work();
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
        // `loadHistoryEdge` treats an empty slice or a cursor that did not move as a failed load (retryable).
        if older.history.is_empty() || older.before.as_deref() == Some(cursor.as_str()) {
            return Err(LogicError::Message(
                "Retry loading earlier messages.".into(),
            ));
        }
        // `loadHistoryEdge` applies the 64-turn window to older slices as well.
        let total = older.total.or(self.history.total).unwrap_or(0);
        let older = crate::history::recent_page(older, crate::history::first_visible_turn(total));
        self.history.merge_older(older);
        self.transcript.rebuild(&self.history.events);
        if let Some(state) = &self.state {
            self.transcript.busy = state.at_work() || self.transcript.busy;
            self.transcript.title = state.title.clone();
            self.transcript.state = Some(state.clone());
            self.transcript.queued = state.queued_messages.clone();
        }
        Ok(true)
    }

    /// Apply one live SSE event (or a replayed event) to the state and transcript.
    pub fn apply_event(&mut self, event: Value) {
        let kind = event_kind(&event).to_string();
        self.live.apply_event(&kind);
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
                // Rolling external snapshots update incrementally when still contiguous; a rewind or
                // replacement drops old cursors and replays from scratch.
                crate::history::update_external_history(&mut self.history, &event);
                self.transcript.rebuild(&self.history.events);
                if let Some(state) = event.get("state") {
                    self.apply_state_json(state);
                }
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
                self.history.events.push(event.clone());
                if let Some(state) = &mut self.state {
                    state.busy = false;
                    state.stopping = false;
                }
            }
            "user" | "text" | "reasoning" | "thought" | "assistant" | "tool" | "tool_start"
            | "tool_output" | "tool_end" | "finish" | "retry" | "retry_end" | "model_call"
            | "stopping" | "shell_start" | "shell" | "compaction" | "compaction_failed"
            | "tool_pair_warning" | "refusal" | "title" | "stored_images" | "block_end"
            | "merge_success" | "dispatch_changed" | "suggestion" | "transcript_edit"
            | "compaction_start" | "context_edit" | "interrupt" | "transport_fallback" | "turn_resume"
            | "shared" => {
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
                if kind == "turn_resume" {
                    self.resume_live_turn(false);
                }
                if kind == "context_edit" {
                    if let Some(state) = &mut self.state {
                        state.context_tokens = event
                            .get("state")
                            .and_then(|s| s.get("context_tokens"))
                            .and_then(Value::as_u64)
                            .unwrap_or(state.context_tokens);
                    }
                }
                self.transcript.apply(&event);
                self.history.events.push(event.clone());
            }
            "changes" => {
                if let Some(state) = event.get("state") {
                    self.apply_state_json(state);
                }
                self.transcript.apply(&event);
                self.workbench.changes = crate::workbench::ChangesState::from_json(&event);
                self.history.events.push(event.clone());
            }
            "waterfall" | "waterfall_changed" | "waterfall_queue" => {
                if let Some(state) = event.get("state") {
                    self.apply_state_json(state);
                } else if kind == "waterfall" {
                    if let Some(state) = &mut self.state {
                        state.waterfall_stage = event
                            .get("stage")
                            .and_then(Value::as_str)
                            .map(str::to_string);
                        state.waterfall_locked =
                            event.get("locked").and_then(Value::as_bool).unwrap_or(false);
                    }
                }
                self.transcript.apply(&event);
            }
            "deleted" => {
                self.transcript.apply(&event);
                self.disconnect_stream();
                self.selected = None;
                self.state = None;
                self.history = crate::history::HistoryWindow::default();
                self.transcript = Transcript::default();
                self.live = crate::live::LiveStatus::default();
                self.input_mode = InputMode::default();
                self.pending_open = None;
                self.open_generation = self.open_generation.wrapping_add(1);
                self.error = Some("This session was deleted.".into());
            }
            _ => self.transcript.apply(&event),
        }
    }

    /// `resumeTurn` (event/button UI): a manual retry continues the same turn; `replaying` keeps
    /// session state untouched. The API action `resume_turn(service, turn)` lives below.
    pub fn resume_live_turn(&mut self, replaying: bool) -> bool {
        self.live.resume_turn(self.state.as_mut(), replaying)
    }

    /// `flowDraftOnly` against the commands currently advertised by the service.
    pub fn flow_draft_only(&self, text: &str) -> bool {
        crate::live::flow_draft_only(self.state.as_ref(), text, &self.known_commands())
    }

    /// `isSendLocked` for the open session.
    pub fn is_send_locked(&self) -> bool {
        crate::live::is_send_locked(self.state.as_ref())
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
            self.transcript.busy = parsed.at_work();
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

    /// Check the rules `send()` applies before posting: open session, writable input, non-empty text and
    /// a service that advertises queueing when `queue` is requested.
    fn check_send(&self, mode: MessageMode, empty: bool) -> LogicResult<String> {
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
        if empty {
            return Err(LogicError::Message("The message is empty.".into()));
        }
        if mode == MessageMode::Queue {
            if let Some(overview) = &self.overview {
                if !overview.message_modes.is_empty()
                    && !overview.message_modes.iter().any(|m| m == "queue")
                {
                    return Err(LogicError::Message(
                        "This running service cannot queue a separate turn.".into(),
                    ));
                }
            }
        }
        Ok(id)
    }

    /// Load `/api/commands` for slash-command classification.
    pub fn load_commands(&mut self, service: &Service) -> LogicResult<()> {
        self.load_commands_with_refresh(service, false)
    }

    /// `loadCommands(cwd, refresh)`: a non-refresh load clears the previous checkout's commands first
    /// and swallows a failed read (leaving the list empty); an explicit refresh with an open session
    /// posts `refresh-commands` so trusted project instructions opt in, and propagates its error.
    pub fn load_commands_with_refresh(&mut self, service: &Service, refresh: bool) -> LogicResult<()> {
        if !refresh {
            self.commands.clear();
        }
        let data = if refresh {
            match self.selected.as_deref() {
                Some(id) => service.refresh_commands(id)?,
                None => service.commands(Location::Default, None)?,
            }
        } else {
            match service.commands(Location::Default, self.selected.as_deref()) {
                Ok(data) => data,
                Err(_) => return Ok(()),
            }
        };
        self.commands = data
            .get("commands")
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default();
        Ok(())
    }

    fn known_commands(&self) -> Vec<String> {
        self.commands
            .iter()
            .filter_map(|command| command.get("name").and_then(Value::as_str))
            .map(|name| format!("/{}", name.to_lowercase()))
            .collect()
    }

    /// Drop a current preview after a non-trim send, like `send()` does.
    fn clear_trim_preview(&mut self) {
        self.trim_preview = None;
    }

    fn run_trim(&mut self, service: &Service, text: &str, has_attachments: bool) -> LogicResult<Value> {
        let Some(id) = self.selected.clone() else {
            return Err(LogicError::Message("No conversation to trim.".into()));
        };
        if has_attachments {
            return Err(LogicError::Message("Remove attachments before sending /trim.".into()));
        }
        let analyze = text.trim().eq_ignore_ascii_case("/trim")
            || text
                .trim()
                .to_ascii_lowercase()
                .strip_prefix("/trim")
                .map(|rest| rest.starts_with(char::is_whitespace))
                .unwrap_or(false);
        let plan = self
            .trim_preview
            .as_ref()
            .filter(|(session, _)| *session == id)
            .map(|(_, plan)| plan.clone());
        self.trim_preview = None;
        let Some(plan) = plan.filter(|_| !analyze) else {
            if !analyze {
                return Err(LogicError::Message("No matching preview. Run /trim again.".into()));
            }
            let reply = service.trim(&id, trim_payload(text, None))?;
            if let Some(plan) = reply.get("plan").filter(|plan| !plan.is_null()).cloned() {
                self.trim_preview = Some((id, plan));
            }
            return Ok(reply);
        };
        let reply = service.trim(&id, trim_payload(text, Some(&plan)))?;
        if let Some(next) = reply.get("plan").filter(|plan| !plan.is_null()).cloned() {
            self.trim_preview = Some((id, next));
        }
        Ok(reply)
    }

    fn shell_text(text: &str) -> &str {
        let rest = if let Some(stripped) = text.strip_prefix("!!") {
            stripped
        } else {
            text.strip_prefix('!').unwrap_or("")
        };
        rest.trim()
    }

    fn dispatch_message(
        &mut self,
        service: &Service,
        id: &str,
        payload: Value,
        mode: MessageMode,
    ) -> LogicResult<Value> {
        let reply = service.session_action(id, "message", payload)?;
        if let Some(state) = &mut self.state {
            if reply.as_str() != Some("queued") {
                state.busy = true;
            }
        }
        self.error = None;
        let _ = mode;
        Ok(reply)
    }

    /// Send plain text, applying the same dispatch rules as `send()`: `/trim` flow, `!`/`!!` shell,
    /// known slash command as a message, unknown single-segment slash command refused locally.
    pub fn send_text(
        &mut self,
        service: &Service,
        key: &str,
        text: &str,
        mode: MessageMode,
    ) -> LogicResult<Value> {
        let expanded = self.quote_book.draft_text(text);
        let trimmed = expanded.trim().to_string();
        let draft = self.drafts.draft(key).cloned().unwrap_or_default();
        if let Some(reason) = self.reads.send_block(key) {
            return Err(LogicError::Message(reason));
        }
        if trimmed.is_empty() && draft.attachments.is_empty() {
            return Err(LogicError::Message("The message is empty.".into()));
        }
        let kind = classify_input(&trimmed, &self.known_commands());
        match kind {
            InputKind::TrimAnalyze | InputKind::TrimConfirm | InputKind::TrimCancel => {
                if !draft.attachments.is_empty() || !draft.files.is_empty() {
                    return Err(LogicError::Message("Remove attachments before sending /trim.".into()));
                }
                self.check_send(mode, false)?;
                let reply = self.run_trim(service, &trimmed, false)?;
                if text.trim() == trimmed {
                    self.drafts.take(key);
                }
                return Ok(reply);
            }
            InputKind::Shell { command, share } => {
                if trimmed.contains("<q>") || text.contains("❝") {
                    return Err(LogicError::Message(
                        "Remove quotes before running a shell command.".into(),
                    ));
                }
                self.clear_trim_preview();
                self.check_send(mode, false)?;
                if command.is_empty() {
                    return Err(LogicError::Message("Enter a shell command.".into()));
                }
                let _ = Self::shell_text(&trimmed);
                let reply = self.run_shell(service, &command, share)?;
                self.drafts.take(key);
                return Ok(reply);
            }
            InputKind::Command { .. } => {}
            InputKind::Message => {
                if trimmed.starts_with('/') {
                    let name = trimmed.split_whitespace().next().unwrap_or("");
                    let rest = name.strip_prefix('/').unwrap_or("");
                    if !name.contains("//") && !rest.contains('/') && !name.eq("/") {
                        let near = self
                            .known_commands()
                            .into_iter()
                            .find(|c| c.get(1..3) == name.get(1..3));
                        let hint = near
                            .map(|c| format!(" ({c}?)"))
                            .unwrap_or_default();
                        return Err(LogicError::Message(format!(
                            "{name} is not a command here{hint}. Type / to see them; start with a space to send it to the model as it is."
                        )));
                    }
                }
            }
        }
        self.clear_trim_preview();
        let id = self.check_send(mode, trimmed.is_empty())?;
        let message = with_files(&trimmed, &draft.files);
        let message = if message.is_empty() && !draft.attachments.is_empty() {
            crate::drafts::IMAGE_ONLY_TEXT.to_string()
        } else {
            message
        };
        let refs = conversation_refs(&trimmed);
        let mut body = reference_payload(&message, &refs).to_json();
        body["mode"] = json!(mode.as_str());
        if !draft.attachments.is_empty() {
            let images: Vec<Value> = draft
                .attachments
                .iter()
                .map(|image| json!({"name": image.name, "data": image.data.clone().unwrap_or_default()}))
                .collect();
            body["images"] = Value::Array(images);
        }
        let reply = self.dispatch_message(service, &id, body, mode)?;
        if let Some(current) = self.drafts.draft(key) {
            let current_text = current.text.trim().to_string();
            if current_text == text.trim() || current_text == trimmed {
                self.drafts.take(key);
            }
        }
        Ok(reply)
    }

    /// Send the stored draft for `key`, including attached images (base64 `data`), file paths and
    /// collapsed conversation references the same way `send()` builds the request body.
    pub fn send_draft(
        &mut self,
        service: &Service,
        key: &str,
        mode: MessageMode,
    ) -> LogicResult<Value> {
        let draft = self
            .drafts
            .draft(key)
            .cloned()
            .ok_or_else(|| LogicError::Message("The draft is empty.".into()))?;
        if let Some(reason) = self.reads.send_block(key) {
            return Err(LogicError::Message(reason));
        }
        if draft.attachments.iter().any(|a| a.data.is_none() && a.path.is_none()) {
            return Err(LogicError::Message(
                "Some attachments could not be added. Remove or reattach the failed files before sending."
                    .into(),
            ));
        }
        // Route shell/trim through the shared dispatcher when the draft has no attachments.
        let expanded = self.quote_book.draft_text(&draft.text);
        let trimmed = expanded.trim().to_string();
        let kind = classify_input(&trimmed, &self.known_commands());
        if !matches!(kind, InputKind::Message) || trimmed.starts_with('/') {
            if draft.attachments.is_empty() {
                return self.send_text(service, key, &draft.text, mode);
            }
        }
        self.clear_trim_preview();
        let message = with_files(&trimmed, &draft.files);
        let message = if message.is_empty() && !draft.attachments.is_empty() {
            crate::drafts::IMAGE_ONLY_TEXT.to_string()
        } else {
            message
        };
        let id = self.check_send(mode, message.trim().is_empty())?;
        let refs = conversation_refs(&trimmed);
        let mut body = reference_payload(&message, &refs).to_json();
        body["mode"] = json!(mode.as_str());
        if !draft.attachments.is_empty() {
            let images: Vec<Value> = draft
                .attachments
                .iter()
                .map(|image| json!({"name": image.name, "data": image.data.clone().unwrap_or_default()}))
                .collect();
            body["images"] = Value::Array(images);
        }
        let reply = self.dispatch_message(service, &id, body, mode)?;
        if let Some(current) = self.drafts.draft(key) {
            if current == &draft {
                self.drafts.take(key);
            }
        }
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
        // The web client puts an unqueued message back into the composer (`restoreUserMessage`).
        if !text.is_empty() {
            self.returned_inputs.push(text.to_string());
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

    // ---- session write actions ----

    fn require_session(&self) -> LogicResult<String> {
        self.selected
            .clone()
            .ok_or_else(|| LogicError::Message("No conversation is open.".into()))
    }

    fn check_expected_cwd(&self, expected: Option<&str>) -> LogicResult<()> {
        if let (Some(expected), Some(state)) = (expected, &self.state) {
            if !state.cwd.is_empty() && state.cwd != expected {
                return Err(LogicError::Message(
                    "The working folder changed. Review the files again before restoring.".into(),
                ));
            }
        }
        Ok(())
    }

    /// Undo the last exchange or restore files (`rewind`). The reply carries the refreshed history page.
    pub fn rewind(
        &mut self,
        service: &Service,
        n: u64,
        what: crate::workbench::RewindWhat,
        force: bool,
        now: u64,
    ) -> LogicResult<Value> {
        let id = self.require_session()?;
        let body = crate::workbench::rewind_payload(n, what, force, None);
        let reply = service.session_action(&id, "rewind", body)?;
        if reply.get("history").and_then(Value::as_array).is_some() {
            if let Ok(page) = serde_json::from_value::<SessionPage>(reply.clone()) {
                self.apply_page(&id, page, now);
            }
        } else if let Some(state) = reply.get("state") {
            self.apply_state_json(state);
        }
        if let Some(pictures) = reply.get("pictures").and_then(Value::as_array) {
            for picture in pictures {
                if let Some(picture) = picture.as_str() {
                    self.returned_inputs.push(picture.to_string());
                }
            }
        }
        Ok(reply)
    }

    pub fn undo(&mut self, service: &Service) -> LogicResult<Value> {
        let id = self.require_session()?;
        let reply = service.session_action(&id, "undo", json!({}))?;
        if let Some(state) = reply.get("state") {
            self.apply_state_json(state);
        }
        Ok(reply)
    }

    pub fn revert_files(
        &mut self,
        service: &Service,
        paths: &[String],
        commit: bool,
        to: Option<&str>,
        expected_cwd: Option<&str>,
    ) -> LogicResult<Value> {
        let id = self.require_session()?;
        if paths.is_empty() {
            return Err(LogicError::Message("Choose the files to put back.".into()));
        }
        self.check_expected_cwd(expected_cwd)?;
        let mut body = json!({"paths": paths, "commit": commit});
        if let Some(to) = to {
            if to.len() < 40 || !to.chars().all(|c| c.is_ascii_hexdigit()) {
                return Err(LogicError::Message("That is not a checkpoint.".into()));
            }
            body["to"] = Value::String(to.to_string());
        }
        if let Some(expected) = expected_cwd {
            body["expected_cwd"] = Value::String(expected.to_string());
        }
        Ok(service.session_action(&id, "revert-files", body)?)
    }

    pub fn put_back(&mut self, service: &Service, recovery: Option<&str>) -> LogicResult<Value> {
        let id = self.require_session()?;
        let body = match recovery {
            Some(recovery) => json!({"recovery": recovery}),
            None => json!({}),
        };
        let reply = service.session_action(&id, "put-back", body)?;
        if let Some(state) = reply.get("state") {
            self.apply_state_json(state);
        }
        Ok(reply)
    }

    /// Branch the conversation into a new session at turn `n`; returns the new session id.
    pub fn branch(&mut self, service: &Service, n: i64) -> LogicResult<String> {
        let id = self.require_session()?;
        let reply = service.session_action(&id, "branch", json!({"n": n}))?;
        reply
            .get("id")
            .and_then(Value::as_str)
            .map(str::to_string)
            .ok_or_else(|| LogicError::Message("The service did not return a session ID.".into()))
    }

    pub fn rename_session(&mut self, service: &Service, title: &str) -> LogicResult<Value> {
        let id = self.require_session()?;
        let reply = service.session_action(&id, "title", json!({"title": title}))?;
        if let Some(state) = &mut self.state {
            state.title = title.to_string();
        }
        self.transcript.title = title.to_string();
        Ok(reply)
    }

    pub fn delete_session(&mut self, service: &Service, id: &str) -> LogicResult<Value> {
        if !crate::api::identifier(id) {
            return Err(LogicError::Message("Invalid session ID.".into()));
        }
        let reply = service.session_action(id, "delete", json!({}))?;
        if self.selected.as_deref() == Some(id) {
            self.disconnect_stream();
            self.selected = None;
            self.state = None;
            self.history = crate::history::HistoryWindow::default();
            self.transcript = Transcript::default();
            self.input_mode = InputMode::default();
        }
        Ok(reply)
    }

    pub fn answer_question(
        &mut self,
        service: &Service,
        question_id: &str,
        answers: &[String],
    ) -> LogicResult<Value> {
        let id = self.require_session()?;
        let reply = service.session_action(
            &id,
            "answer",
            json!({"id": question_id, "answers": answers}),
        )?;
        if let Some(state) = reply.get("state") {
            self.apply_state_json(state);
        }
        Ok(reply)
    }

    /// Run `!`/`!!` in the user's shell; `share=false` for `!!` (output kept from the model).
    pub fn run_shell(&mut self, service: &Service, command: &str, share: bool) -> LogicResult<Value> {
        let id = self.require_session()?;
        let command = command.trim();
        if command.is_empty() {
            return Err(LogicError::Message(
                "Write a command after ! to run it in your shell.".into(),
            ));
        }
        if self.input_mode != InputMode::Normal {
            return Err(LogicError::Message("The input is locked or read-only.".into()));
        }
        Ok(service.session_action(&id, "shell", json!({"command": command, "share": share}))?)
    }

    pub fn resume_turn(&mut self, service: &Service, turn: u64) -> LogicResult<Value> {
        let id = self.require_session()?;
        Ok(service.session_action(&id, "resume", json!({"turn": turn}))?)
    }

    pub fn find_tools(&mut self, service: &Service, keys: &[String], q: &str) -> LogicResult<Value> {
        let id = self.require_session()?;
        if keys.is_empty() || keys.len() > 32 || q.is_empty() {
            return Err(LogicError::Message("Invalid tool search.".into()));
        }
        Ok(service.session_action(&id, "find-tools", json!({"keys": keys, "q": q}))?)
    }

    pub fn trim(&mut self, service: &Service, body: Value) -> LogicResult<Value> {
        let id = self.require_session()?;
        Ok(service.session_action(&id, "trim", body)?)
    }

    pub fn task_panel_action(&mut self, service: &Service, body: Value) -> LogicResult<Value> {
        let id = self.require_session()?;
        Ok(service.session_action(&id, "task-panel", body)?)
    }

    pub fn bot_action(&mut self, service: &Service, body: Value) -> LogicResult<Value> {
        let id = self.require_session()?;
        Ok(service.session_action(&id, "bot", body)?)
    }

    pub fn session_rewind_preview(&mut self, service: &Service, n: i64) -> LogicResult<Value> {
        let id = self.require_session()?;
        Ok(service.rewind_preview(&id, n)?)
    }

    pub fn save_reading_position_remote(&mut self, service: &Service, body: Value) -> LogicResult<Value> {
        let id = self.require_session()?;
        Ok(service.session_action(&id, "reading-position", body)?)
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

    /// Create a session and open it. `place` selects `cwd`, explicit no-project or the service default;
    /// `worktree` is a checkout plan object as `checkout-draft.js` builds it.
    pub fn create_session(
        &mut self,
        service: &Service,
        place: Location<'_>,
        worktree: Option<&Value>,
        parent: Option<&str>,
        title: Option<&str>,
        now: u64,
    ) -> LogicResult<String> {
        self.create_session_with_picker(service, place, worktree, parent, title, None, now)
    }

    /// Create and open a session with an explicit first-message picker selection.
    #[expect(clippy::too_many_arguments, reason = "mirrors createSession parameters and state")]
    pub fn create_session_with_picker(
        &mut self,
        service: &Service,
        place: Location<'_>,
        worktree: Option<&Value>,
        parent: Option<&str>,
        title: Option<&str>,
        picker: Option<&Value>,
        now: u64,
    ) -> LogicResult<String> {
        let body = crate::workbench::create_session_payload_with_picker(
            place, worktree, parent, title, picker,
        )
        .map_err(LogicError::Message)?;
        let id = service.create_session(body)?;
        self.open_session(service, &id, now)?;
        self.apply_next_selection(service)?;
        Ok(id)
    }

    /// `app.js::ensureSession` applies the picker's deferred selection after the new conversation
    /// opens: model (only with the same models scope), reasoning effort, draft budget, threshold.
    pub fn apply_next_selection(&mut self, service: &Service) -> LogicResult<bool> {
        let chosen = std::mem::take(&mut self.next);
        let Some(state) = self.state.as_ref() else {
            return Ok(false);
        };
        let steps = models::selection_steps(&chosen, state);
        if steps.is_empty() {
            return Ok(false);
        }
        let cwd = state.cwd.clone();
        let location = if cwd.is_empty() { Location::Default } else { Location::Cwd(&cwd) };
        let mut applied = false;
        for step in steps {
            match step {
                models::SelectionStep::Config { key, value } => {
                    self.set_config(service, key, value)?;
                    applied = true;
                }
                models::SelectionStep::ApplyDraftBudget { model } => {
                    let data = service.compaction(location, Some(&model))?;
                    let Some(compaction) = data.get("compaction").cloned() else { continue };
                    let state_value = serde_json::to_value(self.state.as_ref())
                        .map_err(|err| LogicError::Message(err.to_string()))?;
                    let current = models::compaction_for(&state_value).current;
                    let draft_t = compaction.get("threshold_tokens").cloned().unwrap_or(Value::Null);
                    let current_t = current.get("threshold_tokens").cloned().unwrap_or(Value::Null);
                    if draft_t != current_t {
                        self.set_config(service, "session_compaction", compaction)?;
                        applied = true;
                    }
                }
                models::SelectionStep::SetThreshold { threshold } => {
                    let state_value = serde_json::to_value(self.state.as_ref())
                        .map_err(|err| LogicError::Message(err.to_string()))?;
                    let value = models::change_threshold(&state_value, &threshold);
                    self.set_config(service, "session_compaction", value)?;
                    applied = true;
                }
            }
        }
        Ok(applied)
    }

    /// First-message picker selection for the current draft, if the overview has a connection.
    pub fn session_picker(&self) -> Option<Value> {
        if self.selected.is_some() {
            return None;
        }
        crate::workbench::session_picker_payload(self.overview.as_ref()?, self.state.as_ref())
    }

    pub fn search(
        &mut self,
        service: &Service,
        query: &str,
        location: Location<'_>,
    ) -> LogicResult<Value> {
        self.sidebar.query = query.to_string();
        Ok(service.search(query, location)?)
    }

    /// Load the changed-files panel (`GET /api/sessions/{id}/changes`, optional query such as `commit=...`).
    pub fn refresh_changes(&mut self, service: &Service, query: &str) -> LogicResult<()> {
        let Some(id) = self.selected.clone() else {
            return Err(LogicError::Message("No conversation is open.".into()));
        };
        let resource = if query.is_empty() {
            "changes".to_string()
        } else {
            format!("changes?{query}")
        };
        let value = service.session_get(&id, &resource)?;
        self.workbench.changes = crate::workbench::ChangesState::from_json(&value);
        Ok(())
    }

    /// Load the waterfall flow lanes (`GET /api/waterfall/flows?path=&session=`).
    pub fn refresh_flows(&mut self, service: &Service, path: Option<&str>) -> LogicResult<()> {
        let value = service.waterfall_flows(path, self.selected.as_deref())?;
        self.workbench.flows = crate::workbench::FlowRow::parse_list(&value);
        Ok(())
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
                        "message_modes": ["steer", "queue"],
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
    fn live_events_survive_loading_older_history() {
        let (server, _requests) = fixture();
        let service = Service::from_url(&server.url()).unwrap();
        let mut app = AppState::new();
        app.refresh_overview(&service).unwrap();
        app.open_session(&service, "s1", 100).unwrap();
        app.apply_event(json!({"type": "user", "text": "live", "n": 2, "seq": 7}));
        app.apply_event(json!({"type": "text", "delta": "live reply", "seq": 8}));
        app.apply_event(
            json!({"type": "turn_end", "status": "completed", "summary": "", "seq": 9}),
        );
        assert_eq!(app.transcript.turns.len(), 2);

        assert!(app.load_older(&service).unwrap());
        assert_eq!(app.transcript.turns.len(), 3);
        assert_eq!(app.transcript.turns[0].user.as_ref().unwrap().text, "old");
        assert_eq!(app.transcript.turns[2].user.as_ref().unwrap().text, "live");
        assert_eq!(app.transcript.turns[2].text(), "live reply");
    }

    #[test]
    fn send_draft_posts_image_attachments_and_unqueue_returns_text() {
        let (server, requests) = fixture();
        let service = Service::from_url(&server.url()).unwrap();
        let mut app = AppState::new();
        app.refresh_overview(&service).unwrap();
        app.open_session(&service, "s1", 100).unwrap();
        app.drafts
            .attach(
                "s1",
                crate::drafts::Attachment {
                    name: "shot.png".into(),
                    kind: "image/png".into(),
                    size: 100,
                    data: Some("aGVsbG8=".into()),
                    ..Default::default()
                },
            )
            .unwrap();
        assert!(app.drafts.draft("s1").unwrap().text.is_empty());
        app.send_draft(&service, "s1", MessageMode::Steer).unwrap();
        let posted = requests
            .lock()
            .unwrap()
            .iter()
            .find(|(method, target, _)| method == "POST" && target.ends_with("/message"))
            .cloned()
            .unwrap();
        let body: Value = serde_json::from_str(&posted.2).unwrap();
        assert_eq!(body["text"], crate::drafts::IMAGE_ONLY_TEXT);
        assert_eq!(body["mode"], "steer");
        assert_eq!(body["images"][0]["name"], "shot.png");
        assert_eq!(body["images"][0]["data"], "aGVsbG8=");
        assert!(app.draft("s1").is_none());

        app.unqueue(&service, "later", "q1").unwrap();
        assert_eq!(app.returned_inputs, vec!["later".to_string()]);
    }

    #[test]
    fn queue_requires_service_capability_and_create_uses_cwd() {
        let (server, requests) = fixture();
        let service = Service::from_url(&server.url()).unwrap();
        let mut app = AppState::new();
        app.refresh_overview(&service).unwrap();
        app.open_session(&service, "s1", 100).unwrap();
        app.overview.as_mut().unwrap().message_modes = vec!["steer".into()];
        let error = app
            .send_text(&service, "s1", "later", MessageMode::Queue)
            .unwrap_err();
        assert!(matches!(error, LogicError::Message(_)));

        let plan = json!({"action": "create", "branch": "feat"});
        let id = app
            .create_session(
                &service,
                Location::Cwd("/repo"),
                Some(&plan),
                None,
                Some("New"),
                100,
            )
            .unwrap();
        assert_eq!(id, "s1");
        let created = requests
            .lock()
            .unwrap()
            .iter()
            .find(|(method, target, _)| method == "POST" && target == "/api/sessions")
            .cloned()
            .unwrap();
        let body: Value = serde_json::from_str(&created.2).unwrap();
        assert_eq!(body["cwd"], "/repo");
        assert_eq!(body["worktree"]["action"], "create");
        assert_eq!(body["title"], "New");
        assert!(
            app.create_session(
                &service,
                Location::NoProject,
                Some(&json!({"branch": "x"})),
                None,
                None,
                100
            )
            .is_err()
        );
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

    #[test]
    fn command_refresh_clears_swallows_and_posts_picker() {
        let server = ScriptedServer::start(|method, target, _body| {
            if target == "/api/sessions/s1/refresh-commands" && method == "POST" {
                json_response(200, &json!({"commands": [{"name": "fresh", "kind": "builtin"}]}))
            } else if target.starts_with("/api/commands") {
                json_response(200, &json!({"commands": [{"name": "old", "kind": "builtin"}]}))
            } else {
                json_response(404, &json!({"error": "not found"}))
            }
        });
        let service = Service::from_url(&server.url()).unwrap();
        let mut app = AppState::new();
        app.selected = Some("s1".into());
        app.commands = vec![json!({"name": "stale"})];
        app.load_commands(&service).unwrap();
        assert_eq!(app.commands[0]["name"], "old");
        app.load_commands_with_refresh(&service, true).unwrap();
        assert_eq!(app.commands[0]["name"], "fresh");
        assert!(server.requests.lock().unwrap().iter().any(|(method, target, body)| {
            method == "POST" && target == "/api/sessions/s1/refresh-commands" && body == "{}"
        }));
        let gone = Service::from_url("http://127.0.0.1:1/?token=test").unwrap();
        app.load_commands(&gone).unwrap();
        assert!(app.commands.is_empty());

        let (server, requests) = fixture();
        let service = Service::from_url(&server.url()).unwrap();
        let mut app = AppState::new();
        app.refresh_overview(&service).unwrap();
        assert_eq!(app.session_picker(), Some(json!({"connection": "current", "model": "gpt-5"})));
        app.create_session_with_picker(
            &service,
            Location::Cwd("/repo"),
            None,
            None,
            None,
            Some(&json!({"connection": "current", "model": "gpt-5"})),
            100,
        )
        .unwrap();
        let created = requests
            .lock()
            .unwrap()
            .iter()
            .find(|(method, target, _)| method == "POST" && target == "/api/sessions")
            .cloned()
            .unwrap();
        let body: Value = serde_json::from_str(&created.2).unwrap();
        assert_eq!(body["picker"]["connection"], "current");
        assert_eq!(body["picker"]["model"], "gpt-5");
    }

    #[test]
    fn live_phase_tracks_events_resume_and_opening() {
        let mut app = AppState::new();
        assert_eq!(app.live.phase, crate::live::THINKING);
        app.state = Some(SessionState {
            id: "s1".into(),
            busy: true,
            ..Default::default()
        });
        app.apply_event(json!({"type": "text", "delta": "hi"}));
        assert_eq!(app.live.phase, crate::live::WRITING);
        app.apply_event(json!({"type": "retry"}));
        assert_eq!(app.live.phase, crate::live::RETRYING);
        app.apply_event(json!({"type": "model_call"}));
        assert_eq!(app.live.phase, crate::live::RETRYING);
        app.apply_event(json!({"type": "turn_resume"}));
        assert_eq!(app.live.phase, crate::live::RETRYING);
        assert!(!app.live.phase.is_empty());

        app.state = Some(SessionState {
            id: "s1".into(),
            busy: false,
            stopping: true,
            ..Default::default()
        });
        app.apply_event(json!({"type": "turn_resume"}));
        let state = app.state.as_ref().unwrap();
        assert!(state.busy);
        assert!(!state.stopping);
        // model_call keeps Retrying…; retry_end switches back to Thinking.
        app.apply_event(json!({"type": "model_call"}));
        assert_eq!(app.live.phase, crate::live::RETRYING);
        app.apply_event(json!({"type": "retry_end"}));
        assert_eq!(app.live.phase, crate::live::THINKING);

        let page = SessionPage {
            state: Some(SessionState {
                id: "s2".into(),
                busy: true,
                extra: [("resuming".to_string(), json!(true))].into_iter().collect(),
                ..Default::default()
            }),
            ..Default::default()
        };
        app.apply_page("s2", page, 100);
        assert_eq!(app.live.phase, crate::live::RETRYING);
        app.apply_event(json!({"type": "deleted"}));
        assert_eq!(app.live.phase, crate::live::THINKING);
    }

    #[test]
    fn apply_next_selection_posts_model_effort_and_draft_threshold() {
        let requests = Arc::new(Mutex::new(Vec::new()));
        let log = Arc::clone(&requests);
        let current = Arc::new(Mutex::new(json!({
            "id": "s1", "title": "First", "cwd": "/p", "busy": false,
            "model": "gpt-5", "reasoning_effort": "high", "models_scope": "shown",
            "connection": "current", "read_only": false, "input_locked": false,
            "queued": [], "queued_messages": [], "compaction": {"threshold_tokens": 100000}
        })));
        let shared = Arc::clone(&current);
        let server = ScriptedServer::start(move |method, target, body| {
            log.lock().unwrap().push((method.to_string(), target.to_string(), body.to_string()));
            if target.starts_with("/api/compaction") {
                return json_response(200, &json!({"compaction": {"threshold_tokens": 80000}}));
            }
            if target.starts_with("/api/sessions/s1/config") {
                let parsed: Value = serde_json::from_str(&body).unwrap_or(Value::Null);
                let key = parsed.get("key").and_then(Value::as_str).unwrap_or("");
                let value = parsed.get("value").cloned().unwrap_or(Value::Null);
                let mut state = shared.lock().unwrap();
                if key == "model" {
                    state["model"] = value;
                } else if key == "reasoning_effort" {
                    state["reasoning_effort"] = value;
                } else if key == "session_compaction" {
                    state["compaction"] = value;
                }
                return json_response(200, &json!({"state": state.clone()}));
            }
            if target.starts_with("/api/sessions/s1?page=recent") {
                let state = shared.lock().unwrap().clone();
                return json_response(
                    200,
                    &json!({"history": [], "before": null, "total": 0, "state": state}),
                );
            }
            json_response(404, &json!({"error": "not found"}))
        });
        let service = Service::from_url(&server.url()).unwrap();
        let mut app = AppState::new();
        app.open_session(&service, "s1", 100).unwrap();
        app.next = crate::models::NextSelection {
            model: Some("gpt-6".into()),
            reasoning_effort: Some("low".into()),
            models_scope: Some("shown".into()),
            compact_threshold: None,
            ..Default::default()
        };
        assert!(app.apply_next_selection(&service).unwrap());
        assert!(app.next.model.is_none());
        let state = app.state.as_ref().unwrap();
        assert_eq!(state.model.as_deref(), Some("gpt-6"));
        assert_eq!(state.reasoning_effort.as_deref(), Some("low"));
        assert_eq!(state.extra.get("compaction").and_then(|v| v["threshold_tokens"].as_i64()), Some(80000));
        let log = requests.lock().unwrap();
        let configs: Vec<Value> = log
            .iter()
            .filter(|(_, target, _)| target == "/api/sessions/s1/config")
            .map(|(_, _, body)| serde_json::from_str(body).unwrap())
            .collect();
        assert_eq!(configs[0]["key"], "model");
        assert_eq!(configs[1]["key"], "session_compaction");
        assert_eq!(configs[2]["key"], "reasoning_effort");
        assert!(log.iter().any(|(method, target, _)| method == "GET" && target == "/api/compaction?model=gpt-6&cwd=%2Fp"));
    }
}
