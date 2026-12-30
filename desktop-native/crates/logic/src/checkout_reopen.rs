//! Pure refresh decision mirrored from `web/reopen-checkout.js` `sync`: after reopening or while
//! changing sessions, decide which folder-bound views must reload without switching branches.

/// Checkout identity captured before opening another session (`beforeOpen` state).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CheckoutLocation {
    pub id: String,
    pub cwd: String,
    pub project: String,
}

/// `opening` passed to `sync`: the cleared/previous state plus the tab that was active.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ReopenOpening {
    pub state: Option<CheckoutLocation>,
    pub tab: Option<String>,
}

/// Action needed by `sync`. `CwdChanged` means the same session switched folders, so folder-bound
/// panels must reopen/refresh; `panel` is filtered to the reopenable git/files/changes tabs.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ReopenSyncPlan {
    CwdChanged {
        panel: Option<String>,
        tab: Option<String>,
        close_drawer: bool,
    },
    ScheduleRefresh,
    OpenWorktrees,
}

/// `sync(previous, state, opening)` from `reopen-checkout.js`.
pub fn reopen_sync_plan(
    previous: Option<&CheckoutLocation>,
    state: Option<&CheckoutLocation>,
    opening: Option<&ReopenOpening>,
    drawer: Option<&str>,
    selected_workbench_tab: Option<&str>,
    git_tab: Option<&str>,
) -> Option<ReopenSyncPlan> {
    let from = match opening {
        Some(open) => open.state.as_ref(),
        None => previous,
    }?;
    let state = state?;
    let same = from.id == state.id;
    if same && !from.cwd.is_empty() && from.cwd != state.cwd {
        let raw_panel = if drawer == Some("workbench") {
            selected_workbench_tab
        } else {
            drawer
        };
        let panel = raw_panel
            .filter(|name| matches!(*name, "git" | "files" | "changes"))
            .map(str::to_string);
        let tab = opening
            .and_then(|open| open.tab.as_deref())
            .or(git_tab)
            .map(str::to_string);
        let close_drawer = drawer.is_some_and(|name| !name.is_empty());
        return Some(ReopenSyncPlan::CwdChanged { panel, tab, close_drawer });
    }
    let open = opening?;
    if same {
        return Some(ReopenSyncPlan::ScheduleRefresh);
    }
    if open.tab.as_deref() == Some("Worktrees")
        && !from.project.is_empty()
        && from.project == state.project
    {
        return Some(ReopenSyncPlan::OpenWorktrees);
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    fn location(id: &str, cwd: &str, project: &str) -> CheckoutLocation {
        CheckoutLocation {
            id: id.into(),
            cwd: cwd.into(),
            project: project.into(),
        }
    }

    #[test]
    fn folder_switch_reopens_bound_panel_with_tab() {
        let previous = location("s1", "/w", "p");
        let state = location("s1", "/w/sub", "p");
        let opening = ReopenOpening {
            state: Some(previous.clone()),
            tab: Some("Worktrees".into()),
        };
        let plan = reopen_sync_plan(
            Some(&previous),
            Some(&state),
            Some(&opening),
            Some("workbench"),
            Some("changes"),
            Some("git"),
        );
        assert_eq!(
            plan,
            Some(ReopenSyncPlan::CwdChanged {
                panel: Some("changes".into()),
                tab: Some("Worktrees".into()),
                close_drawer: true,
            })
        );
        let no_drawer = reopen_sync_plan(
            Some(&previous),
            Some(&state),
            None,
            None,
            Some("ignored"),
            Some("status"),
        );
        assert_eq!(
            no_drawer,
            Some(ReopenSyncPlan::CwdChanged {
                panel: None,
                tab: Some("status".into()),
                close_drawer: false,
            })
        );
        let filtered = reopen_sync_plan(
            Some(&previous),
            Some(&state),
            None,
            Some("terminal"),
            None,
            None,
        );
        assert_eq!(
            filtered,
            Some(ReopenSyncPlan::CwdChanged { panel: None, tab: None, close_drawer: true })
        );
    }

    #[test]
    fn reopening_rules_pick_refresh_or_worktrees_without_switching_branch() {
        let previous = location("s1", "/w", "p");
        let same = location("s1", "/w", "p");
        let opening = ReopenOpening { state: Some(previous.clone()), tab: Some("Worktrees".into()) };
        assert_eq!(
            reopen_sync_plan(Some(&previous), Some(&same), Some(&opening), Some("git"), None, Some("git")),
            Some(ReopenSyncPlan::ScheduleRefresh)
        );
        let other = location("s2", "/w", "p");
        assert_eq!(
            reopen_sync_plan(Some(&previous), Some(&other), Some(&opening), Some("git"), None, None),
            Some(ReopenSyncPlan::OpenWorktrees)
        );
        let other_project = location("s2", "/w", "q");
        assert_eq!(
            reopen_sync_plan(Some(&previous), Some(&other_project), Some(&opening), None, None, None),
            None
        );
        let other_tab = ReopenOpening { state: Some(previous.clone()), tab: Some("git".into()) };
        assert_eq!(
            reopen_sync_plan(Some(&previous), Some(&other), Some(&other_tab), None, None, None),
            None
        );
        assert_eq!(reopen_sync_plan(Some(&previous), Some(&other), None, None, None, None), None);
        let empty_before = ReopenOpening { state: Some(location("s1", "", "p")), tab: Some("Worktrees".into()) };
        assert_eq!(
            reopen_sync_plan(Some(&previous), Some(&same), Some(&empty_before), Some("workbench"), Some("git"), None),
            Some(ReopenSyncPlan::ScheduleRefresh)
        );
        let empty_project = ReopenOpening { state: Some(location("s1", "/w", "")), tab: Some("Worktrees".into()) };
        assert_eq!(
            reopen_sync_plan(Some(&previous), Some(&location("s2", "/w", "")), Some(&empty_project), None, None, None),
            None
        );
        let missing_state = ReopenOpening { state: None, tab: None };
        assert_eq!(reopen_sync_plan(Some(&previous), Some(&same), Some(&missing_state), None, None, None), None);
    }
}
