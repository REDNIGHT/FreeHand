//! User settings loading from `session.py`: `settings_path` / `read_settings` / `load_settings` /
//! `unloaded_projects`, including gateway model-provider and compaction validation.

use serde_json::{Map, Value, json};
use std::fs;
use std::io::ErrorKind;
use std::path::{Path, PathBuf};

const MODEL_PROVIDERS_ERROR: &str = "gateway.model_providers must map model IDs or prefixes ending in * to \
openai-responses, openai-chat or anthropic.";
const SAFE_INTEGER_MAX: i64 = 9_007_199_254_740_991;

fn python_truthy(value: Option<&Value>) -> bool {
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

fn validate_model_providers(rules: &Value) -> Result<(), String> {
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

fn validate_compaction(value: Option<&Value>) -> Result<(), String> {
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

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::tempdir;

    fn write_settings(home: &Path, value: Value) {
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
        write_settings(dir.path(), good.clone());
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
            write_settings(dir.path(), bad);
            assert_eq!(read_settings(dir.path()).unwrap_err(), MODEL_PROVIDERS_ERROR);
        }
        let ignored = json!({"gateway": null, "compaction": null});
        write_settings(dir.path(), ignored.clone());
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
            write_settings(dir.path(), good.clone());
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
            write_settings(dir.path(), value);
            let error = read_settings(dir.path()).unwrap_err();
            assert_eq!(error, format!("{}: {message}", settings_path(dir.path()).display()));
        }
        write_settings(dir.path(), json!({"compaction": {"x": 1}, "web_projects": {"unloaded": {"/a": 1}}}));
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
        write_settings(dir.path(), json!({"gateway": "text"}));
        assert_eq!(gateway(dir.path()), None);
        write_settings(dir.path(), json!({"gateway": {"api_base": ""}}));
        assert_eq!(gateway(dir.path()), None);
        let gw = json!({"gateway": {"api_base": "https://gw.example/v1", "api_key_env": "K"}});
        write_settings(dir.path(), gw.clone());
        assert_eq!(gateway(dir.path()), gw.get("gateway").cloned());

        let mut cfg = Map::new();
        cfg.insert("progress_updates".to_string(), json!(true));
        cfg.insert("request_user_input".to_string(), json!(false));
        cfg.insert("next_question".to_string(), json!(0));
        cfg.insert("keep".to_string(), json!("x"));
        write_settings(dir.path(), json!({"progress_updates": false, "request_user_input": "no",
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
        write_settings(dir.path(), json!({"progress_updates": true, "next_question": false}));
        let result = apply_conversation_settings(dir.path(), &mut cfg);
        assert_eq!(result, ConversationSettings { changed: true, reload_prompt: true });
        assert_eq!(cfg["progress_updates"], true);
        assert_eq!(cfg["next_question"], false);
        assert_eq!(cfg["request_user_input"], true);

        let mut only_next = Map::new();
        only_next.insert("progress_updates".to_string(), json!(true));
        only_next.insert("request_user_input".to_string(), json!(true));
        write_settings(dir.path(), json!({"next_question": true}));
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
            write_settings(dir.path(), value);
            assert_eq!(unloaded_projects(dir.path()), expected);
        }
    }
}
