//! Task-document rules from `commands/flow_doc.py`: pinned workflow managers may read or replace
//! Markdown files inside the flow's configured task source folders, never rules or task data.
//! Filesystem probing stays with the caller; this module models the pure path/content decisions.

use crate::conversation_branch;
use crate::project::{RULE_FIXED, valid_rule_name};
use crate::task_casefold::casefold;
use crate::task_execution::lock_task_panel;
use crate::task_folders::{TASK_LOCATION_INVALID, resolve_source_directory};
use crate::task_settings::read_location_sources;
use crate::task_values::digest;
use crate::workflow_checkout;
use serde_json::{Value, json};
use std::fs::{self, OpenOptions};
use std::io::{ErrorKind, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

pub const FLOW_DOC_STALE: &str =
    "Document changed. Read it again before saving. 文档已变化，未覆盖。";
pub const FLOW_DOC_CONFIG_FOLDER: &str =
    "Choose a configured task source folder. 请先在本流配置任务资料目录。";
pub const FLOW_DOC_INVALID_PATH: &str = "Invalid document path.";
pub const FLOW_DOC_NOT_MARKDOWN: &str = "Use a worktree-relative .md file.";
pub const FLOW_DOC_RULES_OR_TASKS: &str = "Task data and instruction files are not editable.";
pub const FLOW_DOC_PLAIN_FOLDER: &str = "请选择当前工作树内的普通子目录";
pub const FLOW_DOC_LINK: &str = "Symbolic links are not allowed.";
pub const FLOW_DOC_NESTED_CHECKOUT: &str = "Nested checkout.";
pub const FLOW_DOC_REGULAR: &str = "Choose a regular Markdown file.";
pub const FLOW_DOC_CONFLICTS: &str = "Resolve merge conflicts before editing task documents.";
pub const FLOW_DOC_MISSING_TEXT: &str = "Supply Markdown on stdin.";
pub const FLOW_DOC_MISSING_DOCUMENT: &str = "Supply a document path.";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FlowDocError {
    pub message: &'static str,
    pub status: u16,
}

impl FlowDocError {
    const fn new(message: &'static str) -> Self {
        Self { message, status: 400 }
    }

    const fn conflict(message: &'static str) -> Self {
        Self { message, status: 409 }
    }

    const fn forbidden(message: &'static str) -> Self {
        Self { message, status: 403 }
    }
}

/// Caller-provided filesystem facts for one document path.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct FlowDocProbe {
    pub parent_link: bool,
    pub nested_checkout: bool,
    pub is_link: bool,
    pub exists: bool,
    pub is_file: bool,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FlowDocument {
    pub relative: String,
}

fn normalized_parts(name: &str) -> Vec<&str> {
    name.split('/').filter(|part| !part.is_empty() && *part != ".").collect()
}

fn has_md_suffix(leaf: &str) -> bool {
    match leaf.rfind('.') {
        Some(index) if index > 0 && index + 1 < leaf.len() => leaf[index..].eq_ignore_ascii_case(".md"),
        _ => false,
    }
}

fn rule_name(leaf: &str) -> bool {
    let folded = casefold(leaf);
    folded == "skill.md"
        || RULE_FIXED.iter().any(|name| {
            name.rsplit('/').next().map(casefold).as_deref() == Some(folded.as_str())
        })
}

fn plain_folder(parts: &[&str]) -> bool {
    parts
        .iter()
        .all(|part| !["..", ".git", ".hg"].contains(&part.to_lowercase().as_str()))
}

/// `flow_doc.document`: parse and validate the path, the rule/task exclusions, the configured
/// source-folder match, then the folder/VCS/link/regular-file probes.
pub fn resolve_document(
    name: &str,
    directories: &[String],
    probe: FlowDocProbe,
) -> Result<FlowDocument, FlowDocError> {
    if name.is_empty() || name.contains(['\\', ':', '\0', '\r', '\n']) {
        return Err(FlowDocError::new(FLOW_DOC_INVALID_PATH));
    }
    if name.starts_with('/') {
        return Err(FlowDocError::new(FLOW_DOC_NOT_MARKDOWN));
    }
    let parts = normalized_parts(name);
    let Some((leaf, parents)) = parts.split_last() else {
        return Err(FlowDocError::new(FLOW_DOC_NOT_MARKDOWN));
    };
    if !has_md_suffix(leaf) {
        return Err(FlowDocError::new(FLOW_DOC_NOT_MARKDOWN));
    }
    let relative = parts.join("/");
    if rule_name(leaf)
        || valid_rule_name(&casefold(&relative))
        || parts.iter().any(|part| casefold(part) == ".tasks")
    {
        return Err(FlowDocError::new(FLOW_DOC_RULES_OR_TASKS));
    }
    let configured = (1..=parents.len()).any(|length| {
        let parent = parents[..length].join("/");
        directories.iter().any(|dir| dir == &parent)
    });
    if !configured {
        return Err(FlowDocError::forbidden(FLOW_DOC_CONFIG_FOLDER));
    }
    let parent_parts = if parents.is_empty() {
        &[][..]
    } else if parents[0].is_empty() {
        &[][..]
    } else {
        parents
    };
    if parent_parts.is_empty()
        || !plain_folder(parent_parts)
        || parent_parts[0].to_lowercase() == ".tasks"
    {
        return Err(FlowDocError::new(FLOW_DOC_PLAIN_FOLDER));
    }
    if probe.parent_link {
        return Err(FlowDocError::new(FLOW_DOC_LINK));
    }
    if probe.nested_checkout {
        return Err(FlowDocError::conflict(FLOW_DOC_NESTED_CHECKOUT));
    }
    if probe.is_link || (probe.exists && !probe.is_file) {
        return Err(FlowDocError::new(FLOW_DOC_REGULAR));
    }
    Ok(FlowDocument { relative })
}

/// `flow_doc.save` input normalization: non-empty Markdown without NUL; an existing CRLF file
/// keeps CRLF line endings when new text uses LF.
pub fn normalize_document_text(old: Option<&str>, text: Option<&str>) -> Result<String, FlowDocError> {
    let text = text.ok_or(FlowDocError::new(FLOW_DOC_MISSING_TEXT))?;
    if text.is_empty() || text.contains('\0') {
        return Err(FlowDocError::new(FLOW_DOC_MISSING_TEXT));
    }
    if old.is_some_and(|value| value.contains("\r\n")) {
        Ok(text.replace("\r\n", "\n").replace('\n', "\r\n"))
    } else {
        Ok(text.to_string())
    }
}

/// Writes are blocked while Git/Hg conflicts are unresolved; reads remain allowed.
pub fn document_conflict_guard(has_write: bool, unresolved: bool) -> Result<(), FlowDocError> {
    if has_write && unresolved {
        return Err(FlowDocError::conflict(FLOW_DOC_CONFLICTS));
    }
    Ok(())
}

/// `write == version` check: `"new"` creates only when no file exists; reading again is required
/// after a concurrent change. Any mismatch, including a missing write version, reports STALE.
pub fn document_version_guard(current: &str, write: Option<&str>) -> Result<(), FlowDocError> {
    if write == Some(current) {
        Ok(())
    } else {
        Err(FlowDocError::conflict(FLOW_DOC_STALE))
    }
}

/// Whether a request must include a document path (`write` without `document`).
pub fn document_name_required(has_document: bool, has_write: bool) -> Result<(), FlowDocError> {
    if !has_document && has_write {
        Err(FlowDocError::new(FLOW_DOC_MISSING_DOCUMENT))
    } else {
        Ok(())
    }
}

/// `flow_doc.operate` decision for one locked read/write request after checkout/send guards.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum FlowDocOperation {
    Folders { directories: Vec<String> },
    Read {
        relative: String,
        text: Option<String>,
        version: String,
    },
    Write {
        relative: String,
        old: Option<String>,
        text: String,
    },
}

/// Compose `flow_doc.operate`: unresolved-conflict guard runs first (writes only), then missing
/// document/folder listing, configured-folder path resolution, version comparison and text
/// normalization. `digest` hashes an existing document for its version token.
#[expect(clippy::too_many_arguments, reason = "mirrors flow_doc.operate request fields")]
pub fn plan_operation<F>(
    has_write: bool,
    document: Option<&Value>,
    directories: &[String],
    probe: FlowDocProbe,
    old: Option<&str>,
    write_version: Option<&str>,
    text: Option<&str>,
    unresolved: bool,
    digest: F,
) -> Result<FlowDocOperation, FlowDocError>
where
    F: FnOnce(&str) -> String,
{
    document_conflict_guard(has_write, unresolved)?;
    let Some(document) = document else {
        document_name_required(false, has_write)?;
        return Ok(FlowDocOperation::Folders {
            directories: directories.to_vec(),
        });
    };
    let Some(name) = document.as_str() else {
        return Err(FlowDocError::new(FLOW_DOC_INVALID_PATH));
    };
    let resolved = resolve_document(name, directories, probe)?;
    let version = old.map(|content| digest(content)).unwrap_or_else(|| "new".to_string());
    if !has_write {
        return Ok(FlowDocOperation::Read {
            relative: resolved.relative,
            text: old.map(str::to_string),
            version,
        });
    }
    document_version_guard(&version, write_version)?;
    let normalized = normalize_document_text(old, text)?;
    Ok(FlowDocOperation::Write {
        relative: resolved.relative,
        old: old.map(str::to_string),
        text: normalized,
    })
}

/// Error returned by the filesystem-backed document operations; `status` follows the
/// `WorkbenchError` / `ValueError` mapping of `flow_doc.operate`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FlowDocIoError {
    pub message: String,
    pub status: u16,
}

impl FlowDocIoError {
    pub fn new(message: impl Into<String>, status: u16) -> Self {
        Self { message: message.into(), status }
    }
}

impl From<FlowDocError> for FlowDocIoError {
    fn from(error: FlowDocError) -> Self {
        Self { message: error.message.to_string(), status: error.status }
    }
}

fn validate_document_name(name: &str, directories: &[String]) -> Result<String, FlowDocError> {
    if name.is_empty() || name.contains(['\\', ':', '\0', '\r', '\n']) {
        return Err(FlowDocError::new(FLOW_DOC_INVALID_PATH));
    }
    if name.starts_with('/') || name.starts_with("//") {
        return Err(FlowDocError::new(FLOW_DOC_NOT_MARKDOWN));
    }
    let parts = normalized_parts(name);
    let Some((leaf, parents)) = parts.split_last() else {
        return Err(FlowDocError::new(FLOW_DOC_NOT_MARKDOWN));
    };
    if !has_md_suffix(leaf) {
        return Err(FlowDocError::new(FLOW_DOC_NOT_MARKDOWN));
    }
    let relative = parts.join("/");
    if rule_name(leaf)
        || valid_rule_name(&casefold(&relative))
        || parts.iter().any(|part| casefold(part) == ".tasks")
    {
        return Err(FlowDocError::new(FLOW_DOC_RULES_OR_TASKS));
    }
    let configured = (1..=parents.len()).any(|length| {
        let parent = parents[..length].join("/");
        directories.iter().any(|directory| directory == &parent)
    });
    if !configured {
        return Err(FlowDocError::forbidden(FLOW_DOC_CONFIG_FOLDER));
    }
    Ok(relative)
}

/// Filesystem-backed `flow_doc.document`: validate the worktree-relative name, require a
/// configured source folder, reject linked/non-directory source paths, nested checkouts and
/// linked or non-regular target files.
pub fn resolve_document_file(
    root: &Path,
    directories: &[String],
    name: &str,
) -> Result<PathBuf, FlowDocIoError> {
    let relative = validate_document_name(name, directories).map_err(FlowDocIoError::from)?;
    let Some((parent, _)) = relative.rsplit_once('/') else {
        return Err(FlowDocIoError::from(FlowDocError::new(FLOW_DOC_CONFIG_FOLDER)));
    };
    let normalized_parent = resolve_source_directory(root, parent, false).map_err(|message| {
        let link_or_non_dir = message.contains("is a link or not a directory")
            || message.ends_with(" is not a directory");
        FlowDocIoError::new(message, if link_or_non_dir { 409 } else { 400 })
    })?;
    if normalized_parent != parent {
        return Err(FlowDocIoError::new(FLOW_DOC_PLAIN_FOLDER, 400));
    }
    let base = fs::canonicalize(root).map_err(|error| FlowDocIoError::new(error.to_string(), 409))?;
    if !base.is_dir() {
        return Err(FlowDocIoError::new(format!("{} is not a directory", base.display()), 409));
    }
    let parent_parts: Vec<&str> = parent.split('/').collect();
    let mut prefix = String::new();
    for part in &parent_parts {
        if !prefix.is_empty() {
            prefix.push('/');
        }
        prefix.push_str(part);
        let candidate = base.join(&prefix);
        if candidate.join(".git").exists() || candidate.join(".hg").exists() {
            return Err(FlowDocError::conflict(FLOW_DOC_NESTED_CHECKOUT).into());
        }
    }
    let path = base.join(&relative);
    match fs::symlink_metadata(&path) {
        Err(error) if error.kind() == ErrorKind::NotFound => {}
        Err(error) => return Err(FlowDocIoError::new(error.to_string(), 409)),
        Ok(meta) if meta.file_type().is_symlink() || !meta.is_file() => {
            return Err(FlowDocError::new(FLOW_DOC_REGULAR).into());
        }
        Ok(_) => {}
    }
    Ok(path)
}

pub(crate) fn utf8_decode_message(bytes: &[u8], error: &std::str::Utf8Error) -> String {
    let position = error.valid_up_to();
    let byte = bytes.get(position).copied().unwrap_or(0);
    let reason = if error.error_len().is_none() {
        "unexpected end of data"
    } else if position == 0 {
        "invalid start byte"
    } else {
        "invalid continuation byte"
    };
    format!("'utf-8' codec can't decode byte 0x{byte:02x} in position {position}: {reason}")
}

fn read_document(path: &Path) -> Result<Option<String>, FlowDocIoError> {
    let bytes = match fs::read(path) {
        Ok(bytes) => bytes,
        Err(error) if error.kind() == ErrorKind::NotFound => return Ok(None),
        Err(error) => return Err(FlowDocIoError::new(error.to_string(), 409)),
    };
    match String::from_utf8(bytes) {
        Ok(text) => Ok(Some(text)),
        Err(error) => {
            let message = utf8_decode_message(error.as_bytes(), &error.utf8_error());
            Err(FlowDocIoError::new(message, 400))
        }
    }
}

static TEMP_COUNTER: AtomicU64 = AtomicU64::new(0);

fn temp_path(parent: &Path) -> PathBuf {
    let sequence = TEMP_COUNTER.fetch_add(1, Ordering::Relaxed);
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|duration| duration.as_nanos())
        .unwrap_or(0);
    parent.join(format!(".flow-doc-{}-{nanos}-{sequence}.tmp", std::process::id()))
}

fn create_temp(parent: &Path, raw: &[u8]) -> Result<PathBuf, FlowDocIoError> {
    for _ in 0..16 {
        let path = temp_path(parent);
        match OpenOptions::new().write(true).create_new(true).open(&path) {
            Ok(mut file) => {
                if let Err(error) = file.write_all(raw) {
                    let _ = fs::remove_file(&path);
                    return Err(FlowDocIoError::new(error.to_string(), 409));
                }
                return Ok(path);
            }
            Err(error) if error.kind() == ErrorKind::AlreadyExists => continue,
            Err(error) => return Err(FlowDocIoError::new(error.to_string(), 409)),
        }
    }
    Err(FlowDocIoError::new("Could not create a temporary document file.", 409))
}

fn ensure_parents(base: &Path, path: &Path) -> Result<(), FlowDocIoError> {
    let relative = path
        .strip_prefix(base)
        .map_err(|_| FlowDocIoError::new("Document path is outside the worktree.", 409))?;
    let mut current = base.to_path_buf();
    let components: Vec<_> = relative.components().collect();
    for component in components.iter().take(components.len().saturating_sub(1)) {
        let std::path::Component::Normal(part) = component else {
            return Err(FlowDocIoError::new(FLOW_DOC_PLAIN_FOLDER, 400));
        };
        current.push(part);
        match fs::symlink_metadata(&current) {
            Ok(meta) if meta.file_type().is_symlink() || !meta.is_dir() => {
                let message = format!("{} is a link or not a directory", current.display());
                return Err(FlowDocIoError::new(message, 409));
            }
            Ok(_) => {}
            Err(error) if error.kind() == ErrorKind::NotFound => match fs::create_dir(&current) {
                Ok(()) => {}
                Err(create) if create.kind() == ErrorKind::AlreadyExists => {
                    let meta = fs::symlink_metadata(&current)
                        .map_err(|error| FlowDocIoError::new(error.to_string(), 409))?;
                    if meta.file_type().is_symlink() || !meta.is_dir() {
                        let message = format!("{} is a link or not a directory", current.display());
                        return Err(FlowDocIoError::new(message, 409));
                    }
                }
                Err(create) => return Err(FlowDocIoError::new(create.to_string(), 409)),
            },
            Err(error) => return Err(FlowDocIoError::new(error.to_string(), 409)),
        }
    }
    Ok(())
}

fn publish_new_file(base: &Path, path: &Path, raw: &[u8]) -> Result<(), FlowDocIoError> {
    ensure_parents(base, path)?;
    let parent = path.parent().ok_or_else(|| FlowDocIoError::new("Invalid document path.", 400))?;
    let tmp = create_temp(parent, raw)?;
    let result = fs::hard_link(&tmp, path);
    let _ = fs::remove_file(&tmp);
    match result {
        Ok(()) => Ok(()),
        Err(error) if error.kind() == ErrorKind::AlreadyExists => {
            Err(FlowDocError::conflict(FLOW_DOC_STALE).into())
        }
        Err(error) => Err(FlowDocIoError::new(error.to_string(), 409)),
    }
}

fn replace_existing_file(path: &Path, raw: &[u8]) -> Result<(), FlowDocIoError> {
    let parent = path.parent().ok_or_else(|| FlowDocIoError::new("Invalid document path.", 400))?;
    let meta = fs::metadata(path).map_err(|error| FlowDocIoError::new(error.to_string(), 409))?;
    let permissions = meta.permissions();
    let tmp = create_temp(parent, raw)?;
    let result = (|| -> std::io::Result<()> {
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            fs::set_permissions(&tmp, fs::Permissions::from_mode(permissions.mode() & 0o777))?;
        }
        #[cfg(not(unix))]
        fs::set_permissions(&tmp, permissions)?;
        fs::rename(&tmp, path)
    })();
    if result.is_err() {
        let _ = fs::remove_file(&tmp);
    }
    result.map_err(|error| FlowDocIoError::new(error.to_string(), 409))
}

/// Filesystem-backed `flow_doc.save`: validate/normalize Markdown (keeping CRLF for an existing
/// CRLF file), publish a new file with a hard link so concurrent creation is never overwritten,
/// or atomically replace an existing file preserving its mode. Returns the new version digest.
pub fn save_document(
    root: &Path,
    path: &Path,
    old: Option<&str>,
    text: Option<&str>,
) -> Result<Value, FlowDocIoError> {
    let normalized = normalize_document_text(old, text).map_err(FlowDocIoError::from)?;
    let raw = normalized.as_bytes();
    if old.is_none() {
        let base = fs::canonicalize(root)
            .map_err(|error| FlowDocIoError::new(error.to_string(), 409))?;
        publish_new_file(&base, path, raw)?;
    } else {
        replace_existing_file(path, raw)?;
    }
    Ok(json!({"version": digest(&Value::String(normalized))}))
}

/// `flow_doc.operate` checkout and send preconditions: verify the project/root checkout target
/// and that the controller still sits on its flow-bound worktree and branch before document IO.
pub fn check_document_guards(
    project: &Path,
    root: &Path,
    flow: &Value,
    send: &conversation_branch::SendCheck<'_>,
    trust: &mut dyn FnMut(&Path) -> Option<bool>,
    same_repository: &mut dyn FnMut(&Path, &Path) -> bool,
    current_branch: &mut dyn FnMut(&Path) -> Result<Option<String>, String>,
) -> Result<(), FlowDocIoError> {
    let vcs = flow
        .get("vcs")
        .and_then(Value::as_str)
        .ok_or_else(|| FlowDocIoError::new("Invalid flow vcs.", 400))?;
    workflow_checkout::check_target(project, root, vcs, trust, same_repository)
        .map_err(|error| FlowDocIoError::new(error.message, error.status))?;
    let bound = conversation_branch::SendCheck {
        worktree_dir: send.worktree_dir,
        session_id: send.session_id,
        home: send.home,
        cwd: send.cwd,
        session_cwd: send.session_cwd,
        workflow_stage: send.workflow_stage,
        flow: Some(flow),
    };
    conversation_branch::check_send(&bound, current_branch)
        .map_err(|message| FlowDocIoError::new(message, 409))
}

/// Filesystem-backed `flow_doc.operate` after the checkout and send guards: lock task-panel
/// publication, read configured source folders, list/read/save one document and map failures to
/// the `WorkbenchError` statuses used by the workbench flow route. `unresolved` is the Git/Hg
/// conflict state computed by the caller before taking the panel lock.
pub fn operate_document(
    root: &Path,
    settings: &Path,
    lock_base: &Path,
    data: &Value,
    unresolved: bool,
) -> Result<Value, FlowDocIoError> {
    let Some(object) = data.as_object() else {
        return Err(FlowDocIoError::new(FLOW_DOC_INVALID_PATH, 400));
    };
    let has_write = object.contains_key("write");
    document_conflict_guard(has_write, unresolved).map_err(FlowDocIoError::from)?;
    let _lock = lock_task_panel(lock_base).map_err(|message| FlowDocIoError::new(message, 409))?;
    let folders = read_location_sources(settings).map_err(|message| {
        let validation = message.starts_with("不支持符号链接")
            || message.starts_with("不是普通文件")
            || message.contains("格式错误")
            || message == TASK_LOCATION_INVALID;
        FlowDocIoError::new(message, if validation { 400 } else { 409 })
    })?;
    let Some(document) = object.get("document") else {
        document_name_required(false, has_write).map_err(FlowDocIoError::from)?;
        return Ok(json!({"directories": folders}));
    };
    let name = document
        .as_str()
        .ok_or_else(|| FlowDocIoError::from(FlowDocError::new(FLOW_DOC_INVALID_PATH)))?;
    let path = resolve_document_file(root, &folders, name)?;
    let old = read_document(&path)?;
    let version = old
        .as_deref()
        .map(|text| digest(&Value::String(text.to_string())))
        .unwrap_or_else(|| "new".to_string());
    if !has_write {
        return Ok(json!({"text": old, "version": version}));
    }
    let write = object.get("write").and_then(Value::as_str);
    document_version_guard(&version, write).map_err(FlowDocIoError::from)?;
    let text = object.get("text").and_then(Value::as_str);
    save_document(root, &path, old.as_deref(), text)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn dirs(paths: &[&str]) -> Vec<String> {
        paths.iter().map(|path| path.to_string()).collect()
    }

    #[test]
    fn document_paths_require_configured_task_folder_and_markdown() {
        let folders = dirs(&["docs/todo"]);
        let ok = resolve_document("docs/todo/设计/搜索.md", &folders, FlowDocProbe::default()).unwrap();
        assert_eq!(ok.relative, "docs/todo/设计/搜索.md");
        assert_eq!(
            resolve_document("docs/todo2/a.md", &folders, FlowDocProbe::default()).unwrap_err(),
            FlowDocError::forbidden(FLOW_DOC_CONFIG_FOLDER)
        );
        for (name, expected) in [
            ("docs/todo/../a.md", FLOW_DOC_PLAIN_FOLDER),
            ("docs/todo/a.txt", FLOW_DOC_NOT_MARKDOWN),
            ("docs/todo/code.py", FLOW_DOC_NOT_MARKDOWN),
            ("docs/todo/.md", FLOW_DOC_NOT_MARKDOWN),
            ("docs/todo/AGENTS.md", FLOW_DOC_RULES_OR_TASKS),
            ("docs/todo/agents.MD", FLOW_DOC_RULES_OR_TASKS),
            ("docs/todo/skill.md", FLOW_DOC_RULES_OR_TASKS),
            (".tasks/active/a.md", FLOW_DOC_RULES_OR_TASKS),
            ("docs/todo/.tasks/a.md", FLOW_DOC_RULES_OR_TASKS),
            ("docs/todo/.git/config.md", FLOW_DOC_PLAIN_FOLDER),
            ("docs/todo/.hg/x.md", FLOW_DOC_PLAIN_FOLDER),
            ("docs/todo\\a.md", FLOW_DOC_INVALID_PATH),
            ("", FLOW_DOC_INVALID_PATH),
            ("/docs/todo/a.md", FLOW_DOC_NOT_MARKDOWN),
        ] {
            assert_eq!(
                resolve_document(name, &folders, FlowDocProbe::default()).unwrap_err().message,
                expected,
                "{name}"
            );
        }
    }

    #[test]
    fn document_probes_reject_nested_checkout_links_and_directories() {
        let folders = dirs(&["docs/todo"]);
        let nested = FlowDocProbe { nested_checkout: true, ..Default::default() };
        assert_eq!(
            resolve_document("docs/todo/nested/a.md", &folders, nested).unwrap_err().message,
            FLOW_DOC_NESTED_CHECKOUT
        );
        let link = FlowDocProbe { is_link: true, ..Default::default() };
        assert_eq!(
            resolve_document("docs/todo/link.md", &folders, link).unwrap_err().message,
            FLOW_DOC_REGULAR
        );
        let dir = FlowDocProbe { exists: true, is_file: false, ..Default::default() };
        assert_eq!(
            resolve_document("docs/todo/dir.md", &folders, dir).unwrap_err().message,
            FLOW_DOC_REGULAR
        );
        let parent_link = FlowDocProbe { parent_link: true, ..Default::default() };
        assert_eq!(
            resolve_document("docs/todo/redirect/a.md", &folders, parent_link).unwrap_err().message,
            FLOW_DOC_LINK
        );
        let existing_file = FlowDocProbe { exists: true, is_file: true, ..Default::default() };
        assert!(resolve_document("docs/todo/a.md", &folders, existing_file).is_ok());
    }

    #[test]
    fn document_save_checks_conflicts_versions_and_line_endings() {
        assert_eq!(normalize_document_text(None, Some("# 搜索\r\n")).unwrap(), "# 搜索\r\n");
        assert_eq!(
            normalize_document_text(Some("old\r\n"), Some("# 搜索\n- [ ] 验证\n")).unwrap(),
            "# 搜索\r\n- [ ] 验证\r\n"
        );
        assert_eq!(
            normalize_document_text(Some("old\n"), Some("a\nb")).unwrap(),
            "a\nb"
        );
        assert_eq!(
            normalize_document_text(None, Some("")).unwrap_err().message,
            FLOW_DOC_MISSING_TEXT
        );
        assert_eq!(
            normalize_document_text(None, Some("a\0b")).unwrap_err().message,
            FLOW_DOC_MISSING_TEXT
        );
        assert_eq!(document_conflict_guard(false, true), Ok(()));
        assert_eq!(
            document_conflict_guard(true, true).unwrap_err().message,
            FLOW_DOC_CONFLICTS
        );
        assert_eq!(document_version_guard("new", Some("new")), Ok(()));
        assert_eq!(
            document_version_guard("v1", Some("v0")).unwrap_err().message,
            FLOW_DOC_STALE
        );
        assert_eq!(
            document_version_guard("v1", None).unwrap_err().message,
            FLOW_DOC_STALE
        );
        assert_eq!(document_name_required(false, true).unwrap_err().message, FLOW_DOC_MISSING_DOCUMENT);
        assert_eq!(document_name_required(false, false), Ok(()));
    }

    #[test]
    fn plan_operation_lists_reads_and_writes_documents() {
        let folders = dirs(&["docs/todo"]);
        assert_eq!(
            plan_operation(
                false,
                None,
                &folders,
                FlowDocProbe::default(),
                None,
                None,
                None,
                false,
                |_| unreachable!(),
            )
            .unwrap(),
            FlowDocOperation::Folders { directories: folders.clone() }
        );
        assert_eq!(
            plan_operation(
                true,
                None,
                &folders,
                FlowDocProbe::default(),
                None,
                None,
                None,
                false,
                |_| unreachable!(),
            )
            .unwrap_err()
            .message,
            FLOW_DOC_MISSING_DOCUMENT
        );
        let existing = FlowDocProbe { exists: true, is_file: true, ..Default::default() };
        let read = plan_operation(
            false,
            Some(&json!("docs/todo/plan.md")),
            &folders,
            existing,
            Some("old"),
            None,
            None,
            false,
            |text| format!("v:{}", text.len()),
        )
        .unwrap();
        assert_eq!(
            read,
            FlowDocOperation::Read {
                relative: "docs/todo/plan.md".into(),
                text: Some("old".into()),
                version: "v:3".into(),
            }
        );
        let fresh = plan_operation(
            false,
            Some(&json!("docs/todo/new.md")),
            &folders,
            FlowDocProbe::default(),
            None,
            None,
            None,
            false,
            |_| unreachable!(),
        )
        .unwrap();
        assert_eq!(
            fresh,
            FlowDocOperation::Read {
                relative: "docs/todo/new.md".into(),
                text: None,
                version: "new".into(),
            }
        );
        let created = plan_operation(
            true,
            Some(&json!("docs/todo/new.md")),
            &folders,
            FlowDocProbe::default(),
            None,
            Some("new"),
            Some("# Plan\n"),
            false,
            |_| unreachable!(),
        )
        .unwrap();
        assert_eq!(
            created,
            FlowDocOperation::Write {
                relative: "docs/todo/new.md".into(),
                old: None,
                text: "# Plan\n".into(),
            }
        );
    }

    #[test]
    fn plan_operation_checks_conflicts_versions_before_reading_text() {
        let folders = dirs(&["docs/todo"]);
        let probe = FlowDocProbe { exists: true, is_file: true, ..Default::default() };
        let conflict = plan_operation(
            true,
            Some(&json!("docs/todo/plan.md")),
            &folders,
            probe,
            Some("old"),
            Some("v:3"),
            Some("new"),
            true,
            |text| format!("v:{}", text.len()),
        )
        .unwrap_err();
        assert_eq!(conflict.message, FLOW_DOC_CONFLICTS);
        let stale = plan_operation(
            true,
            Some(&json!("docs/todo/plan.md")),
            &folders,
            probe,
            Some("old"),
            Some("wrong"),
            Some(""),
            false,
            |text| format!("v:{}", text.len()),
        )
        .unwrap_err();
        assert_eq!(stale.message, FLOW_DOC_STALE);
        let saved = plan_operation(
            true,
            Some(&json!("docs/todo/plan.md")),
            &folders,
            probe,
            Some("old\r\n"),
            Some("v:5"),
            Some("# New\nline\n"),
            false,
            |text| format!("v:{}", text.len()),
        )
        .unwrap();
        assert_eq!(
            saved,
            FlowDocOperation::Write {
                relative: "docs/todo/plan.md".into(),
                old: Some("old\r\n".into()),
                text: "# New\r\nline\r\n".into(),
            }
        );
        let outside = plan_operation(
            false,
            Some(&json!("other/plan.md")),
            &folders,
            FlowDocProbe::default(),
            None,
            None,
            None,
            false,
            |_| unreachable!(),
        )
        .unwrap_err();
        assert_eq!(outside, FlowDocError::forbidden(FLOW_DOC_CONFIG_FOLDER));
        let null_path = plan_operation(
            false,
            Some(&Value::Null),
            &folders,
            FlowDocProbe::default(),
            None,
            None,
            None,
            false,
            |_| unreachable!(),
        )
        .unwrap_err();
        assert_eq!(null_path.message, FLOW_DOC_INVALID_PATH);
        let conflict_without_path = plan_operation(
            true,
            None,
            &folders,
            FlowDocProbe::default(),
            None,
            None,
            None,
            true,
            |_| unreachable!(),
        )
        .unwrap_err();
        assert_eq!(conflict_without_path.message, FLOW_DOC_CONFLICTS);
    }

    fn document_world(directories: &[&str]) -> (tempfile::TempDir, PathBuf, PathBuf, PathBuf) {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().join("work");
        fs::create_dir(&root).unwrap();
        let home = dir.path().join("home");
        fs::create_dir(&home).unwrap();
        let settings = home.join("flow.json");
        fs::write(&settings, serde_json::to_string(&directories).unwrap()).unwrap();
        (dir, root, settings, home)
    }

    #[test]
    fn resolve_document_file_rejects_real_links_nested_checkouts_and_bad_paths() {
        let (_dir, root, _settings, _home) = document_world(&["docs/todo"]);
        let folders = dirs(&["docs/todo"]);
        let folder = root.join("docs/todo");
        fs::create_dir_all(folder.join("nested/.git")).unwrap();
        let outside = root.parent().unwrap().join("outside");
        fs::create_dir_all(&outside).unwrap();
        fs::write(outside.join("outside.md"), "original").unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::symlink;
            symlink(outside.join("outside.md"), folder.join("link.md")).unwrap();
            symlink(&outside, folder.join("redirect")).unwrap();
        }
        let configured = resolve_document_file(&root, &folders, "docs/todo2/a.md").unwrap_err();
        assert_eq!((configured.message.as_str(), configured.status), (FLOW_DOC_CONFIG_FOLDER, 403));
        let plain = resolve_document_file(&root, &folders, "docs/todo/../a.md").unwrap_err();
        assert_eq!((plain.message.as_str(), plain.status), (FLOW_DOC_PLAIN_FOLDER, 400));
        let not_md = resolve_document_file(&root, &folders, "docs/todo/a.txt").unwrap_err();
        assert_eq!((not_md.message.as_str(), not_md.status), (FLOW_DOC_NOT_MARKDOWN, 400));
        let rule = resolve_document_file(&root, &folders, "docs/todo/AGENTS.md").unwrap_err();
        assert_eq!((rule.message.as_str(), rule.status), (FLOW_DOC_RULES_OR_TASKS, 400));
        let tasks = resolve_document_file(&root, &folders, ".tasks/active/a.md").unwrap_err();
        assert_eq!((tasks.message.as_str(), tasks.status), (FLOW_DOC_RULES_OR_TASKS, 400));
        let nested = resolve_document_file(&root, &folders, "docs/todo/nested/a.md").unwrap_err();
        assert_eq!((nested.message.as_str(), nested.status), (FLOW_DOC_NESTED_CHECKOUT, 409));
        #[cfg(unix)]
        {
            let link = resolve_document_file(&root, &folders, "docs/todo/link.md").unwrap_err();
            assert_eq!((link.message.as_str(), link.status), (FLOW_DOC_REGULAR, 400));
            let parent = resolve_document_file(&root, &folders, "docs/todo/redirect/outside.md")
                .unwrap_err();
            assert_eq!(parent.status, 409);
            assert!(parent.message.contains("link"));
        }
        let path = resolve_document_file(&root, &folders, "docs/todo/new.md").unwrap();
        assert_eq!(path, fs::canonicalize(&root).unwrap().join("docs/todo/new.md"));
    }

    #[test]
    fn operate_document_lists_reads_creates_and_preserves_crlf() {
        let (_dir, root, settings, home) = document_world(&["docs/todo"]);
        let list = operate_document(&root, &settings, &home, &json!({}), false).unwrap();
        assert_eq!(list, json!({"directories": ["docs/todo"]}));
        let name = "docs/todo/设计/搜索.md";
        let pending = operate_document(&root, &settings, &home, &json!({"document": name}), false)
            .unwrap();
        assert_eq!(pending, json!({"text": null, "version": "new"}));
        let path = root.join(name);
        assert!(!path.exists());
        let created = operate_document(
            &root,
            &settings,
            &home,
            &json!({"document": name, "write": "new", "text": "# 搜索\r\n"}),
            false,
        )
        .unwrap();
        let first_version = digest(&Value::String("# 搜索\r\n".to_string()));
        assert_eq!(created, json!({"version": first_version}));
        assert_eq!(fs::read(&path).unwrap(), "# 搜索\r\n".as_bytes());
        let read = operate_document(&root, &settings, &home, &json!({"document": name}), false)
            .unwrap();
        assert_eq!(read, json!({"text": "# 搜索\r\n", "version": first_version}));
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            fs::set_permissions(&path, fs::Permissions::from_mode(0o640)).unwrap();
        }
        let updated = operate_document(
            &root,
            &settings,
            &home,
            &json!({"document": name, "write": first_version, "text": "# 搜索\n- [ ] 验证\n"}),
            false,
        )
        .unwrap();
        let second_version = digest(&Value::String("# 搜索\r\n- [ ] 验证\r\n".to_string()));
        assert_eq!(updated, json!({"version": second_version}));
        assert_eq!(fs::read(&path).unwrap(), "# 搜索\r\n- [ ] 验证\r\n".as_bytes());
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(fs::metadata(&path).unwrap().permissions().mode() & 0o777, 0o640);
        }
        let stale = operate_document(
            &root,
            &settings,
            &home,
            &json!({"document": name, "write": first_version, "text": "stale"}),
            false,
        )
        .unwrap_err();
        assert_eq!((stale.message.as_str(), stale.status), (FLOW_DOC_STALE, 409));
        assert_eq!(fs::read(&path).unwrap(), "# 搜索\r\n- [ ] 验证\r\n".as_bytes());
        let duplicate = operate_document(
            &root,
            &settings,
            &home,
            &json!({"document": name, "write": "new", "text": "duplicate"}),
            false,
        )
        .unwrap_err();
        assert_eq!((duplicate.message.as_str(), duplicate.status), (FLOW_DOC_STALE, 409));
        let conflict = operate_document(
            &root,
            &settings,
            &home,
            &json!({"document": name, "write": second_version, "text": "blocked"}),
            true,
        )
        .unwrap_err();
        assert_eq!((conflict.message.as_str(), conflict.status), (FLOW_DOC_CONFLICTS, 409));
        let read_unresolved = operate_document(
            &root,
            &settings,
            &home,
            &json!({"document": name}),
            true,
        )
        .unwrap();
        assert_eq!(read_unresolved["text"], "# 搜索\r\n- [ ] 验证\r\n");
    }

    #[test]
    fn operate_document_reports_decode_missing_text_and_missing_document() {
        let (_dir, root, settings, home) = document_world(&["docs/todo"]);
        let folder = root.join("docs/todo");
        fs::create_dir_all(&folder).unwrap();
        fs::write(folder.join("broken.md"), [0xff]).unwrap();
        let decode = operate_document(
            &root,
            &settings,
            &home,
            &json!({"document": "docs/todo/broken.md"}),
            false,
        )
        .unwrap_err();
        assert_eq!(decode.status, 400);
        assert!(decode.message.contains("decode"), "{}", decode.message);
        let overwrite = operate_document(
            &root,
            &settings,
            &home,
            &json!({"document": "docs/todo/broken.md", "write": "new", "text": "x"}),
            false,
        )
        .unwrap_err();
        assert!(overwrite.message.contains("decode"));
        assert_eq!(fs::read(folder.join("broken.md")).unwrap(), vec![0xff]);
        let missing_text = operate_document(
            &root,
            &settings,
            &home,
            &json!({"document": "docs/todo/missing.md", "write": "new"}),
            false,
        )
        .unwrap_err();
        assert_eq!(
            (missing_text.message.as_str(), missing_text.status),
            (FLOW_DOC_MISSING_TEXT, 400)
        );
        assert!(!folder.join("missing.md").exists());
        let missing_document =
            operate_document(&root, &settings, &home, &json!({"write": "new"}), false).unwrap_err();
        assert_eq!(
            (missing_document.message.as_str(), missing_document.status),
            (FLOW_DOC_MISSING_DOCUMENT, 400)
        );
    }

    #[test]
    fn document_guards_check_target_before_send_and_map_statuses() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().join("root");
        let session = dir.path().join("session");
        fs::create_dir_all(&root).unwrap();
        fs::create_dir_all(&session).unwrap();
        let root_text = root.to_string_lossy().into_owned();
        fs::write(
            session.join("worktree.json"),
            json!({"cwd": root_text, "branch": "main"}).to_string(),
        )
        .unwrap();
        fs::write(session.join("session.json"), json!({"cwd": root_text}).to_string()).unwrap();
        let flow = json!({"worktree": root_text, "branch": "main", "vcs": "git"});
        let send = conversation_branch::SendCheck {
            worktree_dir: &session,
            session_id: "session",
            home: dir.path(),
            cwd: &root,
            session_cwd: &root,
            workflow_stage: false,
            flow: None,
        };
        let mut trust = |_path: &Path| Some(true);
        let mut same = |_a: &Path, _b: &Path| true;
        let mut current = |_path: &Path| Ok(Some("main".to_string()));
        assert_eq!(
            check_document_guards(&root, &root, &flow, &send, &mut trust, &mut same, &mut current),
            Ok(())
        );

        let checked = std::cell::Cell::new(false);
        let mut untrusted = |path: &Path| Some(path != root);
        let mut current_never = |_path: &Path| {
            checked.set(true);
            Ok(Some("main".to_string()))
        };
        let error = check_document_guards(
            &root,
            &root,
            &flow,
            &send,
            &mut untrusted,
            &mut same,
            &mut current_never,
        )
        .unwrap_err();
        assert_eq!((error.message.as_str(), error.status), (workflow_checkout::TRUST_FIRST, 403));
        assert!(!checked.get());

        let wrong_flow = json!({"worktree": root_text, "branch": "topic", "vcs": "git"});
        let error = check_document_guards(
            &root,
            &root,
            &wrong_flow,
            &send,
            &mut trust,
            &mut same,
            &mut current,
        )
        .unwrap_err();
        assert_eq!(error.status, 409);
        assert!(error.message.contains("Branch mismatch"));
        let missing_vcs = json!({"worktree": root_text, "branch": "main"});
        let error = check_document_guards(
            &root,
            &root,
            &missing_vcs,
            &send,
            &mut trust,
            &mut same,
            &mut current,
        )
        .unwrap_err();
        assert_eq!((error.message.as_str(), error.status), ("Invalid flow vcs.", 400));
    }
}
