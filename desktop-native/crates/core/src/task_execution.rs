//! Task execution marker and `update_execution_cli` guard model from `task_panel.py`, plus the
//! on-disk turn state file, advisory OS locks and the panel-wide publication lock.

use crate::task_folders::resolve_folder_path;
use crate::task_store::{atomic_write_json, checked_state_path, is_link, update_task_file};
use crate::task_values::digest;
use serde_json::{Value, json};
use std::fs::{self, File, OpenOptions, TryLockError};
use std::io::ErrorKind;
use std::path::{Path, PathBuf};

pub const TASK_NOT_EXECUTING: &str = "当前对话没有在执行该任务，未更新任务文件";
pub const TURN_BUSY: &str = "请等待当前对话空闲";
const TURN_STATE_NAME: &str = "task-panel-turn.json";
const TURN_LOCK_NAME: &str = "task-panel-turn.lock";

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

/// `task_panel.state_file`: `safepath.check_within(folder, folder/'.state'/'task-panel.json')`.
pub fn checked_panel_state_path(folder: &Path) -> Result<PathBuf, String> {
    checked_state_path(folder, "task-panel.json")
}

/// `task_panel.turn_state_file`: `safepath.check_within(c_dir, c_dir/'.state'/'task-panel-turn.json')`.
pub fn checked_turn_state_path(c_dir: &Path) -> Result<PathBuf, String> {
    checked_state_path(c_dir, TURN_STATE_NAME)
}

fn read_json_state(path: &Path) -> Result<Option<Value>, String> {
    let filename = path.file_name().and_then(|name| name.to_str()).unwrap_or(TURN_STATE_NAME);
    if is_link(path) {
        return Err(format!("不支持符号链接：{filename}"));
    }
    match fs::symlink_metadata(path) {
        Err(error) if error.kind() == ErrorKind::NotFound => return Ok(None),
        Err(error) => return Err(error.to_string()),
        Ok(meta) if !meta.is_file() => {
            return Err(format!("不是普通文件：{filename}"));
        }
        Ok(_) => {}
    }
    let raw = fs::read_to_string(path).map_err(|error| error.to_string())?;
    let value: Value =
        serde_json::from_str(&raw).map_err(|error| format!("{filename} 格式错误：{error}"))?;
    Ok(Some(value))
}

/// `task_panel.read_turn_state`: missing files and non-object JSON yield `None`; a JSON object is
/// returned as-is, while malformed JSON and links/non-files report their read errors.
pub fn read_turn_state(c_dir: &Path) -> Result<Option<Value>, String> {
    let path = checked_turn_state_path(c_dir)?;
    match read_json_state(&path)? {
        Some(value @ Value::Object(_)) => Ok(Some(value)),
        _ => Ok(None),
    }
}

/// `task_panel.write_turn_state`: replace the turn marker atomically.
pub fn write_turn_state(c_dir: &Path, state: &Value) -> Result<(), String> {
    let path = checked_turn_state_path(c_dir)?;
    atomic_write_json(&path, state)
}

/// `task_panel.turn_lock`: open the persistent lock file (`a+`), refusing a link in its place.
/// The lock file is never replaced because the state JSON beside it changes on every update.
pub fn open_turn_lock(c_dir: &Path) -> Result<File, String> {
    let state_path = checked_turn_state_path(c_dir)?;
    let lock_path = state_path.with_extension("lock");
    let name = lock_path.file_name().and_then(|name| name.to_str()).unwrap_or(TURN_LOCK_NAME);
    if is_link(&lock_path) {
        return Err(format!("不支持符号链接：{name}"));
    }
    if let Ok(meta) = fs::symlink_metadata(&lock_path)
        && meta.is_dir()
    {
        return Err(format!("不是普通文件：{name}"));
    }
    OpenOptions::new()
        .read(true)
        .append(true)
        .create(true)
        .open(&lock_path)
        .map_err(|error| error.to_string())
}

/// RAII `task_panel.execution(c_dir, state)`: holds the exclusive non-blocking turn lock and
/// removes the turn state file when the scope exits (including unwinding).
pub struct ExecutionGuard {
    lock: File,
    state_path: PathBuf,
}

impl ExecutionGuard {
    pub fn state_path(&self) -> &Path {
        &self.state_path
    }
}

impl Drop for ExecutionGuard {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.state_path);
        let _ = self.lock.unlock();
    }
}

/// Enter `task_panel.execution`: fail with `请等待当前对话空闲` when another handle owns the
/// turn lock, then publish the marker before the caller starts the turn.
pub fn begin_execution(c_dir: &Path, state: &Value) -> Result<ExecutionGuard, String> {
    let state_path = checked_turn_state_path(c_dir)?;
    let lock = open_turn_lock(c_dir)?;
    match lock.try_lock() {
        Ok(()) => {}
        Err(TryLockError::WouldBlock) => return Err(TURN_BUSY.to_string()),
        Err(TryLockError::Error(error)) => return Err(error.to_string()),
    }
    if let Err(error) = atomic_write_json(&state_path, state) {
        let _ = lock.unlock();
        return Err(error);
    }
    Ok(ExecutionGuard { lock, state_path })
}

/// `task_panel.executing`: only a workbench-locked conversation whose turn lock is still held
/// exclusively counts as executing; a stale marker from a crashed turn is ignored.
pub fn executing(c_dir: &Path, workbench_locked: bool) -> Result<bool, String> {
    if !workbench_locked {
        return Ok(false);
    }
    let lock = open_turn_lock(c_dir)?;
    match lock.try_lock_shared() {
        Ok(()) => {
            let _ = lock.unlock();
            Ok(false)
        }
        Err(TryLockError::WouldBlock) => Ok(true),
        Err(TryLockError::Error(error)) => Err(error.to_string()),
    }
}

/// `task_panel.locked()`: exclusive blocking flock on `sessions_dir().parent/task-panel.lock`
/// serialises task publication and folder-settings updates across processes and threads.
pub struct TaskPanelLock {
    file: File,
}

impl Drop for TaskPanelLock {
    fn drop(&mut self) {
        let _ = self.file.unlock();
    }
}

pub fn lock_task_panel(base: &Path) -> Result<TaskPanelLock, String> {
    let path = base.join("task-panel.lock");
    let file = OpenOptions::new()
        .read(true)
        .append(true)
        .create(true)
        .open(&path)
        .map_err(|error| error.to_string())?;
    file.lock().map_err(|error| error.to_string())?;
    Ok(TaskPanelLock { file })
}

/// Filesystem-backed `task_panel.update_execution_cli`: lock task publication, resolve the
/// current `.tasks` root, read the turn marker, require the live execution lock/root/id, apply the
/// execution-field patch with `update_task` guards, then persist the new version in the marker.
#[expect(clippy::too_many_arguments, reason = "mirrors task_panel.update_execution_cli inputs")]
pub fn update_execution_cli_file(
    c_dir: &Path,
    cwd: &Path,
    workbench_locked: bool,
    lock_base: &Path,
    key: &str,
    patch: &Value,
    now: &str,
) -> Result<Value, String> {
    let _lock = lock_task_panel(lock_base)?;
    let root = resolve_folder_path(cwd, ".tasks", false)?;
    let root_text = root.to_string_lossy().into_owned();
    let state = normalize_turn_state(read_turn_state(c_dir)?);
    let matches_identity = state.get("root").and_then(Value::as_str) == Some(root_text.as_str())
        && state.get("id").and_then(Value::as_str) == Some(key);
    let running = if matches_identity {
        executing(c_dir, workbench_locked)?
    } else {
        false
    };
    let scope = execution_task_scope(&state, &root_text, key, running).map_err(str::to_string)?;
    let (item, _) = update_task_file(
        &root,
        Some(key),
        patch,
        scope.version.as_deref(),
        true,
        Some(&scope.filename),
        now,
    )?;
    let version = digest(&item);
    write_turn_state(c_dir, &execution_updated_state(&state, &version))?;
    Ok(item)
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
    fn turn_state_scope_and_os_locks_behave_like_task_panel() {
        use std::fs;
        use std::os::unix::fs::symlink;
        let dir = tempfile::tempdir().unwrap();
        let c_dir = dir.path().join("session");
        fs::create_dir(&c_dir).unwrap();
        let canonical = fs::canonicalize(&c_dir).unwrap();
        fs::create_dir(canonical.join(".state")).unwrap();
        let state = execution_state_payload(
            "/work/.tasks",
            "T-abcdef012345",
            "v1",
            "Ship-abcdef01.json",
        );
        assert_eq!(read_turn_state(&c_dir).unwrap(), None);
        let guard = begin_execution(&c_dir, &state).unwrap();
        assert_eq!(
            guard.state_path(),
            canonical.join(".state").join("task-panel-turn.json")
        );
        assert_eq!(read_turn_state(&c_dir).unwrap(), Some(state.clone()));
        assert_eq!(executing(&c_dir, false).unwrap(), false);
        assert_eq!(executing(&c_dir, true).unwrap(), true);
        match begin_execution(&c_dir, &state) {
            Err(error) => assert_eq!(error, TURN_BUSY),
            Ok(_) => panic!("second execution scope must be refused"),
        }
        drop(guard);
        assert_eq!(read_turn_state(&c_dir).unwrap(), None);
        assert_eq!(executing(&c_dir, true).unwrap(), false);
        assert!(canonical.join(".state").join("task-panel-turn.lock").is_file());

        fs::write(canonical.join(".state").join("task-panel-turn.json"), "[1]").unwrap();
        assert_eq!(read_turn_state(&c_dir).unwrap(), None);
        fs::write(canonical.join(".state").join("task-panel-turn.json"), "{bad").unwrap();
        assert!(
            read_turn_state(&c_dir)
                .unwrap_err()
                .starts_with("task-panel-turn.json 格式错误：")
        );
        let outside = dir.path().join("outside.json");
        fs::write(&outside, "{}").unwrap();
        fs::remove_file(canonical.join(".state").join("task-panel-turn.json")).unwrap();
        symlink(&outside, canonical.join(".state").join("task-panel-turn.json")).unwrap();
        assert_eq!(
            read_turn_state(&c_dir),
            Err("不支持符号链接：task-panel-turn.json".to_string())
        );
        fs::remove_file(canonical.join(".state").join("task-panel-turn.json")).unwrap();
        write_turn_state(&c_dir, &json!({"root": "/work/.tasks"})).unwrap();
        assert_eq!(
            read_turn_state(&c_dir).unwrap(),
            Some(json!({"root": "/work/.tasks"}))
        );

        fs::remove_dir_all(canonical.join(".state")).unwrap();
        let outside_dir = dir.path().join("outside-dir");
        fs::create_dir(&outside_dir).unwrap();
        symlink(&outside_dir, canonical.join(".state")).unwrap();
        assert!(
            read_turn_state(&c_dir)
                .unwrap_err()
                .contains("is a link or not a directory")
        );
        fs::remove_file(canonical.join(".state")).unwrap();
        fs::create_dir(canonical.join(".state")).unwrap();

        let base = dir.path().join("home");
        fs::create_dir(&base).unwrap();
        let held = lock_task_panel(&base).unwrap();
        let probe = fs::OpenOptions::new()
            .read(true)
            .append(true)
            .create(true)
            .open(base.join("task-panel.lock"))
            .unwrap();
        assert!(matches!(probe.try_lock(), Err(TryLockError::WouldBlock)));
        drop(held);
        assert!(probe.try_lock().is_ok());
    }

    #[test]
    fn execution_cli_file_updates_task_and_persists_new_marker_version() {
        use crate::task_store::Board;
        use std::fs;
        let dir = tempfile::tempdir().unwrap();
        let work = dir.path().join("work");
        fs::create_dir(&work).unwrap();
        let root = resolve_folder_path(&work, ".tasks", false).unwrap();
        let mut board = Board::load(&root).unwrap();
        let mut ids = ["T-abcdef012345".to_string()].into_iter();
        let added = board
            .add(
                &json!([{"title": "Ship", "progress": 10, "user_note": "keep"}]),
                false,
                "2026-01-02T00:00:00+00:00",
                &mut || ids.next().unwrap(),
            )
            .unwrap();
        let key = added[0]["id"].as_str().unwrap();
        let version = digest(&added[0]);
        let filename = "Ship-abcdef01.json";
        let c_dir = dir.path().join("session");
        fs::create_dir(&c_dir).unwrap();
        fs::create_dir(c_dir.join(".state")).unwrap();
        let lock_base = dir.path().join("home");
        fs::create_dir(&lock_base).unwrap();
        let patch = json!({"status": "in_progress", "progress": 25});
        assert_eq!(
            update_execution_cli_file(&c_dir, &work, true, &lock_base, key, &patch, "t1"),
            Err(TASK_NOT_EXECUTING.to_string())
        );
        let root_text = root.to_string_lossy().into_owned();
        let state = execution_state_payload(&root_text, key, &version, filename);
        let guard = begin_execution(&c_dir, &state).unwrap();
        assert_eq!(
            update_execution_cli_file(
                &c_dir,
                &work,
                true,
                &lock_base,
                "T-000000000000",
                &patch,
                "t1",
            ),
            Err(TASK_NOT_EXECUTING.to_string())
        );
        let invalid = json!({"user_note": "hack", "status": "in_progress"});
        assert_eq!(
            update_execution_cli_file(&c_dir, &work, true, &lock_base, key, &invalid, "t1"),
            Err("修改字段无效".to_string())
        );
        let updated = update_execution_cli_file(
            &c_dir,
            &work,
            true,
            &lock_base,
            key,
            &patch,
            "2026-01-02T01:00:00+00:00",
        )
        .unwrap();
        assert_eq!(updated["progress"], 25);
        assert_eq!(updated["status"], "in_progress");
        assert_eq!(updated["user_note"], "keep");
        assert_eq!(updated["updated_at"], "2026-01-02T01:00:00+00:00");
        let stored = read_turn_state(&c_dir).unwrap().unwrap();
        assert_eq!(stored["version"], digest(&updated));
        assert_eq!(stored["root"], root_text);
        assert_eq!(stored["id"], key);
        assert_eq!(stored["filename"], filename);

        let current_version = digest(&updated);
        update_task_file(
            &root,
            Some(key),
            &json!({"user_note": "manual"}),
            Some(&current_version),
            false,
            None,
            "2026-01-02T02:00:00+00:00",
        )
        .unwrap();
        let conflict = update_execution_cli_file(
            &c_dir,
            &work,
            true,
            &lock_base,
            key,
            &json!({"status": "pending_review"}),
            "2026-01-02T03:00:00+00:00",
        )
        .unwrap_err();
        assert!(conflict.contains("冲突"));
        assert_eq!(
            read_turn_state(&c_dir).unwrap().unwrap()["version"],
            digest(&updated)
        );
        drop(guard);
        assert_eq!(read_turn_state(&c_dir).unwrap(), None);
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
