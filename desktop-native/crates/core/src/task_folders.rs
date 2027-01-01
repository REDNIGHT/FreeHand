//! Task source-folder configuration and path validation from `task_panel.py`.
//! Pure relative-path/settings decisions live here alongside the filesystem-backed `folder`
//! resolver that canonicalises the worktree and rejects links or non-directories on the way.

use crate::task_casefold::casefold;
use serde_json::{Value, json};
use std::fs;
use std::io::ErrorKind;
use std::path::{Component, Path, PathBuf};

pub const TASK_FOLDER_REQUIRED: &str = "请输入工作树内的相对路径";
pub const TASK_FOLDER_INSIDE: &str = "请选择当前工作树内的目录";
pub const TASK_FOLDER_PLAIN: &str = "请选择当前工作树内的普通子目录";
pub const TASK_SOURCE_TASKS: &str = "任务数据目录不能作为资料目录";
pub const TASK_SOURCE_TEXT: &str = "资料目录配置无效";
pub const TASK_SOURCE_SEMICOLON: &str = "资料目录名不能含分号";
pub const TASK_LOCATION_INVALID: &str = "项目资料目录配置无效，应为路径列表，未修改原配置";
pub const TASK_LOCATION_CHANGED: &str = "资料目录已更改，请重新打开面板";
pub const TASK_DISCOVER_NO_SOURCES: &str = "请先选择资料目录";
pub const TASK_DISCOVER_MISSING: &str = "没有可用的资料目录：";
pub const TASK_FILES_CWD_CHANGED: &str = "工作树已更改，请重新打开面板";
pub const TASK_PANEL_WORKFLOW_ONLY: &str = "Use the workflow task panel. 请使用工作流的任务面板。";

fn normalized_relative_path(raw: &str) -> Result<String, &'static str> {
    if raw.trim().is_empty() {
        return Err(TASK_FOLDER_REQUIRED);
    }
    let parts: Vec<&str> = raw
        .split('/')
        .filter(|part| !part.is_empty() && *part != ".")
        .collect();
    if parts.is_empty()
        || parts.iter().any(|part| {
            matches!(part.to_lowercase().as_str(), ".." | ".git" | ".hg")
        })
    {
        return Err(TASK_FOLDER_PLAIN);
    }
    Ok(parts.join("/"))
}

/// `task_panel.folder`: normalise a worktree-relative folder; native pickers may submit an
/// absolute path after the caller has checked it is inside the worktree and supplied its
/// worktree-relative form in `picker_relative`.
pub fn resolve_task_folder(
    raw: &str,
    picker: bool,
    picker_relative: Option<&str>,
) -> Result<String, &'static str> {
    if raw.trim().is_empty() {
        return Err(TASK_FOLDER_REQUIRED);
    }
    if raw.starts_with('/') {
        if !picker {
            return Err(TASK_FOLDER_INSIDE);
        }
        let relative = picker_relative.ok_or(TASK_FOLDER_INSIDE)?;
        if relative.starts_with('/') {
            return Err(TASK_FOLDER_INSIDE);
        }
        if relative.is_empty() {
            return Err(TASK_FOLDER_PLAIN);
        }
        return normalized_relative_path(relative);
    }
    normalized_relative_path(raw)
}

fn relative_slash(path: &Path) -> String {
    let mut parts = Vec::new();
    for component in path.components() {
        match component {
            Component::Normal(part) => parts.push(part.to_string_lossy().into_owned()),
            Component::ParentDir => parts.push("..".to_string()),
            Component::RootDir | Component::Prefix(_) => parts.push(String::new()),
            Component::CurDir => {}
        }
    }
    parts.join("/")
}

fn canonical_worktree(cwd: &Path) -> Result<PathBuf, String> {
    let base = fs::canonicalize(cwd).map_err(|error| error.to_string())?;
    if !base.is_dir() {
        return Err(format!("{} is not a directory", base.display()));
    }
    Ok(base)
}

/// Filesystem-backed `task_panel.folder`: resolve `cwd` strictly, accept a native-picker
/// absolute path only when it stays inside that worktree, validate plain relative components
/// and reject any existing symlink or non-directory component on the way.
pub fn resolve_folder_path(cwd: &Path, raw: &str, picker: bool) -> Result<PathBuf, String> {
    let base = canonical_worktree(cwd)?;
    let raw_path = Path::new(raw);
    let relative = if raw_path.is_absolute() {
        if !picker {
            return Err(TASK_FOLDER_INSIDE.to_string());
        }
        let stripped = raw_path
            .strip_prefix(&base)
            .map_err(|_| TASK_FOLDER_INSIDE.to_string())?;
        let relative_text = relative_slash(stripped);
        resolve_task_folder(raw, true, Some(&relative_text)).map_err(str::to_string)?
    } else {
        resolve_task_folder(raw, false, None).map_err(str::to_string)?
    };
    let mut current = base.clone();
    for part in relative.split('/') {
        current.push(part);
        match fs::symlink_metadata(&current) {
            Ok(meta) if meta.file_type().is_symlink() || !meta.is_dir() => {
                return Err(format!("{} is a link or not a directory", current.display()));
            }
            Ok(_) => {}
            Err(error) if error.kind() == ErrorKind::NotFound => break,
            Err(error) => return Err(error.to_string()),
        }
    }
    Ok(base.join(relative))
}

/// Filesystem-backed `task_panel.source_directory`: the canonical path must remain inside the
/// worktree, be a valid plain folder and not the `.tasks` data root.
pub fn resolve_source_directory(cwd: &Path, raw: &str, picker: bool) -> Result<String, String> {
    let base = canonical_worktree(cwd)?;
    let folder = resolve_folder_path(cwd, raw, picker)?;
    let relative = folder
        .strip_prefix(&base)
        .map_err(|_| TASK_FOLDER_INSIDE.to_string())?;
    let relative = relative_slash(relative);
    let first = relative.split('/').next().unwrap_or("");
    if casefold(first) == ".tasks" {
        return Err(TASK_SOURCE_TASKS.to_string());
    }
    Ok(relative)
}

fn value_truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(flag) => *flag,
        Value::Number(number) => number.as_f64().is_some_and(|n| n != 0.0),
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(map) => !map.is_empty(),
    }
}

/// Filesystem-backed `task_panel.source_directories`: resolve every textual entry and optional
/// picker path against the real worktree, rejecting links and `.tasks` before de-duplicating.
pub fn source_directories_fs(
    cwd: &Path,
    text: Option<&str>,
    picked: Option<&Value>,
) -> Result<Vec<String>, String> {
    let text = text.ok_or_else(|| TASK_SOURCE_TEXT.to_string())?;
    let mut paths = Vec::new();
    for part in text.split([';', '；']) {
        let part = part.trim();
        if part.is_empty() {
            continue;
        }
        paths.push(resolve_source_directory(cwd, part, false)?);
    }
    if let Some(picked) = picked.filter(|value| value_truthy(value)) {
        let picked = match picked {
            Value::String(text) => text.as_str(),
            _ => return Err(TASK_SOURCE_SEMICOLON.to_string()),
        };
        if picked.contains(';') || picked.contains('；') {
            return Err(TASK_SOURCE_SEMICOLON.to_string());
        }
        paths.push(resolve_source_directory(cwd, picked, true)?);
    }
    let mut unique = Vec::new();
    for path in paths {
        if !unique.contains(&path) {
            unique.push(path);
        }
    }
    Ok(unique)
}

/// `discover` validity for one configured source: normalized path must equal the stored text and
/// the real directory must exist.
pub fn usable_source_directory(cwd: &Path, path: &str) -> bool {
    match resolve_source_directory(cwd, path, false) {
        Ok(normalized) if normalized == path => cwd.join(path).is_dir(),
        _ => false,
    }
}

/// `task_panel.source_directory`: a valid ordinary folder that is not the `.tasks` data root.
pub fn source_directory(
    raw: &str,
    picker: bool,
    picker_relative: Option<&str>,
) -> Result<String, &'static str> {
    let folder = resolve_task_folder(raw, picker, picker_relative)?;
    let first = folder.split('/').next().unwrap_or("");
    if first.to_lowercase() == ".tasks" {
        return Err(TASK_SOURCE_TASKS);
    }
    Ok(folder)
}

fn is_truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(flag) => *flag,
        Value::Number(number) => number.as_f64().is_some_and(|n| n != 0.0),
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(map) => !map.is_empty(),
    }
}

/// `task_panel.source_directories`: split the text field on ASCII/Chinese semicolons, trim each
/// entry, append an optional picker result and de-duplicate while preserving order.
/// `picked_relative` is the worktree-relative form when `picked` is an absolute path.
pub fn source_directories(
    text: Option<&str>,
    picked: Option<&Value>,
    picked_relative: Option<&str>,
) -> Result<Vec<String>, &'static str> {
    let text = text.ok_or(TASK_SOURCE_TEXT)?;
    let mut paths = Vec::new();
    for part in text.split([';', '；']) {
        let part = part.trim();
        if part.is_empty() {
            continue;
        }
        paths.push(source_directory(part, false, None)?);
    }
    if let Some(picked) = picked.filter(|value| is_truthy(value)) {
        let picked = match picked {
            Value::String(text) => text.as_str(),
            _ => return Err(TASK_SOURCE_SEMICOLON),
        };
        if picked.contains(';') || picked.contains('；') {
            return Err(TASK_SOURCE_SEMICOLON);
        }
        paths.push(source_directory(picked, true, picked_relative)?);
    }
    let mut unique = Vec::new();
    for path in paths {
        if !unique.contains(&path) {
            unique.push(path);
        }
    }
    Ok(unique)
}

/// `task_panel.location` reads the stored settings and requires an array of strings.
pub fn validate_location_sources(value: &Value) -> Result<Vec<String>, &'static str> {
    let Some(items) = value.as_array() else {
        return Err(TASK_LOCATION_INVALID);
    };
    let mut sources = Vec::with_capacity(items.len());
    for item in items {
        let Some(text) = item.as_str() else {
            return Err(TASK_LOCATION_INVALID);
        };
        sources.push(text.to_string());
    }
    Ok(sources)
}

/// `task_panel.location(..., update)`: reject concurrent folder-config changes, then parse and
/// return the replacement list. Callers persist this only after the check succeeds.
pub fn update_location_sources(
    stored: &Value,
    update: &Value,
    picked_relative: Option<&str>,
) -> Result<Vec<String>, &'static str> {
    let sources = validate_location_sources(stored)?;
    let current = Value::Array(sources.iter().cloned().map(Value::String).collect());
    if update.get("directories") != Some(&current) {
        return Err(TASK_LOCATION_CHANGED);
    }
    let text = update.get("directory").and_then(Value::as_str);
    source_directories(text, update.get("picked"), picked_relative)
}

/// Response returned by `location` for the `binding`/`bind` actions.
pub fn location_reply(sources: &[String], cwd: &str) -> Value {
    json!({
        "directories": sources,
        "cwd": cwd,
    })
}

/// `task_panel.files` requires the request cwd to match the checkout resolved by the caller.
pub fn files_cwd_guard(request_cwd: Option<&str>, cwd: &str) -> Result<(), &'static str> {
    if request_cwd == Some(cwd) {
        Ok(())
    } else {
        Err(TASK_FILES_CWD_CHANGED)
    }
}

/// Ordinary `/task-panel` refuses workflow conversations; those use the workflow task panel.
pub fn task_panel_stage_guard(workflow_stage: bool) -> Result<(), &'static str> {
    if workflow_stage {
        Err(TASK_PANEL_WORKFLOW_ONLY)
    } else {
        Ok(())
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct DiscoverSources {
    pub available: Vec<String>,
    pub missing: Vec<String>,
}

/// `task_panel.discover` classifies configured folders into available and missing; no usable
/// folder blocks discovery with the missing list in original order.
pub fn discover_sources<F>(sources: &[String], is_dir: F) -> Result<DiscoverSources, String>
where
    F: Fn(&str) -> bool,
{
    if sources.is_empty() {
        return Err(TASK_DISCOVER_NO_SOURCES.to_string());
    }
    let mut selection = DiscoverSources::default();
    for path in sources {
        let normalized = source_directory(path, false, None);
        let valid = normalized.as_deref() == Ok(path.as_str()) && is_dir(path);
        if valid {
            selection.available.push(path.clone());
        } else {
            selection.missing.push(path.clone());
        }
    }
    if selection.available.is_empty() {
        return Err(format!(
            "{TASK_DISCOVER_MISSING}{}",
            selection.missing.join("；")
        ));
    }
    Ok(selection)
}

/// `task_panel.discover` requires `data.directories` to equal the currently stored list.
pub fn discover_directories_guard(data: &Value, sources: &[String]) -> Result<(), &'static str> {
    let expected = Value::Array(sources.iter().cloned().map(Value::String).collect());
    if data.get("directories") == Some(&expected) {
        Ok(())
    } else {
        Err(TASK_LOCATION_CHANGED)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn strings(items: &[&str]) -> Vec<String> {
        items.iter().map(|item| item.to_string()).collect()
    }

    #[test]
    fn folder_paths_are_relative_plain_and_picker_checked() {
        assert_eq!(resolve_task_folder(" docs/tasks ", false, None).unwrap(), " docs/tasks ");
        assert_eq!(resolve_task_folder("docs/./tasks/", false, None).unwrap(), "docs/tasks");
        assert_eq!(resolve_task_folder("/work/project/plans", true, Some("plans")).unwrap(), "plans");
        for (raw, picker, relative, expected) in [
            ("", false, None, TASK_FOLDER_REQUIRED),
            ("   ", false, None, TASK_FOLDER_REQUIRED),
            ("../outside", false, None, TASK_FOLDER_PLAIN),
            (".git/tasks", false, None, TASK_FOLDER_PLAIN),
            (".hg", false, None, TASK_FOLDER_PLAIN),
            (".", false, None, TASK_FOLDER_PLAIN),
            ("docs/.GIT/x", false, None, TASK_FOLDER_PLAIN),
            ("/work/project/docs", false, Some("docs"), TASK_FOLDER_INSIDE),
            ("/outside", true, None, TASK_FOLDER_INSIDE),
            ("/outside", true, Some("/outside"), TASK_FOLDER_INSIDE),
            ("/outside", true, Some(""), TASK_FOLDER_PLAIN),
        ] {
            assert_eq!(resolve_task_folder(raw, picker, relative), Err(expected), "{raw}");
        }
    }

    #[test]
    fn source_directories_reject_data_root_and_keep_order() {
        assert_eq!(source_directory("docs/tasks", false, None).unwrap(), "docs/tasks");
        for raw in [".tasks", ".TASKS", ".tasks/active", "./.tasks"] {
            assert_eq!(source_directory(raw, false, None), Err(TASK_SOURCE_TASKS), "{raw}");
        }
        let picked = json!("/work/plans");
        let result = source_directories(
            Some(" docs/tasks;待办；docs/tasks;; "),
            Some(&picked),
            Some("plans"),
        )
        .unwrap();
        assert_eq!(result, strings(&["docs/tasks", "待办", "plans"]));
        assert_eq!(
            source_directories(None, None, None),
            Err(TASK_SOURCE_TEXT)
        );
        assert_eq!(
            source_directories(Some("docs"), Some(&json!("plans;other")), None),
            Err(TASK_SOURCE_SEMICOLON)
        );
        assert_eq!(
            source_directories(Some("docs"), Some(&json!("待办；其他")), None),
            Err(TASK_SOURCE_SEMICOLON)
        );
        assert_eq!(
            source_directories(Some("docs;.tasks/active"), None, None),
            Err(TASK_SOURCE_TASKS)
        );
        assert_eq!(
            source_directories(Some(" docs "), Some(&Value::Null), None).unwrap(),
            strings(&["docs"])
        );
    }

    #[test]
    fn location_checks_stored_list_concurrent_update_and_reply() {
        let stored = json!(["docs", "specs"]);
        let same = json!({"directories": ["docs", "specs"], "directory": "docs;specs", "picked": null});
        assert_eq!(update_location_sources(&stored, &same, None).unwrap(), strings(&["docs", "specs"]));
        let changed = json!({"directories": ["docs"], "directory": "docs"});
        assert_eq!(update_location_sources(&stored, &changed, None), Err(TASK_LOCATION_CHANGED));
        for invalid in [json!("prior"), json!(["docs", 1]), json!({"docs": true})] {
            assert_eq!(validate_location_sources(&invalid), Err(TASK_LOCATION_INVALID));
        }
        let updated = json!({"directories": ["docs", "specs"], "directory": "docs", "picked": "/work/plans"});
        assert_eq!(
            update_location_sources(&stored, &updated, Some("plans")).unwrap(),
            strings(&["docs", "plans"])
        );
        assert_eq!(
            location_reply(&strings(&["docs"]), "/work"),
            json!({"directories": ["docs"], "cwd": "/work"})
        );
    }

    #[test]
    fn files_stage_and_discovery_guards() {
        assert_eq!(files_cwd_guard(Some("/work"), "/work"), Ok(()));
        assert_eq!(files_cwd_guard(Some("/other"), "/work"), Err(TASK_FILES_CWD_CHANGED));
        assert_eq!(files_cwd_guard(None, "/work"), Err(TASK_FILES_CWD_CHANGED));
        assert_eq!(task_panel_stage_guard(false), Ok(()));
        assert_eq!(task_panel_stage_guard(true), Err(TASK_PANEL_WORKFLOW_ONLY));
        assert_eq!(
            discover_sources(&[], |_| true),
            Err(TASK_DISCOVER_NO_SOURCES.to_string())
        );
        let sources = strings(&["missing", "../outside", "待办", "docs"]);
        let selection = discover_sources(&sources, |path| path == "docs" || path == "待办").unwrap();
        assert_eq!(selection.available, strings(&["待办", "docs"]));
        assert_eq!(selection.missing, strings(&["missing", "../outside"]));
        assert_eq!(
            discover_sources(&strings(&["missing", "../outside"]), |_| false),
            Err(format!("{TASK_DISCOVER_MISSING}missing；../outside"))
        );
        let data = json!({"directories": ["docs", "specs"]});
        assert_eq!(discover_directories_guard(&data, &strings(&["docs", "specs"])), Ok(()));
        assert_eq!(
            discover_directories_guard(&data, &strings(&["docs"])),
            Err(TASK_LOCATION_CHANGED)
        );
    }
}
