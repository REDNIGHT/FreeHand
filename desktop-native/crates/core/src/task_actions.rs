//! Pure task-panel action routing and response shaping from `task_panel.py`:
//! `files` actions, `api`/`discover` dispatch, snapshot/listing payloads and mutation/draft replies.

use crate::task_folders::{
    DiscoverSources, discover_directories_guard, discover_sources, files_cwd_guard, location_reply,
    task_panel_stage_guard,
};
use serde_json::{Map, Value, json};
use std::collections::BTreeMap;

pub const UNKNOWN_TASK_ACTION: &str = "未知任务操作";
pub const DRAFT_RESTORE_FIRST: &str = "请先恢复任务";

#[derive(Debug, Clone, PartialEq)]
pub struct TaskMutationArgs {
    pub id: Value,
    pub version: Value,
    pub filename: Value,
}

impl TaskMutationArgs {
    pub fn from_data(data: &Value) -> Self {
        let field = |key: &str| data.get(key).cloned().unwrap_or(Value::Null);
        Self {
            id: field("id"),
            version: field("version"),
            filename: field("filename"),
        }
    }

    pub fn id_str(&self) -> Option<&str> {
        self.id.as_str()
    }

    pub fn version_str(&self) -> Option<&str> {
        self.version.as_str()
    }
}

#[derive(Debug, Clone, PartialEq)]
pub enum TaskFilesAction {
    /// `binding` returns the current location without checking `data.cwd`; flows also embed a
    /// read-only listing of the flow's last discovery note.
    Binding { flow_board: bool },
    Bind,
    Open,
    Refresh,
    Completed,
    Edit(TaskMutationArgs),
    Reopen(TaskMutationArgs),
    Draft(TaskMutationArgs),
}

/// `task_panel.files` action routing in exact guard order: `binding` first, then the checkout cwd
/// guard, then `bind`/filesystem actions, then id/version/filename mutation actions.
pub fn route_task_files(
    data: &Value,
    cwd: &str,
    flow: bool,
) -> Result<TaskFilesAction, &'static str> {
    let action = data.get("action").and_then(Value::as_str);
    if action == Some("binding") {
        return Ok(TaskFilesAction::Binding { flow_board: flow });
    }
    files_cwd_guard(data.get("cwd").and_then(Value::as_str), cwd)?;
    match action {
        Some("bind") => Ok(TaskFilesAction::Bind),
        Some("open") => Ok(TaskFilesAction::Open),
        Some("refresh") => Ok(TaskFilesAction::Refresh),
        Some("completed") => Ok(TaskFilesAction::Completed),
        Some("edit") => Ok(TaskFilesAction::Edit(TaskMutationArgs::from_data(data))),
        Some("reopen") => Ok(TaskFilesAction::Reopen(TaskMutationArgs::from_data(data))),
        Some("draft") => Ok(TaskFilesAction::Draft(TaskMutationArgs::from_data(data))),
        _ => Err(UNKNOWN_TASK_ACTION),
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TaskPanelApiAction {
    Discover,
    Files,
}

/// `task_panel.api`: workflow conversations must use the workflow panel; otherwise only `discover`
/// is split out before entering the locked `files` path.
pub fn route_task_panel_api(
    workflow_stage: bool,
    data: &Value,
) -> Result<TaskPanelApiAction, &'static str> {
    task_panel_stage_guard(workflow_stage)?;
    if data.get("action").and_then(Value::as_str) == Some("discover") {
        Ok(TaskPanelApiAction::Discover)
    } else {
        Ok(TaskPanelApiAction::Files)
    }
}

pub fn discover_reply(session: &str, missing: &[String]) -> Value {
    json!({"session": session, "missing": missing})
}

#[derive(Debug, Clone, PartialEq)]
pub struct TaskDiscoverPlan {
    pub available: Vec<String>,
    pub missing: Vec<String>,
    pub reply: Value,
}

/// `task_panel.discover` guards and folder classification. `sources` is the stored configured list;
/// callers start the discovery turn with `available` and return `reply` on success.
pub fn plan_task_discover<F>(
    data: &Value,
    cwd: &str,
    sources: &[String],
    session: &str,
    is_dir: F,
) -> Result<TaskDiscoverPlan, String>
where
    F: Fn(&str) -> bool,
{
    files_cwd_guard(data.get("cwd").and_then(Value::as_str), cwd)
        .map_err(str::to_string)?;
    discover_directories_guard(data, sources).map_err(str::to_string)?;
    let selection: DiscoverSources = discover_sources(sources, is_dir)?;
    let reply = discover_reply(session, &selection.missing);
    Ok(TaskDiscoverPlan {
        available: selection.available,
        missing: selection.missing,
        reply,
    })
}

/// `task_panel.snapshot`: `tasks/count/issues/filenames/versions`; `Board.snapshot()` appends its
/// `duplicates` list while `list_archived()` keeps the plain snapshot without that field.
pub fn build_task_snapshot(
    rows: &[Value],
    count: usize,
    issues: Vec<Value>,
    filenames: &BTreeMap<String, String>,
    versions: &BTreeMap<String, String>,
    duplicates: Option<Vec<String>>,
) -> Value {
    let mut snapshot = json!({
        "tasks": rows,
        "count": count,
        "issues": issues,
        "filenames": filenames,
        "versions": versions,
    });
    if let Some(duplicates) = duplicates
        && let Some(object) = snapshot.as_object_mut()
    {
        object.insert("duplicates".into(), json!(duplicates));
    }
    snapshot
}

/// `task_panel.listing` note: only a state file whose root equals the listing root contributes its
/// `message` field; a missing message defaults to an empty string while explicit JSON null remains.
pub fn listing_message(state: Option<&Value>, root: &str) -> Value {
    let Some(state) = state else {
        return json!("");
    };
    if state.get("root").and_then(Value::as_str) != Some(root) {
        return json!("");
    }
    state.get("message").cloned().unwrap_or_else(|| json!(""))
}

pub fn listing_reply(snapshot: Value, message: Value, workflow: Value) -> Value {
    let mut object: Map<String, Value> = snapshot.as_object().cloned().unwrap_or_default();
    object.insert("message".into(), message);
    object.insert("workflow".into(), workflow);
    Value::Object(object)
}

/// `task_panel.files` binding payload: the location reply plus `board` for workflow previews.
pub fn binding_reply(sources: &[String], cwd: &str, board: Option<Value>) -> Value {
    let mut reply = location_reply(sources, cwd);
    if let Some(board) = board
        && let Some(object) = reply.as_object_mut()
    {
        object.insert("board".into(), board);
    }
    reply
}

pub fn edit_reply(task: &Value, version: &str, filename: &str) -> Value {
    json!({"task": task, "version": version, "filename": filename})
}

pub fn reopen_reply(task: &Value, version: &str, filename: &str, count: usize) -> Value {
    json!({"task": task, "version": version, "filename": filename, "count": count})
}

/// `draft` reply after `load_active`: completed/cancelled tasks cannot be opened as drafts; the
/// remaining reply uses `draft_item` plus the task status and configured source folders.
pub fn draft_reply(
    item: &Value,
    filename: &str,
    directories: &[String],
) -> Result<Value, String> {
    let status = item.get("status").and_then(Value::as_str).unwrap_or("");
    if matches!(status, "completed" | "cancelled") {
        return Err(DRAFT_RESTORE_FIRST.to_string());
    }
    let id = item.get("id").cloned().unwrap_or(Value::Null);
    let title = item.get("title").cloned().unwrap_or(Value::Null);
    let priority = item.get("priority").cloned().unwrap_or(Value::Null);
    Ok(json!({
        "id": id,
        "title": title,
        "priority": priority,
        "filename": filename,
        "status": status,
        "directories": directories,
    }))
}

pub fn open_reply() -> Value {
    json!({})
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::task_folders::TASK_FILES_CWD_CHANGED;
    use serde_json::json;

    #[test]
    fn files_routes_check_binding_cwd_and_action_order() {
        let mut data = json!({"action": "binding"});
        assert_eq!(
            route_task_files(&data, "/work", true),
            Ok(TaskFilesAction::Binding { flow_board: true })
        );
        data["cwd"] = json!("/other");
        assert_eq!(
            route_task_files(&data, "/work", false),
            Ok(TaskFilesAction::Binding { flow_board: false })
        );
        data["cwd"] = json!("/work");
        assert_eq!(
            route_task_files(&data, "/work", false),
            Ok(TaskFilesAction::Binding { flow_board: false })
        );
        data["action"] = json!("bind");
        assert_eq!(route_task_files(&data, "/work", false), Ok(TaskFilesAction::Bind));
        for (action, expected) in [
            ("open", TaskFilesAction::Open),
            ("refresh", TaskFilesAction::Refresh),
            ("completed", TaskFilesAction::Completed),
        ] {
            data["action"] = json!(action);
            assert_eq!(route_task_files(&data, "/work", false), Ok(expected));
        }
        data["id"] = json!("T-abcdef012345");
        data["version"] = json!("v1");
        data["filename"] = json!("Ship-abcdef01.json");
        for action in ["edit", "reopen", "draft"] {
            data["action"] = json!(action);
            let routed = route_task_files(&data, "/work", false).unwrap();
            let args = match routed {
                TaskFilesAction::Edit(args)
                | TaskFilesAction::Reopen(args)
                | TaskFilesAction::Draft(args) => args,
                other => panic!("unexpected route {other:?}"),
            };
            assert_eq!(args.id_str(), Some("T-abcdef012345"));
            assert_eq!(args.version_str(), Some("v1"));
            assert_eq!(args.filename, json!("Ship-abcdef01.json"));
        }
        data["action"] = json!("unknown");
        assert_eq!(
            route_task_files(&data, "/work", false),
            Err(UNKNOWN_TASK_ACTION)
        );
        data["action"] = json!(3);
        assert_eq!(
            route_task_files(&data, "/work", false),
            Err(UNKNOWN_TASK_ACTION)
        );
        data["cwd"] = json!("/other");
        assert_eq!(
            route_task_files(&data, "/work", false),
            Err(TASK_FILES_CWD_CHANGED)
        );
    }

    #[test]
    fn api_route_and_discover_plan_keep_guard_order() {
        let data = json!({"action": "discover"});
        assert_eq!(
            route_task_panel_api(true, &data),
            Err("Use the workflow task panel. 请使用工作流的任务面板。")
        );
        assert_eq!(
            route_task_panel_api(false, &data),
            Ok(TaskPanelApiAction::Discover)
        );
        assert_eq!(
            route_task_panel_api(false, &json!({"action": "refresh"})),
            Ok(TaskPanelApiAction::Files)
        );
        let sources = vec!["docs".to_string(), "待办".to_string()];
        let data = json!({"cwd": "/work", "directories": ["docs", "待办"]});
        let wrong_cwd = json!({"cwd": "/other", "directories": ["docs", "待办"]});
        assert_eq!(
            plan_task_discover(&wrong_cwd, "/work", &sources, "sid", |_| true),
            Err(TASK_FILES_CWD_CHANGED.into())
        );
        let changed = json!({"cwd": "/work", "directories": ["docs"]});
        assert_eq!(
            plan_task_discover(&changed, "/work", &sources, "sid", |_| true),
            Err("资料目录已更改，请重新打开面板".into())
        );
        assert_eq!(
            plan_task_discover(&json!({"cwd": "/work", "directories": []}), "/work", &[], "sid", |_| true),
            Err("请先选择资料目录".into())
        );
        assert_eq!(
            plan_task_discover(&data, "/work", &sources, "sid", |_| false),
            Err("没有可用的资料目录：docs；待办".into())
        );
        let plan = plan_task_discover(&data, "/work", &sources, "sid", |path| path == "docs").unwrap();
        assert_eq!(plan.available, vec!["docs"]);
        assert_eq!(plan.missing, vec!["待办"]);
        assert_eq!(
            plan.reply,
            json!({"session": "sid", "missing": ["待办"]})
        );
    }

    #[test]
    fn snapshot_listing_and_reply_payloads_match_task_panel() {
        let rows = vec![json!({"id": "T-abcdef012345", "title": "Ship"})];
        let filenames = BTreeMap::from([(
            "T-abcdef012345".to_string(),
            "Ship-abcdef01.json".to_string(),
        )]);
        let versions = BTreeMap::from([("T-abcdef012345".to_string(), "v1".to_string())]);
        let plain = build_task_snapshot(
            &rows,
            3,
            vec![json!({"file": "active/x.json", "reason": "bad"})],
            &filenames,
            &versions,
            None,
        );
        assert_eq!(plain["count"], 3);
        assert!(plain.get("duplicates").is_none());
        let board = build_task_snapshot(&rows, 3, Vec::new(), &filenames, &versions, Some(vec![]));
        assert_eq!(board["duplicates"], json!([]));

        assert_eq!(listing_message(None, "/work/.tasks"), json!(""));
        assert_eq!(
            listing_message(
                Some(&json!({"root": "/work/.tasks", "message": "上次整理新增 2 项任务"})),
                "/work/.tasks"
            ),
            json!("上次整理新增 2 项任务")
        );
        assert_eq!(
            listing_message(
                Some(&json!({"root": "/work/.tasks", "message": null})),
                "/work/.tasks"
            ),
            json!(null)
        );
        assert_eq!(
            listing_message(
                Some(&json!({"root": "/other", "message": "x"})),
                "/work/.tasks"
            ),
            json!("")
        );
        let listing = listing_reply(board.clone(), json!("note"), json!({"count": 1, "todo": null}));
        assert_eq!(listing["message"], "note");
        assert_eq!(listing["workflow"], json!({"count": 1, "todo": null}));
        assert_eq!(listing["tasks"], board["tasks"]);

        let sources = vec!["docs".to_string()];
        assert_eq!(
            binding_reply(&sources, "/work", None),
            json!({"directories": ["docs"], "cwd": "/work"})
        );
        assert_eq!(
            binding_reply(&sources, "/work", Some(listing.clone()))["board"],
            listing
        );
        let task = json!({"id": "T-abcdef012345", "title": "Ship", "status": "todo"});
        assert_eq!(
            edit_reply(&task, "v1", "Ship-abcdef01.json"),
            json!({"task": task, "version": "v1", "filename": "Ship-abcdef01.json"})
        );
        assert_eq!(
            reopen_reply(&task, "v1", "Ship-abcdef01.json", 2),
            json!({"task": task, "version": "v1", "filename": "Ship-abcdef01.json", "count": 2})
        );
        assert_eq!(
            draft_reply(&task, "Ship-abcdef01.json", &sources).unwrap(),
            json!({
                "id": "T-abcdef012345", "title": "Ship", "priority": null,
                "filename": "Ship-abcdef01.json", "status": "todo", "directories": ["docs"],
            })
        );
        for status in ["completed", "cancelled"] {
            let blocked = json!({"id": "T-abcdef012345", "title": "Ship", "status": status});
            assert_eq!(
                draft_reply(&blocked, "Ship-abcdef01.json", &sources),
                Err(DRAFT_RESTORE_FIRST.into())
            );
        }
        assert_eq!(open_reply(), json!({}));
    }
}
