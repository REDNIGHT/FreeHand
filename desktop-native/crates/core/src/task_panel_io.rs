//! Filesystem-backed `task_panel.files`, `api` and `discover` orchestration from `task_panel.py`.
//! Pure routing and guard models stay in `task_actions`/`task_folders`; this module combines them
//! with the real worktree resolver, task store, settings persistence and panel file lock.

use crate::task_actions::{
    DRAFT_RESTORE_FIRST, TaskFilesAction, TaskPanelApiAction, binding_reply, discover_reply,
    draft_reply, edit_reply, open_reply, reopen_reply, route_task_files, route_task_panel_api,
};
use crate::task_execution::lock_task_panel;
use crate::task_folders::{
    TASK_DISCOVER_NO_SOURCES, discover_directories_guard, discover_sources, files_cwd_guard,
    resolve_folder_path, usable_source_directory,
};
use crate::task_settings::{location_file_in, read_location_sources};
use crate::task_store::{
    Board, list_archived_dir, listing_dir, load_active_file, new_task_id, reopen_task_file,
    update_task_file,
};
use crate::task_values::digest;
use serde_json::Value;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

/// Per-call context for one resolved conversation checkout. `settings` is the already-selected
/// task-folder settings file, `report_dir` the session folder carrying `.state/task-panel.json`,
/// and `lock_base` the Freehand home directory holding `task-panel.lock`.
#[derive(Debug, Clone, Copy)]
pub struct TaskPanelContext<'a> {
    pub cwd: &'a Path,
    pub cwd_text: &'a str,
    pub settings: &'a Path,
    pub report_dir: Option<&'a Path>,
    pub flow: bool,
    pub workflow_stage: bool,
    pub lock_base: &'a Path,
}

/// `task_panel.current_root(c)`: the `.tasks` folder under the resolved worktree.
pub fn task_root(cwd: &Path) -> Result<PathBuf, String> {
    resolve_folder_path(cwd, ".tasks", false)
}

/// CLI `task create`: lock task publication, load the current `.tasks` board and publish one
/// explicit row (no discover filtering) with a generated id.
pub fn create_task_cli(
    cwd: &Path,
    lock_base: &Path,
    payload: &Value,
    now: &str,
) -> Result<Value, String> {
    let _lock = lock_task_panel(lock_base)?;
    let root = task_root(cwd)?;
    let mut board = Board::load(&root)?;
    let rows = serde_json::json!([payload]);
    let mut added = board
        .add(&rows, false, now, &mut new_task_id)
        .map_err(|error| error.message())?;
    added.pop().ok_or_else(|| "任务创建失败".to_string())
}

/// `task_panel.files`: filesystem-backed action execution. The caller owns any panel lock
/// (`api_action` acquires it for `/task-panel`); `open_folder` launches the platform file manager.
pub fn files_action(
    ctx: &TaskPanelContext<'_>,
    data: &Value,
    now: &str,
    open_folder: &mut dyn FnMut(&Path) -> Result<(), String>,
) -> Result<Value, String> {
    let action = route_task_files(data, ctx.cwd_text, ctx.flow).map_err(str::to_string)?;
    match action {
        TaskFilesAction::Binding { flow_board } => {
            let location = location_file_in(ctx.cwd, ctx.cwd_text, ctx.settings, None)?;
            let sources: Vec<String> = location
                .get("directories")
                .and_then(Value::as_array)
                .map(|items| {
                    items
                        .iter()
                        .filter_map(Value::as_str)
                        .map(str::to_string)
                        .collect()
                })
                .unwrap_or_default();
            let board = if flow_board {
                let root = task_root(ctx.cwd)?;
                Some(listing_dir(&root, ctx.report_dir, false)?)
            } else {
                None
            };
            Ok(binding_reply(&sources, ctx.cwd_text, board))
        }
        TaskFilesAction::Bind => {
            location_file_in(ctx.cwd, ctx.cwd_text, ctx.settings, Some(data))
        }
        TaskFilesAction::Open => {
            let root = task_root(ctx.cwd)?;
            fs::create_dir_all(&root).map_err(|error| error.to_string())?;
            open_folder(&root)?;
            Ok(open_reply())
        }
        TaskFilesAction::Refresh => {
            let root = task_root(ctx.cwd)?;
            listing_dir(&root, ctx.report_dir, true)
        }
        TaskFilesAction::Completed => {
            let root = task_root(ctx.cwd)?;
            list_archived_dir(&root)
        }
        TaskFilesAction::Edit(args) => {
            let root = task_root(ctx.cwd)?;
            let patch = data.get("item").cloned().unwrap_or(Value::Null);
            let (task, filename) = update_task_file(
                &root,
                args.id_str(),
                &patch,
                args.version_str(),
                false,
                Some(&args.filename),
                now,
            )?;
            Ok(edit_reply(&task, &digest(&task), &filename))
        }
        TaskFilesAction::Reopen(args) => {
            let root = task_root(ctx.cwd)?;
            let (task, filename, count) = reopen_task_file(
                &root,
                args.id_str().unwrap_or(""),
                args.version_str(),
                Some(&args.filename),
            )?;
            Ok(reopen_reply(&task, &digest(&task), &filename, count))
        }
        TaskFilesAction::Draft(args) => {
            let root = task_root(ctx.cwd)?;
            let (path, item) = load_active_file(
                &root,
                args.id_str().unwrap_or(""),
                args.version_str(),
                Some(&args.filename),
            )?;
            let filename = path
                .file_name()
                .and_then(|name| name.to_str())
                .unwrap_or("")
                .to_string();
            let status = item.get("status").and_then(Value::as_str).unwrap_or("");
            if matches!(status, "completed" | "cancelled") {
                return Err(DRAFT_RESTORE_FIRST.to_string());
            }
            let directories = read_location_sources(ctx.settings)?;
            draft_reply(&item, &filename, &directories)
        }
    }
}

/// Result of `task_panel.discover` before `task_turn.start` runs in the controller.
#[derive(Debug, Clone, PartialEq)]
pub struct TaskDiscoverOutcome {
    pub reply: Value,
    pub root: PathBuf,
    pub available: Vec<String>,
    pub missing: Vec<String>,
}

/// `task_panel.discover`: acquire the panel lock, check cwd and stored directories, require a
/// configured source, resolve the `.tasks` root, classify real directories and return the start
/// arguments plus reply.
pub fn discover_action(
    ctx: &TaskPanelContext<'_>,
    data: &Value,
    session: &str,
) -> Result<TaskDiscoverOutcome, String> {
    let _lock = lock_task_panel(ctx.lock_base)?;
    files_cwd_guard(data.get("cwd").and_then(Value::as_str), ctx.cwd_text)
        .map_err(str::to_string)?;
    let sources = read_location_sources(ctx.settings)?;
    discover_directories_guard(data, &sources).map_err(str::to_string)?;
    if sources.is_empty() {
        return Err(TASK_DISCOVER_NO_SOURCES.to_string());
    }
    let root = task_root(ctx.cwd)?;
    let selection = discover_sources(&sources, |path| usable_source_directory(ctx.cwd, path))?;
    let reply = discover_reply(session, &selection.missing);
    Ok(TaskDiscoverOutcome {
        reply,
        root,
        available: selection.available,
        missing: selection.missing,
    })
}

#[derive(Debug, Clone, PartialEq)]
pub enum TaskPanelApiOutcome {
    Files(Value),
    Discover(TaskDiscoverOutcome),
}

/// `task_panel.api`: reject workflow conversations, then run `discover` or locked `files`.
pub fn api_action(
    ctx: &TaskPanelContext<'_>,
    data: &Value,
    session: &str,
    now: &str,
    open_folder: &mut dyn FnMut(&Path) -> Result<(), String>,
) -> Result<TaskPanelApiOutcome, String> {
    match route_task_panel_api(ctx.workflow_stage, data).map_err(str::to_string)? {
        TaskPanelApiAction::Discover => {
            Ok(TaskPanelApiOutcome::Discover(discover_action(ctx, data, session)?))
        }
        TaskPanelApiAction::Files => {
            let _lock = lock_task_panel(ctx.lock_base)?;
            Ok(TaskPanelApiOutcome::Files(files_action(ctx, data, now, open_folder)?))
        }
    }
}

/// Platform file-manager launch used by the `open` task action; on failure the error propagates
/// exactly like `subprocess.Popen`/`os.startfile` in Python.
pub fn system_open_folder(path: &Path) -> Result<(), String> {
    #[cfg(target_os = "macos")]
    let mut command = Command::new("/usr/bin/open");
    #[cfg(target_os = "windows")]
    let mut command = {
        let mut command = Command::new("cmd");
        command.args(["/C", "start", ""]);
        command
    };
    #[cfg(all(not(target_os = "macos"), not(target_os = "windows")))]
    let mut command = Command::new("xdg-open");
    command
        .arg(path)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .map(|_| ())
        .map_err(|error| error.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::task_store::{Board, new_task_id};
    use serde_json::json;
    use std::os::unix::fs::symlink;
    use tempfile::tempdir;

    fn context<'a>(
        cwd: &'a Path,
        cwd_text: &'a str,
        settings: &'a Path,
        report: &'a Path,
        lock: &'a Path,
    ) -> TaskPanelContext<'a> {
        TaskPanelContext {
            cwd,
            cwd_text,
            settings,
            report_dir: Some(report),
            flow: false,
            workflow_stage: false,
            lock_base: lock,
        }
    }

    #[test]
    fn bind_binding_edit_refresh_reopen_and_draft_use_real_files() {
        let dir = tempdir().unwrap();
        let work = dir.path().join("work");
        fs::create_dir(&work).unwrap();
        fs::create_dir(work.join("docs")).unwrap();
        let cwd_text = work.to_string_lossy().into_owned();
        let settings = dir.path().join("settings.json");
        let report = dir.path().join("report");
        fs::create_dir(&report).unwrap();
        let lock = dir.path().join("lock-base");
        let ctx = context(&work, &cwd_text, &settings, &report, &lock);

        assert_eq!(
            files_action(&ctx, &json!({"action": "binding"}), "t0", &mut |_| Ok(())).unwrap(),
            json!({"directories": [], "cwd": cwd_text})
        );
        let bound = files_action(
            &ctx,
            &json!({"action": "bind", "cwd": cwd_text, "directories": [], "directory": " docs ; missing"}),
            "t0",
            &mut |_| Ok(()),
        )
        .unwrap();
        assert_eq!(bound, json!({"directories": ["docs", "missing"], "cwd": cwd_text}));

        let root = task_root(&work).unwrap();
        let board = Board::load(&root).unwrap();
        let mut board = board;
        let added = board
            .add(
                &json!([{"title": "Ship", "user_note": "keep"}]),
                false,
                "2026-01-02T00:00:00+00:00",
                &mut || "T-abcdef012345".to_string(),
            )
            .unwrap();
        let key = added[0]["id"].as_str().unwrap();
        let version = digest(&added[0]);
        let filename = "Ship-abcdef01.json";
        assert_eq!(board.names[key], filename);

        let data = json!({"cwd": cwd_text, "directories": ["docs", "missing"]});
        let listed = files_action(
            &ctx,
            &json!({"action": "refresh", "cwd": cwd_text}),
            "t0",
            &mut |_| Ok(()),
        )
        .unwrap();
        assert_eq!(listed["tasks"].as_array().unwrap().len(), 1);
        assert_eq!(listed["workflow"]["count"], 1);

        let draft = files_action(
            &ctx,
            &json!({"action": "draft", "cwd": cwd_text, "id": key, "version": version,
                "filename": filename}),
            "t0",
            &mut |_| Ok(()),
        )
        .unwrap();
        assert_eq!(draft["directories"], json!(["docs", "missing"]));
        assert_eq!(draft["status"], "todo");

        let edited = files_action(
            &ctx,
            &json!({"action": "edit", "cwd": cwd_text, "id": key, "version": version,
                "filename": filename, "item": {"status": "completed"}}),
            "2026-01-02T01:00:00+00:00",
            &mut |_| Ok(()),
        )
        .unwrap();
        assert_eq!(edited["task"]["status"], "completed");
        assert_eq!(edited["task"]["completed_at"], "2026-01-02T01:00:00+00:00");
        let new_version = edited["version"].as_str().unwrap();

        let archived = files_action(
            &ctx,
            &json!({"action": "refresh", "cwd": cwd_text}),
            "t0",
            &mut |_| Ok(()),
        )
        .unwrap();
        assert_eq!(archived["tasks"].as_array().unwrap().len(), 0);
        let completed = files_action(
            &ctx,
            &json!({"action": "completed", "cwd": cwd_text}),
            "t0",
            &mut |_| Ok(()),
        )
        .unwrap();
        assert_eq!(completed["count"], 1);
        let reopened = files_action(
            &ctx,
            &json!({"action": "reopen", "cwd": cwd_text, "id": key, "version": new_version,
                "filename": filename}),
            "t0",
            &mut |_| Ok(()),
        )
        .unwrap();
        assert_eq!(reopened["task"]["status"], "todo");
        assert_eq!(reopened["count"], 0);
        assert!(data["directories"].is_array());
    }

    #[test]
    fn cli_create_publishes_task_with_generated_id() {
        let dir = tempdir().unwrap();
        let work = dir.path().join("work");
        fs::create_dir(&work).unwrap();
        let lock_base = dir.path().join("home");
        fs::create_dir(&lock_base).unwrap();
        let now = "2026-01-02T00:00:00+00:00";
        let created = create_task_cli(
            &work,
            &lock_base,
            &json!({"title": "CLI Task", "priority": "P1"}),
            now,
        )
        .unwrap();
        let key = created["id"].as_str().unwrap();
        assert_eq!(key.len(), 14);
        assert!(key.starts_with("T-"));
        assert_eq!(created["title"], "CLI Task");
        assert_eq!(created["status"], "todo");
        assert_eq!(created["created_at"], now);
        assert!(work.join(".tasks/active").join(format!("CLI Task-{}.json", &key[2..10])).is_file());
        assert_eq!(
            create_task_cli(&work, &lock_base, &json!({"title": "cli task"}), now),
            Err("同名任务已存在".to_string())
        );
        assert_eq!(
            create_task_cli(&work, &lock_base, &json!({"title": "Bad", "id": "T-1"}), now),
            Err("编号由应用生成".to_string())
        );
    }

    #[test]
    fn draft_checks_task_status_before_reading_source_settings() {
        let dir = tempdir().unwrap();
        let work = dir.path().join("work");
        fs::create_dir(&work).unwrap();
        let cwd_text = work.to_string_lossy().into_owned();
        let settings = dir.path().join("settings.json");
        fs::write(&settings, "{broken").unwrap();
        let report = dir.path().join("report");
        let lock = dir.path().join("lock-base");
        let ctx = context(&work, &cwd_text, &settings, &report, &lock);
        let root = task_root(&work).unwrap();
        let mut board = Board::load(&root).unwrap();
        let added = board
            .add(
                &json!([{"title": "Done", "status": "cancelled"}]),
                false,
                "2026-01-02T00:00:00+00:00",
                &mut || "T-abcdef012345".to_string(),
            )
            .unwrap();
        let key = added[0]["id"].as_str().unwrap();
        let version = digest(&added[0]);
        let filename = "Done-abcdef01.json";
        assert_eq!(
            files_action(
                &ctx,
                &json!({"action": "draft", "cwd": cwd_text, "id": key, "version": version,
                    "filename": filename}),
                "t0",
                &mut |_| Ok(()),
            ),
            Err("请先恢复任务".to_string())
        );
        let edited = files_action(
            &ctx,
            &json!({"action": "edit", "cwd": cwd_text, "id": key, "version": version,
                "filename": filename, "item": {"status": "todo"}}),
            "2026-01-02T01:00:00+00:00",
            &mut |_| Ok(()),
        )
        .unwrap();
        let todo_version = edited["version"].as_str().unwrap();
        assert!(
            files_action(
                &ctx,
                &json!({"action": "draft", "cwd": cwd_text, "id": key, "version": todo_version,
                    "filename": filename}),
                "t0",
                &mut |_| Ok(()),
            )
            .unwrap_err()
            .contains("格式错误")
        );
    }

    #[test]
    fn open_action_creates_root_and_calls_opener() {
        let dir = tempdir().unwrap();
        let work = dir.path().join("work");
        fs::create_dir(&work).unwrap();
        let cwd_text = work.to_string_lossy().into_owned();
        let settings = dir.path().join("settings.json");
        let report = dir.path().join("report");
        let lock = dir.path().join("lock-base");
        let ctx = context(&work, &cwd_text, &settings, &report, &lock);
        let mut opened = Vec::new();
        let reply = files_action(
            &ctx,
            &json!({"action": "open", "cwd": cwd_text}),
            "t0",
            &mut |path| {
                opened.push(path.to_path_buf());
                Ok(())
            },
        )
        .unwrap();
        assert_eq!(reply, json!({}));
        assert_eq!(opened, vec![work.join(".tasks")]);
        assert!(work.join(".tasks").is_dir());
    }

    #[test]
    fn symlink_source_is_rejected_and_discover_classifies_real_dirs() {
        let dir = tempdir().unwrap();
        let work = dir.path().join("work");
        fs::create_dir(&work).unwrap();
        fs::create_dir(work.join("docs")).unwrap();
        let outside = dir.path().join("outside");
        fs::create_dir(&outside).unwrap();
        symlink(&outside, work.join("linked")).unwrap();
        let cwd_text = work.to_string_lossy().into_owned();
        let settings = dir.path().join("settings.json");
        let report = dir.path().join("report");
        let lock = dir.path().join("lock-base");
        fs::create_dir(&lock).unwrap();
        let ctx = context(&work, &cwd_text, &settings, &report, &lock);
        let bad = files_action(
            &ctx,
            &json!({"action": "bind", "cwd": cwd_text, "directories": [], "directory": "linked"}),
            "t0",
            &mut |_| Ok(()),
        );
        assert!(bad.is_err());
        let bound = files_action(
            &ctx,
            &json!({"action": "bind", "cwd": cwd_text, "directories": [],
                "directory": "docs;missing"}),
            "t0",
            &mut |_| Ok(()),
        )
        .unwrap();
        assert_eq!(bound["directories"], json!(["docs", "missing"]));
        let data = json!({"action": "discover", "cwd": cwd_text, "directories": ["docs", "missing"]});
        let outcome = discover_action(&ctx, &data, "sid").unwrap();
        assert_eq!(outcome.available, vec!["docs"]);
        assert_eq!(outcome.missing, vec!["missing"]);
        assert_eq!(outcome.reply, json!({"session": "sid", "missing": ["missing"]}));
        assert_eq!(outcome.root, work.join(".tasks"));
        let stale = json!({"action": "discover", "cwd": cwd_text, "directories": ["docs"]});
        assert_eq!(
            discover_action(&ctx, &stale, "sid"),
            Err("资料目录已更改，请重新打开面板".to_string())
        );
    }

    #[test]
    fn api_route_guards_lock_and_dispatches() {
        let dir = tempdir().unwrap();
        let work = dir.path().join("work");
        fs::create_dir(&work).unwrap();
        let cwd_text = work.to_string_lossy().into_owned();
        let settings = dir.path().join("settings.json");
        let report = dir.path().join("report");
        let lock = dir.path().join("lock-base");
        fs::create_dir(&lock).unwrap();
        let mut ctx = context(&work, &cwd_text, &settings, &report, &lock);
        let mut no_open = |_: &Path| Ok(());
        let files = api_action(
            &ctx,
            &json!({"action": "binding"}),
            "sid",
            "t0",
            &mut no_open,
        )
        .unwrap();
        assert!(matches!(files, TaskPanelApiOutcome::Files(_)));
        assert!(lock.join("task-panel.lock").is_file());
        ctx.workflow_stage = true;
        assert_eq!(
            api_action(&ctx, &json!({"action": "binding"}), "sid", "t0", &mut no_open),
            Err("Use the workflow task panel. 请使用工作流的任务面板。".to_string())
        );
        assert!(new_task_id().starts_with("T-"));
    }
}
