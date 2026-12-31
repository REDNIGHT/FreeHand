//! Pure row/action behavior of `web/remote-rows.js`: per-branch remote selection and
//! project-level remote editing/removal.

use serde_json::{Map, Value};

pub const REMOVE_WARNING: &str = "This affects all branches and worktrees using this remote.";
pub const COPY_LINK_TITLE: &str = "Copy link address";

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct RemoteItem {
    pub name: String,
    pub address: String,
    pub push_address: String,
    pub editable: bool,
    pub url: Option<String>,
}

impl RemoteItem {
    pub fn from_value(value: &Value) -> Self {
        let text = |key: &str| value.get(key).and_then(Value::as_str).unwrap_or("").to_string();
        RemoteItem {
            name: text("name"),
            address: text("address"),
            push_address: text("pushAddress"),
            editable: value.get("editable").and_then(Value::as_bool).unwrap_or(false),
            url: value.get("url").and_then(Value::as_str).map(str::to_string),
        }
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct RemotePanel {
    pub items: Vec<RemoteItem>,
    /// `Some("")` covers a present-but-falsy branch; `None` is an omitted project panel.
    pub branch: Option<String>,
    pub push: Option<String>,
    pub pull: Option<String>,
}

impl RemotePanel {
    /// Parse `data.remotePanel`. `expected.branch !== undefined` in the browser.
    pub fn from_value(value: &Value) -> Self {
        let items = value
            .get("items")
            .and_then(Value::as_array)
            .map(|rows| rows.iter().map(RemoteItem::from_value).collect())
            .unwrap_or_default();
        let branch = value
            .get("branch")
            .map(|branch| branch.as_str().unwrap_or("").to_string());
        let text = |key: &str| value.get(key).and_then(Value::as_str).map(str::to_string);
        RemotePanel {
            items,
            branch,
            push: text("push"),
            pull: text("pull"),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RemoteDirection {
    Both,
    Push,
    Pull,
}

impl RemoteDirection {
    pub fn as_str(self) -> &'static str {
        match self {
            RemoteDirection::Both => "both",
            RemoteDirection::Push => "push",
            RemoteDirection::Pull => "pull",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RemoteSelection {
    Both,
    Push,
    Pull,
    None,
}

impl RemoteSelection {
    pub fn as_str(self) -> &'static str {
        match self {
            RemoteSelection::Both => "both",
            RemoteSelection::Push => "push",
            RemoteSelection::Pull => "pull",
            RemoteSelection::None => "",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RemoteChoiceButton {
    pub direction: RemoteDirection,
    pub title: &'static str,
    pub icon: &'static str,
    pub pressed: bool,
    pub disabled: bool,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RemoteBranchView {
    pub selection: RemoteSelection,
    /// `!expected.branch`: all three direction buttons are disabled.
    pub disabled: bool,
    /// Both button, then Push, then Pull.
    pub buttons: [RemoteChoiceButton; 3],
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RemoteEditDialog {
    pub title: &'static str,
    pub message: String,
    pub value: String,
    pub action: &'static str,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RemoteRemoveDialog {
    pub title: &'static str,
    pub message: String,
    pub confirm_label: &'static str,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RemoteProjectView {
    pub edit_enabled: bool,
    pub edit_dialog: RemoteEditDialog,
    pub remove_dialog: RemoteRemoveDialog,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RemoteRowMode {
    Branch(RemoteBranchView),
    Project(RemoteProjectView),
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RemoteRowView {
    pub name: String,
    pub name_title: String,
    pub copy_title: &'static str,
    pub copy_enabled: bool,
    pub url_text: String,
    pub url_title: String,
    pub mode: RemoteRowMode,
}

fn branch_truthy(branch: Option<&str>) -> bool {
    branch.is_some_and(|branch| !branch.is_empty())
}

/// Rows produced by `freehandRemoteRows` for a panel (`data.vcs`, `data.remotePanel`).
pub fn remote_rows(vcs: &str, panel: &RemotePanel) -> Vec<RemoteRowView> {
    let hg = vcs == "hg";
    let branch_mode = panel.branch.is_some();
    let can_select = branch_truthy(panel.branch.as_deref());
    panel
        .items
        .iter()
        .map(|item| {
            let url_title = if !item.push_address.is_empty() && item.push_address != item.address {
                format!("Push: {}\nPull: {}", item.push_address, item.address)
            } else {
                item.address.clone()
            };
            let mode = if branch_mode {
                let push = panel.push.as_deref() == Some(item.name.as_str());
                let pull = panel.pull.as_deref() == Some(item.name.as_str());
                let both = push && pull;
                let selection = if both {
                    RemoteSelection::Both
                } else if push {
                    RemoteSelection::Push
                } else if pull {
                    RemoteSelection::Pull
                } else {
                    RemoteSelection::None
                };
                let disabled = !can_select;
                RemoteRowMode::Branch(RemoteBranchView {
                    selection,
                    disabled,
                    buttons: [
                        RemoteChoiceButton {
                            direction: RemoteDirection::Both,
                            title: "Use for push and pull",
                            icon: "check",
                            pressed: both,
                            disabled,
                        },
                        RemoteChoiceButton {
                            direction: RemoteDirection::Push,
                            title: "Set push destination",
                            icon: "pushArrow",
                            pressed: push,
                            disabled,
                        },
                        RemoteChoiceButton {
                            direction: RemoteDirection::Pull,
                            title: "Set pull source",
                            icon: "pullArrow",
                            pressed: pull,
                            disabled,
                        },
                    ],
                })
            } else {
                let note = if hg {
                    item.address.as_str()
                } else {
                    "Local branches and commits are kept."
                };
                RemoteRowMode::Project(RemoteProjectView {
                    edit_enabled: item.editable,
                    edit_dialog: RemoteEditDialog {
                        title: "Remote URL",
                        message: format!("{}\n{REMOVE_WARNING}", item.name),
                        value: item.address.clone(),
                        action: "Save",
                    },
                    remove_dialog: RemoteRemoveDialog {
                        title: if hg { "Remove path?" } else { "Remove remote?" },
                        message: format!("{}\n{note}\n{REMOVE_WARNING}", item.name),
                        confirm_label: "Remove",
                    },
                })
            };
            RemoteRowView {
                name: item.name.clone(),
                name_title: item.name.clone(),
                copy_title: COPY_LINK_TITLE,
                copy_enabled: !item.address.is_empty(),
                url_text: if item.address.is_empty() {
                    "Unavailable".to_string()
                } else {
                    item.address.clone()
                },
                url_title,
                mode,
            }
        })
        .collect()
}

/// Final `POST /api/workbench/git` body: `worktreeAction(null, data, action, extra)` wraps the
/// remote-rows `submit` fields with the project `cwd` in `expected_cwd` and `folder`.
pub fn remote_submit_payload(
    cwd: &str,
    action: &str,
    name: &str,
    expected: &Value,
    extra: Option<&Value>,
) -> Value {
    let mut body = Map::new();
    body.insert("action".into(), Value::String(action.to_string()));
    body.insert("expected_cwd".into(), Value::String(cwd.to_string()));
    body.insert("folder".into(), Value::String(cwd.to_string()));
    body.insert("confirm".into(), Value::Bool(true));
    body.insert("name".into(), Value::String(name.to_string()));
    body.insert("expected".into(), expected.clone());
    if let Some(extra) = extra.and_then(Value::as_object) {
        for (key, value) in extra {
            body.insert(key.clone(), value.clone());
        }
    }
    Value::Object(body)
}

pub fn remote_select_payload(
    cwd: &str,
    name: &str,
    expected: &Value,
    direction: RemoteDirection,
) -> Value {
    let mut extra = Map::new();
    extra.insert("direction".into(), Value::String(direction.as_str().to_string()));
    remote_submit_payload(cwd, "remote-select", name, expected, Some(&Value::Object(extra)))
}

/// `askText` accepts the edited URL only when it is truthy and differs from the shown address.
pub fn remote_edit_url<'a>(address: &str, input: &'a str) -> Option<&'a str> {
    (!input.is_empty() && input != address).then_some(input)
}

pub fn remote_edit_payload(cwd: &str, name: &str, expected: &Value, url: &str) -> Value {
    let mut extra = Map::new();
    extra.insert("url".into(), Value::String(url.to_string()));
    remote_submit_payload(cwd, "remote-edit", name, expected, Some(&Value::Object(extra)))
}

/// Hg removes by repository path (`mainPaths: true` + the raw `item.url`); Git removes by name.
pub fn remote_remove_payload(cwd: &str, vcs: &str, item: &RemoteItem, expected: &Value) -> Value {
    let mut extra = Map::new();
    if vcs == "hg" {
        if let Some(url) = &item.url {
            extra.insert("url".into(), Value::String(url.clone()));
        }
        extra.insert("mainPaths".into(), Value::Bool(true));
    }
    remote_submit_payload(cwd, "remote-remove", &item.name, expected, Some(&Value::Object(extra)))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn branch_rows_show_direction_selection_buttons_and_address_tooltips() {
        let expected = json!({
            "branch": "feat",
            "push": "origin",
            "pull": "upstream",
            "items": [
                {
                    "name": "origin",
                    "address": "https://user:pass@example/repo.git",
                    "pushAddress": "https://example/push.git",
                    "editable": true
                },
                {
                    "name": "upstream",
                    "address": "git@github.com:org/repo.git",
                    "pushAddress": "git@github.com:org/repo.git",
                    "editable": false
                },
                {"name": "other", "address": "ssh://example/other.git", "editable": false}
            ]
        });
        let panel = RemotePanel::from_value(&expected);
        let rows = remote_rows("git", &panel);
        assert_eq!(rows.len(), 3);
        assert_eq!(rows[0].url_title, "Push: https://example/push.git\nPull: https://user:pass@example/repo.git");
        assert_eq!(rows[1].url_title, "git@github.com:org/repo.git");
        assert!(rows.iter().all(|row| row.copy_enabled && row.copy_title == COPY_LINK_TITLE));
        let RemoteRowMode::Branch(origin) = &rows[0].mode else { panic!("branch row") };
        assert_eq!(origin.selection, RemoteSelection::Push);
        assert_eq!(origin.selection.as_str(), "push");
        assert!(!origin.disabled);
        assert_eq!(origin.buttons[0].direction, RemoteDirection::Both);
        assert_eq!(origin.buttons[0].title, "Use for push and pull");
        assert!(!origin.buttons[0].pressed);
        assert!(origin.buttons[1].pressed);
        assert!(!origin.buttons[2].pressed);
        let RemoteRowMode::Branch(upstream) = &rows[1].mode else { panic!("branch row") };
        assert_eq!(upstream.selection, RemoteSelection::Pull);
        assert!(upstream.buttons[2].pressed);
        let RemoteRowMode::Branch(other) = &rows[2].mode else { panic!("branch row") };
        assert_eq!(other.selection, RemoteSelection::None);
        assert_eq!(other.selection.as_str(), "");
        assert_eq!(
            other.buttons.map(|button| (button.direction, button.pressed, button.disabled)),
            [
                (RemoteDirection::Both, false, false),
                (RemoteDirection::Push, false, false),
                (RemoteDirection::Pull, false, false),
            ]
        );
        // Both selected has priority for dataset.selected and both aria-pressed flags.
        let both = RemotePanel {
            branch: Some("feat".into()),
            push: Some("origin".into()),
            pull: Some("origin".into()),
            ..panel.clone()
        };
        let RemoteRowMode::Branch(view) = &remote_rows("git", &both)[0].mode else { panic!("branch row") };
        assert_eq!(view.selection, RemoteSelection::Both);
        assert!(view.buttons[0].pressed && view.buttons[1].pressed && view.buttons[2].pressed);
        // Empty branch is present (branch mode) but falsy: all controls are disabled.
        let empty = RemotePanel {
            branch: Some(String::new()),
            ..both
        };
        let RemoteRowMode::Branch(view) = &remote_rows("git", &empty)[0].mode else { panic!("branch row") };
        assert!(view.disabled);
        assert!(view.buttons.iter().all(|button| button.disabled));
    }

    #[test]
    fn project_rows_offer_edit_and_remove_with_vcs_specific_copy_and_urls() {
        let expected = json!({
            "items": [
                {
                    "name": "origin",
                    "url": "/srv/git/origin",
                    "address": "https://example/repo",
                    "pushAddress": "ssh://git@example/repo",
                    "editable": true
                },
                {"name": "empty", "address": "", "editable": false}
            ]
        });
        let panel = RemotePanel::from_value(&expected);
        let rows = remote_rows("git", &panel);
        let RemoteRowMode::Project(origin) = &rows[0].mode else { panic!("project row") };
        assert!(origin.edit_enabled);
        assert_eq!(origin.edit_dialog.title, "Remote URL");
        assert_eq!(
            origin.edit_dialog.message,
            format!("origin\n{REMOVE_WARNING}")
        );
        assert_eq!(origin.edit_dialog.value, "https://example/repo");
        assert_eq!(origin.edit_dialog.action, "Save");
        assert_eq!(origin.remove_dialog.title, "Remove remote?");
        assert_eq!(
            origin.remove_dialog.message,
            format!("origin\nLocal branches and commits are kept.\n{REMOVE_WARNING}")
        );
        assert_eq!(origin.remove_dialog.confirm_label, "Remove");
        assert_eq!(rows[1].url_text, "Unavailable");
        assert_eq!(rows[1].url_title, "");
        assert!(!rows[1].copy_enabled);
        let RemoteRowMode::Project(empty) = &rows[1].mode else { panic!("project row") };
        assert!(!empty.edit_enabled);

        let hg_expected = json!({
            "items": [{
                "name": "default",
                "url": "/srv/hg/repo",
                "address": "/srv/hg/repo",
                "editable": true
            }]
        });
        let hg_panel = RemotePanel::from_value(&hg_expected);
        let hg_rows = remote_rows("hg", &hg_panel);
        let RemoteRowMode::Project(hg) = &hg_rows[0].mode else { panic!("project row") };
        assert_eq!(hg.remove_dialog.title, "Remove path?");
        assert_eq!(
            hg.remove_dialog.message,
            format!("default\n/srv/hg/repo\n{REMOVE_WARNING}")
        );
        let remove = remote_remove_payload("/p", "hg", &hg_panel.items[0], &hg_expected);
        assert_eq!(remove["action"], "remote-remove");
        assert_eq!(remove["expected_cwd"], "/p");
        assert_eq!(remove["folder"], "/p");
        assert_eq!(remove["confirm"], true);
        assert_eq!(remove["name"], "default");
        assert_eq!(remove["expected"], hg_expected);
        assert_eq!(remove["url"], "/srv/hg/repo");
        assert_eq!(remove["mainPaths"], true);
        let git_remove = remote_remove_payload("/p", "git", &panel.items[0], &expected);
        assert_eq!(git_remove["name"], "origin");
        assert!(git_remove.get("url").is_none());
        assert!(git_remove.get("mainPaths").is_none());
    }

    #[test]
    fn action_payloads_wrap_confirm_name_expected_and_ignore_empty_or_unchanged_edits() {
        let expected = json!({"branch": "feat", "push": "origin", "pull": "", "items": []});
        let select = remote_select_payload("/p", "origin", &expected, RemoteDirection::Both);
        assert_eq!(select["action"], "remote-select");
        assert_eq!(select["expected_cwd"], "/p");
        assert_eq!(select["folder"], "/p");
        assert_eq!(select["confirm"], true);
        assert_eq!(select["name"], "origin");
        assert_eq!(select["expected"], expected);
        assert_eq!(select["direction"], "both");
        assert_eq!(
            remote_select_payload("/p", "upstream", &expected, RemoteDirection::Pull)["direction"],
            "pull"
        );
        let edit = remote_edit_payload("/p", "origin", &expected, "https://new.example/repo");
        assert_eq!(edit["action"], "remote-edit");
        assert_eq!(edit["expected_cwd"], "/p");
        assert_eq!(edit["folder"], "/p");
        assert_eq!(edit["confirm"], true);
        assert_eq!(edit["url"], "https://new.example/repo");
        assert_eq!(
            remote_edit_url("https://old.example/repo", "https://new.example/repo"),
            Some("https://new.example/repo")
        );
        assert_eq!(remote_edit_url("https://old.example/repo", "https://old.example/repo"), None);
        assert_eq!(remote_edit_url("https://old.example/repo", ""), None);
    }
}
