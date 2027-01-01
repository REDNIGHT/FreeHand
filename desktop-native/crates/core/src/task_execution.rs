//! Pure task execution marker and `update_execution_cli` guard model from `task_panel.py`.
//! Lock acquisition, symlink-safe path checks and atomic state-file IO stay with the caller.

use serde_json::{Value, json};
use std::path::{Path, PathBuf};

pub const TASK_NOT_EXECUTING: &str = "当前对话没有在执行该任务，未更新任务文件";

pub fn panel_state_path(folder: &Path) -> PathBuf {
    folder.join(".state").join("task-panel.json")
}

pub fn turn_state_path(c_dir: &Path) -> PathBuf {
    c_dir.join(".state").join("task-panel-turn.json")
}

/// `turn_state_file(c_dir).with_suffix('.lock')`: replaces `.json` with `.lock`.
pub fn turn_lock_path(c_dir: &Path) -> PathBuf {
    turn_state_path(c_dir).with_extension("lock")
}

/// `read_turn_state(c.dir) or {}`: non-object JSON and empty objects normalise to an empty object.
pub fn normalize_turn_state(value: Option<Value>) -> Value {
    match value {
        Some(Value::Object(object)) if !object.is_empty() => Value::Object(object),
        _ => json!({}),
    }
}

/// `executing(c_dir)`: only a workbench-locked conversation holding the turn lock exclusively
/// counts as running this task; a free lock means a stale marker survived a crashed turn.
pub fn execution_lock_held(workbench_locked: bool, lock_available: bool) -> bool {
    workbench_locked && !lock_available
}

/// `update_execution_cli` guard: `state.root`, `state.id` and the live execution lock must all
/// match the CLI target.
pub fn execution_state_guard(
    state: &Value,
    root: &str,
    key: &str,
    executing: bool,
) -> Result<(), &'static str> {
    let root_matches = state.get("root").and_then(Value::as_str) == Some(root);
    let id_matches = state.get("id").and_then(Value::as_str) == Some(key);
    if root_matches && id_matches && executing {
        Ok(())
    } else {
        Err(TASK_NOT_EXECUTING)
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct ExecutionTaskScope {
    /// `state.get('version')` when it is a string; missing/non-string fails version comparison.
    pub version: Option<String>,
    /// `state.get('filename')` verbatim; missing/null selects the single active match by short id.
    pub filename: Value,
}

/// Guard plus the identity fields `update_execution_cli` forwards to `update_task`.
pub fn execution_task_scope(
    state: &Value,
    root: &str,
    key: &str,
    executing: bool,
) -> Result<ExecutionTaskScope, &'static str> {
    execution_state_guard(state, root, key, executing)?;
    Ok(ExecutionTaskScope {
        version: state
            .get("version")
            .and_then(Value::as_str)
            .map(str::to_string),
        filename: state.get("filename").cloned().unwrap_or(Value::Null),
    })
}

/// State written after a successful execution update: `{**state, 'version': digest(item)}`.
pub fn execution_updated_state(state: &Value, version: &str) -> Value {
    let mut object = state.as_object().cloned().unwrap_or_default();
    object.insert("version".into(), Value::String(version.to_string()));
    Value::Object(object)
}

/// Execution marker written when a task starts: `{root, id, version, filename}`.
pub fn execution_state_payload(root: &str, id: &str, version: &str, filename: &str) -> Value {
    json!({
        "root": root,
        "id": id,
        "version": version,
        "filename": filename,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn state_and_lock_paths_use_state_directory() {
        let root = Path::new("/sessions/abc");
        assert_eq!(
            panel_state_path(root),
            PathBuf::from("/sessions/abc/.state/task-panel.json")
        );
        assert_eq!(
            turn_state_path(root),
            PathBuf::from("/sessions/abc/.state/task-panel-turn.json")
        );
        assert_eq!(
            turn_lock_path(root),
            PathBuf::from("/sessions/abc/.state/task-panel-turn.lock")
        );
    }

    #[test]
    fn normalizes_turn_state_and_checks_execution_lock() {
        assert_eq!(normalize_turn_state(None), json!({}));
        assert_eq!(normalize_turn_state(Some(json!(null))), json!({}));
        assert_eq!(normalize_turn_state(Some(json!([]))), json!({}));
        assert_eq!(normalize_turn_state(Some(json!({}))), json!({}));
        let state = json!({"id": "T-abcdef012345"});
        assert_eq!(normalize_turn_state(Some(state.clone())), state);
        assert!(!execution_lock_held(false, true));
        assert!(execution_lock_held(true, false));
        assert!(!execution_lock_held(true, true));
        assert!(!execution_lock_held(false, false));
    }

    #[test]
    fn execution_cli_guard_and_state_update_follow_task_panel() {
        let state = execution_state_payload(
            "/work/.tasks",
            "T-abcdef012345",
            "v1",
            "Ship-abcdef01.json",
        );
        assert_eq!(state["root"], "/work/.tasks");
        assert_eq!(state["id"], "T-abcdef012345");
        assert_eq!(state["version"], "v1");
        assert_eq!(state["filename"], "Ship-abcdef01.json");
        assert_eq!(
            execution_state_guard(&state, "/work/.tasks", "T-abcdef012345", true),
            Ok(())
        );
        assert_eq!(
            execution_state_guard(&state, "/work/.tasks", "T-abcdef012345", false),
            Err(TASK_NOT_EXECUTING)
        );
        assert_eq!(
            execution_state_guard(&state, "/other/.tasks", "T-abcdef012345", true),
            Err(TASK_NOT_EXECUTING)
        );
        assert_eq!(
            execution_state_guard(&state, "/work/.tasks", "T-abcdef012346", true),
            Err(TASK_NOT_EXECUTING)
        );
        assert_eq!(
            execution_state_guard(&json!({}), "/work/.tasks", "T-abcdef012345", true),
            Err(TASK_NOT_EXECUTING)
        );
        let scope =
            execution_task_scope(&state, "/work/.tasks", "T-abcdef012345", true).unwrap();
        assert_eq!(scope.version.as_deref(), Some("v1"));
        assert_eq!(scope.filename, json!("Ship-abcdef01.json"));
        let missing = execution_task_scope(&json!({"root": "/r", "id": "T-1"}), "/r", "T-1", true).unwrap();
        assert_eq!(missing.version, None);
        assert_eq!(missing.filename, Value::Null);
        let odd = execution_task_scope(
            &json!({"root": "/r", "id": "T-1", "version": 4, "filename": 7}),
            "/r",
            "T-1",
            true,
        )
        .unwrap();
        assert_eq!(odd.version, None);
        assert_eq!(odd.filename, json!(7));
        assert_eq!(
            execution_updated_state(&state, "v2"),
            json!({
                "root": "/work/.tasks",
                "id": "T-abcdef012345",
                "version": "v2",
                "filename": "Ship-abcdef01.json",
            })
        );
        assert_eq!(execution_updated_state(&json!("x"), "v2"), json!({"version": "v2"}));
    }
}
