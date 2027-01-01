//! Task-document rules from `commands/flow_doc.py`: pinned workflow managers may read or replace
//! Markdown files inside the flow's configured task source folders, never rules or task data.
//! Filesystem probing stays with the caller; this module models the pure path/content decisions.

use crate::project::{RULE_FIXED, valid_rule_name};
use serde_json::Value;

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
    let folded = leaf.to_lowercase();
    folded == "skill.md"
        || RULE_FIXED.iter().any(|name| {
            name.rsplit('/').next().map(str::to_lowercase).as_deref() == Some(folded.as_str())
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
    let folded_path = relative.to_lowercase();
    if rule_name(leaf)
        || valid_rule_name(&folded_path)
        || parts.iter().any(|part| part.to_lowercase() == ".tasks")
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
        return Err(FlowDocError::new(FLOW_DOC_NESTED_CHECKOUT));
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
        return Err(FlowDocError::new(FLOW_DOC_CONFLICTS));
    }
    Ok(())
}

/// `write == version` check: `"new"` creates only when no file exists; reading again is required
/// after a concurrent change. Any mismatch, including a missing write version, reports STALE.
pub fn document_version_guard(current: &str, write: Option<&str>) -> Result<(), FlowDocError> {
    if write == Some(current) {
        Ok(())
    } else {
        Err(FlowDocError::new(FLOW_DOC_STALE))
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
        assert_eq!(document_version_guard("v1", Some("v0")), Err(FlowDocError::new(FLOW_DOC_STALE)));
        assert_eq!(document_version_guard("v1", None), Err(FlowDocError::new(FLOW_DOC_STALE)));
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
}
