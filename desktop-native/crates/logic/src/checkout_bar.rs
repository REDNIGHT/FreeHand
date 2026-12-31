//! Pure display-selection rules of `web/checkout-bar.js`: reference labels, current checkout
//! selection, branch mismatch warning and the branch picker rows.

use serde_json::{Map, Value};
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
/// JavaScript `null`, set for a preview or before the live branch check returns. `checking`
/// holds the unique token of an in-flight `checkBranch` request (mirroring the JS boolean
/// `target.checking` flag, with an id so settling an older request cannot clear a newer one).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ShownBranch {
    pub key: String,
    pub branch: String,
    pub actual: Option<String>,
    pub title: String,
    pub checking: Option<u64>,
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
                checking: None,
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

/// `branchMenu` rows(s): bookmarks first (current bookmark already excluded by `branch_menu`),
/// then branches; each row selects a bookmark or branch by name.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BranchMenuRow {
    pub title: String,
    pub bookmark: bool,
}

pub fn branch_menu_rows(menu: &BranchMenuModel) -> Vec<BranchMenuRow> {
    menu.bookmarks
        .iter()
        .map(|name| BranchMenuRow { title: name.clone(), bookmark: true })
        .chain(menu.branches.iter().map(|name| BranchMenuRow { title: name.clone(), bookmark: false }))
        .collect()
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BranchComparisonAction {
    pub action: &'static str,
    pub text: &'static str,
    pub hint: &'static str,
    pub name: String,
    pub aria_label: String,
}

/// `branchComparison(s, select)` in `checkout-bar.js`: when the conversation's assigned branch
/// differs from the checked-out branch, the menu heading shows both sides and offers switching
/// the working directory back or adopting the checked-out branch for this conversation only.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BranchComparison {
    pub assigned_branch: String,
    pub checked_out: String,
    pub assigned_label: String,
    pub checked_out_label: String,
    pub switch_back: Option<BranchComparisonAction>,
    pub adopt: Option<BranchComparisonAction>,
}

pub fn branch_comparison(summary: &Value) -> Option<BranchComparison> {
    let assigned_value = summary.get("assigned_branch")?;
    if assigned_value.is_null() {
        return None;
    }
    let branch_value = summary.get("branch");
    let same = matches!(
        (assigned_value, branch_value),
        (Value::String(assigned), Some(Value::String(branch))) if assigned == branch
    );
    if same {
        return None;
    }
    let assigned_branch = assigned_value
        .as_str()
        .map(str::to_string)
        .unwrap_or_else(|| value_text(Some(assigned_value)));
    let checked_out = branch_value
        .map(|value| value.as_str().map(str::to_string).unwrap_or_else(|| value_text(Some(value))))
        .unwrap_or_default();
    let switch_back = truthy_string(summary.get("assigned_branch")).then(|| {
        let text = "Switch back";
        BranchComparisonAction {
            action: "switch-back",
            text,
            hint: "Switch the working directory to this branch",
            name: assigned_branch.clone(),
            aria_label: format!("{text}: {assigned_branch}"),
        }
    });
    let adopt = truthy_string(summary.get("branch")).then(|| {
        let text = "Adopt";
        BranchComparisonAction {
            action: "adopt-branch",
            text,
            hint: "Change only this conversation’s branch, not the files",
            name: checked_out.clone(),
            aria_label: format!("{text}: {checked_out}"),
        }
    });
    let assigned_truthy = truthy_string(summary.get("assigned_branch"));
    let checked_out_truthy = truthy_string(summary.get("branch"));
    Some(BranchComparison {
        assigned_label: if assigned_truthy {
            assigned_branch.clone()
        } else {
            "Detached HEAD".to_string()
        },
        checked_out_label: if checked_out_truthy {
            branch_display(&checked_out).to_string()
        } else {
            "Detached HEAD".to_string()
        },
        assigned_branch,
        checked_out,
        switch_back,
        adopt,
    })
}

/// Body of the `post("git", ...)` sent by the comparison's Adopt button (`use-current-branch`).
/// Only present when the comparison has an Adopt action; `expected_cwd` is omitted when
/// `summary.cwd` is missing (`undefined` serializes as no property) and kept as-is otherwise.
pub fn branch_adopt_request(summary: &Value) -> Option<Value> {
    let comparison = branch_comparison(summary)?;
    comparison.adopt.as_ref()?;
    let assigned = summary.get("assigned_branch")?;
    let branch = summary.get("branch")?;
    let mut body = Map::new();
    body.insert("action".into(), Value::String("use-current-branch".into()));
    if let Some(cwd) = summary.get("cwd") {
        body.insert("expected_cwd".into(), cwd.clone());
    }
    body.insert("assigned_branch".into(), assigned.clone());
    body.insert("branch".into(), branch.clone());
    Some(Value::Object(body))
}

/// Decision after the `branches` picker refresh request returns.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum BranchRefreshDecision {
    /// The menu moved or closed while the request was in flight.
    Ignore,
    /// `throw new Error(message)` shown inside the menu.
    Error(String),
    /// `reconcileMenu(data); redraw(rows(data))`.
    Apply,
}

fn error_text(value: &Value) -> String {
    match value {
        Value::String(text) => text.clone(),
        Value::Bool(flag) => flag.to_string(),
        Value::Number(number) => number.to_string(),
        Value::Null => "null".to_string(),
        Value::Array(items) => items.iter().map(error_text).collect::<Vec<_>>().join(","),
        Value::Object(_) => "[object Object]".to_string(),
    }
}

/// `branchMenu` refresh handler: ignore stale/disconnected menus, throw the server error or
/// `"Reopen the menu."` when `cwd`/`root` changed, else apply the response.
pub fn branch_refresh_decision(
    data: &Value,
    place_current: bool,
    still_connected: bool,
    initial: &Value,
) -> BranchRefreshDecision {
    if !place_current || !still_connected {
        return BranchRefreshDecision::Ignore;
    }
    if let Some(error) = data.get("error").filter(|value| truthy_string(Some(value))) {
        return BranchRefreshDecision::Error(error_text(error));
    }
    if data.get("cwd") != initial.get("cwd") || data.get("root") != initial.get("root") {
        return BranchRefreshDecision::Error("Reopen the menu.".to_string());
    }
    BranchRefreshDecision::Apply
}

fn refreshed_milliseconds(value: Option<&Value>) -> Option<f64> {
    match value? {
        Value::Number(number) => number.as_f64().filter(|seconds| *seconds != 0.0).map(|s| s * 1000.0),
        Value::String(text) if !text.is_empty() => {
            let trimmed = text.trim();
            let seconds =
                if trimmed.is_empty() { 0.0 } else { trimmed.parse::<f64>().unwrap_or(f64::NAN) };
            Some(seconds * 1000.0)
        }
        Value::Bool(true) => Some(1000.0),
        Value::Bool(false) | Value::Null => None,
        _ => Some(f64::NAN),
    }
}

/// `refRefresh(label, run).stamp(data)`: tooltip is the label, plus `"\nLast refresh: ..."` when
/// `data?.refreshed` is truthy (JS truthiness, not just non-zero number). `format_local` receives
/// the epoch milliseconds to format like `new Date(refreshed * 1000).toLocaleString()`.
pub fn ref_refresh_title(
    label: &str,
    data: Option<&Value>,
    format_local: impl FnOnce(f64) -> String,
) -> String {
    match refreshed_milliseconds(data.and_then(|value| value.get("refreshed"))) {
        Some(ms) => format!(
            "{label}\n{}{}",
            crate::worktree_snapshot::LAST_REFRESH_PREFIX,
            format_local(ms)
        ),
        None => label.to_string(),
    }
}

/// Ticket captured by `checkBranch` before awaiting `checkout-picker?picker=current`; `id` is a
/// caller-supplied unique token per attempt (stored in `ShownBranch.checking`).
#[derive(Debug, Clone, PartialEq)]
pub struct BranchCheckTicket {
    pub id: u64,
    pub key: String,
    pub cwd: Option<Value>,
}

#[derive(Debug, Clone, PartialEq)]
pub enum BranchCheckStart {
    Skip,
    Started(BranchCheckTicket),
}

/// Guard and synchronous prefix of `checkBranch`: skip without a `shown` record, while another
/// check is in flight on it, when its key is no longer the current place, or while the document
/// is hidden. Otherwise mark `shown.checking` with `id` and capture the key and optional cwd
/// (`view.state?.cwd`; `None` models `undefined`).
pub fn begin_branch_check(
    shown: &mut Option<ShownBranch>,
    place_key: &str,
    hidden: bool,
    cwd: Option<Value>,
    id: u64,
) -> BranchCheckStart {
    let Some(target) = shown.as_mut() else {
        return BranchCheckStart::Skip;
    };
    if target.checking.is_some() || target.key != place_key || hidden {
        return BranchCheckStart::Skip;
    }
    target.checking = Some(id);
    BranchCheckStart::Started(BranchCheckTicket { id, key: target.key.clone(), cwd })
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BranchCheckResponse<'a> {
    /// The `get(...)` promise rejected (or the response could not be read).
    Failed,
    Success(&'a Value),
}

/// What `checkBranch` does after the current-branch request settles.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum BranchCheckSettled {
    /// Stale response, missing/non-string branch, or session cwd changed; no UI change.
    Ignored,
    /// `refresh({ pr: false, overview: () => key === placeKey() })`.
    Refreshed { key: String },
    /// `target.actual = data.branch; showMismatch();` with whether the branch now differs.
    Applied { mismatch: bool },
}

/// Settle an in-flight check: always clears the captured target's `checking` token when it is
/// still the visible `shown` record. A replaced record keeps its own state untouched. On success,
/// guards mirror `target !== shown || key !== placeKey() || (view.session && data.cwd !== cwd)`,
/// require `typeof data.branch === "string"`, refresh on truthy `branch_error` or when
/// `data.assigned_branch ?? shown.branch` differs from the shown branch (strict `!==`), else
/// store `actual = data.branch`.
pub fn settle_branch_check(
    shown: &mut Option<ShownBranch>,
    ticket: &BranchCheckTicket,
    place_key: &str,
    session: bool,
    response: BranchCheckResponse<'_>,
) -> BranchCheckSettled {
    let was_target = match shown.as_mut() {
        Some(current) if current.checking == Some(ticket.id) => {
            current.checking = None;
            true
        }
        _ => false,
    };
    let BranchCheckResponse::Success(data) = response else {
        return BranchCheckSettled::Ignored;
    };
    if !was_target || ticket.key != place_key {
        return BranchCheckSettled::Ignored;
    }
    if session && data.get("cwd") != ticket.cwd.as_ref() {
        return BranchCheckSettled::Ignored;
    }
    let Some(branch) = data.get("branch").and_then(Value::as_str) else {
        return BranchCheckSettled::Ignored;
    };
    if truthy_string(data.get("branch_error")) {
        return BranchCheckSettled::Refreshed { key: ticket.key.clone() };
    }
    let Some(current) = shown.as_mut() else {
        return BranchCheckSettled::Ignored;
    };
    let assigned_matches = match data.get("assigned_branch") {
        None | Some(Value::Null) => true,
        Some(value) => value.as_str() == Some(current.branch.as_str()),
    };
    if !assigned_matches {
        return BranchCheckSettled::Refreshed { key: ticket.key.clone() };
    }
    current.actual = Some(branch.to_string());
    BranchCheckSettled::Applied { mismatch: branch != current.branch }
}

/// Result of updating the branch chip's warning icon/title in `showMismatch`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MismatchDisplay {
    pub warning: bool,
    pub title: String,
}

/// `showMismatch()` presentation: when `shown.actual` differs strictly from `shown.branch`
/// (including `null` vs `""`), show the warning icon and mismatch title using `Detached HEAD`
/// for empty names. When they match, only restore the non-warning icon/title if the warning is
/// currently visible; otherwise the chip is left alone (`None`). `warning_visible` tells whether
/// `.branch-warning` currently occupies the chip's icon slot.
pub fn show_mismatch(shown: &ShownBranch, warning_visible: bool) -> Option<MismatchDisplay> {
    let actual = shown.actual.as_deref();
    if actual != Some(shown.branch.as_str()) {
        let actual = actual.unwrap_or("");
        Some(MismatchDisplay {
            warning: true,
            title: format!(
                "Branch mismatch. Conversation: {}\nCurrent: {}",
                branch_display(&shown.branch),
                branch_display(actual)
            ),
        })
    } else if warning_visible {
        Some(MismatchDisplay { warning: false, title: shown.title.clone() })
    } else {
        None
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
        assert_eq!(shown.checking, None);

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
            checking: Some(7),
        };
        let reused = branch_bar(&preview, true, "k", Some(&previous));
        assert_eq!(reused.shown, Some(ShownBranch { title: "Branch: main".into(), ..previous.clone() }));
        assert_eq!(reused.shown.as_ref().unwrap().checking, Some(7));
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

    #[test]
    fn branch_menu_rows_place_bookmarks_before_branches() {
        let menu = branch_menu(&json!({
            "vcs": "hg", "branch": "main", "bookmark": "active", "node": "n0",
            "refs": {
                "bookmarks": [{"bookmark": "active"}, {"bookmark": "other"}],
                "branches": [{"branch": "side", "node": "n1"}]
            }
        }));
        assert_eq!(
            branch_menu_rows(&menu),
            vec![
                BranchMenuRow { title: "other".into(), bookmark: true },
                BranchMenuRow { title: "side".into(), bookmark: false },
            ]
        );
    }

    #[test]
    fn branch_comparison_builds_rows_actions_and_adopt_payload() {
        assert_eq!(branch_comparison(&json!({"branch": "main"})), None);
        assert_eq!(branch_comparison(&json!({"branch": "main", "assigned_branch": null})), None);
        assert_eq!(branch_comparison(&json!({"branch": "main", "assigned_branch": "main"})), None);

        let summary = json!({"vcs": "git", "branch": "main", "assigned_branch": "feat", "cwd": "/w"});
        let comparison = branch_comparison(&summary).unwrap();
        assert_eq!(comparison.assigned_branch, "feat");
        assert_eq!(comparison.checked_out, "main");
        assert_eq!(comparison.assigned_label, "feat");
        assert_eq!(comparison.checked_out_label, "main");
        let switch_back = comparison.switch_back.clone().unwrap();
        assert_eq!(switch_back.action, "switch-back");
        assert_eq!(switch_back.text, "Switch back");
        assert_eq!(switch_back.hint, "Switch the working directory to this branch");
        assert_eq!(switch_back.name, "feat");
        assert_eq!(switch_back.aria_label, "Switch back: feat");
        let adopt = comparison.adopt.clone().unwrap();
        assert_eq!(adopt.action, "adopt-branch");
        assert_eq!(adopt.text, "Adopt");
        assert_eq!(adopt.hint, "Change only this conversation’s branch, not the files");
        assert_eq!(adopt.name, "main");
        assert_eq!(adopt.aria_label, "Adopt: main");
        assert_eq!(
            branch_adopt_request(&summary),
            Some(json!({
                "action": "use-current-branch", "expected_cwd": "/w",
                "assigned_branch": "feat", "branch": "main"
            }))
        );
        let no_cwd = json!({"vcs": "git", "branch": "main", "assigned_branch": "feat"});
        let body = branch_adopt_request(&no_cwd).unwrap();
        assert_eq!(body.get("expected_cwd"), None);
        assert_eq!(body["action"], json!("use-current-branch"));

        let detached = json!({"vcs": "git", "branch": "", "assigned_branch": "feat"});
        let detached_cmp = branch_comparison(&detached).unwrap();
        assert_eq!(detached_cmp.checked_out_label, "Detached HEAD");
        assert!(detached_cmp.switch_back.is_some());
        assert!(detached_cmp.adopt.is_none());
        assert_eq!(branch_adopt_request(&detached), None);

        let empty_assigned = json!({"vcs": "git", "branch": "main", "assigned_branch": ""});
        let empty_cmp = branch_comparison(&empty_assigned).unwrap();
        assert_eq!(empty_cmp.assigned_label, "Detached HEAD");
        assert!(empty_cmp.switch_back.is_none());
        assert!(empty_cmp.adopt.is_some());
        assert_eq!(branch_adopt_request(&empty_assigned).unwrap()["assigned_branch"], json!(""));
        let falsy_assigned = branch_comparison(&json!({"branch": "main", "assigned_branch": 0})).unwrap();
        assert_eq!(falsy_assigned.assigned_label, "Detached HEAD");
        assert!(falsy_assigned.switch_back.is_none());
        assert!(falsy_assigned.adopt.is_some());
        let falsy_branch = branch_comparison(&json!({"branch": false, "assigned_branch": "feat"})).unwrap();
        assert_eq!(falsy_branch.checked_out_label, "Detached HEAD");
        assert!(falsy_branch.switch_back.is_some());
        assert!(falsy_branch.adopt.is_none());
    }

    #[test]
    fn branch_refresh_decision_checks_connection_error_and_location() {
        let initial = json!({"cwd": "/w", "root": "/r"});
        let fresh = json!({"cwd": "/w", "root": "/r", "branches": ["dev"]});
        assert_eq!(
            branch_refresh_decision(&fresh, false, true, &initial),
            BranchRefreshDecision::Ignore
        );
        assert_eq!(
            branch_refresh_decision(&fresh, true, false, &initial),
            BranchRefreshDecision::Ignore
        );
        assert_eq!(
            branch_refresh_decision(&fresh, true, true, &initial),
            BranchRefreshDecision::Apply
        );
        let failed = json!({"error": "disk", "cwd": "/other", "root": "/other"});
        assert_eq!(
            branch_refresh_decision(&failed, true, true, &initial),
            BranchRefreshDecision::Error("disk".into())
        );
        assert_eq!(
            branch_refresh_decision(&json!({"error": 5, "cwd": "/w", "root": "/r"}), true, true, &initial),
            BranchRefreshDecision::Error("5".into())
        );
        assert_eq!(
            branch_refresh_decision(&json!({"error": "", "cwd": "/w", "root": "/r"}), true, true, &initial),
            BranchRefreshDecision::Apply
        );
        assert_eq!(
            branch_refresh_decision(&json!({"cwd": "/other", "root": "/r"}), true, true, &initial),
            BranchRefreshDecision::Error("Reopen the menu.".into())
        );
        assert_eq!(
            branch_refresh_decision(&json!({"cwd": "/w", "root": "/other"}), true, true, &initial),
            BranchRefreshDecision::Error("Reopen the menu.".into())
        );
        // Strict !==: null differs from a missing property, while both missing are equal.
        let missing = json!({"root": "/r"});
        assert_eq!(
            branch_refresh_decision(&json!({"cwd": null, "root": "/r"}), true, true, &missing),
            BranchRefreshDecision::Error("Reopen the menu.".into())
        );
        assert_eq!(
            branch_refresh_decision(&json!({"root": "/r"}), true, true, &missing),
            BranchRefreshDecision::Apply
        );
    }

    #[test]
    fn ref_refresh_title_appends_stamp_for_js_truthy_refreshed_values() {
        let title = |data: Option<&Value>| {
            ref_refresh_title("Refresh branches", data, |ms| format!("T{ms}"))
        };
        assert_eq!(title(None), "Refresh branches");
        assert_eq!(title(Some(&json!({}))), "Refresh branches");
        assert_eq!(title(Some(&json!({"refreshed": 0}))), "Refresh branches");
        assert_eq!(title(Some(&json!({"refreshed": false}))), "Refresh branches");
        assert_eq!(title(Some(&json!({"refreshed": null}))), "Refresh branches");
        assert_eq!(
            title(Some(&json!({"refreshed": 1_700_000_000.5}))),
            "Refresh branches\nLast refresh: T1700000000500"
        );
        assert_eq!(title(Some(&json!({"refreshed": "0"}))), "Refresh branches\nLast refresh: T0");
        assert_eq!(title(Some(&json!({"refreshed": true}))), "Refresh branches\nLast refresh: T1000");
        let invalid = ref_refresh_title("Refresh", Some(&json!({"refreshed": "abc"})), |ms| {
            if ms.is_nan() { "Invalid Date".into() } else { format!("T{ms}") }
        });
        assert_eq!(invalid, "Refresh\nLast refresh: Invalid Date");
    }

    fn shown(branch: &str, actual: Option<&str>, title: &str) -> ShownBranch {
        ShownBranch {
            key: "k".into(),
            branch: branch.into(),
            actual: actual.map(str::to_string),
            title: title.into(),
            checking: None,
        }
    }

    #[test]
    fn branch_check_lifecycle_guards_cwd_identity_and_refresh() {
        let mut none = None;
        assert_eq!(begin_branch_check(&mut none, "k", false, None, 1), BranchCheckStart::Skip);
        let mut state = Some(shown("main", Some("old"), "Branch: main"));
        assert_eq!(
            begin_branch_check(&mut state, "other", false, Some(json!("/w")), 1),
            BranchCheckStart::Skip
        );
        assert_eq!(
            begin_branch_check(&mut state, "k", true, Some(json!("/w")), 1),
            BranchCheckStart::Skip
        );
        assert_eq!(state.as_ref().unwrap().checking, None);

        let ticket = match begin_branch_check(&mut state, "k", false, Some(json!("/w")), 1) {
            BranchCheckStart::Started(ticket) => ticket,
            BranchCheckStart::Skip => panic!("check should start"),
        };
        assert_eq!(ticket, BranchCheckTicket { id: 1, key: "k".into(), cwd: Some(json!("/w")) });
        assert_eq!(state.as_ref().unwrap().checking, Some(1));
        assert_eq!(
            begin_branch_check(&mut state, "k", false, Some(json!("/w")), 2),
            BranchCheckStart::Skip
        );
        assert_eq!(
            settle_branch_check(&mut state, &ticket, "k", true, BranchCheckResponse::Failed),
            BranchCheckSettled::Ignored
        );
        assert_eq!(state.as_ref().unwrap().checking, None);
        assert_eq!(state.as_ref().unwrap().actual.as_deref(), Some("old"));

        // Stale cwd or non-string branch responses leave the shown record untouched.
        let ticket = match begin_branch_check(&mut state, "k", false, Some(json!("/w")), 2) {
            BranchCheckStart::Started(ticket) => ticket,
            BranchCheckStart::Skip => panic!("check should start"),
        };
        let cwd_moved = json!({"branch": "dev", "cwd": "/other"});
        assert_eq!(
            settle_branch_check(
                &mut state,
                &ticket,
                "k",
                true,
                BranchCheckResponse::Success(&cwd_moved)
            ),
            BranchCheckSettled::Ignored
        );
        assert_eq!(state.as_ref().unwrap().actual.as_deref(), Some("old"));
        assert_eq!(state.as_ref().unwrap().checking, None);

        let ticket = match begin_branch_check(&mut state, "k", false, Some(json!("/w")), 3) {
            BranchCheckStart::Started(ticket) => ticket,
            BranchCheckStart::Skip => panic!("check should start"),
        };
        let bad_branch = json!({"branch": null, "cwd": "/w"});
        assert_eq!(
            settle_branch_check(
                &mut state,
                &ticket,
                "k",
                true,
                BranchCheckResponse::Success(&bad_branch)
            ),
            BranchCheckSettled::Ignored
        );

        // Successful live check with matching branch: store actual, no mismatch.
        let ticket = match begin_branch_check(&mut state, "k", false, Some(json!("/w")), 4) {
            BranchCheckStart::Started(ticket) => ticket,
            BranchCheckStart::Skip => panic!("check should start"),
        };
        let same = json!({"branch": "main", "cwd": "/w", "assigned_branch": "main"});
        assert_eq!(
            settle_branch_check(&mut state, &ticket, "k", true, BranchCheckResponse::Success(&same)),
            BranchCheckSettled::Applied { mismatch: false }
        );
        assert_eq!(state.as_ref().unwrap().actual.as_deref(), Some("main"));
        assert_eq!(state.as_ref().unwrap().checking, None);

        // Missing/null assigned_branch falls back to shown.branch; a different actual mismatches.
        let ticket = match begin_branch_check(&mut state, "k", false, Some(json!("/w")), 5) {
            BranchCheckStart::Started(ticket) => ticket,
            BranchCheckStart::Skip => panic!("check should start"),
        };
        let moved = json!({"branch": "dev", "cwd": "/w", "assigned_branch": null});
        assert_eq!(
            settle_branch_check(&mut state, &ticket, "k", true, BranchCheckResponse::Success(&moved)),
            BranchCheckSettled::Applied { mismatch: true }
        );
        assert_eq!(state.as_ref().unwrap().actual.as_deref(), Some("dev"));

        // Changed assigned_branch or truthy branch_error refreshes without updating actual.
        let ticket = match begin_branch_check(&mut state, "k", false, Some(json!("/w")), 6) {
            BranchCheckStart::Started(ticket) => ticket,
            BranchCheckStart::Skip => panic!("check should start"),
        };
        let reassigned = json!({"branch": "dev", "cwd": "/w", "assigned_branch": "feat"});
        assert_eq!(
            settle_branch_check(&mut state, &ticket, "k", true, BranchCheckResponse::Success(&reassigned)),
            BranchCheckSettled::Refreshed { key: "k".into() }
        );
        assert_eq!(state.as_ref().unwrap().actual.as_deref(), Some("dev"));
        let ticket = match begin_branch_check(&mut state, "k", false, Some(json!("/w")), 7) {
            BranchCheckStart::Started(ticket) => ticket,
            BranchCheckStart::Skip => panic!("check should start"),
        };
        let branch_error = json!({"branch": "dev", "cwd": "/w", "branch_error": "bad"});
        assert_eq!(
            settle_branch_check(&mut state, &ticket, "k", true, BranchCheckResponse::Success(&branch_error)),
            BranchCheckSettled::Refreshed { key: "k".into() }
        );
        assert_eq!(state.as_ref().unwrap().actual.as_deref(), Some("dev"));

        // Place moved after the request: ignored, checking cleared.
        let ticket = match begin_branch_check(&mut state, "k", false, Some(json!("/w")), 8) {
            BranchCheckStart::Started(ticket) => ticket,
            BranchCheckStart::Skip => panic!("check should start"),
        };
        let live = json!({"branch": "dev", "cwd": "/w"});
        assert_eq!(
            settle_branch_check(
                &mut state,
                &ticket,
                "other",
                true,
                BranchCheckResponse::Success(&live)
            ),
            BranchCheckSettled::Ignored
        );
        assert_eq!(state.as_ref().unwrap().checking, None);

        // Session without cwd: both undefined compare equal; null would differ.
        let ticket = match begin_branch_check(&mut state, "k", false, None, 9) {
            BranchCheckStart::Started(ticket) => ticket,
            BranchCheckStart::Skip => panic!("check should start"),
        };
        let no_cwd = json!({"branch": "dev"});
        assert_eq!(
            settle_branch_check(&mut state, &ticket, "k", true, BranchCheckResponse::Success(&no_cwd)),
            BranchCheckSettled::Applied { mismatch: true }
        );
        let ticket = match begin_branch_check(&mut state, "k", false, None, 10) {
            BranchCheckStart::Started(ticket) => ticket,
            BranchCheckStart::Skip => panic!("check should start"),
        };
        let null_cwd = json!({"branch": "dev", "cwd": null});
        assert_eq!(
            settle_branch_check(&mut state, &ticket, "k", true, BranchCheckResponse::Success(&null_cwd)),
            BranchCheckSettled::Ignored
        );
        // Outside a session the cwd comparison is skipped even when cwd differs.
        let ticket = match begin_branch_check(&mut state, "k", false, Some(json!("/w")), 11) {
            BranchCheckStart::Started(ticket) => ticket,
            BranchCheckStart::Skip => panic!("check should start"),
        };
        assert_eq!(
            settle_branch_check(
                &mut state,
                &ticket,
                "k",
                false,
                BranchCheckResponse::Success(&cwd_moved)
            ),
            BranchCheckSettled::Applied { mismatch: true }
        );

        // Replacing the record while a check is in flight: the old ticket cannot clear the new
        // record's check token.
        let ticket = match begin_branch_check(&mut state, "k", false, Some(json!("/w")), 12) {
            BranchCheckStart::Started(ticket) => ticket,
            BranchCheckStart::Skip => panic!("check should start"),
        };
        state = Some(shown("main", None, "Branch: main"));
        let fresh_ticket = match begin_branch_check(&mut state, "k", false, Some(json!("/w")), 13) {
            BranchCheckStart::Started(ticket) => ticket,
            BranchCheckStart::Skip => panic!("check should start"),
        };
        let applied = json!({"branch": "main", "cwd": "/w"});
        assert_eq!(
            settle_branch_check(&mut state, &ticket, "k", true, BranchCheckResponse::Success(&applied)),
            BranchCheckSettled::Ignored
        );
        assert_eq!(state.as_ref().unwrap().checking, Some(13));
        assert_eq!(state.as_ref().unwrap().actual, None);
        assert_eq!(
            settle_branch_check(
                &mut state,
                &fresh_ticket,
                "k",
                true,
                BranchCheckResponse::Success(&applied)
            ),
            BranchCheckSettled::Applied { mismatch: false }
        );
        assert_eq!(state.as_ref().unwrap().checking, None);
        assert_eq!(state.as_ref().unwrap().actual.as_deref(), Some("main"));
    }

    #[test]
    fn show_mismatch_warns_restores_and_handles_null_actual() {
        let differing = shown("main", Some("dev"), "Branch: main");
        assert_eq!(
            show_mismatch(&differing, false),
            Some(MismatchDisplay {
                warning: true,
                title: "Branch mismatch. Conversation: main\nCurrent: dev".into(),
            })
        );
        let equal = shown("main", Some("main"), "Branch: main");
        assert_eq!(show_mismatch(&equal, false), None);
        assert_eq!(
            show_mismatch(&equal, true),
            Some(MismatchDisplay { warning: false, title: "Branch: main".into() })
        );
        let preview = shown("main", None, "Branch: main");
        assert_eq!(
            show_mismatch(&preview, false),
            Some(MismatchDisplay {
                warning: true,
                title: "Branch mismatch. Conversation: main\nCurrent: Detached HEAD".into(),
            })
        );
        let detached = shown("", None, "Branch: Detached HEAD");
        assert_eq!(
            show_mismatch(&detached, false),
            Some(MismatchDisplay {
                warning: true,
                title: "Branch mismatch. Conversation: Detached HEAD\nCurrent: Detached HEAD".into(),
            })
        );
    }
}
