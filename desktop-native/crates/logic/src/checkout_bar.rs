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
