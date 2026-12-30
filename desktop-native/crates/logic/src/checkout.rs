//! New-conversation checkout draft: worktree naming, validation, snapshot merging, branch prefixes
//! and plan output. Mirrors the pure rules of `web/checkout-draft.js`, `web/branch-prefix.js` and
//! `web/worktree-form.js`.

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::collections::BTreeSet;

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
    #[serde(default)]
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
}

impl DraftTree {
    pub fn from_json(value: &Value) -> Self {
        serde_json::from_value(value.clone()).unwrap_or_default()
    }

    pub fn disabled(&self) -> bool {
        self.identity.is_none() || (self.unregistered && !self.selectable && !self.needs_trust)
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
pub fn suggested_branch(source_branch: &str, source_path: &str, directory: &str, editing_directory: bool) -> Option<String> {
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

/// Valid branch name (Git rules; Mercurial names use the generic identifier subset).
pub fn valid_branch_name(reference: &str, hg: bool) -> bool {
    if reference.is_empty() || reference.len() > 200 {
        return false;
    }
    if hg {
        return reference
            .chars()
            .all(|c| c.is_alphanumeric() || matches!(c, '_' | '.' | '-' | '/'))
            && !reference.starts_with('/')
            && !reference.ends_with('/')
            && !reference.contains("//");
    }
    if reference.starts_with('-')
        || reference == "HEAD"
        || reference.chars().any(|c| (c as u32) <= 0x20 || c as u32 == 0x7f || "~^:?*[\\".contains(c))
        || reference.contains("..")
        || reference.contains("@{")
        || reference.contains("//")
        || reference.ends_with('.')
        || reference.ends_with('/')
        || reference.starts_with('/')
        || reference.contains(".lock")
        || reference.split('/').any(|part| part.starts_with('.') || part.ends_with('.'))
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
    if valid_branch_name(reference, hg) {
        ("new", "")
    } else {
        ("invalid", "Invalid branch name.")
    }
}

/// Merge a live worktree snapshot into the draft (`applySnapshot`).
pub fn apply_snapshot(existing: &mut Vec<DraftTree>, data: &Value) -> Vec<DraftTree> {
    let occupancy = data.get("occupancy").cloned().unwrap_or_else(|| json!({}));
    let incoming: Vec<DraftTree> = data
        .get("worktrees")
        .and_then(Value::as_array)
        .map(|rows| rows.iter().map(DraftTree::from_json).collect())
        .unwrap_or_default();
    let stage = data.get("stage").and_then(Value::as_str).unwrap_or("done");
    let mut by_path: std::collections::BTreeMap<String, DraftTree> = existing
        .iter()
        .cloned()
        .map(|tree| (tree.path.clone(), tree))
        .collect();
    let mut rows = Vec::new();
    for tree in incoming.into_iter().filter(|t| !t.bare && !t.prunable) {
        let mut merged = match by_path.get(&tree.path) {
            Some(old) if old.identity == tree.identity => {
                let mut value = old.clone();
                let switched = old.bookmark != tree.bookmark || old.branch != tree.branch;
                let changed_refs = old.refs.is_some()
                    && (old.node != tree.node || switched);
                if changed_refs && (stage == "done" || stage.is_empty()) {
                    value.refs = None;
                    value.failed = None;
                }
                if old.refs.is_some() && !stage.is_empty() && stage != "done" {
                    rows.push(value);
                    continue;
                }
                value.error = None;
                value
            }
            _ => tree.clone(),
        };
        merged.path = tree.path;
        merged.branch = tree.branch;
        merged.bookmark = tree.bookmark;
        merged.node = tree.node;
        merged.identity = tree.identity;
        merged.main = tree.main;
        merged.bare = tree.bare;
        merged.prunable = tree.prunable;
        merged.needs_trust = tree.needs_trust;
        merged.unregistered = tree.unregistered;
        merged.selectable = tree.selectable;
        if let Some(refs) = tree.refs {
            merged.refs = Some(refs);
        }
        rows.push(merged);
    }
    let root_path = data.get("root").and_then(Value::as_str).unwrap_or("");
    let has_root = rows.iter().any(|row| row.path == root_path);
    if !has_root {
        if let Some(here) = data.get("here").filter(|h| !h.is_null()) {
            rows.push(DraftTree::from_json(here));
        } else if let Some(root) = by_path.get(root_path) {
            rows.push(root.clone());
        }
    } else if let Some(here) = data.get("here").filter(|h| !h.is_null()) {
        if let Some(root) = rows.iter_mut().find(|row| row.path == root_path) {
            let here_tree = DraftTree::from_json(here);
            root.branch = here_tree.branch;
            root.bookmark = here_tree.bookmark;
            root.node = here_tree.node;
        }
    }
    let recent = |tree: &DraftTree| -> f64 {
        occupancy
            .get(&tree.path)
            .and_then(|o| o.get("users"))
            .and_then(Value::as_array)
            .map(|users| {
                users
                    .iter()
                    .filter_map(|u| u.get("updated").and_then(Value::as_f64))
                    .fold(0.0f64, f64::max)
            })
            .unwrap_or(0.0)
    };
    rows.sort_by(|a, b| {
        b.main
            .cmp(&a.main)
            .then_with(|| recent(b).partial_cmp(&recent(a)).unwrap_or(std::cmp::Ordering::Equal))
    });
    *existing = rows.clone();
    rows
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
    hg: bool,
) -> Value {
    let action = if creating {
        "worktree"
    } else if manual_branch && branch != tree_branch {
        "branch"
    } else {
        base_action
    };
    match action {
        "worktree" => {
            let mut body = json!({
                "action": "worktree",
                "directory": directory,
                "branch": branch,
                "fromParent": from_parent,
            });
            if hg {
                body["action"] = json!("share");
            }
            body
        }
        "branch" => json!({"action": "branch", "branch": branch}),
        _ => json!({"action": "use"}),
    }
}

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
    }

    #[test]
    fn snapshot_filters_sorts_and_merges() {
        let mut existing = vec![DraftTree {
            path: "/w".into(),
            branch: "main".into(),
            identity: Some("id-w".into()),
            main: true,
            ..Default::default()
        }];
        let data = json!({
            "root": "/w",
            "stage": "done",
            "worktrees": [
                {"path": "/w/.wt/a", "branch": "feat/a", "identity": "id-a"},
                {"path": "/w/.wt/b", "branch": "feat/b", "identity": "id-b", "main": true},
                {"path": "/w/.wt/bare", "bare": true, "identity": "x"}
            ],
            "occupancy": {"/w/.wt/a": {"users": [{"updated": 5, "running": true}]}}
        });
        let rows = apply_snapshot(&mut existing, &data);
        assert_eq!(rows.len(), 3);
        assert_eq!(rows[0].path, "/w/.wt/b");
        let a = rows.iter().find(|r| r.path == "/w/.wt/a").unwrap();
        assert_eq!(snapshot_tags(a, data.get("occupancy").and_then(|o| o.get("/w/.wt/a"))), "1 chats · Running");
        assert!(rows.iter().any(|r| r.path == "/w"));
    }

    #[test]
    fn plan_prefixes_and_form_names() {
        let plan = checkout_plan("use", false, "main", true, "feat-x", "feat/x", true, false);
        assert_eq!(plan["action"], "worktree");
        assert_eq!(plan["directory"], "feat-x");
        let branch = checkout_plan("use", true, "main", false, "x", "feat/x", false, false);
        assert_eq!(branch, json!({"action": "branch", "branch": "feat/x"}));
        let use_plan = checkout_plan("use", true, "main", false, "x", "main", false, false);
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
}
