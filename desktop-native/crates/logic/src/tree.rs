//! Conversation tree view-model: parent links come from the backend (`/api/state?tree=1`),
//! folding and pending-merge markers are local interface state.

use crate::model::SessionRow;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::{BTreeMap, BTreeSet};

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct TreeState {
    /// Folded keys: `project:<path>` or `session:<id>`.
    #[serde(default)]
    pub folded: BTreeSet<String>,
    #[serde(default)]
    pub pending_merge: BTreeMap<String, Value>,
}

impl TreeState {
    pub fn project_key(path: Option<&str>) -> String {
        format!("project:{}", path.unwrap_or(""))
    }

    pub fn session_key(id: &str) -> String {
        format!("session:{id}")
    }

    pub fn is_folded(&self, key: &str) -> bool {
        self.folded.contains(key)
    }

    pub fn fold(&mut self, key: impl Into<String>) {
        self.folded.insert(key.into());
    }

    pub fn unfold(&mut self, key: &str) {
        self.folded.remove(key);
    }

    pub fn toggle(&mut self, key: &str) {
        if !self.folded.remove(key) {
            self.folded.insert(key.to_string());
        }
    }

    pub fn mark_pending_merge(&mut self, id: impl Into<String>, info: Value) {
        self.pending_merge.insert(id.into(), info);
    }

    pub fn clear_pending_merge(&mut self, id: &str) {
        self.pending_merge.remove(id);
    }

    /// Unfold every ancestor of `id` so a selected node can be seen.
    pub fn reveal(&mut self, id: &str, rows: &[SessionRow]) {
        let mut current = rows.iter().find(|row| row.id == id).cloned();
        let mut guard = 0;
        while let Some(row) = current {
            if let Some(parent) = row.parent.clone() {
                self.folded.remove(&Self::session_key(&parent));
                current = rows.iter().find(|r| r.id == parent).cloned();
            } else {
                break;
            }
            guard += 1;
            if guard > rows.len() {
                break;
            }
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct TreeNode {
    pub row: SessionRow,
    pub depth: usize,
    pub has_children: bool,
    pub visible: bool,
    pub folded: bool,
    pub pending_merge: bool,
}

/// Flatten one project's tree rows in backend order, computing depth and fold visibility.
pub fn flatten_group(rows: &[SessionRow], state: &TreeState) -> Vec<TreeNode> {
    let ids: BTreeSet<&str> = rows.iter().map(|row| row.id.as_str()).collect();
    let mut children: BTreeMap<&str, usize> = BTreeMap::new();
    for row in rows {
        if let Some(parent) = row.parent.as_deref() {
            if ids.contains(parent) {
                *children.entry(parent).or_default() += 1;
            }
        }
    }
    rows.iter()
        .map(|row| {
            let mut depth = 0;
            let mut hidden_by_fold = false;
            let mut ancestor = row.parent.as_deref();
            let mut guard = 0;
            while let Some(parent_id) = ancestor {
                if guard > rows.len() {
                    break;
                }
                depth += 1;
                guard += 1;
                if state.is_folded(&TreeState::session_key(parent_id)) {
                    hidden_by_fold = true;
                }
                ancestor = rows
                    .iter()
                    .find(|candidate| candidate.id == parent_id)
                    .and_then(|candidate| candidate.parent.as_deref());
            }
            let folded = state.is_folded(&TreeState::session_key(&row.id));
            TreeNode {
                row: row.clone(),
                depth,
                has_children: children.get(row.id.as_str()).copied().unwrap_or(0) > 0,
                visible: !hidden_by_fold,
                folded,
                pending_merge: state.pending_merge.contains_key(&row.id),
            }
        })
        .collect()
}

/// Rows of a project that are visible after folding, in tree order.
pub fn visible_rows(rows: &[SessionRow], state: &TreeState) -> Vec<TreeNode> {
    let folded_project = false; // project folding is handled by the sidebar list itself
    let _ = folded_project;
    flatten_group(rows, state)
        .into_iter()
        .filter(|node| node.visible)
        .collect()
}


// ---------------------------------------------------------------------------
// Tree actions, drag placement and revision handling (`web/conversation-tree.js`)
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Placement {
    Before,
    After,
    Inside,
    Root,
}

impl Placement {
    pub fn as_str(self) -> &'static str {
        match self {
            Placement::Before => "before",
            Placement::After => "after",
            Placement::Inside => "inside",
            Placement::Root => "root",
        }
    }
}

/// Inputs to the drop-target calculation. `ratio` is the pointer position within the target row
/// (0..1). `target_is_descendant` means the target lies inside the dragged session's subtree.
pub fn drop_placement(
    drag_session: bool,
    target_session: bool,
    ratio: f32,
    same_project: bool,
    target_is_descendant: bool,
    target_in_flow: bool,
) -> Option<Placement> {
    let placement = if drag_session {
        if !same_project || target_is_descendant {
            return None;
        }
        if !target_session {
            Placement::Root
        } else if ratio < 0.25 {
            Placement::Before
        } else if ratio > 0.75 {
            Placement::After
        } else {
            Placement::Inside
        }
    } else {
        if target_session || target_in_flow {
            return None;
        }
        if ratio < 0.5 {
            Placement::Before
        } else {
            Placement::After
        }
    };
    // A flow node's children are ordered by its stage, so nothing may be dropped into/after it.
    if target_in_flow && matches!(placement, Placement::Inside | Placement::Root) {
        return None;
    }
    Some(placement)
}

/// Whether a drafted session's move places the target parent into a flow (rejected).
pub fn move_blocked_by_flow(placement: Placement, target_in_flow: bool) -> bool {
    matches!(placement, Placement::Inside | Placement::Root) && target_in_flow
}

/// `POST /api/tree/move` body for a session.
pub fn move_session_payload(
    id: &str,
    target: &str,
    project: &str,
    placement: Placement,
    revision: Value,
) -> Value {
    serde_json::json!({
        "id": id,
        "target": target,
        "project": project,
        "placement": placement.as_str(),
        "revision": revision,
    })
}

/// `POST /api/tree/move` body for a project (`kind: "project"` uses paths for id/target).
pub fn move_project_payload(id: &str, target: &str, placement: Placement, revision: Value) -> Value {
    serde_json::json!({
        "kind": "project",
        "id": id,
        "target": target,
        "placement": placement.as_str(),
        "revision": revision,
    })
}

/// `POST /api/tree/node` body (`editEmpty`): always carries project, action and revision.
pub fn node_action_payload(project: &str, action: &str, fields: Value, revision: Value) -> Value {
    let mut body = match fields {
        Value::Object(map) => Value::Object(map),
        _ => serde_json::json!({}),
    };
    if let Some(map) = body.as_object_mut() {
        map.insert("project".into(), Value::String(project.to_string()));
        map.insert("action".into(), Value::String(action.to_string()));
        map.insert("revision".into(), revision);
    }
    body
}

pub fn create_node_payload(project: &str, parent: Option<&str>, revision: Value) -> Value {
    let fields = match parent {
        Some(parent) => serde_json::json!({"parent": parent}),
        None => serde_json::json!({}),
    };
    node_action_payload(project, "create", fields, revision)
}

pub fn rename_node_payload(project: &str, id: &str, title: &str, revision: Value) -> Value {
    node_action_payload(project, "rename", serde_json::json!({"id": id, "title": title}), revision)
}

pub fn delete_node_payload(project: &str, id: &str, revision: Value) -> Value {
    node_action_payload(project, "delete", serde_json::json!({"id": id}), revision)
}

/// Result of `POST /api/tree/node` create: the new id should be revealed (parent unfolded).
#[derive(Debug, Clone, PartialEq)]
pub struct NodeActionOutcome {
    pub created_id: Option<String>,
    pub deleted_id: Option<String>,
    pub unfold: Option<String>,
}

impl TreeState {
    /// Apply local effects of a successful node action.
    pub fn apply_node_action(
        &mut self,
        action: &str,
        fields: &Value,
        reply: &Value,
        project_key: &str,
    ) -> NodeActionOutcome {
        let mut outcome = NodeActionOutcome {
            created_id: None,
            deleted_id: None,
            unfold: None,
        };
        match action {
            "create" => {
                let id = reply
                    .get("created_id")
                    .and_then(Value::as_str)
                    .map(str::to_string);
                let unfold = fields
                    .get("parent")
                    .and_then(Value::as_str)
                    .map(str::to_string)
                    .unwrap_or_else(|| project_key.to_string());
                self.folded.remove(&unfold);
                outcome.created_id = id;
                outcome.unfold = Some(unfold);
            }
            "delete" => {
                if let Some(id) = fields.get("id").and_then(Value::as_str) {
                    self.folded.remove(&format!("session:{id}"));
                    outcome.deleted_id = Some(id.to_string());
                }
            }
            _ => {}
        }
        outcome
    }

    /// `expandProject(project)`: unfolding a project returns whether it was folded before.
    pub fn expand_project(&mut self, path: Option<&str>) -> bool {
        self.folded.remove(&Self::project_key(path))
    }

    /// A stale revision is a conflict the display layer should surface as "reload the tree".
    pub fn is_revision_conflict(reply: &Value) -> bool {
        reply.get("error").and_then(Value::as_str).map(|e| e.to_lowercase().contains("revision")).unwrap_or(false)
            || reply.get("conflict").and_then(Value::as_bool).unwrap_or(false)
    }
}

/// Delete-preview display model (`confirmDelete`): safe confirmation token, worktree info and
/// occupant list explaining why the worktree cannot be deleted.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct DeletePreview {
    #[serde(default)]
    pub path: Option<String>,
    #[serde(default)]
    pub vcs: String,
    #[serde(default)]
    pub branch: String,
    #[serde(default)]
    pub bookmark: String,
    #[serde(default)]
    pub confirmation: Option<String>,
    #[serde(default)]
    pub reason: Option<String>,
    #[serde(default)]
    pub occupants: Vec<DeleteOccupant>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct DeleteOccupant {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub status: String,
    #[serde(default)]
    pub archived: bool,
}

impl DeletePreview {
    pub fn parse(value: &Value) -> Self {
        serde_json::from_value(value.clone()).unwrap_or_else(|_| Self {
            path: None,
            vcs: String::new(),
            branch: String::new(),
            bookmark: String::new(),
            confirmation: None,
            reason: Some("Cannot safely verify the worktree and its conversations.".into()),
            occupants: Vec::new(),
        })
    }

    pub fn is_mercurial(&self) -> bool {
        self.vcs == "mercurial"
    }

    /// Label of the VCS branch/bookmark shown in the confirmation panel.
    pub fn ref_label(&self) -> (&'static str, String) {
        if self.is_mercurial() {
            if !self.bookmark.is_empty() && self.bookmark != "(none)" {
                ("Hg bookmark", self.bookmark.clone())
            } else {
                ("Hg branch", self.branch.clone())
            }
        } else {
            ("Git branch", self.branch.clone())
        }
    }

    /// Explanation lines shown when a confirmation token exists.
    pub fn notes(&self) -> Vec<&'static str> {
        if self.confirmation.is_none() {
            return Vec::new();
        }
        if self.is_mercurial() {
            vec!["The Share and its local bookmarks will move to the system Trash. Shared commits stay."]
        } else {
            vec![
                "Git-ignored files will be deleted with the worktree.",
                "The branch or bookmark stays. Restoring the conversation won't restore the worktree.",
            ]
        }
    }

    pub fn occupant_status_label(status: &str) -> &'static str {
        match status {
            "idle" => "Idle",
            "running" => "Running",
            _ => "Failed / interrupted",
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn node(id: &str, parent: Option<&str>) -> SessionRow {
        serde_json::from_value(json!({"id": id, "title": id, "parent": parent})).unwrap()
    }

    #[test]
    fn computes_depth_and_hides_folded_descendants() {
        let rows = vec![
            node("a", None),
            node("b", Some("a")),
            node("c", Some("b")),
            node("d", None),
        ];
        let mut state = TreeState::default();
        let flat = flatten_group(&rows, &state);
        assert_eq!(
            flat.iter().map(|n| n.depth).collect::<Vec<_>>(),
            vec![0, 1, 2, 0]
        );
        assert!(flat[0].has_children);
        assert!(flat[2].has_children == false);

        state.fold(TreeState::session_key("b"));
        let flat = flatten_group(&rows, &state);
        assert!(flat[1].visible);
        assert!(flat[1].folded);
        assert!(!flat[2].visible);
        assert!(flat[3].visible);
        assert_eq!(visible_rows(&rows, &state).len(), 3);
    }

    #[test]
    fn reveal_unfolds_ancestors_and_pending_merge_is_tracked() {
        let rows = vec![node("a", None), node("b", Some("a")), node("c", Some("b"))];
        let mut state = TreeState::default();
        state.fold(TreeState::session_key("a"));
        state.fold(TreeState::session_key("b"));
        state.reveal("c", &rows);
        assert!(!state.is_folded("session:a"));
        assert!(!state.is_folded("session:b"));

        state.mark_pending_merge("a", json!({"target": "main"}));
        assert!(flatten_group(&rows, &state)[0].pending_merge);
        state.clear_pending_merge("a");
        assert!(!flatten_group(&rows, &state)[0].pending_merge);
    }

    #[test]
    fn cycles_do_not_loop_forever() {
        let rows = vec![node("a", Some("b")), node("b", Some("a"))];
        let state = TreeState::default();
        let flat = flatten_group(&rows, &state);
        assert_eq!(flat.len(), 2);
    }
}
