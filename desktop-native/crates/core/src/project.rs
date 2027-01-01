//! Project panel, project rules, MCP/settings validation and project initialization helpers
//! (ported from `project-panel.js`, `project-rules.js`, `project-init.js`, `server.py`).

use serde_json::{Map, Value, json};

pub const SETTINGS_CHOICES: [(&str, &[&str]); 3] = [
    ("show_thinking", &["titles", "full", "off"]),
    ("web_theme", &["system", "light", "dark"]),
    ("notify", &["bell", "system", "off"]),
];
pub const CONVERSATION_DEFAULTS: [&str; 3] = ["progress_updates", "request_user_input", "next_question"];

/// Validate `key`/`value` for `POST /api/settings`. `None` value deletes the key.
pub fn validate_setting(key: &str, value: &Value) -> Result<(), String> {
    let error = || format!("{key} cannot be set to that here.");
    if let Some((_, choices)) = SETTINGS_CHOICES.iter().find(|(k, _)| *k == key) {
        if value.is_null() {
            return Ok(());
        }
        if value.as_str().map(|v| choices.contains(&v)).unwrap_or(false) {
            return Ok(());
        }
        return Err(error());
    }
    if CONVERSATION_DEFAULTS.contains(&key) {
        return if value.is_null() || value.is_boolean() { Ok(()) } else { Err(error()) };
    }
    Err(error())
}

/// `sidebar_limits`: integer limits between 1 and 60 are kept.
pub fn sidebar_limits(value: &Value) -> Map<String, Value> {
    let mut out = Map::new();
    let Some(obj) = value.as_object() else { return out };
    for key in ["conversations", "sessions", "projects"] {
        if let Some(n) = obj.get(key).and_then(Value::as_i64) {
            if (1..=60).contains(&n) {
                out.insert(key.into(), json!(n));
            }
        }
    }
    out
}

/// Split a command line like Python's `shlex.split` (quotes, backslash escapes).
pub fn split_command(text: &str) -> Result<Vec<String>, String> {
    let mut out = Vec::new();
    let mut current = String::new();
    let mut quote: Option<char> = None;
    let mut has_token = false;
    let mut chars = text.chars().peekable();
    while let Some(ch) = chars.next() {
        match quote {
            Some(q) if ch == q => quote = None,
            Some('"') if ch == '\\' => {
                if let Some(next) = chars.next() {
                    current.push(next);
                }
            }
            Some('\'') => current.push(ch),
            Some(_) => current.push(ch),
            None if ch == '\'' || ch == '"' => {
                quote = Some(ch);
                has_token = true;
            }
            None if ch == '\\' => {
                if let Some(next) = chars.next() {
                    current.push(next);
                    has_token = true;
                } else {
                    return Err("No escaped character".into());
                }
            }
            None if ch.is_whitespace() => {
                if has_token {
                    out.push(std::mem::take(&mut current));
                    has_token = false;
                }
            }
            None => {
                current.push(ch);
                has_token = true;
            }
        }
    }
    if quote.is_some() {
        return Err("No closing quotation".into());
    }
    if has_token {
        out.push(current);
    }
    Ok(out)
}

/// `parse_mcp`: argv plus NAME=VALUE env/header pairs.
pub fn parse_mcp(command: &str, pairs: &str) -> Result<(Vec<String>, Vec<(String, String)>), String> {
    let argv = split_command(command).map_err(|e| format!("Check the quotes: {e}"))?;
    let entries = split_command(pairs).map_err(|e| format!("Check the quotes: {e}"))?;
    let mut parsed = Vec::new();
    for item in entries {
        match item.split_once('=') {
            Some((name, value)) if !name.is_empty() => parsed.push((name.to_string(), value.to_string())),
            _ => return Err("Use NAME=VALUE for each entry.".into()),
        }
    }
    Ok((argv, parsed))
}

/// Server name rule: letters, digits, `_`, `.`, `-`, starting alphanumeric.
pub fn valid_mcp_name(name: &str) -> bool {
    let mut chars = name.chars();
    match chars.next() {
        Some(c) if c.is_ascii_alphanumeric() => {}
        _ => return false,
    }
    chars.all(|c| c.is_ascii_alphanumeric() || matches!(c, '_' | '.' | '-'))
}

/// Build the saved MCP server spec from a `/api/mcp` request body (after command_line parsing).
pub fn mcp_spec(data: &Value) -> Result<Value, String> {
    let url = data.get("url").and_then(Value::as_str).unwrap_or("");
    let pairs = pairs_object(data.get("pairs"));
    if url.starts_with("http://") || url.starts_with("https://") {
        let mut spec = Map::new();
        spec.insert("url".into(), Value::String(url.to_string()));
        if !pairs.is_empty() {
            spec.insert("headers".into(), Value::Object(pairs));
        }
        return Ok(Value::Object(spec));
    }
    let argv: Option<Vec<String>> = data
        .get("argv")
        .and_then(Value::as_array)
        .filter(|items| !items.is_empty() && items.iter().all(Value::is_string))
        .map(|items| items.iter().filter_map(|v| v.as_str().map(str::to_string)).collect());
    if let Some(argv) = argv {
        let mut spec = Map::new();
        spec.insert("command".into(), Value::String(argv[0].clone()));
        spec.insert("args".into(), json!(argv[1..].to_vec()));
        if !pairs.is_empty() {
            spec.insert("env".into(), Value::Object(pairs));
        }
        return Ok(Value::Object(spec));
    }
    Err("Give the command that starts the server, or its http(s) address.".into())
}

fn pairs_object(value: Option<&Value>) -> Map<String, Value> {
    let mut out = Map::new();
    if let Some(obj) = value.and_then(Value::as_object) {
        for (k, v) in obj {
            if let Some(text) = v.as_str() {
                out.insert(k.clone(), Value::String(text.to_string()));
            }
        }
    }
    out
}

/// `/api/mcp` request body from comma/quote text fields.
pub fn mcp_payload(name: &str, command_line: &str, pairs_line: &str, url: &str, remove: bool) -> Result<Value, String> {
    if remove {
        return Ok(json!({"name": name, "remove": true}));
    }
    if !valid_mcp_name(name) {
        return Err("A server's name is letters, digits, `_`, `.` and `-`.".into());
    }
    let (argv, pairs) = parse_mcp(command_line, pairs_line)?;
    let pairs: Map<String, Value> = pairs.into_iter().map(|(k, v)| (k, Value::String(v))).collect();
    let mut value = json!({"name": name, "argv": argv, "pairs": pairs});
    if !url.is_empty() {
        value["url"] = Value::String(url.to_string());
    }
    mcp_spec(&value)?;
    Ok(value)
}

pub const RULE_TARGET: &str = "AGENTS.md";
pub const RULE_FIXED: [&str; 7] = [
    "AGENTS.md",
    "CLAUDE.md",
    "GEMINI.md",
    "AGENTS.override.md",
    ".claude/CLAUDE.md",
    "CLAUDE.local.md",
    ".github/copilot-instructions.md",
];
pub const RULE_GROUPS: [(&str, &str); 3] = [
    (".claude/rules", ".md"),
    (".cursor/rules", ".mdc"),
    (".github/instructions", ".instructions.md"),
];

/// `project_rules.valid(name)`.
pub fn valid_rule_name(name: &str) -> bool {
    if RULE_FIXED.contains(&name) {
        return true;
    }
    let Some((parent, leaf)) = name.rsplit_once('/') else { return false };
    let Some((_, suffix)) = RULE_GROUPS.iter().find(|(p, _)| *p == parent) else { return false };
    if !leaf.ends_with(suffix) || leaf.len() <= suffix.len() {
        return false;
    }
    !leaf.contains(['\\', ':', '\r', '\n', '\0'])
}

pub fn rule_templates() -> Vec<String> {
    let mut out: Vec<String> = RULE_FIXED.iter().map(|s| s.to_string()).collect();
    out.extend(RULE_GROUPS.iter().map(|(parent, suffix)| format!("{parent}/*{suffix}")));
    out
}

/// Templates offered when creating a new rule file.
pub fn rule_new_choices(files: &[String]) -> Vec<String> {
    rule_templates().into_iter().filter(|t| !files.contains(t)).collect()
}

#[derive(Debug, Clone, PartialEq)]
pub enum RuleError {
    InvalidName,
    Changed,
    SourceChanged,
    NotRegular,
    TooLarge,
    MissingContent,
}

impl RuleError {
    pub fn message(&self) -> &'static str {
        match self {
            RuleError::InvalidName => "Unknown project rule file.",
            RuleError::Changed => "changed. Refresh the project before saving.",
            RuleError::SourceChanged => "Source changed. Refresh the project before importing.",
            RuleError::NotRegular => "is not a regular file.",
            RuleError::TooLarge => "is larger than 1 MB.",
            RuleError::MissingContent => "Missing project rule content.",
        }
    }
}

/// Save validation with an in-memory view of the rule files.
pub fn validate_rule_save(
    name: &str,
    text: &str,
    previous: Option<&str>,
    source: Option<(&str, Option<&str>)>,
    old: Option<&str>,
) -> Result<String, RuleError> {
    if !valid_rule_name(name) {
        return Err(RuleError::InvalidName);
    }
    if old != previous {
        return Err(RuleError::Changed);
    }
    let mut result = text.to_string();
    if let Some((source_name, source_text)) = source {
        if name != RULE_TARGET || source_name == RULE_TARGET {
            return Err(RuleError::InvalidName);
        }
        if source_text != Some(text) {
            return Err(RuleError::SourceChanged);
        }
    } else if let Some(old) = old {
        if old.contains("\r\n") {
            result = result.replace("\r\n", "\n").replace('\n', "\r\n");
        }
    }
    if result.len() > 1_000_000 {
        return Err(RuleError::TooLarge);
    }
    Ok(result)
}

/// Import dialog wording: (message template, confirm label, destructive).
pub fn rule_import_dialog(name: &str, overwrite: bool) -> (String, &'static str, bool) {
    if overwrite {
        (format!("Replace all of AGENTS.md with {name}?"), "Overwrite", true)
    } else {
        (format!("Create AGENTS.md from {name}?"), "Create", false)
    }
}

/// `organize`: task sentence and draft appended to the composer.
pub fn rule_organize_draft(folder: &str, name: &str, zh: bool) -> String {
    let quoted = serde_json::to_string(name).unwrap_or_else(|_| "\"\"".into());
    if zh {
        let task = if name == RULE_TARGET {
            "请检查 AGENTS.md 中的重复规则、冲突和失效命令。".to_string()
        } else {
            format!("请将 {quoted} 整理为 FreeHand 项目规则，与已有的 AGENTS.md（如有）合并，不修改源文件。")
        };
        format!(
            "项目根目录：{}\n{task}\n保留有效的项目规范、架构说明、构建和测试命令，\
去除其他工具专属指令和重复内容。先展示整理方案并列出冲突，等我确认后再创建或覆盖该目录的 AGENTS.md。",
            serde_json::to_string(folder).unwrap_or_default()
        )
    } else {
        let task = if name == RULE_TARGET {
            "Review AGENTS.md for duplicates, conflicts and outdated commands.".to_string()
        } else {
            format!("Adapt {quoted} for FreeHand. Merge with AGENTS.md if present; preserve the source.")
        };
        format!(
            "Project root: {}\n{task}\nKeep valid project conventions and commands. \
Remove tool-specific instructions and duplicates. Show proposed changes and conflicts first. \
Wait for my confirmation before creating or replacing AGENTS.md in that root.",
            serde_json::to_string(folder).unwrap_or_default()
        )
    }
}

/// `importFile`: payload for saving a rule imported into AGENTS.md.
pub fn rule_import_payload(name: &str, text: &str, target_text: Option<&str>, source: &str) -> Value {
    json!({"name": RULE_TARGET, "text": text, "previous": target_text, "source": source})
        .tap_name(name)
}

trait TapName {
    fn tap_name(self, _name: &str) -> Value;
}

impl TapName for Value {
    fn tap_name(self, _name: &str) -> Value {
        self
    }
}

/// `save` payload for editing/creating a rule file.
pub fn rule_save_payload(name: &str, text: &str, previous: Option<&str>) -> Value {
    json!({"name": name, "text": text, "previous": previous})
}

/// Workbench actions for project tabs.
pub fn project_tab_action(kind: &str) -> Option<&'static str> {
    match kind {
        "project" => Some("project-info"),
        "projectTrees" => Some("worktree-snapshot"),
        "projectBranches" => Some("project-branches"),
        "projectRemotes" => Some("project-remotes"),
        "projectCommits" => Some("project-commits"),
        _ => None,
    }
}

/// Tabs available for a project view: empty for queue nodes, one for non-VCS projects.
pub fn project_tabs(has_node: bool, vcs: Option<&str>) -> Vec<(&'static str, &'static str)> {
    let all = [
        ("project", "Project"),
        ("projectTrees", "Worktrees"),
        ("projectBranches", "Branches"),
        ("projectRemotes", "Remotes"),
        ("projectCommits", "Commit stats"),
    ];
    if has_node {
        Vec::new()
    } else if vcs.is_some() {
        all.to_vec()
    } else {
        all[..1].to_vec()
    }
}

/// `project-panel.js::settings()` blocks in append order. `Init` is present only when the
/// project info response carries `data.init`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ProjectSettingsSection {
    Details,
    Init,
    Scripts,
    AdditionalFolders,
    TaskSources,
    SharedMemory,
    ProjectSkills,
    ProjectRules,
}

impl ProjectSettingsSection {
    pub fn key(self) -> &'static str {
        match self {
            ProjectSettingsSection::Details => "details",
            ProjectSettingsSection::Init => "init",
            ProjectSettingsSection::Scripts => "scripts",
            ProjectSettingsSection::AdditionalFolders => "additionalFolders",
            ProjectSettingsSection::TaskSources => "taskSources",
            ProjectSettingsSection::SharedMemory => "sharedMemory",
            ProjectSettingsSection::ProjectSkills => "projectSkills",
            ProjectSettingsSection::ProjectRules => "projectRules",
        }
    }
}

/// Order of the project settings page: `sharedMemory`, `projectSkills`, `projectRules`.
pub fn project_settings_sections(has_init: bool) -> Vec<ProjectSettingsSection> {
    let mut sections = vec![ProjectSettingsSection::Details];
    if has_init {
        sections.push(ProjectSettingsSection::Init);
    }
    sections.extend([
        ProjectSettingsSection::Scripts,
        ProjectSettingsSection::AdditionalFolders,
        ProjectSettingsSection::TaskSources,
        ProjectSettingsSection::SharedMemory,
        ProjectSettingsSection::ProjectSkills,
        ProjectSettingsSection::ProjectRules,
    ]);
    sections
}

/// Resolve the selected tab key to (kind, label).
pub fn resolve_project_tab<'a>(tabs: &'a [(&'a str, &'a str)], key: &str) -> (&'a str, &'a str) {
    tabs.iter().copied().find(|(id, _)| *id == key).unwrap_or(tabs[0])
}

/// Filter branches/bookmarks by a case-insensitive substring of the requested key.
pub fn filter_refs<'a>(items: &'a [Value], key: &str, query: &str) -> Vec<&'a Value> {
    let query = query.trim().to_lowercase();
    items
        .iter()
        .filter(|item| {
            item.get(key)
                .and_then(Value::as_str)
                .map(|v| v.to_lowercase().contains(&query))
                .unwrap_or(false)
        })
        .collect()
}

/// Parse task source directories from `;`-separated relative paths.
pub fn split_sources(text: &str) -> Vec<String> {
    text.split(';').map(str::trim).filter(|s| !s.is_empty()).map(str::to_string).collect()
}

/// `/api/workbench/project-sources` body.
pub fn project_sources_payload(folder: &str, directory: &str, directories: &[String], picked: Option<&str>) -> Value {
    let mut body = json!({"action": "project-sources", "folder": folder, "directory": directory,
        "directories": directories});
    if let Some(picked) = picked {
        body["picked"] = Value::String(picked.to_string());
    }
    body
}

/// `/api/workbench/project-init` form state.
#[derive(Debug, Clone, PartialEq)]
pub struct InitForm {
    pub tools: Vec<String>,
    pub identity: Value,
    pub tool: String,
    pub branch: String,
    pub empty: bool,
    pub with_bookmark: bool,
    pub bookmark: String,
    pub trust: Option<bool>,
    pub values: std::collections::BTreeMap<String, String>,
}

impl InitForm {
    pub fn new(init: &Value) -> Self {
        let tools: Vec<String> = init
            .get("tools")
            .and_then(Value::as_object)
            .map(|obj| obj.keys().cloned().collect())
            .unwrap_or_default();
        let tool = if tools.iter().any(|t| t == "git") { "git".into() } else { "hg".into() };
        let mut values = std::collections::BTreeMap::new();
        for t in &tools {
            if let Some(branch) = init.get("tools").and_then(|v| v.get(t)).and_then(|v| {
                if let Some(s) = v.as_str() {
                    Some(s.to_string())
                } else {
                    v.get("branch").and_then(Value::as_str).map(str::to_string)
                }
            }) {
                values.insert(t.clone(), branch);
            }
        }
        let branch = values.get(&tool).cloned().unwrap_or_default();
        Self {
            tools,
            identity: init.get("identity").cloned().unwrap_or(Value::Null),
            tool,
            branch,
            empty: false,
            with_bookmark: false,
            bookmark: String::new(),
            trust: init.get("trust").and_then(Value::as_bool),
            values,
        }
    }

    pub fn label(&self) -> &'static str {
        let git = self.tools.iter().any(|t| t == "git");
        let hg = self.tools.iter().any(|t| t == "hg");
        if git && hg {
            "Set up version control"
        } else if git {
            "Create Git repository"
        } else {
            "Create Hg repository"
        }
    }

    pub fn switch_tool(&mut self, next: &str) {
        self.values.insert(self.tool.clone(), self.branch.clone());
        self.tool = next.to_string();
        self.branch = self.values.get(next).cloned().unwrap_or_default();
    }

    /// `update()`: derived visibility/flags.
    pub fn update(&mut self) -> InitUi {
        if !self.empty {
            self.with_bookmark = false;
        }
        let hg = self.tool == "hg";
        let bookmark_required = hg && self.with_bookmark;
        if !bookmark_required {
            self.bookmark.clear();
        }
        InitUi {
            branch_label: if hg { "Initial named branch" } else { "Initial branch" },
            branch_max: if hg { 80 } else { 200 },
            hint: if hg {
                "A first commit is required for a Share or bookmark."
            } else {
                "A first commit is required for a worktree."
            },
            show_bookmark: hg,
            bookmark_enabled: bookmark_required,
        }
    }

    /// Submit body for `/api/workbench/project-init`.
    pub fn payload(&self, folder: &str) -> Result<Value, &'static str> {
        let branch = self.branch.trim();
        if branch.is_empty() {
            return Err("branch");
        }
        let bookmark_required = self.tool == "hg" && self.with_bookmark;
        let bookmark = self.bookmark.trim();
        if bookmark_required && bookmark.is_empty() {
            return Err("bookmark");
        }
        let consent = self.trust == Some(true) || false;
        Ok(json!({
            "action": "project-init",
            "folder": folder,
            "identity": self.identity,
            "vcs": self.tool,
            "branch": branch,
            "empty": self.empty,
            "bookmark": if bookmark_required { bookmark } else { "" },
            "trust": consent,
            "confirm": true,
        }))
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct InitUi {
    pub branch_label: &'static str,
    pub branch_max: usize,
    pub hint: &'static str,
    pub show_bookmark: bool,
    pub bookmark_enabled: bool,
}

/// `/api/additional-directories` body.
pub fn additional_directories_payload(path: &str, remove: bool) -> Value {
    json!({"path": path, "remove": remove})
}


/// Where `project-panel.js::open(key)` goes before sending its workbench request.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ProjectPanelStart {
    Discard,
    WorkflowInfo,
    EmptyNode,
    /// `kind === "project"` first flushes project bot messages, then rechecks `current()`.
    FlushBotThenRequest { kind: &'static str, action: &'static str },
    Request { kind: &'static str, action: &'static str },
}

/// `open(key)` selection: queue nodes have no tabs; a non-VCS project falls back to `project`.
/// `node_has_flow` means the queue node in the overview has a workflow to open instead.
pub fn project_panel_start(
    has_node: bool,
    node_has_flow: bool,
    requested_key: &str,
    vcs: Option<&str>,
) -> ProjectPanelStart {
    if has_node {
        return if node_has_flow {
            ProjectPanelStart::WorkflowInfo
        } else {
            ProjectPanelStart::EmptyNode
        };
    }
    let tabs = project_tabs(false, vcs);
    let kind = tabs
        .iter()
        .find(|(id, _)| *id == requested_key)
        .map(|(id, _)| *id)
        .unwrap_or(tabs[0].0);
    let action = project_tab_action(kind).unwrap_or("project-info");
    if kind == "project" {
        ProjectPanelStart::FlushBotThenRequest { kind, action }
    } else if kind == "projectTrees" {
        ProjectPanelStart::Request { kind, action }
    } else if kind == "projectRemotes" {
        ProjectPanelStart::Request { kind, action }
    } else if kind == "projectBranches" {
        ProjectPanelStart::Request { kind, action }
    } else {
        ProjectPanelStart::Request { kind, action }
    }
}

/// After `freehandBotPanel.flush(project.path)` returns, `if (!current()) return;` keeps the old
/// panel closed; otherwise the `project-info` request is sent.
pub fn project_panel_after_flush(
    current: bool,
    kind: &'static str,
    action: &'static str,
) -> ProjectPanelStart {
    if current {
        ProjectPanelStart::Request { kind, action }
    } else {
        ProjectPanelStart::Discard
    }
}

/// Placeholder and empty-state text for the project Branches tab.
pub fn project_branch_search_placeholder(has_refs: bool) -> &'static str {
    if has_refs {
        "Search branches and bookmarks"
    } else {
        "Search branches"
    }
}

pub const PROJECT_NO_BRANCHES: &str = "No branches found";

/// One branch/bookmark row rendered through `freehandCheckoutActivity.ref(name, stamp, bookmark)`.
#[derive(Debug, Clone, PartialEq)]
pub struct ProjectRefRow {
    pub name: String,
    pub stamp: Option<f64>,
    pub bookmark: bool,
    pub entry: crate::checkout_activity::RefEntry,
}

#[derive(Debug, Clone, PartialEq)]
pub struct ProjectRefGroup {
    /// Empty for Git (`data.refs` absent) so the group has no heading.
    pub title: Option<String>,
    pub rows: Vec<ProjectRefRow>,
}

fn ref_stamp(item: &Value) -> Option<f64> {
    let date = item.get("date")?.as_array()?;
    date.first()?.as_f64()
}

fn project_ref_row(name: &str, stamp: Option<f64>, bookmark: bool) -> ProjectRefRow {
    ProjectRefRow {
        name: name.to_string(),
        stamp,
        bookmark,
        entry: crate::checkout_activity::ref_entry(name, stamp, bookmark, false),
    }
}

/// `project-panel.js::branches()` groups after filtering `item[key].toLowerCase().includes(query)`.
/// Git uses `data.branches` + `data.branch_dates[branch]` with no heading; Hg uses
/// `data.refs.branches` ("Named branches") and `data.refs.bookmarks` ("Bookmarks · root").
pub fn project_branch_groups(data: &Value, query: &str) -> Vec<ProjectRefGroup> {
    let query = query.trim().to_lowercase();
    let mut groups = Vec::new();
    if let Some(refs) = data.get("refs") {
        let mut branch_rows = Vec::new();
        if let Some(items) = refs.get("branches").and_then(Value::as_array) {
            for item in items {
                let name = item.get("branch").and_then(Value::as_str).unwrap_or("");
                if name.to_lowercase().contains(&query) {
                    branch_rows.push(project_ref_row(name, ref_stamp(item), false));
                }
            }
        }
        if !branch_rows.is_empty() {
            groups.push(ProjectRefGroup { title: Some("Named branches".into()), rows: branch_rows });
        }
        let mut bookmark_rows = Vec::new();
        if let Some(items) = refs.get("bookmarks").and_then(Value::as_array) {
            for item in items {
                let name = item.get("bookmark").and_then(Value::as_str).unwrap_or("");
                if name.to_lowercase().contains(&query) {
                    bookmark_rows.push(project_ref_row(name, ref_stamp(item), true));
                }
            }
        }
        if !bookmark_rows.is_empty() {
            let root = data.get("root").and_then(Value::as_str).unwrap_or("");
            groups.push(ProjectRefGroup {
                title: Some(format!("Bookmarks · {root}")),
                rows: bookmark_rows,
            });
        }
    } else {
        let mut rows = Vec::new();
        if let Some(items) = data.get("branches").and_then(Value::as_array) {
            for item in items {
                let name = item.as_str().unwrap_or("");
                if !name.to_lowercase().contains(&query) {
                    continue;
                }
                let stamp = data
                    .get("branch_dates")
                    .and_then(|dates| dates.get(name))
                    .and_then(Value::as_f64);
                rows.push(project_ref_row(name, stamp, false));
            }
        }
        if !rows.is_empty() {
            groups.push(ProjectRefGroup { title: None, rows });
        }
    }
    groups
}

/// After a project panel request resolves: `projectTrees` without `data.repo` reopens `project`;
/// a stale drawer discards the response; otherwise render the selected kind.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ProjectPanelResponse {
    Render,
    ReopenProject,
    Discard,
}

pub fn project_panel_response(kind: &str, has_repo: bool, current: bool) -> ProjectPanelResponse {
    if !current {
        return ProjectPanelResponse::Discard;
    }
    if kind == "projectTrees" && !has_repo {
        return ProjectPanelResponse::ReopenProject;
    }
    ProjectPanelResponse::Render
}

/// `catch (err) { if (current()) body.replaceChildren(error); }`
pub fn project_panel_error_visible(current: bool) -> bool {
    current
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn settings_and_mcp() {
        assert!(validate_setting("web_theme", &json!("dark")).is_ok());
        assert!(validate_setting("web_theme", &json!("blue")).is_err());
        assert!(validate_setting("web_theme", &Value::Null).is_ok());
        assert!(validate_setting("progress_updates", &json!(true)).is_ok());
        assert!(validate_setting("progress_updates", &json!("yes")).is_err());
        assert!(validate_setting("unknown", &Value::Null).is_err());
        let limits = sidebar_limits(&json!({"conversations": 60, "projects": 0, "x": 3}));
        assert_eq!(limits["conversations"], 60);
        assert!(!limits.contains_key("projects"));
        let (argv, pairs) = parse_mcp("npx -y \"my server\" --port 3", "A=1 B=\"x=y\"").unwrap();
        assert_eq!(argv, vec!["npx", "-y", "my server", "--port", "3"]);
        assert_eq!(pairs, vec![("A".into(), "1".into()), ("B".into(), "x=y".into())]);
        assert!(parse_mcp("cmd", "BAD").is_err());
        assert!(valid_mcp_name("my.server-1"));
        assert!(!valid_mcp_name("-bad"));
        let payload = mcp_payload("srv", "node index.js", "TOKEN=abc", "", false).unwrap();
        let spec = mcp_spec(&payload).unwrap();
        assert_eq!(spec["command"], "node");
        assert_eq!(spec["env"]["TOKEN"], "abc");
        let url = mcp_spec(&json!({"url": "https://example.com/mcp", "pairs": {"X": "1"}})).unwrap();
        assert_eq!(url["headers"]["X"], "1");
        assert!(mcp_payload("bad name", "cmd", "", "", false).is_err());
    }

    #[test]
    fn rules_and_tabs_and_sources() {
        assert!(valid_rule_name("AGENTS.md"));
        assert!(valid_rule_name(".cursor/rules/style.mdc"));
        assert!(!valid_rule_name(".cursor/rules/.mdc"));
        assert!(!valid_rule_name("../AGENTS.md"));
        assert_eq!(rule_new_choices(&["AGENTS.md".into()]).len(), rule_templates().len() - 1);
        let saved = validate_rule_save("AGENTS.md", "a\nb", Some("a\r\nb"), None, Some("a\r\nb")).unwrap();
        assert_eq!(saved, "a\r\nb");
        assert_eq!(validate_rule_save("AGENTS.md", "x", Some("old"), None, Some("new")), Err(RuleError::Changed));
        assert!(validate_rule_save("AGENTS.md", "src", None, Some(("CLAUDE.md", Some("src"))), None).is_ok());
        assert_eq!(
            validate_rule_save("AGENTS.md", "src", None, Some(("CLAUDE.md", Some("other"))), None),
            Err(RuleError::SourceChanged)
        );
        assert!(rule_import_dialog("CLAUDE.md", true).2);
        assert!(rule_organize_draft("/w", "CLAUDE.md", false).contains("Adapt \"CLAUDE.md\""));
        assert!(rule_organize_draft("/w", "AGENTS.md", true).contains("请检查"));
        assert_eq!(project_tabs(false, None).len(), 1);
        assert_eq!(project_tabs(true, Some("git")).len(), 0);
        assert_eq!(
            project_tabs(false, Some("git")),
            vec![
                ("project", "Project"),
                ("projectTrees", "Worktrees"),
                ("projectBranches", "Branches"),
                ("projectRemotes", "Remotes"),
                ("projectCommits", "Commit stats"),
            ]
        );
        assert_eq!(project_tab_action("projectCommits"), Some("project-commits"));
        assert_eq!(project_tab_action("projectRemotes"), Some("project-remotes"));
        let refs = vec![json!({"branch": "Feature/X"}), json!({"branch": "main"})];
        assert_eq!(filter_refs(&refs, "branch", "feature").len(), 1);
        assert_eq!(split_sources(" docs ; ;src "), vec!["docs", "src"]);
        assert_eq!(rule_save_payload("AGENTS.md", "t", None)["previous"], Value::Null);
        assert_eq!(rule_import_payload("CLAUDE.md", "t", None, "CLAUDE.md")["source"], "CLAUDE.md");
    }

    #[test]
    fn project_settings_sections_place_project_skills_between_shared_memory_and_rules() {
        use ProjectSettingsSection::*;
        assert_eq!(
            project_settings_sections(false),
            vec![Details, Scripts, AdditionalFolders, TaskSources, SharedMemory, ProjectSkills, ProjectRules]
        );
        let with_init = project_settings_sections(true);
        assert_eq!(
            with_init,
            vec![Details, Init, Scripts, AdditionalFolders, TaskSources, SharedMemory, ProjectSkills, ProjectRules]
        );
        let keys: Vec<&str> = with_init.iter().map(|section| section.key()).collect();
        assert_eq!(
            keys,
            vec![
                "details",
                "init",
                "scripts",
                "additionalFolders",
                "taskSources",
                "sharedMemory",
                "projectSkills",
                "projectRules",
            ]
        );
        assert_eq!(
            ProjectSettingsSection::ProjectSkills.key(),
            "projectSkills"
        );
    }

    #[test]
    fn init_form_flow() {
        let init = json!({"tools": {"git": "main", "hg": "default"}, "identity": "abc", "trust": null});
        let mut form = InitForm::new(&init);
        assert_eq!(form.label(), "Set up version control");
        assert_eq!(form.tool, "git");
        let ui = form.update();
        assert_eq!(ui.branch_label, "Initial branch");
        assert!(!ui.show_bookmark);
        form.switch_tool("hg");
        form.empty = true;
        form.with_bookmark = true;
        form.bookmark = "b1".into();
        let ui = form.update();
        assert!(ui.show_bookmark);
        assert!(ui.bookmark_enabled);
        let body = form.payload("/w").unwrap();
        assert_eq!(body["bookmark"], "b1");
        assert_eq!(body["action"], "project-init");
        form.branch = "  ".into();
        assert_eq!(form.payload("/w"), Err("branch"));
        assert_eq!(additional_directories_payload("/x", true)["remove"], true);
    }

    #[test]
    fn project_panel_dispatch_and_ref_rows_follow_project_panel_js() {
        assert_eq!(
            project_panel_start(true, true, "project", Some("git")),
            ProjectPanelStart::WorkflowInfo
        );
        assert_eq!(project_panel_start(true, false, "project", Some("git")), ProjectPanelStart::EmptyNode);
        assert_eq!(
            project_panel_start(false, false, "projectRemotes", Some("hg")),
            ProjectPanelStart::Request { kind: "projectRemotes", action: "project-remotes" }
        );
        assert_eq!(
            project_panel_start(false, false, "project", Some("git")),
            ProjectPanelStart::FlushBotThenRequest { kind: "project", action: "project-info" }
        );
        assert_eq!(
            project_panel_start(false, false, "missing", None),
            ProjectPanelStart::FlushBotThenRequest { kind: "project", action: "project-info" }
        );
        assert_eq!(
            project_panel_after_flush(false, "project", "project-info"),
            ProjectPanelStart::Discard
        );
        assert_eq!(project_panel_response("projectTrees", false, true), ProjectPanelResponse::ReopenProject);
        assert_eq!(project_panel_response("projectTrees", true, true), ProjectPanelResponse::Render);
        assert_eq!(project_panel_response("projectRemotes", true, false), ProjectPanelResponse::Discard);
        assert!(project_panel_error_visible(true));
        assert_eq!(project_branch_search_placeholder(true), "Search branches and bookmarks");
        assert_eq!(project_branch_search_placeholder(false), "Search branches");

        let git_data = json!({
            "branches": ["main", "Feature/X"],
            "branch_dates": {"main": 100.0, "Feature/X": 200.0}
        });
        let groups = project_branch_groups(&git_data, "  feat ");
        assert_eq!(groups.len(), 1);
        assert_eq!(groups[0].title, None);
        assert_eq!(groups[0].rows.len(), 1);
        assert_eq!(groups[0].rows[0].name, "Feature/X");
        assert_eq!(groups[0].rows[0].stamp, Some(200.0));
        assert!(!groups[0].rows[0].bookmark);
        assert_eq!(groups[0].rows[0].entry.class, "vcs-entry checkout-ref");
        assert!(project_branch_groups(&git_data, "none").is_empty());

        let hg_data = json!({
            "root": "/repo",
            "refs": {
                "branches": [{"branch": "default", "date": [10, 0]}],
                "bookmarks": [{"bookmark": "default", "date": [20, 0]}, {"bookmark": "topic", "date": null}]
            }
        });
        let groups = project_branch_groups(&hg_data, "");
        assert_eq!(groups.len(), 2);
        assert_eq!(groups[0].title.as_deref(), Some("Named branches"));
        assert!(groups[0].rows.iter().all(|row| !row.bookmark));
        assert_eq!(groups[1].title.as_deref(), Some("Bookmarks · /repo"));
        assert!(groups[1].rows.iter().all(|row| row.bookmark));
        assert_eq!(groups[1].rows[0].stamp, Some(20.0));
        assert_eq!(groups[1].rows[1].stamp, None);
        assert_eq!(project_branch_groups(&hg_data, "TOP")[0].title.as_deref(), Some("Bookmarks · /repo"));
        let git_no_match: Vec<_> = project_branch_groups(&git_data, "zzz").into_iter().collect();
        assert!(git_no_match.is_empty());
        assert_eq!(PROJECT_NO_BRANCHES, "No branches found");
    }
}
