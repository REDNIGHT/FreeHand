//! Display helpers from `worktree-snapshot.js` (`freehandWorktrees`): empty-state text, row
//! conversation counts and the refresh-button tooltip. Streaming/merge rules live in `checkout`.

use serde_json::{Map, Value, json};
use std::collections::BTreeMap;

pub const REFRESH_LABEL: &str = "Refresh worktrees";
pub const LAST_REFRESH_PREFIX: &str = "Last refresh: ";

/// `empty(data)`: text shown when there are no worktree rows to list.
pub fn snapshot_empty(invalid_snapshot: bool) -> &'static str {
    if invalid_snapshot {
        "Unreadable worktree snapshot. Click refresh."
    } else {
        "No saved worktrees. Click refresh."
    }
}

/// Rendered conversation-count node from `count(data, path)`: its text and hover title.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SnapshotCount {
    pub text: String,
    pub title: String,
}

/// `count(data, path)`: `occupancy[path].users` drives both the visible count (`—` until the
/// snapshot reports users) and the title (chat titles joined by newlines, or `No conversations`).
pub fn snapshot_count(occupancy: Option<&Value>, path: &str) -> SnapshotCount {
    let users = occupancy
        .and_then(|map| map.get(path))
        .and_then(|entry| entry.get("users"))
        .and_then(Value::as_array);
    match users {
        Some(list) => {
            let joined = list
                .iter()
                .map(|user| user.get("title").and_then(Value::as_str).unwrap_or(""))
                .collect::<Vec<_>>()
                .join("\n");
            SnapshotCount {
                text: list.len().to_string(),
                title: if joined.is_empty() { "No conversations".into() } else { joined },
            }
        }
        None => SnapshotCount { text: "—".into(), title: "Not refreshed".into() },
    }
}

/// `title(data)` for the refresh button. When `refreshed` is truthy (a non-zero epoch-seconds
/// timestamp), `format_local` receives the epoch milliseconds to render as a local date string
/// (`new Date(refreshed * 1000).toLocaleString()`); otherwise only the button label is returned.
pub fn snapshot_title(
    refreshed_seconds: Option<f64>,
    format_local: impl FnOnce(f64) -> String,
) -> String {
    match refreshed_seconds {
        Some(seconds) if seconds != 0.0 && !seconds.is_nan() => {
            format!("{REFRESH_LABEL}\n{LAST_REFRESH_PREFIX}{}", format_local(seconds * 1000.0))
        }
        _ => REFRESH_LABEL.to_string(),
    }
}


/// Icon/title state for the two `freehandWorktrees.controls` buttons.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SnapshotButton {
    pub class: &'static str,
    pub label: &'static str,
    pub icon: &'static str,
    pub discover: bool,
    pub disabled: bool,
    pub title: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SnapshotControls {
    /// Only Hg worktree panels offer Collect worktrees.
    pub collect: Option<SnapshotButton>,
    pub reload: SnapshotButton,
}

/// `controls(host, data)`: both buttons are disabled while a refresh job for this project key is
/// running; the refresh button's tooltip comes from `title(data)`.
pub fn snapshot_controls(
    vcs: &str,
    project_key: &str,
    running_jobs: &[String],
    refreshed_seconds: Option<f64>,
    format_local: impl FnOnce(f64) -> String,
) -> SnapshotControls {
    let disabled = running_jobs.iter().any(|key| key == project_key);
    let collect = (vcs == "hg").then(|| SnapshotButton {
        class: "hg-discover",
        label: "Collect worktrees",
        icon: "inbox",
        discover: true,
        disabled,
        title: "Collect worktrees".into(),
    });
    let reload = SnapshotButton {
        class: "tree-refresh",
        label: "Refresh worktrees",
        icon: "refresh",
        discover: false,
        disabled,
        title: snapshot_title(refreshed_seconds, format_local),
    };
    SnapshotControls { collect, reload }
}

/// `watch(host, data, update)`'s snapshot application: spread the incoming snapshot but keep the
/// row's root/cwd and mark it as an other-tree whenever `main` is truthy and differs from root.
pub fn apply_snapshot_update(next: &Value, root: &str, cwd: &str) -> Value {
    let mut out = next.as_object().cloned().unwrap_or_else(Map::new);
    out.insert("root".into(), json!(root));
    out.insert("cwd".into(), json!(cwd));
    let main = next.get("main").and_then(Value::as_str).unwrap_or("");
    let worktree = !main.is_empty() && main != root;
    out.insert("worktree".into(), Value::Bool(worktree));
    Value::Object(out)
}

/// Deferred snapshot update while a row press is in flight (`host.snapshotPress`/`snapshotUpdate`).
#[derive(Debug, Clone, Default, PartialEq)]
pub struct SnapshotWatch {
    pub pressed: bool,
    generation: u64,
    pending: Option<Value>,
}

impl SnapshotWatch {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn begin_press(&mut self) -> u64 {
        self.generation = self.generation.wrapping_add(1);
        self.pressed = true;
        self.pending = None;
        self.generation
    }

    /// `onSnapshot(next)`: while pressed keep only the latest applied snapshot; otherwise apply now.
    pub fn update(&mut self, next: &Value, root: &str, cwd: &str) -> Option<Value> {
        let applied = apply_snapshot_update(next, root, cwd);
        if self.pressed {
            self.pending = Some(applied);
            None
        } else {
            Some(applied)
        }
    }

    /// Pointer release: stale presses do nothing; a live press applies its deferred update only
    /// if the host is still connected, then clears the pending slot.
    pub fn release_press(&mut self, generation: u64, connected: bool) -> Option<Value> {
        if !self.pressed || generation != self.generation {
            return None;
        }
        self.pressed = false;
        let pending = self.pending.take();
        if connected {
            pending
        } else {
            None
        }
    }
}

/// Per-project refresh job registry (`jobs` Map in JS): one in-flight job per projectKey.
#[derive(Debug, Default)]
pub struct SnapshotJobs {
    keys: BTreeMap<String, u64>,
    next_id: u64,
}

impl SnapshotJobs {
    pub fn start(&mut self, key: &str) -> Option<u64> {
        if self.keys.contains_key(key) {
            return None;
        }
        self.next_id += 1;
        self.keys.insert(key.to_string(), self.next_id);
        Some(self.next_id)
    }

    pub fn finish(&mut self, key: &str) -> bool {
        self.keys.remove(key).is_some()
    }

    pub fn is_running(&self, key: &str) -> bool {
        self.keys.contains_key(key)
    }

    pub fn running_keys(&self) -> Vec<String> {
        self.keys.keys().cloned().collect()
    }
}

#[derive(Debug, Clone, PartialEq)]
pub enum SnapshotPartError {
    Server(String),
    ProjectChanged,
    Interrupted,
}

/// Incremental parser for the newline-delimited streaming refresh response (`run`).
#[derive(Debug, Default)]
pub struct SnapshotStream {
    project_key: String,
    data: Option<Value>,
}

impl SnapshotStream {
    pub fn new(project_key: &str) -> Self {
        SnapshotStream { project_key: project_key.to_string(), data: None }
    }

    pub fn data(&self) -> Option<&Value> {
        self.data.as_ref()
    }

    /// Parse one complete line; returns the current snapshot to notify after `ref`/stage parts.
    pub fn push_line(&mut self, line: &str) -> Result<Option<Value>, SnapshotPartError> {
        let part: Value = serde_json::from_str(line).map_err(|err| SnapshotPartError::Server(err.to_string()))?;
        if let Some(error) = part.get("error").and_then(Value::as_str).filter(|err| !err.is_empty()) {
            return Err(SnapshotPartError::Server(error.to_string()));
        }
        if part.get("projectKey").and_then(Value::as_str) != Some(self.project_key.as_str()) {
            return Err(SnapshotPartError::ProjectChanged);
        }
        if part.get("stage").and_then(Value::as_str) == Some("ref") {
            let row = part.get("row").cloned().unwrap_or(Value::Null);
            let path = row.get("path").cloned().unwrap_or(Value::Null);
            let mut current = self.data.take().unwrap_or_else(|| json!({}));
            if let Some(worktrees) = current.get_mut("worktrees").and_then(Value::as_array_mut) {
                for tree in worktrees.iter_mut() {
                    if tree.get("path") == Some(&path) {
                        *tree = row.clone();
                    }
                }
            }
            self.data = Some(current);
        } else {
            self.data = Some(part);
        }
        Ok(self.data.clone())
    }

    pub fn finish(&self) -> Result<Value, SnapshotPartError> {
        match &self.data {
            Some(data) if data.get("stage").and_then(Value::as_str) == Some("done") => Ok(data.clone()),
            _ => Err(SnapshotPartError::Interrupted),
        }
    }
}

/// `run`'s POST body: session-bound rows send `{session, cwd}`; project rows send `{folder}`.
pub fn snapshot_request_body(
    session: Option<&str>,
    cwd: &str,
    discover: bool,
    project_key: &str,
) -> Value {
    let mut body = Map::new();
    match session {
        Some(session) if !session.is_empty() => {
            body.insert("session".into(), json!(session));
            body.insert("cwd".into(), json!(cwd));
        }
        _ => {
            body.insert("folder".into(), json!(cwd));
        }
    }
    body.insert("discover".into(), Value::Bool(discover));
    body.insert("projectKey".into(), json!(project_key));
    Value::Object(body)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn snapshot_empty_switches_on_invalid_snapshot() {
        assert_eq!(snapshot_empty(false), "No saved worktrees. Click refresh.");
        assert_eq!(snapshot_empty(true), "Unreadable worktree snapshot. Click refresh.");
    }

    #[test]
    fn snapshot_count_renders_users_or_missing_refresh_state() {
        let occupancy = json!({
            "/w": {"users": []},
            "/a": {"users": [{"title": "Chat A"}, {"title": "Chat B"}]},
            "/mixed": {"users": [{"title": null}, {"title": "B"}]}
        });
        let empty = snapshot_count(Some(&occupancy), "/w");
        assert_eq!(empty, SnapshotCount { text: "0".into(), title: "No conversations".into() });
        let titled = snapshot_count(Some(&occupancy), "/a");
        assert_eq!(titled, SnapshotCount { text: "2".into(), title: "Chat A\nChat B".into() });
        let mixed = snapshot_count(Some(&occupancy), "/mixed");
        assert_eq!(mixed, SnapshotCount { text: "2".into(), title: "\nB".into() });
        let missing = snapshot_count(Some(&occupancy), "/none");
        assert_eq!(missing, SnapshotCount { text: "—".into(), title: "Not refreshed".into() });
        let no_map = snapshot_count(None, "/w");
        assert_eq!(no_map, SnapshotCount { text: "—".into(), title: "Not refreshed".into() });
    }

    #[test]
    fn snapshot_title_appends_local_refresh_time_only_when_truthy() {
        assert_eq!(snapshot_title(None, |ms| format!("T{ms}")), "Refresh worktrees");
        assert_eq!(snapshot_title(Some(0.0), |ms| format!("T{ms}")), "Refresh worktrees");
        assert_eq!(
            snapshot_title(Some(1_700_000_000.5), |ms| format!("T{ms}")),
            "Refresh worktrees\nLast refresh: T1700000000500"
        );
    }

    #[test]
    fn snapshot_controls_disable_while_job_running_and_hg_collects() {
        let jobs = vec!["/w".to_string()];
        let hg = snapshot_controls("hg", "/w", &jobs, Some(0.0), |ms| format!("T{ms}"));
        let collect = hg.collect.expect("hg collect");
        assert!(collect.discover && collect.disabled && collect.icon == "inbox");
        assert!(hg.reload.disabled);
        let git = snapshot_controls("git", "/w", &jobs, None, |ms| format!("T{ms}"));
        assert!(git.collect.is_none());
        assert_eq!(git.reload.title, "Refresh worktrees");
    }

    #[test]
    fn snapshot_watch_keeps_root_cwd_and_defers_while_pressed() {
        let next = json!({"projectKey": "/p", "main": "/main", "stage": "done"});
        let applied = apply_snapshot_update(&next, "/other", "/other/sub");
        assert_eq!(applied["root"], "/other");
        assert_eq!(applied["cwd"], "/other/sub");
        assert_eq!(applied["worktree"], true);
        assert_eq!(apply_snapshot_update(&next, "/main", "/main")["worktree"], false);
        let mut watch = SnapshotWatch::new();
        assert!(watch.update(&next, "/w", "/w").is_some());
        let press = watch.begin_press();
        assert!(watch.update(&next, "/w", "/w").is_none());
        assert!(watch.release_press(press + 1, true).is_none());
        let released = watch.release_press(press, true).unwrap();
        assert_eq!(released["root"], "/w");
        assert!(watch.release_press(press, true).is_none());
    }

    #[test]
    fn snapshot_stream_replaces_ref_rows_and_requires_done() {
        let mut stream = SnapshotStream::new("/p");
        let first = stream
            .push_line(&json!({"projectKey": "/p", "stage": "scan", "worktrees": [{"path": "/a", "x": 1}]}).to_string())
            .unwrap()
            .unwrap();
        assert_eq!(first["stage"], "scan");
        let refs = stream
            .push_line(&json!({"projectKey": "/p", "stage": "ref", "row": {"path": "/a", "x": 2}}).to_string())
            .unwrap()
            .unwrap();
        assert_eq!(refs["worktrees"][0]["x"], 2);
        assert_eq!(stream.finish(), Err(SnapshotPartError::Interrupted));
        stream.push_line(&json!({"projectKey": "/p", "stage": "done"}).to_string()).unwrap();
        assert_eq!(stream.finish().unwrap()["stage"], "done");
        assert_eq!(
            stream.push_line(&json!({"projectKey": "/q"}).to_string()),
            Err(SnapshotPartError::ProjectChanged)
        );
        assert_eq!(
            stream.push_line(&json!({"error": "boom"}).to_string()),
            Err(SnapshotPartError::Server("boom".into()))
        );
        assert_eq!(snapshot_request_body(None, "/p", true, "/p")["folder"], "/p");
        assert_eq!(snapshot_request_body(Some("s1"), "/p", false, "/p")["session"], "s1");
        let mut jobs = SnapshotJobs::default();
        assert!(jobs.start("/p").is_some());
        assert!(jobs.start("/p").is_none());
        assert!(jobs.is_running("/p"));
        assert!(jobs.finish("/p"));
        assert!(jobs.start("/p").is_some());
    }
}
