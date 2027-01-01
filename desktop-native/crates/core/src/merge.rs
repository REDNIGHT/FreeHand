//! Merge target selection and merge action rules — pure port of `web/merge-target.js`.

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct MergeRef {
    #[serde(default)]
    pub path: String,
    #[serde(default)]
    pub branch: String,
    #[serde(default)]
    pub bookmark: String,
    #[serde(default)]
    pub node: String,
    #[serde(flatten)]
    pub extra: BTreeMap<String, Value>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct MergeState {
    #[serde(default)]
    pub vcs: String,
    #[serde(default)]
    pub cwd: String,
    #[serde(default)]
    pub root: String,
    #[serde(default, rename = "mainRoot")]
    pub main_root: String,
    #[serde(default, rename = "worktreeBase")]
    pub worktree_base: String,
    #[serde(default)]
    pub branch: String,
    #[serde(default)]
    pub bookmark: String,
    #[serde(default)]
    pub target: String,
    #[serde(default, rename = "pendingTarget")]
    pub pending_target: Option<String>,
    #[serde(default, rename = "targetBookmark")]
    pub target_bookmark: String,
    #[serde(default)]
    pub destination: Option<MergeRef>,
    #[serde(default)]
    pub merged: Option<bool>,
    #[serde(default)]
    pub incoming: Option<bool>,
    #[serde(default)]
    pub ahead: u64,
    #[serde(default)]
    pub behind: u64,
    #[serde(default)]
    pub changes: bool,
    #[serde(default, rename = "aiMerge")]
    pub ai_merge: bool,
    #[serde(default)]
    pub preview: bool,
    #[serde(default)]
    pub branches: Vec<String>,
    #[serde(default)]
    pub targets: Vec<MergeRef>,
    #[serde(default)]
    pub branch_error: String,
    #[serde(default)]
    pub assigned_branch: Option<String>,
    #[serde(default, rename = "sourceId")]
    pub source_id: Option<String>,
    #[serde(default, rename = "targetId")]
    pub target_id: Option<String>,
    #[serde(default, rename = "noMainline")]
    pub no_mainline: bool,
}

impl MergeState {
    pub fn is_live(&self) -> bool {
        !self.cwd.is_empty() && !self.preview
    }

    pub fn destination_bookmark(&self) -> &str {
        self.destination.as_ref().map(|d| d.bookmark.as_str()).unwrap_or("")
    }

    pub fn destination_path(&self) -> &str {
        self.destination.as_ref().map(|d| d.path.as_str()).unwrap_or("")
    }

    /// `isMainline`: the selected target is this checkout itself.
    pub fn is_mainline(&self) -> bool {
        self.branch == self.target
            && self
                .destination
                .as_ref()
                .map(|dest| dest.path == self.root && self.bookmark == dest.bookmark)
                .unwrap_or(true)
    }
}

/// Composer-only swap between merge controls and the remote Push/Pull row (`showRemote`).
pub fn show_remote(state: &MergeState, composer: bool) -> bool {
    if !composer || !state.branch_error.is_empty() {
        return false;
    }
    let assigned = state.assigned_branch.as_deref().unwrap_or(&state.branch);
    if state.branch != assigned {
        return false;
    }
    if state.preview {
        state.target_bookmark.is_empty() && (state.target.is_empty() || state.target == state.branch)
    } else {
        let source = state.source_id.as_deref().unwrap_or("");
        !source.is_empty()
            && (state.no_mainline || (state.source_id == state.target_id && state.is_mainline()))
    }
}

/// `merge` footer eligibility in the merge-target menu (`composer && !showRemote && (target || targetBookmark)`).
pub fn show_merge_footer(state: &MergeState, composer: bool) -> bool {
    composer && !show_remote(state, composer) && (!state.target.is_empty() || !state.target_bookmark.is_empty())
}

/// `[current, main]` labels, resolving duplicate bookmark names with (current)/(mainline).
pub fn merge_labels(state: &MergeState) -> (String, String) {
    let mut current = state.branch.clone();
    let mut main = state.target.clone();
    if let Some(destination) = &state.destination {
        if current == main {
            if !state.bookmark.is_empty() {
                current = state.bookmark.clone();
            }
            if !destination.bookmark.is_empty() {
                main = destination.bookmark.clone();
            }
            if current == main {
                current.push_str(" (current)");
                main.push_str(" (mainline)");
            }
        }
    }
    (current, main)
}

/// `Merge successful: from → to` (from/to swap when incoming).
pub fn merge_success_note(state: &MergeState) -> String {
    let (current, main) = merge_labels(state);
    let (from, to) = if state.incoming == Some(true) {
        (main, current)
    } else {
        (current, main)
    };
    format!("Merge successful: {from} → {to}")
}

/// `hgTargetFolder`: bookmark folder relative to the worktree base.
pub fn hg_target_folder(path: &str, main: &str, base: &str) -> String {
    if path == main {
        return "Main".into();
    }
    let normalized = path.replace('\\', "/");
    let prefix = format!("{}/", base.trim_end_matches('/'));
    if let Some(rest) = normalized.strip_prefix(&prefix) {
        return rest.to_string();
    }
    normalized
        .split('/')
        .filter(|p| !p.is_empty())
        .next_back()
        .unwrap_or("")
        .to_string()
}

/// Title lines for an Hg target (`hgTargetTitle`).
pub fn hg_target_title(reference: &MergeRef) -> String {
    let mut lines = Vec::new();
    if !reference.bookmark.is_empty() {
        lines.push(format!("Bookmark: {}", reference.bookmark));
    }
    if !reference.branch.is_empty() {
        lines.push(format!("Branch: {}", reference.branch));
    }
    if !reference.path.is_empty() {
        lines.push(format!("Worktree: {}", reference.path));
    }
    lines.join("\n")
}

/// Bookmarks that exist in more than one distinct working folder (`duplicateHgBookmarks`).
pub fn duplicate_hg_bookmarks(refs: &[MergeRef]) -> BTreeSet<String> {
    let mut folders: BTreeMap<&str, &str> = BTreeMap::new();
    let mut repeated = BTreeSet::new();
    for reference in refs {
        if reference.bookmark.is_empty() || reference.path.is_empty() {
            continue;
        }
        if let Some(previous) = folders.get(reference.bookmark.as_str()) {
            if *previous != reference.path {
                repeated.insert(reference.bookmark.clone());
            }
        }
        folders.insert(reference.bookmark.as_str(), reference.path.as_str());
    }
    repeated
}

#[derive(Debug, Clone, PartialEq)]
pub struct HgTargetLabel {
    pub name: String,
    pub title: String,
    pub folder: Option<String>,
}

/// Label data for an Hg target row (`hgTargetLabel`). `ref_label(name, is_bookmark)` formats the
/// leading chip label.
pub fn hg_target_label(
    reference: &MergeRef,
    main: &str,
    base: &str,
    duplicates: &BTreeSet<String>,
    ref_label: impl Fn(&str, bool) -> String,
) -> HgTargetLabel {
    let is_bookmark = !reference.bookmark.is_empty();
    let raw_name = if is_bookmark { reference.bookmark.as_str() } else { reference.branch.as_str() };
    let name = ref_label(raw_name, is_bookmark);
    let show_ref = !reference.path.is_empty() && (is_bookmark || reference.path != main);
    if !show_ref {
        return HgTargetLabel {
            name,
            title: String::new(),
            folder: None,
        };
    }
    let folder = (is_bookmark && duplicates.contains(&reference.bookmark))
        .then(|| hg_target_folder(&reference.path, main, base));
    HgTargetLabel {
        name,
        title: hg_target_title(reference),
        folder,
    }
}

/// Tooltip lines for the merge-target chip (`inclusionTitle`).
pub fn inclusion_title(state: &MergeState) -> String {
    let name = if state.vcs == "hg" { "Mainline" } else { "Main branch" };
    let fallback = state
        .pending_target
        .clone()
        .unwrap_or_else(|| if state.target.is_empty() { "No mainline".into() } else { "Mainline".into() });
    if state.target.is_empty() {
        return fallback;
    }
    let destination_name = state
        .destination
        .as_ref()
        .map(|d| if d.bookmark.is_empty() { d.branch.clone() } else { d.bookmark.clone() })
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| state.target.clone());
    let mut lines = vec![format!("{name}: {destination_name}")];
    if let Some(merged) = state.merged {
        lines.push(if merged {
            "→ Main includes the current branch".into()
        } else {
            "→ Main does not yet include the current branch".into()
        });
    }
    if let Some(incoming) = state.incoming {
        lines.push(if incoming {
            "← The current branch does not yet include main".into()
        } else {
            "← The current branch includes main".into()
        });
    }
    if let Some(destination) = &state.destination {
        if !destination.path.is_empty() {
            lines.push(destination.path.clone());
        }
    }
    if state.ai_merge {
        lines.push("AI auto-merge enabled".into());
    }
    lines.join("\n")
}

#[derive(Debug, Clone, PartialEq)]
pub struct MainlineChoices {
    pub live: bool,
    pub selected: MergeRef,
    pub branches: Vec<MergeRef>,
    pub marks: Vec<MergeRef>,
}

/// Candidates and marks shown in the merge-target menu (`mainlineChoices`).
pub fn mainline_choices(state: &MergeState, bookmarks: &[MergeRef]) -> MainlineChoices {
    let live = state.is_live();
    let selected = state.destination.clone().unwrap_or(MergeRef {
        path: String::new(),
        branch: if state.target.is_empty() {
            state.pending_target.clone().unwrap_or_default()
        } else {
            state.target.clone()
        },
        bookmark: state.target_bookmark.clone(),
        node: String::new(),
        ..Default::default()
    });
    let mut branches = Vec::new();
    let mut marks = Vec::new();
    if live && state.vcs == "hg" {
        for reference in state.targets.iter().chain(bookmarks.iter()) {
            let same_folder = reference.path == selected.path;
            if !reference.bookmark.is_empty() {
                if !same_folder || reference.bookmark != selected.bookmark {
                    marks.push(reference.clone());
                }
            } else if !same_folder || !selected.bookmark.is_empty() || reference.branch != selected.branch {
                branches.push(reference.clone());
            }
        }
    } else if live {
        for branch in &state.branches {
            if branch != &selected.branch {
                branches.push(MergeRef {
                    branch: branch.clone(),
                    ..Default::default()
                });
            }
        }
    }
    MainlineChoices {
        live,
        selected,
        branches,
        marks,
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MergeActions {
    /// Current branch can be merged into the mainline (`merged === false`).
    pub into_main: bool,
    /// Mainline can be merged into the current branch (`incoming === true`).
    pub from_main: bool,
    pub allow_auto: bool,
}

/// Unknown ancestry is not permission to merge into the mainline (`mergeActions`).
pub fn merge_actions(state: &MergeState, live: bool) -> MergeActions {
    MergeActions {
        into_main: state.merged == Some(false),
        from_main: state.incoming == Some(true),
        allow_auto: live && !state.is_mainline(),
    }
}

/// `entriesFor` footer model (`merge-target.js` lines 517-555). `live` mirrors `choices.live`.
#[derive(Debug, Clone, PartialEq)]
pub struct MergeFooter {
    /// The `merge` button; appended first in `merge-actions`.
    pub action: MergeDirectionButton,
    /// The `merge-from-main` button; appended second.
    pub incoming: MergeDirectionButton,
    /// Raw destination path subtitle when `destination.path !== mainRoot`.
    pub destination_path: Option<String>,
    /// Footer notes in DOM order: return merges, uncommitted changes, conflict hint.
    pub notes: Vec<String>,
    pub auto: MergeAutoOption,
}

impl MergeFooter {
    /// `buttons.append(action, incoming)` order.
    pub fn buttons(&self) -> [&MergeDirectionButton; 2] {
        [&self.action, &self.incoming]
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct MergeDirectionButton {
    pub action: MergeAction,
    pub class: &'static str,
    pub text: String,
    pub title: String,
    /// `direction()` only calls `setAttribute('aria-label', ...)` when `count > 0`.
    pub aria_label: Option<String>,
    pub disabled: bool,
    pub target: String,
    pub destination: Option<Value>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MergeAutoOption {
    pub kind: &'static str,
    pub class: &'static str,
    pub name: &'static str,
    pub hint: &'static str,
    pub enabled: bool,
    pub disabled: bool,
}

pub const AI_AUTO_MERGE_NAME: &str = "AI auto-merge";
pub const AI_AUTO_MERGE_HINT: &str =
    "AI syncs before work and again before delivery, tests the result, merges and syncs back.";

fn direction_parts(current: &str, arrow: &str, main: &str, count: Option<u64>) -> (String, String, Option<String>) {
    let text = format!("{current} {arrow} {main}");
    let mut title = text.clone();
    let mut aria_label = None;
    if let Some(count) = count {
        if count > 0 {
            let unit = if count == 1 { "commit" } else { "commits" };
            title = format!("{text} ({count} {unit})");
            aria_label = Some(title.clone());
        }
    }
    (text, title, aria_label)
}

/// Footer controls and notes from `entriesFor`. Caller gates on the footer being present.
pub fn merge_footer(state: &MergeState, live: bool) -> MergeFooter {
    let actions = merge_actions(state, live);
    let (current, main) = if live {
        merge_labels(state)
    } else {
        (
            state.branch.clone(),
            if state.target_bookmark.is_empty() {
                state.target.clone()
            } else {
                state.target_bookmark.clone()
            },
        )
    };
    let destination = state
        .destination
        .as_ref()
        .and_then(|dest| serde_json::to_value(dest).ok());

    let incoming_count = (state.incoming == Some(true) && state.behind > 0).then_some(state.behind);
    let (incoming_text, mut incoming_title, incoming_aria) =
        direction_parts(&current, "←", &main, incoming_count);
    if live && !actions.from_main {
        incoming_title.push_str(" (already included)");
    }
    let incoming = MergeDirectionButton {
        action: MergeAction::MergeFromMain,
        class: "merge-from-main",
        text: incoming_text,
        title: incoming_title,
        aria_label: incoming_aria,
        disabled: !actions.from_main,
        target: state.target.clone(),
        destination: destination.clone(),
    };

    let action_count = (state.merged != Some(true) && state.ahead > 0).then_some(state.ahead);
    let (action_text, action_title, action_aria) = direction_parts(&current, "→", &main, action_count);
    let action = MergeDirectionButton {
        action: MergeAction::Merge,
        class: "merge-now",
        text: action_text,
        title: action_title,
        aria_label: action_aria,
        disabled: !actions.into_main,
        target: state.target.clone(),
        destination,
    };

    let destination_path = state
        .destination
        .as_ref()
        .filter(|dest| dest.path != state.main_root)
        .map(|dest| dest.path.clone());
    let mut notes = Vec::new();
    if state.merged == Some(true) && state.ahead > 0 {
        notes.push("History includes return merges. No merge into main needed.".to_string());
    }
    if state.changes {
        notes.push("Uncommitted changes".to_string());
    }
    if actions.into_main || actions.from_main {
        notes.push(REMOTE_CONFLICT_HINT.to_string());
    }
    let auto = MergeAutoOption {
        kind: "merge",
        class: "ai-checkout-option ai-merge-option",
        name: AI_AUTO_MERGE_NAME,
        hint: AI_AUTO_MERGE_HINT,
        enabled: state.ai_merge,
        disabled: !actions.allow_auto,
    };
    MergeFooter {
        action,
        incoming,
        destination_path,
        notes,
        auto,
    }
}

/// `setActionsBusy(busy)` disables the anchor, panel button and quick action.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MergeBusyFlags {
    pub anchor_disabled: bool,
    pub panel_button_disabled: bool,
    pub quick_disabled: bool,
}

pub fn merge_actions_busy(busy: bool, anchor_hidden: bool, quick_has_handler: bool) -> MergeBusyFlags {
    MergeBusyFlags {
        anchor_disabled: busy,
        panel_button_disabled: busy || anchor_hidden,
        quick_disabled: busy || !quick_has_handler,
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MergeAction {
    Select,
    Merge,
    MergeFromMain,
    AiMerge,
}

impl MergeAction {
    pub fn as_str(self) -> &'static str {
        match self {
            MergeAction::Select => "select",
            MergeAction::Merge => "merge",
            MergeAction::MergeFromMain => "merge-from-main",
            MergeAction::AiMerge => "ai-merge",
        }
    }
}

/// `POST /api/workbench/merge-target` body from `actionFor`: select/merge/merge-from-main.
/// `target` and `destination` are omitted when undefined in the browser; `ai-merge` uses
/// [`ai_merge_payload`] because its checkbox callback posts a different shape.
pub fn merge_target_payload(
    state: &MergeState,
    action: MergeAction,
    target: Option<&str>,
    destination: Option<&Value>,
) -> Value {
    if action == MergeAction::AiMerge {
        return ai_merge_payload(state, state.ai_merge);
    }
    let mut body = Map::new();
    body.insert("action".into(), Value::String(action.as_str().into()));
    if let Some(target) = target {
        body.insert("target".into(), Value::String(target.to_string()));
    }
    body.insert("expected_cwd".into(), Value::String(state.cwd.clone()));
    body.insert("branch".into(), Value::String(state.branch.clone()));
    body.insert("bookmark".into(), Value::String(state.bookmark.clone()));
    if let Some(destination) = destination {
        body.insert("destination".into(), destination.clone());
    }
    body.insert("confirm".into(), Value::Bool(action != MergeAction::Select));
    if let Some(source_id) = &state.source_id {
        body.insert("sourceId".into(), Value::String(source_id.clone()));
    }
    if let Some(target_id) = &state.target_id {
        body.insert("targetId".into(), Value::String(target_id.clone()));
    }
    Value::Object(body)
}

/// `POST /api/workbench/merge-target` body for the AI auto-merge checkbox callback.
pub fn ai_merge_payload(state: &MergeState, enabled: bool) -> Value {
    let mut body = Map::new();
    body.insert("action".into(), Value::String("ai-merge".into()));
    body.insert("aiMerge".into(), Value::Bool(enabled));
    body.insert("expected_cwd".into(), Value::String(state.cwd.clone()));
    body.insert("branch".into(), Value::String(state.branch.clone()));
    body.insert("bookmark".into(), Value::String(state.bookmark.clone()));
    body.insert("target".into(), Value::String(state.target.clone()));
    if let Some(destination) = &state.destination {
        if let Ok(value) = serde_json::to_value(destination) {
            body.insert("destination".into(), value);
        }
    }
    Value::Object(body)
}

/// The `input.checked` state after the generic `aiCheckoutOption` toggle starts or settles.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct AiCheckoutControl {
    pub checked: bool,
    pub disabled: bool,
}

/// `onchange` sets `input.disabled = true` and reads the new `input.checked` into `value`.
pub fn ai_checkout_toggle(checked: bool) -> AiCheckoutControl {
    AiCheckoutControl { checked, disabled: true }
}

/// `save` rejection restores `checked = !value`; `finally` always re-enables the input.
pub fn ai_checkout_settled(value: bool, saved: bool) -> AiCheckoutControl {
    AiCheckoutControl {
        checked: if saved { value } else { !value },
        disabled: false,
    }
}

/// `ai-merge` callback precondition: footer still connected and place unchanged.
pub fn merge_ai_save_ready(footer_connected: bool, place_current: bool) -> Result<(), &'static str> {
    if footer_connected && place_current {
        Ok(())
    } else {
        Err(crate::checkout_bar::REOPEN_MENU_MESSAGE)
    }
}

/// After a successful `ai-merge` post, `received({ ...state, aiMerge: enabled })` only when the
/// menu place is still current. `pending`/`seq` reset belongs to the menu controller.
pub fn merge_ai_saved(state: &MergeState, enabled: bool, place_current: bool) -> Option<MergeState> {
    place_current.then(|| MergeState { ai_merge: enabled, ..state.clone() })
}

pub const REMOTE_CONFLICT_HINT: &str = "On conflict, ask AI in this chat to take over.";

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct RemotePlan {
    pub remote: String,
    /// Opaque SHA-256 of the push URL returned by Git `push-info`; preserved for `plan` resubmission.
    pub endpoint: String,
    pub pull_remote: String,
    /// Opaque SHA-256 of the fetch URL returned by Git `push-info`.
    pub pull_endpoint: String,
    pub url: String,
    pub pull_url: String,
    pub remote_name: String,
    pub repository: String,
    pub push_address: String,
    pub pull_address: String,
    pub ahead: u64,
    pub behind: u64,
    pub choose_remote: bool,
}

impl RemotePlan {
    /// Parse a `push-info` response. Missing values behave like JS `undefined`/empty strings.
    pub fn from_value(value: &Value) -> Self {
        let text = |key: &str| value.get(key).and_then(Value::as_str).unwrap_or("").to_string();
        let count = |key: &str| value.get(key).and_then(Value::as_u64).unwrap_or(0);
        RemotePlan {
            remote: text("remote"),
            endpoint: text("endpoint"),
            pull_remote: text("pullRemote"),
            pull_endpoint: text("pullEndpoint"),
            url: text("url"),
            pull_url: text("pullUrl"),
            remote_name: text("remoteName"),
            repository: text("repository"),
            push_address: text("pushAddress"),
            pull_address: text("pullAddress"),
            ahead: count("ahead"),
            behind: count("behind"),
            choose_remote: crate::checkout::js_truthy(value.get("chooseRemote")),
        }
    }
}

pub const MAINLINE_CHANGED: &str = "Remote target changed. Review it again. 远端目标已改变，请重新确认。";

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MainlinePlanError {
    pub message: &'static str,
    pub status: u16,
}

fn mainline_changed() -> MainlinePlanError {
    MainlinePlanError {
        message: MAINLINE_CHANGED,
        status: 409,
    }
}

/// `mainline_push._check_plan`: the remote to use must be non-empty, `data.plan` must be an object,
/// and every key of the current four-key plan must equal the expected value. Git keeps the opaque
/// `endpoint`/`pullEndpoint` digests; Hg keeps `url`/`pullUrl`. Extra display fields in the
/// `push-info` response are ignored, matching Python's `all(expected.get(k) == v ...)`.
pub fn remote_plan_check(
    vcs: &str,
    action: &str,
    expected: Option<&Value>,
    current: &RemotePlan,
) -> Result<(), MainlinePlanError> {
    let remote = if action.starts_with("pull") { &current.pull_remote } else { &current.remote };
    if remote.is_empty() {
        return Err(mainline_changed());
    }
    let Some(Value::Object(map)) = expected else {
        return Err(mainline_changed());
    };
    let fields: [(&str, &str); 4] = if vcs == "hg" {
        [
            ("remote", current.remote.as_str()),
            ("url", current.url.as_str()),
            ("pullRemote", current.pull_remote.as_str()),
            ("pullUrl", current.pull_url.as_str()),
        ]
    } else {
        [
            ("remote", current.remote.as_str()),
            ("endpoint", current.endpoint.as_str()),
            ("pullRemote", current.pull_remote.as_str()),
            ("pullEndpoint", current.pull_endpoint.as_str()),
        ]
    };
    if fields
        .iter()
        .all(|(key, value)| map.get(*key).and_then(Value::as_str) == Some(*value))
    {
        Ok(())
    } else {
        Err(mainline_changed())
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RemoteLinkAction {
    OpenRemotes,
    ManageRemotes,
}

/// Initial `remoteRow` DOM state before `push-info` resolves: `Loading…` caption and disabled
/// Push/Pull buttons. Non-preview rows schedule `loadPlan` on the next animation frame.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RemoteLoadingRow {
    pub caption: &'static str,
    /// The link starts with no `title` attribute until `loadPlan` resolves.
    pub link_title: Option<String>,
    pub link_action: RemoteLinkAction,
    pub push_label: &'static str,
    pub pull_label: &'static str,
    pub push_disabled: bool,
    pub pull_disabled: bool,
    pub starts_plan: bool,
}

pub fn remote_row_loading(state: &MergeState) -> RemoteLoadingRow {
    RemoteLoadingRow {
        caption: "Loading…",
        link_title: None,
        link_action: RemoteLinkAction::OpenRemotes,
        push_label: "Push",
        pull_label: "Pull",
        push_disabled: true,
        pull_disabled: true,
        starts_plan: !state.preview,
    }
}

/// `loadPlan` returns early when the row is detached or the menu place changed. The same guard
/// runs before the `push-info` request and before applying its successful result.
pub fn remote_plan_current(row_connected: bool, place_current: bool) -> bool {
    row_connected && place_current
}

/// `JSON.stringify([s.branch, s.bookmark, s.sourceId, s.noMainline])`; missing sourceId becomes
/// `null` like JavaScript `undefined` inside an array.
pub fn remote_actions_key(state: &MergeState) -> String {
    serde_json::json!([
        state.branch.clone(),
        state.bookmark.clone(),
        state.source_id.clone(),
        state.no_mainline,
    ])
    .to_string()
}

/// `remoteActions = { key, row }` cache reused across repaints. A forced `load(true)` clears it.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct RemoteActionsCache {
    key: Option<String>,
}

impl RemoteActionsCache {
    pub fn clear(&mut self) {
        self.key = None;
    }

    pub fn key(&self) -> Option<&str> {
        self.key.as_deref()
    }

    /// Returns true when the cached row must be rebuilt because the key changed or was cleared.
    pub fn needs_rebuild(&mut self, state: &MergeState) -> bool {
        let key = remote_actions_key(state);
        if self.key.as_deref() == Some(key.as_str()) {
            false
        } else {
            self.key = Some(key);
            true
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RemoteDirectionView {
    pub action: &'static str,
    pub label: &'static str,
    pub text: String,
    pub title: String,
    pub aria_label: String,
    pub tooltip: String,
    pub address: String,
    pub url: String,
    pub local: String,
    pub remote: String,
    pub count: u64,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RemoteRowView {
    pub caption: String,
    pub link_title: String,
    pub link_action: RemoteLinkAction,
    pub push: Option<RemoteDirectionView>,
    pub pull: Option<RemoteDirectionView>,
}

fn remote_direction(pull: bool, local: &str, plan: &RemotePlan) -> RemoteDirectionView {
    let (action, label, arrow, remote, count, address, url) = if pull {
        ("pull", "Pull", "←", plan.pull_remote.as_str(), plan.behind, &plan.pull_address, &plan.pull_url)
    } else {
        ("push", "Push", "→", plan.remote.as_str(), plan.ahead, &plan.push_address, &plan.url)
    };
    let text = format!("{local} {arrow} {remote}");
    let title = if count > 0 {
        format!("{text} ({count} commit{})", if count == 1 { "" } else { "s" })
    } else {
        text.clone()
    };
    let aria_label = format!("{label}: {title}");
    let mut parts = vec![aria_label.clone()];
    if !address.is_empty() {
        parts.push(address.clone());
    }
    parts.push(REMOTE_CONFLICT_HINT.to_string());
    RemoteDirectionView {
        action,
        label,
        text,
        title,
        aria_label,
        tooltip: parts.join("\n"),
        address: address.clone(),
        url: url.clone(),
        local: local.to_string(),
        remote: remote.to_string(),
        count,
    }
}

/// Remote Push/Pull row computed from `push-info` (`remoteRow().loadPlan`).
pub fn remote_row_view(state: &MergeState, plan: &RemotePlan) -> RemoteRowView {
    let local = if !state.bookmark.is_empty() { &state.bookmark } else { &state.branch };
    let link_title = if plan.push_address.is_empty() {
        "Remotes".to_string()
    } else {
        plan.push_address.clone()
    };
    if plan.remote.is_empty() && plan.pull_remote.is_empty() {
        let caption = if plan.choose_remote { "Choose a remote" } else { "Add remote" };
        let (link_title, link_action) = if plan.choose_remote {
            (link_title, RemoteLinkAction::OpenRemotes)
        } else {
            ("Project → Remotes".to_string(), RemoteLinkAction::ManageRemotes)
        };
        return RemoteRowView {
            caption: caption.to_string(),
            link_title,
            link_action,
            push: None,
            pull: None,
        };
    }
    let caption = [plan.remote_name.as_str(), plan.repository.as_str()]
        .into_iter()
        .filter(|part| !part.is_empty())
        .collect::<Vec<_>>()
        .join(" · ");
    RemoteRowView {
        caption,
        link_title,
        link_action: RemoteLinkAction::OpenRemotes,
        push: (!plan.remote.is_empty()).then(|| remote_direction(false, local, plan)),
        pull: (!plan.pull_remote.is_empty()).then(|| remote_direction(true, local, plan)),
    }
}

/// Row state when `push-info` rejects: the actions are removed and the error becomes the tooltip.
pub fn remote_failure_view(message: &str) -> RemoteRowView {
    RemoteRowView {
        caption: "Unavailable".to_string(),
        link_title: message.to_string(),
        link_action: RemoteLinkAction::OpenRemotes,
        push: None,
        pull: None,
    }
}

/// `merge-target` remote request body: shared fields from the merge state, then `extra`.
pub fn merge_remote_request_payload(state: &MergeState, action: &str, extra: Option<&Value>) -> Value {
    let mut body = Map::new();
    body.insert("action".into(), Value::String(action.to_string()));
    body.insert("expected_cwd".into(), Value::String(state.cwd.clone()));
    body.insert("branch".into(), Value::String(state.branch.clone()));
    body.insert("bookmark".into(), Value::String(state.bookmark.clone()));
    body.insert("noMainline".into(), Value::Bool(state.no_mainline));
    if let Some(destination) = &state.destination {
        if let Ok(value) = serde_json::to_value(destination) {
            body.insert("destination".into(), value);
        }
    }
    if let Some(source_id) = &state.source_id {
        body.insert("sourceId".into(), Value::String(source_id.clone()));
    }
    if let Some(extra) = extra.and_then(Value::as_object) {
        for (key, value) in extra {
            body.insert(key.clone(), value.clone());
        }
    }
    Value::Object(body)
}

pub fn remote_push_info_payload(state: &MergeState) -> Value {
    merge_remote_request_payload(state, "push-info", None)
}

pub fn remote_preview_payload(state: &MergeState, pull: bool, plan: &Value) -> Value {
    let mut extra = Map::new();
    extra.insert("plan".into(), plan.clone());
    extra.insert("confirm".into(), Value::Bool(true));
    let action = if pull { "pull-preview" } else { "push-preview" };
    merge_remote_request_payload(state, action, Some(&Value::Object(extra)))
}

pub fn remote_transfer_payload(
    state: &MergeState,
    pull: bool,
    plan: &Value,
    preview: Option<&Value>,
) -> Value {
    let mut extra = Map::new();
    extra.insert("plan".into(), plan.clone());
    extra.insert("confirm".into(), Value::Bool(true));
    if let Some(preview) = preview {
        extra.insert("preview".into(), preview.clone());
    }
    merge_remote_request_payload(state, if pull { "pull" } else { "push" }, Some(&Value::Object(extra)))
}

fn js_display(value: Option<&Value>) -> String {
    match value {
        None => "undefined".to_string(),
        Some(Value::String(text)) => text.clone(),
        Some(Value::Bool(flag)) => flag.to_string(),
        Some(Value::Number(number)) => {
            if let Some(value) = number.as_i64() {
                value.to_string()
            } else if let Some(value) = number.as_u64() {
                value.to_string()
            } else {
                number.to_string()
            }
        }
        Some(Value::Null) => "null".to_string(),
        Some(Value::Array(items)) => items
            .iter()
            .map(|item| match item {
                Value::Null => String::new(),
                other => js_display(Some(other)),
            })
            .collect::<Vec<_>>()
            .join(","),
        Some(Value::Object(_)) => "[object Object]".to_string(),
    }
}

/// `showHandoff(result)`: toast text when a merge/transfer was handed off to AI, else `None`.
/// `checkoutReceipt`: plain-text rendering of a workspace receipt (`title from arrow to detail`).
pub fn checkout_receipt(title: &str, from: &str, arrow: &str, to: &str, detail: &str) -> String {
    let title = title.trim_end_matches('：').trim_end_matches(':');
    let mut out = format!("{title}: ");
    if !from.is_empty() {
        out.push_str(from);
        out.push(' ');
        out.push_str(arrow);
        out.push(' ');
        out.push_str(to);
    }
    if !detail.is_empty() {
        if !detail.starts_with(char::is_whitespace) && !detail.starts_with('·') && !detail.starts_with('(') {
            out.push(' ');
        }
        out.push_str(detail);
    }
    out
}

/// `remoteResultNote({action,status,local,remote,total})`: the exact title/detail wording for a
/// successful or failed remote pull/push receipt.
pub fn remote_result_note(transfer: &Value) -> String {
    let pull = transfer.get("action").and_then(Value::as_str) == Some("pull");
    let arrow = if pull { "←" } else { "→" };
    let local = transfer.get("local").and_then(Value::as_str).unwrap_or("");
    let remote = transfer.get("remote").and_then(Value::as_str).unwrap_or("");
    let status = transfer.get("status").and_then(Value::as_str).unwrap_or("");
    if status == "ok" {
        let title = if pull { "Pull successful" } else { "Push successful" };
        let detail = match transfer.get("total").and_then(Value::as_u64) {
            Some(1) => " (1 commit)".to_string(),
            Some(total) => format!(" ({total} commits)"),
            None => String::new(),
        };
        return checkout_receipt(title, local, arrow, remote, &detail);
    }
    let title = if pull { "Pull failed" } else { "Push failed" };
    let detail = match status {
        "changed" => "Branch or remote changed. Review it again.",
        "handoff" => " · Integration needed. Sent to AI.",
        "deliveryError" => " · Integration needed. AI handoff failed.",
        _ => "Check the working directory and remote.",
    };
    checkout_receipt(title, local, arrow, remote, detail)
}

pub fn handoff_message(result: &Value) -> Option<String> {
    handoff_message_from(result, "")
}

/// `showHandoff(result, source)`: with a source prefix the wording names the original conversation;
/// without one it keeps the legacy `Merge failed...` wording.
pub fn handoff_message_from(result: &Value, source: &str) -> Option<String> {
    if crate::checkout::js_truthy(result.get("handoff")) {
        let queued = result.get("handoff").and_then(Value::as_str) == Some("queued");
        Some(if !source.is_empty() {
            if queued {
                format!("{source}Queued for AI in the original conversation.")
            } else {
                format!("{source}Sent to AI in the original conversation.")
            }
        } else if queued {
            "Merge failed. Queued for AI.".to_string()
        } else {
            "Merge failed. Sent to AI.".to_string()
        })
    } else if crate::checkout::js_truthy(result.get("deliveryError")) {
        let detail = js_display(result.get("deliveryError"));
        Some(if !source.is_empty() {
            format!("{source}AI handoff failed: {detail}")
        } else {
            format!("Merge failed. AI handoff failed: {detail}")
        })
    } else {
        None
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RemotePreviewDecision {
    Handoff { message: String },
    UpToDate { status: String, aria_label: String, tooltip: String },
    Confirm { title: &'static str, message: String, confirm_label: &'static str },
}

/// Outcome of a `push-preview` / `pull-preview` check (`remoteRow().bind` click handler).
pub fn remote_preview_decision(
    state: &MergeState,
    plan: &RemotePlan,
    pull: bool,
    check: &Value,
) -> RemotePreviewDecision {
    if let Some(message) = handoff_message(check) {
        return RemotePreviewDecision::Handoff { message };
    }
    let local = if !state.bookmark.is_empty() { &state.bookmark } else { &state.branch };
    let remote = if pull { &plan.pull_remote } else { &plan.remote };
    let address = if pull { &plan.pull_address } else { &plan.push_address };
    let url = if pull { &plan.pull_url } else { &plan.url };
    let total = check.get("total");
    if matches!(total, Some(Value::Number(number)) if number.as_f64() == Some(0.0)) {
        let status = if pull {
            format!("Pull 0 commits from {remote}")
        } else {
            format!("Up to date · {remote}")
        };
        let mut parts = vec![status.clone()];
        if !address.is_empty() {
            parts.push(address.clone());
        }
        return RemotePreviewDecision::UpToDate {
            aria_label: status.clone(),
            tooltip: parts.join("\n"),
            status,
        };
    }
    let one = matches!(total, Some(Value::Number(number)) if number.as_f64() == Some(1.0));
    let count = js_display(total);
    let detail = if pull {
        if one {
            format!("Pull 1 commit from {remote}")
        } else {
            format!("Pull {count} commits from {remote}")
        }
    } else if one {
        format!("1 commit on {local} goes to {remote}.")
    } else {
        format!("{count} commits on {local} go to {remote}.")
    };
    let mut message = detail;
    if !url.is_empty() {
        message.push('\n');
        message.push_str(url);
    }
    if pull {
        message.push('\n');
        message.push_str(REMOTE_CONFLICT_HINT);
    }
    RemotePreviewDecision::Confirm {
        title: if pull { "Pull?" } else { "Push?" },
        message,
        confirm_label: if pull { "Pull" } else { "Push" },
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RemoteTransferOutcome {
    pub handoff: Option<String>,
    pub toast: Option<&'static str>,
    pub refresh: bool,
}

/// Result of a confirmed push/pull request: handoff toast wins, otherwise "Pushed"/"Pulled";
/// a pull always refreshes `{ pr: false }`.
pub fn remote_transfer_outcome(result: &Value, pull: bool) -> RemoteTransferOutcome {
    let handoff = handoff_message(result);
    RemoteTransferOutcome {
        toast: handoff.is_none().then_some(if pull { "Pulled" } else { "Pushed" }),
        handoff,
        refresh: pull,
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct MergeEntry {
    pub class: String,
    pub title: String,
    pub match_text: String,
    pub label: String,
    pub group: String,
    pub disabled: bool,
    pub copy_value: Option<String>,
    pub action: MergeAction,
    pub target: String,
    pub destination: Option<Value>,
}

/// Menu entries for the merge target menu (`entriesFor`). `ref_label` formats target chips.
pub fn entries_for(
    state: &MergeState,
    bookmarks: &[MergeRef],
    footer: bool,
    composer: bool,
    ref_label: impl Fn(&str, bool) -> String,
) -> Vec<MergeEntry> {
    let choices = mainline_choices(state, bookmarks);
    let hg = state.vcs == "hg";
    let mut all = vec![choices.selected.clone()];
    all.extend(choices.marks.clone());
    let duplicates = if hg { duplicate_hg_bookmarks(&all) } else { BTreeSet::new() };
    let mut entries = Vec::new();
    let current_name = if choices.selected.bookmark.is_empty() {
        choices.selected.branch.clone()
    } else {
        choices.selected.bookmark.clone()
    };
    if !current_name.is_empty() {
        let destination = hg.then(|| serde_json::to_value(&choices.selected).unwrap_or(Value::Null));
        entries.push(MergeEntry {
            class: "no-mainline".into(),
            title: "No mainline".into(),
            match_text: "No mainline".into(),
            label: "No mainline".into(),
            group: String::new(),
            disabled: !choices.live,
            copy_value: None,
            action: MergeAction::Select,
            target: String::new(),
            destination,
        });
    }
    for reference in choices.branches.iter().chain(choices.marks.iter()) {
        let name = if reference.bookmark.is_empty() { reference.branch.clone() } else { reference.bookmark.clone() };
        let group = if hg {
            if !reference.bookmark.is_empty() { "Bookmarks" } else { "Branches" }
        } else {
            ""
        };
        let title = if !reference.path.is_empty() && reference.path != state.main_root {
            reference.path.clone()
        } else {
            name.clone()
        };
        let label = if hg {
            hg_target_label(reference, &state.main_root, &state.worktree_base, &duplicates, &ref_label).name
        } else {
            ref_label(&reference.branch, false)
        };
        entries.push(MergeEntry {
            class: String::new(),
            title,
            match_text: name.clone(),
            label,
            group: group.to_string(),
            disabled: false,
            copy_value: if composer { Some(name) } else { None },
            action: MergeAction::Select,
            target: reference.branch.clone(),
            destination: hg.then(|| serde_json::to_value(reference).unwrap_or(Value::Null)),
        });
    }
    if !footer {
        return entries;
    }
    // Footer controls/notes come from `merge_footer`; entries only carry selectable targets.
    entries
}


pub const MAINLINE_CONFIRM: &str = "Confirm the remote operation.";
pub const MAINLINE_STALE: &str = "Merge branches changed. Reopen the menu. 分支已变化，请重新打开菜单。";
pub const MAINLINE_HG_NO_ANCESTOR: &str = "No common ancestor. 没有共同祖先。";
pub const MAINLINE_HG_FORK_HANDOFF: &str = "已拉取，存在分叉或多个分支头";
pub const MAINLINE_HG_INCOMING_HANDOFF: &str = "远端有未整合提交";

fn mainline_error(message: &'static str, status: u16) -> MainlinePlanError {
    MainlinePlanError { message, status }
}

/// `mainline_push.operate` top-level consistency guard. `assigned` is
/// `conversation_branch.assigned(c.dir, cwd)`. Returns the exact error message and HTTP status
/// (`STALE` 409 for changed branch/source/destination; confirmation 400).
pub fn mainline_operate_guard(
    state: &Value,
    data: &Value,
    assigned: Option<&str>,
) -> Result<(), MainlinePlanError> {
    let branch = state.get("branch").and_then(Value::as_str).unwrap_or("");
    let node = state.get("sourceId").and_then(Value::as_str).unwrap_or("");
    let data_branch = data.get("branch").and_then(Value::as_str);
    let data_source = data.get("sourceId").and_then(Value::as_str);
    let data_dest = data.get("destination");
    let state_dest = state.get("destination");
    let data_no_mainline = data.get("noMainline").and_then(Value::as_bool).unwrap_or(false);
    let no_mainline_matches = state.get("noMainline") == Some(&Value::Bool(data_no_mainline));
    let base_ok = !branch.is_empty()
        && data_branch == Some(branch)
        && assigned == Some(branch)
        && !node.is_empty()
        && data_source == Some(node)
        && state_dest == data_dest
        && no_mainline_matches;
    if !base_ok {
        return Err(MainlinePlanError {
            message: MAINLINE_STALE,
            status: 409,
        });
    }
    if !data_no_mainline {
        let target = state.get("target").and_then(Value::as_str).unwrap_or("");
        let target_id = state.get("targetId").and_then(Value::as_str).unwrap_or("");
        if branch != target || node != target_id {
            return Err(MainlinePlanError {
                message: MAINLINE_STALE,
                status: 409,
            });
        }
    }
    if state.get("vcs").and_then(Value::as_str) == Some("hg") {
        let dest_truthy = crate::checkout::js_truthy(state_dest);
        if dest_truthy {
            let dest = state_dest.unwrap_or(&Value::Null);
            let path_ok = dest.get("path").and_then(Value::as_str)
                == state.get("root").and_then(Value::as_str);
            let bookmark_ok = dest.get("bookmark").and_then(Value::as_str)
                == state.get("bookmark").and_then(Value::as_str);
            if !path_ok || !bookmark_ok {
                return Err(MainlinePlanError {
                    message: MAINLINE_STALE,
                    status: 409,
                });
            }
        } else if state.get("bookmark") != data.get("bookmark") {
            return Err(MainlinePlanError {
                message: MAINLINE_STALE,
                status: 409,
            });
        }
    }
    let action = data.get("action").and_then(Value::as_str).unwrap_or("");
    if action != "push-info" && data.get("confirm") != Some(&Value::Bool(true)) {
        return Err(mainline_error(MAINLINE_CONFIRM, 400));
    }
    Ok(())
}

/// `_hg_checkout`: after an Hg integration the checkout must still be the exact source revision.
pub fn mainline_hg_checkout_guard(state: &Value, here: &Value) -> Result<(), MainlinePlanError> {
    let node = state.get("sourceId").and_then(Value::as_str);
    let branch = state.get("branch").and_then(Value::as_str);
    let bookmark = state.get("bookmark").and_then(Value::as_str);
    let ok = here.get("node").and_then(Value::as_str) == node
        && here.get("branch").and_then(Value::as_str) == branch
        && here.get("bookmark").and_then(Value::as_str) == bookmark;
    if ok {
        Ok(())
    } else {
        Err(MainlinePlanError {
            message: MAINLINE_STALE,
            status: 409,
        })
    }
}

/// Hg pull outcome after incoming was fetched: one fast-forwardable head updates the checkout;
/// a fork/multiple heads or a diverged single head needs the handoff; no common ancestor refuses.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum HgPullDecision {
    FastForward { tip: String, bookmark: Option<String> },
    Handoff { heads: Vec<String> },
    Blocked(&'static str),
}

pub fn mainline_hg_pull_decision(
    source_id: &str,
    here_bookmark: Option<&str>,
    heads: &[String],
    ancestor: Option<&str>,
) -> HgPullDecision {
    if heads.len() == 1 {
        let tip = &heads[0];
        let ancestor = ancestor.unwrap_or("");
        if ancestor.is_empty() || ancestor.chars().all(|c| c == '0') {
            return HgPullDecision::Blocked(MAINLINE_HG_NO_ANCESTOR);
        }
        if ancestor == source_id {
            return HgPullDecision::FastForward {
                tip: tip.clone(),
                bookmark: here_bookmark.filter(|b| !b.is_empty()).map(str::to_string),
            };
        }
    }
    HgPullDecision::Handoff { heads: heads.iter().take(10).cloned().collect() }
}

/// Hg push outcome: incoming changes on the remote block the transfer and need a handoff.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum HgPushDecision {
    Integrate { incoming: u64, remote: String },
    Transfer,
}

pub fn mainline_hg_push_decision(incoming: u64, remote: &str) -> HgPushDecision {
    if incoming > 0 {
        HgPushDecision::Integrate { incoming, remote: remote.to_string() }
    } else {
        HgPushDecision::Transfer
    }
}

pub const MERGE_TREE_UNSUPPORTED: &str = "Git does not support git merge-tree --write-tree. Upgrade Git or check \
Freehand's PATH, then restart Freehand. 当前 Git 不支持该参数。请升级 Git 或检查 Freehand 的 PATH，然后重启 Freehand。";
pub const MERGE_TREE_FAILED: &str = "Git merge-tree failed.";
pub const MERGE_ABORT_FAILED: &str = "合并中断且未能撤销，请先检查当前工作树。";
pub const MERGE_CONFLICT_ABORTED: &str = "合并遇到冲突，已撤销本次合并。";
pub const MERGE_COMMIT_BLOCKED_ABORTED: &str = "无法提交，已撤销本次合并，请检查当前工作树。";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MergeTreeError {
    Unsupported,
    Failed,
}

impl MergeTreeError {
    pub fn message(self) -> &'static str {
        match self {
            MergeTreeError::Unsupported => MERGE_TREE_UNSUPPORTED,
            MergeTreeError::Failed => MERGE_TREE_FAILED,
        }
    }
}

/// Parse `git merge-tree --write-tree --no-messages <node> <tip>` output.
/// `Ok(Some(tree))` is a clean merge, `Ok(None)` is a conflict; usage/process/output errors never merge.
pub fn parse_merge_tree_result(
    exit_code: Option<i32>,
    stdout: &[u8],
    node: &str,
) -> Result<Option<String>, MergeTreeError> {
    let Some(code) = exit_code else {
        return Err(MergeTreeError::Failed);
    };
    if code == 129 {
        return Err(MergeTreeError::Unsupported);
    }
    let (tree, rest) = match stdout.iter().position(|&byte| byte == b'\n') {
        Some(index) => (&stdout[..index], &stdout[index + 1..]),
        None => (stdout, &[][..]),
    };
    let valid_tree = tree.len() == node.len()
        && !tree.is_empty()
        && tree
            .iter()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(byte));
    // Python: `returncode in (0, 1) and ... and (returncode == 1 or not rest)`.
    if !matches!(code, 0 | 1) || !valid_tree || (code == 0 && !rest.is_empty()) {
        return Err(MergeTreeError::Failed);
    }
    if code == 0 {
        Ok(Some(String::from_utf8_lossy(tree).into_owned()))
    } else {
        Ok(None)
    }
}

/// Response for a diverged/behind remote transfer that needs AI integration instead of merging.
pub fn mainline_git_handoff(ahead: u64, behind: u64, tip: &str, remote: &str) -> Value {
    json!({
        "integrate": if ahead > 0 { "双方分叉" } else { "远端领先" },
        "remote": remote,
        "tip": tip,
        "ahead": ahead,
        "behind": behind,
    })
}

/// Git mainline transfer decision after merging counts. Pull previews stay previews even when
/// diverged; a clean divergence is preflighted with merge-tree before touching the checkout.
#[derive(Debug, Clone, PartialEq)]
pub enum GitRemotePlan {
    Preview { total: u64, preview: String },
    Push { total: u64 },
    PullFastForward { total: u64 },
    PullMerge { total: u64, ahead: u64, behind: u64, tip: String, pull_remote: String },
    Handoff(Value),
    Changed,
}

pub fn mainline_git_remote_plan(
    action: &str,
    ahead: u64,
    behind: u64,
    tip: &str,
    push_remote: &str,
    pull_remote: &str,
) -> GitRemotePlan {
    let pull = action.starts_with("pull");
    if behind > 0 && !pull {
        return GitRemotePlan::Handoff(mainline_git_handoff(ahead, behind, tip, push_remote));
    }
    let total = if pull { behind } else { ahead };
    if action.ends_with("-preview") {
        return GitRemotePlan::Preview { total, preview: tip.to_string() };
    }
    if total == 0 {
        return GitRemotePlan::Changed;
    }
    if !pull {
        return GitRemotePlan::Push { total };
    }
    if ahead == 0 {
        GitRemotePlan::PullFastForward { total }
    } else {
        GitRemotePlan::PullMerge {
            total,
            ahead,
            behind,
            tip: tip.to_string(),
            pull_remote: pull_remote.to_string(),
        }
    }
}

/// Clean merge postcondition (`git rev-list --parents -1 HEAD`): parents are exactly [node, tip].
pub fn merge_commit_parents_match(actual: &[String], node: &str, tip: &str) -> bool {
    actual.len() == 2 && actual[0] == node && actual[1] == tip
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MergeFailureOutcome {
    NotStarted,
    AbortFailed,
    Conflict,
    Blocked,
}

/// `merge_target._abort_merge`: only a started merge is aborted; unmerged conflicts are a handoff,
/// while commit failure or an abort failure blocks locally.
pub fn merge_failure_outcome(merge_head_exists: bool, conflicts: bool, abort_ok: bool) -> MergeFailureOutcome {
    if !merge_head_exists {
        MergeFailureOutcome::NotStarted
    } else if !abort_ok {
        MergeFailureOutcome::AbortFailed
    } else if conflicts {
        MergeFailureOutcome::Conflict
    } else {
        MergeFailureOutcome::Blocked
    }
}

impl MergeFailureOutcome {
    pub fn message(self) -> &'static str {
        match self {
            MergeFailureOutcome::NotStarted => "",
            MergeFailureOutcome::AbortFailed => MERGE_ABORT_FAILED,
            MergeFailureOutcome::Conflict => MERGE_CONFLICT_ABORTED,
            MergeFailureOutcome::Blocked => MERGE_COMMIT_BLOCKED_ABORTED,
        }
    }
}

/// Transfer receipt fields recorded in the conversation journal (`remote_result`).
pub fn mainline_error_transfer(action: &str, confirm: bool, message: &str) -> Option<Value> {
    if !matches!(action, "push" | "pull") || !confirm {
        return None;
    }
    let status = if message == MAINLINE_CHANGED || message == MAINLINE_STALE {
        "changed"
    } else {
        "failed"
    };
    Some(json!({"action": action, "status": status}))
}

/// Successful/handoff transfer receipt from `operate`'s result. `None` means the response is not a
/// push/pull result worth recording (e.g. `push-info`, preview, or a push with zero total).
pub fn mainline_transfer_receipt(
    action: &str,
    state: &Value,
    data: &Value,
    result: &Value,
) -> Option<Value> {
    let status = if result.get("handoff").is_some() || result.get("deliveryError").is_some() {
        if result.get("handoff").is_some_and(|value| crate::checkout::js_truthy(Some(value))) {
            "handoff"
        } else {
            "deliveryError"
        }
    } else if matches!(action, "push" | "pull")
        && result.get("total").is_some_and(|value| crate::checkout::js_truthy(Some(value)))
    {
        "ok"
    } else {
        return None;
    };
    let pull = action.starts_with("pull");
    let local = state
        .get("bookmark")
        .filter(|value| crate::checkout::js_truthy(Some(value)))
        .and_then(Value::as_str)
        .or_else(|| state.get("branch").and_then(Value::as_str))
        .unwrap_or("");
    let remote_key = if pull { "pullRemote" } else { "remote" };
    let remote = data
        .get("plan")
        .and_then(|plan| plan.get(remote_key))
        .and_then(Value::as_str)
        .unwrap_or("");
    let mut transfer = Map::new();
    transfer.insert("action".into(), json!(if pull { "pull" } else { "push" }));
    transfer.insert("status".into(), json!(status));
    transfer.insert("local".into(), json!(local));
    transfer.insert("remote".into(), json!(remote));
    if status == "ok" {
        if let Some(total) = result.get("total") {
            transfer.insert("total".into(), total.clone());
        }
    }
    Some(Value::Object(transfer))
}

/// Progress model for the mainline remote row (`remoteJobs` + `actionsBusy`).
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct RemoteJobs {
    jobs: std::collections::BTreeMap<String, &'static str>,
    pub actions_busy: bool,
}

impl RemoteJobs {
    pub fn begin_check(&mut self, place: &str) {
        self.jobs.insert(place.to_string(), "Checking connection…");
    }

    pub fn begin_transfer(&mut self, place: &str, pull: bool) {
        self.jobs.insert(place.to_string(), if pull { "Pulling…" } else { "Pushing…" });
    }

    /// `finally`: clear progress for the place and report whether the current place should redraw.
    pub fn finish(&mut self, place: &str, current_place: &str) -> bool {
        self.jobs.remove(place);
        place == current_place
    }

    /// `draw`: keep the progress chip across redraws and disable the primary anchor while busy.
    pub fn anchor_disabled(&self, place: &str) -> bool {
        self.actions_busy || self.jobs.contains_key(place)
    }

    pub fn anchor_busy(&self, place: &str) -> bool {
        self.jobs.contains_key(place)
    }

    pub fn progress(&self, place: &str) -> Option<&'static str> {
        self.jobs.get(place).copied()
    }
}

/// Success toast after a confirmed transfer: `${Pulled|Pushed} · ${route}${count}`.
pub fn remote_success_toast(pull: bool, route: &str, total: Option<u64>) -> String {
    let count = match total {
        Some(1) => " (1 commit)".to_string(),
        Some(total) => format!(" ({total} commits)"),
        None => String::new(),
    };
    format!("{} · {route}{count}", if pull { "Pulled" } else { "Pushed" })
}

/// Error toast with the source prefix restored before rethrowing.
pub fn remote_error_toast(source: &str, message: &str) -> String {
    format!("{source}{message}")
}

/// After a successful transfer only the same place refreshes (`refresh({pr: false})`); after a
/// handoff the menu closes only when the place is unchanged and the row is still connected.
pub fn remote_post_transfer_resync(after_place: &str, current_place: &str, connected: bool) -> bool {
    after_place == current_place && connected
}

/// `merge_target.operate` / `hg_merge_target.operate` checkout guard ordering: a diverged
/// incoming/outgoing merge first guards the source checkout; an outgoing merge also guards the
/// destination worktree when one is registered.
pub fn merge_operate_checkout_guards(
    uses_source: bool,
    incoming: bool,
    state_incoming: bool,
    dest_uses: Option<bool>,
) -> Result<(), &'static str> {
    if incoming || state_incoming {
        if uses_source {
            return Err(crate::workflow::CHECKOUT_WRITE_ERROR);
        }
    }
    if !incoming && dest_uses == Some(true) {
        return Err(crate::workflow::CHECKOUT_WRITE_ERROR);
    }
    Ok(())
}

/// `mainline_push._operate`: a pull guards the source checkout; push/push-info do not.
pub fn mainline_operate_checkout_guard(action: &str, uses_root: bool) -> Result<(), &'static str> {
    if action == "pull" && uses_root {
        Err(crate::workflow::CHECKOUT_WRITE_ERROR)
    } else {
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn state() -> MergeState {
        MergeState {
            vcs: "git".into(),
            cwd: "/w".into(),
            root: "/w".into(),
            main_root: "/w".into(),
            branch: "feat".into(),
            target: "main".into(),
            merged: Some(false),
            incoming: Some(true),
            ahead: 2,
            behind: 1,
            changes: true,
            ..Default::default()
        }
    }

    #[test]
    fn labels_and_notes() {
        let s = state();
        assert_eq!(merge_labels(&s), ("feat".into(), "main".into()));
        assert_eq!(merge_success_note(&s), "Merge successful: main → feat");
        let mut outgoing = s.clone();
        outgoing.incoming = Some(false);
        assert_eq!(merge_success_note(&outgoing), "Merge successful: feat → main");
        let hg = MergeState {
            vcs: "hg".into(),
            branch: "default".into(),
            bookmark: "bm".into(),
            target: "default".into(),
            destination: Some(MergeRef {
                path: "/w".into(),
                branch: "default".into(),
                bookmark: "bm".into(),
                node: String::new(),
                ..Default::default()
            }),
            ..Default::default()
        };
        assert_eq!(merge_labels(&hg), ("bm (current)".into(), "bm (mainline)".into()));
        assert!(inclusion_title(&s).contains("Main does not yet include"));
        assert!(inclusion_title(&s).contains("current branch does not yet include main"));
    }

    #[test]
    fn hg_helpers_and_duplicates() {
        let refs = vec![
            MergeRef { bookmark: "b".into(), path: "/w".into(), ..Default::default() },
            MergeRef { bookmark: "b".into(), path: "/w/.wt/x".into(), ..Default::default() },
            MergeRef { bookmark: "c".into(), path: "/w/.wt/x".into(), ..Default::default() },
            MergeRef { bookmark: "c".into(), path: "/w/.wt/x".into(), ..Default::default() },
        ];
        let duplicates = duplicate_hg_bookmarks(&refs);
        assert!(duplicates.contains("b"));
        assert!(!duplicates.contains("c"));
        assert_eq!(hg_target_folder("/w/.wt/x", "/w", "/w/.wt"), "x");
        assert_eq!(hg_target_folder("/w", "/w", "/w/.wt"), "Main");
        assert!(hg_target_title(&refs[1]).contains("Worktree: /w/.wt/x"));
        let label = hg_target_label(&refs[1], "/w", "/w/.wt", &duplicates, |n, _| n.to_string());
        assert_eq!(label.folder.as_deref(), Some("x"));
    }

    #[test]
    fn choices_actions_and_payload() {
        let mut s = state();
        s.branches = vec!["main".into(), "dev".into()];
        s.destination = None;
        s.preview = true;
        let choices = mainline_choices(&s, &[]);
        assert!(choices.branches.is_empty(), "preview/not-live has no candidates");
        s.preview = false;
        s.cwd = "/w".into();
        let choices = mainline_choices(&s, &[]);
        assert_eq!(choices.branches.len(), 1);
        assert_eq!(choices.branches[0].branch, "dev");
        let actions = merge_actions(&s, true);
        assert!(actions.into_main);
        assert!(actions.from_main);
        assert!(actions.allow_auto);
        s.merged = Some(true);
        s.incoming = Some(false);
        s.changes = false;
        let actions = merge_actions(&s, true);
        assert!(!actions.into_main);
        assert!(!actions.from_main);
        let body = merge_target_payload(&s, MergeAction::Merge, Some("main"), None);
        assert_eq!(body["action"], "merge");
        assert_eq!(body["confirm"], true);
        assert_eq!(body["expected_cwd"], "/w");
        let select = merge_target_payload(&s, MergeAction::Select, Some(""), None);
        assert_eq!(select["confirm"], false);
        let entries = entries_for(&s, &[], true, false, |name, _| name.to_string());
        assert_eq!(entries[0].class, "no-mainline");
        assert_eq!(entries.len(), 2);
        assert_eq!(entries[1].target, "dev");
    }

    #[test]
    fn merge_payloads_follow_current_js_action_and_ai_checkbox_shapes() {
        let mut s = state();
        s.source_id = Some("src123".into());
        s.target_id = Some("dst456".into());
        let body = merge_target_payload(&s, MergeAction::Merge, Some("main"), None);
        assert_eq!(body["action"], "merge");
        assert_eq!(body["target"], "main");
        assert_eq!(body["confirm"], true);
        assert_eq!(body["sourceId"], "src123");
        assert_eq!(body["targetId"], "dst456");
        assert!(body.get("destination").is_none());
        let destination = serde_json::json!({"path": "/w", "branch": "main", "bookmark": "", "node": "n"});
        let select = merge_target_payload(&s, MergeAction::Select, Some(""), Some(&destination));
        assert_eq!(select["confirm"], false);
        assert_eq!(select["target"], "");
        assert_eq!(select["destination"], destination);
        let enabled = ai_merge_payload(&s, true);
        assert_eq!(enabled["action"], "ai-merge");
        assert_eq!(enabled["aiMerge"], true);
        assert_eq!(enabled["target"], "main");
        assert_eq!(enabled["expected_cwd"], "/w");
        assert!(enabled.get("confirm").is_none());
        assert!(enabled.get("sourceId").is_none());
        assert!(enabled.get("destination").is_none());
        s.destination = Some(MergeRef {
            path: "/w".into(),
            branch: "main".into(),
            bookmark: "bm".into(),
            node: "n".into(),
            extra: BTreeMap::from([("identity".to_string(), serde_json::json!("repo-id"))]),
        });
        let disabled = ai_merge_payload(&s, false);
        assert_eq!(disabled["destination"]["identity"], "repo-id");
        assert_eq!(disabled["aiMerge"], false);
        assert_eq!(merge_target_payload(&s, MergeAction::AiMerge, None, None), disabled);
    }

    #[test]
    fn merge_state_deserializes_server_camel_case_and_preserves_destination_identity() {
        let raw = serde_json::json!({
            "vcs": "hg",
            "cwd": "/w",
            "root": "/w",
            "mainRoot": "/m",
            "worktreeBase": "/w/.wt",
            "branch": "default",
            "bookmark": "bm",
            "target": "other",
            "targetBookmark": "main-bm",
            "pendingTarget": "pending",
            "destination": {
                "path": "/m",
                "branch": "other",
                "bookmark": "main-bm",
                "node": "n",
                "identity": "repo-id"
            },
            "aiMerge": true,
            "sourceId": "src",
            "targetId": "dst",
            "noMainline": true,
            "assigned_branch": "default",
            "branch_error": "Invalid branch settings"
        });
        let state: MergeState = serde_json::from_value(raw).expect("server merge state");
        assert_eq!(state.main_root, "/m");
        assert_eq!(state.worktree_base, "/w/.wt");
        assert_eq!(state.target_bookmark, "main-bm");
        assert_eq!(state.pending_target.as_deref(), Some("pending"));
        assert!(state.ai_merge);
        assert_eq!(state.source_id.as_deref(), Some("src"));
        assert_eq!(state.target_id.as_deref(), Some("dst"));
        assert!(state.no_mainline);
        assert_eq!(state.assigned_branch.as_deref(), Some("default"));
        assert_eq!(state.branch_error, "Invalid branch settings");
        let destination = state.destination.as_ref().expect("destination");
        assert_eq!(destination.extra.get("identity"), Some(&serde_json::json!("repo-id")));
        let roundtrip = serde_json::to_value(&state).expect("serialize");
        assert_eq!(roundtrip["mainRoot"], "/m");
        assert_eq!(roundtrip["sourceId"], "src");
        assert_eq!(roundtrip["destination"]["identity"], "repo-id");
    }

    #[test]
    fn show_remote_requires_composer_current_branch_and_matching_revision_state() {
        let mut s = state();
        assert!(!show_remote(&s, false));
        assert!(!show_remote(&s, true));
        s.source_id = Some("abc".into());
        s.target_id = Some("def".into());
        s.no_mainline = true;
        assert!(show_remote(&s, true));
        assert!(!show_merge_footer(&s, true));
        s.no_mainline = false;
        assert!(!show_remote(&s, true));
        s.target_id = Some("abc".into());
        assert!(!show_remote(&s, true), "branch feat is not the mainline target main");
        s.branch = "feat".into();
        s.target = "feat".into();
        assert!(show_remote(&s, true));
        assert!(!show_merge_footer(&s, true));
        s.source_id = None;
        assert!(show_merge_footer(&s, true), "no remote source keeps the merge footer");
        s.source_id = Some("abc".into());
        let mut s = s.clone();
        s.destination = Some(MergeRef { path: "/other".into(), bookmark: String::new(), ..Default::default() });
        assert!(!show_remote(&s, true));
        s.destination = Some(MergeRef { path: "/w".into(), bookmark: String::new(), ..Default::default() });
        assert!(show_remote(&s, true));
        s.assigned_branch = Some("other".into());
        assert!(!show_remote(&s, true));
        s.assigned_branch = Some("feat".into());
        s.branch_error = "Invalid branch settings".into();
        assert!(!show_remote(&s, true));
        let mut preview = state();
        preview.preview = true;
        preview.target = "".into();
        preview.assigned_branch = None;
        preview.branch_error = String::new();
        assert!(show_remote(&preview, true));
        preview.target = "feat".into();
        assert!(show_remote(&preview, true));
        preview.target_bookmark = "bm".into();
        assert!(!show_remote(&preview, true));
        preview.target_bookmark = String::new();
        preview.target = "dev".into();
        assert!(!show_remote(&preview, true));
    }

    #[test]
    fn remote_row_view_builds_plan_caption_directions_and_missing_remote_actions() {
        let mut s = state();
        s.bookmark = "bm".into();
        let plan = RemotePlan::from_value(&serde_json::json!({
            "remote": "origin/main",
            "pullRemote": "upstream/main",
            "url": "https://push.example/repo.git",
            "pullUrl": "https://pull.example/repo.git",
            "remoteName": "origin",
            "repository": "repo",
            "pushAddress": "ssh://github.com/org/repo",
            "pullAddress": "https://pull.example/repo.git",
            "ahead": 2,
            "behind": 1
        }));
        let view = remote_row_view(&s, &plan);
        assert_eq!(view.caption, "origin · repo");
        assert_eq!(view.link_title, "ssh://github.com/org/repo");
        assert_eq!(view.link_action, RemoteLinkAction::OpenRemotes);
        let push = view.push.expect("push");
        assert_eq!(push.action, "push");
        assert_eq!(push.text, "bm → origin/main");
        assert_eq!(push.title, "bm → origin/main (2 commits)");
        assert_eq!(push.aria_label, "Push: bm → origin/main (2 commits)");
        assert_eq!(push.address, "ssh://github.com/org/repo");
        assert_eq!(push.url, "https://push.example/repo.git");
        assert_eq!(push.local, "bm");
        assert_eq!(push.remote, "origin/main");
        assert_eq!(push.count, 2);
        assert!(push.tooltip.contains("On conflict, ask AI in this chat to take over."));
        let pull = view.pull.expect("pull");
        assert_eq!(pull.action, "pull");
        assert_eq!(pull.text, "bm ← upstream/main");
        assert_eq!(pull.title, "bm ← upstream/main (1 commit)");
        assert_eq!(pull.aria_label, "Pull: bm ← upstream/main (1 commit)");
        assert_eq!(pull.url, "https://pull.example/repo.git");
        assert_eq!(pull.count, 1);

        let missing = RemotePlan::from_value(&serde_json::json!({
            "pushAddress": "ssh://github.com/org/repo",
            "chooseRemote": false
        }));
        let view = remote_row_view(&s, &missing);
        assert_eq!(view.caption, "Add remote");
        assert_eq!(view.link_title, "Project → Remotes");
        assert_eq!(view.link_action, RemoteLinkAction::ManageRemotes);
        assert!(view.push.is_none() && view.pull.is_none());

        let choose = RemotePlan::from_value(&serde_json::json!({"chooseRemote": 1}));
        let view = remote_row_view(&s, &choose);
        assert_eq!(view.caption, "Choose a remote");
        assert_eq!(view.link_title, "Remotes");
        assert_eq!(view.link_action, RemoteLinkAction::OpenRemotes);

        let failure = remote_failure_view("offline");
        assert_eq!(failure.caption, "Unavailable");
        assert_eq!(failure.link_title, "offline");
        assert!(failure.push.is_none() && failure.pull.is_none());
    }

    #[test]
    fn remote_plan_preserves_endpoints_and_checks_expected_plan_fields() {
        let plan = RemotePlan::from_value(&serde_json::json!({
            "remote": "origin/main",
            "endpoint": "digest-push",
            "pullRemote": "upstream/main",
            "pullEndpoint": "digest-pull",
            "remoteName": "origin",
            "repository": "repo",
            "pushAddress": "https://push.example/repo.git",
            "pullAddress": "https://pull.example/repo.git",
            "ahead": 2,
            "behind": 1
        }));
        assert_eq!(plan.endpoint, "digest-push");
        assert_eq!(plan.pull_endpoint, "digest-pull");
        let expected = serde_json::json!({
            "remote": "origin/main",
            "endpoint": "digest-push",
            "pullRemote": "upstream/main",
            "pullEndpoint": "digest-pull",
            "pushAddress": "display fields are ignored"
        });
        assert_eq!(remote_plan_check("git", "push-preview", Some(&expected), &plan), Ok(()));
        assert_eq!(remote_plan_check("git", "pull-preview", Some(&expected), &plan), Ok(()));
        assert_eq!(remote_plan_check("git", "push", None, &plan).unwrap_err().status, 409);
        assert_eq!(
            remote_plan_check("git", "push", Some(&serde_json::json!("not an object")), &plan)
                .unwrap_err()
                .message,
            MAINLINE_CHANGED
        );
        let mut missing_endpoint = expected.clone();
        missing_endpoint.as_object_mut().unwrap().remove("endpoint");
        assert!(remote_plan_check("git", "push-preview", Some(&missing_endpoint), &plan).is_err());
        let mut stale_endpoint = expected.clone();
        stale_endpoint["pullEndpoint"] = serde_json::json!("other-digest");
        assert!(remote_plan_check("git", "pull", Some(&stale_endpoint), &plan).is_err());

        let hg = RemotePlan::from_value(&serde_json::json!({
            "remote": "default-push",
            "url": "/srv/push",
            "pullRemote": "default",
            "pullUrl": "/srv/main"
        }));
        let hg_expected = serde_json::json!({
            "remote": "default-push",
            "url": "/srv/push",
            "pullRemote": "default",
            "pullUrl": "/srv/main"
        });
        assert_eq!(remote_plan_check("hg", "outgoing", Some(&hg_expected), &hg), Ok(()));
        assert!(remote_plan_check("hg", "incoming", Some(&hg_expected), &hg).is_ok());
        let mut wrong_hg = hg_expected.clone();
        wrong_hg["pullUrl"] = serde_json::json!("/srv/other");
        assert!(remote_plan_check("hg", "incoming", Some(&wrong_hg), &hg).is_err());
        let stale_hg_remote = RemotePlan::from_value(&serde_json::json!({
            "remote": "",
            "url": "",
            "pullRemote": "default",
            "pullUrl": "/srv/main"
        }));
        assert!(remote_plan_check("hg", "outgoing", Some(&hg_expected), &stale_hg_remote).is_err());
        let no_pull = RemotePlan::from_value(&serde_json::json!({"remote": "origin/main", "endpoint": "d"}));
        assert!(remote_plan_check("git", "pull-preview", Some(&expected), &no_pull).is_err());
    }

    #[test]
    fn remote_preview_and_transfer_outcomes_match_handoff_and_confirmation_rules() {
        let s = state();
        let plan_value = serde_json::json!({
            "remote": "origin/main",
            "pullRemote": "upstream/main",
            "url": "https://push.example/repo.git",
            "pullUrl": "https://pull.example/repo.git",
            "remoteName": "origin",
            "repository": "repo",
            "pushAddress": "git@github.com:org/repo",
            "pullAddress": "https://pull.example/repo.git",
            "ahead": 1,
            "behind": 3
        });
        let plan = RemotePlan::from_value(&plan_value);
        match remote_preview_decision(&s, &plan, true, &serde_json::json!({"total": 0, "preview": "new"})) {
            RemotePreviewDecision::UpToDate { status, aria_label, tooltip } => {
                assert_eq!(status, "Pull 0 commits from upstream/main");
                assert_eq!(aria_label, status);
                assert_eq!(tooltip, "Pull 0 commits from upstream/main\nhttps://pull.example/repo.git");
            }
            other => panic!("unexpected {other:?}"),
        }
        let push_one = serde_json::json!({"total": 1, "preview": "abc"});
        assert_eq!(
            remote_preview_decision(&s, &plan, false, &push_one),
            RemotePreviewDecision::Confirm {
                title: "Push?",
                message: "1 commit on feat goes to origin/main.\nhttps://push.example/repo.git".into(),
                confirm_label: "Push",
            }
        );
        let pull_three = serde_json::json!({"total": 3, "preview": "abc"});
        assert_eq!(
            remote_preview_decision(&s, &plan, true, &pull_three),
            RemotePreviewDecision::Confirm {
                title: "Pull?",
                message: concat!(
                    "Pull 3 commits from upstream/main\n",
                    "https://pull.example/repo.git\n",
                    "On conflict, ask AI in this chat to take over."
                )
                .into(),
                confirm_label: "Pull",
            }
        );
        assert_eq!(
            remote_preview_decision(&s, &plan, false, &serde_json::json!({"handoff": "queued"})),
            RemotePreviewDecision::Handoff { message: "Merge failed. Queued for AI.".into() }
        );
        assert_eq!(
            remote_preview_decision(&s, &plan, false, &serde_json::json!({"handoff": true})),
            RemotePreviewDecision::Handoff { message: "Merge failed. Sent to AI.".into() }
        );
        assert_eq!(
            remote_preview_decision(&s, &plan, false, &serde_json::json!({"deliveryError": "lost"})),
            RemotePreviewDecision::Handoff { message: "Merge failed. AI handoff failed: lost".into() }
        );
        let pushed = remote_transfer_outcome(&serde_json::json!({"total": 1}), false);
        assert_eq!(pushed.handoff, None);
        assert_eq!(pushed.toast, Some("Pushed"));
        assert!(!pushed.refresh);
        let pulled = remote_transfer_outcome(&serde_json::json!({"total": 3}), true);
        assert_eq!(pulled.toast, Some("Pulled"));
        assert!(pulled.refresh);
        let handoff = remote_transfer_outcome(&serde_json::json!({"handoff": "queued"}), true);
        assert_eq!(handoff.handoff.as_deref(), Some("Merge failed. Queued for AI."));
        assert_eq!(handoff.toast, None);
        assert!(handoff.refresh);
    }

    #[test]
    fn remote_request_payloads_include_state_identity_and_optional_preview() {
        let mut s = state();
        s.source_id = Some("src".into());
        s.no_mainline = true;
        let info = remote_push_info_payload(&s);
        assert_eq!(info["action"], "push-info");
        assert_eq!(info["expected_cwd"], "/w");
        assert_eq!(info["branch"], "feat");
        assert_eq!(info["bookmark"], "");
        assert_eq!(info["noMainline"], true);
        assert_eq!(info["sourceId"], "src");
        assert!(info.get("destination").is_none());
        let plan = serde_json::json!({"remote": "origin/main"});
        let preview = remote_preview_payload(&s, false, &plan);
        assert_eq!(preview["action"], "push-preview");
        assert_eq!(preview["confirm"], true);
        assert_eq!(preview["plan"], plan);
        let pull = remote_preview_payload(&s, true, &plan);
        assert_eq!(pull["action"], "pull-preview");
        let transfer = remote_transfer_payload(&s, true, &plan, Some(&serde_json::json!("tip")));
        assert_eq!(transfer["action"], "pull");
        assert_eq!(transfer["confirm"], true);
        assert_eq!(transfer["preview"], "tip");
        let omitted = remote_transfer_payload(&s, false, &plan, None);
        assert_eq!(omitted["action"], "push");
        assert!(omitted.get("preview").is_none());
        s.destination = Some(MergeRef {
            path: "/w".into(),
            branch: "main".into(),
            bookmark: "bm".into(),
            node: "n".into(),
            extra: BTreeMap::from([("identity".to_string(), serde_json::json!("repo-id"))]),
        });
        let info = remote_push_info_payload(&s);
        assert_eq!(info["destination"]["identity"], "repo-id");
    }

    #[test]
    fn footer_direction_notes_and_auto_option_follow_merge_target_entries_for() {
        let s = state();
        let footer = merge_footer(&s, true);
        assert_eq!(footer.buttons()[0].action, MergeAction::Merge);
        assert_eq!(footer.buttons()[1].action, MergeAction::MergeFromMain);
        assert_eq!(footer.action.class, "merge-now");
        assert_eq!(footer.action.text, "feat → main");
        assert_eq!(footer.action.title, "feat → main (2 commits)");
        assert_eq!(footer.action.aria_label.as_deref(), Some("feat → main (2 commits)"));
        assert!(!footer.action.disabled);
        assert_eq!(footer.action.target, "main");
        assert_eq!(footer.incoming.class, "merge-from-main");
        assert_eq!(footer.incoming.text, "feat ← main");
        assert_eq!(footer.incoming.title, "feat ← main (1 commit)");
        assert_eq!(footer.incoming.aria_label.as_deref(), Some("feat ← main (1 commit)"));
        assert!(!footer.incoming.disabled);
        assert_eq!(footer.destination_path, None);
        assert_eq!(footer.notes, vec!["Uncommitted changes", REMOTE_CONFLICT_HINT]);
        assert_eq!(footer.auto.kind, "merge");
        assert_eq!(footer.auto.class, "ai-checkout-option ai-merge-option");
        assert_eq!(footer.auto.name, AI_AUTO_MERGE_NAME);
        assert_eq!(footer.auto.hint, AI_AUTO_MERGE_HINT);
        assert!(!footer.auto.enabled);
        assert!(!footer.auto.disabled);

        let mut unknown = state();
        unknown.merged = None;
        unknown.incoming = None;
        unknown.changes = false;
        let footer = merge_footer(&unknown, true);
        assert_eq!(footer.action.text, "feat → main");
        assert_eq!(footer.action.title, "feat → main (2 commits)");
        assert_eq!(footer.action.aria_label.as_deref(), Some("feat → main (2 commits)"));
        assert!(footer.action.disabled, "null ancestry disables merge into main");
        assert_eq!(footer.incoming.text, "feat ← main");
        assert_eq!(footer.incoming.title, "feat ← main (already included)");
        assert_eq!(footer.incoming.aria_label, None);
        assert!(footer.incoming.disabled);
        assert!(footer.notes.is_empty());
        assert!(!footer.auto.disabled);

        let mut mainline = state();
        mainline.branch = "main".into();
        mainline.target = "main".into();
        mainline.merged = None;
        mainline.incoming = Some(false);
        mainline.ahead = 0;
        mainline.behind = 4;
        mainline.changes = false;
        mainline.ai_merge = true;
        let footer = merge_footer(&mainline, true);
        assert_eq!(footer.incoming.title, "main ← main (already included)");
        assert_eq!(footer.incoming.aria_label, None);
        assert!(footer.incoming.disabled);
        assert_eq!(footer.action.text, "main → main");
        assert_eq!(footer.action.aria_label, None);
        assert!(footer.action.disabled);
        assert!(footer.notes.is_empty());
        assert!(footer.auto.enabled);
        assert!(footer.auto.disabled, "auto merge is disabled on the mainline itself");

        let mut old = state();
        old.target = String::new();
        old.target_bookmark = "bm".into();
        old.merged = Some(true);
        old.incoming = Some(false);
        old.ahead = 3;
        old.changes = false;
        old.destination = Some(MergeRef {
            path: "/w/.wt/x".into(),
            branch: "main".into(),
            bookmark: "bm".into(),
            node: "n".into(),
            ..Default::default()
        });
        let footer = merge_footer(&old, false);
        assert_eq!(footer.action.text, "feat → bm");
        assert_eq!(footer.action.title, "feat → bm");
        assert_eq!(footer.action.aria_label, None);
        assert!(footer.action.disabled);
        assert_eq!(footer.incoming.text, "feat ← bm");
        assert_eq!(footer.incoming.title, "feat ← bm");
        assert!(footer.incoming.disabled);
        assert_eq!(footer.destination_path.as_deref(), Some("/w/.wt/x"));
        assert_eq!(footer.action.destination.as_ref().unwrap()["branch"], "main");
        assert_eq!(footer.incoming.destination.as_ref().unwrap()["path"], "/w/.wt/x");
        assert_eq!(footer.notes, vec!["History includes return merges. No merge into main needed."]);
        assert!(footer.auto.disabled, "non-live footer disables auto merge");
    }

    #[test]
    fn remote_loading_cache_and_save_guards_match_merge_target_lifecycle() {
        let mut s = state();
        s.preview = false;
        let loading = remote_row_loading(&s);
        assert_eq!(loading.caption, "Loading…");
        assert_eq!(loading.link_title, None);
        assert_eq!(loading.link_action, RemoteLinkAction::OpenRemotes);
        assert_eq!(loading.push_label, "Push");
        assert_eq!(loading.pull_label, "Pull");
        assert!(loading.push_disabled && loading.pull_disabled);
        assert!(loading.starts_plan);
        s.preview = true;
        assert!(!remote_row_loading(&s).starts_plan, "preview rows do not call push-info");

        assert!(remote_plan_current(true, true));
        assert!(!remote_plan_current(false, true));
        assert!(!remote_plan_current(true, false));

        assert_eq!(remote_actions_key(&s), r#"["feat","",null,false]"#);
        s.source_id = Some("src".into());
        s.no_mainline = true;
        let key = remote_actions_key(&s);
        assert_eq!(key, r#"["feat","","src",true]"#);
        let mut cache = RemoteActionsCache::default();
        assert!(cache.needs_rebuild(&s));
        assert!(!cache.needs_rebuild(&s));
        assert_eq!(cache.key(), Some(key.as_str()));
        s.no_mainline = false;
        assert!(cache.needs_rebuild(&s), "noMainline is part of the cache key");
        cache.clear();
        assert_eq!(cache.key(), None);
        assert!(cache.needs_rebuild(&s), "force load clears remoteActions");

        assert_eq!(ai_checkout_toggle(true), AiCheckoutControl { checked: true, disabled: true });
        assert_eq!(ai_checkout_settled(true, true), AiCheckoutControl { checked: true, disabled: false });
        assert_eq!(ai_checkout_settled(true, false), AiCheckoutControl { checked: false, disabled: false });
        assert_eq!(ai_checkout_settled(false, false), AiCheckoutControl { checked: true, disabled: false });
        assert_eq!(merge_ai_save_ready(true, true), Ok(()));
        assert_eq!(merge_ai_save_ready(false, true), Err("Reopen the menu."));
        assert_eq!(merge_ai_save_ready(true, false), Err("Reopen the menu."));
        assert!(merge_ai_saved(&s, true, true).unwrap().ai_merge);
        assert_eq!(merge_ai_saved(&s, true, false), None);

        assert_eq!(
            merge_actions_busy(true, false, true),
            MergeBusyFlags { anchor_disabled: true, panel_button_disabled: true, quick_disabled: true }
        );
        assert_eq!(
            merge_actions_busy(false, true, false),
            MergeBusyFlags { anchor_disabled: false, panel_button_disabled: true, quick_disabled: true }
        );
        assert_eq!(
            merge_actions_busy(false, false, true),
            MergeBusyFlags { anchor_disabled: false, panel_button_disabled: false, quick_disabled: false }
        );
    }

    #[test]
    fn mainline_operate_guard_checks_branch_node_destination_and_confirm() {
        let state = json!({
            "vcs": "git", "branch": "feat", "sourceId": "n1", "target": "feat",
            "targetId": "n1", "noMainline": false, "root": "/w", "bookmark": "",
            "destination": null
        });
        let mut data = json!({"action": "push", "branch": "feat", "sourceId": "n1", "destination": null});
        assert_eq!(
            mainline_operate_guard(&state, &data, Some("feat")).unwrap_err(),
            MainlinePlanError { message: MAINLINE_CONFIRM, status: 400 }
        );
        data["confirm"] = json!(true);
        assert_eq!(mainline_operate_guard(&state, &data, Some("feat")), Ok(()));
        assert_eq!(
            mainline_operate_guard(
                &state,
                &json!({"action": "push-info", "branch": "feat", "sourceId": "n1", "destination": null}),
                Some("feat")
            ),
            Ok(())
        );
        let mut wrong = data.clone();
        wrong["branch"] = json!("other");
        assert_eq!(mainline_operate_guard(&state, &wrong, Some("feat")).unwrap_err().status, 409);
        assert_eq!(mainline_operate_guard(&state, &data, Some("other")).unwrap_err().status, 409);
        let mut no_main = state.clone();
        no_main["noMainline"] = json!(true);
        no_main["target"] = json!("other");
        no_main["targetId"] = json!("n9");
        let mut no_main_data = data.clone();
        no_main_data["noMainline"] = json!(true);
        assert_eq!(mainline_operate_guard(&no_main, &no_main_data, Some("feat")), Ok(()));
        assert_eq!(mainline_operate_guard(&no_main, &data, Some("feat")).unwrap_err().status, 409);
        let hg_state = json!({
            "vcs": "hg", "branch": "feat", "sourceId": "n1", "target": "feat", "targetId": "n1",
            "noMainline": false, "root": "/w", "bookmark": "bm",
            "destination": {"path": "/w", "bookmark": "bm"}
        });
        let mut hg_data = data.clone();
        hg_data["destination"] = json!({"path": "/w", "bookmark": "bm"});
        hg_data["bookmark"] = json!("bm");
        hg_data["action"] = json!("push-info");
        assert_eq!(mainline_operate_guard(&hg_state, &hg_data, Some("feat")), Ok(()));
        let mut bad_dest = hg_data.clone();
        bad_dest["destination"] = json!({"path": "/w", "bookmark": "other"});
        assert_eq!(mainline_operate_guard(&hg_state, &bad_dest, Some("feat")).unwrap_err().status, 409);
        let no_dest = json!({
            "vcs": "hg", "branch": "feat", "sourceId": "n1", "target": "feat", "targetId": "n1",
            "noMainline": false, "root": "/w", "bookmark": "bm", "destination": null
        });
        let no_dest_data = json!({"action": "push-info", "branch": "feat", "sourceId": "n1",
            "destination": null, "bookmark": "wrong"});
        assert_eq!(mainline_operate_guard(&no_dest, &no_dest_data, Some("feat")).unwrap_err().status, 409);
        let mut ok_no_dest = no_dest_data.clone();
        ok_no_dest["bookmark"] = json!("bm");
        assert_eq!(mainline_operate_guard(&no_dest, &ok_no_dest, Some("feat")), Ok(()));
        assert_eq!(
            mainline_hg_checkout_guard(
                &no_dest,
                &json!({"node": "n1", "branch": "feat", "bookmark": "bm"})
            ),
            Ok(())
        );
        assert_eq!(
            mainline_hg_checkout_guard(&no_dest, &json!({"node": "n2", "branch": "feat", "bookmark": "bm"}))
                .unwrap_err().status,
            409
        );
    }

    #[test]
    fn mainline_hg_pull_push_decisions_and_receipts() {
        let heads = vec!["tip".to_string()];
        assert_eq!(
            mainline_hg_pull_decision("n1", Some("bm"), &heads, Some("n1")),
            HgPullDecision::FastForward { tip: "tip".into(), bookmark: Some("bm".into()) }
        );
        assert_eq!(
            mainline_hg_pull_decision("n1", None, &heads, Some("n1")),
            HgPullDecision::FastForward { tip: "tip".into(), bookmark: None }
        );
        assert_eq!(
            mainline_hg_pull_decision("n1", None, &heads, None),
            HgPullDecision::Blocked(MAINLINE_HG_NO_ANCESTOR)
        );
        assert_eq!(
            mainline_hg_pull_decision("n1", None, &["0000".into()], Some("0000")),
            HgPullDecision::Blocked(MAINLINE_HG_NO_ANCESTOR)
        );
        assert_eq!(
            mainline_hg_pull_decision("n1", None, &heads, Some("old")),
            HgPullDecision::Handoff { heads: heads.clone() }
        );
        let many: Vec<String> = (0..12).map(|i| format!("h{i}")).collect();
        let HgPullDecision::Handoff { heads } = mainline_hg_pull_decision("n1", None, &many, None) else {
            panic!("handoff")
        };
        assert_eq!(heads.len(), 10);
        assert_eq!(
            mainline_hg_push_decision(2, "origin"),
            HgPushDecision::Integrate { incoming: 2, remote: "origin".into() }
        );
        assert_eq!(mainline_hg_push_decision(0, "origin"), HgPushDecision::Transfer);

        assert_eq!(
            mainline_error_transfer("push", true, MAINLINE_CHANGED),
            Some(json!({"action": "push", "status": "changed"}))
        );
        assert_eq!(
            mainline_error_transfer("pull", true, MAINLINE_STALE),
            Some(json!({"action": "pull", "status": "changed"}))
        );
        assert_eq!(mainline_error_transfer("pull", true, "boom"), Some(json!({"action": "pull", "status": "failed"})));
        assert_eq!(mainline_error_transfer("push", false, MAINLINE_CHANGED), None);
        assert_eq!(mainline_error_transfer("push-info", true, MAINLINE_CHANGED), None);

        let state = json!({"branch": "feat", "bookmark": ""});
        let data = json!({"plan": {"remote": "origin/main", "pullRemote": "upstream/main"}});
        assert_eq!(
            mainline_transfer_receipt("push", &state, &data, &json!({"total": 2})),
            Some(json!({"action": "push", "status": "ok", "local": "feat", "remote": "origin/main", "total": 2}))
        );
        let state_bm = json!({"branch": "feat", "bookmark": "bm"});
        assert_eq!(
            mainline_transfer_receipt("pull", &state_bm, &data, &json!({"handoff": "x"})),
            Some(json!({"action": "pull", "status": "handoff", "local": "bm", "remote": "upstream/main"}))
        );
        assert_eq!(
            mainline_transfer_receipt("pull", &state_bm, &data, &json!({"handoff": false, "deliveryError": "e"}))
                .unwrap()["status"],
            "deliveryError"
        );
        assert_eq!(mainline_transfer_receipt("push", &state, &data, &json!({"total": 0})), None);
        assert_eq!(mainline_transfer_receipt("push-info", &state, &data, &json!({"total": 1})), None);
        assert_eq!(mainline_transfer_receipt("push", &state, &data, &json!({"preview": {}})), None);
    }
    #[test]
    fn remote_result_notes_and_handoff_source() {
        let ok = json!({"action":"push","status":"ok","local":"feat","remote":"origin/main","total":2});
        assert_eq!(remote_result_note(&ok), "Push successful: feat → origin/main (2 commits)");
        let one = json!({"action":"pull","status":"ok","local":"main","remote":"origin/main","total":1});
        assert_eq!(remote_result_note(&one), "Pull successful: main ← origin/main (1 commit)");
        let changed = json!({"action":"pull","status":"changed","local":"main","remote":"origin/main"});
        assert_eq!(
            remote_result_note(&changed),
            "Pull failed: main ← origin/main Branch or remote changed. Review it again."
        );
        let handoff = json!({"action":"push","status":"handoff","local":"feat","remote":"origin/main"});
        assert_eq!(
            remote_result_note(&handoff),
            "Push failed: feat → origin/main · Integration needed. Sent to AI."
        );
        let delivery = json!({"action":"push","status":"deliveryError","local":"feat","remote":"origin/main"});
        assert!(remote_result_note(&delivery).ends_with("· Integration needed. AI handoff failed."));
        let failed = json!({"action":"pull","status":"failed","local":"main","remote":"origin/main"});
        assert_eq!(
            remote_result_note(&failed),
            "Pull failed: main ← origin/main Check the working directory and remote."
        );

        let source = "Push · Push: feat → origin/main · ";
        assert_eq!(
            handoff_message_from(&json!({"handoff": "queued"}), source).unwrap(),
            "Push · Push: feat → origin/main · Queued for AI in the original conversation."
        );
        assert_eq!(
            handoff_message_from(&json!({"handoff": true}), source).unwrap(),
            "Push · Push: feat → origin/main · Sent to AI in the original conversation."
        );
        assert_eq!(
            handoff_message_from(&json!({"deliveryError": "offline"}), source).unwrap(),
            "Push · Push: feat → origin/main · AI handoff failed: offline"
        );
        // Without a source the old wording is preserved.
        assert_eq!(
            handoff_message(&json!({"handoff": "queued"})).unwrap(),
            "Merge failed. Queued for AI."
        );
    }

    #[test]
    fn remote_jobs_progress_and_toasts() {
        let mut jobs = RemoteJobs::default();
        assert!(!jobs.anchor_disabled("a"));
        jobs.begin_check("a");
        assert_eq!(jobs.progress("a"), Some("Checking connection…"));
        assert!(jobs.anchor_disabled("a"));
        jobs.begin_transfer("a", true);
        assert_eq!(jobs.progress("a"), Some("Pulling…"));
        jobs.begin_transfer("b", false);
        assert_eq!(jobs.progress("b"), Some("Pushing…"));
        jobs.actions_busy = true;
        assert!(jobs.anchor_disabled("c"));
        assert!(!jobs.finish("a", "b"));
        assert_eq!(jobs.progress("a"), None);
        assert!(jobs.finish("b", "b"));
        assert_eq!(jobs.progress("b"), None);
        assert_eq!(remote_success_toast(true, "Pull ← origin/main", Some(1)), "Pulled · Pull ← origin/main (1 commit)");
        assert_eq!(remote_success_toast(false, "Push → origin/main", Some(3)), "Pushed · Push → origin/main (3 commits)");
        assert_eq!(remote_success_toast(false, "Push → origin/main", None), "Pushed · Push → origin/main");
        assert_eq!(remote_error_toast("Push · Push → origin/main · ", "offline"), "Push · Push → origin/main · offline");
        assert!(remote_post_transfer_resync("a", "a", true));
        assert!(!remote_post_transfer_resync("a", "b", true));
        assert!(!remote_post_transfer_resync("a", "a", false));
    }
    #[test]
    fn workflow_checkout_guards_for_merge_and_mainline() {
        let err = Err("Pause the workflow before changing this worktree. 请先暂停工作流，再修改该工作树。");
        // Incoming or state.incoming guards the source checkout even for an outgoing action.
        assert_eq!(merge_operate_checkout_guards(true, true, false, None), err);
        assert_eq!(merge_operate_checkout_guards(true, false, true, None), err);
        // Outgoing guards the destination worktree.
        assert_eq!(merge_operate_checkout_guards(false, false, false, Some(true)), err);
        assert_eq!(merge_operate_checkout_guards(false, true, false, Some(true)), Ok(()));
        assert_eq!(merge_operate_checkout_guards(false, false, false, Some(false)), Ok(()));
        assert_eq!(merge_operate_checkout_guards(false, false, false, None), Ok(()));
        assert_eq!(merge_operate_checkout_guards(true, false, false, Some(false)), Ok(()));
        assert_eq!(mainline_operate_checkout_guard("pull", true), err);
        assert_eq!(mainline_operate_checkout_guard("pull", false), Ok(()));
        assert_eq!(mainline_operate_checkout_guard("push", true), Ok(()));
        assert_eq!(mainline_operate_checkout_guard("push-info", true), Ok(()));
    }

    #[test]
    fn git_pull_previews_and_diverged_clean_merge_decisions_follow_mainline_push() {
        let clean_tree = "a".repeat(40);
        let parsed = parse_merge_tree_result(Some(0), format!("{clean_tree}\n").as_bytes(), &clean_tree);
        assert_eq!(parsed, Ok(Some(clean_tree.clone())));
        assert_eq!(parse_merge_tree_result(Some(1), b"deadbeef\n", "deadbeef").unwrap(), None);
        assert_eq!(
            parse_merge_tree_result(Some(0), b"deadbeef\nextra", "deadbeef").unwrap_err(),
            MergeTreeError::Failed
        );
        assert_eq!(parse_merge_tree_result(Some(1), b"bad\nmore", "bad").unwrap(), None);
        assert_eq!(parse_merge_tree_result(Some(128), b"bad\n", "bad").unwrap_err(), MergeTreeError::Failed);
        assert_eq!(
            parse_merge_tree_result(Some(129), b"", "bad").unwrap_err().message(),
            MERGE_TREE_UNSUPPORTED
        );
        assert_eq!(parse_merge_tree_result(None, b"", "bad").unwrap_err(), MergeTreeError::Failed);
        assert_eq!(
            parse_merge_tree_result(Some(0), b"nothex\n", "nothex").unwrap_err(),
            MergeTreeError::Failed
        );

        assert_eq!(
            mainline_git_remote_plan("pull-preview", 1, 2, "tip", "origin/main", "origin/main"),
            GitRemotePlan::Preview { total: 2, preview: "tip".into() }
        );
        assert_eq!(
            mainline_git_remote_plan("pull", 1, 2, "tip", "origin/main", "origin/main"),
            GitRemotePlan::PullMerge {
                total: 2,
                ahead: 1,
                behind: 2,
                tip: "tip".into(),
                pull_remote: "origin/main".into(),
            }
        );
        assert_eq!(
            mainline_git_remote_plan("pull", 0, 2, "tip", "origin/main", "origin/main"),
            GitRemotePlan::PullFastForward { total: 2 }
        );
        assert_eq!(
            mainline_git_remote_plan("pull", 1, 0, "tip", "origin/main", "origin/main"),
            GitRemotePlan::Changed
        );
        assert_eq!(
            mainline_git_remote_plan("push-preview", 1, 0, "tip", "origin/main", "origin/main"),
            GitRemotePlan::Preview { total: 1, preview: "tip".into() }
        );
        assert_eq!(
            mainline_git_remote_plan("push", 1, 0, "tip", "origin/main", "origin/main"),
            GitRemotePlan::Push { total: 1 }
        );
        match mainline_git_remote_plan("push-preview", 1, 2, "tip", "origin/main", "origin/pull") {
            GitRemotePlan::Handoff(value) => {
                assert_eq!(value["integrate"], "双方分叉");
                assert_eq!(value["remote"], "origin/main");
                assert_eq!(value["ahead"], 1);
                assert_eq!(value["behind"], 2);
            }
            other => panic!("unexpected {other:?}"),
        }
        assert_eq!(
            mainline_git_handoff(0, 2, "tip", "origin/main")["integrate"],
            "远端领先"
        );
        assert!(merge_commit_parents_match(
            &["node".to_string(), "tip".to_string()],
            "node",
            "tip"
        ));
        assert!(!merge_commit_parents_match(
            &["tip".to_string(), "node".to_string()],
            "node",
            "tip"
        ));
        assert_eq!(merge_failure_outcome(false, false, false), MergeFailureOutcome::NotStarted);
        assert_eq!(
            merge_failure_outcome(true, true, false).message(),
            MERGE_ABORT_FAILED
        );
        assert_eq!(
            merge_failure_outcome(true, true, true).message(),
            MERGE_CONFLICT_ABORTED
        );
        assert_eq!(
            merge_failure_outcome(true, false, true).message(),
            MERGE_COMMIT_BLOCKED_ABORTED
        );
    }

}
