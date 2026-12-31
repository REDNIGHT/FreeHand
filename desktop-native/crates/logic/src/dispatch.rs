//! Dispatch panel state from `web/dispatch-panel.js` (DOM-free): status labels, elapsed clock,
//! member rows and run reconciliation. The page only renders the last polled observation.

use crate::quotes::title_preview;
use crate::util::plural;
use serde::{Deserialize, Serialize};
use serde_json::Value;

pub fn status_label(state: &str) -> Option<&'static str> {
    match state {
        "running" => Some("Running"),
        "waiting_input" => Some("Waiting for answer"),
        "queued" => Some("Queued"),
        "idle" => Some("Idle"),
        "stopping" => Some("Stopping"),
        "interrupted" => Some("Interrupted"),
        "failed" => Some("Failed"),
        "unavailable" => Some("Unavailable"),
        _ => None,
    }
}

/// `clock(s)`: zero-padded `HH:MM:SS` (hours are not wrapped at 24).
pub fn clock(seconds: u64) -> String {
    format!("{:02}:{:02}:{:02}", seconds / 3600, (seconds / 60) % 60, seconds % 60)
}

pub fn elapsed(started: f64, now_secs: f64) -> u64 {
    ((now_secs - started).floor().max(0.0)) as u64
}

/// `tick()` base elapsed: server-observed `elapsed` plus time since this observation was synced.
/// `since` is `None` while the run is paused, so the clock stays frozen.
pub fn elapsed_at(elapsed: f64, since: Option<f64>, now_secs: f64) -> u64 {
    let delta = since.map_or(0.0, |at| (now_secs - at).max(0.0));
    (elapsed + delta).floor().max(0.0) as u64
}

/// Text for a `<time>` node: `HH:MM:SS` plus ` / HH:MM:SS` when a truthy budget was recorded.
pub fn time_text(elapsed: f64, budget: Option<f64>, since: Option<f64>, now_secs: f64) -> String {
    let text = clock(elapsed_at(elapsed, since, now_secs));
    match budget.filter(|b| *b != 0.0) {
        Some(budget) => format!("{text} / {}", clock(budget.max(0.0) as u64)),
        None => text,
    }
}

/// Title of a dispatch box: paused runs keep their clock frozen.
pub fn run_title(run: &DispatchRun) -> &'static str {
    if run.paused {
        "Paused"
    } else {
        "Dispatching"
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MemberRow {
    pub id: String,
    pub state: String,
    pub label: String,
    pub name: String,
    pub disabled: bool,
}

/// `memberRow(member)`: own title wins, then a matching overview session's title preview, then id.
pub fn member_row(member: &Value, overview: Option<&Value>) -> MemberRow {
    let id = member.get("id").and_then(Value::as_str).unwrap_or("").to_string();
    let state = member.get("state").and_then(Value::as_str).unwrap_or("").to_string();
    let title = member.get("title").and_then(Value::as_str).unwrap_or("");
    let name = if !title.is_empty() {
        title.to_string()
    } else {
        let known = overview.and_then(|data| find_session(data, &id));
        match known {
            Some(session) => title_from_session(session).unwrap_or_else(|| id.clone()),
            None => id.clone(),
        }
    };
    MemberRow {
        disabled: state == "unavailable",
        label: status_label(&state).unwrap_or("").to_string(),
        id,
        state,
        name,
    }
}

fn find_session<'a>(overview: &'a Value, id: &str) -> Option<&'a Value> {
    overview
        .as_array()?
        .iter()
        .flat_map(|group| group.get("sessions").and_then(Value::as_array).into_iter().flatten())
        .find(|session| session.get("id").and_then(Value::as_str) == Some(id))
}

fn title_from_session(session: &Value) -> Option<String> {
    let title = session.get("title").and_then(Value::as_str).unwrap_or("");
    if title.is_empty() {
        return None;
    }
    let quoted = session.get("quoted_title").and_then(Value::as_bool).unwrap_or(false);
    Some(title_preview(title, quoted))
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct DispatchMember {
    pub id: String,
    #[serde(default)]
    pub title: String,
    pub state: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct DispatchRun {
    pub id: String,
    #[serde(default)]
    pub elapsed: f64,
    #[serde(default)]
    pub paused: bool,
    #[serde(default)]
    pub budget: Option<f64>,
    #[serde(default)]
    pub members: Vec<DispatchMember>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct SyncBox {
    pub id: String,
    pub title: &'static str,
    pub count_label: String,
    pub members: Vec<DispatchMember>,
    pub elapsed: f64,
    pub paused: bool,
    pub budget: Option<f64>,
}

/// Result of `sync(runs)`. `None` means the early return kept the hidden panel untouched.
#[derive(Debug, Clone, PartialEq)]
pub struct DispatchSync {
    /// Box ids in DOM order: surviving previous boxes first, then newly appended runs.
    pub order: Vec<String>,
    pub boxes: Vec<SyncBox>,
    pub removed: Vec<String>,
    pub panel_hidden: bool,
}

/// Reconcile polled runs with existing boxes. Existing boxes keep their position and open state;
/// runs no longer present are removed; new runs append in run order.
pub fn sync_runs(previous: &[String], runs: &[DispatchRun], panel_hidden: bool) -> Option<DispatchSync> {
    if runs.is_empty() && panel_hidden {
        return None;
    }
    let mut order = Vec::new();
    let mut boxes = Vec::new();
    for id in previous {
        if let Some(run) = runs.iter().find(|run| &run.id == id) {
            order.push(id.clone());
            boxes.push(sync_box(run));
        }
    }
    for run in runs {
        if !previous.iter().any(|id| id == &run.id) {
            order.push(run.id.clone());
            boxes.push(sync_box(run));
        }
    }
    let removed = previous
        .iter()
        .filter(|id| !runs.iter().any(|run| &run.id == *id))
        .cloned()
        .collect();
    Some(DispatchSync {
        order,
        boxes,
        removed,
        panel_hidden: runs.is_empty(),
    })
}

fn sync_box(run: &DispatchRun) -> SyncBox {
    SyncBox {
        id: run.id.clone(),
        title: run_title(run),
        count_label: plural(run.members.len() as i64, "conversation"),
        members: run.members.clone(),
        elapsed: run.elapsed,
        paused: run.paused,
        budget: run.budget,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn labels_clock_and_elapsed() {
        assert_eq!(status_label("waiting_input"), Some("Waiting for answer"));
        assert_eq!(status_label("other"), None);
        assert_eq!(clock(3661), "01:01:01");
        assert_eq!(clock(360_000), "100:00:00");
        assert_eq!(elapsed(100.0, 95.0), 0);
        assert_eq!(elapsed(100.0, 105.9), 5);
        assert_eq!(elapsed_at(12.5, Some(100.0), 102.9), 15);
        assert_eq!(elapsed_at(12.5, None, 200.0), 12);
        assert_eq!(time_text(12.5, None, Some(100.0), 102.0), "00:00:14");
        assert_eq!(time_text(12.5, Some(90.0), Some(100.0), 102.0), "00:00:14 / 00:01:30");
        assert_eq!(time_text(12.5, Some(90.0), None, 102.0), "00:00:12 / 00:01:30");
        assert_eq!(time_text(12.5, Some(0.0), Some(100.0), 102.0), "00:00:14");
    }

    #[test]
    fn poll_response_uses_elapsed_and_paused_fields() {
        let run: DispatchRun = serde_json::from_value(serde_json::json!({
            "id": "d1",
            "elapsed": 42.75,
            "paused": true,
            "budget": 120,
            "members": [{"id": "s1", "title": "A", "state": "running"}]
        }))
        .unwrap();
        assert_eq!(run.elapsed, 42.75);
        assert!(run.paused);
        assert_eq!(run_title(&run), "Paused");
        let running = DispatchRun { paused: false, ..run.clone() };
        assert_eq!(run_title(&running), "Dispatching");
        let box_ = sync_box(&run);
        assert_eq!(box_.title, "Paused");
        assert_eq!(box_.elapsed, 42.75);
        assert_eq!(box_.budget, Some(120.0));
        assert!(box_.paused);
    }

    #[test]
    fn member_name_and_disabled_state() {
        let member = json!({"id": "s2", "state": "unavailable"});
        let overview = json!([{"sessions": [
            {"id": "s1", "title": "First"},
            {"id": "s2", "title": "Hidden", "quoted_title": true}
        ]}]);
        let row = member_row(&member, Some(&overview));
        assert_eq!(row.name, "Hidden");
        assert_eq!(row.disabled, true);
        assert_eq!(row.label, "Unavailable");
        let own = member_row(&json!({"id": "s2", "title": "Own", "state": "running"}), Some(&overview));
        assert_eq!(own.name, "Own");
        assert_eq!(own.disabled, false);
        let unknown = member_row(&json!({"id": "missing", "state": "idle"}), Some(&overview));
        assert_eq!(unknown.name, "missing");
        let no_overview = member_row(&json!({"id": "s9", "state": "queued"}), None);
        assert_eq!(no_overview.label, "Queued");
    }

    #[test]
    fn sync_reconciles_order_and_removals() {
        let run = |id: &str, n: usize| DispatchRun {
            id: id.into(),
            elapsed: 0.0,
            paused: false,
            budget: None,
            members: vec![
                DispatchMember { id: "a".into(), title: "".into(), state: "running".into() };
                n
            ],
        };
        // Empty runs while hidden is the no-op path.
        assert_eq!(sync_runs(&["old".into()], &[], true), None);
        let previous = vec!["b".into(), "old".into()];
        let runs = vec![run("a", 1), run("b", 2)];
        let sync = sync_runs(&previous, &runs, false).unwrap();
        assert_eq!(sync.order, vec!["b", "a"]);
        assert_eq!(sync.removed, vec!["old"]);
        assert_eq!(sync.boxes[0].count_label, "2 conversations");
        assert_eq!(sync.boxes[1].count_label, "1 conversation");
        assert!(!sync.panel_hidden);
        let cleared = sync_runs(&sync.order, &[], false).unwrap();
        assert!(cleared.panel_hidden);
        assert_eq!(cleared.order.len(), 0);
        assert_eq!(cleared.removed, vec!["b", "a"]);
    }
}
