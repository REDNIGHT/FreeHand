//! Pure new-conversation checkout draft rules mirrored from `web/checkout-draft.js`: field defaults,
//! directory preview branch suggestion, and typed/pasted field behavior.

use crate::checkout::{DraftTree, full_name, pasted_branch_parts, split_name, suggested_branch, tree_name};
use crate::util::short;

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

/// Editable checkout-draft field key (`edit` in `checkout-draft.js`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DraftFieldKey {
    Target,
    Bookmark,
    Branch,
    Prefix,
    Directory,
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct DraftFields {
    pub prefix: String,
    pub directory: String,
    pub branch: String,
    pub bookmark: String,
    pub target: String,
}

impl DraftFields {
    fn set(&mut self, key: DraftFieldKey, raw: &str) {
        match key {
            DraftFieldKey::Target => self.target = raw.to_string(),
            DraftFieldKey::Bookmark => self.bookmark = raw.to_string(),
            DraftFieldKey::Branch => self.branch = raw.to_string(),
            DraftFieldKey::Prefix => self.prefix = raw.to_string(),
            DraftFieldKey::Directory => self.directory = raw.to_string(),
        }
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct DraftEdits {
    pub directory: Option<String>,
    pub prefix: Option<String>,
    pub branch: Option<String>,
    pub bookmark: Option<String>,
    pub target: Option<String>,
}

/// Mutable draft form state touched by `edit`: fields, override edits, manual-branch latch,
/// selected tree row index, invalid-tree flag and current plan action.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DraftFormState {
    pub fields: DraftFields,
    pub edits: DraftEdits,
    pub manual_branch: bool,
    pub tree: Option<usize>,
    pub invalid_tree: bool,
    pub plan_action: String,
}

impl Default for DraftFormState {
    fn default() -> Self {
        Self {
            fields: DraftFields::default(),
            edits: DraftEdits::default(),
            manual_branch: false,
            tree: None,
            invalid_tree: false,
            plan_action: "use".into(),
        }
    }
}

/// Apply one `edit(p, key, inserted)` input event. `raw` is the newly typed field value;
/// `inserted` is the pasted text when the whole value arrived in one insertion.
pub fn edit_field(
    state: &mut DraftFormState,
    key: DraftFieldKey,
    raw: &str,
    inserted: Option<&str>,
    rows: &[DraftTree],
    worktree_base: &str,
    source: &DraftTree,
) {
    state.fields.set(key, raw);
    if key == DraftFieldKey::Target {
        state.edits.target = Some(raw.to_string());
        return;
    }
    state.plan_action = "use".into();
    if key == DraftFieldKey::Bookmark {
        state.edits.bookmark = Some(raw.to_string());
        return;
    }
    match key {
        DraftFieldKey::Branch => {
            state.manual_branch = true;
            state.edits.branch = Some(raw.to_string());
            let Some(parts) = pasted_branch_parts(raw, inserted) else { return };
            state.fields.prefix = parts.prefix;
            state.edits.branch = Some(parts.leaf);
        }
        DraftFieldKey::Prefix => {
            state.edits.branch = Some(split_name(&state.fields.branch).leaf);
        }
        DraftFieldKey::Directory => {}
        DraftFieldKey::Target | DraftFieldKey::Bookmark => unreachable!(),
    }
    let preview = preview_directory(
        rows,
        worktree_base,
        &state.fields.directory,
        &state.fields.prefix,
        key == DraftFieldKey::Directory,
        state.manual_branch,
        source,
    );
    state.edits.directory = Some(preview.directory_edit);
    state.edits.prefix = Some(preview.prefix_edit);
    if let Some(index) = preview.selected {
        state.tree = Some(index);
        state.invalid_tree = false;
    }
    match preview.branch_edit {
        BranchEdit::Keep => {}
        BranchEdit::Clear => state.edits.branch = None,
        BranchEdit::Set(value) => state.edits.branch = Some(value),
    }
}

/// One rendered row of the checkout draft worktree chooser (`drawTrees` in `checkout-draft.js`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TreeChoice {
    pub index: usize,
    pub path: String,
    pub chosen: bool,
    pub disabled: bool,
}

/// Pure part of `drawTrees`: prefix-group priority sort (stable), query substring filter against
/// path / short path / branch / bookmark, disable rule, and chosen-row marking.
/// `query` is expected to be already trimmed and lower-cased, as `drawPanel` prepares it.
pub fn tree_choices(
    rows: &[DraftTree],
    worktree_base: &str,
    tree: &DraftTree,
    fields_prefix: &str,
    fields_directory: &str,
    query: &str,
    home: Option<&str>,
) -> Vec<TreeChoice> {
    let group = fields_prefix.trim();
    let mut order: Vec<usize> = (0..rows.len()).collect();
    if !group.is_empty() {
        let prefix = format!("{group}/");
        let priority = |index: usize| tree_name(&rows[index].path, worktree_base).starts_with(&prefix);
        order.sort_by_key(|&index| !priority(index));
    }
    let selected = full_name(fields_prefix, fields_directory) == tree_name(&tree.path, worktree_base);
    order
        .into_iter()
        .filter_map(|index| {
            let row = &rows[index];
            let haystack = [
                row.path.clone(),
                short(Some(row.path.as_str()), home),
                row.branch.clone(),
                row.bookmark.clone(),
            ]
            .join(" ")
            .to_lowercase();
            if !haystack.contains(query) {
                return None;
            }
            let chosen = selected && row.path == tree.path && row.identity == tree.identity;
            Some(TreeChoice {
                index,
                path: row.path.clone(),
                chosen,
                disabled: row.disabled(),
            })
        })
        .collect()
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
    #[test]
    fn tree_choices_prioritize_group_filter_and_disable_like_draw_trees() {
        let rows = vec![
            DraftTree {
                path: "/w/.worktrees/feat/a".into(),
                branch: "feat/a".into(),
                identity: Some("a".into()),
                ..Default::default()
            },
            DraftTree {
                path: "/w/.worktrees/other".into(),
                branch: "feat/other".into(),
                bookmark: "mark".into(),
                identity: Some("o".into()),
                ..Default::default()
            },
            DraftTree {
                path: "/w/.worktrees/feat/pending".into(),
                branch: "pending".into(),
                identity: Some("p".into()),
                unregistered: true,
                needs_trust: true,
                ..Default::default()
            },
            DraftTree {
                path: "/w/.worktrees/feat/off".into(),
                branch: "off".into(),
                identity: Some("".into()),
                ..Default::default()
            },
        ];
        let current = rows[0].clone();
        let all = tree_choices(&rows, "/w/.worktrees", &current, "feat", "a", "", None);
        assert_eq!(all.iter().map(|c| c.path.as_str()).collect::<Vec<_>>(), vec![
            "/w/.worktrees/feat/a",
            "/w/.worktrees/feat/pending",
            "/w/.worktrees/feat/off",
            "/w/.worktrees/other",
        ]);
        assert!(all[0].chosen);
        assert!(all[1].disabled == false);
        assert!(all[2].disabled);
        assert!(all[3].disabled == false);
        assert!(!all[3].chosen);

        let matched = tree_choices(&rows, "/w/.worktrees", &current, "feat", "a", "mark", None);
        assert_eq!(matched.len(), 1);
        assert_eq!(matched[0].path, "/w/.worktrees/other");
        let home = tree_choices(&rows, "/w/.worktrees", &current, "", "", "~/.worktrees/other", Some("/w"));
        assert_eq!(home.len(), 1);
        assert_eq!(home[0].index, 1);
        let none_selected = tree_choices(&rows, "/w/.worktrees", &current, "feat", "missing", "", None);
        assert!(none_selected.iter().all(|c| !c.chosen));
    }

    #[test]
    fn edit_field_updates_edits_preview_selection_and_plan() {
        let rows = vec![
            tree("/w", "main", Some("id-root")),
            tree("/w/.worktrees/feat/a", "feat/a", Some("id-a")),
        ];
        let source = tree("/w/proj", "feat/old", Some("id-src"));
        let mut state = DraftFormState::default();
        state.fields.directory = "proj".into();
        state.tree = Some(0);
        state.invalid_tree = true;
        state.plan_action = "worktree".into();

        edit_field(&mut state, DraftFieldKey::Directory, "proj-fix", None, &rows, "/w/.worktrees", &source);
        assert_eq!(state.plan_action, "use");
        assert_eq!(state.edits.directory.as_deref(), Some("proj-fix"));
        assert_eq!(state.edits.branch.as_deref(), Some("old-fix"));
        assert_eq!(state.tree, Some(0));
        assert!(state.invalid_tree);

        state.fields.directory = "a".into();
        state.fields.branch = "feat/topic".into();
        edit_field(&mut state, DraftFieldKey::Prefix, "feat", None, &rows, "/w/.worktrees", &source);
        assert_eq!(state.fields.prefix, "feat");
        assert_eq!(state.edits.branch, None);
        assert_eq!(state.edits.prefix.as_deref(), Some("feat"));
        assert_eq!(state.tree, Some(1));
        assert!(!state.invalid_tree);

        state.fields.directory = "a".into();
        edit_field(
            &mut state,
            DraftFieldKey::Branch,
            "feat/whole",
            Some("feat/whole"),
            &rows,
            "/w/.worktrees",
            &source,
        );
        assert!(state.manual_branch);
        assert_eq!(state.fields.prefix, "feat");
        assert_eq!(state.edits.branch.as_deref(), Some("whole"));
        assert_eq!(state.tree, Some(1));

        let previous_tree = state.tree;
        state.plan_action = "worktree".into();
        edit_field(&mut state, DraftFieldKey::Target, "main", None, &rows, "/w/.worktrees", &source);
        assert_eq!(state.edits.target.as_deref(), Some("main"));
        assert_eq!(state.plan_action, "worktree");
        assert_eq!(state.tree, previous_tree);

        edit_field(&mut state, DraftFieldKey::Bookmark, "bm", None, &rows, "/w/.worktrees", &source);
        assert_eq!(state.edits.bookmark.as_deref(), Some("bm"));
        assert_eq!(state.plan_action, "use");
    }

}
