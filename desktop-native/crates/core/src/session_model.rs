//! Session model helpers: effort selection, model changes and run overrides.
//!
//! Pure port of `session.synced_efforts` / `model_efforts` / `fit_effort` / `model_changes` /
//! `apply_run_overrides`, plus `agent.plan_signs` / `supports_persistent` and the models.json cache read side.

use crate::context_limits;
use crate::model_metadata::{self, EffortTable, DEFAULT_EFFORTS, LEVELS};
use crate::session_settings::{provider_defaults, python_string};
use serde_json::{Map, Value, json};
use std::cmp::Reverse;
use std::collections::BTreeMap;
use std::fs;
use std::path::Path;

pub const DEFAULT_REASONING_EFFORT: &str = "high";
pub const RESPONSES: &str = "openai-responses";
pub const OPENAI_API_BASE: &str = "https://api.openai.com/v1";
pub const OPENAI_API_KEY_ENV: &str = "OPENAI_API_KEY";
pub const PERSISTENT_MODELS: [&str; 1] = ["gpt-6.3-astra"];

/// Built-in context windows from `session.CONTEXT_WINDOWS` (used before the bundled model snapshot).
pub const CONTEXT_WINDOWS: [(&str, u64); 62] = [
    ("gpt-6.2-astra", 1050000),
    ("gpt-6.2-sol", 1050000),
    ("gpt-6.1-terra", 1050000),
    ("gpt-6.1-sol", 500000),
    ("gpt-6-astra", 272000),
    ("gpt-6-sol", 272000),
    ("gpt-6-luna", 272000),
    ("gpt-5.6-sol", 272000),
    ("gpt-5.6-terra", 272000),
    ("gpt-5.6-luna", 272000),
    ("claude-fable-5-2", 1000000),
    ("claude-fable-5-1", 1000000),
    ("claude-fable-5", 1000000),
    ("claude-mythos-5-2", 1000000),
    ("claude-opus-5-5", 1000000),
    ("claude-opus-5", 1000000),
    ("claude-opus-4-8", 1000000),
    ("claude-opus-4-7", 1000000),
    ("claude-opus-4-6", 1000000),
    ("claude-sonnet-4-6", 1000000),
    ("claude-sonnet-5-5", 1000000),
    ("claude-sonnet-5", 1000000),
    ("claude-haiku-5-5", 1000000),
    ("claude-haiku-4-5", 200000),
    ("claude-sonnet-4-5", 200000),
    ("claude-opus-4-5", 200000),
    ("gemini-4-neon", 1048576),
    ("gemini-4-hydrogen", 1048576),
    ("gemini-4-carbon", 1048576),
    ("gemini-4-argon", 1048576),
    ("gemini-3.8-flash", 1048576),
    ("gemini-3.1-pro-preview", 1048576),
    ("gemini-2.5-pro", 1048576),
    ("gemini-2.5-flash", 1048576),
    ("deepseek-v4-pro", 1048576),
    ("deepseek-v4.1-flash", 1048576),
    ("deepseek-v4-flash", 1048576),
    ("deepseek-chat", 128000),
    ("deepseek-reasoner", 128000),
    ("kimi-k3.1-pro", 1048576),
    ("kimi-k3", 1048576),
    ("kimi-k2.7-code", 262144),
    ("kimi-k2.6", 262144),
    ("qwen4-max", 1000000),
    ("qwen3.8-max", 1000000),
    ("qwen3.8-flash", 1000000),
    ("glm-5.3", 1048576),
    ("glm-5.3-flash", 1048576),
    ("glm-5", 200000),
    ("glm-4.7", 200000),
    ("MiniMax-M3", 1000000),
    ("MiniMax-M3.1-Flash", 1048576),
    ("minimax-m3", 1000000),
    ("minimax-m3.1-flash", 1048576),
    ("mistral-large-4", 1048576),
    ("mistral-large-4-0", 1048576),
    ("devstral-2512", 262144),
    ("gpt-oss-120b", 131072),
    ("grok-4.7", 500000),
    ("grok-4.6", 500000),
    ("grok-4.5", 500000),
    ("grok-4", 256000),
];

/// Keys of `agent.PRICING`, which `agent.base_model` uses for exact and suffix family matching.
pub const PRICING_MODELS: [&str; 53] = [
    "gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.1-sol", "gpt-6.1-terra", "gpt-6-astra",
    "gpt-6-sol", "gpt-6-luna", "gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6-luna",
    "claude-fable-5-2", "claude-mythos-5-2", "claude-fable-5-1", "claude-fable-5", "claude-opus-5-5",
    "claude-opus-5", "claude-opus-4-8", "claude-opus-4-7", "claude-opus-4-6", "claude-sonnet-4-6",
    "claude-sonnet-5-5", "claude-sonnet-5", "claude-haiku-5-5", "claude-haiku-4-5", "claude-sonnet-4-5",
    "claude-opus-4-5", "gemini-4-neon", "gemini-4-hydrogen", "gemini-4-carbon", "gemini-4-argon",
    "gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.5-flash-lite", "deepseek-v4-pro", "deepseek-v4.1-flash",
    "deepseek-v4-flash", "deepseek-chat", "deepseek-reasoner", "kimi-k3.1-pro", "kimi-k3",
    "kimi-k2.7-code", "kimi-k2.6", "qwen3.8-max", "qwen3.8-flash", "glm-5.3",
    "glm-5", "glm-4.7", "minimax-m3", "minimax-m3.1-flash", "mistral-large-4",
    "gpt-oss-120b", "grok-4.7", "grok-4",
];

fn truthy(value: &Value) -> bool {
    crate::session_settings::python_truthy(Some(value))
}

/// What `plan_signs` needs from the sign-in store and `providers.api_key` (environment then saved keys).
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct AuthState {
    pub has_login: bool,
    /// Resolved key values by environment variable name, as `providers.api_key` would return them.
    pub api_keys: BTreeMap<String, String>,
}

impl AuthState {
    fn has_api_key(&self, name: &str) -> bool {
        self.api_keys.get(name).is_some_and(|value| !value.trim().is_empty())
    }
}

pub(crate) fn provided_provider(config: &Map<String, Value>) -> String {
    config
        .get("provider")
        .filter(|value| truthy(value))
        .map(python_string)
        .unwrap_or_else(|| RESPONSES.to_string())
}

pub(crate) fn auth_mode(config: &Map<String, Value>) -> String {
    config
        .get("auth")
        .filter(|value| truthy(value))
        .map(python_string)
        .unwrap_or_else(|| "auto".to_string())
}

fn api_base_or_default(config: &Map<String, Value>) -> String {
    config
        .get("api_base")
        .filter(|value| truthy(value))
        .map(python_string)
        .unwrap_or_else(|| OPENAI_API_BASE.to_string())
}

pub const DEFAULT_COPILOT_INSTALL_HINT: &str =
    "Install Copilot support with Python 3.11+: uv tool install --python 3.12 \"freehand-ai[copilot]\". \
The desktop app uses that installation when both are the same version.";
pub const GOOGLE_INSTALL: &str = "Vertex AI needs Google's sign-in library: pip install 'freehand-ai[vertex]'";
pub const GOOGLE_LOGIN: &str = "Not signed in to Google Cloud. Run `gcloud auth application-default login`.";

/// `providers.key_env`: a config-named key variable, or the provider's own variable at its own address.
pub(crate) fn provider_key_env(config: &Map<String, Value>, default_base: &str, default_env: &str) -> String {
    if let Some(named) = config.get("api_key_env").filter(|value| truthy(value)) {
        return python_string(named);
    }
    let own = default_base.trim_end_matches('/');
    let raw_base = match config.get("api_base").filter(|value| truthy(value)) {
        Some(value) => python_string(value),
        None => own.to_string(),
    };
    if !own.is_empty() && raw_base.trim_end_matches('/') == own {
        default_env.to_string()
    } else {
        String::new()
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CopilotState {
    pub available: bool,
    pub ready: bool,
    pub install_hint: String,
}

impl Default for CopilotState {
    fn default() -> Self {
        Self {
            available: false,
            ready: false,
            install_hint: DEFAULT_COPILOT_INSTALL_HINT.to_string(),
        }
    }
}

/// Injected sign-in/environment state for `session.credentials_problem` and `connections.credential`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CredentialState {
    pub has_login: bool,
    /// `auth.Store().api_keys()`: saved keys by variable name (nonempty strings).
    pub saved_keys: BTreeMap<String, String>,
    /// `os.environ` values the caller exposes; an empty value counts as unset, like `os.environ.get`.
    pub env: BTreeMap<String, String>,
    /// `auth.google_problem()`: `None` means the Google sign-in looks usable.
    pub google_problem: Option<String>,
    pub copilot: CopilotState,
}

impl CredentialState {
    pub fn auth_state(&self) -> AuthState {
        let mut keys = self.saved_keys.clone();
        for (name, value) in &self.env {
            if !value.is_empty() {
                keys.insert(name.clone(), value.clone());
            }
        }
        AuthState { has_login: self.has_login, api_keys: keys }
    }

    /// `providers.api_key`: environment first (when nonempty), then saved, trimmed; empty is missing.
    pub fn resolved_api_key(&self, name: &str) -> Option<String> {
        let raw = match self.env.get(name) {
            Some(value) if !value.is_empty() => Some(value.as_str()),
            _ => self.saved_keys.get(name).map(String::as_str),
        };
        let trimmed = raw.unwrap_or("").trim();
        (!trimmed.is_empty()).then(|| trimmed.to_string())
    }

    pub fn has_env(&self, name: &str) -> bool {
        self.env.get(name).is_some_and(|value| !value.is_empty())
    }

    pub fn has_saved(&self, name: &str) -> bool {
        self.saved_keys.get(name).is_some_and(|value| !value.is_empty())
    }
}

/// `session.credentials_problem`: why this config has nothing to sign requests with, or `None` when it has
/// (and for services that may need no key).
pub fn credentials_problem(config: &Map<String, Value>, state: &CredentialState) -> Result<Option<String>, String> {
    let name = provided_provider(config);
    let (default_base, default_env) = provider_defaults(&name).ok_or_else(|| {
        format!("unknown provider '{name}'; choose one of openai-responses, openai-chat, anthropic, copilot")
    })?;
    if name == "copilot" {
        if !state.copilot.available {
            return Ok(Some(state.copilot.install_hint.clone()));
        }
        return Ok((!state.copilot.ready)
            .then(|| "Not signed in with GitHub Copilot. Run `freehand login copilot`.".to_string()));
    }
    let mode = auth_mode(config);
    let env = provider_key_env(config, default_base, default_env);
    if mode == "google" {
        return Ok(state.google_problem.clone());
    }
    if mode == "none" || name == "openai-chat" {
        return Ok(None);
    }
    let raw_base = match config.get("api_base").filter(|value| truthy(value)) {
        Some(value) => python_string(value),
        None => default_base.to_string(),
    };
    if raw_base.trim_end_matches('/') != default_base.trim_end_matches('/') {
        return Ok(None);
    }
    if name == RESPONSES && matches!(mode.as_str(), "auto" | "chatgpt") && state.has_login {
        return Ok(None);
    }
    if matches!(mode.as_str(), "auto" | "api_key") && state.resolved_api_key(&env).is_some() {
        return Ok(None);
    }
    if name == "anthropic" {
        let hint = if env == "ANTHROPIC_API_KEY" {
            "ANTHROPIC_API_KEY"
        } else {
            "the configured key variable"
        };
        return Ok(Some(format!(
            "No Anthropic API key. Save one with `freehand login anthropic`, or set {hint}.\n\
(Claude subscriptions cannot be used; Claude models need an API key.)"
        )));
    }
    if mode == "chatgpt" {
        return Ok(Some("Not signed in with ChatGPT. Run `freehand login`.".to_string()));
    }
    let hint = if env == OPENAI_API_KEY_ENV {
        "OPENAI_API_KEY"
    } else {
        "the configured key variable"
    };
    Ok(Some(format!(
        "Not signed in. One of these sets Freehand up:\n  freehand login             sign in with ChatGPT \
(uses your Plus or Pro plan)\n  freehand login openai      save an OpenAI API key (or set {hint})\n  \
freehand login anthropic   save an Anthropic API key and use Claude models"
    )))
}

/// `agent.plan_signs`: whether the ChatGPT sign-in signs this config's calls.
pub fn plan_signs(config: &Map<String, Value>, auth: &AuthState) -> bool {
    if provided_provider(config) != RESPONSES {
        return false;
    }
    let mode = auth_mode(config);
    if mode != "auto" {
        return mode == "chatgpt";
    }
    if api_base_or_default(config).trim_end_matches('/') != OPENAI_API_BASE.trim_end_matches('/') {
        return false;
    }
    if let Some(env) = config.get("api_key_env").filter(|value| truthy(value)) {
        let name = python_string(env);
        if name != OPENAI_API_KEY_ENV && auth.has_api_key(&name) {
            return false;
        }
    }
    auth.has_login
}

/// `agent.supports_persistent`: only OpenAI's own Responses address with the right model and auth.
pub fn supports_persistent(config: &Map<String, Value>, auth: &AuthState) -> bool {
    if provided_provider(config) != RESPONSES {
        return false;
    }
    let model = config.get("model").and_then(Value::as_str).unwrap_or("");
    if !PERSISTENT_MODELS.contains(&model) {
        return false;
    }
    if config.get("gateway").is_some_and(truthy) {
        return false;
    }
    if api_base_or_default(config).trim_end_matches('/') != OPENAI_API_BASE.trim_end_matches('/') {
        return false;
    }
    if !matches!(auth_mode(config).as_str(), "auto" | "api_key") {
        return false;
    }
    !plan_signs(config, auth)
}

fn model_name(config: &Map<String, Value>, model: Option<&str>) -> String {
    match model {
        Some(name) => name.to_string(),
        None => config
            .get("model")
            .filter(|value| truthy(value))
            .map(python_string)
            .unwrap_or_default(),
    }
}

fn config_api_base(config: &Map<String, Value>) -> String {
    match config.get("api_base") {
        Some(Value::String(text)) => text.clone(),
        _ => String::new(),
    }
}

/// `session.model_efforts`: levels the config's service publishes for the model, with `persistent` appended
/// when OpenAI's Responses endpoint supports it. `synced` is the cleaned `models.json` efforts table.
pub fn model_efforts(
    config: &Map<String, Value>,
    model: Option<&str>,
    synced: &EffortTable,
    auth: &AuthState,
) -> Vec<String> {
    let name = model_name(config, model);
    let bundled = model_metadata::bundled_efforts();
    let api_base = config_api_base(config);
    let found = model_metadata::efforts(&[synced, bundled], &api_base, &name);
    let mut levels: Vec<String> = match found {
        Some(levels) => levels,
        None => DEFAULT_EFFORTS.iter().map(|level| (*level).to_string()).collect(),
    };
    let mut with_model = config.clone();
    with_model.insert("model".to_string(), Value::String(name));
    if supports_persistent(&with_model, auth) {
        levels.push("persistent".to_string());
    }
    levels
}

/// `session.fit_effort`: nearest offered fixed level, higher on a tie, never `none` for a fixed level.
pub fn fit_effort(effort: &Value, offered: &[String]) -> Value {
    if offered.is_empty() {
        return effort.clone();
    }
    if let Some(text) = effort.as_str() {
        if offered.iter().any(|item| item == text) {
            return effort.clone();
        }
    }
    let at = effort
        .as_str()
        .and_then(|text| LEVELS.iter().position(|level| *level == text))
        .unwrap_or_else(|| {
            LEVELS
                .iter()
                .position(|level| *level == DEFAULT_REASONING_EFFORT)
                .unwrap_or(3)
        });
    let mut choices: Vec<(usize, &str)> = Vec::new();
    for item in offered {
        if item == "none" || item == "persistent" {
            continue;
        }
        if let Some(index) = LEVELS.iter().position(|level| level == item) {
            choices.push((index, item.as_str()));
        }
    }
    if choices.is_empty() {
        if offered.iter().any(|item| item == "none") {
            return Value::String("none".to_string());
        }
        return effort.clone();
    }
    let best = choices
        .into_iter()
        .min_by_key(|(index, _)| (index.abs_diff(at), Reverse(*index)))
        .map(|(_, level)| level.to_string());
    match best {
        Some(level) => Value::String(level),
        None => effort.clone(),
    }
}

/// `session.model_changes`: explicitly configured model options override connection defaults; an effort the
/// model does not take is fitted to the nearest one it does. `lookup` resolves the catalog context window,
/// as `context_limits.resolve` expects.
pub fn model_changes<F>(
    config: &Map<String, Value>,
    model: &str,
    lookup: F,
    synced: &EffortTable,
    auth: &AuthState,
) -> Map<String, Value>
where
    F: FnOnce(&str) -> Option<u64>,
{
    let mut changed = Map::new();
    if config.get("model_options").is_some_and(truthy) {
        let defaults = config
            .get("model_defaults")
            .filter(|value| truthy(value))
            .and_then(Value::as_object);
        for key in ["max_output_tokens", "image_max_bytes", "request_extra", "service_tier"] {
            let value = defaults.and_then(|map| map.get(key)).cloned().unwrap_or(Value::Null);
            changed.insert(key.to_string(), value);
        }
        let effort = defaults
            .and_then(|map| map.get("reasoning_effort"))
            .cloned()
            .unwrap_or_else(|| json!(DEFAULT_REASONING_EFFORT));
        changed.insert("reasoning_effort".to_string(), effort);
        let options = config
            .get("model_options")
            .and_then(Value::as_object)
            .and_then(|map| map.get(model))
            .filter(|value| truthy(value))
            .and_then(Value::as_object);
        if let Some(options) = options {
            for (key, value) in options {
                if !value.is_null() {
                    changed.insert(key.clone(), value.clone());
                }
            }
        }
    }
    let config_value = Value::Object(config.clone());
    let window = context_limits::resolve(&config_value, model, lookup);
    changed.insert(
        "context_window".to_string(),
        window.map(Value::from).unwrap_or(Value::Null),
    );
    let effort = changed
        .get("reasoning_effort")
        .cloned()
        .or_else(|| config.get("reasoning_effort").cloned())
        .unwrap_or(Value::Null);
    if effort.as_str() == Some("persistent") && config.get("model").and_then(Value::as_str) == Some(model) {
        return changed;
    }
    let mut merged = config.clone();
    for (key, value) in &changed {
        merged.insert(key.clone(), value.clone());
    }
    let offered = model_efforts(&merged, Some(model), synced, auth);
    let fitted = fit_effort(&effort, &offered);
    if fitted != effort {
        changed.insert("reasoning_effort".to_string(), fitted);
    }
    changed
}

/// `session.apply_run_overrides`: apply `--model` / `--effort` overrides to a resumed session's config.
/// A model switch brings its own model changes, but explicit overrides still win afterwards.
pub fn apply_run_overrides<F>(
    config: &mut Map<String, Value>,
    overrides: &Map<String, Value>,
    lookup: F,
    synced: &EffortTable,
    auth: &AuthState,
) where
    F: FnOnce(&str) -> Option<u64>,
{
    if overrides.is_empty() {
        return;
    }
    if let Some(model_value) = overrides.get("model").filter(|value| truthy(value)) {
        let model = python_string(model_value);
        let same = config.get("model").and_then(Value::as_str) == Some(model.as_str());
        if !same {
            let mut merged = config.clone();
            for (key, value) in overrides {
                merged.insert(key.clone(), value.clone());
            }
            let changes = model_changes(&merged, &model, lookup, synced, auth);
            for (key, value) in changes {
                config.insert(key, value);
            }
        }
    }
    for (key, value) in overrides {
        config.insert(key.clone(), value.clone());
    }
}

fn read_models(path: &Path) -> Map<String, Value> {
    let Ok(text) = fs::read_to_string(path) else {
        return Map::new();
    };
    match serde_json::from_str::<Value>(&text) {
        Ok(Value::Object(map)) => map,
        _ => Map::new(),
    }
}

/// `session.models_cache` for a given `$FREEHAND_HOME`: read `models.json` and clean its `efforts` table.
pub fn models_cache_at(home: &Path) -> Map<String, Value> {
    let mut data = read_models(&home.join("models.json"));
    if let Some(efforts) = data.get("efforts").cloned() {
        let cleaned = model_metadata::clean_efforts(&efforts);
        let value = serde_json::to_value(&cleaned).unwrap_or_else(|_| Value::Object(Map::new()));
        data.insert("efforts".to_string(), value);
    }
    data
}

/// `session.synced_efforts`: validated catalog effort levels from `models.json`, or an empty table.
pub fn synced_efforts_at(home: &Path) -> EffortTable {
    let cache = models_cache_at(home);
    match cache.get("efforts") {
        Some(value) => model_metadata::clean_efforts(value),
        None => EffortTable::new(),
    }
}

/// `session.model_efforts` after reading the synced levels from `$FREEHAND_HOME/models.json`.
pub fn model_efforts_at(
    home: &Path,
    config: &Map<String, Value>,
    model: Option<&str>,
    auth: &AuthState,
) -> Vec<String> {
    let synced = synced_efforts_at(home);
    model_efforts(config, model, &synced, auth)
}

/// `agent._model_slug`: strip `@variant`, provider prefix and `:tag` from a model name.
pub fn model_slug(model: &str) -> String {
    let before_at = model.split_once('@').map(|(before, _)| before).unwrap_or(model);
    let last = before_at.rsplit('/').next().unwrap_or("");
    last.split_once(':').map(|(before, _)| before).unwrap_or(last).to_string()
}

/// `agent.base_model`: the model's own name without a gateway or provider prefix, for built-in tables.
pub fn base_model(model: &str) -> String {
    let slug = model_slug(model);
    let low = slug.to_lowercase();
    if PRICING_MODELS.contains(&low.as_str()) {
        return low;
    }
    for family in ["claude-", "gemini-", "deepseek-", "kimi-", "qwen", "glm-", "minimax-", "grok-"] {
        if let Some(index) = low.find(family) {
            return low[index..].to_string();
        }
    }
    let mut best: Option<&str> = None;
    for key in PRICING_MODELS {
        if low.ends_with(&format!("-{key}")) && best.is_none_or(|current| key.len() > current.len()) {
            best = Some(key);
        }
    }
    best.map(str::to_string).unwrap_or(slug)
}

fn builtin_context_window(model: &str) -> Option<u64> {
    CONTEXT_WINDOWS
        .iter()
        .find(|(name, _)| *name == model)
        .map(|(_, window)| *window)
}

fn bundled_context_window(model: &str) -> Option<u64> {
    model_metadata::bundled()
        .get(model)
        .and_then(|entry| entry.get("context_window"))
        .and_then(Value::as_u64)
}

/// `session.context_window` with the models map already loaded: cached entry, built-in table (exact/base/lower),
/// then the bundled snapshot.
pub fn context_window_with(model: &str, known: &Map<String, Value>) -> Option<u64> {
    let cached = model_metadata::clean(known.get(model).unwrap_or(&Value::Null));
    let cached_window = cached.get("context_window").and_then(Value::as_u64).filter(|window| *window > 0);
    let base = base_model(model);
    cached_window
        .or_else(|| builtin_context_window(model))
        .or_else(|| builtin_context_window(&base))
        .or_else(|| builtin_context_window(&base.to_lowercase()))
        .or_else(|| bundled_context_window(model))
        .or_else(|| bundled_context_window(&base))
}

/// `session.context_window`: use the injected models map when given, else read `$FREEHAND_HOME/models.json`.
pub fn context_window_at(home: &Path, model: &str, cache: Option<&Map<String, Value>>) -> Option<u64> {
    if let Some(cache) = cache {
        return context_window_with(model, cache);
    }
    let data = models_cache_at(home);
    let empty = Map::new();
    let known = data.get("models").and_then(Value::as_object).unwrap_or(&empty);
    context_window_with(model, known)
}

/// `session.model_metadata` with the models map already loaded.
pub fn model_metadata_with(model: &str, known: &Map<String, Value>) -> Map<String, Value> {
    let base = base_model(model);
    let mut metadata = model_metadata::lookup(model);
    if metadata.is_empty() {
        metadata = model_metadata::lookup(&base);
    }
    let cached = model_metadata::clean(known.get(model).unwrap_or(&Value::Null));
    for (key, value) in cached {
        metadata.insert(key, value);
    }
    if let Some(window) = context_window_with(model, known) {
        if window > 0 {
            metadata.insert("context_window".to_string(), json!(window));
        }
    }
    model_metadata::clean(&Value::Object(metadata))
}

/// `session.model_metadata`: bundled capabilities merged with the cached models map and context window.
pub fn model_metadata_at(home: &Path, model: &str) -> Map<String, Value> {
    let data = models_cache_at(home);
    let empty = Map::new();
    let known = data.get("models").and_then(Value::as_object).unwrap_or(&empty);
    model_metadata_with(model, known)
}

/// `session.model_changes` with the synced levels and model catalog read from `$FREEHAND_HOME/models.json`.
pub fn model_changes_at(
    home: &Path,
    config: &Map<String, Value>,
    model: &str,
    auth: &AuthState,
) -> Map<String, Value> {
    let data = models_cache_at(home);
    let empty = Map::new();
    let known = data.get("models").and_then(Value::as_object).unwrap_or(&empty);
    let synced = match data.get("efforts") {
        Some(efforts) => model_metadata::clean_efforts(efforts),
        None => EffortTable::new(),
    };
    model_changes(config, model, |name| context_window_with(name, known), &synced, auth)
}

/// `session.apply_run_overrides` with the synced levels and model catalog read from `models.json`.
pub fn apply_run_overrides_at(
    home: &Path,
    config: &mut Map<String, Value>,
    overrides: &Map<String, Value>,
    auth: &AuthState,
) {
    let data = models_cache_at(home);
    let empty = Map::new();
    let known = data.get("models").and_then(Value::as_object).unwrap_or(&empty);
    let synced = match data.get("efforts") {
        Some(efforts) => model_metadata::clean_efforts(efforts),
        None => EffortTable::new(),
    };
    apply_run_overrides(config, overrides, |name| context_window_with(name, known), &synced, auth);
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::collections::BTreeMap;

    fn strings(items: &[&str]) -> Vec<String> {
        items.iter().map(|item| (*item).to_string()).collect()
    }

    fn synced_kimi() -> EffortTable {
        BTreeMap::from([(
            "api.moonshot.ai".to_string(),
            BTreeMap::from([
                ("kimi-k3.1-pro".to_string(), "low high max".to_string()),
                ("kimi-k2.7-code".to_string(), String::new()),
            ]),
        )])
    }

    #[test]
    fn plan_signs_and_supports_persistent_follow_openai_auth_rules() {
        let base = json!({
            "provider": "openai-responses", "api_base": "https://api.openai.com/v1",
            "model": "gpt-6.3-astra", "auth": "auto", "api_key_env": "OPENAI_API_KEY"
        });
        let base = base.as_object().unwrap();
        let no_auth = AuthState::default();
        let logged_in = AuthState { has_login: true, api_keys: BTreeMap::new() };
        assert!(!plan_signs(base, &no_auth));
        assert!(plan_signs(base, &logged_in));
        assert!(supports_persistent(base, &no_auth));
        assert!(!supports_persistent(base, &logged_in));
        // auth "api_key" skips ChatGPT sign-in, so Persistent stays available even when a login exists.
        let mut api_key_mode = base.clone();
        api_key_mode.insert("auth".into(), json!("api_key"));
        assert!(!plan_signs(&api_key_mode, &logged_in));
        assert!(supports_persistent(&api_key_mode, &logged_in));
        // auth "chatgpt" asks for the sign-in outright.
        let mut chatgpt = base.clone();
        chatgpt.insert("auth".into(), json!("chatgpt"));
        assert!(plan_signs(&chatgpt, &no_auth));
        assert!(!supports_persistent(&chatgpt, &no_auth));
        // A custom key variable with a saved key disables the sign-in; without a key it does not.
        let mut custom_key = base.clone();
        custom_key.insert("api_key_env".into(), json!("CUSTOM_KEY"));
        assert!(plan_signs(&custom_key, &logged_in));
        let with_key = AuthState {
            has_login: true,
            api_keys: BTreeMap::from([("CUSTOM_KEY".to_string(), "secret".to_string())]),
        };
        assert!(!plan_signs(&custom_key, &with_key));
        assert!(supports_persistent(&custom_key, &with_key));
        // A custom address, gateway, other provider or other model never gets sign-in or Persistent.
        for (key, value) in [
            ("api_base", json!("https://gateway.example/v1")),
            ("provider", json!("anthropic")),
        ] {
            let mut changed = base.clone();
            changed.insert(key.into(), value);
            assert!(!plan_signs(&changed, &logged_in));
            assert!(!supports_persistent(&changed, &no_auth));
        }
        // plan_signs looks at the provider/address/auth only: a gateway marker or another model still signs in
        // at OpenAI's own address, while Persistent is disabled by either.
        for (key, value) in [
            ("gateway", json!({"api_base": "https://gw.example/v1"})),
            ("model", json!("gpt-6-astra")),
        ] {
            let mut changed = base.clone();
            changed.insert(key.into(), value);
            assert!(plan_signs(&changed, &logged_in));
            assert!(!supports_persistent(&changed, &no_auth));
        }
        let mut trailing = base.clone();
        trailing.insert("api_base".into(), json!("https://api.openai.com/v1///"));
        assert!(supports_persistent(&trailing, &no_auth));
    }

    #[test]
    fn model_efforts_reads_synced_bundled_defaults_and_persistent() {
        let auth = AuthState::default();
        let synced = synced_kimi();
        let mut config = json!({
            "provider": "openai-chat", "api_base": "https://api.moonshot.ai/v1",
            "model": "kimi-k3.1-pro", "reasoning_effort": "high"
        });
        assert_eq!(model_efforts(config.as_object().unwrap(), None, &synced, &auth), strings(&["low", "high", "max"]));
        assert_eq!(
            model_efforts(config.as_object().unwrap(), Some("kimi-k3.1-pro"), &synced, &auth),
            strings(&["low", "high", "max"])
        );
        // Bundled snapshot when nothing was synced; unknown gateway gets every fixed level but "none".
        assert_eq!(
            model_efforts(
                json!({"api_base": "https://api.minimax.io/v1", "model": "MiniMax-M3"}).as_object().unwrap(),
                None,
                &EffortTable::new(),
                &auth
            ),
            strings(&["none", "high"])
        );
        assert_eq!(
            model_efforts(
                json!({"api_base": "http://127.0.0.1:4000/v1", "model": "kimi-k3.1-pro"}).as_object().unwrap(),
                None,
                &EffortTable::new(),
                &auth
            ),
            strings(&["low", "medium", "high", "xhigh", "max"])
        );
        // The OpenAI Responses model supports Persistent at its own address with no ChatGPT sign-in.
        config = json!({
            "provider": "openai-responses", "api_base": "https://api.openai.com/v1",
            "model": "gpt-6.3-astra", "auth": "auto"
        });
        assert_eq!(
            model_efforts(config.as_object().unwrap(), None, &EffortTable::new(), &auth),
            strings(&["low", "medium", "high", "xhigh", "max", "persistent"])
        );
        let mut other = config.as_object().unwrap().clone();
        other.insert("api_base".into(), json!("https://gateway.example/v1"));
        assert_eq!(
            model_efforts(&other, None, &EffortTable::new(), &auth),
            strings(&["low", "medium", "high", "xhigh", "max"])
        );
    }

    #[test]
    fn fit_effort_chooses_nearest_higher_and_never_none_for_fixed_levels() {
        let cases: [(&str, &[&str], &str); 7] = [
            ("medium", &["low", "high", "max"], "high"),
            ("xhigh", &["low", "high", "max"], "max"),
            ("low", &["none", "high"], "high"),
            ("none", &["low", "high", "max"], "low"),
            ("max", &["none", "low", "medium", "high", "xhigh"], "xhigh"),
            ("high", &["low", "high"], "high"),
            ("high", &[], "high"),
        ];
        for (effort, offered, fitted) in cases {
            assert_eq!(fit_effort(&json!(effort), &strings(offered)), json!(fitted), "{effort} {offered:?}");
        }
        assert_eq!(fit_effort(&json!("persistent"), &strings(&["low", "high", "persistent"])), json!("persistent"));
        assert_eq!(fit_effort(&json!("persistent"), &strings(&["none", "low", "high"])), json!("high"));
        assert_eq!(fit_effort(&json!("high"), &strings(&["persistent"])), json!("high"));
        assert_eq!(fit_effort(&json!("high"), &strings(&["persistent", "none"])), json!("none"));
        assert_eq!(fit_effort(&json!(null), &strings(&["low", "high"])), json!("high"));
        assert_eq!(fit_effort(&json!(null), &[]), json!(null));
    }

    #[test]
    fn model_changes_applies_explicit_options_and_refits_effort() {
        let auth = AuthState::default();
        let synced = synced_kimi();
        let mut config = json!({
            "api_base": "https://api.moonshot.ai/v1", "model": "kimi-k3.1-pro", "reasoning_effort": "xhigh"
        });
        let changed = model_changes(config.as_object().unwrap(), "kimi-k3.1-pro", |_| Some(1000), &synced, &auth);
        assert_eq!(changed["context_window"], 1000);
        assert_eq!(changed["reasoning_effort"], "max");
        // When no options are configured, only the context window and a changed fitted effort appear.
        let empty = model_changes(config.as_object().unwrap(), "kimi-k2.7-code", |_| None, &synced, &auth);
        assert_eq!(empty["context_window"], Value::Null);
        assert_eq!(empty.get("reasoning_effort"), None);
        // Empty offered levels leave the effort untouched, so no reasoning_effort key is written.
        config["reasoning_effort"] = json!("high");
        let untouched = model_changes(config.as_object().unwrap(), "kimi-k2.7-code", |_| None, &synced, &auth);
        assert_eq!(untouched.get("reasoning_effort"), None);
        // Explicit model options insert every default key (even null ones) and ignore null option overrides.
        let with_options = json!({
            "model": "m", "model_options": {
                "m": {"max_output_tokens": 123, "service_tier": null, "reasoning_effort": "low"}
            }
        });
        let applied = model_changes(
            with_options.as_object().unwrap(),
            "m",
            |_| Some(777),
            &EffortTable::new(),
            &auth,
        );
        assert_eq!(applied["max_output_tokens"], 123);
        assert_eq!(applied["image_max_bytes"], Value::Null);
        assert_eq!(applied["request_extra"], Value::Null);
        assert_eq!(applied["service_tier"], Value::Null);
        assert_eq!(applied["reasoning_effort"], "low");
        assert_eq!(applied["context_window"], 777);
        // Model defaults supply the base values and options override them; explicit null defaults are kept.
        let defaults = json!({
            "model": "m", "model_defaults": {"reasoning_effort": null, "service_tier": "flex", "context_window": 99},
            "model_options": {"m": {"max_output_tokens": 5}}
        });
        let from_defaults = model_changes(
            defaults.as_object().unwrap(),
            "m",
            |_| Some(777),
            &EffortTable::new(),
            &auth,
        );
        assert_eq!(from_defaults["reasoning_effort"], "high");
        assert_eq!(from_defaults["service_tier"], "flex");
        assert_eq!(from_defaults["context_window"], 99);
        // Same model with explicit persistent effort is not refitted; a model switch is.
        let persistent = json!({
            "provider": "openai-responses", "api_base": "https://api.openai.com/v1",
            "model": "gpt-6.3-astra", "reasoning_effort": "persistent"
        });
        let kept = model_changes(
            persistent.as_object().unwrap(),
            "gpt-6.3-astra",
            |_| Some(1_000_000),
            &EffortTable::new(),
            &auth,
        );
        assert_eq!(kept["context_window"], 1_000_000);
        assert_eq!(kept.get("reasoning_effort"), None);
        let switched = model_changes(
            persistent.as_object().unwrap(),
            "other-model",
            |_| None,
            &EffortTable::new(),
            &auth,
        );
        assert_eq!(switched["reasoning_effort"], "high");
    }

    #[test]
    fn apply_run_overrides_only_refits_inherited_effort_on_model_switch() {
        let auth = AuthState::default();
        let synced = synced_kimi();
        let mut config = json!({
            "api_base": "https://api.moonshot.ai/v1", "model": "old-model", "reasoning_effort": "xhigh"
        });
        let mut map = config.as_object().unwrap().clone();
        apply_run_overrides(&mut map, &Map::new(), |_| None, &synced, &auth);
        assert_eq!(Value::Object(map.clone()), config);

        // Switching models without --effort refits the inherited effort against the new model.
        let overrides = json!({"model": "kimi-k3.1-pro"});
        apply_run_overrides(
            &mut map,
            overrides.as_object().unwrap(),
            |_| Some(1234),
            &synced,
            &auth,
        );
        assert_eq!(map["model"], "kimi-k3.1-pro");
        assert_eq!(map["reasoning_effort"], "max");
        assert_eq!(map["context_window"], 1234);
        config = Value::Object(map);

        // Repeating the saved model keeps explicit settings untouched.
        let mut same = config.as_object().unwrap().clone();
        let explicit = json!({"model": "kimi-k3.1-pro", "reasoning_effort": "medium"});
        apply_run_overrides(&mut same, explicit.as_object().unwrap(), |_| None, &synced, &auth);
        assert_eq!(same["reasoning_effort"], "medium");

        // A model switch with an explicit --effort still ends at that explicit effort.
        let mut switched = json!({"api_base": "https://api.moonshot.ai/v1", "model": "old-model",
                                   "reasoning_effort": "high"})
        .as_object()
        .unwrap()
        .clone();
        let chosen = json!({"model": "kimi-k3.1-pro", "reasoning_effort": "medium"});
        apply_run_overrides(&mut switched, chosen.as_object().unwrap(), |_| None, &synced, &auth);
        assert_eq!(switched["model"], "kimi-k3.1-pro");
        assert_eq!(switched["reasoning_effort"], "medium");
    }

    #[test]
    fn models_cache_cleans_efforts_and_reads_missing_or_broken_files_as_empty() {
        let dir = tempfile::tempdir().unwrap();
        let home = dir.path();
        assert!(models_cache_at(home).is_empty());
        assert!(synced_efforts_at(home).is_empty());
        let path = home.join("models.json");
        fs::write(
            &path,
            r#"{"models":{"m":{}},"efforts":{"api.moonshot.ai":{"kimi-k3.1-pro":"low high max",
                "bad":"loud","n":3},"x":[]},"fetched":1}"#,
        )
        .unwrap();
        let cache = models_cache_at(home);
        assert_eq!(cache["models"]["m"], json!({}));
        assert_eq!(cache["fetched"], 1);
        assert_eq!(cache["efforts"]["api.moonshot.ai"], json!({"kimi-k3.1-pro": "low high max"}));
        assert_eq!(cache["efforts"].get("x"), None);
        let synced = synced_efforts_at(home);
        assert_eq!(
            synced.get("api.moonshot.ai").and_then(|models| models.get("kimi-k3.1-pro")).map(String::as_str),
            Some("low high max")
        );
        let auth = AuthState::default();
        let config = json!({"api_base": "https://api.moonshot.ai/v1", "model": "kimi-k3.1-pro"});
        assert_eq!(
            model_efforts_at(home, config.as_object().unwrap(), None, &auth),
            strings(&["low", "high", "max"])
        );
        fs::write(&path, "{not json").unwrap();
        assert!(models_cache_at(home).is_empty());
        fs::write(&path, "[]").unwrap();
        assert!(models_cache_at(home).is_empty());
    }

    #[test]
    fn model_slug_and_base_model_strip_gateway_prefixes_and_use_pricing_keys() {
        assert_eq!(model_slug("deepseek/deepseek-reasoner"), "deepseek-reasoner");
        assert_eq!(model_slug("kimi-k3@default"), "kimi-k3");
        assert_eq!(model_slug("org/model@2026-01:latest"), "model");
        for (model, base) in [
            ("gpt-6-astra", "gpt-6-astra"),
            ("gw-gpt-6-astra", "gpt-6-astra"),
            ("deepseek/deepseek-reasoner", "deepseek-reasoner"),
            ("my-gateway-claude-opus-5-5", "claude-opus-5-5"),
            ("Qwen3.8-Max", "qwen3.8-max"),
            ("foo-unknown", "foo-unknown"),
            ("my-gpt-oss-120b", "gpt-oss-120b"),
            ("kimi-k3@default", "kimi-k3"),
            ("org/model@2026-01:latest", "model"),
            ("", ""),
        ] {
            assert_eq!(base_model(model), base, "{model}");
        }
    }

    #[test]
    fn context_window_prefers_cache_then_builtin_then_bundled() {
        let empty = Map::new();
        let cached = json!({"gpt-6-astra": {"context_window": 123}});
        assert_eq!(context_window_with("gpt-6-astra", cached.as_object().unwrap()), Some(123));
        assert_eq!(context_window_with("gpt-6-astra", &empty), Some(272_000));
        assert_eq!(context_window_with("gw-gpt-6-astra", &empty), Some(272_000));
        assert_eq!(context_window_with("kimi-k3.1-pro", &empty), Some(1_048_576));
        assert_eq!(context_window_with("MiniMax-M3", &empty), Some(1_000_000));
        assert_eq!(context_window_with("gpt-6.3-astra", &empty), Some(1_000_000));
        assert_eq!(context_window_with("gpt-6-astra@default", &empty), Some(272_000));
        assert_eq!(context_window_with("not-a-model", &empty), None);
        let invalid = json!({"gpt-6.3-astra": {"context_window": 0}});
        assert_eq!(context_window_with("gpt-6.3-astra", invalid.as_object().unwrap()), Some(1_000_000));
        let only_cached = json!({"m": {"context_window": 500}});
        assert_eq!(context_window_with("m", only_cached.as_object().unwrap()), Some(500));

        let dir = tempfile::tempdir().unwrap();
        let home = dir.path();
        assert_eq!(context_window_at(home, "gpt-6-astra", None), Some(272_000));
        fs::write(home.join("models.json"), r#"{"models":{"gpt-6-astra":{"context_window":777}}}"#).unwrap();
        assert_eq!(context_window_at(home, "gpt-6-astra", None), Some(777));
        let injected = json!({"gpt-6-astra": {"context_window": 888}});
        assert_eq!(context_window_at(home, "gpt-6-astra", injected.as_object()), Some(888));
    }

    #[test]
    fn model_metadata_merges_bundled_cache_and_context_window() {
        let empty = Map::new();
        let cached = json!({"gpt-6.3-astra": {
            "context_window": 555, "max_output_tokens": 777, "reasoning": false, "input_modalities": ["text"]
        }});
        let meta = model_metadata_with("gpt-6.3-astra", cached.as_object().unwrap());
        assert_eq!(meta["context_window"], 555);
        assert_eq!(meta["max_output_tokens"], 777);
        assert_eq!(meta["reasoning"], false);
        assert_eq!(meta["input_modalities"], json!(["text"]));

        let fallback = model_metadata_with("gw-deepseek-v4-pro", &empty);
        assert_eq!(fallback["context_window"], 1_048_576);
        assert_eq!(fallback["max_output_tokens"], 8192);
        assert_eq!(fallback["input_modalities"], json!(["text"]));
        assert_eq!(fallback["reasoning"], false);

        let unknown = json!({"not-a-model": {"context_window": 123}});
        let meta = model_metadata_with("not-a-model", unknown.as_object().unwrap());
        assert_eq!(meta, json!({"context_window": 123}).as_object().unwrap().clone());

        let cache_bundled = json!({"gpt-6-astra": {"context_window": 123}});
        let meta = model_metadata_with("gpt-6-astra", cache_bundled.as_object().unwrap());
        assert_eq!(meta["context_window"], 123);
        assert_eq!(meta["max_output_tokens"], 128_000);
        assert_eq!(meta["input_modalities"], json!(["text"]));
        assert_eq!(meta["reasoning"], true);

        let dir = tempfile::tempdir().unwrap();
        let home = dir.path();
        fs::write(
            home.join("models.json"),
            r#"{"models":{"gpt-6.3-astra":{"context_window":555,"max_output_tokens":777}}}"#,
        )
        .unwrap();
        let meta = model_metadata_at(home, "gpt-6.3-astra");
        assert_eq!(meta["context_window"], 555);
        assert_eq!(meta["max_output_tokens"], 777);
        assert_eq!(meta["input_modalities"], json!(["image", "text"]));
        assert_eq!(meta["reasoning"], true);
    }

    #[test]
    fn model_changes_at_reads_catalog_and_synced_efforts_from_models_json() {
        let dir = tempfile::tempdir().unwrap();
        let home = dir.path();
        fs::write(
            home.join("models.json"),
            r#"{"models":{"kimi-k3.1-pro":{"context_window":4321}},
                "efforts":{"api.moonshot.ai":{"kimi-k3.1-pro":"low high max"}}}"#,
        )
        .unwrap();
        let auth = AuthState::default();
        let config = json!({
            "api_base": "https://api.moonshot.ai/v1", "model": "old-model", "reasoning_effort": "xhigh"
        });
        let mut map = config.as_object().unwrap().clone();
        let overrides = json!({"model": "kimi-k3.1-pro"});
        apply_run_overrides_at(home, &mut map, overrides.as_object().unwrap(), &auth);
        assert_eq!(map["model"], "kimi-k3.1-pro");
        assert_eq!(map["context_window"], 4321);
        assert_eq!(map["reasoning_effort"], "max");
        let same = json!({"api_base": "https://api.moonshot.ai/v1", "model": "kimi-k3.1-pro",
                          "reasoning_effort": "low"});
        let changed = model_changes_at(home, same.as_object().unwrap(), "kimi-k3.1-pro", &auth);
        assert_eq!(changed["context_window"], 4321);
        assert_eq!(changed.get("reasoning_effort"), None);
    }
}
