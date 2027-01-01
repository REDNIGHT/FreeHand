//! Workflow task-panel routing and ownership guards from `workflow.py::panel` and
//! `action("task-counts"|"task-panel")`. Conversations and filesystem access stay in callers.

use crate::workflow::FLOW_STALE;
use serde_json::Value;
use std::collections::BTreeSet;

pub const FLOW_OPEN_CONVERSATION: &str = "Open a conversation in this workflow first.";
pub const FLOW_MEMBER_REQUIRED: &str = "Choose a conversation in this project.";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FlowPanelAction {
    Discover,
    Draft,
    Files,
}

/// `workflow.py::panel`: only `discover` and `draft` have dedicated branches; every other
/// action (including unknown ones) goes through `task_panel.files`.
pub fn panel_action(action: Option<&str>) -> FlowPanelAction {
    match action {
        Some("discover") => FlowPanelAction::Discover,
        Some("draft") => FlowPanelAction::Draft,
        _ => FlowPanelAction::Files,
    }
}

/// One flow row as seen by the `discover` ownership recheck: `pin_time` is the tree timestamp
/// for a prep row and 0 for every other stage, matching `workflow.pin_time`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FlowPinCandidate {
    pub id: String,
    pub pin_time: i64,
    pub cwd: String,
}

/// `panel(..., action="discover")`: re-read the pins under the workflow lock and require the
/// request's manager to be the currently most recently pinned prep conversation, bound to the
/// flow worktree. Python's `max` keeps the first row on ties; managed rows with time 0 never pass.
pub fn discover_manager_guard(
    rows: &[FlowPinCandidate],
    manager_id: Option<&str>,
    flow_cwd: &str,
) -> Result<String, &'static str> {
    let mut best: Option<&FlowPinCandidate> = None;
    for row in rows {
        if best.is_none_or(|current| row.pin_time > current.pin_time) {
            best = Some(row);
        }
    }
    let Some(best) = best else {
        return Err(FLOW_STALE);
    };
    if best.pin_time == 0 || manager_id != Some(best.id.as_str()) || best.cwd != flow_cwd {
        return Err(FLOW_STALE);
    }
    Ok(best.id.clone())
}

/// `panel(..., action="draft")` target checks: before resolving the controller the requested
/// session must be in the flow order; under its lock it must be a workflow-stage conversation
/// whose cwd and saved parent match this flow. `c.check_input()` runs after this guard.
#[expect(clippy::too_many_arguments, reason = "mirrors workflow.panel draft request fields")]
pub fn draft_binding_guard(
    session: Option<&str>,
    flow_order: &[String],
    workflow_stage: Option<&str>,
    cwd: &str,
    flow_cwd: &str,
    tree_parent: Option<&str>,
    flow_id: &str,
) -> Result<(), &'static str> {
    let Some(session) = session.filter(|value| !value.is_empty()) else {
        return Err(FLOW_OPEN_CONVERSATION);
    };
    if !flow_order.iter().any(|id| id == session) {
        return Err(FLOW_OPEN_CONVERSATION);
    }
    let has_stage = workflow_stage.is_some_and(|stage| !stage.is_empty());
    if !has_stage || cwd != flow_cwd || tree_parent != Some(flow_id) {
        return Err(FLOW_OPEN_CONVERSATION);
    }
    Ok(())
}

/// Saved conversation metadata needed to choose the report folder for `binding`/`refresh`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FlowMemberInfo {
    pub tree_parent: Option<String>,
    pub flow_pinned_at: i64,
    pub path: String,
}

/// `panel`: `binding`/`refresh` preview the manager's task list only when the named manager is
/// still in the flow order, is a member of this project, and remains a pinned task of this flow.
pub fn panel_report_dir(
    action: &str,
    manager_id: Option<&str>,
    flow_order: &[String],
    flow_id: &str,
    member: Option<&FlowMemberInfo>,
) -> Result<Option<String>, &'static str> {
    if !matches!(action, "binding" | "refresh") {
        return Ok(None);
    }
    let Some(manager) = manager_id.filter(|id| !id.is_empty()) else {
        return Ok(None);
    };
    if !flow_order.iter().any(|id| id == manager) {
        return Ok(None);
    }
    let Some(info) = member else {
        return Err(FLOW_MEMBER_REQUIRED);
    };
    if info.tree_parent.as_deref() == Some(flow_id) && info.flow_pinned_at != 0 {
        Ok(Some(info.path.clone()))
    } else {
        Ok(None)
    }
}

/// `action="task-counts"`: `flows` must be a list; only binding IDs listed there are returned in
/// binding order. Non-string entries never match and `None` is not a list.
pub fn task_counts_selection<T: Clone>(
    value: Option<&Value>,
    bindings: &[(String, T)],
) -> Result<Vec<(String, T)>, &'static str> {
    let Some(Value::Array(items)) = value else {
        return Err(FLOW_STALE);
    };
    let selected: BTreeSet<&str> = items.iter().filter_map(Value::as_str).collect();
    Ok(bindings
        .iter()
        .filter(|(id, _)| selected.contains(id.as_str()))
        .cloned()
        .collect())
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PanelFailureKind {
    Workbench,
    Value,
    Io,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PanelFailure {
    pub message: String,
    pub status: u16,
}

/// `action="task-panel"`: `WorkbenchError` keeps its status; `ValueError`/`OSError` become 409
/// with the same message.
pub fn panel_failure(
    kind: PanelFailureKind,
    message: &str,
    workbench_status: u16,
) -> PanelFailure {
    let status = match kind {
        PanelFailureKind::Workbench => workbench_status,
        PanelFailureKind::Value | PanelFailureKind::Io => 409,
    };
    PanelFailure {
        message: message.to_string(),
        status,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn order(ids: &[&str]) -> Vec<String> {
        ids.iter().map(|id| id.to_string()).collect()
    }

    fn candidate(id: &str, pin_time: i64, cwd: &str) -> FlowPinCandidate {
        FlowPinCandidate {
            id: id.into(),
            pin_time,
            cwd: cwd.into(),
        }
    }

    #[test]
    fn panel_actions_and_discover_manager_recheck() {
        assert_eq!(panel_action(Some("discover")), FlowPanelAction::Discover);
        assert_eq!(panel_action(Some("draft")), FlowPanelAction::Draft);
        assert_eq!(panel_action(Some("binding")), FlowPanelAction::Files);
        assert_eq!(panel_action(None), FlowPanelAction::Files);
        let rows = vec![
            candidate("a", 10, "/work"),
            candidate("b", 20, "/work"),
            candidate("c", 20, "/work"),
        ];
        assert_eq!(discover_manager_guard(&rows, Some("b"), "/work"), Ok("b".into()));
        assert_eq!(discover_manager_guard(&rows, Some("c"), "/work"), Err(FLOW_STALE));
        assert_eq!(discover_manager_guard(&rows, Some("b"), "/other"), Err(FLOW_STALE));
        assert_eq!(discover_manager_guard(&rows, Some("a"), "/work"), Err(FLOW_STALE));
        assert_eq!(discover_manager_guard(&[], Some("a"), "/work"), Err(FLOW_STALE));
        let unpinned = vec![candidate("a", 0, "/work")];
        assert_eq!(discover_manager_guard(&unpinned, Some("a"), "/work"), Err(FLOW_STALE));
    }

    #[test]
    fn draft_binding_requires_order_stage_cwd_parent() {
        let ids = order(&["s1", "s2"]);
        assert_eq!(
            draft_binding_guard(
                Some("s2"),
                &ids,
                Some("prep"),
                "/work",
                "/work",
                Some("f1"),
                "f1"
            ),
            Ok(())
        );
        for args in [
            (None, Some("prep"), "/work", Some("f1")),
            (Some("s1"), None, "/work", Some("f1")),
            (Some("s1"), Some(""), "/work", Some("f1")),
            (Some("s1"), Some("prep"), "/other", Some("f1")),
            (Some("s1"), Some("prep"), "/work", Some("f2")),
            (Some("s1"), Some("prep"), "/work", None),
        ] {
            assert_eq!(
                draft_binding_guard(args.0, &ids, args.1, args.2, "/work", args.3, "f1"),
                Err(FLOW_OPEN_CONVERSATION)
            );
        }
        assert_eq!(
            draft_binding_guard(
                Some("outside"),
                &ids,
                Some("prep"),
                "/work",
                "/work",
                Some("f1"),
                "f1"
            ),
            Err(FLOW_OPEN_CONVERSATION)
        );
    }

    #[test]
    fn report_dir_requires_action_order_membership_and_pinned_parent() {
        let ids = order(&["m1"]);
        let pinned = FlowMemberInfo {
            tree_parent: Some("f1".into()),
            flow_pinned_at: 1,
            path: "/reports/m1".into(),
        };
        assert_eq!(
            panel_report_dir("binding", Some("m1"), &ids, "f1", Some(&pinned)),
            Ok(Some("/reports/m1".into()))
        );
        assert_eq!(
            panel_report_dir("refresh", Some("m1"), &ids, "f1", Some(&pinned)),
            Ok(Some("/reports/m1".into()))
        );
        assert_eq!(panel_report_dir("edit", Some("m1"), &ids, "f1", Some(&pinned)), Ok(None));
        assert_eq!(panel_report_dir("binding", None, &ids, "f1", Some(&pinned)), Ok(None));
        assert_eq!(panel_report_dir("binding", Some("x"), &ids, "f1", Some(&pinned)), Ok(None));
        let unpinned = FlowMemberInfo {
            flow_pinned_at: 0,
            ..pinned.clone()
        };
        assert_eq!(
            panel_report_dir("binding", Some("m1"), &ids, "f1", Some(&unpinned)),
            Ok(None)
        );
        let other_parent = FlowMemberInfo {
            tree_parent: Some("f2".into()),
            ..pinned.clone()
        };
        assert_eq!(
            panel_report_dir("binding", Some("m1"), &ids, "f1", Some(&other_parent)),
            Ok(None)
        );
        assert_eq!(
            panel_report_dir("binding", Some("m1"), &ids, "f1", None),
            Err(FLOW_MEMBER_REQUIRED)
        );
    }

    #[test]
    fn task_counts_filters_bindings_and_maps_errors() {
        let bindings = vec![("f1".to_string(), 1), ("f2".to_string(), 2), ("f3".to_string(), 3)];
        let selected = task_counts_selection(Some(&json!(["f3", 7, "missing", "f1"])), &bindings).unwrap();
        assert_eq!(selected, vec![("f1".to_string(), 1), ("f3".to_string(), 3)]);
        assert_eq!(task_counts_selection(None::<&Value>, &bindings), Err(FLOW_STALE));
        assert_eq!(task_counts_selection(Some(&json!("f1")), &bindings), Err(FLOW_STALE));
        assert_eq!(
            panel_failure(PanelFailureKind::Workbench, "stale", 403),
            PanelFailure {
                message: "stale".into(),
                status: 403,
            }
        );
        assert_eq!(
            panel_failure(PanelFailureKind::Value, "bad", 403),
            PanelFailure {
                message: "bad".into(),
                status: 409,
            }
        );
        assert_eq!(panel_failure(PanelFailureKind::Io, "disk", 500).status, 409);
    }
}
