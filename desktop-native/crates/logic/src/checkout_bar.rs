//! Pure display-selection rules of `web/checkout-bar.js`: reference labels, current checkout
//! selection, branch mismatch warning and the branch picker rows.

use serde_json::Value;
use std::collections::BTreeSet;

fn truthy_string(value: Option<&Value>) -> bool {
    match value {
        Some(Value::String(s)) => !s.is_empty(),
        Some(Value::Bool(b)) => *b,
        Some(Value::Number(n)) => n.as_f64().is_some_and(|v| v != 0.0),
        Some(Value::Null) | None => false,
        Some(_) => true,
    }
}

/// `refLabel` tooltip: `Bookmark: name` / `Branch: name`.
pub fn ref_title(name: &str, bookmark: bool) -> String {
    format!("{}: {name}", if bookmark { "Bookmark" } else { "Branch" })
}

/// Display label for an empty branch in the bar summary.
pub fn branch_display(branch: &str) -> &str {
    if branch.is_empty() {
        "Detached HEAD"
    } else {
        branch
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SelectedRef {
    pub label: String,
    pub bookmark: Option<String>,
    pub bookmark_title: Option<String>,
}

/// `selectedRef(s)`: Hg errors show "Hg unavailable"; empty Hg branches show "Hg Share", empty Git
/// branches show "Detached HEAD". Only an Hg checkout without error carries its active bookmark.
pub fn selected_ref(summary: &Value) -> SelectedRef {
    let hg = summary.get("vcs").and_then(Value::as_str) == Some("hg");
    let failed = truthy_string(summary.get("error"));
    let branch = summary.get("branch").and_then(Value::as_str).unwrap_or("");
    let label = if failed {
        "Hg unavailable".to_string()
    } else if !branch.is_empty() {
        branch.to_string()
    } else if hg {
        "Hg Share".to_string()
    } else {
        "Detached HEAD".to_string()
    };
    let bookmark = if hg && !failed {
        summary
            .get("bookmark")
            .and_then(Value::as_str)
            .filter(|name| !name.is_empty())
            .map(str::to_string)
    } else {
        None
    };
    let bookmark_title = bookmark.as_deref().map(|name| ref_title(name, true));
    SelectedRef { label, bookmark, bookmark_title }
}

/// Warning tooltip when the checked-out branch differs from the conversation's branch.
pub fn branch_mismatch_title(expected: &str, actual: &str) -> Option<String> {
    if expected == actual {
        return None;
    }
    Some(format!(
        "Branch mismatch. Conversation: {}\nCurrent: {}",
        branch_display(expected),
        branch_display(actual)
    ))
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BranchMenuModel {
    pub comparison: bool,
    pub assigned_branch: Option<String>,
    pub heading_label: String,
    pub heading_bookmark: Option<String>,
    pub bookmarks: Vec<String>,
    pub branches: Vec<String>,
}

/// `branchMenu` row computation. `summary` is the checkout summary (`vcs`, `branch`, `bookmark`,
/// `assigned_branch`, `node`, `refs`, `branches`, `error`, `changes`).
pub fn branch_menu(summary: &Value) -> BranchMenuModel {
    let hg = summary.get("vcs").and_then(Value::as_str) == Some("hg");
    let branch = summary.get("branch").and_then(Value::as_str).unwrap_or("");
    let bookmarks: Vec<String> = if hg {
        summary
            .get("refs")
            .and_then(|r| r.get("bookmarks"))
            .and_then(Value::as_array)
            .map(|rows| {
                rows.iter()
                    .filter_map(|row| row.get("bookmark").and_then(Value::as_str).map(str::to_string))
                    .collect()
            })
            .unwrap_or_default()
    } else {
        Vec::new()
    };
    let taken: BTreeSet<&str> = bookmarks.iter().map(String::as_str).collect();
    let mut branches: Vec<String> = if hg {
        summary
            .get("refs")
            .and_then(|r| r.get("branches"))
            .and_then(Value::as_array)
            .map(|rows| {
                rows.iter()
                    .filter(|row| !truthy_string(row.get("closed")))
                    .filter(|row| row.get("node") != summary.get("node"))
                    .filter_map(|row| row.get("branch").and_then(Value::as_str))
                    .filter(|name| !taken.contains(name))
                    .map(str::to_string)
                    .collect()
            })
            .unwrap_or_default()
    } else {
        summary
            .get("branches")
            .and_then(Value::as_array)
            .map(|rows| {
                rows.iter()
                    .filter_map(Value::as_str)
                    .filter(|name| *name != branch)
                    .map(str::to_string)
                    .collect()
            })
            .unwrap_or_default()
    };
    let assigned = summary
        .get("assigned_branch")
        .filter(|value| !value.is_null())
        .and_then(Value::as_str)
        .map(str::to_string);
    let comparison = assigned.as_deref().is_some_and(|name| name != branch);
    let mut heading_label = String::new();
    let mut heading_bookmark = None;
    if comparison {
        if let Some(name) = &assigned {
            branches.retain(|branch_name| branch_name != name && branch_name != branch);
        }
    } else {
        let selected = selected_ref(summary);
        heading_label = selected.label;
        heading_bookmark = selected.bookmark;
    }
    let current_bookmark = summary.get("bookmark").and_then(Value::as_str).unwrap_or("");
    let bookmarks = bookmarks
        .into_iter()
        .filter(|name| name != current_bookmark)
        .collect();
    BranchMenuModel {
        comparison,
        assigned_branch: assigned,
        heading_label,
        heading_bookmark,
        bookmarks,
        branches,
    }
}

/// Picker selection kind for a bookmark vs branch row.
pub fn choice_kind(bookmark: bool) -> &'static str {
    if bookmark { "bookmark" } else { "branch" }
}

/// Mismatch-check state stored on the bar (`shown` in `drawBranch`): `actual: None` mirrors
/// JavaScript `null`, set for a preview or before the live branch check returns.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ShownBranch {
    pub key: String,
    pub branch: String,
    pub actual: Option<String>,
    pub title: String,
}

/// Visible chips rendered by `drawBranch(s, previous)`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BranchBar {
    pub hidden: bool,
    pub tree_label: String,
    pub tree_title: String,
    pub branch_label: String,
    pub branch_title: String,
    pub branch_bookmark: Option<String>,
    pub branch_warning: bool,
    pub mismatch: bool,
    pub shown: Option<ShownBranch>,
}

fn value_text(value: Option<&Value>) -> String {
    match value {
        Some(Value::String(text)) => text.clone(),
        Some(Value::Bool(flag)) => flag.to_string(),
        Some(Value::Number(number)) => number.to_string(),
        _ => String::new(),
    }
}

/// `drawBranch` in `checkout-bar.js`: compute the tree/branch chip labels, bookmark suffix, branch
/// error or mismatch title, and the `shown` record reused when the same place and branch redraw.
pub fn branch_bar(
    summary: &Value,
    session_active: bool,
    place_key: &str,
    previous: Option<&ShownBranch>,
) -> BranchBar {
    let hidden = !truthy_string(summary.get("repo")) || !session_active;
    if hidden {
        return BranchBar {
            hidden: true,
            tree_label: String::new(),
            tree_title: String::new(),
            branch_label: String::new(),
            branch_title: String::new(),
            branch_bookmark: None,
            branch_warning: false,
            mismatch: false,
            shown: None,
        };
    }
    let hg = summary.get("vcs").and_then(Value::as_str) == Some("hg");
    let branch_value = summary.get("branch");
    let branch_is_string = branch_value.is_some_and(Value::is_string);
    let branch = branch_value.and_then(Value::as_str).unwrap_or("");
    let assigned = match summary.get("assigned_branch") {
        None | Some(Value::Null) => branch.to_string(),
        Some(value) => value.as_str().unwrap_or("").to_string(),
    };
    let assigned_matches_branch = match summary.get("assigned_branch") {
        None | Some(Value::Null) => true,
        Some(value) => value.as_str() == Some(branch),
    };
    let failed = truthy_string(summary.get("error"));
    let label = if failed {
        "Hg unavailable".to_string()
    } else if !assigned.is_empty() {
        assigned.clone()
    } else if hg {
        "Hg Share".to_string()
    } else {
        "Detached HEAD".to_string()
    };
    let active_bookmark = if hg && !failed {
        summary
            .get("bookmark")
            .and_then(Value::as_str)
            .filter(|name| !name.is_empty())
            .map(str::to_string)
    } else {
        None
    };
    let branch_bookmark = if assigned_matches_branch { active_bookmark } else { None };
    let mut branch_title = if failed {
        value_text(summary.get("error"))
    } else {
        let mut title = format!("Branch: {label}");
        if let Some(bookmark) = &branch_bookmark {
            title.push_str(&format!(" · Bookmark: {bookmark}"));
        }
        title
    };
    let root = summary.get("root").and_then(Value::as_str).unwrap_or("");
    let tree_label = crate::checkout::base_name(root);
    let mut branch_label = label;
    let mut branch_warning = false;
    let mut mismatch = false;
    let mut shown = None;
    if truthy_string(summary.get("branch_error")) {
        branch_label = "Invalid branch settings".to_string();
        branch_title = value_text(summary.get("branch_error"));
        branch_warning = true;
    } else if !failed && branch_is_string {
        let mut record = match previous {
            Some(prev) if prev.key == place_key && prev.branch == assigned => prev.clone(),
            _ => ShownBranch {
                key: place_key.to_string(),
                branch: assigned.clone(),
                actual: if truthy_string(summary.get("preview")) {
                    None
                } else {
                    Some(branch.to_string())
                },
                title: String::new(),
            },
        };
        record.title = branch_title.clone();
        if let Some(actual) = record.actual.as_deref() {
            if actual != assigned {
                branch_title = branch_mismatch_title(&assigned, actual).unwrap_or(branch_title);
                mismatch = true;
            }
        }
        shown = Some(record);
    }
    let branch_bookmark = if branch_warning { None } else { branch_bookmark };
    BranchBar {
        hidden: false,
        tree_label,
        tree_title: root.to_string(),
        branch_label,
        branch_title,
        branch_bookmark,
        branch_warning,
        mismatch,
        shown,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn labels_and_selected_ref_cover_git_hg_and_error() {
        assert_eq!(ref_title("main", false), "Branch: main");
        assert_eq!(ref_title("bm", true), "Bookmark: bm");
        assert_eq!(branch_display(""), "Detached HEAD");
        let git = selected_ref(&json!({"vcs": "git", "branch": "main", "bookmark": "bm"}));
        assert_eq!(git.label, "main");
        assert_eq!(git.bookmark, None);
        let detached = selected_ref(&json!({"vcs": "git", "branch": ""}));
        assert_eq!(detached.label, "Detached HEAD");
        let hg = selected_ref(&json!({"vcs": "hg", "branch": "main", "bookmark": "bm"}));
        assert_eq!(hg.label, "main");
        assert_eq!(hg.bookmark.as_deref(), Some("bm"));
        assert_eq!(hg.bookmark_title.as_deref(), Some("Bookmark: bm"));
        let share = selected_ref(&json!({"vcs": "hg", "branch": ""}));
        assert_eq!(share.label, "Hg Share");
        let failed = selected_ref(&json!({"vcs": "hg", "branch": "main", "bookmark": "bm", "error": "boom"}));
        assert_eq!(failed.label, "Hg unavailable");
        assert_eq!(failed.bookmark, None);
    }

    #[test]
    fn mismatch_titles_use_detached_placeholder() {
        assert_eq!(branch_mismatch_title("main", "main"), None);
        assert_eq!(
            branch_mismatch_title("main", "").as_deref(),
            Some("Branch mismatch. Conversation: main\nCurrent: Detached HEAD")
        );
        assert_eq!(
            branch_mismatch_title("", "side").as_deref(),
            Some("Branch mismatch. Conversation: Detached HEAD\nCurrent: side")
        );
    }

    #[test]
    fn branch_bar_renders_chips_reuses_live_check_and_reports_errors() {
        let hidden = branch_bar(&json!({"vcs": "git", "repo": "", "root": "/w"}), true, "k", None);
        assert!(hidden.hidden);
        assert_eq!(hidden.branch_label, "");
        let no_session = branch_bar(&json!({"vcs": "git", "repo": "/w", "root": "/w"}), false, "k", None);
        assert!(no_session.hidden);

        let hg = json!({
            "vcs": "hg", "repo": "/w", "root": "/w/.worktrees/a", "branch": "main",
            "bookmark": "bm", "refs": {"bookmarks": [], "branches": []}
        });
        let normal = branch_bar(&hg, true, "k", None);
        assert!(!normal.hidden);
        assert_eq!(normal.tree_label, "a");
        assert_eq!(normal.tree_title, "/w/.worktrees/a");
        assert_eq!(normal.branch_label, "main");
        assert_eq!(normal.branch_title, "Branch: main · Bookmark: bm");
        assert_eq!(normal.branch_bookmark.as_deref(), Some("bm"));
        assert!(!normal.branch_warning);
        assert!(!normal.mismatch);
        let shown = normal.shown.clone().unwrap();
        assert_eq!(shown.actual.as_deref(), Some("main"));
        assert_eq!(shown.title, "Branch: main · Bookmark: bm");

        let assigned = json!({
            "vcs": "hg", "repo": "/w", "root": "/w", "branch": "main",
            "assigned_branch": "feat", "bookmark": "bm"
        });
        let mismatch = branch_bar(&assigned, true, "k", None);
        assert_eq!(mismatch.branch_label, "feat");
        assert_eq!(mismatch.branch_title, "Branch mismatch. Conversation: feat\nCurrent: main");
        assert_eq!(mismatch.branch_bookmark, None);
        assert!(mismatch.mismatch);
        assert_eq!(mismatch.shown.as_ref().and_then(|shown| shown.actual.as_deref()), Some("main"));

        let preview = json!({"vcs": "git", "repo": "/w", "root": "/w", "branch": "main", "preview": true});
        let preview_bar = branch_bar(&preview, true, "k", None);
        assert_eq!(preview_bar.branch_title, "Branch: main");
        assert!(!preview_bar.mismatch);
        let preview_shown = preview_bar.shown.clone().unwrap();
        assert_eq!(preview_shown.actual, None);

        let previous = ShownBranch {
            key: "k".into(),
            branch: "main".into(),
            actual: Some("other".into()),
            title: "old".into(),
        };
        let reused = branch_bar(&preview, true, "k", Some(&previous));
        assert_eq!(reused.shown, Some(ShownBranch { title: "Branch: main".into(), ..previous.clone() }));
        assert!(reused.mismatch);
        assert_eq!(reused.branch_title, "Branch mismatch. Conversation: main\nCurrent: other");
        let live = json!({"vcs": "git", "repo": "/w", "root": "/w", "branch": "main"});
        let other_place = branch_bar(&live, true, "other", Some(&previous));
        assert_eq!(other_place.shown.and_then(|shown| shown.actual), Some("main".into()));

        let invalid = json!({
            "vcs": "git", "repo": "/w", "root": "/w", "branch": "main",
            "branch_error": "bad branch settings"
        });
        let invalid_bar = branch_bar(&invalid, true, "k", None);
        assert_eq!(invalid_bar.branch_label, "Invalid branch settings");
        assert_eq!(invalid_bar.branch_title, "bad branch settings");
        assert!(invalid_bar.branch_warning);
        assert_eq!(invalid_bar.shown, None);

        let failed = json!({
            "vcs": "hg", "repo": "/w", "root": "/w", "branch": "main",
            "bookmark": "bm", "error": "boom"
        });
        let failed_bar = branch_bar(&failed, true, "k", None);
        assert_eq!(failed_bar.branch_label, "Hg unavailable");
        assert_eq!(failed_bar.branch_title, "boom");
        assert_eq!(failed_bar.branch_bookmark, None);
        assert_eq!(failed_bar.shown, None);
    }

    #[test]
    fn branch_menu_filters_bookmarks_and_branches() {
        let hg = json!({
            "vcs": "hg", "branch": "main", "bookmark": "active", "node": "n0",
            "refs": {
                "bookmarks": [{"bookmark": "active"}, {"bookmark": "other"}],
                "branches": [
                    {"branch": "main", "node": "n0", "closed": false},
                    {"branch": "same-parent", "node": "n0"},
                    {"branch": "closed", "node": "n1", "closed": true},
                    {"branch": "other", "node": "n2"},
                    {"branch": "side", "node": "n3", "closed": false}
                ]
            }
        });
        let menu = branch_menu(&hg);
        assert!(!menu.comparison);
        assert_eq!(menu.heading_label, "main");
        assert_eq!(menu.heading_bookmark.as_deref(), Some("active"));
        assert_eq!(menu.bookmarks, vec!["other"]);
        assert_eq!(menu.branches, vec!["side"]);
        let assigned = json!({
            "vcs": "git", "branch": "main", "assigned_branch": "feat", "error": "bad",
            "branches": ["main", "feat", "other"]
        });
        let menu = branch_menu(&assigned);
        assert!(menu.comparison);
        assert_eq!(menu.assigned_branch.as_deref(), Some("feat"));
        assert_eq!(menu.branches, vec!["other"]);
        let git = branch_menu(&json!({"vcs": "git", "branch": "main", "branches": ["main", "dev"]}));
        assert!(!git.comparison);
        assert_eq!(git.heading_label, "main");
        assert_eq!(git.branches, vec!["dev"]);
        assert_eq!(choice_kind(true), "bookmark");
        assert_eq!(choice_kind(false), "branch");
    }
}
