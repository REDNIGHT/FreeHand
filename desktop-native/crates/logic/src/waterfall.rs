//! Waterfall board logic from `web/waterfall.js`: lane updates, moves, worktree switching and the
//! execution-message composer state. Rendering lives in the GPUI layer.

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};

pub const STAGE_ORDER: [&str; 7] = ["pinned", "prep", "queued", "running", "stopped", "done", "archive"];
pub const FLOW_STAGES: [&str; 6] = ["prep", "queued", "running", "stopped", "done", "archive"];

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct FlowRow {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub stage: String,
    #[serde(default)]
    pub title: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct FlowLane {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub worktree: String,
    #[serde(default)]
    pub branch: String,
    #[serde(default)]
    pub problem: String,
    #[serde(default)]
    pub watching: bool,
    #[serde(default)]
    pub archived: Vec<FlowRow>,
    #[serde(default)]
    pub rows: Vec<FlowRow>,
    #[serde(flatten)]
    pub extra: Map<String, Value>,
}

impl FlowLane {
    pub fn from_json(value: &Value) -> Self {
        serde_json::from_value(value.clone()).unwrap_or_default()
    }
}

/// `query(path)` for `/api/waterfall/flows`.
pub fn waterfall_query(path: &str) -> String {
    format!("?path={}", url_encode(path))
}

pub fn url_encode(text: &str) -> String {
    let mut out = String::new();
    for byte in text.bytes() {
        if byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_' | b'.' | b'~' | b'/') {
            out.push(byte as char);
        } else {
            out.push_str(&format!("%{byte:02X}"));
        }
    }
    out
}

/// Project list shown in the waterfall sidebar; hidden when `hidden`.
pub fn waterfall_projects(
    projects: &[Value],
    hidden: bool,
    path: Option<&str>,
    selected_path: Option<&str>,
    cwd: Option<&str>,
) -> Vec<Value> {
    if hidden {
        return Vec::new();
    }
    projects
        .iter()
        .filter(|p| !p.get("unloaded").and_then(Value::as_bool).unwrap_or(false))
        .cloned()
        .collect()
}

/// Pick the active project from candidates in priority order.
pub fn active_project(list: &[Value], path: Option<&str>, selected: Option<&str>, cwd: Option<&str>) -> Option<String> {
    let has = |candidate: &str| list.iter().any(|p| p.get("path").and_then(Value::as_str) == Some(candidate));
    [path, selected, cwd]
        .into_iter()
        .flatten()
        .find(|candidate| has(candidate))
        .map(str::to_string)
        .or_else(|| list.first().and_then(|p| p.get("path").and_then(Value::as_str)).map(str::to_string))
}

/// `applyUpdates(flows)`: merges lanes in place and returns the lanes whose running row finished.
pub fn apply_updates(lanes: &mut [FlowLane], flows: &[Value]) -> (Vec<String>, Vec<String>) {
    let updates: std::collections::HashMap<String, FlowLane> = flows
        .iter()
        .map(FlowLane::from_json)
        .map(|lane| (lane.id.clone(), lane))
        .collect();
    let mut finished = Vec::new();
    let mut toasts = Vec::new();
    for lane in lanes.iter_mut() {
        let Some(next) = updates.get(&lane.id) else { continue };
        if !next.problem.is_empty() && next.problem != lane.problem {
            toasts.push(format!("{}: {}", lane.title, next.problem));
        }
        if let Some(running) = lane.rows.iter().find(|row| row.stage == "running") {
            if !next.rows.iter().any(|row| row.id == running.id && row.stage == "running") {
                finished.push(lane.id.clone());
            }
        }
        *lane = next.clone();
    }
    (finished, toasts)
}

/// Split an NDJSON event stream chunk, keeping the trailing partial line in `buffer`.
pub fn split_ndjson(buffer: &mut String, chunk: &str) -> Vec<Value> {
    buffer.push_str(chunk);
    let mut lines: Vec<String> = buffer.split('\n').map(str::to_string).collect();
    *buffer = lines.pop().unwrap_or_default();
    lines
        .iter()
        .filter(|line| !line.is_empty())
        .filter_map(|line| serde_json::from_str(line).ok())
        .flat_map(|value: Value| {
            value
                .get("flows")
                .and_then(Value::as_array)
                .cloned()
                .unwrap_or_default()
        })
        .collect()
}

/// `laneView`: buckets the rows by stage (stopped rows appear under running), reversing the queue.
pub fn lane_view(flow: &FlowLane, selected_id: &str, expanded_archive: bool) -> Value {
    let mut by_stage: Map<String, Value> = Map::new();
    for stage in STAGE_ORDER {
        by_stage.insert(stage.to_string(), json!(if stage == "archive" { flow.archived.clone() } else { Vec::<FlowRow>::new() }));
    }
    let mut wide = selected_id == flow.id
        || (expanded_archive && flow.archived.iter().any(|row| row.id == selected_id));
    for row in &flow.rows {
        let stage = if row.stage == "stopped" { "running" } else { row.stage.as_str() };
        if let Some(Value::Array(list)) = by_stage.get_mut(stage) {
            list.push(serde_json::to_value(row).unwrap_or(Value::Null));
        }
        if row.id == selected_id {
            wide = true;
        }
    }
    if let Some(Value::Array(list)) = by_stage.get_mut("queued") {
        list.reverse();
    }
    json!({"wide": wide, "byStage": by_stage})
}

/// `move` request body: queue moves drop after the anchor unless `below_anchor`.
pub fn move_payload(flow: &str, id: &str, stage: &str, anchor: &str, below_anchor: bool) -> Value {
    let after = if stage == "queued" && !anchor.is_empty() { !below_anchor } else { below_anchor };
    json!({"action": "move", "flow": flow, "id": id, "stage": stage, "anchor": anchor, "after": after})
}

/// Action request body for `/api/waterfall/flows/{action}`.
pub fn waterfall_action_payload(action: &str, project: &str, data: Value) -> Value {
    let mut body = data.as_object().cloned().unwrap_or_default();
    body.insert("path".into(), Value::String(project.to_string()));
    body.insert("action".into(), Value::String(action.to_string()));
    Value::Object(body)
}

/// `remove`: delete body keeps the preview confirmation only when the checkbox was ticked.
pub fn delete_flow_payload(flow: &str, confirmation: Option<&str>) -> Value {
    json!({"flow": flow, "confirmation": confirmation})
}

/// `switchMenu`: body sent after the user confirms switching the flow's worktree.
pub fn switch_worktree_payload(flow: &str, source: &str, target: &str, identity: &str) -> Value {
    json!({"flow": flow, "source": source, "target": target, "identity": identity})
}

/// Message for the switch-worktree confirmation dialog.
pub fn switch_worktree_message(flow: &FlowLane, target: &str, note: &str) -> String {
    format!("{} → {target}\n{note}", flow.worktree)
}

/// `syncComposer`: the inline execution-message composer exists only for an unarchived prep stage.
pub fn composer_session(stage: &str, archived: bool, session_id: &str, welcome_visible: bool) -> Option<String> {
    (stage == "prep" && !archived && welcome_visible).then(|| session_id.to_string())
}

/// Snapshot of `/api/sessions/{sid}/flow` used by the task panel.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct FlowTaskInfo {
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub stage: String,
    #[serde(default)]
    pub run: String,
    #[serde(default, rename = "flow")]
    pub flow_id: String,
    #[serde(default)]
    pub stop: Option<Value>,
    #[serde(default)]
    pub blocked: bool,
    #[serde(default)]
    pub held: bool,
    #[serde(default)]
    pub position: Option<u64>,
    #[serde(default)]
    pub queued_at: Option<i64>,
    #[serde(default)]
    pub detail: String,
}

/// `describe`: worktree/branch/mainline/problem rows for the flow info drawer.
pub fn describe_flow(flow: &FlowLane, mainline_branch: Option<&str>) -> Vec<(String, String)> {
    let mut rows = vec![
        ("Worktree".to_string(), flow.worktree.clone()),
        ("Branch".to_string(), flow.branch.clone()),
        ("Mainline".to_string(), mainline_branch.unwrap_or("—").to_string()),
    ];
    if !flow.problem.is_empty() {
        rows.insert(2, ("Flow stopped".to_string(), flow.problem.clone()));
    }
    rows
}

/// Which rows the flow info drawer shows (without rendering).
pub fn flow_info_rows(info: &FlowTaskInfo, pinned: bool) -> Vec<(String, String)> {
    let mut rows = Vec::new();
    let label = match info.stage.as_str() {
        "pinned" => "Pinned",
        "prep" => "Prep",
        "queued" => "Queued",
        "running" => "Running",
        "stopped" => "Stopped",
        "done" => "Done",
        "archive" => "Archive",
        other => other,
    };
    rows.push(("Flow".into(), info.title.clone()));
    rows.push(("Stage".into(), label.into()));
    if !info.detail.is_empty() {
        rows.push(("Reason".into(), info.detail.clone()));
    }
    if info.blocked {
        rows.push((
            "Status".into(),
            if info.held && info.position == Some(1) {
                "Get a reply here before continuing.".into()
            } else {
                "Processing interrupted. The flow pauses here.".into()
            },
        ));
    }
    if let Some(position) = info.position {
        rows.push(("Queue position".into(), format!("#{position}")));
    }
    if pinned {
        rows.push(("Purpose".into(), "Manual chat only; not queued.".into()));
    }
    rows
}

/// Inline execution-message editor: tracks saved text and dirty state; edits are ignored while pinned.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct RunEditor {
    pub saved: String,
    pub text: String,
    pub dirty: bool,
    pub saving: bool,
    pub read_only: bool,
}

impl RunEditor {
    pub fn update(&mut self, run: &str, pinned: bool) {
        self.read_only = pinned;
        if !self.dirty && !self.saving {
            self.saved = run.to_string();
            self.text = run.to_string();
        }
    }

    pub fn input(&mut self, value: &str) {
        self.text = value.to_string();
        self.dirty = self.text.trim() != self.saved;
    }

    /// Text to submit, or a validation message when blank / no changes / read-only.
    pub fn submit(&mut self) -> Result<(String, String), String> {
        if self.saving || !self.dirty || self.read_only {
            return Err(String::new());
        }
        let run = self.text.trim().to_string();
        if run.is_empty() {
            return Err("Enter a message".into());
        }
        Ok((self.flow_id_placeholder(), run))
    }

    fn flow_id_placeholder(&self) -> String {
        String::new()
    }

    pub fn saved(&mut self, run: &str) {
        self.saved = run.to_string();
        self.dirty = self.text.trim() != self.saved;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn updates_finish_running_lane_and_split_ndjson() {
        let mut lanes = vec![FlowLane {
            id: "f1".into(),
            title: "Flow".into(),
            problem: String::new(),
            rows: vec![FlowRow { id: "s1".into(), stage: "running".into(), title: "A".into() }],
            ..Default::default()
        }];
        let flows = vec![json!({"id": "f1", "title": "Flow", "problem": "stopped here", "rows": []})];
        let (finished, toasts) = apply_updates(&mut lanes, &flows);
        assert_eq!(finished, vec!["f1"]);
        assert_eq!(toasts, vec!["Flow: stopped here"]);
        assert!(lanes[0].rows.is_empty());
        let mut buffer = String::new();
        let a = split_ndjson(&mut buffer, "{\"flows\":[{\"id\":\"f1\"}]}\n{\"flows\":[");
        assert_eq!(a.len(), 1);
        let b = split_ndjson(&mut buffer, "{\"id\":\"f2\"}]}\n");
        assert_eq!(b[0]["id"], "f2");
        assert!(buffer.is_empty());
    }

    #[test]
    fn move_and_view_and_editor() {
        assert_eq!(move_payload("f", "s", "queued", "x", false)["after"], true);
        assert_eq!(move_payload("f", "s", "queued", "x", true)["after"], false);
        assert_eq!(move_payload("f", "s", "done", "x", false)["after"], false);
        let flow = FlowLane {
            id: "f".into(),
            archived: vec![],
            rows: vec![
                FlowRow { id: "a".into(), stage: "queued".into(), title: "".into() },
                FlowRow { id: "b".into(), stage: "queued".into(), title: "".into() },
                FlowRow { id: "c".into(), stage: "stopped".into(), title: "".into() },
            ],
            ..Default::default()
        };
        let view = lane_view(&flow, "b", false);
        assert_eq!(view["wide"], true);
        assert_eq!(view["byStage"]["queued"][0]["id"], "b");
        assert_eq!(view["byStage"]["running"][0]["id"], "c");
        assert_eq!(composer_session("prep", false, "s1", true).as_deref(), Some("s1"));
        assert!(composer_session("prep", true, "s1", true).is_none());
        let mut editor = RunEditor::default();
        editor.update("old", false);
        editor.input(" new ");
        assert!(editor.dirty);
        assert_eq!(editor.submit().unwrap().1, "new");
        editor.saved("new");
        assert!(!editor.dirty);
        editor.input("");
        assert_eq!(editor.submit(), Err("Enter a message".into()));
    }

    #[test]
    fn payloads_and_info() {
        let body = waterfall_action_payload("switch", "/p", json!({"x": 1}));
        assert_eq!(body["path"], "/p");
        assert_eq!(body["action"], "switch");
        assert_eq!(body["x"], 1);
        assert_eq!(delete_flow_payload("f", Some("c"))["confirmation"], "c");
        assert_eq!(switch_worktree_payload("f", "a", "b", "i")["source"], "a");
        let lane = FlowLane { worktree: "/w".into(), branch: "main".into(), problem: "bad".into(), ..Default::default() };
        let rows = describe_flow(&lane, Some("main"));
        assert_eq!(rows[2].0, "Flow stopped");
        let info = FlowTaskInfo {
            title: "F".into(),
            stage: "running".into(),
            blocked: true,
            position: Some(1),
            held: true,
            ..Default::default()
        };
        assert!(flow_info_rows(&info, false).iter().any(|(k, v)| k == "Status" && v.contains("reply")));
    }
}
