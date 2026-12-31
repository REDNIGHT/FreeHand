//! Merge target selection and merge action rules — pure port of `web/merge-target.js`.

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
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
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct MergeState {
    #[serde(default)]
    pub vcs: String,
    #[serde(default)]
    pub cwd: String,
    #[serde(default)]
    pub root: String,
    #[serde(default)]
    pub main_root: String,
    #[serde(default)]
    pub worktree_base: String,
    #[serde(default)]
    pub branch: String,
    #[serde(default)]
    pub bookmark: String,
    #[serde(default)]
    pub target: String,
    #[serde(default)]
    pub pending_target: Option<String>,
    #[serde(default)]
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
    #[serde(default)]
    pub ai_merge: bool,
    #[serde(default)]
    pub preview: bool,
    #[serde(default)]
    pub branches: Vec<String>,
    #[serde(default)]
    pub targets: Vec<MergeRef>,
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
        branch: if state.target.is_empty() { state.pending_target.clone().unwrap_or_default() } else { state.target.clone() },
        bookmark: state.target_bookmark.clone(),
        node: String::new(),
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
    let same = state.branch == state.target
        && state
            .destination
            .as_ref()
            .map(|dest| dest.path == state.root && state.bookmark == dest.bookmark)
            .unwrap_or(true);
    MergeActions {
        into_main: state.merged == Some(false),
        from_main: state.incoming == Some(true),
        allow_auto: live && !same,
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

/// `POST /api/workbench/merge-target` body (`actionFor` and the AI checkbox callback).
pub fn merge_target_payload(
    state: &MergeState,
    action: MergeAction,
    target: Option<&str>,
    destination: Option<&Value>,
) -> Value {
    let mut body = Map::new();
    body.insert("action".into(), Value::String(action.as_str().into()));
    body.insert("target".into(), Value::String(target.unwrap_or("").to_string()));
    body.insert("expected_cwd".into(), Value::String(state.cwd.clone()));
    body.insert("branch".into(), Value::String(state.branch.clone()));
    body.insert("bookmark".into(), Value::String(state.bookmark.clone()));
    body.insert("destination".into(), destination.cloned().unwrap_or(Value::Null));
    body.insert("confirm".into(), Value::Bool(action != MergeAction::Select));
    if action == MergeAction::AiMerge {
        body.insert("aiMerge".into(), Value::Bool(state.ai_merge));
    }
    body.insert("sourceId".into(), Value::Null);
    body.insert("targetId".into(), Value::Null);
    Value::Object(body)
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
    let actions = merge_actions(state, choices.live);
    let (current, main) = if choices.live {
        merge_labels(state)
    } else {
        (state.branch.clone(), state.target_bookmark.clone())
    };
    let _ = (current, main);
    if !state.destination.as_ref().map(|d| d.path != state.main_root).unwrap_or(false) {
        // Footer notes/buttons are rendered by the display layer from `merge_actions`; entries only
        // carry selectable targets.
    }
    let _ = actions;
    entries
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
            destination: Some(MergeRef { path: "/w".into(), branch: "default".into(), bookmark: "bm".into(), node: String::new() }),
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
}
