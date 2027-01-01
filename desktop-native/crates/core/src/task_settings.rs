//! Task source-folder settings paths and on-disk `location` update flow from `task_panel.py`.
//! `project_settings` hashes the project identifier with Python's sorted JSON digest.

use crate::task_folders::{
    TASK_LOCATION_CHANGED, location_reply, source_directories_fs, update_location_sources,
    validate_location_sources,
};
use crate::task_store::{atomic_write_json, is_link};
use crate::task_values::digest;
use serde_json::{Value, json};
use std::fs;
use std::io::ErrorKind;
use std::path::{Path, PathBuf};

pub const SETTINGS_LINK_UNSUPPORTED: &str = "不支持符号链接";
pub const SETTINGS_NOT_FILE: &str = "不是普通文件";

/// `task_panel.project_settings(project)`:
/// `sessions_dir().parent / 'task-folders' / f'{digest(project)}.json'`.
pub fn project_settings_path(base: &Path, project: &str) -> PathBuf {
    let digest = digest(&Value::String(project.to_string()));
    base.join("task-folders").join(format!("{digest}.json"))
}

/// `task_panel.flow_settings(fid)`: project settings keyed by `flow:{fid}`.
pub fn flow_settings_path(base: &Path, fid: &str) -> PathBuf {
    project_settings_path(base, &format!("flow:{fid}"))
}

/// `task_panel.settings_file`: workflow stages store settings under their parent flow id;
/// ordinary conversations use the selected project path, falling back to the checkout cwd.
pub fn settings_file_path(
    base: &Path,
    workflow_stage: bool,
    tree_parent: &str,
    project_path: Option<&str>,
    cwd: &str,
) -> PathBuf {
    if workflow_stage {
        return flow_settings_path(base, tree_parent);
    }
    let project = project_path.filter(|path| !path.is_empty()).unwrap_or(cwd);
    project_settings_path(base, project)
}

fn read_settings(settings: &Path) -> Result<Value, String> {
    let filename = settings.file_name().and_then(|name| name.to_str()).unwrap_or("settings.json");
    if is_link(settings) {
        return Err(format!("{SETTINGS_LINK_UNSUPPORTED}：{filename}"));
    }
    match fs::symlink_metadata(settings) {
        Err(error) if error.kind() == ErrorKind::NotFound => return Ok(json!([])),
        Err(error) => return Err(error.to_string()),
        Ok(meta) if !meta.is_file() => {
            return Err(format!("{SETTINGS_NOT_FILE}：{filename}"));
        }
        Ok(_) => {}
    }
    let raw = fs::read_to_string(settings).map_err(|error| error.to_string())?;
    serde_json::from_str(&raw).map_err(|error| format!("{filename} 格式错误：{error}"))
}

/// `task_panel.location(cwd, settings, update)`: validate the stored path list, optionally
/// persist a checked replacement list and reply with `{directories, cwd}`.
/// `picked_relative` is the worktree-relative form when the update carries an absolute picker path.
pub fn location_file(
    settings: &Path,
    cwd: &str,
    update: Option<&Value>,
    picked_relative: Option<&str>,
) -> Result<Value, String> {
    let stored = read_settings(settings)?;
    let mut sources = validate_location_sources(&stored).map_err(str::to_string)?;
    if let Some(update) = update {
        sources = update_location_sources(&stored, update, picked_relative)
            .map_err(str::to_string)?;
        atomic_write_json(settings, &json!(sources))?;
    }
    Ok(location_reply(&sources, cwd))
}

/// Filesystem-backed `task_panel.location`: validate stored paths, resolve and verify the update
/// against the real worktree and persist the replacement list atomically.
pub fn location_file_in(
    cwd: &Path,
    cwd_text: &str,
    settings: &Path,
    update: Option<&Value>,
) -> Result<Value, String> {
    let stored = read_settings(settings)?;
    let mut sources = validate_location_sources(&stored).map_err(str::to_string)?;
    if let Some(update) = update {
        let current = json!(sources);
        if update.get("directories") != Some(&current) {
            return Err(TASK_LOCATION_CHANGED.to_string());
        }
        let text = update.get("directory").and_then(Value::as_str);
        sources = source_directories_fs(cwd, text, update.get("picked"))?;
        atomic_write_json(settings, &json!(sources))?;
    }
    Ok(location_reply(&sources, cwd_text))
}

/// Return the validated settings list without an update, for callers that only need directories.
pub fn read_location_sources(settings: &Path) -> Result<Vec<String>, String> {
    let stored = read_settings(settings)?;
    validate_location_sources(&stored).map_err(str::to_string)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::os::unix::fs::symlink;
    use tempfile::tempdir;

    #[test]
    fn settings_paths_match_python_digests() {
        let base = Path::new("/home/user");
        assert_eq!(
            project_settings_path(base, "demo/project"),
            base.join("task-folders")
                .join("1fd3446772620320c04baa01729ebcf2075e390fcf6609456ec61aa66e48e4d1.json")
        );
        assert_eq!(
            flow_settings_path(base, "abc"),
            base.join("task-folders")
                .join("4b991343ba91b1da099b331e081ec732e5c52f7217ad22a06b74a48321ef07de.json")
        );
        assert_eq!(
            settings_file_path(base, true, "abc", Some("demo/project"), "/work"),
            flow_settings_path(base, "abc")
        );
        assert_eq!(
            settings_file_path(base, false, "abc", Some("demo/project"), "/work"),
            project_settings_path(base, "demo/project")
        );
        assert_eq!(
            settings_file_path(base, false, "abc", None, "/work"),
            project_settings_path(base, "/work")
        );
        assert_eq!(
            settings_file_path(base, false, "abc", Some(""), "/work"),
            project_settings_path(base, "/work")
        );
    }

    #[test]
    fn location_file_reads_defaults_and_persists_bind_update() {
        let dir = tempdir().unwrap();
        let settings = project_settings_path(dir.path(), "/work");
        assert_eq!(
            location_file(&settings, "/work", None, None).unwrap(),
            json!({"directories": [], "cwd": "/work"})
        );
        let update = json!({
            "cwd": "/work",
            "directories": [],
            "directory": "docs；notes; docs",
            "picked": "pics",
        });
        assert_eq!(
            location_file(&settings, "/work", Some(&update), None).unwrap(),
            json!({"directories": ["docs", "notes", "pics"], "cwd": "/work"})
        );
        assert_eq!(
            read_location_sources(&settings).unwrap(),
            vec!["docs".to_string(), "notes".to_string(), "pics".to_string()]
        );
        let again = location_file(&settings, "/work", None, None).unwrap();
        assert_eq!(again["directories"], json!(["docs", "notes", "pics"]));

        let stale = json!({
            "cwd": "/work",
            "directories": ["old"],
            "directory": "new",
        });
        assert_eq!(
            location_file(&settings, "/work", Some(&stale), None),
            Err("资料目录已更改，请重新打开面板".to_string())
        );
        assert_eq!(
            read_location_sources(&settings).unwrap(),
            vec!["docs".to_string(), "notes".to_string(), "pics".to_string()]
        );
    }

    #[test]
    fn location_file_reports_invalid_links_and_non_files() {
        let dir = tempdir().unwrap();
        let settings = dir.path().join("settings.json");
        fs::write(&settings, json!({"not": "a list"}).to_string()).unwrap();
        assert_eq!(
            location_file(&settings, "/work", None, None),
            Err(crate::task_folders::TASK_LOCATION_INVALID.to_string())
        );
        fs::remove_file(&settings).unwrap();
        let real = dir.path().join("real.json");
        fs::write(&real, "[]").unwrap();
        symlink(&real, &settings).unwrap();
        assert_eq!(
            location_file(&settings, "/work", None, None),
            Err("不支持符号链接：settings.json".to_string())
        );
        fs::remove_file(&settings).unwrap();
        fs::create_dir(&settings).unwrap();
        assert_eq!(
            location_file(&settings, "/work", None, None),
            Err("不是普通文件：settings.json".to_string())
        );
    }
}
