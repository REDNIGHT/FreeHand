//! Task workflow restore checkout checks from `workflow_checkout.py`: restore files recorded by an
//! undo callback, verify a flow's target checkout, and rebind a restored conversation to its flow.

use crate::checkout_draft::STALE;
use crate::conversation_branch;
use crate::git_executable;
use crate::task_store::atomic_write_json;
use serde_json::{Value, json};
use std::collections::BTreeMap;
use std::fs;
use std::io::{ErrorKind, Read};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

pub const TRUST_FIRST: &str = "Trust this project first. 请先信任该项目。";

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WorkflowCheckoutError {
    pub message: String,
    pub status: u16,
}

impl WorkflowCheckoutError {
    fn new(message: impl Into<String>, status: u16) -> Self {
        Self {
            message: message.into(),
            status,
        }
    }

    fn conflict(message: impl Into<String>) -> Self {
        Self::new(message, 409)
    }

    fn forbidden(message: impl Into<String>) -> Self {
        Self::new(message, 403)
    }

    fn control(message: impl Into<String>) -> Self {
        Self::new(message, 409)
    }
}

/// `workbench.read_json`: parse an object, falling back to `{}` on any read or JSON error.
fn read_json_dict(path: &Path) -> Value {
    fs::read_to_string(path)
        .ok()
        .and_then(|text| serde_json::from_str::<Value>(&text).ok())
        .filter(Value::is_object)
        .unwrap_or_else(|| json!({}))
}

/// `workflow_checkout.restore_files`: delete files that were absent or atomically rewrite changed
/// JSON values back to their originals.
pub fn restore_files(files: &BTreeMap<PathBuf, Option<Value>>) -> Result<(), String> {
    for (path, original) in files {
        match original {
            None => match fs::remove_file(path) {
                Ok(()) => {}
                Err(error) if error.kind() == ErrorKind::NotFound => {}
                Err(error) => return Err(error.to_string()),
            },
            Some(original) => {
                if &read_json_dict(path) != original {
                    atomic_write_json(path, original)?;
                }
            }
        }
    }
    Ok(())
}

fn resolve_existing(path: &Path) -> PathBuf {
    fs::canonicalize(path).unwrap_or_else(|_| path.to_path_buf())
}

fn git_identity(folder: &Path) -> Option<(PathBuf, PathBuf)> {
    let output = run_git_read(folder, &["rev-parse", "--show-toplevel", "--git-common-dir"])?;
    let text = String::from_utf8(output).ok()?;
    let lines: Vec<&str> = text.lines().collect();
    if lines.len() != 2 || lines.iter().any(|line| line.is_empty()) {
        return None;
    }
    Some((resolve_existing(&folder.join(lines[0])), resolve_existing(&folder.join(lines[1]))))
}

/// `workbench.same_repository`: both folders share a Git common directory and are distinct
/// top-level checkouts; stale registrations or replaced paths are not authorization.
pub fn same_repository(cwd: &Path, root: &Path) -> bool {
    let Some((source_top, source_common)) = git_identity(cwd) else {
        return false;
    };
    if root == source_top.as_path() {
        return false;
    }
    git_identity(root).is_some_and(|(top, common)| top.as_path() == root && common == source_common)
}

fn git_prefix() -> Vec<String> {
    [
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
    .collect()
}

/// `workbench.git` read used by `same_repository`: isolated `GIT_*` env and a 2 second timeout.
fn run_git_read(cwd: &Path, args: &[&str]) -> Option<Vec<u8>> {
    let argv = git_executable::git_command(&git_prefix(), args);
    let mut command = Command::new(&argv[0]);
    command
        .args(&argv[1..])
        .current_dir(cwd)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    for (key, _) in std::env::vars_os() {
        if key.to_string_lossy().starts_with("GIT_") {
            command.env_remove(key);
        }
    }
    command.env("GIT_LITERAL_PATHSPECS", "1").env("GIT_TERMINAL_PROMPT", "0");
    let mut child = command.spawn().ok()?;
    let stdout = child.stdout.take();
    let reader = std::thread::spawn(move || {
        let mut buffer = Vec::new();
        if let Some(mut pipe) = stdout {
            let _ = pipe.read_to_end(&mut buffer);
        }
        buffer
    });
    let deadline = Instant::now() + Duration::from_secs(2);
    let status = loop {
        match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) => {}
            Err(_) => {
                let _ = child.kill();
                let _ = child.wait();
                let _ = reader.join();
                return None;
            }
        }
        if Instant::now() >= deadline {
            let _ = child.kill();
            let _ = child.wait();
            let _ = reader.join();
            return None;
        }
        std::thread::sleep(Duration::from_millis(5));
    };
    let data = reader.join().ok()?;
    status.success().then_some(data)
}

/// `workflow_checkout.check_target`: the target must be a real, resolved directory; both project
/// and target must be trusted (target may be undecided), and Git targets must share the repository.
pub fn check_target(
    root: &Path,
    target: &Path,
    kind: &str,
    trust: &mut dyn FnMut(&Path) -> Option<bool>,
    same_repository: &mut dyn FnMut(&Path, &Path) -> bool,
) -> Result<(), WorkflowCheckoutError> {
    let resolved = fs::canonicalize(target).ok();
    if resolved.as_deref() != Some(target) || !target.is_dir() {
        return Err(WorkflowCheckoutError::conflict(STALE));
    }
    if trust(root) != Some(true) {
        return Err(WorkflowCheckoutError::forbidden(TRUST_FIRST));
    }
    if trust(target) == Some(false) {
        return Err(WorkflowCheckoutError::forbidden(TRUST_FIRST));
    }
    if kind == "git" && target != root && !same_repository(root, target) {
        return Err(WorkflowCheckoutError::conflict(STALE));
    }
    Ok(())
}

/// External facts used while rebinding a restored conversation (`workflow_checkout.rebind_restored`).
pub struct RebindEnv<'a> {
    pub trust: &'a mut dyn FnMut(&Path) -> Option<bool>,
    pub same_repository: &'a mut dyn FnMut(&Path, &Path) -> bool,
    pub hg_main_root: &'a mut dyn FnMut(&Path) -> Result<PathBuf, String>,
    pub current: &'a mut dyn FnMut(&Path) -> Result<Option<String>, String>,
    pub bind_workdir: &'a mut dyn FnMut(&Path, &Path) -> Result<(), String>,
}

fn project_path(info: &Value) -> Option<&str> {
    let object = info.as_object()?;
    match object.get("project") {
        Some(project) => project.as_str(),
        None => object.get("cwd").and_then(Value::as_str),
    }
}

/// `workflow_checkout.rebind_restored`: after a workflow task restore moves its conversation to
/// the flow's worktree, update the session metadata, bind snapshot workdirs and save `worktree.json`.
/// Returns the undo entry to register with `restore_files` when a previous record existed.
pub fn rebind_restored(
    folder: &Path,
    info: &mut Value,
    config: &mut Value,
    flow: &Value,
    env: &mut RebindEnv<'_>,
) -> Result<Option<BTreeMap<PathBuf, Option<Value>>>, WorkflowCheckoutError> {
    let source = info
        .get("cwd")
        .and_then(Value::as_str)
        .map(PathBuf::from)
        .ok_or_else(|| WorkflowCheckoutError::control("Invalid session cwd."))?;
    let target = flow
        .get("worktree")
        .and_then(Value::as_str)
        .map(PathBuf::from)
        .ok_or_else(|| WorkflowCheckoutError::control("Invalid flow worktree."))?;
    let branch = flow
        .get("branch")
        .and_then(Value::as_str)
        .ok_or_else(|| WorkflowCheckoutError::control("Invalid flow branch."))?;
    let kind = flow
        .get("vcs")
        .and_then(Value::as_str)
        .ok_or_else(|| WorkflowCheckoutError::control("Invalid flow vcs."))?;
    let saved = conversation_branch::read(folder, Some(&source)).map_err(WorkflowCheckoutError::control)?;
    if source == target && saved.get("branch").and_then(Value::as_str) == Some(branch) {
        return Ok(None);
    }
    let root_text = project_path(info).ok_or_else(|| WorkflowCheckoutError::control("Invalid project path."))?;
    let root = PathBuf::from(root_text);
    check_target(&root, &target, kind, env.trust, env.same_repository)?;
    if kind == "hg" {
        let target_main = (env.hg_main_root)(&target).map_err(WorkflowCheckoutError::control)?;
        let root_main = (env.hg_main_root)(&root).map_err(WorkflowCheckoutError::control)?;
        if target_main != root_main {
            return Err(WorkflowCheckoutError::conflict(STALE));
        }
    }
    let current = (env.current)(&target).map_err(WorkflowCheckoutError::control)?;
    conversation_branch::check_flow(flow, &target, current.as_deref()).map_err(WorkflowCheckoutError::control)?;
    (env.bind_workdir)(folder, &source).map_err(WorkflowCheckoutError::control)?;
    let target_text = target.to_string_lossy().into_owned();
    let info_object = info
        .as_object_mut()
        .ok_or_else(|| WorkflowCheckoutError::control("Invalid session metadata."))?;
    info_object.insert("cwd".to_string(), json!(target_text));
    if target == root {
        info_object.remove("worktree");
    } else {
        info_object.insert("worktree".to_string(), json!({"branch": branch, "base": ""}));
    }
    let config_object = config
        .as_object_mut()
        .ok_or_else(|| WorkflowCheckoutError::control("Invalid session config."))?;
    config_object.insert("workdir".to_string(), json!(target_text));
    conversation_branch::save(folder, &target, branch, Some(&source), None)
        .map_err(WorkflowCheckoutError::control)?;
    let original = match &saved {
        value if value.as_object().is_some_and(|object| !object.is_empty()) => Some(value.clone()),
        _ => None,
    };
    let mut undo = BTreeMap::new();
    undo.insert(folder.join(conversation_branch::FILE), original);
    Ok(Some(undo))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;

    #[test]
    fn restore_files_rewrites_changed_json_and_removes_created_files() {
        let dir = tempfile::tempdir().unwrap();
        let changed = dir.path().join("session.json");
        fs::write(&changed, "{\"old\":true}\n").unwrap();
        let same = dir.path().join("same.json");
        fs::write(&same, "{\"same\":true}\n").unwrap();
        let created = dir.path().join("created.json");
        fs::write(&created, "{}\n").unwrap();
        let mut files = BTreeMap::new();
        files.insert(changed.clone(), Some(json!({"new": true})));
        files.insert(same.clone(), Some(json!({"same": true})));
        files.insert(created.clone(), None);
        restore_files(&files).unwrap();
        assert_eq!(read_json_dict(&changed), json!({"new": true}));
        assert_eq!(read_json_dict(&same), json!({"same": true}));
        assert!(!created.exists());
        let mut missing = BTreeMap::new();
        missing.insert(dir.path().join("missing.json"), None);
        restore_files(&missing).unwrap();
    }

    #[test]
    fn check_target_requires_real_resolved_trusted_folders_and_shared_repository() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().join("root");
        let target = dir.path().join("target");
        fs::create_dir_all(&root).unwrap();
        fs::create_dir_all(&target).unwrap();
        let mut trust = |_path: &Path| Some(true);
        let mut same = |_a: &Path, _b: &Path| false;
        assert_eq!(check_target(&root, &root, "git", &mut trust, &mut same), Ok(()));
        assert_eq!(check_target(&root, &target, "git", &mut trust, &mut same).unwrap_err().status, 409);
        assert_eq!(check_target(&root, &target, "hg", &mut trust, &mut same), Ok(()));
        let mut shared = |_a: &Path, _b: &Path| true;
        assert_eq!(check_target(&root, &target, "git", &mut trust, &mut shared), Ok(()));

        let mut untrusted = |path: &Path| (path == root).then_some(false);
        let error = check_target(&root, &target, "git", &mut untrusted, &mut shared).unwrap_err();
        assert_eq!((error.message.as_str(), error.status), (TRUST_FIRST, 403));
        let mut target_untrusted = |path: &Path| (path == root).then_some(true).or(Some(false));
        assert_eq!(check_target(&root, &target, "git", &mut target_untrusted, &mut shared).unwrap_err().status, 403);
        let mut undecided = |path: &Path| (path == root).then_some(true);
        assert_eq!(check_target(&root, &target, "git", &mut undecided, &mut shared), Ok(()));

        let file = dir.path().join("file");
        fs::write(&file, "x").unwrap();
        let error = check_target(&root, &file, "git", &mut trust, &mut shared).unwrap_err();
        assert_eq!((error.message.as_str(), error.status), (STALE, 409));
        #[cfg(unix)]
        {
            let link = dir.path().join("link");
            std::os::unix::fs::symlink(&target, &link).unwrap();
            let error = check_target(&root, &link, "git", &mut trust, &mut shared).unwrap_err();
            assert_eq!((error.message.as_str(), error.status), (STALE, 409));
        }
    }

    #[test]
    fn rebind_restored_updates_metadata_flow_and_returns_undo_entry() {
        let dir = tempfile::tempdir().unwrap();
        let folder = dir.path().join("session");
        let source = dir.path().join("source");
        let root = dir.path().join("root");
        let target = dir.path().join("root-worktree");
        for path in [&folder, &source, &root, &target] {
            fs::create_dir_all(path).unwrap();
        }
        let source_text = source.to_string_lossy().into_owned();
        fs::write(
            folder.join(conversation_branch::FILE),
            json!({"cwd": source_text, "branch": "feature", "aiCommit": ["root", "feature", ""]}).to_string(),
        )
        .unwrap();
        let mut info = json!({"project": root.to_string_lossy(), "cwd": source_text, "worktree": {"branch": "old"}});
        let mut config = json!({"workdir": source_text});
        let flow = json!({"worktree": target.to_string_lossy(), "branch": "feature", "vcs": "git"});
        let bound = RefCell::new(Vec::new());
        let mut trust = |_path: &Path| Some(true);
        let mut same = |_a: &Path, _b: &Path| true;
        let mut hg = |_path: &Path| Ok(PathBuf::new());
        let mut current = |_path: &Path| Ok(Some("feature".to_string()));
        let mut bind = |folder: &Path, source: &Path| {
            bound.borrow_mut().push((folder.to_path_buf(), source.to_path_buf()));
            Ok(())
        };
        let mut env = RebindEnv {
            trust: &mut trust,
            same_repository: &mut same,
            hg_main_root: &mut hg,
            current: &mut current,
            bind_workdir: &mut bind,
        };
        let undo = rebind_restored(&folder, &mut info, &mut config, &flow, &mut env).unwrap().unwrap();
        assert_eq!(bound.borrow().as_slice(), &[(folder.clone(), source.clone())]);
        assert_eq!(info["cwd"], target.to_string_lossy().as_ref());
        assert_eq!(info["worktree"], json!({"branch": "feature", "base": ""}));
        assert_eq!(config["workdir"], target.to_string_lossy().as_ref());
        let saved = conversation_branch::read(&folder, Some(&target)).unwrap();
        assert_eq!(saved["cwd"], target.to_string_lossy().as_ref());
        assert_eq!(saved["branch"], "feature");
        assert!(saved.get("aiCommit").is_none());
        assert_eq!(
            undo.get(&folder.join(conversation_branch::FILE)).unwrap().as_ref().unwrap()["cwd"],
            source.to_string_lossy().as_ref()
        );

        let mut current_same = |_path: &Path| Ok(Some("feature".to_string()));
        let mut trust2 = |_path: &Path| Some(true);
        let mut same2 = |_a: &Path, _b: &Path| true;
        let mut hg2 = |_path: &Path| Ok(PathBuf::new());
        let mut bind2 = |_folder: &Path, _source: &Path| unreachable!();
        let mut env2 = RebindEnv {
            trust: &mut trust2,
            same_repository: &mut same2,
            hg_main_root: &mut hg2,
            current: &mut current_same,
            bind_workdir: &mut bind2,
        };
        let mut info2 = json!({"project": root.to_string_lossy(), "cwd": target.to_string_lossy()});
        let mut config2 = json!({"workdir": target.to_string_lossy()});
        assert_eq!(rebind_restored(&folder, &mut info2, &mut config2, &flow, &mut env2).unwrap(), None);
    }

    #[test]
    fn rebind_restored_checks_flow_branch_and_hg_main_root_before_mutating() {
        let dir = tempfile::tempdir().unwrap();
        let folder = dir.path().join("session");
        let source = dir.path().join("source");
        let root = dir.path().join("root");
        let target = dir.path().join("target");
        for path in [&folder, &source, &root, &target] {
            fs::create_dir_all(path).unwrap();
        }
        let flow = json!({"worktree": target.to_string_lossy(), "branch": "feature", "vcs": "git"});
        let mut info = json!({"cwd": source.to_string_lossy()});
        let mut config = json!({"workdir": source.to_string_lossy()});
        let mut trust = |_path: &Path| Some(true);
        let mut same = |_a: &Path, _b: &Path| true;
        let mut hg = |path: &Path| Ok(if path == target { PathBuf::from("/a") } else { PathBuf::from("/b") });
        let mut wrong = |_path: &Path| Ok(Some("main".to_string()));
        let mut bind = |_folder: &Path, _source: &Path| unreachable!();
        let mut env = RebindEnv {
            trust: &mut trust,
            same_repository: &mut same,
            hg_main_root: &mut hg,
            current: &mut wrong,
            bind_workdir: &mut bind,
        };
        let error = rebind_restored(&folder, &mut info, &mut config, &flow, &mut env).unwrap_err();
        assert!(error.message.contains("Branch mismatch"));
        assert_eq!(info["cwd"], source.to_string_lossy().as_ref());
        assert_eq!(config["workdir"], source.to_string_lossy().as_ref());

        let hg_flow = json!({"worktree": target.to_string_lossy(), "branch": "feature", "vcs": "hg"});
        let mut trust_hg = |_path: &Path| Some(true);
        let mut same_hg = |_a: &Path, _b: &Path| false;
        let mut main = |path: &Path| Ok(if path == target { PathBuf::from("/a") } else { PathBuf::from("/b") });
        let mut current = |_path: &Path| Ok(Some("feature".to_string()));
        let mut bind_hg = |_folder: &Path, _source: &Path| unreachable!();
        let mut env_hg = RebindEnv {
            trust: &mut trust_hg,
            same_repository: &mut same_hg,
            hg_main_root: &mut main,
            current: &mut current,
            bind_workdir: &mut bind_hg,
        };
        let error = rebind_restored(&folder, &mut info, &mut config, &hg_flow, &mut env_hg).unwrap_err();
        assert_eq!((error.message.as_str(), error.status), (STALE, 409));
    }
}
