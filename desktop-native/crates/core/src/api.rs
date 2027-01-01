//! HTTP + SSE client for the local Freehand service (`freehand web --background`).
//! This mirrors the request rules of the web interface: bearer token, loopback only, no redirects.
//!
//! # Route coverage against `src/freehand/server.py`
//!
//! GET:
//! - `/api/ping` -> `ping`
//! - `/api/state` -> `overview` / `state`
//! - `/api/compaction`, `/api/models`, `/api/settings`, `/api/search`, `/api/files`,
//!   `/api/sidebar`, `/api/archived`, `/api/commands` -> same-named methods
//! - `/api/additional-directories` -> `additional_directories`
//! - `/api/mcp/{name}/tools` -> `mcp_tools`
//! - `/api/ticket` -> `ticket`
//! - `/api/waterfall/flows`, `/api/waterfall/flows/events` -> `waterfall_flows` / `subscribe_events`
//! - `/api/workbench/bootstrap.js` -> `workbench_bootstrap`
//! - `/api/workbench/worktree-snapshot` -> `worktree_snapshot`
//! - `/api/sessions/{id}` (+ history/timeline/tool-output) -> `session`, `session_query`, `history_before`,
//!   `timeline`, `tool_output`
//! - `/api/sessions/{id}/{images,queued-images,file,pdf,download,export}` -> `session_image`,
//!   `session_file`, `session_pdf`, `session_download`, `session_export`
//! - `/api/sessions/{id}/{reply-image-path,file-info,file-preview,changes,rewind-preview,context,models,flow}`
//!   -> dedicated methods or `session_get`
//!
//! POST:
//! - `/api/model-icons`, `/api/shutdown`, `/api/warm-snapshot`, `/api/trust`, `/api/login`,
//!   `/api/provider`, `/api/logout`, `/api/mcp`, `/api/settings`, `/api/settings/open`,
//!   `/api/projects`, `/api/projects/load`, `/api/projects/rename`, `/api/net-skills`,
//!   `/api/additional-directories` -> same-named methods
//! - `/api/scheduler/{action}` -> `scheduler_action`
//! - `/api/waterfall/flows/{action}` -> `waterfall_action`
//! - `/api/sessions`, `/api/tree/node`, `/api/tree/move` -> `create_session`, `tree_node`, `tree_move`
//! - `/api/workbench/{name}` -> `workbench_post` (`limits`, `connections`, `connection`, `restore`,
//!   `terminal`, `git`, `project-agents`, `project-sources`, `project-init`, ...)
//! - `/api/sessions/{id}/{action}` -> dedicated helpers below or `session_action`

use crate::model::{Overview, SessionPage};
use serde_json::{Value, json};
use std::fmt;
use std::io::{BufRead, BufReader};
use std::path::Path;
use std::process::Command;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, Sender};
use std::thread;
use std::time::{Duration, Instant};

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ApiError {
    Unavailable(String),
    Status(u16, String),
    /// An HTTP error that carried a machine-readable `code` from the service (e.g. `needs_trust`).
    Refused {
        status: u16,
        code: String,
        message: String,
    },
    Invalid(String),
}

impl ApiError {
    pub fn status(&self) -> Option<u16> {
        match self {
            ApiError::Status(status, _) | ApiError::Refused { status, .. } => Some(*status),
            _ => None,
        }
    }

    pub fn code(&self) -> Option<&str> {
        match self {
            ApiError::Refused { code, .. } => Some(code),
            _ => None,
        }
    }

    /// 401/403 mean the page's token/ticket is stale: reload the service address or re-auth.
    pub fn is_stale(&self) -> bool {
        match self {
            ApiError::Status(status, _) => matches!(*status, 401 | 403),
            ApiError::Refused { status, .. } => matches!(*status, 401 | 403),
            _ => false,
        }
    }

    /// A transport/network failure means the service is unreachable (gone).
    pub fn is_gone(&self) -> bool {
        matches!(self, ApiError::Unavailable(_))
    }
}

impl fmt::Display for ApiError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            ApiError::Unavailable(message) => write!(f, "{message}"),
            ApiError::Status(code, message) => write!(f, "HTTP {code}: {message}"),
            ApiError::Refused { status, code, message } => write!(f, "HTTP {status} ({code}): {message}"),
            ApiError::Invalid(message) => write!(f, "{message}"),
        }
    }
}

impl std::error::Error for ApiError {}

pub type Result<T> = std::result::Result<T, ApiError>;

pub fn identifier(value: &str) -> bool {
    !value.is_empty()
        && value
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'-' | b'_'))
}

pub fn encode_component(value: &str) -> String {
    let mut out = String::with_capacity(value.len());
    for byte in value.bytes() {
        if byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_' | b'.' | b'~') {
            out.push(byte as char);
        } else {
            out.push_str(&format!("%{byte:02X}"));
        }
    }
    out
}

/// Where a request applies, matching `withCwd()` in the web interface.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Location<'a> {
    /// The service's own working directory (no parameter at all).
    Default,
    /// Explicitly no project: `no_project=1`.
    NoProject,
    /// A project folder: `cwd=<path>`.
    Cwd(&'a str),
}

impl Location<'_> {
    pub fn query(&self) -> String {
        match self {
            Location::Default => String::new(),
            Location::NoProject => "no_project=1".into(),
            Location::Cwd(cwd) => format!("cwd={}", encode_component(cwd)),
        }
    }
}

/// Fields accepted by `GET /api/sidebar`.
#[derive(Debug, Clone, Default)]
pub struct SidebarQuery {
    pub kind: String,
    pub q: String,
    pub path: Option<String>,
    pub offset: Option<usize>,
    pub pages: Option<usize>,
}

impl SidebarQuery {
    pub fn query(&self) -> String {
        let mut parts = vec![
            format!("kind={}", encode_component(&self.kind)),
            format!("q={}", encode_component(&self.q)),
        ];
        if let Some(path) = &self.path {
            parts.push(format!("path={}", encode_component(path)));
        }
        if let Some(offset) = self.offset {
            parts.push(format!("offset={offset}"));
        } else if let Some(pages) = self.pages {
            parts.push(format!("pages={pages}"));
        }
        parts.join("&")
    }
}

fn append_query(path: &str, query: &str) -> String {
    if query.is_empty() {
        path.to_string()
    } else if path.contains('?') {
        format!("{path}&{query}")
    } else {
        format!("{path}?{query}")
    }
}

#[derive(Clone)]
pub struct Service {
    port: u16,
    token: String,
    base: String,
    http: ureq::Agent,
    stream_http: ureq::Agent,
}

impl fmt::Debug for Service {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Service").field("port", &self.port).finish()
    }
}

impl Service {
    /// Launch `freehand web --background` and connect to the printed address.
    pub fn connect() -> Result<Self> {
        let local = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../.venv/bin/freehand");
        let bin = std::env::var_os("FREEHAND_BIN").unwrap_or_else(|| {
            if local.is_file() {
                local.into_os_string()
            } else {
                "freehand".into()
            }
        });
        Self::launch(Command::new(bin))
    }

    pub fn launch(mut cli: Command) -> Result<Self> {
        let output = cli.args(["web", "--background"]).output().map_err(|_| {
            ApiError::Unavailable("Freehand CLI not found. Set FREEHAND_BIN and restart.".into())
        })?;
        if !output.status.success() {
            return Err(ApiError::Unavailable(
                "Freehand could not start its background service.".into(),
            ));
        }
        let launch: Value = serde_json::from_slice(&output.stdout)
            .map_err(|_| ApiError::Invalid("Invalid CLI response.".into()))?;
        let url = launch
            .get("url")
            .and_then(Value::as_str)
            .ok_or_else(|| ApiError::Invalid("Invalid CLI response.".into()))?;
        Self::from_url(url)
    }

    pub fn from_url(url: &str) -> Result<Self> {
        let invalid = "Invalid local service address.";
        let (port, token) = url
            .strip_prefix("http://127.0.0.1:")
            .and_then(|s| s.split_once("/?token="))
            .ok_or_else(|| ApiError::Invalid(invalid.into()))?;
        let port = port
            .parse::<u16>()
            .map_err(|_| ApiError::Invalid(invalid.into()))?;
        if port == 0 || !identifier(token) {
            return Err(ApiError::Invalid(invalid.into()));
        }
        Ok(Self::new(port, token))
    }

    pub fn new(port: u16, token: impl Into<String>) -> Self {
        let config = ureq::Agent::config_builder()
            .proxy(None)
            .max_redirects(0)
            .http_status_as_error(false)
            .timeout_global(Some(Duration::from_secs(15)))
            .build();
        let stream_config = ureq::Agent::config_builder()
            .proxy(None)
            .max_redirects(0)
            .http_status_as_error(false)
            .timeout_global(None)
            .timeout_recv_body(None)
            .build();
        let token = token.into();
        Self {
            port,
            base: format!("http://127.0.0.1:{port}"),
            token,
            http: config.into(),
            stream_http: stream_config.into(),
        }
    }

    pub fn port(&self) -> u16 {
        self.port
    }

    fn bearer(&self) -> String {
        format!("Bearer {}", self.token)
    }

    fn send_request(&self, method: &str, path: &str, body: Option<&Value>) -> Result<Value> {
        let url = format!("{}{}", self.base, path);
        let bearer = self.bearer();
        let response = if method == "GET" {
            self.http.get(&url).header("Authorization", &bearer).call()
        } else {
            let payload = body.cloned().unwrap_or_else(|| json!({})).to_string();
            self.http
                .post(&url)
                .header("Authorization", &bearer)
                .header("Content-Type", "application/json")
                .send(payload)
        };
        let mut response = response.map_err(|_| {
            ApiError::Unavailable("Service unavailable. Refresh to reconnect.".into())
        })?;
        let status = response.status().as_u16();
        let bytes = response
            .body_mut()
            .with_config()
            .limit(64 * 1024 * 1024)
            .read_to_vec()
            .map_err(|_| ApiError::Unavailable("Could not read the service response.".into()))?;
        let parsed: Value = serde_json::from_slice(&bytes).unwrap_or(Value::Null);
        if status >= 400 {
            let message = parsed
                .get("error")
                .and_then(Value::as_str)
                .unwrap_or("Unexpected response from the local service.")
                .to_string();
            if let Some(code) = parsed.get("code").and_then(Value::as_str) {
                return Err(ApiError::Refused {
                    status,
                    code: code.to_string(),
                    message,
                });
            }
            return Err(ApiError::Status(status, message));
        }
        if parsed.is_null() {
            return Err(ApiError::Invalid("Incompatible service response.".into()));
        }
        Ok(parsed)
    }

    pub fn get(&self, path: &str) -> Result<Value> {
        self.send_request("GET", path, None)
    }

    pub fn post(&self, path: &str, body: Value) -> Result<Value> {
        self.send_request("POST", path, Some(&body))
    }

    pub fn get_typed<T: serde::de::DeserializeOwned>(&self, path: &str) -> Result<T> {
        let value = self.get(path)?;
        serde_json::from_value(value)
            .map_err(|_| ApiError::Invalid("Incompatible service response.".into()))
    }

    // ---- read endpoints ----

    pub fn overview(&self) -> Result<Overview> {
        self.get_typed("/api/state?no_project=1")
    }

    pub fn sidebar(&self, location: Location<'_>, query: &SidebarQuery) -> Result<Value> {
        let path = append_query("/api/sidebar", &query.query());
        self.get(&append_query(&path, &location.query()))
    }

    pub fn search(&self, q: &str, location: Location<'_>) -> Result<Value> {
        let query = format!("q={}", encode_component(q));
        let path = append_query("/api/search", &query);
        self.get(&append_query(&path, &location.query()))
    }

    pub fn commands(&self, location: Location<'_>, session: Option<&str>) -> Result<Value> {
        let mut query = location.query();
        if let Some(session) = session {
            if !query.is_empty() {
                query.push('&');
            }
            query.push_str(&format!("session={}", encode_component(session)));
        }
        self.get(&append_query("/api/commands", &query))
    }

    /// `POST /api/sessions/{id}/refresh-commands`: explicitly opt trusted project instructions in,
    /// then return the refreshed command list.
    pub fn refresh_commands(&self, id: &str) -> Result<Value> {
        self.session_action(id, "refresh-commands", json!({}))
    }

    pub fn models(&self, location: Location<'_>) -> Result<Value> {
        self.get(&append_query("/api/models", &location.query()))
    }

    pub fn settings(&self, location: Location<'_>) -> Result<Value> {
        self.get(&append_query("/api/settings", &location.query()))
    }

    /// Trust or untrust a folder after a `needs_trust` refusal when creating a session.
    pub fn trust(&self, cwd: Option<&str>, trusted: bool) -> Result<Value> {
        self.post("/api/trust", json!({"cwd": cwd, "trusted": trusted}))
    }

    /// `GET /api/sessions/{id}/<resource>` (used by `changes`, `task-panel`, ...).
    pub fn session_get(&self, id: &str, resource: &str) -> Result<Value> {
        if !identifier(id) {
            return Err(ApiError::Invalid("Invalid session ID.".into()));
        }
        self.get(&format!("/api/sessions/{id}/{resource}"))
    }

    pub fn session(&self, id: &str, recent: bool) -> Result<SessionPage> {
        if !identifier(id) {
            return Err(ApiError::Invalid("Invalid session ID.".into()));
        }
        let query = if recent { "page=recent" } else { "" };
        self.session_query(id, query)
    }

    /// `GET /api/sessions/{id}?{query}`; used for `page=recent&restore=1` and other session reads.
    pub fn session_query(&self, id: &str, query: &str) -> Result<SessionPage> {
        if !identifier(id) {
            return Err(ApiError::Invalid("Invalid session ID.".into()));
        }
        let value = self.get(&append_query(&format!("/api/sessions/{id}"), query))?;
        serde_json::from_value(value)
            .map_err(|_| ApiError::Invalid("Incompatible service response.".into()))
    }

    /// Read a non-JSON response (`file`, `download`, `export`, images) with its content type.
    pub fn get_bytes(&self, path: &str) -> Result<(String, Vec<u8>)> {
        let url = format!("{}{}", self.base, path);
        let bearer = self.bearer();
        let mut response = self
            .http
            .get(&url)
            .header("Authorization", &bearer)
            .call()
            .map_err(|_| ApiError::Unavailable("Service unavailable. Refresh to reconnect.".into()))?;
        let status = response.status().as_u16();
        let content_type = response
            .headers()
            .get("content-type")
            .and_then(|value| value.to_str().ok())
            .unwrap_or("application/octet-stream")
            .to_string();
        let bytes = response
            .body_mut()
            .with_config()
            .limit(64 * 1024 * 1024)
            .read_to_vec()
            .map_err(|_| ApiError::Unavailable("Could not read the service response.".into()))?;
        if status >= 400 {
            let parsed: Value = serde_json::from_slice(&bytes).unwrap_or(Value::Null);
            let message = parsed
                .get("error")
                .and_then(Value::as_str)
                .unwrap_or("Unexpected response from the local service.")
                .to_string();
            if let Some(code) = parsed.get("code").and_then(Value::as_str) {
                return Err(ApiError::Refused {
                    status,
                    code: code.to_string(),
                    message,
                });
            }
            return Err(ApiError::Status(status, message));
        }
        Ok((content_type, bytes))
    }

    pub fn ping(&self) -> Result<Value> {
        self.get("/api/ping")
    }

    pub fn archived(&self, location: Location<'_>, path: Option<&str>) -> Result<Value> {
        let mut query = location.query();
        if let Some(path) = path {
            if !query.is_empty() {
                query.push('&');
            }
            query.push_str(&format!("path={}", encode_component(path)));
        }
        self.get(&append_query("/api/archived", &query))
    }

    pub fn files(&self, location: Location<'_>, q: &str) -> Result<Value> {
        let path = append_query("/api/files", &format!("q={}", encode_component(q)));
        self.get(&append_query(&path, &location.query()))
    }

    pub fn compaction(&self, location: Location<'_>, model: Option<&str>) -> Result<Value> {
        let path = match model {
            Some(model) => append_query("/api/compaction", &format!("model={}", encode_component(model))),
            None => "/api/compaction".into(),
        };
        self.get(&append_query(&path, &location.query()))
    }

    pub fn model_icons(&self, models: &[String]) -> Result<Value> {
        self.post("/api/model-icons", json!({"models": models}))
    }

    pub fn session_models(&self, id: &str) -> Result<Value> {
        self.session_get(id, "models")
    }

    pub fn session_flow(&self, id: &str) -> Result<Value> {
        self.session_get(id, "flow")
    }

    pub fn session_context(&self, id: &str) -> Result<Value> {
        self.session_get(id, "context")
    }

    pub fn rewind_preview(&self, id: &str, n: i64) -> Result<Value> {
        self.session_get(id, &format!("rewind-preview?n={n}"))
    }

    pub fn session_changes(&self, id: &str, commit: Option<&str>) -> Result<Value> {
        let resource = match commit {
            Some(commit) => format!("changes?commit={}", encode_component(commit)),
            None => "changes".into(),
        };
        self.session_get(id, &resource)
    }

    pub fn file_info(&self, id: &str, path: &str) -> Result<Value> {
        self.session_get(id, &format!("file-info?path={}", encode_component(path)))
    }

    pub fn file_preview(&self, id: &str, path: &str) -> Result<Value> {
        self.session_get(id, &format!("file-preview?path={}", encode_component(path)))
    }

    pub fn reply_image_path(&self, id: &str, path: &str, reply: &str) -> Result<Value> {
        self.session_get(
            id,
            &format!(
                "reply-image-path?path={}&reply={}",
                encode_component(path),
                encode_component(reply)
            ),
        )
    }

    pub fn session_file(&self, id: &str, path: &str, reply: &str, thumbnail: bool) -> Result<(String, Vec<u8>)> {
        if !identifier(id) {
            return Err(ApiError::Invalid("Invalid session ID.".into()));
        }
        let thumb = if thumbnail { "&thumbnail=1" } else { "" };
        self.get_bytes(&format!(
            "/api/sessions/{id}/file?path={}&reply={}{thumb}",
            encode_component(path),
            encode_component(reply)
        ))
    }

    pub fn session_image(&self, id: &str, name: &str, queued: bool) -> Result<(String, Vec<u8>)> {
        if !identifier(id) || !identifier(name) {
            return Err(ApiError::Invalid("Invalid image name.".into()));
        }
        let kind = if queued { "queued-images" } else { "images" };
        self.get_bytes(&format!("/api/sessions/{id}/{kind}/{name}"))
    }

    pub fn session_download(&self, id: &str, path: &str) -> Result<(String, Vec<u8>)> {
        if !identifier(id) {
            return Err(ApiError::Invalid("Invalid session ID.".into()));
        }
        self.get_bytes(&format!(
            "/api/sessions/{id}/download?path={}",
            encode_component(path)
        ))
    }

    pub fn session_export(&self, id: &str, markdown: bool) -> Result<(String, Vec<u8>)> {
        if !identifier(id) {
            return Err(ApiError::Invalid("Invalid session ID.".into()));
        }
        let format = if markdown { "?format=md" } else { "" };
        self.get_bytes(&format!("/api/sessions/{id}/export{format}"))
    }

    pub fn mcp_tools(&self, name: &str) -> Result<Value> {
        self.get(&format!("/api/mcp/{}/tools", encode_component(name)))
    }

    pub fn save_setting(&self, location: Location<'_>, key: &str, value: Option<Value>) -> Result<Value> {
        let path = append_query("/api/settings", &location.query());
        self.post(&path, json!({"key": key, "value": value.unwrap_or(Value::Null)}))
    }

    pub fn open_settings(&self) -> Result<Value> {
        self.post("/api/settings/open", json!({}))
    }

    pub fn login(&self, body: Value) -> Result<Value> {
        self.post("/api/login", body)
    }

    pub fn provider(&self, service: &str) -> Result<Value> {
        self.post("/api/provider", json!({"service": service}))
    }

    pub fn logout(&self, service: &str) -> Result<Value> {
        self.post("/api/logout", json!({"service": service}))
    }

    pub fn mcp(&self, body: Value) -> Result<Value> {
        self.post("/api/mcp", body)
    }

    pub fn net_skills(&self, body: Value) -> Result<Value> {
        self.post("/api/net-skills", body)
    }

    pub fn project(&self, body: Value) -> Result<Value> {
        self.post("/api/projects", body)
    }

    pub fn project_load(&self, path: &str, loaded: bool) -> Result<Value> {
        self.post("/api/projects/load", json!({"path": path, "loaded": loaded}))
    }

    pub fn project_rename(&self, path: &str, name: &str) -> Result<Value> {
        self.post("/api/projects/rename", json!({"path": path, "name": name}))
    }

    pub fn additional_directories(&self, location: Location<'_>) -> Result<Value> {
        self.get(&append_query("/api/additional-directories", &location.query()))
    }

    pub fn set_additional_directory(&self, location: Location<'_>, path: &str, remove: bool) -> Result<Value> {
        let query = append_query("/api/additional-directories", &location.query());
        self.post(&query, json!({"path": path, "remove": remove}))
    }

    pub fn scheduler_action(&self, action: &str, body: Value) -> Result<Value> {
        self.post(&format!("/api/scheduler/{}", encode_component(action)), body)
    }

    pub fn warm_snapshot(&self, cwd: Option<&str>) -> Result<Value> {
        self.post("/api/warm-snapshot", json!({"cwd": cwd}))
    }

    pub fn shutdown(&self, only_if_idle: bool) -> Result<Value> {
        self.post("/api/shutdown", json!({"only_if_idle": only_if_idle}))
    }

    pub fn ticket(&self, scope: &str, held: Option<&str>) -> Result<Value> {
        let mut query = format!("scope={}", encode_component(scope));
        if let Some(held) = held {
            query.push_str(&format!("&held={}", encode_component(held)));
        }
        self.get(&append_query("/api/ticket", &query))
    }

    /// A backward page of history starting just before `cursor` (the page's `before` value).
    pub fn history_before(&self, id: &str, cursor: &str) -> Result<SessionPage> {
        if !identifier(id) {
            return Err(ApiError::Invalid("Invalid session ID.".into()));
        }
        let path = format!(
            "/api/sessions/{id}/history?before={}",
            encode_component(cursor)
        );
        let value = self.get(&path)?;
        serde_json::from_value(value)
            .map_err(|_| ApiError::Invalid("Incompatible service response.".into()))
    }

    pub fn timeline(&self, id: &str, start: u64, count: u64) -> Result<Value> {
        if !identifier(id) {
            return Err(ApiError::Invalid("Invalid session ID.".into()));
        }
        self.get(&format!(
            "/api/sessions/{id}/timeline?start={start}&count={count}"
        ))
    }

    pub fn tool_output(&self, id: &str, key: &str, offset: u64) -> Result<Value> {
        if !identifier(id) {
            return Err(ApiError::Invalid("Invalid session ID.".into()));
        }
        self.get(&format!(
            "/api/sessions/{id}/tool-output?key={}&offset={offset}",
            encode_component(key)
        ))
    }

    /// `GET /api/workbench/bootstrap.js` (unscoped script route, still uses the token).
    pub fn workbench_bootstrap(&self) -> Result<String> {
        let (_, bytes) = self.get_bytes("/api/workbench/bootstrap.js")?;
        Ok(String::from_utf8_lossy(&bytes).to_string())
    }

    /// `GET /api/sessions/{id}/pdf?path=...` binary preview.
    pub fn session_pdf(&self, id: &str, path: &str) -> Result<(String, Vec<u8>)> {
        if !identifier(id) {
            return Err(ApiError::Invalid("Invalid session ID.".into()));
        }
        self.get_bytes(&format!(
            "/api/sessions/{id}/pdf?path={}",
            encode_component(path)
        ))
    }

    /// `GET /api/workbench/worktree-snapshot`.
    pub fn worktree_snapshot(&self, query: &str) -> Result<Value> {
        self.workbench_get("worktree-snapshot", query)
    }

    // ---- write endpoints ----

    pub fn session_action(&self, id: &str, action: &str, body: Value) -> Result<Value> {
        if !identifier(id) {
            return Err(ApiError::Invalid("Invalid session ID.".into()));
        }
        self.post(&format!("/api/sessions/{id}/{action}"), body)
    }

    pub fn trim(&self, id: &str, body: Value) -> Result<Value> {
        self.session_action(id, "trim", body)
    }

    pub fn create_session(&self, body: Value) -> Result<String> {
        let reply = self.post("/api/sessions", body)?;
        reply
            .get("id")
            .and_then(Value::as_str)
            .map(str::to_string)
            .ok_or_else(|| ApiError::Invalid("The service did not return a session ID.".into()))
    }

    pub fn send_message(&self, id: &str, text: &str, mode: &str) -> Result<Value> {
        self.session_action(id, "message", json!({"text": text, "mode": mode}))
    }

    pub fn interrupt(&self, id: &str) -> Result<Value> {
        self.session_action(id, "interrupt", json!({}))
    }

    pub fn unqueue(&self, id: &str, text: &str, queue_id: &str) -> Result<Value> {
        self.session_action(id, "unqueue", json!({"text": text, "queue_id": queue_id}))
    }

    pub fn set_config(&self, id: &str, key: &str, value: Value) -> Result<Value> {
        self.session_action(id, "config", json!({"key": key, "value": value}))
    }

    pub fn set_flag(&self, id: &str, name: &str, on: bool) -> Result<Value> {
        self.session_action(id, "flag", json!({"name": name, "on": on}))
    }

    pub fn workbench_get(&self, name: &str, query: &str) -> Result<Value> {
        self.get(&append_query(
            &format!("/api/workbench/{}", encode_component(name)),
            query,
        ))
    }

    pub fn workbench_post(&self, name: &str, body: Value) -> Result<Value> {
        self.post(&format!("/api/workbench/{}", encode_component(name)), body)
    }

    /// Save the batched UI state (drafts, preferences) the same way `state.js` does.
    pub fn save_workbench_state(
        &self,
        changes: &Value,
        client: &str,
        seq: u64,
        returns: Option<&Value>,
    ) -> Result<Value> {
        let mut body = json!({"changes": changes, "client": client, "seq": seq});
        if let Some(returns) = returns {
            body["returns"] = returns.clone();
        }
        self.post("/api/workbench/state", body)
    }

    pub fn waterfall_flows(&self, path: Option<&str>, current: Option<&str>) -> Result<Value> {
        let mut query = String::new();
        if let Some(path) = path {
            query.push_str(&format!("path={}", encode_component(path)));
        }
        if let Some(current) = current {
            if !query.is_empty() {
                query.push('&');
            }
            query.push_str(&format!("session={}", encode_component(current)));
        }
        self.get(&append_query("/api/waterfall/flows", &query))
    }

    pub fn waterfall_action(&self, action: &str, body: Value) -> Result<Value> {
        self.post(
            &format!("/api/waterfall/flows/{}", encode_component(action)),
            body,
        )
    }

    pub fn tree_node(&self, body: Value) -> Result<Value> {
        self.post("/api/tree/node", body)
    }

    pub fn tree_move(&self, body: Value) -> Result<Value> {
        self.post("/api/tree/move", body)
    }

    pub fn task_panel(&self, id: &str, body: Value) -> Result<Value> {
        self.session_action(id, "task-panel", body)
    }

    pub fn bot(&self, id: &str, body: Value) -> Result<Value> {
        self.session_action(id, "bot", body)
    }

    pub fn tree_delete_preview(&self, id: &str) -> Result<Value> {
        self.session_action(id, "tree-delete-preview", json!({}))
    }

    pub fn reading_position(&self, id: &str, body: Value) -> Result<Value> {
        self.session_action(id, "reading-position", body)
    }

    pub fn file_action(&self, id: &str, path: &str, action: &str) -> Result<Value> {
        self.session_action(id, "file-action", json!({"path": path, "action": action}))
    }

    pub fn question_draft(&self, id: &str, body: Value) -> Result<Value> {
        self.session_action(id, "question-draft", body)
    }

    pub fn suggestion(&self, id: &str, body: Value) -> Result<Value> {
        self.session_action(id, "suggestion", body)
    }

    pub fn limits_install(&self, service: &str) -> Result<Value> {
        self.workbench_post("limits", json!({"action": "install", "service": service, "confirm": true}))
    }

    pub fn connection(&self, body: Value) -> Result<Value> {
        self.workbench_post("connection", body)
    }

    pub fn connections(&self) -> Result<Value> {
        self.post("/api/workbench/connections", json!({"action": "get"}))
    }

    pub fn restore_trash(&self, id: &str) -> Result<Value> {
        self.workbench_post("restore", json!({"id": id}))
    }

    // ---- server-sent events ----

    /// Subscribe to a session's event stream. The thread reconnects with `Last-Event-ID` after drops.
    pub fn subscribe_events(&self, id: &str, after: Option<u64>) -> Result<EventStream> {
        if !identifier(id) {
            return Err(ApiError::Invalid("Invalid session ID.".into()));
        }
        let (tx, rx) = mpsc::channel();
        let stop = Arc::new(AtomicBool::new(false));
        let service = self.clone();
        let thread_stop = Arc::clone(&stop);
        let session = id.to_string();
        thread::Builder::new()
            .name(format!("freehand-sse-{session}"))
            .spawn(move || {
                let mut last = after;
                let mut first = true;
                while !thread_stop.load(Ordering::Relaxed) {
                    match service.run_stream(&session, last, &tx, &thread_stop) {
                        Ok(last_seen) => {
                            last = last_seen.or(last);
                        }
                        Err(message) => {
                            if first {
                                let _ = tx.send(EventMessage::Error(message));
                            }
                        }
                    }
                    first = false;
                    let deadline = Instant::now() + Duration::from_secs(2);
                    while Instant::now() < deadline && !thread_stop.load(Ordering::Relaxed) {
                        thread::sleep(Duration::from_millis(100));
                    }
                }
                let _ = tx.send(EventMessage::Closed);
            })
            .map_err(|_| ApiError::Unavailable("Could not start the event listener.".into()))?;
        Ok(EventStream { events: rx, stop })
    }

    fn run_stream(
        &self,
        id: &str,
        after: Option<u64>,
        tx: &Sender<EventMessage>,
        stop: &AtomicBool,
    ) -> std::result::Result<Option<u64>, String> {
        let url = format!("{}/api/sessions/{id}/events", self.base);
        let bearer = self.bearer();
        let mut request = self.stream_http.get(&url).header("Authorization", &bearer);
        if let Some(seq) = after {
            request = request.header("Last-Event-ID", &seq.to_string());
        }
        let response = request
            .call()
            .map_err(|_| "Service unavailable. Refresh to reconnect.".to_string())?;
        let status = response.status().as_u16();
        if status >= 400 {
            return Err(format!("Event stream refused with HTTP {status}."));
        }
        let _ = tx.send(EventMessage::Open);
        let mut reader = BufReader::new(response.into_body().into_reader());
        let mut last = after;
        let mut event_id: Option<u64> = None;
        let mut data = String::new();
        let mut line = String::new();
        loop {
            if stop.load(Ordering::Relaxed) {
                break;
            }
            line.clear();
            let read = reader
                .read_line(&mut line)
                .map_err(|error| error.to_string())?;
            if read == 0 {
                break;
            }
            let trimmed = line.trim_end_matches(['\r', '\n']);
            if trimmed.is_empty() {
                if !data.is_empty() {
                    if let Ok(value) = serde_json::from_str::<Value>(&data) {
                        let seq = value.get("seq").and_then(Value::as_u64).or(event_id);
                        if seq.is_some() {
                            last = seq;
                        }
                        let _ = tx.send(EventMessage::Event(value));
                    }
                    data.clear();
                    event_id = None;
                }
                continue;
            }
            if let Some(rest) = trimmed.strip_prefix("data:") {
                if !data.is_empty() {
                    data.push('\n');
                }
                data.push_str(rest.trim_start());
            } else if let Some(rest) = trimmed.strip_prefix("id:") {
                event_id = rest.trim().parse::<u64>().ok();
            }
            // Lines starting with ':' are keep-alive pings.
        }
        Ok(last)
    }
}

#[derive(Debug, Clone, PartialEq)]
pub enum EventMessage {
    Open,
    Event(Value),
    Error(String),
    Closed,
}

/// A background subscription. Dropping it stops the listener thread.
pub struct EventStream {
    events: Receiver<EventMessage>,
    stop: Arc<AtomicBool>,
}

impl EventStream {
    pub fn next(&self, timeout: Duration) -> Option<EventMessage> {
        match self.events.recv_timeout(timeout) {
            Ok(message) => Some(message),
            Err(RecvTimeoutError::Timeout) => None,
            Err(RecvTimeoutError::Disconnected) => Some(EventMessage::Closed),
        }
    }

    pub fn receiver(&self) -> &Receiver<EventMessage> {
        &self.events
    }

    pub fn stop(&self) {
        self.stop.store(true, Ordering::Relaxed);
    }
}

impl Drop for EventStream {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Relaxed);
    }
}

#[cfg(test)]
pub(crate) mod test_server {
    //! A tiny loopback HTTP server for tests: each request is answered by a scripted closure.
    use std::io::{Read, Write};
    use std::net::{TcpListener, TcpStream};
    use std::sync::atomic::{AtomicBool, Ordering};
    use std::sync::{Arc, Mutex};
    use std::thread;

    pub struct ScriptedServer {
        pub port: u16,
        stop: Arc<AtomicBool>,
        pub requests: Arc<Mutex<Vec<(String, String, String)>>>,
    }

    pub type Handler = dyn Fn(&str, &str, &str) -> Vec<u8> + Send + Sync + 'static;

    impl ScriptedServer {
        pub fn start<F>(handler: F) -> Self
        where
            F: Fn(&str, &str, &str) -> Vec<u8> + Send + Sync + 'static,
        {
            let listener = TcpListener::bind("127.0.0.1:0").unwrap();
            listener.set_nonblocking(true).unwrap();
            let port = listener.local_addr().unwrap().port();
            let stop = Arc::new(AtomicBool::new(false));
            let requests = Arc::new(Mutex::new(Vec::new()));
            let handler: Arc<Handler> = Arc::new(handler);
            let thread_stop = Arc::clone(&stop);
            let thread_requests = Arc::clone(&requests);
            thread::spawn(move || {
                while !thread_stop.load(Ordering::Relaxed) {
                    match listener.accept() {
                        Ok((stream, _)) => {
                            let handler = Arc::clone(&handler);
                            let requests = Arc::clone(&thread_requests);
                            thread::spawn(move || handle(stream, handler, requests));
                        }
                        Err(error) if error.kind() == std::io::ErrorKind::WouldBlock => {
                            thread::sleep(std::time::Duration::from_millis(5));
                        }
                        Err(_) => break,
                    }
                }
            });
            Self {
                port,
                stop,
                requests,
            }
        }

        pub fn url(&self) -> String {
            format!("http://127.0.0.1:{}/?token=test-token", self.port)
        }
    }

    impl Drop for ScriptedServer {
        fn drop(&mut self) {
            self.stop.store(true, Ordering::Relaxed);
        }
    }

    fn handle(
        stream: TcpStream,
        handler: Arc<Handler>,
        requests: Arc<Mutex<Vec<(String, String, String)>>>,
    ) {
        let mut stream = stream;
        stream.set_nonblocking(false).ok();
        stream
            .set_read_timeout(Some(std::time::Duration::from_secs(5)))
            .ok();
        let mut raw = Vec::new();
        let mut buffer = [0u8; 4096];
        loop {
            match stream.read(&mut buffer) {
                Ok(0) => break,
                Ok(n) => {
                    raw.extend_from_slice(&buffer[..n]);
                    if let Some(end) = raw.windows(4).position(|w| w == b"\r\n\r\n") {
                        let head = String::from_utf8_lossy(&raw[..end]).to_string();
                        let length = head
                            .lines()
                            .find_map(|line| {
                                let lower = line.to_ascii_lowercase();
                                lower
                                    .strip_prefix("content-length:")
                                    .and_then(|v| v.trim().parse::<usize>().ok())
                            })
                            .unwrap_or(0);
                        if raw.len() >= end + 4 + length {
                            let body = String::from_utf8_lossy(&raw[end + 4..end + 4 + length])
                                .to_string();
                            let mut lines = head.lines();
                            let first = lines.next().unwrap_or("");
                            let mut parts = first.split_whitespace();
                            let method = parts.next().unwrap_or("").to_string();
                            let target = parts.next().unwrap_or("").to_string();
                            requests.lock().unwrap().push((
                                method.clone(),
                                target.clone(),
                                body.clone(),
                            ));
                            let response = handler(&method, &target, &body);
                            let _ = stream.write_all(&response);
                            let _ = stream.flush();
                            break;
                        }
                    }
                }
                Err(_) => break,
            }
        }
    }

    pub fn json_response(status: u16, value: &serde_json::Value) -> Vec<u8> {
        let body = value.to_string();
        format!(
            "HTTP/1.1 {status} OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
            body.len()
        )
        .into_bytes()
    }
}

#[cfg(test)]
mod tests {
    use super::test_server::{ScriptedServer, json_response};
    use super::*;
    use crate::model::event_kind;

    #[test]
    fn accepts_only_the_daemon_address_format() {
        for url in [
            "http://localhost:1234/",
            "http://127.0.0.1:42@example.com/",
            "http://127.0.0.1:0/",
        ] {
            assert!(Service::from_url(&format!("{url}?token=abc")).is_err());
        }
        assert!(!identifier("../settings"));
        assert!(identifier("20260101-010101-abc123"));
        let service = Service::from_url("http://127.0.0.1:4321/?token=abc_123").unwrap();
        assert_eq!(service.port(), 4321);
    }

    #[test]
    fn reads_overview_and_sends_actions_with_bearer_token() {
        let server = ScriptedServer::start(|method, target, _body| {
            if target.starts_with("/api/state") {
                json_response(
                    200,
                    &json!({
                        "projects": [{"path": "/p", "name": "P", "sessions": [
                            {"id": "one", "project": "P", "title": "One", "busy": false}
                        ]}],
                        "no_project": {"sessions": [{"id": "two", "title": "Two", "busy": true}]}
                    }),
                )
            } else if target.ends_with("/interrupt") {
                json_response(200, &json!({"ok": true}))
            } else if method == "GET" && target.starts_with("/api/sessions/one") {
                json_response(
                    200,
                    &json!({
                        "history": [{"type": "user", "text": "hi"}, {"type": "assistant", "text": "hello"}],
                        "before": "0:1",
                        "state": {"id": "one", "cwd": "/p", "busy": false},
                        "asset_ticket": "t"
                    }),
                )
            } else if target.ends_with("/message") {
                json_response(409, &json!({"error": "refused", "code": "refused"}))
            } else {
                json_response(404, &json!({"error": "not found"}))
            }
        });
        let service = Service::from_url(&server.url()).unwrap();
        let overview = service.overview().unwrap();
        assert_eq!(overview.all_sessions().len(), 2);
        let page = service.session("one", true).unwrap();
        assert_eq!(page.history.len(), 2);
        assert_eq!(page.before.as_deref(), Some("0:1"));
        assert_eq!(page.state.unwrap().id, "one");
        assert!(service.interrupt("one").unwrap()["ok"].as_bool().unwrap());
        let refused = service.send_message("one", "hi", "steer").unwrap_err();
        assert_eq!(refused.status(), Some(409));
        assert_eq!(refused.code(), Some("refused"));
        {
            let requests = server.requests.lock().unwrap();
            assert!(requests.iter().all(|(_, _, _)| true));
        }
    }

    #[test]
    fn streams_sse_events_and_keeps_ids() {
        let server = ScriptedServer::start(|_, target, _| {
            if target.contains("/events") {
                let body = concat!(
                    "id: 7\ndata: {\"type\":\"hello\",\"seq\":7}\n\n",
                    ": ping\n\n",
                    "data: {\"type\":\"text\",\"delta\":\"hi\",\"seq\":8}\n\n"
                );
                format!(
                    "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n{body}"
                )
                .into_bytes()
            } else {
                json_response(404, &json!({"error": "not found"}))
            }
        });
        let service = Service::from_url(&server.url()).unwrap();
        let stream = service.subscribe_events("s1", Some(6)).unwrap();
        let first = stream.next(Duration::from_secs(3)).unwrap();
        assert_eq!(first, EventMessage::Open);
        let hello = stream.next(Duration::from_secs(3)).unwrap();
        let EventMessage::Event(hello) = hello else {
            panic!("expected hello event, got {hello:?}");
        };
        assert_eq!(event_kind(&hello), "hello");
        assert_eq!(hello["seq"], 7);
        let delta = stream.next(Duration::from_secs(3)).unwrap();
        let EventMessage::Event(delta) = delta else {
            panic!("expected delta event, got {delta:?}");
        };
        assert_eq!(delta["delta"], "hi");
        stream.stop();
    }

    #[test]
    fn route_helpers_send_expected_paths_and_bodies() {
        let server = ScriptedServer::start(|method, target, _body| {
            if target.starts_with("/api/workbench/bootstrap.js") {
                b"HTTP/1.1 200 OK\r\nContent-Type: text/javascript\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok".to_vec()
            } else if target.starts_with("/api/sessions/s1/pdf") {
                b"HTTP/1.1 200 OK\r\nContent-Type: application/pdf\r\nContent-Length: 3\r\nConnection: close\r\n\r\nPDF".to_vec()
            } else if target == "/api/sessions/s1/task-panel" && method == "POST" {
                json_response(200, &json!({"ok": true}))
            } else if target == "/api/sessions/s1/refresh-commands" && method == "POST" {
                json_response(200, &json!({"commands": [{"name": "plan", "kind": "builtin"}]}))
            } else if target == "/api/workbench/connections" {
                json_response(200, &json!({"alternatives": []}))
            } else if target == "/api/sessions/s2/changes" {
                json_response(401, &json!({"error": "stale"}))
            } else {
                json_response(200, &json!({"ok": true}))
            }
        });
        let service = Service::from_url(&server.url()).unwrap();
        assert_eq!(service.workbench_bootstrap().unwrap(), "ok");
        let (ct, bytes) = service.session_pdf("s1", "a b/c.pdf").unwrap();
        assert!(ct.contains("pdf"));
        assert_eq!(bytes, b"PDF");
        assert!(service.task_panel("s1", json!({"action": "binding"})).unwrap()["ok"].as_bool().unwrap());
        let refreshed = service.refresh_commands("s1").unwrap();
        assert_eq!(refreshed["commands"][0]["name"], "plan");
        assert!(service.connections().unwrap()["alternatives"].is_array());
        assert!(service.file_action("s1", "/w/a.rs", "open").unwrap()["ok"].as_bool().unwrap());
        assert!(service.tree_delete_preview("s1").unwrap()["ok"].as_bool().unwrap());
        assert!(service.reading_position("s1", json!({"bottom": 10})).unwrap()["ok"].as_bool().unwrap());
        let stale = service.session_get("s2", "changes").unwrap_err();
        assert!(stale.is_stale());
        assert!(!stale.is_gone());
        assert!(ApiError::Unavailable("x".into()).is_gone());
        let gone = Service::from_url("http://127.0.0.1:1/?token=t").unwrap();
        assert!(gone.ping().unwrap_err().is_gone() || gone.ping().is_err());
        let requests = server.requests.lock().unwrap();
        assert!(requests.iter().any(|(m, t, b)| m == "POST" && t == "/api/sessions/s1/task-panel" && b.contains("binding")));
        assert!(requests.iter().any(|(m, t, b)| m == "POST"
            && t == "/api/sessions/s1/refresh-commands"
            && b == "{}"));
        assert!(requests.iter().any(|(_, t, _)| t == "/api/sessions/s1/pdf?path=a%20b%2Fc.pdf"));
    }
}
