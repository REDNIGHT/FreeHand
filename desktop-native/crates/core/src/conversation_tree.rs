//! Saved conversation-tree flow bindings from `conversation_tree.py`: layout validation,
//! `project_flows` / `task_flow` / `registered_archive` / `flow_for_restore` reads and the locked
//! `update_flow` read-modify-write. Sidebar rendering lives in `tree.rs` and `workflow.rs`.

use crate::task_store::atomic_write_json;
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, File, OpenOptions, TryLockError};
use std::io::ErrorKind;
use std::path::{Path, PathBuf};

pub const TREE_FILE: &str = "conversation-tree.json";
pub const TREE_READ_ERROR: &str = "Cannot read the saved conversation tree.";
pub const TREE_FLOW_MISSING: &str =
    "Cannot find the parent flow. 找不到所属流，请刷新工作流。";
pub const RESTORE_READ_ERROR: &str =
    "Cannot read the parent flow. 无法读取原流信息，未恢复对话。";
pub const RESTORE_CHANGED_ERROR: &str = "The parent flow changed. 原流归属已变化，未恢复对话。";
pub const TREE_CHANGED_ERROR: &str = "The tree changed. Refresh and try again.";
pub const FLOW_LAYOUT_ERROR: &str = "Cannot read file: conversation-tree.json";
const FLOW_FILE: &str = "waterfall.json";

pub fn tree_path(home: &Path) -> PathBuf {
    home.join(TREE_FILE)
}

/// `conversation_tree._valid_layout`: a non-negative integer revision, unique reachable IDs,
/// promoted IDs that point at an earlier sibling, and empty nodes attached to listed projects.
pub fn valid_layout(data: &Value) -> bool {
    let Some(object) = data.as_object() else {
        return false;
    };
    let Some(revision) = object.get("revision") else {
        return false;
    };
    if !(revision.is_u64() || revision.as_i64().is_some_and(|value| value >= 0)) {
        return false;
    }
    let Some(projects) = object.get("projects").and_then(Value::as_array) else {
        return false;
    };
    let mut project_names = BTreeSet::new();
    for project in projects {
        let Some(name) = project.as_str() else {
            return false;
        };
        if !project_names.insert(name.to_string()) {
            return false;
        }
    }
    let Some(children) = object.get("children").and_then(Value::as_object) else {
        return false;
    };
    let promoted = match object.get("promoted") {
        None => None,
        Some(Value::Object(map)) => Some(map),
        Some(_) => return false,
    };
    let mut seen = BTreeSet::new();
    seen.insert(String::new());
    let mut stack = vec![String::new()];
    let empty_ids: Vec<Value> = Vec::new();
    while let Some(current) = stack.pop() {
        let ids: &Vec<Value> = match children.get(&current) {
            Some(Value::Array(items)) => items,
            Some(_) => return false,
            None => &empty_ids,
        };
        let mut siblings = BTreeSet::new();
        for item in ids {
            let Some(sid) = item.as_str() else {
                return false;
            };
            if seen.contains(sid) {
                return false;
            }
            if let Some(target) = promoted.and_then(|map| map.get(sid)) {
                let Some(target) = target.as_str() else {
                    return false;
                };
                if !siblings.contains(target) {
                    return false;
                }
            }
            siblings.insert(sid.to_string());
            seen.insert(sid.to_string());
            stack.push(sid.to_string());
        }
    }
    if children.keys().any(|key| !seen.contains(key)) {
        return false;
    }
    if promoted.is_some_and(|map| {
        map.keys().any(|key| !seen.contains(key)) || map.contains_key("")
    }) {
        return false;
    }
    let empty = match object.get("empty_nodes") {
        None => None,
        Some(Value::Object(map)) => Some(map),
        Some(_) => return false,
    };
    if let Some(empty) = empty {
        for (sid, node) in empty {
            if !sid.starts_with("empty-") || !seen.contains(sid) {
                return false;
            }
            let Some(node) = node.as_object() else {
                return false;
            };
            let project_ok = node
                .get("project")
                .and_then(Value::as_str)
                .is_some_and(|project| project_names.contains(project));
            if !project_ok || !node.get("title").is_some_and(Value::is_string) {
                return false;
            }
        }
    }
    true
}

/// `conversation_tree._load`: a missing file is an empty `{}` layout, unreadable/invalid JSON or a
/// layout that fails validation is `None`; other I/O failures surface as errors.
pub fn load_saved_layout(path: &Path) -> Result<Option<Value>, String> {
    let bytes = match fs::read(path) {
        Ok(bytes) => bytes,
        Err(error) if error.kind() == ErrorKind::NotFound => return Ok(Some(json!({}))),
        Err(error) => return Err(error.to_string()),
    };
    let Ok(text) = String::from_utf8(bytes) else {
        return Ok(None);
    };
    let Ok(data) = serde_json::from_str::<Value>(&text) else {
        return Ok(None);
    };
    Ok(valid_layout(&data).then_some(data))
}

fn empty_nodes(data: &Value) -> Option<&serde_json::Map<String, Value>> {
    data.get("empty_nodes").and_then(Value::as_object)
}

/// `conversation_tree.project_flows`: saved `empty_nodes[].flow` bindings for one project.
pub fn project_flows(
    home: &Path,
    project: &str,
) -> Result<std::collections::BTreeMap<String, Value>, String> {
    let data = load_saved_layout(&tree_path(home))?;
    let Some(data) = data else {
        return Err(TREE_READ_ERROR.to_string());
    };
    let mut flows = std::collections::BTreeMap::new();
    if let Some(nodes) = empty_nodes(&data) {
        for (fid, node) in nodes {
            let Some(node) = node.as_object() else { continue };
            if node.get("project").and_then(Value::as_str) != Some(project) {
                continue;
            }
            if let Some(flow) = node.get("flow") {
                flows.insert(fid.clone(), flow.clone());
            }
        }
    }
    Ok(flows)
}

/// `conversation_tree.task_flow`: find the saved parent flow containing `sid` and include its id.
pub fn task_flow(home: &Path, sid: &str) -> Result<Value, String> {
    let data = load_saved_layout(&tree_path(home))?;
    if let Some(data) = data {
        if data.as_object().is_some_and(|object| !object.is_empty()) {
            if let Some(nodes) = empty_nodes(&data) {
                for (fid, node) in nodes {
                    let Some(node) = node.as_object() else { continue };
                    let Some(flow) = node.get("flow") else { continue };
                    let contains = data
                        .get("children")
                        .and_then(Value::as_object)
                        .and_then(|children| children.get(fid))
                        .and_then(Value::as_array)
                        .is_some_and(|ids| ids.iter().any(|id| id.as_str() == Some(sid)));
                    if contains {
                        let mut flow = flow.clone();
                        if let Some(map) = flow.as_object_mut() {
                            map.insert("id".to_string(), json!(fid));
                            return Ok(flow);
                        }
                        return Err("conversation-tree flow is not an object".to_string());
                    }
                }
            }
        }
    }
    Err(TREE_FLOW_MISSING.to_string())
}

/// `conversation_tree.registered_archive`: an archived task still listed in its flow's `order`.
pub fn registered_archive(
    home: &Path,
    archived: bool,
    tree_parent: Option<&str>,
    id: &str,
) -> Result<bool, String> {
    let Some(parent) = tree_parent.filter(|parent| parent.starts_with("empty-")) else {
        return Ok(false);
    };
    if !archived {
        return Ok(false);
    }
    let data = load_saved_layout(&tree_path(home))?;
    let Some(data) = data else {
        return Ok(false);
    };
    let listed = empty_nodes(&data)
        .and_then(|nodes| nodes.get(parent))
        .and_then(Value::as_object)
        .and_then(|node| node.get("flow"))
        .and_then(Value::as_object)
        .and_then(|flow| flow.get("order"))
        .and_then(Value::as_array)
        .is_some_and(|order| order.iter().any(|item| item.as_str() == Some(id)));
    Ok(listed)
}

fn project_path(info: &Value) -> Option<&str> {
    let object = info.as_object()?;
    match object.get("project") {
        Some(value) => value.as_str(),
        None => object.get("cwd").and_then(Value::as_str),
    }
}

/// `conversation_tree.flow_for_restore`: resolve the saved parent flow and require it to still
/// belong to the conversation's project. A missing empty node returns `Ok(None)`.
pub fn flow_for_restore(home: &Path, info: &Value) -> Result<Option<Value>, String> {
    let data = load_saved_layout(&tree_path(home))?;
    let parent = info
        .get("tree_parent")
        .and_then(Value::as_str)
        .filter(|parent| !parent.is_empty());
    let Some(data) = data.filter(|data| {
        data.as_object().is_some_and(|object| !object.is_empty())
    }) else {
        return Err(RESTORE_READ_ERROR.to_string());
    };
    let Some(parent) = parent else {
        return Err(RESTORE_READ_ERROR.to_string());
    };
    let Some(node) = empty_nodes(&data).and_then(|nodes| nodes.get(parent)) else {
        return Ok(None);
    };
    let Some(node) = node.as_object() else {
        return Ok(None);
    };
    let has_flow = node.contains_key("flow");
    let project_matches =
        node.get("project").and_then(Value::as_str) == project_path(info);
    if !has_flow || !project_matches {
        return Err(RESTORE_CHANGED_ERROR.to_string());
    }
    Ok(node.get("flow").cloned())
}

struct SettingsLock {
    file: File,
}

impl Drop for SettingsLock {
    fn drop(&mut self) {
        let _ = self.file.unlock();
    }
}

fn lock_settings(home: &Path) -> Result<SettingsLock, String> {
    fs::create_dir_all(home).map_err(|error| error.to_string())?;
    let file = OpenOptions::new()
        .read(true)
        .append(true)
        .create(true)
        .open(home.join("config.lock"))
        .map_err(|error| error.to_string())?;
    file.lock().map_err(|error| error.to_string())?;
    Ok(SettingsLock { file })
}

/// Optional field patch passed to `conversation_tree.update_flow`.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct FlowUpdate {
    pub held: Option<bool>,
    pub order: Option<Vec<String>>,
    pub last_execution: Option<Value>,
    pub starting: Option<String>,
    pub ai_worktree: Option<bool>,
}

/// `conversation_tree.update_flow`: under the shared config lock patch the flow, clear a stale
/// `last_execution` for a rerun of the same session, bump the layout revision, write atomically
/// and return `(flow, children)`.
pub fn update_flow(
    home: &Path,
    project: &str,
    fid: &str,
    update: &FlowUpdate,
) -> Result<(Value, Vec<String>), String> {
    let path = tree_path(home);
    let _guard = lock_settings(home)?;
    let Some(mut data) = load_saved_layout(&path)? else {
        return Err(TREE_READ_ERROR.to_string());
    };
    let Some(object) = data.as_object_mut() else {
        return Err(TREE_READ_ERROR.to_string());
    };
    {
        let node = object
            .get("empty_nodes")
            .and_then(Value::as_object)
            .and_then(|nodes| nodes.get(fid))
            .and_then(Value::as_object);
        let Some(node) = node else {
            return Err(TREE_FLOW_MISSING.to_string());
        };
        let project_matches = node.get("project").and_then(Value::as_str) == Some(project);
        if !project_matches || !node.contains_key("flow") {
            return Err(TREE_FLOW_MISSING.to_string());
        }
    }
    let flow = object
        .get_mut("empty_nodes")
        .and_then(Value::as_object_mut)
        .and_then(|nodes| nodes.get_mut(fid))
        .and_then(Value::as_object_mut)
        .and_then(|node| node.get_mut("flow"))
        .and_then(Value::as_object_mut)
        .ok_or_else(|| "conversation-tree flow is not an object".to_string())?;
    if let Some(flag) = update.ai_worktree {
        flow.insert("aiWorktree".to_string(), Value::Bool(flag));
    }
    if let Some(flag) = update.held {
        flow.insert("held".to_string(), Value::Bool(flag));
    }
    if let Some(order) = &update.order {
        flow.insert("order".to_string(), json!(order));
    }
    if let Some(last) = &update.last_execution {
        flow.insert("last_execution".to_string(), last.clone());
    } else if let Some(starting) = &update.starting {
        let matches = flow
            .get("last_execution")
            .and_then(Value::as_object)
            .and_then(|last| last.get("id"))
            .and_then(Value::as_str)
            == Some(starting.as_str());
        if matches {
            flow.remove("last_execution");
        }
    }
    let flow_value = Value::Object(flow.clone());
    let revision = object
        .get("revision")
        .and_then(Value::as_u64)
        .ok_or_else(|| TREE_READ_ERROR.to_string())?;
    let next_revision = revision
        .checked_add(1)
        .ok_or_else(|| TREE_READ_ERROR.to_string())?;
    object.insert("revision".to_string(), Value::from(next_revision));
    let children = object
        .get("children")
        .and_then(Value::as_object)
        .and_then(|children| children.get(fid))
        .and_then(Value::as_array)
        .map(|ids| {
            ids.iter()
                .filter_map(|id| id.as_str().map(str::to_string))
                .collect()
        })
        .unwrap_or_default();
    atomic_write_json(&path, &data)?;
    Ok((flow_value, children))
}

/// Error raised by `conversation_tree.layout`: `TreeError` maps to HTTP 409, while an
/// unreadable layout with `require_flows` uses `WorkbenchError(..., 409, code="flow_layout")`.
#[derive(Debug, Clone, PartialEq)]
pub struct LayoutError {
    pub message: String,
    pub status: u16,
    pub code: Option<String>,
}

impl LayoutError {
    fn tree(message: impl Into<String>) -> Self {
        Self { message: message.into(), status: 409, code: None }
    }

    fn flow_layout() -> Self {
        Self {
            message: FLOW_LAYOUT_ERROR.to_string(),
            status: 409,
            code: Some("flow_layout".to_string()),
        }
    }

    fn io(message: String) -> Self {
        Self { message, status: 500, code: None }
    }
}

/// Which drag/edit payload `layout` applies after loading and validating the revision.
#[derive(Debug, Clone, Copy)]
pub enum LayoutChange<'a> {
    Move(&'a Value),
    Node(&'a Value),
}

fn is_falsy_layout(value: &Value) -> bool {
    match value {
        Value::Null => true,
        Value::Bool(flag) => !*flag,
        Value::Number(number) => number.as_f64() == Some(0.0),
        Value::String(text) => text.is_empty(),
        Value::Array(items) => items.is_empty(),
        Value::Object(map) => map.is_empty(),
    }
}

fn any_flow_file(path: &Path) -> bool {
    let Ok(entries) = fs::read_dir(path) else {
        return false;
    };
    entries.flatten().any(|entry| entry.path().join(FLOW_FILE).exists())
}

fn layout_unreadable(
    home: &Path,
    found: &[Value],
    projects: &[String],
    require_flows: bool,
    mutating: bool,
) -> Result<Tree, LayoutError> {
    if require_flows {
        return Err(LayoutError::flow_layout());
    }
    if mutating {
        return Err(LayoutError::tree(TREE_READ_ERROR));
    }
    let mut tree = Tree::new(found, projects, &json!({})).map_err(LayoutError::tree)?;
    tree.prune_home(home);
    Ok(tree)
}

fn now_nanos() -> u128 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|duration| duration.as_nanos())
        .unwrap_or(0)
}

fn revision_matches(value: Option<&Value>, revision: u64) -> bool {
    match value {
        Some(Value::Bool(flag)) => (*flag && revision == 1) || (!*flag && revision == 0),
        Some(Value::Number(number)) => {
            number.as_u64() == Some(revision)
                || number.as_i64().is_some_and(|value| value >= 0 && value as u64 == revision)
                || number
                    .as_f64()
                    .is_some_and(|value| value.fract() == 0.0 && value >= 0.0 && value == revision as f64)
        }
        _ => false,
    }
}

fn layout_impl(
    home: &Path,
    found: &[Value],
    projects: &[String],
    change: Option<LayoutChange<'_>>,
    edit: Option<&mut dyn FnMut(&mut Tree) -> Result<(), String>>,
    require_flows: bool,
) -> Result<Tree, LayoutError> {
    let path = tree_path(home);
    let mutating = change.is_some() || edit.is_some();
    let _guard = lock_settings(home).map_err(LayoutError::io)?;
    let saved = match load_saved_layout(&path) {
        Ok(value) => value,
        Err(_) => return layout_unreadable(home, found, projects, require_flows, mutating),
    };
    let saved_was_none = saved.is_none();
    if saved.is_none() {
        let backup = path.with_file_name(format!("{TREE_FILE}.corrupt-{}", now_nanos()));
        if fs::rename(&path, &backup).is_err() {
            return layout_unreadable(home, found, projects, require_flows, mutating);
        }
    }
    if saved.as_ref().is_none_or(is_falsy_layout) {
        let has_flow = any_flow_file(&home.join("sessions")) || any_flow_file(&home.join("trash"));
        if has_flow {
            return layout_unreadable(home, found, projects, require_flows, mutating);
        }
    }
    let empty = json!({});
    let saved_ref = saved.as_ref().unwrap_or(&empty);
    let mut tree = Tree::new(found, projects, saved_ref).map_err(LayoutError::tree)?;
    tree.prune_home(home);
    if saved_was_none {
        tree.revision = (now_nanos() / 1_000) as u64;
        tree.dirty = true;
    } else if let Some(edit) = edit {
        edit(&mut tree).map_err(LayoutError::tree)?;
    } else if let Some(change) = change {
        let payload = match change {
            LayoutChange::Move(value) | LayoutChange::Node(value) => value,
        };
        if !revision_matches(payload.get("revision"), tree.revision) {
            return Err(LayoutError::tree(TREE_CHANGED_ERROR));
        }
        match change {
            LayoutChange::Node(node) => tree.edit_empty(node).map_err(LayoutError::tree)?,
            LayoutChange::Move(moving) if moving.get("kind").and_then(Value::as_str) == Some("project") => {
                tree.move_project(
                    moving.get("id").and_then(Value::as_str),
                    moving.get("target").and_then(Value::as_str),
                    moving.get("placement").and_then(Value::as_str),
                )
                .map_err(LayoutError::tree)?;
            }
            LayoutChange::Move(moving) => {
                tree.move_node(
                    moving.get("id").and_then(Value::as_str),
                    moving.get("target").and_then(Value::as_str),
                    moving.get("placement").and_then(Value::as_str),
                    moving.get("project").and_then(Value::as_str),
                )
                .map_err(LayoutError::tree)?;
            }
        }
    }
    if tree.dirty {
        tree.revision = tree.revision.checked_add(1).ok_or_else(|| LayoutError::tree(TREE_READ_ERROR))?;
        let payload = json!({
            "revision": tree.revision,
            "projects": &tree.projects,
            "children": &tree.children,
            "promoted": &tree.promoted,
            "empty_nodes": &tree.empty_nodes,
        });
        atomic_write_json(&path, &payload).map_err(LayoutError::io)?;
    }
    if saved_was_none && mutating {
        return Err(LayoutError::tree(TREE_CHANGED_ERROR));
    }
    Ok(tree)
}

/// `conversation_tree.layout` without an edit callback: optionally apply a revision-checked drag
/// (`move`/`node`) and atomically persist dirty changes under the shared config lock.
pub fn layout_file(
    home: &Path,
    found: &[Value],
    projects: &[String],
    change: Option<LayoutChange<'_>>,
    require_flows: bool,
) -> Result<Tree, LayoutError> {
    layout_impl(home, found, projects, change, None, require_flows)
}

/// `conversation_tree.layout(..., edit=...)`: mutate the loaded layout through a callback; a
/// callback error aborts before writing, while a dirty tree is persisted after it returns.
pub fn layout_edit(
    home: &Path,
    found: &[Value],
    projects: &[String],
    edit: &mut dyn FnMut(&mut Tree) -> Result<(), String>,
    require_flows: bool,
) -> Result<Tree, LayoutError> {
    layout_impl(home, found, projects, None, Some(edit), require_flows)
}

/// `session.session_lock_path`: POSIX stores the active-turn lock under the session; Windows uses a
/// hashed name under `locks/` so the folder can be moved while locked.
pub fn session_lock_path(home: &Path, path: &Path) -> PathBuf {
    let _ = home;
    if !cfg!(windows) {
        return path.join(".state").join("session.lock");
    }
    #[cfg(windows)]
    {
        use sha2::{Digest, Sha256};
        let raw = path.to_string_lossy().replace('/', "\\").to_lowercase();
        let digest = Sha256::digest(raw.as_bytes());
        let hex: String = digest[..6].iter().map(|byte| format!("{byte:02x}")).collect();
        let name = path.file_name().and_then(|part| part.to_str()).unwrap_or("session");
        return home.join("locks").join(format!("{name}-{hex}.lock"));
    }
    #[allow(unreachable_code)]
    path.join(".state").join("session.lock")
}

/// `workbench.locked`: probe the session's active-turn lock without blocking; missing or
/// unreadable lock files report idle.
pub fn workbench_locked(home: &Path, path: &Path) -> bool {
    let lock_path = session_lock_path(home, path);
    let Ok(file) = File::open(lock_path) else {
        return false;
    };
    match file.try_lock_shared() {
        Ok(()) => {
            let _ = file.unlock();
            false
        }
        Err(TryLockError::WouldBlock) => true,
        Err(TryLockError::Error(_)) => false,
    }
}

fn workbench_outcome(path: &Path) -> Option<Value> {
    let bytes = fs::read(path.join(".state").join("workbench.json")).ok()?;
    let value: Value = serde_json::from_slice(&bytes).ok()?;
    let object = value.as_object()?;
    object.get("outcome").cloned()
}

/// `conversation_tree.status` with an explicit session directory and metadata object.
pub fn status_at(home: &Path, path: Option<&Path>, meta: Option<&Value>) -> &'static str {
    if let Some(path) = path {
        if workbench_locked(home, path) {
            return "running";
        }
    }
    let outcome = path.and_then(workbench_outcome);
    let state = if outcome.as_ref().is_some_and(|value| !is_falsy_layout(value)) {
        outcome.unwrap_or(Value::Null)
    } else {
        match meta.and_then(Value::as_object) {
            Some(object) => object.get("status").cloned().unwrap_or_else(|| json!("idle")),
            None => Value::Null,
        }
    };
    match state.as_str() {
        Some("idle" | "replied" | "done") => "idle",
        _ => "failed",
    }
}

/// `conversation_tree.status(info)`: active-turn lock wins, then `.state/workbench.json` outcome,
/// then `info.meta.status`; only idle/replied/done count as idle.
pub fn status(home: &Path, info: &Value) -> &'static str {
    let path = info.get("path").and_then(Value::as_str).map(Path::new);
    status_at(home, path, info.get("meta"))
}

pub const INVALID_TREE: &str = "Invalid conversation tree.";
pub const FLOW_ORDINARY_PARENT: &str =
    "Use the workflow panel or flow create from a pinned conversation. 流内不能添加普通对话或空节点。";
pub const CHOOSE_EMPTY_NODE: &str = "Choose an empty node in this project.";
pub const CHOOSE_PROJECT: &str = "Choose a project.";
pub const DELETE_IN_FLOW: &str =
    "Cannot promote children into a flow. 删除会将普通子节点提升到流内，不能删除。";
pub const EMPTY_NAME_REQUIRED: &str = "Supply a new name.";
pub const INVALID_NODE_ACTION: &str = "Invalid node action.";
pub const MOVE_PROJECT_ERROR: &str = "Choose another project to reorder.";
pub const INVALID_DROP: &str = "Invalid drop position.";
pub const CHOOSE_DESTINATION: &str = "Choose a destination.";
pub const CHOOSE_VISIBLE: &str = "Choose a visible conversation in this project.";
pub const MOVE_FLOW_ITEM: &str =
    "Cannot move flow items in the tree. 对话树中不能拖动流节点和子对话。";
pub const MOVE_SUBTREE_ERROR: &str = "Cannot move a conversation into its own subtree.";

fn python_truthy(value: Option<&Value>) -> bool {
    match value {
        None | Some(Value::Null) => false,
        Some(Value::Bool(flag)) => *flag,
        Some(Value::Number(number)) => number.as_f64().is_some_and(|value| value != 0.0 && !value.is_nan()),
        Some(Value::String(text)) => !text.is_empty(),
        Some(Value::Array(items)) => !items.is_empty(),
        Some(Value::Object(map)) => !map.is_empty(),
    }
}

fn string_list(value: Option<&Value>) -> Vec<String> {
    value
        .and_then(Value::as_array)
        .map(|items| items.iter().filter_map(|item| item.as_str().map(str::to_string)).collect())
        .unwrap_or_default()
}

fn string_map(value: Option<&Value>) -> BTreeMap<String, String> {
    value
        .and_then(Value::as_object)
        .map(|map| {
            map.iter()
                .filter_map(|(key, item)| item.as_str().map(|text| (key.clone(), text.to_string())))
                .collect()
        })
        .unwrap_or_default()
}

fn children_map(value: Option<&Value>) -> BTreeMap<String, Vec<String>> {
    value
        .and_then(Value::as_object)
        .map(|map| {
            map.iter()
                .map(|(key, items)| (key.clone(), string_list(Some(items))))
                .collect()
        })
        .unwrap_or_default()
}

fn parents_of(children: &BTreeMap<String, Vec<String>>) -> BTreeMap<String, String> {
    let mut parents = BTreeMap::new();
    for (parent, ids) in children {
        for sid in ids {
            parents.insert(sid.clone(), parent.clone());
        }
    }
    parents
}

fn in_flow(sid: &str, parents: &BTreeMap<String, String>, empty_nodes: &serde_json::Map<String, Value>) -> bool {
    let mut current = sid.to_string();
    while !current.is_empty() {
        if empty_nodes
            .get(&current)
            .and_then(Value::as_object)
            .is_some_and(|node| node.contains_key("flow"))
        {
            return true;
        }
        current = parents.get(&current).cloned().unwrap_or_default();
    }
    false
}

fn require_ordinary_parent(
    parent: &str,
    parents: &BTreeMap<String, String>,
    empty_nodes: &serde_json::Map<String, Value>,
) -> Result<(), String> {
    if in_flow(parent, parents, empty_nodes) {
        Err(FLOW_ORDINARY_PARENT.to_string())
    } else {
        Ok(())
    }
}

fn new_empty_id() -> String {
    use sha2::{Digest, Sha256};
    use std::fs::File;
    use std::io::Read;
    use std::sync::atomic::{AtomicU64, Ordering};
    use std::time::{SystemTime, UNIX_EPOCH};
    static SEQUENCE: AtomicU64 = AtomicU64::new(0);
    let mut bytes = [0u8; 16];
    if File::open("/dev/urandom")
        .ok()
        .and_then(|mut file| file.read_exact(&mut bytes).ok())
        .is_none()
    {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|duration| duration.as_nanos())
            .unwrap_or(0);
        let sequence = SEQUENCE.fetch_add(1, Ordering::Relaxed);
        let mut hasher = Sha256::new();
        hasher.update(std::process::id().to_le_bytes());
        hasher.update(nanos.to_le_bytes());
        hasher.update(sequence.to_le_bytes());
        bytes.copy_from_slice(&hasher.finalize()[..16]);
    }
    let hex: String = bytes.iter().map(|byte| format!("{byte:02x}")).collect();
    format!("empty-{hex}")
}

/// `conversation_tree.Tree`: an ordered forest built from session metadata and the saved layout.
/// Only the first sighting seeds an edge; archived parents promote their children in place.
#[derive(Debug, Clone)]
pub struct Tree {
    pub nodes: BTreeMap<String, Value>,
    pub created_id: Option<String>,
    pub empty_nodes: serde_json::Map<String, Value>,
    pub projects: Vec<String>,
    pub children: BTreeMap<String, Vec<String>>,
    pub promoted: BTreeMap<String, String>,
    pub revision: u64,
    pub parents: BTreeMap<String, String>,
    pub dirty: bool,
}

/// One row yielded by `Tree::walk`: `(session info, effective parent, depth)`.
pub type TreeRow = (Value, String, usize);

impl Tree {
    /// Build the in-memory tree. `found` are session infos in scan order; disk pruning of missing
    /// parents (`_prune`) is left to the caller via `remove_missing` once it knows which folders exist.
    pub fn new(found: &[Value], projects: &[String], saved: &Value) -> Result<Self, String> {
        let mut nodes = BTreeMap::new();
        let mut node_order = Vec::new();
        for session in found {
            if !python_truthy(session.get("interactive")) {
                continue;
            }
            let Some(sid) = session.get("id").and_then(Value::as_str) else {
                return Err(TREE_READ_ERROR.to_string());
            };
            if !nodes.contains_key(sid) {
                node_order.push(sid.to_string());
            }
            nodes.insert(sid.to_string(), session.clone());
        }
        let mut empty_nodes = saved
            .get("empty_nodes")
            .and_then(Value::as_object)
            .cloned()
            .unwrap_or_default();
        for (sid, node) in empty_nodes.iter_mut() {
            let object = node.as_object().ok_or_else(|| TREE_READ_ERROR.to_string())?;
            let project = object
                .get("project")
                .and_then(Value::as_str)
                .ok_or_else(|| TREE_READ_ERROR.to_string())?;
            let title = object
                .get("title")
                .and_then(Value::as_str)
                .ok_or_else(|| TREE_READ_ERROR.to_string())?;
            if !nodes.contains_key(sid) {
                node_order.push(sid.clone());
            }
            nodes.insert(sid.clone(), json!({"id": sid, "project": project, "title": title}));
        }
        let saved_projects = string_list(saved.get("projects"));
        let children = children_map(saved.get("children"));
        let promoted = string_map(saved.get("promoted"));
        let revision = saved.get("revision").and_then(Value::as_u64).unwrap_or(0);
        let mut tree = Self {
            nodes,
            created_id: None,
            empty_nodes,
            projects: saved_projects,
            children,
            promoted,
            revision,
            parents: BTreeMap::new(),
            dirty: false,
        };
        if !tree.promoted.is_empty() {
            tree.children = tree.regroup(false);
        }
        tree.parents = parents_of(&tree.children);
        let promoted_ids: Vec<String> = tree.promoted.keys().cloned().collect();
        for sid in promoted_ids {
            if tree.parents.get(&sid) == tree.promoted.get(&sid) {
                tree.promoted.remove(&sid);
                tree.dirty = true;
            }
        }
        let mut project_order: Vec<String> = projects.to_vec();
        project_order.extend(node_order.iter().filter_map(|sid| {
            tree.nodes.get(sid).and_then(project_path).map(str::to_string)
        }));
        for path in project_order {
            if !path.is_empty() && !tree.projects.contains(&path) {
                tree.projects.push(path);
                tree.dirty = true;
            }
        }
        let empty_saved = saved.as_object().is_none_or(|object| object.is_empty());
        let mut new_ids: Vec<String> = node_order
            .iter()
            .filter(|sid| !tree.parents.contains_key(*sid))
            .cloned()
            .collect();
        let asked = |sid: &String| -> f64 {
            tree.nodes
                .get(sid)
                .and_then(|node| node.get("asked"))
                .and_then(Value::as_f64)
                .unwrap_or(0.0)
        };
        new_ids.sort_by(|left, right| {
            if empty_saved {
                let left_pinned = python_truthy(tree.nodes.get(left).and_then(|node| node.get("pinned")));
                let right_pinned = python_truthy(tree.nodes.get(right).and_then(|node| node.get("pinned")));
                right_pinned
                    .cmp(&left_pinned)
                    .then_with(|| asked(right).partial_cmp(&asked(left)).unwrap_or(std::cmp::Ordering::Equal))
            } else {
                let created = |sid: &String| -> String {
                    tree.nodes
                        .get(sid)
                        .and_then(|node| node.get("created"))
                        .and_then(Value::as_str)
                        .unwrap_or("")
                        .to_string()
                };
                created(left)
                    .cmp(&created(right))
                    .then_with(|| asked(left).partial_cmp(&asked(right)).unwrap_or(std::cmp::Ordering::Equal))
            }
        });
        for sid in new_ids {
            let Some(session) = tree.nodes.get(&sid).cloned() else { continue };
            let mut parent = session
                .get("tree_parent")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string();
            let parent_ok = !parent.is_empty()
                && tree.nodes.contains_key(&parent)
                && project_path(&tree.nodes[&parent]) == project_path(&session);
            if !parent_ok {
                parent.clear();
            }
            let mut ancestor = parent.clone();
            while !ancestor.is_empty() && ancestor != sid {
                ancestor = tree.parents.get(&ancestor).cloned().unwrap_or_default();
            }
            if !ancestor.is_empty() {
                parent.clear();
            }
            tree.children.entry(parent.clone()).or_default().push(sid.clone());
            tree.parents.insert(sid, parent);
            tree.dirty = true;
        }
        Ok(tree)
    }

    /// `_parents` / saved edge maintenance for callers that only have the serialized maps.
    pub fn parents(&self) -> &BTreeMap<String, String> {
        &self.parents
    }

    pub fn visible(&self, sid: &str, archived: bool) -> bool {
        self.nodes
            .get(sid)
            .is_some_and(|node| archived || !python_truthy(node.get("archived")))
    }

    fn regroup(&self, archived: bool) -> BTreeMap<String, Vec<String>> {
        let mut groups: BTreeMap<String, Vec<String>> = BTreeMap::new();
        for (parent, ids) in &self.children {
            let mut destinations: BTreeMap<String, String> = BTreeMap::new();
            for sid in ids {
                let mut dest = parent.clone();
                if let Some(original) = self.promoted.get(sid) {
                    dest = if self.visible(original, archived) {
                        original.clone()
                    } else {
                        destinations.get(original).cloned().unwrap_or_else(|| parent.clone())
                    };
                }
                destinations.insert(sid.clone(), dest.clone());
                groups.entry(dest).or_default().push(sid.clone());
            }
        }
        groups
    }

    fn lift(&mut self, sid: &str) {
        let Some(parent) = self.parents.get(sid).cloned() else { return };
        let lifted = self.children.remove(sid).unwrap_or_default();
        if let Some(siblings) = self.children.get_mut(&parent) {
            if let Some(index) = siblings.iter().position(|item| item == sid) {
                let insert_at = index + 1;
                siblings.splice(insert_at..insert_at, lifted.iter().cloned());
            }
        }
        for child in lifted {
            self.parents.insert(child.clone(), parent.clone());
            self.promoted.entry(child).or_insert_with(|| sid.to_string());
        }
    }

    /// `_remove`: lift each missing node's children to its parent, then keep promoted links that
    /// still point at surviving ancestors.
    pub fn remove_missing(&mut self, missing: &BTreeSet<String>) {
        if missing.is_empty() {
            return;
        }
        for sid in missing {
            self.lift(sid);
            if let Some(parent) = self.parents.remove(sid) {
                if let Some(siblings) = self.children.get_mut(&parent) {
                    if let Some(index) = siblings.iter().position(|item| item == sid) {
                        siblings.remove(index);
                    }
                }
            }
        }
        let mut kept = BTreeMap::new();
        for (child, original) in &self.promoted {
            let mut current = original.clone();
            while missing.contains(&current) {
                current = self.promoted.get(&current).cloned().unwrap_or_default();
            }
            if !current.is_empty() && !missing.contains(child) {
                kept.insert(child.clone(), current);
            }
        }
        self.promoted = kept;
        self.dirty = true;
    }

    /// `Tree._prune`: drop saved parents that no longer exist on disk. Folders under `sessions/`
    /// and `trash/` (including trash collision suffixes like `sid-2`) keep a session reachable;
    /// an unreadable directory aborts pruning without touching the tree.
    pub fn prune_home(&mut self, home: &Path) {
        let mut missing: BTreeSet<String> = self
            .parents
            .keys()
            .filter(|sid| !self.nodes.contains_key(*sid))
            .cloned()
            .collect();
        if missing.is_empty() {
            return;
        }
        let folders = [home.join("sessions"), home.join("trash")];
        for (index, folder) in folders.iter().enumerate() {
            let entries = match fs::read_dir(folder) {
                Ok(entries) => entries,
                Err(error) if error.kind() == ErrorKind::NotFound => continue,
                Err(_) => return,
            };
            for entry in entries {
                let Ok(entry) = entry else { return };
                let name = entry.file_name().to_string_lossy().into_owned();
                missing.remove(&name);
                if index == 1 {
                    if let Some((prefix, suffix)) = name.rsplit_once('-') {
                        if !suffix.is_empty() && suffix.chars().all(|ch| ch.is_numeric()) {
                            missing.remove(prefix);
                        }
                    }
                }
            }
        }
        if !missing.is_empty() {
            self.remove_missing(&missing);
        }
    }

    /// `Tree.walk`: visible rows in order with hidden parents promoting children in place.
    pub fn walk(&self, archived: bool, include_empty: bool) -> Result<Vec<TreeRow>, String> {
        let regrouped = if archived && !self.promoted.is_empty() {
            Some(self.regroup(true))
        } else {
            None
        };
        let children = regrouped.as_ref().unwrap_or(&self.children);
        let mut stack: Vec<(String, String, usize)> = children
            .get("")
            .map(|ids| ids.iter().rev().map(|sid| (sid.clone(), String::new(), 0)).collect())
            .unwrap_or_default();
        let mut seen = BTreeSet::new();
        let mut rows = Vec::new();
        while let Some((sid, mut parent, mut depth)) = stack.pop() {
            if !seen.insert(sid.clone()) {
                return Err(INVALID_TREE.to_string());
            }
            let session = self.nodes.get(&sid);
            let shown = session.is_some_and(|node| {
                (archived || !python_truthy(node.get("archived")))
                    && (include_empty || !self.empty_nodes.contains_key(&sid))
            });
            if shown {
                let session = session.cloned().unwrap_or(Value::Null);
                if !parent.is_empty() && project_path(&session) != project_path(&self.nodes[&parent]) {
                    parent.clear();
                    depth = 0;
                }
                rows.push((session, parent.clone(), depth));
                parent = sid.clone();
                depth += 1;
            }
            if let Some(items) = children.get(&sid) {
                for child in items.iter().rev() {
                    stack.push((child.clone(), parent.clone(), depth));
                }
            }
        }
        if self.nodes.keys().any(|sid| !seen.contains(sid)) {
            return Err(INVALID_TREE.to_string());
        }
        Ok(rows)
    }

    pub fn require_empty(&self, sid: Option<&str>, project: Option<&str>) -> Result<(), String> {
        let valid = sid.is_some_and(|sid| {
            self.empty_nodes
                .get(sid)
                .and_then(|node| node.get("project"))
                .and_then(Value::as_str)
                == project
        });
        if valid {
            Ok(())
        } else {
            Err(CHOOSE_EMPTY_NODE.to_string())
        }
    }

    /// `Tree.edit_empty`: create, rename or delete an empty project node.
    pub fn edit_empty(&mut self, change: &Value) -> Result<(), String> {
        let project = change.get("project").and_then(Value::as_str);
        let Some(project) = project.filter(|project| self.projects.iter().any(|item| item == project)) else {
            return Err(CHOOSE_PROJECT.to_string());
        };
        if change.get("action").and_then(Value::as_str) == Some("create") {
            let parent = match change.get("parent") {
                None => String::new(),
                Some(Value::String(text)) => text.clone(),
                Some(_) => return Err(CHOOSE_EMPTY_NODE.to_string()),
            };
            if !parent.is_empty() {
                self.require_empty(Some(&parent), Some(project))?;
                require_ordinary_parent(&parent, &self.parents, &self.empty_nodes)?;
            }
            let sid = new_empty_id();
            self.created_id = Some(sid.clone());
            self.empty_nodes
                .insert(sid.clone(), json!({"project": project, "title": ""}));
            self.nodes
                .insert(sid.clone(), json!({"id": sid, "project": project, "title": ""}));
            self.children.entry(parent.clone()).or_default().push(sid.clone());
            self.parents.insert(sid, parent);
        } else {
            let sid = change.get("id").and_then(Value::as_str);
            self.require_empty(sid, Some(project))?;
            let sid = sid.unwrap_or_default();
            match change.get("action").and_then(Value::as_str) {
                Some("delete") => {
                    let parent = self.parents.get(sid).cloned().unwrap_or_default();
                    let has_children = self.children.get(sid).is_some_and(|items| !items.is_empty());
                    if has_children && in_flow(&parent, &self.parents, &self.empty_nodes) {
                        return Err(DELETE_IN_FLOW.to_string());
                    }
                    let mut missing = BTreeSet::new();
                    missing.insert(sid.to_string());
                    self.remove_missing(&missing);
                    self.empty_nodes.remove(sid);
                    self.nodes.remove(sid);
                }
                Some("rename") => {
                    let title = change.get("title").and_then(Value::as_str).unwrap_or("");
                    if title.trim().is_empty() {
                        return Err(EMPTY_NAME_REQUIRED.to_string());
                    }
                    let normalized: String = title.split_whitespace().collect::<Vec<_>>().join(" ");
                    let normalized: String = normalized.chars().take(200).collect();
                    if let Some(node) = self.nodes.get_mut(sid).and_then(Value::as_object_mut) {
                        node.insert("title".to_string(), json!(normalized));
                    }
                    if let Some(node) = self.empty_nodes.get_mut(sid).and_then(Value::as_object_mut) {
                        node.insert("title".to_string(), json!(normalized));
                    }
                }
                _ => return Err(INVALID_NODE_ACTION.to_string()),
            }
        }
        self.dirty = true;
        Ok(())
    }

    pub fn move_project(
        &mut self,
        source: Option<&str>,
        target: Option<&str>,
        placement: Option<&str>,
    ) -> Result<(), String> {
        let (Some(source), Some(target), Some(placement)) = (source, target, placement) else {
            return Err(MOVE_PROJECT_ERROR.to_string());
        };
        if !matches!(placement, "before" | "after")
            || source == target
            || !self.projects.iter().any(|project| project == source)
            || !self.projects.iter().any(|project| project == target)
        {
            return Err(MOVE_PROJECT_ERROR.to_string());
        }
        if let Some(index) = self.projects.iter().position(|project| project == source) {
            self.projects.remove(index);
        }
        let Some(index) = self.projects.iter().position(|project| project == target) else {
            return Err(MOVE_PROJECT_ERROR.to_string());
        };
        let insert_at = index + usize::from(placement == "after");
        self.projects.insert(insert_at, source.to_string());
        self.dirty = true;
        Ok(())
    }

    /// `Tree.move`: move a visible conversation or empty node within one project.
    pub fn move_node(
        &mut self,
        sid: Option<&str>,
        target: Option<&str>,
        placement: Option<&str>,
        project: Option<&str>,
    ) -> Result<(), String> {
        let placement = placement.unwrap_or("");
        if !matches!(placement, "before" | "after" | "inside" | "root") {
            return Err(INVALID_DROP.to_string());
        }
        let target_text = if placement == "root" {
            String::new()
        } else {
            match target {
                Some(target) if !target.is_empty() => target.to_string(),
                _ => return Err(CHOOSE_DESTINATION.to_string()),
            }
        };
        let mut keys = Vec::new();
        if let Some(sid) = sid {
            keys.push(sid);
        } else {
            return Err(CHOOSE_VISIBLE.to_string());
        }
        if !target_text.is_empty() {
            keys.push(target_text.as_str());
        }
        for key in keys {
            let Some(node) = self.nodes.get(key) else {
                return Err(CHOOSE_VISIBLE.to_string());
            };
            if project_path(node) != project || python_truthy(node.get("archived")) {
                return Err(CHOOSE_VISIBLE.to_string());
            }
        }
        let sid = sid.unwrap_or_default();
        if in_flow(sid, &self.parents, &self.empty_nodes) {
            return Err(MOVE_FLOW_ITEM.to_string());
        }
        let mut check = target_text.clone();
        let mut seen = BTreeSet::new();
        while !check.is_empty() {
            if !seen.insert(check.clone()) {
                return Err(INVALID_TREE.to_string());
            }
            if check == sid {
                return Err(MOVE_SUBTREE_ERROR.to_string());
            }
            check = self.parents.get(&check).cloned().unwrap_or_default();
        }
        let relative = matches!(placement, "before" | "after");
        if relative {
            loop {
                let parent = self.parents.get(&target_text).cloned().unwrap_or_default();
                if parent.is_empty() || self.visible(&parent, false) {
                    break;
                }
                self.lift(&parent);
            }
        }
        let parent = if relative {
            self.parents.get(&target_text).cloned().unwrap_or_default()
        } else {
            target_text.clone()
        };
        require_ordinary_parent(&parent, &self.parents, &self.empty_nodes)?;
        self.promoted.remove(sid);
        if let Some(old_parent) = self.parents.get(sid).cloned() {
            if let Some(siblings) = self.children.get_mut(&old_parent) {
                if let Some(index) = siblings.iter().position(|item| item == sid) {
                    siblings.remove(index);
                }
            }
        }
        let siblings = self.children.entry(parent.clone()).or_default();
        let index = if relative {
            siblings
                .iter()
                .position(|item| item == &target_text)
                .map(|index| index + usize::from(placement == "after"))
                .unwrap_or(siblings.len())
        } else {
            siblings.len()
        };
        siblings.insert(index, sid.to_string());
        self.parents.insert(sid.to_string(), parent);
        self.dirty = true;
        Ok(())
    }

    /// Snapshot in the on-disk `conversation-tree.json` shape, bumping the revision when dirty.
    pub fn saved_layout(&mut self) -> Value {
        if self.dirty {
            self.revision += 1;
            self.dirty = false;
        }
        json!({
            "revision": self.revision,
            "projects": self.projects,
            "children": self.children,
            "promoted": self.promoted,
            "empty_nodes": self.empty_nodes,
        })
    }
}

/// `conversation_tree.parent_metadata`: `tree_parent` for a fork, rejecting ordinary children
/// whose saved parent chain lies inside a workflow flow unless `flow_task`.
pub fn parent_metadata(home: &Path, parent: Option<&str>, flow_task: bool) -> Result<Value, String> {
    let Some(parent) = parent.filter(|parent| !parent.is_empty()) else {
        return Ok(json!({}));
    };
    if !flow_task {
        let data = load_saved_layout(&tree_path(home))?.ok_or_else(|| TREE_READ_ERROR.to_string())?;
        if data.as_object().is_none_or(|object| object.is_empty()) {
            return Ok(json!({"tree_parent": parent}));
        }
        let empty = data.get("empty_nodes").and_then(Value::as_object);
        if empty.is_some_and(|nodes| !nodes.is_empty()) {
            let children = children_map(data.get("children"));
            let parents = parents_of(&children);
            let empty = empty.cloned().unwrap_or_default();
            require_ordinary_parent(parent, &parents, &empty)?;
        }
    }
    Ok(json!({"tree_parent": parent}))
}

pub const REFERENCE_ERROR: &str = "Invalid conversation references.";
pub const MEMBER_ERROR: &str = "Choose a conversation in this project.";

fn valid_member_id(sid: &str) -> bool {
    !sid.is_empty()
        && sid != "."
        && sid != ".."
        && Path::new(sid).file_name().and_then(|name| name.to_str()) == Some(sid)
}

/// `conversation_tree.member`: read a session through `session.info` and require an interactive
/// conversation with matching id and project.
pub fn member(home: &Path, sid: &str, project: Option<&str>) -> Result<Value, String> {
    if !valid_member_id(sid) {
        return Err(MEMBER_ERROR.to_string());
    }
    let info = crate::session_info::info(&crate::session_info::sessions_dir(home).join(sid))?;
    let matches = python_truthy(info.get("interactive"))
        && info.get("id").and_then(Value::as_str) == Some(sid)
        && project_path(&info) == project;
    if matches {
        Ok(info)
    } else {
        Err(MEMBER_ERROR.to_string())
    }
}

/// `conversation_tree.references`: resolve project members from the session store and build the
/// escaped conversation-reference wire block.
pub fn references(home: &Path, ids: &[String], project: Option<&str>) -> Result<String, String> {
    let mut refs = Vec::new();
    for sid in crate::attachments::unique_ids(ids) {
        let info = member(home, &sid, project)?;
        let title = info.get("title").and_then(Value::as_str).unwrap_or("").to_string();
        refs.push((sid, title));
    }
    Ok(crate::attachments::conversation_references(&refs))
}

/// `conversation_tree.insert_references`: insert validated reference blocks with the same
/// non-negative, nondecreasing Unicode scalar offsets.
pub fn insert_references(
    home: &Path,
    text: &str,
    ids: &[String],
    offsets: &[i64],
    project: Option<&str>,
) -> Result<String, String> {
    if ids.len() != offsets.len() {
        return Err(REFERENCE_ERROR.to_string());
    }
    let chars: Vec<char> = text.chars().collect();
    let mut out = String::new();
    let mut start = 0usize;
    for (sid, offset) in ids.iter().zip(offsets) {
        let Ok(offset) = usize::try_from(*offset) else {
            return Err(REFERENCE_ERROR.to_string());
        };
        if offset < start || offset > chars.len() {
            return Err(REFERENCE_ERROR.to_string());
        }
        out.extend(&chars[start..offset]);
        out.push_str(&references(home, std::slice::from_ref(sid), project)?);
        start = offset;
    }
    out.extend(&chars[start..]);
    Ok(out)
}

/// `conversation_tree.member` validation followed by `attachments.conversation_references`.
/// `lookup` supplies `session.info(sessions_dir / sid)`; invalid ids or project members fail.
pub fn references_with(
    ids: &[String],
    project: Option<&str>,
    lookup: &mut dyn FnMut(&str) -> Option<Value>,
) -> Result<String, String> {
    let mut refs = Vec::new();
    for sid in crate::attachments::unique_ids(ids) {
        if !valid_member_id(&sid) {
            return Err(MEMBER_ERROR.to_string());
        }
        let info = lookup(&sid).ok_or_else(|| MEMBER_ERROR.to_string())?;
        let member = python_truthy(info.get("interactive"))
            && info.get("id").and_then(Value::as_str) == Some(sid.as_str())
            && project_path(&info) == project;
        if !member {
            return Err(MEMBER_ERROR.to_string());
        }
        let title = info.get("title").and_then(Value::as_str).unwrap_or("").to_string();
        refs.push((sid, title));
    }
    Ok(crate::attachments::conversation_references(&refs))
}

/// `conversation_tree.insert_references`: place validated, server-named references between the
/// user's stretches of text using Unicode scalar offsets.
pub fn insert_references_with(
    text: &str,
    ids: &[String],
    offsets: &[i64],
    project: Option<&str>,
    lookup: &mut dyn FnMut(&str) -> Option<Value>,
) -> Result<String, String> {
    if ids.len() != offsets.len() {
        return Err(REFERENCE_ERROR.to_string());
    }
    let chars: Vec<char> = text.chars().collect();
    let mut out = String::new();
    let mut start = 0usize;
    for (sid, offset) in ids.iter().zip(offsets) {
        let Ok(offset) = usize::try_from(*offset) else {
            return Err(REFERENCE_ERROR.to_string());
        };
        if offset < start || offset > chars.len() {
            return Err(REFERENCE_ERROR.to_string());
        }
        out.extend(&chars[start..offset]);
        let reference = references_with(std::slice::from_ref(sid), project, lookup)?;
        out.push_str(&reference);
        start = offset;
    }
    out.extend(&chars[start..]);
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::task_values::task_file_text;
    use serde_json::json;
    use std::fs;

    fn layout() -> Value {
        json!({
            "revision": 4,
            "projects": ["/work/a", "/work/b"],
            "children": {
                "": ["empty-f1", "empty-f2", "s1"],
                "empty-f1": ["s2"],
                "empty-f2": ["s3"],
                "s1": []
            },
            "promoted": {},
            "empty_nodes": {
                "empty-f1": {
                    "project": "/work/a",
                    "title": "F1",
                    "flow": {
                        "worktree": "/work/a/wt",
                        "branch": "main",
                        "vcs": "git",
                        "order": ["s2"],
                        "held": false,
                        "aiWorktree": false,
                        "last_execution": {"id": "s2", "reply": "old"}
                    }
                },
                "empty-f2": {
                    "project": "/work/b",
                    "title": "F2",
                    "flow": {
                        "worktree": "/work/b/wt",
                        "branch": "dev",
                        "vcs": "hg",
                        "order": ["s3"]
                    }
                }
            }
        })
    }

    fn write_tree(home: &Path, data: &Value) {
        fs::create_dir_all(home).unwrap();
        fs::write(tree_path(home), task_file_text(data)).unwrap();
    }

    #[test]
    fn layout_validation_matches_saved_tree_rules() {
        let base = layout();
        assert!(valid_layout(&base));
        let mut bad = base.clone();
        bad["revision"] = json!(-1);
        assert!(!valid_layout(&bad));
        bad["revision"] = json!(true);
        assert!(!valid_layout(&bad));
        bad["revision"] = json!(1.5);
        assert!(!valid_layout(&bad));
        let mut duplicate = base.clone();
        duplicate["children"]["empty-f1"] = json!(["s1"]);
        assert!(!valid_layout(&duplicate));
        let mut promoted = base.clone();
        promoted["promoted"] = json!({"s2": "s3"});
        assert!(!valid_layout(&promoted));
        promoted["promoted"] = json!({"empty-f2": "s1"});
        assert!(!valid_layout(&promoted));
        promoted["promoted"] = json!({"s1": "empty-f2"});
        assert!(valid_layout(&promoted));
        let mut orphan_children = base.clone();
        orphan_children["children"]["ghost"] = json!([]);
        assert!(!valid_layout(&orphan_children));
        let mut empty = base.clone();
        empty["empty_nodes"]["empty-f1"]["project"] = json!("/work/missing");
        assert!(!valid_layout(&empty));
        empty["empty_nodes"]["empty-f1"]["project"] = json!("/work/a");
        empty["empty_nodes"]["bad"] = json!({"project": "/work/a", "title": "x"});
        assert!(!valid_layout(&empty));
        let mut floated = base.clone();
        floated["empty_nodes"]["empty-f2"]["title"] = json!(3);
        assert!(!valid_layout(&floated));
    }

    #[test]
    fn project_flows_and_task_flow_read_saved_bindings() {
        let dir = tempfile::tempdir().unwrap();
        let home = dir.path().join("home");
        write_tree(&home, &layout());
        let flows = project_flows(&home, "/work/a").unwrap();
        assert_eq!(flows.len(), 1);
        assert_eq!(flows["empty-f1"]["branch"], "main");
        assert!(flows["empty-f1"].get("id").is_none());
        assert!(project_flows(&home, "/work/missing").unwrap().is_empty());
        let flow = task_flow(&home, "s2").unwrap();
        assert_eq!(flow["id"], "empty-f1");
        assert_eq!(flow["worktree"], "/work/a/wt");
        assert_eq!(flow["order"], json!(["s2"]));
        assert_eq!(task_flow(&home, "s3").unwrap()["id"], "empty-f2");
        assert_eq!(task_flow(&home, "s1").unwrap_err(), TREE_FLOW_MISSING);
        assert_eq!(task_flow(&home, "unknown").unwrap_err(), TREE_FLOW_MISSING);
        let missing_home = dir.path().join("empty");
        assert!(project_flows(&missing_home, "/work/a").unwrap().is_empty());
        assert_eq!(task_flow(&missing_home, "s2").unwrap_err(), TREE_FLOW_MISSING);
        let broken = dir.path().join("broken");
        fs::create_dir_all(&broken).unwrap();
        fs::write(tree_path(&broken), "{bad").unwrap();
        assert_eq!(project_flows(&broken, "/work/a").unwrap_err(), TREE_READ_ERROR);
        assert_eq!(task_flow(&broken, "s2").unwrap_err(), TREE_FLOW_MISSING);
    }

    #[test]
    fn registered_archive_and_flow_for_restore_use_saved_tree() {
        let dir = tempfile::tempdir().unwrap();
        let home = dir.path().join("home");
        write_tree(&home, &layout());
        assert!(registered_archive(&home, true, Some("empty-f1"), "s2").unwrap());
        assert!(!registered_archive(&home, true, Some("empty-f1"), "s3").unwrap());
        assert!(!registered_archive(&home, false, Some("empty-f1"), "s2").unwrap());
        assert!(!registered_archive(&home, true, Some("s1"), "s2").unwrap());
        assert!(!registered_archive(&home, true, None, "s2").unwrap());
        let info = json!({"tree_parent": "empty-f1", "project": "/work/a"});
        let restored = flow_for_restore(&home, &info).unwrap().unwrap();
        assert_eq!(restored["branch"], "main");
        let fallback = json!({"tree_parent": "empty-f1", "cwd": "/work/a"});
        assert!(flow_for_restore(&home, &fallback).unwrap().is_some());
        let moved = json!({"tree_parent": "empty-f1", "project": "/work/b"});
        assert_eq!(flow_for_restore(&home, &moved).unwrap_err(), RESTORE_CHANGED_ERROR);
        let missing = json!({"tree_parent": "empty-gone", "project": "/work/a"});
        assert!(flow_for_restore(&home, &missing).unwrap().is_none());
        let no_parent = json!({"project": "/work/a"});
        assert_eq!(flow_for_restore(&home, &no_parent).unwrap_err(), RESTORE_READ_ERROR);
        let empty_home = dir.path().join("empty");
        let info = json!({"tree_parent": "empty-f1", "project": "/work/a"});
        assert_eq!(flow_for_restore(&empty_home, &info).unwrap_err(), RESTORE_READ_ERROR);
        assert!(!registered_archive(&empty_home, true, Some("empty-f1"), "s2").unwrap());
        let mut no_flow = layout();
        no_flow["empty_nodes"]["empty-f1"].as_object_mut().unwrap().remove("flow");
        let home2 = dir.path().join("home2");
        write_tree(&home2, &no_flow);
        let info = json!({"tree_parent": "empty-f1", "project": "/work/a"});
        assert_eq!(flow_for_restore(&home2, &info).unwrap_err(), RESTORE_CHANGED_ERROR);
    }

    #[test]
    fn update_flow_patches_flow_revision_and_starting_clear() {
        let dir = tempfile::tempdir().unwrap();
        let home = dir.path().join("home");
        write_tree(&home, &layout());
        let update = FlowUpdate {
            held: Some(true),
            order: Some(vec!["s2".into(), "s3".into()]),
            last_execution: Some(json!({"id": "s1", "reply": "new"})),
            starting: Some("s2".into()),
            ai_worktree: Some(true),
        };
        let (flow, children) = update_flow(&home, "/work/a", "empty-f1", &update).unwrap();
        assert_eq!(flow["held"], true);
        assert_eq!(flow["aiWorktree"], true);
        assert_eq!(flow["order"], json!(["s2", "s3"]));
        assert_eq!(flow["last_execution"], json!({"id": "s1", "reply": "new"}));
        assert_eq!(children, vec!["s2".to_string()]);
        assert!(home.join("config.lock").exists());
        let saved: Value =
            serde_json::from_str(&fs::read_to_string(tree_path(&home)).unwrap()).unwrap();
        assert_eq!(saved["revision"], 5);
        assert_eq!(saved["empty_nodes"]["empty-f1"]["flow"]["aiWorktree"], true);
        assert_eq!(saved["empty_nodes"]["empty-f2"]["flow"]["branch"], "dev");
        let keep = FlowUpdate { starting: Some("s2".into()), ..FlowUpdate::default() };
        let (flow, _) = update_flow(&home, "/work/a", "empty-f1", &keep).unwrap();
        assert_eq!(flow["last_execution"]["id"], "s1");
        let clear = FlowUpdate { starting: Some("s1".into()), ..FlowUpdate::default() };
        let (flow, _) = update_flow(&home, "/work/a", "empty-f1", &clear).unwrap();
        assert!(flow.get("last_execution").is_none());
        let saved: Value =
            serde_json::from_str(&fs::read_to_string(tree_path(&home)).unwrap()).unwrap();
        assert_eq!(saved["revision"], 7);
        assert!(saved["empty_nodes"]["empty-f1"]["flow"].get("last_execution").is_none());
        assert_eq!(
            update_flow(&home, "/work/b", "empty-f1", &FlowUpdate::default()).unwrap_err(),
            TREE_FLOW_MISSING
        );
        assert_eq!(
            update_flow(&home, "/work/a", "empty-gone", &FlowUpdate::default()).unwrap_err(),
            TREE_FLOW_MISSING
        );
        let empty_home = dir.path().join("empty");
        assert_eq!(
            update_flow(&empty_home, "/work/a", "empty-f1", &FlowUpdate::default()).unwrap_err(),
            TREE_FLOW_MISSING
        );
        let broken = dir.path().join("broken");
        fs::create_dir_all(&broken).unwrap();
        fs::write(tree_path(&broken), "{bad").unwrap();
        assert_eq!(
            update_flow(&broken, "/work/a", "empty-f1", &FlowUpdate::default()).unwrap_err(),
            TREE_READ_ERROR
        );
    }

    fn session(id: &str, project: &str, asked: f64, extra: Value) -> Value {
        let mut value = json!({
            "id": id,
            "interactive": true,
            "project": project,
            "title": id,
            "asked": asked,
        });
        if let Some(extra) = extra.as_object() {
            for (key, item) in extra {
                value[key] = item.clone();
            }
        }
        value
    }

    fn row_ids(tree: &Tree, archived: bool, include_empty: bool) -> Vec<(String, String, usize)> {
        tree.walk(archived, include_empty)
            .unwrap()
            .into_iter()
            .map(|(node, parent, depth)| (node["id"].as_str().unwrap().to_string(), parent, depth))
            .collect()
    }

    #[test]
    fn tree_constructs_orders_regroups_promotions_and_walks() {
        let found = vec![
            session("a", "/work/a", 3.0, json!({})),
            session("b", "/work/a", 2.0, json!({"tree_parent": "a"})),
            session("d", "/work/a", 1.0, json!({"pinned": true})),
        ];
        let tree = Tree::new(&found, &["/work/a".to_string()], &json!({})).unwrap();
        assert_eq!(row_ids(&tree, false, false), vec![
            ("d".to_string(), String::new(), 0),
            ("a".to_string(), String::new(), 0),
            ("b".to_string(), "a".to_string(), 1),
        ]);
        assert!(tree.dirty);

        let saved = layout();
        let found = vec![
            session("s1", "/work/a", 1.0, json!({"archived": true})),
            session("s2", "/work/a", 2.0, json!({})),
            session("s3", "/work/b", 3.0, json!({})),
        ];
        let tree = Tree::new(&found, &[], &saved).unwrap();
        assert_eq!(row_ids(&tree, false, false), vec![
            ("s2".to_string(), String::new(), 0),
            ("s3".to_string(), String::new(), 0),
        ]);
        let with_empty = row_ids(&tree, false, true);
        assert_eq!(with_empty[0], ("empty-f1".to_string(), String::new(), 0));
        assert_eq!(with_empty[1], ("s2".to_string(), "empty-f1".to_string(), 1));
        assert!(with_empty.contains(&("s3".to_string(), "empty-f2".to_string(), 1)));

        let mut found = found;
        found[0]["archived"] = json!(false);
        let regrouped = Tree::new(&found, &[], &saved).unwrap();
        assert_eq!(row_ids(&regrouped, false, false), vec![
            ("s2".to_string(), String::new(), 0),
            ("s3".to_string(), String::new(), 0),
            ("s1".to_string(), String::new(), 0),
        ]);
        assert!(!regrouped.dirty);
    }

    #[test]
    fn tree_edits_empty_nodes_and_moves_projects() {
        let found = vec![session("s1", "/work/a", 5.0, json!({}))];
        let saved = json!({
            "revision": 3,
            "projects": ["/work/a", "/work/b"],
            "children": {"": ["s1"]},
            "promoted": {},
            "empty_nodes": {}
        });
        let mut tree = Tree::new(&found, &[], &saved).unwrap();
        assert!(!tree.dirty);

        tree.edit_empty(&json!({"project": "/work/a", "action": "create"})).unwrap();
        let created = tree.created_id.clone().unwrap();
        assert!(created.starts_with("empty-"));
        assert_eq!(created.len(), "empty-".len() + 32);
        assert_eq!(tree.children[""], vec!["s1".to_string(), created.clone()]);
        assert_eq!(tree.nodes[&created]["title"], "");
        tree.edit_empty(&json!({"project": "/work/a", "id": created, "action": "rename",
            "title": "  new\n name "}))
            .unwrap();
        assert_eq!(tree.nodes[&created]["title"], "new name");
        assert_eq!(tree.empty_nodes[&created]["title"], "new name");

        tree.move_project(Some("/work/b"), Some("/work/a"), Some("before")).unwrap();
        assert_eq!(tree.projects, vec!["/work/b", "/work/a"]);
        assert_eq!(
            tree.move_project(Some("/work/a"), Some("/work/a"), Some("before")).unwrap_err(),
            MOVE_PROJECT_ERROR
        );
        assert_eq!(
            tree.move_project(Some("/work/a"), Some("/work/b"), Some("inside")).unwrap_err(),
            MOVE_PROJECT_ERROR
        );

        let error = tree
            .edit_empty(&json!({"project": "/work/missing", "action": "create"}))
            .unwrap_err();
        assert_eq!(error, CHOOSE_PROJECT);
        let error = tree
            .edit_empty(&json!({"project": "/work/a", "id": "s1", "action": "rename", "title": "x"}))
            .unwrap_err();
        assert_eq!(error, CHOOSE_EMPTY_NODE);
        tree.edit_empty(&json!({"project": "/work/a", "id": created, "action": "delete"})).unwrap();
        assert!(!tree.nodes.contains_key(&created));
        assert_eq!(tree.children[""], vec!["s1".to_string()]);
        let saved = tree.saved_layout();
        assert_eq!(saved["revision"], 4);
        assert!(!tree.dirty);
    }

    #[test]
    fn tree_moves_visible_ancestors_rejects_subtrees_and_flow_items() {
        let found = vec![
            session("a", "/work/a", 4.0, json!({"archived": true})),
            session("b", "/work/a", 3.0, json!({"tree_parent": "a"})),
            session("c", "/work/a", 2.0, json!({"tree_parent": "a"})),
            session("d", "/work/a", 1.0, json!({})),
        ];
        let saved = json!({
            "revision": 1,
            "projects": ["/work/a"],
            "children": {"": ["a", "d"], "a": ["b", "c"]},
            "promoted": {},
            "empty_nodes": {}
        });
        let mut tree = Tree::new(&found, &[], &saved).unwrap();
        assert_eq!(
            row_ids(&tree, false, false),
            vec![
                ("b".to_string(), String::new(), 0),
                ("c".to_string(), String::new(), 0),
                ("d".to_string(), String::new(), 0),
            ]
        );
        tree.move_node(Some("d"), Some("b"), Some("after"), Some("/work/a")).unwrap();
        assert_eq!(tree.promoted["b"], "a");
        assert_eq!(tree.promoted["c"], "a");
        assert_eq!(tree.children[""], vec!["a", "b", "d", "c"]);
        assert_eq!(
            row_ids(&tree, false, false),
            vec![
                ("b".to_string(), String::new(), 0),
                ("d".to_string(), String::new(), 0),
                ("c".to_string(), String::new(), 0),
            ]
        );

        let mut unarchived = found.clone();
        unarchived[0]["archived"] = json!(false);
        let regrouped = Tree::new(&unarchived, &[], &tree.saved_layout()).unwrap();
        assert_eq!(
            row_ids(&regrouped, false, false),
            vec![
                ("a".to_string(), String::new(), 0),
                ("b".to_string(), "a".to_string(), 1),
                ("c".to_string(), "a".to_string(), 1),
                ("d".to_string(), String::new(), 0),
            ]
        );

        let mut plain = Tree::new(&unarchived, &[], &saved).unwrap();
        assert_eq!(
            plain.move_node(Some("a"), Some("c"), Some("inside"), Some("/work/a")).unwrap_err(),
            MOVE_SUBTREE_ERROR
        );
        assert_eq!(
            plain.move_node(Some("d"), Some("c"), Some("inside"), Some("/work/other")).unwrap_err(),
            CHOOSE_VISIBLE
        );
        assert_eq!(
            plain.move_node(Some("d"), Some(""), Some("before"), Some("/work/a")).unwrap_err(),
            CHOOSE_DESTINATION
        );
        plain.move_node(Some("d"), Some("c"), Some("root"), Some("/work/a")).unwrap();
        assert_eq!(
            plain.move_node(Some("b"), Some("missing"), Some("after"), Some("/work/a")).unwrap_err(),
            CHOOSE_VISIBLE
        );

        let flow_tree = Tree::new(
            &[
                session("s2", "/work/a", 2.0, json!({})),
                session("z", "/work/a", 1.0, json!({})),
            ],
            &[],
            &layout(),
        )
        .unwrap();
        let mut flow_tree = flow_tree;
        assert_eq!(
            flow_tree.move_node(Some("s2"), None, Some("root"), Some("/work/a")).unwrap_err(),
            MOVE_FLOW_ITEM
        );
    }

    #[test]
    fn parent_metadata_rejects_children_in_flows_and_reads_saved_tree() {
        let dir = tempfile::tempdir().unwrap();
        let home = dir.path().join("home");
        write_tree(&home, &layout());
        assert_eq!(
            parent_metadata(&home, None, false).unwrap(),
            json!({})
        );
        assert_eq!(parent_metadata(&home, Some(""), false).unwrap(), json!({}));
        assert_eq!(
            parent_metadata(&home, Some("s1"), false).unwrap(),
            json!({"tree_parent": "s1"})
        );
        assert_eq!(
            parent_metadata(&home, Some("empty-f1"), true).unwrap(),
            json!({"tree_parent": "empty-f1"})
        );
        assert_eq!(
            parent_metadata(&home, Some("empty-f1"), false).unwrap_err(),
            FLOW_ORDINARY_PARENT
        );
        assert_eq!(
            parent_metadata(&home, Some("s2"), false).unwrap_err(),
            FLOW_ORDINARY_PARENT
        );
        let empty_home = dir.path().join("empty");
        assert_eq!(
            parent_metadata(&empty_home, Some("s1"), false).unwrap(),
            json!({"tree_parent": "s1"})
        );
        let broken = dir.path().join("broken");
        fs::create_dir_all(&broken).unwrap();
        fs::write(tree_path(&broken), "{bad").unwrap();
        assert_eq!(
            parent_metadata(&broken, Some("s1"), false).unwrap_err(),
            TREE_READ_ERROR
        );
        assert_eq!(parent_metadata(&broken, None, false).unwrap(), json!({}));
    }

    #[test]
    fn references_and_insert_references_use_project_members_and_unicode_offsets() {
        let members = |sid: &str| match sid {
            "a" => Some(json!({"id": "a", "interactive": true, "project": "/p", "title": "A <first>"})),
            "b" => Some(json!({"id": "b", "interactive": true, "project": "/p", "title": "B"})),
            "other" => Some(json!({"id": "other", "interactive": true, "project": "/q", "title": "O"})),
            _ => None,
        };
        let mut lookup = members;
        let refs = references_with(&["a".to_string(), "b".to_string(), "a".to_string()], Some("/p"), &mut lookup)
            .unwrap();
        assert_eq!(refs.matches("conversation_references").count(), 2);
        assert_eq!(refs.matches("\"id\": \"a\"").count(), 1);
        assert!(refs.contains("\"title\": \"A \\u003cfirst\\u003e\""));
        assert_eq!(crate::attachments::reference_titles(&refs), "A <first> · B");
        assert_eq!(references_with(&["other".to_string()], Some("/p"), &mut lookup).unwrap_err(), MEMBER_ERROR);
        assert_eq!(references_with(&["missing".to_string()], Some("/p"), &mut lookup).unwrap_err(), MEMBER_ERROR);
        assert_eq!(references_with(&["../x".to_string()], Some("/p"), &mut lookup).unwrap_err(), MEMBER_ERROR);

        let text = "🔍比较和。";
        let ids = vec!["a".to_string(), "b".to_string()];
        let inserted = insert_references_with(text, &ids, &[3, 4], Some("/p"), &mut lookup).unwrap();
        let first = references_with(&ids[..1], Some("/p"), &mut lookup).unwrap();
        let second = references_with(&ids[1..], Some("/p"), &mut lookup).unwrap();
        assert_eq!(inserted, format!("🔍比较{first}和{second}。"));
        assert_eq!(crate::attachments::reference_titles(&inserted), "🔍比较A <first>和B。");
        for bad in [vec![-1, 2], vec![3, 2], vec![1, 6], vec![7, 8]] {
            assert_eq!(
                insert_references_with(text, &ids, &bad, Some("/p"), &mut lookup).unwrap_err(),
                REFERENCE_ERROR
            );
        }
        assert_eq!(
            insert_references_with(text, &ids, &[1], Some("/p"), &mut lookup).unwrap_err(),
            REFERENCE_ERROR
        );
        assert_eq!(
            insert_references_with(text, &["other".to_string()], &[0], Some("/p"), &mut lookup).unwrap_err(),
            MEMBER_ERROR
        );
    }
    #[test]
    fn layout_file_persists_missing_tree_and_checks_python_revision_equality() {
        let dir = tempfile::tempdir().unwrap();
        let home = dir.path().join("home");
        let found = vec![
            session("s1", "/work/a", 1.0, json!({})),
            session("s2", "/work/a", 2.0, json!({})),
        ];
        for sid in ["s1", "s2"] {
            fs::create_dir_all(home.join("sessions").join(sid)).unwrap();
        }
        let projects = vec!["/work/a".to_string()];
        let tree = layout_file(&home, &found, &projects, None, false).unwrap();
        assert_eq!(tree.revision, 1);
        assert_eq!(tree.children[""], vec!["s2".to_string(), "s1".to_string()]);
        let saved: Value = serde_json::from_str(&fs::read_to_string(tree_path(&home)).unwrap()).unwrap();
        assert_eq!(saved["revision"], 1);
        assert_eq!(saved["projects"], json!(["/work/a"]));
        assert_eq!(saved["children"][""], json!(["s2", "s1"]));
        let again = layout_file(&home, &found, &projects, None, false).unwrap();
        assert_eq!(again.revision, 1);
        assert!(!again.dirty);

        let wrong = json!({"revision": 0, "id": "s1", "target": "s2", "placement": "after", "project": "/work/a"});
        let error = layout_file(&home, &found, &projects, Some(LayoutChange::Move(&wrong)), false).unwrap_err();
        assert_eq!(error, LayoutError::tree(TREE_CHANGED_ERROR));
        let float_rev = json!({"revision": 1.0, "id": "s2", "target": "s1", "placement": "after",
                               "project": "/work/a"});
        let moved = layout_file(&home, &found, &projects, Some(LayoutChange::Move(&float_rev)), false).unwrap();
        assert_eq!(moved.children[""], vec!["s1".to_string(), "s2".to_string()]);
        assert_eq!(moved.revision, 2);

        let bool_home = dir.path().join("bool");
        let one = vec![session("s1", "/work/a", 1.0, json!({}))];
        let node = json!({"revision": false, "project": "/work/a", "action": "create"});
        let created = layout_file(&bool_home, &one, &projects, Some(LayoutChange::Node(&node)), false).unwrap();
        assert_eq!(created.revision, 1);
        assert!(created.created_id.as_deref().is_some_and(|id| id.starts_with("empty-")));
        let saved: Value =
            serde_json::from_str(&fs::read_to_string(tree_path(&bool_home)).unwrap()).unwrap();
        assert_eq!(saved["revision"], 1);
        assert!(saved["empty_nodes"].as_object().unwrap().contains_key(created.created_id.as_ref().unwrap()));
    }

    #[test]
    fn layout_corrupt_backup_flow_layout_and_unreadable_fallback() {
        let dir = tempfile::tempdir().unwrap();
        let home = dir.path().join("flow");
        fs::create_dir_all(home.join("sessions").join("s1")).unwrap();
        fs::write(home.join("sessions").join("s1").join("waterfall.json"), "{}").unwrap();
        fs::write(tree_path(&home), "{bad").unwrap();
        let error = layout_file(&home, &[], &[], None, true).unwrap_err();
        assert_eq!(error.message, FLOW_LAYOUT_ERROR);
        assert_eq!(error.status, 409);
        assert_eq!(error.code.as_deref(), Some("flow_layout"));
        assert!(!tree_path(&home).exists());
        let backups: Vec<_> = fs::read_dir(&home)
            .unwrap()
            .flatten()
            .filter(|entry| entry.file_name().to_string_lossy().starts_with("conversation-tree.json.corrupt-"))
            .collect();
        assert_eq!(backups.len(), 1);
        let again = layout_file(&home, &[], &[], None, true).unwrap_err();
        assert_eq!(again.code.as_deref(), Some("flow_layout"));

        let home = dir.path().join("recover");
        fs::create_dir_all(&home).unwrap();
        fs::write(tree_path(&home), "{bad").unwrap();
        let found = vec![session("s1", "/work/a", 1.0, json!({}))];
        let change = json!({"revision": 1, "id": "s1", "placement": "root"});
        let error =
            layout_file(&home, &found, &[], Some(LayoutChange::Move(&change)), false).unwrap_err();
        assert_eq!(error, LayoutError::tree(TREE_CHANGED_ERROR));
        let saved: Value = serde_json::from_str(&fs::read_to_string(tree_path(&home)).unwrap()).unwrap();
        assert!(saved["revision"].as_u64().unwrap() > 0);
        assert_eq!(saved["children"][""], json!(["s1"]));
        assert!(fs::read_dir(&home)
            .unwrap()
            .flatten()
            .any(|entry| entry.file_name().to_string_lossy().starts_with("conversation-tree.json.corrupt-")));

        let readonly_home = dir.path().join("readonly");
        fs::create_dir_all(&readonly_home).unwrap();
        fs::write(tree_path(&readonly_home), "{bad").unwrap();
        let tree = layout_file(&readonly_home, &found, &[], None, false).unwrap();
        assert!(tree.revision > 0);
        assert!(tree_path(&readonly_home).is_file());

        let unreadable = dir.path().join("unreadable");
        fs::create_dir_all(tree_path(&unreadable)).unwrap();
        let error = layout_file(&unreadable, &found, &[], None, true).unwrap_err();
        assert_eq!(error.code.as_deref(), Some("flow_layout"));
        let error = layout_file(&unreadable, &found, &[], Some(LayoutChange::Move(&change)), false).unwrap_err();
        assert_eq!(error, LayoutError::tree(TREE_READ_ERROR));
        let fallback = layout_file(&unreadable, &found, &[], None, false).unwrap();
        assert_eq!(fallback.nodes["s1"]["id"], "s1");
        assert!(tree_path(&unreadable).is_dir());
    }

    #[test]
    fn layout_edit_persists_callback_changes_and_aborts_on_error() {
        let dir = tempfile::tempdir().unwrap();
        let home = dir.path().join("home");
        write_tree(&home, &layout());
        let found = vec![
            session("s1", "/work/a", 1.0, json!({})),
            session("s2", "/work/a", 2.0, json!({})),
            session("s3", "/work/b", 3.0, json!({})),
        ];
        for sid in ["s1", "s2", "s3"] {
            fs::create_dir_all(home.join("sessions").join(sid)).unwrap();
        }
        let projects = vec!["/work/a".to_string(), "/work/b".to_string()];
        let mut rename = |tree: &mut Tree| tree.edit_empty(&json!({
            "project": "/work/a", "action": "rename", "id": "empty-f1", "title": "  New   name "
        }));
        let tree = layout_edit(&home, &found, &projects, &mut rename, true).unwrap();
        assert_eq!(tree.revision, 5);
        assert_eq!(tree.empty_nodes["empty-f1"]["title"], "New name");
        let saved: Value = serde_json::from_str(&fs::read_to_string(tree_path(&home)).unwrap()).unwrap();
        assert_eq!(saved["revision"], 5);
        assert_eq!(saved["empty_nodes"]["empty-f1"]["title"], "New name");
        assert_eq!(saved["empty_nodes"]["empty-f1"]["flow"]["branch"], "main");

        let mut abort = |_tree: &mut Tree| Err::<(), String>("stop".to_string());
        let error = layout_edit(&home, &found, &projects, &mut abort, true).unwrap_err();
        assert_eq!(error.message, "stop");
        assert_eq!(error.status, 409);
        let saved: Value = serde_json::from_str(&fs::read_to_string(tree_path(&home)).unwrap()).unwrap();
        assert_eq!(saved["revision"], 5);
        assert_eq!(saved["empty_nodes"]["empty-f1"]["title"], "New name");
    }

    #[test]
    fn layout_prunes_missing_saved_parents_but_keeps_trash_collisions() {
        let dir = tempfile::tempdir().unwrap();
        let found = vec![
            session("s1", "/work/a", 1.0, json!({})),
            session("s3", "/work/b", 3.0, json!({})),
        ];
        let projects = vec!["/work/a".to_string(), "/work/b".to_string()];
        let kept_home = dir.path().join("kept");
        write_tree(&kept_home, &layout());
        for sid in ["s1", "s3"] {
            fs::create_dir_all(kept_home.join("sessions").join(sid)).unwrap();
        }
        fs::create_dir_all(kept_home.join("trash").join("s2-17")).unwrap();
        let kept = layout_file(&kept_home, &found, &projects, None, true).unwrap();
        assert_eq!(kept.children["empty-f1"], vec!["s2".to_string()]);
        assert_eq!(kept.revision, 4);

        let pruned_home = dir.path().join("pruned");
        write_tree(&pruned_home, &layout());
        for sid in ["s1", "s3"] {
            fs::create_dir_all(pruned_home.join("sessions").join(sid)).unwrap();
        }
        let pruned = layout_file(&pruned_home, &found, &projects, None, true).unwrap();
        assert!(!pruned.children.get("empty-f1").is_some_and(|ids| ids.contains(&"s2".to_string())));
        assert_eq!(pruned.revision, 5);
        let saved: Value =
            serde_json::from_str(&fs::read_to_string(tree_path(&pruned_home)).unwrap()).unwrap();
        assert_eq!(saved["children"]["empty-f1"], json!([]));
    }

    #[test]
    fn status_uses_active_lock_outcome_and_meta_fallback() {
        let dir = tempfile::tempdir().unwrap();
        let home = dir.path().join("home");
        let path = home.join("sessions").join("s1");
        fs::create_dir_all(path.join(".state")).unwrap();
        let info = json!({"path": path.to_string_lossy(), "meta": {"status": "error"}});
        assert_eq!(status(&home, &info), "failed");
        fs::write(path.join(".state").join("workbench.json"), r#"{"outcome": "done"}"#).unwrap();
        assert_eq!(status(&home, &info), "idle");
        fs::write(path.join(".state").join("workbench.json"), "{bad").unwrap();
        assert_eq!(status(&home, &info), "failed");
        let replied = json!({"path": path.to_string_lossy(), "meta": {"status": "replied"}});
        assert_eq!(status(&home, &replied), "idle");
        let missing_meta = json!({"path": path.to_string_lossy(), "meta": {}});
        assert_eq!(status(&home, &missing_meta), "idle");
        let null_meta = json!({"path": path.to_string_lossy(), "meta": {"status": null}});
        assert_eq!(status(&home, &null_meta), "failed");
        fs::write(path.join(".state").join("workbench.json"), r#"{"outcome": ""}"#).unwrap();
        assert_eq!(status(&home, &replied), "idle");

        let lock_path = path.join(".state").join("session.lock");
        let lock = fs::OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .open(&lock_path)
            .unwrap();
        lock.lock().unwrap();
        fs::write(path.join(".state").join("workbench.json"), r#"{"outcome": "done"}"#).unwrap();
        assert_eq!(status(&home, &replied), "running");
        lock.unlock().unwrap();
        assert_eq!(status(&home, &replied), "idle");
        assert_eq!(session_lock_path(&home, &path), lock_path);
    }

    #[test]
    fn member_references_and_insert_references_read_session_infos() {
        let dir = tempfile::tempdir().unwrap();
        let home = dir.path();
        let base = crate::session_info::sessions_dir(home);
        for (sid, project, title) in [("a", "/p", "A <first>"), ("b", "/p", "B"), ("other", "/q", "O")] {
            let path = base.join(sid);
            fs::create_dir_all(&path).unwrap();
            fs::write(
                path.join("session.json"),
                json!({"id": sid, "interactive": true, "project": project, "title": title}).to_string(),
            )
            .unwrap();
        }
        let info = member(home, "a", Some("/p")).unwrap();
        assert_eq!(info["title"], "A <first>");
        assert_eq!(member(home, "other", Some("/p")).unwrap_err(), MEMBER_ERROR);
        assert_eq!(member(home, "../a", Some("/p")).unwrap_err(), MEMBER_ERROR);
        assert_eq!(member(home, "", Some("/p")).unwrap_err(), MEMBER_ERROR);
        assert_eq!(member(home, "missing", Some("/p")).unwrap_err(), MEMBER_ERROR);
        let refs = references(home, &["a".to_string(), "b".to_string(), "a".to_string()], Some("/p")).unwrap();
        assert_eq!(refs.matches("\"id\": \"a\"").count(), 1);
        assert!(refs.contains("\"title\": \"A \\u003cfirst\\u003e\""));
        let text = "🔍比较和。";
        let ids = vec!["a".to_string(), "b".to_string()];
        let inserted = insert_references(home, text, &ids, &[3, 4], Some("/p")).unwrap();
        assert_eq!(crate::attachments::reference_titles(&inserted), "🔍比较A <first>和B。");
        assert_eq!(
            insert_references(home, text, &ids, &[1], Some("/p")).unwrap_err(),
            REFERENCE_ERROR
        );
        assert_eq!(
            insert_references(home, "x", &["other".to_string()], &[0], Some("/p")).unwrap_err(),
            MEMBER_ERROR
        );
        assert_eq!(
            insert_references(home, "x", &["a".to_string()], &[-1], Some("/p")).unwrap_err(),
            REFERENCE_ERROR
        );
    }

}
