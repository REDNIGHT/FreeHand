//! Pure task-panel write planning from `task_panel.py`: active-path selection, create targets,
//! `update_task` patch/version/title/completion rules and `reopen_task` archive guards.
//! Filesystem reads, hard-link publication and SHA-256 versions stay with the caller.

use crate::checkout::js_truthy;
use crate::task_records::{
    EDIT_FIELDS, is_task_id, matches_task_id, short_id, task_file_error, validate_task,
};
use serde_json::Value;
use std::collections::BTreeSet;

pub const TASK_ID_REQUIRED: &str = "缺少或无效的任务编号";
pub const ACTIVE_FILE_INVALID: &str = "任务文件名无效";
pub const ACTIVE_FILE_CHANGED: &str = "任务文件已变更或存在重名，请刷新后重试";
pub const TASK_VERSION_CONFLICT: &str =
    "任务与其他修改冲突，未覆盖现有内容，请保留输入并刷新后重试";
pub const TASK_ARCHIVE_MISSING: &str = "归档缺失或重复，请重新展开";
pub const TASK_ARCHIVE_CHANGED: &str = "归档已变化，未覆盖，请重新展开";
pub const TASK_REOPEN_DUPLICATE: &str = "同编号任务已存在，未覆盖";
pub const TASK_INVALID_PATCH: &str = "修改字段无效";
pub const TASK_DUPLICATE_TITLE: &str = "同名任务已存在";

fn valid_active_filename(filename: &str, key: &str) -> bool {
    !filename.contains('/') && matches_task_id(filename, key)
}

/// `task_panel.active_path` filename selection. With no filename (absent or JSON null), only the
/// single active file ending in `-{short_id}.json` may be chosen; explicit names must be a plain
/// basename matching the key's short id.
pub fn active_path_name(
    key: &str,
    filename: Option<&Value>,
    active_filenames: &[String],
) -> Result<String, String> {
    if !is_task_id(key) {
        return Err(TASK_ID_REQUIRED.to_string());
    }
    match filename {
        None | Some(Value::Null) => {
            let suffix = format!("-{}.json", short_id(key));
            let mut matches = active_filenames.iter().filter(|name| name.ends_with(&suffix));
            let Some(first) = matches.next() else {
                return Err(ACTIVE_FILE_CHANGED.to_string());
            };
            if matches.next().is_some() {
                return Err(ACTIVE_FILE_CHANGED.to_string());
            }
            Ok(first.clone())
        }
        Some(Value::String(name)) => {
            if valid_active_filename(name, key) {
                Ok(name.clone())
            } else {
                Err(ACTIVE_FILE_INVALID.to_string())
            }
        }
        Some(_) => Err(ACTIVE_FILE_INVALID.to_string()),
    }
}

/// `task_panel.update_task` patch validation before touching the active file:
/// execution patches accept only progress fields and an execution status; ordinary patches must be
/// a non-empty object whose keys are all editable fields.
pub fn validate_update_patch(patch: &Value, execution: bool) -> Result<(), String> {
    if execution {
        return validate_task(patch, true);
    }
    match patch.as_object() {
        Some(object)
            if !object.is_empty()
                && object.keys().all(|key| EDIT_FIELDS.contains(&key.as_str())) =>
        {
            Ok(())
        }
        _ => Err(TASK_INVALID_PATCH.to_string()),
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum UpdateWriteMode {
    /// Same filename: `session._atomic_write_json(source, updated)`.
    AtomicWrite,
    /// Case-only rename of the same existing file: rename, then atomic write.
    RenameThenWrite,
    /// Different target: hard-link create the new file, then unlink the source.
    CreateThenRemove,
}

#[derive(Debug, Clone, PartialEq)]
pub struct UpdateTaskPlan {
    pub task: Value,
    pub filename: String,
    pub mode: UpdateWriteMode,
}

pub struct UpdateTaskInput<'a> {
    pub key: &'a str,
    pub expected_digest: Option<&'a str>,
    pub current_digest: &'a str,
    pub source_filename: &'a str,
    pub patch: &'a Value,
    pub now: &'a str,
    pub execution: bool,
    /// `Board(root).active.get(key) == item` (JSON value equality).
    pub board_active_matches: bool,
    /// Normalised `title_key` values currently present on the board.
    pub board_titles: &'a BTreeSet<String>,
    /// `target.is_file() && !is_link(target) && source.samefile(target)` for the renamed target.
    pub case_target_same_file: bool,
}

/// `task_panel.update_task` after `load_active` has resolved and parsed the source file.
/// `title_key` / `task_name` / `casefold` inject the Unicode-sensitive operations as callbacks.
pub fn plan_update_task(
    input: &UpdateTaskInput<'_>,
    item: &Value,
    title_key: &dyn Fn(&str) -> String,
    task_name: &dyn Fn(&Value) -> String,
    casefold: &dyn Fn(&str) -> String,
) -> Result<UpdateTaskPlan, String> {
    validate_update_patch(input.patch, input.execution)?;
    if input.expected_digest != Some(input.current_digest) {
        return Err(TASK_VERSION_CONFLICT.to_string());
    }
    let Some(source) = item.as_object() else {
        return Err("任务名称不能为空".to_string());
    };
    let patch = input.patch.as_object().ok_or_else(|| TASK_INVALID_PATCH.to_string())?;
    let mut updated_object = source.clone();
    for (key, value) in patch {
        updated_object.insert(key.clone(), value.clone());
    }
    updated_object.insert("updated_at".into(), Value::String(input.now.to_string()));
    let mut updated = Value::Object(updated_object);
    validate_task(&updated, false)?;
    let original_title = source
        .get("title")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    let updated_title = updated
        .get("title")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    if patch.contains_key("title") {
        let before = title_key(&original_title);
        let after = title_key(&updated_title);
        if before != after {
            if !input.board_active_matches {
                return Err(format!("{} 已变化，未覆盖", input.key));
            }
            if input.board_titles.contains(&after) {
                return Err(TASK_DUPLICATE_TITLE.to_string());
            }
        }
    }
    let is_completed = updated.get("status").and_then(Value::as_str) == Some("completed");
    let completed_at = source
        .get("completed_at")
        .filter(|value| js_truthy(Some(value)))
        .cloned();
    if let Some(object) = updated.as_object_mut() {
        if is_completed {
            object.insert(
                "completed_at".into(),
                completed_at.unwrap_or_else(|| Value::String(input.now.to_string())),
            );
        } else {
            object.remove("completed_at");
        }
    }
    let filename = if original_title != updated_title {
        task_name(&updated)
    } else {
        input.source_filename.to_string()
    };
    let mode = if filename == input.source_filename {
        UpdateWriteMode::AtomicWrite
    } else if casefold(&filename) == casefold(input.source_filename) && input.case_target_same_file {
        UpdateWriteMode::RenameThenWrite
    } else {
        UpdateWriteMode::CreateThenRemove
    };
    Ok(UpdateTaskPlan { task: updated, filename, mode })
}

/// `task_panel.create_task` target resolution: `filename or task_name(item)` validated via
/// `active_path`; a hard-link `FileExistsError` surfaces `active/{name} 已存在，未覆盖`.
pub fn create_task_name(
    key: &str,
    filename: Option<&str>,
    active_filenames: &[String],
    derive_name: &dyn Fn() -> String,
) -> Result<String, String> {
    let chosen = match filename {
        Some(name) if !name.is_empty() => name.to_string(),
        _ => derive_name(),
    };
    active_path_name(key, Some(&Value::String(chosen)), active_filenames)
}

pub fn active_exists_error(filename: &str) -> String {
    format!("active/{filename} 已存在，未覆盖")
}

/// `task_panel.reopen_task` archive selection. With no filename (absent/null), exactly one archive
/// filename may match the key's short id; an explicit filename must be a string present in archives.
pub fn select_reopen_archive(
    key: &str,
    filename: Option<&Value>,
    archive_files: &BTreeSet<String>,
) -> Result<String, String> {
    if !is_task_id(key) {
        return Err(TASK_ID_REQUIRED.to_string());
    }
    match filename {
        None | Some(Value::Null) => {
            let mut matches = archive_files.iter().filter(|name| matches_task_id(name, key));
            let Some(first) = matches.next() else {
                return Err(TASK_ARCHIVE_MISSING.to_string());
            };
            if matches.next().is_some() {
                return Err(TASK_ARCHIVE_MISSING.to_string());
            }
            Ok(first.clone())
        }
        Some(Value::String(name)) if archive_files.contains(name) => Ok(name.clone()),
        _ => Err(TASK_ARCHIVE_MISSING.to_string()),
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct ReopenTaskPlan {
    pub task: Value,
    pub filename: String,
    /// `len(files) - 1` after moving the archive back to active.
    pub remaining: usize,
}

/// `task_panel.reopen_task` after the archive file was parsed with `archived=true`: checks the
/// version, clears `completed_at`, sets `status=todo` and computes the remaining archive count.
pub fn plan_reopen_task(
    key: &str,
    filename: Option<&Value>,
    archive_files: &BTreeSet<String>,
    item: &Value,
    current_digest: &str,
    expected_digest: Option<&str>,
) -> Result<ReopenTaskPlan, String> {
    let selected = select_reopen_archive(key, filename, archive_files)?;
    if expected_digest != Some(current_digest) {
        return Err(TASK_ARCHIVE_CHANGED.to_string());
    }
    let Some(mut object) = item.as_object().cloned() else {
        return Err("任务名称不能为空".to_string());
    };
    object.remove("completed_at");
    object.insert("status".into(), Value::String("todo".into()));
    Ok(ReopenTaskPlan {
        task: Value::Object(object),
        filename: selected,
        remaining: archive_files.len().saturating_sub(1),
    })
}

/// `reopen_task` duplicate-id guard: active files matching the key's short id (except the archive
/// filename itself) are parsed; a valid task carrying the same full id blocks reopening, while
/// parse errors surface as `active/name：...`.
pub fn check_reopen_duplicate(
    key: &str,
    archive_filename: &str,
    active_entries: &[(String, Result<Value, String>)],
) -> Result<(), String> {
    for (filename, loaded) in active_entries {
        if filename == archive_filename || !matches_task_id(filename, key) {
            continue;
        }
        match loaded {
            Ok(item) => {
                if item.get("id").and_then(Value::as_str) == Some(key) {
                    return Err(TASK_REOPEN_DUPLICATE.to_string());
                }
            }
            Err(error) => {
                return Err(task_file_error("active", filename, error));
            }
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn normalize(title: &str) -> String {
        title.to_lowercase().replace(' ', "")
    }

    fn derive_name(item: &Value) -> String {
        let title = item.get("title").and_then(Value::as_str).unwrap_or("任务");
        let key = item.get("id").and_then(Value::as_str).unwrap_or("T-000000000000");
        format!("{title}-{}.json", short_id(key))
    }

    fn casefold(text: &str) -> String {
        text.to_lowercase()
    }

    fn strings(items: &[&str]) -> Vec<String> {
        items.iter().map(|item| item.to_string()).collect()
    }

    #[test]
    fn active_path_validates_ids_and_requires_single_match_without_filename() {
        assert_eq!(
            active_path_name("bad", None, &[]),
            Err(TASK_ID_REQUIRED.to_string())
        );
        assert_eq!(
            active_path_name("T-abcdef012345", None, &[]),
            Err(ACTIVE_FILE_CHANGED.to_string())
        );
        let names = strings(&["-abcdef01.json", "Other-abcdef02.json"]);
        assert_eq!(
            active_path_name("T-abcdef012345", None, &names).unwrap(),
            "-abcdef01.json"
        );
        let names = strings(&["A-abcdef01.json", "B-abcdef01.json"]);
        assert_eq!(
            active_path_name("T-abcdef012345", None, &names),
            Err(ACTIVE_FILE_CHANGED.to_string())
        );
        assert_eq!(
            active_path_name("T-abcdef012345", Some(&json!("A-abcdef01.json")), &names).unwrap(),
            "A-abcdef01.json"
        );
        for filename in [json!("A-abcdef02.json"), json!("./A-abcdef01.json"), json!(7)] {
            assert_eq!(
                active_path_name("T-abcdef012345", Some(&filename), &names),
                Err(ACTIVE_FILE_INVALID.to_string())
            );
        }
    }

    #[test]
    fn update_task_patch_version_and_completion_rules() {
        let key = "T-abcdef012345";
        assert_eq!(validate_update_patch(&json!({}), false), Err(TASK_INVALID_PATCH.into()));
        assert_eq!(
            validate_update_patch(&json!({"id": "x"}), false),
            Err(TASK_INVALID_PATCH.into())
        );
        assert_eq!(
            validate_update_patch(&json!({"status": "completed"}), true),
            Err("执行结果应为进行中、待验收、待确认或已阻塞".into())
        );
        assert_eq!(
            validate_update_patch(&json!({"title": "x", "status": "in_progress"}), true),
            Err(TASK_INVALID_PATCH.into())
        );
        let empty = BTreeSet::new();
        let item = json!({
            "id": key, "title": "Ship", "status": "todo", "created_at": "2026-01-01T00:00:00Z"
        });
        let patch = json!({"status": "completed"});
        let input = UpdateTaskInput {
            key,
            expected_digest: Some("stale"),
            current_digest: "v1",
            source_filename: "Ship-abcdef01.json",
            patch: &patch,
            now: "2026-01-02T00:00:00+00:00",
            execution: false,
            board_active_matches: true,
            board_titles: &empty,
            case_target_same_file: false,
        };
        assert_eq!(
            plan_update_task(&input, &item, &normalize, &derive_name, &casefold),
            Err(TASK_VERSION_CONFLICT.into())
        );
        let input = UpdateTaskInput {
            expected_digest: Some("v1"),
            ..input
        };
        let completed = plan_update_task(&input, &item, &normalize, &derive_name, &casefold).unwrap();
        assert_eq!(completed.filename, "Ship-abcdef01.json");
        assert_eq!(completed.mode, UpdateWriteMode::AtomicWrite);
        assert_eq!(completed.task["completed_at"], "2026-01-02T00:00:00+00:00");
        assert_eq!(completed.task["updated_at"], "2026-01-02T00:00:00+00:00");

        let completed_item = json!({
            "id": key, "title": "Ship", "status": "completed",
            "completed_at": "2026-01-01T12:00:00Z"
        });
        let keep_patch = json!({"summary": "done"});
        let input = UpdateTaskInput {
            key,
            expected_digest: Some("v1"),
            current_digest: "v1",
            source_filename: "Ship-abcdef01.json",
            patch: &keep_patch,
            now: "2026-01-02T00:00:00+00:00",
            execution: false,
            board_active_matches: true,
            board_titles: &empty,
            case_target_same_file: false,
        };
        let kept = plan_update_task(&input, &completed_item, &normalize, &derive_name, &casefold).unwrap();
        assert_eq!(kept.task["completed_at"], "2026-01-01T12:00:00Z");

        let reopen_patch = json!({"status": "todo"});
        let input = UpdateTaskInput {
            patch: &reopen_patch,
            ..input
        };
        let reopened = plan_update_task(&input, &completed_item, &normalize, &derive_name, &casefold).unwrap();
        assert!(reopened.task.get("completed_at").is_none());
        assert_eq!(reopened.task["status"], "todo");
    }

    #[test]
    fn update_task_title_guards_and_filename_modes() {
        let key = "T-abcdef012345";
        let item = json!({
            "id": key, "title": "Ship", "status": "completed",
            "completed_at": "2026-01-01T12:00:00Z"
        });
        let empty = BTreeSet::new();
        let normalize_and_plan = |patch: &Value,
                                  active_matches: bool,
                                  titles: &BTreeSet<String>,
                                  same_file: bool| {
            let input = UpdateTaskInput {
                key,
                expected_digest: Some("v1"),
                current_digest: "v1",
                source_filename: "Ship-abcdef01.json",
                patch,
                now: "2026-01-02T00:00:00+00:00",
                execution: false,
                board_active_matches: active_matches,
                board_titles: titles,
                case_target_same_file: same_file,
            };
            plan_update_task(&input, &item, &normalize, &derive_name, &casefold)
        };
        let patch = json!({"title": "New title"});
        let plan = normalize_and_plan(&patch, true, &empty, false).unwrap();
        assert_eq!(plan.filename, "New title-abcdef01.json");
        assert_eq!(plan.mode, UpdateWriteMode::CreateThenRemove);

        let patch = json!({"title": "ship"});
        let plan = normalize_and_plan(&patch, true, &empty, false).unwrap();
        assert_eq!(plan.filename, "ship-abcdef01.json");
        assert_eq!(plan.mode, UpdateWriteMode::CreateThenRemove);

        let patch = json!({"title": "SHIP"});
        let plan = normalize_and_plan(&patch, true, &empty, true).unwrap();
        assert_eq!(plan.mode, UpdateWriteMode::RenameThenWrite);

        let patch = json!({"title": "Ship"});
        let plan = normalize_and_plan(&patch, false, &empty, false).unwrap();
        assert_eq!(plan.filename, "Ship-abcdef01.json");
        assert_eq!(plan.mode, UpdateWriteMode::AtomicWrite);

        let mut titles = BTreeSet::new();
        titles.insert(normalize("Other"));
        let patch = json!({"title": "Other"});
        assert_eq!(
            normalize_and_plan(&patch, false, &titles, false),
            Err(format!("{key} 已变化，未覆盖"))
        );
        assert_eq!(
            normalize_and_plan(&patch, true, &titles, false),
            Err(TASK_DUPLICATE_TITLE.into())
        );
    }

    #[test]
    fn create_reopen_and_duplicate_guards() {
        let key = "T-abcdef012345";
        let names = strings(&["Ship-abcdef01.json"]);
        assert_eq!(
            create_task_name(key, None, &names, &|| "Derived-abcdef01.json".into()).unwrap(),
            "Derived-abcdef01.json"
        );
        assert_eq!(
            create_task_name(key, Some("New-abcdef01.json"), &names, &|| "unused".into()).unwrap(),
            "New-abcdef01.json"
        );
        assert_eq!(
            create_task_name(key, Some(""), &names, &|| "New-abcdef01.json".into()).unwrap(),
            "New-abcdef01.json"
        );
        assert_eq!(
            create_task_name(key, Some("bad/name.json"), &names, &|| "unused".into()),
            Err(ACTIVE_FILE_INVALID.into())
        );
        assert_eq!(
            active_exists_error("Ship-abcdef01.json"),
            "active/Ship-abcdef01.json 已存在，未覆盖"
        );

        let archives = BTreeSet::from([
            "Ship-abcdef01.json".to_string(),
            "Other-abcdef02.json".to_string(),
        ]);
        assert_eq!(
            select_reopen_archive(key, None, &archives).unwrap(),
            "Ship-abcdef01.json"
        );
        assert_eq!(
            select_reopen_archive(key, Some(&json!(5)), &archives),
            Err(TASK_ARCHIVE_MISSING.into())
        );
        assert_eq!(
            select_reopen_archive("T-111111111111", None, &archives),
            Err(TASK_ARCHIVE_MISSING.into())
        );
        assert_eq!(
            select_reopen_archive("bad", None, &archives),
            Err(TASK_ID_REQUIRED.into())
        );
        let archived = json!({
            "id": key, "title": "Ship", "status": "completed",
            "completed_at": "2026-01-01T00:00:00Z"
        });
        let plan = plan_reopen_task(key, None, &archives, &archived, "v1", Some("v1")).unwrap();
        assert_eq!(plan.task["status"], "todo");
        assert!(plan.task.get("completed_at").is_none());
        assert_eq!(plan.filename, "Ship-abcdef01.json");
        assert_eq!(plan.remaining, 1);
        assert_eq!(
            plan_reopen_task(key, None, &archives, &archived, "v1", Some("old")),
            Err(TASK_ARCHIVE_CHANGED.into())
        );
        assert_eq!(
            plan_reopen_task(key, None, &archives, &archived, "v1", None),
            Err(TASK_ARCHIVE_CHANGED.into())
        );
        let active = vec![
            ("Ship-abcdef01.json".to_string(), Ok(archived.clone())),
            (
                "Other-abcdef02.json".to_string(),
                Ok(json!({"id": "T-abcdef019999"})),
            ),
        ];
        assert_eq!(check_reopen_duplicate(key, "Ship-abcdef01.json", &active), Ok(()));
        let conflict = vec![("Other-abcdef01.json".to_string(), Ok(archived.clone()))];
        assert_eq!(
            check_reopen_duplicate(key, "Ship-abcdef01.json", &conflict),
            Err(TASK_REOPEN_DUPLICATE.into())
        );
        let broken = vec![("Bad-abcdef01.json".to_string(), Err("oops".to_string()))];
        assert_eq!(
            check_reopen_duplicate(key, "Ship-abcdef01.json", &broken),
            Err("active/Bad-abcdef01.json：oops".into())
        );
    }
}
