//! Pure new-conversation checkout draft rules mirrored from `web/checkout-draft.js`: field defaults,
//! directory preview branch suggestion, and typed/pasted field behavior.

use crate::checkout::{DraftTree, full_name, split_name, suggested_branch, tree_name};

/// Default field values shown by `draw` before any user edit overrides them.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DraftDefaults {
    pub prefix: String,
    pub directory: String,
    pub branch: String,
    pub target: String,
}

/// `draw` defaults: split the selected tree's display name into prefix/leaf, shorten a branch that
/// already carries that prefix, and label the target from the resolved Hg ref (if any) or target key.
pub fn draft_defaults(
    tree_path: &str,
    tree_branch: &str,
    worktree_base: &str,
    target_bookmark: Option<&str>,
    target_branch: Option<&str>,
    target: Option<&str>,
) -> DraftDefaults {
    let parts = split_name(&tree_name(tree_path, worktree_base));
    let branch_prefix = format!("{}/", parts.prefix);
    let branch = if !parts.prefix.is_empty() && tree_branch.starts_with(&branch_prefix) {
        tree_branch[parts.prefix.len() + 1..].to_string()
    } else {
        tree_branch.to_string()
    };
    let target = [target_bookmark, target_branch, target]
        .into_iter()
        .flatten()
        .find(|value| !value.is_empty())
        .unwrap_or("")
        .to_string();
    DraftDefaults { prefix: parts.prefix, directory: parts.leaf, branch, target }
}

/// A field value is its edit when present (even an empty edit), otherwise the default (`??`).
pub fn draft_field_value(edit: Option<&str>, default: &str) -> String {
    edit.unwrap_or(default).to_string()
}

/// How `previewDirectory` changes `edits.branch`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum BranchEdit {
    Keep,
    Clear,
    Set(String),
}

/// Observable result of `previewDirectory`: raw edits saved for directory/prefix, the uniquely
/// matched tree row (if it has an identity), and the branch edit transition.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DirectoryPreview {
    pub directory_edit: String,
    pub prefix_edit: String,
    pub selected: Option<usize>,
    pub branch_edit: BranchEdit,
}

/// `previewDirectory` in `checkout-draft.js`. `source` is the branch/path donor: the child source
/// when `fromParent` is set, otherwise the draft's current source tree.
pub fn preview_directory(
    rows: &[DraftTree],
    worktree_base: &str,
    fields_directory: &str,
    fields_prefix: &str,
    editing_directory: bool,
    manual_branch: bool,
    source: &DraftTree,
) -> DirectoryPreview {
    let name = full_name(fields_prefix, fields_directory);
    let matches: Vec<usize> = rows
        .iter()
        .enumerate()
        .filter(|(_, tree)| tree_name(&tree.path, worktree_base) == name)
        .map(|(index, _)| index)
        .collect();
    let selected = if matches.len() == 1
        && rows[matches[0]].identity.as_deref().is_some_and(|identity| !identity.is_empty())
    {
        Some(matches[0])
    } else {
        None
    };
    let branch_edit = if manual_branch {
        BranchEdit::Keep
    } else if !matches.is_empty() {
        BranchEdit::Clear
    } else if editing_directory {
        let suggested = suggested_branch(&source.branch, &source.path, fields_directory, true).unwrap_or_default();
        BranchEdit::Set(suggested)
    } else {
        BranchEdit::Keep
    };
    DirectoryPreview {
        directory_edit: fields_directory.to_string(),
        prefix_edit: fields_prefix.to_string(),
        selected,
        branch_edit,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::checkout::DraftTree;

    fn tree(path: &str, branch: &str, identity: Option<&str>) -> DraftTree {
        DraftTree {
            path: path.into(),
            branch: branch.into(),
            identity: identity.map(str::to_string),
            ..Default::default()
        }
    }

    #[test]
    fn draft_defaults_split_prefix_and_prefer_ref_label() {
        let defaults = draft_defaults(
            "/w/.worktrees/feat/login",
            "feat/topic",
            "/w/.worktrees",
            Some(""),
            Some("feat/topic"),
            Some("fallback"),
        );
        assert_eq!(defaults.prefix, "feat");
        assert_eq!(defaults.directory, "login");
        assert_eq!(defaults.branch, "topic");
        assert_eq!(defaults.target, "feat/topic");
        let plain = draft_defaults("/w/.worktrees/solo", "other", "/w/.worktrees", None, None, None);
        assert_eq!(plain.prefix, "");
        assert_eq!(plain.directory, "solo");
        assert_eq!(plain.branch, "other");
        assert_eq!(plain.target, "");
        assert_eq!(draft_field_value(None, "default"), "default");
        assert_eq!(draft_field_value(Some(""), "default"), "");
        assert_eq!(draft_field_value(Some("typed"), "default"), "typed");
    }

    #[test]
    fn preview_directory_clears_conflicting_or_manual_branch_rules() {
        let rows = vec![
            tree("/w", "main", Some("id-root")),
            tree("/w/.worktrees/feat/a", "feat/a", Some("id-a")),
            tree("/w/.worktrees/dup", "dup", Some("id-1")),
            tree("/other/dup", "dup2", Some("id-2")),
        ];
        let source = tree("/w/proj", "feat/old", Some("id-src"));
        let matched = preview_directory(&rows, "/w/.worktrees", " a ", "feat", true, false, &source);
        assert_eq!(matched.selected, Some(1));
        assert_eq!(matched.branch_edit, BranchEdit::Clear);
        assert_eq!(matched.directory_edit, " a ");
        assert_eq!(matched.prefix_edit, "feat");

        let new_dir = preview_directory(&rows, "/w/.worktrees", "proj-fix", "", true, false, &source);
        assert_eq!(new_dir.selected, None);
        assert_eq!(new_dir.branch_edit, BranchEdit::Set("old-fix".into()));

        let manual = preview_directory(&rows, "/w/.worktrees", "proj-fix", "", true, true, &source);
        assert_eq!(manual.branch_edit, BranchEdit::Keep);
        let prefix_edit = preview_directory(&rows, "/w/.worktrees", "fresh", "", false, false, &source);
        assert_eq!(prefix_edit.branch_edit, BranchEdit::Keep);

        let ambiguous = preview_directory(&rows, "/w/.worktrees", "dup", "", true, false, &source);
        assert_eq!(ambiguous.selected, None);
        assert_eq!(ambiguous.branch_edit, BranchEdit::Clear);
        let mut anonymous = rows[1].clone();
        anonymous.path = "/w/.worktrees/feat/anon".into();
        anonymous.identity = None;
        let mut rows_with_anon = rows;
        rows_with_anon.push(anonymous);
        let no_identity = preview_directory(
            &rows_with_anon,
            "/w/.worktrees",
            "anon",
            "feat",
            true,
            false,
            &source,
        );
        assert_eq!(no_identity.selected, None);
    }
}
