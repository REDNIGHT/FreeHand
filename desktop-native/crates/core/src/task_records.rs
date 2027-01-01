//! Task item validation, identity/name matching and archive ordering from `task_panel.py`.
//! Filesystem reads/writes and Unicode title normalisation stay with the caller; this module owns
//! the pure value checks and timestamp arithmetic used by the task board.

use crate::tasks::TASK_STATUSES;
use serde_json::{Map, Value};

pub const EXECUTION_STATUSES: [&str; 4] =
    ["in_progress", "pending_review", "pending_confirmation", "blocked"];
pub const PROGRESS_FIELDS: [&str; 7] = [
    "status",
    "progress",
    "summary",
    "completed",
    "remaining",
    "next_step",
    "blocker",
];
pub const EDIT_FIELDS: [&str; 9] = [
    "title",
    "description",
    "status",
    "progress",
    "priority",
    "value",
    "difficulty",
    "user_note",
    "summary",
];
pub const DETAIL_FIELDS: [&str; 5] = [
    "references",
    "acceptance",
    "dependencies",
    "expected_benefit",
    "plan",
];

pub fn status_exists(status: &str) -> bool {
    TASK_STATUSES.iter().any(|(key, _)| *key == status)
}

fn python_trimmed(text: &str) -> &str {
    text.trim_matches(|ch: char| ch.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&ch))
}

fn check_int_range(item: &Map<String, Value>, key: &str, low: i64, high: i64) -> Result<(), String> {
    let Some(value) = item.get(key) else { return Ok(()) };
    if value.is_null() {
        return Ok(());
    }
    if let Some(number) = value.as_i64()
        && (low..=high).contains(&number)
    {
        return Ok(());
    }
    Err(format!("{key} 应介于 {low} 和 {high} 之间"))
}

fn check_string_array(item: &Map<String, Value>, key: &str) -> Result<(), String> {
    let Some(value) = item.get(key) else { return Ok(()) };
    let Some(values) = value.as_array() else {
        return Err(format!("{key} 应是文本数组"));
    };
    if values.iter().all(Value::is_string) {
        Ok(())
    } else {
        Err(format!("{key} 应是文本数组"))
    }
}

fn check_string(item: &Map<String, Value>, key: &str) -> Result<(), String> {
    match item.get(key) {
        None | Some(Value::String(_)) => Ok(()),
        Some(_) => Err(format!("{key} 应为文本")),
    }
}

fn check_timestamp(item: &Map<String, Value>, key: &str) -> Result<(), String> {
    match item.get(key) {
        None | Some(Value::Null) | Some(Value::String(_)) => Ok(()),
        Some(_) => Err(format!("{key} 应为文本")),
    }
}

/// `task_panel.validate`: `execution` restricts keys to progress fields and accepts only execution
/// statuses; normal validation requires a non-blank title and one of the eight task statuses.
pub fn validate_task(item: &Value, execution: bool) -> Result<(), String> {
    let Some(object) = item.as_object() else {
        return Err(if execution {
            "修改字段无效".to_string()
        } else {
            "任务名称不能为空".to_string()
        });
    };
    if execution {
        if object.keys().any(|key| !PROGRESS_FIELDS.contains(&key.as_str())) {
            return Err("修改字段无效".to_string());
        }
        let status = object.get("status").and_then(Value::as_str);
        if !status.is_some_and(|value| EXECUTION_STATUSES.contains(&value)) {
            return Err("执行结果应为进行中、待验收、待确认或已阻塞".to_string());
        }
    } else {
        let title = object.get("title").and_then(Value::as_str);
        if !title.is_some_and(|value| !python_trimmed(value).is_empty()) {
            return Err("任务名称不能为空".to_string());
        }
        let status = object.get("status").and_then(Value::as_str);
        if !status.is_some_and(status_exists) {
            return Err("任务状态无效".to_string());
        }
    }
    match object.get("priority") {
        None | Some(Value::Null) => {}
        Some(Value::String(value)) if ["P0", "P1", "P2", "P3"].contains(&value.as_str()) => {}
        Some(_) => return Err("任务优先级无效".to_string()),
    }
    check_int_range(object, "progress", 0, 100)?;
    check_int_range(object, "value", 1, 5)?;
    check_int_range(object, "difficulty", 1, 5)?;
    for key in ["references", "acceptance", "completed", "remaining", "dependencies"] {
        check_string_array(object, key)?;
    }
    for key in ["description", "user_note", "summary", "blocker", "next_step", "plan", "expected_benefit"] {
        check_string(object, key)?;
    }
    for key in ["created_at", "updated_at", "completed_at"] {
        check_timestamp(object, key)?;
    }
    Ok(())
}

/// `task_panel.short_id`: the 8-character identity suffix used by task filenames.
pub fn short_id(key: &str) -> String {
    key.chars().skip(2).take(8).collect()
}

/// `T-[0-9a-f]{12}`, ASCII lowercase hex only.
pub fn is_task_id(text: &str) -> bool {
    text.len() == 14
        && text.starts_with("T-")
        && text.as_bytes()[2..].iter().all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(byte))
}

/// `(.+)-([0-9a-f]{8}).json` full match returning `(title prefix, short id)`.
pub fn archive_name_parts(filename: &str) -> Option<(&str, &str)> {
    let stem = filename.strip_suffix(".json")?;
    let (prefix, suffix) = stem.rsplit_once('-')?;
    if prefix.is_empty() || prefix.contains('\n') || suffix.len() != 8 {
        return None;
    }
    if suffix.bytes().all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)) {
        Some((prefix, suffix))
    } else {
        None
    }
}

/// `task_panel.matches_id`: the filename shape must match and its short id must equal the key's.
pub fn matches_task_id(filename: &str, key: &str) -> bool {
    archive_name_parts(filename).is_some_and(|(_, short)| short == short_id(key))
}

/// `task_panel.archive_entries` issue classification for one completed-directory filename.
pub fn archive_entry_issue(filename: &str, is_link: bool, is_file: bool) -> Option<&'static str> {
    if archive_name_parts(filename).is_none() {
        return Some("归档文件名无效，须为任务名称-8位短编号.json");
    }
    if is_link || !is_file {
        return Some("不是普通文件或为符号链接");
    }
    None
}

/// `task_panel._CONFLICT`: a line starting with seven `<` or `>` followed by space/EOL, or a line
/// consisting of exactly seven `=`.
pub fn has_conflict_markers(raw: &str) -> bool {
    raw.split('\n').any(|line| {
        let line = line.strip_suffix('\r').unwrap_or(line);
        line == "======="
            || (line.starts_with("<<<<<<<") || line.starts_with(">>>>>>>"))
                && line.get(7..).is_some_and(|rest| rest.is_empty() || rest.starts_with(' '))
    })
}

fn days_from_civil(year: i64, month: u32, day: u32) -> i64 {
    let y = year - if month <= 2 { 1 } else { 0 };
    let era = if y >= 0 { y } else { y - 399 } / 400;
    let yoe = (y - era * 400) as u64;
    let mp = if month > 2 { month - 3 } else { month + 9 } as u64;
    let doy = (153 * mp + 2) / 5 + day as u64 - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146_097 + doe as i64 - 719_468
}

fn digits(text: &str) -> Option<u32> {
    if text.is_empty() || !text.bytes().all(|byte| byte.is_ascii_digit()) {
        return None;
    }
    text.parse().ok()
}

fn parse_offset(text: &str) -> Option<i64> {
    let sign = match text.as_bytes().first()? {
        b'+' => 1,
        b'-' => -1,
        _ => return None,
    };
    let body = &text[1..];
    let (clock, fraction) = match body.split_once('.') {
        Some((clock, fraction)) => (clock, Some(fraction)),
        None => (body, None),
    };
    let (hours, minutes, seconds) = if let Some((h, m)) = clock.split_once(':') {
        let (m, s) = match m.split_once(':') {
            Some((m, s)) => (m, Some(s)),
            None => (m, None),
        };
        (h, m, s.unwrap_or("0"))
    } else if clock.len() == 2 {
        (&clock[..2], "0", "0")
    } else if clock.len() == 4 {
        (&clock[..2], &clock[2..4], "0")
    } else if clock.len() == 6 {
        (&clock[..2], &clock[2..4], &clock[4..6])
    } else {
        return None;
    };
    if fraction.is_some() {
        // Offsets with seconds may carry a fraction; fromisoformat accepts it, but only up to 6 digits.
        let fraction = fraction?;
        if fraction.is_empty() || fraction.len() > 6 || digits(fraction).is_none() {
            return None;
        }
    }
    let hours = digits(hours)?;
    let minutes = digits(minutes)?;
    let seconds = digits(seconds)?;
    if hours > 23 || minutes > 59 || seconds > 59 {
        return None;
    }
    Some(sign * (i64::from(hours) * 3600 + i64::from(minutes) * 60 + i64::from(seconds)))
}

fn parse_archive_timestamp(stamp: &str) -> Result<i64, String> {
    let error = || format!("Invalid isoformat string: '{stamp}'");
    if stamp.len() < 10 || !stamp.is_ascii() {
        return Err(error());
    }
    let year = digits(&stamp[0..4]).ok_or_else(error)? as i64;
    if stamp.as_bytes()[4] != b'-' {
        return Err(error());
    }
    let month = digits(&stamp[5..7]).ok_or_else(error)?;
    if stamp.as_bytes()[7] != b'-' {
        return Err(error());
    }
    let day = digits(&stamp[8..10]).ok_or_else(error)?;
    if !(1..=12).contains(&month) || !(1..=31).contains(&day) || year == 0 {
        return Err(error());
    }
    let mut rest = stamp.get(10..).unwrap_or("");
    let mut hour = 0u32;
    let mut minute = 0u32;
    let mut second = 0u32;
    let mut micros = 0i64;
    let mut offset = 0i64;
    if !rest.is_empty() {
        // Python's fromisoformat accepts any single character between date and time.
        let separator = rest.chars().next().ok_or_else(error)?;
        if rest.chars().count() < 1 {
            return Err(error());
        }
        rest = &rest[separator.len_utf8()..];
        let time_text = rest.replace('Z', "+00:00");
        let mut zone_at = None;
        for (index, ch) in time_text.char_indices() {
            if index > 0 && (ch == '+' || ch == '-') {
                zone_at = Some(index);
            }
        }
        let (clock, zone) = match zone_at {
            Some(index) => (&time_text[..index], Some(&time_text[index..])),
            None => (time_text.as_str(), None),
        };
        if let Some(zone) = zone {
            offset = parse_offset(zone).ok_or_else(error)?;
        }
        let (clock, fraction) = match clock.split_once('.') {
            Some((clock, fraction)) => (clock, Some(fraction)),
            None => (clock, None),
        };
        let parts: Vec<&str> = if clock.contains(':') {
            clock.split(':').collect()
        } else if clock.len() == 2 || clock.len() == 4 || clock.len() == 6 {
            match clock.len() {
                2 => vec![&clock[0..2]],
                4 => vec![&clock[0..2], &clock[2..4]],
                _ => vec![&clock[0..2], &clock[2..4], &clock[4..6]],
            }
        } else {
            return Err(error());
        };
        if parts.is_empty() || parts.len() > 3 {
            return Err(error());
        }
        hour = digits(parts[0]).ok_or_else(error)?;
        if parts.len() > 1 {
            minute = digits(parts[1]).ok_or_else(error)?;
        }
        if parts.len() > 2 {
            second = digits(parts[2]).ok_or_else(error)?;
        }
        if hour > 23 || minute > 59 || second > 59 {
            return Err(error());
        }
        if let Some(fraction) = fraction {
            if fraction.is_empty() || !fraction.bytes().all(|byte| byte.is_ascii_digit()) {
                return Err(error());
            }
            let padded = format!("{fraction:0<6}");
            micros = i64::from(digits(&padded[..6]).ok_or_else(error)?);
        }
    }
    let local = days_from_civil(year, month, day) * 86_400
        + i64::from(hour) * 3600
        + i64::from(minute) * 60
        + i64::from(second);
    Ok((local - offset) * 1_000_000 + micros)
}

fn min_archive_key() -> i64 {
    days_from_civil(1, 1, 1) * 86_400 * 1_000_000
}

/// `task_panel.archive_time` as a UTC microsecond key. Missing/empty stamps sort as `datetime.min`.
pub fn archive_time_key(item: &Value) -> Result<i64, String> {
    let stamp = ["completed_at", "updated_at", "created_at"]
        .iter()
        .filter_map(|key| item.get(*key))
        .find_map(|value| match value {
            Value::String(text) if !text.is_empty() => Some(Ok(text.as_str())),
            Value::String(_) | Value::Null => None,
            _ => Some(Err("timestamp must be text")),
        });
    let Some(stamp) = stamp else { return Ok(min_archive_key()) };
    parse_archive_timestamp(stamp?)
}

/// `task_panel.list_archived` ordering: newest archive time first; equal keys keep input order.
pub fn sort_archived_items(items: &[Value]) -> Result<Vec<Value>, String> {
    let mut keyed = Vec::with_capacity(items.len());
    for item in items {
        keyed.push((archive_time_key(item)?, item.clone()));
    }
    keyed.sort_by(|left, right| right.0.cmp(&left.0));
    Ok(keyed.into_iter().map(|(_, item)| item).collect())
}

/// Pure checks after a task file has been read: conflict markers, JSON parsing, validation, id
/// shape/key/filename agreement, archived status and (for completed tasks) timestamp parsing.
pub fn parse_task_file(
    raw: &str,
    key: Option<&str>,
    filename: &str,
    archived: bool,
) -> Result<Value, String> {
    if has_conflict_markers(raw) {
        return Err("包含合并冲突标记，请先解决冲突".to_string());
    }
    let item: Value = serde_json::from_str(raw).map_err(|error| error.to_string())?;
    validate_task(&item, false)?;
    let actual = item.get("id").and_then(Value::as_str);
    if !actual.is_some_and(|id| is_task_id(id) && key.is_none_or(|expected| expected == id))
        || !actual.is_some_and(|id| matches_task_id(filename, id))
    {
        return Err("任务编号与文件名不符".to_string());
    }
    if archived && item.get("status").and_then(Value::as_str) != Some("completed") {
        return Err("归档任务不是已完成状态".to_string());
    }
    if item.get("status").and_then(Value::as_str) == Some("completed") {
        archive_time_key(&item)?;
    }
    Ok(item)
}

/// `load_task` wraps every failure with `active/name：...` or `completed/name：...`.
pub fn task_file_error(directory: &str, filename: &str, error: &str) -> String {
    format!("{directory}/{filename}：{error}")
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn validates_normal_and_execution_fields_like_task_panel() {
        assert_eq!(
            validate_task(&json!({"title": "  ", "status": "todo"}), false),
            Err("任务名称不能为空".into())
        );
        assert_eq!(
            validate_task(&json!({"title": "x", "status": "nope"}), false),
            Err("任务状态无效".into())
        );
        assert_eq!(
            validate_task(&json!({"title": "x", "status": "todo", "priority": "P9"}), false),
            Err("任务优先级无效".into())
        );
        assert_eq!(
            validate_task(&json!({"title": "x", "status": "todo", "progress": 101}), false),
            Err("progress 应介于 0 和 100 之间".into())
        );
        assert_eq!(
            validate_task(&json!({"title": "x", "status": "todo", "progress": 10.0}), false),
            Err("progress 应介于 0 和 100 之间".into())
        );
        assert_eq!(
            validate_task(&json!({"title": "x", "status": "todo", "value": true}), false),
            Err("value 应介于 1 和 5 之间".into())
        );
        assert_eq!(
            validate_task(&json!({"title": "x", "status": "todo", "references": ["a", 1]}), false),
            Err("references 应是文本数组".into())
        );
        assert_eq!(
            validate_task(&json!({"title": "x", "status": "todo", "description": null}), false),
            Err("description 应为文本".into())
        );
        let valid = json!({
            "id": "T-abcdef012345", "title": "Ship", "status": "completed", "priority": "P1",
            "progress": 100, "value": 3, "difficulty": null, "references": ["docs/a.md"],
            "description": "", "created_at": "2026-01-01T00:00:00Z", "completed_at": null
        });
        assert_eq!(validate_task(&valid, false), Ok(()));
        assert_eq!(
            validate_task(
                &json!({"status": "in_progress", "progress": 20, "next_step": "commit"}),
                true
            ),
            Ok(())
        );
        assert_eq!(
            validate_task(&json!({"status": "in_progress", "title": "hack"}), true),
            Err("修改字段无效".into())
        );
        assert_eq!(
            validate_task(&json!({"status": "todo"}), true),
            Err("执行结果应为进行中、待验收、待确认或已阻塞".into())
        );
        assert_eq!(validate_task(&json!("x"), true), Err("修改字段无效".into()));
        assert_eq!(validate_task(&json!("x"), false), Err("任务名称不能为空".into()));
    }

    #[test]
    fn matches_ids_and_archive_filename_issues() {
        assert!(is_task_id("T-abcdef012345"));
        assert!(!is_task_id("T-ABCDEF012345"));
        assert!(!is_task_id("T-123"));
        assert_eq!(short_id("T-abcdef012345"), "abcdef01");
        assert_eq!(archive_name_parts("计划 - 设计-优化--abcdef01.json"), Some(("计划 - 设计-优化-", "abcdef01")));
        assert_eq!(archive_name_parts("-abcdef01.json"), None);
        assert_eq!(archive_name_parts("T-abcdef012345.json"), None);
        assert!(matches_task_id("Task-abcdef01.json", "T-abcdef012345"));
        assert!(!matches_task_id("Task-abcdef02.json", "T-abcdef012345"));
        assert!(!matches_task_id("Task-ABCDEF01.json", "T-abcdef012345"));
        assert_eq!(
            archive_entry_issue("bad.json", false, true),
            Some("归档文件名无效，须为任务名称-8位短编号.json")
        );
        assert_eq!(
            archive_entry_issue("Task-abcdef01.json", true, true),
            Some("不是普通文件或为符号链接")
        );
        assert_eq!(archive_entry_issue("Task-abcdef01.json", false, false), Some("不是普通文件或为符号链接"));
        assert_eq!(archive_entry_issue("Task-abcdef01.json", false, true), None);
    }

    #[test]
    fn parses_conflicts_timestamps_and_archive_sort() {
        assert!(has_conflict_markers("<<<<<<< HEAD\n{}\n=======\n>>>>>>> other\n"));
        assert!(has_conflict_markers("a\n=======\nb"));
        assert!(has_conflict_markers(">>>>>>> x"));
        assert!(!has_conflict_markers("<<<<<<<< not marker\n=======x"));
        let first = json!({"id": "T-000000000001", "title": "a", "status": "completed",
            "updated_at": "2026-01-01T00:00:00+00:00"});
        let second = json!({"id": "T-000000000002", "title": "b", "status": "completed",
            "updated_at": "2026-03-01T00:00:00+00:00"});
        let third = json!({"id": "T-000000000003", "title": "c", "status": "completed",
            "updated_at": "2026-03-01T04:00:00+08:00"});
        let sorted = sort_archived_items(&[first.clone(), second.clone(), third.clone()]).unwrap();
        let ids: Vec<&str> = sorted.iter().map(|item| item["id"].as_str().unwrap()).collect();
        assert_eq!(ids, ["T-000000000002", "T-000000000003", "T-000000000001"]);
        assert_eq!(
            archive_time_key(&json!({"created_at": "2026-01-01T08:00:00+08:00"})),
            archive_time_key(&json!({"created_at": "2026-01-01T00:00:00Z"}))
        );
        assert_eq!(
            archive_time_key(&json!({"updated_at": "", "created_at": "2026-01-01T00:00:00.123456Z"})),
            archive_time_key(&json!({"created_at": "2026-01-01T00:00:00.123456Z"}))
        );
        assert_eq!(archive_time_key(&json!({})), Ok(min_archive_key()));
        assert!(archive_time_key(&json!({"updated_at": "not-a-date"})).is_err());
    }

    #[test]
    fn parses_task_files_with_identity_and_archive_guards() {
        let item = json!({"id": "T-abcdef012345", "title": "Done", "status": "completed",
            "updated_at": "2026-01-01T00:00:00Z"});
        let raw = item.to_string();
        assert_eq!(
            parse_task_file(&raw, Some("T-abcdef012345"), "Done-abcdef01.json", true).unwrap(),
            item
        );
        let conflict = "<<<<<<< HEAD\n{}\n=======\n>>>>>>> x\n";
        assert_eq!(
            parse_task_file(conflict, None, "Done-abcdef01.json", false),
            Err("包含合并冲突标记，请先解决冲突".into())
        );
        assert_eq!(
            parse_task_file(&raw, None, "Other-99999999.json", false),
            Err("任务编号与文件名不符".into())
        );
        assert!(parse_task_file(&raw, None, "Other-abcdef01.json", false).is_ok());
        assert_eq!(
            parse_task_file(&raw, Some("T-111111111111"), "Done-abcdef01.json", false),
            Err("任务编号与文件名不符".into())
        );
        let todo = json!({"id": "T-abcdef012345", "title": "Todo", "status": "todo"}).to_string();
        assert_eq!(
            parse_task_file(&todo, None, "Todo-abcdef01.json", true),
            Err("归档任务不是已完成状态".into())
        );
        assert!(parse_task_file("{oops", None, "Done-abcdef01.json", false).is_err());
        assert_eq!(
            task_file_error("active", "x.json", "oops"),
            "active/x.json：oops"
        );
    }
}
