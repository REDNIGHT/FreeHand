//! `session.new_config`: the config a new session in a folder receives from the saved settings,
//! an optional restored saved connection, run overrides, the model catalog and the compaction defaults.

use crate::compaction_settings;
use crate::session_model::{
    AuthState, DEFAULT_REASONING_EFFORT, RESPONSES, context_window_with, fit_effort, model_changes, model_efforts,
    models_cache_at, provider_key_env,
};
use crate::session_settings::{
    CONNECTION_SETTINGS, PROVIDER_SETTINGS, gateway_route, load_settings, provider_defaults, python_string,
    python_truthy,
};
use crate::model_metadata::{EffortTable, clean_efforts};
use serde_json::{Map, Value, json};
use std::path::Path;

pub const DEFAULT_MODEL: &str = "gpt-6.1-sol";
pub const USER_SETTINGS: [&str; 25] = [
    "model",
    "reasoning_effort",
    "api_base",
    "auth",
    "api_key_env",
    "bash_timeout_s",
    "request_extra",
    "shell_environment_policy",
    "retry_budget_s",
    "request_max_retries",
    "stream_max_retries",
    "unbounded_connection_retries",
    "stream_idle_timeout_ms",
    "compaction",
    "progress_updates",
    "request_user_input",
    "next_question",
    "send_reasoning",
    "image_max_bytes",
    "context_window",
    "max_output_tokens",
    "model_options",
    "service_tier",
    "cache_keepalive_s",
    "cache_keepalive_max",
];

const MODEL_DEFAULTS_KEYS: [&str; 6] = [
    "reasoning_effort",
    "context_window",
    "max_output_tokens",
    "image_max_bytes",
    "request_extra",
    "service_tier",
];

fn truthy(value: Option<&Value>) -> bool {
    python_truthy(value)
}

/// `session.DEFAULT_MODELS.get(provider)`: a JSON value because Chat Completions has no default model.
pub fn default_model_for(provider: &str) -> Value {
    match provider {
        RESPONSES => Value::String(DEFAULT_MODEL.to_string()),
        "anthropic" => Value::String("claude-opus-5-5".to_string()),
        "copilot" => Value::String("auto".to_string()),
        _ => Value::Null,
    }
}

/// `session.new_config` with explicit inputs: settings `None` reads `$FREEHAND_HOME/config.json`
/// through `load_settings`; models/efforts come from `$FREEHAND_HOME/models.json` once.
#[allow(clippy::too_many_arguments)]
pub fn new_config_at(
    home: &Path,
    cwd: &Path,
    interactive: bool,
    overrides: Option<&Map<String, Value>>,
    connection: Option<&Map<String, Value>>,
    settings: Option<&Map<String, Value>>,
    auth: &AuthState,
) -> Result<Value, String> {
    let loaded: Map<String, Value>;
    let mut settings = match settings {
        Some(settings) => settings.clone(),
        None => {
            loaded = load_settings(home).as_object().cloned().unwrap_or_default();
            loaded.clone()
        }
    };
    if let Some(connection) = connection {
        for key in CONNECTION_SETTINGS {
            settings.remove(key);
        }
        for key in CONNECTION_SETTINGS {
            if let Some(value) = connection.get(key) {
                settings.insert(key.to_string(), value.clone());
            }
        }
        if let Some(defaults) = connection.get("model_defaults").and_then(Value::as_object) {
            for (key, value) in defaults {
                if CONNECTION_SETTINGS.contains(&key.as_str()) {
                    settings.insert(key.clone(), value.clone());
                }
            }
        }
        settings.insert(
            "active_connection".to_string(),
            connection.get("connection_id").cloned().unwrap_or(Value::Null),
        );
    }

    let mut gateway = settings
        .get("gateway")
        .and_then(Value::as_object)
        .filter(|gateway| truthy(gateway.get("api_base")))
        .map(|gateway| Value::Object(gateway.clone()));
    if overrides.is_some_and(|map| truthy(map.get("provider"))) {
        gateway = None;
    }
    let mut route: Option<Value> = None;
    if let Some(gateway_value) = &gateway {
        let raw_model = overrides
            .and_then(|map| map.get("model"))
            .filter(|value| truthy(Some(value)))
            .or_else(|| settings.get("model").filter(|value| truthy(Some(value))))
            .map(python_string)
            .unwrap_or_else(|| DEFAULT_MODEL.to_string());
        let mut route_map = Map::new();
        route_map.insert("model".to_string(), Value::String(raw_model.clone()));
        if let Some(Value::Object(route_fields)) = Some(gateway_route(&raw_model, gateway_value)?) {
            for (key, value) in route_fields {
                route_map.insert(key, value);
            }
        }
        route = Some(Value::Object(route_map));
    }

    let name = route
        .as_ref()
        .and_then(|value| value.get("provider"))
        .filter(|value| truthy(Some(value)))
        .or_else(|| overrides.and_then(|map| map.get("provider")).filter(|value| truthy(Some(value))))
        .or_else(|| settings.get("provider").filter(|value| truthy(Some(value))))
        .map(python_string)
        .unwrap_or_else(|| RESPONSES.to_string());
    let (default_base, _) = provider_defaults(&name).ok_or_else(|| {
        format!("unknown provider '{name}'; choose one of openai-responses, openai-chat, anthropic, copilot")
    })?;

    let mut config = Map::new();
    config.insert("provider".to_string(), Value::String(name.clone()));
    config.insert("model".to_string(), default_model_for(&name));
    config.insert("reasoning_effort".to_string(), json!(DEFAULT_REASONING_EFFORT));
    config.insert("workdir".to_string(), Value::String(cwd.to_string_lossy().into_owned()));
    config.insert("auth".to_string(), json!("auto"));
    config.insert("api_key_env".to_string(), Value::Null);
    config.insert("retry_budget_s".to_string(), Value::Null);
    if !default_base.is_empty() {
        config.insert("api_base".to_string(), Value::String(default_base.to_string()));
    }
    let settings_provider = settings
        .get("provider")
        .filter(|value| truthy(Some(value)))
        .map(python_string)
        .unwrap_or_else(|| RESPONSES.to_string());
    let same = route.is_some() || settings_provider == name;
    for (key, value) in &settings {
        if USER_SETTINGS.contains(&key.as_str()) && (same || !PROVIDER_SETTINGS.contains(&key.as_str())) {
            config.insert(key.clone(), value.clone());
        }
    }
    if let Some(Value::Object(route_fields)) = route {
        for (key, value) in route_fields {
            config.insert(key, value);
        }
    }
    if interactive {
        config.insert("max_turns".to_string(), Value::Null);
        config.insert("reasoning_summary".to_string(), json!("auto"));
        config.entry("progress_updates".to_string()).or_insert(Value::Bool(true));
        let compaction = compaction_settings::defaults(&config)?;
        config.insert("compaction".to_string(), Value::Object(compaction));
    }
    config.insert("gateway".to_string(), gateway.unwrap_or(Value::Null));
    let connection_id = settings
        .get("active_connection")
        .filter(|value| truthy(Some(value)))
        .cloned()
        .unwrap_or_else(|| json!("current"));
    config.insert("connection_id".to_string(), connection_id);
    let mut model_defaults = Map::new();
    for key in MODEL_DEFAULTS_KEYS {
        let value = overrides
            .and_then(|map| map.get(key))
            .cloned()
            .or_else(|| config.get(key).cloned())
            .unwrap_or(Value::Null);
        model_defaults.insert(key.to_string(), value);
    }
    config.insert("model_defaults".to_string(), Value::Object(model_defaults));

    let model = overrides
        .and_then(|map| map.get("model"))
        .filter(|value| truthy(Some(value)))
        .or_else(|| config.get("model").filter(|value| truthy(Some(value))))
        .map(python_string)
        .unwrap_or_default();
    let cache = models_cache_at(home);
    let empty = Map::new();
    let known = cache.get("models").and_then(Value::as_object).unwrap_or(&empty);
    let synced = match cache.get("efforts") {
        Some(efforts) => clean_efforts(efforts),
        None => EffortTable::new(),
    };
    let changes = model_changes(&config, &model, |name| context_window_with(name, known), &synced, auth);
    for (key, value) in changes {
        config.insert(key, value);
    }
    if let Some(overrides) = overrides {
        for (key, value) in overrides {
            config.insert(key.clone(), value.clone());
        }
    }
    if !config.contains_key("context_window") {
        let window = config
            .get("model")
            .filter(|value| truthy(Some(value)))
            .map(python_string)
            .and_then(|name| context_window_with(&name, known));
        config.insert(
            "context_window".to_string(),
            window.map(Value::from).unwrap_or(Value::Null),
        );
    }
    if config.get("reasoning_effort").and_then(Value::as_str) != Some("persistent") {
        let effort = config.get("reasoning_effort").cloned().unwrap_or(Value::Null);
        let offered = model_efforts(&config, None, &synced, auth);
        config.insert("reasoning_effort".to_string(), fit_effort(&effort, &offered));
    }
    if let Some(compaction) = config.get("compaction").filter(|value| truthy(Some(value))) {
        if let Some(compaction) = compaction.as_object() {
            if compaction.contains_key("threshold_percent") {
                let window = config.get("context_window").and_then(Value::as_u64);
                let native = compaction_settings::for_window(compaction, window)?;
                config.insert("compaction".to_string(), Value::Object(native));
            }
        }
    }
    let final_provider = config
        .get("provider")
        .filter(|value| truthy(Some(value)))
        .map(python_string)
        .unwrap_or_else(|| RESPONSES.to_string());
    let (base, env) = provider_defaults(&final_provider).ok_or_else(|| {
        format!("unknown provider '{final_provider}'; choose one of openai-responses, openai-chat, anthropic, copilot")
    })?;
    let key_env = provider_key_env(&config, base, env);
    config.insert(
        "api_key_env".to_string(),
        if key_env.is_empty() { Value::Null } else { Value::String(key_env) },
    );
    Ok(Value::Object(config))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::session_settings::write_settings;
    use serde_json::json;
    use std::collections::BTreeMap;
    use tempfile::tempdir;

    #[test]
    fn interactive_and_headless_defaults_follow_settings_and_compaction_percent() {
        let dir = tempdir().unwrap();
        let home = dir.path();
        let cwd = dir.path().join("project");
        let auth = AuthState::default();

        let headless = new_config_at(home, &cwd, false, None, None, Some(&Map::new()), &auth).unwrap();
        assert_eq!(headless["provider"], "openai-responses");
        assert_eq!(headless["model"], "gpt-6.1-sol");
        assert_eq!(headless["api_base"], "https://api.openai.com/v1");
        assert_eq!(headless["workdir"], cwd.to_string_lossy().as_ref());
        assert_eq!(headless["auth"], "auto");
        assert_eq!(headless["api_key_env"], "OPENAI_API_KEY");
        assert_eq!(headless["context_window"], 500000);
        assert_eq!(headless["connection_id"], "current");
        assert_eq!(headless["gateway"], Value::Null);
        assert_eq!(headless["reasoning_effort"], "high");
        assert!(headless.get("compaction").is_none());
        assert!(headless.get("max_turns").is_none());
        assert!(headless.get("reasoning_summary").is_none());
        assert_eq!(headless["model_defaults"]["reasoning_effort"], "high");
        assert_eq!(headless["model_defaults"]["context_window"], Value::Null);

        let settings = json!({"context_window": 100000}).as_object().unwrap().clone();
        let interactive = new_config_at(home, &cwd, true, None, None, Some(&settings), &auth).unwrap();
        assert_eq!(interactive["context_window"], 100000);
        assert_eq!(interactive["max_turns"], Value::Null);
        assert_eq!(interactive["reasoning_summary"], "auto");
        assert_eq!(interactive["progress_updates"], true);
        assert_eq!(
            interactive["compaction"],
            json!({"enabled": true, "threshold_tokens": 80000})
        );

        write_settings(home, &json!({"context_window": 100000, "compaction": {"threshold_percent": 65}})).unwrap();
        let saved = new_config_at(home, &cwd, true, None, None, None, &auth).unwrap();
        assert_eq!(saved["compaction"], json!({"enabled": true, "threshold_tokens": 65000}));
        let progress = json!({"progress_updates": false, "compaction": {"enabled": false}});
        let kept = new_config_at(home, &cwd, true, None, None, progress.as_object(), &auth).unwrap();
        assert_eq!(kept["progress_updates"], false);
        assert_eq!(kept["compaction"], json!({"enabled": false, "threshold_tokens": 400000}));
    }

    #[test]
    fn provider_overrides_gateway_routes_connection_restore_and_model_options() {
        let dir = tempdir().unwrap();
        let home = dir.path();
        let cwd = dir.path().join("project");
        let auth = AuthState::default();

        let settings = json!({
            "provider": "openai-responses", "model": "gpt-6.1-sol", "api_key_env": "OPENAI_API_KEY",
            "reasoning_effort": "low", "request_max_retries": 4, "send_reasoning": true,
            "gateway": {"api_base": "https://gateway.example/v1/", "api_key_env": "GW_KEY",
                        "model_providers": {"claude-private": "anthropic"}}
        })
        .as_object()
        .unwrap()
        .clone();
        let overrides = json!({"model": "claude-private"}).as_object().unwrap().clone();
        let gateway = new_config_at(home, &cwd, true, Some(&overrides), None, Some(&settings), &auth).unwrap();
        assert_eq!(gateway["provider"], "anthropic");
        assert_eq!(gateway["model"], "claude-private");
        assert_eq!(gateway["api_base"], "https://gateway.example");
        assert_eq!(gateway["api_key_env"], "GW_KEY");
        assert_eq!(gateway["auth"], "api_key");
        assert_eq!(gateway["request_max_retries"], 4);
        assert_eq!(gateway["send_reasoning"], true);
        assert_eq!(gateway["gateway"]["api_key_env"], "GW_KEY");
        assert_eq!(gateway["connection_id"], "current");

        let override_provider = json!({
            "provider": "openai-chat", "api_base": "https://custom.example/v1", "model": "m",
            "reasoning_effort": "max"
        })
        .as_object()
        .unwrap()
        .clone();
        let custom = new_config_at(
            home,
            &cwd,
            false,
            Some(&override_provider),
            None,
            Some(&settings),
            &auth,
        )
        .unwrap();
        assert_eq!(custom["provider"], "openai-chat");
        assert_eq!(custom["api_base"], "https://custom.example/v1");
        assert_eq!(custom["api_key_env"], Value::Null);
        assert_eq!(custom["gateway"], Value::Null);
        assert_eq!(custom["model"], "m");
        assert_eq!(custom["reasoning_effort"], "max");
        assert_eq!(custom["request_max_retries"], 4);

        let saved = json!({
            "provider": "openai-chat", "api_base": "http://localhost:9000/v1", "auth": "none",
            "model": "small", "reasoning_effort": "low", "max_output_tokens": 800,
            "image_max_bytes": 3000000,
            "model_options": {"small": {"context_window": 32000, "max_output_tokens": 300,
                                        "image_max_bytes": 500000, "request_extra": {"temperature": 0.2}},
                              "large": {"context_window": 200000, "reasoning_effort": "high"}}
        });
        let connection = json!({
            "connection_id": "conn-1",
            "provider": "openai-chat", "api_base": "http://localhost:9000/v1", "auth": "none", "model": "small",
            "reasoning_effort": "low", "max_output_tokens": 800, "image_max_bytes": 3000000,
            "model_options": saved["model_options"],
            "model_defaults": {"reasoning_effort": "low", "context_window": 64000, "max_output_tokens": 800,
                               "image_max_bytes": 3000000, "request_extra": null, "service_tier": null}
        });
        let active_settings = json!({
            "provider": "openai-chat", "api_base": "http://localhost:9000/v1", "auth": "none", "model": "small",
            "reasoning_effort": "low", "max_output_tokens": 800, "image_max_bytes": 3000000,
            "model_options": saved["model_options"],
            "gateway": {"api_base": "https://old-gateway/v1", "api_key_env": "OLD_KEY"},
            "active_connection": "other"
        });
        let restored = new_config_at(
            home,
            &cwd,
            false,
            None,
            connection.as_object(),
            active_settings.as_object(),
            &auth,
        )
        .unwrap();
        assert_eq!(restored["provider"], "openai-chat");
        assert_eq!(restored["api_base"], "http://localhost:9000/v1");
        assert_eq!(restored["gateway"], Value::Null);
        assert_eq!(restored["connection_id"], "conn-1");
        assert_eq!(restored["context_window"], 32000);
        assert_eq!(restored["max_output_tokens"], 300);
        assert_eq!(restored["image_max_bytes"], 500000);
        assert_eq!(restored["reasoning_effort"], "low");
        assert_eq!(restored["request_extra"], json!({"temperature": 0.2}));
        assert_eq!(restored["model_defaults"]["context_window"], 64000);
        assert_eq!(restored["model_defaults"]["reasoning_effort"], "low");
        assert_eq!(restored["api_key_env"], Value::Null);

        let large = json!({"model": "large"}).as_object().unwrap().clone();
        let switched = new_config_at(
            home,
            &cwd,
            false,
            Some(&large),
            connection.as_object(),
            active_settings.as_object(),
            &auth,
        )
        .unwrap();
        assert_eq!(switched["model"], "large");
        assert_eq!(switched["context_window"], 200000);
        assert_eq!(switched["max_output_tokens"], 800);
        assert_eq!(switched["request_extra"], Value::Null);
        assert_eq!(switched["reasoning_effort"], "high");
        assert_eq!(switched["image_max_bytes"], 3000000);
    }

    #[test]
    fn catalog_efforts_and_own_address_key_rules_apply_last() {
        let dir = tempdir().unwrap();
        let home = dir.path();
        let cwd = dir.path().join("project");
        let auth = AuthState::default();
        let models = json!({
            "models": {"catalog-coder": {"context_window": 64000}},
            "efforts": {"api.example": {"catalog-coder": "low high"}}
        });
        std::fs::write(home.join("models.json"), models.to_string()).unwrap();
        let settings = json!({
            "provider": "openai-chat", "api_base": "https://api.example/v1", "model": "catalog-coder",
            "reasoning_effort": "max"
        });
        let cfg = new_config_at(
            home,
            &cwd,
            false,
            None,
            None,
            settings.as_object(),
            &auth,
        )
        .unwrap();
        assert_eq!(cfg["context_window"], 64000);
        assert_eq!(cfg["reasoning_effort"], "high");
        assert_eq!(cfg["api_key_env"], Value::Null);

        let anthropic = json!({"provider": "anthropic"}).as_object().unwrap().clone();
        let own = new_config_at(home, &cwd, false, None, None, Some(&anthropic), &auth).unwrap();
        assert_eq!(own["api_base"], "https://api.anthropic.com");
        assert_eq!(own["api_key_env"], "ANTHROPIC_API_KEY");
        let custom = json!({"provider": "anthropic", "api_key_env": "CUSTOM_KEY"})
            .as_object()
            .unwrap()
            .clone();
        let named = new_config_at(home, &cwd, false, None, None, Some(&custom), &auth).unwrap();
        assert_eq!(named["api_key_env"], "CUSTOM_KEY");
        let remote = json!({"provider": "anthropic", "api_base": "https://proxy.example/v1"})
            .as_object()
            .unwrap()
            .clone();
        let elsewhere = new_config_at(home, &cwd, false, None, None, Some(&remote), &auth).unwrap();
        assert_eq!(elsewhere["api_key_env"], Value::Null);

        let mut api_key_auth = AuthState { has_login: false, api_keys: BTreeMap::new() };
        api_key_auth.api_keys.insert("OPENAI_API_KEY".to_string(), "key".to_string());
        let persistent = json!({"provider": "openai-responses", "model": "gpt-6.3-astra"});
        let astra = new_config_at(
            home,
            &cwd,
            true,
            None,
            None,
            persistent.as_object(),
            &api_key_auth,
        )
        .unwrap();
        assert_eq!(astra["reasoning_effort"], "high");
        assert_eq!(astra["context_window"], 1000000);
        assert_eq!(astra["compaction"]["threshold_tokens"], 800000);
    }
}
