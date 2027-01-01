//! Filesystem-backed task board from `task_panel.py`: safe task reads, hard-link publication,
//! atomic updates, archive refresh/reopen, listing and workflow summaries.

use crate::task_actions::{build_task_snapshot, listing_message, listing_reply};
use crate::task_board::{
    BoardAddContext, RefreshDecision, TaskAddError, archive_short_ids, commit_board_add,
    issue_entry, prepare_board_add, refresh_decision, snapshot_duplicates, TASK_ROWS_REQUIRED,
};
use crate::task_casefold::casefold;
use crate::task_ops::{
    TASK_ID_REQUIRED, UpdateTaskInput, active_exists_error, active_path_name, check_reopen_duplicate,
    create_task_name, plan_reopen_task, plan_update_task, select_reopen_archive, validate_update_patch,
};
use crate::task_records::{
    archive_name_parts, matches_task_id, parse_task_file, sort_archived_items, task_file_error,
};
use crate::task_values::{digest, task_file_text, task_name, title_hint, title_key};
use serde_json::{Map, Value, json};
use std::collections::{BTreeMap, BTreeSet};
use sha2::{Digest as _, Sha256};
use std::fs;
use std::io::{ErrorKind, Read};
use std::path::{Component, Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{SystemTime, UNIX_EPOCH};

const ROOT_UNAVAILABLE: &str = "任务目录不可用";

static TEMP_SEQUENCE: AtomicU64 = AtomicU64::new(0);

fn temp_name(suffix: &str) -> String {
    let sequence = TEMP_SEQUENCE.fetch_add(1, Ordering::Relaxed);
    format!(".{}.{}.{}.tmp", std::process::id(), sequence, suffix)
}

pub fn is_link(path: &Path) -> bool {
    fs::symlink_metadata(path).is_ok_and(|meta| meta.file_type().is_symlink())
}

fn clean_absolute(root: &Path) -> bool {
    root.is_absolute()
        && !root.components().any(|component| {
            matches!(component, Component::ParentDir | Component::CurDir)
        })
}

/// `safepath.check_within(root, root/'.state'/filename)`: the root must be a real directory and
/// `.state` may not be a link or a non-directory when it already exists.
pub fn checked_state_path(root: &Path, filename: &str) -> Result<PathBuf, String> {
    let real = fs::canonicalize(root).map_err(|error| error.to_string())?;
    if !real.is_dir() {
        return Err(format!("{} is not a directory", real.display()));
    }
    let state = real.join(".state");
    match fs::symlink_metadata(&state) {
        Ok(meta) if meta.file_type().is_symlink() || !meta.is_dir() => {
            return Err(format!("{} is a link or not a directory", state.display()));
        }
        Ok(_) => {}
        Err(error) if error.kind() == ErrorKind::NotFound => {}
        Err(error) => return Err(error.to_string()),
    }
    Ok(state.join(filename))
}

/// `task_panel.ensure_root`: the root must be a canonical path (and a directory when present),
/// and the `active`/`completed` parents may not pass through links or non-directories.
pub fn ensure_root(root: &Path) -> Result<(), String> {
    if !clean_absolute(root) {
        return Err(ROOT_UNAVAILABLE.to_string());
    }
    match fs::symlink_metadata(root) {
        Ok(meta) => {
            if !meta.is_dir() || meta.file_type().is_symlink() {
                return Err(ROOT_UNAVAILABLE.to_string());
            }
            if fs::canonicalize(root).ok().as_deref() != Some(root) {
                return Err(ROOT_UNAVAILABLE.to_string());
            }
            check_within(root, &root.join("active").join("entry"))?;
            check_within(root, &root.join("completed").join("entry"))?;
        }
        Err(error) if error.kind() == ErrorKind::NotFound => {}
        Err(_) => return Err(ROOT_UNAVAILABLE.to_string()),
    }
    Ok(())
}

fn check_within(root: &Path, path: &Path) -> Result<(), String> {
    let relative = path
        .strip_prefix(root)
        .map_err(|_| format!("{} is outside {}", path.display(), root.display()))?;
    let parts: Vec<&std::ffi::OsStr> = relative.iter().collect();
    if parts.is_empty() {
        return Err(format!("{} is the root itself", path.display()));
    }
    let mut current = root.to_path_buf();
    for part in &parts[..parts.len() - 1] {
        current.push(part);
        match fs::symlink_metadata(&current) {
            Ok(meta) => {
                if meta.file_type().is_symlink() || !meta.is_dir() {
                    return Err(format!("{} is a link or not a directory", current.display()));
                }
            }
            Err(error) if error.kind() == ErrorKind::NotFound => break,
            Err(error) => return Err(error.to_string()),
        }
    }
    Ok(())
}

/// Parse a task file without the `active/` or `completed/` label prefix.
fn parse_task_at(path: &Path, key: Option<&str>, archived: bool) -> Result<Value, String> {
    if is_link(path) {
        return Err("不支持符号链接".to_string());
    }
    match fs::symlink_metadata(path) {
        Err(error) if error.kind() == ErrorKind::NotFound => {
            return Err("文件已移动或存在修改冲突，请刷新后重试".to_string());
        }
        Err(error) => return Err(error.to_string()),
        Ok(meta) if !meta.is_file() => return Err("不是普通文件".to_string()),
        Ok(_) => {}
    }
    let raw = fs::read_to_string(path).map_err(|error| error.to_string())?;
    let filename = path.file_name().and_then(|name| name.to_str()).unwrap_or("");
    parse_task_file(&raw, key, filename, archived)
}

/// `task_panel.load_task`: labels every error with `directory/filename：...`.
pub fn load_task_at(path: &Path, key: Option<&str>, archived: bool) -> Result<Value, String> {
    let directory = path.parent().and_then(|p| p.file_name()).and_then(|n| n.to_str()).unwrap_or("");
    let filename = path.file_name().and_then(|n| n.to_str()).unwrap_or("");
    parse_task_at(path, key, archived)
        .map_err(|error| task_file_error(directory, filename, &error))
}

fn json_files_in(directory: &Path) -> Vec<String> {
    let Ok(entries) = fs::read_dir(directory) else { return Vec::new() };
    let mut names: Vec<String> = entries
        .filter_map(Result::ok)
        .filter_map(|entry| entry.file_name().into_string().ok())
        .filter(|name| name.ends_with(".json"))
        .collect();
    names.sort();
    names
}

#[derive(Debug, Clone, Default)]
pub struct ArchiveEntries {
    pub files: BTreeSet<String>,
    pub issues: Vec<Value>,
}

/// `task_panel.archive_entries`: sorted `completed/*.json` files with valid archive names that are
/// regular files; invalid names and links/non-files become issue entries.
pub fn archive_entries(root: &Path) -> ArchiveEntries {
    let mut result = ArchiveEntries::default();
    for filename in json_files_in(&root.join("completed")) {
        let path = root.join("completed").join(&filename);
        if archive_name_parts(&filename).is_none() {
            result.issues.push(issue_entry(
                format!("completed/{filename}"),
                "归档文件名无效，须为任务名称-8位短编号.json".to_string(),
            ));
        } else if is_link(&path) || !path.is_file() {
            result.issues.push(issue_entry(
                format!("completed/{filename}"),
                "不是普通文件或为符号链接".to_string(),
            ));
        } else {
            result.files.insert(filename);
        }
    }
    result
}

fn collect_files(
    root: &Path,
    files: &BTreeSet<String>,
    directory: &str,
    archived: bool,
    issues: &mut Vec<Value>,
) -> (Vec<(String, Value)>, BTreeMap<String, String>) {
    let mut items: Vec<(String, Value)> = Vec::new();
    let mut names: BTreeMap<String, String> = BTreeMap::new();
    let mut duplicates: BTreeSet<String> = BTreeSet::new();
    for filename in files {
        let path = root.join(directory).join(filename);
        match parse_task_at(&path, None, archived) {
            Ok(item) => {
                let key = item.get("id").and_then(Value::as_str).unwrap_or("").to_string();
                if let Some(existing) = names.get(&key) {
                    duplicates.insert(key.clone());
                    issues.push(issue_entry(
                        format!("{directory}/{filename}"),
                        format!("与 {existing} 的任务编号重复，请手动核对"),
                    ));
                } else {
                    names.insert(key.clone(), filename.clone());
                    items.push((key, item));
                }
            }
            Err(error) => {
                issues.push(issue_entry(format!("{directory}/{filename}"), error));
            }
        }
    }
    items.retain(|(key, _)| !duplicates.contains(key));
    for key in &duplicates {
        names.remove(key);
    }
    (items, names)
}

#[derive(Debug, Clone)]
pub struct Board {
    pub root: PathBuf,
    pub active: Vec<(String, Value)>,
    pub names: BTreeMap<String, String>,
    pub files: BTreeSet<String>,
    pub issues: Vec<Value>,
    pub suspects: BTreeSet<String>,
}

impl Board {
    /// `task_panel.Board.__init__`: load active files sorted by filename and archive entries,
    /// collecting parse/duplicate/name issues without touching any files.
    pub fn load(root: &Path) -> Result<Self, String> {
        ensure_root(root)?;
        let mut issues = Vec::new();
        let active_files: BTreeSet<String> = json_files_in(&root.join("active")).into_iter().collect();
        let (active, names) = collect_files(root, &active_files, "active", false, &mut issues);
        let archive = archive_entries(root);
        issues.extend(archive.issues);
        Ok(Self {
            root: root.to_path_buf(),
            active,
            names,
            files: archive.files,
            issues,
            suspects: BTreeSet::new(),
        })
    }

    /// `Board.add`: validate rows against active and matching archive titles, assign ids, then
    /// publish each task through the hard-link create path. Earlier files stay visible when a
    /// later discovery publication fails; ordinary adds abort without partial bookkeeping.
    pub fn add(
        &mut self,
        rows: &Value,
        discover: bool,
        now: &str,
        next_id: &mut dyn FnMut() -> String,
    ) -> Result<Vec<Value>, TaskAddError> {
        let Some(list) = rows.as_array() else {
            return Err(TaskAddError::Message(TASK_ROWS_REQUIRED.to_string()));
        };
        let existing_ids: BTreeSet<String> = self.active.iter().map(|(key, _)| key.clone()).collect();
        let mut existing_titles = self.titles();
        existing_titles.extend(self.matching_archive_titles(list));
        let context = BoardAddContext {
            discover,
            existing_titles: &existing_titles,
            existing_ids: &existing_ids,
            now,
        };
        let pending =
            prepare_board_add(rows, &context, &|title| title_key(title), next_id)?;
        let root = self.root.clone();
        commit_board_add(
            &pending,
            discover,
            |item| create_task_file(&root, item, None).map(|_| ()),
            |item| {
                let key = item.get("id").and_then(Value::as_str).unwrap_or("").to_string();
                self.active.push((key.clone(), item.clone()));
                self.names.insert(key, task_name(item));
            },
        )?;
        Ok(pending)
    }

    pub fn items(&self) -> Vec<Value> {
        self.active.iter().map(|(_, item)| item.clone()).collect()
    }

    pub fn get(&self, key: &str) -> Option<&Value> {
        self.active
            .iter()
            .find_map(|(candidate, item)| (candidate == key).then_some(item))
    }

    pub fn titles(&self) -> BTreeSet<String> {
        self.active
            .iter()
            .filter_map(|(_, item)| item.get("title").and_then(Value::as_str).map(title_key))
            .collect()
    }

    fn active_name_pairs(&self) -> Vec<(String, String)> {
        self.active
            .iter()
            .filter_map(|(key, _)| {
                self.names.get(key).map(|filename| (key.clone(), filename.clone()))
            })
            .collect()
    }

    /// `Board.snapshot()` with `duplicates` computed in active order.
    pub fn snapshot(&self) -> Value {
        let rows = self.items();
        let mut versions = BTreeMap::new();
        for row in &rows {
            if let Some(id) = row.get("id").and_then(Value::as_str) {
                versions.insert(id.to_string(), digest(row));
            }
        }
        let pairs = self.active_name_pairs();
        let duplicates = snapshot_duplicates(&pairs, &self.suspects, &self.files);
        build_task_snapshot(
            &rows,
            self.files.len(),
            self.issues.clone(),
            &self.names,
            &versions,
            Some(duplicates),
        )
    }

    /// `Board.workflow_summary`: unfinished non-archived tasks, with the first `todo` chosen by
    /// `(priority or 'Z', created_at or '')` in active order.
    pub fn workflow_summary(&self) -> Value {
        let unfinished: Vec<(&String, &Value, &String)> = self
            .active
            .iter()
            .filter_map(|(key, item)| {
                let filename = self.names.get(key)?;
                let status = item.get("status").and_then(Value::as_str).unwrap_or("");
                let open = !matches!(status, "completed" | "cancelled") && !self.files.contains(filename);
                open.then_some((key, item, filename))
            })
            .collect();
        let first = unfinished
            .iter()
            .filter(|(_, item, _)| item.get("status").and_then(Value::as_str) == Some("todo"))
            .min_by(|left, right| {
                let left_key = (
                    left.1.get("priority").and_then(Value::as_str).filter(|s| !s.is_empty()).unwrap_or("Z"),
                    left.1.get("created_at").and_then(Value::as_str).filter(|s| !s.is_empty()).unwrap_or(""),
                );
                let right_key = (
                    right.1.get("priority").and_then(Value::as_str).filter(|s| !s.is_empty()).unwrap_or("Z"),
                    right.1.get("created_at").and_then(Value::as_str).filter(|s| !s.is_empty()).unwrap_or(""),
                );
                left_key.cmp(&right_key)
            });
        let todo = first.map_or(Value::Null, |(key, item, filename)| {
            let mut draft = Map::new();
            draft.insert("id".into(), item.get("id").cloned().unwrap_or(json!(key)));
            draft.insert("title".into(), item.get("title").cloned().unwrap_or(Value::Null));
            draft.insert("priority".into(), item.get("priority").cloned().unwrap_or(Value::Null));
            draft.insert("filename".into(), json!(filename));
            Value::Object(draft)
        });
        json!({"count": unfinished.len(), "todo": todo})
    }

    /// `Board._matching_archive_titles`: filename title hints are only a prefilter (a truncated
    /// archive name starts with a title ending in `…`); parsed archive titles add exact keys.
    pub fn matching_archive_titles(&self, rows: &[Value]) -> BTreeSet<String> {
        let mut candidates = BTreeSet::new();
        for row in rows {
            if let Some(title) = row.as_object().and_then(|object| object.get("title"))
                && let Some(title) = title.as_str()
            {
                candidates.insert(title_hint(title));
            }
        }
        let mut matching = BTreeSet::new();
        if candidates.is_empty() {
            return matching;
        }
        for filename in &self.files {
            let Some((title, _)) = archive_name_parts(filename) else { continue };
            if !title.ends_with('…') && !candidates.contains(&title_hint(title)) {
                continue;
            }
            if let Ok(item) = load_task_at(&self.root.join("completed").join(filename), None, true)
                && let Some(parsed_title) = item.get("title").and_then(Value::as_str)
            {
                matching.insert(title_key(parsed_title));
            }
        }
        matching
    }

    /// `Board.refresh`: archive completed active tasks with hard links and remove the active entry,
    /// recording issues for collisions, failures and links; completed tasks sharing a short id
    /// with an archive are marked suspect.
    pub fn refresh(&mut self) {
        let named = archive_short_ids(&self.files);
        let snapshot = self.active.clone();
        for (key, item) in snapshot {
            let Some(filename) = self.names.get(&key).cloned() else { continue };
            let source = self.root.join("active").join(&filename);
            let reloaded = load_task_at(&source, Some(&key), false).map(|current| current == item);
            match refresh_decision(&item, &filename, &self.files, &named, reloaded) {
                RefreshDecision::Skip => {}
                RefreshDecision::Issue { reason, suspect } => {
                    if suspect {
                        self.suspects.insert(key);
                    }
                    self.issues.push(issue_entry(format!("active/{filename}"), reason));
                }
                RefreshDecision::Archive { filename } => {
                    let archive_dir = self.root.join("completed");
                    let dest = archive_dir.join(&filename);
                    let linked = fs::create_dir_all(&archive_dir)
                        .and_then(|_| fs::hard_link(&source, &dest));
                    if let Err(error) = linked {
                        self.issues
                            .push(issue_entry(format!("active/{filename}"), error.to_string()));
                        continue;
                    }
                    self.files.insert(filename.clone());
                    match fs::remove_file(&source) {
                        Ok(()) => {
                            self.names.remove(&key);
                            self.active.retain(|(candidate, _)| candidate != &key);
                        }
                        Err(error) => {
                            self.issues.push(issue_entry(
                                format!("active/{filename}"),
                                error.to_string(),
                            ));
                        }
                    }
                }
            }
        }
    }
}

pub fn active_filenames(root: &Path) -> Vec<String> {
    json_files_in(&root.join("active"))
}

/// `task_panel.load_active`: ensure the root, resolve one active filename for the id, parse it
/// and require the caller's version digest before returning `(path, item)`.
pub fn load_active_file(
    root: &Path,
    key: &str,
    expected: Option<&str>,
    filename: Option<&Value>,
) -> Result<(PathBuf, Value), String> {
    ensure_root(root)?;
    let filenames = active_filenames(root);
    let selected = active_path_name(key, filename, &filenames)?;
    let path = root.join("active").join(selected);
    let item = load_task_at(&path, Some(key), false)?;
    if expected != Some(digest(&item).as_str()) {
        return Err(crate::task_ops::TASK_VERSION_CONFLICT.to_string());
    }
    Ok((path, item))
}

/// `uuid.uuid4().hex[:12]` shaped task id: six random bytes from `/dev/urandom`, with a hashed
/// time/pid/counter fallback for environments without that device.
pub fn new_task_id() -> String {
    static FALLBACK_SEQUENCE: AtomicU64 = AtomicU64::new(0);
    let mut bytes = [0u8; 6];
    let mut filled = false;
    if let Ok(mut random) = fs::File::open("/dev/urandom") {
        filled = random.read_exact(&mut bytes).is_ok();
    }
    if !filled {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|duration| duration.as_nanos())
            .unwrap_or(0);
        let sequence = FALLBACK_SEQUENCE.fetch_add(1, Ordering::Relaxed);
        let mut hasher = Sha256::new();
        hasher.update(std::process::id().to_le_bytes());
        hasher.update(nanos.to_le_bytes());
        hasher.update(sequence.to_le_bytes());
        bytes.copy_from_slice(&hasher.finalize()[..6]);
    }
    let hex: String = bytes.iter().map(|byte| format!("{byte:02x}")).collect();
    format!("T-{hex}")
}

pub fn create_task_file(root: &Path, item: &Value, filename: Option<&str>) -> Result<String, String> {
    let key = item
        .get("id")
        .and_then(Value::as_str)
        .filter(|key| crate::task_records::is_task_id(key))
        .ok_or_else(|| TASK_ID_REQUIRED.to_string())?;
    let chosen = create_task_name(key, filename, &[], &|| task_name(item))?;
    let directory = root.join("active");
    fs::create_dir_all(&directory).map_err(|error| error.to_string())?;
    let target = directory.join(&chosen);
    let tmp = directory.join(temp_name("create"));
    let result = fs::write(&tmp, task_file_text(item))
        .and_then(|_| fs::hard_link(&tmp, &target));
    let _ = fs::remove_file(&tmp);
    match result {
        Ok(()) => Ok(chosen),
        Err(error) if error.kind() == ErrorKind::AlreadyExists => {
            Err(active_exists_error(&chosen))
        }
        Err(error) => Err(error.to_string()),
    }
}

/// `session._atomic_write_json`: write a temporary sibling and replace the target atomically.
pub fn atomic_write_json(path: &Path, value: &Value) -> Result<(), String> {
    let parent = path.parent().ok_or_else(|| "任务路径无效".to_string())?;
    fs::create_dir_all(parent).map_err(|error| error.to_string())?;
    let filename = path.file_name().and_then(|name| name.to_str()).unwrap_or("task.json");
    let tmp = parent.join(temp_name(filename));
    let result = fs::write(&tmp, task_file_text(value))
        .and_then(|_| fs::rename(&tmp, path));
    if result.is_err() {
        let _ = fs::remove_file(&tmp);
    }
    result.map_err(|error| error.to_string())
}

fn same_file(left: &Path, right: &Path) -> bool {
    let (Ok(left_meta), Ok(right_meta)) = (fs::metadata(left), fs::metadata(right)) else {
        return false;
    };
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        left_meta.dev() == right_meta.dev() && left_meta.ino() == right_meta.ino()
    }
    #[cfg(not(unix))]
    {
        fs::canonicalize(left).ok() == fs::canonicalize(right).ok() && !left_meta.is_dir()
    }
}

/// `task_panel.update_task`: load the active file, plan the update with version/title guards and
/// execute the atomic write, case-only rename or hard-link create-and-unlink strategy.
pub fn update_task_file(
    root: &Path,
    key: Option<&str>,
    patch: &Value,
    expected: Option<&str>,
    execution: bool,
    filename: Option<&Value>,
    now: &str,
) -> Result<(Value, String), String> {
    validate_update_patch(patch, execution)?;
    ensure_root(root)?;
    let key = key.unwrap_or("");
    let filenames = active_filenames(root);
    let selected = active_path_name(key, filename, &filenames)?;
    let source = root.join("active").join(&selected);
    let item = load_task_at(&source, Some(key), false)?;
    let current = digest(&item);
    let old_title = item.get("title").and_then(Value::as_str).unwrap_or("");
    let new_title = patch.get("title").and_then(Value::as_str).unwrap_or(old_title);
    let title_key_changed = patch.get("title").is_some()
        && patch.get("title").and_then(Value::as_str).is_some()
        && title_key(new_title) != title_key(old_title);
    let board = if title_key_changed {
        Some(Board::load(root)?)
    } else {
        None
    };
    let target_name = if old_title != new_title {
        task_name(&json!({"id": key, "title": new_title}))
    } else {
        selected.clone()
    };
    let target = root.join("active").join(&target_name);
    let case_target_same_file = target.is_file() && !is_link(&target) && same_file(&source, &target);
    let board_titles = board.as_ref().map(Board::titles).unwrap_or_default();
    let board_active_matches = board.as_ref().is_some_and(|loaded| loaded.get(key) == Some(&item));
    let input = UpdateTaskInput {
        key,
        expected_digest: expected,
        current_digest: &current,
        source_filename: &selected,
        patch,
        now,
        execution,
        board_active_matches,
        board_titles: &board_titles,
        case_target_same_file,
    };
    let plan = plan_update_task(
        &input,
        &item,
        &|text| title_key(text),
        &|value| task_name(value),
        &|text| casefold(text),
    )?;
    match plan.mode {
        crate::task_ops::UpdateWriteMode::AtomicWrite => atomic_write_json(&source, &plan.task)?,
        crate::task_ops::UpdateWriteMode::RenameThenWrite => {
            let target = root.join("active").join(&plan.filename);
            fs::rename(&source, &target).map_err(|error| error.to_string())?;
            atomic_write_json(&target, &plan.task)?;
        }
        crate::task_ops::UpdateWriteMode::CreateThenRemove => {
            create_task_file(root, &plan.task, Some(&plan.filename))?;
            fs::remove_file(&source).map_err(|error| error.to_string())?;
        }
    }
    Ok((plan.task, plan.filename))
}

/// `task_panel.reopen_task`: move one completed archive back to active after version and duplicate
/// id guards, returning `(task, filename, remaining_archive_count)`.
pub fn reopen_task_file(
    root: &Path,
    key: &str,
    expected: Option<&str>,
    filename: Option<&Value>,
) -> Result<(Value, String, usize), String> {
    ensure_root(root)?;
    let entries = archive_entries(root);
    let selected = select_reopen_archive(key, filename, &entries.files)?;
    let path = root.join("completed").join(&selected);
    let item = load_task_at(&path, Some(key), true)?;
    let current = digest(&item);
    let plan = plan_reopen_task(key, filename, &entries.files, &item, &current, expected)?;
    let mut active_entries = Vec::new();
    for other in active_filenames(root) {
        if other != plan.filename && matches_task_id(&other, key) {
            let parsed = parse_task_at(&root.join("active").join(&other), None, false);
            active_entries.push((other, parsed));
        }
    }
    check_reopen_duplicate(key, &plan.filename, &active_entries)?;
    create_task_file(root, &plan.task, Some(&plan.filename))?;
    fs::remove_file(&path).map_err(|error| error.to_string())?;
    Ok((plan.task, plan.filename, plan.remaining))
}

/// `task_panel.list_archived`: archive entries and parsed tasks ordered newest archive time first.
pub fn list_archived_dir(root: &Path) -> Result<Value, String> {
    ensure_root(root)?;
    let mut issues = Vec::new();
    let entries = archive_entries(root);
    issues.extend(entries.issues);
    let (items, names) = collect_files(root, &entries.files, "completed", true, &mut issues);
    let rows = sort_archived_items(&items.into_iter().map(|(_, item)| item).collect::<Vec<_>>())?;
    let mut versions = BTreeMap::new();
    for row in &rows {
        if let Some(id) = row.get("id").and_then(Value::as_str) {
            versions.insert(id.to_string(), digest(row));
        }
    }
    Ok(build_task_snapshot(
        &rows,
        entries.files.len(),
        issues,
        &names,
        &versions,
        None,
    ))
}

fn read_state_file(folder: &Path) -> Result<Value, String> {
    let path = checked_state_path(folder, "task-panel.json")?;
    if is_link(&path) {
        return Err("不支持符号链接：task-panel.json".to_string());
    }
    match fs::symlink_metadata(&path) {
        Err(error) if error.kind() == ErrorKind::NotFound => return Ok(json!({})),
        Err(error) => return Err(error.to_string()),
        Ok(meta) if !meta.is_file() => {
            return Err("不是普通文件：task-panel.json".to_string());
        }
        Ok(_) => {}
    }
    let raw = fs::read_to_string(&path).map_err(|error| error.to_string())?;
    serde_json::from_str(&raw).map_err(|error| format!("task-panel.json 格式错误：{error}"))
}

/// `task_panel.listing`: board snapshot, last discovery message and workflow summary.
pub fn listing_dir(root: &Path, folder: Option<&Path>, refresh: bool) -> Result<Value, String> {
    let mut board = Board::load(root)?;
    if refresh {
        board.refresh();
    }
    let state = match folder {
        Some(folder) => read_state_file(folder)?,
        None => json!({}),
    };
    let root_text = root.to_string_lossy();
    let message = listing_message(Some(&state), &root_text);
    Ok(listing_reply(board.snapshot(), message, board.workflow_summary()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::task_actions::route_task_files;
    use std::os::unix::fs::symlink;

    fn root_path() -> PathBuf {
        tempfile::tempdir().unwrap().keep()
    }

    #[test]
    fn board_add_publishes_and_reports_partial_discovery_writes() {
        let root = root_path();
        let mut board = Board::load(&root).unwrap();
        let now = "2026-01-02T00:00:00+00:00";
        let mut ids = [
            "T-111111111111".to_string(),
            "T-222222222222".to_string(),
            "T-333333333333".to_string(),
            "T-444444444444".to_string(),
        ]
        .into_iter();
        let added = board
            .add(
                &json!([{"title": "First", "priority": "P1"}, {"title": "Second"}]),
                false,
                now,
                &mut || ids.next().unwrap(),
            )
            .unwrap();
        assert_eq!(added.len(), 2);
        assert_eq!(added[0]["id"], "T-111111111111");
        assert_eq!(added[0]["status"], "todo");
        assert_eq!(added[0]["created_at"], now);
        assert_eq!(added[1]["updated_at"], now);
        assert_eq!(board.names["T-111111111111"], "First-11111111.json");
        assert!(root.join("active").join("First-11111111.json").is_file());
        assert_eq!(board.items().len(), 2);

        let duplicate = board.add(
            &json!([{"title": " FIRST "}]),
            false,
            now,
            &mut || ids.next().unwrap(),
        );
        assert_eq!(duplicate.unwrap_err().message(), "同名任务已存在");
        let discovered = board
            .add(
                &json!([{"title": "first"}, {"id": "T-ignored", "title": "Skip"},
                    {"title": "Third", "user_note": "hidden"}]),
                true,
                now,
                &mut || ids.next().unwrap(),
            )
            .unwrap();
        assert_eq!(discovered.len(), 1);
        assert_eq!(discovered[0]["title"], "Third");
        assert_eq!(discovered[0].get("user_note"), None);
        assert_eq!(board.items().len(), 3);

        let done = json!({"id": "T-aaaaaaaaaaaa", "title": "Finished", "status": "completed"});
        create_task_file(&root, &done, None).unwrap();
        let mut board = Board::load(&root).unwrap();
        board.refresh();
        let next = "T-bbbbbbbbbbbb".to_string();
        let skipped = board
            .add(&json!([{"title": "Finished"}, {"title": "Fresh"}]), true, now, &mut || {
                next.clone()
            })
            .unwrap();
        assert_eq!(skipped.len(), 1);
        assert_eq!(skipped[0]["title"], "Fresh");

        let root2 = root_path();
        fs::create_dir_all(root2.join("active")).unwrap();
        let mut board = Board::load(&root2).unwrap();
        fs::write(root2.join("active").join("Second-22222222.json"), "keep").unwrap();
        let mut seq = ["T-111111111111", "T-222222222222"].into_iter();
        let error = board
            .add(
                &json!([{"title": "First"}, {"title": "Second"}]),
                true,
                now,
                &mut || seq.next().unwrap().to_string(),
            )
            .unwrap_err();
        let message = error.message();
        assert!(message.contains("上次整理新增 1 项，写入失败 1 项，未处理 0 项"));
        assert!(message.contains("失败任务「Second」：active/Second-22222222.json 已存在，未覆盖"));
        assert!(root2.join("active").join("First-11111111.json").is_file());
        assert!(board.get("T-111111111111").is_some());
        assert!(board.get("T-222222222222").is_none());
        assert_eq!(
            fs::read_to_string(root2.join("active").join("Second-22222222.json")).unwrap(),
            "keep"
        );

        let board = Board::load(&root).unwrap();
        let item = board.get("T-111111111111").unwrap().clone();
        drop(board);
        let (path, loaded) =
            load_active_file(&root, "T-111111111111", Some(&digest(&item)), None).unwrap();
        assert_eq!(path, root.join("active").join("First-11111111.json"));
        assert_eq!(loaded, item);
        assert_eq!(
            load_active_file(&root, "T-111111111111", Some("stale"), None),
            Err("任务与其他修改冲突，未覆盖现有内容，请保留输入并刷新后重试".into())
        );
    }

    #[test]
    fn board_loads_snapshots_and_summarizes_workflow() {
        let root = root_path();
        let first = json!({"id": "T-000000000001", "title": "First", "status": "completed",
            "priority": "P1", "created_at": "2026-01-01T00:00:00+00:00"});
        let second = json!({"id": "T-000000000002", "title": "Second", "status": "todo",
            "priority": "P2", "created_at": "2026-01-02T00:00:00+00:00"});
        let third = json!({"id": "T-000000000003", "title": "Third", "status": "todo",
            "priority": "P0", "created_at": "2026-01-03T00:00:00+00:00"});
        for item in [&first, &second, &third] {
            create_task_file(&root, item, None).unwrap();
        }
        let board = Board::load(&root).unwrap();
        assert_eq!(board.items().len(), 3);
        assert_eq!(board.files.len(), 0);
        let summary = board.workflow_summary();
        assert_eq!(summary["count"], 2);
        assert_eq!(summary["todo"]["id"], "T-000000000003");
        assert_eq!(summary["todo"]["priority"], "P0");
        assert_eq!(
            summary["todo"]["filename"],
            "Third-00000000.json"
        );
        let snapshot = board.snapshot();
        assert_eq!(snapshot["count"], 0);
        assert_eq!(snapshot["duplicates"], json!([]));
        assert_eq!(snapshot["versions"]["T-000000000002"], digest(&second));
    }

    #[test]
    fn refresh_archives_completed_and_preserves_collision_target() {
        let root = root_path();
        let done = json!({"id": "T-abcdef012345", "title": "Done", "status": "completed"});
        create_task_file(&root, &done, None).unwrap();
        let active_path = root.join("active").join("Done-abcdef01.json");
        let before = fs::read_to_string(&active_path).unwrap();
        let mut board = Board::load(&root).unwrap();
        board.refresh();
        assert_eq!(board.items().len(), 0);
        assert!(board.files.contains("Done-abcdef01.json"));
        assert!(root.join("completed").join("Done-abcdef01.json").is_file());
        assert!(!active_path.exists());
        assert_eq!(board.snapshot()["count"], 1);
        assert_eq!(board.snapshot()["duplicates"], json!([]));

        let root2 = root_path();
        create_task_file(&root2, &done, None).unwrap();
        fs::create_dir_all(root2.join("completed")).unwrap();
        fs::write(root2.join("completed").join("Done-abcdef01.json"), "keep").unwrap();
        let mut board = Board::load(&root2).unwrap();
        board.refresh();
        assert_eq!(board.snapshot()["duplicates"], json!(["T-abcdef012345"]));
        assert!(root2.join("active").join("Done-abcdef01.json").exists());
        assert_eq!(
            fs::read_to_string(root2.join("completed").join("Done-abcdef01.json")).unwrap(),
            "keep"
        );
        assert_eq!(before.is_empty(), false);
    }

    #[test]
    fn invalid_and_linked_task_files_are_reported() {
        let root = root_path();
        let good = json!({"id": "T-000000000001", "title": "Good", "status": "todo"});
        let mismatch = json!({"id": "T-deadbeef0000", "title": "Wrong id", "status": "todo"});
        create_task_file(&root, &good, None).unwrap();
        fs::write(
            root.join("active").join("T-000000000002.json"),
            serde_json::to_string(&mismatch).unwrap(),
        )
        .unwrap();
        fs::write(root.join("active").join("T-000000000003.json"), "{oops").unwrap();
        let outside = root_path();
        fs::write(outside.join("linked.json"), serde_json::to_string(&good).unwrap()).unwrap();
        symlink(outside.join("linked.json"), root.join("active").join("linked-00000001.json"))
            .unwrap();
        let board = Board::load(&root).unwrap();
        assert_eq!(board.items().len(), 1);
        assert_eq!(board.items()[0]["title"], "Good");
        let files: BTreeSet<&str> = board
            .issues
            .iter()
            .filter_map(|issue| issue["file"].as_str())
            .collect();
        assert!(files.contains("active/T-000000000002.json"));
        assert!(files.contains("active/T-000000000003.json"));
        assert!(files.contains("active/linked-00000001.json"));
    }

    #[test]
    fn update_create_and_reopen_files_match_python_flow() {
        let root = root_path();
        let item = json!({"id": "T-abcdef012345", "title": "Old Title", "status": "todo",
            "priority": "P1", "created_at": "2026-01-01T00:00:00+00:00"});
        create_task_file(&root, &item, None).unwrap();
        let version = digest(&item);
        let (updated, filename) = update_task_file(
            &root,
            Some("T-abcdef012345"),
            &json!({"title": "Straße/New", "status": "completed"}),
            Some(&version),
            false,
            None,
            "2026-01-02T00:00:00+00:00",
        )
        .unwrap();
        assert_eq!(filename, "Straße-New-abcdef01.json");
        assert_eq!(updated["completed_at"], "2026-01-02T00:00:00+00:00");
        assert!(root.join("active").join(&filename).is_file());
        assert!(!root.join("active").join("Old Title-abcdef01.json").exists());

        let version = digest(&updated);
        let mut board = Board::load(&root).unwrap();
        board.refresh();
        assert!(root.join("completed").join(&filename).is_file());
        let listed = list_archived_dir(&root).unwrap();
        assert_eq!(listed["count"], 1);
        assert_eq!(listed["tasks"][0]["title"], "Straße/New");

        let (reopened, reopened_name, remaining) = reopen_task_file(
            &root,
            "T-abcdef012345",
            Some(&version),
            None,
        )
        .unwrap();
        assert_eq!(reopened["status"], "todo");
        assert_eq!(reopened.get("completed_at"), None);
        assert_eq!(reopened_name, filename);
        assert_eq!(remaining, 0);
        assert!(root.join("active").join(&filename).is_file());
        assert!(!root.join("completed").join(&filename).exists());
    }

    #[test]
    fn reopen_rejects_wrong_version_and_duplicate_active_id() {
        let root = root_path();
        let done = json!({"id": "T-abcdef012345", "title": "Done", "status": "completed"});
        create_task_file(&root, &done, None).unwrap();
        let mut board = Board::load(&root).unwrap();
        board.refresh();
        let version = digest(&done);
        assert_eq!(
            reopen_task_file(&root, "T-abcdef012345", Some("changed"), None),
            Err("归档已变化，未覆盖，请重新展开".to_string())
        );
        fs::write(
            root.join("active").join("Other-abcdef01.json"),
            task_file_text(&done),
        )
        .unwrap();
        assert_eq!(
            reopen_task_file(&root, "T-abcdef012345", Some(&version), None),
            Err("同编号任务已存在，未覆盖".to_string())
        );
    }

    #[test]
    fn listing_reads_matching_state_note_and_binding_board() {
        let root = root_path();
        let item = json!({"id": "T-abcdef012345", "title": "Task", "status": "todo"});
        create_task_file(&root, &item, None).unwrap();
        let folder = root_path();
        fs::create_dir_all(folder.join(".state")).unwrap();
        fs::write(
            folder.join(".state").join("task-panel.json"),
            json!({"root": root.to_string_lossy(), "message": "上次整理新增 1 项"}).to_string(),
        )
        .unwrap();
        let listing = listing_dir(&root, Some(&folder), true).unwrap();
        assert_eq!(listing["message"], "上次整理新增 1 项");
        assert_eq!(listing["count"], 0);
        assert_eq!(listing["workflow"]["count"], 1);
        assert_eq!(listing["filenames"]["T-abcdef012345"], "Task-abcdef01.json");

        let binding = route_task_files(&json!({"action": "binding"}), "/other", true).unwrap();
        assert_eq!(binding, crate::task_actions::TaskFilesAction::Binding { flow_board: true });
        let archive = list_archived_dir(&root).unwrap();
        assert_eq!(archive["count"], 0);
        assert_eq!(archive["tasks"], json!([]));
    }

    #[test]
    fn listing_rejects_linked_state_directory() {
        let root = root_path();
        let item = json!({"id": "T-abcdef012345", "title": "Task", "status": "todo"});
        create_task_file(&root, &item, None).unwrap();
        let folder = root_path();
        let outside = root_path();
        symlink(&outside, folder.join(".state")).unwrap();
        assert!(
            listing_dir(&root, Some(&folder), false)
                .unwrap_err()
                .contains("is a link or not a directory")
        );
    }

    #[test]
    fn matching_archive_titles_uses_hint_prefilter_and_parsed_title() {
        let root = root_path();
        let long_title = format!("{}…", "超长标题".repeat(20));
        let item = json!({"id": "T-abcdef012345", "title": long_title, "status": "completed"});
        create_task_file(&root, &item, None).unwrap();
        let mut board = Board::load(&root).unwrap();
        board.refresh();
        let rows = vec![json!({"title": "超长标题".repeat(20)})];
        let titles = board.matching_archive_titles(&rows);
        assert!(titles.contains(&title_key(&item["title"].as_str().unwrap())));
    }

    #[test]
    fn load_rejects_symlink_and_broken_root_paths() {
        let root = root_path();
        assert!(ensure_root(&root).is_ok());
        let link = root.parent().unwrap().join("root-link");
        let _ = fs::remove_file(&link);
        symlink(&root, &link).unwrap();
        assert_eq!(ensure_root(&link), Err("任务目录不可用".to_string()));
        let _ = fs::remove_file(&link);
        let _ = fs::remove_dir(&root);
    }
}
