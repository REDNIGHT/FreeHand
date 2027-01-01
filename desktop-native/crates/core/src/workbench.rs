//! Workbench data models: changed files and diffs, checkout selection, rewind, tasks, workflow lanes,
//! scheduler and terminal summaries. Endpoints stay in `api::Service`; this module is the pure model.

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::collections::BTreeMap;
use crate::model::{Overview, SessionState};

fn string_field(value: &Value, key: &str) -> String {
    value
        .get(key)
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string()
}

fn bool_field(value: &Value, key: &str, default: bool) -> bool {
    value.get(key).and_then(Value::as_bool).unwrap_or(default)
}

// ---- changes and diffs ----

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct ChangeFile {
    #[serde(default)]
    pub path: String,
    #[serde(default)]
    pub status: String,
    #[serde(default)]
    pub additions: u64,
    #[serde(default)]
    pub deletions: u64,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct ChangesState {
    #[serde(default)]
    pub files: Vec<ChangeFile>,
    #[serde(default)]
    pub commit: Option<String>,
    #[serde(default)]
    pub to: Option<String>,
    #[serde(default)]
    pub expected_cwd: Option<String>,
    #[serde(flatten)]
    pub extra: BTreeMap<String, Value>,
}

impl ChangesState {
    pub fn from_json(value: &Value) -> Self {
        let files = value
            .get("files")
            .and_then(Value::as_array)
            .map(|items| {
                items
                    .iter()
                    .map(|item| ChangeFile {
                        path: string_field(item, "path"),
                        status: string_field(item, "status"),
                        additions: item.get("additions").and_then(Value::as_u64).unwrap_or(0),
                        deletions: item.get("deletions").and_then(Value::as_u64).unwrap_or(0),
                    })
                    .collect()
            })
            .unwrap_or_default();
        Self {
            files,
            commit: value
                .get("commit")
                .and_then(Value::as_str)
                .map(str::to_string),
            to: value.get("to").and_then(Value::as_str).map(str::to_string),
            expected_cwd: value.get("cwd").and_then(Value::as_str).map(str::to_string),
            extra: BTreeMap::new(),
        }
    }

    pub fn is_clean(&self) -> bool {
        self.files.is_empty()
    }

    pub fn total_changes(&self) -> (u64, u64) {
        self.files.iter().fold((0, 0), |(add, del), file| {
            (add + file.additions, del + file.deletions)
        })
    }

    pub fn revert_payload(&self, paths: &[String], commit: bool) -> Value {
        let mut body = json!({"paths": paths, "commit": commit});
        if let Some(cwd) = &self.expected_cwd {
            body["expected_cwd"] = Value::String(cwd.clone());
        }
        body
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub enum DiffLine {
    FileHeader(String),
    Hunk(String),
    Context(String),
    Added(String),
    Removed(String),
}

/// Split a unified diff into lines the viewer can colour. No whitespace normalisation is applied.
pub fn parse_unified_diff(diff: &str) -> Vec<DiffLine> {
    let mut out = Vec::new();
    for line in diff.lines() {
        if line.starts_with("diff --git") || line.starts_with("+++ ") || line.starts_with("--- ") {
            out.push(DiffLine::FileHeader(line.to_string()));
        } else if line.starts_with("@@") {
            out.push(DiffLine::Hunk(line.to_string()));
        } else if let Some(rest) = line.strip_prefix('+') {
            out.push(DiffLine::Added(rest.to_string()));
        } else if let Some(rest) = line.strip_prefix('-') {
            out.push(DiffLine::Removed(rest.to_string()));
        } else if let Some(rest) = line.strip_prefix(' ') {
            out.push(DiffLine::Context(rest.to_string()));
        } else {
            out.push(DiffLine::Context(line.to_string()));
        }
    }
    out
}

// ---- checkout / worktree selection ----

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct CheckoutChoice {
    #[serde(default)]
    pub branch: String,
    #[serde(default)]
    pub worktree: Option<String>,
    #[serde(default)]
    pub source: Option<String>,
    #[serde(default)]
    pub current: bool,
}

impl CheckoutChoice {
    pub fn parse_list(value: &Value) -> Vec<Self> {
        let items = value
            .get("branches")
            .or_else(|| value.get("choices"))
            .or_else(|| value.get("worktrees"))
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default();
        items
            .iter()
            .map(|item| Self {
                branch: string_field(item, "branch").if_empty(|| string_field(item, "name")),
                worktree: item
                    .get("worktree")
                    .or_else(|| item.get("path"))
                    .and_then(Value::as_str)
                    .map(str::to_string),
                source: item
                    .get("source")
                    .and_then(Value::as_str)
                    .map(str::to_string),
                current: bool_field(item, "current", false),
            })
            .collect()
    }
}

trait IfEmpty {
    fn if_empty(self, f: impl FnOnce() -> String) -> String;
}

impl IfEmpty for String {
    fn if_empty(self, f: impl FnOnce() -> String) -> String {
        if self.is_empty() { f() } else { self }
    }
}

/// `POST /api/sessions` body for a new conversation.
///
/// The service reads the folder from `cwd` (or an explicit `"project": null` for no project); a `worktree`
/// value must be a checkout plan carrying an `action` key (the object `checkout-draft.js` builds).
pub fn create_session_payload(
    place: crate::api::Location<'_>,
    worktree: Option<&Value>,
    parent: Option<&str>,
    title: Option<&str>,
) -> Result<Value, String> {
    let mut body = json!({});
    match place {
        crate::api::Location::Default => {}
        crate::api::Location::NoProject => body["project"] = Value::Null,
        crate::api::Location::Cwd(cwd) => body["cwd"] = Value::String(cwd.to_string()),
    }
    if let Some(worktree) = worktree {
        if !worktree.is_object() || worktree.get("action").and_then(Value::as_str).is_none() {
            return Err("Invalid worktree.".into());
        }
        body["worktree"] = worktree.clone();
    }
    if let Some(parent) = parent {
        body["parent"] = Value::String(parent.to_string());
    }
    if let Some(title) = title.filter(|t| !t.trim().is_empty()) {
        body["title"] = Value::String(title.trim().to_string());
    }
    Ok(body)
}

/// Same body as `create_session_payload`, with the explicit first-message `picker` object.
pub fn create_session_payload_with_picker(
    place: crate::api::Location<'_>,
    worktree: Option<&Value>,
    parent: Option<&str>,
    title: Option<&str>,
    picker: Option<&Value>,
) -> Result<Value, String> {
    let mut body = create_session_payload(place, worktree, parent, title)?;
    if let Some(picker) = picker {
        body["picker"] = picker.clone();
    }
    Ok(body)
}

/// `picker` selection sent when creating a session from a draft (`app.js::send`):
/// `!view.session && view.overview?.connection ? {connection, models_scope, model} : null`.
pub fn session_picker_payload(overview: &Overview, state: Option<&SessionState>) -> Option<Value> {
    let overview_connection = overview
        .connection
        .as_deref()
        .filter(|connection| !connection.is_empty())?;
    let connection = match state {
        Some(state) => state
            .connection
            .as_deref()
            .filter(|connection| !connection.is_empty())
            .unwrap_or("current"),
        None => overview_connection,
    };
    let mut picker = serde_json::Map::new();
    picker.insert("connection".into(), Value::String(connection.to_string()));
    if let Some(state) = state {
        if let Some(scope) = state.extra.get("models_scope") {
            picker.insert("models_scope".into(), scope.clone());
        }
    } else if !overview.models_scope.is_null() {
        picker.insert("models_scope".into(), overview.models_scope.clone());
    }
    if let Some(model) = &overview.model {
        picker.insert("model".into(), Value::String(model.clone()));
    }
    Some(Value::Object(picker))
}

// ---- rewind ----

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RewindWhat {
    Conversation,
    Code,
    Both,
}

impl RewindWhat {
    pub fn as_str(self) -> &'static str {
        match self {
            RewindWhat::Conversation => "conversation",
            RewindWhat::Code => "code",
            RewindWhat::Both => "both",
        }
    }

    pub fn parse(value: &str) -> Option<Self> {
        match value {
            "conversation" | "chat" => Some(RewindWhat::Conversation),
            "code" => Some(RewindWhat::Code),
            "both" => Some(RewindWhat::Both),
            _ => None,
        }
    }
}

pub fn rewind_payload(n: u64, what: RewindWhat, force: bool, expected_cwd: Option<&str>) -> Value {
    let mut body = json!({"n": n, "what": what.as_str(), "force": force, "page": "recent"});
    if let Some(cwd) = expected_cwd {
        body["expected_cwd"] = Value::String(cwd.to_string());
    }
    body
}

// ---- task panel ----

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TaskStatus {
    Todo,
    InProgress,
    PendingConfirmation,
    Blocked,
    PendingReview,
    Completed,
    Paused,
    Cancelled,
}

impl TaskStatus {
    pub fn parse(value: &str) -> Option<Self> {
        Some(match value {
            "todo" => TaskStatus::Todo,
            "in_progress" => TaskStatus::InProgress,
            "pending_confirmation" => TaskStatus::PendingConfirmation,
            "blocked" => TaskStatus::Blocked,
            "pending_review" => TaskStatus::PendingReview,
            "completed" => TaskStatus::Completed,
            "paused" => TaskStatus::Paused,
            "cancelled" => TaskStatus::Cancelled,
            _ => return None,
        })
    }

    pub fn label(self) -> &'static str {
        match self {
            TaskStatus::Todo => "To do",
            TaskStatus::InProgress => "In progress",
            TaskStatus::PendingConfirmation => "Needs input",
            TaskStatus::Blocked => "Blocked",
            TaskStatus::PendingReview => "In review",
            TaskStatus::Completed => "Completed",
            TaskStatus::Paused => "Paused",
            TaskStatus::Cancelled => "Cancelled",
        }
    }

    pub fn is_open(self) -> bool {
        !matches!(self, TaskStatus::Completed | TaskStatus::Cancelled)
    }
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct TaskItem {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub status: String,
    #[serde(default)]
    pub notes: String,
}

impl TaskItem {
    pub fn status(&self) -> Option<TaskStatus> {
        TaskStatus::parse(&self.status)
    }

    pub fn parse_list(value: &Value) -> Vec<Self> {
        let items = value
            .get("tasks")
            .or_else(|| value.get("items"))
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default();
        items
            .iter()
            .map(|item| Self {
                id: string_field(item, "id"),
                title: string_field(item, "title"),
                status: string_field(item, "status"),
                notes: string_field(item, "notes"),
            })
            .collect()
    }

    pub fn counts(tasks: &[TaskItem]) -> BTreeMap<String, usize> {
        let mut counts = BTreeMap::new();
        for task in tasks {
            if let Some(status) = task.status() {
                *counts.entry(status.label().to_string()).or_insert(0) += 1;
            }
        }
        counts
    }
}

// ---- workflow lanes ----

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum FlowStage {
    Pinned,
    Prep,
    Queued,
    Running,
    Done,
    Stopped,
    Archive,
    Versions,
}

impl FlowStage {
    pub fn order(self) -> u8 {
        match self {
            FlowStage::Pinned => 0,
            FlowStage::Prep => 1,
            FlowStage::Queued => 2,
            FlowStage::Running => 3,
            FlowStage::Done => 4,
            FlowStage::Stopped => 5,
            FlowStage::Archive => 6,
            FlowStage::Versions => 7,
        }
    }

    pub fn label(self) -> &'static str {
        match self {
            FlowStage::Pinned => "Pinned tasks",
            FlowStage::Prep => "Prep",
            FlowStage::Queued => "Queue",
            FlowStage::Running => "Executing",
            FlowStage::Done => "Finished",
            FlowStage::Stopped => "Stopped",
            FlowStage::Archive => "Archive",
            FlowStage::Versions => "Versions",
        }
    }

    pub fn parse(value: &str) -> Option<Self> {
        Some(match value {
            "pinned" => FlowStage::Pinned,
            "prep" => FlowStage::Prep,
            "queued" => FlowStage::Queued,
            "running" => FlowStage::Running,
            "done" => FlowStage::Done,
            "stopped" => FlowStage::Stopped,
            "archive" => FlowStage::Archive,
            "versions" => FlowStage::Versions,
            _ => return None,
        })
    }
}

pub fn flow_stop_label(reason: &str) -> &'static str {
    match reason {
        "paused" => "Paused",
        "interrupted" => "Interrupted",
        "failed" => "Execution failed",
        "restart" => "Previous run unfinished",
        _ => "",
    }
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct FlowRow {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub stage: String,
    #[serde(default)]
    pub reason: String,
    #[serde(default)]
    pub pinned: bool,
    #[serde(default)]
    pub order: i64,
}

impl FlowRow {
    pub fn parse_list(value: &Value) -> Vec<Self> {
        let items = value
            .get("flows")
            .or_else(|| value.get("rows"))
            .cloned()
            .unwrap_or_else(|| value.clone());
        let array = if let Some(list) = items.as_array() {
            list.clone()
        } else {
            items
                .get("flows")
                .or_else(|| items.get("rows"))
                .and_then(Value::as_array)
                .cloned()
                .unwrap_or_default()
        };
        array
            .iter()
            .map(|item| Self {
                id: string_field(item, "id"),
                title: string_field(item, "title"),
                stage: string_field(item, "stage"),
                reason: string_field(item, "reason"),
                pinned: bool_field(item, "pinned", false),
                order: item.get("order").and_then(Value::as_i64).unwrap_or(0),
            })
            .collect()
    }

    pub fn flow_stage(&self) -> FlowStage {
        if self.pinned {
            return FlowStage::Pinned;
        }
        FlowStage::parse(&self.stage).unwrap_or(FlowStage::Prep)
    }
}

/// Lanes in stage order (prep, queued, running, done, stopped, archive, versions), preserving row order in a lane.
pub fn group_lanes(rows: &[FlowRow]) -> Vec<(FlowStage, Vec<FlowRow>)> {
    let mut lanes: BTreeMap<u8, (FlowStage, Vec<FlowRow>)> = BTreeMap::new();
    for row in rows {
        let stage = row.flow_stage();
        lanes
            .entry(stage.order())
            .or_insert_with(|| (stage, Vec::new()))
            .1
            .push(row.clone());
    }
    lanes.into_values().collect()
}

// ---- terminals / scheduler / bot ----

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct TerminalSummary {
    pub id: String,
    pub title: String,
    pub running: bool,
}

pub fn terminal_summaries(value: &Value) -> Vec<TerminalSummary> {
    let items = value
        .get("terminals")
        .or_else(|| value.get("items"))
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default();
    items
        .iter()
        .map(|item| TerminalSummary {
            id: string_field(item, "id"),
            title: string_field(item, "title"),
            running: bool_field(item, "running", false),
        })
        .collect()
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct ScheduledTask {
    pub id: String,
    pub name: String,
    pub schedule: String,
    pub enabled: bool,
}

pub fn scheduled_tasks(value: &Value) -> Vec<ScheduledTask> {
    let items = value
        .get("tasks")
        .or_else(|| value.get("jobs"))
        .or_else(|| value.get("items"))
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default();
    items
        .iter()
        .map(|item| ScheduledTask {
            id: string_field(item, "id").if_empty(|| string_field(item, "job_id")),
            name: string_field(item, "name").if_empty(|| string_field(item, "title")),
            schedule: string_field(item, "schedule").if_empty(|| string_field(item, "cron")),
            enabled: bool_field(item, "enabled", true),
        })
        .collect()
}

pub fn bot_enabled(value: &Value) -> bool {
    value
        .get("enabled")
        .and_then(Value::as_bool)
        .or_else(|| {
            value
                .get("state")
                .and_then(|s| s.get("enabled"))
                .and_then(Value::as_bool)
        })
        .unwrap_or(false)
}

/// Activity card text from `control.doing` (`workbench.js::doingText`).
pub fn doing_text(doing: Option<&Value>) -> &'static str {
    let Some(doing) = doing else {
        return "Working in another window";
    };
    match doing.get("kind").and_then(Value::as_str).unwrap_or("") {
        "thinking" => "Thinking",
        "writing" => "Writing",
        "retrying" => "Retrying…",
        "compacting" => "Compacting the context…",
        _ => "Working",
    }
}

/// Text and `model-status` flag for an activity card: a non-empty tool description
/// (`doing.label`) wins over the kind label and gets the shimmer model-status class.
pub fn doing_view(doing: Option<&Value>) -> (String, bool) {
    if let Some(label) = doing
        .and_then(|value| value.get("label"))
        .and_then(Value::as_str)
        .filter(|label| !label.is_empty())
    {
        return (label.to_string(), true);
    }
    (doing_text(doing).to_string(), false)
}

/// Complete the requested workbench panel state; unknown fields stay available for the display layer.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct WorkbenchState {
    #[serde(default)]
    pub changes: ChangesState,
    #[serde(default)]
    pub terminals: Vec<TerminalSummary>,
    #[serde(default)]
    pub tasks: Vec<TaskItem>,
    #[serde(default)]
    pub flows: Vec<FlowRow>,
    #[serde(default)]
    pub scheduled: Vec<ScheduledTask>,
    #[serde(default)]
    pub bot_enabled: bool,
}


// ---- worktree rows, branch-create and worktree-action helpers ----

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CheckoutActionButton {
    pub class: String,
    pub title: String,
    pub icon: &'static str,
}

/// `checkoutActions(kind, title, ...)`: the `{kind}-new` plus button and the `{kind}-cleanup` AI
/// Cleanup button.
pub fn checkout_actions(kind: &str, add_title: &str) -> [CheckoutActionButton; 2] {
    [
        CheckoutActionButton {
            class: format!("{kind}-new"),
            title: add_title.to_string(),
            icon: "plus",
        },
        CheckoutActionButton {
            class: format!("{kind}-cleanup"),
            title: "AI Cleanup".into(),
            icon: "skill",
        },
    ]
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WorktreeRemoval {
    pub operation: &'static str,
    pub label: &'static str,
    pub note: &'static str,
}

const HIDE_NOTE: &str = "Keep all files on disk. Verify and trust both folders before deleting.";
const HG_REMOVE_NOTE: &str = "Move this clean Share to the system Trash.";
const GIT_REMOVE_NOTE: &str = "Delete the clean working folder from disk. The branch and history are kept.";

/// `worktreeRemoval(data, tree)`: external unmanaged Hg Shares are only dismissed/unregistered;
/// managed Shares move to Trash and Git worktrees are removed from disk after a clean check.
pub fn worktree_removal(vcs: &str, tree: &Value) -> WorktreeRemoval {
    let hg = vcs == "hg";
    if hg && !js_truthy(tree.get("managed")) && !js_truthy(tree.get("canTrash")) {
        if js_truthy(tree.get("unregistered")) {
            return WorktreeRemoval {
                operation: "worktree-dismiss",
                label: "Remove from list",
                note: HIDE_NOTE,
            };
        }
        return WorktreeRemoval {
            operation: "worktree-forget",
            label: "Unregister",
            note: HIDE_NOTE,
        };
    }
    WorktreeRemoval {
        operation: "worktree-remove",
        label: "Remove",
        note: if hg { HG_REMOVE_NOTE } else { GIT_REMOVE_NOTE },
    }
}

/// The removal confirm dialog title: only the destructive `worktree-remove` asks "Remove worktree?";
/// Hg dismiss/forget keeps its button label as the dialog title.
pub fn worktree_removal_dialog_title(removal: &WorktreeRemoval, hg: bool) -> &'static str {
    let _ = hg;
    if removal.operation == "worktree-remove" {
        "Remove worktree?"
    } else {
        removal.label
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WorktreeRowView {
    pub class: String,
    pub title: String,
    pub path: String,
    pub current: bool,
    pub show_switch: bool,
    pub switch_disabled: bool,
    pub switch_icon: &'static str,
    pub switch_title: &'static str,
    pub show_open: bool,
    pub open_icon: &'static str,
    pub open_title: &'static str,
}

fn js_truthy(value: Option<&Value>) -> bool {
    crate::checkout::js_truthy(value)
}

/// `worktreeRow(data, tree, title, date, sid)`. The caller may pass the Hg panel's computed title;
/// otherwise the Git branch (or Detached HEAD) is used. `has_project` mirrors `view.state.project`
/// for the Git switch button's bare/prunable guard.
pub fn worktree_row(
    vcs: &str,
    root: &str,
    tree: &Value,
    supplied_title: Option<&str>,
    has_sid: bool,
    workflow_stage: bool,
    has_project: bool,
) -> WorktreeRowView {
    let hg = vcs == "hg";
    let path = tree.get("path").and_then(Value::as_str).unwrap_or("").to_string();
    let title = match supplied_title {
        Some(title) => title.to_string(),
        None => {
            let branch = tree.get("branch").and_then(Value::as_str).unwrap_or("");
            if branch.is_empty() {
                "Detached HEAD".to_string()
            } else {
                branch.to_string()
            }
        }
    };
    let current = has_sid && path == root;
    let error = js_truthy(tree.get("error"));
    let identity = js_truthy(tree.get("identity"));
    let unregistered = js_truthy(tree.get("unregistered"));
    let selectable = js_truthy(tree.get("selectable"));
    let needs_trust = js_truthy(tree.get("needsTrust"));
    let switchable = has_sid
        && !current
        && !workflow_stage
        && (!hg || (identity && (!unregistered || selectable || needs_trust)));
    let switch_disabled = !hg
        && (!has_project || tree.get("bare").is_some() || tree.get("prunable").is_some());
    let show_open = !hg || !error;
    WorktreeRowView {
        class: format!("card worktree-row {vcs}-worktree"),
        title,
        path,
        current,
        show_switch: switchable,
        switch_disabled,
        switch_icon: "switchRef",
        switch_title: "Switch worktree",
        show_open,
        open_icon: "folderOpen",
        open_title: "Open project",
    }
}

/// Git Worktrees tab removal disable rule: root/main checkout, bare or prunable worktrees, and
/// trees without an identity cannot be removed from the list.
pub fn git_worktree_remove_disabled(root: &str, main: &str, tree: &Value) -> bool {
    let path = tree.get("path").and_then(Value::as_str).unwrap_or("");
    path == root
        || path == main
        || tree.get("bare").is_some()
        || tree.get("prunable").is_some()
        || !js_truthy(tree.get("identity"))
}

/// Shared `worktreeAction` request body: session actions omit `folder`, project panel actions
/// include `folder: data.cwd`; `expected_cwd` is always sent.
pub fn worktree_action_body(cwd: &str, has_sid: bool, action: &str, extra: Option<&Value>) -> Value {
    let mut body = serde_json::Map::new();
    body.insert("action".into(), json!(action));
    body.insert("expected_cwd".into(), json!(cwd));
    if !has_sid {
        body.insert("folder".into(), json!(cwd));
    }
    if let Some(Value::Object(extra)) = extra {
        for (key, value) in extra {
            body.insert(key.clone(), value.clone());
        }
    }
    Value::Object(body)
}

/// `checkout commit` clears the stored draft only when it still equals the message that was sent.
pub fn commit_draft_should_clear(action: &str, sent_message: &str, stored_draft: Option<&str>) -> bool {
    action == "commit" && stored_draft == Some(sent_message)
}

/// `selectedPaths` in checkout changes: selecting nothing raises "Select files first."; unstaging a
/// staged rename also includes the original path so the old deletion is restored.
pub fn selected_paths<'a>(
    action: &str,
    files: &'a [Value],
    chosen: &[String],
) -> Result<Vec<&'a str>, &'static str> {
    if chosen.is_empty() {
        return Err("Select files first.");
    }
    let mut paths = Vec::new();
    for file in files {
        let path = file.get("path").and_then(Value::as_str).unwrap_or("");
        if !chosen.iter().any(|item| item == path) {
            continue;
        }
        if action == "unstage" && file.get("index").and_then(Value::as_str) == Some("R") {
            if let Some(from) = file.get("from").and_then(Value::as_str) {
                paths.push(from);
            }
        }
        paths.push(path);
    }
    Ok(paths)
}

#[derive(Debug, Clone, PartialEq)]
pub enum HgBranchCreatePlan {
    /// Empty name or the panel changed while the dialog was open.
    None,
    /// Refuse before opening the dialog (`merging`).
    Blocked(&'static str),
    /// The current branch has no commits yet: ask before replacing it.
    ConfirmReplace { detail: String, request: Value },
    /// Send `workbench/hg` with `{action:"branch-create", name, node, [replace], confirm:true}`.
    Request(Value),
}

/// Initial dialog fields for the Hg "New branch" askText prompt.
pub fn hg_branch_create_dialog() -> (&'static str, &'static str, &'static str) {
    (
        "New branch",
        "Create and switch with a first commit that includes no file changes. \
         An active bookmark follows the commit.",
        "Create",
    )
}

/// Client decision is only part of the contract; `hg_branch_create_guard` checks the server-side
/// revision/bookmark/pending-branch preconditions before any command runs.
pub fn hg_branch_create_plan(
    data: &Value,
    raw_input: &str,
    still_here: bool,
    replace_confirmed: bool,
) -> HgBranchCreatePlan {
    if js_truthy(data.get("merging")) {
        return HgBranchCreatePlan::Blocked("Finish the merge first.");
    }
    let name = raw_input.trim();
    if name.is_empty() || !still_here {
        return HgBranchCreatePlan::None;
    }
    let node = data.get("node").cloned().unwrap_or(Value::Null);
    let branch = data.get("branch").and_then(Value::as_str).unwrap_or("");
    let pending = js_truthy(data.get("new_branch"));
    let mut request = serde_json::Map::new();
    request.insert("action".into(), json!("branch-create"));
    request.insert("name".into(), json!(name));
    request.insert("node".into(), node);
    request.insert("confirm".into(), Value::Bool(true));
    if pending {
        if name == branch {
            return HgBranchCreatePlan::None;
        }
        if !replace_confirmed {
            return HgBranchCreatePlan::ConfirmReplace {
                detail: format!("{branch} has no commits yet. Replace it with {name}? Your files stay in place."),
                request: Value::Object(request),
            };
        }
        request.insert("replace".into(), json!(branch));
    }
    HgBranchCreatePlan::Request(Value::Object(request))
}

/// Toast shown after `branch-create` succeeds on the session still being viewed.
pub fn hg_branch_create_toast(name: &str) -> String {
    format!("Branch created: {name}")
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HgBranchCreateError {
    pub message: &'static str,
    pub status: u16,
}

const BRANCH_REVISION_CHANGED: &str = "Revision changed. Refresh first. 当前修订已变更，请刷新。";
const BRANCH_BOOKMARK_EXISTS: &str = "A bookmark already uses this name. 已有同名书签。";
const BRANCH_NAME_IN_USE: &str = "This branch name is already in use. 当前已使用该分支名。";
const BRANCH_REPLACE_CONFIRM: &str = "Confirm replacing the pending branch name. 请确认更换尚未提交的分支名称。";
const BRANCH_MERGE_FIRST: &str = "Finish the merge first. 请先完成当前合并。";

/// Server-side `hgflow.manage` guard for `branch-create`: the client must name the exact current
/// node, must not collide with an existing bookmark, must not reuse the pending branch name, and
/// must send the pending branch in `replace` exactly when the checkout is on a pending branch.
pub fn hg_branch_create_guard(
    here: &Value,
    data: &Value,
    bookmark_names: &[String],
    name_valid: bool,
) -> Result<Option<String>, HgBranchCreateError> {
    let fail = |message, status| Err(HgBranchCreateError { message, status });
    if !name_valid {
        return fail("Invalid name.", 400);
    }
    if js_truthy(here.get("merging")) {
        return fail(BRANCH_MERGE_FIRST, 409);
    }
    let here_node = here.get("node").and_then(Value::as_str).unwrap_or("");
    if data.get("node").and_then(Value::as_str) != Some(here_node) {
        return fail(BRANCH_REVISION_CHANGED, 409);
    }
    let name = data.get("name").and_then(Value::as_str).unwrap_or("");
    if bookmark_names.iter().any(|bookmark| bookmark == name) {
        return fail(BRANCH_BOOKMARK_EXISTS, 409);
    }
    let branch = here.get("branch").and_then(Value::as_str).unwrap_or("");
    let new_branch = js_truthy(here.get("new_branch"));
    if new_branch && name == branch {
        return fail(BRANCH_NAME_IN_USE, 409);
    }
    let pending = new_branch.then_some(branch);
    let replace = data.get("replace").and_then(Value::as_str);
    if replace != pending {
        return fail(BRANCH_REPLACE_CONFIRM, 409);
    }
    Ok(pending.map(str::to_string))
}

/// Hg commands run for `branch-create` and the rollback command when the empty first commit failed
/// after `hg branch` had already switched. `pending` is `Some(old_branch)` or `None` (`--clean`).
pub fn hg_branch_create_commands(name: &str, pending: Option<&str>) -> (Vec<Vec<String>>, Vec<String>) {
    let create = vec![
        vec!["branch".into(), "--".into(), name.to_string()],
        vec![
            "commit".into(),
            "--message".into(),
            format!("Create branch {name}"),
            "--exclude".into(),
            "glob:**".into(),
        ],
    ];
    let rollback = match pending {
        Some(branch) => vec!["branch".into(), "--".into(), branch.to_string()],
        None => vec!["branch".into(), "--clean".into()],
    };
    (create, rollback)
}

/// Actions handled by `hgshares.operate` after its generic confirmation guard: managed Share
/// verification covers switch/commit/branch-create/branch-close/merge-ref; address actions are
/// delegated to `remote_choices` or `hgremote`; everything else reaches `hgflow.operate`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HgSharesRoute {
    WorktreeAdd,
    WorktreeManage,
    RemoteConfigure,
    HgRemoteOperate,
    MainPathRemoteOperate,
    ManagedHgFlow,
    HgFlow,
}

pub fn hgshares_route(action: &str, managed: bool, main_paths: bool) -> HgSharesRoute {
    match action {
        "worktree-add" => HgSharesRoute::WorktreeAdd,
        "worktree-register" | "worktree-remove" | "worktree-forget" | "worktree-dismiss"
        | "worktree-hide" | "merge-back" => HgSharesRoute::WorktreeManage,
        "remote-select" | "remote-edit" => HgSharesRoute::RemoteConfigure,
        "push" | "pull" | "incoming" | "outgoing" => HgSharesRoute::HgRemoteOperate,
        _ if main_paths && matches!(action, "remote-add" | "remote-remove") => {
            HgSharesRoute::MainPathRemoteOperate
        }
        "switch" | "commit" | "branch-create" | "branch-close" | "merge-ref" if managed => {
            HgSharesRoute::ManagedHgFlow
        }
        _ => HgSharesRoute::HgFlow,
    }
}

/// `projectRemotes(body, data, current, refresh)` wrapper in `workbench.js`: the action is skipped
/// if the drawer moved, and the panel reloads only if it is still current after the action.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ProjectRemotesDispatch {
    pub send_action: bool,
    pub refresh_after: bool,
}

pub fn project_remotes_dispatch(current_before: bool, current_after: bool) -> ProjectRemotesDispatch {
    ProjectRemotesDispatch {
        send_action: current_before,
        refresh_after: current_before && current_after,
    }
}


/// `workbench.py` `git-summary` request: a session may request a visible tab only with the exact
/// current folder; the tab controls whether Git asks for PR info, whether Hg attaches remotePanel
/// and paths, and whether non-session responses attach Share locations.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct GitSummaryPlan {
    pub tab: String,
    pub wants_pr: bool,
    pub attach_remote_panel: bool,
    pub attach_hg_paths: bool,
    pub attach_locations: bool,
    pub occupancy_worktrees: bool,
}

pub fn git_summary_plan(
    vcs: &str,
    has_controller: bool,
    tab: &str,
    data_cwd: Option<&str>,
    cwd: &str,
    pr_param: Option<&str>,
) -> Result<GitSummaryPlan, &'static str> {
    let tab = if has_controller { tab } else { "" };
    if !tab.is_empty() && data_cwd != Some(cwd) {
        return Err("The working folder changed.");
    }
    let hg = vcs == "hg";
    Ok(GitSummaryPlan {
        tab: tab.to_string(),
        wants_pr: !hg && tab != "Remotes" && pr_param != Some("0"),
        attach_remote_panel: tab == "Remotes",
        attach_hg_paths: hg && tab == "Remotes",
        attach_locations: hg && !has_controller,
        occupancy_worktrees: tab == "Worktrees" && has_controller && !hg,
    })
}

/// `tab == "Worktrees"` occupancy uses session paths (`w.worktree`) for Git, while Hg locations
/// already yield `w.path`; both are collected into a single occupancy map by the server.
pub fn summary_occupancy_paths(vcs: &str, tab: &str, summary: &Value) -> Vec<String> {
    if tab != "Worktrees" {
        return Vec::new();
    }
    let key = if vcs == "hg" { "path" } else { "worktree" };
    summary
        .get("trees")
        .or_else(|| summary.get("worktrees"))
        .and_then(Value::as_array)
        .map(|rows| {
            rows.iter()
                .filter_map(|row| row.get(key).and_then(Value::as_str).map(str::to_string))
                .collect()
        })
        .unwrap_or_default()
}


// ---- Activity pagination / filters and connection sign-in state (P2-2) ----

pub const ACTIVITY_PAGE_SIZE: usize = 50;
pub const ACTIVITY_MORE_LABEL: &str = "More…";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ActivityFilter {
    Answers,
    Running,
    Failed,
    Unread,
    All,
}

impl ActivityFilter {
    pub const TABS: [(&'static str, &'static str, &'static str); 5] = [
        ("answers", "To answer", "questionCircle"),
        ("running", "Running", "running"),
        ("failed", "Failed", "failed"),
        ("unread", "Needs review", "inbox"),
        ("all", "All", "overview"),
    ];

    pub fn key(self) -> &'static str {
        match self {
            ActivityFilter::Answers => "answers",
            ActivityFilter::Running => "running",
            ActivityFilter::Failed => "failed",
            ActivityFilter::Unread => "unread",
            ActivityFilter::All => "all",
        }
    }

    pub fn from_key(key: &str) -> Option<Self> {
        Self::TABS.iter().find(|(k, _, _)| *k == key).map(|(k, _, _)| match *k {
            "answers" => ActivityFilter::Answers,
            "running" => ActivityFilter::Running,
            "failed" => ActivityFilter::Failed,
            "unread" => ActivityFilter::Unread,
            _ => ActivityFilter::All,
        })
    }
}

pub fn activity_reviewed_at(item: &Value, reviewed: &BTreeMap<String, f64>) -> f64 {
    let id = item.get("id").and_then(Value::as_str).unwrap_or("");
    if let Some(stamp) = reviewed.get(id) {
        return *stamp;
    }
    item.get("seen").and_then(Value::as_f64).unwrap_or(0.0)
}

pub fn activity_is_unread(item: &Value, reviewed: &BTreeMap<String, f64>) -> bool {
    let busy = bool_field(item, "busy", false);
    let updated = item.get("updated").and_then(Value::as_f64).unwrap_or(0.0);
    !busy && updated > activity_reviewed_at(item, reviewed) + 1.0
}

pub fn activity_is_failed(item: &Value) -> bool {
    !bool_field(item, "busy", false)
        && matches!(
            item.get("status").and_then(Value::as_str).unwrap_or(""),
            "error" | "failed" | "interrupted"
        )
}

pub fn activity_filter_matches(filter: ActivityFilter, item: &Value, reviewed: &BTreeMap<String, f64>) -> bool {
    let unread = activity_is_unread(item, reviewed);
    match filter {
        ActivityFilter::Answers => item.get("question_count").and_then(Value::as_u64).unwrap_or(0) > 0,
        ActivityFilter::Running => bool_field(item, "busy", false),
        ActivityFilter::Failed => activity_is_failed(item) && unread,
        ActivityFilter::Unread => unread,
        ActivityFilter::All => true,
    }
}

/// Default filter after a full load: answers if any question waits, otherwise unread when nothing is
/// running and something needs review, otherwise running.
pub fn activity_default_filter(items: &[Value], reviewed: &BTreeMap<String, f64>) -> ActivityFilter {
    let has = |filter| items.iter().any(|item| activity_filter_matches(filter, item, reviewed));
    if has(ActivityFilter::Answers) {
        ActivityFilter::Answers
    } else if !has(ActivityFilter::Running) && has(ActivityFilter::Unread) {
        ActivityFilter::Unread
    } else {
        ActivityFilter::Running
    }
}

/// `tasks` tab state: 50-per-page limit, filter changes reset the limit, More… appends another page;
/// marking reviewed only redraws, keeping the current limit/filter.
#[derive(Debug, Clone)]
pub struct ActivityPager {
    pub filter: ActivityFilter,
    pub limit: usize,
    items: Vec<Value>,
    reviewed: BTreeMap<String, f64>,
}

impl ActivityPager {
    pub fn new() -> Self {
        ActivityPager {
            filter: ActivityFilter::Running,
            limit: ACTIVITY_PAGE_SIZE,
            items: Vec::new(),
            reviewed: BTreeMap::new(),
        }
    }

    /// First load chooses the default filter; later refreshes keep the current filter (except
    /// `answers` when no answers remain, which re-picks the default).
    pub fn load(&mut self, items: Vec<Value>, first: bool) {
        let answers = items
            .iter()
            .any(|item| activity_filter_matches(ActivityFilter::Answers, item, &self.reviewed));
        if first || (self.filter == ActivityFilter::Answers && !answers) {
            self.filter = activity_default_filter(&items, &self.reviewed);
        }
        self.items = items;
    }

    pub fn set_filter(&mut self, filter: ActivityFilter) {
        if self.filter != filter {
            self.filter = filter;
            self.limit = ACTIVITY_PAGE_SIZE;
        }
    }

    pub fn matches(&self) -> Vec<&Value> {
        self.items
            .iter()
            .filter(|item| activity_filter_matches(self.filter, item, &self.reviewed))
            .collect()
    }

    pub fn visible(&self) -> Vec<&Value> {
        self.matches().into_iter().take(self.limit).collect()
    }

    pub fn more_hidden(&self) -> bool {
        self.matches().len() <= self.limit
    }

    pub fn load_more(&mut self) {
        self.limit += ACTIVITY_PAGE_SIZE;
    }

    pub fn review(&mut self, ids: &[String], stamp: f64) {
        for id in ids {
            self.reviewed.insert(id.clone(), stamp);
        }
    }

    pub fn reviewed(&self) -> &BTreeMap<String, f64> {
        &self.reviewed
    }
}

impl Default for ActivityPager {
    fn default() -> Self {
        Self::new()
    }
}

/// `activityRows(view.overview)`: project sessions in order, then pinned, then activity.
pub fn activity_rows(overview: &Value) -> Vec<Value> {
    let mut rows = Vec::new();
    for project in overview.get("projects").and_then(Value::as_array).into_iter().flatten() {
        if let Some(sessions) = project.get("sessions").and_then(Value::as_array) {
            rows.extend(sessions.iter().cloned());
        }
    }
    for key in ["pinned", "activity"] {
        if let Some(items) = overview.get(key).and_then(Value::as_array) {
            rows.extend(items.iter().cloned());
        }
    }
    rows
}

#[derive(Debug, Clone, PartialEq)]
pub struct ActivityPreviewRow {
    pub item: Value,
    pub busy: bool,
    pub question_count: u64,
}

/// Sidebar preview before the first `/api/workbench/tasks` load: rows known to be busy or have
/// open questions, using live questions for the open session; sorted answers-first by caller's
/// filter (`answers` when any, otherwise `running`).
pub fn activity_preview(
    overview: &Value,
    live_session: Option<&str>,
    live_questions: Option<u64>,
) -> (ActivityFilter, Vec<ActivityPreviewRow>) {
    let mut rows = Vec::new();
    for row in activity_rows(overview) {
        let id = row.get("id").and_then(Value::as_str).unwrap_or("");
        let busy = bool_field(&row, "busy", false);
        let live = live_session == Some(id);
        let question_count = if live {
            live_questions.unwrap_or(0)
        } else {
            row.get("question_count").and_then(Value::as_u64).unwrap_or(0)
        };
        if busy || question_count > 0 {
            rows.push(ActivityPreviewRow { item: row, busy, question_count });
        }
    }
    let filter = if rows.iter().any(|row| row.question_count > 0) {
        ActivityFilter::Answers
    } else {
        ActivityFilter::Running
    };
    (filter, rows)
}

/// The Card fill for preview rows uses `since = asked` and `doing = {kind:"working"}`.
pub fn activity_preview_fill(row: &Value) -> Value {
    let mut out = row.clone();
    if let Some(map) = out.as_object_mut() {
        map.insert("since".into(), map.get("asked").cloned().unwrap_or(Value::Null));
        map.insert("doing".into(), json!({"kind": "working"}));
    }
    out
}

/// `++tick % 3 === 0 && !refreshing` poll gate; caller must clear `refreshing` in `finally`.
pub fn activity_poll_due(tick: &mut u64, refreshing: &mut bool) -> bool {
    *tick += 1;
    if *tick % 3 == 0 && !*refreshing {
        *refreshing = true;
        true
    } else {
        false
    }
}

/// `connectionService(p, presets)`: gateways keep their own mark; otherwise exact preset id wins,
/// then api_base + provider (default `openai-responses`) + chatgpt auth equality (excluding custom).
pub fn connection_service<'a>(panel: &Value, presets: &'a [Value]) -> Option<&'a Value> {
    let config = panel.get("config");
    if config.and_then(|c| c.get("gateway")).is_some_and(|v| crate::checkout::js_truthy(Some(v))) {
        return None;
    }
    let preset_id = panel.get("preset").and_then(Value::as_str).unwrap_or("");
    if let Some(found) = presets
        .iter()
        .find(|preset| preset.get("id").and_then(Value::as_str) == Some(preset_id))
    {
        return Some(found);
    }
    let api_base = config.and_then(|c| c.get("api_base")).and_then(Value::as_str).unwrap_or("");
    let provider = config
        .and_then(|c| c.get("provider"))
        .and_then(Value::as_str)
        .filter(|value| !value.is_empty())
        .unwrap_or("openai-responses");
    let chatgpt = config.and_then(|c| c.get("auth")).and_then(Value::as_str) == Some("chatgpt");
    presets.iter().find(|preset| {
        preset.get("id").and_then(Value::as_str) != Some("custom")
            && preset
                .get("config")
                .and_then(|c| c.get("api_base"))
                .and_then(Value::as_str)
                .unwrap_or("")
                == api_base
            && preset
                .get("config")
                .and_then(|c| c.get("provider"))
                .and_then(Value::as_str)
                == Some(provider)
            && (preset.get("config").and_then(|c| c.get("auth")).and_then(Value::as_str) == Some("chatgpt"))
                == chatgpt
    })
}

/// Settings preset display order: chatgpt first, the remaining branded presets, then local/custom.
pub fn ordered_connection_presets(presets: &[Value]) -> Vec<Value> {
    let mut out = Vec::new();
    let push_matching = |out: &mut Vec<Value>, pred: &dyn Fn(&str) -> bool| {
        for preset in presets {
            let id = preset.get("id").and_then(Value::as_str).unwrap_or("");
            if pred(id) && !out.iter().any(|item: &Value| item.get("id") == Some(&json!(id))) {
                out.push(preset.clone());
            }
        }
    };
    push_matching(&mut out, &|id| id == "chatgpt");
    push_matching(&mut out, &|id| !matches!(id, "chatgpt" | "custom" | "ollama" | "lmstudio"));
    for id in ["ollama", "lmstudio", "custom"] {
        push_matching(&mut out, &|candidate| candidate == id);
    }
    out
}

/// `state(p)`: (tone, label) for credential readiness.
pub fn connection_state(panel: &Value, presets: &[Value]) -> (&'static str, &'static str) {
    if panel
        .get("credential")
        .and_then(|c| c.get("ready"))
        .is_some_and(|v| crate::checkout::js_truthy(Some(v)))
    {
        return ("ok", "Ready");
    }
    let provider = panel.get("config").and_then(|c| c.get("provider")).and_then(Value::as_str);
    let auth = panel.get("config").and_then(|c| c.get("auth")).and_then(Value::as_str);
    let service_chatgpt = connection_service(panel, presets)
        .and_then(|service| service.get("id"))
        .and_then(Value::as_str)
        == Some("chatgpt");
    if provider == Some("copilot") || auth == Some("chatgpt") || service_chatgpt {
        ("warn", "Needs you to sign in")
    } else if auth == Some("google") {
        ("warn", "Needs you to sign in")
    } else {
        ("warn", "Needs an API key")
    }
}

/// First unfinished non-custom connection of a preset (new install's own connection is finished, not
/// doubled). Returns its id.
pub fn unfinished_connection_id(items: &[Value], presets: &[Value], preset_id: &str) -> Option<String> {
    if preset_id == "custom" {
        return None;
    }
    items.iter().find_map(|item| {
        let service = connection_service(item, presets)?;
        if service.get("id").and_then(Value::as_str) != Some(preset_id) {
            return None;
        }
        let ready = item
            .get("credential")
            .and_then(|c| c.get("ready"))
            .is_some_and(|v| crate::checkout::js_truthy(Some(v)));
        if ready {
            None
        } else {
            item.get("id").and_then(Value::as_str).map(str::to_string)
        }
    })
}

/// POST `connection` body for saving a connection: an unfinished existing service reuses its id,
/// name and stored config while applying the new preset config; key trim empty becomes null.
pub fn connection_save_payload(
    unfinished: Option<&Value>,
    name: &str,
    config: &Value,
    key: &str,
    default: bool,
) -> Value {
    let key = if key.trim().is_empty() { Value::Null } else { json!(key.trim()) };
    match unfinished {
        Some(item) => {
            let mut body = serde_json::Map::new();
            body.insert("id".into(), item.get("id").cloned().unwrap_or(Value::Null));
            body.insert("name".into(), item.get("name").cloned().unwrap_or(Value::Null));
            body.insert("config".into(), item.get("config").cloned().unwrap_or(Value::Null));
            body.insert("preset".into(), config.clone());
            body.insert("key".into(), key);
            body.insert("default".into(), Value::Bool(default));
            Value::Object(body)
        }
        None => json!({"name": name, "config": config, "key": key, "default": default}),
    }
}

pub const SIGNIN_DEFAULT_SERVICE: &str = "chatgpt";

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct SignInGate {
    version: u64,
    alive: bool,
}

impl SignInGate {
    pub fn new(alive: bool) -> Self {
        SignInGate { version: 0, alive }
    }

    pub fn begin(&mut self) -> u64 {
        self.version += 1;
        self.version
    }

    pub fn cancel(&mut self) {
        self.version += 1;
    }

    pub fn current(&self, version: u64) -> bool {
        self.alive && version == self.version
    }

    pub fn set_alive(&mut self, alive: bool) {
        self.alive = alive;
    }
}

/// Consent prompt decision: accepting while still current re-enters sign-in with `agreed=true`
/// (and must not start a second poller before this await returns); cancelling/stale does nothing.
pub fn signin_after_consent(accepted: bool, gate: &SignInGate, version: u64) -> Option<bool> {
    (accepted && gate.current(version)).then_some(true)
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SignInPoll {
    OpenUrl(String),
    Failed(String),
    Waiting,
    Complete,
}

/// One polling tick of `/api/login` signin state: open the URL once, surface errors, wait otherwise.
pub fn signin_poll_step(signin: &Value, opened: &mut bool) -> SignInPoll {
    if let Some(error) = signin.get("error").and_then(Value::as_str).filter(|e| !e.is_empty()) {
        return SignInPoll::Failed(error.to_string());
    }
    if let Some(url) = signin.get("url").and_then(Value::as_str).filter(|u| !u.is_empty()) {
        if !*opened {
            *opened = true;
            return SignInPoll::OpenUrl(url.to_string());
        }
    }
    if signin.get("done").is_some_and(|v| crate::checkout::js_truthy(Some(v))) {
        SignInPoll::Complete
    } else {
        SignInPoll::Waiting
    }
}

// ---- Workflow checkout write lock and workbench panel lock model (P1-2) ----

pub const WORKFLOW_LOCK_HINT: &str = "Workflow running. Pause it to change this worktree.";
pub const WORKFLOW_LOCK_HINT_ZH: &str = "工作流运行中，暂停后可修改此工作树。";

/// Actions on a worktree that must be refused while a workflow owns that checkout.
pub const CHECKOUT_WRITE_ACTIONS: [&str; 19] = [
    "stage", "unstage", "discard", "resolve-file", "stash", "stash-pop", "add", "commit",
    "commit-all", "commit-push", "merge", "merge-ref", "switch", "branch", "branch-create",
    "branch-close", "bookmark-activate", "bookmark-deactivate", "create-pr",
];

/// `workbench.py::check_checkout_write(root)` guard decision.
pub fn check_checkout_write(workflow_active: bool) -> Result<(), &'static str> {
    if workflow_active {
        Err(crate::workflow::CHECKOUT_WRITE_ERROR)
    } else {
        Ok(())
    }
}

/// Whether a `action == "git"` request operation touches the worktree and needs the write guard.
/// `create-pr` only writes when it carries a commit message; `pull` is guarded for Git (Hg uses
/// `merge-back` instead); `merge-back` is guarded for Hg.
pub fn git_operation_requires_checkout_write(
    operation: &str,
    has_message: bool,
    is_hg: bool,
) -> bool {
    if CHECKOUT_WRITE_ACTIONS.contains(&operation) && operation != "create-pr" {
        return true;
    }
    (operation == "create-pr" && has_message)
        || (operation == "pull" && !is_hg)
        || (operation == "merge-back" && is_hg)
}

/// Switching a single conversation's worktree is forbidden while it belongs to a flow.
pub fn flow_checkout_change_guard(workflow_stage: Option<&str>) -> Result<(), &'static str> {
    if workflow_stage.is_some_and(|stage| !stage.is_empty()) {
        Err(crate::workflow::FLOW_CHECKOUT)
    } else {
        Ok(())
    }
}

/// `worktree-snapshot` response: only a controller snapshot with a root gets `workflow_active`.
pub fn snapshot_workflow_active(
    has_controller: bool,
    root: Option<&str>,
    uses_worktree: impl FnOnce(&str) -> bool,
) -> Option<bool> {
    if !has_controller {
        return None;
    }
    root.filter(|root| !root.is_empty()).map(uses_worktree)
}

/// `git-summary` response: when the request carries a tab and the result has a root, `describe()`
/// attaches `workflow_active` using the workflow's active checkout check.
pub fn summary_workflow_active(
    tab: &str,
    root: Option<&str>,
    uses_worktree: impl FnOnce(&str) -> bool,
) -> Option<bool> {
    if tab.is_empty() {
        return None;
    }
    root.filter(|root| !root.is_empty()).map(uses_worktree)
}

/// Attach `workflow_active` to a snapshot/summary object when present.
pub fn attach_workflow_active(mut result: Value, active: Option<bool>) -> Value {
    if let (Some(active), Some(object)) = (active, result.as_object_mut()) {
        object.insert("workflow_active".into(), Value::Bool(active));
    }
    result
}

/// Refresh input: `data.workflow_active ?? (tab === 'Worktrees' && !!panel.locked)`.
pub fn workbench_workflow_active(data_value: Option<bool>, tab_is_worktrees: bool, panel_locked: bool) -> bool {
    data_value.unwrap_or(tab_is_worktrees && panel_locked)
}

/// Output of `panel.workflowCheckout(path, running)` when the effective lock changes.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WorkflowCheckoutUi {
    pub locked: bool,
    pub close_menu: bool,
    pub show_hint: bool,
    pub hint_en: &'static str,
    pub hint_zh: &'static str,
    pub disable_checkout_write: bool,
    pub disable_git_selection: bool,
    pub disable_git_commit: bool,
    pub workflow_locked_class: bool,
}

/// Panel lock state machine. `update` only takes effect when `has_sid && root === path`;
/// otherwise the panel is unlocked. A state change closes the menu and inserts/removes the hint.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct WorkflowCheckoutPanel {
    pub locked: bool,
}

impl WorkflowCheckoutPanel {
    pub fn update(&mut self, has_sid: bool, root_matches_path: bool, running: bool) -> Option<WorkflowCheckoutUi> {
        let next = has_sid && root_matches_path && running;
        if next == self.locked {
            return None;
        }
        self.locked = next;
        Some(WorkflowCheckoutUi {
            locked: next,
            close_menu: true,
            show_hint: next,
            hint_en: WORKFLOW_LOCK_HINT,
            hint_zh: WORKFLOW_LOCK_HINT_ZH,
            disable_checkout_write: next,
            disable_git_selection: next,
            disable_git_commit: next,
            workflow_locked_class: next,
        })
    }

    /// `bindButton` finally: restore disabled from the workflow-locked class, not `false`.
    pub fn bind_button_settled_disabled(&self, has_workflow_locked_class: bool) -> bool {
        has_workflow_locked_class
    }

    /// A conflict pause notice refreshes the Changes tab even when the lock state did not change.
    pub fn conflict_refreshes_changes(&self, conflict: bool, tab: &str) -> bool {
        conflict && tab == "Changes"
    }

    /// Git operation menu entries disabled while locked.
    pub fn git_menu_action_disabled(&self, action: &str) -> bool {
        self.locked && matches!(action, "pull" | "stash" | "stash-pop")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn changes_parse_totals_and_revert_payload() {
        let state = ChangesState::from_json(&json!({
            "files": [
                {"path": "a.rs", "status": "M", "additions": 3, "deletions": 1},
                {"path": "b.rs", "status": "A", "additions": 10, "deletions": 0}
            ],
            "commit": "abc",
            "cwd": "/repo"
        }));
        assert!(!state.is_clean());
        assert_eq!(state.total_changes(), (13, 1));
        let payload = state.revert_payload(&["a.rs".into()], true);
        assert_eq!(payload["paths"][0], "a.rs");
        assert_eq!(payload["commit"], true);
        assert_eq!(payload["expected_cwd"], "/repo");
        assert!(ChangesState::from_json(&json!({"files": []})).is_clean());
    }

    #[test]
    fn unified_diff_lines_keep_kinds() {
        let lines = parse_unified_diff("--- a/x\n+++ b/x\n@@ -1 +1 @@\n-old\n+new\n same");
        assert!(matches!(lines[0], DiffLine::FileHeader(_)));
        assert!(matches!(&lines[2], DiffLine::Hunk(h) if h.starts_with("@@")));
        assert_eq!(lines[3], DiffLine::Removed("old".into()));
        assert_eq!(lines[4], DiffLine::Added("new".into()));
        assert_eq!(lines[5], DiffLine::Context("same".into()));
    }

    #[test]
    fn checkout_payload_and_rewind_payload() {
        let plan = json!({"action": "create", "branch": "feat", "path": "/repo-wt"});
        let payload = create_session_payload(
            crate::api::Location::Cwd("/repo"),
            Some(&plan),
            Some("parent"),
            Some(" Task "),
        )
        .unwrap();
        assert_eq!(payload["cwd"], "/repo");
        assert_eq!(payload["worktree"]["action"], "create");
        assert_eq!(payload["worktree"]["branch"], "feat");
        assert_eq!(payload["parent"], "parent");
        assert_eq!(payload["title"], "Task");
        assert_eq!(
            create_session_payload(crate::api::Location::NoProject, None, None, Some("  "))
                .unwrap(),
            json!({"project": null})
        );
        assert_eq!(
            create_session_payload(crate::api::Location::Default, None, None, None).unwrap(),
            json!({})
        );
        assert!(
            create_session_payload(
                crate::api::Location::Cwd("/repo"),
                Some(&json!({"branch": "x"})),
                None,
                None
            )
            .is_err()
        );

        let rewind = rewind_payload(3, RewindWhat::Both, false, Some("/repo"));
        assert_eq!(rewind["n"], 3);
        assert_eq!(rewind["what"], "both");
        assert_eq!(rewind["page"], "recent");
        assert_eq!(rewind["expected_cwd"], "/repo");
        assert_eq!(RewindWhat::parse("code"), Some(RewindWhat::Code));
        assert_eq!(RewindWhat::parse("nope"), None);
    }

    #[test]
    fn task_status_labels_and_parse() {
        let tasks = TaskItem::parse_list(&json!({"tasks": [
            {"id": "1", "title": "A", "status": "in_progress"},
            {"id": "2", "title": "B", "status": "completed"},
            {"id": "3", "title": "C", "status": "weird"}
        ]}));
        assert_eq!(tasks.len(), 3);
        assert_eq!(tasks[0].status(), Some(TaskStatus::InProgress));
        assert!(tasks[0].status().unwrap().is_open());
        assert!(!tasks[1].status().unwrap().is_open());
        assert_eq!(tasks[2].status(), None);
        assert_eq!(TaskStatus::PendingConfirmation.label(), "Needs input");
    }

    #[test]
    fn workflow_groups_into_stage_order() {
        let rows = FlowRow::parse_list(&json!({"flows": [
            {"id": "a", "title": "A", "stage": "done"},
            {"id": "b", "title": "B", "stage": "running"},
            {"id": "c", "title": "C", "stage": "queued"},
            {"id": "d", "title": "D", "stage": "prep"},
            {"id": "e", "title": "E", "stage": "prep", "pinned": true},
            {"id": "f", "title": "F", "stage": "stopped", "reason": "failed"}
        ]}));
        let lanes = group_lanes(&rows);
        let stages: Vec<FlowStage> = lanes.iter().map(|(stage, _)| *stage).collect();
        assert_eq!(
            stages,
            vec![
                FlowStage::Pinned,
                FlowStage::Prep,
                FlowStage::Queued,
                FlowStage::Running,
                FlowStage::Done,
                FlowStage::Stopped
            ]
        );
        assert_eq!(lanes[1].1.len(), 1);
        assert_eq!(flow_stop_label(&rows[5].reason), "Execution failed");
        assert_eq!(rows[4].flow_stage(), FlowStage::Pinned);
    }

    #[test]
    fn terminal_scheduler_and_bot_shapes() {
        let terminals = terminal_summaries(
            &json!({"terminals": [{"id": "t1", "title": "shell", "running": true}]}),
        );
        assert_eq!(terminals[0].running, true);
        let tasks = scheduled_tasks(
            &json!({"tasks": [{"job_id": "j1", "title": "nightly", "cron": "0 2 * * *"}]}),
        );
        assert_eq!(tasks[0].id, "j1");
        assert_eq!(tasks[0].name, "nightly");
        assert!(tasks[0].enabled);
        assert!(bot_enabled(&json!({"state": {"enabled": true}})));
        assert!(!bot_enabled(&json!({})));
    }

    #[test]
    fn session_picker_and_create_payload_with_picker() {
        let overview: Overview = serde_json::from_value(json!({
            "connection": "work", "model": "gpt-5", "models_scope": {"mode": "all"}
        }))
        .unwrap();
        assert_eq!(
            session_picker_payload(&overview, None),
            Some(json!({
                "connection": "work",
                "models_scope": {"mode": "all"},
                "model": "gpt-5"
            }))
        );
        let no_connection: Overview = serde_json::from_value(json!({})).unwrap();
        assert_eq!(session_picker_payload(&no_connection, None), None);
        let state: SessionState =
            serde_json::from_value(json!({"connection": "", "models_scope": {"mode": "selected"}}))
                .unwrap();
        assert_eq!(
            session_picker_payload(&overview, Some(&state)),
            Some(json!({
                "connection": "current",
                "models_scope": {"mode": "selected"},
                "model": "gpt-5"
            }))
        );
        let body = create_session_payload_with_picker(
            crate::api::Location::Cwd("/repo"),
            None,
            None,
            Some("T"),
            Some(&json!({"connection": "work"})),
        )
        .unwrap();
        assert_eq!(body["cwd"], "/repo");
        assert_eq!(body["title"], "T");
        assert_eq!(body["picker"]["connection"], "work");
    }

    #[test]
    fn activity_doing_labels_and_model_status() {
        assert_eq!(doing_view(None), ("Working in another window".into(), false));
        assert_eq!(doing_text(Some(&json!({"kind": "thinking"}))), "Thinking");
        assert_eq!(doing_text(Some(&json!({"kind": "writing"}))), "Writing");
        assert_eq!(doing_text(Some(&json!({"kind": "retrying"}))), "Retrying…");
        assert_eq!(
            doing_text(Some(&json!({"kind": "compacting"}))),
            "Compacting the context…"
        );
        assert_eq!(doing_text(Some(&json!({"kind": "other"}))), "Working");
        assert_eq!(
            doing_view(Some(&json!({"kind": "tool", "label": "Run tests"}))),
            ("Run tests".into(), true)
        );
        assert_eq!(
            doing_view(Some(&json!({"kind": "command", "text": "ls -la"}))),
            ("Working".into(), false)
        );
        assert_eq!(
            doing_view(Some(&json!({"kind": "tool", "label": ""}))),
            ("Working".into(), false)
        );
    }

    #[test]
    fn worktree_rows_removal_and_checkout_actions_match_workbench() {
        let tree = json!({"path": "/w/feature", "branch": "feature", "identity": "abc", "managed": true});
        let row = worktree_row("git", "/w/feature", &tree, None, true, false, true);
        assert_eq!(row.title, "feature");
        assert!(row.current && !row.show_switch && row.show_open);
        assert_eq!(row.open_icon, "folderOpen");
        let other = worktree_row("git", "/w/main", &tree, None, true, false, true);
        assert!(other.show_switch && !other.switch_disabled);
        assert_eq!(other.switch_icon, "switchRef");
        assert!(worktree_row("git", "/w/main", &tree, None, true, false, false).switch_disabled);
        let bare = json!({"path": "/w/b", "branch": "", "bare": true});
        assert_eq!(worktree_row("git", "/w/main", &bare, None, false, false, true).title, "Detached HEAD");
        let hg = worktree_row("hg", "/w/main", &json!({"path": "/w/x", "error": "x"}), Some("err"), false, false, true);
        assert!(!hg.show_open && !hg.show_switch);
        assert!(!git_worktree_remove_disabled("/w/main", "/w/main", &tree));
        assert!(git_worktree_remove_disabled("/w/main", "/w/main", &json!({"path": "/w/main", "identity": 1})));
        assert!(git_worktree_remove_disabled("/w/root", "/w/main", &json!({"path": "/w/x", "bare": true})));
        let removal = worktree_removal("hg", &json!({"managed": false, "unregistered": true}));
        assert_eq!(removal.operation, "worktree-dismiss");
        assert_eq!(removal.label, "Remove from list");
        assert_eq!(worktree_removal_dialog_title(&removal, true), "Remove from list");
        let managed = worktree_removal("hg", &json!({"managed": true}));
        assert_eq!(managed.operation, "worktree-remove");
        assert_eq!(worktree_removal_dialog_title(&managed, true), "Remove worktree?");
        assert_eq!(
            worktree_removal("git", &tree).note,
            "Delete the clean working folder from disk. The branch and history are kept."
        );
        let actions = checkout_actions("git", "New branch");
        assert_eq!(actions[0].class, "git-new");
        assert_eq!(actions[0].title, "New branch");
        assert_eq!(actions[1].class, "git-cleanup");
        assert_eq!(actions[1].icon, "skill");
        assert_eq!(actions[1].title, "AI Cleanup");
        let body = worktree_action_body("/w", false, "commit", Some(&json!({"message": "m"})));
        assert_eq!(body["folder"], "/w");
        assert_eq!(body["expected_cwd"], "/w");
        assert_eq!(body["message"], "m");
        assert!(worktree_action_body("/w", true, "commit", None).get("folder").is_none());
        assert!(commit_draft_should_clear("commit", "m", Some("m")));
        assert!(!commit_draft_should_clear("commit", "m", Some("other")));
        assert!(!commit_draft_should_clear("switch", "m", Some("m")));
        let files = vec![
            json!({"path": "a", "index": "M"}),
            json!({"path": "b", "index": "R", "from": "old"}),
        ];
        assert_eq!(selected_paths("stage", &files, &[]), Err("Select files first."));
        let chosen = vec!["a".to_string(), "b".to_string()];
        assert_eq!(selected_paths("unstage", &files, &chosen), Ok(vec!["a", "old", "b"]));
        assert_eq!(selected_paths("stage", &files, &chosen), Ok(vec!["a", "b"]));
    }

    #[test]
    fn hg_branch_create_plan_guard_commands_and_hgshare_routes() {
        let data = json!({"branch": "default", "node": "n1", "new_branch": false, "merging": false});
        let plan = hg_branch_create_plan(&data, "  feat  ", true, false);
        let HgBranchCreatePlan::Request(req) = plan else { panic!("request") };
        assert_eq!(req["name"], "feat");
        assert_eq!(req["node"], "n1");
        assert_eq!(req["confirm"], true);
        assert!(req.get("replace").is_none());
        assert_eq!(
            hg_branch_create_plan(&data, "   ", true, false),
            HgBranchCreatePlan::None
        );
        assert_eq!(
            hg_branch_create_plan(&data, "feat", false, false),
            HgBranchCreatePlan::None
        );
        assert_eq!(
            hg_branch_create_plan(&json!({"merging": true}), "feat", true, false),
            HgBranchCreatePlan::Blocked("Finish the merge first.")
        );
        let pending = json!({"branch": "tmp", "node": "n1", "new_branch": true});
        let HgBranchCreatePlan::ConfirmReplace { detail, request } =
            hg_branch_create_plan(&pending, "tmp2", true, false)
        else {
            panic!("confirm")
        };
        assert_eq!(detail, "tmp has no commits yet. Replace it with tmp2? Your files stay in place.");
        assert!(request.get("replace").is_none());
        let HgBranchCreatePlan::Request(req) = hg_branch_create_plan(&pending, "tmp2", true, true) else {
            panic!("request replace")
        };
        assert_eq!(req["replace"], "tmp");
        assert_eq!(hg_branch_create_plan(&pending, "tmp", true, true), HgBranchCreatePlan::None);
        assert_eq!(hg_branch_create_toast("feat"), "Branch created: feat");
        let here = json!({"branch": "default", "node": "n1", "new_branch": false, "merging": false});
        let guard_data = json!({"name": "feat", "node": "n1"});
        assert_eq!(hg_branch_create_guard(&here, &guard_data, &[], true), Ok(None));
        assert_eq!(
            hg_branch_create_guard(&here, &guard_data, &["feat".into()], true),
            Err(HgBranchCreateError { message: BRANCH_BOOKMARK_EXISTS, status: 409 })
        );
        let stale = json!({"node": "n0"});
        assert_eq!(
            hg_branch_create_guard(&here, &stale, &[], true).unwrap_err().message,
            BRANCH_REVISION_CHANGED
        );
        assert_eq!(
            hg_branch_create_guard(&here, &data, &[], false).unwrap_err().status,
            400
        );
        let pending_here = json!({"branch": "tmp", "node": "n1", "new_branch": true});
        let no_replace = json!({"name": "next", "node": "n1"});
        assert_eq!(
            hg_branch_create_guard(&pending_here, &no_replace, &[], true).unwrap_err().message,
            BRANCH_REPLACE_CONFIRM
        );
        let replaced = json!({"name": "next", "node": "n1", "replace": "tmp"});
        assert_eq!(hg_branch_create_guard(&pending_here, &replaced, &[], true), Ok(Some("tmp".into())));
        let (commands, rollback) = hg_branch_create_commands("feat", Some("tmp"));
        assert_eq!(commands[0], vec!["branch", "--", "feat"]);
        assert_eq!(commands[1][2], "Create branch feat");
        assert_eq!(commands[1][4], "glob:**");
        assert_eq!(rollback, vec!["branch", "--", "tmp"]);
        assert_eq!(hg_branch_create_commands("feat", None).1, vec!["branch", "--clean"]);
        assert_eq!(hgshares_route("branch-create", true, false), HgSharesRoute::ManagedHgFlow);
        assert_eq!(hgshares_route("branch-create", false, false), HgSharesRoute::HgFlow);
        assert_eq!(hgshares_route("remote-add", false, true), HgSharesRoute::MainPathRemoteOperate);
        assert_eq!(hgshares_route("remote-add", false, false), HgSharesRoute::HgFlow);
        assert_eq!(hgshares_route("remote-select", false, false), HgSharesRoute::RemoteConfigure);
        assert_eq!(
            project_remotes_dispatch(true, true),
            ProjectRemotesDispatch { send_action: true, refresh_after: true }
        );
        assert_eq!(project_remotes_dispatch(true, false).refresh_after, false);
        assert!(!project_remotes_dispatch(false, true).send_action);
    }

    #[test]
    fn git_summary_plan_handles_tabs_pr_and_hg_extras() {
        let git = git_summary_plan("git", true, "Remotes", Some("/w"), "/w", None).unwrap();
        assert!(!git.wants_pr && git.attach_remote_panel && !git.attach_hg_paths && !git.attach_locations);
        let changes = git_summary_plan("git", true, "Changes", Some("/w"), "/w", Some("0")).unwrap();
        assert!(!changes.wants_pr && !changes.attach_remote_panel);
        assert!(git_summary_plan("git", true, "Changes", Some("/w"), "/w", None).unwrap().wants_pr);
        assert_eq!(
            git_summary_plan("git", true, "Changes", Some("/other"), "/w", None),
            Err("The working folder changed.")
        );
        let hg = git_summary_plan("hg", false, "Remotes", Some("/other"), "/w", None).unwrap();
        assert_eq!(hg.tab, "");
        assert!(hg.attach_locations && !hg.attach_remote_panel);
        let hg_remotes = git_summary_plan("hg", true, "Remotes", Some("/w"), "/w", None).unwrap();
        assert!(hg_remotes.attach_remote_panel && hg_remotes.attach_hg_paths);
        let git_trees = json!({"trees": [{"worktree": "/w/a"}, {"worktree": "/w/b"}]});
        assert_eq!(summary_occupancy_paths("git", "Worktrees", &git_trees), vec!["/w/a", "/w/b"]);
        let hg_trees = json!({"worktrees": [{"path": "/w/a"}]});
        assert_eq!(summary_occupancy_paths("hg", "Worktrees", &hg_trees), vec!["/w/a"]);
        assert!(summary_occupancy_paths("git", "Changes", &git_trees).is_empty());
    }

    #[test]
    fn activity_pager_filters_defaults_and_paging() {
        let mut pager = ActivityPager::new();
        let items: Vec<Value> = (0..55)
            .map(|i| {
                json!({
                    "id": format!("s{i}"), "busy": true, "status": "done",
                    "updated": 100.0, "question_count": 0
                })
            })
            .collect();
        pager.load(items.clone(), true);
        assert_eq!(pager.filter, ActivityFilter::Running);
        assert_eq!(pager.visible().len(), 50);
        assert!(!pager.more_hidden());
        pager.load_more();
        assert_eq!(pager.visible().len(), 55);
        assert!(pager.more_hidden());
        pager.set_filter(ActivityFilter::All);
        assert_eq!(pager.limit, ACTIVITY_PAGE_SIZE);
        pager.set_filter(ActivityFilter::Answers);
        assert_eq!(pager.visible().len(), 0);
        let reviewed = BTreeMap::new();
        assert_eq!(activity_default_filter(&items, &reviewed), ActivityFilter::Running);
        let idle = vec![json!({"id": "a", "busy": false, "status": "done", "updated": 100.0, "seen": 10.0})];
        assert_eq!(activity_default_filter(&idle, &reviewed), ActivityFilter::Unread);
        let failed = json!({"id": "f", "busy": false, "status": "error", "updated": 100.0});
        assert!(activity_filter_matches(ActivityFilter::Failed, &failed, &reviewed));
        let mut seen = BTreeMap::new();
        seen.insert("f".to_string(), 100.0);
        assert!(!activity_filter_matches(ActivityFilter::Failed, &failed, &seen));
        let answers = vec![json!({"id": "q", "busy": false, "question_count": 1, "updated": 1.0})];
        let mut p2 = ActivityPager::new();
        p2.load(answers.clone(), true);
        assert_eq!(p2.filter, ActivityFilter::Answers);
        p2.review(&["q".into()], 200.0);
        assert_eq!(p2.matches().len(), 1);
        p2.load(vec![json!({"id": "q", "busy": false, "question_count": 0, "updated": 1.0})], false);
        assert_eq!(p2.filter, ActivityFilter::Running);
        assert_eq!(ACTIVITY_MORE_LABEL, "More…");
        assert_eq!(ActivityFilter::TABS.len(), 5);
        let mut tick = 0;
        let mut refreshing = false;
        assert!(!activity_poll_due(&mut tick, &mut refreshing));
        assert!(!activity_poll_due(&mut tick, &mut refreshing));
        assert!(activity_poll_due(&mut tick, &mut refreshing));
        assert!(refreshing);
        assert!(!activity_poll_due(&mut tick, &mut refreshing));
        assert!(!activity_poll_due(&mut tick, &mut refreshing));
        assert!(!activity_poll_due(&mut tick, &mut refreshing));
        refreshing = false;
        assert!(!activity_poll_due(&mut tick, &mut refreshing));
        assert!(!activity_poll_due(&mut tick, &mut refreshing));
        assert!(activity_poll_due(&mut tick, &mut refreshing));
        assert!(refreshing);
    }

    #[test]
    fn activity_rows_preview_flattens_overview_and_marks_live_questions() {
        let overview = json!({
            "projects": [{"sessions": [{"id": "s1", "busy": true, "asked": 5.0}]}],
            "pinned": [{"id": "s2", "busy": false, "question_count": 2, "asked": 7.0}],
            "activity": [{"id": "s3", "busy": false, "question_count": 0}]
        });
        let rows = activity_rows(&overview);
        assert_eq!(rows.len(), 3);
        assert_eq!(rows[0]["id"], "s1");
        let (filter, preview) = activity_preview(&overview, Some("s1"), Some(1));
        assert_eq!(filter, ActivityFilter::Answers);
        assert_eq!(preview.len(), 2);
        assert_eq!(preview[0].question_count, 1);
        assert_eq!(activity_preview_fill(&preview[0].item)["doing"]["kind"], "working");
        assert_eq!(activity_preview_fill(&preview[0].item)["since"], 5.0);
        let (filter2, preview2) = activity_preview(&overview, Some("s1"), Some(0));
        assert_eq!(filter2, ActivityFilter::Answers);
        assert_eq!(preview2.len(), 2);
        let (filter3, _) = activity_preview(&json!({"pinned": [{"id": "x", "busy": true}]}), None, None);
        assert_eq!(filter3, ActivityFilter::Running);
    }

    #[test]
    fn connection_service_payloads_state_and_signin_gate() {
        let presets = vec![
            json!({"id": "chatgpt", "config": {"api_base": "", "provider": "openai-responses", "auth": "chatgpt"}}),
            json!({"id": "custom", "config": {"api_base": "", "provider": "openai-responses", "auth": ""}}),
            json!({
                "id": "anthropic",
                "config": {"api_base": "https://api.anthropic.com", "provider": "anthropic", "auth": ""}
            }),
            json!({"id": "ollama", "config": {"api_base": "", "provider": "openai-responses", "auth": ""}}),
        ];
        let p = json!({
            "preset": "unknown",
            "config": {"api_base": "https://api.anthropic.com", "provider": "anthropic"}
        });
        assert_eq!(connection_service(&p, &presets).unwrap()["id"], "anthropic");
        assert!(connection_service(&json!({"preset": "chatgpt", "config": {"gateway": true}}), &presets).is_none());
        let chat = json!({"preset": "whatever", "config": {"provider": "openai-responses", "auth": "chatgpt"}});
        assert_eq!(connection_service(&chat, &presets).unwrap()["id"], "chatgpt");
        let custom = json!({"preset": "w", "config": {"auth": ""}});
        assert_eq!(connection_service(&custom, &presets).unwrap()["id"], "ollama");
        assert!(connection_service(&json!({"preset": "w", "config": {}}), &presets).unwrap()["id"] != "custom");
        let ordered = ordered_connection_presets(&presets);
        assert_eq!(ordered[0]["id"], "chatgpt");
        assert_eq!(ordered.last().unwrap()["id"], "custom");
        assert_eq!(
            connection_state(&json!({"credential": {"ready": true}}), &presets),
            ("ok", "Ready")
        );
        assert_eq!(
            connection_state(&json!({"config": {"provider": "copilot"}}), &presets),
            ("warn", "Needs you to sign in")
        );
        assert_eq!(
            connection_state(&json!({"config": {"auth": "google"}}), &presets),
            ("warn", "Needs you to sign in")
        );
        assert_eq!(
            connection_state(&json!({"config": {"auth": "api_key"}}), &presets),
            ("warn", "Needs an API key")
        );
        let items = vec![json!({
            "id": "c1", "name": "OpenAI", "config": {"x": 1},
            "preset": "chatgpt", "credential": {"ready": false}
        })];
        assert_eq!(unfinished_connection_id(&items, &presets, "chatgpt").as_deref(), Some("c1"));
        assert_eq!(unfinished_connection_id(&items, &presets, "custom"), None);
        let payload = connection_save_payload(Some(&items[0]), "ignored", &json!({"model": "gpt"}), "  secret ", true);
        assert_eq!(payload["id"], "c1");
        assert_eq!(payload["name"], "OpenAI");
        assert_eq!(payload["config"], json!({"x": 1}));
        assert_eq!(payload["preset"], json!({"model": "gpt"}));
        assert_eq!(payload["key"], "secret");
        assert_eq!(payload["default"], true);
        let new_payload = connection_save_payload(None, "New", &json!({}), " ", false);
        assert_eq!(new_payload["key"], Value::Null);
        assert!(new_payload.get("id").is_none());
        assert_eq!(SIGNIN_DEFAULT_SERVICE, "chatgpt");
        let mut gate = SignInGate::new(true);
        let v1 = gate.begin();
        assert!(gate.current(v1));
        assert_eq!(signin_after_consent(true, &gate, v1), Some(true));
        gate.cancel();
        assert!(!gate.current(v1));
        assert_eq!(signin_after_consent(true, &gate, v1), None);
        let v2 = gate.begin();
        gate.set_alive(false);
        assert!(!gate.current(v2));
        let mut opened = false;
        assert_eq!(
            signin_poll_step(&json!({"url": "https://x"}), &mut opened),
            SignInPoll::OpenUrl("https://x".into())
        );
        assert_eq!(signin_poll_step(&json!({"url": "https://x"}), &mut opened), SignInPoll::Waiting);
        assert_eq!(signin_poll_step(&json!({"error": "bad"}), &mut opened), SignInPoll::Failed("bad".into()));
        assert_eq!(signin_poll_step(&json!({"done": true}), &mut opened), SignInPoll::Complete);
    }
    #[test]
    fn checkout_write_guard_and_workflow_active_fields() {
        assert_eq!(check_checkout_write(false), Ok(()));
        assert_eq!(
            check_checkout_write(true),
            Err("Pause the workflow before changing this worktree. 请先暂停工作流，再修改该工作树。")
        );
        for action in [
            "stage", "unstage", "discard", "resolve-file", "stash", "stash-pop", "add", "commit",
            "commit-all", "commit-push", "merge", "merge-ref", "switch", "branch", "branch-create",
            "branch-close", "bookmark-activate", "bookmark-deactivate",
        ] {
            assert!(git_operation_requires_checkout_write(action, false, false), "{action}");
            assert!(git_operation_requires_checkout_write(action, false, true), "{action}");
        }
        assert!(!git_operation_requires_checkout_write("create-pr", false, false));
        assert!(git_operation_requires_checkout_write("create-pr", true, false));
        assert!(git_operation_requires_checkout_write("pull", false, false));
        assert!(!git_operation_requires_checkout_write("pull", false, true));
        assert!(!git_operation_requires_checkout_write("merge-back", false, false));
        assert!(git_operation_requires_checkout_write("merge-back", false, true));
        assert!(!git_operation_requires_checkout_write("status", false, false));
        assert_eq!(flow_checkout_change_guard(Some("running")), Err(crate::workflow::FLOW_CHECKOUT));
        assert_eq!(flow_checkout_change_guard(Some("")), Ok(()));
        assert_eq!(flow_checkout_change_guard(None), Ok(()));

        assert_eq!(snapshot_workflow_active(false, Some("/w"), |_| true), None);
        assert_eq!(snapshot_workflow_active(true, None, |_| true), None);
        assert_eq!(snapshot_workflow_active(true, Some("/w"), |root| root == "/w"), Some(true));
        assert_eq!(summary_workflow_active("", Some("/w"), |_| true), None);
        assert_eq!(summary_workflow_active("Changes", None, |_| true), None);
        assert_eq!(summary_workflow_active("Changes", Some("/w"), |root| root == "/t"), Some(false));
        let out = attach_workflow_active(json!({"root": "/w"}), Some(true));
        assert_eq!(out["workflow_active"], true);
        assert!(attach_workflow_active(json!({"root": "/w"}), None).get("workflow_active").is_none());
        assert!(!workbench_workflow_active(Some(false), true, true));
        assert!(workbench_workflow_active(None, true, true));
        assert!(!workbench_workflow_active(None, false, true));
    }

    #[test]
    fn workflow_checkout_panel_lock_state() {
        let mut panel = WorkflowCheckoutPanel::default();
        // No sid or a different root never locks.
        assert!(panel.update(false, true, true).is_none());
        assert!(panel.update(true, false, true).is_none());
        assert!(!panel.locked);
        let change = panel.update(true, true, true).unwrap();
        assert!(change.locked && change.close_menu && change.show_hint);
        assert!(change.disable_checkout_write && change.disable_git_selection && change.disable_git_commit);
        assert_eq!(change.hint_en, WORKFLOW_LOCK_HINT);
        assert_eq!(change.hint_zh, WORKFLOW_LOCK_HINT_ZH);
        // Same running state is a no-op; an update without sid/root unlocks.
        assert!(panel.update(true, true, true).is_none());
        let unlock = panel.update(true, true, false).unwrap();
        assert!(!unlock.locked && unlock.close_menu && !unlock.show_hint);
        assert!(panel.update(true, true, true).is_some());
        // A redraw for another path/without sid releases the lock.
        let lost = panel.update(true, false, true).unwrap();
        assert!(!lost.locked && lost.close_menu);
        assert!(panel.update(false, false, false).is_none());
        assert!(!panel.locked);
        assert!(panel.bind_button_settled_disabled(true));
        assert!(!panel.bind_button_settled_disabled(false));
        assert!(panel.conflict_refreshes_changes(true, "Changes"));
        assert!(!panel.conflict_refreshes_changes(false, "Changes"));
        assert!(!panel.conflict_refreshes_changes(true, "Worktrees"));
        panel.update(true, true, true);
        assert!(panel.git_menu_action_disabled("pull"));
        assert!(panel.git_menu_action_disabled("stash"));
        assert!(panel.git_menu_action_disabled("stash-pop"));
        assert!(!panel.git_menu_action_disabled("push"));
        panel.update(true, true, false);
        assert!(!panel.git_menu_action_disabled("pull"));
    }
}
