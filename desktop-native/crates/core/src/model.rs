//! Wire models shared by the local Freehand service (`freehand web`) and the Rust core layer.
//! Unknown fields are kept in `extra` so a newer service never breaks the client.

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use std::collections::BTreeMap;

pub fn event_kind(event: &Value) -> &str {
    event.get("type").and_then(Value::as_str).unwrap_or("")
}

pub fn event_text(event: &Value) -> &str {
    event.get("text").and_then(Value::as_str).unwrap_or("")
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct SessionRow {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub project: String,
    #[serde(default)]
    pub branch: String,
    #[serde(default)]
    pub updated: Value,
    #[serde(default)]
    pub asked: Value,
    #[serde(default)]
    pub waiting: bool,
    #[serde(default)]
    pub calls: u64,
    #[serde(default)]
    pub busy: bool,
    #[serde(default)]
    pub question_count: u64,
    #[serde(default)]
    pub pinned: bool,
    #[serde(default)]
    pub archived: bool,
    #[serde(default)]
    pub quoted_title: bool,
    #[serde(default)]
    pub status: Option<String>,
    #[serde(default)]
    pub parent: Option<String>,
    #[serde(flatten)]
    pub extra: Map<String, Value>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct ProjectGroup {
    #[serde(default)]
    pub path: Option<String>,
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub missing: bool,
    #[serde(default)]
    pub unloaded: bool,
    #[serde(default)]
    pub sessions: Vec<SessionRow>,
    #[serde(default)]
    pub count: u64,
    #[serde(default)]
    pub archived: u64,
    #[serde(default)]
    pub empty_nodes: Vec<SessionRow>,
    #[serde(flatten)]
    pub extra: Map<String, Value>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct Overview {
    #[serde(default)]
    pub version: String,
    #[serde(default)]
    pub cwd: Option<String>,
    #[serde(default)]
    pub no_project: ProjectGroup,
    #[serde(default)]
    pub projects: Vec<ProjectGroup>,
    #[serde(default)]
    pub pinned: Vec<SessionRow>,
    #[serde(default)]
    pub activity: Vec<SessionRow>,
    #[serde(default)]
    pub unloaded: Vec<String>,
    #[serde(default)]
    pub home: String,
    #[serde(default)]
    pub model: Option<String>,
    #[serde(default)]
    pub message_modes: Vec<String>,
    #[serde(default)]
    pub reasoning_effort: Option<String>,
    #[serde(default)]
    pub models_scope: Value,
    #[serde(default)]
    pub service: Value,
    #[serde(default)]
    pub connection: Option<String>,
    #[serde(default)]
    pub connection_names: BTreeMap<String, String>,
    #[serde(default)]
    pub efforts: Value,
    #[serde(default)]
    pub default_efforts: Vec<String>,
    #[serde(default)]
    pub theme: Option<String>,
    #[serde(default)]
    pub show_thinking: Value,
    #[serde(default)]
    pub ready: bool,
    #[serde(default)]
    pub git: bool,
    #[serde(default)]
    pub projects_total: u64,
    #[serde(default)]
    pub project_name: Option<String>,
    #[serde(default)]
    pub image_max_bytes: Option<u64>,
    #[serde(default)]
    pub tree_revision: Option<Value>,
    #[serde(flatten)]
    pub extra: Map<String, Value>,
}

impl Overview {
    /// Every listed conversation, projects first then loose ones, without duplicates.
    pub fn all_sessions(&self) -> Vec<SessionRow> {
        let mut seen = std::collections::HashSet::new();
        let mut rows = Vec::new();
        for group in self
            .projects
            .iter()
            .chain(std::iter::once(&self.no_project))
        {
            for row in &group.sessions {
                if seen.insert(row.id.clone()) {
                    rows.push(row.clone());
                }
            }
        }
        rows
    }

    pub fn find_session(&self, id: &str) -> Option<SessionRow> {
        self.all_sessions().into_iter().find(|row| row.id == id)
    }
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct QueuedMessage {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub text: String,
    #[serde(default)]
    pub mode: String,
    #[serde(default)]
    pub images: Value,
    #[serde(flatten)]
    pub extra: Map<String, Value>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct SessionState {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub cwd: String,
    #[serde(default)]
    pub busy: bool,
    #[serde(default)]
    pub stopping: bool,
    #[serde(default)]
    pub elsewhere: bool,
    #[serde(default)]
    pub project: Option<String>,
    #[serde(default)]
    pub model: Option<String>,
    #[serde(default)]
    pub reasoning_effort: Option<String>,
    #[serde(default)]
    pub connection: Option<String>,
    #[serde(default)]
    pub read_only: bool,
    #[serde(default)]
    pub input_locked: bool,
    #[serde(default)]
    pub pinned: bool,
    #[serde(default)]
    pub archived: bool,
    #[serde(default)]
    pub queued: Vec<String>,
    #[serde(default)]
    pub queued_messages: Vec<QueuedMessage>,
    #[serde(default)]
    pub pending: Map<String, Value>,
    #[serde(default)]
    pub retry: Option<Value>,
    #[serde(default)]
    pub transport_notice: Option<Value>,
    #[serde(default)]
    pub questions: Value,
    #[serde(default)]
    pub workflow_stage: Option<String>,
    #[serde(default)]
    pub workflow_locked: bool,
    #[serde(default)]
    pub workflow_pinned: bool,
    #[serde(default)]
    pub context_tokens: u64,
    #[serde(default)]
    pub context_window: Option<u64>,
    #[serde(default)]
    pub cost: Value,
    #[serde(default)]
    pub model_calls: u64,
    #[serde(default)]
    pub image_max_bytes: Option<u64>,
    #[serde(default)]
    pub steer: bool,
    #[serde(flatten)]
    pub extra: Map<String, Value>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct SessionPage {
    #[serde(default)]
    pub history: Vec<Value>,
    #[serde(default)]
    pub before: Option<String>,
    #[serde(default)]
    pub after: Option<String>,
    #[serde(default)]
    pub total: Option<u64>,
    #[serde(default)]
    pub asked: Option<Value>,
    #[serde(default)]
    pub state: Option<SessionState>,
    #[serde(default)]
    pub asset_ticket: Option<String>,
    #[serde(default)]
    pub unloaded: bool,
    #[serde(flatten)]
    pub extra: Map<String, Value>,
}

impl SessionState {
    /// `atWork(state)` in the web client: the session is working here or in another window.
    pub fn at_work(&self) -> bool {
        self.busy || self.elsewhere
    }

    /// The input mode derived from the session flags (normal / read_only / input_locked).
    pub fn input_mode(&self) -> crate::state::InputMode {
        if self.input_locked {
            crate::state::InputMode::InputLocked
        } else if self.read_only {
            crate::state::InputMode::ReadOnly
        } else {
            crate::state::InputMode::Normal
        }
    }
}
