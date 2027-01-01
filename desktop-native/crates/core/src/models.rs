//! Model picker and settings view-models: effort fitting, model origin labels, favourites and
//! per-connection selection (`app.js` chooseModel / effortNow / openSettings data rules).

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use std::collections::BTreeMap;

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct NextSelection {
    #[serde(default)]
    pub model: Option<String>,
    #[serde(default)]
    pub reasoning_effort: Option<String>,
    #[serde(default)]
    pub connection: Option<String>,
    #[serde(default)]
    pub models_scope: Option<String>,
    #[serde(default)]
    pub compact_threshold: Option<Value>,
}

/// One follow-up after `ensureSession` opened the created conversation (`app.js::ensureSession`).
#[derive(Debug, Clone, PartialEq)]
pub enum SelectionStep {
    Config { key: &'static str, value: Value },
    ApplyDraftBudget { model: String },
    SetThreshold { threshold: Map<String, Value> },
}

/// Ordered model/reasoning/threshold application after a new session opens. A model change only
/// applies when `models_scope` still matches and without an explicit threshold also refreshes the
/// draft's token budget for that model.
pub fn selection_steps(chosen: &NextSelection, state: &crate::model::SessionState) -> Vec<SelectionStep> {
    let mut steps = Vec::new();
    if let Some(model) = chosen.model.as_ref().filter(|model| !model.is_empty()) {
        let same_scope = chosen.models_scope.as_deref()
            == state.extra.get("models_scope").and_then(Value::as_str);
        if Some(model.as_str()) != state.model.as_deref() && same_scope {
            steps.push(SelectionStep::Config { key: "model", value: json!(model) });
            if chosen.compact_threshold.as_ref().map(js_truthy_value).unwrap_or(false) == false {
                steps.push(SelectionStep::ApplyDraftBudget { model: model.clone() });
            }
        }
    }
    if let Some(effort) = chosen.reasoning_effort.as_ref().filter(|effort| !effort.is_empty()) {
        if Some(effort.as_str()) != state.reasoning_effort.as_deref() {
            steps.push(SelectionStep::Config {
                key: "reasoning_effort",
                value: json!(effort),
            });
        }
    }
    if let Some(threshold) = chosen.compact_threshold.as_ref().filter(|value| js_truthy_value(value)) {
        steps.push(SelectionStep::SetThreshold {
            threshold: threshold.as_object().cloned().unwrap_or_default(),
        });
    }
    steps
}

fn js_truthy_value(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(flag) => *flag,
        Value::Number(number) => number.as_f64().map(|n| n != 0.0 && !n.is_nan()).unwrap_or(false),
        Value::String(text) => !text.is_empty(),
        Value::Array(_) | Value::Object(_) => true,
    }
}

pub fn effort_name(effort: &str, offered: &[String]) -> String {
    if effort == "none" {
        return "Off".into();
    }
    let _ = offered;
    effort.to_string()
}

/// Pick the effort to offer for a model: keep the requested one when the model supports it,
/// otherwise fall back to the first offered value (or `"none"`).
pub fn fit_effort(effort: Option<&str>, offered: &[String]) -> String {
    if let Some(effort) = effort {
        if offered.iter().any(|item| item == effort) {
            return effort.to_string();
        }
    }
    offered.first().cloned().unwrap_or_else(|| "none".into())
}

/// `openai:gpt-5` on the "work" connection reads `work: gpt-5` when prefixes are shown.
pub fn model_origin(
    id: &str,
    connection: Option<&str>,
    connection_names: &BTreeMap<String, String>,
    show_prefix: bool,
) -> Option<String> {
    let connection = connection?;
    if connection == "current" {
        return None;
    }
    let name = connection_names.get(connection)?;
    let model = id.rsplit_once('/').map(|(_, model)| model).unwrap_or(id);
    Some(if show_prefix {
        format!("{name}: {model}")
    } else {
        name.clone()
    })
}

pub fn several_connections(connection_names: &BTreeMap<String, String>) -> bool {
    connection_names.len() > 1
}

/// Favourites are kept per connection (default `"current"`), matching the picker layout.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct ModelPickerState {
    #[serde(default)]
    pub connection: String,
    #[serde(default)]
    pub model: Option<String>,
    #[serde(default)]
    pub effort: Option<String>,
    #[serde(default)]
    pub favorites: BTreeMap<String, Vec<String>>,
    #[serde(default)]
    pub recent: BTreeMap<String, Vec<String>>,
}

impl ModelPickerState {
    pub fn favorites_for(&self, connection: Option<&str>) -> Vec<String> {
        let key = connection.unwrap_or(&self.connection);
        let key = if key.is_empty() { "current" } else { key };
        self.favorites.get(key).cloned().unwrap_or_default()
    }

    pub fn toggle_favorite(&mut self, connection: Option<&str>, model: &str) {
        let key = connection.unwrap_or(&self.connection).to_string();
        let key = if key.is_empty() {
            "current".to_string()
        } else {
            key
        };
        let list = self.favorites.entry(key).or_default();
        if let Some(index) = list.iter().position(|item| item == model) {
            list.remove(index);
        } else {
            list.push(model.to_string());
        }
    }

    pub fn remember_recent(&mut self, connection: Option<&str>, model: &str) {
        let key = connection.unwrap_or(&self.connection).to_string();
        let key = if key.is_empty() {
            "current".to_string()
        } else {
            key
        };
        let list = self.recent.entry(key).or_default();
        list.retain(|item| item != model);
        list.insert(0, model.to_string());
        list.truncate(12);
    }

    /// Choose a model and fit the effort against `efforts` (model -> offered list).
    pub fn choose(&mut self, model: &str, efforts: &BTreeMap<String, Vec<String>>) -> String {
        self.model = Some(model.to_string());
        let offered = efforts.get(model).cloned().unwrap_or_default();
        let fitted = fit_effort(self.effort.as_deref(), &offered);
        self.effort = Some(fitted.clone());
        self.remember_recent(None, model);
        fitted
    }

    pub fn switch_connection(&mut self, connection: &str) {
        self.connection = connection.to_string();
        self.model = None;
        self.effort = None;
    }
}

/// Model attempts offered by the overview/state: keys are model ids, values are lists of effort names.
pub fn parse_efforts(value: &Value) -> BTreeMap<String, Vec<String>> {
    let mut out = BTreeMap::new();
    if let Some(map) = value.as_object() {
        for (model, offered) in map {
            let list = offered
                .as_array()
                .map(|items| {
                    items
                        .iter()
                        .filter_map(|item| item.as_str().map(str::to_string))
                        .collect()
                })
                .unwrap_or_default();
            out.insert(model.clone(), list);
        }
    }
    out
}

/// Settings loaded from `/api/settings`: normalized map plus the documented keys that can be set.
pub fn normalize_settings(value: &Value) -> BTreeMap<String, Value> {
    value
        .as_object()
        .map(|map| map.iter().map(|(k, v)| (k.clone(), v.clone())).collect())
        .unwrap_or_default()
}

/// Keys accepted by `POST /api/settings` in `server.py` (`SETTINGS`).
pub const SETTING_KEYS: [&str; 7] = [
    "theme",
    "language",
    "show_thinking",
    "progress_updates",
    "request_user_input",
    "next_question",
    "read_only",
];

pub fn theme_setting(overview_theme: Option<&str>, settings: &BTreeMap<String, Value>) -> String {
    settings
        .get("theme")
        .and_then(Value::as_str)
        .or(overview_theme)
        .unwrap_or("dark")
        .to_string()
}

pub fn show_thinking(settings: &BTreeMap<String, Value>, overview_value: &Value) -> String {
    settings
        .get("show_thinking")
        .and_then(Value::as_str)
        .map(str::to_string)
        .or_else(|| overview_value.as_str().map(str::to_string))
        .unwrap_or_else(|| "full".into())
}

pub fn connection_names(overview: &crate::model::Overview) -> BTreeMap<String, String> {
    overview.connection_names.clone()
}

/// Fields the web interface toggles through `POST /api/sessions/{id}/config`.
pub fn config_payload(key: &str, value: Value) -> Result<Map<String, Value>, String> {
    let allowed = [
        "model",
        "reasoning_effort",
        "connection_id",
        "read_only",
        "input_locked",
        "request_user_input",
        "next_question",
        "progress_updates",
        "session_compaction",
    ];
    if !allowed.contains(&key) {
        return Err(format!("{key} cannot be changed for a session."));
    }
    let mut map = Map::new();
    map.insert("key".into(), Value::String(key.to_string()));
    map.insert("value".into(), value);
    Ok(map)
}


// ---------------------------------------------------------------------------
// Session info drawer settings (`web/session-info.js`)
// ---------------------------------------------------------------------------

pub fn percent_to_tokens(size: u64, percent: f64) -> u64 {
    ((size as f64) * percent / 100.0).round() as u64
}

/// A model-specific null threshold means automatic, not inheritance.
pub fn threshold_for<'a>(settings: &'a Value, key: &str) -> &'a Value {
    if let Some(override_value) = settings.get("model_overrides").and_then(|o| o.get(key)) {
        if override_value.as_object().map(|o| o.contains_key("threshold_tokens")).unwrap_or(false) {
            return override_value;
        }
    }
    settings
}

#[derive(Debug, Clone, PartialEq)]
pub struct CompactionView {
    pub key: String,
    pub pending: Option<Value>,
    pub saved: Value,
    pub per_model: bool,
    pub current: Value,
    pub automatic: Option<u64>,
}

impl CompactionView {
    pub fn current_field(&self, name: &str) -> Option<&Value> {
        self.current.get(name)
    }
}

/// `compactionFor(st)`: merge pending edits, expand `threshold_percent`, resolve model overrides.
pub fn compaction_for(state: &Value) -> CompactionView {
    let pending = state
        .get("pending")
        .and_then(|p| p.get("session_compaction").or_else(|| p.get("compaction")))
        .filter(|v| !v.is_null())
        .cloned();
    let mut saved = pending
        .clone()
        .filter(|p| p.is_object())
        .or_else(|| state.get("compaction").cloned())
        .unwrap_or_else(|| json!({}));
    if let Some(percent) = pending
        .as_ref()
        .and_then(|p| p.get("threshold_percent"))
        .and_then(Value::as_f64)
    {
        if let Some(map) = saved.as_object_mut() {
            map.remove("threshold_percent");
            let tokens = state
                .get("context_window")
                .and_then(Value::as_u64)
                .map(|size| percent_to_tokens(size, percent).max(1));
            map.insert("threshold_tokens".into(), tokens.map(Value::from).unwrap_or(Value::Null));
        }
    }
    let provider = state.get("provider").and_then(Value::as_str).unwrap_or("");
    let model = state.get("model").and_then(Value::as_str).unwrap_or("");
    let key = format!("{provider}/{model}");
    let override_value = saved
        .get("model_overrides")
        .and_then(|o| o.get(&key))
        .filter(|v| v.is_object())
        .cloned();
    let current = threshold_for(&saved, &key).clone();
    let reserve = override_value
        .as_ref()
        .and_then(|o| o.get("reserve_tokens"))
        .or_else(|| saved.get("reserve_tokens"))
        .or_else(|| state.get("compaction_status").and_then(|s| s.get("reserve_tokens")))
        .and_then(Value::as_u64)
        .unwrap_or(0);
    let automatic = state
        .get("context_window")
        .and_then(Value::as_u64)
        .map(|size| size.saturating_sub(reserve).max(1));
    let per_model = override_value
        .as_ref()
        .map(|o| *o == current)
        .unwrap_or(false);
    CompactionView {
        key,
        pending,
        saved,
        per_model,
        current,
        automatic,
    }
}

/// Update the existing scope: a model override keeps its local copy; otherwise edit top-level.
pub fn change_budget(state: &Value, name: &str, next: Value) -> Value {
    let view = compaction_for(state);
    let mut saved = view.saved.clone();
    if view.per_model {
        if let Some(Value::Object(override_map)) = saved
            .get("model_overrides")
            .and_then(|o| o.get(&view.key))
            .filter(|o| o.is_object())
            .cloned()
        {
            let mut local = override_map;
            local.insert(name.to_string(), next);
            if let Some(overrides) = saved.get_mut("model_overrides").and_then(Value::as_object_mut) {
                overrides.insert(view.key.clone(), Value::Object(local));
            }
        }
    } else if let Some(map) = saved.as_object_mut() {
        map.insert(name.to_string(), next);
    }
    saved
}

/// `toggleCompaction(state, enabled, defaults)`: only seeds the threshold on enable.
pub fn toggle_compaction(state: &Value, enabled: bool, workflow_defaults: Option<&Value>) -> Value {
    let view = compaction_for(state);
    let mut saved = view.saved.clone();
    if let Some(map) = saved.as_object_mut() {
        map.insert("enabled".into(), Value::Bool(enabled));
    }
    if !enabled
        || view
            .current
            .get("threshold_tokens")
            .map(|v| !v.is_null())
            .unwrap_or(false)
    {
        return saved;
    }
    let defaults = workflow_defaults
        .and_then(|w| w.get("compaction"))
        .cloned()
        .unwrap_or_else(|| json!({}));
    let default_scope = threshold_for(&defaults, &view.key);
    let size = state.get("context_window").and_then(Value::as_u64);
    let initial = default_scope
        .get("threshold_percent")
        .and_then(Value::as_f64)
        .and_then(|percent| size.map(|s| percent_to_tokens(s, percent).max(1)))
        .or_else(|| default_scope.get("threshold_tokens").and_then(Value::as_u64));
    match initial {
        Some(tokens) => {
            let mut value = change_budget(state, "threshold_tokens", Value::from(tokens));
            if let Some(map) = value.as_object_mut() {
                map.insert("enabled".into(), Value::Bool(true));
            }
            value
        }
        None => saved,
    }
}

/// `changeThreshold`: percent and tokens are mutually exclusive; clearing a per-model threshold keeps
/// an explicit override (null = automatic) rather than deleting the model scope.
pub fn change_threshold(state: &Value, threshold: &Map<String, Value>) -> Value {
    let view = compaction_for(state);
    let mut value = view.saved.clone();
    if let Some(map) = value.as_object_mut() {
        for (key, item) in threshold {
            map.insert(key.clone(), item.clone());
        }
        if threshold.contains_key("threshold_percent") {
            map.remove("threshold_tokens");
        } else {
            map.remove("threshold_percent");
        }
    }
    if view.per_model {
        if let Some(overrides) = value.get_mut("model_overrides").and_then(Value::as_object_mut) {
            let mut local = overrides
                .get(&view.key)
                .and_then(Value::as_object)
                .cloned()
                .unwrap_or_default();
            local.remove("threshold_tokens");
            overrides.insert(view.key.clone(), Value::Object(local));
        }
    }
    value
}

/// Merge a `/api/models?connection=` response into picker models, deduplicating by model id.
pub fn merge_connection_models(existing: &[Value], fetched: &Value) -> Vec<Value> {
    let mut models: Vec<Value> = existing.to_vec();
    let items = fetched
        .get("models")
        .or_else(|| fetched.get("items"))
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default();
    for item in items {
        let id = item
            .get("id")
            .or_else(|| item.get("model"))
            .and_then(Value::as_str)
            .map(str::to_string);
        let Some(id) = id else { continue };
        if let Some(slot) = models.iter_mut().find(|m| {
            m.get("id")
                .or_else(|| m.get("model"))
                .and_then(Value::as_str)
                == Some(id.as_str())
        }) {
            *slot = item;
        } else {
            models.push(item);
        }
    }
    models
}

/// Body for `POST /api/workbench/connection` (activate/save/delete).
pub fn connection_payload(operation: &str, id: Option<&str>, fields: Map<String, Value>) -> Value {
    let mut body = fields;
    body.insert("operation".into(), Value::String(operation.to_string()));
    if let Some(id) = id {
        body.insert("id".into(), Value::String(id.to_string()));
    }
    Value::Object(body)
}

/// Merge settings returned by login/provider calls without dropping unknown keys.
pub fn merge_login_settings(current: &Value, reply: &Value) -> Value {
    let mut merged = current.as_object().cloned().unwrap_or_default();
    if let Some(settings) = reply.get("settings").and_then(Value::as_object) {
        for (key, value) in settings {
            merged.insert(key.clone(), value.clone());
        }
    }
    Value::Object(merged)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn effort_fits_offered_list() {
        let offered = vec!["low".to_string(), "high".to_string()];
        assert_eq!(fit_effort(Some("high"), &offered), "high");
        assert_eq!(fit_effort(Some("max"), &offered), "low");
        assert_eq!(fit_effort(None, &offered), "low");
        assert_eq!(fit_effort(Some("x"), &[]), "none");
        assert_eq!(effort_name("none", &offered), "Off");
        assert_eq!(effort_name("high", &offered), "high");
    }

    #[test]
    fn model_origin_prefixes_named_connections() {
        let mut names = BTreeMap::new();
        names.insert("work".to_string(), "Work".to_string());
        assert_eq!(
            model_origin("openai/gpt-5", Some("work"), &names, true).as_deref(),
            Some("Work: gpt-5")
        );
        assert_eq!(
            model_origin("gpt-5", Some("work"), &names, false).as_deref(),
            Some("Work")
        );
        assert!(model_origin("gpt-5", Some("current"), &names, true).is_none());
        assert!(model_origin("gpt-5", None, &names, true).is_none());
        assert_eq!(model_origin("gpt-5", Some("missing"), &names, true), None);
        assert!(!several_connections(&names));
        names.insert("personal".to_string(), "Personal".to_string());
        assert!(several_connections(&names));
    }

    #[test]
    fn picker_favorites_recent_and_choose() {
        let mut picker = ModelPickerState {
            connection: "current".into(),
            ..Default::default()
        };
        picker.toggle_favorite(None, "gpt-5");
        assert_eq!(picker.favorites_for(None), vec!["gpt-5"]);
        picker.toggle_favorite(Some("work"), "claude");
        assert_eq!(picker.favorites_for(Some("work")), vec!["claude"]);
        picker.toggle_favorite(None, "gpt-5");
        assert!(picker.favorites_for(None).is_empty());

        let efforts = parse_efforts(&json!({"gpt-5": ["low", "high"], "claude": ["none"]}));
        picker.effort = Some("high".into());
        assert_eq!(picker.choose("gpt-5", &efforts), "high");
        assert_eq!(picker.choose("claude", &efforts), "none");
        assert_eq!(picker.recent["current"][0], "claude");
        assert_eq!(picker.recent["current"][1], "gpt-5");

        picker.switch_connection("work");
        assert!(picker.model.is_none());
    }

    #[test]
    fn selection_steps_follow_ensure_session_rules() {
        use crate::model::SessionState;
        let state: SessionState = serde_json::from_value(json!({
            "model": "gpt-5", "reasoning_effort": "high", "models_scope": "shown"
        }))
        .unwrap();
        let chosen = NextSelection {
            model: Some("gpt-6".into()),
            reasoning_effort: Some("low".into()),
            models_scope: Some("shown".into()),
            compact_threshold: None,
            ..Default::default()
        };
        assert_eq!(
            selection_steps(&chosen, &state),
            vec![
                SelectionStep::Config { key: "model", value: json!("gpt-6") },
                SelectionStep::ApplyDraftBudget { model: "gpt-6".into() },
                SelectionStep::Config { key: "reasoning_effort", value: json!("low") },
            ]
        );
        let wrong_scope = NextSelection { models_scope: Some("hidden".into()), ..chosen.clone() };
        let steps = selection_steps(&wrong_scope, &state);
        assert_eq!(steps.len(), 1);
        assert!(matches!(steps[0], SelectionStep::Config { key: "reasoning_effort", .. }));
        let same = NextSelection {
            model: Some("gpt-5".into()),
            reasoning_effort: Some("high".into()),
            models_scope: Some("shown".into()),
            compact_threshold: Some(json!({"threshold_tokens": 120000})),
            ..Default::default()
        };
        let steps = selection_steps(&same, &state);
        assert_eq!(steps.len(), 1);
        match &steps[0] {
            SelectionStep::SetThreshold { threshold } => {
                assert_eq!(threshold.get("threshold_tokens"), Some(&json!(120000)));
            }
            other => panic!("unexpected step {other:?}"),
        }
        let with_threshold = NextSelection {
            compact_threshold: Some(json!({"threshold_percent": 80})),
            ..chosen
        };
        let steps = selection_steps(&with_threshold, &state);
        assert!(steps.iter().all(|step| !matches!(step, SelectionStep::ApplyDraftBudget { .. })));
        assert!(matches!(steps.last(), Some(SelectionStep::SetThreshold { .. })));
    }

    #[test]
    fn settings_normalize_and_theme_fallback() {
        let settings = normalize_settings(&json!({"theme": "light", "mcp_servers": {}}));
        assert_eq!(theme_setting(Some("dark"), &settings), "light");
        assert_eq!(theme_setting(Some("dark"), &BTreeMap::new()), "dark");
        assert_eq!(show_thinking(&BTreeMap::new(), &json!("titles")), "titles");
        assert!(config_payload("model", json!("gpt-5")).is_ok());
        assert!(config_payload("bogus", json!(1)).is_err());
    }
}
