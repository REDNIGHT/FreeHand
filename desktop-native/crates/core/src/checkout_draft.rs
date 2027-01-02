//! Pure new-conversation checkout draft rules mirrored from `web/checkout-draft.js`: field defaults,
//! directory preview branch suggestion, and typed/pasted field behavior.

use serde_json::{Map, Value, json};

use crate::checkout::{
    BookmarkStatus, DraftTree, branch_status, directory_status, full_name, hg_bookmark_plan, hg_bookmark_status,
    hg_key, matching_trees, merge_present, pasted_branch_parts, split_name, suggested_branch, tree_name,
    typed_target,
};
use crate::merge::{MergeRef, duplicate_hg_bookmarks, hg_target_label, hg_target_title};

/// Directory/worktree chooser glyph (`icon("worktree")`, formerly `folder`).
pub const DIRECTORY_ICON: &str = "worktree";

/// Staleness errors shared by checkout draft validation and workflow restore (`checkout_draft.py`).
pub const STALE: &str = "Checkout changed. Refresh and choose again. 工作位置已变化，请刷新后重选。";
pub const REPLACED: &str = "Worktree folder or metadata replaced. 工作树目录或元数据已被替换。";
pub const BRANCH_CHANGED: &str = "Source branch changed. Select the worktree again. 来源分支已切换，请重新选择工作树。";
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

/// Mutable draft form state touched by `edit`/`select`: fields, override edits, manual-branch
/// latch, selected/source tree row indexes, parent-derived state, active chooser field,
/// invalid-tree flag and current plan action.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DraftFormState {
    pub fields: DraftFields,
    pub edits: DraftEdits,
    pub manual_branch: bool,
    pub tree: Option<usize>,
    pub source: Option<usize>,
    pub from_parent: bool,
    pub active: Option<DraftFieldKey>,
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
            source: None,
            from_parent: false,
            active: None,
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
    state.active = Some(key);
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

/// `select(p, tree)` form-state reset when a worktree row is clicked: clear invalid/manual/parent
/// flags, drop directory/prefix/branch/bookmark edits (the target edit survives), point both
/// source and tree at the clicked row, return the plan to `use` and close the chooser. The
/// current-page guard, Hg reference load, redraw and scroll-into-view stay with the caller.
pub fn select_tree(state: &mut DraftFormState, tree_index: usize) {
    state.invalid_tree = false;
    state.manual_branch = false;
    state.from_parent = false;
    state.edits.directory = None;
    state.edits.prefix = None;
    state.edits.branch = None;
    state.edits.bookmark = None;
    state.source = Some(tree_index);
    state.tree = Some(tree_index);
    state.plan_action = "use".into();
    state.active = None;
}

/// Clicking a mainline option (`targets` -> `option.onclick`): clear any typed target edit and
/// select the option's exact key. The requested `draw(p, 'target')` and focus stay with the
/// caller.
pub fn choose_target(form: &mut DraftFormState, targets: &mut HgTargetsState, key: &str) {
    form.edits.target = None;
    targets.target = HgTargetChoice::Value(key.to_string());
}

/// Clicking a bookmark option (`bookmarks` -> `row.onclick`): assign the field value and apply
/// the resulting `input` event (`edit(p, 'bookmark', undefined)`) — the field becomes active,
/// the plan returns to `use`, and the raw value is stored as the bookmark edit. Focus and redraw
/// stay with the caller.
pub fn choose_bookmark(form: &mut DraftFormState, name: &str) {
    form.active = Some(DraftFieldKey::Bookmark);
    form.fields.bookmark = name.to_string();
    form.plan_action = "use".into();
    form.edits.bookmark = Some(name.to_string());
}

/// Draft initialization computed by `load(p)` once the worktree snapshot `data` is installed.
#[derive(Debug, Clone, PartialEq)]
pub struct DraftLoadState {
    pub hg: bool,
    pub names: Vec<String>,
    pub main_branch: Option<String>,
    pub edits: DraftEdits,
    pub from_parent: bool,
    /// `p.saved` handed to Hg `targets(p)` (`None` mirrors null/undefined).
    pub saved: Option<String>,
    /// Git `p.target` after load; `None` for Hg, whose target resolves through `targets(p)`.
    pub git_target: Option<String>,
    pub child_error: Option<String>,
}

/// `load(p)` selection rules after the snapshot arrives: collect Git head names and the main
/// worktree branch, seed parent-derived edits and `fromParent` from `data.child.source`, remap the
/// remembered target to an Hg branch key for a child, and choose the initial Git target
/// (`saved === '' || names.includes(saved) ? saved : names.includes(p.main) ? p.main : ''`).
pub fn initial_draft_load(data: &Value, recalled_saved: Option<&str>) -> DraftLoadState {
    let hg = data.get("vcs").and_then(Value::as_str) == Some("hg");
    let names: Vec<String> = data
        .get("heads")
        .and_then(Value::as_object)
        .map(|heads| heads.keys().cloned().collect())
        .unwrap_or_default();
    let main_branch = data
        .get("worktrees")
        .and_then(Value::as_array)
        .and_then(|rows| {
            rows.iter()
                .find(|row| row.get("main").and_then(Value::as_bool).unwrap_or(false))
        })
        .and_then(|row| row.get("branch").and_then(Value::as_str))
        .map(str::to_string);
    let child = data.get("child");
    let child_error = child
        .and_then(|value| value.get("error"))
        .and_then(Value::as_str)
        .filter(|message| !message.is_empty())
        .map(str::to_string);
    let child_source = child.and_then(|value| value.get("source")).filter(|source| source.is_object());
    let (edits, from_parent, saved) = if let Some(child) = child.filter(|_| child_source.is_some()) {
        let text = |key: &str| child.get(key).and_then(Value::as_str).unwrap_or("").to_string();
        let edits = DraftEdits {
            directory: Some(text("directory")),
            prefix: Some(String::new()),
            branch: Some(text("branch")),
            ..DraftEdits::default()
        };
        let saved = match child.get("target").and_then(Value::as_str) {
            Some(target) if hg && !target.is_empty() => Some(hg_key("branch", target, "")),
            Some(target) => Some(target.to_string()),
            None => None,
        };
        (edits, true, saved)
    } else {
        (DraftEdits::default(), false, recalled_saved.map(str::to_string))
    };
    if hg {
        return DraftLoadState {
            hg,
            names,
            main_branch,
            edits,
            from_parent,
            saved,
            git_target: None,
            child_error,
        };
    }
    let git_target = match saved.as_deref() {
        Some("") => String::new(),
        Some(value) if names.iter().any(|name| name == value) => value.to_string(),
        _ => main_branch
            .as_deref()
            .filter(|main| names.iter().any(|name| name == main))
            .unwrap_or("")
            .to_string(),
    };
    DraftLoadState {
        hg,
        names,
        main_branch,
        edits,
        from_parent,
        saved: None,
        git_target: Some(git_target),
        child_error,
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

/// Empty-list note appended by `drawPanel`/`drawTrees` when the chooser has no child rows.
pub const NO_MATCHES: &str = "No matches";

/// `drawPanel`: after filling the chooser, append `"No matches"` only when no row was added.
pub fn panel_no_matches(child_count: usize) -> Option<&'static str> {
    (child_count == 0).then_some(NO_MATCHES)
}

/// Visibility, preprocessing and chooser classes decided by `drawPanel`: the active field's
/// trimmed lower-cased value drives the chooser filter, the worktree list is shown only when no
/// field is active or the directory field is active, and the options element toggles hidden/class.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PanelState {
    pub query: String,
    pub show_trees: bool,
    pub options_hidden: bool,
    pub options_class: &'static str,
    pub heading: Option<String>,
}

/// Whether `drawPanel` enters the `targets` chooser, which invokes `mercurial.loadMainlines(p)`
/// on every render (including while filtering by a non-empty target query).
pub fn panel_requests_mainlines(active: Option<DraftFieldKey>, hg: bool) -> bool {
    hg && active == Some(DraftFieldKey::Target)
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
    let options_class = match (show_trees, active) {
        (true, _) => "draft-options",
        (false, Some(DraftFieldKey::Prefix)) => "draft-options draft-prefixes",
        (false, Some(DraftFieldKey::Branch)) => "draft-options draft-branches",
        (false, Some(DraftFieldKey::Bookmark)) => "draft-options draft-bookmarks",
        (false, Some(DraftFieldKey::Target)) => "draft-options draft-targets",
        (false, Some(DraftFieldKey::Directory) | None) => "draft-options",
    };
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
    PanelState { query, show_trees, options_hidden: show_trees, options_class, heading }
}

/// Field status badge (`status(field, result)` in `checkout-draft.js`): badge text is derived from
/// `state`, and `reason` doubles as the field title and aria-invalid trigger.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FieldStatus {
    pub state: &'static str,
    pub reason: String,
}

impl FieldStatus {
    fn clear() -> Self {
        Self { state: "", reason: String::new() }
    }

    fn from_pair(pair: (&'static str, &'static str)) -> Self {
        Self { state: pair.0, reason: pair.1.to_string() }
    }

    /// Badge text set by `status` in `checkout-draft.js`.
    pub fn badge(&self) -> &'static str {
        match self.state {
            "new" => "New",
            "conflict" => "Conflict",
            "invalid" => "Invalid",
            _ => "",
        }
    }

    /// `aria-invalid` is `!!reason`, so a status with a state but no reason stays valid.
    pub fn aria_invalid(&self) -> bool {
        !self.reason.is_empty()
    }

    /// Non-empty reasons override the field title set by `draw` and double as the badge title.
    pub fn title_override(&self) -> Option<&str> {
        (!self.reason.is_empty()).then_some(self.reason.as_str())
    }
}

/// Statuses computed by `showStatus` before the panel draws. `bookmark` is present only for Hg.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DraftStatuses {
    pub directory: FieldStatus,
    pub branch: FieldStatus,
    pub bookmark: Option<BookmarkStatus>,
    pub target: FieldStatus,
}

impl DraftStatuses {
    /// Uniform `status(field, result)` view for one key; `Prefix` and Git `Bookmark` have none.
    pub fn field_status(&self, key: DraftFieldKey) -> Option<FieldStatus> {
        match key {
            DraftFieldKey::Directory => Some(self.directory.clone()),
            DraftFieldKey::Branch => Some(self.branch.clone()),
            DraftFieldKey::Target => Some(self.target.clone()),
            DraftFieldKey::Bookmark => self.bookmark.as_ref().map(|status| FieldStatus {
                state: status.state,
                reason: status.reason.clone(),
            }),
            DraftFieldKey::Prefix => None,
        }
    }
}

/// `showStatus` in `checkout-draft.js`: check the worktree directory and branch fields, run Hg
/// bookmark status against the effective branch, and reject an explicit `null` target.
pub fn draft_statuses(
    tree: &DraftTree,
    rows: &[DraftTree],
    worktree_base: &str,
    fields: &DraftFields,
    edits: &DraftEdits,
    from_parent: bool,
    child_directory: Option<&str>,
    hg: bool,
    branch_names: Option<&[String]>,
    target: Option<&str>,
) -> DraftStatuses {
    let target = target.map_or(HgTargetChoice::Null, |key| HgTargetChoice::Value(key.to_string()));
    draft_statuses_for_target(
        tree,
        rows,
        worktree_base,
        fields,
        edits,
        from_parent,
        child_directory,
        hg,
        branch_names,
        &target,
    )
}

#[expect(clippy::too_many_arguments, reason = "mirrors showStatus inputs without DOM")]
fn draft_statuses_for_target(
    tree: &DraftTree,
    rows: &[DraftTree],
    worktree_base: &str,
    fields: &DraftFields,
    edits: &DraftEdits,
    from_parent: bool,
    child_directory: Option<&str>,
    hg: bool,
    branch_names: Option<&[String]>,
    target: &HgTargetChoice,
) -> DraftStatuses {
    let name = full_name(&fields.prefix, &fields.directory);
    let reference = full_name(&fields.prefix, &fields.branch);
    let matches = matching_trees(rows, worktree_base, &name).len();
    let using_branch = matches > 0 && (reference == tree.branch || edits.branch.is_none());
    let directory = FieldStatus::from_pair(directory_status(
        edits.directory.is_some(),
        &name,
        matches,
        from_parent,
        child_directory,
    ));
    let branch = if using_branch {
        FieldStatus::clear()
    } else {
        let worktree_branches: Vec<String> = rows.iter().map(|row| row.branch.clone()).collect();
        let hg_bookmarks: Vec<String> = if hg {
            tree.refs
                .as_ref()
                .and_then(|refs| refs.get("bookmarks"))
                .and_then(Value::as_array)
                .map(|marks| {
                    marks
                        .iter()
                        .filter_map(|mark| mark.get("bookmark").and_then(Value::as_str))
                        .map(str::to_string)
                        .collect()
                })
                .unwrap_or_default()
        } else {
            Vec::new()
        };
        FieldStatus::from_pair(branch_status(
            &reference,
            branch_names.unwrap_or(&[]),
            &worktree_branches,
            hg,
            matches == 0,
            &hg_bookmarks,
        ))
    };
    let bookmark = if hg {
        let branch = if using_branch { tree.branch.as_str() } else { reference.as_str() };
        Some(hg_bookmark_status(
            matches == 0,
            branch,
            &tree.branch,
            &tree.bookmark,
            tree.refs.as_ref(),
            edits.bookmark.as_deref(),
            branch_names,
        ))
    } else {
        None
    };
    let target = if matches!(target, HgTargetChoice::Null) {
        FieldStatus { state: "invalid", reason: "Choose an existing mainline.".into() }
    } else {
        FieldStatus::clear()
    };
    DraftStatuses { directory, branch, bookmark, target }
}

/// Icon shown before the target field in `draw`: Hg bookmarks get the bookmark icon, other Hg
/// refs a branch icon, and Git or unresolved targets keep the merge icon.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TargetIcon {
    Bookmark,
    Branch,
    Merge,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DraftFieldView {
    pub value: String,
    pub title: String,
}

/// Field values, titles, target icon and hint computed by `draw` in `checkout-draft.js`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DraftDisplay {
    pub prefix: DraftFieldView,
    pub directory: DraftFieldView,
    pub branch: DraftFieldView,
    pub bookmark: Option<DraftFieldView>,
    pub target: DraftFieldView,
    pub target_icon: TargetIcon,
    pub hint: String,
}

impl DraftDisplay {
    /// Apply `showStatus`'s `status(field, result)` title overrides after `draw` built the field
    /// views: a non-empty reason replaces the field's value-based title, while clear statuses
    /// leave the existing titles untouched.
    pub fn apply_statuses(&mut self, statuses: &DraftStatuses) {
        fn apply(view: &mut DraftFieldView, status: Option<FieldStatus>) {
            if let Some(title) = status.as_ref().and_then(FieldStatus::title_override) {
                view.title = title.to_string();
            }
        }
        apply(&mut self.directory, statuses.field_status(DraftFieldKey::Directory));
        apply(&mut self.branch, statuses.field_status(DraftFieldKey::Branch));
        apply(&mut self.target, statuses.field_status(DraftFieldKey::Target));
        if let Some(view) = self.bookmark.as_mut() {
            apply(view, statuses.field_status(DraftFieldKey::Bookmark));
        }
    }
}

/// `draw` recomputes `p.target` via `typedTarget` whenever the target field carries an edit:
/// returns `Some(Some(key))` for a resolved/empty target, `Some(None)` for an unmatched explicit
/// `null`, and `None` when there is no target edit so the current target stays untouched.
pub fn recompute_typed_target(
    edits_target: Option<&str>,
    names: &[String],
    hg: bool,
    hg_targets: &HgTargetMap,
) -> Option<Option<String>> {
    edits_target.map(|raw| typed_target(raw.trim(), names, hg, &hg_targets.typed_labels()))
}

/// `draw` field loop and hint text. `target` is the effective `p.target` (`None` is explicit
/// `null`), `hg_target` is the resolved `p.hgTargets.get(target)`, and `bookmark_status` is the
/// `showBookmark` result for Hg (whose resolved value wins over the raw bookmark edit).
pub fn draft_display(
    tree: &DraftTree,
    worktree_base: &str,
    edits: &DraftEdits,
    hg: bool,
    target: Option<&str>,
    hg_target: Option<&MergeRef>,
    bookmark_status: Option<&BookmarkStatus>,
) -> DraftDisplay {
    let defaults = draft_defaults(
        &tree.path,
        &tree.branch,
        worktree_base,
        hg_target.map(|reference| reference.bookmark.as_str()),
        hg_target.map(|reference| reference.branch.as_str()),
        target,
    );
    let value_of = |edit: Option<&String>, default: &str| draft_field_value(edit.map(String::as_str), default);
    let prefix_value = value_of(edits.prefix.as_ref(), &defaults.prefix);
    let directory_value = value_of(edits.directory.as_ref(), &defaults.directory);
    let branch_value = value_of(edits.branch.as_ref(), &defaults.branch);
    let target_value = value_of(edits.target.as_ref(), &defaults.target);
    let directory_title = if directory_value == defaults.directory {
        tree.path.clone()
    } else {
        directory_value.clone()
    };
    let mut target_title = target_value.clone();
    if hg {
        if let Some(reference) = hg_target {
            if !reference.bookmark.is_empty() {
                target_title = hg_target_title(reference);
            }
        }
    }
    let target_icon = if hg {
        match hg_target {
            Some(reference) if !reference.bookmark.is_empty() => TargetIcon::Bookmark,
            Some(_) => TargetIcon::Branch,
            None => TargetIcon::Merge,
        }
    } else {
        TargetIcon::Merge
    };
    let bookmark = bookmark_status.map(|status| {
        let trimmed = status.value.trim();
        DraftFieldView {
            value: status.value.clone(),
            title: if trimmed.is_empty() { "No bookmark".into() } else { trimmed.to_string() },
        }
    });
    let mark = bookmark_status.map(|status| status.value.trim()).unwrap_or("");
    let mut parts = vec![
        full_name(&prefix_value, &directory_value),
        full_name(&prefix_value, &branch_value),
        mark.to_string(),
    ];
    parts.retain(|part| !part.is_empty());
    let target_hint = if target_value.is_empty() { "No mainline" } else { target_value.as_str() };
    let hint = format!("{} → {}", parts.join(" · "), target_hint);
    DraftDisplay {
        prefix: DraftFieldView { value: prefix_value.clone(), title: prefix_value },
        directory: DraftFieldView { value: directory_value, title: directory_title },
        branch: DraftFieldView { value: branch_value.clone(), title: branch_value },
        bookmark,
        target: DraftFieldView { value: target_value, title: target_title },
        target_icon,
        hint,
    }
}

/// Reason `draw(p, change)` was invoked; only the `target` change suppresses `mercurial.controls`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DrawChange {
    Selection,
    Target,
    Refs,
}

/// Inputs read by `draw(p, change)` in `checkout-draft.js`: the selected tree, snapshot rows and
/// base, raw form fields/edits, Hg state and the current `p.target` three-state value.
#[derive(Debug, Clone)]
pub struct DraftDrawInput<'a> {
    pub tree: &'a DraftTree,
    pub rows: &'a [DraftTree],
    pub worktree_base: &'a str,
    pub fields: &'a DraftFields,
    pub edits: &'a DraftEdits,
    pub from_parent: bool,
    pub child_directory: Option<&'a str>,
    pub hg: bool,
    pub names: &'a [String],
    pub branch_names: Option<&'a [String]>,
    pub hg_targets: &'a HgTargetMap,
    pub target: &'a HgTargetChoice,
    pub active: Option<DraftFieldKey>,
    pub change: DrawChange,
}

/// Complete pure result of one `draw(p, change)`: the possibly recomputed `p.target`, optional
/// `mercurial.controls` call, effective field values written back to the DOM inputs, display with
/// status title overrides applied, statuses, chooser panel state and mainline-load trigger.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DraftDrawResult {
    pub target: HgTargetChoice,
    pub controls: Option<HgControls>,
    pub fields: DraftFields,
    pub display: DraftDisplay,
    pub statuses: DraftStatuses,
    pub panel: PanelState,
    pub request_mainlines: bool,
}

/// `draw(p, change)` composition in `checkout-draft.js`: recompute a typed target edit first, run
/// Hg controls unless the draw came from the target chooser, resolve defaults against the selected
/// tree and Hg ref, write the effective field values (including `showBookmark`'s value) into the
/// form, apply status title overrides and derive the active chooser panel from those field values.
pub fn draw_draft(input: &DraftDrawInput<'_>) -> DraftDrawResult {
    let target = match input.edits.target.as_deref() {
        Some(raw) => {
            match typed_target(raw.trim(), input.names, input.hg, &input.hg_targets.typed_labels()) {
                Some(key) => HgTargetChoice::Value(key),
                None => HgTargetChoice::Null,
            }
        }
        None => input.target.clone(),
    };
    let controls = (input.hg && input.change != DrawChange::Target).then(|| hg_controls(input.tree));
    let reference = if input.hg {
        target.key().and_then(|key| input.hg_targets.get(key)).map(HgTarget::display_ref)
    } else {
        None
    };
    let defaults = draft_defaults(
        &input.tree.path,
        &input.tree.branch,
        input.worktree_base,
        reference.as_ref().map(|item| item.bookmark.as_str()),
        reference.as_ref().map(|item| item.branch.as_str()),
        target.key(),
    );
    let value_of = |edit: Option<&String>, default: &str| draft_field_value(edit.map(String::as_str), default);
    let mut fields = DraftFields {
        prefix: value_of(input.edits.prefix.as_ref(), &defaults.prefix),
        directory: value_of(input.edits.directory.as_ref(), &defaults.directory),
        branch: value_of(input.edits.branch.as_ref(), &defaults.branch),
        bookmark: input.fields.bookmark.clone(),
        target: value_of(input.edits.target.as_ref(), &defaults.target),
    };
    let statuses = draft_statuses_for_target(
        input.tree,
        input.rows,
        input.worktree_base,
        &fields,
        input.edits,
        input.from_parent,
        input.child_directory,
        input.hg,
        input.branch_names,
        &target,
    );
    if let Some(bookmark) = statuses.bookmark.as_ref() {
        fields.bookmark = bookmark.value.clone();
    }
    let mut display = draft_display(
        input.tree,
        input.worktree_base,
        input.edits,
        input.hg,
        target.key(),
        reference.as_ref(),
        statuses.bookmark.as_ref(),
    );
    display.apply_statuses(&statuses);
    let panel = panel_state(input.active, &fields);
    DraftDrawResult {
        request_mainlines: panel_requests_mainlines(input.active, input.hg),
        target,
        controls,
        fields,
        display,
        statuses,
        panel,
    }
}

/// Retry control shown under the Hg draft message when references are missing.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HgRetry {
    Trust,
    Retry,
}

/// Result of `controls(p)` in `hg-draft.js`: bookmark field disabled state, status message and
/// optional retry action (which takes precedence by `needsTrust`, then non-empty `failed`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HgControls {
    pub bookmark_disabled: bool,
    pub message: Option<String>,
    pub retry: Option<HgRetry>,
}

pub fn hg_controls(tree: &DraftTree) -> HgControls {
    let rev_negative = tree.extra.get("rev").and_then(Value::as_f64).is_some_and(|rev| rev < 0.0);
    let bookmark_disabled = tree.refs.is_none() || rev_negative;
    if tree.refs.is_some() {
        return HgControls { bookmark_disabled, message: None, retry: None };
    }
    let failed = tree.failed.as_deref().filter(|message| !message.is_empty());
    let message = if tree.needs_trust {
        "Trust this Share to read its references"
    } else if let Some(failed) = failed {
        failed
    } else {
        "Loading branches and bookmarks…"
    };
    let retry = if tree.needs_trust {
        Some(HgRetry::Trust)
    } else if failed.is_some() {
        Some(HgRetry::Retry)
    } else {
        None
    };
    HgControls { bookmark_disabled, message: Some(message.to_string()), retry }
}

/// Outcome of clicking the retry control in `hg-draft.js::controls`: either the click was
/// abandoned (declined trust or stale page/tree) or the caller should proceed with
/// `load(p, tree)` and `draw(p)`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HgRetryFlow {
    Aborted,
    Continue,
}

/// Pure part of the retry button click handler: when `needsTrust` is set, a confirmed share on
/// the still-current, still-selected tree clears `needsTrust`, marks it selectable and continues;
/// declining or losing the page/tree aborts without mutating the tree. Ordinary retries and
/// already-trusted trees continue unconditionally, as the JavaScript handler does.
pub fn resolve_hg_retry(
    tree: &mut DraftTree,
    accepted: bool,
    page_current: bool,
    tree_selected: bool,
) -> HgRetryFlow {
    if tree.needs_trust {
        if !accepted || !page_current || !tree_selected {
            return HgRetryFlow::Aborted;
        }
        tree.needs_trust = false;
        tree.selectable = true;
    }
    HgRetryFlow::Continue
}

/// Submitted `ref` object stored under an Hg target map entry (`addTarget` in `hg-draft.js`).
/// Optional fields mirror JavaScript `undefined`: they are omitted when serialized.
#[derive(Debug, Clone, PartialEq)]
pub struct HgTargetRef {
    pub kind: String,
    pub name: String,
    pub node: Option<Value>,
    pub path: Option<String>,
    pub identity: Option<String>,
}

impl HgTargetRef {
    pub fn to_value(&self) -> Value {
        let mut object = Map::new();
        object.insert("kind".into(), json!(self.kind));
        object.insert("name".into(), json!(self.name));
        if let Some(node) = &self.node {
            object.insert("node".into(), node.clone());
        }
        if let Some(path) = &self.path {
            object.insert("path".into(), json!(path));
        }
        if let Some(identity) = &self.identity {
            object.insert("identity".into(), json!(identity));
        }
        Value::Object(object)
    }
}

/// One value of `p.hgTargets`: display fields plus the submitted `ref` payload. The placeholder
/// inserted for a remembered private bookmark has `reference: None` and no branch.
#[derive(Debug, Clone, PartialEq)]
pub struct HgTarget {
    pub branch: String,
    pub bookmark: String,
    pub path: Option<String>,
    pub reference: Option<HgTargetRef>,
}

impl HgTarget {
    /// Projection consumed by target row rendering (`target_choices`) and display lookup.
    pub fn display_ref(&self) -> MergeRef {
        let node = self
            .reference
            .as_ref()
            .and_then(|reference| reference.node.as_ref())
            .and_then(Value::as_str)
            .unwrap_or("");
        MergeRef {
            path: self.path.clone().unwrap_or_default(),
            branch: self.branch.clone(),
            bookmark: self.bookmark.clone(),
            node: node.to_string(),
            ..Default::default()
        }
    }
}

/// Insertion-ordered `Map` used for `p.hgTargets` (`Map.set` keeps an existing key's position).
#[derive(Debug, Clone, Default, PartialEq)]
pub struct HgTargetMap {
    entries: Vec<(String, HgTarget)>,
}

impl HgTargetMap {
    pub fn entries(&self) -> &[(String, HgTarget)] {
        &self.entries
    }

    pub fn get(&self, key: &str) -> Option<&HgTarget> {
        self.entries
            .iter()
            .find(|(candidate, _)| candidate == key)
            .map(|(_, target)| target)
    }

    pub fn contains(&self, key: &str) -> bool {
        self.get(key).is_some()
    }

    pub fn set(&mut self, key: String, target: HgTarget) {
        if let Some((_, slot)) = self.entries.iter_mut().find(|(candidate, _)| *candidate == key) {
            *slot = target;
        } else {
            self.entries.push((key, target));
        }
    }

    pub fn display_refs(&self) -> Vec<(String, MergeRef)> {
        self.entries
            .iter()
            .map(|(key, target)| (key.clone(), target.display_ref()))
            .collect()
    }

    /// `p.hgTargets.get(key)?.ref || ''` used as the submitted `target` in `freehandNewSession`.
    pub fn submitted_ref(&self, key: &str) -> Value {
        self.get(key)
            .and_then(|target| target.reference.as_ref())
            .map(HgTargetRef::to_value)
            .unwrap_or_else(|| Value::String(String::new()))
    }

    /// Ordered `(key, ref || '')` pairs for `NewSessionReady::hg_targets`.
    pub fn target_refs(&self) -> Vec<(String, Value)> {
        self.entries
            .iter()
            .map(|(key, _)| (key.clone(), self.submitted_ref(key)))
            .collect()
    }

    /// `typedTarget` labels in map order: `(key, ref.bookmark || ref.branch)`, omitting entries
    /// whose label is directly empty (`undefined` in JavaScript never equals typed text).
    pub fn typed_labels(&self) -> Vec<(String, String)> {
        self.entries
            .iter()
            .filter_map(|(key, target)| {
                let label = if target.bookmark.is_empty() {
                    &target.branch
                } else {
                    &target.bookmark
                };
                (!label.is_empty()).then(|| (key.clone(), label.clone()))
            })
            .collect()
    }
}

/// Explicit `{path, identity}` source passed to `addTarget` (a loaded tree or `child.source`).
#[derive(Debug, Clone, Copy, Default)]
pub struct HgTargetSource<'a> {
    pub path: Option<&'a str>,
    pub identity: Option<&'a str>,
}

/// `addTarget(p, row, source)` in `hg-draft.js`: branch rows use the branch key without a path;
/// bookmark rows include the source path. Returns the map key used for the row.
pub fn add_hg_target(map: &mut HgTargetMap, row: &Value, source: Option<HgTargetSource<'_>>) -> String {
    let branch = row.get("branch").and_then(Value::as_str).unwrap_or("").to_string();
    let bookmark = row.get("bookmark").and_then(Value::as_str).unwrap_or("").to_string();
    let node = row.get("node").cloned();
    let (path, identity) = match source {
        Some(source) => (
            source.path.map(str::to_string),
            source.identity.map(str::to_string),
        ),
        None => (
            row.get("path").and_then(Value::as_str).map(str::to_string),
            row.get("identity").and_then(Value::as_str).map(str::to_string),
        ),
    };
    let is_bookmark = !bookmark.is_empty();
    let kind = if is_bookmark { "bookmark" } else { "branch" };
    let name = if is_bookmark { bookmark.as_str() } else { branch.as_str() };
    let bookmark_path = if is_bookmark { path.as_deref().unwrap_or("") } else { "" };
    let key = hg_key(kind, name, bookmark_path);
    let reference = HgTargetRef {
        kind: kind.to_string(),
        name: name.to_string(),
        node,
        path: path.clone(),
        identity,
    };
    map.set(
        key.clone(),
        HgTarget {
            branch,
            bookmark,
            path,
            reference: Some(reference),
        },
    );
    key
}

/// `p.target` in the Hg draft: `undefined` before the first root read completes, explicit
/// `null` when typed text matches no single target, otherwise a target map key (possibly "").
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub enum HgTargetChoice {
    #[default]
    Undefined,
    Null,
    Value(String),
}

impl HgTargetChoice {
    pub fn key(&self) -> Option<&str> {
        match self {
            HgTargetChoice::Value(key) => Some(key),
            _ => None,
        }
    }
}

/// Hg target map state mutated by `targets(p, loaded)` in `hg-draft.js`.
#[derive(Debug, Clone, PartialEq)]
pub struct HgTargetsState {
    pub entries: HgTargetMap,
    pub main_tree_path: String,
    pub main_tree_refs: bool,
    pub main_path: String,
    pub main: String,
    pub target: HgTargetChoice,
    pub saved_source: Option<String>,
}

/// `targets(p)` with no loaded tree: reset the map, choose the main tree (first registered main
/// worktree or the current root), and clear `p.main` and `p.mainPath`.
pub fn reset_hg_targets(root: &DraftTree, worktrees: &[DraftTree]) -> HgTargetsState {
    let main_tree = worktrees
        .iter()
        .find(|tree| tree.main && !tree.unregistered)
        .unwrap_or(root);
    HgTargetsState {
        entries: HgTargetMap::default(),
        main_tree_path: main_tree.path.clone(),
        main_tree_refs: main_tree.refs.is_some(),
        main_path: main_tree.path.clone(),
        main: String::new(),
        target: HgTargetChoice::Undefined,
        saved_source: None,
    }
}

/// `p.data.child` fields read by `targets`: `target` and `source.{path,identity}`.
#[derive(Debug, Clone, Copy)]
pub struct HgChildTarget<'a> {
    pub target: &'a str,
    pub source_path: &'a str,
    pub source_identity: Option<&'a str>,
}

/// Draft-level inputs to `targets(p, loaded)` that live outside the loaded tree itself.
#[derive(Debug, Clone, Copy)]
pub struct HgTargetsContext<'a> {
    pub root: &'a DraftTree,
    pub worktrees: &'a [DraftTree],
    /// JavaScript truthiness of `p.data.main` (snapshot `main` path or false/absent).
    pub data_main: bool,
    /// `p.branches` rows from the root's full `hg-refs` read.
    pub branches: &'a [Value],
    pub child: Option<HgChildTarget<'a>>,
    /// `p.saved` preference value; `None` mirrors JavaScript `null`.
    pub saved: Option<&'a str>,
}

/// `targets(p, loaded)` in `hg-draft.js`: add branches/bookmarks for the loaded tree, record the
/// project main key, and resolve the initial target (including the remembered private bookmark
/// placeholder that lazily points `savedSource` at an unread Share).
pub fn apply_hg_targets(state: &mut HgTargetsState, context: &HgTargetsContext<'_>, loaded: &DraftTree) {
    let is_main_tree = loaded.path == state.main_tree_path;
    let is_root = loaded.path == context.root.path;
    if is_main_tree {
        state.main_tree_refs = loaded.refs.is_some();
    }
    let source = HgTargetSource {
        path: Some(loaded.path.as_str()),
        identity: loaded.identity.as_deref(),
    };
    if is_main_tree || (is_root && !state.main_tree_refs) {
        for branch in context.branches {
            if !crate::checkout::js_truthy(branch.get("closed")) {
                add_hg_target(&mut state.entries, branch, Some(source));
            }
        }
        if let Some(child) = context.child.filter(|child| !child.target.is_empty()) {
            let branch_key = hg_key("branch", child.target, "");
            if !state.entries.contains(&branch_key) {
                let row = json!({"branch": child.target, "node": Value::Null});
                let child_source = HgTargetSource {
                    path: Some(child.source_path),
                    identity: child.source_identity,
                };
                add_hg_target(&mut state.entries, &row, Some(child_source));
            }
        }
        state.main = hg_key("branch", &loaded.branch, "");
    }
    if is_root || (!loaded.unregistered && context.data_main) {
        let bookmarks = loaded
            .refs
            .as_ref()
            .and_then(|refs| refs.get("bookmarks"))
            .and_then(Value::as_array);
        if let Some(bookmarks) = bookmarks {
            for bookmark in bookmarks {
                add_hg_target(&mut state.entries, bookmark, Some(source));
            }
        }
    }
    if state.target != HgTargetChoice::Undefined || context.root.refs.is_none() {
        return;
    }
    let saved = context.saved;
    state.target = if saved.is_some_and(|value| state.entries.contains(value)) || saved == Some("") {
        HgTargetChoice::Value(saved.unwrap_or("").to_string())
    } else if state.entries.contains(&state.main) {
        HgTargetChoice::Value(state.main.clone())
    } else {
        HgTargetChoice::Value(String::new())
    };
    let Some(saved) = saved.filter(|value| !value.is_empty() && !state.entries.contains(value)) else {
        return;
    };
    let Ok(parsed) = serde_json::from_str::<Value>(saved) else {
        return;
    };
    let Some(parts) = parsed.as_array() else {
        return;
    };
    if parts.first().and_then(Value::as_str) != Some("bookmark") {
        return;
    }
    let Some(bookmark) = parts.get(1).and_then(Value::as_str) else {
        return;
    };
    let Some(path) = parts.get(2).and_then(Value::as_str) else {
        return;
    };
    let Some(source) = context
        .worktrees
        .iter()
        .find(|tree| tree.path == path && !tree.unregistered && tree.refs.is_none())
    else {
        return;
    };
    state.saved_source = Some(source.path.clone());
    state.entries.set(
        saved.to_string(),
        HgTarget {
            branch: String::new(),
            bookmark: bookmark.to_string(),
            path: Some(source.path.clone()),
            reference: None,
        },
    );
    state.target = HgTargetChoice::Value(saved.to_string());
}

/// `read(p, tree).then(...)` merge in `hg-draft.js`: seed `p.branches` from the first response
/// (`p.branches ??= result.refs.branches`), attach that shared branches array to every response's
/// `refs`, then `Object.assign(tree, result)`. Re-run `apply_hg_targets` afterwards with the
/// cached branches, as the JavaScript `targets(p, tree)` call does.
pub fn apply_hg_refs_result(tree: &mut DraftTree, branches: &mut Option<Vec<Value>>, result: &Value) {
    if result.as_object().is_none() {
        return;
    }
    let mut merged = result.clone();
    if let Some(refs) = merged.get_mut("refs").and_then(Value::as_object_mut) {
        if branches.is_none() {
            *branches = refs.get("branches").and_then(Value::as_array).cloned();
        }
        if let Some(cached) = branches.as_ref() {
            refs.insert("branches".into(), Value::Array(cached.clone()));
        }
    }
    let incoming = DraftTree::from_json(&merged);
    merge_present(tree, &incoming, &merged);
}

/// `loadMainlines(p)` response merge in `hg-draft.js`: remember `data.mainRoot` as `p.mainPath`
/// and add every row to the target map with the row itself as `{path, identity}` source.
pub fn apply_hg_mainlines_result(state: &mut HgTargetsState, result: &Value) {
    state.main_path = result
        .get("mainRoot")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    if let Some(rows) = result.get("refs").and_then(Value::as_array) {
        for row in rows {
            add_hg_target(&mut state.entries, row, None);
        }
    }
}

/// Result of calling `read(p, tree)` in `hg-draft.js`: an already loaded tree resolves at once,
/// an in-flight read is shared, otherwise a new request starts.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HgReadStart {
    Loaded,
    InFlight,
    Start,
}

/// Start or share `read(p, tree)`: skip when `tree.refs` exists, return the in-flight read when
/// `tree.reading` is set, otherwise clear `tree.failed` (`''`) and latch `tree.reading = true`.
pub fn begin_hg_read(tree: &mut DraftTree) -> HgReadStart {
    if tree.refs.is_some() {
        return HgReadStart::Loaded;
    }
    if tree.reading {
        return HgReadStart::InFlight;
    }
    tree.failed = Some(String::new());
    tree.reading = true;
    HgReadStart::Start
}

/// `load(p, tree)` guard in `hg-draft.js`: skip loaded trees, reads already in flight, and Shares
/// that still need trust before calling `read`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HgLoadAction {
    AlreadyLoaded,
    Reading,
    NeedsTrust,
    Read,
}

impl HgLoadAction {
    pub fn should_read(self) -> bool {
        self == HgLoadAction::Read
    }
}

pub fn hg_load_action(tree: &DraftTree) -> HgLoadAction {
    if tree.refs.is_some() {
        HgLoadAction::AlreadyLoaded
    } else if tree.reading {
        HgLoadAction::Reading
    } else if tree.needs_trust {
        HgLoadAction::NeedsTrust
    } else {
        HgLoadAction::Read
    }
}

/// Effects decided when a `read` success handler and its `finally` settle.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct HgReadSettled {
    /// The page was still current: the caller should now run `targets(p, tree)`.
    pub apply_targets: bool,
    /// `finally` requests `draw(p, 'refs')` because the page is current and this tree is still
    /// selected or is the current root.
    pub redraw: bool,
}

/// `read(p, tree).then(...).finally(...)` for a successful response: merge the result only while
/// `current(p)` holds, then always clear `tree.reading`.
pub fn finish_hg_read_success(
    tree: &mut DraftTree,
    branches: &mut Option<Vec<Value>>,
    result: &Value,
    page_current: bool,
    tree_is_selected: bool,
    tree_is_root: bool,
) -> HgReadSettled {
    if page_current {
        apply_hg_refs_result(tree, branches, result);
    }
    tree.reading = false;
    HgReadSettled {
        apply_targets: page_current,
        redraw: page_current && (tree_is_selected || tree_is_root),
    }
}

/// `read(p, tree).catch(...).finally(...)`: record `err.message` regardless of the current page
/// (like the catch callback), clear `tree.reading`, and return whether `finally` redraws the
/// current draft references.
pub fn finish_hg_read_error(
    tree: &mut DraftTree,
    message: &str,
    page_current: bool,
    tree_is_selected: bool,
    tree_is_root: bool,
) -> bool {
    tree.failed = Some(message.to_string());
    tree.reading = false;
    page_current && (tree_is_selected || tree_is_root)
}

/// Per-page state for `loadMainlines(p)` in `hg-draft.js`: `p.mainlineRead` becomes truthy when
/// the first request starts and never resets, and `p.loadingMarks` stays true until it settles.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct HgMainlinesState {
    pub started: bool,
    pub loading_marks: bool,
}

/// Start `loadMainlines(p)` once per page. Returns false on repeat calls without touching
/// `loading_marks`; a fresh start sets both `mainlineRead` truthiness and `loadingMarks`.
pub fn begin_hg_mainlines(state: &mut HgMainlinesState) -> bool {
    if state.started {
        return false;
    }
    state.started = true;
    state.loading_marks = true;
    true
}

/// Settled outcome of the mainline bookmarks request.
#[derive(Debug, Clone, Copy)]
pub enum HgMainlinesOutcome<'a> {
    Success(&'a Value),
    Failure(&'a str),
}

/// Observable effects of `loadMainlines(p)`'s `then`/`catch`/`finally` callbacks.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HgMainlinesSettled {
    /// Success rows were applied to `targets` while the page was current.
    pub applied: bool,
    /// Error message to toast when the failing page is still current.
    pub toast: Option<String>,
    /// `finally` requests `draw(p, 'target')` when the page is current and either the target
    /// chooser is active (`p.active === 'target'`) or a target edit exists.
    pub redraw: bool,
}

/// Apply `loadMainlines(p)`'s callbacks: success updates `mainPath` and target rows only if the
/// page is current; failure toasts only if current; `finally` always clears `loadingMarks` and
/// decides the target redraw from the live form state.
pub fn settle_hg_mainlines(
    state: &mut HgMainlinesState,
    targets: &mut HgTargetsState,
    outcome: HgMainlinesOutcome<'_>,
    page_current: bool,
    form: &DraftFormState,
) -> HgMainlinesSettled {
    let mut applied = false;
    let mut toast = None;
    match outcome {
        HgMainlinesOutcome::Success(result) => {
            if page_current {
                apply_hg_mainlines_result(targets, result);
                applied = true;
            }
        }
        HgMainlinesOutcome::Failure(message) => {
            if page_current {
                toast = Some(message.to_string());
            }
        }
    }
    state.loading_marks = false;
    let wants_target = form.active == Some(DraftFieldKey::Target) || form.edits.target.is_some();
    HgMainlinesSettled { applied, toast, redraw: page_current && wants_target }
}

impl HgTargetsState {
    /// JavaScript truthiness of `p.hgTargets.get(p.target)?.ref` for the current target.
    pub fn target_ref_loaded(&self) -> bool {
        self.target
            .key()
            .and_then(|key| self.entries.get(key))
            .is_some_and(|target| target.reference.is_some())
    }
}

/// Next action while running `ready(p, tree)` in `hg-draft.js`. Asynchronous awaits are returned
/// as steps so the caller can resolve them and re-run the check with updated facts.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum HgReadyStep {
    AwaitMainlines,
    ReadTree,
    AwaitRoot,
    ReadSavedSource,
    /// `ready(p, tree)` returned undefined because the page is no longer current or another
    /// worktree is selected after an await.
    Cancelled,
    Error(String),
    Ready,
}

/// Facts read by `ready(p, tree)` after each awaited read completes.
#[derive(Debug, Clone, Copy)]
pub struct HgReadyFacts<'a> {
    pub edits_target: Option<&'a str>,
    /// `p.mainlineRead` has not settled yet.
    pub mainlines_pending: bool,
    pub tree_refs: bool,
    pub tree_failed: Option<&'a str>,
    /// The single `await read(p, tree)` attempt already ran.
    pub tree_read_attempted: bool,
    pub root_reading: bool,
    pub target: &'a HgTargetChoice,
    pub target_ref_loaded: bool,
    pub saved_source: Option<&'a str>,
    /// The `await read(p, savedSource)` attempt already ran.
    pub saved_source_attempted: bool,
    /// `current(p)` still holds for the draft page owning this `ready` call.
    pub page_current: bool,
    /// `p.tree === tree` still holds for this `ready` call.
    pub tree_selected: bool,
}

/// Pure decision for `ready(p, tree)`: check order follows the async function exactly — mainline
/// read, tree references read, current-page/tree guard, tree failure, unresolved target after
/// awaiting root, then the target reference (retrying its `savedSource` Share once).
pub fn hg_ready_step(facts: &HgReadyFacts<'_>) -> HgReadyStep {
    let has_target_edit = facts.edits_target.is_some_and(|value| !value.trim().is_empty());
    if has_target_edit && facts.mainlines_pending {
        return HgReadyStep::AwaitMainlines;
    }
    let failed = facts.tree_failed.filter(|message| !message.is_empty());
    if !facts.tree_refs && failed.is_none() && !facts.tree_read_attempted {
        return HgReadyStep::ReadTree;
    }
    if !facts.page_current || !facts.tree_selected {
        return HgReadyStep::Cancelled;
    }
    if let Some(message) = failed {
        return HgReadyStep::Error(message.to_string());
    }
    match facts.target {
        HgTargetChoice::Undefined => {
            if facts.root_reading {
                return HgReadyStep::AwaitRoot;
            }
            return HgReadyStep::Error("Choose a mainline or “No mainline”.".into());
        }
        HgTargetChoice::Null => return HgReadyStep::Ready,
        HgTargetChoice::Value(key) if key.is_empty() => return HgReadyStep::Ready,
        HgTargetChoice::Value(_) => {}
    }
    if facts.target_ref_loaded {
        return HgReadyStep::Ready;
    }
    if facts.saved_source.is_some_and(|source| !source.is_empty()) && !facts.saved_source_attempted {
        return HgReadyStep::ReadSavedSource;
    }
    HgReadyStep::Error("Select the mainline again.".into())
}

/// One rendered row of the checkout draft worktree chooser (`drawTrees` in `checkout-draft.js`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TreeChoice {
    pub index: usize,
    pub path: String,
    pub chosen: bool,
    pub disabled: bool,
    pub main: bool,
    pub branch_label: String,
    pub bookmark: Option<String>,
    /// `ref.title = [branch.textContent, w.bookmark].filter(Boolean).join(' · ')` for the
    /// draft-option row tooltip (`TreeChoice.title`).
    pub title: String,
    pub info: String,
    pub info_running: bool,
    pub info_title: Option<String>,
}

/// Pure part of `drawTrees`: prefix-group priority sort (stable), query substring filter against
/// path / short path / branch / bookmark, disable rule, chosen-row marking and row display text.
/// `query` is expected to be already trimmed and lower-cased, as `drawPanel` prepares it;
/// `occupancy` is the snapshot's path-to-users map and `invalid_snapshot` is its truthiness flag.
pub fn tree_choices(
    rows: &[DraftTree],
    worktree_base: &str,
    tree: &DraftTree,
    fields_prefix: &str,
    fields_directory: &str,
    query: &str,
    home: Option<&str>,
    occupancy: Option<&Value>,
    invalid_snapshot: bool,
) -> Vec<TreeChoice> {
    let group = fields_prefix.trim();
    let mut order: Vec<usize> = (0..rows.len()).collect();
    if !group.is_empty() {
        let prefix = format!("{group}/");
        let priority = |index: usize| tree_name(&rows[index].path, worktree_base).starts_with(&prefix);
        order.sort_by_key(|&index| !priority(index));
    }
    let selected = full_name(fields_prefix, fields_directory) == tree_name(&tree.path, worktree_base);
    let missing = if invalid_snapshot {
        "Unreadable worktree snapshot. Click refresh."
    } else {
        "Not refreshed"
    };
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
            let users = occupancy
                .and_then(|map| map.get(row.path.as_str()))
                .and_then(|entry| entry.get("users"))
                .and_then(Value::as_array);
            let info_running = users.is_some_and(|list| {
                list.iter()
                    .any(|user| user.get("running").and_then(Value::as_bool).unwrap_or(false))
            });
            let usage = users.map(|list| {
                format!(
                    "{} chats · {}",
                    list.len(),
                    if info_running { "Running" } else { "Idle" }
                )
            });
            let mut tags: Vec<&str> = Vec::new();
            if row.main {
                tags.push("Main");
            }
            tags.push(usage.as_deref().unwrap_or(missing));
            let info_title = users.map(|list| {
                list.iter()
                    .map(|user| user.get("title").and_then(Value::as_str).unwrap_or(""))
                    .collect::<Vec<_>>()
                    .join("\n")
            });
            let branch_label = if row.branch.is_empty() {
                row.node.chars().take(10).collect()
            } else {
                row.branch.clone()
            };
            let bookmark = (!row.bookmark.is_empty()).then(|| row.bookmark.clone());
            let title = [branch_label.as_str(), bookmark.as_deref().unwrap_or("")]
                .into_iter()
                .filter(|text| !text.is_empty())
                .collect::<Vec<_>>()
                .join(" · ");
            let chosen = selected && row.path == tree.path && row.identity == tree.identity;
            Some(TreeChoice {
                index,
                path: row.path.clone(),
                chosen,
                disabled: row.disabled(),
                main: row.main,
                branch_label,
                bookmark,
                title,
                info: tags.join(" · "),
                info_running,
                info_title,
            })
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn directory_icon_uses_worktree_glyph() {
        assert_eq!(DIRECTORY_ICON, "worktree");
    }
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
        let all = tree_choices(&rows, "/w/.worktrees", &current, "feat", "a", "", None, None, false);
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

        let matched = tree_choices(&rows, "/w/.worktrees", &current, "feat", "a", "mark", None, None, false);
        assert_eq!(matched.len(), 1);
        assert_eq!(matched[0].path, "/w/.worktrees/other");
        let home = tree_choices(
            &rows,
            "/w/.worktrees",
            &current,
            "",
            "",
            "~/.worktrees/other",
            Some("/w"),
            None,
            false,
        );
        assert_eq!(home.len(), 1);
        assert_eq!(home[0].index, 1);
        let none_selected = tree_choices(&rows, "/w/.worktrees", &current, "feat", "missing", "", None, None, false);
        assert!(none_selected.iter().all(|c| !c.chosen));
    }

    #[test]
    fn tree_choices_render_occupancy_tags_branch_fallback_and_snapshot_missing_state() {
        let mut busy = tree("/w/.worktrees/feat/busy", "feat/busy", Some("id-busy"));
        busy.main = true;
        busy.node = "0123456789abcdef".into();
        busy.bookmark = "mark".into();
        let mut idle = tree("/w/.worktrees/idle", "", Some("id-idle"));
        idle.node = "fedcba9876543210".into();
        let missing = tree("/w/.worktrees/missing", "m", Some("id-missing"));
        let rows = vec![busy.clone(), idle.clone(), missing];
        let occupancy = json!({
            "/w/.worktrees/feat/busy": {
                "users": [
                    {"title": "Chat A", "running": true, "updated": 1.0},
                    {"title": "Chat B", "running": false, "updated": 2.0}
                ]
            },
            "/w/.worktrees/idle": {"users": []}
        });
        let choices = tree_choices(
            &rows,
            "/w/.worktrees",
            &busy,
            "",
            "feat/busy",
            "",
            None,
            Some(&occupancy),
            false,
        );
        assert_eq!(choices.len(), 3);
        assert!(choices[0].main);
        assert_eq!(choices[0].branch_label, "feat/busy");
        assert_eq!(choices[0].bookmark.as_deref(), Some("mark"));
        assert_eq!(choices[0].title, "feat/busy · mark");
        assert_eq!(choices[0].info, "Main · 2 chats · Running");
        assert!(choices[0].info_running);
        assert_eq!(choices[0].info_title.as_deref(), Some("Chat A\nChat B"));
        assert_eq!(choices[1].branch_label, "fedcba9876");
        assert_eq!(choices[1].bookmark, None);
        assert_eq!(choices[1].title, "fedcba9876");
        assert_eq!(choices[1].info, "0 chats · Idle");
        assert!(!choices[1].info_running);
        assert_eq!(choices[1].info_title.as_deref(), Some(""));
        assert_eq!(choices[2].title, "m");
        assert_eq!(choices[2].info, "Not refreshed");
        assert_eq!(choices[2].info_title, None);

        let invalid = tree_choices(
            &rows,
            "/w/.worktrees",
            &busy,
            "",
            "feat/busy",
            "",
            None,
            Some(&occupancy),
            true,
        );
        assert_eq!(invalid[0].info, "Main · 2 chats · Running");
        assert_eq!(invalid[2].info, "Unreadable worktree snapshot. Click refresh.");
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
        assert_eq!(state.active, Some(DraftFieldKey::Target));
        assert_eq!(state.edits.target.as_deref(), Some("main"));
        assert_eq!(state.plan_action, "worktree");
        assert_eq!(state.tree, previous_tree);

        edit_field(&mut state, DraftFieldKey::Bookmark, "bm", None, &rows, "/w/.worktrees", &source);
        assert_eq!(state.active, Some(DraftFieldKey::Bookmark));
        assert_eq!(state.edits.bookmark.as_deref(), Some("bm"));
        assert_eq!(state.plan_action, "use");
    }

    #[test]
    fn select_tree_resets_form_flags_and_keeps_target_edit() {
        let mut state = DraftFormState::default();
        state.fields.directory = "old-dir".into();
        state.fields.prefix = "old".into();
        state.edits = DraftEdits {
            directory: Some("old-dir".into()),
            prefix: Some("old".into()),
            branch: Some("topic".into()),
            bookmark: Some("mark".into()),
            target: Some("main".into()),
        };
        state.manual_branch = true;
        state.from_parent = true;
        state.active = Some(DraftFieldKey::Branch);
        state.invalid_tree = true;
        state.source = Some(0);
        state.tree = Some(0);
        state.plan_action = "worktree".into();

        select_tree(&mut state, 2);
        assert!(!state.invalid_tree);
        assert!(!state.manual_branch);
        assert!(!state.from_parent);
        assert_eq!(state.edits.directory, None);
        assert_eq!(state.edits.prefix, None);
        assert_eq!(state.edits.branch, None);
        assert_eq!(state.edits.bookmark, None);
        assert_eq!(state.edits.target.as_deref(), Some("main"));
        assert_eq!(state.source, Some(2));
        assert_eq!(state.tree, Some(2));
        assert_eq!(state.plan_action, "use");
        assert_eq!(state.active, None);
        assert_eq!(state.fields.prefix, "old");
        assert_eq!(state.fields.directory, "old-dir");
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
                    ..Default::default()
                },
            ),
            (
                "id-mark-b".to_string(),
                MergeRef {
                    path: "/w/.wt/b".into(),
                    branch: "feat".into(),
                    bookmark: "mark".into(),
                    node: "n2".into(),
                    ..Default::default()
                },
            ),
            (
                "id-other".to_string(),
                MergeRef {
                    path: "/w".into(),
                    branch: "other".into(),
                    bookmark: "other-mark".into(),
                    node: "n0".into(),
                    ..Default::default()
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
        assert!(none.options_hidden);
        assert_eq!(none.options_class, "draft-options");
        assert_eq!(none.heading, None);
        let directory = panel_state(Some(DraftFieldKey::Directory), &fields);
        assert_eq!(directory.query, "dir");
        assert!(directory.show_trees);
        assert!(directory.options_hidden);
        assert_eq!(directory.options_class, "draft-options");
        assert_eq!(directory.heading, None);
        let prefix = panel_state(Some(DraftFieldKey::Prefix), &fields);
        assert_eq!(prefix.query, "feat");
        assert!(!prefix.show_trees);
        assert!(!prefix.options_hidden);
        assert_eq!(prefix.options_class, "draft-options draft-prefixes");
        assert_eq!(prefix.heading.as_deref(), Some("Prefix"));
        let branch = panel_state(Some(DraftFieldKey::Branch), &fields);
        assert_eq!(branch.query, "feature/x");
        assert_eq!(branch.options_class, "draft-options draft-branches");
        assert_eq!(branch.heading.as_deref(), Some("Branch"));
        let bookmark = panel_state(Some(DraftFieldKey::Bookmark), &fields);
        assert_eq!(bookmark.query, "bm");
        assert_eq!(bookmark.options_class, "draft-options draft-bookmarks");
        assert_eq!(bookmark.heading.as_deref(), Some("Bookmark"));
        let target = panel_state(Some(DraftFieldKey::Target), &fields);
        assert_eq!(target.query, "main");
        assert_eq!(target.options_class, "draft-options draft-targets");
        assert_eq!(target.heading.as_deref(), Some("Mainline"));
        assert_eq!(panel_no_matches(0), Some("No matches"));
        assert_eq!(panel_no_matches(3), None);
    }

    #[test]
    fn draft_display_resolves_field_titles_hg_icon_and_hint() {
        let wt = tree("/w/.worktrees/feat/login", "feat/topic", Some("id"));
        let edits = DraftEdits::default();
        let git = draft_display(&wt, "/w/.worktrees", &edits, false, Some("main"), None, None);
        assert_eq!(git.prefix, DraftFieldView { value: "feat".into(), title: "feat".into() });
        assert_eq!(
            git.directory,
            DraftFieldView {
                value: "login".into(),
                title: "/w/.worktrees/feat/login".into(),
            }
        );
        assert_eq!(git.branch, DraftFieldView { value: "topic".into(), title: "topic".into() });
        assert_eq!(git.target, DraftFieldView { value: "main".into(), title: "main".into() });
        assert_eq!(git.target_icon, TargetIcon::Merge);
        assert_eq!(git.hint, "feat/login · feat/topic → main");

        let edited = DraftEdits {
            directory: Some("custom".into()),
            branch: Some("other".into()),
            target: Some(String::new()),
            ..Default::default()
        };
        let custom = draft_display(&wt, "/w/.worktrees", &edited, false, None, None, None);
        assert_eq!(custom.directory.title, "custom");
        assert_eq!(custom.target.value, "");
        assert_eq!(custom.target.title, "");
        assert_eq!(custom.hint, "feat/custom · feat/other → No mainline");

        let mut hg_tree = tree("/w/.worktrees/feat/a", "feat/a", Some("id-a"));
        hg_tree.bookmark = "bm".into();
        let reference = MergeRef {
            path: "/w".into(),
            branch: "default".into(),
            bookmark: "mark".into(),
            node: "n".into(),
            ..Default::default()
        };
        let status = BookmarkStatus {
            value: " bm ".into(),
            available: vec![],
            state: "",
            reason: String::new(),
        };
        let hg = draft_display(
            &hg_tree,
            "/w/.worktrees",
            &edits,
            true,
            Some("id"),
            Some(&reference),
            Some(&status),
        );
        assert_eq!(hg.target.value, "mark");
        assert_eq!(hg.target.title, "Bookmark: mark\nBranch: default\nWorktree: /w");
        assert_eq!(hg.target_icon, TargetIcon::Bookmark);
        assert_eq!(hg.bookmark.as_ref().map(|field| field.value.as_str()), Some(" bm "));
        assert_eq!(hg.bookmark.as_ref().map(|field| field.title.as_str()), Some("bm"));
        assert_eq!(hg.hint, "feat/a · feat/a · bm → mark");

        let branch_only = MergeRef {
            branch: "default".into(),
            ..Default::default()
        };
        let branch = draft_display(
            &hg_tree,
            "/w/.worktrees",
            &edits,
            true,
            Some("id"),
            Some(&branch_only),
            Some(&status),
        );
        assert_eq!(branch.target.value, "default");
        assert_eq!(branch.target.title, "default");
        assert_eq!(branch.target_icon, TargetIcon::Branch);

        let blank = BookmarkStatus {
            value: " ".into(),
            available: vec![],
            state: "",
            reason: String::new(),
        };
        let none = draft_display(&hg_tree, "/w/.worktrees", &edits, true, Some("missing"), None, Some(&blank));
        assert_eq!(none.target_icon, TargetIcon::Merge);
        assert_eq!(none.target.value, "missing");
        assert_eq!(none.bookmark.as_ref().map(|field| field.title.as_str()), Some("No bookmark"));
        assert_eq!(none.hint, "feat/a · feat/a → missing");
    }

    #[test]
    fn field_statuses_expose_badges_and_override_display_titles() {
        let wt = tree("/w/.worktrees/feat/login", "feat/topic", Some("id"));
        let edits = DraftEdits::default();
        let bookmark_status = BookmarkStatus {
            value: "bad".into(),
            available: vec![],
            state: "invalid",
            reason: "Bookmark name: Invalid".into(),
        };
        let mut display = draft_display(&wt, "/w/.worktrees", &edits, true, None, None, Some(&bookmark_status));
        assert_eq!(display.directory.title, "/w/.worktrees/feat/login");
        assert_eq!(display.branch.title, "topic");
        assert_eq!(display.target.title, "");
        assert_eq!(display.bookmark.as_ref().map(|field| field.title.as_str()), Some("bad"));

        let statuses = DraftStatuses {
            directory: FieldStatus { state: "conflict", reason: "Worktree name in use.".into() },
            branch: FieldStatus { state: "invalid", reason: "Invalid branch name.".into() },
            bookmark: Some(bookmark_status),
            target: FieldStatus { state: "invalid", reason: "Choose an existing mainline.".into() },
        };
        assert_eq!(statuses.directory.badge(), "Conflict");
        assert_eq!(statuses.branch.badge(), "Invalid");
        assert!(statuses.directory.aria_invalid());
        assert_eq!(statuses.target.title_override(), Some("Choose an existing mainline."));
        assert_eq!(
            statuses.field_status(DraftFieldKey::Bookmark).as_ref().map(|status| status.badge()),
            Some("Invalid")
        );
        assert_eq!(statuses.field_status(DraftFieldKey::Prefix), None);
        display.apply_statuses(&statuses);
        assert_eq!(display.directory.title, "Worktree name in use.");
        assert_eq!(display.branch.title, "Invalid branch name.");
        assert_eq!(display.bookmark.as_ref().map(|field| field.title.as_str()), Some("Bookmark name: Invalid"));
        assert_eq!(display.target.title, "Choose an existing mainline.");
        assert_eq!(display.prefix.title, "feat");

        let clear = DraftStatuses {
            directory: FieldStatus { state: "new", reason: String::new() },
            branch: FieldStatus::clear(),
            bookmark: None,
            target: FieldStatus::clear(),
        };
        assert_eq!(clear.directory.badge(), "New");
        assert!(!clear.directory.aria_invalid());
        assert_eq!(clear.directory.title_override(), None);
        display.apply_statuses(&clear);
        assert_eq!(display.directory.title, "Worktree name in use.");
        assert_eq!(display.branch.title, "Invalid branch name.");
        assert_eq!(display.target.title, "Choose an existing mainline.");
    }

    #[test]
    fn draft_statuses_cover_directory_branch_bookmark_and_target() {
        let rows = vec![
            tree("/w", "main", Some("root")),
            tree("/w/.worktrees/feat/a", "feat/a", Some("a")),
        ];
        let current = rows[0].clone();
        let mut fields = DraftFields {
            prefix: "feat".into(),
            directory: "a".into(),
            branch: "a".into(),
            ..Default::default()
        };
        let mut edits = DraftEdits::default();
        let statuses = draft_statuses(
            &current,
            &rows,
            "/w/.worktrees",
            &fields,
            &edits,
            false,
            None,
            false,
            Some(&["main".to_string(), "feat/a".to_string()]),
            Some("main"),
        );
        assert_eq!(statuses.directory, FieldStatus { state: "", reason: String::new() });
        assert_eq!(statuses.branch, FieldStatus { state: "", reason: String::new() });
        assert_eq!(statuses.bookmark, None);
        assert_eq!(statuses.target, FieldStatus { state: "", reason: String::new() });

        fields.branch = "b".into();
        edits.branch = Some("b".into());
        let manual = draft_statuses(
            &current,
            &rows,
            "/w/.worktrees",
            &fields,
            &edits,
            false,
            None,
            false,
            Some(&["main".to_string(), "feat/a".to_string()]),
            Some("main"),
        );
        assert_eq!(manual.branch.state, "new");

        fields.branch = "a".into();
        edits.branch = Some("a".into());
        let taken = draft_statuses(
            &current,
            &rows,
            "/w/.worktrees",
            &fields,
            &edits,
            false,
            None,
            false,
            Some(&["main".to_string(), "feat/a".to_string()]),
            Some("main"),
        );
        assert_eq!(taken.branch.state, "conflict");

        let dup_rows = vec![
            tree("/w", "main", Some("root")),
            tree("/w/.worktrees/a", "feat/a", Some("a")),
            tree("/other/a", "other", Some("dup")),
        ];
        let mut dup_fields = fields.clone();
        dup_fields.prefix.clear();
        dup_fields.directory = "a".into();
        let mut dup_edits = DraftEdits::default();
        dup_edits.directory = Some("a".into());
        let conflict = draft_statuses(
            &current,
            &dup_rows,
            "/w/.worktrees",
            &dup_fields,
            &dup_edits,
            false,
            None,
            false,
            None,
            Some("main"),
        );
        assert_eq!(conflict.directory.state, "conflict");
        assert_eq!(conflict.directory.reason, "Worktree name in use.");

        let mut hg_tree = current.clone();
        hg_tree.bookmark = "bm".into();
        hg_tree.refs = Some(json!({"bookmarks": [{"bookmark": "bm", "branch": "main"}]}));
        let hg_fields = DraftFields {
            prefix: String::new(),
            directory: "w".into(),
            branch: "main".into(),
            ..Default::default()
        };
        let hg_edits = DraftEdits::default();
        let hg = draft_statuses(
            &hg_tree,
            &rows[..1],
            "/w/.worktrees",
            &hg_fields,
            &hg_edits,
            false,
            None,
            true,
            Some(&["main".to_string()]),
            None,
        );
        assert_eq!(hg.directory.state, "");
        assert_eq!(hg.branch.state, "");
        let bookmark = hg.bookmark.as_ref().unwrap();
        assert_eq!(bookmark.value, "bm");
        assert_eq!(bookmark.state, "");
        assert_eq!(hg.target.state, "invalid");
        assert_eq!(hg.target.reason, "Choose an existing mainline.");

        let mut other_fields = hg_fields.clone();
        other_fields.directory = "elsewhere".into();
        let other = draft_statuses(
            &hg_tree,
            &rows[..1],
            "/w/.worktrees",
            &other_fields,
            &hg_edits,
            false,
            None,
            true,
            Some(&["main".to_string()]),
            Some("main"),
        );
        assert_eq!(other.branch.state, "conflict");
        assert_eq!(other.bookmark.as_ref().map(|status| status.value.as_str()), Some(""));
    }

    #[test]
    fn hg_controls_choose_message_and_retry_priority() {
        let mut draft = tree("/w/.worktrees/a", "feat/a", Some("id"));
        draft.extra.insert("rev".into(), json!(-1));
        let loading = hg_controls(&draft);
        assert!(loading.bookmark_disabled);
        assert_eq!(loading.message.as_deref(), Some("Loading branches and bookmarks…"));
        assert_eq!(loading.retry, None);

        draft.refs = Some(json!({"bookmarks": []}));
        let negative = hg_controls(&draft);
        assert!(negative.bookmark_disabled);
        assert_eq!(negative.message, None);
        draft.extra.insert("rev".into(), json!(0));
        assert!(!hg_controls(&draft).bookmark_disabled);
        draft.extra.remove("rev");
        assert!(!hg_controls(&draft).bookmark_disabled);

        draft.refs = None;
        draft.needs_trust = true;
        draft.failed = Some("boom".into());
        let trust = hg_controls(&draft);
        assert!(trust.bookmark_disabled);
        assert_eq!(trust.message.as_deref(), Some("Trust this Share to read its references"));
        assert_eq!(trust.retry, Some(HgRetry::Trust));

        draft.needs_trust = false;
        let failed = hg_controls(&draft);
        assert_eq!(failed.message.as_deref(), Some("boom"));
        assert_eq!(failed.retry, Some(HgRetry::Retry));

        draft.failed = Some(String::new());
        let pending = hg_controls(&draft);
        assert_eq!(pending.message.as_deref(), Some("Loading branches and bookmarks…"));
        assert_eq!(pending.retry, None);
    }

    #[test]
    fn resolve_hg_retry_confirms_trust_only_for_current_selected_tree() {
        let mut draft = tree("/w/.worktrees/a", "feat/a", Some("id"));
        draft.needs_trust = true;

        assert_eq!(resolve_hg_retry(&mut draft, false, true, true), HgRetryFlow::Aborted);
        assert!(draft.needs_trust);
        assert!(!draft.selectable);
        assert_eq!(resolve_hg_retry(&mut draft, true, false, true), HgRetryFlow::Aborted);
        assert_eq!(resolve_hg_retry(&mut draft, true, true, false), HgRetryFlow::Aborted);
        assert!(draft.needs_trust);

        assert_eq!(resolve_hg_retry(&mut draft, true, true, true), HgRetryFlow::Continue);
        assert!(!draft.needs_trust);
        assert!(draft.selectable);
        assert_eq!(hg_load_action(&draft), HgLoadAction::Read);
        assert_eq!(begin_hg_read(&mut draft), HgReadStart::Start);

        let mut failed = tree("/w/.worktrees/b", "feat/b", Some("id-b"));
        failed.failed = Some("boom".into());
        assert_eq!(resolve_hg_retry(&mut failed, false, false, false), HgRetryFlow::Continue);
        assert_eq!(failed.failed.as_deref(), Some("boom"));
        assert!(!failed.selectable);
    }

    #[test]
    fn add_hg_target_keys_branch_bookmark_sources_and_replaces_in_order() {
        let mut map = HgTargetMap::default();
        let branch_key = add_hg_target(
            &mut map,
            &json!({"branch": "default", "node": "n0"}),
            Some(HgTargetSource {
                path: Some("/w"),
                identity: Some("idw"),
            }),
        );
        assert_eq!(branch_key, hg_key("branch", "default", ""));
        let branch = map.get(&branch_key).unwrap();
        assert_eq!(branch.branch, "default");
        assert_eq!(branch.bookmark, "");
        assert_eq!(branch.path.as_deref(), Some("/w"));
        let reference = branch.reference.as_ref().unwrap();
        assert_eq!(reference.kind, "branch");
        assert_eq!(reference.name, "default");
        assert_eq!(
            reference.to_value(),
            json!({"kind": "branch", "name": "default", "node": "n0", "path": "/w", "identity": "idw"})
        );

        let bookmark_key = add_hg_target(
            &mut map,
            &json!({"bookmark": "mark", "branch": "feat", "node": "n1"}),
            Some(HgTargetSource {
                path: Some("/w"),
                identity: Some("idw"),
            }),
        );
        assert_eq!(bookmark_key, hg_key("bookmark", "mark", "/w"));
        let bookmark_ref = map.get(&bookmark_key).unwrap().reference.as_ref().unwrap();
        assert_eq!(bookmark_ref.kind, "bookmark");
        assert_eq!(bookmark_ref.name, "mark");

        let mainline_key = add_hg_target(
            &mut map,
            &json!({"branch": "other", "bookmark": "b2", "node": "n2", "path": "/m", "identity": "idm"}),
            None,
        );
        assert_eq!(mainline_key, hg_key("bookmark", "b2", "/m"));
        let mainline_ref = map.get(&mainline_key).unwrap().reference.as_ref().unwrap();
        assert_eq!(mainline_ref.path.as_deref(), Some("/m"));
        assert_eq!(mainline_ref.identity.as_deref(), Some("idm"));

        let replaced = add_hg_target(
            &mut map,
            &json!({"branch": "default", "node": "n9"}),
            Some(HgTargetSource {
                path: Some("/w"),
                identity: Some("idw"),
            }),
        );
        assert_eq!(replaced, branch_key);
        assert_eq!(map.entries().len(), 3);
        assert_eq!(map.entries()[0].0, branch_key);
        assert_eq!(
            map.get(&branch_key).unwrap().reference.as_ref().unwrap().node,
            Some(json!("n9"))
        );

        let child_key = add_hg_target(
            &mut map,
            &json!({"branch": "kid", "node": null, "path": "/row", "identity": "row-id"}),
            Some(HgTargetSource {
                path: Some("/src"),
                identity: None,
            }),
        );
        assert_eq!(child_key, hg_key("branch", "kid", ""));
        let child_ref = map.get(&child_key).unwrap().reference.as_ref().unwrap();
        assert_eq!(child_ref.node, Some(Value::Null));
        assert_eq!(child_ref.path.as_deref(), Some("/src"));
        assert_eq!(child_ref.identity, None);
        assert_eq!(child_ref.to_value(), json!({"kind": "branch", "name": "kid", "node": null, "path": "/src"}));
        let refs = map.display_refs();
        assert_eq!(refs.len(), 4);
        assert_eq!(refs[0].0, branch_key);
        assert_eq!(refs[2].1.bookmark, "b2");
        let submitted = map.target_refs();
        assert_eq!(submitted.len(), 4);
        assert_eq!(
            submitted[0].1,
            json!({"kind": "branch", "name": "default", "node": "n9", "path": "/w", "identity": "idw"})
        );
        assert_eq!(
            map.submitted_ref(&child_key),
            json!({"kind": "branch", "name": "kid", "node": null, "path": "/src"})
        );
        assert_eq!(map.submitted_ref("missing"), json!(""));
        let placeholder_key = hg_key("bookmark", "saved", "/p");
        map.set(
            placeholder_key.clone(),
            HgTarget {
                branch: String::new(),
                bookmark: "saved".into(),
                path: Some("/p".into()),
                reference: None,
            },
        );
        assert_eq!(map.submitted_ref(&placeholder_key), json!(""));
        assert_eq!(map.target_refs().last().unwrap().1, json!(""));
    }

    #[test]
    fn apply_hg_targets_collects_branches_bookmarks_main_and_child() {
        let root = tree("/w", "feat", Some("id-w"));
        let worktrees = vec![
            {
                let mut main = tree("/m", "default", Some("id-m"));
                main.main = true;
                main.refs = Some(json!({"bookmarks": [{"bookmark": "main-mark", "branch": "default", "node": "n1"}]}));
                main
            },
            root.clone(),
        ];
        let branches = vec![
            json!({"branch": "default", "node": "n0", "closed": false}),
            json!({"branch": "old", "node": "n-1", "closed": true}),
        ];
        let mut root_loaded = root.clone();
        root_loaded.refs = Some(json!({"bookmarks": [{"bookmark": "root-mark", "branch": "feat", "node": "n2"}]}));
        let mut state = reset_hg_targets(&root, &worktrees);
        assert_eq!(state.main_tree_path, "/m");
        assert_eq!(state.main_path, "/m");
        assert_eq!(state.main, "");
        assert_eq!(state.target, HgTargetChoice::Undefined);
        let context = HgTargetsContext {
            root: &root_loaded,
            worktrees: &worktrees,
            data_main: true,
            branches: &branches,
            child: Some(HgChildTarget {
                target: "kid",
                source_path: "/w",
                source_identity: Some("id-w"),
            }),
            saved: None,
        };
        apply_hg_targets(&mut state, &context, &worktrees[0]);
        let default_key = hg_key("branch", "default", "");
        let main_mark = hg_key("bookmark", "main-mark", "/m");
        let kid_key = hg_key("branch", "kid", "");
        assert_eq!(state.main, default_key);
        assert_eq!(state.target, HgTargetChoice::Value(default_key.clone()));
        assert_eq!(state.entries.entries().len(), 3);
        assert!(state.entries.contains(&default_key));
        assert!(!state.entries.contains(&hg_key("branch", "old", "")));
        assert!(state.entries.contains(&main_mark));
        let kid = state.entries.get(&kid_key).unwrap();
        assert_eq!(kid.reference.as_ref().unwrap().node, Some(Value::Null));
        assert_eq!(kid.reference.as_ref().unwrap().identity.as_deref(), Some("id-w"));

        apply_hg_targets(&mut state, &context, &root_loaded);
        let root_mark = hg_key("bookmark", "root-mark", "/w");
        assert!(state.entries.contains(&root_mark));
        let keys: Vec<&str> = state.entries.entries().iter().map(|(key, _)| key.as_str()).collect();
        assert_eq!(keys, vec![default_key.as_str(), kid_key.as_str(), main_mark.as_str(), root_mark.as_str()]);
        assert_eq!(state.target, HgTargetChoice::Value(default_key));
    }

    #[test]
    fn apply_hg_targets_uses_js_truthiness_for_closed_and_target_panel_loads_mainlines() {
        let root = tree("/w", "feat", Some("id-w"));
        let worktrees = vec![root.clone()];
        let branches = vec![
            json!({"branch": "closed-flag", "node": "n1", "closed": 1}),
            json!({"branch": "open-flag", "node": "n2", "closed": 0}),
            json!({"branch": "open-missing", "node": "n3"}),
        ];
        let mut state = reset_hg_targets(&root, &worktrees);
        let context = HgTargetsContext {
            root: &root,
            worktrees: &worktrees,
            data_main: false,
            branches: &branches,
            child: None,
            saved: None,
        };
        apply_hg_targets(&mut state, &context, &root);
        assert!(!state.entries.contains(&hg_key("branch", "closed-flag", "")));
        assert!(state.entries.contains(&hg_key("branch", "open-flag", "")));
        assert!(state.entries.contains(&hg_key("branch", "open-missing", "")));

        assert!(panel_requests_mainlines(Some(DraftFieldKey::Target), true));
        assert!(!panel_requests_mainlines(Some(DraftFieldKey::Target), false));
        assert!(!panel_requests_mainlines(Some(DraftFieldKey::Directory), true));
        assert!(!panel_requests_mainlines(None, true));
    }

    #[test]
    fn apply_hg_targets_resolves_saved_target_and_placeholder_source() {
        let root = {
            let mut tree = tree("/w", "default", Some("id-w"));
            tree.main = true;
            tree.refs = Some(json!({"bookmarks": []}));
            tree
        };
        let other = tree("/other", "side", Some("id-o"));
        let worktrees = vec![root.clone(), other.clone()];
        let branches = vec![json!({"branch": "default", "node": "n0"})];
        let saved_json = hg_key("bookmark", "private", "/other");
        let context = HgTargetsContext {
            root: &root,
            worktrees: &worktrees,
            data_main: true,
            branches: &branches,
            child: None,
            saved: Some(&saved_json),
        };
        let mut state = reset_hg_targets(&root, &worktrees);
        assert_eq!(state.main_path, "/w");
        apply_hg_targets(&mut state, &context, &root);
        let default_key = hg_key("branch", "default", "");
        assert_eq!(state.main, default_key);
        assert_eq!(state.target, HgTargetChoice::Value(saved_json.clone()));
        assert_eq!(state.saved_source.as_deref(), Some("/other"));
        let dummy = state.entries.get(&saved_json).unwrap();
        assert_eq!(dummy.branch, "");
        assert_eq!(dummy.bookmark, "private");
        assert_eq!(dummy.path.as_deref(), Some("/other"));
        assert!(dummy.reference.is_none());
        let display = dummy.display_ref();
        assert_eq!(display.bookmark, "private");
        assert_eq!(display.path, "/other");

        let mut other_loaded = other;
        other_loaded.refs = Some(json!({"bookmarks": [{"bookmark": "private", "branch": "side", "node": "n2"}]}));
        apply_hg_targets(&mut state, &context, &other_loaded);
        let loaded = state.entries.get(&saved_json).unwrap();
        let reference = loaded.reference.as_ref().unwrap();
        assert_eq!(reference.name, "private");
        assert_eq!(reference.path.as_deref(), Some("/other"));
        assert_eq!(reference.identity.as_deref(), Some("id-o"));
        assert_eq!(loaded.display_ref().branch, "side");
        assert_eq!(loaded.display_ref().node, "n2");
        assert_eq!(state.target, HgTargetChoice::Value(saved_json.clone()));

        let empty_context = HgTargetsContext { saved: Some(""), ..context };
        let mut empty = reset_hg_targets(&root, &worktrees);
        apply_hg_targets(&mut empty, &empty_context, &root);
        assert_eq!(empty.target, HgTargetChoice::Value(String::new()));
        assert_eq!(empty.saved_source, None);

        let missing_context = HgTargetsContext {
            saved: Some(&hg_key("bookmark", "gone", "/missing")),
            ..context
        };
        let mut missing = reset_hg_targets(&root, &worktrees);
        apply_hg_targets(&mut missing, &missing_context, &root);
        assert_eq!(missing.target, HgTargetChoice::Value(default_key));
        assert_eq!(missing.saved_source, None);
        assert!(!missing.entries.contains(&hg_key("bookmark", "gone", "/missing")));
    }

    #[test]
    fn reset_hg_targets_ignores_unregistered_main_and_falls_back_to_root() {
        let root = tree("/w", "feat", Some("id-w"));
        let mut unregistered = tree("/missing", "default", Some("id-m"));
        unregistered.main = true;
        unregistered.unregistered = true;
        let worktrees = vec![unregistered, root.clone()];
        let state = reset_hg_targets(&root, &worktrees);
        assert_eq!(state.main_tree_path, "/w");
        assert_eq!(state.main_path, "/w");
        assert!(state.entries.entries().is_empty());
    }

    fn ready_facts<'a>(target: &'a HgTargetChoice) -> HgReadyFacts<'a> {
        HgReadyFacts {
            edits_target: None,
            mainlines_pending: false,
            tree_refs: true,
            tree_failed: None,
            tree_read_attempted: false,
            root_reading: false,
            target,
            target_ref_loaded: false,
            saved_source: None,
            saved_source_attempted: false,
            page_current: true,
            tree_selected: true,
        }
    }

    #[test]
    fn hg_ready_step_orders_mainline_tree_root_and_saved_source_checks() {
        let none = HgTargetChoice::Value(String::new());
        let mut facts = ready_facts(&none);
        facts.edits_target = Some("  main  ");
        facts.mainlines_pending = true;
        assert_eq!(hg_ready_step(&facts), HgReadyStep::AwaitMainlines);
        facts.mainlines_pending = false;
        assert_eq!(hg_ready_step(&facts), HgReadyStep::Ready);
        facts.edits_target = Some("   ");
        facts.mainlines_pending = true;
        assert_eq!(hg_ready_step(&facts), HgReadyStep::Ready);

        facts.mainlines_pending = false;
        facts.tree_refs = false;
        assert_eq!(hg_ready_step(&facts), HgReadyStep::ReadTree);
        facts.tree_read_attempted = true;
        assert_eq!(hg_ready_step(&facts), HgReadyStep::Ready);
        facts.tree_failed = Some("read failed".into());
        assert_eq!(hg_ready_step(&facts), HgReadyStep::Error("read failed".into()));

        let undefined = HgTargetChoice::Undefined;
        let mut facts = ready_facts(&undefined);
        facts.tree_failed = Some("");
        assert_eq!(hg_ready_step(&facts), HgReadyStep::Error("Choose a mainline or “No mainline”.".into()));
        facts.root_reading = true;
        assert_eq!(hg_ready_step(&facts), HgReadyStep::AwaitRoot);

        let key = HgTargetChoice::Value("[\"bookmark\",\"private\",\"/other\"]".into());
        let mut facts = ready_facts(&key);
        facts.saved_source = Some("/other");
        assert_eq!(hg_ready_step(&facts), HgReadyStep::ReadSavedSource);
        facts.saved_source_attempted = true;
        assert_eq!(hg_ready_step(&facts), HgReadyStep::Error("Select the mainline again.".into()));
        facts.target_ref_loaded = true;
        assert_eq!(hg_ready_step(&facts), HgReadyStep::Ready);
        facts.target_ref_loaded = false;
        facts.saved_source = Some("");
        assert_eq!(hg_ready_step(&facts), HgReadyStep::Error("Select the mainline again.".into()));

        let null = HgTargetChoice::Null;
        assert_eq!(hg_ready_step(&ready_facts(&null)), HgReadyStep::Ready);
    }

    #[test]
    fn hg_ready_step_cancels_after_awaits_when_page_or_tree_changes() {
        let key = HgTargetChoice::Value("[\"bookmark\",\"private\",\"/other\"]".into());
        let mut facts = ready_facts(&key);
        facts.tree_refs = false;
        facts.page_current = false;
        // The tree read still starts for a stale page, matching `if (!tree.refs && !tree.failed) await read`.
        assert_eq!(hg_ready_step(&facts), HgReadyStep::ReadTree);
        facts.tree_read_attempted = true;
        facts.tree_failed = Some("read failed".into());
        assert_eq!(hg_ready_step(&facts), HgReadyStep::Cancelled);

        let undefined = HgTargetChoice::Undefined;
        let mut facts = ready_facts(&undefined);
        facts.page_current = false;
        facts.root_reading = true;
        assert_eq!(hg_ready_step(&facts), HgReadyStep::Cancelled);

        let mut facts = ready_facts(&undefined);
        facts.root_reading = true;
        assert_eq!(hg_ready_step(&facts), HgReadyStep::AwaitRoot);
        facts.root_reading = false;
        facts.tree_selected = false;
        assert_eq!(hg_ready_step(&facts), HgReadyStep::Cancelled);

        let mut facts = ready_facts(&key);
        facts.saved_source = Some("/other");
        facts.target_ref_loaded = false;
        assert_eq!(hg_ready_step(&facts), HgReadyStep::ReadSavedSource);
        facts.saved_source_attempted = true;
        facts.target_ref_loaded = true;
        assert_eq!(hg_ready_step(&facts), HgReadyStep::Ready);
        facts.page_current = false;
        assert_eq!(hg_ready_step(&facts), HgReadyStep::Cancelled);
    }

    #[test]
    fn target_ref_loaded_tracks_placeholder_until_source_reads() {
        let root = {
            let mut tree = tree("/w", "default", Some("id-w"));
            tree.main = true;
            tree.refs = Some(json!({"bookmarks": []}));
            tree
        };
        let other = tree("/other", "side", Some("id-o"));
        let worktrees = vec![root.clone(), other.clone()];
        let branches = vec![json!({"branch": "default", "node": "n0"})];
        let saved = hg_key("bookmark", "private", "/other");
        let context = HgTargetsContext {
            root: &root,
            worktrees: &worktrees,
            data_main: true,
            branches: &branches,
            child: None,
            saved: Some(&saved),
        };
        let mut state = reset_hg_targets(&root, &worktrees);
        apply_hg_targets(&mut state, &context, &root);
        assert_eq!(state.target, HgTargetChoice::Value(saved.clone()));
        assert!(!state.target_ref_loaded());
        let mut other_loaded = other;
        other_loaded.refs = Some(json!({"bookmarks": [{"bookmark": "private", "branch": "side", "node": "n2"}]}));
        apply_hg_targets(&mut state, &context, &other_loaded);
        assert!(state.target_ref_loaded());
        let mut facts = ready_facts(&state.target);
        facts.target_ref_loaded = state.target_ref_loaded();
        assert_eq!(hg_ready_step(&facts), HgReadyStep::Ready);
    }

    #[test]
    fn recompute_typed_target_uses_trimmed_edits_and_truthy_hg_labels() {
        let names = vec!["main".to_string(), "dev".to_string()];
        let mut map = HgTargetMap::default();
        add_hg_target(&mut map, &json!({"branch": "main", "node": "n1"}), None);
        add_hg_target(
            &mut map,
            &json!({"branch": "feat", "bookmark": "mark", "node": "n2", "path": "/a"}),
            None,
        );
        add_hg_target(
            &mut map,
            &json!({"branch": "dup", "bookmark": "same", "node": "n3", "path": "/b"}),
            None,
        );
        add_hg_target(
            &mut map,
            &json!({"branch": "dup2", "bookmark": "same", "node": "n4", "path": "/c"}),
            None,
        );
        let placeholder = hg_key("bookmark", "", "/p");
        map.set(
            placeholder,
            HgTarget {
                branch: String::new(),
                bookmark: String::new(),
                path: Some("/p".into()),
                reference: None,
            },
        );
        let main_key = hg_key("branch", "main", "");
        let mark_key = hg_key("bookmark", "mark", "/a");
        assert_eq!(
            map.typed_labels(),
            vec![
                (main_key.clone(), "main".to_string()),
                (mark_key.clone(), "mark".to_string()),
                (hg_key("bookmark", "same", "/b"), "same".to_string()),
                (hg_key("bookmark", "same", "/c"), "same".to_string()),
            ]
        );
        assert_eq!(recompute_typed_target(None, &names, false, &map), None);
        assert_eq!(
            recompute_typed_target(Some(" dev "), &names, false, &map),
            Some(Some("dev".into()))
        );
        assert_eq!(recompute_typed_target(Some("nope"), &names, false, &map), Some(None));
        assert_eq!(recompute_typed_target(Some(""), &names, false, &map), Some(Some(String::new())));
        assert_eq!(recompute_typed_target(Some(" mark "), &names, true, &map), Some(Some(mark_key)));
        assert_eq!(recompute_typed_target(Some("main"), &names, true, &map), Some(Some(main_key)));
        assert_eq!(recompute_typed_target(Some("same"), &names, true, &map), Some(None));
        assert_eq!(recompute_typed_target(Some("  "), &names, true, &map), Some(Some(String::new())));
    }

    #[test]
    fn draw_draft_recomputes_git_target_writes_defaults_and_keeps_undefined_target_valid() {
        let rows = vec![
            tree("/w", "main", Some("root")),
            tree("/w/.worktrees/feat/a", "feat/topic", Some("id-a")),
        ];
        let selected = rows[1].clone();
        let names = vec!["main".to_string(), "dev".to_string()];
        let map = HgTargetMap::default();
        let raw_fields = DraftFields { prefix: "stale".into(), directory: "stale".into(), ..Default::default() };
        let mut edits = DraftEdits { target: Some("dev".into()), ..Default::default() };
        let target = HgTargetChoice::Value("main".into());
        let drawn = {
            let input = DraftDrawInput {
                tree: &selected,
                rows: &rows,
                worktree_base: "/w/.worktrees",
                fields: &raw_fields,
                edits: &edits,
                from_parent: false,
                child_directory: None,
                hg: false,
                names: &names,
                branch_names: None,
                hg_targets: &map,
                target: &target,
                active: Some(DraftFieldKey::Target),
                change: DrawChange::Selection,
            };
            draw_draft(&input)
        };
        assert_eq!(drawn.target, HgTargetChoice::Value("dev".into()));
        assert_eq!(drawn.controls, None);
        assert_eq!(drawn.fields.prefix, "feat");
        assert_eq!(drawn.fields.directory, "a");
        assert_eq!(drawn.fields.branch, "topic");
        assert_eq!(drawn.fields.target, "dev");
        assert_eq!(drawn.display.directory.title, "/w/.worktrees/feat/a");
        assert_eq!(drawn.display.hint, "feat/a · feat/topic → dev");
        assert_eq!(drawn.panel.query, "dev");
        assert_eq!(drawn.panel.options_class, "draft-options draft-targets");
        assert!(!drawn.panel.show_trees);
        assert!(!drawn.request_mainlines);
        assert_eq!(drawn.statuses.target.state, "");

        edits.target = Some("nope".into());
        let unmatched = {
            let input = DraftDrawInput {
                tree: &selected,
                rows: &rows,
                worktree_base: "/w/.worktrees",
                fields: &raw_fields,
                edits: &edits,
                from_parent: false,
                child_directory: None,
                hg: false,
                names: &names,
                branch_names: None,
                hg_targets: &map,
                target: &target,
                active: Some(DraftFieldKey::Target),
                change: DrawChange::Selection,
            };
            draw_draft(&input)
        };
        assert_eq!(unmatched.target, HgTargetChoice::Null);
        assert_eq!(unmatched.fields.target, "nope");
        assert_eq!(unmatched.display.target.title, "Choose an existing mainline.");
        assert_eq!(unmatched.display.hint, "feat/a · feat/topic → nope");
        assert_eq!(unmatched.statuses.target.state, "invalid");
        assert_eq!(unmatched.panel.query, "nope");

        edits.target = None;
        let undefined_target = HgTargetChoice::Undefined;
        let drawn = {
            let input = DraftDrawInput {
                tree: &selected,
                rows: &rows,
                worktree_base: "/w/.worktrees",
                fields: &raw_fields,
                edits: &edits,
                from_parent: false,
                child_directory: None,
                hg: false,
                names: &names,
                branch_names: None,
                hg_targets: &map,
                target: &undefined_target,
                active: None,
                change: DrawChange::Selection,
            };
            draw_draft(&input)
        };
        assert_eq!(drawn.target, HgTargetChoice::Undefined);
        assert_eq!(drawn.statuses.target.state, "");
        assert_eq!(drawn.fields.target, "");
        assert_eq!(drawn.display.hint, "feat/a · feat/topic → No mainline");
        assert!(drawn.panel.show_trees);
    }

    #[test]
    fn draw_draft_hg_controls_target_change_bookmark_value_and_mainline_trigger() {
        let root = tree("/w", "default", Some("idw"));
        let mut selected = tree("/w/.worktrees/feat/a", "feat/a", Some("ida"));
        selected.bookmark = "bm".into();
        selected.refs = Some(json!({"bookmarks": [
            {"bookmark": "bm", "branch": "feat/a", "node": "n1"},
            {"bookmark": "other", "branch": "side", "node": "n2"}
        ]}));
        let rows = vec![root, selected.clone()];
        let names = vec!["main".to_string()];
        let mut map = HgTargetMap::default();
        let mark_key = add_hg_target(
            &mut map,
            &json!({"branch": "default", "bookmark": "mark", "node": "n1", "path": "/w", "identity": "idw"}),
            None,
        );
        let fields = DraftFields::default();
        let edits = DraftEdits { target: Some("mark".into()), ..Default::default() };
        let target = HgTargetChoice::Undefined;
        let input = DraftDrawInput {
            tree: &selected,
            rows: &rows,
            worktree_base: "/w/.worktrees",
            fields: &fields,
            edits: &edits,
            from_parent: false,
            child_directory: None,
            hg: true,
            names: &names,
            branch_names: Some(&names),
            hg_targets: &map,
            target: &target,
            active: Some(DraftFieldKey::Target),
            change: DrawChange::Selection,
        };
        let drawn = draw_draft(&input);
        assert_eq!(drawn.target, HgTargetChoice::Value(mark_key.clone()));
        assert_eq!(drawn.controls.map(|controls| controls.message), Some(None));
        assert_eq!(drawn.fields.target, "mark");
        assert_eq!(drawn.display.target.title, "Bookmark: mark\nBranch: default\nWorktree: /w");
        assert_eq!(drawn.display.target_icon, TargetIcon::Bookmark);
        assert_eq!(drawn.panel.query, "mark");
        assert!(drawn.request_mainlines);

        let target_change = DraftDrawInput { change: DrawChange::Target, ..input.clone() };
        assert_eq!(draw_draft(&target_change).controls, None);

        let bookmark_edits = DraftEdits {
            target: Some("missing".into()),
            bookmark: Some("newmark".into()),
            ..Default::default()
        };
        let bookmark_input = DraftDrawInput {
            edits: &bookmark_edits,
            active: Some(DraftFieldKey::Bookmark),
            ..input
        };
        let bookmark = draw_draft(&bookmark_input);
        assert_eq!(bookmark.target, HgTargetChoice::Null);
        assert_eq!(bookmark.fields.bookmark, "newmark");
        assert_eq!(bookmark.display.bookmark.as_ref().map(|view| view.value.as_str()), Some("newmark"));
        assert_eq!(bookmark.statuses.bookmark.as_ref().map(|status| status.state), Some("new"));
        assert_eq!(bookmark.display.target.title, "Choose an existing mainline.");
        assert_eq!(bookmark.panel.query, "newmark");
        assert_eq!(bookmark.panel.options_class, "draft-options draft-bookmarks");
        assert!(!bookmark.request_mainlines);
    }

    #[test]
    fn apply_hg_refs_result_caches_branches_and_merges_tree_fields() {
        let mut tree = tree("/root", "old", Some("id-root"));
        tree.error = Some("keep error".into());
        tree.failed = Some("old failure".into());
        let mut branches: Option<Vec<Value>> = None;
        let first = json!({
            "branch": "feat",
            "bookmark": "mark",
            "node": "n1",
            "parent_branch": "default",
            "committed": 1_700_000_000_i64,
            "rev": 3,
            "merging": false,
            "new_branch": true,
            "refs": {
                "bookmarks": [{"bookmark": "mark", "branch": "feat", "node": "n1", "rev": 3}],
                "branches": [{"branch": "default", "closed": false, "current": false, "node": "n0", "rev": 1}]
            }
        });
        apply_hg_refs_result(&mut tree, &mut branches, &first);
        let cached = branches.clone().expect("branches cached from first response");
        assert_eq!(cached.len(), 1);
        assert_eq!(cached[0]["branch"], "default");
        assert_eq!(tree.path, "/root");
        assert_eq!(tree.identity.as_deref(), Some("id-root"));
        assert_eq!(tree.branch, "feat");
        assert_eq!(tree.bookmark, "mark");
        assert_eq!(tree.node, "n1");
        assert_eq!(tree.error.as_deref(), Some("keep error"));
        assert_eq!(tree.failed.as_deref(), Some("old failure"));
        assert_eq!(tree.extra.get("rev"), Some(&json!(3)));
        assert_eq!(tree.extra.get("new_branch"), Some(&json!(true)));
        assert_eq!(tree.extra.get("parent_branch"), Some(&json!("default")));
        let refs = tree.refs.as_ref().expect("refs installed");
        assert_eq!(refs["branches"], json!(cached));
        assert_eq!(refs["bookmarks"].as_array().map(Vec::len), Some(1));

        let second = json!({
            "branch": "feat",
            "bookmark": "",
            "node": "n2",
            "rev": 4,
            "merging": false,
            "new_branch": false,
            "refs": {"bookmarks": [{"bookmark": "other", "branch": "feat", "node": "n2"}]}
        });
        apply_hg_refs_result(&mut tree, &mut branches, &second);
        assert_eq!(branches.as_ref(), Some(&cached));
        let refs = tree.refs.as_ref().expect("refs updated");
        assert_eq!(refs["branches"], json!(cached));
        assert_eq!(refs["bookmarks"][0]["bookmark"], "other");
        assert_eq!(tree.bookmark, "");
        assert_eq!(tree.node, "n2");
        assert_eq!(tree.extra.get("rev"), Some(&json!(4)));
        assert_eq!(tree.extra.get("new_branch"), Some(&json!(false)));
        assert_eq!(tree.error.as_deref(), Some("keep error"));

        apply_hg_refs_result(&mut tree, &mut branches, &json!(["not", "an", "object"]));
        assert_eq!(tree.branch, "feat");
        assert_eq!(tree.node, "n2");
    }

    #[test]
    fn apply_hg_mainlines_result_sets_main_path_and_replaces_rows_in_order() {
        let root = {
            let mut value = tree("/root", "default", Some("id-root"));
            value.main = true;
            value.refs = Some(json!({"bookmarks": []}));
            value
        };
        let worktrees = vec![root.clone()];
        let mut state = reset_hg_targets(&root, &worktrees);
        let first = json!({
            "mainRoot": "/main",
            "refs": [
                {"path": "/main", "identity": "id-main", "branch": "default", "bookmark": "m1", "node": "n1"},
                {"path": "/other", "identity": "id-other", "branch": "", "bookmark": "m2", "node": "n2"}
            ]
        });
        apply_hg_mainlines_result(&mut state, &first);
        assert_eq!(state.main_path, "/main");
        let first_key = hg_key("bookmark", "m1", "/main");
        let second_key = hg_key("bookmark", "m2", "/other");
        let keys: Vec<&str> = state.entries.entries().iter().map(|(key, _)| key.as_str()).collect();
        assert_eq!(keys, vec![first_key.as_str(), second_key.as_str()]);
        let first_target = state.entries.get(&first_key).unwrap();
        assert_eq!(first_target.branch, "default");
        let first_ref = first_target.reference.as_ref().unwrap();
        assert_eq!(first_ref.path.as_deref(), Some("/main"));
        assert_eq!(first_ref.identity.as_deref(), Some("id-main"));
        assert_eq!(first_ref.node, Some(json!("n1")));

        let replacement = json!({
            "mainRoot": "/main-next",
            "refs": [
                {"path": "/main", "identity": "id-main", "branch": "default", "bookmark": "m1", "node": "n9"},
                {"path": "/new", "identity": "id-new", "branch": "b3", "bookmark": "", "node": "n3"}
            ]
        });
        apply_hg_mainlines_result(&mut state, &replacement);
        assert_eq!(state.main_path, "/main-next");
        let third_key = hg_key("branch", "b3", "");
        let keys: Vec<&str> = state.entries.entries().iter().map(|(key, _)| key.as_str()).collect();
        assert_eq!(keys, vec![first_key.as_str(), second_key.as_str(), third_key.as_str()]);
        assert_eq!(
            state.entries.get(&first_key).unwrap().reference.as_ref().unwrap().node,
            Some(json!("n9"))
        );
        let third_ref = state.entries.get(&third_key).unwrap().reference.as_ref().unwrap();
        assert_eq!(third_ref.path.as_deref(), Some("/new"));
        assert_eq!(third_ref.identity.as_deref(), Some("id-new"));
    }

    #[test]
    fn initial_draft_load_derives_child_edits_saved_and_git_target_fallback() {
        let git_data = json!({
            "vcs": "git",
            "heads": {"main": {}, "dev": {}},
            "worktrees": [
                {"path": "/w", "branch": "feat"},
                {"path": "/main", "branch": "main", "main": true}
            ],
            "child": {
                "source": {"path": "/main", "identity": "id-main", "branch": "main"},
                "directory": "main-01",
                "branch": "main-01",
                "target": "dev"
            }
        });
        let child = initial_draft_load(&git_data, Some("old-target"));
        assert!(!child.hg);
        assert_eq!(child.names.len(), 2);
        assert!(child.names.iter().any(|name| name == "main"));
        assert_eq!(child.main_branch.as_deref(), Some("main"));
        assert_eq!(
            child.edits,
            DraftEdits {
                directory: Some("main-01".into()),
                prefix: Some(String::new()),
                branch: Some("main-01".into()),
                ..DraftEdits::default()
            }
        );
        assert!(child.from_parent);
        assert_eq!(child.saved, None);
        assert_eq!(child.git_target.as_deref(), Some("dev"));
        assert_eq!(child.child_error, None);

        let simple = json!({
            "vcs": "git",
            "heads": {"main": {}, "dev": {}},
            "worktrees": [{"path": "/main", "branch": "main", "main": true}]
        });
        let fallback = initial_draft_load(&simple, Some("gone"));
        assert_eq!(fallback.edits, DraftEdits::default());
        assert!(!fallback.from_parent);
        assert_eq!(fallback.git_target.as_deref(), Some("main"));
        assert_eq!(
            initial_draft_load(&simple, Some("dev")).git_target.as_deref(),
            Some("dev")
        );
        assert_eq!(
            initial_draft_load(&simple, Some("")).git_target.as_deref(),
            Some("")
        );
        assert_eq!(
            initial_draft_load(&simple, None).git_target.as_deref(),
            Some("main")
        );
        let no_main = json!({
            "vcs": "git",
            "heads": {"dev": {}},
            "worktrees": [{"path": "/w", "branch": "other"}]
        });
        assert_eq!(initial_draft_load(&no_main, None).git_target.as_deref(), Some(""));

        let hg_data = json!({
            "vcs": "hg",
            "worktrees": [{"path": "/main", "branch": "default", "main": true}],
            "child": {
                "error": "Parent folder not found.",
                "source": {"path": "/main", "identity": "id-main", "branch": "default"},
                "directory": "main-01",
                "branch": "default-01",
                "target": "kid"
            }
        });
        let hg_child = initial_draft_load(&hg_data, Some("old"));
        assert!(hg_child.hg);
        assert!(hg_child.from_parent);
        let kid_key = hg_key("branch", "kid", "");
        assert_eq!(hg_child.saved.as_deref(), Some(kid_key.as_str()));
        assert_eq!(hg_child.git_target, None);
        assert_eq!(hg_child.child_error.as_deref(), Some("Parent folder not found."));
        assert_eq!(
            hg_child.edits,
            DraftEdits {
                directory: Some("main-01".into()),
                prefix: Some(String::new()),
                branch: Some("default-01".into()),
                ..DraftEdits::default()
            }
        );

        let empty_target = json!({
            "vcs": "hg",
            "child": {
                "source": {"path": "/main", "identity": "id-main", "branch": "default"},
                "directory": "d",
                "branch": "b",
                "target": ""
            }
        });
        let empty = initial_draft_load(&empty_target, Some("saved-key"));
        assert_eq!(empty.saved.as_deref(), Some(""));
        assert!(empty.from_parent);

        let error_only = json!({"vcs": "hg", "child": {"error": "Parent folder not found."}});
        let error = initial_draft_load(&error_only, Some("saved-key"));
        assert_eq!(error.saved.as_deref(), Some("saved-key"));
        assert_eq!(error.edits, DraftEdits::default());
        assert!(!error.from_parent);
        assert_eq!(error.child_error.as_deref(), Some("Parent folder not found."));
    }

    #[test]
    fn hg_read_start_and_load_guard_share_inflight_and_respect_trust_order() {
        let mut row = tree("/w", "default", Some("id-w"));
        assert_eq!(begin_hg_read(&mut row), HgReadStart::Start);
        assert!(row.reading);
        assert_eq!(row.failed.as_deref(), Some(""));
        assert_eq!(begin_hg_read(&mut row), HgReadStart::InFlight);
        assert_eq!(hg_load_action(&row), HgLoadAction::Reading);

        row.reading = false;
        row.failed = Some("boom".into());
        row.needs_trust = true;
        assert_eq!(hg_load_action(&row), HgLoadAction::NeedsTrust);
        assert!(!HgLoadAction::NeedsTrust.should_read());
        assert!(HgLoadAction::Read.should_read());
        assert_eq!(begin_hg_read(&mut row), HgReadStart::Start);
        assert_eq!(row.failed.as_deref(), Some(""));
        assert!(row.reading);

        row.refs = Some(json!({"bookmarks": []}));
        assert_eq!(begin_hg_read(&mut row), HgReadStart::Loaded);
        assert_eq!(hg_load_action(&row), HgLoadAction::AlreadyLoaded);
        row.reading = false;
        row.needs_trust = false;
        assert_eq!(hg_load_action(&row), HgLoadAction::AlreadyLoaded);
    }

    #[test]
    fn finish_hg_read_merges_only_when_current_and_redraws_selected_or_root_tree() {
        let mut row = tree("/w", "old", Some("id-w"));
        assert_eq!(begin_hg_read(&mut row), HgReadStart::Start);
        let mut branches = None;
        let result = json!({
            "branch": "feat",
            "bookmark": "mark",
            "node": "n1",
            "refs": {
                "bookmarks": [],
                "branches": [{"branch": "default", "closed": false, "current": false}]
            }
        });
        let settled = finish_hg_read_success(&mut row, &mut branches, &result, true, false, true);
        assert_eq!(
            settled,
            HgReadSettled {
                apply_targets: true,
                redraw: true,
            }
        );
        assert!(!row.reading);
        assert_eq!(row.branch, "feat");
        assert_eq!(row.bookmark, "mark");
        assert_eq!(branches.as_ref().map(Vec::len), Some(1));
        assert_eq!(row.refs.as_ref().unwrap()["branches"], json!(branches.clone().unwrap()));

        let mut stale = tree("/other", "side", Some("id-o"));
        assert_eq!(begin_hg_read(&mut stale), HgReadStart::Start);
        stale.failed = Some("keep".into());
        let mut stale_branches = None;
        let settled = finish_hg_read_success(&mut stale, &mut stale_branches, &result, false, true, true);
        assert_eq!(
            settled,
            HgReadSettled {
                apply_targets: false,
                redraw: false,
            }
        );
        assert!(!stale.reading);
        assert_eq!(stale.branch, "side");
        assert_eq!(stale.failed.as_deref(), Some("keep"));
        assert!(stale.refs.is_none());
        assert!(stale_branches.is_none());

        let mut failed = tree("/w", "old", Some("id-w"));
        assert_eq!(begin_hg_read(&mut failed), HgReadStart::Start);
        assert!(!finish_hg_read_error(&mut failed, "network down", true, false, false));
        assert!(!failed.reading);
        assert_eq!(failed.failed.as_deref(), Some("network down"));
        assert_eq!(begin_hg_read(&mut failed), HgReadStart::Start);
        assert_eq!(failed.failed.as_deref(), Some(""));

        let mut stale_failed = tree("/other", "", Some("id-o"));
        assert_eq!(begin_hg_read(&mut stale_failed), HgReadStart::Start);
        assert!(!finish_hg_read_error(&mut stale_failed, "late error", false, true, true));
        assert!(!stale_failed.reading);
        assert_eq!(stale_failed.failed.as_deref(), Some("late error"));
        assert!(finish_hg_read_error(&mut stale_failed, "retry error", true, true, false));
    }

    #[test]
    fn settle_hg_mainlines_runs_once_and_clears_loading_marks_after_outcome() {
        let root = tree("/root", "default", Some("id-root"));
        let mut targets = reset_hg_targets(&root, std::slice::from_ref(&root));
        let mut state = HgMainlinesState::default();
        let mut form = DraftFormState::default();
        form.active = Some(DraftFieldKey::Target);
        assert!(begin_hg_mainlines(&mut state));
        assert!(state.started);
        assert!(state.loading_marks);
        assert!(!begin_hg_mainlines(&mut state));
        assert!(state.loading_marks);

        let result = json!({
            "mainRoot": "/main",
            "refs": [
                {"path": "/main", "identity": "id-main", "branch": "default", "bookmark": "m1", "node": "n1"}
            ]
        });
        let settled = settle_hg_mainlines(
            &mut state,
            &mut targets,
            HgMainlinesOutcome::Success(&result),
            true,
            &form,
        );
        assert_eq!(
            settled,
            HgMainlinesSettled {
                applied: true,
                toast: None,
                redraw: true,
            }
        );
        assert!(!state.loading_marks);
        assert!(state.started);
        assert_eq!(targets.main_path, "/main");
        assert!(targets.entries.contains(&hg_key("bookmark", "m1", "/main")));
        assert!(!begin_hg_mainlines(&mut state));

        let mut stale = HgMainlinesState {
            started: true,
            loading_marks: true,
        };
        let before_path = targets.main_path.clone();
        let stale_result = json!({"mainRoot": "/stale", "refs": []});
        let settled = settle_hg_mainlines(
            &mut stale,
            &mut targets,
            HgMainlinesOutcome::Success(&stale_result),
            false,
            &form,
        );
        assert_eq!(
            settled,
            HgMainlinesSettled {
                applied: false,
                toast: None,
                redraw: false,
            }
        );
        assert!(!stale.loading_marks);
        assert_eq!(targets.main_path, before_path);

        let mut failing = HgMainlinesState {
            started: true,
            loading_marks: true,
        };
        let mut idle_form = DraftFormState::default();
        idle_form.edits.target = Some("typed".into());
        let settled = settle_hg_mainlines(
            &mut failing,
            &mut targets,
            HgMainlinesOutcome::Failure("request failed"),
            true,
            &idle_form,
        );
        assert_eq!(
            settled,
            HgMainlinesSettled {
                applied: false,
                toast: Some("request failed".into()),
                redraw: true,
            }
        );
        assert!(!failing.loading_marks);

        let mut stale_failure = HgMainlinesState {
            started: true,
            loading_marks: true,
        };
        let settled = settle_hg_mainlines(
            &mut stale_failure,
            &mut targets,
            HgMainlinesOutcome::Failure("late failure"),
            false,
            &form,
        );
        assert_eq!(
            settled,
            HgMainlinesSettled {
                applied: false,
                toast: None,
                redraw: false,
            }
        );
        assert!(!stale_failure.loading_marks);
    }

    #[test]
    fn chooser_clicks_clear_target_edit_and_dispatch_bookmark_input() {
        let mut form = DraftFormState::default();
        form.active = Some(DraftFieldKey::Directory);
        form.plan_action = "worktree".into();
        form.edits.target = Some("typed".into());
        form.edits.directory = Some("dir".into());
        let root = tree("/root", "default", Some("id-root"));
        let mut targets = reset_hg_targets(&root, std::slice::from_ref(&root));
        targets.target = HgTargetChoice::Value("old".into());
        choose_target(&mut form, &mut targets, "new-key");
        assert_eq!(form.edits.target, None);
        assert_eq!(targets.target, HgTargetChoice::Value("new-key".into()));
        assert_eq!(form.active, Some(DraftFieldKey::Directory));
        assert_eq!(form.plan_action, "worktree");
        assert_eq!(form.edits.directory.as_deref(), Some("dir"));

        form.fields.bookmark = "old".into();
        form.edits.bookmark = Some("old".into());
        form.active = Some(DraftFieldKey::Target);
        form.plan_action = "branch".into();
        choose_bookmark(&mut form, "mark");
        assert_eq!(form.fields.bookmark, "mark");
        assert_eq!(form.edits.bookmark.as_deref(), Some("mark"));
        assert_eq!(form.active, Some(DraftFieldKey::Bookmark));
        assert_eq!(form.plan_action, "use");
    }
}
