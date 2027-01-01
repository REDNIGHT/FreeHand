//! New-conversation checkout draft: worktree naming, validation, snapshot merging, branch prefixes
//! and plan output. Mirrors the pure rules of `web/checkout-draft.js`, `web/branch-prefix.js` and
//! `web/worktree-form.js`.

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};

pub const COMMON_PREFIXES: [&str; 29] = [
    "feat", "feature", "features", "fix", "bugfix", "hotfix", "refactor", "perf", "optimize", "style", "ui",
    "ux", "docs", "test", "chore", "build", "ci", "release", "revert", "merge", "sync", "update", "upgrade",
    "deps", "dev", "experiment", "wip", "temp", "task",
];

pub fn base_name(path: &str) -> String {
    path.replace('\\', "/")
        .split('/')
        .filter(|part| !part.is_empty())
        .next_back()
        .unwrap_or("")
        .to_string()
}

pub fn tree_name(path: &str, worktree_base: &str) -> String {
    let normalized = path.replace('\\', "/");
    let base = format!("{}/", worktree_base.trim_end_matches('/'));
    if let Some(rest) = normalized.strip_prefix(&base) {
        rest.to_string()
    } else {
        base_name(path)
    }
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct DraftTree {
    #[serde(default)]
    pub path: String,
    #[serde(default)]
    pub branch: String,
    #[serde(default)]
    pub bookmark: String,
    #[serde(default)]
    pub node: String,
    #[serde(default)]
    pub identity: Option<String>,
    #[serde(default)]
    pub main: bool,
    #[serde(default)]
    pub bare: bool,
    #[serde(default)]
    pub prunable: bool,
    #[serde(default, rename = "needsTrust", alias = "needs_trust")]
    pub needs_trust: bool,
    #[serde(default)]
    pub unregistered: bool,
    #[serde(default)]
    pub selectable: bool,
    #[serde(default)]
    pub error: Option<String>,
    #[serde(default)]
    pub failed: Option<String>,
    #[serde(default)]
    pub refs: Option<Value>,
    /// Runtime `tree.reading` latch from `hg-draft.js::read`; never serialized.
    #[serde(skip)]
    pub reading: bool,
    #[serde(flatten)]
    pub extra: BTreeMap<String, Value>,
}

impl DraftTree {
    pub fn from_json(value: &Value) -> Self {
        serde_json::from_value(value.clone()).unwrap_or_default()
    }

    pub fn disabled(&self) -> bool {
        self.identity.as_deref().map(str::is_empty).unwrap_or(true)
            || (self.unregistered && !self.selectable && !self.needs_trust)
    }
}

pub fn matching_trees<'a>(rows: &'a [DraftTree], worktree_base: &str, name: &str) -> Vec<&'a DraftTree> {
    rows.iter()
        .filter(|tree| tree_name(&tree.path, worktree_base) == name)
        .collect()
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct NameParts {
    pub prefix: String,
    pub leaf: String,
}

pub fn split_name(name: &str) -> NameParts {
    match name.rfind('/') {
        Some(index) => NameParts {
            prefix: name[..index].to_string(),
            leaf: name[index + 1..].to_string(),
        },
        None => NameParts {
            prefix: String::new(),
            leaf: name.to_string(),
        },
    }
}

pub fn full_name(prefix: &str, name: &str) -> String {
    let prefix = prefix.trim();
    let name = name.trim();
    if prefix.is_empty() {
        name.to_string()
    } else {
        format!("{prefix}/{name}")
    }
}

/// Suggested branch when typing a new directory name (`previewDirectory`).
pub fn suggested_branch(
    source_branch: &str,
    source_path: &str,
    directory: &str,
    editing_directory: bool,
) -> Option<String> {
    if !editing_directory {
        return None;
    }
    let branch = split_name(source_branch).leaf;
    let stem = base_name(source_path);
    let name = directory.trim();
    if name.starts_with(&format!("{stem}-")) && !branch.is_empty() {
        Some(format!("{branch}{}", &name[stem.len()..]))
    } else {
        Some(name.to_string())
    }
}

fn valid_worktree_part(part: &str) -> bool {
    if part.is_empty() || part.chars().count() > 100 {
        return false;
    }
    let mut chars = part.chars();
    let Some(first) = chars.next() else { return false };
    if !(first.is_alphanumeric() || matches!(first, '_' | '.' | '-')) {
        return false;
    }
    if !chars.all(|c| c.is_alphanumeric() || matches!(c, '_' | '.' | '-' | ' ')) {
        return false;
    }
    if part.ends_with('.') || part.eq_ignore_ascii_case(".git") || part.eq_ignore_ascii_case(".hg") {
        return false;
    }
    true
}

/// `directoryStatus`: conflict when a typed edit collides (or the parent-derived child still exists),
/// invalid for malformed path parts, `new` otherwise.
pub fn directory_status(
    directory_edited: bool,
    name: &str,
    matches: usize,
    from_parent: bool,
    child_directory: Option<&str>,
) -> (&'static str, &'static str) {
    if directory_edited && (matches > 1 || (from_parent && Some(name) == child_directory && matches > 0)) {
        return ("conflict", "Worktree name in use.");
    }
    if matches > 0 {
        return ("", "");
    }
    if name.split('/').any(|part| !valid_worktree_part(part)) {
        return ("invalid", "Invalid worktree path.");
    }
    ("new", "")
}

/// Valid branch name: Mercurial reuses the bookmark/validName identifier rules, while Git matches
/// `branchStatus`'s regexes and JavaScript UTF-16 `length <= 200` limit.
pub fn valid_branch_name(reference: &str, hg: bool) -> bool {
    if hg {
        return valid_hg_bookmark_name(reference);
    }
    if reference.is_empty() || reference.encode_utf16().count() > 200 {
        return false;
    }
    if reference.starts_with('-')
        || reference == "HEAD"
        || reference.chars().any(|c| (c as u32) <= 0x20 || c as u32 == 0x7f || "~^:?*[\\".contains(c))
        || reference.contains("..")
        || reference.contains("@{")
        || reference.contains("//")
        || reference.split('/').any(|part| part.starts_with('.'))
        || reference.contains(".lock/")
        || reference.ends_with(".lock")
        || reference.ends_with('.')
        || reference.ends_with('/')
        || reference.starts_with('/')
    {
        return false;
    }
    true
}

/// `branchStatus`: returns `(state, reason)` where state is conflict/new/invalid/empty.
pub fn branch_status(
    reference: &str,
    names: &[String],
    worktree_branches: &[String],
    hg: bool,
    fresh: bool,
    hg_bookmarks: &[String],
) -> (&'static str, &'static str) {
    let exists = if hg {
        names.iter().any(|b| b == reference)
    } else {
        names.iter().any(|n| n == reference)
    };
    if exists || worktree_branches.iter().any(|b| b == reference) {
        return ("conflict", "Branch already exists. Select its worktree.");
    }
    if !hg && !reference.is_empty()
        && names
            .iter()
            .any(|n| n.starts_with(&format!("{reference}/")) || reference.starts_with(&format!("{n}/")))
    {
        return ("conflict", "Conflicting branch path.");
    }
    if hg && !fresh && hg_bookmarks.iter().any(|b| b == reference) {
        return ("conflict", "Name already in use.");
    }
    let valid = if hg {
        valid_hg_bookmark_name(reference)
    } else {
        valid_branch_name(reference, false)
    };
    if valid {
        ("new", "")
    } else {
        ("invalid", "Invalid branch name.")
    }
}

pub(crate) fn js_truthy(value: Option<&Value>) -> bool {
    match value {
        None | Some(Value::Null) => false,
        Some(Value::Bool(flag)) => *flag,
        Some(Value::Number(number)) => number.as_f64().is_some_and(|n| n != 0.0 && !n.is_nan()),
        Some(Value::String(text)) => !text.is_empty(),
        _ => true,
    }
}

/// `Object.assign(old, w)`: only keys present in the incoming JSON replace old fields. Unknown
/// keys stay in `extra` so later snapshot merges do not drop server fields such as `rev`/`committed`.
pub(crate) fn merge_present(target: &mut DraftTree, incoming: &DraftTree, raw: &Value) {
    let Some(object) = raw.as_object() else { return };
    let has = |key: &str| object.contains_key(key);
    if has("path") {
        target.path = incoming.path.clone();
    }
    if has("branch") {
        target.branch = incoming.branch.clone();
    }
    if has("bookmark") {
        target.bookmark = incoming.bookmark.clone();
    }
    if has("node") {
        target.node = incoming.node.clone();
    }
    if has("identity") {
        target.identity = incoming.identity.clone();
    }
    if has("main") {
        target.main = incoming.main;
    }
    if has("bare") {
        target.bare = incoming.bare;
    }
    if has("prunable") {
        target.prunable = incoming.prunable;
    }
    if has("needsTrust") || has("needs_trust") {
        target.needs_trust = incoming.needs_trust;
    }
    if has("unregistered") {
        target.unregistered = incoming.unregistered;
    }
    if has("selectable") {
        target.selectable = incoming.selectable;
    }
    if has("error") {
        target.error = incoming.error.clone();
    }
    if has("failed") {
        target.failed = incoming.failed.clone();
    }
    if has("refs") {
        target.refs = incoming.refs.clone();
    }
    for (key, value) in &incoming.extra {
        target.extra.insert(key.clone(), value.clone());
    }
}

/// Outcome of `applySnapshot`'s row merge: the updated worktree rows and the resolved `p.root`.
#[derive(Debug, Clone, PartialEq)]
pub struct SnapshotApply {
    pub rows: Vec<DraftTree>,
    pub root: Option<DraftTree>,
}

/// Merge a live worktree snapshot into the draft (`applySnapshot` in `checkout-draft.js`).
/// `previous_here` is the old `p.data.here` (the draft's first `here` when loading a fresh snapshot).
/// `hg` gates reference invalidation just like `p.hg`.
pub fn apply_snapshot(
    existing: &mut Vec<DraftTree>,
    previous_here: Option<&DraftTree>,
    data: &Value,
    hg: bool,
) -> SnapshotApply {
    let occupancy = data.get("occupancy").cloned().unwrap_or_else(|| json!({}));
    let incoming: Vec<(DraftTree, Value)> = data
        .get("worktrees")
        .and_then(Value::as_array)
        .map(|rows| {
            rows.iter()
                .map(|row| (DraftTree::from_json(row), row.clone()))
                .collect()
        })
        .unwrap_or_default();
    let stage_value = data.get("stage");
    let stage_truthy = js_truthy(stage_value);
    let stage_done = !stage_truthy || stage_value.and_then(Value::as_str) == Some("done");
    let by_path: BTreeMap<String, DraftTree> = existing
        .iter()
        .cloned()
        .map(|tree| (tree.path.clone(), tree))
        .collect();
    let mut rows: Vec<DraftTree> = Vec::new();
    for (tree, raw) in incoming.into_iter().filter(|(t, _)| !t.bare && !t.prunable) {
        let merged = match by_path.get(&tree.path) {
            Some(old) if old.identity == tree.identity => {
                let mut value = old.clone();
                let refs_active = hg && old.refs.as_ref().is_some_and(|refs| js_truthy(Some(refs)));
                let switched = old.bookmark != tree.bookmark || old.branch != tree.branch;
                let changed_refs = refs_active && (old.node != tree.node || switched);
                if changed_refs && stage_done {
                    value.refs = None;
                    value.failed = Some(String::new());
                }
                if refs_active && stage_truthy && stage_value.and_then(Value::as_str) != Some("done") {
                    rows.push(value);
                    continue;
                }
                value.error = None;
                merge_present(&mut value, &tree, &raw);
                value
            }
            _ => tree,
        };
        rows.push(merged);
    }
    let root_path = data.get("root").and_then(Value::as_str).unwrap_or("");
    let root_index = rows.iter().position(|row| row.path == root_path);
    let root = if let Some(index) = root_index {
        if !hg {
            if let Some(here_value) = data.get("here").filter(|value| !value.is_null()) {
                let here_tree = DraftTree::from_json(here_value);
                merge_present(&mut rows[index], &here_tree, here_value);
            }
        }
        Some(rows[index].clone())
    } else {
        if let Some(here) = previous_here {
            rows.insert(0, here.clone());
        }
        previous_here.cloned()
    };
    let recent = |tree: &DraftTree| -> f64 {
        let users = occupancy
            .get(&tree.path)
            .and_then(|o| o.get("users"))
            .and_then(Value::as_array);
        let Some(users) = users else {
            return 0.0;
        };
        let mut maximum = 0.0_f64;
        for user in users {
            let updated = match user.get("updated") {
                None => f64::NAN,
                Some(Value::Null) => 0.0,
                Some(Value::Bool(flag)) => {
                    if *flag {
                        1.0
                    } else {
                        0.0
                    }
                }
                Some(Value::Number(number)) => number.as_f64().unwrap_or(f64::NAN),
                Some(Value::String(text)) => {
                    let trimmed = text.trim();
                    if trimmed.is_empty() {
                        0.0
                    } else {
                        trimmed.parse::<f64>().unwrap_or(f64::NAN)
                    }
                }
                Some(_) => f64::NAN,
            };
            if updated.is_nan() {
                return f64::NAN;
            }
            if updated > maximum {
                maximum = updated;
            }
        }
        maximum
    };
    rows.sort_by(|a, b| {
        b.main.cmp(&a.main).then_with(|| {
            let difference = recent(b) - recent(a);
            if difference.is_nan() {
                std::cmp::Ordering::Equal
            } else if difference > 0.0 {
                std::cmp::Ordering::Greater
            } else if difference < 0.0 {
                std::cmp::Ordering::Less
            } else {
                std::cmp::Ordering::Equal
            }
        })
    });
    *existing = rows.clone();
    SnapshotApply { rows, root }
}

/// Selection update after `applySnapshot` (`p.source`/`p.tree`/`p.invalidTree`/plan reset).
#[derive(Debug, Clone, PartialEq)]
pub struct SnapshotSelection {
    pub source: DraftTree,
    pub tree: DraftTree,
    pub invalid_tree: bool,
    pub reset_plan: bool,
}

fn row_present(rows: &[DraftTree], tree: &DraftTree) -> bool {
    rows.iter().any(|row| row.path == tree.path && row.identity == tree.identity)
}

/// Apply `applySnapshot`'s trailing selection rules against the merged rows and resolved root.
pub fn resolve_snapshot_selection(
    rows: &[DraftTree],
    root: &DraftTree,
    source: Option<&DraftTree>,
    tree: Option<&DraftTree>,
    invalid_tree: bool,
) -> SnapshotSelection {
    let mut source = source.cloned();
    let mut tree = tree.cloned();
    if tree.is_none() {
        source = Some(root.clone());
        tree = Some(root.clone());
    }
    let mut invalid = invalid_tree;
    if !source.as_ref().is_some_and(|row| row_present(rows, row)) {
        invalid = true;
        source = Some(root.clone());
    }
    let mut reset_plan = false;
    if !tree.as_ref().is_some_and(|row| row_present(rows, row)) {
        tree = source.clone();
        reset_plan = true;
    }
    SnapshotSelection {
        source: source.unwrap_or_else(|| root.clone()),
        tree: tree.unwrap_or_else(|| root.clone()),
        invalid_tree: invalid,
        reset_plan,
    }
}

/// `checkoutPlan`: `action` is `use`, `branch` or `worktree`.
pub fn checkout_plan(
    base_action: &str,
    manual_branch: bool,
    tree_branch: &str,
    creating: bool,
    directory: &str,
    branch: &str,
    from_parent: bool,
) -> Value {
    let action = if creating {
        "worktree"
    } else if manual_branch && branch != tree_branch {
        "branch"
    } else {
        base_action
    };
    match action {
        "worktree" => json!({
            "action": "worktree",
            "directory": directory,
            "branch": branch,
            "fromParent": from_parent,
        }),
        "branch" => json!({"action": "branch", "branch": branch}),
        _ => json!({"action": "use"}),
    }
}

/// Preview icons in `worktree-form.js` refresh(): worktree (formerly folder), gitbranch, bookmark.
pub const WORKTREE_FORM_ICONS: [(&str, &str); 3] =
    [("worktree", "worktree"), ("gitbranch", "gitbranch"), ("bookmark", "bookmark")];

/// Form suffix for a new worktree name (`worktree-form.js`): base prefix, next `-NN` suffix.
pub fn next_worktree_name(source_path: &str, reserved: &[String]) -> String {
    let prefix: String = base_name(source_path)
        .chars()
        .map(|c| if c.is_alphanumeric() || matches!(c, '_' | '.' | '-') { c } else { '-' })
        .collect();
    let mut highest = 0u32;
    for name in reserved {
        if let Some(rest) = name.strip_prefix(&format!("{prefix}-")) {
            if let Ok(n) = rest.parse::<u32>() {
                highest = highest.max(n);
            }
        }
    }
    format!("{prefix}-{:02}", highest + 1)
}

/// Remember a branch prefix, most recent first without duplicates.
pub fn remember_prefix(recent: &mut Vec<String>, prefix: &str) {
    if prefix.is_empty() {
        return;
    }
    recent.retain(|name| name != prefix);
    recent.insert(0, prefix.to_string());
}

/// Prefix suggestions for a typed query: recently used first, then common prefixes not in recent.
pub fn prefix_choices(recent: &[String], query: &str) -> Vec<(String, &'static str)> {
    let lower = query.to_lowercase();
    let mut out = Vec::new();
    for name in recent {
        if name.to_lowercase().starts_with(&lower) {
            out.push((name.clone(), "Recently used"));
        }
    }
    let seen: BTreeSet<&str> = recent.iter().map(String::as_str).collect();
    for name in COMMON_PREFIXES {
        if seen.contains(name) || !name.starts_with(&lower) {
            continue;
        }
        out.push((name.to_string(), "Common prefixes"));
    }
    out
}

/// Snapshot display tags for a worktree row (`drawTrees`): Main, occupancy count/status.
pub fn snapshot_tags(tree: &DraftTree, occupancy: Option<&Value>) -> String {
    let users = occupancy.and_then(|o| o.get("users")).and_then(Value::as_array);
    let busy = users
        .map(|list| list.iter().any(|u| u.get("running").and_then(Value::as_bool) == Some(true)))
        .unwrap_or(false);
    let mut tags = Vec::new();
    if tree.main {
        tags.push("Main".to_string());
    }
    if let Some(users) = users {
        let count = users.len();
        tags.push(format!("{count} chats · {}", if busy { "Running" } else { "Idle" }));
    } else {
        tags.push("Not refreshed".into());
    }
    tags.join(" · ")
}


/// A checkout row before activity ordering. `committed` is Unix seconds; invalid stamps sort last.
#[derive(Debug, Clone, PartialEq)]
pub struct ActivityRow {
    pub path: String,
    pub stamp: Option<f64>,
    pub current: bool,
    pub index: usize,
}

/// `valid(stamp)`: finite and within the JS Date range in milliseconds.
pub fn valid_stamp(stamp: f64) -> bool {
    stamp.is_finite() && stamp.abs() <= 8_640_000_000_000.0
}

/// `sorted(rows, data)`: current checkout first, then newest committed timestamp descending.
/// Rows with invalid dates share `-Infinity` and keep their original order.
pub fn sort_activity(rows: &[Value], project_view: bool, main: Option<&str>, root: Option<&str>) -> Vec<ActivityRow> {
    let mut items: Vec<ActivityRow> = rows
        .iter()
        .enumerate()
        .map(|(index, tree)| {
            let path = tree
                .get("path")
                .and_then(Value::as_str)
                .or_else(|| tree.get("worktree").and_then(Value::as_str))
                .unwrap_or("")
                .to_string();
            let stamp = tree.get("committed").and_then(Value::as_f64).filter(|s| valid_stamp(*s));
            let current_path = if project_view { main } else { root };
            let current = current_path.map(|p| p == path).unwrap_or(false);
            ActivityRow { path, stamp, current, index }
        })
        .collect();
    items.sort_by(|a, b| {
        b.current.cmp(&a.current).then_with(|| {
            let sa = a.stamp.unwrap_or(f64::NEG_INFINITY);
            let sb = b.stamp.unwrap_or(f64::NEG_INFINITY);
            sb.partial_cmp(&sa).unwrap_or(std::cmp::Ordering::Equal).then(a.index.cmp(&b.index))
        })
    });
    items
}

/// Relative-time bucket (`time`/`show`): nearest unit with `|delta| >= unit`, truncated toward zero.
/// `None` means the UI's "Just now" label.
pub fn relative_time_parts(delta_seconds: f64) -> Option<(i64, &'static str)> {
    const UNITS: [(f64, &str); 5] = [
        (31_536_000.0, "year"),
        (2_592_000.0, "month"),
        (86_400.0, "day"),
        (3_600.0, "hour"),
        (60.0, "minute"),
    ];
    UNITS
        .iter()
        .find(|(seconds, _)| delta_seconds.abs() >= *seconds)
        .map(|(seconds, unit)| ((delta_seconds / seconds).trunc() as i64, *unit))
}

/// `inheritedBranch`: starting from the current commit keeps the parent/current branch, otherwise
/// a matching bookmark or open branch ref supplies the branch name.
pub fn inherited_branch(start: &str, source: &Value) -> Option<String> {
    let node = source.get("node").and_then(Value::as_str).unwrap_or("");
    if start.is_empty() || start == "." || start == node {
        if let Some(parent) = source.get("parent_branch").and_then(Value::as_str).filter(|s| !s.is_empty()) {
            return Some(parent.to_string());
        }
        let new_branch = source.get("new_branch").and_then(Value::as_bool).unwrap_or(false);
        if !new_branch {
            if let Some(branch) = source.get("branch").and_then(Value::as_str).filter(|s| !s.is_empty()) {
                return Some(branch.to_string());
            }
        }
        return None;
    }
    let refs = source.get("refs")?;
    if let Some(bookmarks) = refs.get("bookmarks").and_then(Value::as_array) {
        if let Some(branch) = bookmarks
            .iter()
            .find(|b| b.get("bookmark").and_then(Value::as_str) == Some(start))
            .and_then(|b| b.get("branch"))
            .and_then(Value::as_str)
            .filter(|s| !s.is_empty())
        {
            return Some(branch.to_string());
        }
    }
    let branches = refs.get("branches").and_then(Value::as_array)?;
    branches
        .iter()
        .find(|b| {
            !js_truthy(b.get("closed"))
                && b.get("branch").and_then(Value::as_str) == Some(start)
        })
        .and_then(|b| b.get("branch"))
        .and_then(Value::as_str)
        .filter(|s| !s.is_empty())
        .map(str::to_string)
}

/// Build the submit options from the worktree/share form (`worktree-form.js`). Returns an error
/// when the branch and bookmark names collide.
pub fn worktree_form_options(
    hg: bool,
    source_node: &str,
    directory: &str,
    branch_value: &str,
    branch_read_only: bool,
    bookmark_value: Option<&str>,
    bookmark_read_only: bool,
    base_value: &str,
) -> Result<Value, String> {
    let dir = directory.trim();
    let name = if branch_read_only { "" } else { branch_value.trim() };
    let mark = match bookmark_value {
        Some(value) if !bookmark_read_only => value.trim(),
        _ => "",
    };
    if !name.is_empty() && name == mark {
        return Err("Choose different names for the branch and bookmark.".into());
    }
    let branch = if name.is_empty() { mark } else { name };
    let mut options = json!({"directory": dir, "branch": branch});
    if hg {
        let base = base_value.trim();
        options["vcs"] = json!("hg");
        options["base"] = json!(if base.is_empty() { source_node } else { base });
        options["mode"] = json!(if !name.is_empty() {
            "branch"
        } else if !mark.is_empty() {
            "bookmark"
        } else {
            "folder"
        });
        options["alsoBookmark"] = json!(if name.is_empty() { "" } else { mark });
    }
    Ok(options)
}


/// `hg-draft.js` `branchKey`: JSON `[kind, name, path]`; branches have no path suffix.
pub fn hg_key(kind: &str, name: &str, path: &str) -> String {
    if kind == "branch" {
        json!([kind, name, ""]).to_string()
    } else {
        json!([kind, name, path]).to_string()
    }
}

/// `validName` in `hg-draft.js`: 1–80 letters/numbers/`_` first, then letters/numbers/`_ . / -`,
/// rejecting all-digit names and the reserved Mercurial names `tip`, `null`, `wdir`.
pub fn valid_hg_bookmark_name(name: &str) -> bool {
    let chars: Vec<char> = name.chars().collect();
    if chars.is_empty() || chars.len() > 80 {
        return false;
    }
    let first = chars[0];
    if !(first.is_alphabetic() || first.is_numeric() || first == '_') {
        return false;
    }
    if !chars[1..]
        .iter()
        .all(|c| c.is_alphabetic() || c.is_numeric() || matches!(c, '_' | '.' | ' ' | '/' | '-'))
    {
        return false;
    }
    if name.chars().all(|c| c.is_ascii_digit()) || matches!(name, "tip" | "null" | "wdir") {
        return false;
    }
    true
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BookmarkStatus {
    pub value: String,
    pub available: Vec<String>,
    pub state: &'static str,
    pub reason: String,
}

/// `bookmarkStatus` in `hg-draft.js`. `refs` holds `{"bookmarks":[{"bookmark","branch"}]}`;
/// `branch_names` is the project branch list (`p.branches`) when loaded.
pub fn hg_bookmark_status(
    fresh: bool,
    branch: &str,
    tree_branch: &str,
    tree_bookmark: &str,
    refs: Option<&Value>,
    edits_bookmark: Option<&str>,
    branch_names: Option<&[String]>,
) -> BookmarkStatus {
    let using_branch = !fresh && branch == tree_branch;
    let value = match edits_bookmark {
        Some(edit) => edit.to_string(),
        None if using_branch => tree_bookmark.to_string(),
        None => String::new(),
    };
    let name = value.trim();
    let mut available: Vec<String> = Vec::new();
    let mut conflict_branch: Option<String> = None;
    if !fresh {
        if let Some(bookmarks) = refs
            .and_then(|r| r.get("bookmarks"))
            .and_then(Value::as_array)
        {
            for mark in bookmarks {
                let Some(bookmark) = mark.get("bookmark").and_then(Value::as_str) else {
                    continue;
                };
                let owner = if bookmark == tree_bookmark {
                    tree_branch
                } else {
                    mark.get("branch").and_then(Value::as_str).unwrap_or("")
                };
                if using_branch && owner == branch {
                    if !available.iter().any(|existing| existing == bookmark) {
                        available.push(bookmark.to_string());
                    }
                } else if bookmark == name {
                    conflict_branch = Some(owner.to_string());
                }
            }
        }
    }
    let result = |state, reason: String| BookmarkStatus {
        value: value.clone(),
        available: available.clone(),
        state,
        reason,
    };
    if name.is_empty() || available.iter().any(|existing| existing == name) {
        return result("", String::new());
    }
    if let Some(owner) = conflict_branch {
        let reason = if owner.is_empty() {
            "Name already in use.".to_string()
        } else {
            format!("Name already in use. Branch: {owner}")
        };
        return result("conflict", reason);
    }
    if branch == name || branch_names.is_some_and(|names| names.iter().any(|b| b == name)) {
        return result(
            "conflict",
            "Choose different names for the branch and bookmark.".to_string(),
        );
    }
    if valid_hg_bookmark_name(name) {
        result("new", String::new())
    } else {
        result("invalid", "Bookmark name: Invalid".to_string())
    }
}

/// `bookmarkPlan` in `hg-draft.js`: adjust a checkout plan for the edited bookmark field.
/// When `edits_bookmark` is `None` the plan is returned unchanged. `refs` is `tree.refs`.
pub fn hg_bookmark_plan(
    plan: &Value,
    tree_bookmark: &str,
    tree_node: &str,
    refs: Option<&Value>,
    edits_bookmark: Option<&str>,
) -> Value {
    let Some(raw) = edits_bookmark else {
        return plan.clone();
    };
    let name = raw.trim();
    if plan.get("action").and_then(Value::as_str) != Some("use") {
        if name.is_empty() {
            return plan.clone();
        }
        let mut next = plan.clone();
        next["newBookmark"] = json!(name);
        return next;
    }
    if name == tree_bookmark {
        return plan.clone();
    }
    if name.is_empty() {
        return json!({"action": "deactivate", "node": tree_node});
    }
    let mark_node = refs
        .and_then(|r| r.get("bookmarks"))
        .and_then(Value::as_array)
        .and_then(|bookmarks| {
            bookmarks.iter().find(|mark| {
                mark.get("bookmark").and_then(Value::as_str) == Some(name)
            })
        })
        .and_then(|mark| mark.get("node"))
        .cloned();
    match mark_node {
        Some(node) => json!({
            "action": "activate",
            "activateBookmark": name,
            "bookmarkNode": node,
            "node": tree_node,
        }),
        None => json!({"action": "bookmark", "newBookmark": name, "node": tree_node}),
    }
}

/// Merge one newline-delimited `/api/workbench/worktree-snapshot` part into the accumulated
/// snapshot (`worktree-snapshot.js` `run`). Returns the data that should be handed to the UI.
pub fn apply_snapshot_part(
    accumulated: Option<&Value>,
    part: Value,
    expected_project_key: &str,
) -> Result<Value, String> {
    if let Some(error) = part.get("error").and_then(Value::as_str).filter(|s| !s.is_empty()) {
        return Err(error.to_string());
    }
    let key = part.get("projectKey").and_then(Value::as_str).unwrap_or("");
    if key != expected_project_key {
        return Err("Project changed.".to_string());
    }
    if part.get("stage").and_then(Value::as_str) == Some("ref") {
        let mut next = accumulated.cloned().unwrap_or(Value::Null);
        if let Some(row) = part.get("row") {
            let path = row.get("path").cloned().unwrap_or(Value::Null);
            if let Some(rows) = next.get_mut("worktrees").and_then(Value::as_array_mut) {
                if let Some(slot) = rows.iter_mut().find(|w| w.get("path") == Some(&path)) {
                    *slot = row.clone();
                }
            }
        }
        return Ok(next);
    }
    Ok(part)
}

/// Whether the snapshot stream ended cleanly (`data?.stage === 'done'`).
pub fn snapshot_stream_done(data: Option<&Value>) -> bool {
    data.and_then(|d| d.get("stage"))
        .and_then(Value::as_str)
        == Some("done")
}

/// `watch` snapshot projection: keep the host's root/cwd and compute `worktree` from the new main.
pub fn snapshot_with_host_context(next: Value, host_root: &str, host_cwd: &str) -> Value {
    let is_worktree = js_truthy(next.get("main"))
        && next.get("main").and_then(Value::as_str) != Some(host_root);
    let mut result = next;
    if let Some(obj) = result.as_object_mut() {
        obj.insert("root".into(), json!(host_root));
        obj.insert("cwd".into(), json!(host_cwd));
        obj.insert("worktree".into(), json!(is_worktree));
    }
    result
}

/// Request body for the worktree snapshot refresh endpoint.
pub fn snapshot_request_body(
    session: Option<&str>,
    cwd: &str,
    discover: bool,
    project_key: &str,
) -> Value {
    let mut body = match session.filter(|id| !id.is_empty()) {
        Some(id) => json!({"session": id, "cwd": cwd}),
        None => json!({"folder": cwd}),
    };
    body["discover"] = json!(discover);
    body["projectKey"] = json!(project_key);
    body
}


/// `typedTarget` in `checkout-draft.js`: an empty value stays empty; Git accepts a known name;
/// Hg resolves a typed bookmark/branch label only when exactly one target carries that label.
/// `hg_targets` is the ordered list of `(key, bookmark_or_branch_label)`.
pub fn typed_target(value: &str, names: &[String], hg: bool, hg_targets: &[(String, String)]) -> Option<String> {
    if value.is_empty() {
        return Some(String::new());
    }
    if !hg {
        return names.iter().any(|name| name == value).then(|| value.to_string());
    }
    let matches: Vec<&(String, String)> = hg_targets.iter().filter(|(_, label)| label == value).collect();
    if matches.len() == 1 {
        Some(matches[0].0.clone())
    } else {
        None
    }
}

/// Pasting a complete branch name with a path moves the prefix into the shared prefix field and
/// leaves only its leaf (`edit` on the branch field). Typing a slash does not trigger this.
pub fn pasted_branch_parts(raw: &str, inserted: Option<&str>) -> Option<NameParts> {
    if inserted != Some(raw)
        || !raw.contains('/')
        || raw.starts_with('/')
        || raw.ends_with('/')
    {
        return None;
    }
    let parts = split_name(raw);
    if parts.prefix.is_empty() {
        None
    } else {
        Some(parts)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names_split_and_validate() {
        assert_eq!(full_name("feat", "x"), "feat/x");
        assert_eq!(split_name("feat/x/y"), NameParts { prefix: "feat/x".into(), leaf: "y".into() });
        assert_eq!(split_name("plain").prefix, "");
        assert_eq!(tree_name("/w/.worktrees/feat-a", "/w/.worktrees"), "feat-a");
        assert_eq!(tree_name("/other/name", "/w/.worktrees"), "name");
        assert_eq!(suggested_branch("feat/old", "/w/proj", "proj-fix", true).as_deref(), Some("old-fix"));
        assert_eq!(suggested_branch("feat/old", "/w/proj", "other", true).as_deref(), Some("other"));
        assert_eq!(suggested_branch("feat/old", "/w/proj", "other", false), None);
        assert_eq!(directory_status(false, "ok", 0, false, Some("child")).0, "new");
        assert_eq!(directory_status(true, ".git", 0, false, None).0, "invalid");
        assert_eq!(directory_status(true, "taken", 2, false, Some("child")).0, "conflict");
    }

    #[test]
    fn branch_rules_cover_conflicts() {
        let names = vec!["main".to_string(), "feat/a".to_string()];
        assert_eq!(branch_status("feat/a", &names, &[], false, true, &[]).0, "conflict");
        assert_eq!(branch_status("feat", &names, &[], false, true, &[]).0, "conflict");
        assert_eq!(branch_status("feat/b", &names, &[], false, true, &[]).0, "new");
        assert_eq!(branch_status("bad name", &names, &[], false, true, &[]).0, "invalid");
        assert_eq!(branch_status("HEAD", &names, &[], false, true, &[]).0, "invalid");
        assert_eq!(branch_status("locked", &names, &["locked".into()], false, true, &[]).0, "conflict");
        assert_eq!(branch_status("bm", &[], &[], true, false, &["bm".into()]).0, "conflict");
        assert_eq!(branch_status("bm", &[], &[], true, true, &["bm".into()]).0, "new");
        assert_eq!(branch_status("123", &[], &[], true, true, &[]).0, "invalid");
        assert_eq!(branch_status("tip", &[], &[], true, true, &[]).0, "invalid");
        assert_eq!(branch_status("feat name", &[], &[], true, true, &[]).0, "new");
        assert_eq!(branch_status(&"a".repeat(81), &[], &[], true, true, &[]).0, "invalid");
        assert!(valid_branch_name("a./b", false));
        assert!(valid_branch_name("foo.locker", false));
        assert!(!valid_branch_name("foo.lock/bar", false));
        assert!(!valid_branch_name("foo.lock", false));
        assert!(!valid_branch_name("a/.hidden", false));
        assert!(!valid_branch_name(&"a".repeat(201), false));
        assert!(valid_branch_name(&"a".repeat(200), false));
        assert!(valid_branch_name(&"界".repeat(200), false));
        assert!(!valid_branch_name(&"界".repeat(201), false));
        assert!(valid_branch_name(&"😀".repeat(100), false));
        assert!(!valid_branch_name(&"😀".repeat(101), false));
        assert!(valid_branch_name("feat name", true));
        assert!(!valid_branch_name("123", true));
        assert!(!valid_branch_name("tip", true));
        assert!(valid_branch_name("feat/a", true));
        assert!(!valid_branch_name(".dot", true));
    }

    #[test]
    fn snapshot_filters_sorts_and_merges() {
        let mut existing = vec![DraftTree {
            path: "/w".into(),
            branch: "main".into(),
            identity: Some("id-w".into()),
            ..Default::default()
        }];
        let here = DraftTree {
            path: "/w".into(),
            branch: "main".into(),
            identity: Some("id-w".into()),
            ..Default::default()
        };
        let data = json!({
            "root": "/w",
            "stage": "done",
            "worktrees": [
                {"path": "/w/.wt/a", "branch": "feat/a", "identity": "id-a"},
                {"path": "/w/.wt/b", "branch": "feat/b", "identity": "id-b", "main": true},
                {"path": "/w/.wt/bare", "bare": true, "identity": "x"},
                {"path": "/w/.wt/prunable", "prunable": true, "identity": "y"}
            ],
            "occupancy": {"/w/.wt/a": {"users": [{"updated": 5, "running": true}]}}
        });
        let applied = apply_snapshot(&mut existing, Some(&here), &data, false);
        assert_eq!(applied.rows.len(), 3);
        assert_eq!(applied.rows[0].path, "/w/.wt/b");
        assert_eq!(applied.rows[1].path, "/w/.wt/a");
        assert_eq!(applied.rows[2].path, "/w");
        assert_eq!(applied.root.as_ref().map(|r| r.path.as_str()), Some("/w"));
        let a = applied.rows.iter().find(|r| r.path == "/w/.wt/a").unwrap();
        assert_eq!(snapshot_tags(a, data.get("occupancy").and_then(|o| o.get("/w/.wt/a"))), "1 chats · Running");
    }

    #[test]
    fn snapshot_occupancy_sort_coerces_values_and_stops_on_nan_like_js_math_max() {
        let mut existing = vec![];
        let data = json!({
            "root": "/w",
            "worktrees": [
                {"path": "/w/.wt/a", "identity": "id-a"},
                {"path": "/w/.wt/b", "identity": "id-b"}
            ],
            "occupancy": {
                "/w/.wt/a": {"users": [{"updated": "10"}]},
                "/w/.wt/b": {"users": [{"updated": 5}]}
            }
        });
        let applied = apply_snapshot(&mut existing, None, &data, false);
        let paths: Vec<&str> = applied.rows.iter().map(|row| row.path.as_str()).collect();
        assert_eq!(paths, vec!["/w/.wt/a", "/w/.wt/b"]);

        let mut existing = vec![];
        let data = json!({
            "root": "/w",
            "worktrees": [
                {"path": "/w/.wt/a", "identity": "id-a"},
                {"path": "/w/.wt/b", "identity": "id-b"}
            ],
            "occupancy": {
                "/w/.wt/a": {"users": [{"updated": 1}, {}]},
                "/w/.wt/b": {"users": [{"updated": 5}]}
            }
        });
        let applied = apply_snapshot(&mut existing, None, &data, false);
        let paths: Vec<&str> = applied.rows.iter().map(|row| row.path.as_str()).collect();
        // NaN comparisons are treated as equal, so the incoming order is stable.
        assert_eq!(paths, vec!["/w/.wt/a", "/w/.wt/b"]);
    }

    #[test]
    fn snapshot_merge_keeps_absent_fields_and_applies_here_only_for_git() {
        let mut existing = vec![DraftTree {
            path: "/w".into(),
            branch: "old".into(),
            identity: Some("id-w".into()),
            main: true,
            needs_trust: true,
            error: Some("stale".into()),
            failed: Some("old fail".into()),
            extra: BTreeMap::from([("rev".to_string(), json!(3))]),
            ..Default::default()
        }];
        let data = json!({
            "root": "/w",
            "worktrees": [{"path": "/w", "branch": "patched", "identity": "id-w"}],
            "here": {"path": "/w", "branch": "here-branch"}
        });
        let applied = apply_snapshot(&mut existing, None, &data, false);
        let root = &applied.rows[0];
        assert_eq!(root.branch, "here-branch");
        assert!(root.main);
        assert!(root.needs_trust);
        assert_eq!(root.error, None);
        assert_eq!(root.failed.as_deref(), Some("old fail"));
        assert_eq!(root.extra.get("rev"), Some(&json!(3)));
        assert_eq!(applied.root.as_ref().map(|r| r.branch.as_str()), Some("here-branch"));
    }

    #[test]
    fn snapshot_hg_refs_invalidate_only_when_stage_finishes() {
        let old = DraftTree {
            path: "/w".into(),
            branch: "main".into(),
            node: "n1".into(),
            identity: Some("id-w".into()),
            refs: Some(json!({"bookmarks": []})),
            failed: Some("old".into()),
            ..Default::default()
        };
        let mut in_progress = vec![old.clone()];
        let paths = json!({
            "root": "/w", "stage": "paths",
            "worktrees": [{"path": "/w", "branch": "next", "node": "n2", "identity": "id-w"}]
        });
        let applied = apply_snapshot(&mut in_progress, None, &paths, true);
        assert_eq!(applied.rows[0].branch, "main");
        assert_eq!(applied.rows[0].node, "n1");
        assert!(applied.rows[0].refs.is_some());
        assert_eq!(applied.rows[0].failed.as_deref(), Some("old"));

        let mut done = vec![old.clone()];
        let finished = json!({
            "root": "/w", "stage": "done",
            "worktrees": [{"path": "/w", "branch": "next", "node": "n2", "identity": "id-w"}]
        });
        let applied = apply_snapshot(&mut done, None, &finished, true);
        assert_eq!(applied.rows[0].branch, "next");
        assert_eq!(applied.rows[0].node, "n2");
        assert_eq!(applied.rows[0].refs, None);
        assert_eq!(applied.rows[0].failed.as_deref(), Some(""));

        let mut git = vec![old];
        let no_stage = json!({
            "root": "/w",
            "worktrees": [{"path": "/w", "branch": "next", "node": "n2", "identity": "id-w"}]
        });
        let applied = apply_snapshot(&mut git, None, &no_stage, false);
        assert_eq!(applied.rows[0].branch, "next");
        assert!(applied.rows[0].refs.is_some());
        assert_eq!(applied.rows[0].failed.as_deref(), Some("old"));
    }

    #[test]
    fn snapshot_selection_marks_invalid_source_and_resets_dropped_tree() {
        let root = DraftTree { path: "/w".into(), identity: Some("id-w".into()), ..Default::default() };
        let a = DraftTree { path: "/w/a".into(), identity: Some("id-a".into()), ..Default::default() };
        let old = DraftTree { path: "/w/old".into(), identity: Some("id-old".into()), ..Default::default() };
        let rows = vec![root.clone(), a.clone()];
        let fresh = resolve_snapshot_selection(&rows, &root, None, None, false);
        assert_eq!(fresh.source, root);
        assert_eq!(fresh.tree, root);
        assert!(!fresh.invalid_tree);
        assert!(!fresh.reset_plan);

        let kept = resolve_snapshot_selection(&rows, &root, Some(&a), Some(&a), false);
        assert_eq!(kept.source, a);
        assert_eq!(kept.tree, a);

        let dropped_tree = resolve_snapshot_selection(&rows, &root, Some(&a), Some(&old), false);
        assert_eq!(dropped_tree.source, a);
        assert_eq!(dropped_tree.tree, a);
        assert!(!dropped_tree.invalid_tree);
        assert!(dropped_tree.reset_plan);

        let dropped_source = resolve_snapshot_selection(&rows, &root, Some(&old), Some(&a), false);
        assert_eq!(dropped_source.source, root);
        assert_eq!(dropped_source.tree, a);
        assert!(dropped_source.invalid_tree);
        assert!(!dropped_source.reset_plan);

        let dropped_both = resolve_snapshot_selection(&rows, &root, Some(&old), Some(&old), false);
        assert_eq!(dropped_both.source, root);
        assert_eq!(dropped_both.tree, root);
        assert!(dropped_both.invalid_tree);
        assert!(dropped_both.reset_plan);
    }

    #[test]
    fn plan_prefixes_and_form_names() {
        let plan = checkout_plan("use", false, "main", true, "feat-x", "feat/x", true);
        assert_eq!(plan["action"], "worktree");
        assert_eq!(plan["directory"], "feat-x");
        let hg_plan = checkout_plan("use", false, "main", true, "dir", "feat/x", false);
        assert_eq!(hg_plan["action"], "worktree");
        let hg_bookmark = hg_bookmark_plan(&hg_plan, "", "n0", None, Some("bm"));
        assert_eq!(hg_bookmark["action"], "worktree");
        assert_eq!(hg_bookmark["newBookmark"], "bm");
        let branch = checkout_plan("use", true, "main", false, "x", "feat/x", false);
        assert_eq!(branch, json!({"action": "branch", "branch": "feat/x"}));
        let use_plan = checkout_plan("use", true, "main", false, "x", "main", false);
        assert_eq!(use_plan, json!({"action": "use"}));
        let mut recent = vec!["fix".to_string()];
        remember_prefix(&mut recent, "feat");
        remember_prefix(&mut recent, "fix");
        assert_eq!(recent, vec!["fix", "feat"]);
        let choices = prefix_choices(&recent, "f");
        assert_eq!(choices[0], ("fix".to_string(), "Recently used"));
        assert!(choices.iter().any(|(name, _)| name == "feature"));
        assert_eq!(next_worktree_name("/w/proj name", &["proj-name-01".into()]), "proj-name-02");
    }

    #[test]
    fn checkout_activity_sorts_and_formats() {
        assert!(valid_stamp(1_700_000_000.0));
        assert!(!valid_stamp(f64::NAN));
        assert!(!valid_stamp(8_640_000_000_001.0));
        assert_eq!(relative_time_parts(45.0), None);
        assert_eq!(relative_time_parts(90.0), Some((1, "minute")));
        assert_eq!(relative_time_parts(-7200.0), Some((-2, "hour")));
        let rows = vec![
            json!({"path": "/w/.wt/old", "committed": 100}),
            json!({"path": "/w/.wt/new", "committed": 300}),
            json!({"worktree": "/w", "committed": 50}),
            json!({"path": "/w/.wt/bad", "committed": "bad"}),
        ];
        let sorted = sort_activity(&rows, false, Some("/project"), Some("/w"));
        let paths: Vec<&str> = sorted.iter().map(|r| r.path.as_str()).collect();
        assert_eq!(paths, vec!["/w", "/w/.wt/new", "/w/.wt/old", "/w/.wt/bad"]);
        let project = sort_activity(&rows, true, Some("/w"), Some("/ignored"));
        assert_eq!(project[0].path, "/w");
        assert!(project[0].current);
    }

    #[test]
    fn worktree_form_inherits_and_builds_hg_options() {
        let source = json!({
            "node": "abc123",
            "branch": "main",
            "new_branch": false,
            "parent_branch": "feat/parent",
            "bookmarks": [{"bookmark": "old"}],
            "refs": {
                "bookmarks": [{"bookmark": "bm", "branch": "feat/bm"}],
                "branches": [{"branch": "feat/open", "closed": false}, {"branch": "feat/closed", "closed": true}]
            }
        });
        assert_eq!(inherited_branch("", &source).as_deref(), Some("feat/parent"));
        assert_eq!(inherited_branch("abc123", &source).as_deref(), Some("feat/parent"));
        assert_eq!(inherited_branch("bm", &source).as_deref(), Some("feat/bm"));
        assert_eq!(inherited_branch("feat/open", &source).as_deref(), Some("feat/open"));
        assert_eq!(inherited_branch("feat/closed", &source), None);
        let truthy_closed = json!({
            "node": "abc123",
            "refs": {
                "branches": [
                    {"branch": "feat/num", "closed": 1},
                    {"branch": "feat/text", "closed": "false"},
                    {"branch": "feat/zero", "closed": 0},
                    {"branch": "feat/open"}
                ]
            }
        });
        assert_eq!(inherited_branch("feat/num", &truthy_closed), None);
        assert_eq!(inherited_branch("feat/text", &truthy_closed), None);
        assert_eq!(inherited_branch("feat/zero", &truthy_closed).as_deref(), Some("feat/zero"));
        assert_eq!(inherited_branch("feat/open", &truthy_closed).as_deref(), Some("feat/open"));
        let opts = worktree_form_options(true, "abc123", " dir ", "feat/x", false, Some("bm"), false, "")
            .unwrap();
        assert_eq!(opts["vcs"], "hg");
        assert_eq!(opts["base"], "abc123");
        assert_eq!(opts["mode"], "branch");
        assert_eq!(opts["alsoBookmark"], "bm");
        let folder = worktree_form_options(false, "abc", "dir", "", false, None, false, "").unwrap();
        assert_eq!(folder, json!({"directory": "dir", "branch": ""}));
        let bookmark = worktree_form_options(true, "abc", "dir", "", true, Some("bm"), false, "rev").unwrap();
        assert_eq!(bookmark["mode"], "bookmark");
        assert_eq!(bookmark["base"], "rev");
        let err = worktree_form_options(true, "abc", "dir", "same", false, Some("same"), false, "").unwrap_err();
        assert_eq!(err, "Choose different names for the branch and bookmark.");
    }

    #[test]
    fn hg_bookmark_names_status_and_plan() {
        assert!(valid_hg_bookmark_name("feat/x"));
        assert!(valid_hg_bookmark_name("书签_1"));
        assert!(!valid_hg_bookmark_name("123"));
        assert!(!valid_hg_bookmark_name("tip"));
        assert!(!valid_hg_bookmark_name("-bad"));
        assert!(!valid_hg_bookmark_name(""));
        assert_eq!(hg_key("branch", "main", "/ignored"), r#"["branch","main",""]"#);
        assert_eq!(hg_key("bookmark", "bm", "/w"), r#"["bookmark","bm","/w"]"#);
        let refs = json!({"bookmarks": [
            {"bookmark": "bm", "branch": "main", "node": "n1"},
            {"bookmark": "other", "branch": "side", "node": "n2"}
        ]});
        let in_branch = hg_bookmark_status(false, "main", "main", "bm", Some(&refs), None, None);
        assert_eq!(in_branch.value, "bm");
        assert_eq!(in_branch.available, vec!["bm"]);
        assert_eq!(in_branch.state, "");
        let conflict = hg_bookmark_status(false, "main", "main", "bm", Some(&refs), Some("other"), Some(&[]));
        assert_eq!(conflict.state, "conflict");
        assert_eq!(conflict.reason, "Name already in use. Branch: side");
        let same_as_branch = hg_bookmark_status(true, "main", "main", "bm", Some(&refs), Some("main"), None);
        assert_eq!(same_as_branch.state, "conflict");
        assert_eq!(same_as_branch.reason, "Choose different names for the branch and bookmark.");
        let invalid = hg_bookmark_status(true, "main", "main", "bm", Some(&refs), Some("999"), None);
        assert_eq!(invalid.state, "invalid");
        let (state, reason) = (invalid.state, invalid.reason);
        assert_eq!((state, reason.as_str()), ("invalid", "Bookmark name: Invalid"));
        let new = hg_bookmark_status(true, "main", "main", "bm", Some(&refs), Some("newbm"), None);
        assert_eq!(new.state, "new");

        let use_plan = json!({"action": "use"});
        assert_eq!(
            hg_bookmark_plan(&use_plan, "bm", "n0", Some(&refs), Some("")),
            json!({"action": "deactivate", "node": "n0"})
        );
        assert_eq!(
            hg_bookmark_plan(&use_plan, "bm", "n0", Some(&refs), Some("bm")),
            use_plan
        );
        assert_eq!(
            hg_bookmark_plan(&use_plan, "bm", "n0", Some(&refs), Some("other")),
            json!({"action": "activate", "activateBookmark": "other", "bookmarkNode": "n2", "node": "n0"})
        );
        assert_eq!(
            hg_bookmark_plan(&use_plan, "bm", "n0", Some(&refs), Some("fresh")),
            json!({"action": "bookmark", "newBookmark": "fresh", "node": "n0"})
        );
        let delete_plan = json!({"action": "delete"});
        assert_eq!(
            hg_bookmark_plan(&delete_plan, "bm", "n0", Some(&refs), Some("fresh")),
            json!({"action": "delete", "newBookmark": "fresh"})
        );
        assert_eq!(hg_bookmark_plan(&delete_plan, "bm", "n0", Some(&refs), None), delete_plan);
    }

    #[test]
    fn worktree_snapshot_stream_and_host_context() {
        let base = json!({
            "projectKey": "p1", "root": "/w", "cwd": "/w",
            "worktrees": [{"path": "/w", "branch": "main"}, {"path": "/w/x", "branch": "x"}]
        });
        let ref_row = json!({
            "projectKey": "p1", "stage": "ref",
            "row": {"path": "/w/x", "branch": "x", "node": "n2"}
        });
        let merged = apply_snapshot_part(Some(&base), ref_row, "p1").unwrap();
        assert_eq!(merged["worktrees"][1]["node"], "n2");
        assert_eq!(merged["worktrees"][0]["branch"], "main");
        assert_eq!(apply_snapshot_part(Some(&base), json!({"error": "boom"}), "p1"), Err("boom".into()));
        assert_eq!(
            apply_snapshot_part(Some(&base), json!({"projectKey": "p2"}), "p1"),
            Err("Project changed.".into())
        );
        assert!(!snapshot_stream_done(Some(&merged)));
        let done = apply_snapshot_part(Some(&merged), json!({"projectKey": "p1", "stage": "done"}), "p1")
            .unwrap();
        assert!(snapshot_stream_done(Some(&done)));
        assert!(!snapshot_stream_done(None));
        let host = snapshot_with_host_context(
            json!({"main": "/w", "stage": "done"}),
            "/w",
            "/w/x",
        );
        assert_eq!(host["root"], "/w");
        assert_eq!(host["cwd"], "/w/x");
        assert_eq!(host["worktree"], false);
        let child = snapshot_with_host_context(
            json!({"main": "/w/x"}),
            "/w",
            "/w/x",
        );
        assert_eq!(child["worktree"], true);
        let blank_main = snapshot_with_host_context(json!({"main": ""}), "/w", "/w/x");
        assert_eq!(blank_main["worktree"], false);
        let null_main = snapshot_with_host_context(json!({"main": null}), "/w", "/w/x");
        assert_eq!(null_main["worktree"], false);
        let body = snapshot_request_body(Some("s1"), "/w", true, "p1");
        assert_eq!(body, json!({"session": "s1", "cwd": "/w", "discover": true, "projectKey": "p1"}));
        let folder = snapshot_request_body(None, "/w", false, "p2");
        assert_eq!(folder, json!({"folder": "/w", "discover": false, "projectKey": "p2"}));
        let empty_session = snapshot_request_body(Some(""), "/w", false, "p3");
        assert_eq!(empty_session, json!({"folder": "/w", "discover": false, "projectKey": "p3"}));
    }

    #[test]
    fn typed_target_and_pasted_branch_prefix() {
        let names = vec!["main".to_string()];
        assert_eq!(typed_target("", &names, false, &[]).as_deref(), Some(""));
        assert_eq!(typed_target("main", &names, false, &[]).as_deref(), Some("main"));
        assert_eq!(typed_target("other", &names, false, &[]), None);
        let targets = vec![
            ("branch-key".to_string(), "main".to_string()),
            ("bookmark-key".to_string(), "main".to_string()),
            ("one-key".to_string(), "solo".to_string()),
        ];
        assert_eq!(typed_target("main", &names, true, &targets), None);
        assert_eq!(typed_target("solo", &names, true, &targets).as_deref(), Some("one-key"));
        let pasted = pasted_branch_parts("feat/login", Some("feat/login")).unwrap();
        assert_eq!(pasted, NameParts { prefix: "feat".into(), leaf: "login".into() });
        assert_eq!(pasted_branch_parts("feat/login", None), None);
        assert_eq!(pasted_branch_parts("/login", Some("/login")), None);
        assert_eq!(pasted_branch_parts("login/", Some("login/")), None);
        assert_eq!(pasted_branch_parts("login", Some("login")), None);
    }

    #[test]
    fn worktree_form_preview_icons_use_worktree_glyph() {
        assert_eq!(WORKTREE_FORM_ICONS[0], ("worktree", "worktree"));
    }
}
