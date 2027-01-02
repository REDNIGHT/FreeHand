//! Project rule files from `project_rules.py`: catalog listing, reading, import/save validation
//! and atomic replacement under the project root without following linked folders.

use crate::flow_doc::utf8_decode_message;
use crate::project::{RULE_FIXED, RULE_GROUPS, RULE_TARGET, rule_templates, valid_rule_name};
use serde_json::{Map, Value, json};
use std::fs::{self, OpenOptions};
use std::io::{ErrorKind, Write};
use std::path::{Component, Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

pub const RULE_MAX_BYTES: usize = 1_000_000;
const UNKNOWN_RULE: &str = "Unknown project rule file.";
const MISSING_CONTENT: &str = "Missing project rule content.";
const IMPORT_ONLY_TARGET: &str = "Import into AGENTS.md only.";

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RuleIoError {
    pub message: String,
    pub status: u16,
}

impl RuleIoError {
    fn bad(message: impl Into<String>) -> Self {
        Self { message: message.into(), status: 400 }
    }

    fn conflict(message: impl Into<String>) -> Self {
        Self { message: message.into(), status: 409 }
    }

    fn from_io(error: std::io::Error) -> Self {
        Self::bad(error.to_string())
    }

    fn not_regular(name: &str) -> Self {
        Self::bad(format!("{name} is not a regular file."))
    }

    fn too_large(name: &str) -> Self {
        Self::bad(format!("{name} is larger than 1 MB."))
    }
}

fn absolute(path: &Path) -> PathBuf {
    let joined = if path.is_absolute() {
        path.to_path_buf()
    } else {
        std::env::current_dir().unwrap_or_default().join(path)
    };
    let mut out = PathBuf::new();
    for component in joined.components() {
        match component {
            Component::CurDir => {}
            Component::ParentDir => {
                out.pop();
            }
            other => out.push(other.as_os_str()),
        }
    }
    out
}

fn canonical_or_absolute(root: &Path) -> PathBuf {
    let given = absolute(root);
    fs::canonicalize(&given).unwrap_or(given)
}

/// `safepath.check_within`: the path when it lies under root through real directories only.
fn check_within(root: &Path, path: &Path) -> Result<PathBuf, RuleIoError> {
    let given = absolute(root);
    let candidate = absolute(path);
    let relative = match candidate.strip_prefix(&given) {
        Ok(relative) => relative.to_path_buf(),
        Err(_) => {
            return Err(RuleIoError::bad(format!("{} is outside {}", path.display(), root.display())))
        }
    };
    if relative.as_os_str().is_empty() {
        return Err(RuleIoError::bad(format!("{} is the root itself", path.display())));
    }
    if relative.components().any(|component| matches!(component, Component::ParentDir | Component::CurDir)) {
        return Err(RuleIoError::bad(format!(
            "{} is not a plain path under {}",
            path.display(),
            root.display()
        )));
    }
    let real = canonical_or_absolute(root);
    if !real.is_dir() {
        return Err(RuleIoError::bad(format!("{} is not a directory", real.display())));
    }
    let parts: Vec<_> = relative.components().collect();
    let mut walked = real.clone();
    if parts.len() > 1 {
        for part in &parts[..parts.len() - 1] {
            walked.push(part.as_os_str());
            match fs::symlink_metadata(&walked) {
                Ok(meta) => {
                    if meta.file_type().is_symlink() || !meta.is_dir() {
                        return Err(RuleIoError::bad(format!(
                            "{} is a link or not a directory",
                            walked.display()
                        )));
                    }
                }
                Err(error) if error.kind() == ErrorKind::NotFound => break,
                Err(error) => return Err(RuleIoError::from_io(error)),
            }
        }
    }
    Ok(real.join(&relative))
}

/// `safepath.make_parents`: create missing folders below root, refusing any link on the way.
fn make_parents(root: &Path, path: &Path) -> Result<(), RuleIoError> {
    let checked = check_within(root, path)?;
    let real = canonical_or_absolute(root);
    let relative = checked.strip_prefix(&real).map_err(|_| RuleIoError::bad("Invalid path."))?.to_path_buf();
    let parts: Vec<_> = relative.components().collect();
    let mut current = real;
    if parts.len() > 1 {
        for part in &parts[..parts.len() - 1] {
            current.push(part.as_os_str());
            match fs::create_dir(&current) {
                Ok(()) => {}
                Err(error) if error.kind() == ErrorKind::AlreadyExists => {
                    let meta = fs::symlink_metadata(&current).map_err(RuleIoError::from_io)?;
                    if meta.file_type().is_symlink() || !meta.is_dir() {
                        return Err(RuleIoError::bad(format!(
                            "{} is a link or not a directory",
                            current.display()
                        )));
                    }
                }
                Err(error) => return Err(RuleIoError::from_io(error)),
            }
        }
    }
    Ok(())
}

/// `project_rules.valid(name)` with the exact case-sensitive names.
pub fn valid(name: &str) -> bool {
    valid_rule_name(name)
}

/// `project_rules._rule_files`: fixed rule files then each group's valid matching entries, sorted.
fn rule_files(root: &Path) -> Result<Vec<String>, RuleIoError> {
    let mut files = Vec::new();
    for name in RULE_FIXED {
        let path = root.join(name);
        let Ok(checked) = check_within(root, &path) else {
            continue;
        };
        match fs::symlink_metadata(&checked) {
            Ok(_) => files.push(name.to_string()),
            Err(error) if error.kind() == ErrorKind::NotFound => continue,
            Err(error) => return Err(RuleIoError::from_io(error)),
        }
    }
    for (parent, suffix) in RULE_GROUPS {
        let pattern = root.join(parent).join(format!("*{suffix}"));
        let Ok(checked) = check_within(root, &pattern) else {
            continue;
        };
        let Some(directory) = checked.parent() else { continue };
        let Ok(entries) = fs::read_dir(directory) else { continue };
        let mut found = Vec::new();
        for entry in entries.flatten() {
            let Some(file_name) = entry.file_name().to_str().map(str::to_string) else {
                continue;
            };
            let name = format!("{parent}/{file_name}");
            if !valid(&name) || entry.path().is_dir() {
                continue;
            }
            found.push((file_name, name));
        }
        found.sort_by(|left, right| left.0.cmp(&right.0));
        files.extend(found.into_iter().map(|(_, name)| name));
    }
    Ok(files)
}

/// `project_rules.catalog`: available rule files, templates and the first file's text.
pub fn catalog(root: &Path) -> Value {
    let mut rules = Map::new();
    match rule_files(root) {
        Ok(files) => {
            let first = files.first().cloned();
            rules.insert("files".to_string(), json!(files));
            rules.insert("templates".to_string(), json!(rule_templates()));
            if let Some(first) = first {
                match read(root, &first) {
                    Ok(text) => {
                        rules.insert("text".to_string(), json!(text));
                    }
                    Err(error) => {
                        rules.insert("error".to_string(), json!(error.message));
                    }
                }
            }
        }
        Err(error) => {
            rules.insert("error".to_string(), json!(error.message));
        }
    }
    Value::Object(rules)
}

/// `project_rules.read` for a plain string name.
pub fn read(root: &Path, name: &str) -> Result<Option<String>, RuleIoError> {
    if !valid(name) {
        return Err(RuleIoError::bad(UNKNOWN_RULE));
    }
    let path = check_within(root, &root.join(name))?;
    let info = match fs::symlink_metadata(&path) {
        Ok(info) => info,
        Err(error) if error.kind() == ErrorKind::NotFound => return Ok(None),
        Err(error) => return Err(RuleIoError::from_io(error)),
    };
    if info.file_type().is_symlink() || !info.is_file() {
        return Err(RuleIoError::not_regular(name));
    }
    if info.len() > RULE_MAX_BYTES as u64 {
        return Err(RuleIoError::too_large(name));
    }
    let bytes = fs::read(&path).map_err(RuleIoError::from_io)?;
    match String::from_utf8(bytes) {
        Ok(text) => Ok(Some(text)),
        Err(error) => {
            let message = utf8_decode_message(error.as_bytes(), &error.utf8_error());
            Err(RuleIoError::bad(message))
        }
    }
}

/// `project_rules.read` when the name comes from request JSON (`isinstance(name, str)` first).
pub fn read_value(root: &Path, name: &Value) -> Result<Option<String>, RuleIoError> {
    let Some(name) = name.as_str() else {
        return Err(RuleIoError::bad(UNKNOWN_RULE));
    };
    read(root, name)
}

fn previous_matches(old: Option<&str>, previous: Option<&Value>) -> bool {
    match (old, previous) {
        (None, Some(Value::Null)) => true,
        (Some(old), Some(Value::String(previous))) => old == previous,
        _ => false,
    }
}

static TEMP_COUNTER: AtomicU64 = AtomicU64::new(0);

fn create_temp(parent: &Path) -> Result<PathBuf, RuleIoError> {
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|now| now.as_nanos())
        .unwrap_or(0);
    for _ in 0..16 {
        let seq = TEMP_COUNTER.fetch_add(1, Ordering::Relaxed);
        let path = parent.join(format!(".rule-{}-{nanos}-{seq}.tmp", std::process::id()));
        match OpenOptions::new().write(true).create_new(true).open(&path) {
            Ok(file) => {
                let _ = file;
                return Ok(path);
            }
            Err(error) if error.kind() == ErrorKind::AlreadyExists => continue,
            Err(error) => return Err(RuleIoError::from_io(error)),
        }
    }
    Err(RuleIoError::bad("could not create a temporary rule file"))
}

/// `project_rules.write_file`: atomic replace, preserving the existing file's mode when replacing.
pub fn write_file(path: &Path, raw: &[u8], existing: bool) -> Result<(), RuleIoError> {
    let parent = path.parent().ok_or_else(|| RuleIoError::bad("Invalid path."))?;
    let tmp = create_temp(parent)?;
    let result = (|| -> Result<(), RuleIoError> {
        {
            let mut file = OpenOptions::new().write(true).truncate(true).open(&tmp).map_err(RuleIoError::from_io)?;
            file.write_all(raw).map_err(RuleIoError::from_io)?;
        }
        if existing {
            let metadata = fs::metadata(path).map_err(RuleIoError::from_io)?;
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                let mode = metadata.permissions().mode() & 0o777;
                fs::set_permissions(&tmp, fs::Permissions::from_mode(mode)).map_err(RuleIoError::from_io)?;
            }
            #[cfg(not(unix))]
            {
                fs::set_permissions(&tmp, metadata.permissions()).map_err(RuleIoError::from_io)?;
            }
        }
        fs::rename(&tmp, path).map_err(RuleIoError::from_io)
    })();
    if result.is_err() {
        let _ = fs::remove_file(&tmp);
    }
    result
}

/// `project_rules.save`: validate previous content/import source, keep CRLF, enforce 1 MB and write.
pub fn save(root: &Path, data: &Value) -> Result<String, RuleIoError> {
    let object = data.as_object();
    let text = object.and_then(|map| map.get("text")).and_then(Value::as_str);
    let previous = object.and_then(|map| map.get("previous"));
    let Some(text) = text.filter(|_| previous.is_some()) else {
        return Err(RuleIoError::bad(MISSING_CONTENT));
    };
    let name_value = object.and_then(|map| map.get("name")).unwrap_or(&Value::Null);
    let old = read_value(root, name_value)?;
    let Some(name) = name_value.as_str() else {
        return Err(RuleIoError::bad(UNKNOWN_RULE));
    };
    if !previous_matches(old.as_deref(), previous) {
        return Err(RuleIoError::conflict(format!(
            "{name} changed. Refresh the project before saving."
        )));
    }
    let mut result = text.to_string();
    if let Some(source) = object.and_then(|map| map.get("source")) {
        let source_is_target = source.as_str() == Some(RULE_TARGET);
        if name != RULE_TARGET || source_is_target {
            return Err(RuleIoError::bad(IMPORT_ONLY_TARGET));
        }
        let source_text = read_value(root, source)?;
        if source_text.as_deref() != Some(text) {
            return Err(RuleIoError::conflict(
                "Source changed. Refresh the project before importing.",
            ));
        }
    } else if old.as_deref().is_some_and(|old| old.contains("\r\n")) {
        result = result.replace("\r\n", "\n").replace('\n', "\r\n");
    }
    if result.len() > RULE_MAX_BYTES {
        return Err(RuleIoError::too_large(name));
    }
    let path = root.join(name);
    make_parents(root, &path)?;
    write_file(&path, result.as_bytes(), old.is_some())?;
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::fs;

    #[test]
    fn catalog_lists_fixed_and_group_rules_in_order_and_skips_invalid_names() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path();
        let paths = [
            "AGENTS.md",
            "CLAUDE.md",
            "GEMINI.md",
            "AGENTS.override.md",
            ".claude/CLAUDE.md",
            "CLAUDE.local.md",
            ".github/copilot-instructions.md",
            ".claude/rules/test.md",
            ".cursor/rules/review.mdc",
            ".github/instructions/doc.instructions.md",
        ];
        for name in paths
            .iter()
            .chain(["sub/AGENTS.md", ".cursor/rules/other.md", ".github/instructions/readme.md"].iter())
        {
            let path = root.join(name);
            fs::create_dir_all(path.parent().unwrap()).unwrap();
            fs::write(path, *name).unwrap();
        }
        let rules = catalog(root);
        assert_eq!(rules["files"], json!(paths));
        assert_eq!(rules["templates"].as_array().unwrap().len(), RULE_FIXED.len() + RULE_GROUPS.len());
        assert_eq!(rules["text"], "AGENTS.md");
        assert!(rules.get("error").is_none());
        for name in ["unknown.md", "sub/AGENTS.md", ".cursor/rules/../escape.mdc", ".claude/rules/..\\escape.md"] {
            assert_eq!(read(root, name).unwrap_err(), RuleIoError { message: UNKNOWN_RULE.into(), status: 400 });
        }
        let missing_root = dir.path().join("missing");
        assert_eq!(catalog(&missing_root)["files"], json!([]));
        assert!(catalog(&missing_root).get("error").is_none());
        assert_eq!(read(root, "CLAUDE.local.md").unwrap().as_deref(), Some("CLAUDE.local.md"));
    }

    #[cfg(unix)]
    #[test]
    fn linked_folders_stay_outside_catalog_and_cannot_be_read_or_written() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().join("project");
        let outside = dir.path().join("outside");
        fs::create_dir_all(&root).unwrap();
        fs::create_dir_all(&outside).unwrap();
        fs::write(outside.join("CLAUDE.md"), b"private").unwrap();
        std::os::unix::fs::symlink(&outside, root.join(".claude")).unwrap();
        let rules = catalog(&root);
        assert_eq!(rules["files"], json!([]));
        assert_eq!(read(&root, ".claude/CLAUDE.md").unwrap_err().status, 400);
        assert!(read(&root, ".claude/CLAUDE.md").unwrap_err().message.contains("is a link or not a directory"));
        let data = json!({"name": ".claude/rules/new.md", "previous": null, "text": "rule"});
        let error = save(&root, &data).unwrap_err();
        assert_eq!(error.status, 400);
        assert!(error.message.contains("is a link or not a directory"));
        assert!(!outside.join("rules/new.md").exists());
    }

    #[test]
    fn save_keeps_crlf_preserves_mode_and_checks_conflicts_and_imports() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path();
        let created = save(root, &json!({"name": "AGENTS.md", "previous": null, "text": "rules\n"})).unwrap();
        assert_eq!(created, "rules\n");
        assert_eq!(fs::read(root.join("AGENTS.md")).unwrap(), b"rules\n");
        assert_eq!(read(root, "AGENTS.md").unwrap().as_deref(), Some("rules\n"));
        assert_eq!(
            save(root, &json!({"name": "AGENTS.md", "previous": "old", "text": "updated\n"})).unwrap_err(),
            RuleIoError { message: "AGENTS.md changed. Refresh the project before saving.".into(), status: 409 }
        );
        fs::write(root.join("AGENTS.md"), b"new\r\n").unwrap();
        assert_eq!(
            save(root, &json!({"name": "AGENTS.md", "previous": "new\r\n", "text": "updated\n"})).unwrap(),
            "updated\r\n"
        );
        assert_eq!(fs::read(root.join("AGENTS.md")).unwrap(), b"updated\r\n");
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            fs::set_permissions(root.join("AGENTS.md"), fs::Permissions::from_mode(0o640)).unwrap();
            assert_eq!(
                save(root, &json!({"name": "AGENTS.md", "previous": "updated\r\n", "text": "next\n"})).unwrap(),
                "next\r\n"
            );
            assert_eq!(fs::metadata(root.join("AGENTS.md")).unwrap().permissions().mode() & 0o777, 0o640);
        }
        fs::write(root.join("CLAUDE.md"), "CLAUDE.md").unwrap();
        let bad_source = save(
            root,
            &json!({"name": "AGENTS.md", "source": "CLAUDE.md", "previous": "next\r\n", "text": "outdated"}),
        )
        .unwrap_err();
        assert_eq!(bad_source.status, 409);
        assert_eq!(bad_source.message, "Source changed. Refresh the project before importing.");
        let stale = save(
            root,
            &json!({"name": "AGENTS.md", "source": "CLAUDE.md", "previous": "outdated", "text": "CLAUDE.md"}),
        )
        .unwrap_err();
        assert_eq!(stale.status, 409);
        let wrong_target = save(
            root,
            &json!({"name": "CLAUDE.md", "source": "AGENTS.md", "previous": "CLAUDE.md", "text": "next\r\n"}),
        )
        .unwrap_err();
        assert_eq!(wrong_target.message, "Import into AGENTS.md only.");
        let imported = save(
            root,
            &json!({"name": "AGENTS.md", "source": "CLAUDE.md", "previous": "next\r\n", "text": "CLAUDE.md"}),
        )
        .unwrap();
        assert_eq!(imported, "CLAUDE.md");
        assert_eq!(fs::read(root.join("AGENTS.md")).unwrap(), b"CLAUDE.md");
        let nested = save(root, &json!({"name": ".claude/rules/new.md", "previous": null, "text": "r\n"})).unwrap();
        assert_eq!(nested, "r\n");
        assert_eq!(fs::read(root.join(".claude/rules/new.md")).unwrap(), b"r\n");
    }

    #[test]
    fn save_reports_missing_content_decode_errors_and_size_limit() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path();
        assert_eq!(
            save(root, &json!({"name": "AGENTS.md", "previous": null})).unwrap_err().message,
            "Missing project rule content."
        );
        assert_eq!(
            save(root, &json!({"name": "AGENTS.md", "text": "x"})).unwrap_err().message,
            "Missing project rule content."
        );
        fs::write(root.join("AGENTS.md"), b"\xff").unwrap();
        let decode = read(root, "AGENTS.md").unwrap_err();
        assert_eq!(decode.status, 400);
        assert!(decode.message.contains("decode"));
        let rules = catalog(root);
        assert_eq!(rules["files"], json!(["AGENTS.md"]));
        assert!(rules.get("error").is_some() && rules.get("text").is_none());
        let failed = save(root, &json!({"name": "AGENTS.md", "previous": null, "text": "updated\n"})).unwrap_err();
        assert_eq!(failed.status, 400);
        assert_eq!(fs::read(root.join("AGENTS.md")).unwrap(), b"\xff");
        let huge = "a".repeat(RULE_MAX_BYTES + 1);
        let too_large = save(root, &json!({"name": "CLAUDE.md", "previous": null, "text": huge})).unwrap_err();
        assert_eq!(too_large, RuleIoError { message: "CLAUDE.md is larger than 1 MB.".into(), status: 400 });
        assert!(!root.join("CLAUDE.md").exists());
        assert_eq!(read(root, "moved.md").unwrap_err().message, UNKNOWN_RULE);
        assert_eq!(read(root, "GEMINI.md").unwrap(), None);
    }
}
