//! Pure new-conversation checkout draft rules mirrored from `web/checkout-draft.js`: field defaults,
//! directory preview branch suggestion, and typed/pasted field behavior.

use serde_json::{Map, Value, json};

use crate::checkout::{
    BookmarkStatus, DraftTree, full_name, hg_bookmark_plan, matching_trees, pasted_branch_parts, split_name,
    suggested_branch, tree_name,
};
use crate::merge::{MergeRef, duplicate_hg_bookmarks, hg_target_label, hg_target_title};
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

/// `checkoutPlan` in `checkout-draft.js`: creation overrides the current plan, otherwise a manual
/// branch different from the selected tree switches to `branch`; Hg bookmark edits are applied last.
pub fn draft_checkout_plan(
    plan: &Value,
    tree: &DraftTree,
    creating: bool,
    directory: &str,
    branch: &str,
    from_parent: bool,
    manual_branch: bool,
    hg: bool,
    edits_bookmark: Option<&str>,
) -> Value {
    let chosen = if creating {
        json!({
            "action": "worktree",
            "directory": directory,
            "branch": branch,
            "fromParent": from_parent,
        })
    } else if manual_branch && branch != tree.branch {
        json!({"action": "branch", "branch": branch})
    } else {
        plan.clone()
    };
    if hg {
        hg_bookmark_plan(&chosen, &tree.bookmark, &tree.node, tree.refs.as_ref(), edits_bookmark)
    } else {
        chosen
    }
}

/// Local validation result before `freehandNewSession` may fetch a live picker or ask for trust.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct NewSessionStart {
    pub directory: String,
    pub typed: bool,
    pub creating: bool,
}

/// `freehandNewSession` checks up to the optional live `checkout-picker` request. Page existence,
/// current-page staleness, startup/init errors and missing snapshot data stay with the caller.
pub fn begin_new_session(
    state: &DraftFormState,
    invalid_tree: bool,
    tree_is_root: bool,
    from_parent: bool,
    child_directory: Option<&str>,
    first_send: bool,
) -> Result<NewSessionStart, String> {
    if invalid_tree {
        return Err("Select a worktree again.".into());
    }
    if state.fields.directory.trim().is_empty() {
        return Err("Name the worktree.".into());
    }
    let directory = full_name(&state.fields.prefix, &state.fields.directory);
    let typed = state.edits.directory.is_some();
    if !first_send
        && (typed || !tree_is_root || state.edits.bookmark.is_some() || state.edits.branch.is_some())
    {
        return Err("Send a first message to use this checkout.".into());
    }
    let creating = from_parent && child_directory == Some(directory.as_str());
    Ok(NewSessionStart { directory, typed, creating })
}

/// Result of checking a typed worktree name against the live `checkout-picker` worktrees.
#[derive(Debug, Clone, PartialEq)]
pub struct TypedDirectoryResolution {
    pub creating: bool,
    pub tree: DraftTree,
}

/// Resolve a typed worktree directory against live picker rows: duplicates ask the user to pick,
/// no match creates from `source_tree`, and a unique match replaces the selection unless the
/// current tree already carries that display name.
pub fn resolve_typed_directory(
    directory: &str,
    rows: &[DraftTree],
    worktree_base: &str,
    current_tree: &DraftTree,
    source_tree: &DraftTree,
) -> Result<TypedDirectoryResolution, String> {
    let matches = matching_trees(rows, worktree_base, directory);
    if matches.len() > 1 {
        return Err("Select a worktree from the list.".into());
    }
    if matches.is_empty() {
        return Ok(TypedDirectoryResolution {
            creating: true,
            tree: source_tree.clone(),
        });
    }
    let tree = if directory != tree_name(&current_tree.path, worktree_base) {
        matches[0].clone()
    } else {
        current_tree.clone()
    };
    Ok(TypedDirectoryResolution { creating: false, tree })
}

/// Inputs needed to finish `freehandNewSession` after trust confirmation and Hg reference loading.
#[derive(Debug, Clone)]
pub struct NewSessionReady<'a> {
    pub state: &'a DraftFormState,
    pub tree: &'a DraftTree,
    pub creating: bool,
    pub from_parent: bool,
    pub child_source: Option<&'a DraftTree>,
    pub hg: bool,
    pub vcs: &'a str,
    pub cwd: &'a str,
    /// `p.target`: `None` is the explicit `null` "no match" state.
    pub target: Option<&'a str>,
    /// Ordered `(key, ref)` pairs from the Hg target map.
    pub hg_targets: &'a [(String, Value)],
}

#[derive(Debug, Clone, PartialEq)]
pub struct FinishedNewSession {
    pub tree: DraftTree,
    pub submitted_target: String,
    /// Payload fragment merged into `POST /api/sessions` (`{"worktree": ...}`).
    pub extra: Value,
}

/// Finish `freehandNewSession` once trust and Hg reference checks have passed: swap a child
/// creation back to its source tree, validate the branch name, build the checkout plan, and
/// spread it into the `worktree` payload for `POST /api/sessions`.
pub fn finish_new_session(ready: NewSessionReady<'_>) -> Result<FinishedNewSession, String> {
    let state = ready.state;
    if (ready.creating || state.manual_branch) && state.fields.branch.trim().is_empty() {
        return Err("Name the branch.".into());
    }
    let tree = if ready.creating && ready.from_parent {
        ready
            .child_source
            .cloned()
            .ok_or_else(|| "Parent worktree is not available.".to_string())?
    } else {
        ready.tree.clone()
    };
    let directory = full_name(&state.fields.prefix, &state.fields.directory);
    let branch = full_name(&state.fields.prefix, &state.fields.branch);
    let base_plan = json!({"action": state.plan_action});
    let plan = draft_checkout_plan(
        &base_plan,
        &tree,
        ready.creating,
        &directory,
        &branch,
        ready.from_parent,
        state.manual_branch,
        ready.hg,
        state.edits.bookmark.as_deref(),
    );
    let key = match (ready.target, ready.hg) {
        (None, false) => state.fields.target.trim().to_string(),
        (None, true) => return Err("Choose an existing mainline.".into()),
        (Some(key), _) => key.to_string(),
    };
    let target = if ready.hg {
        ready
            .hg_targets
            .iter()
            .find(|(candidate, _)| candidate == &key)
            .map(|(_, value)| value.clone())
            .filter(|value| !value.is_null() && value.as_str() != Some(""))
            .unwrap_or_else(|| Value::String(String::new()))
    } else {
        Value::String(key.clone())
    };
    let mut worktree = match plan {
        Value::Object(map) => map,
        _ => Map::new(),
    };
    worktree.insert("vcs".into(), json!(ready.vcs));
    worktree.insert("cwd".into(), json!(ready.cwd));
    worktree.insert("path".into(), json!(tree.path));
    worktree.insert("identity".into(), json!(tree.identity));
    worktree.insert("expected".into(), json!(tree.branch));
    worktree.insert("bookmark".into(), json!(tree.bookmark));
    worktree.insert("target".into(), target);
    Ok(FinishedNewSession {
        tree,
        submitted_target: key,
        extra: json!({"worktree": Value::Object(worktree)}),
    })
}

/// One rendered row of the checkout draft branch chooser (`branches` in `checkout-draft.js`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BranchChoice {
    pub name: String,
    pub label: String,
    pub title: String,
    pub current: bool,
}

/// Pure part of `branches`: unique branch names in `[current tree branch, names, bound worktree
/// branches]` order, bound to the last worktree carrying that branch, filtered by lower-cased query.
pub fn branch_choices(
    tree: &DraftTree,
    names: &[String],
    worktrees: &[DraftTree],
    worktree_base: &str,
    query: &str,
) -> Vec<BranchChoice> {
    let mut bound: Vec<(String, &DraftTree)> = Vec::new();
    for worktree in worktrees {
        if let Some(slot) = bound.iter_mut().find(|(branch, _)| branch == &worktree.branch) {
            slot.1 = worktree;
        } else {
            bound.push((worktree.branch.clone(), worktree));
        }
    }
    let mut ordered: Vec<String> = Vec::new();
    let candidates = std::iter::once(tree.branch.as_str())
        .chain(names.iter().map(String::as_str))
        .chain(bound.iter().map(|(branch, _)| branch.as_str()));
    for name in candidates {
        if !ordered.iter().any(|existing| existing == name) {
            ordered.push(name.to_string());
        }
    }
    ordered
        .into_iter()
        .filter_map(|name| {
            if name.is_empty() || !name.to_lowercase().contains(query) {
                return None;
            }
            let current = name == tree.branch;
            let owner = if current {
                Some(tree)
            } else {
                bound.iter().find(|(branch, _)| branch == &name).map(|(_, worktree)| *worktree)
            };
            let label = if current {
                "Current worktree".to_string()
            } else if let Some(worktree) = owner {
                tree_name(&worktree.path, worktree_base)
            } else {
                "Not checked out".to_string()
            };
            let title = match owner {
                Some(worktree) if !worktree.path.is_empty() => worktree.path.clone(),
                _ => name.clone(),
            };
            Some(BranchChoice { name, label, title, current })
        })
        .collect()
}

/// Row kind in the checkout draft mainline chooser (`targets` in `checkout-draft.js`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TargetRowKind {
    Heading,
    Option,
    NoMainline,
    Loading,
}

/// One row of `targets`: Hg branch/bookmark groups keep map insertion order and only emit a group
/// heading when at least one row in that group matches; Git options keep `names` order.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TargetRow {
    pub kind: TargetRowKind,
    pub id: String,
    pub label: String,
    pub title: String,
    pub folder: Option<String>,
    pub pressed: bool,
}

/// Pure row model for `targets(p, list, query)`. `query` is expected to be already trimmed and
/// lower-cased, as `drawPanel` prepares it. `target` is `p.target`: `None` is explicit `null`.
pub fn target_choices(
    hg: bool,
    names: &[String],
    hg_targets: &[(String, MergeRef)],
    main_path: &str,
    worktree_base: &str,
    target: Option<&str>,
    query: &str,
    loading_marks: bool,
) -> Vec<TargetRow> {
    let pressed = |id: &str| target == Some(id);
    let mut rows = Vec::new();
    if hg {
        if query.is_empty() {
            rows.push(TargetRow {
                kind: TargetRowKind::NoMainline,
                id: String::new(),
                label: "No mainline".into(),
                title: "No mainline".into(),
                folder: None,
                pressed: pressed(""),
            });
        }
        let refs: Vec<MergeRef> = hg_targets.iter().map(|(_, reference)| reference.clone()).collect();
        let duplicates = duplicate_hg_bookmarks(&refs);
        for marks in [false, true] {
            let mut heading = true;
            for (id, reference) in hg_targets {
                if (!reference.bookmark.is_empty()) != marks {
                    continue;
                }
                let name = if reference.bookmark.is_empty() {
                    reference.branch.as_str()
                } else {
                    reference.bookmark.as_str()
                };
                if !name.to_lowercase().contains(query) {
                    continue;
                }
                if heading {
                    let text = if marks { "Bookmarks" } else { "Branches" };
                    rows.push(TargetRow {
                        kind: TargetRowKind::Heading,
                        id: String::new(),
                        label: text.into(),
                        title: String::new(),
                        folder: None,
                        pressed: false,
                    });
                    heading = false;
                }
                let label = hg_target_label(reference, main_path, worktree_base, &duplicates, |text, _| {
                    text.to_string()
                });
                let title = if marks {
                    hg_target_title(reference)
                } else {
                    name.to_string()
                };
                rows.push(TargetRow {
                    kind: TargetRowKind::Option,
                    id: id.clone(),
                    label: label.name,
                    title,
                    folder: label.folder,
                    pressed: pressed(id),
                });
            }
        }
        if loading_marks {
            rows.push(TargetRow {
                kind: TargetRowKind::Loading,
                id: String::new(),
                label: "Loading…".into(),
                title: String::new(),
                folder: None,
                pressed: false,
            });
        }
        return rows;
    }
    for name in names {
        if name.to_lowercase().contains(query) {
            rows.push(TargetRow {
                kind: TargetRowKind::Option,
                id: name.clone(),
                label: name.clone(),
                title: name.clone(),
                folder: None,
                pressed: pressed(name),
            });
        }
    }
    if query.is_empty() {
        rows.push(TargetRow {
            kind: TargetRowKind::NoMainline,
            id: String::new(),
            label: "No mainline".into(),
            title: "No mainline".into(),
            folder: None,
            pressed: pressed(""),
        });
    }
    rows
}

/// Row kind in the Hg bookmark chooser (`bookmarks` in `hg-draft.js`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BookmarkRowKind {
    Existing,
    New,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BookmarkRow {
    pub kind: BookmarkRowKind,
    pub name: String,
    pub label: String,
    pub caption: Option<String>,
    pub pressed: bool,
}

/// Pure row model for `hg-draft.js::bookmarks`: filter available bookmarks, append "No bookmark"
/// for an empty query, and show a "New bookmark" hint only when no rows matched and the status is
/// `"new"`.
pub fn bookmark_choices(status: &BookmarkStatus, query: &str) -> Vec<BookmarkRow> {
    let trimmed = status.value.trim();
    let mut rows: Vec<BookmarkRow> = status
        .available
        .iter()
        .filter(|name| name.to_lowercase().contains(query))
        .map(|name| BookmarkRow {
            kind: BookmarkRowKind::Existing,
            name: name.clone(),
            label: if name.is_empty() { "No bookmark".into() } else { name.clone() },
            caption: None,
            pressed: trimmed == name,
        })
        .collect();
    if query.is_empty() {
        rows.push(BookmarkRow {
            kind: BookmarkRowKind::Existing,
            name: String::new(),
            label: "No bookmark".into(),
            caption: None,
            pressed: trimmed.is_empty(),
        });
    }
    if rows.is_empty() && status.state == "new" {
        rows.push(BookmarkRow {
            kind: BookmarkRowKind::New,
            name: trimmed.to_string(),
            label: trimmed.to_string(),
            caption: Some("New bookmark".into()),
            pressed: false,
        });
    }
    rows
}

/// Visibility and preprocessing decided by `drawPanel`: the active field's trimmed lower-cased
/// value drives the chooser filter, and the worktree list is shown only when no field is active
/// or the directory field is active.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PanelState {
    pub query: String,
    pub show_trees: bool,
    pub heading: Option<String>,
}

pub fn panel_state(active: Option<DraftFieldKey>, fields: &DraftFields) -> PanelState {
    let value = match active {
        Some(DraftFieldKey::Target) => Some(&fields.target),
        Some(DraftFieldKey::Bookmark) => Some(&fields.bookmark),
        Some(DraftFieldKey::Branch) => Some(&fields.branch),
        Some(DraftFieldKey::Prefix) => Some(&fields.prefix),
        Some(DraftFieldKey::Directory) => Some(&fields.directory),
        None => None,
    };
    let query = value.map(|text| text.trim().to_lowercase()).unwrap_or_default();
    let show_trees = matches!(active, None | Some(DraftFieldKey::Directory));
    let heading = if show_trees {
        None
    } else {
        let label = match active {
            Some(DraftFieldKey::Target) => "Mainline",
            Some(DraftFieldKey::Bookmark) => "Bookmark",
            Some(DraftFieldKey::Branch) => "Branch",
            Some(DraftFieldKey::Prefix) => "Prefix",
            Some(DraftFieldKey::Directory) | None => "",
        };
        Some(label.to_string())
    };
    PanelState { query, show_trees, heading }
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

    #[test]
    fn draft_checkout_plan_applies_worktree_branch_and_hg_bookmark_rules() {
        let mut tree = tree("/w/.worktrees/feat/a", "feat/a", Some("id-a"));
        tree.bookmark = "bm".into();
        tree.node = "n0".into();
        tree.refs = Some(json!({"bookmarks": [{"bookmark": "live", "node": "n2"}]}));
        let use_plan = json!({"action": "use"});

        let created = draft_checkout_plan(
            &use_plan, &tree, true, "feat-x", "feat/x", true, true, false, Some("ignored"),
        );
        assert_eq!(
            created,
            json!({
                "action": "worktree",
                "directory": "feat-x",
                "branch": "feat/x",
                "fromParent": true,
            })
        );
        let branch = draft_checkout_plan(&use_plan, &tree, false, "a", "feat/b", false, true, false, None);
        assert_eq!(branch, json!({"action": "branch", "branch": "feat/b"}));
        let same = draft_checkout_plan(&use_plan, &tree, false, "a", "feat/a", false, true, false, None);
        assert_eq!(same, use_plan);

        let hg_created = draft_checkout_plan(
            &use_plan, &tree, true, "dir", "feat/x", false, false, true, Some(" fresh "),
        );
        assert_eq!(hg_created["action"], "worktree");
        assert_eq!(hg_created["newBookmark"], "fresh");
        let hg_activate = draft_checkout_plan(
            &use_plan, &tree, false, "a", "feat/a", false, false, true, Some("live"),
        );
        assert_eq!(
            hg_activate,
            json!({
                "action": "activate",
                "activateBookmark": "live",
                "bookmarkNode": "n2",
                "node": "n0",
            })
        );
        let hg_off = draft_checkout_plan(
            &use_plan, &tree, false, "a", "feat/a", false, false, true, Some(""),
        );
        assert_eq!(hg_off, json!({"action": "deactivate", "node": "n0"}));
    }

    #[test]
    fn new_session_start_and_typed_directory_resolution_match_draft_rules() {
        let rows = vec![
            tree("/w", "main", Some("id-root")),
            tree("/w/.worktrees/a", "feat/a", Some("id-a")),
            tree("/other/a", "dup", Some("id-dup")),
        ];
        let current = tree("/w/.worktrees/old", "fix/old", Some("id-old"));
        let source = tree("/w/proj", "fix/old", Some("id-src"));
        let mut state = DraftFormState::default();
        state.fields.directory = "a".into();

        assert_eq!(
            begin_new_session(&state, true, false, false, None, true).unwrap_err(),
            "Select a worktree again."
        );
        state.fields.directory = "  ".into();
        assert_eq!(
            begin_new_session(&state, false, false, false, None, true).unwrap_err(),
            "Name the worktree."
        );
        state.fields.directory = "a".into();
        assert_eq!(
            begin_new_session(&state, false, false, false, None, false).unwrap_err(),
            "Send a first message to use this checkout."
        );
        state.edits.directory = Some("a".into());
        assert_eq!(
            begin_new_session(&state, false, true, false, None, false).unwrap_err(),
            "Send a first message to use this checkout."
        );
        state.edits.directory = None;
        state.edits.bookmark = Some(String::new());
        assert_eq!(
            begin_new_session(&state, false, true, false, None, false).unwrap_err(),
            "Send a first message to use this checkout."
        );
        state.edits.bookmark = None;
        state.edits.branch = Some("topic".into());
        assert_eq!(
            begin_new_session(&state, false, true, false, None, false).unwrap_err(),
            "Send a first message to use this checkout."
        );
        state.edits.branch = None;
        let root_start = begin_new_session(&state, false, true, false, None, false).unwrap();
        assert!(!root_start.typed);
        state.edits.directory = Some("a".into());
        let start = begin_new_session(&state, false, false, false, None, true).unwrap();
        assert_eq!(start.directory, "a");
        assert!(start.typed);
        assert!(!start.creating);
        let child_start = begin_new_session(&state, false, false, true, Some("a"), true).unwrap();
        assert!(child_start.creating);
        let other_start = begin_new_session(&state, false, false, true, Some("b"), true).unwrap();
        assert!(!other_start.creating);

        let resolved = resolve_typed_directory("a", &rows[..2], "/w/.worktrees", &current, &source).unwrap();
        assert!(!resolved.creating);
        assert_eq!(resolved.tree.identity.as_deref(), Some("id-a"));
        let current_a = tree("/elsewhere/a", "x", Some("id-current"));
        let kept = resolve_typed_directory("a", &rows[..2], "/w/.worktrees", &current_a, &source).unwrap();
        assert_eq!(kept.tree.identity.as_deref(), Some("id-current"));
        assert_eq!(
            resolve_typed_directory("a", &rows, "/w/.worktrees", &current, &source).unwrap_err(),
            "Select a worktree from the list."
        );
        let fresh = resolve_typed_directory("fresh", &rows[..2], "/w/.worktrees", &current, &source).unwrap();
        assert!(fresh.creating);
        assert_eq!(fresh.tree.path, "/w/proj");
    }

    #[test]
    fn finish_new_session_builds_git_and_hg_payloads() {
        let mut source = tree("/w/proj", "fix/old", Some("id-src"));
        source.bookmark = "src-mark".into();
        let mut state = DraftFormState::default();
        state.fields.directory = "proj-01".into();
        state.fields.branch = "old-01".into();
        state.fields.target = "  develop  ".into();
        let other = tree("/w/.worktrees/other", "other", Some("id-other"));
        let finished = finish_new_session(NewSessionReady {
            state: &state,
            tree: &other,
            creating: true,
            from_parent: true,
            child_source: Some(&source),
            hg: false,
            vcs: "git",
            cwd: "/w",
            target: None,
            hg_targets: &[],
        })
        .unwrap();
        assert_eq!(finished.tree.path, "/w/proj");
        assert_eq!(finished.submitted_target, "develop");
        let worktree = &finished.extra["worktree"];
        assert_eq!(worktree["action"], "worktree");
        assert_eq!(worktree["directory"], "proj-01");
        assert_eq!(worktree["branch"], "old-01");
        assert_eq!(worktree["fromParent"], true);
        assert_eq!(worktree["vcs"], "git");
        assert_eq!(worktree["cwd"], "/w");
        assert_eq!(worktree["path"], "/w/proj");
        assert_eq!(worktree["identity"], "id-src");
        assert_eq!(worktree["expected"], "fix/old");
        assert_eq!(worktree["bookmark"], "src-mark");
        assert_eq!(worktree["target"], "develop");

        state.manual_branch = true;
        state.fields.prefix = "feat".into();
        state.fields.directory = "a".into();
        state.fields.branch = "topic".into();
        let current = tree("/w/.worktrees/feat/a", "feat/a", Some("id-a"));
        let manual = finish_new_session(NewSessionReady {
            state: &state,
            tree: &current,
            creating: false,
            from_parent: false,
            child_source: None,
            hg: false,
            vcs: "git",
            cwd: "/w",
            target: Some("main"),
            hg_targets: &[],
        })
        .unwrap();
        assert_eq!(manual.extra["worktree"]["action"], "branch");
        assert_eq!(manual.extra["worktree"]["branch"], "feat/topic");
        assert_eq!(manual.extra["worktree"]["path"], current.path.as_str());
        assert_eq!(manual.extra["worktree"]["target"], "main");
        assert_eq!(manual.submitted_target, "main");

        let mut hg_tree = tree("/w/.worktrees/hg", "feat/hg", Some("id-hg"));
        hg_tree.bookmark = "bm".into();
        hg_tree.node = "n0".into();
        hg_tree.refs = Some(json!({"bookmarks": [{"bookmark": "bm", "node": "n0"}]}));
        let mut hg_state = DraftFormState::default();
        hg_state.fields.directory = "dir".into();
        hg_state.fields.branch = "new-branch".into();
        hg_state.edits.bookmark = Some("fresh".into());
        let target_ref = json!({"kind": "branch", "name": "main"});
        let hg_targets = vec![("key-1".to_string(), target_ref.clone())];
        let hg_finished = finish_new_session(NewSessionReady {
            state: &hg_state,
            tree: &hg_tree,
            creating: true,
            from_parent: false,
            child_source: None,
            hg: true,
            vcs: "hg",
            cwd: "/w",
            target: Some("key-1"),
            hg_targets: &hg_targets,
        })
        .unwrap();
        let hg_worktree = &hg_finished.extra["worktree"];
        assert_eq!(hg_worktree["action"], "worktree");
        assert_eq!(hg_worktree["newBookmark"], "fresh");
        assert_eq!(hg_worktree["vcs"], "hg");
        assert_eq!(hg_worktree["path"], "/w/.worktrees/hg");
        assert_eq!(hg_worktree["bookmark"], "bm");
        assert_eq!(hg_worktree["target"], target_ref);
        assert_eq!(hg_finished.submitted_target, "key-1");

        hg_state.edits.bookmark = None;
        let missing_ref = finish_new_session(NewSessionReady {
            state: &hg_state,
            tree: &hg_tree,
            creating: true,
            from_parent: false,
            child_source: None,
            hg: true,
            vcs: "hg",
            cwd: "/w",
            target: Some("missing"),
            hg_targets: &hg_targets,
        })
        .unwrap();
        assert_eq!(missing_ref.extra["worktree"]["target"], "");
        assert_eq!(
            finish_new_session(NewSessionReady {
                state: &hg_state,
                tree: &hg_tree,
                creating: true,
                from_parent: false,
                child_source: None,
                hg: true,
                vcs: "hg",
                cwd: "/w",
                target: None,
                hg_targets: &hg_targets,
            })
            .unwrap_err(),
            "Choose an existing mainline."
        );
        hg_state.fields.branch = "  ".into();
        assert_eq!(
            finish_new_session(NewSessionReady {
                state: &hg_state,
                tree: &hg_tree,
                creating: true,
                from_parent: false,
                child_source: None,
                hg: true,
                vcs: "hg",
                cwd: "/w",
                target: Some("key-1"),
                hg_targets: &hg_targets,
            })
            .unwrap_err(),
            "Name the branch."
        );
    }

    #[test]
    fn branch_choices_mark_current_filter_and_use_last_bound_tree() {
        let current = tree("/w/.worktrees/feat/a", "feat/a", Some("id-a"));
        let rows = vec![
            tree("/w", "main", Some("id-main")),
            tree("/w/.worktrees/main-copy", "main", Some("id-main2")),
            tree("/w/.worktrees/other", "other", Some("id-other")),
        ];
        let names = vec![
            "feat/a".to_string(),
            "main".to_string(),
            "Feature/x".to_string(),
            "".to_string(),
        ];
        let all = branch_choices(&current, &names, &rows, "/w/.worktrees", "");
        assert_eq!(
            all.iter().map(|choice| choice.name.as_str()).collect::<Vec<_>>(),
            vec!["feat/a", "main", "Feature/x", "other"]
        );
        assert!(all[0].current);
        assert_eq!(all[0].label, "Current worktree");
        assert_eq!(all[0].title, "/w/.worktrees/feat/a");
        assert_eq!(all[1].label, "main-copy");
        assert_eq!(all[1].title, "/w/.worktrees/main-copy");
        assert_eq!(all[2].label, "Not checked out");
        assert_eq!(all[2].title, "Feature/x");
        assert_eq!(all[3].label, "other");
        let filtered = branch_choices(&current, &names, &rows, "/w/.worktrees", "feat");
        assert_eq!(
            filtered.iter().map(|choice| choice.name.as_str()).collect::<Vec<_>>(),
            vec!["feat/a", "Feature/x"]
        );
    }

    #[test]
    fn target_choices_group_hg_branches_bookmarks_and_filter_git_names() {
        let hg_targets = vec![
            (
                "id-default".to_string(),
                MergeRef {
                    path: "/w".into(),
                    branch: "default".into(),
                    ..Default::default()
                },
            ),
            (
                "id-mark-a".to_string(),
                MergeRef {
                    path: "/w/.wt/a".into(),
                    branch: "feat".into(),
                    bookmark: "mark".into(),
                    node: "n1".into(),
                },
            ),
            (
                "id-mark-b".to_string(),
                MergeRef {
                    path: "/w/.wt/b".into(),
                    branch: "feat".into(),
                    bookmark: "mark".into(),
                    node: "n2".into(),
                },
            ),
            (
                "id-other".to_string(),
                MergeRef {
                    path: "/w".into(),
                    branch: "other".into(),
                    bookmark: "other-mark".into(),
                    node: "n0".into(),
                },
            ),
        ];
        let all = target_choices(true, &[], &hg_targets, "/w", "/w/.wt", Some("id-mark-b"), "", false);
        let shape: Vec<(TargetRowKind, &str, &str)> =
            all.iter().map(|row| (row.kind, row.id.as_str(), row.label.as_str())).collect();
        assert_eq!(
            shape,
            vec![
                (TargetRowKind::NoMainline, "", "No mainline"),
                (TargetRowKind::Heading, "", "Branches"),
                (TargetRowKind::Option, "id-default", "default"),
                (TargetRowKind::Heading, "", "Bookmarks"),
                (TargetRowKind::Option, "id-mark-a", "mark"),
                (TargetRowKind::Option, "id-mark-b", "mark"),
                (TargetRowKind::Option, "id-other", "other-mark"),
            ]
        );
        assert!(all[0].pressed == false);
        assert!(all[5].pressed);
        assert_eq!(all[4].folder.as_deref(), Some("a"));
        assert_eq!(all[5].folder.as_deref(), Some("b"));
        assert_eq!(all[6].folder, None);
        assert_eq!(all[4].title, "Bookmark: mark\nBranch: feat\nWorktree: /w/.wt/a");
        assert_eq!(all[2].title, "default");

        let filtered = target_choices(true, &[], &hg_targets, "/w", "/w/.wt", None, "ma", true);
        assert_eq!(
            filtered
                .iter()
                .map(|row| (row.kind, row.label.as_str()))
                .collect::<Vec<_>>(),
            vec![
                (TargetRowKind::Heading, "Bookmarks"),
                (TargetRowKind::Option, "mark"),
                (TargetRowKind::Option, "mark"),
                (TargetRowKind::Option, "other-mark"),
                (TargetRowKind::Loading, "Loading…"),
            ]
        );
        assert!(filtered[1..4].iter().all(|row| !row.pressed));
        let only_branch = target_choices(true, &[], &hg_targets, "/w", "/w/.wt", Some(""), "def", false);
        assert_eq!(only_branch.len(), 2);
        assert_eq!(only_branch[0].kind, TargetRowKind::Heading);
        assert_eq!(only_branch[0].label, "Branches");
        assert_eq!(only_branch[1].label, "default");
        assert!(only_branch[1].pressed == false);

        let names = vec!["main".to_string(), "Feature/x".to_string(), "Feat".to_string()];
        let git = target_choices(false, &names, &[], "", "", Some("Feature/x"), "fe", false);
        assert_eq!(
            git.iter().map(|row| row.label.as_str()).collect::<Vec<_>>(),
            vec!["Feature/x", "Feat"]
        );
        assert!(git[0].pressed);
        assert!(!git[1].pressed);
        assert_eq!(git[0].id, "Feature/x");
        let git_all = target_choices(false, &names, &[], "", "", Some(""), "", false);
        assert_eq!(git_all.len(), 4);
        assert_eq!(git_all[3].kind, TargetRowKind::NoMainline);
        assert_eq!(git_all[3].label, "No mainline");
        assert!(git_all[3].pressed);
        let git_null = target_choices(false, &names, &[], "", "", None, "", false);
        assert!(!git_null[3].pressed);
    }

    #[test]
    fn bookmark_choices_filter_append_empty_and_hint_new_name() {
        let status = BookmarkStatus {
            value: "mark".into(),
            available: vec!["alpha".into(), "Beta".into()],
            state: "new",
            reason: String::new(),
        };
        let all = bookmark_choices(&status, "");
        assert_eq!(
            all.iter().map(|row| row.label.as_str()).collect::<Vec<_>>(),
            vec!["alpha", "Beta", "No bookmark"]
        );
        assert!(all.iter().all(|row| row.kind == BookmarkRowKind::Existing));
        assert!(all.iter().all(|row| !row.pressed));
        let filtered = bookmark_choices(&status, "be");
        assert_eq!(filtered.len(), 1);
        assert_eq!(filtered[0].name, "Beta");
        let empty = bookmark_choices(&status, "zzz");
        assert_eq!(empty.len(), 1);
        assert_eq!(empty[0].kind, BookmarkRowKind::New);
        assert_eq!(empty[0].name, "mark");
        assert_eq!(empty[0].caption.as_deref(), Some("New bookmark"));
        assert!(!empty[0].pressed);

        let blank = BookmarkStatus {
            value: "  ".into(),
            available: vec!["alpha".into()],
            state: "new",
            reason: String::new(),
        };
        let no_mark = bookmark_choices(&blank, "");
        assert_eq!(no_mark.len(), 2);
        assert_eq!(no_mark[1].label, "No bookmark");
        assert!(no_mark[1].pressed);
        let blank_new = bookmark_choices(&blank, "alpha");
        assert_eq!(blank_new.len(), 1);
        assert_eq!(blank_new[0].kind, BookmarkRowKind::Existing);
        assert_eq!(blank_new[0].name, "alpha");
    }

    #[test]
    fn panel_state_preprocesses_active_field_query_and_visibility() {
        let fields = DraftFields {
            prefix: " Feat ".into(),
            directory: " Dir ".into(),
            branch: " Feature/X ".into(),
            bookmark: " Bm ".into(),
            target: " Main ".into(),
        };
        let none = panel_state(None, &fields);
        assert_eq!(none.query, "");
        assert!(none.show_trees);
        assert_eq!(none.heading, None);
        let directory = panel_state(Some(DraftFieldKey::Directory), &fields);
        assert_eq!(directory.query, "dir");
        assert!(directory.show_trees);
        assert_eq!(directory.heading, None);
        let prefix = panel_state(Some(DraftFieldKey::Prefix), &fields);
        assert_eq!(prefix.query, "feat");
        assert!(!prefix.show_trees);
        assert_eq!(prefix.heading.as_deref(), Some("Prefix"));
        let branch = panel_state(Some(DraftFieldKey::Branch), &fields);
        assert_eq!(branch.query, "feature/x");
        assert_eq!(branch.heading.as_deref(), Some("Branch"));
        let bookmark = panel_state(Some(DraftFieldKey::Bookmark), &fields);
        assert_eq!(bookmark.query, "bm");
        assert_eq!(bookmark.heading.as_deref(), Some("Bookmark"));
        let target = panel_state(Some(DraftFieldKey::Target), &fields);
        assert_eq!(target.query, "main");
        assert_eq!(target.heading.as_deref(), Some("Mainline"));
    }
}
