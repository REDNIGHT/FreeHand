//! User settings loading from `session.py`: `settings_path` / `read_settings` / `load_settings` /
//! `unloaded_projects`, including gateway model-provider and compaction validation.

use crate::task_values::task_file_text;
use serde_json::{Map, Value, json};
use std::fs::{self, File, OpenOptions};
use std::io::ErrorKind;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

const MODEL_PROVIDERS_ERROR: &str = "gateway.model_providers must map model IDs or prefixes ending in * to \
openai-responses, openai-chat or anthropic.";
const SAFE_INTEGER_MAX: i64 = 9_007_199_254_740_991;

pub(crate) fn python_truthy(value: Option<&Value>) -> bool {
    match value {
        None | Some(Value::Null) => false,
        Some(Value::Bool(flag)) => *flag,
        Some(Value::Number(number)) => number.as_f64().is_some_and(|value| value != 0.0 && !value.is_nan()),
        Some(Value::String(text)) => !text.is_empty(),
        Some(Value::Array(items)) => !items.is_empty(),
        Some(Value::Object(map)) => !map.is_empty(),
    }
}

fn python_type_name(value: &Value) -> &'static str {
    match value {
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::Number(number) => {
            if number.is_i64() || number.is_u64() {
                "int"
            } else {
                "float"
            }
        }
        Value::String(_) => "str",
        Value::Array(_) => "list",
        Value::Object(_) => "dict",
    }
}

pub fn settings_path(home: &Path) -> PathBuf {
    home.join("config.json")
}

pub(crate) fn validate_model_providers(rules: &Value) -> Result<(), String> {
    let Some(rules) = rules.as_object() else {
        return Err(MODEL_PROVIDERS_ERROR.to_string());
    };
    for (pattern, provider) in rules {
        let valid_pattern = pattern.chars().count() > 0
            && pattern.chars().count() <= 1000
            && pattern.trim() == pattern
            && !has_inner_star(pattern);
        let valid_provider = matches!(provider.as_str(), Some("openai-responses" | "openai-chat" | "anthropic"));
        if !valid_pattern || !valid_provider {
            return Err(MODEL_PROVIDERS_ERROR.to_string());
        }
    }
    Ok(())
}

fn has_inner_star(pattern: &str) -> bool {
    match pattern.rfind('*') {
        Some(index) => index + 1 != pattern.len() || pattern[..index].contains('*'),
        None => false,
    }
}

fn safe_integer(value: &Value) -> Option<i64> {
    match value {
        Value::Number(number) if !number.is_f64() => number.as_i64(),
        _ => None,
    }
}

fn validate_budgets(object: &Map<String, Value>) -> Result<(), String> {
    for key in ["threshold_tokens", "reserve_tokens", "keep_recent_tokens"] {
        let Some(value) = object.get(key) else {
            continue;
        };
        if key == "threshold_tokens" && value.is_null() {
            continue;
        }
        let minimum = if key == "threshold_tokens" { 1 } else { 0 };
        let label = if key == "threshold_tokens" { "positive" } else { "non-negative" };
        let valid = safe_integer(value).is_some_and(|number| number >= minimum && number <= SAFE_INTEGER_MAX);
        if !valid {
            return Err(format!("compaction.{key} must be a {label} safe integer"));
        }
    }
    Ok(())
}

fn validate_compaction_body(value: &Value) -> Result<(), String> {
    let Some(object) = value.as_object() else {
        return Err("compaction must be a JSON object".to_string());
    };
    let allowed = ["enabled", "threshold_tokens", "reserve_tokens", "keep_recent_tokens", "model_overrides"];
    if object.keys().any(|key| !allowed.contains(&key.as_str())) {
        return Err("unknown compaction setting".to_string());
    }
    if let Some(enabled) = object.get("enabled") {
        if !enabled.is_boolean() {
            return Err("compaction.enabled must be true or false".to_string());
        }
    }
    validate_budgets(object)?;
    let empty = Map::new();
    let overrides = match object.get("model_overrides") {
        Some(value) => value
            .as_object()
            .ok_or_else(|| "compaction.model_overrides must be an object".to_string())?,
        None => &empty,
    };
    for (key, entry) in overrides {
        let Some(entry) = entry.as_object() else {
            return Err("compaction.model_overrides uses provider/model keys and object values".to_string());
        };
        if !key.contains('/') {
            return Err("compaction.model_overrides uses provider/model keys and object values".to_string());
        }
        if entry.keys().any(|field| {
            !matches!(field.as_str(), "threshold_tokens" | "reserve_tokens" | "keep_recent_tokens")
        }) {
            return Err("model compaction overrides only accept token budgets".to_string());
        }
        validate_budgets(entry)?;
    }
    Ok(())
}

pub(crate) fn validate_compaction(value: Option<&Value>) -> Result<(), String> {
    let Some(value) = value else {
        return Ok(());
    };
    if value.is_null() {
        return Ok(());
    }
    let Some(object) = value.as_object() else {
        return Err("compaction must be a JSON object".to_string());
    };
    if let Some(percent) = object.get("threshold_percent") {
        let valid = match percent {
            Value::Number(number) => number.as_f64().is_some_and(|value| value > 0.0 && value <= 100.0),
            _ => false,
        };
        if !valid {
            return Err("compaction.threshold_percent must be greater than 0 and at most 100".to_string());
        }
        if object.contains_key("threshold_tokens") {
            return Err("Choose either a percentage or a token threshold".to_string());
        }
        let mut native = object.clone();
        native.remove("threshold_percent");
        return validate_compaction_body(&Value::Object(native));
    }
    validate_compaction_body(value)
}

/// `session.read_settings`: missing file yields `{}`; unreadable, non-JSON, non-object or invalid
/// gateway/compaction settings return the detailed `SettingsError` text.
pub fn read_settings(home: &Path) -> Result<Value, String> {
    let path = settings_path(home);
    let text = match fs::read_to_string(&path) {
        Ok(text) => text,
        Err(error) if error.kind() == ErrorKind::NotFound => return Ok(json!({})),
        Err(error) => return Err(format!("{} cannot be read ({error}).", path.display())),
    };
    let data: Value = match serde_json::from_str(&text) {
        Ok(data) => data,
        Err(error) => {
            let detail = error.to_string();
            let suffix = format!(" at line {} column {}", error.line(), error.column());
            let message = detail.strip_suffix(&suffix).unwrap_or(&detail);
            return Err(format!(
                "{} is not valid JSON (line {}, column {}: {message}). Fix it, or move the file away to start \
from the defaults.",
                path.display(),
                error.line(),
                error.column(),
            ));
        }
    };
    if !data.is_object() {
        return Err(format!(
            "{} must hold a JSON object ({{...}}), not {}. Fix it, or move the file away to start from the defaults.",
            path.display(),
            python_type_name(&data)
        ));
    }
    if let Some(gateway) = data.get("gateway").and_then(Value::as_object) {
        if let Some(rules) = gateway.get("model_providers") {
            validate_model_providers(rules)?;
        }
    }
    validate_compaction(data.get("compaction")).map_err(|error| format!("{}: {error}", path.display()))?;
    Ok(data)
}

/// `session.load_settings`: invalid settings are ignored while a session is open, yielding `{}`.
pub fn load_settings(home: &Path) -> Value {
    read_settings(home).unwrap_or_else(|_| json!({}))
}

/// `session.unloaded_projects`: the `web_projects.unloaded` table or `{}` when absent/falsy.
pub fn unloaded_projects(home: &Path) -> Value {
    let settings = load_settings(home);
    let web = settings
        .get("web_projects")
        .filter(|value| python_truthy(Some(value)))
        .cloned()
        .unwrap_or_else(|| json!({}));
    let Some(web) = web.as_object() else {
        return json!({});
    };
    web.get("unloaded")
        .filter(|value| python_truthy(Some(value)))
        .cloned()
        .unwrap_or_else(|| json!({}))
}

const CHAT_FAMILIES: [&str; 19] = [
    "deepseek", "kimi", "moonshot", "qwen", "qwq", "glm", "chatglm", "minimax", "grok", "gpt-oss", "llama",
    "gemma", "phi", "mistral", "mixtral", "codestral", "devstral", "ministral", "pixtral",
];

fn model_text(value: Option<&Value>) -> String {
    match value {
        None | Some(Value::Null) => "None".to_string(),
        Some(Value::String(text)) => text.clone(),
        Some(Value::Bool(flag)) => if *flag { "True" } else { "False" }.to_string(),
        Some(Value::Number(number)) => number.to_string(),
        Some(value) => value.to_string(),
    }
}

fn matches_chat_family(slug: &str) -> bool {
    let lower = slug.to_ascii_lowercase();
    let bytes = lower.as_bytes();
    for index in 0..bytes.len() {
        let boundary = index == 0 || matches!(bytes[index - 1], b'-' | b'.' | b'_');
        if !boundary {
            continue;
        }
        for family in CHAT_FAMILIES {
            if !bytes[index..].starts_with(family.as_bytes()) {
                continue;
            }
            let end = index + family.len();
            let after = bytes.get(end).copied();
            if after.is_none_or(|byte| matches!(byte, b'-' | b'.' | b'_' | b':') || byte.is_ascii_digit()) {
                return true;
            }
        }
    }
    false
}

/// `session.gateway`: the gateway setting when it is an object with a truthy `api_base`.
pub fn gateway(home: &Path) -> Option<Value> {
    let settings = load_settings(home);
    let gateway = settings.get("gateway")?;
    let object = gateway.as_object()?;
    python_truthy(object.get("api_base")).then(|| gateway.clone())
}

/// `session.gateway_provider`: exact model IDs, then the longest matching `prefix*`, then Claude/Gemini
/// and chat-family defaults.
pub fn gateway_provider(model: &str, gateway: &Value) -> Result<String, String> {
    let gw = gateway.as_object().ok_or_else(|| "gateway must be a JSON object".to_string())?;
    let empty = Map::new();
    let rules = match gw.get("model_providers") {
        Some(value) => value.as_object().ok_or_else(|| MODEL_PROVIDERS_ERROR.to_string())?,
        None => &empty,
    };
    validate_model_providers(&Value::Object(rules.clone()))?;
    if let Some(provider) = rules.get(model) {
        return provider.as_str().map(str::to_string).ok_or_else(|| MODEL_PROVIDERS_ERROR.to_string());
    }
    let mut best: Option<(&str, &Value)> = None;
    for (key, provider) in rules {
        let Some(prefix) = key.strip_suffix('*') else {
            continue;
        };
        if model.starts_with(prefix) && best.is_none_or(|(current, _)| key.len() > current.len()) {
            best = Some((key.as_str(), provider));
        }
    }
    if let Some((_, provider)) = best {
        return provider.as_str().map(str::to_string).ok_or_else(|| MODEL_PROVIDERS_ERROR.to_string());
    }
    let lower = model.to_lowercase();
    if lower.contains("claude-") {
        return Ok("anthropic".to_string());
    }
    let without_account = model.split_once('@').map(|(head, _)| head).unwrap_or(model);
    let slug = without_account.rsplit('/').next().unwrap_or("");
    if lower.contains("gemini-") || matches_chat_family(slug) {
        return Ok("openai-chat".to_string());
    }
    Ok("openai-responses".to_string())
}

/// `session.gateway_route`: provider choice plus protocol-neutral gateway connection fields.
pub fn gateway_route(model: &str, gateway: &Value) -> Result<Value, String> {
    let gw = gateway.as_object().ok_or_else(|| "gateway must be a JSON object".to_string())?;
    let provider = gateway_provider(model, gateway)?;
    let raw_base = gw.get("api_base").ok_or_else(|| "gateway api_base is missing".to_string())?;
    let mut base = model_text(Some(raw_base)).trim_end_matches('/').to_string();
    if provider == "anthropic" {
        match gw.get("anthropic_api_base").filter(|value| python_truthy(Some(value))) {
            Some(value) => {
                return Ok(json!({
                    "provider": provider,
                    "api_base": value,
                    "api_key_env": gw.get("api_key_env").cloned().unwrap_or(Value::Null),
                    "auth": "api_key",
                    "accounts": gw.get("accounts").cloned().unwrap_or(Value::Null),
                }));
            }
            None => base = base.strip_suffix("/v1").unwrap_or(&base).to_string(),
        }
    }
    Ok(json!({
        "provider": provider,
        "api_base": base,
        "api_key_env": gw.get("api_key_env").cloned().unwrap_or(Value::Null),
        "auth": "api_key",
        "accounts": gw.get("accounts").cloned().unwrap_or(Value::Null),
    }))
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ConversationSettings {
    pub changed: bool,
    pub reload_prompt: bool,
}

/// `session.apply_conversation_settings`: overlay boolean conversation preferences into `cfg`; the
/// caller reloads prompts only when `progress_updates` or `request_user_input` changed.
pub fn apply_conversation_settings(home: &Path, cfg: &mut Map<String, Value>) -> ConversationSettings {
    let Ok(Value::Object(settings)) = read_settings(home) else {
        return ConversationSettings { changed: false, reload_prompt: false };
    };
    let defaults = [("progress_updates", true), ("request_user_input", true), ("next_question", false)];
    let mut changed = false;
    let mut reload_prompt = false;
    for (key, default) in defaults {
        let value = settings.get(key).cloned().unwrap_or_else(|| Value::Bool(default));
        if !value.is_boolean() {
            continue;
        }
        if cfg.get(key) != Some(&value) {
            cfg.insert(key.to_string(), value);
            changed = true;
            if key == "progress_updates" || key == "request_user_input" {
                reload_prompt = true;
            }
        }
    }
    ConversationSettings { changed, reload_prompt }
}

static NEXT_TMP: AtomicU64 = AtomicU64::new(0);

pub(crate) struct SettingsLock {
    file: File,
}

impl Drop for SettingsLock {
    fn drop(&mut self) {
        let _ = self.file.unlock();
    }
}

pub(crate) fn lock_settings(home: &Path) -> Result<SettingsLock, String> {
    fs::create_dir_all(home).map_err(|error| error.to_string())?;
    let file = OpenOptions::new()
        .read(true)
        .append(true)
        .create(true)
        .open(home.join("config.lock"))
        .map_err(|error| error.to_string())?;
    file.lock().map_err(|error| error.to_string())?;
    Ok(SettingsLock { file })
}

/// `session._atomic_write_json`: write a temporary sibling and replace the target atomically,
/// removing the temporary file when writing or replacing fails.
pub fn atomic_write_json(path: &Path, data: &Value) -> Result<(), String> {
    let Some(parent) = path.parent() else {
        return Err(format!("{} has no parent directory", path.display()));
    };
    fs::create_dir_all(parent).map_err(|error| error.to_string())?;
    let filename = path.file_name().and_then(|name| name.to_str()).unwrap_or("config.json");
    let serial = NEXT_TMP.fetch_add(1, Ordering::Relaxed);
    let tmp = parent.join(format!(".{filename}.{}.{:06x}.tmp", std::process::id(), serial & 0xff_ffff));
    let result = fs::write(&tmp, task_file_text(data)).and_then(|_| fs::rename(&tmp, path));
    if result.is_err() {
        let _ = fs::remove_file(&tmp);
    }
    result.map_err(|error| error.to_string())
}

/// `session.write_settings`: write `config.json` through a temporary file so an interrupted
/// write leaves the old settings in place.
pub fn write_settings(home: &Path, data: &Value) -> Result<(), String> {
    atomic_write_json(&settings_path(home), data)
}

pub(crate) const CONNECTION_SETTINGS: [&str; 13] = [
    "provider",
    "gateway",
    "reasoning_effort",
    "model",
    "api_base",
    "auth",
    "api_key_env",
    "request_extra",
    "context_window",
    "max_output_tokens",
    "image_max_bytes",
    "model_options",
    "service_tier",
];

/// `session.PROVIDER_SETTINGS`: provider fields dropped from top-level settings on a provider switch.
pub(crate) const PROVIDER_SETTINGS: [&str; 10] = [
    "model",
    "api_base",
    "auth",
    "api_key_env",
    "request_extra",
    "context_window",
    "max_output_tokens",
    "image_max_bytes",
    "model_options",
    "service_tier",
];

/// `session.sync_connection`: keep the active connection profile's `config` in step with the
/// provider settings stored at the top level.
pub fn sync_connection(data: &mut Map<String, Value>) {
    let Some(cid) = data.get("active_connection").and_then(Value::as_str).filter(|id| !id.is_empty()) else {
        return;
    };
    let cid = cid.to_string();
    let Some(profiles) = data.get("connections").and_then(Value::as_object) else {
        return;
    };
    if !profiles.get(&cid).is_some_and(Value::is_object) {
        return;
    }
    let mut config = Map::new();
    for key in CONNECTION_SETTINGS {
        if let Some(value) = data.get(key) {
            config.insert(key.to_string(), value.clone());
        }
    }
    if let Some(profile) = data
        .get_mut("connections")
        .and_then(Value::as_object_mut)
        .and_then(|profiles| profiles.get_mut(&cid))
        .and_then(Value::as_object_mut)
    {
        profile.insert("config".to_string(), Value::Object(config));
    }
}

/// `session.save_setting`: under the shared `config.lock`, read the settings, set one key, sync
/// the active connection profile and write atomically. An unreadable/invalid file is left alone.
pub fn save_setting(home: &Path, key: &str, value: Value) -> Result<(), String> {
    let _lock = lock_settings(home)?;
    let settings = read_settings(home)?;
    let Value::Object(mut data) = settings else {
        return Err(format!("{} must hold a JSON object", settings_path(home).display()));
    };
    data.insert(key.to_string(), value);
    sync_connection(&mut data);
    write_settings(home, &Value::Object(data))
}


fn lexical_absolute(path: &Path) -> PathBuf {
    let joined = if path.is_absolute() {
        path.to_path_buf()
    } else {
        std::env::current_dir().map(|cwd| cwd.join(path)).unwrap_or_else(|_| path.to_path_buf())
    };
    let mut out = PathBuf::new();
    for component in joined.components() {
        match component {
            std::path::Component::CurDir => {}
            std::path::Component::ParentDir => {
                out.pop();
            }
            other => out.push(other.as_os_str()),
        }
    }
    out
}

/// `Path.resolve(strict=False)`: follow links in the existing prefix and normalize the rest.
fn resolve_path(path: &Path) -> PathBuf {
    let absolute = lexical_absolute(path);
    let mut resolved = PathBuf::new();
    let mut missing = false;
    for component in absolute.components() {
        match component {
            std::path::Component::Prefix(_) | std::path::Component::RootDir => {
                resolved.push(component.as_os_str());
            }
            std::path::Component::CurDir => {}
            std::path::Component::ParentDir => {
                resolved.pop();
            }
            std::path::Component::Normal(part) => {
                let candidate = resolved.join(part);
                if !missing
                    && let Ok(real) = fs::canonicalize(&candidate)
                {
                    resolved = real;
                    continue;
                }
                if !missing {
                    missing = true;
                }
                resolved.push(part);
            }
        }
    }
    resolved
}

/// `session.additional_directories` with settings supplied explicitly.
pub fn additional_directories_with(settings: &Value, project: &Path) -> Vec<PathBuf> {
    let saved = settings.get("additional_directories").and_then(Value::as_object);
    let Some(entries) = saved
        .and_then(|saved| saved.get(&resolve_path(project).to_string_lossy().to_string()))
        .and_then(Value::as_array)
    else {
        return Vec::new();
    };
    let mut paths: Vec<PathBuf> = Vec::new();
    for value in entries {
        let Some(text) = value.as_str() else {
            continue;
        };
        let path = PathBuf::from(text);
        if path.is_absolute() && !paths.contains(&path) {
            paths.push(path);
        }
    }
    paths
}

/// `session.additional_directories`: folders added for completion under this project, including missing ones.
pub fn additional_directories(home: &Path, project: &Path) -> Vec<PathBuf> {
    additional_directories_with(&load_settings(home), project)
}

fn home_dir() -> Result<PathBuf, String> {
    std::env::var_os("HOME")
        .or_else(|| std::env::var_os("USERPROFILE"))
        .map(PathBuf::from)
        .ok_or_else(|| "Could not determine home directory.".to_string())
}

fn local_path_with_home(raw: &str, home: &Path) -> Result<PathBuf, String> {
    if !raw.starts_with('~') {
        return Ok(PathBuf::from(raw));
    }
    if raw == "~" {
        return Ok(home.to_path_buf());
    }
    let own_prefix = raw.starts_with("~/") || (cfg!(windows) && raw.starts_with("~\\"));
    if !own_prefix {
        return Err("Use ~ for only your own home directory, or give an explicit path.".to_string());
    }
    let tail = raw[1..].trim_start_matches(|ch| ch == '/' || (cfg!(windows) && ch == '\\'));
    if tail.is_empty() {
        return Ok(home.to_path_buf());
    }
    Ok(home.join(tail))
}

/// `session.local_path`: expand only the current user's home (`~` or `~/...`).
pub fn local_path(raw: &str) -> Result<PathBuf, String> {
    local_path_with_home(raw, &home_dir()?)
}

fn unquote_folder(raw: &str) -> &str {
    let trimmed = raw.trim();
    let chars: Vec<char> = trimmed.chars().collect();
    if chars.len() >= 2 && chars[0] == chars[chars.len() - 1] && (chars[0] == '\'' || chars[0] == '"') {
        let width = chars[0].len_utf8();
        return &trimmed[width..trimmed.len() - width];
    }
    trimmed
}

/// `session.set_additional_directory`: under the settings lock, resolve one folder relative to `cwd`,
/// add or remove it for `project`, and return this project's saved folders.
pub fn set_additional_directory(
    home: &Path,
    project: &Path,
    cwd: &Path,
    raw: &str,
    remove: bool,
) -> Result<Vec<PathBuf>, String> {
    let raw = unquote_folder(raw);
    if raw.is_empty() {
        return Err("Which folder?".to_string());
    }
    let local = local_path(raw).map_err(|error| format!("Cannot resolve {raw}: {error}"))?;
    let path = lexical_absolute(&cwd.join(local));
    let target = resolve_path(&path);
    let project_resolved = resolve_path(project);
    if !remove {
        if !target.is_dir() {
            return Err(format!("{} is not a folder.", target.display()));
        }
        if target == project_resolved {
            return Err("That is already the project folder.".to_string());
        }
    }
    let _lock = lock_settings(home)?;
    let Value::Object(mut data) = read_settings(home)? else {
        return Err(format!("{} must hold a JSON object", settings_path(home).display()));
    };
    let mut saved = data
        .get("additional_directories")
        .and_then(Value::as_object)
        .cloned()
        .unwrap_or_default();
    let mut paths = additional_directories_with(&Value::Object(data.clone()), project);
    if remove {
        let entry = if paths.contains(&path) { path.clone() } else { target.clone() };
        if let Some(index) = paths.iter().position(|candidate| *candidate == entry) {
            paths.remove(index);
        }
    } else if !paths.contains(&target) {
        paths.push(target.clone());
    }
    let key = project_resolved.to_string_lossy().to_string();
    if paths.is_empty() {
        saved.remove(&key);
    } else {
        let values: Vec<Value> = paths.iter().map(|entry| json!(entry.to_string_lossy())).collect();
        saved.insert(key, Value::Array(values));
    }
    data.insert("additional_directories".to_string(), Value::Object(saved));
    write_settings(home, &Value::Object(data))?;
    Ok(paths)
}

/// `session.file_search_roots`: the working folder first, then saved real folders (not links or missing).
pub fn file_search_roots(home: &Path, cwd: &Path, project: Option<&Path>) -> Vec<PathBuf> {
    let mut roots = vec![cwd.to_path_buf()];
    let Some(project) = project else {
        return roots;
    };
    for path in additional_directories(home, project) {
        if roots.contains(&path) {
            continue;
        }
        if path.is_dir() && resolve_path(&path) == path {
            roots.push(path);
        }
    }
    roots
}

pub(crate) fn python_string(value: &Value) -> String {
    match value {
        Value::Null => "None".to_string(),
        Value::Bool(flag) => if *flag { "True" } else { "False" }.to_string(),
        Value::Number(number) => number.to_string(),
        Value::String(text) => text.clone(),
        other => other.to_string(),
    }
}

pub(crate) fn provider_defaults(name: &str) -> Option<(&'static str, &'static str)> {
    match name {
        "openai-responses" => Some(("https://api.openai.com/v1", "OPENAI_API_KEY")),
        "anthropic" => Some(("https://api.anthropic.com", "ANTHROPIC_API_KEY")),
        "openai-chat" => Some(("", "OPENAI_API_KEY")),
        "copilot" => Some(("https://api.githubcopilot.com", "COPILOT_GITHUB_TOKEN")),
        _ => None,
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ConnectionIdentity {
    pub provider: String,
    pub api_base: String,
    pub key_env: String,
    pub auth: String,
    pub gateway: Value,
}

/// `connections.identity`: the fields that tell one connection from another (defaults resolved).
pub fn connection_identity(config: &Map<String, Value>) -> Result<ConnectionIdentity, String> {
    let provider = match config.get("provider").filter(|value| python_truthy(Some(value))) {
        None => "openai-responses".to_string(),
        Some(Value::String(name)) => name.clone(),
        Some(other) => return Err(format!("unknown provider {}", python_string(other))),
    };
    let (default_base, default_env) = provider_defaults(&provider)
        .ok_or_else(|| format!("unknown provider '{provider}'; choose one of openai-responses, openai-chat, \
anthropic, copilot"))?;
    let own = default_base.trim_end_matches('/');
    let raw_base = match config.get("api_base").filter(|value| python_truthy(Some(value))) {
        Some(value) => python_string(value),
        None => default_base.to_string(),
    };
    let base = raw_base.trim_end_matches('/').to_string();
    let key_env = match config.get("api_key_env").filter(|value| python_truthy(Some(value))) {
        Some(value) => python_string(value),
        None if !own.is_empty() && base == own => default_env.to_string(),
        None => String::new(),
    };
    let mut mode = match config.get("auth").filter(|value| python_truthy(Some(value))) {
        Some(value) => python_string(value),
        None => "auto".to_string(),
    };
    if mode == "auto" && (provider != "openai-responses" || base != own) {
        mode = "api_key".to_string();
    }
    let gateway = config.get("gateway").cloned().unwrap_or(Value::Null);
    Ok(ConnectionIdentity { provider, api_base: base, key_env, auth: mode, gateway })
}

fn optional_none(value: Option<&Value>) -> Option<&Value> {
    value.filter(|value| !value.is_null())
}

/// `session.save_session_setting`: a setting written by an older connection or a different credential
/// must not overwrite the current new-session default.
pub fn save_session_setting(
    home: &Path,
    config: &Map<String, Value>,
    key: &str,
    value: Value,
) -> Result<(), String> {
    let _lock = lock_settings(home)?;
    let Value::Object(mut data) = read_settings(home)? else {
        return Err(format!("{} must hold a JSON object", settings_path(home).display()));
    };
    if python_truthy(data.get("active_connection")) {
        let active = data.get("active_connection").cloned().unwrap_or(Value::Null);
        let connection = config.get("connection_id").cloned().unwrap_or(Value::Null);
        if connection != active {
            return Ok(());
        }
    }
    if optional_none(config.get("gateway")) != optional_none(data.get("gateway")) {
        return Ok(());
    }
    if !python_truthy(config.get("gateway")) && connection_identity(config)? != connection_identity(&data)? {
        return Ok(());
    }
    data.insert(key.to_string(), value);
    sync_connection(&mut data);
    write_settings(home, &Value::Object(data))
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::tempdir;

    fn write_raw_settings(home: &Path, value: Value) {
        fs::write(settings_path(home), serde_json::to_string(&value).unwrap()).unwrap();
    }

    #[test]
    fn missing_invalid_and_non_object_settings_follow_python_errors() {
        let dir = tempdir().unwrap();
        assert_eq!(read_settings(dir.path()).unwrap(), json!({}));
        fs::write(settings_path(dir.path()), b"{broken").unwrap();
        let error = read_settings(dir.path()).unwrap_err();
        let prefix = format!("{} is not valid JSON (line 1, column 2: ", settings_path(dir.path()).display());
        assert!(error.starts_with(&prefix));
        assert!(error.ends_with("). Fix it, or move the file away to start from the defaults."));
        let shapes = [("[]", "list"), ("\"x\"", "str"), ("true", "bool"), ("1.5", "float"), ("null", "NoneType")];
        for (text, type_name) in shapes {
            fs::write(settings_path(dir.path()), text).unwrap();
            let error = read_settings(dir.path()).unwrap_err();
            let expected = format!(
                "{} must hold a JSON object ({{...}}), not {type_name}. Fix it, or move the file away to start \
from the defaults.",
                settings_path(dir.path()).display()
            );
            assert_eq!(error, expected);
        }
        assert_eq!(load_settings(dir.path()), json!({}));
        assert_eq!(unloaded_projects(dir.path()), json!({}));
    }

    #[test]
    fn gateway_model_providers_validate_patterns_providers_and_shapes() {
        let dir = tempdir().unwrap();
        let good = json!({"gateway": {"model_providers": {"gpt-*": "openai-chat", "claude": "anthropic",
                                                           "*": "openai-responses"}}});
        write_raw_settings(dir.path(), good.clone());
        assert_eq!(read_settings(dir.path()).unwrap(), good);
        for bad in [
            json!({"gateway": {"model_providers": []}}),
            json!({"gateway": {"model_providers": {"gpt*": "other"}}}),
            json!({"gateway": {"model_providers": {"g*pt": "openai-chat"}}}),
            json!({"gateway": {"model_providers": {"gpt**": "openai-chat"}}}),
            json!({"gateway": {"model_providers": {" gpt": "openai-chat"}}}),
            json!({"gateway": {"model_providers": {"": "openai-chat"}}}),
            json!({"gateway": {"model_providers": {"gpt": true}}}),
            json!({"gateway": {"model_providers": {format!("{}x", "a".repeat(1000)): "anthropic"}}}),
        ] {
            write_raw_settings(dir.path(), bad);
            assert_eq!(read_settings(dir.path()).unwrap_err(), MODEL_PROVIDERS_ERROR);
        }
        let ignored = json!({"gateway": null, "compaction": null});
        write_raw_settings(dir.path(), ignored.clone());
        assert_eq!(read_settings(dir.path()).unwrap(), ignored);
    }

    #[test]
    fn compaction_percentage_tokens_overrides_and_errors_match_python() {
        let dir = tempdir().unwrap();
        for good in [
            json!({"compaction": null}),
            json!({"compaction": {"threshold_percent": 50.5}}),
            json!({"compaction": {"threshold_percent": 50, "reserve_tokens": 0, "model_overrides": {}}}),
            json!({"compaction": {"enabled": false, "threshold_tokens": null, "reserve_tokens": 0,
                                  "keep_recent_tokens": 20, "model_overrides": {"a/b": {"threshold_tokens": 5}}}}),
        ] {
            write_raw_settings(dir.path(), good.clone());
            assert_eq!(read_settings(dir.path()).unwrap(), good);
        }
        let errors = [
            (json!({"compaction": []}), "compaction must be a JSON object"),
            (json!({"compaction": {"x": 1}}), "unknown compaction setting"),
            (json!({"compaction": {"enabled": 1}}), "compaction.enabled must be true or false"),
            (json!({"compaction": {"threshold_tokens": 0}}),
             "compaction.threshold_tokens must be a positive safe integer"),
            (json!({"compaction": {"reserve_tokens": -1}}),
             "compaction.reserve_tokens must be a non-negative safe integer"),
            (json!({"compaction": {"keep_recent_tokens": 1.0}}),
             "compaction.keep_recent_tokens must be a non-negative safe integer"),
            (json!({"compaction": {"reserve_tokens": SAFE_INTEGER_MAX + 1}}),
             "compaction.reserve_tokens must be a non-negative safe integer"),
            (json!({"compaction": {"threshold_percent": 0}}),
             "compaction.threshold_percent must be greater than 0 and at most 100"),
            (json!({"compaction": {"threshold_percent": true}}),
             "compaction.threshold_percent must be greater than 0 and at most 100"),
            (json!({"compaction": {"threshold_percent": "50"}}),
             "compaction.threshold_percent must be greater than 0 and at most 100"),
            (json!({"compaction": {"threshold_percent": 100.1}}),
             "compaction.threshold_percent must be greater than 0 and at most 100"),
            (json!({"compaction": {"threshold_percent": 50, "threshold_tokens": null}}),
             "Choose either a percentage or a token threshold"),
            (json!({"compaction": {"model_overrides": []}}), "compaction.model_overrides must be an object"),
            (json!({"compaction": {"model_overrides": {"bad": {}}}}),
             "compaction.model_overrides uses provider/model keys and object values"),
            (json!({"compaction": {"model_overrides": {"a/b": []}}}),
             "compaction.model_overrides uses provider/model keys and object values"),
            (json!({"compaction": {"model_overrides": {"a/b": {"x": 1}}}}),
             "model compaction overrides only accept token budgets"),
            (json!({"compaction": {"model_overrides": {"a/b": {"reserve_tokens": -1}}}}),
             "compaction.reserve_tokens must be a non-negative safe integer"),
        ];
        for (value, message) in errors {
            write_raw_settings(dir.path(), value);
            let error = read_settings(dir.path()).unwrap_err();
            assert_eq!(error, format!("{}: {message}", settings_path(dir.path()).display()));
        }
        write_raw_settings(dir.path(), json!({"compaction": {"x": 1}, "web_projects": {"unloaded": {"/a": 1}}}));
        assert_eq!(load_settings(dir.path()), json!({}));
        assert_eq!(unloaded_projects(dir.path()), json!({}));
    }

    #[test]
    fn gateway_provider_prefers_overrides_and_matches_chat_families() {
        let presets = [
            "gemini-4-neon", "deepseek-v4-pro", "kimi-k3.1-pro", "qwen3.8-max", "glm-5.3", "minimax-m3",
            "grok-4.7", "openai/gpt-oss-120b", "mistral-large-4",
        ];
        for model in presets {
            let gw = json!({});
            assert_eq!(gateway_provider(&format!("gw-prod-{model}"), &gw).unwrap(), "openai-chat");
        }
        let families = [
            "vendor/DeepSeek-R1", "gw-Qwen3-Coder", "team/GLM-5", "gw-MiniMax-M4", "meta-llama/Llama-3.3-70B",
            "llama3.2:latest", "google/gemma-3-27b-it", "mistralai/Codestral-2501", "gw-devstral-2512",
            "mixtral-8x7b", "moonshot-v1-8k", "qwq-32b", "microsoft/Phi-4", "openai/gpt-oss-20b",
        ];
        for model in families {
            let gw = json!({});
            assert_eq!(gateway_provider(model, &gw).unwrap(), "openai-chat");
            let override_gw = json!({"model_providers": {model: "openai-responses"}});
            assert_eq!(gateway_provider(model, &override_gw).unwrap(), "openai-responses");
        }
        let unknown = [
            "gw-gpt-6.3-astra", "openai/o3", "notqwen3", "gw-llamatic", "ophi-4", "deepseek-team/gpt-6",
            "private@team-minimax", "gw-unlisted",
        ];
        for model in unknown {
            assert_eq!(gateway_provider(model, &json!({})).unwrap(), "openai-responses");
        }
        let gw = json!({
            "api_base": "https://gateway.example/v1/",
            "anthropic_api_base": "https://messages.example",
            "model_providers": {"gw-*": "openai-chat", "gw-private-*": "anthropic",
                                "gw-private-kimi-k3": "openai-responses"}
        });
        let cases = [
            ("gw-claude-custom", "openai-chat", "https://gateway.example/v1"),
            ("gw-private-a", "anthropic", "https://messages.example"),
            ("gw-private-kimi-k3", "openai-responses", "https://gateway.example/v1"),
            ("unlisted", "openai-responses", "https://gateway.example/v1"),
        ];
        for (model, provider, base) in cases {
            let route = gateway_route(model, &gw).unwrap();
            assert_eq!(route["provider"], provider);
            assert_eq!(route["api_base"], base);
            assert_eq!(route["auth"], "api_key");
        }
        let wildcard = json!({"api_base": "https://gateway.example/v1/",
                              "model_providers": {"*": "openai-chat"}});
        assert_eq!(gateway_route("unlisted", &wildcard).unwrap()["provider"], "openai-chat");
        let anthropic_base = json!({"api_base": "https://gateway.example/v1/", "api_key_env": "GW_KEY",
                                    "accounts": {"gw-": "team-a"}});
        let route = gateway_route("claude-opus", &anthropic_base).unwrap();
        assert_eq!(route["provider"], "anthropic");
        assert_eq!(route["api_base"], "https://gateway.example");
        assert_eq!(route["api_key_env"], "GW_KEY");
        assert_eq!(route["accounts"], json!({"gw-": "team-a"}));
        for rules in [json!([]), json!({"": "openai-chat"}), json!({"a*b": "anthropic"}),
                      json!({"x": "copilot"}), json!({"x": {}})] {
            let bad = json!({"api_base": "https://gateway.example/v1", "model_providers": rules});
            assert_eq!(gateway_route("x", &bad).unwrap_err(), MODEL_PROVIDERS_ERROR);
        }
    }

    #[test]
    fn gateway_and_conversation_settings_overlay_boolean_preferences() {
        let dir = tempdir().unwrap();
        assert_eq!(gateway(dir.path()), None);
        write_raw_settings(dir.path(), json!({"gateway": "text"}));
        assert_eq!(gateway(dir.path()), None);
        write_raw_settings(dir.path(), json!({"gateway": {"api_base": ""}}));
        assert_eq!(gateway(dir.path()), None);
        let gw = json!({"gateway": {"api_base": "https://gw.example/v1", "api_key_env": "K"}});
        write_raw_settings(dir.path(), gw.clone());
        assert_eq!(gateway(dir.path()), gw.get("gateway").cloned());

        let mut cfg = Map::new();
        cfg.insert("progress_updates".to_string(), json!(true));
        cfg.insert("request_user_input".to_string(), json!(false));
        cfg.insert("next_question".to_string(), json!(0));
        cfg.insert("keep".to_string(), json!("x"));
        write_raw_settings(dir.path(), json!({"progress_updates": false, "request_user_input": "no",
                                          "next_question": true}));
        let result = apply_conversation_settings(dir.path(), &mut cfg);
        assert_eq!(result, ConversationSettings { changed: true, reload_prompt: true });
        assert_eq!(cfg["progress_updates"], false);
        assert_eq!(cfg["request_user_input"], false);
        assert_eq!(cfg["next_question"], true);
        assert_eq!(cfg["keep"], "x");
        let result = apply_conversation_settings(dir.path(), &mut cfg);
        assert_eq!(result, ConversationSettings { changed: false, reload_prompt: false });

        cfg.insert("progress_updates".to_string(), json!(1));
        cfg.remove("next_question");
        write_raw_settings(dir.path(), json!({"progress_updates": true, "next_question": false}));
        let result = apply_conversation_settings(dir.path(), &mut cfg);
        assert_eq!(result, ConversationSettings { changed: true, reload_prompt: true });
        assert_eq!(cfg["progress_updates"], true);
        assert_eq!(cfg["next_question"], false);
        assert_eq!(cfg["request_user_input"], true);

        let mut only_next = Map::new();
        only_next.insert("progress_updates".to_string(), json!(true));
        only_next.insert("request_user_input".to_string(), json!(true));
        write_raw_settings(dir.path(), json!({"next_question": true}));
        let result = apply_conversation_settings(dir.path(), &mut only_next);
        assert_eq!(result, ConversationSettings { changed: true, reload_prompt: false });
        assert_eq!(only_next["next_question"], true);
        assert_eq!(only_next["progress_updates"], true);
        assert_eq!(only_next["request_user_input"], true);

        let mut untouched = Map::new();
        untouched.insert("progress_updates".to_string(), json!(true));
        fs::write(settings_path(dir.path()), b"{broken").unwrap();
        let result = apply_conversation_settings(dir.path(), &mut untouched);
        assert_eq!(result, ConversationSettings { changed: false, reload_prompt: false });
        assert_eq!(untouched["progress_updates"], true);
    }

    #[test]
    fn unloaded_projects_preserves_python_falsy_and_truthy_shapes() {
        let dir = tempdir().unwrap();
        for (value, expected) in [
            (json!({"web_projects": {"unloaded": {"/a": 1.5, "/b": 0}}}), json!({"/a": 1.5, "/b": 0})),
            (json!({"web_projects": null}), json!({})),
            (json!({"web_projects": {"unloaded": null}}), json!({})),
            (json!({"web_projects": {"unloaded": []}}), json!({})),
            (json!({"web_projects": {"unloaded": ["/a"]}}), json!(["/a"])),
            (json!({"web_projects": []}), json!({})),
        ] {
            write_raw_settings(dir.path(), value);
            assert_eq!(unloaded_projects(dir.path()), expected);
        }
    }

    #[test]
    fn write_settings_uses_indent_one_json_and_leaves_no_temp_files() {
        let dir = tempdir().unwrap();
        let home = dir.path().join("nested/home");
        let data = json!({"值": "中文", "z": [1, 2], "empty": {}});
        write_settings(&home, &data).unwrap();
        let text = fs::read_to_string(settings_path(&home)).unwrap();
        assert_eq!(text, task_file_text(&data));
        assert_eq!(text, "{\n \"empty\": {},\n \"z\": [\n  1,\n  2\n ],\n \"值\": \"中文\"\n}\n");
        assert_eq!(read_settings(&home).unwrap(), data);
        let leftover: Vec<_> = fs::read_dir(&home)
            .unwrap()
            .map(|entry| entry.unwrap().file_name().into_string().unwrap())
            .filter(|name| name.ends_with(".tmp"))
            .collect();
        assert!(leftover.is_empty());
        write_settings(&home, &json!({"ok": true})).unwrap();
        assert_eq!(read_settings(&home).unwrap(), json!({"ok": true}));
    }

    #[test]
    fn sync_connection_updates_only_the_active_profile_config_subset() {
        let mut data = json!({
            "active_connection": "work",
            "provider": "anthropic",
            "model": "claude-opus-5-5",
            "gateway": null,
            "api_key_env": "ANTHROPIC_API_KEY",
            "web_theme": "dark",
            "compaction": {"enabled": true},
            "connections": {
                "work": {"label": "Work", "config": {"stale": true}, "extra": 1},
                "other": {"config": {"keep": true}},
            },
        })
        .as_object()
        .unwrap()
        .clone();
        sync_connection(&mut data);
        assert_eq!(
            data["connections"]["work"]["config"],
            json!({"api_key_env": "ANTHROPIC_API_KEY", "gateway": null, "model": "claude-opus-5-5",
                   "provider": "anthropic"})
        );
        assert_eq!(data["connections"]["work"]["label"], "Work");
        assert_eq!(data["connections"]["work"]["extra"], 1);
        assert_eq!(data["connections"]["other"]["config"], json!({"keep": true}));

        for value in [
            json!({"active_connection": "", "provider": "x", "connections": {"a": {"config": {}}}}),
            json!({"active_connection": "missing", "provider": "x", "connections": {"a": {"config": {}}}}),
            json!({"active_connection": "a", "provider": "x", "connections": []}),
            json!({"active_connection": "a", "provider": "x", "connections": {"a": "not-an-object"}}),
            json!({"active_connection": 1, "provider": "x", "connections": {"1": {"config": {}}}}),
        ] {
            let mut object = value.as_object().unwrap().clone();
            let before = Value::Object(object.clone());
            sync_connection(&mut object);
            assert_eq!(Value::Object(object), before);
        }
    }

    #[test]
    fn save_setting_locks_syncs_and_refuses_to_overwrite_bad_settings() {
        let dir = tempdir().unwrap();
        let home = dir.path().join("fresh/home");
        save_setting(&home, "model", json!("claude-opus-5-5")).unwrap();
        assert_eq!(read_settings(&home).unwrap(), json!({"model": "claude-opus-5-5"}));
        assert!(home.join("config.lock").exists());

        write_raw_settings(
            &home,
            json!({
                "active_connection": "work",
                "connections": {"work": {"label": "Work", "config": {"stale": true}}},
                "provider": "anthropic",
                "gateway": null,
                "web_theme": "dark",
            }),
        );
        save_setting(&home, "model", json!("claude-sonnet-5")).unwrap();
        let saved = read_settings(&home).unwrap();
        assert_eq!(saved["model"], "claude-sonnet-5");
        assert_eq!(saved["web_theme"], "dark");
        assert_eq!(saved["connections"]["work"]["label"], "Work");
        assert_eq!(
            saved["connections"]["work"]["config"],
            json!({"gateway": null, "model": "claude-sonnet-5", "provider": "anthropic"})
        );
        assert!(!fs::read_dir(&home)
            .unwrap()
            .any(|entry| entry.unwrap().file_name().to_string_lossy().ends_with(".tmp")));

        for raw in ["{broken", "[]", r#"{"compaction": {"x": 1}}"#] {
            fs::write(settings_path(&home), raw).unwrap();
            assert!(save_setting(&home, "web_theme", json!("light")).is_err());
            assert_eq!(fs::read_to_string(settings_path(&home)).unwrap(), raw);
        }
    }

    #[test]
    fn additional_directories_are_scoped_resolved_and_filtered_for_roots() {
        let dir = tempdir().unwrap();
        let home = dir.path().join("home");
        let workspace = dir.path().join("workspace");
        let other_project = dir.path().join("other-project");
        let reference = dir.path().join("reference folder");
        let other = dir.path().join("other");
        for folder in [&workspace, &other_project, &reference, &other] {
            fs::create_dir_all(folder).unwrap();
        }
        assert_eq!(local_path_with_home("~", &home).unwrap(), home);
        assert_eq!(local_path_with_home("~/a", &home).unwrap(), home.join("a"));
        assert_eq!(local_path_with_home("~/", &home).unwrap(), home);
        assert_eq!(local_path_with_home("rel/x", &home).unwrap(), PathBuf::from("rel/x"));
        assert_eq!(
            local_path_with_home("~other/x", &home).unwrap_err(),
            "Use ~ for only your own home directory, or give an explicit path."
        );
        assert!(additional_directories(&home, &workspace).is_empty());
        let not_dir = workspace.join("notes.md");
        fs::write(&not_dir, "").unwrap();
        assert_eq!(
            set_additional_directory(&home, &workspace, &workspace, "notes.md", false).unwrap_err(),
            format!("{} is not a folder.", not_dir.canonicalize().unwrap().display())
        );
        assert_eq!(
            set_additional_directory(&home, &workspace, &workspace, ".", false).unwrap_err(),
            "That is already the project folder."
        );
        assert_eq!(
            set_additional_directory(&home, &workspace, &workspace, "  ", false).unwrap_err(),
            "Which folder?"
        );
        let added = set_additional_directory(&home, &workspace, &workspace, "\"../reference folder\"", false)
            .unwrap();
        let real_reference = reference.canonicalize().unwrap();
        assert_eq!(added, vec![real_reference.clone()]);
        assert_eq!(additional_directories(&home, &workspace), vec![real_reference.clone()]);
        assert!(additional_directories(&home, &other_project).is_empty());
        let saved = read_settings(&home).unwrap();
        assert_eq!(
            saved["additional_directories"][workspace.canonicalize().unwrap().to_str().unwrap()],
            json!([real_reference.to_str().unwrap()])
        );
        assert_eq!(
            set_additional_directory(&home, &workspace, &workspace, other.to_str().unwrap(), false).unwrap(),
            vec![real_reference.clone(), other.canonicalize().unwrap()]
        );
        assert_eq!(
            set_additional_directory(&home, &workspace, &workspace, "../reference folder", true).unwrap(),
            vec![other.canonicalize().unwrap()]
        );
        assert_eq!(
            set_additional_directory(&home, &workspace, &workspace, other.to_str().unwrap(), true).unwrap(),
            Vec::<PathBuf>::new()
        );
        assert_eq!(read_settings(&home).unwrap()["additional_directories"], json!({}));

        let link = dir.path().join("linked");
        let missing = dir.path().join("missing");
        #[cfg(unix)]
        std::os::unix::fs::symlink(&other, &link).unwrap();
        write_raw_settings(
            &home,
            json!({"additional_directories": {
                workspace.canonicalize().unwrap().to_str().unwrap(): [
                    other.to_str().unwrap(), link.to_str().unwrap(), missing.to_str().unwrap(),
                    other.to_str().unwrap(), 5
                ]
            }}),
        );
        assert_eq!(
            additional_directories(&home, &workspace),
            vec![other.to_path_buf(), link.clone(), missing.clone()]
        );
        assert_eq!(
            file_search_roots(&home, &workspace, Some(&workspace)),
            vec![workspace.clone(), other.clone()]
        );
        assert_eq!(file_search_roots(&home, &workspace, None), vec![workspace.clone()]);

        #[cfg(unix)]
        {
            let workspace2 = dir.path().join("workspace2");
            let first = dir.path().join("first");
            let second = dir.path().join("second");
            for folder in [&workspace2, &first, &second] {
                fs::create_dir_all(folder).unwrap();
            }
            set_additional_directory(&home, &workspace2, &workspace2, first.to_str().unwrap(), false).unwrap();
            set_additional_directory(&home, &workspace2, &workspace2, second.to_str().unwrap(), false).unwrap();
            fs::remove_dir(&first).unwrap();
            std::os::unix::fs::symlink(&second, &first).unwrap();
            let remaining = set_additional_directory(&home, &workspace2, &workspace2, "../first", true).unwrap();
            assert_eq!(remaining, vec![second.canonicalize().unwrap()]);
            assert_eq!(additional_directories(&home, &workspace2), vec![second.canonicalize().unwrap()]);
        }
    }

    #[test]
    fn save_session_setting_guards_identity_and_syncs_only_when_current() {
        let dir = tempdir().unwrap();
        let home = dir.path().join("home");
        fs::create_dir_all(&home).unwrap();
        let mut empty = Map::new();
        assert_eq!(
            connection_identity(&empty).unwrap(),
            ConnectionIdentity {
                provider: "openai-responses".into(),
                api_base: "https://api.openai.com/v1".into(),
                key_env: "OPENAI_API_KEY".into(),
                auth: "auto".into(),
                gateway: Value::Null,
            }
        );
        empty.insert("provider".into(), json!("anthropic"));
        assert_eq!(connection_identity(&empty).unwrap().auth, "api_key");
        assert_eq!(connection_identity(&empty).unwrap().key_env, "ANTHROPIC_API_KEY");
        let mut custom = Map::new();
        custom.insert("provider".into(), json!("openai-chat"));
        custom.insert("api_base".into(), json!("https://work.example/v1/"));
        custom.insert("auth".into(), json!("none"));
        let identity = connection_identity(&custom).unwrap();
        assert_eq!(identity.key_env, "");
        assert_eq!(identity.api_base, "https://work.example/v1");
        assert_eq!(identity.auth, "none");
        custom.insert("api_base".into(), json!("https://api.openai.com/v1/"));
        custom.insert("api_key_env".into(), json!("TEAM_KEY"));
        assert_eq!(connection_identity(&custom).unwrap().key_env, "TEAM_KEY");
        custom.insert("provider".into(), json!("unknown"));
        assert!(connection_identity(&custom).is_err());

        let work_config = json!({
            "provider": "openai-chat", "api_base": "https://work.example/v1", "model": "m1",
            "connection_id": "work",
        });
        write_raw_settings(
            &home,
            json!({
                "active_connection": "work",
                "connections": {
                    "work": {
                        "name": "Work",
                        "config": {"provider": "openai-chat", "api_base": "https://work.example/v1",
                                   "model": "m1", "models": ["m1", "m2"]},
                        "models": ["m1", "m2"],
                    },
                    "other": {"name": "Other", "config": {"provider": "openai-chat", "model": "o"}},
                },
                "provider": "openai-chat",
                "api_base": "https://work.example/v1",
                "model": "m1",
            }),
        );
        let work = work_config.as_object().unwrap();
        let before = read_settings(&home).unwrap();
        let mut stale = work.clone();
        stale.insert("connection_id".into(), json!("other"));
        save_session_setting(&home, &stale, "model", json!("m2")).unwrap();
        assert_eq!(read_settings(&home).unwrap(), before);
        let mut missing_id = work.clone();
        missing_id.remove("connection_id");
        save_session_setting(&home, &missing_id, "model", json!("m2")).unwrap();
        assert_eq!(read_settings(&home).unwrap(), before);
        let mut moved = work.clone();
        moved.insert("api_base".into(), json!("https://changed.example/v1"));
        save_session_setting(&home, &moved, "model", json!("m2")).unwrap();
        assert_eq!(read_settings(&home).unwrap(), before);
        let mut mismatched_gateway = work.clone();
        mismatched_gateway.insert("gateway".into(), json!({"api_base": "https://gw.example"}));
        save_session_setting(&home, &mismatched_gateway, "model", json!("m2")).unwrap();
        assert_eq!(read_settings(&home).unwrap(), before);

        save_session_setting(&home, work, "model", json!("m2")).unwrap();
        let saved = read_settings(&home).unwrap();
        assert_eq!(saved["model"], "m2");
        assert_eq!(saved["connections"]["work"]["models"], json!(["m1", "m2"]));
        assert_eq!(saved["connections"]["work"]["config"]["model"], "m2");
        assert_eq!(saved["connections"]["work"]["config"]["api_base"], "https://work.example/v1");
        assert_eq!(saved["connections"]["other"]["config"], json!({"provider": "openai-chat", "model": "o"}));

        write_raw_settings(
            &home,
            json!({
                "active_connection": "gw",
                "connections": {"gw": {"name": "Gateway", "config": {}}},
                "gateway": {"api_base": "https://gw.example/v1"},
                "provider": "openai-responses",
                "api_base": "https://api.openai.com/v1",
                "model": "old",
            }),
        );
        let mut gw_config = Map::new();
        gw_config.insert("connection_id".into(), json!("gw"));
        gw_config.insert("gateway".into(), json!({"api_base": "https://gw.example/v1"}));
        gw_config.insert("api_base".into(), json!("https://other.example"));
        save_session_setting(&home, &gw_config, "model", json!("new")).unwrap();
        let saved = read_settings(&home).unwrap();
        assert_eq!(saved["model"], "new");
        assert_eq!(saved["connections"]["gw"]["config"]["model"], "new");
        assert_eq!(saved["connections"]["gw"]["config"]["api_base"], "https://api.openai.com/v1");

        fs::write(settings_path(&home), b"{broken").unwrap();
        assert!(save_session_setting(&home, work, "model", json!("x")).is_err());
        assert_eq!(fs::read_to_string(settings_path(&home)).unwrap(), "{broken");
    }
}
