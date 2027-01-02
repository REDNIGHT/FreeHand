//! Sidebar project composition from `server.py::Hub`: `project_names`, `project_matches`,
//! `row` and `projects` (saved `web_projects` settings, unloaded folders, added/hidden lists,
//! project labels, pinned-first session pages and archived counts).

use crate::session_info::{all_sessions, project_path};
use crate::session_settings::{load_settings, python_truthy};
use crate::task_casefold::casefold;
use serde_json::{Map, Value, json};
use std::cmp::Ordering;
use std::collections::{BTreeMap, HashMap, HashSet};
use std::path::{Component, Path};

pub const MAX_LISTED: usize = 60;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
pub struct SessionLive {
    pub waiting: bool,
    pub busy: bool,
    pub question_count: u64,
}

#[derive(Clone, Copy, Debug)]
pub struct ProjectsQuery<'a> {
    pub cwd: Option<&'a str>,
    pub limit: usize,
    pub every: &'a [String],
    pub sessions: bool,
}

impl<'a> ProjectsQuery<'a> {
    pub fn new(cwd: Option<&'a str>) -> Self {
        Self { cwd, limit: MAX_LISTED, every: &[], sessions: true }
    }
}

fn path_parts(raw: &str) -> Vec<String> {
    if raw.is_empty() {
        return Vec::new();
    }
    let double_root = raw.starts_with("//") && !raw.starts_with("///");
    let mut parts = Vec::new();
    for component in Path::new(raw).components() {
        match component {
            Component::RootDir => parts.push(if double_root { "//" } else { "/" }.to_string()),
            Component::CurDir => {}
            Component::ParentDir => parts.push("..".to_string()),
            Component::Normal(name) => parts.push(name.to_string_lossy().into_owned()),
            Component::Prefix(prefix) => parts.push(prefix.as_os_str().to_string_lossy().into_owned()),
        }
    }
    parts
}

fn join_parts(parts: &[String]) -> String {
    if parts.is_empty() {
        return ".".to_string();
    }
    if parts[0] == "/" || parts[0] == "//" {
        if parts.len() == 1 {
            return parts[0].clone();
        }
        return format!("{}{}", parts[0], parts[1..].join("/"));
    }
    parts.join("/")
}

/// `server.project_names`: a saved alias when truthy, else the shortest trailing path suffix
/// distinguishing the folder from every other listed folder.
pub fn project_names(paths: &[String], aliases: &Map<String, Value>) -> Map<String, Value> {
    let mut seen = HashSet::new();
    let entries: Vec<(&String, Vec<String>)> = paths
        .iter()
        .filter(|path| seen.insert((*path).clone()))
        .map(|path| (path, path_parts(path)))
        .collect();
    let mut counts: BTreeMap<Vec<String>, usize> = BTreeMap::new();
    for (_, folders) in &entries {
        for index in 0..folders.len() {
            *counts.entry(folders[index..].to_vec()).or_default() += 1;
        }
    }
    let mut names = Map::new();
    for (path, folders) in entries {
        if let Some(alias) = aliases.get(path).filter(|value| python_truthy(Some(value))) {
            names.insert(path.clone(), alias.clone());
            continue;
        }
        let mut size = 1;
        while size < folders.len() && counts.get(&folders[folders.len() - size..]).copied().unwrap_or(0) > 1 {
            size += 1;
        }
        let suffix = if folders.is_empty() || size >= folders.len() {
            folders.as_slice()
        } else {
            &folders[folders.len() - size..]
        };
        names.insert(path.clone(), json!(join_parts(suffix)));
    }
    names
}

/// `Path(path).name` for POSIX-like paths, including `..` and trailing slashes.
pub fn path_name(raw: &str) -> String {
    let mut last: Option<String> = None;
    for component in Path::new(raw).components() {
        match component {
            Component::Normal(name) => last = Some(name.to_string_lossy().into_owned()),
            Component::ParentDir => last = Some("..".to_string()),
            Component::CurDir | Component::RootDir => {}
            Component::Prefix(prefix) => last = Some(prefix.as_os_str().to_string_lossy().into_owned()),
        }
    }
    if let Some(name) = last {
        return name;
    }
    if raw == "." || raw.is_empty() {
        return String::new();
    }
    // A path made only of root components, or a trailing "." after a root, has no name.
    if raw.trim_end_matches('/').is_empty() {
        return String::new();
    }
    String::new()
}

/// `server.project_matches`: an already-casefolded `needle` matches the project label or folder name.
pub fn project_matches(name: &str, path: Option<&str>, needle: &str) -> bool {
    casefold(name).contains(needle)
        || path.is_some_and(|path| casefold(&path_name(path)).contains(needle))
}

/// `Hub.row`: one session as the sidebar lists it. `live` carries controller state when open.
pub fn row(session: &Value, names: Option<&Map<String, Value>>, live: Option<&SessionLive>) -> Value {
    let Some(s) = session.as_object() else {
        return json!({});
    };
    let folder = project_path(session);
    let label = names
        .and_then(|names| folder.and_then(|folder| names.get(folder)))
        .filter(|value| python_truthy(Some(value)));
    let project = match label {
        Some(value) => value.clone(),
        None if folder.is_some_and(|folder| !folder.is_empty()) => json!(path_name(folder.unwrap_or(""))),
        None => json!("No project"),
    };
    let branch = s
        .get("worktree")
        .filter(|value| python_truthy(Some(value)))
        .and_then(Value::as_object)
        .and_then(|worktree| worktree.get("branch"))
        .filter(|value| python_truthy(Some(value)))
        .cloned()
        .unwrap_or_else(|| json!(""));
    let no_messages = !python_truthy(s.get("turns")) && !python_truthy(s.get("has_messages"));
    let mut out = Map::new();
    out.insert("id".to_string(), s.get("id").cloned().unwrap_or(Value::Null));
    out.insert(
        "title".to_string(),
        s.get("title").filter(|value| python_truthy(Some(value))).cloned().unwrap_or_else(|| json!("")),
    );
    out.insert("updated".to_string(), s.get("updated").cloned().unwrap_or(Value::Null));
    out.insert("asked".to_string(), s.get("asked").cloned().unwrap_or(Value::Null));
    if python_truthy(s.get("quoted_title")) {
        out.insert("quoted_title".to_string(), json!(true));
    }
    out.insert("project".to_string(), project);
    out.insert("branch".to_string(), branch);
    out.insert("waiting".to_string(), json!(live.is_some_and(|state| state.waiting)));
    if no_messages {
        out.insert("no_messages".to_string(), json!(true));
    }
    out.insert("calls".to_string(), s.get("turns").cloned().unwrap_or_else(|| json!(0)));
    out.insert("busy".to_string(), json!(live.is_some_and(|state| state.busy)));
    out.insert("question_count".to_string(), json!(live.map(|state| state.question_count).unwrap_or(0)));
    out.insert("pinned".to_string(), json!(python_truthy(s.get("pinned"))));
    out.insert("archived".to_string(), json!(python_truthy(s.get("archived"))));
    Value::Object(out)
}

fn string_list(value: Option<&Value>) -> Vec<String> {
    match value {
        Some(Value::Array(items)) => items.iter().filter_map(Value::as_str).map(str::to_string).collect(),
        Some(Value::String(text)) => text.chars().map(|ch| ch.to_string()).collect(),
        _ => Vec::new(),
    }
}

fn asked_key(value: Option<&Value>) -> f64 {
    value.and_then(Value::as_f64).unwrap_or(0.0)
}

/// `Hub.projects`: group the supplied (or freshly scanned) interactive sessions into sidebar
/// projects, honoring `web_projects` settings and the session page rules.
pub fn projects(
    home: &Path,
    settings: &Value,
    query: &ProjectsQuery,
    found: Option<&[Value]>,
    live: Option<&HashMap<String, SessionLive>>,
) -> Result<Vec<Value>, String> {
    let saved = settings.get("web_projects").and_then(Value::as_object).cloned().unwrap_or_default();
    let unloaded = saved.get("unloaded").and_then(Value::as_object).cloned().unwrap_or_default();
    let has_unloaded = !unloaded.is_empty();
    let scanning;
    let sessions: &[Value] = match found {
        Some(list) => list,
        None => {
            let all = all_sessions(home)?;
            scanning = all
                .into_iter()
                .filter(|session| {
                    python_truthy(session.get("interactive"))
                        && project_path(session).is_some_and(|folder| !folder.is_empty())
                        && project_path(session).is_none_or(|folder| !unloaded.contains_key(folder))
                })
                .collect::<Vec<_>>();
            &scanning
        }
    };
    let mut rows: Vec<(String, Vec<Value>)> = Vec::new();
    let mut row_index: HashMap<String, usize> = HashMap::new();
    let mut last_asked: HashMap<String, Value> = HashMap::new();
    for (path, asked) in &unloaded {
        last_asked.insert(path.clone(), asked.clone());
    }
    let mut archived: HashMap<String, usize> = HashMap::new();
    for session in sessions {
        let Some(folder) = project_path(session).filter(|folder| !folder.is_empty()) else {
            continue;
        };
        if !python_truthy(session.get("interactive")) {
            continue;
        }
        let index = match row_index.get(folder).copied() {
            Some(index) => index,
            None => {
                let index = rows.len();
                rows.push((folder.to_string(), Vec::new()));
                row_index.insert(folder.to_string(), index);
                if has_unloaded {
                    last_asked.entry(folder.to_string()).or_insert_with(|| {
                        session.get("asked").cloned().unwrap_or(json!(0.0))
                    });
                }
                index
            }
        };
        if python_truthy(session.get("archived")) {
            *archived.entry(folder.to_string()).or_default() += 1;
        } else {
            rows[index].1.push(session.clone());
        }
    }
    for (path, asked) in &unloaded {
        if python_truthy(Some(asked)) && !row_index.contains_key(path) {
            row_index.insert(path.clone(), rows.len());
            rows.push((path.clone(), Vec::new()));
        }
    }
    let mut fresh_candidates: Vec<String> = Vec::new();
    if let Some(cwd) = query.cwd {
        fresh_candidates.push(cwd.to_string());
    }
    fresh_candidates.extend(string_list(saved.get("added")).into_iter().rev());
    let mut seen_fresh = HashSet::new();
    let mut fresh = Vec::new();
    for path in fresh_candidates {
        if !seen_fresh.insert(path.clone()) {
            continue;
        }
        if !row_index.contains_key(&path) && Path::new(&path).is_dir() {
            fresh.push(path);
        }
    }
    let mut hidden: HashSet<String> = string_list(saved.get("hidden")).into_iter().collect();
    hidden.remove(query.cwd.unwrap_or("None"));
    let every: HashSet<&str> = query.every.iter().map(String::as_str).collect();
    let mut ordered: Vec<String> = if has_unloaded {
        let mut keys: Vec<&(String, Vec<Value>)> = rows.iter().collect();
        keys.sort_by(|left, right| {
            let left_key = asked_key(last_asked.get(&left.0));
            let right_key = asked_key(last_asked.get(&right.0));
            right_key.partial_cmp(&left_key).unwrap_or(Ordering::Equal)
        });
        keys.into_iter().map(|(path, _)| path.clone()).collect()
    } else {
        rows.iter().map(|(path, _)| path.clone()).collect()
    };
    ordered.extend(fresh.into_iter().filter(|path| !hidden.contains(path)));
    let shown: Vec<String> = ordered.into_iter().filter(|path| !hidden.contains(path)).collect();
    let aliases = saved.get("names").and_then(Value::as_object).cloned().unwrap_or_default();
    let names = project_names(&shown, &aliases);
    let limit = query.limit.max(1);
    let mut result = Vec::new();
    for path in shown.iter().take(limit) {
        let listed = row_index.get(path).map(|index| &rows[*index].1);
        let listed_len = listed.map(Vec::len).unwrap_or(0);
        let mut project = Map::new();
        project.insert("path".to_string(), json!(path));
        project.insert("name".to_string(), names.get(path).cloned().unwrap_or_else(|| json!(path)));
        project.insert("missing".to_string(), json!(!Path::new(path).is_dir()));
        project.insert("count".to_string(), json!(listed_len));
        project.insert("archived".to_string(), json!(archived.get(path).copied().unwrap_or(0)));
        if unloaded.contains_key(path) {
            project.insert("unloaded".to_string(), json!(true));
        }
        if query.sessions {
            let mut page: Vec<&Value> = listed.map(|items| items.iter().collect()).unwrap_or_default();
            page.sort_by_key(|session| !python_truthy(session.get("pinned")));
            if !every.contains(path.as_str()) {
                page.truncate(MAX_LISTED);
            }
            let rows_out: Vec<Value> = page
                .into_iter()
                .map(|session| {
                    let state = live.and_then(|map| {
                        session.get("id").and_then(Value::as_str).and_then(|id| map.get(id))
                    });
                    row(session, Some(&names), state)
                })
                .collect();
            project.insert("sessions".to_string(), Value::Array(rows_out));
        }
        result.push(Value::Object(project));
    }
    Ok(result)
}

/// `Hub.projects` with settings loaded from `home/config.json`.
pub fn projects_at(
    home: &Path,
    query: &ProjectsQuery,
    found: Option<&[Value]>,
    live: Option<&HashMap<String, SessionLive>>,
) -> Result<Vec<Value>, String> {
    let settings = load_settings(home);
    projects(home, &settings, query, found, live)
}


fn unloaded_contains(unloaded: &Value, project: Option<&str>) -> bool {
    match unloaded {
        Value::Object(map) => project.is_some_and(|path| map.contains_key(path)),
        Value::Array(items) => match project {
            Some(path) => items.iter().any(|item| item.as_str() == Some(path)),
            None => items.iter().any(Value::is_null),
        },
        _ => false,
    }
}

fn decimal_param(value: Option<&String>, default: usize) -> usize {
    let Some(text) = value.filter(|text| !text.is_empty() && text.chars().all(|ch| ch.is_ascii_digit())) else {
        return default;
    };
    text.parse::<usize>().unwrap_or(usize::MAX)
}

fn sort_asked_desc(sessions: &mut [Value]) {
    sessions.sort_by(|left, right| {
        let left_key = asked_key(left.get("asked"));
        let right_key = asked_key(right.get("asked"));
        right_key.partial_cmp(&left_key).unwrap_or(Ordering::Equal)
    });
}

fn sidebar_page(matched: &[Value], offset: usize, pages: usize) -> Vec<Value> {
    if offset >= matched.len() {
        return Vec::new();
    }
    let end = offset.saturating_add(pages.saturating_mul(MAX_LISTED)).min(matched.len());
    matched[offset..end].to_vec()
}

/// `Hub.sidebar`: one paginated sidebar list (`projects`, `conversations` or one project's
/// `sessions`) filtered before slicing. `found` is an optional listed-sessions snapshot; when
/// omitted the visible sessions are scanned from `home`.
pub fn sidebar(
    home: &Path,
    query: &HashMap<String, String>,
    cwd: Option<&str>,
    found: Option<&[Value]>,
    live: Option<&HashMap<String, SessionLive>>,
) -> Result<Value, String> {
    let kind = query.get("kind").map(String::as_str);
    let needle = casefold(query.get("q").map(|text| text.trim()).unwrap_or(""));
    let offset = decimal_param(query.get("offset"), 0);
    let pages = decimal_param(query.get("pages"), 1).max(1);
    let settings = load_settings(home);
    let unloaded = crate::session_settings::unloaded_projects(home);
    let is_sessions = kind == Some("sessions") && query.get("path").is_some_and(|path| !path.is_empty());
    if kind == Some("projects") {
        let mut scanned;
        let sessions = match found {
            Some(items) => {
                scanned = items
                    .iter()
                    .filter(|session| {
                        python_truthy(session.get("interactive"))
                            && project_path(session).is_some_and(|folder| !folder.is_empty())
                            && project_path(session).is_none_or(|folder| !unloaded_contains(&unloaded, Some(folder)))
                    })
                    .cloned()
                    .collect::<Vec<_>>();
                sort_asked_desc(&mut scanned);
                Some(scanned.as_slice())
            }
            None => None,
        };
        let project_query = ProjectsQuery { cwd, limit: 1_000_000, every: &[], sessions: false };
        let rows = projects(home, &settings, &project_query, sessions, live)?;
        let matched: Vec<Value> = if needle.is_empty() {
            rows.clone()
        } else {
            rows.iter()
                .filter(|project| {
                    project_matches(
                        project.get("name").and_then(Value::as_str).unwrap_or(""),
                        project.get("path").and_then(Value::as_str),
                        &needle,
                    )
                })
                .cloned()
                .collect()
        };
        let total = rows.len();
        let matches = matched.len();
        let page = sidebar_page(&matched, offset, pages);
        return Ok(json!({"rows": page, "total": total, "matches": matches}));
    }
    if kind != Some("conversations") && !is_sessions {
        return Err("Choose a sidebar list.".to_string());
    }
    let project = if is_sessions { query.get("path").map(String::as_str) } else { None };
    let mut rows: Vec<Value> = if unloaded_contains(&unloaded, project) {
        Vec::new()
    } else {
        let scanned;
        let source: Vec<Value> = match found {
            Some(items) => items.to_vec(),
            None => {
                scanned = all_sessions(home)?;
                scanned
            }
        };
        source
            .into_iter()
            .filter(|session| {
                python_truthy(session.get("interactive"))
                    && !python_truthy(session.get("archived"))
                    && project_path(session) == project
            })
            .collect()
    };
    sort_asked_desc(&mut rows);
    rows.sort_by_key(|session| !python_truthy(session.get("pinned")));
    let matched: Vec<Value> = if needle.is_empty() {
        rows.clone()
    } else {
        rows.iter()
            .filter(|session| {
                casefold(session.get("title").and_then(Value::as_str).unwrap_or("")).contains(&needle)
            })
            .cloned()
            .collect()
    };
    let total = rows.len();
    let matches = matched.len();
    let page = sidebar_page(&matched, offset, pages);
    let rows_out: Vec<Value> = page
        .iter()
        .map(|session| {
            let state =
                live.and_then(|map| session.get("id").and_then(Value::as_str).and_then(|id| map.get(id)));
            row(session, None, state)
        })
        .collect();
    Ok(json!({"rows": rows_out, "total": total, "matches": matches}))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::session_settings::{save_setting, write_settings};
    use tempfile::tempdir;

    #[test]
    fn project_names_uses_shortest_unique_suffix_and_truthy_aliases() {
        let paths = ["/a/x/proj", "/b/x/proj", "/c/other", "/c/unique"];
        let strings: Vec<String> = paths.iter().map(|path| path.to_string()).collect();
        let names = project_names(&strings, &Map::new());
        assert_eq!(names["/a/x/proj"], "a/x/proj");
        assert_eq!(names["/b/x/proj"], "b/x/proj");
        assert_eq!(names["/c/other"], "other");
        assert_eq!(names["/c/unique"], "unique");

        let aliases = json!({"/a/x/proj": "Alpha", "/c/other": "", "/c/unique": null});
        let names = project_names(&strings, aliases.as_object().unwrap());
        assert_eq!(names["/a/x/proj"], "Alpha");
        assert_eq!(names["/b/x/proj"], "b/x/proj");
        assert_eq!(names["/c/other"], "other");
        assert_eq!(names["/c/unique"], "unique");

        let relative = ["foo", "dir/foo", "dir/sub/bar"].map(str::to_string);
        let names = project_names(&relative, &Map::new());
        assert_eq!(names["foo"], "foo");
        assert_eq!(names["dir/foo"], "dir/foo");
        assert_eq!(names["dir/sub/bar"], "bar");

        for (path, expected) in [("/", "/"), ("", "."), ("a/./b", "b"), ("../x", "x"), ("//srv/p", "p")] {
            let names = project_names(&[path.to_string()], &Map::new());
            assert_eq!(names[path], expected, "{path}");
        }
    }

    #[test]
    fn project_matches_casefolds_label_and_folder_name() {
        assert!(project_matches("Alpha", Some("/srv/alpha"), "alp"));
        assert!(project_matches("Beta", Some("/srv/Other"), "other"));
        assert!(project_matches("测试", Some("/x/Y"), "测试"));
        assert!(project_matches("Straße", None, "strasse"));
        assert!(!project_matches("Alpha", None, "alpha-2"));
        assert!(project_matches("x", None, "x"));
        assert_eq!(path_name("/"), "");
        assert_eq!(path_name("."), "");
        assert_eq!(path_name(""), "");
        assert_eq!(path_name("/a/b/"), "b");
        assert_eq!(path_name("a/.."), "..");
    }

    #[test]
    fn row_matches_hub_row_defaults_live_state_and_no_messages() {
        let session = json!({
            "id": "s1",
            "title": "First",
            "updated": 12.5,
            "asked": 10,
            "quoted_title": true,
            "interactive": true,
            "project": "/work/a",
            "pinned": 1,
            "archived": false,
            "turns": 2,
            "has_messages": false,
            "worktree": {"branch": "feat/x"},
        });
        let names = json!({"/work/a": "Custom"}).as_object().unwrap().clone();
        let live = SessionLive { waiting: true, busy: true, question_count: 3 };
        let expected = json!({
            "id": "s1",
            "title": "First",
            "updated": 12.5,
            "asked": 10,
            "quoted_title": true,
            "project": "Custom",
            "branch": "feat/x",
            "waiting": true,
            "calls": 2,
            "busy": true,
            "question_count": 3,
            "pinned": true,
            "archived": false,
        });
        assert_eq!(row(&session, Some(&names), Some(&live)), expected);

        let minimal = json!({
            "id": "s2",
            "project": "/work/a",
            "updated": 3,
            "asked": 4,
            "turns": 0,
            "has_messages": false,
            "worktree": null,
        });
        let out = row(&minimal, None, None);
        assert_eq!(out["title"], "");
        assert_eq!(out["project"], "a");
        assert_eq!(out["branch"], "");
        assert_eq!(out["calls"], 0);
        assert_eq!(out["waiting"], false);
        assert_eq!(out["busy"], false);
        assert_eq!(out["question_count"], 0);
        assert_eq!(out["no_messages"], true);
        assert!(out.get("quoted_title").is_none());
        let loose = json!({"id": "s3", "project": null, "cwd": "/x/y", "updated": 1, "asked": 1});
        assert_eq!(row(&loose, None, None)["project"], "No project");
    }

    #[test]
    fn projects_orders_unloaded_and_fresh_projects_with_labels_and_session_pages() {
        let dir = tempdir().unwrap();
        let home = dir.path().join("home");
        let a = dir.path().join("a");
        let b = dir.path().join("b");
        let c = dir.path().join("c");
        let added = dir.path().join("added");
        let hidden = dir.path().join("hidden");
        let missing = dir.path().join("missing");
        for path in [&a, &b, &c, &added, &hidden] {
            std::fs::create_dir_all(path).unwrap();
        }
        let a = a.to_string_lossy().into_owned();
        let b = b.to_string_lossy().into_owned();
        let c = c.to_string_lossy().into_owned();
        let added = added.to_string_lossy().into_owned();
        let hidden = hidden.to_string_lossy().into_owned();
        let settings = json!({"web_projects": {
            "added": [added, hidden, missing.to_string_lossy()],
            "hidden": [hidden, added],
            "unloaded": {b.clone(): 5.0, "/tmp/unloaded-only": 10.0, "/tmp/zero": 0.0},
            "names": {a.clone(): "Custom", b.clone(): ""},
        }});
        write_settings(&home, &settings).unwrap();
        let found = vec![
            json!({"id": "a1", "title": "First", "updated": 1, "asked": 10, "interactive": true,
                   "project": a, "pinned": false, "archived": false, "turns": 2, "has_messages": true,
                   "worktree": {"branch": "feat"}}),
            json!({"id": "a2", "title": "Pin", "updated": 2, "asked": 20, "interactive": true,
                   "project": a, "pinned": true, "archived": false, "turns": 0, "has_messages": false}),
            json!({"id": "a3", "title": "Arc", "updated": 3, "asked": 30, "interactive": true,
                   "project": a, "archived": true}),
            json!({"id": "s4", "title": "Other", "updated": 4, "asked": 40, "interactive": true, "project": b}),
            json!({"id": "s5", "title": "Loose", "updated": 5, "asked": 50, "interactive": true, "project": null}),
            json!({"id": "s6", "title": "Non", "updated": 6, "asked": 60, "project": a}),
            json!({"id": "s7", "title": "Empty", "updated": 7, "asked": 70, "interactive": true, "project": ""}),
            json!({"id": "c1", "title": "See", "updated": 8, "asked": 50, "interactive": true, "project": c,
                   "turns": 1, "has_messages": false}),
        ];
        // Hub.projects receives sessions already filtered by unloaded for automatic scans.
        let found: Vec<Value> = [0, 1, 2, 4, 5, 6, 7].into_iter().map(|index| found[index].clone()).collect();
        let query = ProjectsQuery { cwd: Some(&hidden), limit: 10, every: &[], sessions: true };
        let listed = projects(&home, &settings, &query, Some(&found), None).unwrap();
        let paths: Vec<&str> = listed.iter().map(|p| p["path"].as_str().unwrap()).collect();
        assert_eq!(paths, [c.as_str(), a.as_str(), "/tmp/unloaded-only", b.as_str(), hidden.as_str()]);
        let by_path: HashMap<&str, &Value> = listed.iter().map(|p| (p["path"].as_str().unwrap(), p)).collect();
        assert_eq!(by_path[a.as_str()]["name"], "Custom");
        assert_eq!(by_path[a.as_str()]["count"], 2);
        assert_eq!(by_path[a.as_str()]["archived"], 1);
        assert_eq!(by_path[a.as_str()]["sessions"].as_array().unwrap().len(), 2);
        assert_eq!(by_path[a.as_str()]["sessions"][0]["id"], "a2");
        assert_eq!(by_path[a.as_str()]["sessions"][1]["id"], "a1");
        assert_eq!(by_path["/tmp/unloaded-only"]["unloaded"], true);
        assert_eq!(by_path["/tmp/unloaded-only"]["missing"], true);
        assert_eq!(by_path["/tmp/unloaded-only"]["count"], 0);
        assert_eq!(by_path[b.as_str()]["name"], "b");
        assert_eq!(by_path[b.as_str()]["count"], 0);
        assert_eq!(by_path[b.as_str()]["unloaded"], true);
        assert_eq!(by_path[hidden.as_str()]["name"], "hidden");
        assert_eq!(by_path[hidden.as_str()]["count"], 0);
        assert!(by_path[hidden.as_str()].get("unloaded").is_none());
        assert!(!by_path.contains_key(added.as_str()));
        assert!(!by_path.contains_key("/tmp/zero"));

        let limited = projects(&home, &settings, &query, Some(&found), None).unwrap();
        assert_eq!(limited.len(), 5);
        let only_two = projects(
            &home,
            &settings,
            &ProjectsQuery { limit: 2, sessions: false, ..query },
            Some(&found),
            None,
        )
        .unwrap();
        assert_eq!(only_two.len(), 2);
        assert!(only_two[0].get("sessions").is_none());
        assert_eq!(only_two[0]["count"], 1);
        let one = projects(
            &home,
            &settings,
            &ProjectsQuery { limit: 0, ..query },
            Some(&found),
            None,
        )
        .unwrap();
        assert_eq!(one.len(), 1);
    }

    #[test]
    fn projects_caps_sessions_at_sixty_unless_every_names_the_project() {
        let dir = tempdir().unwrap();
        let proj = dir.path().join("p");
        std::fs::create_dir_all(&proj).unwrap();
        let path = proj.to_string_lossy().into_owned();
        let found: Vec<Value> = (0..65)
            .map(|index| {
                json!({"id": format!("s{index}"), "title": format!("T{index}"), "updated": index,
                       "asked": index, "interactive": true, "project": path, "pinned": index % 2 == 1,
                       "archived": false, "turns": 1, "has_messages": true})
            })
            .collect();
        let every = [path.clone()];
        let base = ProjectsQuery { cwd: None, limit: 60, every: &[], sessions: true };
        let capped = projects(dir.path(), &json!({}), &base, Some(&found), None).unwrap();
        let sessions = capped[0]["sessions"].as_array().unwrap();
        assert_eq!(sessions.len(), 60);
        assert_eq!(sessions[0]["id"], "s1");
        assert_eq!(sessions[1]["id"], "s3");
        let all = projects(
            dir.path(),
            &json!({}),
            &ProjectsQuery { every: &every, ..base },
            Some(&found),
            None,
        )
        .unwrap();
        assert_eq!(all[0]["sessions"].as_array().unwrap().len(), 65);
        let mut live = HashMap::new();
        live.insert("s0".to_string(), SessionLive { waiting: true, busy: false, question_count: 2 });
        let with_live = projects(dir.path(), &json!({}), &base, Some(&found), Some(&live)).unwrap();
        assert!(with_live[0]["sessions"].as_array().unwrap().iter().any(|row| row["id"] == "s0"
            && row["question_count"] == 2));
    }

    #[test]
    fn projects_at_scans_disk_sessions_and_filters_noninteractive_and_unloaded() {
        let dir = tempdir().unwrap();
        let home = dir.path().join("home");
        let project = dir.path().join("proj");
        let other = dir.path().join("other");
        std::fs::create_dir_all(&project).unwrap();
        let other_key = other.to_string_lossy().into_owned();
        let mut unloaded = Map::new();
        unloaded.insert(other_key, json!(9));
        save_setting(&home, "web_projects", json!({"unloaded": unloaded})).unwrap();
        let project = project.to_string_lossy().into_owned();
        let other = other.to_string_lossy().into_owned();
        let sessions = home.join("sessions");
        for (id, data) in [
            ("s1", json!({"id": "s1", "cwd": project, "created": 100.0, "interactive": true, "keep_empty": true})),
            ("s2", json!({"id": "s2", "cwd": project, "created": 200.0, "interactive": false, "keep_empty": true})),
            ("s3", json!({"id": "s3", "cwd": other, "created": 300.0, "interactive": true, "keep_empty": true})),
        ] {
            let folder = sessions.join(id);
            std::fs::create_dir_all(&folder).unwrap();
            std::fs::write(folder.join("session.json"), serde_json::to_string(&data).unwrap()).unwrap();
        }
        let query = ProjectsQuery::new(None);
        let listed = projects_at(&home, &query, None, None).unwrap();
        assert_eq!(listed.len(), 2);
        assert_eq!(listed[0]["path"], project);
        assert_eq!(listed[0]["count"], 1);
        assert_eq!(listed[0]["sessions"].as_array().unwrap().len(), 1);
        assert_eq!(listed[0]["sessions"][0]["id"], "s1");
        assert_eq!(listed[1]["path"], other);
        assert_eq!(listed[1]["unloaded"], true);
        assert_eq!(listed[1]["count"], 0);
        assert_eq!(listed[1]["sessions"], json!([]));
    }

    #[test]
    fn sidebar_lists_projects_loose_conversations_and_project_sessions_with_paging() {
        let dir = tempdir().unwrap();
        let home = dir.path().join("home");
        let a = dir.path().join("a");
        let b = dir.path().join("b");
        std::fs::create_dir_all(&a).unwrap();
        std::fs::create_dir_all(&b).unwrap();
        let a = a.to_string_lossy().into_owned();
        let b = b.to_string_lossy().into_owned();
        let mut unloaded = Map::new();
        unloaded.insert(b.clone(), json!(3));
        write_settings(
            &home,
            &json!({"web_projects": {"unloaded": unloaded, "names": {a.clone(): "Alpha"}, "added": []}}),
        )
        .unwrap();
        let found = vec![
            json!({"id": "s1", "title": "Loose One", "updated": 1, "asked": 10, "interactive": true,
                   "project": null, "pinned": false, "archived": false, "turns": 1, "has_messages": true}),
            json!({"id": "s2", "title": "Loose Pin", "updated": 2, "asked": 20, "interactive": true,
                   "project": null, "pinned": true, "archived": false, "turns": 1, "has_messages": true}),
            json!({"id": "s3", "title": "Loose Arc", "updated": 3, "asked": 30, "interactive": true,
                   "project": null, "archived": true}),
            json!({"id": "s4", "title": "A one", "updated": 4, "asked": 40, "interactive": true,
                   "project": a, "pinned": false, "archived": false, "turns": 1, "has_messages": true}),
            json!({"id": "s5", "title": "A pin", "updated": 5, "asked": 50, "interactive": true,
                   "project": a, "pinned": true, "archived": false, "turns": 1, "has_messages": true}),
            json!({"id": "s6", "title": "B one", "updated": 6, "asked": 60, "interactive": true,
                   "project": b, "archived": false}),
        ];
        let query = |pairs: &[(&str, &str)]| -> HashMap<String, String> {
            pairs.iter().map(|(key, value)| (key.to_string(), value.to_string())).collect()
        };

        let hit = sidebar(&home, &query(&[("kind", "projects"), ("q", "alp")]), None, Some(&found), None).unwrap();
        assert_eq!(hit["total"], 2);
        assert_eq!(hit["matches"], 1);
        assert_eq!(hit["rows"].as_array().unwrap().len(), 1);
        assert_eq!(hit["rows"][0]["path"], a);
        assert_eq!(hit["rows"][0]["name"], "Alpha");
        assert_eq!(hit["rows"][0]["count"], 2);

        let all = sidebar(&home, &query(&[("kind", "projects"), ("q", "")]), None, Some(&found), None).unwrap();
        assert_eq!(all["total"], 2);
        assert_eq!(all["matches"], 2);
        assert_eq!(all["rows"][1]["path"], b);
        assert_eq!(all["rows"][1]["unloaded"], true);
        assert_eq!(all["rows"][1]["count"], 0);

        let loose = sidebar(&home, &query(&[("kind", "conversations"), ("q", "")]), None, Some(&found), None).unwrap();
        assert_eq!(loose["total"], 2);
        assert_eq!(loose["matches"], 2);
        let rows = loose["rows"].as_array().unwrap();
        assert_eq!(rows[0]["id"], "s2");
        assert_eq!(rows[0]["pinned"], true);
        assert_eq!(rows[0]["project"], "No project");
        assert_eq!(rows[1]["id"], "s1");
        assert_eq!(rows[1]["archived"], false);

        let filtered = sidebar(
            &home,
            &query(&[("kind", "conversations"), ("q", "PIN")]),
            None,
            Some(&found),
            None,
        )
        .unwrap();
        assert_eq!(filtered["total"], 2);
        assert_eq!(filtered["matches"], 1);
        assert_eq!(filtered["rows"][0]["id"], "s2");

        let paged = sidebar(
            &home,
            &query(&[("kind", "conversations"), ("q", ""), ("offset", "1"), ("pages", "1")]),
            None,
            Some(&found),
            None,
        )
        .unwrap();
        assert_eq!(paged["rows"].as_array().unwrap().len(), 1);
        assert_eq!(paged["rows"][0]["id"], "s1");

        let path_query = query(&[("kind", "sessions"), ("path", a.as_str()), ("q", ""), ("offset", "0"),
                                 ("pages", "0")]);
        let listed = sidebar(&home, &path_query, None, Some(&found), None).unwrap();
        assert_eq!(listed["total"], 2);
        assert_eq!(listed["matches"], 2);
        assert_eq!(listed["rows"][0]["id"], "s5");
        assert_eq!(listed["rows"][0]["project"], "a");
        assert_eq!(listed["rows"][1]["id"], "s4");
        assert_eq!(listed["rows"].as_array().unwrap().len(), 2);

        let empty = sidebar(
            &home,
            &query(&[("kind", "sessions"), ("path", b.as_str())]),
            None,
            Some(&found),
            None,
        )
        .unwrap();
        assert_eq!(empty, json!({"rows": [], "total": 0, "matches": 0}));

        let defaults = sidebar(
            &home,
            &query(&[("kind", "sessions"), ("path", a.as_str()), ("q", "A"), ("offset", "x"), ("pages", "y")]),
            None,
            Some(&found),
            None,
        )
        .unwrap();
        assert_eq!(defaults["rows"].as_array().unwrap().len(), 2);
        assert_eq!(defaults["matches"], 2);

        let far = sidebar(
            &home,
            &query(&[("kind", "conversations"), ("offset", "999")]),
            None,
            Some(&found),
            None,
        )
        .unwrap();
        assert_eq!(far["rows"], json!([]));
        assert_eq!(far["total"], 2);
        assert_eq!(far["matches"], 2);

        let mut live = HashMap::new();
        live.insert("s1".to_string(), SessionLive { waiting: true, busy: true, question_count: 4 });
        let with_live = sidebar(
            &home,
            &query(&[("kind", "conversations")]),
            None,
            Some(&found),
            Some(&live),
        )
        .unwrap();
        let s1 = with_live["rows"].as_array().unwrap().iter().find(|row| row["id"] == "s1").unwrap();
        assert_eq!(s1["waiting"], true);
        assert_eq!(s1["busy"], true);
        assert_eq!(s1["question_count"], 4);

        let invalid = sidebar(&home, &query(&[("kind", "bad")]), None, Some(&found), None).unwrap_err();
        assert_eq!(invalid, "Choose a sidebar list.");
        let missing_path =
            sidebar(&home, &query(&[("kind", "sessions")]), None, Some(&found), None).unwrap_err();
        assert_eq!(missing_path, "Choose a sidebar list.");
    }
}
