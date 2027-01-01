//! `task_panel.Board` import and refresh decisions: preparing rows for `add`, partial publication
//! errors and archived-entry guards. Disk access and Unicode title normalisation stay with callers.

use crate::task_records::{
    DETAIL_FIELDS, EDIT_FIELDS, PROGRESS_FIELDS, archive_name_parts, short_id, validate_task,
};
use serde_json::{Map, Value, json};
use std::collections::{BTreeMap, BTreeSet};

pub const TASK_ROWS_REQUIRED: &str = "需要任务数组";
pub const TASK_ROW_INVALID: &str = "任务格式无效";
pub const TASK_ID_GENERATED: &str = "编号由应用生成";
pub const TASK_DUPLICATE_TITLE: &str = "同名任务已存在";
pub const TASK_REFERENCE_RELATIVE: &str = "关联资料须使用工作树相对路径";
pub const TASK_ID_COLLISION: &str = "任务编号冲突，请重试";
pub const TASK_ARCHIVE_EXISTS: &str = "归档已存在，已保留原文件";
pub const TASK_CHANGED_NOT_ARCHIVED: &str = "任务已变更，未归档";

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum TaskAddError {
    Message(String),
    WriteFailed {
        saved: usize,
        remaining: usize,
        title: String,
        error: String,
        discover: bool,
    },
}

impl TaskAddError {
    /// `Board.add` surfaces validation errors verbatim. A discovery import write failure reports
    /// how many files were already published; an ordinary add re-surfaces the write error.
    pub fn message(&self) -> String {
        match self {
            Self::Message(message) => message.clone(),
            Self::WriteFailed { discover: true, saved, remaining, title, error } => {
                import_write_failure_note(*saved, *remaining, title, error)
            }
            Self::WriteFailed { error, .. } => error.clone(),
        }
    }
}

pub fn import_write_failure_note(saved: usize, remaining: usize, title: &str, error: &str) -> String {
    format!(
        "上次整理新增 {saved} 项，写入失败 1 项，未处理 {remaining} 项。失败任务「{title}」：{error}"
    )
}

fn allowed_import_field(key: &str, discover: bool) -> bool {
    if discover && key == "user_note" {
        return false;
    }
    EDIT_FIELDS.contains(&key) || PROGRESS_FIELDS.contains(&key) || DETAIL_FIELDS.contains(&key)
}

/// `Path(ref).parts and not Path(ref).anchor and '..' not in Path(ref).parts` on POSIX.
pub fn valid_relative_reference(reference: &str) -> bool {
    if reference.starts_with('/') {
        return false;
    }
    let mut has_part = false;
    for part in reference.split('/') {
        if part.is_empty() || part == "." {
            continue;
        }
        if part == ".." {
            return false;
        }
        has_part = true;
    }
    has_part
}

pub struct BoardAddContext<'a> {
    pub discover: bool,
    pub existing_titles: &'a BTreeSet<String>,
    pub existing_ids: &'a BTreeSet<String>,
    pub now: &'a str,
}

/// `Board.add` before file publication: validates each row, skips AI suggestions carrying an id
/// or duplicate title, assigns a fresh id and returns the pending items in creation order.
/// `existing_titles` must already contain active titles plus matching archive title keys from
/// `Board._matching_archive_titles`; `normalize_title` is `task_panel.title_key`.
pub fn prepare_board_add(
    rows: &Value,
    context: &BoardAddContext<'_>,
    normalize_title: &dyn Fn(&str) -> String,
    next_id: &mut dyn FnMut() -> String,
) -> Result<Vec<Value>, TaskAddError> {
    let Some(rows) = rows.as_array() else {
        return Err(TaskAddError::Message(TASK_ROWS_REQUIRED.to_string()));
    };
    let mut titles = context.existing_titles.clone();
    let mut pending: Vec<Value> = Vec::new();
    let mut pending_ids = BTreeSet::new();
    for row in rows {
        let Some(row) = row.as_object() else {
            return Err(TaskAddError::Message(TASK_ROW_INVALID.to_string()));
        };
        if context.discover && row.contains_key("id") {
            continue;
        }
        if row.contains_key("id") {
            return Err(TaskAddError::Message(TASK_ID_GENERATED.to_string()));
        }
        let mut item = Map::new();
        item.insert("status".into(), Value::String("todo".into()));
        for (key, value) in row {
            if allowed_import_field(key, context.discover) {
                item.insert(key.clone(), value.clone());
            }
        }
        let item = Value::Object(item);
        validate_task(&item, false).map_err(TaskAddError::Message)?;
        if let Some(references) = item.get("references").and_then(Value::as_array) {
            for reference in references {
                let reference = reference.as_str().unwrap_or("");
                if !valid_relative_reference(reference) {
                    return Err(TaskAddError::Message(TASK_REFERENCE_RELATIVE.to_string()));
                }
            }
        }
        let title = item.get("title").and_then(Value::as_str).unwrap_or("");
        let key_title = normalize_title(title);
        if titles.contains(&key_title) {
            if context.discover {
                continue;
            }
            return Err(TaskAddError::Message(TASK_DUPLICATE_TITLE.to_string()));
        }
        titles.insert(key_title);
        let key = next_id();
        if context.existing_ids.contains(&key) || pending_ids.contains(&key) {
            return Err(TaskAddError::Message(TASK_ID_COLLISION.to_string()));
        }
        pending_ids.insert(key.clone());
        let mut object = item.as_object().cloned().unwrap_or_default();
        object.insert("id".into(), Value::String(key));
        object.insert("created_at".into(), Value::String(context.now.to_string()));
        object.insert("updated_at".into(), Value::String(context.now.to_string()));
        pending.push(Value::Object(object));
    }
    Ok(pending)
}

/// `Board.add` publication loop: writes pending items in order, invoking `on_written` after each
/// successful publication (which updates the board's `active`/`names` maps). If discovery is on,
/// a failure reports already published and remaining counts.
pub fn commit_board_add<W, D>(
    pending: &[Value],
    discover: bool,
    mut write: W,
    mut on_written: D,
) -> Result<(), TaskAddError>
where
    W: FnMut(&Value) -> Result<(), String>,
    D: FnMut(&Value),
{
    for (index, item) in pending.iter().enumerate() {
        if let Err(error) = write(item) {
            let title = item.get("title").and_then(Value::as_str).unwrap_or("").to_string();
            return Err(TaskAddError::WriteFailed {
                saved: index,
                remaining: pending.len() - index - 1,
                title,
                error,
                discover,
            });
        }
        on_written(item);
    }
    Ok(())
}

/// `named = {m[2]: name for name in self.files if (m := _NAMED.fullmatch(name))}`: archive files
/// arrive in sorted filename order, so a later file with the same short id wins the map entry.
pub fn archive_short_ids(files: &BTreeSet<String>) -> BTreeMap<String, String> {
    let mut named = BTreeMap::new();
    for filename in files {
        if let Some((_, short)) = archive_name_parts(filename) {
            named.insert(short.to_string(), filename.clone());
        }
    }
    named
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RefreshDecision {
    Skip,
    Archive { filename: String },
    Issue { reason: String, suspect: bool },
}

/// Per-task decision inside `Board.refresh`.
/// - an active filename already present in archived files is an issue even when not completed;
/// - non-completed tasks are left untouched;
/// - a completed task sharing its short id with any archived filename is marked suspect;
/// - otherwise the source is reloaded and compared before it may be linked into `completed/`.
pub fn refresh_decision(
    item: &Value,
    filename: &str,
    archive_files: &BTreeSet<String>,
    named_short_ids: &BTreeMap<String, String>,
    reloaded: Result<bool, String>,
) -> RefreshDecision {
    if archive_files.contains(filename) {
        return RefreshDecision::Issue {
            reason: TASK_ARCHIVE_EXISTS.to_string(),
            suspect: false,
        };
    }
    if item.get("status").and_then(Value::as_str) != Some("completed") {
        return RefreshDecision::Skip;
    }
    let key = item.get("id").and_then(Value::as_str).unwrap_or("");
    if let Some(other) = named_short_ids.get(&short_id(key)) {
        return RefreshDecision::Issue {
            reason: format!(
                "与 completed/{other} 短编号相同，未归档，请核对两份文件的完整编号"
            ),
            suspect: true,
        };
    }
    match reloaded {
        Ok(true) => RefreshDecision::Archive { filename: filename.to_string() },
        Ok(false) => RefreshDecision::Issue {
            reason: TASK_CHANGED_NOT_ARCHIVED.to_string(),
            suspect: false,
        },
        Err(error) => RefreshDecision::Issue { reason: error, suspect: false },
    }
}

/// `Board.snapshot()['duplicates']`: active keys whose id is suspect or whose filename also
/// exists in the archive map, in the board's `names` insertion order.
pub fn snapshot_duplicates(
    names: &[(String, String)],
    suspects: &BTreeSet<String>,
    archive_files: &BTreeSet<String>,
) -> Vec<String> {
    names
        .iter()
        .filter(|(key, filename)| suspects.contains(key) || archive_files.contains(filename))
        .map(|(key, _)| key.clone())
        .collect()
}

/// Payload fields for one refresh issue entry.
pub fn issue_entry(file: String, reason: String) -> Value {
    json!({"file": file, "reason": reason})
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn normalize(title: &str) -> String {
        title.to_lowercase()
    }

    #[test]
    fn prepares_discovery_rows_and_dedupes_titles_and_ids() {
        let existing_titles: BTreeSet<String> = ["old".to_string()].into_iter().collect();
        let existing_ids: BTreeSet<String> = ["T-000000000001".to_string()].into_iter().collect();
        let context = BoardAddContext {
            discover: true,
            existing_titles: &existing_titles,
            existing_ids: &existing_ids,
            now: "2026-01-02T00:00:00+00:00",
        };
        let rows = json!([
            {"title": "Old", "status": "completed"},
            {"id": "T-0001", "title": "With id"},
            {"title": "New", "priority": "P1", "user_note": "mine", "unknown": 1,
             "references": ["docs/a.md"]},
            {"title": "NEW"},
            {"title": "Third"}
        ]);
        let mut ids = ["T-000000000002", "T-000000000003"].into_iter();
        let pending =
            prepare_board_add(&rows, &context, &normalize, &mut || ids.next().unwrap().into()).unwrap();
        assert_eq!(pending.len(), 2);
        assert_eq!(pending[0]["title"], "New");
        assert_eq!(pending[0]["status"], "todo");
        assert_eq!(pending[0]["priority"], "P1");
        assert_eq!(pending[0]["references"], json!(["docs/a.md"]));
        assert!(!pending[0].as_object().unwrap().contains_key("user_note"));
        assert!(!pending[0].as_object().unwrap().contains_key("unknown"));
        assert_eq!(pending[0]["id"], "T-000000000002");
        assert_eq!(pending[0]["created_at"], "2026-01-02T00:00:00+00:00");
        assert_eq!(pending[0]["updated_at"], "2026-01-02T00:00:00+00:00");
        assert_eq!(pending[1]["id"], "T-000000000003");
    }

    #[test]
    fn add_validation_and_generated_id_rules() {
        let empty_titles = BTreeSet::new();
        let empty_ids = BTreeSet::new();
        let context = BoardAddContext {
            discover: false,
            existing_titles: &empty_titles,
            existing_ids: &empty_ids,
            now: "now",
        };
        let mut next = || "T-000000000009".to_string();
        assert_eq!(
            prepare_board_add(&json!({}), &context, &normalize, &mut next).unwrap_err().message(),
            TASK_ROWS_REQUIRED
        );
        assert_eq!(
            prepare_board_add(&json!([1]), &context, &normalize, &mut next).unwrap_err().message(),
            TASK_ROW_INVALID
        );
        assert_eq!(
            prepare_board_add(&json!([{"title": "x", "id": "T-1"}]), &context, &normalize, &mut next)
                .unwrap_err()
                .message(),
            TASK_ID_GENERATED
        );
        assert_eq!(
            prepare_board_add(&json!([{"title": "x", "status": "bad"}]), &context, &normalize, &mut next)
                .unwrap_err()
                .message(),
            "任务状态无效"
        );
        for reference in ["", ".", "/docs/a.md", "../a.md", "docs/../a.md"] {
            let rows = json!([{"title": "x", "references": [reference]}]);
            assert_eq!(
                prepare_board_add(&rows, &context, &normalize, &mut next).unwrap_err().message(),
                TASK_REFERENCE_RELATIVE
            );
        }
        for reference in ["docs/a.md", "./docs/a.md", "docs//a.md"] {
            let mut ids = ["T-000000000009"].into_iter();
            let rows = json!([{"title": format!("ok {reference}"), "references": [reference]}]);
            assert!(prepare_board_add(&rows, &context, &normalize, &mut || ids.next().unwrap().into()).is_ok());
        }
        let dup = BTreeSet::from(["title".to_string()]);
        let ctx_dup = BoardAddContext {
            discover: false,
            existing_titles: &dup,
            existing_ids: &empty_ids,
            now: "now",
        };
        assert_eq!(
            prepare_board_add(&json!([{"title": "Title"}]), &ctx_dup, &normalize, &mut next)
                .unwrap_err()
                .message(),
            TASK_DUPLICATE_TITLE
        );
        let collide = BTreeSet::from(["T-000000000009".to_string()]);
        let ctx_collide = BoardAddContext {
            discover: false,
            existing_titles: &empty_titles,
            existing_ids: &collide,
            now: "now",
        };
        assert_eq!(
            prepare_board_add(&json!([{"title": "x"}]), &ctx_collide, &normalize, &mut next)
                .unwrap_err()
                .message(),
            TASK_ID_COLLISION
        );
        assert!(!valid_relative_reference("docs/../a"));
        assert!(valid_relative_reference("docs/a.md"));
    }

    #[test]
    fn commit_reports_partial_publication_only_for_discovery() {
        let rows = json!([{"title": "First"}, {"title": "Second"}, {"title": "Third"}]);
        let empty_titles = BTreeSet::new();
        let empty_ids = BTreeSet::new();
        let context = BoardAddContext {
            discover: true,
            existing_titles: &empty_titles,
            existing_ids: &empty_ids,
            now: "now",
        };
        let mut ids = ["T-000000000001", "T-000000000002", "T-000000000003"].into_iter();
        let pending =
            prepare_board_add(&rows, &context, &normalize, &mut || ids.next().unwrap().into()).unwrap();
        let mut written = Vec::new();
        let error = commit_board_add(
            &pending,
            true,
            |item| {
                if item["title"] == "Second" {
                    Err("disk full".into())
                } else {
                    Ok(())
                }
            },
            |item| written.push(item["title"].as_str().unwrap().to_string()),
        )
        .unwrap_err();
        assert_eq!(written, ["First"]);
        assert_eq!(
            error.message(),
            "上次整理新增 1 项，写入失败 1 项，未处理 1 项。失败任务「Second」：disk full"
        );
        assert_eq!(
            error,
            TaskAddError::WriteFailed {
                saved: 1,
                remaining: 1,
                title: "Second".into(),
                error: "disk full".into(),
                discover: true,
            }
        );
        let ordinary = commit_board_add(&pending[..1], false, |_| Err("denied".into()), |_| {}).unwrap_err();
        assert_eq!(ordinary.message(), "denied");
    }

    #[test]
    fn refresh_decisions_guard_archives_short_ids_and_reloads() {
        let mut archive_files = BTreeSet::new();
        archive_files.insert("Old name-abcdef01.json".into());
        archive_files.insert("Other-abcdef02.json".into());
        let named = archive_short_ids(&archive_files);
        assert_eq!(named["abcdef01"], "Old name-abcdef01.json");
        let completed = json!({"id": "T-abcdef010000", "title": "New", "status": "completed"});
        let todo = json!({"id": "T-abcdef010000", "title": "Todo", "status": "todo"});
        assert_eq!(
            refresh_decision(&todo, "Old name-abcdef01.json", &archive_files, &named, Ok(true)),
            RefreshDecision::Issue {
                reason: TASK_ARCHIVE_EXISTS.into(),
                suspect: false,
            }
        );
        assert_eq!(
            refresh_decision(&todo, "Todo-abcdef01.json", &archive_files, &named, Ok(true)),
            RefreshDecision::Skip
        );
        assert_eq!(
            refresh_decision(&completed, "New-abcdef01.json", &archive_files, &named, Ok(true)),
            RefreshDecision::Issue {
                reason: "与 completed/Old name-abcdef01.json 短编号相同，未归档，请核对两份文件的完整编号"
                    .into(),
                suspect: true,
            }
        );
        let fresh = json!({"id": "T-111111111111", "title": "Fresh", "status": "completed"});
        assert_eq!(
            refresh_decision(&fresh, "Fresh-11111111.json", &archive_files, &named, Ok(false)),
            RefreshDecision::Issue {
                reason: TASK_CHANGED_NOT_ARCHIVED.into(),
                suspect: false,
            }
        );
        assert_eq!(
            refresh_decision(&fresh, "Fresh-11111111.json", &archive_files, &named, Err("bad".into())),
            RefreshDecision::Issue {
                reason: "bad".into(),
                suspect: false,
            }
        );
        assert_eq!(
            refresh_decision(&fresh, "Fresh-11111111.json", &archive_files, &named, Ok(true)),
            RefreshDecision::Archive {
                filename: "Fresh-11111111.json".into(),
            }
        );
        let names = vec![
            ("T-abcdef010000".to_string(), "New-abcdef01.json".to_string()),
            ("T-111111111111".to_string(), "Fresh-11111111.json".to_string()),
        ];
        let suspects = BTreeSet::from(["T-abcdef010000".to_string()]);
        assert_eq!(
            snapshot_duplicates(&names, &suspects, &archive_files),
            ["T-abcdef010000"]
        );
        assert_eq!(
            issue_entry("active/x.json".into(), "x".into()),
            json!({"file": "active/x.json", "reason": "x"})
        );
    }

    #[test]
    fn archive_short_ids_prefers_the_last_sorted_filename() {
        let files = BTreeSet::from([
            "A-abcdef01.json".to_string(),
            "B-abcdef01.json".to_string(),
        ]);
        assert_eq!(archive_short_ids(&files)["abcdef01"], "B-abcdef01.json");
        assert_eq!(archive_name_parts("B-abcdef01.json"), Some(("B", "abcdef01")));
    }
}
