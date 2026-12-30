//! Task panel board: completion statistics, filtering/sorting, editor dirty checks and CRUD bodies.
//! Mirrors `web/task-panel.js` and the `/api/sessions/{id}/task-panel` actions in `task_panel.py`.

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use std::collections::{BTreeMap, BTreeSet};

pub const TASK_STATUSES: [(&str, &str); 8] = [
    ("todo", "To do"),
    ("in_progress", "In progress"),
    ("pending_confirmation", "Needs input"),
    ("blocked", "Blocked"),
    ("pending_review", "In review"),
    ("completed", "Completed"),
    ("paused", "Paused"),
    ("cancelled", "Cancelled"),
];

pub fn status_label(status: &str) -> &str {
    TASK_STATUSES
        .iter()
        .find(|(key, _)| *key == status)
        .map(|(_, label)| *label)
        .unwrap_or("")
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct TaskRecord {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub description: String,
    #[serde(default)]
    pub status: String,
    #[serde(default)]
    pub priority: Option<String>,
    #[serde(default)]
    pub progress: Option<f64>,
    #[serde(default)]
    pub value: Option<f64>,
    #[serde(default)]
    pub difficulty: Option<f64>,
    #[serde(default)]
    pub summary: String,
    #[serde(default)]
    pub user_note: String,
    #[serde(default)]
    pub created_at: Value,
    #[serde(default)]
    pub updated_at: Value,
    #[serde(default)]
    pub completed_at: Value,
    #[serde(flatten)]
    pub extra: Map<String, Value>,
}

impl TaskRecord {
    pub fn from_json(value: &Value) -> Self {
        serde_json::from_value(value.clone()).unwrap_or_default()
    }

    /// `updated_at || created_at` used for sorting by modification time.
    pub fn modified(&self) -> &Value {
        if !self.updated_at.is_null() && self.updated_at.as_str() != Some("") {
            &self.updated_at
        } else {
            &self.created_at
        }
    }
}

/// Parse a timestamp value the way `Date.parse(value) || 0` does for ISO strings / milliseconds.
pub fn timestamp_ms(value: &Value) -> i64 {
    match value {
        Value::Number(n) => n.as_i64().unwrap_or(0),
        Value::String(text) => parse_iso_ms(text.trim()).unwrap_or(0),
        _ => 0,
    }
}

fn days_from_civil(year: i64, month: u32, day: u32) -> i64 {
    let y = year - if month <= 2 { 1 } else { 0 };
    let era = if y >= 0 { y } else { y - 399 } / 400;
    let yoe = (y - era * 400) as u64;
    let mp = if month > 2 { month - 3 } else { month + 9 } as u64;
    let doy = (153 * mp + 2) / 5 + day as u64 - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146_097 + doe as i64 - 719_468
}

fn parse_iso_ms(text: &str) -> Option<i64> {
    // YYYY-MM-DD[THH:MM[:SS[.fff]][Z|+hh:mm]]
    if text.len() < 10 {
        return None;
    }
    let year: i64 = text[0..4].parse().ok()?;
    let month: u32 = text[5..7].parse().ok()?;
    let day: u32 = text[8..10].parse().ok()?;
    if !(1..=12).contains(&month) || !(1..=31).contains(&day) {
        return None;
    }
    let mut seconds = days_from_civil(year, month, day) * 86_400;
    let rest = text.get(10..).unwrap_or("");
    let rest = rest.strip_prefix('T').or_else(|| rest.strip_prefix(' ')).unwrap_or("");
    if rest.len() >= 5 && rest.as_bytes()[2] == b':' {
        let hour: i64 = rest[0..2].parse().ok()?;
        let minute: i64 = rest[3..5].parse().ok()?;
        seconds += hour * 3600 + minute * 60;
        if rest.len() >= 8 && rest.as_bytes()[5] == b':' {
            let sec: i64 = rest[6..8].parse().ok()?;
            seconds += sec;
        }
    }
    Some(seconds * 1000)
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct CompletionStats {
    pub valid: u64,
    pub done: u64,
    pub pending: u64,
    pub ratio: u64,
}

/// `completionStats`: archived count isn't re-validated unless expanded; duplicates never count.
pub fn completion_stats(
    tasks: &[TaskRecord],
    duplicates: &[String],
    valid_archived: Option<u64>,
    count: u64,
) -> CompletionStats {
    let archived = valid_archived.unwrap_or(count);
    let excluded: BTreeSet<&str> = duplicates.iter().map(String::as_str).collect();
    let mut valid = archived;
    let mut pending = 0;
    for task in tasks {
        if task.status == "cancelled" || excluded.contains(task.id.as_str()) {
            continue;
        }
        valid += 1;
        if task.status == "completed" {
            pending += 1;
        }
    }
    let done = archived + pending;
    let ratio = if valid > 0 { (done * 100 + valid / 2) / valid } else { 0 };
    CompletionStats {
        valid,
        done,
        pending,
        ratio,
    }
}

/// `matches`: open tasks matching the status filter and free text query.
pub fn matches_filter(task: &TaskRecord, filter: &str, query: &str) -> bool {
    if task.status == "completed" {
        return false;
    }
    if !filter.is_empty() && task.status != filter {
        return false;
    }
    let needle = query.to_lowercase();
    let haystack = [
        task.id.as_str(),
        task.title.as_str(),
        task.description.as_str(),
        task.summary.as_str(),
        task.user_note.as_str(),
    ]
    .join(" ")
    .to_lowercase();
    haystack.contains(&needle)
}

/// `compare(a, b)` for the task list sorts. Returns an ordering where `a` comes before `b`.
pub fn compare_tasks(a: &TaskRecord, b: &TaskRecord, sort: &str) -> std::cmp::Ordering {
    use std::cmp::Ordering;
    match sort {
        "value" => {
            let av = a.value.unwrap_or(0.0);
            let bv = b.value.unwrap_or(0.0);
            bv.partial_cmp(&av)
                .unwrap_or(Ordering::Equal)
                .then_with(|| {
                    let ad = a.difficulty.unwrap_or(6.0);
                    let bd = b.difficulty.unwrap_or(6.0);
                    ad.partial_cmp(&bd).unwrap_or(Ordering::Equal)
                })
        }
        "created" => timestamp_ms(&b.created_at).cmp(&timestamp_ms(&a.created_at)),
        "time" => timestamp_ms(b.modified()).cmp(&timestamp_ms(a.modified())),
        _ => {
            let ap = a.priority.clone().unwrap_or_else(|| "Z".into());
            let bp = b.priority.clone().unwrap_or_else(|| "Z".into());
            ap.cmp(&bp).then_with(|| timestamp_ms(&a.created_at).cmp(&timestamp_ms(&b.created_at)))
        }
    }
}

/// Filter and sort the open task list.
pub fn visible_tasks(tasks: &[TaskRecord], filter: &str, sort: &str, query: &str) -> Vec<TaskRecord> {
    let mut rows: Vec<TaskRecord> = tasks
        .iter()
        .filter(|task| matches_filter(task, filter, query))
        .cloned()
        .collect();
    rows.sort_by(|a, b| compare_tasks(a, b, sort));
    rows
}

/// Editor fields in the order the form serialises them.
pub const EDITOR_FIELDS: [&str; 10] = [
    "title",
    "description",
    "status",
    "progress",
    "priority",
    "value",
    "difficulty",
    "summary",
    "user_note",
    "",
];

/// Build the `item` patch from editor values: numeric fields become numbers or null, priority empty is null.
pub fn editor_patch(values: &BTreeMap<String, String>) -> Value {
    let mut patch = Map::new();
    for key in EDITOR_FIELDS.iter().filter(|key| !key.is_empty()) {
        let raw = values.get(*key).map(|v| v.trim()).unwrap_or("");
        let value = if matches!(*key, "value" | "difficulty" | "progress") {
            if raw.is_empty() {
                Value::Null
            } else {
                raw.parse::<f64>()
                    .ok()
                    .and_then(serde_json::Number::from_f64)
                    .map(Value::Number)
                    .unwrap_or(Value::Null)
            }
        } else if *key == "priority" {
            if raw.is_empty() {
                Value::Null
            } else {
                Value::String(raw.to_string())
            }
        } else {
            Value::String(raw.to_string())
        };
        patch.insert((*key).to_string(), value);
    }
    Value::Object(patch)
}

/// Form dirty check (`isDirty`): initial serialized values exist and current values differ.
pub fn form_dirty(initial: Option<&[String]>, current: &[String]) -> bool {
    initial.map(|values| values != current).unwrap_or(false)
}

/// Request body for `/api/sessions/{sid}/task-panel`.
pub fn task_panel_payload(cwd: &str, directories: &[String], action: &str, extra: Value) -> Value {
    let mut body = extra.as_object().cloned().unwrap_or_default();
    body.insert("action".into(), Value::String(action.to_string()));
    body.insert("cwd".into(), Value::String(cwd.to_string()));
    body.insert(
        "directories".into(),
        Value::Array(directories.iter().cloned().map(Value::String).collect()),
    );
    Value::Object(body)
}

/// Edit/reopen request body with the card's identity triple.
pub fn task_save_payload(
    cwd: &str,
    directories: &[String],
    action: &str,
    id: &str,
    version: &str,
    filename: &str,
    item: Option<&Value>,
) -> Value {
    let mut extra = json!({"id": id, "version": version, "filename": filename});
    if let Some(item) = item {
        extra["item"] = item.clone();
    }
    task_panel_payload(cwd, directories, action, extra)
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct TaskBoard {
    #[serde(default)]
    pub tasks: Vec<TaskRecord>,
    #[serde(default)]
    pub duplicates: Vec<String>,
    #[serde(default)]
    pub valid_archived: Option<u64>,
    #[serde(default)]
    pub count: u64,
    #[serde(default)]
    pub versions: BTreeMap<String, String>,
    #[serde(default)]
    pub filenames: BTreeMap<String, String>,
    #[serde(default)]
    pub message: String,
    #[serde(default)]
    pub time: String,
}

impl TaskBoard {
    pub fn stats(&self) -> CompletionStats {
        completion_stats(&self.tasks, &self.duplicates, self.valid_archived, self.count)
    }

    /// Apply a save response (`save` in task-panel.js): upsert task, sync version/filename, reopen counts.
    pub fn apply_save(&mut self, action: &str, reply: &Value) -> Option<TaskRecord> {
        let task_value = reply.get("task")?;
        let task = TaskRecord::from_json(task_value);
        if let Some(version) = reply.get("version").and_then(Value::as_str) {
            self.versions.insert(task.id.clone(), version.to_string());
        }
        if let Some(filename) = reply.get("filename").and_then(Value::as_str) {
            self.filenames.insert(task.id.clone(), filename.to_string());
        }
        match self.tasks.iter_mut().find(|row| row.id == task.id) {
            Some(slot) => *slot = task.clone(),
            None => self.tasks.push(task.clone()),
        }
        if action == "reopen" {
            if let Some(count) = reply.get("count").and_then(Value::as_u64) {
                self.count = count;
                self.valid_archived = Some(self.valid_archived.unwrap_or(0).saturating_sub(1));
            }
        }
        Some(task)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn task(id: &str, status: &str, priority: Option<&str>) -> TaskRecord {
        TaskRecord {
            id: id.into(),
            title: format!("Task {id}"),
            status: status.into(),
            priority: priority.map(str::to_string),
            created_at: json!("2026-01-01T00:00:00Z"),
            updated_at: json!("2026-01-02T00:00:00Z"),
            ..Default::default()
        }
    }

    #[test]
    fn stats_exclude_duplicates_and_cancelled() {
        let tasks = vec![
            task("a", "completed", Some("P1")),
            task("b", "todo", Some("P1")),
            task("c", "cancelled", None),
            task("d", "todo", None),
        ];
        let stats = completion_stats(&tasks, &["d".into()], Some(2), 5);
        assert_eq!(stats.valid, 2 + 2);
        assert_eq!(stats.pending, 1);
        assert_eq!(stats.done, 3);
        assert_eq!(stats.ratio, 75);
        let zero = completion_stats(&[], &[], None, 0);
        assert_eq!(zero.ratio, 0);
    }

    #[test]
    fn filter_sort_and_editor_patch() {
        let tasks = vec![
            task("a", "todo", Some("P1")),
            task("b", "in_progress", Some("P0")),
            task("c", "completed", Some("P0")),
        ];
        assert_eq!(visible_tasks(&tasks, "", "priority", "").len(), 2);
        let sorted = visible_tasks(&tasks, "", "priority", "");
        assert_eq!(sorted[0].id, "b");
        assert_eq!(visible_tasks(&tasks, "todo", "", "task a").len(), 1);
        assert!(visible_tasks(&tasks, "", "", "nothing").is_empty());
        let mut values = BTreeMap::new();
        values.insert("title".into(), " New ".into());
        values.insert("status".into(), "in_progress".into());
        values.insert("progress".into(), " 50 ".into());
        values.insert("priority".into(), " P1 ".into());
        values.insert("value".into(), "".into());
        let patch = editor_patch(&values);
        assert_eq!(patch["title"], "New");
        assert_eq!(patch["progress"], 50.0);
        assert_eq!(patch["priority"], "P1");
        assert!(patch["value"].is_null());
        assert!(form_dirty(Some(&["a".into()]), &["b".into()]));
        assert!(!form_dirty(Some(&["a".into()]), &["a".into()]));
        assert!(!form_dirty(None, &["a".into()]));
    }

    #[test]
    fn payloads_and_board_updates() {
        let body = task_save_payload("/w", &["docs".into()], "edit", "t1", "v1", "t1.md", Some(&json!({"title": "x"})));
        assert_eq!(body["action"], "edit");
        assert_eq!(body["cwd"], "/w");
        assert_eq!(body["directories"], json!(["docs"]));
        assert_eq!(body["id"], "t1");
        assert_eq!(body["item"]["title"], "x");
        let mut board = TaskBoard {
            valid_archived: Some(2),
            count: 5,
            ..Default::default()
        };
        board.apply_save("reopen", &json!({"task": {"id": "t1", "title": "T", "status": "todo"}, "version": "v2", "filename": "t1.md", "count": 4}));
        assert_eq!(board.tasks.len(), 1);
        assert_eq!(board.versions["t1"], "v2");
        assert_eq!(board.count, 4);
        assert_eq!(board.valid_archived, Some(1));
        assert_eq!(status_label("blocked"), "Blocked");
        assert_eq!(timestamp_ms(&json!("2026-01-02T03:04:05Z")), (days_from_civil(2026, 1, 2) * 86_400 + 3 * 3600 + 4 * 60 + 5) * 1000);
    }
}
