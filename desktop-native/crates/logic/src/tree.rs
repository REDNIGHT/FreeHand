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
