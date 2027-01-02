//! Named connection profiles from `connections.py` and `session.py`: `config_of`, `identity`, `label`,
//! `materialize`, `activate`, `switch_provider` and `set_default_provider`.

use crate::attachments::{OUTPUT_MAX, OUTPUT_MIN};
use crate::service_presets::{
    place_description, place_pattern, service_label, service_names, service_of, service_places_with_env,
    service_preset_config, service_preset_header, service_settings_with_env,
};
use crate::session_config::{DEFAULT_MODEL, default_model_for, new_config_at};
use crate::session_model::{
    AuthState, CredentialState, RESPONSES, auth_mode, plan_signs, provided_provider, provider_key_env,
};
use crate::session_settings::{
    CONNECTION_SETTINGS, ConnectionIdentity, PROVIDER_SETTINGS, connection_identity, gateway_route, load_settings,
    lock_settings, provider_defaults, python_string, python_truthy, read_settings, sync_connection,
    validate_compaction, validate_model_providers, write_settings,
};
use serde_json::{Map, Value, json};
use std::collections::hash_map::DefaultHasher;
use std::hash::{Hash, Hasher};
use std::net::Ipv6Addr;
use std::path::Path;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{SystemTime, UNIX_EPOCH};

const INVALID_PROFILES: &str = "Invalid connection profiles.";
const INVALID_PROFILE_ENTRY: &str = "Each saved connection needs an ID, a name and a configuration object.";
const TOO_MANY_PROFILES: &str = "Choose an active connection in config.json before adding another.";
const CONNECTION_NOT_FOUND: &str = "Connection not found.";

static NEXT_CONNECTION: AtomicU64 = AtomicU64::new(0);

fn fresh_connection_id() -> String {
    let nanos = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_nanos() as u64).unwrap_or(0);
    let serial = NEXT_CONNECTION.fetch_add(1, Ordering::Relaxed);
    let mut hasher = DefaultHasher::new();
    (nanos, std::process::id(), serial).hash(&mut hasher);
    format!("{:012x}", hasher.finish() & 0xffff_ffff_ffff)
}

/// `connections.config_of`: copy the provider settings present at the top level.
pub fn config_of(settings: &Map<String, Value>) -> Map<String, Value> {
    let mut config = Map::new();
    for key in CONNECTION_SETTINGS {
        if let Some(value) = settings.get(key) {
            config.insert(key.to_string(), value.clone());
        }
    }
    config
}

/// `connections.label`: the built-in service's label when the identity matches, else "Current connection".
pub fn label(config: &Map<String, Value>) -> Result<String, String> {
    if config.get("provider").and_then(Value::as_str) == Some("copilot") {
        return Ok("GitHub Copilot".to_string());
    }
    if python_truthy(config.get("gateway")) {
        return Ok("Gateway".to_string());
    }
    let identity = connection_identity(config)?;
    let Some(found) = service_of(&identity.provider, &identity.api_base) else {
        return Ok("Current connection".to_string());
    };
    let same_key_env = match service_preset_config(&found) {
        Some(preset) => connection_identity(&preset).map(|preset| preset.key_env == identity.key_env)?,
        None => false,
    };
    if same_key_env && let Some(label) = service_label(&found) {
        return Ok(label.to_string());
    }
    Ok("Current connection".to_string())
}

/// `connections.materialize`: validate saved profiles, add the current settings as a profile when no
/// active one is chosen, and sync the active profile's config from the top level.
pub fn materialize(settings: &Value) -> Result<Value, String> {
    let Value::Object(mut data) = settings.clone() else {
        return Err("settings must be a JSON object".to_string());
    };
    if !data.contains_key("connections") {
        data.insert("connections".to_string(), Value::Object(Map::new()));
    }
    {
        let Some(profiles) = data.get_mut("connections").and_then(Value::as_object_mut) else {
            return Err(INVALID_PROFILES.to_string());
        };
        if profiles.len() > 100 {
            return Err(INVALID_PROFILES.to_string());
        }
        for profile in profiles.values() {
            let Some(profile) = profile.as_object() else {
                return Err(INVALID_PROFILE_ENTRY.to_string());
            };
            let valid = profile.get("name").is_some_and(Value::is_string)
                && profile.get("config").is_some_and(Value::is_object);
            if !valid {
                return Err(INVALID_PROFILE_ENTRY.to_string());
            }
        }
    }
    let active = data.get("active_connection").cloned().unwrap_or(Value::Null);
    let active_in_profiles = match &active {
        Value::String(cid) if !cid.is_empty() => data
            .get("connections")
            .and_then(Value::as_object)
            .is_some_and(|profiles| profiles.contains_key(cid)),
        _ => false,
    };
    if !active_in_profiles {
        let count = data.get("connections").and_then(Value::as_object).map_or(0, Map::len);
        if count >= 100 {
            return Err(TOO_MANY_PROFILES.to_string());
        }
        let mut cid = "current".to_string();
        while data
            .get("connections")
            .and_then(Value::as_object)
            .is_some_and(|profiles| profiles.contains_key(&cid))
        {
            cid = fresh_connection_id();
        }
        let config = config_of(&data);
        let name = label(&config)?;
        let mut profile = Map::new();
        profile.insert("name".to_string(), Value::String(name));
        profile.insert("config".to_string(), Value::Object(config));
        if let Some(profiles) = data.get_mut("connections").and_then(Value::as_object_mut) {
            profiles.insert(cid.clone(), Value::Object(profile));
        }
        data.insert("active_connection".to_string(), Value::String(cid));
    }
    sync_connection(&mut data);
    Ok(Value::Object(data))
}

fn require_profiles(data: &Value) -> Result<&Map<String, Value>, String> {
    data.get("connections")
        .and_then(Value::as_object)
        .ok_or_else(|| CONNECTION_NOT_FOUND.to_string())
}

/// `connections.activate`: bring the outgoing profile in step, replace top-level provider settings
/// with the chosen profile's config, and mark it active.
pub fn activate(data: &mut Value, cid: &str) -> Result<(), String> {
    let profile_config = {
        let profiles = require_profiles(data)?;
        let Some(profile) = profiles.get(cid) else {
            return Err(CONNECTION_NOT_FOUND.to_string());
        };
        profile
            .get("config")
            .and_then(Value::as_object)
            .cloned()
            .ok_or_else(|| INVALID_PROFILE_ENTRY.to_string())?
    };
    let same_active = data.get("active_connection").and_then(Value::as_str) == Some(cid);
    let Some(object) = data.as_object_mut() else {
        return Err("settings must be a JSON object".to_string());
    };
    if !same_active {
        sync_connection(object);
    }
    for key in CONNECTION_SETTINGS {
        object.remove(key);
    }
    for (key, value) in profile_config {
        object.insert(key, value);
    }
    if !object.contains_key("provider") {
        object.insert("provider".to_string(), json!("openai-responses"));
    }
    object.insert("active_connection".to_string(), Value::String(cid.to_string()));
    Ok(())
}

fn find_matching_profile(data: &Value, wanted: &ConnectionIdentity) -> Result<Option<String>, String> {
    let profiles = require_profiles(data)?;
    for (cid, profile) in profiles {
        let config = profile
            .get("config")
            .and_then(Value::as_object)
            .ok_or_else(|| INVALID_PROFILE_ENTRY.to_string())?;
        if connection_identity(config)? == *wanted {
            return Ok(Some(cid.clone()));
        }
    }
    Ok(None)
}

/// `connections.switch_provider`: select the matching profile or add one, activate it and return the
/// top-level provider keys that were dropped for the CLI notice.
pub fn switch_provider(
    settings: &Value,
    name: &str,
    extra: &Map<String, Value>,
) -> Result<(Value, Vec<String>), String> {
    let mut data = materialize(settings)?;
    let mut config = Map::new();
    config.insert("provider".to_string(), Value::String(name.to_string()));
    for (key, value) in extra {
        if !value.is_null() {
            config.insert(key.clone(), value.clone());
        }
    }
    let wanted = connection_identity(&config)?;
    let Some(object) = data.as_object() else {
        return Err("settings must be a JSON object".to_string());
    };
    let changed = wanted != connection_identity(&config_of(object))?;
    let dropped: Vec<String> = if changed {
        PROVIDER_SETTINGS
            .iter()
            .filter(|key| object.contains_key(**key) && !extra.contains_key(**key))
            .map(|key| (*key).to_string())
            .collect()
    } else {
        Vec::new()
    };
    let cid = match find_matching_profile(&data, &wanted)? {
        Some(cid) => cid,
        None => {
            let cid = fresh_connection_id();
            let profile_name = label(&config)?;
            let mut profile = Map::new();
            profile.insert("name".to_string(), Value::String(profile_name));
            profile.insert("config".to_string(), Value::Object(config));
            if let Some(profiles) = data.get_mut("connections").and_then(Value::as_object_mut) {
                profiles.insert(cid.clone(), Value::Object(profile));
            }
            cid
        }
    };
    activate(&mut data, &cid)?;
    Ok((data, dropped))
}

/// `session.set_default_provider`: under the shared settings lock, switch the active default and persist it.
pub fn set_default_provider(
    home: &Path,
    name: &str,
    extra: Option<&Map<String, Value>>,
) -> Result<Vec<String>, String> {
    let _lock = lock_settings(home)?;
    let settings = read_settings(home)?;
    let empty = Map::new();
    let (updated, dropped) = switch_provider(&settings, name, extra.unwrap_or(&empty))?;
    write_settings(home, &updated)?;
    Ok(dropped)
}


/// `workbench.endpoint`: a trimmed http(s) URL; parsing/rule failures all surface as "Invalid endpoint URL."
/// because Python's `require` raises a `ValueError` subclass caught by the function's own `except ValueError`.
pub fn endpoint(value: &Value) -> Result<String, String> {
    let text = value.as_str().ok_or_else(|| "An endpoint must be a URL.".to_string())?;
    let cleaned: String = text.chars().filter(|ch| !matches!(ch, '\t' | '\r' | '\n')).collect();
    let parsed = cleaned.trim_matches(|ch: char| ch <= ' ');
    let invalid = || "Invalid endpoint URL.".to_string();
    let colon = parsed.find(':').ok_or_else(invalid)?;
    let scheme_raw = &parsed[..colon];
    let mut chars = scheme_raw.chars();
    let Some(first) = chars.next() else {
        return Err(invalid());
    };
    if !first.is_ascii_alphabetic() || !chars.all(|ch| ch.is_ascii_alphanumeric() || matches!(ch, '+' | '-' | '.')) {
        return Err(invalid());
    }
    let scheme = scheme_raw.to_ascii_lowercase();
    let rest = &parsed[colon + 1..];
    let Some(after_slashes) = rest.strip_prefix("//") else {
        return Err(invalid());
    };
    let cut = after_slashes
        .find(|ch| matches!(ch, '/' | '?' | '#'))
        .unwrap_or(after_slashes.len());
    let authority = &after_slashes[..cut];
    let tail = &after_slashes[cut..];
    let (before_fragment, fragment) = match tail.split_once('#') {
        Some((head, frag)) => (head, frag),
        None => (tail, ""),
    };
    let (path, query) = match before_fragment.split_once('?') {
        Some((head, q)) => (head, q),
        None => (before_fragment, ""),
    };
    let _ = path;
    let (userinfo, hostport) = match authority.rsplit_once('@') {
        Some((info, host)) => (Some(info), host),
        None => (None, authority),
    };
    let has_credentials = match userinfo {
        Some(info) => {
            let (user, password) = match info.split_once(':') {
                Some((user, pass)) => (user, pass),
                None => (info, ""),
            };
            !user.is_empty() || !password.is_empty()
        }
        None => false,
    };
    let hostname = if let Some(inner) = hostport.strip_prefix('[') {
        let end = inner.find(']').ok_or_else(invalid)?;
        let inside = &inner[..end];
        if inside.parse::<Ipv6Addr>().is_err() {
            return Err(invalid());
        }
        let remainder = &inner[end + 1..];
        if remainder.contains('[') || remainder.contains(']') {
            return Err(invalid());
        }
        inside.to_ascii_lowercase()
    } else {
        if hostport.contains('[') || hostport.contains(']') {
            return Err(invalid());
        }
        let host = hostport.split(':').next().unwrap_or("");
        if host.is_empty() {
            return Err(invalid());
        }
        host.to_ascii_lowercase()
    };
    let valid = matches!(scheme.as_str(), "http" | "https")
        && !hostname.is_empty()
        && !has_credentials
        && query.is_empty()
        && fragment.is_empty();
    if !valid {
        return Err(invalid());
    }
    if scheme == "http" && !matches!(hostname.as_str(), "127.0.0.1" | "localhost" | "::1") {
        return Err(invalid());
    }
    Ok(text.trim_end_matches('/').to_string())
}

fn env_var_name(value: &Value) -> bool {
    let Some(name) = value.as_str() else {
        return false;
    };
    let mut chars = name.chars();
    let Some(first) = chars.next() else {
        return false;
    };
    (first.is_ascii_alphabetic() || first == '_')
        && chars.all(|ch| ch.is_ascii_alphanumeric() || ch == '_')
}

fn int_value(value: &Value) -> Option<i64> {
    match value {
        Value::Number(number) if !number.is_f64() => number.as_i64(),
        _ => None,
    }
}

fn numeric_value(value: &Value) -> Option<f64> {
    match value {
        Value::Number(number) => number.as_f64(),
        _ => None,
    }
}

fn vertex_endpoint(value: &str) -> bool {
    let Some(rest) = value.strip_prefix("https://").or_else(|| value.strip_prefix("http://")) else {
        return false;
    };
    let Some((host, rest)) = rest.split_once('/') else {
        return false;
    };
    if host.is_empty() {
        return false;
    }
    let Some(after_projects) = rest.strip_prefix("v1/projects/") else {
        return false;
    };
    let Some((project, rest)) = after_projects.split_once("/locations/") else {
        return false;
    };
    if project.is_empty() || project.contains('/') {
        return false;
    }
    let location = rest.strip_suffix('/').unwrap_or(rest);
    !location.is_empty() && !location.contains('/')
}

/// `workbench.validate_advanced`: type/shape limits for provider and advanced connection settings.
pub fn validate_advanced(values: &Map<String, Value>) -> Result<(), String> {
    for (key, value) in values {
        if value.is_null() {
            continue;
        }
        match key.as_str() {
            "compaction" => validate_compaction(Some(value))?,
            "api_base" => {
                endpoint(value)?;
            }
            "gateway" => {
                let Some(gateway) = value.as_object() else {
                    return Err("Gateway uses api_base, api_key_env, accounts, anthropic_api_base and \
model_providers."
                        .to_string());
                };
                let allowed = ["api_base", "api_key_env", "accounts", "anthropic_api_base", "model_providers"];
                if gateway.keys().any(|name| !allowed.contains(&name.as_str())) {
                    return Err("Gateway uses api_base, api_key_env, accounts, anthropic_api_base and \
model_providers."
                        .to_string());
                }
                let rules = gateway.get("model_providers").cloned().unwrap_or_else(|| json!({}));
                validate_model_providers(&rules)?;
                endpoint(gateway.get("api_base").unwrap_or(&Value::Null))?;
                if let Some(base) = gateway.get("anthropic_api_base") {
                    endpoint(base)?;
                }
                let empty = Map::new();
                let accounts = match gateway.get("accounts") {
                    Some(accounts) => accounts
                        .as_object()
                        .ok_or_else(|| "Gateway accounts must map model prefixes to account names.".to_string())?,
                    None => &empty,
                };
                let accounts_ok = accounts.len() <= 100 && accounts.values().all(Value::is_string);
                if !accounts_ok {
                    return Err("Gateway accounts must map model prefixes to account names.".to_string());
                }
                let key_env = gateway.get("api_key_env").cloned().unwrap_or_else(|| json!("OPENAI_API_KEY"));
                if !env_var_name(&key_env) {
                    return Err("Choose the environment variable containing the gateway key.".to_string());
                }
            }
            "provider" => {
                if !matches!(
                    value.as_str(),
                    Some("openai-responses" | "anthropic" | "openai-chat" | "copilot")
                ) {
                    return Err("Unknown provider.".to_string());
                }
            }
            "auth" => {
                if !matches!(value.as_str(), Some("auto" | "chatgpt" | "api_key" | "google" | "none")) {
                    return Err("Unknown authentication method.".to_string());
                }
            }
            "api_key_env" => {
                if !env_var_name(value) {
                    return Err("Choose the environment variable containing the API key.".to_string());
                }
            }
            "service_tier" => {
                let valid = value.as_str().is_some_and(|tier| {
                    let len = tier.chars().count();
                    len > 0 && len <= 100 && !tier.chars().any(char::is_whitespace)
                });
                if !valid {
                    return Err(
                        "Service tier must be a nonempty name, or null to leave it unspecified.".to_string()
                    );
                }
            }
            "context_window" | "max_output_tokens" => {
                let valid = int_value(value).is_some_and(|number| (1..=100_000_000).contains(&number));
                if !valid {
                    return Err(format!("Invalid {key} token limit."));
                }
            }
            "image_max_bytes" => {
                let valid = int_value(value).is_some_and(|number| (OUTPUT_MIN..=OUTPUT_MAX).contains(&number));
                if !valid {
                    return Err("Invalid image byte limit.".to_string());
                }
            }
            "model_options" => {
                let Some(options) = value.as_object() else {
                    return Err("Model options must be an object of model IDs.".to_string());
                };
                if options.len() > 200 {
                    return Err("Model options must be an object of model IDs.".to_string());
                }
                let allowed = [
                    "context_window",
                    "max_output_tokens",
                    "image_max_bytes",
                    "reasoning_effort",
                    "request_extra",
                    "service_tier",
                ];
                for (model, options) in options {
                    let model_len = model.chars().count();
                    let Some(options) = options.as_object() else {
                        return Err("Invalid model options.".to_string());
                    };
                    if model_len == 0
                        || model_len > 1000
                        || options.keys().any(|field| !allowed.contains(&field.as_str()))
                    {
                        return Err("Invalid model options.".to_string());
                    }
                    validate_advanced(options)?;
                }
            }
            "request_extra" | "shell_environment_policy" => {
                if !value.is_object() {
                    return Err(format!("{key} must be a JSON object."));
                }
            }
            "bash_timeout_s" => {
                let valid = numeric_value(value).is_some_and(|seconds| (1.0..=86400.0).contains(&seconds));
                if !valid {
                    return Err(format!("{key} must be 1–86400 seconds."));
                }
            }
            "retry_budget_s" => {
                let valid = numeric_value(value).is_some_and(|seconds| seconds.is_finite() && seconds >= 0.0);
                if !valid {
                    return Err(format!("{key} must be 0 or more seconds."));
                }
            }
            "request_max_retries" | "stream_max_retries" => {
                let valid = int_value(value).is_some_and(|retries| (0..=100).contains(&retries));
                if !valid {
                    return Err(format!("{key} must be 0–100 retries."));
                }
            }
            "stream_idle_timeout_ms" => {
                let valid = int_value(value).is_some_and(|ms| (1..=86400000).contains(&ms));
                if !valid {
                    return Err(format!("{key} must be 1–86400000 milliseconds."));
                }
            }
            "unbounded_connection_retries" => {
                if !value.is_boolean() {
                    return Err(format!("{key} must be true or false."));
                }
            }
            _ => {
                let valid = value.as_str().is_some_and(|text| text.chars().count() <= 1000);
                if !valid {
                    return Err(format!("Invalid {key}."));
                }
            }
        }
    }
    Ok(())
}

fn python_json_string_len(text: &str) -> usize {
    let mut len = 2;
    for ch in text.chars() {
        let code = ch as u32;
        match ch {
            '"' | '\\' | '\u{08}' | '\u{0c}' | '\n' | '\r' | '\t' => len += 2,
            ch if (ch as u32) < 0x20 || code > 0x7e => {
                len += if code <= 0xffff { 6 } else { 12 };
            }
            _ => len += 1,
        }
    }
    len
}

/// Length of Python `json.dumps(value)` (ensure_ascii default, `", "`/`": "` separators).
fn python_json_len(value: &Value) -> usize {
    match value {
        Value::Null => 4,
        Value::Bool(true) => 4,
        Value::Bool(false) => 5,
        Value::Number(number) => number.to_string().len(),
        Value::String(text) => python_json_string_len(text),
        Value::Array(items) => {
            let total: usize = items.iter().map(python_json_len).sum();
            2 + total + 2 * items.len().saturating_sub(1)
        }
        Value::Object(map) => {
            let mut total = 2;
            for (index, (key, item)) in map.iter().enumerate() {
                if index > 0 {
                    total += 2;
                }
                total += python_json_string_len(key) + 2 + python_json_len(item);
            }
            total
        }
    }
}

/// `connections.validate`: check a connection config, drop nulls, fill defaults and normalize `api_base`.
pub fn validate(config: &Value) -> Result<Value, String> {
    let Some(object) = config.as_object() else {
        return Err("Unknown connection setting.".to_string());
    };
    if object.keys().any(|key| !CONNECTION_SETTINGS.contains(&key.as_str())) {
        return Err("Unknown connection setting.".to_string());
    }
    if python_json_len(config) > 100_000 {
        return Err("Connection is too large.".to_string());
    }
    validate_advanced(object)?;
    let mut clean = Map::new();
    for (key, value) in object {
        if !value.is_null() {
            clean.insert(key.clone(), value.clone());
        }
    }
    if !clean.contains_key("provider") {
        clean.insert("provider".to_string(), json!("openai-responses"));
    }
    let provider = clean.get("provider").and_then(Value::as_str).unwrap_or("openai-responses").to_string();
    let auth = clean.get("auth").and_then(Value::as_str).map(str::to_string);
    if auth.as_deref() == Some("none") && provider == "anthropic" {
        return Err("Anthropic Messages currently requires an API key; use an API-key connection.".to_string());
    }
    if provider == "copilot" {
        let valid_auth = matches!(auth.as_deref(), None | Some("auto"));
        let default_base = provider_defaults("copilot").map(|(base, _)| base).unwrap_or("");
        let api_base = match clean.get("api_base").filter(|value| python_truthy(Some(value))) {
            Some(value) => python_string(value),
            None => default_base.to_string(),
        };
        let valid = valid_auth
            && !clean.get("gateway").is_some_and(|value| python_truthy(Some(value)))
            && !clean.get("request_extra").is_some_and(|value| python_truthy(Some(value)))
            && !clean.get("max_output_tokens").is_some_and(|value| python_truthy(Some(value)))
            && api_base.trim_end_matches('/') == default_base;
        if !valid {
            return Err("Copilot uses the official SDK sign-in, not a custom API.".to_string());
        }
    }
    if auth.as_deref() == Some("google") {
        let valid = matches!(provider.as_str(), "openai-chat" | "anthropic")
            && !clean.get("gateway").is_some_and(|value| python_truthy(Some(value)));
        if !valid {
            return Err("The Google Cloud sign-in is for Vertex AI's Chat Completions or Claude.".to_string());
        }
        if provider == "anthropic" {
            let raw = match clean.get("api_base") {
                Some(Value::String(text)) => text.clone(),
                Some(other) => python_string(other),
                None => "None".to_string(),
            };
            if !vertex_endpoint(&raw) {
                return Err("Claude on Vertex AI is reached at https://aiplatform.googleapis.com/v1/projects/\
<project>/locations/<location>."
                    .to_string());
            }
        }
    }
    if auth.as_deref() == Some("chatgpt") {
        let default_base = "https://api.openai.com/v1";
        let api_base = match clean.get("api_base").filter(|value| python_truthy(Some(value))) {
            Some(value) => python_string(value),
            None => default_base.to_string(),
        };
        let valid = provider == "openai-responses"
            && !clean.get("gateway").is_some_and(|value| python_truthy(Some(value)))
            && api_base.trim_end_matches('/') == default_base;
        if !valid {
            return Err("ChatGPT sign-in requires the official OpenAI Responses endpoint.".to_string());
        }
    }
    if let Some(base) = clean.get("api_base").filter(|value| python_truthy(Some(value))) {
        if python_string(base).contains('{') {
            return Err("Fill in the region, resource or project in the service's address.".to_string());
        }
        let normalized = endpoint(base)?;
        clean.insert("api_base".to_string(), Value::String(normalized));
    }
    Ok(Value::Object(clean))
}

/// `connections.valid_icon`: exactly `{text, color}`, 1–2 printable trimmed chars and `#RRGGBB`.
pub fn valid_icon(icon: &Value) -> bool {
    let Some(icon) = icon.as_object() else {
        return false;
    };
    if icon.len() != 2 || !icon.contains_key("text") || !icon.contains_key("color") {
        return false;
    }
    let Some(text) = icon.get("text").and_then(Value::as_str) else {
        return false;
    };
    let count = text.chars().count();
    let text_ok = (1..=2).contains(&count)
        && text.trim() == text
        && text.chars().all(|ch| !ch.is_control() && (ch == ' ' || !ch.is_whitespace()));
    let color_ok = icon.get("color").and_then(Value::as_str).is_some_and(|color| {
        color.len() == 7
            && color.starts_with('#')
            && color[1..].bytes().all(|byte| byte.is_ascii_hexdigit())
    });
    text_ok && color_ok
}

/// `connections.clean_models`: trimmed, nonempty, single-line model IDs de-duplicated in order under
/// the connection's 1000-ID / 100000-character limits.
pub fn clean_models(models: &Value) -> Result<Vec<String>, String> {
    let Some(items) = models.as_array() else {
        return Err("models is a list of model IDs.".to_string());
    };
    let mut clean = Vec::new();
    for item in items {
        let Some(text) = item.as_str() else {
            return Err("models is a list of model IDs.".to_string());
        };
        let name = text.trim();
        if name.is_empty() {
            continue;
        }
        let len = name.chars().count();
        if len > 1000 {
            return Err(format!("Each model ID is 1-1000 characters (got {len})."));
        }
        if name.chars().any(|ch| (ch as u32) < 32 || ch as u32 == 127) {
            return Err("Each model ID must be a single line without control characters.".to_string());
        }
        if !clean.iter().any(|seen| seen == name) {
            clean.push(name.to_string());
        }
    }
    if clean.len() > 1000 {
        return Err(format!("models is a list of up to 1000 model IDs (got {}).", clean.len()));
    }
    let encoded = Value::Array(clean.iter().map(|name| Value::String(name.clone())).collect());
    let encoded_len = python_json_len(&encoded);
    if encoded_len > 100_000 {
        return Err(format!(
            "models is a list whose JSON is up to 100000 characters (got {encoded_len})."
        ));
    }
    Ok(clean)
}

fn optional_value<'a>(map: &'a Map<String, Value>, key: &str) -> Option<&'a Value> {
    map.get(key).filter(|value| !value.is_null())
}

/// `connections.saved_models`: the saved model list for the config's profile when the profile still
/// describes the same service, loaded from `$FREEHAND_HOME/config.json`.
pub fn saved_models_at(home: &Path, cfg: &Map<String, Value>) -> Result<Option<Vec<String>>, String> {
    let settings = load_settings(home);
    let Some(profiles) = settings.get("connections").and_then(Value::as_object) else {
        return Ok(None);
    };
    let Some(cid) = cfg.get("connection_id").and_then(Value::as_str) else {
        return Ok(None);
    };
    let Some(profile) = profiles.get(cid).and_then(Value::as_object) else {
        return Ok(None);
    };
    let Some(models) = profile.get("models").and_then(Value::as_array) else {
        return Ok(None);
    };
    let all_valid = !models.is_empty()
        && models
            .iter()
            .all(|model| model.as_str().is_some_and(|text| !text.is_empty()));
    if !all_valid {
        return Ok(None);
    }
    let Some(config) = profile.get("config").and_then(Value::as_object) else {
        return Ok(None);
    };
    if optional_value(cfg, "gateway") != optional_value(config, "gateway") {
        return Ok(None);
    }
    let has_gateway = cfg.get("gateway").is_some_and(|value| python_truthy(Some(value)));
    if !has_gateway && connection_identity(cfg)? != connection_identity(config)? {
        return Ok(None);
    }
    Ok(Some(
        models
            .iter()
            .filter_map(Value::as_str)
            .map(str::to_string)
            .collect(),
    ))
}

/// `connections.credential`: where a connection's credential would come from and whether it is ready.
pub fn credential(config: &Map<String, Value>, state: &CredentialState) -> Result<Map<String, Value>, String> {
    let name = provided_provider(config);
    let (default_base, default_env) = provider_defaults(&name).ok_or_else(|| {
        format!("unknown provider '{name}'; choose one of openai-responses, openai-chat, anthropic, copilot")
    })?;
    if name == "copilot" {
        let ready = state.copilot.ready;
        return Ok(Map::from_iter([
            ("source".to_string(), json!(if ready { "sign-in" } else { "" })),
            ("variable".to_string(), json!("COPILOT_GITHUB_TOKEN")),
            ("ready".to_string(), json!(ready)),
            ("saved".to_string(), json!(false)),
        ]));
    }
    let mode = auth_mode(config);
    if mode == "google" {
        let ready = state.google_problem.is_none();
        return Ok(Map::from_iter([
            ("source".to_string(), json!(if ready { "sign-in" } else { "" })),
            ("variable".to_string(), json!("")),
            ("ready".to_string(), json!(ready)),
            ("saved".to_string(), json!(false)),
        ]));
    }
    let gateway_env = config
        .get("gateway")
        .and_then(Value::as_object)
        .and_then(|gateway| gateway.get("api_key_env"))
        .filter(|value| python_truthy(Some(value)))
        .map(python_string);
    let env = gateway_env
        .filter(|value| !value.is_empty())
        .unwrap_or_else(|| provider_key_env(config, default_base, default_env));
    let source = if mode == "none" {
        "none"
    } else if plan_signs(config, &state.auth_state()) {
        if state.has_login { "sign-in" } else { "" }
    } else if state.has_env(&env) {
        "environment"
    } else if state.has_saved(&env) {
        "saved"
    } else {
        ""
    };
    let saved = state.has_saved(&env);
    Ok(Map::from_iter([
        ("source".to_string(), json!(source)),
        ("variable".to_string(), json!(env)),
        ("ready".to_string(), json!(!source.is_empty())),
        ("saved".to_string(), json!(saved)),
    ]))
}

/// `connections.service_preset` with an injected environment reader: one built-in service as the
/// Models page offers it, including open address places, their patterns and the Sign-in problem.
pub fn service_preset_with_env<F>(
    service: &str,
    google_problem: Option<&str>,
    env: F,
) -> Result<Value, String>
where
    F: Fn(&str) -> Option<String>,
{
    let Some(mut config) = service_preset_config(service) else {
        return Err(format!("unknown service preset '{service}'"));
    };
    config.remove("region");
    if let Ok(settings) = service_settings_with_env(service, None, None, |name| env(name)) {
        for (key, value) in settings {
            config.insert(key, value);
        }
    }
    let (label, auth, address, deployment) = service_preset_header(service)
        .ok_or_else(|| format!("unknown service preset '{service}'"))?;
    config.insert("auth".to_string(), json!(auth.unwrap_or("api_key")));
    let mut places = Map::new();
    for (place, value) in service_places_with_env(service, |name| env(name)) {
        let mut info = Map::new();
        info.insert("value".to_string(), Value::String(value));
        info.insert(
            "pattern".to_string(),
            Value::String(place_pattern(&place).unwrap_or("").to_string()),
        );
        info.insert(
            "what".to_string(),
            Value::String(place_description(&place).unwrap_or("").to_string()),
        );
        places.insert(place, Value::Object(info));
    }
    let mut result = Map::new();
    result.insert("id".to_string(), json!(service));
    result.insert("name".to_string(), json!(label));
    result.insert("config".to_string(), Value::Object(config));
    if !places.is_empty() {
        result.insert("places".to_string(), Value::Object(places));
        result.insert("address".to_string(), json!(address.unwrap_or("")));
    }
    if deployment {
        result.insert("deployment".to_string(), json!(true));
    }
    if auth == Some("google") {
        result.insert("signin".to_string(), json!(google_problem.unwrap_or("")));
    }
    Ok(Value::Object(result))
}

/// `connections.service_preset` using the process environment for service address places.
pub fn service_preset(service: &str, google_problem: Option<&str>) -> Result<Value, String> {
    service_preset_with_env(service, google_problem, |name| std::env::var(name).ok())
}

/// `connections.overview`: the active profile, every saved connection with its credential state,
/// default model, optional icon and saved model list, and the built-in plus fixed presets.
pub fn overview_at(home: &Path, state: &CredentialState) -> Result<Value, String> {
    let settings = read_settings(home)?;
    let data = materialize(&settings)?;
    let profiles = data
        .get("connections")
        .and_then(Value::as_object)
        .cloned()
        .unwrap_or_default();
    let mut items = Vec::new();
    for (cid, profile) in profiles {
        let config_value = profile.get("config").cloned().unwrap_or_else(|| json!({}));
        let config = config_value.as_object().cloned().unwrap_or_default();
        let credential_value = credential(&config, state)?;
        let provider = provided_provider(&config);
        let icon = profile.get("icon").filter(|value| valid_icon(value)).cloned().unwrap_or(Value::Null);
        let models = profile
            .get("models")
            .filter(|value| value.is_array())
            .cloned()
            .unwrap_or(Value::Null);
        let mut item = Map::new();
        item.insert("id".to_string(), json!(cid));
        item.insert("name".to_string(), profile.get("name").cloned().unwrap_or(Value::Null));
        item.insert("config".to_string(), config_value);
        item.insert("credential".to_string(), Value::Object(credential_value));
        item.insert("default_model".to_string(), default_model_for(&provider));
        item.insert("icon".to_string(), icon);
        item.insert("models".to_string(), models);
        items.push(Value::Object(item));
    }
    let mut presets = vec![
        json!({"id": "custom", "name": "Custom compatible service",
               "config": {"provider": "openai-chat", "auth": "api_key"}}),
        json!({"id": "copilot", "name": "GitHub Copilot", "config": {"provider": "copilot", "auth": "auto"}}),
        json!({"id": "chatgpt", "name": "ChatGPT sign-in",
               "config": {"provider": "openai-responses", "auth": "chatgpt"}}),
        json!({"id": "ollama", "name": "Ollama (local)",
               "config": {"provider": "openai-chat", "api_base": "http://localhost:11434/v1", "auth": "none"}}),
        json!({"id": "lmstudio", "name": "LM Studio (local)",
               "config": {"provider": "openai-chat", "api_base": "http://localhost:1234/v1", "auth": "none"}}),
    ];
    for service in service_names() {
        presets.push(service_preset_with_env(
            service,
            state.google_problem.as_deref(),
            |name| std::env::var(name).ok(),
        )?);
    }
    Ok(json!({
        "active": data.get("active_connection").cloned().unwrap_or(Value::Null),
        "items": items,
        "presets": presets,
    }))
}

/// `connections.picker_config`: the config a new session would get with saved connection `cid`
/// active, without activating it or letting the active connection's gateway leak into it.
pub fn picker_config_at(home: &Path, cid: &str, cwd: &Path, auth: &AuthState) -> Result<Value, String> {
    let settings = read_settings(home)?;
    let data = materialize(&settings)?;
    let config = data
        .get("connections")
        .and_then(Value::as_object)
        .and_then(|profiles| profiles.get(cid))
        .and_then(|profile| profile.get("config"))
        .and_then(Value::as_object)
        .cloned()
        .ok_or_else(|| CONNECTION_NOT_FOUND.to_string())?;
    let provider = config
        .get("provider")
        .filter(|value| python_truthy(Some(value)))
        .map(python_string)
        .unwrap_or_else(|| RESPONSES.to_string());
    let mut overrides = Map::new();
    overrides.insert("provider".to_string(), Value::String(provider.clone()));
    let Value::Object(mut cfg) = new_config_at(home, cwd, true, Some(&overrides), None, None, auth)? else {
        return Err("new_config did not return an object".to_string());
    };
    for key in CONNECTION_SETTINGS.iter().chain(&["accounts", "model_defaults", "connection_id"]) {
        cfg.remove(*key);
    }
    let (default_base, default_env) = provider_defaults(&provider).ok_or_else(|| {
        format!("unknown provider '{provider}'; choose one of openai-responses, openai-chat, anthropic, copilot")
    })?;
    cfg.insert("provider".to_string(), Value::String(provider.clone()));
    cfg.insert("api_base".to_string(), Value::String(default_base.to_string()));
    cfg.insert("api_key_env".to_string(), Value::Null);
    cfg.insert("auth".to_string(), json!("auto"));
    cfg.insert("gateway".to_string(), Value::Null);
    for (key, value) in &config {
        cfg.insert(key.clone(), value.clone());
    }
    let key_env = provider_key_env(&cfg, default_base, default_env);
    cfg.insert(
        "api_key_env".to_string(),
        if key_env.is_empty() { Value::Null } else { Value::String(key_env) },
    );
    cfg.entry("model".to_string())
        .or_insert_with(|| default_model_for(&provider));
    if let Some(gateway) = config.get("gateway").filter(|value| python_truthy(Some(value))) {
        let model = config
            .get("model")
            .filter(|value| python_truthy(Some(value)))
            .map(python_string)
            .unwrap_or_else(|| DEFAULT_MODEL.to_string());
        let route = gateway_route(&model, gateway)?;
        if let Some(route) = route.as_object() {
            for (key, value) in route {
                cfg.insert(key.clone(), value.clone());
            }
        }
    }
    cfg.insert("connection_id".to_string(), json!(cid));
    Ok(Value::Object(cfg))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::session_model::credentials_problem;
    use std::collections::BTreeMap;
    use crate::session_settings::{additional_directories, read_settings, settings_path};
    use tempfile::tempdir;

    #[test]
    fn label_matches_builtin_services_gateway_copilot_and_custom_connections() {
        let cases = [
            (json!({}), "OpenAI"),
            (json!({"provider": "anthropic", "api_key_env": "ANTHROPIC_API_KEY"}), "Anthropic"),
            (
                json!({"provider": "openai-chat", "api_base": "https://api.deepseek.com/v1",
                       "api_key_env": "DEEPSEEK_API_KEY", "model": "deepseek-v4-pro"}),
                "DeepSeek",
            ),
            (
                json!({"provider": "openai-chat", "api_base": "https://api.deepseek.com/v1",
                       "api_key_env": "OTHER_KEY"}),
                "Current connection",
            ),
            (json!({"provider": "openai-chat", "api_base": "http://127.0.0.1:4000/v1"}), "Current connection"),
            (json!({"provider": "copilot"}), "GitHub Copilot"),
            (json!({"provider": "anthropic", "gateway": {"api_base": "https://gw.example/v1"}}), "Gateway"),
            (
                json!({
                    "provider": "openai-chat", "auth": "google",
                    "api_base": concat!(
                        "https://aiplatform.googleapis.com/v1/projects/my-project-1/locations/global/",
                        "endpoints/openapi"
                    ),
                }),
                "Google Vertex AI",
            ),
        ];
        for (config, expected) in cases {
            assert_eq!(label(config.as_object().unwrap()).unwrap(), expected);
        }
    }

    #[test]
    fn materialize_creates_profiles_syncs_and_rejects_invalid_shapes() {
        let created = materialize(&json!({})).unwrap();
        assert_eq!(created["active_connection"], "current");
        assert_eq!(created["connections"]["current"]["name"], "OpenAI");
        assert_eq!(created["connections"]["current"]["config"], json!({}));

        let settings = json!({"provider": "anthropic", "api_key_env": "ANTHROPIC_API_KEY",
                              "model": "claude-opus-5-5", "web_theme": "dark"});
        let made = materialize(&settings).unwrap();
        assert_eq!(made["active_connection"], "current");
        assert_eq!(made["connections"]["current"]["name"], "Anthropic");
        assert_eq!(
            made["connections"]["current"]["config"],
            json!({"provider": "anthropic", "api_key_env": "ANTHROPIC_API_KEY",
                   "model": "claude-opus-5-5"})
        );
        assert_eq!(made["connections"]["current"]["config"].get("web_theme"), None);

        let taken = materialize(&json!({
            "connections": {"current": {"name": "Old", "config": {}}},
            "provider": "copilot",
        }))
        .unwrap();
        let taken_id = taken["active_connection"].as_str().unwrap().to_string();
        assert_eq!(taken_id.len(), 12);
        assert!(taken_id.chars().all(|ch| ch.is_ascii_hexdigit() && !ch.is_ascii_uppercase()));
        assert_eq!(taken["connections"][&taken_id]["name"], "GitHub Copilot");
        assert_eq!(taken["connections"][&taken_id]["config"], json!({"provider": "copilot"}));

        let existing = json!({
            "active_connection": "work",
            "connections": {"work": {"name": "Work", "config": {"stale": true}}},
            "provider": "openai-anthropic", "model": "x",
        });
        let synced = materialize(&existing).unwrap();
        assert_eq!(synced["active_connection"], "work");
        assert_eq!(synced["connections"]["work"]["config"], json!({"provider": "openai-anthropic",
                                                                   "model": "x"}));

        for bad in [json!({"connections": []}), json!({"connections": null}), json!({"connections": 5})] {
            assert_eq!(materialize(&bad).unwrap_err(), INVALID_PROFILES);
        }
        for bad in [
            json!({"connections": {"a": "x"}}),
            json!({"connections": {"a": {"name": "A"}}}),
            json!({"connections": {"a": {"config": {}}}}),
            json!({"connections": {"a": {"name": 1, "config": {}}}}),
            json!({"connections": {"a": {"name": "A", "config": []}}}),
        ] {
            assert_eq!(materialize(&bad).unwrap_err(), INVALID_PROFILE_ENTRY);
        }
        let mut full = Map::new();
        for index in 0..100 {
            full.insert(
                format!("c{index}"),
                json!({"name": "N", "config": {}}),
            );
        }
        assert_eq!(materialize(&json!({"connections": full})).unwrap_err(), TOO_MANY_PROFILES);
        full.insert("c100".to_string(), json!({"name": "N", "config": {}}));
        assert_eq!(materialize(&json!({"connections": full})).unwrap_err(), INVALID_PROFILES);
    }

    #[test]
    fn switch_provider_activates_matching_or_new_profiles_and_keeps_saved_data() {
        let start = json!({
            "provider": "openai-responses",
            "model": "old",
            "api_key_env": "OPENAI_API_KEY",
            "web_theme": "dark",
        });
        let mut extra = Map::new();
        extra.insert("api_base".into(), json!("https://work.example/v1"));
        extra.insert("model".into(), json!("m1"));
        let (switched, dropped) = switch_provider(&start, "openai-chat", &extra).unwrap();
        assert_eq!(dropped, vec!["api_key_env".to_string()]);
        let cid = switched["active_connection"].as_str().unwrap().to_string();
        assert_ne!(cid, "current");
        assert_eq!(cid.len(), 12);
        assert_eq!(switched["provider"], "openai-chat");
        assert_eq!(switched["api_base"], "https://work.example/v1");
        assert_eq!(switched["model"], "m1");
        assert_eq!(switched.get("api_key_env"), None);
        assert_eq!(switched["web_theme"], "dark");
        assert_eq!(switched["connections"].as_object().unwrap().len(), 2);
        assert_eq!(switched["connections"][&cid]["name"], "Current connection");
        assert_eq!(
            switched["connections"][&cid]["config"],
            json!({"provider": "openai-chat", "api_base": "https://work.example/v1", "model": "m1"})
        );
        assert_eq!(
            switched["connections"]["current"]["config"],
            json!({"provider": "openai-responses", "model": "old", "api_key_env": "OPENAI_API_KEY"})
        );

        let (again, dropped) = switch_provider(&switched, "openai-chat", &extra).unwrap();
        assert!(dropped.is_empty());
        assert_eq!(again["active_connection"], cid);

        let mut back_extra = Map::new();
        back_extra.insert("api_key_env".into(), json!("OPENAI_API_KEY"));
        let (back, dropped) = switch_provider(&again, "openai-responses", &back_extra).unwrap();
        assert_eq!(dropped, vec!["model".to_string(), "api_base".to_string()]);
        assert_eq!(back["active_connection"], "current");
        assert_eq!(back["provider"], "openai-responses");
        assert_eq!(back["api_key_env"], "OPENAI_API_KEY");
        assert_eq!(back["model"], "old");
        assert_eq!(back.get("api_base"), None);
        assert_eq!(back["connections"].as_object().unwrap().len(), 2);
        assert_eq!(
            back["connections"][&cid]["config"],
            json!({"provider": "openai-chat", "api_base": "https://work.example/v1", "model": "m1"})
        );

        let mut bad = materialize(&switched).unwrap();
        assert_eq!(activate(&mut bad, "missing").unwrap_err(), CONNECTION_NOT_FOUND);
        assert_eq!(bad["active_connection"], cid);
        let mut bad_connections = json!({"active_connection": "x", "connections": "no"});
        assert_eq!(activate(&mut bad_connections, "x").unwrap_err(), CONNECTION_NOT_FOUND);

        let raw = json!({"provider": "x", "model": "m", "web_theme": "dark"});
        let config = config_of(raw.as_object().unwrap());
        assert_eq!(config, json!({"provider": "x", "model": "m"}).as_object().unwrap().clone());
    }

    #[test]
    fn set_default_provider_locks_persists_and_refuses_invalid_settings() {
        let dir = tempdir().unwrap();
        let home = dir.path().join("home");
        crate::session_settings::write_settings(
            &home,
            &json!({"provider": "openai-responses", "model": "old", "api_key_env": "OPENAI_API_KEY",
                    "web_theme": "dark"}),
        )
        .unwrap();
        let mut extra = Map::new();
        extra.insert("api_base".into(), json!("https://api.deepseek.com/v1"));
        extra.insert("api_key_env".into(), json!("DEEPSEEK_API_KEY"));
        let dropped = set_default_provider(&home, "openai-chat", Some(&extra)).unwrap();
        assert_eq!(dropped, vec!["model".to_string()]);
        assert!(home.join("config.lock").exists());
        let saved = read_settings(&home).unwrap();
        let cid = saved["active_connection"].as_str().unwrap().to_string();
        assert_eq!(cid.len(), 12);
        assert_eq!(saved["provider"], "openai-chat");
        assert_eq!(saved["api_base"], "https://api.deepseek.com/v1");
        assert_eq!(saved["api_key_env"], "DEEPSEEK_API_KEY");
        assert_eq!(saved.get("model"), None);
        assert_eq!(saved["web_theme"], "dark");
        assert_eq!(saved["connections"][&cid]["name"], "DeepSeek");
        assert_eq!(saved["connections"].as_object().unwrap().len(), 2);
        assert!(additional_directories(&home, Path::new("/tmp")).is_empty());

        let dropped = set_default_provider(&home, "openai-chat", None).unwrap();
        assert_eq!(dropped, vec!["api_base".to_string(), "api_key_env".to_string()]);
        let saved = read_settings(&home).unwrap();
        let second = saved["active_connection"].as_str().unwrap().to_string();
        assert_eq!(second.len(), 12);
        assert_ne!(second, cid);
        assert_eq!(saved["connections"].as_object().unwrap().len(), 3);
        assert_eq!(saved["provider"], "openai-chat");
        assert_eq!(saved.get("api_base"), None);

        for raw in ["{broken", r#"{"connections": []}"#] {
            std::fs::write(settings_path(&home), raw).unwrap();
            assert!(set_default_provider(&home, "copilot", None).is_err());
            assert_eq!(std::fs::read_to_string(settings_path(&home)).unwrap(), raw);
        }
    }
    #[test]
    fn endpoint_validate_icon_and_model_lists_match_python() {
        let ok = [
            ("https://api.example/v1/", "https://api.example/v1"),
            ("http://localhost:11434/v1//", "http://localhost:11434/v1"),
            ("HTTP://LOCALHOST:1/v1", "HTTP://LOCALHOST:1/v1"),
            ("http://127.0.0.1/v1", "http://127.0.0.1/v1"),
            ("http://[::1]:9/v1", "http://[::1]:9/v1"),
            ("http://localhost:abc/v1", "http://localhost:abc/v1"),
            ("http://@localhost/v1", "http://@localhost/v1"),
            ("http://localhost/v1?", "http://localhost/v1?"),
            ("http://localhost/v1#", "http://localhost/v1#"),
            (" http://localhost/v1 ", " http://localhost/v1 "),
            ("http://local\thost/v1", "http://local\thost/v1"),
        ];
        for (raw, expected) in ok {
            assert_eq!(endpoint(&json!(raw)).unwrap(), expected, "{raw:?}");
        }
        assert_eq!(endpoint(&json!(5)).unwrap_err(), "An endpoint must be a URL.");
        for raw in [
            "ftp://x/v1", "http://u:p@localhost/v1", "http://localhost/v1?q=1", "https://",
            "http://[::1/v1", "https://api.example/v1#f", "http:///path", "http://:p@localhost/v1",
            "https://[bad]/v1", "http://remote/v1",
        ] {
            assert_eq!(endpoint(&json!(raw)).unwrap_err(), "Invalid endpoint URL.", "{raw:?}");
        }

        assert_eq!(validate(&json!({})).unwrap(), json!({"provider": "openai-responses"}));
        let api_base = json!({
            "auth": "chatgpt", "api_base": "https://api.openai.com/v1/",
        });
        assert_eq!(
            validate(&api_base).unwrap(),
            json!({"auth": "chatgpt", "api_base": "https://api.openai.com/v1",
                   "provider": "openai-responses"})
        );
        assert_eq!(
            validate(&json!({"provider": "copilot", "api_base": "https://api.githubcopilot.com/",
                             "auth": "auto"}))
            .unwrap(),
            json!({"provider": "copilot", "api_base": "https://api.githubcopilot.com", "auth": "auto"})
        );
        let vertex = "https://aiplatform.googleapis.com/v1/projects/p/locations/l";
        assert_eq!(
            validate(&json!({"auth": "google", "provider": "anthropic", "api_base": vertex})).unwrap(),
            json!({"auth": "google", "provider": "anthropic", "api_base": vertex})
        );
        assert_eq!(
            validate(&json!({"auth": "google", "provider": "openai-chat"})).unwrap(),
            json!({"auth": "google", "provider": "openai-chat"})
        );
        assert_eq!(
            validate(&json!({"api_base": null, "provider": null, "auth": null})).unwrap(),
            json!({"provider": "openai-responses"})
        );

        let errors: Vec<(Value, &str)> = vec![
            (json!([]), "Unknown connection setting."),
            (json!({"unknown": 1}), "Unknown connection setting."),
            (json!({"compaction": {"threshold_percent": 0}}), "Unknown connection setting."),
            (json!({"provider": "bad"}), "Unknown provider."),
            (json!({"auth": "bad"}), "Unknown authentication method."),
            (json!({"auth": "none", "provider": "anthropic"}),
             "Anthropic Messages currently requires an API key; use an API-key connection."),
            (json!({"provider": "copilot", "api_base": "https://custom/v1"}),
             "Copilot uses the official SDK sign-in, not a custom API."),
            (json!({"auth": "google", "provider": "openai-responses"}),
             "The Google Cloud sign-in is for Vertex AI's Chat Completions or Claude."),
            (json!({"auth": "google", "provider": "anthropic", "api_base": "https://api.anthropic.com"}),
             "Claude on Vertex AI is reached at https://aiplatform.googleapis.com/v1/projects/<project>/\
locations/<location>."),
            (json!({"auth": "google", "provider": "anthropic", "api_base": "https://x/v1/projects/p/locations/l//"}),
             "Claude on Vertex AI is reached at https://aiplatform.googleapis.com/v1/projects/<project>/\
locations/<location>."),
            (json!({"auth": "chatgpt", "provider": "openai-chat"}),
             "ChatGPT sign-in requires the official OpenAI Responses endpoint."),
            (json!({"api_base": "https://x/{region}/v1"}),
             "Fill in the region, resource or project in the service's address."),
            (json!({"api_base": "https://api.example/v1",
                    "model_options": {"m": {"reasoning_effort": "low", "extra": 1}}}),
             "Invalid model options."),
            (json!({"model_options": {"m": {"context_window": 0}}}), "Invalid context_window token limit."),
            (json!({"max_output_tokens": 1.5}), "Invalid max_output_tokens token limit."),
            (json!({"image_max_bytes": 1023}), "Invalid image byte limit."),
            (json!({"request_extra": []}), "request_extra must be a JSON object."),
            (json!({"api_key_env": "1BAD"}),
             "Choose the environment variable containing the API key."),
            (json!({"service_tier": "fast tier"}),
             "Service tier must be a nonempty name, or null to leave it unspecified."),
            (json!({"gateway": {"api_base": "https://gw.example/v1", "extra": 1}}),
             "Gateway uses api_base, api_key_env, accounts, anthropic_api_base and model_providers."),
            (json!({"gateway": {"api_base": "https://gw.example/v1", "api_key_env": "1BAD"}}),
             "Choose the environment variable containing the gateway key."),
            (json!({"gateway": {"api_base": "https://gw.example/v1", "accounts": {"a": 1}}}),
             "Gateway accounts must map model prefixes to account names."),
            (json!({"gateway": {}}), "An endpoint must be a URL."),
            (json!({"request_extra": {"blob": "x".repeat(200_000)}}), "Connection is too large."),
        ];
        for (config, message) in errors {
            assert_eq!(validate(&config).unwrap_err(), message, "{config}");
        }
        let advanced = json!({"compaction": {"threshold_percent": 0}});
        assert_eq!(
            validate_advanced(advanced.as_object().unwrap()).unwrap_err(),
            "compaction.threshold_percent must be greater than 0 and at most 100"
        );

        let icons = [
            (json!({}), false),
            (json!({"text": "A", "color": "#aBc123"}), true),
            (json!({"text": " A", "color": "#000000"}), false),
            (json!({"text": "AB", "color": "#000000"}), true),
            (json!({"text": "A", "color": "#00000"}), false),
            (json!({"text": "A", "color": "#000000", "x": 1}), false),
            (json!({"text": "😀", "color": "#000000"}), true),
            (json!({"text": "A\u{1}", "color": "#000000"}), false),
        ];
        for (icon, expected) in icons {
            assert_eq!(valid_icon(&icon), expected, "{icon}");
        }

        assert_eq!(clean_models(&json!([" a ", "a", ""])).unwrap(), vec!["a"]);
        assert_eq!(clean_models(&json!([])).unwrap(), Vec::<String>::new());
        assert_eq!(clean_models(&json!(["é"])).unwrap(), vec!["é"]);
        assert_eq!(clean_models(&json!("x")).unwrap_err(), "models is a list of model IDs.");
        assert_eq!(clean_models(&json!([1])).unwrap_err(), "models is a list of model IDs.");
        assert_eq!(
            clean_models(&json!(["a\u{1}"])).unwrap_err(),
            "Each model ID must be a single line without control characters."
        );
        let long_id = "x".repeat(1001);
        assert_eq!(
            clean_models(&json!([long_id])).unwrap_err(),
            "Each model ID is 1-1000 characters (got 1001)."
        );
        let many: Vec<String> = (0..1001).map(|n| format!("m{n}")).collect();
        assert_eq!(
            clean_models(&json!(many)).unwrap_err(),
            "models is a list of up to 1000 model IDs (got 1001)."
        );
        let big: Vec<String> = (0..1000)
            .map(|n| format!("{n:040}{}", "x".repeat(60)))
            .collect();
        assert_eq!(
            clean_models(&json!(big)).unwrap_err(),
            "models is a list whose JSON is up to 100000 characters (got 104000)."
        );
    }

    #[test]
    fn credentials_and_saved_models_match_python() {
        use crate::session_model::{GOOGLE_LOGIN, CopilotState};
        let mut copilot = CopilotState::default();
        let state = CredentialState {
            has_login: false,
            saved_keys: BTreeMap::new(),
            env: BTreeMap::new(),
            google_problem: Some(GOOGLE_LOGIN.to_string()),
            copilot: copilot.clone(),
        };
        let config = |value: Value| value.as_object().unwrap().clone();
        let default_response = "Not signed in. One of these sets Freehand up:\n  freehand login             \
sign in with ChatGPT (uses your Plus or Pro plan)\n  freehand login openai      save an OpenAI API key \
(or set OPENAI_API_KEY)\n  freehand login anthropic   save an Anthropic API key and use Claude models";
        assert_eq!(
            credentials_problem(&config(json!({"provider": "openai-responses"})), &state).unwrap(),
            Some(default_response.to_string())
        );
        assert_eq!(
            credentials_problem(&config(json!({"provider": "openai-responses", "auth": "chatgpt"})), &state)
                .unwrap(),
            Some("Not signed in with ChatGPT. Run `freehand login`.".to_string())
        );
        assert_eq!(
            credentials_problem(
                &config(json!({"provider": "openai-responses", "api_base": "http://127.0.0.1:4000/v1"})),
                &state
            )
            .unwrap(),
            None
        );
        assert_eq!(
            credentials_problem(&config(json!({"provider": "openai-responses", "auth": "none"})), &state).unwrap(),
            None
        );
        assert_eq!(
            credentials_problem(
                &config(json!({"provider": "openai-chat", "api_base": "https://x/v1"})),
                &state
            )
            .unwrap(),
            None
        );
        let anthropic = "No Anthropic API key. Save one with `freehand login anthropic`, or set ANTHROPIC_API_KEY.\n\
(Claude subscriptions cannot be used; Claude models need an API key.)";
        assert_eq!(
            credentials_problem(&config(json!({"provider": "anthropic"})), &state).unwrap(),
            Some(anthropic.to_string())
        );
        let custom = "No Anthropic API key. Save one with `freehand login anthropic`, or set the configured key \
variable.\n(Claude subscriptions cannot be used; Claude models need an API key.)";
        assert_eq!(
            credentials_problem(&config(json!({"provider": "anthropic", "api_key_env": "CUSTOM_KEY"})), &state)
                .unwrap(),
            Some(custom.to_string())
        );
        assert_eq!(
            credentials_problem(
                &config(json!({"provider": "anthropic", "api_base": "https://proxy/v1"})),
                &state
            )
            .unwrap(),
            None
        );
        assert_eq!(
            credentials_problem(&config(json!({"auth": "google"})), &state).unwrap(),
            Some(GOOGLE_LOGIN.to_string())
        );
        let mut no_google_problem = state.clone();
        no_google_problem.google_problem = None;
        assert_eq!(credentials_problem(&config(json!({"auth": "google"})), &no_google_problem).unwrap(), None);
        assert_eq!(
            credentials_problem(&config(json!({"provider": "copilot"})), &state).unwrap(),
            Some(crate::session_model::DEFAULT_COPILOT_INSTALL_HINT.to_string())
        );
        copilot.available = true;
        let mut copilot_state = state.clone();
        copilot_state.copilot = copilot.clone();
        assert_eq!(
            credentials_problem(&config(json!({"provider": "copilot"})), &copilot_state).unwrap(),
            Some("Not signed in with GitHub Copilot. Run `freehand login copilot`.".to_string())
        );
        copilot.ready = true;
        copilot_state.copilot = copilot;
        assert_eq!(credentials_problem(&config(json!({"provider": "copilot"})), &copilot_state).unwrap(), None);
        let mut keys = state.clone();
        keys.saved_keys.insert("OPENAI_API_KEY".into(), "sk-saved".into());
        assert_eq!(credentials_problem(&config(json!({})), &keys).unwrap(), None);
        let mut whitespace = state.clone();
        whitespace.env.insert("ANTHROPIC_API_KEY".into(), "   ".into());
        assert_eq!(
            credentials_problem(&config(json!({"provider": "anthropic"})), &whitespace).unwrap(),
            Some(anthropic.to_string())
        );
        let mut login = state.clone();
        login.has_login = true;
        login.saved_keys.insert("CUSTOM_KEY".into(), "key".into());
        assert_eq!(
            credentials_problem(
                &config(json!({"provider": "openai-responses", "api_key_env": "CUSTOM_KEY"})),
                &login
            )
            .unwrap(),
            None
        );

        assert_eq!(
            credential(&config(json!({})), &state).unwrap(),
            json!({"source": "", "variable": "OPENAI_API_KEY", "ready": false, "saved": false})
                .as_object()
                .unwrap()
                .clone()
        );
        assert_eq!(
            credential(&config(json!({"provider": "openai-chat", "api_base": "https://x/v1"})), &state).unwrap(),
            json!({"source": "", "variable": "", "ready": false, "saved": false})
                .as_object()
                .unwrap()
                .clone()
        );
        assert_eq!(
            credential(&config(json!({"provider": "openai-chat", "auth": "none"})), &state).unwrap(),
            json!({"source": "none", "variable": "", "ready": true, "saved": false})
                .as_object()
                .unwrap()
                .clone()
        );
        let mut env_state = state.clone();
        env_state.env.insert("OPENAI_API_KEY".into(), "env-key".into());
        env_state.saved_keys.insert("OPENAI_API_KEY".into(), "saved-key".into());
        assert_eq!(
            credential(&config(json!({})), &env_state).unwrap(),
            json!({"source": "environment", "variable": "OPENAI_API_KEY", "ready": true, "saved": true})
                .as_object()
                .unwrap()
                .clone()
        );
        let mut saved_state = state.clone();
        saved_state.saved_keys.insert("OPENAI_API_KEY".into(), "saved-key".into());
        assert_eq!(
            credential(&config(json!({})), &saved_state).unwrap(),
            json!({"source": "saved", "variable": "OPENAI_API_KEY", "ready": true, "saved": true})
                .as_object()
                .unwrap()
                .clone()
        );
        assert_eq!(
            credential(&config(json!({})), &login).unwrap(),
            json!({"source": "sign-in", "variable": "OPENAI_API_KEY", "ready": true, "saved": false})
                .as_object()
                .unwrap()
                .clone()
        );
        assert_eq!(
            credential(&config(json!({"auth": "google"})), &state).unwrap(),
            json!({"source": "", "variable": "", "ready": false, "saved": false})
                .as_object()
                .unwrap()
                .clone()
        );
        assert_eq!(
            credential(&config(json!({"auth": "google"})), &no_google_problem).unwrap(),
            json!({"source": "sign-in", "variable": "", "ready": true, "saved": false})
                .as_object()
                .unwrap()
                .clone()
        );
        let copilot_state = state.clone();
        let mut ready_copilot = copilot_state.clone();
        ready_copilot.copilot = CopilotState { available: true, ready: true, ..Default::default() };
        assert_eq!(
            credential(&config(json!({"provider": "copilot"})), &ready_copilot).unwrap(),
            json!({"source": "sign-in", "variable": "COPILOT_GITHUB_TOKEN", "ready": true, "saved": false})
                .as_object()
                .unwrap()
                .clone()
        );

        let dir = tempdir().unwrap();
        let home = dir.path();
        crate::session_settings::write_settings(
            home,
            &json!({
                "connections": {
                    "work": {
                        "name": "Work",
                        "config": {"provider": "openai-chat", "api_base": "https://x/v1",
                                   "api_key_env": "K", "model": "m"},
                        "models": ["a", "b"]
                    },
                    "gw": {
                        "name": "GW",
                        "config": {"provider": "openai-chat", "api_base": "https://x/v1",
                                   "gateway": {"api_base": "https://gw/v1", "api_key_env": "G"}},
                        "models": ["c"]
                    },
                    "bad": {"name": "Bad", "config": {}, "models": []}
                }
            }),
        )
        .unwrap();
        let cfg = config(json!({"connection_id": "work", "provider": "openai-chat",
                               "api_base": "https://x/v1", "api_key_env": "K", "model": "other"}));
        assert_eq!(saved_models_at(home, &cfg).unwrap(), Some(vec!["a".into(), "b".into()]));
        let changed = config(json!({"connection_id": "work", "provider": "openai-chat",
                                    "api_base": "https://other/v1", "api_key_env": "K"}));
        assert_eq!(saved_models_at(home, &changed).unwrap(), None);
        let gateway = config(json!({"connection_id": "gw", "provider": "copilot",
                                   "gateway": {"api_base": "https://gw/v1", "api_key_env": "G"}}));
        assert_eq!(saved_models_at(home, &gateway).unwrap(), Some(vec!["c".into()]));
        let gateway_diff = config(json!({"connection_id": "gw", "provider": "openai-chat",
                                        "gateway": {"api_base": "https://other/v1"}}));
        assert_eq!(saved_models_at(home, &gateway_diff).unwrap(), None);
        assert_eq!(saved_models_at(home, &config(json!({"connection_id": "bad"}))).unwrap(), None);
        assert_eq!(saved_models_at(home, &config(json!({"connection_id": "missing"}))).unwrap(), None);
        assert_eq!(saved_models_at(home, &config(json!({}))).unwrap(), None);

        // Duplicate profiles use their own files; invalid settings yield no saved list.
        let empty = tempdir().unwrap();
        assert_eq!(saved_models_at(empty.path(), &cfg).unwrap(), None);
    }

    fn env_map(pairs: &[(&str, &str)]) -> impl Fn(&str) -> Option<String> {
        let map: std::collections::HashMap<String, String> =
            pairs.iter().map(|(key, value)| ((*key).into(), (*value).into())).collect();
        move |name: &str| map.get(name).cloned()
    }

    #[test]
    fn service_presets_include_places_address_deployment_and_google_signin() {
        let bedrock = service_preset_with_env("bedrock", None, env_map(&[("AWS_REGION", "eu-west-1")])).unwrap();
        assert_eq!(bedrock["id"], "bedrock");
        assert_eq!(bedrock["name"], "Amazon Bedrock");
        assert_eq!(bedrock["address"], "https://bedrock-runtime.{region}.amazonaws.com/anthropic");
        assert_eq!(
            bedrock["config"],
            json!({
                "provider": "anthropic", "api_key_env": "AWS_BEARER_TOKEN_BEDROCK",
                "api_base": "https://bedrock-runtime.eu-west-1.amazonaws.com/anthropic",
                "model": "global.anthropic.claude-opus-5-5", "auth": "api_key"
            })
        );
        assert_eq!(
            bedrock["places"]["region"],
            json!({"value": "eu-west-1", "pattern": "[a-z]{2}(?:-[a-z]+)+-\\d{1,2}",
                   "what": "a region name like us-east-1"})
        );
        assert!(bedrock.get("deployment").is_none());
        assert!(bedrock.get("signin").is_none());

        let azure = service_preset_with_env("azure", None, env_map(&[])).unwrap();
        assert_eq!(azure["config"]["api_base"], "https://{resource}.openai.azure.com/openai/v1");
        assert_eq!(azure["address"], "https://{resource}.openai.azure.com/openai/v1");
        assert_eq!(
            azure["places"]["resource"],
            json!({"value": "", "pattern": "[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?",
                   "what": "a resource name like my-resource"})
        );
        assert_eq!(azure["deployment"], true);
        assert_eq!(azure["config"]["model"], "gpt-6.1-sol");
        assert!(azure["config"].get("resource").is_none());

        let vertex = service_preset_with_env(
            "vertex",
            Some("Not signed in to Google Cloud."),
            env_map(&[("GOOGLE_CLOUD_PROJECT", "my-project-1")]),
        )
        .unwrap();
        assert_eq!(vertex["config"]["auth"], "google");
        assert_eq!(
            vertex["config"]["api_base"],
            "https://aiplatform.googleapis.com/v1/projects/my-project-1/locations/global/endpoints/openapi"
        );
        assert_eq!(vertex["places"]["project"]["value"], "my-project-1");
        assert_eq!(vertex["signin"], "Not signed in to Google Cloud.");
        assert_eq!(
            service_preset_with_env("vertex", None, env_map(&[])).unwrap()["signin"],
            ""
        );

        let deepseek = service_preset_with_env("deepseek", None, env_map(&[])).unwrap();
        assert_eq!(
            deepseek["config"],
            json!({
                "provider": "openai-chat", "api_key_env": "DEEPSEEK_API_KEY",
                "api_base": "https://api.deepseek.com/v1", "model": "deepseek-v4-pro", "auth": "api_key"
            })
        );
        assert!(deepseek.get("places").is_none());
        assert!(deepseek.get("address").is_none());
        assert!(deepseek.get("deployment").is_none());
        assert!(service_preset_with_env("missing", None, env_map(&[])).is_err());
    }

    #[test]
    fn overview_lists_saved_profiles_for_their_credentials_and_builtin_presets() {
        let dir = tempdir().unwrap();
        let home = dir.path();
        crate::session_settings::write_settings(
            home,
            &json!({
                "provider": "openai-chat", "api_base": "https://a.example/v1", "model": "m",
                "api_key_env": "K", "active_connection": "work",
                "connections": {
                    "work": {
                        "name": "Work",
                        "config": {"provider": "openai-chat", "api_base": "https://a.example/v1",
                                   "api_key_env": "K", "model": "m"},
                        "icon": {"text": "LP", "color": "#7744ee"},
                        "models": ["a", "b"]
                    },
                    "bad": {
                        "name": "Bad",
                        "config": {"provider": "openai-chat", "api_base": "https://b.example/v1",
                                   "model": "m", "auth": "none"},
                        "icon": {"text": "ABC", "color": "#fff"},
                        "models": "not-a-list"
                    },
                    "claude": {
                        "name": "Claude",
                        "config": {"provider": "anthropic", "auth": "none"}
                    }
                }
            }),
        )
        .unwrap();
        let mut state = CredentialState {
            has_login: false,
            saved_keys: BTreeMap::new(),
            env: BTreeMap::new(),
            google_problem: Some("Not signed in to Google Cloud.".to_string()),
            copilot: crate::session_model::CopilotState::default(),
        };
        let overview = overview_at(home, &state).unwrap();
        assert_eq!(overview["active"], "work");
        let items = overview["items"].as_array().unwrap();
        let find = |id: &str| {
            items
                .iter()
                .find(|item| item["id"] == id)
                .unwrap_or_else(|| panic!("missing {id}"))
                .clone()
        };
        let work = find("work");
        assert_eq!(work["name"], "Work");
        assert_eq!(work["config"]["api_key_env"], "K");
        assert_eq!(
            work["credential"],
            json!({"source": "", "variable": "K", "ready": false, "saved": false})
        );
        assert_eq!(work["default_model"], Value::Null);
        assert_eq!(work["icon"], json!({"text": "LP", "color": "#7744ee"}));
        assert_eq!(work["models"], json!(["a", "b"]));
        let bad = find("bad");
        assert_eq!(
            bad["credential"],
            json!({"source": "none", "variable": "", "ready": true, "saved": false})
        );
        assert_eq!(bad["icon"], Value::Null);
        assert_eq!(bad["models"], Value::Null);
        let claude = find("claude");
        assert_eq!(claude["default_model"], "claude-opus-5-5");
        assert_eq!(claude["icon"], Value::Null);
        assert_eq!(claude["models"], Value::Null);

        state.saved_keys.insert("K".to_string(), "saved".to_string());
        let refreshed = overview_at(home, &state).unwrap();
        let work = refreshed["items"].as_array().unwrap().iter().find(|item| item["id"] == "work").unwrap();
        assert_eq!(
            work["credential"],
            json!({"source": "saved", "variable": "K", "ready": true, "saved": true})
        );

        let presets = overview["presets"].as_array().unwrap();
        let ids: Vec<&str> = presets.iter().map(|preset| preset["id"].as_str().unwrap()).collect();
        assert_eq!(&ids[..5], &["custom", "copilot", "chatgpt", "ollama", "lmstudio"]);
        assert_eq!(ids.len(), 28);
        assert_eq!(ids[5], "openai");
        assert_eq!(ids[27], "vertex-claude");
        assert_eq!(presets[0]["name"], "Custom compatible service");
        assert_eq!(presets[0]["config"], json!({"provider": "openai-chat", "auth": "api_key"}));
        assert_eq!(
            presets[3]["config"],
            json!({"provider": "openai-chat", "api_base": "http://localhost:11434/v1", "auth": "none"})
        );
        let vertex = presets.iter().find(|preset| preset["id"] == "vertex").unwrap();
        assert_eq!(vertex["signin"], "Not signed in to Google Cloud.");
    }

    #[test]
    fn picker_config_isolates_saved_profiles_from_active_gateway_and_routes_profile_gateway() {
        let dir = tempdir().unwrap();
        let home = dir.path();
        let cwd = dir.path().join("project");
        crate::session_settings::write_settings(
            home,
            &json!({
                "provider": "openai-responses", "model": "gpt-6.1-sol", "api_key_env": "OPENAI_API_KEY",
                "gateway": {"api_base": "https://active-gw.example/v1", "api_key_env": "ACTIVE_KEY"},
                "model_options": {"gpt-6.1-sol": {"context_window": 111}},
                "connections": {
                    "local": {
                        "name": "Local",
                        "config": {"provider": "openai-chat", "api_base": "http://localhost:9000/v1",
                                   "auth": "none", "model": "local-model"}
                    },
                    "gw": {
                        "name": "GW",
                        "config": {"provider": "openai-chat", "model": "custom",
                                   "gateway": {"api_base": "https://gw.example/v1", "api_key_env": "GW_KEY",
                                               "model_providers": {"custom": "openai-chat"}}}
                    },
                    "empty": {"name": "Empty", "config": {"provider": "openai-chat", "auth": "none"}}
                }
            }),
        )
        .unwrap();
        let auth = AuthState::default();
        let local = picker_config_at(home, "local", &cwd, &auth).unwrap();
        assert_eq!(local["provider"], "openai-chat");
        assert_eq!(local["api_base"], "http://localhost:9000/v1");
        assert_eq!(local["model"], "local-model");
        assert_eq!(local["auth"], "none");
        assert_eq!(local["api_key_env"], Value::Null);
        assert_eq!(local["gateway"], Value::Null);
        assert_eq!(local["connection_id"], "local");
        assert!(local.get("accounts").is_none());
        assert!(local.get("model_defaults").is_none());
        assert!(local.get("model_options").is_none());

        let gw = picker_config_at(home, "gw", &cwd, &auth).unwrap();
        assert_eq!(gw["provider"], "openai-chat");
        assert_eq!(gw["api_base"], "https://gw.example/v1");
        assert_eq!(gw["model"], "custom");
        assert_eq!(gw["api_key_env"], "GW_KEY");
        assert_eq!(gw["auth"], "api_key");
        assert_eq!(gw["connection_id"], "gw");
        assert_eq!(gw["gateway"]["api_key_env"], "GW_KEY");
        assert!(gw.get("model_defaults").is_none());

        let empty = picker_config_at(home, "empty", &cwd, &auth).unwrap();
        assert_eq!(empty["model"], Value::Null);
        assert_eq!(empty["api_key_env"], Value::Null);
        assert_eq!(empty["connection_id"], "empty");

        assert_eq!(picker_config_at(home, "missing", &cwd, &auth).unwrap_err(), "Connection not found.");
    }

}
