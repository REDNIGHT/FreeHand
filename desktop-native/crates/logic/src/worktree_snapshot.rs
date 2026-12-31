//! Display helpers from `worktree-snapshot.js` (`freehandWorktrees`): empty-state text, row
//! conversation counts and the refresh-button tooltip. Streaming/merge rules live in `checkout`.

use serde_json::Value;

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
}
