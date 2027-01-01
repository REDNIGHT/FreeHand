//! Pure models for the remaining P2-3 desktop/server compatibility details:
//! local-file path and editor guards, Git capability probes, workbench task/usage/activity cache
//! rules, project-skill operation guards, and small `app.js` state/copy/search decisions.

use serde_json::{Map, Value, json};

pub const NOT_LOCAL_PATH: &str = "That is not a local file path.";

/// `server.py::linked_file` path syntax check before `session.local_path`/filesystem resolution.
/// `unquoted` is the percent-decoded path (the caller then resolves it like `local_path`).
pub fn linked_file_raw_path(raw: &str, windows: bool) -> Result<String, &'static str> {
    let invalid = || NOT_LOCAL_PATH;
    if raw.is_empty() || raw.chars().any(|c| (c as u32) < 32) {
        return Err(invalid());
    }
    let mut value = raw.to_string();
    if value.to_ascii_lowercase().starts_with("file:") {
        let rest = &value[5..];
        let (authority, path) = if let Some(after) = rest.strip_prefix("//") {
            match after.split_once('/') {
                Some((authority, tail)) => (authority.to_string(), format!("/{tail}")),
                None => (after.to_string(), String::new()),
            }
        } else {
            (String::new(), rest.to_string())
        };
        if !(authority.is_empty() || authority == "localhost") || !path.starts_with('/') {
            return Err(invalid());
        }
        value = path;
        if windows {
            let bytes = value.as_bytes();
            if bytes.len() >= 4 && bytes[0] == b'/' && bytes[1].is_ascii_alphabetic() && bytes[2] == b':'
                && bytes[3] == b'/'
            {
                value = value[1..].to_string();
            }
        }
    } else {
        let scheme_end = value.find(':');
        if let Some(colon) = scheme_end {
            let scheme = &value[..colon];
            let mut chars = scheme.chars();
            let scheme_ok = chars.next().is_some_and(|c| c.is_ascii_alphabetic())
                && chars.all(|c| c.is_ascii_alphanumeric() || matches!(c, '+' | '.' | '-'));
            let drive = windows
                && scheme.len() == 1
                && value.as_bytes().get(colon + 1).is_some_and(|c| *c == b'/' || *c == b'\\');
            if scheme_ok && !drive {
                return Err(invalid());
            }
        }
    }
    let value = percent_decode(&value);
    if value.starts_with("//") || value.starts_with('\\') || value.chars().any(|c| (c as u32) < 32) {
        return Err(invalid());
    }
    Ok(value)
}

fn percent_decode(text: &str) -> String {
    let bytes = text.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut index = 0;
    while index < bytes.len() {
        if bytes[index] == b'%' && index + 2 < bytes.len() {
            let hi = (bytes[index + 1] as char).to_digit(16);
            let lo = (bytes[index + 2] as char).to_digit(16);
            if let (Some(hi), Some(lo)) = (hi, lo) {
                out.push((hi * 16 + lo) as u8);
                index += 3;
                continue;
            }
        }
        out.push(bytes[index]);
        index += 1;
    }
    String::from_utf8_lossy(&out).into_owned()
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FileActionError {
    pub message: &'static str,
    pub status: u16,
}

const fn file_err(message: &'static str, status: u16) -> FileActionError {
    FileActionError { message, status }
}

pub const OPEN_FILE_UNSUPPORTED: &str =
    "This type of file is not opened automatically. Use Show in folder or Download instead.";
pub const PREVIEW_FILE_UNSUPPORTED: &str = "Preview is available for PDFs and images on macOS.";
pub const BROWSER_FILE_UNSUPPORTED: &str = "Open in browser is available for HTML pages.";
pub const EDITOR_FILE_UNSUPPORTED: &str = "Choose a supported editor and a text or code file.";

/// `linked_file_action` validation before spawning anything.
pub fn linked_file_action_guard(
    action: &str,
    can_open: bool,
    can_preview: bool,
    can_browse: bool,
    browser_url: &str,
    can_edit: bool,
) -> Result<(), FileActionError> {
    if !matches!(action, "open" | "preview" | "browser" | "editor") {
        return Err(file_err("Unknown file action.", 400));
    }
    if action == "open" && !can_open {
        return Err(file_err(OPEN_FILE_UNSUPPORTED, 415));
    }
    if action == "preview" && !can_preview {
        return Err(file_err(PREVIEW_FILE_UNSUPPORTED, 415));
    }
    if action == "browser" && (!can_browse || browser_url.is_empty()) {
        return Err(file_err(BROWSER_FILE_UNSUPPORTED, 415));
    }
    if action == "editor" && !can_edit {
        return Err(file_err(EDITOR_FILE_UNSUPPORTED, 415));
    }
    Ok(())
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum FileCommand {
    Args(Vec<String>),
    /// Windows Explorer reads one `explorer.exe /select,"..."` command line.
    WindowsExplorer(String),
}

/// `run_file_command` argv for the supported platforms. Editor executables are mapped from the
/// allowlist, never taken from the request field.
pub fn file_command(
    path: &str,
    action: &str,
    browser_url: &str,
    editor: &str,
    platform: &str,
) -> Result<FileCommand, FileActionError> {
    let target = if action == "browser" { browser_url } else { path };
    if action == "editor" {
        let (program, app) = match editor {
            "code" => ("code", "Visual Studio Code"),
            "cursor" => ("cursor", "Cursor"),
            "windsurf" => ("windsurf", "Windsurf"),
            "zed" => ("zed", "Zed"),
            _ => return Err(file_err(EDITOR_FILE_UNSUPPORTED, 415)),
        };
        return Ok(match platform {
            "darwin" => FileCommand::Args(vec![
                "/usr/bin/open".into(),
                "-a".into(),
                app.into(),
                path.into(),
            ]),
            _ => FileCommand::Args(vec![program.into(), path.into()]),
        });
    }
    if platform == "darwin" {
        let mut args = vec!["/usr/bin/open".to_string()];
        match action {
            "reveal" => args.push("-R".into()),
            "preview" => {
                args.push("-a".into());
                args.push("Preview".into());
            }
            _ => {}
        }
        args.push(target.into());
        return Ok(FileCommand::Args(args));
    }
    if platform == "win32" {
        return Ok(FileCommand::WindowsExplorer(format!("explorer.exe /select,\"{path}\"")));
    }
    if action == "reveal" {
        let parent = std::path::Path::new(path)
            .parent()
            .map(|p| p.to_string_lossy().into_owned())
            .filter(|p| !p.is_empty())
            .unwrap_or_else(|| path.to_string());
        return Ok(FileCommand::Args(vec!["xdg-open".into(), parent]));
    }
    Ok(FileCommand::Args(vec!["xdg-open".into(), target.into()]))
}

// ---- Git capability probes ----

pub const WORKTREE_LIST: [&str; 4] = ["worktree", "list", "--porcelain", "-z"];
pub const FILTERED_LOG: [&str; 4] = ["log", "--since-as-filter=@1", "--branches", "--"];
pub const SNAPSHOT_ADD: [&str; 4] = ["add", "-A", "--pathspec-from-file=-", "--pathspec-file-nul"];
pub const INITIAL_BRANCH: [&str; 4] = ["init", "--template=", "--initial-branch=main", "project"];
pub const MAINLINE_FETCH: [&str; 5] =
    ["fetch", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head", "--refmap="];
pub const FETCH_PROBE: [&str; 9] = [
    "fetch",
    "--no-tags",
    "--no-recurse-submodules",
    "--no-write-fetch-head",
    "--refmap=",
    "--dry-run",
    "--",
    ".",
    "refs/heads/*:refs/remotes/probe/*",
];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum GitProbe {
    WorktreeList,
    FilteredLog,
    SnapshotAdd,
    InitialBranch,
    FetchProbe,
}

/// Which capability probe `git_command` selects on macOS for the supplied Git arguments.
pub fn git_probe_for_args(args: &[&str]) -> Option<GitProbe> {
    if args.first() == Some(&"worktree") {
        return Some(GitProbe::WorktreeList);
    }
    if args.first() == Some(&"log") && args.iter().any(|arg| arg.starts_with("--since-as-filter=")) {
        return Some(GitProbe::FilteredLog);
    }
    if args.len() >= SNAPSHOT_ADD.len() && args[args.len() - SNAPSHOT_ADD.len()..] == SNAPSHOT_ADD {
        return Some(GitProbe::SnapshotAdd);
    }
    if args.first() == Some(&"init") && args.iter().any(|arg| arg.starts_with("--initial-branch=")) {
        return Some(GitProbe::InitialBranch);
    }
    if args.len() >= MAINLINE_FETCH.len() && args[..MAINLINE_FETCH.len()] == MAINLINE_FETCH {
        return Some(GitProbe::FetchProbe);
    }
    None
}

pub fn git_probe_argv(probe: GitProbe) -> Vec<&'static str> {
    match probe {
        GitProbe::WorktreeList => WORKTREE_LIST.to_vec(),
        GitProbe::FilteredLog => FILTERED_LOG.to_vec(),
        GitProbe::SnapshotAdd => SNAPSHOT_ADD.to_vec(),
        GitProbe::InitialBranch => INITIAL_BRANCH.to_vec(),
        GitProbe::FetchProbe => FETCH_PROBE.to_vec(),
    }
}

pub fn git_unsupported_option(option: &str) -> String {
    format!(
        "Git does not support {option}. Upgrade Git or check Freehand's PATH, then restart Freehand. \
         当前 Git 不支持该参数。请升级 Git 或检查 Freehand 的 PATH，然后重启 Freehand。"
    )
}

pub const GIT_FETCH_OPTIONS_ERROR: &str =
    "Git does not support the required fetch options (--no-write-fetch-head, --refmap=). \
     Upgrade Git or check Freehand's PATH, then restart Freehand. \
     Git 不支持所需的拉取参数。请升级 Git 或检查 Freehand 的 PATH，然后重启 Freehand。";

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct GitRunError {
    pub message: String,
    pub status: u16,
    pub code: Option<&'static str>,
}

/// `workbench.run` return-code-129 diagnostics for unsupported Git options.
pub fn git_run_129_error(args: &[String]) -> Option<GitRunError> {
    let has = |needle: &str| args.iter().any(|arg| arg == needle);
    if has("init") && args.iter().any(|arg| arg.starts_with("--initial-branch=")) {
        return Some(GitRunError {
            message: git_unsupported_option("git init --initial-branch"),
            status: 409,
            code: None,
        });
    }
    if MAINLINE_FETCH.iter().all(|item| args.iter().any(|arg| arg == item)) {
        return Some(GitRunError {
            message: GIT_FETCH_OPTIONS_ERROR.to_string(),
            status: 409,
            code: Some("git_fetch_options"),
        });
    }
    None
}

// ---- workbench tasks / usage / activity cache ----

#[derive(Debug, Clone, Default)]
pub struct ActivityDetailsCache {
    stamp: Option<(Option<String>, Option<String>)>,
    entry: Option<Value>,
}

impl ActivityDetailsCache {
    /// Cache only the fields a card uses, keyed by the (config.json, workbench.json) file stamps.
    pub fn get_or_compute(
        &mut self,
        config_stamp: Option<String>,
        ended_stamp: Option<String>,
        compute: impl FnOnce() -> Value,
    ) -> (Value, bool) {
        let stamp = (config_stamp, ended_stamp);
        if self.stamp.as_ref() == Some(&stamp) {
            if let Some(entry) = &self.entry {
                return (entry.clone(), true);
            }
        }
        let entry = compute();
        self.stamp = Some(stamp);
        self.entry = Some(entry.clone());
        (entry, false)
    }

    pub fn clear(&mut self) {
        self.stamp = None;
        self.entry = None;
    }
}

/// Build the cached fields for `_activity_details`: model from config.json, outcome/summary from
/// `.state/workbench.json`. Never retains the whole config.
pub fn activity_details_entry(config: &Value, ended: &Value) -> Value {
    json!({
        "model": config.get("model").and_then(Value::as_str).unwrap_or(""),
        "outcome": ended.get("outcome").cloned().unwrap_or(Value::Null),
        "summary": ended.get("summary").cloned().unwrap_or(Value::Null),
    })
}

/// `workbench.tasks` filters sessions before resolving titles: interactive only and not in an
/// unloaded project.
pub fn task_session_included(interactive: bool, project_unloaded: bool) -> bool {
    interactive && !project_unloaded
}

/// Per-row status/summary resolution shared by `tasks` and `usage`.
pub fn activity_row_state(
    busy: bool,
    meta_status: Option<&str>,
    outcome: Option<&str>,
    summary: Option<&str>,
) -> (String, String) {
    let state = if let Some(outcome) = outcome.filter(|s| !s.is_empty()) {
        outcome.to_string()
    } else if !busy && meta_status == Some("running") {
        "interrupted".to_string()
    } else {
        meta_status.unwrap_or("").to_string()
    };
    let summary = if outcome == Some(state.as_str()) {
        summary.unwrap_or("").to_string()
    } else {
        String::new()
    };
    (state, summary)
}

/// Usage-only fields (`tasks` does not attach these). `plan` is true when the service is a plan
/// service; callers pass that decision in.
pub fn usage_row_fields(meta: &Value, config: &Value, service: &str, plan: bool) -> Map<String, Value> {
    let mut out = Map::new();
    out.insert("cost".into(), meta.get("cost_usd").cloned().unwrap_or(json!(0)));
    out.insert("cost_known".into(), meta.get("cost_known").cloned().unwrap_or(json!(true)));
    out.insert("model".into(), config.get("model").cloned().unwrap_or(json!("")));
    out.insert("service".into(), json!(service));
    out.insert("plan".into(), json!(plan));
    out.insert("input".into(), meta.get("input_tokens").cloned().unwrap_or(json!(0)));
    out.insert("output".into(), meta.get("output_tokens").cloned().unwrap_or(json!(0)));
    out
}

// ---- gitflow push_plan / default remote ----

pub fn git_push_plan_explicit_upstream(
    branch: &str,
    remotes: &[String],
    upstream: Option<&str>,
    valid_remote_name: impl Fn(&str, &[String]) -> bool,
) -> Result<(String, String, String, bool), FileActionError> {
    if branch.is_empty() {
        return Err(file_err("Switch to a branch before pushing.", 400));
    }
    if remotes.is_empty() {
        return Err(file_err("Add a remote in the Git panel before pushing.", 400));
    }
    let upstream = upstream.unwrap_or("");
    if !valid_remote_name(upstream, remotes) {
        return Err(file_err("Invalid remote name.", 400));
    }
    Ok((branch.to_string(), upstream.to_string(), branch.to_string(), true))
}

/// Tracking branch push plan: only switch tracking on when the target name differs from the current
/// upstream merge and the remote matches the branch's configured remote.
pub fn git_push_tracking(
    into: &str,
    branch: &str,
    merge: Option<&str>,
    target_full_ref: &str,
    target_remote: &str,
    branch_remote: Option<&str>,
) -> bool {
    into == branch && merge != Some(target_full_ref) && Some(target_remote) == branch_remote
}

/// Newly selected upstream without an existing tracking ref: track only when push and pull target
/// the same remote and there is no configured branch remote to preserve.
pub fn git_push_new_upstream_tracks(remote: &str, pull: &str, branch_remote: Option<&str>) -> bool {
    remote == pull && branch_remote.is_none()
}

/// Git summary: with no upstream, choose the default remote from `remote_choices.git_targets`.
pub fn git_summary_remote(
    upstream: Option<&str>,
    branch: &str,
    remotes: &[String],
    default_target: Option<&str>,
) -> String {
    if let Some(upstream) = upstream.filter(|u| !u.is_empty()) {
        return upstream.split('/').next().unwrap_or("").to_string();
    }
    if !branch.is_empty() && !remotes.is_empty() {
        return default_target.unwrap_or("").to_string();
    }
    String::new()
}

// ---- project skills operate guards ----

pub const SKILL_CHANGED: &str =
    "Skill changed. Refresh project skills. 技能已变化，请刷新项目技能。";
pub const SKILL_TRUST_FIRST: &str = "Trust this project first. 请先信任该项目。";
pub const SKILL_CHOOSE: &str = "Choose a project skill.";
pub const SKILL_CONFIRM_DELETE: &str = "Confirm moving the skill folder to the system Trash.";
pub const SKILL_CHOOSE_INVOCATION: &str = "Choose whether to allow model invocation.";
pub const SKILL_UNKNOWN: &str = "Unknown project skill operation.";
pub const SKILL_COPY_FAILED: &str = "Cannot copy the skill folder. 无法复制技能文件夹。";
pub const SKILL_TRASH_FAILED: &str = "Cannot move skill to Trash. 无法将技能移到系统废纸篓。";
pub const SKILL_INCOMPLETE_HEADER: &str = "Incomplete SKILL.md header. 技能文件头不完整。";
pub const SKILL_BAD_HEADER: &str = "Cannot update this SKILL.md header. 无法更新技能文件头。";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SkillOperation {
    Open,
    Copy,
    Delete,
    Invocation,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SkillGuardError {
    pub message: &'static str,
    pub status: u16,
}

/// `project_skills.operate` checks before touching the file: trust, skill name/path/version match,
/// delete confirmation, boolean invocation switch, and known operation. `reopen_changed` mirrors
/// the second `_version(path) == skill.version` check after rewriting the header.
pub fn project_skill_operate_guard(
    trusted: bool,
    data: &Value,
    skill_path: Option<&str>,
    skill_version: Option<&str>,
    reopen_changed: bool,
) -> Result<SkillOperation, SkillGuardError> {
    let fail = |message, status| Err(SkillGuardError { message, status });
    if !trusted {
        return fail(SKILL_TRUST_FIRST, 409);
    }
    let Some(name) = data.get("name").and_then(Value::as_str) else {
        return fail(SKILL_CHOOSE, 400);
    };
    let _ = name;
    let path_match = skill_path.is_some()
        && data.get("path").and_then(Value::as_str) == skill_path
        && data.get("version").and_then(Value::as_str) == skill_version;
    if !path_match {
        return fail(SKILL_CHANGED, 409);
    }
    let action = data.get("action").and_then(Value::as_str).unwrap_or("");
    let operation = match action {
        "open" => SkillOperation::Open,
        "copy" => SkillOperation::Copy,
        "delete" => {
            if data.get("confirm") != Some(&Value::Bool(true)) {
                return fail(SKILL_CONFIRM_DELETE, 400);
            }
            SkillOperation::Delete
        }
        "invocation" => {
            if !data.get("enabled").is_some_and(Value::is_boolean) {
                return fail(SKILL_CHOOSE_INVOCATION, 400);
            }
            SkillOperation::Invocation
        }
        _ => return fail(SKILL_UNKNOWN, 400),
    };
    if operation == SkillOperation::Invocation && reopen_changed {
        return fail(SKILL_CHANGED, 409);
    }
    Ok(operation)
}

/// Result for `copy` failure: Python catches OSError/SubprocessError and returns 409.
pub fn project_skill_failure(operation: SkillOperation, failed: bool) -> Option<SkillGuardError> {
    if !failed {
        return None;
    }
    match operation {
        SkillOperation::Copy => Some(SkillGuardError { message: SKILL_COPY_FAILED, status: 409 }),
        SkillOperation::Delete => Some(SkillGuardError { message: SKILL_TRASH_FAILED, status: 409 }),
        SkillOperation::Open | SkillOperation::Invocation => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn linked_file_path_and_editor_commands_match_server_rules() {
        assert_eq!(linked_file_raw_path("/tmp/a%20b.txt", false).as_deref(), Ok("/tmp/a b.txt"));
        assert_eq!(linked_file_raw_path("file://localhost/tmp/x", true), Ok("/tmp/x".into()));
        assert_eq!(linked_file_raw_path("file://host/tmp/x", false), Err(NOT_LOCAL_PATH));
        assert_eq!(linked_file_raw_path("https://example.com/x", false), Err(NOT_LOCAL_PATH));
        assert_eq!(linked_file_raw_path("", false), Err(NOT_LOCAL_PATH));
        assert_eq!(linked_file_raw_path("//server/share", false), Err(NOT_LOCAL_PATH));
        assert_eq!(linked_file_raw_path("C:/x", true), Ok("C:/x".into()));
        assert_eq!(linked_file_raw_path("C:/x", false), Err(NOT_LOCAL_PATH));
        assert_eq!(
            file_command("/p/a.txt", "editor", "", "code", "darwin"),
            Ok(FileCommand::Args(vec![
                "/usr/bin/open".into(), "-a".into(), "Visual Studio Code".into(), "/p/a.txt".into()
            ]))
        );
        assert_eq!(
            file_command("/p/a.txt", "editor", "", "zed", "linux"),
            Ok(FileCommand::Args(vec!["zed".into(), "/p/a.txt".into()]))
        );
        assert_eq!(
            file_command("/p/a.txt", "editor", "", "vim", "linux"),
            Err(FileActionError { message: EDITOR_FILE_UNSUPPORTED, status: 415 })
        );
        assert_eq!(
            file_command("/p/a.txt", "reveal", "", "code", "darwin"),
            Ok(FileCommand::Args(vec!["/usr/bin/open".into(), "-R".into(), "/p/a.txt".into()]))
        );
        assert_eq!(
            file_command("/p/a.pdf", "preview", "", "code", "darwin"),
            Ok(FileCommand::Args(vec![
                "/usr/bin/open".into(), "-a".into(), "Preview".into(), "/p/a.pdf".into()
            ]))
        );
        assert_eq!(
            file_command("/p/a.txt", "reveal", "", "code", "linux"),
            Ok(FileCommand::Args(vec!["xdg-open".into(), "/p".into()]))
        );
        assert_eq!(
            file_command("/p/a.txt", "open", "", "code", "win32"),
            Ok(FileCommand::WindowsExplorer("explorer.exe /select,\"/p/a.txt\"".into()))
        );
        assert!(linked_file_action_guard("open", false, true, true, "u", true).is_err());
        assert_eq!(linked_file_action_guard("bogus", true, true, true, "u", true).unwrap_err().status, 400);
        assert!(linked_file_action_guard("preview", true, false, true, "", true).is_err());
        assert!(linked_file_action_guard("browser", true, true, true, "", true).is_err());
        assert!(linked_file_action_guard("editor", true, true, true, "", true).is_ok());
    }

    #[test]
    fn git_probe_and_129_diagnostics_match_git_executable() {
        assert_eq!(git_probe_for_args(&["worktree", "list"]), Some(GitProbe::WorktreeList));
        assert_eq!(
            git_probe_for_args(&["log", "--since-as-filter=@1", "--branches", "--"]),
            Some(GitProbe::FilteredLog)
        );
        assert_eq!(
            git_probe_for_args(&["add", "-A", "--pathspec-from-file=-", "--pathspec-file-nul"]),
            Some(GitProbe::SnapshotAdd)
        );
        assert_eq!(
            git_probe_for_args(&["init", "--template=", "--initial-branch=main", "project"]),
            Some(GitProbe::InitialBranch)
        );
        assert_eq!(
            git_probe_for_args(&[
                "fetch", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head", "--refmap=",
                "--", "x",
            ]),
            Some(GitProbe::FetchProbe)
        );
        assert_eq!(git_probe_for_args(&["status"]), None);
        assert_eq!(git_probe_argv(GitProbe::SnapshotAdd), SNAPSHOT_ADD.to_vec());
        assert_eq!(git_probe_argv(GitProbe::FetchProbe).len(), 9);
        assert!(git_unsupported_option("git init --initial-branch").contains("Git does not support"));
        let args: Vec<String> = INITIAL_BRANCH.iter().map(|s| s.to_string()).collect();
        let init = git_run_129_error(&args).unwrap();
        assert!(init.message.contains("git init --initial-branch"));
        assert_eq!(init.status, 409);
        let fetch: Vec<String> = FETCH_PROBE.iter().map(|s| s.to_string()).collect();
        let err = git_run_129_error(&fetch).unwrap();
        assert_eq!(err.code, Some("git_fetch_options"));
        assert_eq!(err.status, 409);
        assert!(git_run_129_error(&["status".to_string()]).is_none());
    }

    #[test]
    fn activity_cache_tasks_usage_and_push_plan_rules() {
        let mut cache = ActivityDetailsCache::default();
        let (entry, hit) = cache.get_or_compute(
            Some("c1".into()),
            Some("e1".into()),
            || activity_details_entry(&json!({"model": "gpt", "secret": 1}), &json!({"outcome": "ok", "summary": "s"})),
        );
        assert!(!hit);
        assert_eq!(entry["model"], "gpt");
        assert!(entry.get("secret").is_none());
        let (_, hit2) = cache.get_or_compute(Some("c1".into()), Some("e1".into()), || json!({}));
        assert!(hit2);
        let (_, hit3) = cache.get_or_compute(Some("c2".into()), Some("e1".into()), || json!({"x": 1}));
        assert!(!hit3);
        assert!(task_session_included(true, false));
        assert!(!task_session_included(false, false));
        assert!(!task_session_included(true, true));
        assert_eq!(
            activity_row_state(false, Some("running"), None, None),
            ("interrupted".into(), "".into())
        );
        assert_eq!(
            activity_row_state(false, Some("running"), Some("failed"), Some("bad")),
            ("failed".into(), "bad".into())
        );
        assert_eq!(activity_row_state(true, Some("running"), None, None).0, "running");
        let usage = usage_row_fields(
            &json!({"cost_usd": 0.5, "input_tokens": 3}),
            &json!({"model": "m"}),
            "svc",
            true,
        );
        assert_eq!(usage["cost"], 0.5);
        assert_eq!(usage["cost_known"], true);
        assert_eq!(usage["input"], 3);
        assert_eq!(usage["output"], 0);
        assert_eq!(usage["plan"], true);
        assert_eq!(usage["service"], "svc");
        let remotes = vec!["origin".to_string(), "fork".to_string()];
        let valid = |name: &str, remotes: &[String]| remotes.iter().any(|r| r == name);
        assert_eq!(
            git_push_plan_explicit_upstream("feat", &remotes, Some("fork"), valid),
            Ok(("feat".into(), "fork".into(), "feat".into(), true))
        );
        assert_eq!(
            git_push_plan_explicit_upstream("", &remotes, None, valid).unwrap_err().message,
            "Switch to a branch before pushing."
        );
        assert_eq!(
            git_push_plan_explicit_upstream("feat", &[], None, valid).unwrap_err().message,
            "Add a remote in the Git panel before pushing."
        );
        assert!(git_push_plan_explicit_upstream("feat", &remotes, Some("missing"), valid).is_err());
        assert!(git_push_tracking("feat", "feat", Some("refs/heads/old"), "refs/heads/feat", "origin", Some("origin")));
        assert!(!git_push_tracking(
            "feat", "feat", Some("refs/heads/feat"), "refs/heads/feat", "origin", Some("origin")
        ));
        assert!(!git_push_tracking("other", "feat", None, "refs/heads/other", "origin", Some("origin")));
        assert!(git_push_new_upstream_tracks("origin", "origin", None));
        assert!(!git_push_new_upstream_tracks("origin", "upstream", None));
        assert!(!git_push_new_upstream_tracks("origin", "origin", Some("upstream")));
        assert_eq!(git_summary_remote(Some("origin/main"), "feat", &remotes, Some("fork")), "origin");
        assert_eq!(git_summary_remote(None, "feat", &remotes, Some("fork")), "fork");
        assert_eq!(git_summary_remote(None, "", &remotes, Some("fork")), "");
    }

    #[test]
    fn project_skill_guard_checks_trust_version_confirm_and_enabled() {
        let base = json!({"name": "s", "path": "/p/SKILL.md", "version": "v1", "action": "open"});
        assert_eq!(
            project_skill_operate_guard(true, &base, Some("/p/SKILL.md"), Some("v1"), false),
            Ok(SkillOperation::Open)
        );
        assert_eq!(
            project_skill_operate_guard(false, &base, Some("/p/SKILL.md"), Some("v1"), false).unwrap_err().message,
            SKILL_TRUST_FIRST
        );
        assert_eq!(
            project_skill_operate_guard(true, &json!({"path": "/p"}), Some("/p"), None, false).unwrap_err().message,
            SKILL_CHOOSE
        );
        assert_eq!(
            project_skill_operate_guard(true, &base, Some("/other"), Some("v1"), false).unwrap_err().message,
            SKILL_CHANGED
        );
        let mut del = base.clone();
        del["action"] = json!("delete");
        assert_eq!(
            project_skill_operate_guard(true, &del, Some("/p/SKILL.md"), Some("v1"), false).unwrap_err().message,
            SKILL_CONFIRM_DELETE
        );
        del["confirm"] = json!(true);
        assert_eq!(
            project_skill_operate_guard(true, &del, Some("/p/SKILL.md"), Some("v1"), false),
            Ok(SkillOperation::Delete)
        );
        let inv = json!({
            "name": "s", "path": "/p/SKILL.md", "version": "v1",
            "action": "invocation", "enabled": "yes"
        });
        assert_eq!(
            project_skill_operate_guard(true, &inv, Some("/p/SKILL.md"), Some("v1"), false).unwrap_err().message,
            SKILL_CHOOSE_INVOCATION
        );
        let inv_ok = json!({
            "name": "s", "path": "/p/SKILL.md", "version": "v1",
            "action": "invocation", "enabled": true
        });
        assert_eq!(
            project_skill_operate_guard(true, &inv_ok, Some("/p/SKILL.md"), Some("v1"), false),
            Ok(SkillOperation::Invocation)
        );
        assert_eq!(
            project_skill_operate_guard(true, &inv_ok, Some("/p/SKILL.md"), Some("v1"), true).unwrap_err().message,
            SKILL_CHANGED
        );
        assert_eq!(
            project_skill_operate_guard(
                true,
                &json!({"name": "s", "path": "/p", "version": "v", "action": "bogus"}),
                Some("/p"),
                Some("v"),
                false
            )
                .unwrap_err()
                .message,
            SKILL_UNKNOWN
        );
        assert_eq!(project_skill_failure(SkillOperation::Copy, true).unwrap().status, 409);
        assert_eq!(project_skill_failure(SkillOperation::Delete, true).unwrap().message, SKILL_TRASH_FAILED);
        assert!(project_skill_failure(SkillOperation::Open, true).is_none());
    }
}
