//! Conversation branch assignment from `conversation_branch.py`: the per-conversation
//! `worktree.json` record, branch/flow checks before sending, and checkout preview labels.

use crate::conversation_tree;
use crate::git_executable;
use crate::task_store::atomic_write_json;
use serde_json::{Map, Value, json};
use std::fs;
use std::io::ErrorKind;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

pub const FILE: &str = "worktree.json";
pub const INVALID_ASSIGNMENT: &str =
    "Cannot read worktree.json for this folder. 对话分支配置无效或目录不符，未覆盖。";
pub const MISSING_ASSIGNMENT: &str = "Missing worktree.json. 请先确认对话分支。";

fn read_json_object(path: &Path) -> Map<String, Value> {
    fs::read(path)
        .ok()
        .and_then(|bytes| String::from_utf8(bytes).ok())
        .and_then(|text| serde_json::from_str::<Value>(&text).ok())
        .and_then(|value| value.as_object().cloned())
        .unwrap_or_default()
}

/// `conversation_branch.read`: a missing plain record is `{}`; any malformed or mismatched record
/// raises the saved-config error instead of being overwritten.
pub fn read(folder: &Path, cwd: Option<&Path>) -> Result<Value, String> {
    let path = folder.join(FILE);
    let saved = match fs::read(&path) {
        Ok(bytes) => String::from_utf8(bytes)
            .ok()
            .and_then(|text| serde_json::from_str::<Value>(&text).ok()),
        Err(error) if error.kind() == ErrorKind::NotFound => {
            let is_link = fs::symlink_metadata(&path)
                .map(|meta| meta.file_type().is_symlink())
                .unwrap_or(false);
            if is_link {
                None
            } else {
                return Ok(json!({}));
            }
        }
        Err(_) => None,
    };
    let Some(saved) = saved else {
        return Err(INVALID_ASSIGNMENT.to_string());
    };
    let Some(object) = saved.as_object() else {
        return Err(INVALID_ASSIGNMENT.to_string());
    };
    let cwd_ok = object.get("cwd").is_some_and(Value::is_string);
    let branch_ok = object.get("branch").is_some_and(Value::is_string);
    let merge_ok = match object.get("merge") {
        None | Some(Value::Object(_)) => true,
        Some(_) => false,
    };
    if !cwd_ok || !branch_ok || !merge_ok {
        return Err(INVALID_ASSIGNMENT.to_string());
    }
    if let Some(cwd) = cwd {
        let expected = cwd.to_string_lossy();
        if object.get("cwd").and_then(Value::as_str) != Some(expected.as_ref()) {
            return Err(INVALID_ASSIGNMENT.to_string());
        }
    }
    Ok(saved)
}

/// `conversation_branch.assigned`.
pub fn assigned(folder: &Path, cwd: &Path) -> Result<Option<String>, String> {
    let saved = read(folder, Some(cwd))?;
    Ok(saved.get("branch").and_then(Value::as_str).map(str::to_string))
}

/// `conversation_branch.merge_prefs`.
pub fn merge_prefs(folder: &Path) -> Result<Value, String> {
    let saved = read(folder, None)?;
    Ok(saved.get("merge").cloned().unwrap_or_else(|| json!({})))
}

/// `conversation_branch.save_merge`: replace only the merge preferences.
pub fn save_merge(folder: &Path, prefs: &Value) -> Result<(), String> {
    let mut saved = read(folder, None)?;
    if saved.as_object().is_none_or(|object| object.is_empty()) {
        return Err(MISSING_ASSIGNMENT.to_string());
    }
    if let Some(object) = saved.as_object_mut() {
        object.insert("merge".to_string(), prefs.clone());
    }
    atomic_write_json(&folder.join(FILE), &saved)
}

/// `conversation_branch.save`: clear AI permissions when the folder or branch changes, merge
/// optional preferences (removing a stale `hgRef` when `hg` is replaced) and write atomically.
pub fn save(
    folder: &Path,
    cwd: &Path,
    branch: &str,
    moved_from: Option<&Path>,
    selection: Option<&Value>,
) -> Result<(), String> {
    let mut saved = read(folder, Some(moved_from.unwrap_or(cwd)))?;
    let cwd_text = cwd.to_string_lossy().into_owned();
    let changed = saved.get("cwd").and_then(Value::as_str) != Some(cwd_text.as_str())
        || saved.get("branch").and_then(Value::as_str) != Some(branch);
    if changed {
        if let Some(object) = saved.as_object_mut() {
            object.remove("aiCommit");
            object.remove("aiWorktree");
        }
    }
    if let Some(selection) = selection {
        let Some(selection_object) = selection.as_object() else {
            return Err("Merge preferences must be an object.".to_string());
        };
        let object = saved.as_object_mut().ok_or_else(|| INVALID_ASSIGNMENT.to_string())?;
        if !object.get("merge").is_some_and(Value::is_object) {
            object.insert("merge".to_string(), json!({}));
        }
        let merge = object
            .get_mut("merge")
            .and_then(Value::as_object_mut)
            .ok_or_else(|| INVALID_ASSIGNMENT.to_string())?;
        for (key, value) in selection_object {
            merge.insert(key.clone(), value.clone());
        }
        if selection_object.contains_key("hg") && !selection_object.contains_key("hgRef") {
            merge.remove("hgRef");
        }
    }
    if let Some(object) = saved.as_object_mut() {
        object.insert("cwd".to_string(), json!(cwd_text));
        object.insert("branch".to_string(), json!(branch));
    }
    atomic_write_json(&folder.join(FILE), &saved)
}

/// `conversation_branch.initialize`: only a verified move replaces a known assignment; errors
/// while reading or detecting the branch simply leave opening history possible.
pub fn initialize(
    folder: &Path,
    cwd: &Path,
    moved_from: Option<&Path>,
    current_branch: &mut dyn FnMut(&Path) -> Result<Option<String>, String>,
) -> Result<(), String> {
    let previous = match assigned(folder, moved_from.unwrap_or(cwd)) {
        Ok(previous) => previous,
        Err(_) => return Ok(()),
    };
    if previous.is_some() && moved_from.is_none() {
        return Ok(());
    }
    let branch = match current_branch(cwd) {
        Ok(branch) => branch,
        Err(_) => return Ok(()),
    };
    if let Some(branch) = branch {
        save(folder, cwd, &branch, moved_from, None)?;
    }
    Ok(())
}

fn resolve_path(path: &Path) -> PathBuf {
    fs::canonicalize(path).unwrap_or_else(|_| {
        if path.is_absolute() {
            path.to_path_buf()
        } else {
            std::env::current_dir().unwrap_or_default().join(path)
        }
    })
}

/// `vcs.hg_root`: markers only; a closer Git worktree takes precedence even without hg installed.
pub fn hg_root(cwd: &Path) -> Option<PathBuf> {
    let resolved = resolve_path(cwd);
    for folder in resolved.ancestors() {
        if folder.join(".git").exists() {
            break;
        }
        let hg = folder.join(".hg");
        if let Ok(meta) = fs::symlink_metadata(&hg) {
            if meta.is_dir() && !meta.file_type().is_symlink() {
                return Some(folder.to_path_buf());
            }
        }
    }
    None
}

fn error_tail(stderr: &[u8], stdout: &[u8], fallback: &str, trim: bool) -> String {
    let raw = if !stderr.is_empty() {
        String::from_utf8_lossy(stderr).into_owned()
    } else if !stdout.is_empty() {
        String::from_utf8_lossy(stdout).into_owned()
    } else {
        fallback.to_string()
    };
    let text = if trim { raw.trim().to_string() } else { raw };
    let chars: Vec<char> = text.chars().collect();
    chars[chars.len().saturating_sub(4000)..].iter().collect()
}

fn git_branch(cwd: &Path) -> Result<String, String> {
    let prefix: Vec<String> = [
        "git",
        "-c",
        "core.fsmonitor=false",
        "-c",
        "credential.interactive=false",
        "--no-optional-locks",
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "log.showSignature=false",
    ]
    .iter()
    .map(|arg| (*arg).to_string())
    .collect();
    let argv = git_executable::git_command(&prefix, &["branch", "--show-current"]);
    let mut command = Command::new(&argv[0]);
    command
        .args(&argv[1..])
        .current_dir(cwd)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    for (key, _) in std::env::vars_os() {
        if key.to_string_lossy().starts_with("GIT_") {
            command.env_remove(key);
        }
    }
    command.env("GIT_LITERAL_PATHSPECS", "1").env("GIT_TERMINAL_PROMPT", "0");
    let output = match command.output() {
        Ok(output) => output,
        Err(_) => return Err(format!("Could not start {}. Is it installed?", argv[0])),
    };
    if !output.status.success() {
        return Err(error_tail(&output.stderr, &output.stdout, "The operation failed.", false));
    }
    let text = String::from_utf8_lossy(&output.stdout);
    Ok(text.trim_end_matches('\n').to_string())
}

fn hg_branch(root: &Path) -> Result<String, String> {
    let output = Command::new("hg")
        .args(["--noninteractive", "branch"])
        .current_dir(root)
        .env_remove("HGPLAINEXCEPT")
        .env("HGPLAIN", "1")
        .env("HGRCSKIPREPO", "1")
        .env("HGENCODING", "utf-8")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .output()
        .map_err(|_| "Install hg and check PATH. 请安装 Mercurial 并检查 PATH。".to_string())?;
    if !output.status.success() {
        return Err(error_tail(&output.stderr, &output.stdout, "Mercurial failed.", true));
    }
    let text = String::from_utf8_lossy(&output.stdout);
    Ok(text.trim_end_matches('\n').to_string())
}

/// `conversation_branch.current`: the live checkout branch, `""` for a detached Git HEAD, or
/// `None` when no repository marker surrounds the folder.
pub fn current(cwd: &Path) -> Result<Option<String>, String> {
    if let Some(root) = hg_root(cwd) {
        return Ok(Some(hg_branch(&root)?));
    }
    if !cwd.ancestors().any(|folder| folder.join(".git").exists()) {
        return Ok(None);
    }
    Ok(Some(git_branch(cwd)?))
}

/// `conversation_branch.check_flow`: the conversation must stay on the flow's worktree and branch.
pub fn check_flow(flow: &Value, cwd: &Path, name: Option<&str>) -> Result<(), String> {
    let worktree = flow.get("worktree").and_then(Value::as_str).unwrap_or("");
    let cwd_text = cwd.to_string_lossy();
    if cwd_text != worktree {
        return Err(format!(
            "Worktree mismatch. 工作树不一致：流 {worktree}，对话 {cwd_text}。请恢复流绑定的工作树。"
        ));
    }
    let expected = flow.get("branch").and_then(Value::as_str);
    if name != expected {
        let expected_text = expected.filter(|branch| !branch.is_empty()).unwrap_or("Detached HEAD");
        let found = match name {
            None => "未指定",
            Some("") => "Detached HEAD",
            Some(branch) => branch,
        };
        return Err(format!(
            "Branch mismatch. 分支不一致：流 {expected_text}，对话 {found}。请恢复流绑定的分支。"
        ));
    }
    Ok(())
}

/// Inputs to `conversation_branch.check_send` for one controller.
pub struct SendCheck<'a> {
    pub worktree_dir: &'a Path,
    pub session_id: &'a str,
    pub home: &'a Path,
    pub cwd: &'a Path,
    pub session_cwd: &'a Path,
    pub workflow_stage: bool,
    pub flow: Option<&'a Value>,
}

/// `conversation_branch.check_send`: enforce flow binding, open-folder identity and live branch.
pub fn check_send(
    ctx: &SendCheck<'_>,
    current_branch: &mut dyn FnMut(&Path) -> Result<Option<String>, String>,
) -> Result<(), String> {
    let saved = read(ctx.worktree_dir, None)?;
    let loaded_flow = if ctx.flow.is_none() && ctx.workflow_stage {
        Some(conversation_tree::task_flow(ctx.home, ctx.session_id)?)
    } else {
        None
    };
    let flow = ctx.flow.or(loaded_flow.as_ref());
    if let Some(flow) = flow {
        check_flow(flow, ctx.cwd, saved.get("branch").and_then(Value::as_str))?;
    }
    if saved.as_object().is_none_or(|object| object.is_empty()) {
        return Ok(());
    }
    let cwd_text = ctx.cwd.to_string_lossy();
    let session_cwd_text = ctx.session_cwd.to_string_lossy();
    let session_file = read_json_object(&ctx.worktree_dir.join("session.json"));
    let session_file_cwd = session_file.get("cwd").and_then(Value::as_str);
    let saved_cwd = saved.get("cwd").and_then(Value::as_str).unwrap_or("");
    if saved_cwd != cwd_text || cwd_text != session_cwd_text || session_file_cwd != Some(cwd_text.as_ref()) {
        return Err("Working folder changed. Reopen this conversation. 工作目录已变化，请重新打开对话。".to_string());
    }
    let name = saved.get("branch").and_then(Value::as_str).unwrap_or("");
    let actual = current_branch(ctx.cwd).unwrap_or(None);
    if Some(name) != actual.as_deref() {
        let expected = if name.is_empty() { "Detached HEAD" } else { name };
        let found = match actual.as_deref() {
            None => "unknown".to_string(),
            Some("") => "Detached HEAD".to_string(),
            Some(branch) => branch.to_string(),
        };
        if flow.is_some() {
            return Err(format!(
                "Branch mismatch. 分支不一致：流绑定 {expected}，实际 {found}。请恢复流绑定的分支。"
            ));
        }
        return Err(format!(
            "Branch mismatch: expected {expected}, current {found}. Select a branch. \
分支不一致：对话指定 {expected}，实际 {found}。请在输入框下方选择分支后再发送。"
        ));
    }
    Ok(())
}

/// `conversation_branch.preview`: labels only, never evidence of a live checkout or permission to merge.
pub fn preview(folder: &Path, cwd: &Path) -> Result<Option<Value>, String> {
    let saved = match read(folder, Some(cwd)) {
        Ok(saved) => saved,
        Err(_) => return Ok(None),
    };
    if saved.as_object().is_none_or(|object| object.is_empty()) {
        return Ok(None);
    }
    let (root, kind) = if let Some(root) = hg_root(cwd) {
        (root, "hg")
    } else {
        let Some(root) = cwd.ancestors().find(|folder| folder.join(".git").exists()).map(Path::to_path_buf)
        else {
            return Ok(None);
        };
        (root, "git")
    };
    let mut labels = Map::new();
    labels.insert("root".to_string(), json!(root.to_string_lossy()));
    labels.insert("repo".to_string(), json!(true));
    labels.insert("vcs".to_string(), json!(kind));
    labels.insert("branch".to_string(), saved.get("branch").cloned().unwrap_or(Value::Null));
    labels.insert("preview".to_string(), json!(true));
    let preferences = saved.get("merge").cloned().unwrap_or_else(|| json!({}));
    if kind == "git" {
        if let Some(target) = preferences.get("target").and_then(Value::as_str) {
            labels.insert("target".to_string(), json!(target));
        }
    } else {
        let dest = preferences.get("hg");
        let mut target = match dest.and_then(Value::as_object) {
            Some(object) => Some(object.get("branch").cloned().unwrap_or_else(|| json!(""))),
            None => None,
        };
        if let Some(reference) = preferences.get("hgRef").and_then(Value::as_object) {
            target = reference.get("name").cloned();
            if reference.get("kind").and_then(Value::as_str) == Some("bookmark") {
                if let Some(name) = target.as_ref().and_then(Value::as_str) {
                    labels.insert("targetBookmark".to_string(), json!(name));
                }
                let dest_object = dest.and_then(Value::as_object);
                let matched = dest_object.is_some_and(|object| object.get("bookmark") == target.as_ref());
                target = if matched { dest_object.and_then(|object| object.get("branch").cloned()) } else { None };
            }
        } else if let Some(bookmark) = dest.and_then(Value::as_object).and_then(|object| object.get("bookmark")) {
            if let Some(bookmark) = bookmark.as_str() {
                labels.insert("targetBookmark".to_string(), json!(bookmark));
            }
        }
        if let Some(Value::String(target)) = target {
            labels.insert("target".to_string(), json!(target));
        }
    }
    Ok(Some(Value::Object(labels)))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::fs;

    fn write_record(folder: &Path, value: &Value) {
        fs::create_dir_all(folder).unwrap();
        fs::write(folder.join(FILE), serde_json::to_vec(value).unwrap()).unwrap();
    }

    #[test]
    fn read_save_and_merge_preferences_round_trip() {
        let dir = tempfile::tempdir().unwrap();
        let folder = dir.path().join("session");
        fs::create_dir_all(&folder).unwrap();
        assert_eq!(read(&folder, Some(&folder)).unwrap(), json!({}));
        assert_eq!(assigned(&folder, &folder).unwrap(), None);
        assert_eq!(merge_prefs(&folder).unwrap(), json!({}));
        assert_eq!(save_merge(&folder, &json!({"target": "main"})).unwrap_err(), MISSING_ASSIGNMENT);

        let old = folder.join("checkout.json");
        fs::write(&old, "{\"cwd\":\"/old\",\"branch\":\"old\"}").unwrap();
        assert_eq!(read(&folder, Some(&folder)).unwrap(), json!({}));
        save(&folder, &folder, "main", None, None).unwrap();
        assert_eq!(assigned(&folder, &folder).unwrap().as_deref(), Some("main"));
        assert!(old.exists());
        let saved: Value = serde_json::from_str(&fs::read_to_string(folder.join(FILE)).unwrap()).unwrap();
        assert_eq!(saved["cwd"], folder.to_string_lossy().as_ref());
        assert_eq!(saved["branch"], "main");

        save(&folder, &folder, "", None, None).unwrap();
        assert_eq!(assigned(&folder, &folder).unwrap().as_deref(), Some(""));

        save_merge(&folder, &json!({"target": "release"})).unwrap();
        assert_eq!(merge_prefs(&folder).unwrap(), json!({"target": "release"}));
        write_record(
            &folder,
            &json!({
                "cwd": folder.to_string_lossy(),
                "branch": "main",
                "aiCommit": ["root", "main", ""],
                "aiWorktree": ["root", "main", ""],
                "merge": {"target": "release", "hgRef": {"kind": "bookmark", "name": "main"}}
            }),
        );
        save(&folder, &folder, "main", None, Some(&json!({"target": "main"}))).unwrap();
        let saved: Value = serde_json::from_str(&fs::read_to_string(folder.join(FILE)).unwrap()).unwrap();
        assert_eq!(saved["aiCommit"], json!(["root", "main", ""]));
        assert_eq!(saved["merge"]["target"], "main");
        assert_eq!(saved["merge"]["hgRef"]["name"], "main");
        save(&folder, &folder, "topic", None, Some(&json!({"hg": {}}))).unwrap();
        let saved: Value = serde_json::from_str(&fs::read_to_string(folder.join(FILE)).unwrap()).unwrap();
        assert!(saved.get("aiCommit").is_none() && saved.get("aiWorktree").is_none());
        assert_eq!(saved["branch"], "topic");
        assert_eq!(saved["merge"], json!({"target": "main", "hg": {}}));

        let source = dir.path().join("source");
        fs::create_dir_all(&source).unwrap();
        write_record(
            &folder,
            &json!({
                "cwd": source.to_string_lossy(),
                "branch": "dev",
                "aiCommit": ["root", "dev", ""],
                "merge": {"target": "main"}
            }),
        );
        save(&folder, &folder, "chosen", Some(&source), None).unwrap();
        let saved: Value = serde_json::from_str(&fs::read_to_string(folder.join(FILE)).unwrap()).unwrap();
        assert_eq!(saved["cwd"], folder.to_string_lossy().as_ref());
        assert_eq!(saved["branch"], "chosen");
        assert!(saved.get("aiCommit").is_none());
        assert_eq!(saved["merge"]["target"], "main");
        assert_eq!(assigned(&folder, &source).unwrap_err(), INVALID_ASSIGNMENT);
    }

    #[test]
    fn invalid_records_survive_reopen_and_failed_saves() {
        let dir = tempfile::tempdir().unwrap();
        let folder = dir.path().join("session");
        fs::create_dir_all(&folder).unwrap();
        for raw in ["{", "[]", "{}", "{\"cwd\":\"elsewhere\",\"branch\":\"other\"}"] {
            fs::write(folder.join(FILE), raw).unwrap();
            assert_eq!(read(&folder, Some(&folder)).unwrap_err(), INVALID_ASSIGNMENT);
            assert_eq!(assigned(&folder, &folder).unwrap_err(), INVALID_ASSIGNMENT);
            assert!(preview(&folder, &folder).unwrap().is_none());
            assert_eq!(save(&folder, &folder, "main", None, None).unwrap_err(), INVALID_ASSIGNMENT);
            assert_eq!(fs::read_to_string(folder.join(FILE)).unwrap(), raw);
        }
        write_record(&folder, &json!({"cwd": folder.to_string_lossy(), "branch": "main", "merge": []}));
        assert_eq!(read(&folder, None).unwrap_err(), INVALID_ASSIGNMENT);
        write_record(&folder, &json!({"cwd": folder.to_string_lossy(), "branch": 3}));
        assert_eq!(read(&folder, None).unwrap_err(), INVALID_ASSIGNMENT);
        fs::remove_file(folder.join(FILE)).unwrap();
        #[cfg(unix)]
        {
            std::os::unix::fs::symlink(dir.path().join("missing.json"), folder.join(FILE)).unwrap();
            assert_eq!(read(&folder, None).unwrap_err(), INVALID_ASSIGNMENT);
        }
    }

    #[test]
    fn initialize_only_replaces_missing_or_verified_move_assignments() {
        let dir = tempfile::tempdir().unwrap();
        let folder = dir.path().join("session");
        let target = dir.path().join("target");
        fs::create_dir_all(&folder).unwrap();
        fs::create_dir_all(&target).unwrap();
        let mut current = |_cwd: &Path| Ok(Some("topic".to_string()));
        initialize(&folder, &target, None, &mut current).unwrap();
        assert_eq!(assigned(&folder, &target).unwrap().as_deref(), Some("topic"));
        let mut other = |_cwd: &Path| Ok(Some("other".to_string()));
        initialize(&folder, &target, None, &mut other).unwrap();
        assert_eq!(assigned(&folder, &target).unwrap().as_deref(), Some("topic"));
        let fresh = dir.path().join("fresh");
        let source = dir.path().join("source");
        fs::create_dir_all(&fresh).unwrap();
        let mut moved = |_cwd: &Path| Ok(Some("chosen".to_string()));
        initialize(&folder, &fresh, Some(&source), &mut moved).unwrap();
        assert_eq!(assigned(&folder, &target).unwrap().as_deref(), Some("topic"));
        assert_eq!(assigned(&folder, &fresh).unwrap_err(), INVALID_ASSIGNMENT);
        let moved_session = dir.path().join("moved-session");
        fs::create_dir_all(&moved_session).unwrap();
        initialize(&moved_session, &fresh, Some(&source), &mut moved).unwrap();
        assert_eq!(assigned(&moved_session, &fresh).unwrap().as_deref(), Some("chosen"));
        let mut failing = |_cwd: &Path| Err("no git".to_string());
        let failed_session = dir.path().join("failed-session");
        fs::create_dir_all(&failed_session).unwrap();
        initialize(&failed_session, &fresh, None, &mut failing).unwrap();
        assert!(!failed_session.join(FILE).exists());
    }

    #[test]
    fn preview_reports_git_and_hg_targets_from_markers_only() {
        let dir = tempfile::tempdir().unwrap();
        let folder = dir.path().join("session");
        let project = dir.path().join("project");
        let nested = project.join("sub");
        fs::create_dir_all(project.join(".git")).unwrap();
        fs::create_dir_all(&nested).unwrap();
        write_record(&folder, &json!({"cwd": nested.to_string_lossy(), "branch": "topic"}));
        let labels = preview(&folder, &nested).unwrap().unwrap();
        assert_eq!(labels["root"], project.to_string_lossy().as_ref());
        assert_eq!(labels["repo"], true);
        assert_eq!(labels["vcs"], "git");
        assert_eq!(labels["branch"], "topic");
        assert_eq!(labels["preview"], true);
        assert!(labels.get("target").is_none());
        save_merge(&folder, &json!({"target": "release/test"})).unwrap();
        let labels = preview(&folder, &nested).unwrap().unwrap();
        assert_eq!(labels["target"], "release/test");
        let plain = dir.path().join("plain");
        fs::create_dir_all(&plain).unwrap();
        write_record(&folder, &json!({"cwd": plain.to_string_lossy(), "branch": "topic"}));
        assert!(preview(&folder, &plain).unwrap().is_none());
        assert_eq!(current(&plain).unwrap(), None);

        let hg_project = dir.path().join("hg");
        let hg_nested = hg_project.join("sub");
        fs::create_dir_all(hg_project.join(".hg")).unwrap();
        fs::create_dir_all(&hg_nested).unwrap();
        write_record(
            &folder,
            &json!({
                "cwd": hg_nested.to_string_lossy(),
                "branch": "default",
                "merge": {
                    "hgRef": {"kind": "bookmark", "name": "mainline", "path": hg_project.to_string_lossy()},
                    "hg": {"bookmark": "mainline", "branch": "feature"}
                }
            }),
        );
        let labels = preview(&folder, &hg_nested).unwrap().unwrap();
        assert_eq!(labels["root"], hg_project.to_string_lossy().as_ref());
        assert_eq!(labels["vcs"], "hg");
        assert_eq!(labels["targetBookmark"], "mainline");
        assert_eq!(labels["target"], "feature");
        save_merge(
            &folder,
            &json!({
                "hgRef": {"kind": "bookmark", "name": "mainline"},
                "hg": {"bookmark": "other", "branch": "feature"}
            }),
        )
        .unwrap();
        let labels = preview(&folder, &hg_nested).unwrap().unwrap();
        assert_eq!(labels["targetBookmark"], "mainline");
        assert!(labels.get("target").is_none());
        save_merge(&folder, &json!({"hg": {}})).unwrap();
        let labels = preview(&folder, &hg_nested).unwrap().unwrap();
        assert_eq!(labels["target"], "");
        // A closer Git worktree wins over an outer Mercurial marker.
        fs::create_dir_all(hg_project.join(".git")).unwrap();
        let labels = preview(&folder, &hg_nested).unwrap().unwrap();
        assert_eq!(labels["vcs"], "git");
    }

    #[test]
    fn check_flow_and_check_send_match_worktree_and_branch_errors() {
        let flow = json!({"worktree": "/w", "branch": "main", "vcs": "git"});
        assert_eq!(check_flow(&flow, Path::new("/w"), Some("main")), Ok(()));
        assert_eq!(
            check_flow(&flow, Path::new("/x"), Some("main")).unwrap_err(),
            "Worktree mismatch. 工作树不一致：流 /w，对话 /x。请恢复流绑定的工作树。"
        );
        assert_eq!(
            check_flow(&flow, Path::new("/w"), None).unwrap_err(),
            "Branch mismatch. 分支不一致：流 main，对话 未指定。请恢复流绑定的分支。"
        );
        assert_eq!(
            check_flow(&flow, Path::new("/w"), Some("")).unwrap_err(),
            "Branch mismatch. 分支不一致：流 main，对话 Detached HEAD。请恢复流绑定的分支。"
        );
        let detached = json!({"worktree": "/w", "branch": "", "vcs": "git"});
        assert_eq!(check_flow(&detached, Path::new("/w"), Some("")), Ok(()));
        assert_eq!(
            check_flow(&detached, Path::new("/w"), None).unwrap_err(),
            "Branch mismatch. 分支不一致：流 Detached HEAD，对话 未指定。请恢复流绑定的分支。"
        );

        let dir = tempfile::tempdir().unwrap();
        let session = dir.path().join("sid");
        let home = dir.path().join("home");
        let cwd = dir.path().join("work");
        fs::create_dir_all(&session).unwrap();
        fs::create_dir_all(&home).unwrap();
        fs::create_dir_all(&cwd).unwrap();
        let cwd_text = cwd.to_string_lossy().into_owned();
        write_record(&session, &json!({"cwd": cwd_text, "branch": "main"}));
        fs::write(session.join("session.json"), json!({"cwd": cwd_text}).to_string()).unwrap();
        let ctx = SendCheck {
            worktree_dir: &session,
            session_id: "sid",
            home: &home,
            cwd: &cwd,
            session_cwd: &cwd,
            workflow_stage: false,
            flow: None,
        };
        let mut matching = |_cwd: &Path| Ok(Some("main".to_string()));
        assert_eq!(check_send(&ctx, &mut matching), Ok(()));
        let mut other = |_cwd: &Path| Ok(Some("other".to_string()));
        assert_eq!(
            check_send(&ctx, &mut other).unwrap_err(),
            "Branch mismatch: expected main, current other. Select a branch. \
分支不一致：对话指定 main，实际 other。请在输入框下方选择分支后再发送。"
        );
        let mut failed = |_cwd: &Path| Err("git failed".to_string());
        assert!(check_send(&ctx, &mut failed).unwrap_err().contains("current unknown"));
        let mut detached_now = |_cwd: &Path| Ok(Some(String::new()));
        assert!(check_send(&ctx, &mut detached_now).unwrap_err().contains("current Detached HEAD"));

        let different = dir.path().join("different");
        fs::create_dir_all(&different).unwrap();
        let moved = SendCheck { session_cwd: &different, ..ctx };
        assert_eq!(
            check_send(&moved, &mut matching).unwrap_err(),
            "Working folder changed. Reopen this conversation. 工作目录已变化，请重新打开对话。"
        );
        fs::remove_file(session.join(FILE)).unwrap();
        assert_eq!(check_send(&moved, &mut matching), Ok(()));

        write_record(&session, &json!({"cwd": cwd_text, "branch": "main"}));
        let flow = json!({"worktree": cwd_text, "branch": "topic", "vcs": "git"});
        let bound = SendCheck { workflow_stage: true, flow: Some(&flow), ..ctx };
        assert_eq!(
            check_send(&bound, &mut matching).unwrap_err(),
            "Branch mismatch. 分支不一致：流 topic，对话 main。请恢复流绑定的分支。"
        );
        let bound_same = json!({"worktree": cwd_text, "branch": "main", "vcs": "git"});
        let bound = SendCheck { flow: Some(&bound_same), ..ctx };
        assert_eq!(
            check_send(&bound, &mut other).unwrap_err(),
            "Branch mismatch. 分支不一致：流绑定 main，实际 other。请恢复流绑定的分支。"
        );
        let layout = json!({
            "revision": 1,
            "projects": ["/proj"],
            "children": {"": ["empty-f1"], "empty-f1": ["sid"]},
            "promoted": {},
            "empty_nodes": {
                "empty-f1": {
                    "project": "/proj",
                    "title": "",
                    "flow": {"worktree": cwd_text, "branch": "main", "vcs": "git", "order": ["sid"]}
                }
            }
        });
        fs::write(home.join("conversation-tree.json"), layout.to_string()).unwrap();
        let loaded = SendCheck { workflow_stage: true, flow: None, ..ctx };
        assert_eq!(check_send(&loaded, &mut matching), Ok(()));
        assert_eq!(
            check_send(&loaded, &mut other).unwrap_err(),
            "Branch mismatch. 分支不一致：流绑定 main，实际 other。请恢复流绑定的分支。"
        );
        let empty_home = dir.path().join("empty-home");
        let missing = SendCheck { home: &empty_home, workflow_stage: true, flow: None, ..ctx };
        assert_eq!(
            check_send(&missing, &mut matching).unwrap_err(),
            "Cannot find the parent flow. 找不到所属流，请刷新工作流。"
        );
    }
}
