//! Workbench data models: changed files and diffs, checkout selection, rewind, tasks, waterfall lanes,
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

// ---- waterfall lanes ----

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
            FlowStage::Pinned => "Pinned",
            FlowStage::Prep => "Prep",
            FlowStage::Queued => "Queue",
            FlowStage::Running => "Run",
            FlowStage::Done => "Done",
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
    fn waterfall_groups_into_stage_order() {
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
}
