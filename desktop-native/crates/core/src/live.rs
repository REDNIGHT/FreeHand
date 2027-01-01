//! Live conversation phase, working-line labels, send lock and retry button state.
//! Mirrors the pure rules of `app.js` (`working`/`liveLabel`/`liveIsModelText`/`resumeTurn`/
//! `flowDraftOnly`/`isSendLocked`/`drawSendButton`/`tryAgain`) and the locked placeholder in
//! `suggestions.js`; DOM drawing stays in the display layer.

use crate::model::SessionState;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::BTreeMap;

pub const THINKING: &str = "Thinking";
pub const RETRYING: &str = "Retrying…";
pub const WRITING: &str = "Writing";
pub const STOPPING: &str = "Stopping…";
pub const WAITING_ANSWER: &str = "Waiting for your answer";
pub const WORKING: &str = "Working";

pub const LOCKED_DRAFT_PLACEHOLDER: &str = "Sending disabled. You can still edit your draft.";
pub const ARCHIVED_PLACEHOLDER: &str = "Archived. Unarchive to send messages.";
pub const DEFAULT_PLACEHOLDER: &str = "Ask anything, or describe a task";

/// `view.phase`: initialized to `Thinking` for each opened/replayed transcript.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LiveStatus {
    pub phase: String,
}

impl Default for LiveStatus {
    fn default() -> Self {
        Self {
            phase: THINKING.to_string(),
        }
    }
}

impl LiveStatus {
    /// `replayTail` resets the phase before replaying history.
    pub fn reset(&mut self) {
        self.phase = THINKING.to_string();
    }

    /// `drawOpening`: when a busy opening has a `resuming` flag, choose the phase from it.
    pub fn for_opening(state: Option<&SessionState>) -> Self {
        let mut status = Self::default();
        if let Some(state) = state {
            if state.busy {
                if let Some(resuming) = state.extra.get("resuming") {
                    if !resuming.is_null() {
                        status.phase = if js_truthy(resuming) { RETRYING } else { THINKING }.to_string();
                    }
                }
            }
        }
        status
    }

    /// `working(phase)`: updates the phase only when it changes.
    pub fn working(&mut self, phase: &str) -> bool {
        if self.phase == phase {
            return false;
        }
        self.phase = phase.to_string();
        true
    }

    /// Phase changes caused by one live event in `showEvent`.
    pub fn apply_event(&mut self, kind: &str) -> bool {
        match kind {
            "turn_resume" | "retry" => self.working(RETRYING),
            "model_call" => {
                if self.phase != RETRYING {
                    self.working(THINKING)
                } else {
                    false
                }
            }
            "assistant" | "reasoning" | "tool_start" | "tool_end" | "retry_end"
            | "transport_notice" | "transport_fallback" | "user" | "tool" | "turn_end" => {
                self.working(THINKING)
            }
            "text" => {
                if self.phase != WRITING {
                    self.working(WRITING)
                } else {
                    false
                }
            }
            _ => false,
        }
    }

    /// `resumeTurn`: sets `Retrying…`; outside replay, a non-busy session becomes busy and not stopping.
    /// Returns whether the session state changed.
    pub fn resume_turn(&mut self, state: Option<&mut SessionState>, replaying: bool) -> bool {
        self.phase = RETRYING.to_string();
        if replaying {
            return false;
        }
        let Some(state) = state else { return false };
        if state.busy {
            return false;
        }
        state.busy = true;
        state.stopping = false;
        true
    }
}

fn js_truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(flag) => *flag,
        Value::Number(number) => number.as_f64().map(|n| n != 0.0 && !n.is_nan()).unwrap_or(false),
        Value::String(text) => !text.is_empty(),
        Value::Array(_) | Value::Object(_) => true,
    }
}

/// `toolDescription(args)`: collapse whitespace, trim and keep at most 120 characters.
pub fn tool_description(args: Option<&Value>) -> String {
    let Some(text) = args.and_then(|value| value.get("description")).and_then(Value::as_str) else {
        return String::new();
    };
    let collapsed = text.split_whitespace().collect::<Vec<_>>().join(" ");
    collapsed.chars().take(120).collect()
}

/// `waitingForAnswer`: any question with a truthy `wait` flag.
pub fn waiting_for_answer(state: Option<&SessionState>) -> bool {
    state
        .and_then(|state| state.questions.as_array())
        .map(|questions| {
            questions
                .iter()
                .any(|question| question.get("wait").map(js_truthy).unwrap_or(false))
        })
        .unwrap_or(false)
}

/// `liveIsModelText`: only a running step with a model-provided description owns the working line.
pub fn live_is_model_text(state: Option<&SessionState>, tool_args: Option<&Value>) -> bool {
    let stopping = state.map(|state| state.stopping).unwrap_or(false);
    !stopping && !waiting_for_answer(state) && !tool_description(tool_args).is_empty()
}

/// `liveLabel`: stopping, waiting answer, tool description or `Working`, then the phase.
pub fn live_label(
    state: Option<&SessionState>,
    tool_active: bool,
    tool_args: Option<&Value>,
    phase: &str,
) -> String {
    if state.map(|state| state.stopping).unwrap_or(false) {
        return STOPPING.to_string();
    }
    if waiting_for_answer(state) {
        return WAITING_ANSWER.to_string();
    }
    if tool_active {
        let description = tool_description(tool_args);
        return if description.is_empty() {
            WORKING.to_string()
        } else {
            description
        };
    }
    phase.to_string()
}

/// `tick`: the title needs a DOM update when either its label or `model-status` class changes.
pub fn tick_needs_update(
    previous_label: &str,
    previous_model: bool,
    next_label: &str,
    next_model: bool,
) -> bool {
    previous_label != next_label || previous_model != next_model
}

/// `tryAgain` button state: disabled and labelled `Retrying…` during the request, restored on failure.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TryAgainButton {
    pub disabled: bool,
    pub text: &'static str,
}

impl Default for TryAgainButton {
    fn default() -> Self {
        Self {
            disabled: false,
            text: "Try again",
        }
    }
}

impl TryAgainButton {
    /// Guard messages shown before the request starts.
    pub fn guard(state: Option<&SessionState>) -> Result<(), &'static str> {
        if state.map(|state| state.input_locked).unwrap_or(false) {
            return Err("Sending disabled");
        }
        if state.map(SessionState::at_work).unwrap_or(false) {
            return Err("this waits until the model is done");
        }
        Ok(())
    }

    pub fn start(&mut self) {
        self.disabled = true;
        self.text = RETRYING;
    }

    /// `catch`: restore the button even when the resume request fails.
    pub fn fail(&mut self) {
        self.disabled = false;
        self.text = "Try again";
    }
}

fn has_stage(state: Option<&SessionState>) -> bool {
    state
        .and_then(|state| state.workflow_stage.as_deref())
        .map(|stage| !stage.is_empty())
        .unwrap_or(false)
}

/// `isSendLocked`: manual input lock or an executed/archived workflow lock.
pub fn is_send_locked(state: Option<&SessionState>) -> bool {
    state
        .map(|state| state.input_locked || state.workflow_locked)
        .unwrap_or(false)
}

/// `draftLocked`: only a send lock inside a workflow stage disables drafting.
pub fn draft_locked(state: Option<&SessionState>) -> bool {
    is_send_locked(state) && has_stage(state)
}

/// The client-side `COMMANDS` table in `app.js`: exact, case-sensitive slash commands.
pub const CLIENT_COMMANDS: [&str; 19] = [
    "/new",
    "/model",
    "/effort",
    "/diff",
    "/undo",
    "/rewind",
    "/context",
    "/rename",
    "/export",
    "/copy",
    "/pin",
    "/archive",
    "/mcp",
    "/skills",
    "/add-dir",
    "/remove-dir",
    "/login",
    "/settings",
    "/help",
];

fn first_whitespace_token(text: &str) -> &str {
    if text.starts_with(char::is_whitespace) {
        return "";
    }
    text.split(|ch: char| ch.is_whitespace()).next().unwrap_or("")
}

/// `flowDraftOnly`: a busy workflow stage reserves the send button except for `/wait` when the
/// advertised commands include the builtin wait entry, `!!` shell commands, and client commands.
pub fn flow_draft_only(state: Option<&SessionState>, text: &str, commands: &[Value]) -> bool {
    let Some(state) = state else { return false };
    if !has_stage(Some(state)) || !state.busy {
        return false;
    }
    let command = first_whitespace_token(text);
    let wait_available = commands.iter().any(|entry| {
        entry.get("name").and_then(Value::as_str) == Some("wait")
            && entry.get("kind").and_then(Value::as_str) == Some("builtin")
    });
    if command.eq_ignore_ascii_case("/wait") && wait_available {
        return false;
    }
    !command.starts_with("!!") && !CLIENT_COMMANDS.iter().any(|name| *name == command)
}

/// `suggestions.js::hide` locked placeholder; `None` when sending is not locked.
pub fn locked_placeholder(state: Option<&SessionState>) -> Option<&'static str> {
    if !state.map(|state| state.input_locked).unwrap_or(false) {
        return None;
    }
    Some(if has_stage(state) {
        ARCHIVED_PLACEHOLDER
    } else {
        LOCKED_DRAFT_PLACEHOLDER
    })
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SendButton {
    pub stop: bool,
    pub stopping_class: bool,
    pub empty: bool,
    pub disabled: bool,
    pub title: String,
    pub aria: &'static str,
}

/// `drawSendButton(state, typed, reading, merging, savingMode, modKey, commands)`.
#[expect(clippy::too_many_arguments, reason = "mirrors drawSendButton inputs and view flags")]
pub fn send_button(
    state: Option<&SessionState>,
    text: &str,
    typed: bool,
    reading: bool,
    merging: bool,
    saving_mode: bool,
    mod_key: &str,
    commands: &[Value],
) -> SendButton {
    let busy = state.map(|state| state.busy).unwrap_or(false);
    let stopping = busy && state.map(|state| state.stopping).unwrap_or(false);
    let send_locked = is_send_locked(state);
    let flow_only = flow_draft_only(state, text, commands);
    let stop = busy && (!typed || send_locked || flow_only);
    let merging_here = !stop && merging;
    let disabled = if stop {
        stopping
    } else {
        send_locked || merging_here || saving_mode || reading
    };
    let title = if stop {
        if stopping {
            STOPPING.to_string()
        } else {
            "Stop (Esc)".to_string()
        }
    } else if send_locked {
        "Sending disabled".to_string()
    } else if merging_here {
        "Merge in progress. Wait for it to finish before sending.".to_string()
    } else if has_stage(state) && !state.map(|state| state.elsewhere).unwrap_or(false) {
        "Enter sends · Shift+Enter new line".to_string()
    } else if busy {
        if state.map(|state| state.steer).unwrap_or(false) {
            format!("Enter steers · {mod_key}Enter queues · Esc stops")
        } else {
            format!("Enter sends for the next step · {mod_key}Enter queues · Esc stops")
        }
    } else if state.map(|state| state.elsewhere).unwrap_or(false) {
        "The model works on this session elsewhere; send once it is done".to_string()
    } else {
        format!("Enter sends · {mod_key}Enter queues · Shift+Enter new line")
    };
    let aria = if stop {
        if stopping {
            STOPPING
        } else {
            "Stop"
        }
    } else {
        "Send"
    };
    SendButton {
        stop,
        stopping_class: stop && stopping,
        empty: !busy && !typed,
        disabled,
        title,
        aria,
    }
}

/// One question group in `questionForm`: `wait` marks the group holding up the turn, `pages`
/// is the number of question pages in DOM order.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct QuestionGroup {
    pub wait: bool,
    pub pages: usize,
    /// A late answer is locked while a workflow turn is working or sending is locked.
    pub locked: bool,
}

/// The exact saved snapshot of one unmounted question page.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct QuestionPageDraft {
    /// Selected radio index, or `-1` when the custom answer is used / nothing is selected.
    #[serde(default)]
    pub choice: i64,
    #[serde(default)]
    pub text: String,
}

/// One page of a question form backed by either a precise saved snapshot or a persisted draft.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct QuestionPageState {
    pub options: Vec<String>,
    pub checked: Option<usize>,
    pub custom: String,
}

impl QuestionPageState {
    /// `questionPage(q, index, draft, saved)`: a saved snapshot restores the exact choice index;
    /// otherwise a draft matches an option value exactly, falling back to the custom text field.
    pub fn restore(options: &[String], draft: Option<&str>, saved: Option<&QuestionPageDraft>) -> Self {
        if let Some(saved) = saved {
            if saved.choice >= 0 && (saved.choice as usize) < options.len() {
                return Self {
                    options: options.to_vec(),
                    checked: Some(saved.choice as usize),
                    custom: String::new(),
                };
            }
            return Self {
                options: options.to_vec(),
                checked: None,
                custom: saved.text.clone(),
            };
        }
        if let Some(draft) = draft {
            if let Some(index) = options.iter().position(|option| option == draft) {
                return Self {
                    options: options.to_vec(),
                    checked: Some(index),
                    custom: String::new(),
                };
            }
            return Self {
                options: options.to_vec(),
                checked: None,
                custom: draft.to_string(),
            };
        }
        Self {
            options: options.to_vec(),
            checked: None,
            custom: String::new(),
        }
    }

    pub fn choose(&mut self, index: Option<usize>) {
        self.checked = index;
        if index.is_some() {
            self.custom.clear();
        }
    }

    pub fn edit_custom(&mut self, text: &str) {
        self.custom = text.to_string();
        self.checked = None;
    }

    pub fn read(&self) -> String {
        if let Some(index) = self.checked {
            return self.options.get(index).cloned().unwrap_or_default();
        }
        self.custom.trim().to_string()
    }

    pub fn snapshot(&self) -> QuestionPageDraft {
        QuestionPageDraft {
            choice: self.checked.map(|index| index as i64).unwrap_or(-1),
            text: self.custom.clone(),
        }
    }
}

/// Tab-level storage for unmounted question drafts, keyed by session then request id.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct QuestionDraftStore {
    sessions: BTreeMap<String, BTreeMap<String, Vec<QuestionPageDraft>>>,
}

impl QuestionDraftStore {
    /// `form.keepDrafts()`: only groups edited in this tab are stored; an empty result does not
    /// clear a previous saved map for the session.
    pub fn keep_drafts(
        &mut self,
        session: &str,
        groups: &[(String, bool, Vec<QuestionPageDraft>)],
    ) {
        let mut drafts = BTreeMap::new();
        for (id, edited, pages) in groups {
            if *edited {
                drafts.insert(id.clone(), pages.clone());
            }
        }
        if !drafts.is_empty() {
            self.sessions.insert(session.to_string(), drafts);
        }
    }

    /// `questionDrafts.get(state.id); questionDrafts.delete(state.id)`.
    pub fn take(&mut self, session: &str) -> Option<BTreeMap<String, Vec<QuestionPageDraft>>> {
        self.sessions.remove(session)
    }

    pub fn peek(&self, session: &str) -> Option<&BTreeMap<String, Vec<QuestionPageDraft>>> {
        self.sessions.get(session)
    }
}

/// `const locked = !group.wait && state.workflow_stage && (atWork || isSendLocked())`.
pub fn question_group_locked(wait: bool, state: Option<&SessionState>) -> bool {
    !wait
        && state
            .map(|state| has_stage(Some(state)) && (state.at_work() || is_send_locked(Some(state))))
            .unwrap_or(false)
}

/// `questionForm.update` note: optional `Questions a–b · ` prefix plus the waiting/status text.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct QuestionNote {
    pub prefix: Option<String>,
    pub text: String,
}

impl QuestionNote {
    pub fn plain_text(&self) -> String {
        match &self.prefix {
            Some(prefix) => format!("{prefix}{}", self.text),
            None => self.text.clone(),
        }
    }
}

fn question_page_start(groups: &[QuestionGroup], index: usize) -> usize {
    groups[..index].iter().map(|group| group.pages).sum::<usize>() + 1
}

fn question_range(groups: &[QuestionGroup], index: usize) -> String {
    let start = question_page_start(groups, index);
    let end = start + groups[index].pages - 1;
    format!("{start}–{end}")
}

/// Waiting-group note from `questionForm.update`. `None` when `current_group` is invalid or empty.
/// `locked` comes from the current non-wait group; `send_locked` chooses the late-answer message.
pub fn question_note(
    groups: &[QuestionGroup],
    current_group: usize,
    busy: bool,
    send_locked: bool,
) -> Option<QuestionNote> {
    let current = groups.get(current_group)?;
    if current.pages == 0 {
        return None;
    }
    let total_pages: usize = groups.iter().map(|group| group.pages).sum();
    let separate = groups.len() > 1;
    let many = current.pages > 1;
    if current.wait {
        let text = if separate && many {
            format!("Waiting for answers {}", question_range(groups, current_group))
        } else {
            "Waiting for your answer.".to_string()
        };
        return Some(QuestionNote { prefix: None, text });
    }
    let prefix = (separate && many).then(|| format!("Questions {} · ", question_range(groups, current_group)));
    let waiting = groups.iter().position(|group| group.wait && group.pages > 0);
    let locked = current.locked;
    let text = match waiting {
        None if locked => if send_locked {
            "Sending disabled. You can still edit your draft.".to_string()
        } else {
            "You can edit your draft. Send it after this turn finishes or stops.".to_string()
        },
        None => {
            if busy {
                "Still working. Answer when you can.".to_string()
            } else {
                "Answer to continue from here.".to_string()
            }
        }
        Some(index) if groups[index].pages > 1 => {
            format!("Waiting for answers {}", question_range(groups, index))
        }
        Some(index) => {
            let number = question_page_start(groups, index);
            format!("Waiting for your answer ({number} / {total_pages})")
        }
    };
    Some(QuestionNote { prefix, text })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn phases_follow_events_and_working_dedupes() {
        let mut live = LiveStatus::default();
        assert_eq!(live.phase, THINKING);
        assert!(!live.working(THINKING));
        assert!(live.working(WRITING));
        assert_eq!(live.phase, WRITING);
        assert!(!live.apply_event("text"));
        assert_eq!(live.phase, WRITING);
        assert!(live.apply_event("turn_resume"));
        assert_eq!(live.phase, RETRYING);
        // model_call does not leave Retrying…, but retry sets it.
        assert!(!live.apply_event("model_call"));
        assert_eq!(live.phase, RETRYING);
        for kind in [
            "retry_end",
            "assistant",
            "reasoning",
            "tool_start",
            "tool_end",
            "transport_notice",
        ] {
            live.working(WRITING);
            assert!(live.apply_event(kind), "{kind}");
            assert_eq!(live.phase, THINKING);
        }
        live.working(WRITING);
        assert!(live.apply_event("retry"));
        assert_eq!(live.phase, RETRYING);
        assert!(live.apply_event("text"));
        assert_eq!(live.phase, WRITING);
        assert!(live.apply_event("user"));
        assert_eq!(live.phase, THINKING);
        live.working(RETRYING);
        // Still Retrying…, so model_call does not switch it back to Thinking.
        assert!(!live.apply_event("model_call"));
        assert_eq!(live.phase, RETRYING);
        live.working(THINKING);
        assert!(!live.apply_event("model_call"));
        let state = SessionState {
            busy: true,
            extra: [("resuming".to_string(), json!(true))].into_iter().collect(),
            ..Default::default()
        };
        assert_eq!(LiveStatus::for_opening(Some(&state)).phase, RETRYING);
        let state = SessionState {
            busy: true,
            extra: [("resuming".to_string(), json!(false))].into_iter().collect(),
            ..Default::default()
        };
        assert_eq!(LiveStatus::for_opening(Some(&state)).phase, THINKING);
    }

    #[test]
    fn live_labels_and_tick_track_model_status() {
        let args = json!({"description": "  run  tests\nnow  "});
        assert_eq!(tool_description(Some(&args)), "run tests now");
        let long = json!({"description": "a".repeat(140)});
        assert_eq!(tool_description(Some(&long)).chars().count(), 120);
        assert_eq!(tool_description(None), "");

        let mut state = SessionState {
            questions: json!([{"title": "q", "wait": true}]),
            ..Default::default()
        };
        assert!(waiting_for_answer(Some(&state)));
        assert_eq!(live_label(Some(&state), false, None, THINKING), WAITING_ANSWER);
        assert!(!live_is_model_text(Some(&state), Some(&args)));
        state.questions = json!([{"title": "q", "wait": false}]);
        assert!(!waiting_for_answer(Some(&state)));
        assert!(live_is_model_text(Some(&state), Some(&args)));
        assert_eq!(live_label(Some(&state), true, Some(&json!({})), THINKING), WORKING);
        assert_eq!(
            live_label(Some(&state), true, Some(&args), THINKING),
            "run tests now"
        );
        assert_eq!(live_label(Some(&state), false, None, WRITING), WRITING);
        state.stopping = true;
        assert_eq!(live_label(Some(&state), true, Some(&args), WRITING), STOPPING);
        assert!(!live_is_model_text(Some(&state), Some(&args)));
        assert!(tick_needs_update("Working", false, "Working", true));
        assert!(tick_needs_update("Working", true, "Writing", true));
        assert!(!tick_needs_update("Working", false, "Working", false));
    }

    #[test]
    fn resume_turn_and_try_again_restore_state() {
        let mut live = LiveStatus::default();
        let mut state = SessionState::default();
        assert!(live.resume_turn(Some(&mut state), false));
        assert_eq!(live.phase, RETRYING);
        assert!(state.busy);
        assert!(!state.stopping);
        state.stopping = true;
        assert!(!live.resume_turn(Some(&mut state), false));
        assert!(state.busy);
        assert!(state.stopping);
        let mut replay_state = SessionState::default();
        assert!(!live.resume_turn(Some(&mut replay_state), true));
        assert!(!replay_state.busy);

        let mut button = TryAgainButton::default();
        assert!(!button.disabled);
        assert_eq!(button.text, "Try again");
        button.start();
        assert!(button.disabled);
        assert_eq!(button.text, RETRYING);
        button.fail();
        assert!(!button.disabled);
        assert_eq!(button.text, "Try again");
        let locked = SessionState {
            input_locked: true,
            ..Default::default()
        };
        assert_eq!(TryAgainButton::guard(Some(&locked)), Err("Sending disabled"));
        let busy = SessionState {
            elsewhere: true,
            ..Default::default()
        };
        assert_eq!(
            TryAgainButton::guard(Some(&busy)),
            Err("this waits until the model is done")
        );
    }

    #[test]
    fn send_lock_flow_draft_and_button_state() {
        let commands = vec![
            json!({"name": "new", "kind": "builtin"}),
            json!({"name": "model", "kind": "builtin"}),
        ];
        let wait_commands = vec![
            json!({"name": "new", "kind": "builtin"}),
            json!({"name": "wait", "kind": "builtin"}),
        ];
        let mut state = SessionState {
            busy: true,
            workflow_stage: Some("running".into()),
            ..Default::default()
        };
        assert!(flow_draft_only(Some(&state), "draft text", &commands));
        // /wait is exempt only when the service actually advertises the builtin wait command.
        assert!(flow_draft_only(Some(&state), "/wait now", &commands));
        assert!(flow_draft_only(Some(&state), "/wait now", &[json!({"name": "wait", "kind": "skill"})]));
        assert!(!flow_draft_only(Some(&state), "/wait now", &wait_commands));
        assert!(!flow_draft_only(Some(&state), "/WAIT", &wait_commands));
        assert!(!flow_draft_only(Some(&state), "!!ls", &commands));
        assert!(!flow_draft_only(Some(&state), "/new topic", &commands));
        // Exact case-sensitive client command match, and a leading space leaves an empty first token.
        assert!(flow_draft_only(Some(&state), "/New", &commands));
        assert!(flow_draft_only(Some(&state), " /new", &commands));
        // /trim is no longer a client command.
        assert!(flow_draft_only(Some(&state), "/trim", &[json!({"name": "trim", "kind": "builtin"})]));
        state.busy = false;
        assert!(!flow_draft_only(Some(&state), "draft", &commands));
        state.busy = true;
        state.workflow_stage = None;
        assert!(!flow_draft_only(Some(&state), "draft", &commands));
        state.workflow_stage = Some("running".into());
        state.input_locked = true;
        assert!(is_send_locked(Some(&state)));
        assert!(draft_locked(Some(&state)));
        assert_eq!(
            locked_placeholder(Some(&state)),
            Some(ARCHIVED_PLACEHOLDER)
        );
        state.workflow_stage = None;
        assert!(!draft_locked(Some(&state)));
        assert_eq!(
            locked_placeholder(Some(&state)),
            Some(LOCKED_DRAFT_PLACEHOLDER)
        );

        // With text in a busy flow, the button stays Stop rather than sending.
        let busy_flow = SessionState {
            busy: true,
            workflow_stage: Some("running".into()),
            ..Default::default()
        };
        let button = send_button(
            Some(&busy_flow),
            "hello",
            true,
            false,
            false,
            false,
            "Ctrl+",
            &commands,
        );
        assert!(button.stop);
        assert_eq!(button.aria, "Stop");
        assert_eq!(button.title, "Stop (Esc)");
        assert!(!button.disabled);
        // A known command in the same flow goes through (disabled false, not stop).
        let button = send_button(
            Some(&busy_flow),
            "/new",
            true,
            false,
            false,
            false,
            "Ctrl+",
            &commands,
        );
        assert!(!button.stop);
        assert_eq!(button.aria, "Send");
        assert_eq!(button.title, "Enter sends · Shift+Enter new line");
        // Idle empty button and lock/merge titles.
        let idle = SessionState::default();
        let button = send_button(Some(&idle), "", false, false, false, false, "⌘", &commands);
        assert!(button.empty);
        assert_eq!(
            button.title,
            "Enter sends · ⌘Enter queues · Shift+Enter new line"
        );
        let stopping = SessionState {
            busy: true,
            stopping: true,
            ..Default::default()
        };
        let button = send_button(Some(&stopping), "", false, false, false, false, "⌘", &commands);
        assert!(button.stop && button.stopping_class && button.disabled);
        assert_eq!(button.title, STOPPING);
        let locked = SessionState {
            input_locked: true,
            ..Default::default()
        };
        let button = send_button(Some(&locked), "", false, false, false, false, "⌘", &commands);
        assert!(button.disabled);
        assert_eq!(button.title, "Sending disabled");
        let button = send_button(Some(&idle), "", false, true, true, false, "⌘", &commands);
        assert!(button.disabled);
        assert_eq!(
            button.title,
            "Merge in progress. Wait for it to finish before sending."
        );
        let button = send_button(Some(&idle), "", false, true, false, false, "⌘", &commands);
        assert!(button.disabled);
        assert!(button.title.starts_with("Enter sends"));
        let button = send_button(Some(&idle), "x", true, false, true, false, "⌘", &commands);
        assert!(button.disabled);
        assert!(button.title.starts_with("Merge in progress."));
    }

    #[test]
    fn question_note_matches_waiting_group_ranges_prefix_and_status() {
        let single_wait = [QuestionGroup { wait: true, pages: 1, locked: false }];
        assert_eq!(
            question_note(&single_wait, 0, false, false).unwrap().plain_text(),
            "Waiting for your answer."
        );
        let two = [QuestionGroup { wait: true, pages: 2, locked: false }];
        assert_eq!(
            question_note(&two, 0, false, false).unwrap().plain_text(),
            "Waiting for your answer."
        );
        let separate_wait_many = [
            QuestionGroup { wait: true, pages: 2, locked: false },
            QuestionGroup { wait: false, pages: 1, locked: false },
        ];
        assert_eq!(
            question_note(&separate_wait_many, 0, false, false).unwrap().plain_text(),
            "Waiting for answers 1–2"
        );
        let separate_single = [
            QuestionGroup { wait: true, pages: 1, locked: false },
            QuestionGroup { wait: false, pages: 1, locked: false },
        ];
        let note = question_note(&separate_single, 0, false, false).unwrap();
        assert_eq!(note.prefix, None);
        assert_eq!(note.text, "Waiting for your answer.");

        let single = [QuestionGroup { wait: false, pages: 1, locked: false }];
        assert_eq!(
            question_note(&single, 0, false, false).unwrap().plain_text(),
            "Answer to continue from here."
        );
        assert_eq!(
            question_note(&single, 0, true, false).unwrap().plain_text(),
            "Still working. Answer when you can."
        );

        let waiting_many = [
            QuestionGroup { wait: true, pages: 2, locked: false },
            QuestionGroup { wait: false, pages: 2, locked: false },
        ];
        let note = question_note(&waiting_many, 1, false, false).unwrap();
        assert_eq!(note.prefix.as_deref(), Some("Questions 3–4 · "));
        assert_eq!(note.text, "Waiting for answers 1–2");
        assert_eq!(note.plain_text(), "Questions 3–4 · Waiting for answers 1–2");

        let waiting_single = [
            QuestionGroup { wait: true, pages: 1, locked: false },
            QuestionGroup { wait: false, pages: 1, locked: false },
            QuestionGroup { wait: false, pages: 2, locked: false },
        ];
        let note = question_note(&waiting_single, 2, false, false).unwrap();
        assert_eq!(note.prefix.as_deref(), Some("Questions 3–4 · "));
        assert_eq!(note.text, "Waiting for your answer (1 / 4)");

        let many_groups_single_current = [
            QuestionGroup { wait: true, pages: 1, locked: false },
            QuestionGroup { wait: false, pages: 1, locked: false },
        ];
        let note = question_note(&many_groups_single_current, 1, true, false).unwrap();
        assert_eq!(note.prefix, None);
        assert_eq!(note.text, "Waiting for your answer (1 / 2)");

        assert_eq!(question_note(&[QuestionGroup { wait: false, pages: 0, locked: false }], 0, false, false), None);
        assert_eq!(question_note(&single, 1, false, false), None);
    }

    #[test]
    fn late_answer_lock_and_question_draft_roundtrip() {
        let working = SessionState {
            busy: true,
            workflow_stage: Some("running".into()),
            ..Default::default()
        };
        assert!(question_group_locked(false, Some(&working)));
        assert!(!question_group_locked(true, Some(&working)));
        assert!(!question_group_locked(false, None));
        let groups = [QuestionGroup { wait: false, pages: 1, locked: true }];
        assert_eq!(
            question_note(&groups, 0, false, true).unwrap().plain_text(),
            "Sending disabled. You can still edit your draft."
        );
        assert_eq!(
            question_note(&groups, 0, false, false).unwrap().plain_text(),
            "You can edit your draft. Send it after this turn finishes or stops."
        );
        // A waiting group still takes precedence over the locked note.
        let both = [
            QuestionGroup { wait: true, pages: 1, locked: false },
            QuestionGroup { wait: false, pages: 1, locked: true },
        ];
        assert_eq!(
            question_note(&both, 1, false, true).unwrap().plain_text(),
            "Waiting for your answer (1 / 2)"
        );

        let options = vec!["A".to_string(), "B".to_string()];
        // A saved snapshot restores the exact index even when the text matches another option.
        let saved = QuestionPageDraft { choice: 1, text: String::new() };
        let page = QuestionPageState::restore(&options, Some("A"), Some(&saved));
        assert_eq!(page.checked, Some(1));
        assert_eq!(page.read(), "B");
        assert_eq!(page.snapshot(), saved);
        // A draft matches by exact value; otherwise it fills the custom answer.
        let page = QuestionPageState::restore(&options, Some("B"), None);
        assert_eq!(page.checked, Some(1));
        let page = QuestionPageState::restore(&options, Some("other"), None);
        assert_eq!(page.checked, None);
        assert_eq!(page.custom, "other");
        assert_eq!(page.read(), "other");
        let mut page = page;
        page.choose(Some(0));
        assert_eq!(page.custom, "");
        page.edit_custom("typed ");
        assert_eq!(page.checked, None);
        assert_eq!(page.read(), "typed");
        assert_eq!(page.snapshot(), QuestionPageDraft { choice: -1, text: "typed ".into() });

        let mut store = QuestionDraftStore::default();
        store.keep_drafts(
            "s1",
            &[
                ("q1".into(), false, vec![QuestionPageDraft { choice: 0, text: String::new() }]),
                ("q2".into(), true, vec![QuestionPageDraft { choice: -1, text: "note".into() }]),
            ],
        );
        let drafts = store.take("s1").unwrap();
        assert!(!drafts.contains_key("q1"));
        assert_eq!(drafts["q2"][0].text, "note");
        assert!(store.take("s1").is_none());
        // An unedited form does not clear previously stored drafts.
        store.keep_drafts("s1", &[("q2".into(), true, vec![QuestionPageDraft::default()])]);
        store.keep_drafts("s1", &[("q2".into(), false, vec![])]);
        assert!(store.peek("s1").is_some());
    }
}
