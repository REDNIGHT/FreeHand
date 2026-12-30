//! Sidebar and overview view-models: grouping, ordering, unread marks, search and activity.
//! All data comes from `/api/state` and `/api/search`; this module only applies client-side rules.

use crate::model::{Overview, ProjectGroup, SessionRow, SessionState};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct SidebarModel {
    /// Session -> last read timestamp; 0 means manually unread.
    #[serde(default)]
    pub seen: BTreeMap<String, u64>,
    #[serde(default)]
    pub query: String,
    #[serde(default)]
    pub search_archived: bool,
}

impl SidebarModel {
    /// Record that a session was seen at `at` (epoch seconds); timestamps only move forward.
    pub fn mark_seen(&mut self, session: &str, at: u64) {
        let current = self.seen.get(session).copied().unwrap_or(0);
        self.seen.insert(session.to_string(), current.max(at));
    }

    pub fn mark_unread(&mut self, session: &str) {
        self.seen.insert(session.to_string(), 0);
    }

    pub fn is_reading(&self, session: &str, current: Option<&str>) -> bool {
        current == Some(session) && !self.is_manually_unread(session)
    }

    pub fn is_manually_unread(&self, session: &str) -> bool {
        self.seen.get(session) == Some(&0)
    }

    pub fn seen_at(&self, session: &str) -> Option<u64> {
        self.seen.get(session).copied()
    }

    pub fn unread(&self, row: &SessionRow, current: Option<&str>) -> bool {
        if row.busy || self.is_reading(&row.id, current) {
            return false;
        }
        match self.seen.get(&row.id) {
            None => false,
            Some(0) => true,
            Some(at) => session_time(row).map(|time| time > at + 1).unwrap_or(false),
        }
    }

    /// Apply the search query to a list of rows. Empty query keeps all rows.
    pub fn filter<'a>(&self, rows: impl IntoIterator<Item = &'a SessionRow>) -> Vec<SessionRow> {
        let needle = self.query.trim().to_lowercase();
        rows.into_iter()
            .filter(|row| {
                if !self.search_archived && row.archived {
                    return false;
                }
                if needle.is_empty() {
                    return true;
                }
                row.title.to_lowercase().contains(&needle)
                    || row.project.to_lowercase().contains(&needle)
                    || row.branch.to_lowercase().contains(&needle)
                    || row.id.to_lowercase().contains(&needle)
            })
            .cloned()
            .collect()
    }
}

/// `updated` arrives either as an epoch number or an ISO-like string; unknown shapes yield `None`.
pub fn session_time(row: &SessionRow) -> Option<u64> {
    match &row.updated {
        serde_json::Value::Number(number) => number
            .as_u64()
            .or_else(|| number.as_f64().map(|f| f.max(0.0) as u64)),
        serde_json::Value::String(text) => text.trim().parse::<u64>().ok(),
        _ => None,
    }
}

/// A session is "working" when its live state says so, else the overview row does.
pub fn row_busy(row: &SessionRow, state: Option<&SessionState>) -> bool {
    match state {
        Some(state) if state.id == row.id => state.busy || state.elsewhere,
        _ => row.busy,
    }
}

pub fn pinned_sessions(overview: &Overview) -> Vec<SessionRow> {
    overview.pinned.clone()
}

pub fn activity_rows(overview: &Overview) -> Vec<SessionRow> {
    overview.activity.clone()
}

/// Projects in sidebar order, each with its non-archived sessions sorted (pinned, busy, updated).
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct SidebarGroup {
    pub path: Option<String>,
    pub name: String,
    pub missing: bool,
    pub unloaded: bool,
    pub count: u64,
    pub archived: u64,
    pub sessions: Vec<SessionRow>,
}

pub fn sort_rows(rows: &mut [SessionRow]) {
    rows.sort_by(|a, b| {
        b.pinned
            .cmp(&a.pinned)
            .then_with(|| b.busy.cmp(&a.busy))
            .then_with(|| session_time(b).cmp(&session_time(a)))
            .then_with(|| a.title.to_lowercase().cmp(&b.title.to_lowercase()))
    });
}

fn group_view(group: &ProjectGroup, search: &SidebarModel) -> SidebarGroup {
    let mut sessions: Vec<SessionRow> = search
        .filter(group.sessions.iter().filter(|row| !row.archived))
        .into_iter()
        .collect();
    sort_rows(&mut sessions);
    SidebarGroup {
        path: group.path.clone(),
        name: group.name.clone(),
        missing: group.missing,
        unloaded: group.unloaded,
        count: group.count.max(group.sessions.len() as u64),
        archived: group.archived,
        sessions,
    }
}

/// All sidebar groups: loose sessions ("No project") first, then projects.
pub fn sidebar_groups(overview: &Overview, search: &SidebarModel) -> Vec<SidebarGroup> {
    let mut groups = Vec::new();
    let mut loose = group_view(&overview.no_project, search);
    if loose.path.is_none() && loose.name.is_empty() {
        loose.name = "No project".into();
    }
    if !loose.sessions.is_empty() || overview.no_project.count > 0 || search.query.is_empty() {
        groups.push(loose);
    }
    for project in &overview.projects {
        let group = group_view(project, search);
        if !group.sessions.is_empty() || (search.query.is_empty() && !group.unloaded) {
            groups.push(group);
        }
    }
    groups
}

pub fn sidebar_group(
    overview: &Overview,
    path: &str,
    search: &SidebarModel,
) -> Option<SidebarGroup> {
    overview
        .projects
        .iter()
        .find(|group| group.path.as_deref() == Some(path))
        .map(|group| group_view(group, search))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn row(id: &str, title: &str, updated: u64, pinned: bool, busy: bool) -> SessionRow {
        serde_json::from_value(json!({
            "id": id, "title": title, "project": "P", "updated": updated, "pinned": pinned, "busy": busy
        }))
        .unwrap()
    }

    #[test]
    fn sorts_pinned_then_busy_then_updated() {
        let mut rows = vec![
            row("a", "old", 10, false, false),
            row("b", "new", 30, false, false),
            row("c", "busy", 5, false, true),
            row("d", "pinned", 1, true, false),
        ];
        sort_rows(&mut rows);
        let ids: Vec<&str> = rows.iter().map(|r| r.id.as_str()).collect();
        assert_eq!(ids, vec!["d", "c", "b", "a"]);
    }

    #[test]
    fn unread_follows_seen_timestamps_and_current_reading() {
        let r = row("s1", "T", 100, false, false);
        let mut model = SidebarModel::default();
        assert!(!model.unread(&r, None));
        model.mark_seen("s1", 50);
        assert!(model.unread(&r, None));
        assert!(!model.unread(&r, Some("s1")));
        assert!(model.unread(&r, Some("other")));
        model.mark_seen("s1", 100);
        assert!(!model.unread(&r, None));
        model.mark_unread("s1");
        assert!(model.unread(&r, Some("s1")));
        let busy = row("s2", "B", 100, false, true);
        model.mark_unread("s2");
        assert!(!model.unread(&busy, None));
    }

    #[test]
    fn filters_by_title_project_branch_and_archived() {
        let rows = vec![
            SessionRow {
                id: "1".into(),
                title: "Fix Parser".into(),
                project: "Core".into(),
                branch: "main".into(),
                ..Default::default()
            },
            SessionRow {
                id: "2".into(),
                title: "UI polish".into(),
                project: "Client".into(),
                branch: "gpui".into(),
                archived: true,
                ..Default::default()
            },
        ];
        let mut model = SidebarModel::default();
        assert_eq!(model.filter(&rows).len(), 1);
        model.query = "parser".into();
        assert_eq!(model.filter(&rows)[0].id, "1");
        model.query = "gpui".into();
        model.search_archived = true;
        assert_eq!(model.filter(&rows)[0].id, "2");
    }

    #[test]
    fn sidebar_groups_order_and_counts() {
        let overview: Overview = serde_json::from_value(json!({
            "no_project": {"path": null, "name": "No project", "sessions": [
                {"id": "loose", "title": "Loose", "updated": 5}
            ], "count": 1},
            "projects": [
                {"path": "/p", "name": "P", "count": 2, "sessions": [
                    {"id": "b", "title": "B", "updated": 10},
                    {"id": "a", "title": "A", "updated": 20, "pinned": true},
                    {"id": "old", "title": "Old", "updated": 99, "archived": true}
                ]}
            ]
        }))
        .unwrap();
        let search = SidebarModel::default();
        let groups = sidebar_groups(&overview, &search);
        assert_eq!(groups.len(), 2);
        assert_eq!(groups[0].name, "No project");
        assert_eq!(groups[1].sessions.len(), 2);
        assert_eq!(groups[1].sessions[0].id, "a");
        assert!(overview.find_session("loose").is_some());
        assert!(overview.find_session("old").is_some());
    }

    #[test]
    fn unread_tolerance_and_seen_only_move_forward() {
        let r = row("s1", "T", 10, false, false);
        let mut model = SidebarModel::default();
        model.mark_seen("s1", 10);
        model.mark_seen("s1", 5);
        assert_eq!(model.seen_at("s1"), Some(10));
        // A one-second clock skew is still considered read (`s.updated > seen + 1`).
        assert!(!model.unread(&r, None));
        let later = row("s1", "T", 12, false, false);
        assert!(model.unread(&later, None));
        assert!(!model.unread(&later, Some("s1")));
        model.mark_unread("s1");
        assert_eq!(model.seen_at("s1"), Some(0));
        assert!(model.unread(&r, Some("s1")));
    }

    #[test]
    fn busy_uses_live_state_when_it_belongs_to_the_row() {
        let r = row("s1", "T", 1, false, true);
        let state: SessionState =
            serde_json::from_value(json!({"id": "s1", "busy": false})).unwrap();
        assert!(!row_busy(&r, Some(&state)));
        let other: SessionState =
            serde_json::from_value(json!({"id": "s2", "busy": false})).unwrap();
        assert!(row_busy(&r, Some(&other)));
    }
}
