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


// ---------------------------------------------------------------------------
// Sidebar history page paging (`loadSidebarPage` / `loadMoreSidebar`)
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct SidebarGroupRef {
    pub path: String,
    pub name: String,
}

/// State of the "all projects / conversations / project group" paged overlay.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct SidebarPage {
    /// `projects`, `conversations` or `sessions` (a project group).
    pub kind: String,
    #[serde(default)]
    pub group: Option<SidebarGroupRef>,
    #[serde(default)]
    pub query: String,
    #[serde(default)]
    pub pages: u64,
    #[serde(default)]
    pub rows: Vec<serde_json::Value>,
    #[serde(default)]
    pub matches: Option<u64>,
    #[serde(default)]
    pub total: Option<u64>,
    #[serde(default)]
    pub failed: bool,
    #[serde(default)]
    pub loading: bool,
    #[serde(default)]
    pub refresh_queued: bool,
    #[serde(default)]
    pub scrolled: bool,
    #[serde(default)]
    pub generation: u64,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SidebarRequest {
    pub more: bool,
    pub pages: u64,
    pub generation: u64,
    /// Query string without the leading `?`.
    pub params: String,
}

impl SidebarPage {
    pub fn new(kind: &str, group: Option<SidebarGroupRef>, query: &str) -> Self {
        Self {
            kind: kind.to_string(),
            group,
            query: query.to_string(),
            ..Self::default()
        }
    }

    fn build_params(&self, more: bool) -> String {
        let mut parts = vec![
            format!("kind={}", crate::api::encode_component(&self.kind)),
            format!("q={}", crate::api::encode_component(&self.query)),
        ];
        if let Some(path) = self.group.as_ref().map(|g| g.path.as_str()).filter(|p| !p.is_empty()) {
            parts.push(format!("path={}", crate::api::encode_component(path)));
        }
        if more {
            parts.push(format!("offset={}", self.rows.len()));
        } else if self.pages > 0 {
            parts.push(format!("pages={}", self.pages));
        }
        parts.join("&")
    }

    /// Start a page request. A request already in flight is collapsed into one follow-up refresh.
    pub fn begin(&mut self, more: bool) -> Option<SidebarRequest> {
        if self.loading {
            self.refresh_queued = true;
            if more {
                self.scrolled = true;
            }
            return None;
        }
        self.loading = true;
        self.generation += 1;
        let pages = if more { self.pages + 1 } else { self.pages.max(1) };
        Some(SidebarRequest {
            more,
            pages,
            generation: self.generation,
            params: self.build_params(more),
        })
    }

    /// Apply a successful response. Returns `true` when the rendered rows changed.
    pub fn apply(&mut self, request: &SidebarRequest, data: &serde_json::Value) -> bool {
        let retry = self.failed;
        self.failed = false;
        let rows = data
            .get("rows")
            .and_then(serde_json::Value::as_array)
            .cloned()
            .unwrap_or_default();
        let total = data.get("total").and_then(serde_json::Value::as_u64);
        let matches = data.get("matches").and_then(serde_json::Value::as_u64);
        let unchanged = !request.more
            && !retry
            && self.total == total
            && self.matches == matches
            && self.rows == rows;
        self.pages = request.pages;
        if request.more {
            self.rows.extend(rows);
        } else {
            self.rows = rows;
        }
        self.matches = matches;
        self.total = total;
        self.loading = false;
        let _ = request.generation;
        self.refresh_queued = false;
        self.scrolled = false;
        !unchanged
    }

    pub fn fail(&mut self, request: &SidebarRequest) -> bool {
        if request.generation != self.generation {
            return false;
        }
        self.failed = true;
        self.loading = false;
        self.refresh_queued = false;
        self.scrolled = false;
        true
    }

    /// Consume queued follow-ups after a request settles: `(refresh, more)`.
    pub fn follow_up(&mut self) -> (bool, bool) {
        let refresh = self.refresh_queued;
        let more = self.scrolled;
        self.refresh_queued = false;
        self.scrolled = false;
        (refresh && !more, more)
    }

    pub fn title(&self) -> String {
        match self.kind.as_str() {
            "projects" => "All projects".into(),
            "conversations" => "Conversations".into(),
            _ => self.group.as_ref().map(|g| g.name.clone()).unwrap_or_default(),
        }
    }

    pub fn empty_text(&self) -> String {
        if self.failed {
            "Try again".into()
        } else if let Some(matches) = self.matches {
            if self.rows.is_empty() && matches == 0 {
                if self.query.is_empty() {
                    format!("No {} yet", self.kind)
                } else {
                    "No matches".into()
                }
            } else {
                String::new()
            }
        } else if self.rows.is_empty() {
            "Loading…".into()
        } else {
            String::new()
        }
    }
}

/// Period heading for a sidebar row (`sidebarPeriod`). `today` is local midnight in epoch seconds,
/// `asked` the row timestamp in epoch seconds.
pub fn sidebar_period(pinned: bool, asked: Option<u64>, today: u64) -> &'static str {
    if pinned {
        return "Pinned";
    }
    let Some(asked) = asked else { return "Earlier" };
    let day = asked.saturating_sub(asked % 86_400);
    let days = ((today as i64 - day as i64) as f64 / 86_400.0).round() as i64;
    if days <= 0 {
        "Today"
    } else if days == 1 {
        "Yesterday"
    } else if days <= 7 {
        "Previous 7 days"
    } else {
        "Earlier"
    }
}

/// Text for a sidebar page row group (`Recently active` for projects, else `sidebarPeriod`).
pub fn page_period(kind: &str, pinned: bool, asked: Option<u64>, today: u64) -> &'static str {
    if kind == "projects" {
        "Recently active"
    } else {
        sidebar_period(pinned, asked, today)
    }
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
