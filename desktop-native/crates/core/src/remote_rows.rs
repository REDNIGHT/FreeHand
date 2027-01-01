//! Pure row/action behavior of `web/remote-rows.js`: per-branch remote selection and
//! project-level remote editing/removal.

use serde_json::{Map, Value, json};

pub const REMOVE_WARNING: &str = "This affects all branches and worktrees using this remote.";
pub const COPY_LINK_TITLE: &str = "Copy link address";
pub const REMOTES_NOT_SET: &str = "Remotes · Not set";
pub const GIT_CREDENTIALS_NOTICE: &str =
    "Git uses its own credentials. Do not put passwords in remote URLs.";
pub const HG_SESSION_NOTICE: &str =
    "Review incoming or outgoing changes first. Pull never updates files. Push is never forced.";
pub const FIRST_100_SHOWN: &str = "First 100 shown";
pub const STALE: &str = "Remote or branch changed. Refresh first. 远端或分支已改变，请刷新。";
pub const CONFIRM_REMOTE_CHANGE: &str = "Confirm the remote configuration change.";
pub const INVALID_GIT_REMOTE_NAME: &str = "Invalid remote name.";
pub const INVALID_GIT_REMOTE_URL: &str = "Use an HTTPS or user@host:repository Git URL.";
pub const INVALID_HG_PATH: &str = "Invalid Mercurial path.";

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
    /// Hg branch panels set `private` when the Share's own `[paths]` shadow the main repository's.
    pub private: bool,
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
            private: value.get("private").and_then(Value::as_bool).unwrap_or(false),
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

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RemoteAddConfirm {
    pub title: &'static str,
    pub action: &'static str,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RemoteAddDialog {
    pub action_label: &'static str,
    pub icon: &'static str,
    pub name_title: &'static str,
    pub name_message: &'static str,
    pub name_initial: String,
    /// `None` asks with the entered path name as the title (Hg path URL prompt).
    pub url_title: Option<&'static str>,
    pub url_message: &'static str,
    pub confirm: Option<RemoteAddConfirm>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RemotePreviewDirection {
    Incoming,
    Outgoing,
}

impl RemotePreviewDirection {
    pub fn label(self) -> &'static str {
        match self {
            RemotePreviewDirection::Incoming => "Incoming",
            RemotePreviewDirection::Outgoing => "Outgoing",
        }
    }

    pub fn request_action(self) -> &'static str {
        match self {
            RemotePreviewDirection::Incoming => "incoming",
            RemotePreviewDirection::Outgoing => "outgoing",
        }
    }

    pub fn check_icon(self) -> &'static str {
        match self {
            RemotePreviewDirection::Incoming => "download",
            RemotePreviewDirection::Outgoing => "external",
        }
    }

    pub fn execute_word(self) -> &'static str {
        match self {
            RemotePreviewDirection::Incoming => "Pull",
            RemotePreviewDirection::Outgoing => "Push",
        }
    }

    pub fn execute_action(self) -> &'static str {
        match self {
            RemotePreviewDirection::Incoming => "pull",
            RemotePreviewDirection::Outgoing => "push",
        }
    }

    pub fn execute_icon(self) -> &'static str {
        match self {
            RemotePreviewDirection::Incoming => "pullArrow",
            RemotePreviewDirection::Outgoing => "pushArrow",
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct RemotePreviewControl {
    pub direction: RemotePreviewDirection,
    pub label: &'static str,
    pub icon: &'static str,
    pub confirm_title: &'static str,
    pub confirm_message: String,
    pub confirm_action: &'static str,
    pub request_action: &'static str,
    pub payload: Value,
}

#[derive(Debug, Clone, PartialEq)]
pub struct RemotePanelView {
    /// Present when a session has no remotes: JS replaces the pane with this text and renders nothing else.
    pub empty_notice: Option<String>,
    pub notice: Option<&'static str>,
    pub rows: Vec<RemoteRowView>,
    pub add: Option<RemoteAddDialog>,
    /// Aligned with `rows` only for Hg sessions; each row has Incoming then Outgoing controls.
    pub previews: Vec<[RemotePreviewControl; 2]>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct RemoteExecuteAction {
    pub direction: RemotePreviewDirection,
    pub action: &'static str,
    pub label: &'static str,
    pub button_text: String,
    pub icon: &'static str,
    pub confirm_title: String,
    pub confirm_message: String,
    pub confirm_label: &'static str,
    pub payload: Value,
}

#[derive(Debug, Clone, PartialEq)]
pub struct RemotePreviewView {
    pub heading: String,
    pub changes: Vec<String>,
    pub truncated: bool,
    pub execute: Option<RemoteExecuteAction>,
}

pub fn remote_add_dialog(vcs: &str, item_count: usize) -> RemoteAddDialog {
    let hg = vcs == "hg";
    RemoteAddDialog {
        action_label: if hg { "Add path…" } else { "Add remote…" },
        icon: "plus",
        name_title: if hg { "Path name" } else { "Remote name" },
        name_message: if hg { "default / default-push" } else { "For example: origin" },
        name_initial: if hg && item_count == 0 { "default" } else { "" }.to_string(),
        url_title: if hg { None } else { Some("Remote URL") },
        url_message: if hg {
            "HTTPS, SSH or trusted local folder. No passwords."
        } else {
            "HTTPS or git@host:repository; no embedded passwords."
        },
        confirm: hg.then_some(RemoteAddConfirm {
            title: "Save repository path?",
            action: "Save",
        }),
    }
}

/// `remote-add` request body after the dialog values pass the browser's truthiness guards.
pub fn remote_add_payload(vcs: &str, name: &str, url: &str) -> Value {
    let mut body = Map::new();
    body.insert("name".into(), Value::String(name.to_string()));
    body.insert("url".into(), Value::String(url.to_string()));
    if vcs == "hg" {
        body.insert("mainPaths".into(), Value::Bool(true));
    }
    body.insert("confirm".into(), Value::Bool(true));
    Value::Object(body)
}

pub fn remote_add_request(vcs: &str, name: &str, url: &str, confirmed: bool) -> Option<Value> {
    if name.is_empty() || url.is_empty() || (vcs == "hg" && !confirmed) {
        return None;
    }
    Some(remote_add_payload(vcs, name, url))
}

pub fn remote_preview_check(
    direction: RemotePreviewDirection,
    name: &str,
    url: &str,
) -> RemotePreviewControl {
    let mut payload = Map::new();
    payload.insert("name".into(), Value::String(name.to_string()));
    payload.insert("url".into(), Value::String(url.to_string()));
    payload.insert("confirm".into(), Value::Bool(true));
    RemotePreviewControl {
        direction,
        label: direction.label(),
        icon: direction.check_icon(),
        confirm_title: direction.label(),
        confirm_message: url.to_string(),
        confirm_action: "Check",
        request_action: direction.request_action(),
        payload: Value::Object(payload),
    }
}

pub fn remote_preview_result(
    direction: RemotePreviewDirection,
    name: &str,
    url: &str,
    result: &Value,
) -> RemotePreviewView {
    let total = result.get("total").and_then(Value::as_u64).unwrap_or(0);
    let changesets = result.get("changesets").and_then(Value::as_array);
    let mut changes = Vec::new();
    if let Some(rows) = changesets {
        for row in rows {
            let text = |key: &str| row.get(key).and_then(Value::as_str).unwrap_or("");
            let node: String = text("node").chars().take(12).collect();
            let desc = text("desc").split('\n').next().unwrap_or("");
            changes.push(format!("{node} · {} · {desc}", text("branch")));
        }
    }
    let truncated = total > changesets.map_or(0, |rows| rows.len()) as u64;
    let execute = (total > 0).then(|| {
        let execute = direction.execute_word();
        let mut payload = Map::new();
        payload.insert("name".into(), Value::String(name.to_string()));
        payload.insert("url".into(), Value::String(url.to_string()));
        payload.insert("confirm".into(), Value::Bool(true));
        if let Some(preview) = result.get("preview") {
            payload.insert("preview".into(), preview.clone());
        }
        RemoteExecuteAction {
            direction,
            action: direction.execute_action(),
            label: execute,
            button_text: format!("{execute}…"),
            icon: direction.execute_icon(),
            confirm_title: format!("{execute} ({total})?"),
            confirm_message: url.to_string(),
            confirm_label: execute,
            payload: Value::Object(payload),
        }
    });
    RemotePreviewView {
        heading: format!("{} · {total}", direction.label()),
        changes,
        truncated,
        execute,
    }
}

pub fn remote_preview_controls(item: &RemoteItem) -> [RemotePreviewControl; 2] {
    let name = item.name.as_str();
    let url = item.url.as_deref().unwrap_or("");
    [
        remote_preview_check(RemotePreviewDirection::Incoming, name, url),
        remote_preview_check(RemotePreviewDirection::Outgoing, name, url),
    ]
}

/// `remotePanel(pane, sid, data, op)` shape: notices, rows, add dialog and Hg preview controls.
pub fn remote_panel_view(vcs: &str, has_session: bool, panel: &RemotePanel) -> RemotePanelView {
    if has_session && panel.items.is_empty() {
        return RemotePanelView {
            empty_notice: Some(REMOTES_NOT_SET.to_string()),
            notice: None,
            rows: Vec::new(),
            add: None,
            previews: Vec::new(),
        };
    }
    let hg = vcs == "hg";
    let notice = if hg {
        has_session.then_some(HG_SESSION_NOTICE)
    } else {
        (!has_session).then_some(GIT_CREDENTIALS_NOTICE)
    };
    let add = (!has_session).then(|| remote_add_dialog(vcs, panel.items.len()));
    let previews = if hg && has_session {
        panel.items.iter().map(remote_preview_controls).collect()
    } else {
        Vec::new()
    };
    RemotePanelView {
        empty_notice: None,
        notice,
        rows: remote_rows(vcs, panel),
        add,
        previews,
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RemoteConfigureError {
    pub message: &'static str,
    pub status: u16,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RemoteConfigureOutcome {
    Edit,
    Select {
        branch: String,
        push: String,
        pull: String,
        /// Hg writes branch remote selections into the Share's remotes settings when private paths own it.
        private_settings: bool,
    },
}

fn valid_configured_remote_name(name: &str) -> bool {
    let count = name.chars().count();
    if count == 0 || count > 200 || name.contains("..") {
        return false;
    }
    let mut chars = name.chars();
    let Some(first) = chars.next() else { return false };
    (first.is_ascii_alphanumeric() || first == '_')
        && chars.all(|c| c.is_ascii_alphanumeric() || matches!(c, '_' | '.' | '/' | '-'))
}

/// `gitflow._valid_branch`: Git `check-ref-format --branch` rules used before saving remote choices.
fn valid_git_branch(name: &str) -> bool {
    if name.is_empty()
        || name == "@"
        || name.starts_with('-')
        || name.starts_with('/')
        || name.ends_with('/')
        || name.ends_with('.')
        || name.contains("..")
        || name.contains("//")
        || name.contains("@{")
    {
        return false;
    }
    if name
        .chars()
        .any(|c| c.is_ascii_control() || c == ' ' || matches!(c, '~' | '^' | ':' | '?' | '*' | '[' | '\\'))
    {
        return false;
    }
    name.split('/')
        .all(|part| !part.is_empty() && !part.starts_with('.') && !part.ends_with(".lock"))
}

/// `hgremote.destination`: trusted local folder or HTTPS/SSH URL without passwords/query/fragment.
pub fn valid_hg_destination(value: &str) -> bool {
    if value.is_empty()
        || value.chars().any(|c| (c as u32) < 32)
        || value.contains(['$', '?', '#'])
    {
        return false;
    }
    if std::path::Path::new(value).is_absolute() {
        return true;
    }
    let Some((scheme, rest)) = value.split_once("://") else { return false };
    if scheme != "https" && scheme != "ssh" {
        return false;
    }
    if value.chars().any(char::is_whitespace) {
        return false;
    }
    let authority = rest.split('/').next().unwrap_or("");
    let host_port = if let Some((userinfo, host_port)) = authority.rsplit_once('@') {
        if scheme == "https" || userinfo.contains(':') {
            return false;
        }
        host_port
    } else {
        authority
    };
    if let Some(bracketed) = host_port.strip_prefix('[') {
        let Some((host, after)) = bracketed.split_once(']') else { return false };
        return host.parse::<std::net::Ipv6Addr>().is_ok()
            && (after.is_empty() || after.starts_with(':'));
    }
    let host = host_port.split(':').next().unwrap_or("");
    !host.is_empty() && !host.starts_with('-')
}

/// Validation and selection of `remote_choices.configure` for `remote-select` and `remote-edit`.
/// `data` is the POST body; `current_panel` is the live `panel(root, branch, main=...)` value.
pub fn remote_configure_check(
    vcs: &str,
    current_branch: Option<&str>,
    current_panel: &Value,
    data: &Value,
) -> Result<RemoteConfigureOutcome, RemoteConfigureError> {
    let fail = |message: &'static str, status: u16| Err(RemoteConfigureError { message, status });
    if data.get("confirm") != Some(&Value::Bool(true)) {
        return fail(CONFIRM_REMOTE_CHANGE, 400);
    }
    let branch = crate::checkout::js_truthy(data.get("session"))
        .then(|| current_branch.unwrap_or("").to_string());
    let panel = RemotePanel::from_value(current_panel);
    if data.get("expected") != Some(current_panel) {
        return fail(STALE, 409);
    }
    let Some(name) = data.get("name").and_then(Value::as_str) else {
        return fail(STALE, 409);
    };
    let Some(item) = panel.items.iter().find(|row| row.name == name) else {
        return fail(STALE, 409);
    };
    let hg = vcs == "hg";
    if !hg && !valid_configured_remote_name(name) {
        return fail(INVALID_GIT_REMOTE_NAME, 400);
    }
    if data.get("action").and_then(Value::as_str) == Some("remote-edit") {
        if !item.editable {
            return fail(STALE, 409);
        }
        let url = data.get("url").and_then(Value::as_str);
        if hg {
            if !url.is_some_and(|u| u.chars().count() < 2048 && valid_hg_destination(u)) {
                return fail(INVALID_HG_PATH, 400);
            }
        } else if !url.is_some_and(crate::gitops::valid_remote_url) {
            return fail(INVALID_GIT_REMOTE_URL, 400);
        }
        return Ok(RemoteConfigureOutcome::Edit);
    }
    let direction = data.get("direction").and_then(Value::as_str);
    let branch = branch.as_deref().unwrap_or("");
    if branch.is_empty() || !matches!(direction, Some("push" | "pull" | "both")) {
        return fail(STALE, 409);
    }
    if !hg && !valid_git_branch(branch) {
        return fail(STALE, 409);
    }
    let direction = direction.unwrap_or("");
    let pick = |key: &str, defaults: Option<&String>| {
        if direction == key || direction == "both" {
            name.to_string()
        } else {
            defaults.cloned().unwrap_or_default()
        }
    };
    Ok(RemoteConfigureOutcome::Select {
        branch: branch.to_string(),
        push: pick("push", panel.push.as_ref()),
        pull: pick("pull", panel.pull.as_ref()),
        private_settings: hg && panel.private,
    })
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct GitRemoteSavePlan {
    pub branch: String,
    /// `git` arguments after the executable, in execution order (`config --local ...`).
    pub commands: Vec<Vec<String>>,
}

/// `remote_choices._save_git`: save the selected push/pull remotes on a Git branch.
/// `has_merge` mirrors `git config --get branch.<branch>.merge`; `has_pending_local` mirrors the local
/// `branch.<branch>.freehandRemote` key. An incomplete selection stores one pending direction instead of
/// changing the upstream; a complete selection pins push and pull, fills merge only when absent, and
/// removes a pending key after both directions are configured.
pub fn git_remote_save_plan(
    branch: &str,
    push: &str,
    pull: &str,
    has_merge: bool,
    has_pending_local: bool,
) -> Result<GitRemoteSavePlan, RemoteConfigureError> {
    if !valid_git_branch(branch) {
        return Err(RemoteConfigureError {
            message: STALE,
            status: 409,
        });
    }
    let key = |suffix: &str| format!("branch.{branch}.{suffix}");
    let arg = |value: &str| value.to_string();
    let mut commands = Vec::new();
    if push.is_empty() || pull.is_empty() {
        let value = if !push.is_empty() {
            format!("push {push}")
        } else {
            format!("pull {pull}")
        };
        commands.push(vec![
            arg("config"),
            arg("--local"),
            key("freehandRemote"),
            value,
        ]);
    } else {
        commands.push(vec![
            arg("config"),
            arg("--local"),
            key("pushRemote"),
            arg(push),
        ]);
        if !has_merge {
            commands.push(vec![
                arg("config"),
                arg("--local"),
                key("merge"),
                format!("refs/heads/{branch}"),
            ]);
        }
        commands.push(vec![
            arg("config"),
            arg("--local"),
            key("remote"),
            arg(pull),
        ]);
        if has_pending_local {
            commands.push(vec![
                arg("config"),
                arg("--local"),
                arg("--unset"),
                key("freehandRemote"),
            ]);
        }
    }
    Ok(GitRemoteSavePlan {
        branch: branch.to_string(),
        commands,
    })
}

/// `remote_choices.configure` Hg branch: replace one branch's `{push, pull}` entry in the remotes
/// settings object (`.remotes.json`), preserving every other branch. Non-object input behaves like
/// `workbench.read_json`'s `{}` fallback.
pub fn hg_remote_settings_update(existing: &Value, branch: &str, push: &str, pull: &str) -> Value {
    let mut prefs = existing.as_object().cloned().unwrap_or_default();
    prefs.insert(
        branch.to_string(),
        json!({"push": push, "pull": pull}),
    );
    Value::Object(prefs)
}

pub const MANAGE_REMOTES_IN_PROJECT: &str =
    "Manage remote addresses in Project → Remotes. 请在项目的远程仓库分页管理地址。";
pub const SELECT_TRUSTED_PROJECT: &str =
    "Select a trusted project first. 请先选择受信任的项目。";
pub const CHOOSE_PROJECT_REPOSITORY: &str = "Choose the project repository.";
pub const SELECT_CONVERSATION_FIRST: &str = "Select a conversation first.";

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RemoteScopeError {
    pub message: &'static str,
    pub status: u16,
}

/// `Workbench.post` guard for the `git` route: with a session, address actions are rejected and
/// everything else continues into the session context; without a session, only trusted project
/// folder actions are allowed (`worktree-add/remove`, address actions, and the Hg Share worktree
/// actions), and Hg add/remove must explicitly target the main repository (`mainPaths is True`).
/// `vcs` is the detected project VCS (or empty for none), `trusted` is `session.trust(cwd) is True`,
/// and `expected_cwd_matches` compares the request's `expected_cwd` with the resolved project folder.
pub fn git_remote_scope_check(
    vcs: &str,
    trusted: bool,
    expected_cwd_matches: bool,
    data: &Value,
) -> Result<(), RemoteScopeError> {
    let action = data.get("action").and_then(Value::as_str).unwrap_or("");
    let address = matches!(action, "remote-add" | "remote-edit" | "remote-remove");
    let has_session = crate::checkout::js_truthy(data.get("session"));
    if has_session {
        return if address {
            Err(RemoteScopeError {
                message: MANAGE_REMOTES_IN_PROJECT,
                status: 409,
            })
        } else {
            Ok(())
        };
    }
    if !(trusted && expected_cwd_matches) {
        return Err(RemoteScopeError {
            message: SELECT_TRUSTED_PROJECT,
            status: 403,
        });
    }
    let hg = vcs == "hg";
    if hg
        && matches!(action, "remote-add" | "remote-remove")
        && data.get("mainPaths") != Some(&Value::Bool(true))
    {
        return Err(RemoteScopeError {
            message: CHOOSE_PROJECT_REPOSITORY,
            status: 409,
        });
    }
    let hg_tree = hg
        && matches!(
            action,
            "worktree-register" | "worktree-forget" | "worktree-hide" | "worktree-dismiss"
        );
    if matches!(action, "worktree-add" | "worktree-remove") || address || hg_tree {
        Ok(())
    } else {
        Err(RemoteScopeError {
            message: SELECT_CONVERSATION_FIRST,
            status: 409,
        })
    }
}


/// `remote_choices.display_address`: Git URLs may contain credentials; never send userinfo, query
/// strings or fragments to the browser. SCP-style `user@host:path` becomes `ssh://host/path`.
pub fn display_address(url: &str) -> String {
    if url.starts_with('/') {
        return url.to_string();
    }
    let scp_ok = if let Some((host_part, path)) = url.split_once(':') {
        !path.starts_with("//")
            && !path.is_empty()
            && path.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, '_' | '.' | '/' | '-'))
            && {
                let host = host_part.rsplit_once('@').map(|(_, host)| host).unwrap_or(host_part);
                let user_ok = host_part
                    .rsplit_once('@')
                    .map(|(user, _)| {
                        !user.is_empty()
                            && user.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, '_' | '.' | '-'))
                    })
                    .unwrap_or(true);
                user_ok
                    && !host.is_empty()
                    && host.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, '_' | '.' | '-'))
            }
    } else {
        false
    };
    if scp_ok {
        let (host_part, path) = url.split_once(':').unwrap_or(("", ""));
        let host = host_part.rsplit_once('@').map(|(_, host)| host).unwrap_or(host_part);
        return format!("ssh://{host}/{path}");
    }
    let Some((scheme, rest)) = url.split_once("://") else {
        return String::new();
    };
    if !matches!(scheme, "https" | "http" | "ssh" | "git") {
        return String::new();
    }
    let authority_end = rest.find(['/', '?', '#']).unwrap_or(rest.len());
    let authority = &rest[..authority_end];
    let host_port = authority.rsplit_once('@').map(|(_, host)| host).unwrap_or(authority);
    let host = if host_port.starts_with('[') {
        match host_port.strip_prefix('[').and_then(|s| s.split_once(']')) {
            Some((host, after)) if host.parse::<std::net::Ipv6Addr>().is_ok()
                && (after.is_empty() || after.starts_with(':')) => host,
            _ => return String::new(),
        }
    } else {
        let host = host_port.split(':').next().unwrap_or("");
        if host.is_empty()
            || host.starts_with('-')
            || !host.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | '_'))
        {
            return String::new();
        }
        host
    };
    let _ = host;
    // Python urlsplit accepts an empty hostname only as failure; port validity is not checked here.
    if host_port.starts_with(':') || host_port.ends_with(':') {
        return String::new();
    }
    let mut path_and_more = &rest[authority_end..];
    if let Some(pos) = path_and_more.find(['?', '#']) {
        path_and_more = &path_and_more[..pos];
    }
    if host_port.is_empty() {
        return String::new();
    }
    format!("{scheme}://{host_port}{path_and_more}")
}

/// `mainline_push._display`: fields attached to the Hg `push-info` response.
pub fn mainline_display(name: &str, push: &str, pull: &str) -> Value {
    let address = display_address(push);
    let repository = if address.starts_with('/') {
        std::path::Path::new(&address)
            .file_name()
            .and_then(|name| name.to_str())
            .unwrap_or("")
            .to_string()
    } else {
        let rest = address.split_once("://").map(|(_, rest)| rest).unwrap_or("");
        let path = rest.split_once('/').map(|(_, path)| path).unwrap_or("");
        path.trim_matches('/').to_string()
    };
    let repository = repository.strip_suffix(".git").unwrap_or(&repository).to_string();
    json!({
        "remoteName": name,
        "repository": repository,
        "pushAddress": address,
        "pullAddress": display_address(pull),
    })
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

    #[test]
    fn remote_panel_view_covers_empty_notices_add_dialogs_and_hg_previews() {
        let git_items = json!({
            "items": [{"name": "origin", "address": "https://example/repo", "editable": true}]
        });
        let git_panel = RemotePanel::from_value(&git_items);
        assert!(!git_panel.private);

        let empty_session = remote_panel_view("hg", true, &RemotePanel::default());
        assert_eq!(empty_session.empty_notice.as_deref(), Some(REMOTES_NOT_SET));
        assert!(empty_session.notice.is_none());
        assert!(empty_session.rows.is_empty());
        assert!(empty_session.add.is_none());
        assert!(empty_session.previews.is_empty());

        let git_project = remote_panel_view("git", false, &git_panel);
        assert!(git_project.empty_notice.is_none());
        assert_eq!(git_project.notice, Some(GIT_CREDENTIALS_NOTICE));
        assert_eq!(git_project.rows.len(), 1);
        assert!(git_project.previews.is_empty());
        let add = git_project.add.expect("Git add action");
        assert_eq!(add.action_label, "Add remote…");
        assert_eq!(add.icon, "plus");
        assert_eq!(add.name_title, "Remote name");
        assert_eq!(add.name_message, "For example: origin");
        assert_eq!(add.name_initial, "");
        assert_eq!(add.url_title, Some("Remote URL"));
        assert_eq!(add.url_message, "HTTPS or git@host:repository; no embedded passwords.");
        assert!(add.confirm.is_none());

        let git_session = remote_panel_view("git", true, &git_panel);
        assert!(git_session.notice.is_none());
        assert!(git_session.add.is_none());
        assert!(git_session.previews.is_empty());

        let hg_items = json!({
            "branch": "default",
            "push": "default-push",
            "pull": "default",
            "private": true,
            "items": [
                {"name": "default", "url": "/srv/main", "address": "/srv/main", "editable": true},
                {"name": "default-push", "url": "/srv/push", "address": "/srv/push", "editable": true}
            ]
        });
        let hg_panel = RemotePanel::from_value(&hg_items);
        assert!(hg_panel.private);
        let hg_project = remote_panel_view("hg", false, &hg_panel);
        assert!(hg_project.notice.is_none());
        assert!(hg_project.previews.is_empty());
        let add = hg_project.add.expect("Hg add action");
        assert_eq!(add.action_label, "Add path…");
        assert_eq!(add.name_title, "Path name");
        assert_eq!(add.name_message, "default / default-push");
        assert_eq!(add.name_initial, "");
        assert_eq!(add.url_title, None);
        assert_eq!(add.url_message, "HTTPS, SSH or trusted local folder. No passwords.");
        assert_eq!(
            add.confirm,
            Some(RemoteAddConfirm {
                title: "Save repository path?",
                action: "Save",
            })
        );
        let empty_hg = remote_panel_view("hg", false, &RemotePanel::default());
        assert_eq!(empty_hg.add.expect("empty Hg add").name_initial, "default");
        assert!(empty_hg.rows.is_empty());

        let hg_session = remote_panel_view("hg", true, &hg_panel);
        assert_eq!(hg_session.notice, Some(HG_SESSION_NOTICE));
        assert!(hg_session.add.is_none());
        assert_eq!(hg_session.rows.len(), 2);
        assert_eq!(hg_session.previews.len(), 2);
        let controls = &hg_session.previews[0];
        assert_eq!(controls[0].direction, RemotePreviewDirection::Incoming);
        assert_eq!(controls[0].label, "Incoming");
        assert_eq!(controls[0].icon, "download");
        assert_eq!(controls[0].confirm_title, "Incoming");
        assert_eq!(controls[0].confirm_message, "/srv/main");
        assert_eq!(controls[0].confirm_action, "Check");
        assert_eq!(controls[0].request_action, "incoming");
        assert_eq!(
            controls[0].payload,
            json!({"name": "default", "url": "/srv/main", "confirm": true})
        );
        assert_eq!(controls[1].direction, RemotePreviewDirection::Outgoing);
        assert_eq!(controls[1].label, "Outgoing");
        assert_eq!(controls[1].icon, "external");
        assert_eq!(controls[1].request_action, "outgoing");
        assert_eq!(
            controls[1].payload,
            json!({"name": "default", "url": "/srv/main", "confirm": true})
        );
    }

    #[test]
    fn remote_preview_result_and_add_request_match_hg_panel_flow() {
        assert_eq!(remote_add_request("git", "", "https://x/y", true), None);
        assert_eq!(remote_add_request("git", "origin", "", true), None);
        assert_eq!(remote_add_request("hg", "default", "/srv/repo", false), None);
        assert_eq!(
            remote_add_request("git", "origin", "https://x/y", false),
            Some(json!({
                "name": "origin",
                "url": "https://x/y",
                "confirm": true
            }))
        );
        assert_eq!(
            remote_add_request("hg", "default", "/srv/repo", true),
            Some(json!({
                "name": "default",
                "url": "/srv/repo",
                "mainPaths": true,
                "confirm": true
            }))
        );

        let result = json!({
            "total": 150,
            "changesets": [
                {
                    "node": "0123456789abcdef0123456789abcdef01234567",
                    "branch": "feature",
                    "desc": "First line\nsecond line"
                },
                {"node": "short", "branch": "default", "desc": "Only line"}
            ],
            "preview": "digest-1"
        });
        let outgoing = remote_preview_result(
            RemotePreviewDirection::Outgoing,
            "default-push",
            "/srv/push",
            &result,
        );
        assert_eq!(outgoing.heading, "Outgoing · 150");
        assert_eq!(
            outgoing.changes,
            vec![
                "0123456789ab · feature · First line".to_string(),
                "short · default · Only line".to_string(),
            ]
        );
        assert!(outgoing.truncated);
        let execute = outgoing.execute.expect("execute action");
        assert_eq!(execute.direction, RemotePreviewDirection::Outgoing);
        assert_eq!(execute.action, "push");
        assert_eq!(execute.label, "Push");
        assert_eq!(execute.button_text, "Push…");
        assert_eq!(execute.icon, "pushArrow");
        assert_eq!(execute.confirm_title, "Push (150)?");
        assert_eq!(execute.confirm_message, "/srv/push");
        assert_eq!(execute.confirm_label, "Push");
        assert_eq!(
            execute.payload,
            json!({
                "name": "default-push",
                "url": "/srv/push",
                "confirm": true,
                "preview": "digest-1"
            })
        );

        let incoming = remote_preview_result(
            RemotePreviewDirection::Incoming,
            "default",
            "/srv/main",
            &json!({"total": 1, "changesets": [{"node": "abcdef", "branch": "default", "desc": "One"}]}),
        );
        assert_eq!(incoming.heading, "Incoming · 1");
        assert!(!incoming.truncated);
        let pull = incoming.execute.expect("pull action");
        assert_eq!(pull.action, "pull");
        assert_eq!(pull.label, "Pull");
        assert_eq!(pull.button_text, "Pull…");
        assert_eq!(pull.icon, "pullArrow");
        assert_eq!(pull.confirm_title, "Pull (1)?");
        assert_eq!(
            pull.payload,
            json!({"name": "default", "url": "/srv/main", "confirm": true})
        );

        let empty = remote_preview_result(
            RemotePreviewDirection::Incoming,
            "default",
            "/srv/main",
            &json!({"total": 0, "changesets": [], "preview": "digest-0"}),
        );
        assert_eq!(empty.heading, "Incoming · 0");
        assert!(empty.changes.is_empty());
        assert!(!empty.truncated);
        assert!(empty.execute.is_none());
    }

    #[test]
    fn configure_validation_checks_confirm_expected_item_direction_and_urls() {
        let panel = json!({
            "branch": "feat",
            "push": "origin",
            "pull": "upstream",
            "items": [
                {"name": "origin", "address": "https://example/repo", "editable": true},
                {"name": "upstream", "address": "https://example/up", "editable": false},
                {"name": "-bad", "address": "https://example/bad", "editable": true}
            ]
        });
        let edit = json!({
            "session": "sid-1", "action": "remote-edit", "confirm": true, "name": "origin",
            "expected": panel, "url": "https://example/new"
        });
        let mut missing_confirm = edit.clone();
        missing_confirm.as_object_mut().unwrap().remove("confirm");
        let error = remote_configure_check("git", Some("feat"), &panel, &missing_confirm).unwrap_err();
        assert_eq!((error.message, error.status), (CONFIRM_REMOTE_CHANGE, 400));
        let mut no_confirm = edit.clone();
        no_confirm["confirm"] = json!("true");
        assert!(remote_configure_check("git", Some("feat"), &panel, &no_confirm).is_err());

        let mut stale = edit.clone();
        stale["expected"]["push"] = json!("elsewhere");
        let error = remote_configure_check("git", Some("feat"), &panel, &stale).unwrap_err();
        assert_eq!((error.message, error.status), (STALE, 409));
        let mut unknown = edit.clone();
        unknown["name"] = json!("missing");
        assert_eq!(remote_configure_check("git", Some("feat"), &panel, &unknown).unwrap_err().message, STALE);
        let mut locked = edit.clone();
        locked["name"] = json!("upstream");
        assert_eq!(remote_configure_check("git", Some("feat"), &panel, &locked).unwrap_err().message, STALE);

        assert_eq!(
            remote_configure_check("git", Some("feat"), &panel, &edit),
            Ok(RemoteConfigureOutcome::Edit)
        );
        let mut bad_url = edit.clone();
        bad_url["url"] = json!("http://example/repo");
        let error = remote_configure_check("git", Some("feat"), &panel, &bad_url).unwrap_err();
        assert_eq!((error.message, error.status), (INVALID_GIT_REMOTE_URL, 400));
        let mut bad_name = edit.clone();
        bad_name["name"] = json!("-bad");
        let error = remote_configure_check("git", Some("feat"), &panel, &bad_name).unwrap_err();
        assert_eq!((error.message, error.status), (INVALID_GIT_REMOTE_NAME, 400));

        let select = |direction: &str| {
            json!({
                "session": "sid-1", "action": "remote-select", "confirm": true, "name": "origin",
                "expected": panel, "direction": direction
            })
        };
        assert_eq!(
            remote_configure_check("git", Some("feat"), &panel, &select("both")),
            Ok(RemoteConfigureOutcome::Select {
                branch: "feat".into(),
                push: "origin".into(),
                pull: "origin".into(),
                private_settings: false,
            })
        );
        assert_eq!(
            remote_configure_check("git", Some("feat"), &panel, &select("push")),
            Ok(RemoteConfigureOutcome::Select {
                branch: "feat".into(),
                push: "origin".into(),
                pull: "upstream".into(),
                private_settings: false,
            })
        );
        assert_eq!(
            remote_configure_check("git", Some("feat"), &panel, &select("pull")),
            Ok(RemoteConfigureOutcome::Select {
                branch: "feat".into(),
                push: "origin".into(),
                pull: "origin".into(),
                private_settings: false,
            })
        );
        assert_eq!(
            remote_configure_check("git", Some("feat"), &panel, &select("sideways")).unwrap_err().message,
            STALE
        );
        assert_eq!(remote_configure_check("git", None, &panel, &select("both")).unwrap_err().message, STALE);
        assert_eq!(remote_configure_check("git", Some("-bad"), &panel, &select("both")).unwrap_err().message, STALE);

        let hg_panel = json!({
            "branch": "default",
            "push": "default-push",
            "pull": "default",
            "private": true,
            "items": [
                {"name": "default", "url": "/srv/main", "address": "/srv/main", "editable": true}
            ]
        });
        let mut hg_edit = json!({
            "session": "sid-1", "action": "remote-edit", "confirm": true, "name": "default",
            "expected": hg_panel, "url": "ssh://user@host/repo"
        });
        assert_eq!(
            remote_configure_check("hg", Some("default"), &hg_panel, &hg_edit),
            Ok(RemoteConfigureOutcome::Edit)
        );
        hg_edit["url"] = json!("https://user@host/repo");
        let error = remote_configure_check("hg", Some("default"), &hg_panel, &hg_edit).unwrap_err();
        assert_eq!((error.message, error.status), (INVALID_HG_PATH, 400));
        let hg_select = json!({
            "session": "sid-1", "action": "remote-select", "confirm": true, "name": "default",
            "expected": hg_panel, "direction": "pull"
        });
        assert_eq!(
            remote_configure_check("hg", Some("default"), &hg_panel, &hg_select),
            Ok(RemoteConfigureOutcome::Select {
                branch: "default".into(),
                push: "default-push".into(),
                pull: "default".into(),
                private_settings: true,
            })
        );
    }

    #[test]
    fn hg_destination_accepts_local_folders_or_https_ssh_without_credentials_or_extras() {
        for valid in [
            "/srv/repo",
            "/srv/a b",
            "/srv/é",
            "https://host/repo",
            "https://host",
            "https://host:22/repo",
            "https://[::1]/repo",
            "ssh://user@host/repo",
            "ssh://host/repo",
            "ssh://user@host:22/repo",
        ] {
            assert!(valid_hg_destination(valid), "expected valid: {valid:?}");
        }
        for invalid in [
            "",
            "relative/path",
            "/srv/$repo",
            "/srv/a#b",
            "/srv/a?b",
            "/srv/a\tb",
            "https://user@host/repo",
            "https://user:pass@host/repo",
            "ssh://user:pass@host/repo",
            "ssh://-host/repo",
            "https://-host/repo",
            "http://host/repo",
            "file:///srv/repo",
            "https:///repo",
            "ssh:///repo",
            "https://host/a\nb",
            "https://[bad]/repo",
            "https://host/repo?x",
            "https://host/repo#x",
        ] {
            assert!(!valid_hg_destination(invalid), "expected invalid: {invalid:?}");
        }
    }

    #[test]
    fn git_remote_save_plan_matches_partial_and_complete_config_writes() {
        let invalid = git_remote_save_plan("-bad", "origin", "origin", false, false).unwrap_err();
        assert_eq!((invalid.message, invalid.status), (STALE, 409));
        let neither = git_remote_save_plan("feat", "", "", false, false).unwrap();
        assert_eq!(
            neither.commands,
            vec![vec!["config", "--local", "branch.feat.freehandRemote", "pull "]]
        );

        let plan = git_remote_save_plan("feat", "origin", "", false, true).unwrap();
        assert_eq!(plan.branch, "feat");
        assert_eq!(
            plan.commands,
            vec![vec![
                "config",
                "--local",
                "branch.feat.freehandRemote",
                "push origin"
            ]]
        );

        let plan = git_remote_save_plan("feat/x", "", "upstream", true, false).unwrap();
        assert_eq!(
            plan.commands,
            vec![vec![
                "config",
                "--local",
                "branch.feat/x.freehandRemote",
                "pull upstream"
            ]]
        );

        let plan = git_remote_save_plan("feat", "origin", "upstream", false, true).unwrap();
        assert_eq!(
            plan.commands,
            vec![
                vec!["config", "--local", "branch.feat.pushRemote", "origin"],
                vec!["config", "--local", "branch.feat.merge", "refs/heads/feat"],
                vec!["config", "--local", "branch.feat.remote", "upstream"],
                vec!["config", "--local", "--unset", "branch.feat.freehandRemote"],
            ]
        );

        let plan = git_remote_save_plan("feat", "origin", "upstream", true, false).unwrap();
        assert_eq!(
            plan.commands,
            vec![
                vec!["config", "--local", "branch.feat.pushRemote", "origin"],
                vec!["config", "--local", "branch.feat.remote", "upstream"],
            ]
        );
    }

    #[test]
    fn hg_remote_settings_update_replaces_one_branch_and_keeps_the_rest() {
        let existing = json!({
            "default": {"push": "default-push", "pull": "default"},
            "other": {"push": "a", "pull": "b"},
            "meta": {"version": 1}
        });
        let updated = hg_remote_settings_update(&existing, "feature", "up", "down");
        assert_eq!(
            updated["feature"],
            json!({"push": "up", "pull": "down"})
        );
        assert_eq!(updated["default"], existing["default"]);
        assert_eq!(updated["other"], existing["other"]);
        assert_eq!(updated["meta"], existing["meta"]);
        let replaced = hg_remote_settings_update(
            &json!({"feature": {"push": "old", "pull": "old", "extra": true}}),
            "feature",
            "only-push",
            "",
        );
        assert_eq!(replaced["feature"], json!({"push": "only-push", "pull": ""}));
        assert_eq!(
            hg_remote_settings_update(&json!([]), "default", "d", "d"),
            json!({"default": {"push": "d", "pull": "d"}})
        );
    }

    #[test]
    fn git_remote_scope_check_separates_session_and_trusted_project_actions() {
        let err = |result: Result<(), RemoteScopeError>| {
            let e = result.unwrap_err();
            (e.message, e.status)
        };
        let session_add = json!({"session": "sid", "action": "remote-add", "name": "origin"});
        assert_eq!(
            err(git_remote_scope_check("git", true, true, &session_add)),
            (MANAGE_REMOTES_IN_PROJECT, 409)
        );
        let session_select = json!({"session": "sid", "action": "remote-select"});
        assert!(git_remote_scope_check("git", false, false, &session_select).is_ok());
        let session_remove = json!({"session": "sid", "action": "remote-remove"});
        assert_eq!(
            err(git_remote_scope_check("git", true, true, &session_remove)),
            (MANAGE_REMOTES_IN_PROJECT, 409)
        );

        let project_add = json!({"action": "remote-add", "mainPaths": true});
        assert_eq!(
            err(git_remote_scope_check("git", false, true, &project_add)),
            (SELECT_TRUSTED_PROJECT, 403)
        );
        assert_eq!(
            err(git_remote_scope_check("git", true, false, &project_add)),
            (SELECT_TRUSTED_PROJECT, 403)
        );
        assert!(git_remote_scope_check("git", true, true, &project_add).is_ok());
        let edit = json!({"action": "remote-edit"});
        assert!(git_remote_scope_check("git", true, true, &edit).is_ok());
        let worktree = json!({"action": "worktree-add"});
        assert!(git_remote_scope_check("git", true, true, &worktree).is_ok());
        let branch_new = json!({"action": "branch-new"});
        assert_eq!(
            err(git_remote_scope_check("git", true, true, &branch_new)),
            (SELECT_CONVERSATION_FIRST, 409)
        );
        let hg_register = json!({"action": "worktree-register"});
        assert!(git_remote_scope_check("hg", true, true, &hg_register).is_ok());
        assert_eq!(
            err(git_remote_scope_check("git", true, true, &hg_register)),
            (SELECT_CONVERSATION_FIRST, 409)
        );
        let hg_add = json!({"action": "remote-add"});
        assert_eq!(
            err(git_remote_scope_check("hg", true, true, &hg_add)),
            (CHOOSE_PROJECT_REPOSITORY, 409)
        );
        let mut hg_add_false = hg_add.clone();
        hg_add_false["mainPaths"] = json!(false);
        assert_eq!(
            err(git_remote_scope_check("hg", true, true, &hg_add_false)),
            (CHOOSE_PROJECT_REPOSITORY, 409)
        );
        let hg_add_true = json!({"action": "remote-add", "mainPaths": true});
        assert!(git_remote_scope_check("hg", true, true, &hg_add_true).is_ok());
        let hg_remove = json!({"action": "remote-remove"});
        assert_eq!(
            err(git_remote_scope_check("hg", true, true, &hg_remove)),
            (CHOOSE_PROJECT_REPOSITORY, 409)
        );
        let hg_edit = json!({"action": "remote-edit"});
        assert!(git_remote_scope_check("hg", true, true, &hg_edit).is_ok());
        let session_empty = json!({"session": "", "action": "remote-add", "mainPaths": true});
        assert!(git_remote_scope_check("hg", true, true, &session_empty).is_ok());
    }

    #[test]
    fn display_address_strips_credentials_and_builds_mainline_display() {
        assert_eq!(display_address("/srv/repo"), "/srv/repo");
        assert_eq!(display_address("git@github.com:org/repo.git"), "ssh://github.com/org/repo.git");
        assert_eq!(
            display_address("https://user:pass@example.com/org/repo.git?x=1#frag"),
            "https://example.com/org/repo.git"
        );
        assert_eq!(display_address("not a url"), "");
        assert_eq!(display_address("ftp://example.com/x"), "");
        assert_eq!(display_address("https://example.com:bad/x"), "https://example.com:bad/x");
        let shown = mainline_display("origin", "git@github.com:org/repo.git", "https://u:p@example.com/Pull.git?q");
        assert_eq!(shown["remoteName"], "origin");
        assert_eq!(shown["repository"], "org/repo");
        assert_eq!(shown["pushAddress"], "ssh://github.com/org/repo.git");
        assert_eq!(shown["pullAddress"], "https://example.com/Pull.git");
    }
}
