//! Saved conversation-tree flow bindings from `conversation_tree.py`: layout validation,
//! `project_flows` / `task_flow` / `registered_archive` / `flow_for_restore` reads and the locked
//! `update_flow` read-modify-write. Sidebar rendering lives in `tree.rs` and `workflow.rs`.

use crate::task_store::atomic_write_json;
use serde_json::{Value, json};
use std::collections::BTreeSet;
use std::fs::{self, File, OpenOptions};
use std::io::ErrorKind;
use std::path::{Path, PathBuf};

pub const TREE_FILE: &str = "conversation-tree.json";
pub const TREE_READ_ERROR: &str = "Cannot read the saved conversation tree.";
pub const TREE_FLOW_MISSING: &str =
    "Cannot find the parent flow. 找不到所属流，请刷新工作流。";
pub const RESTORE_READ_ERROR: &str =
    "Cannot read the parent flow. 无法读取原流信息，未恢复对话。";
pub const RESTORE_CHANGED_ERROR: &str = "The parent flow changed. 原流归属已变化，未恢复对话。";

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
}
