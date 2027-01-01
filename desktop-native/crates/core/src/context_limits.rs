//! Context window overrides scoped to the selected connection and model.
//! Pure port of `extensions/context_limits.py`.

use serde_json::{Map, Value};

fn truthy(value: Option<&Value>) -> bool {
    match value {
        None | Some(Value::Null) => false,
        Some(Value::Bool(flag)) => *flag,
        Some(Value::Number(number)) => number.as_f64().map(|n| n != 0.0).unwrap_or(false),
        Some(Value::String(text)) => !text.is_empty(),
        Some(Value::Array(items)) => !items.is_empty(),
        Some(Value::Object(map)) => !map.is_empty(),
    }
}

fn number_value(value: Option<&Value>) -> Option<u64> {
    value.and_then(Value::as_u64).filter(|value| *value != 0)
}

/// `_window_key(config, model) = f"{config.get('connection_id') or 'current'}/{model}"`.
pub fn window_key(config: &Value, model: &str) -> String {
    let connection = config
        .get("connection_id")
        .and_then(Value::as_str)
        .filter(|text| !text.is_empty())
        .unwrap_or("current");
    format!("{connection}/{model}")
}

/// `resolve(config, model, lookup)`: conversation override → connection model option → connection
/// defaults → catalog lookup. Copilot `auto` never falls through to a shared catalog model named `auto`.
pub fn resolve(config: &Value, model: &str, lookup: impl FnOnce(&str) -> Option<u64>) -> Option<u64> {
    let key = window_key(config, model);
    let manual = config
        .get("session_windows")
        .and_then(|windows| windows.get(&key));
    let option = config
        .get("model_options")
        .and_then(|options| options.get(model))
        .and_then(|option| option.get("context_window"));
    let default = config
        .get("model_defaults")
        .and_then(|defaults| defaults.get("context_window"));
    let window = [manual, option, default].into_iter().find_map(number_value);
    if let Some(window) = window {
        return Some(window);
    }
    let copilot_auto = config.get("provider").and_then(Value::as_str) == Some("copilot")
        && model == "auto";
    if copilot_auto {
        return None;
    }
    lookup(model)
}

/// `set_window(config, value, lookup)`: mutate only the conversation override and recompute the
/// effective window from the merged config. `None` removes the key.
pub fn set_window(
    config: &Value,
    value: Option<u64>,
    lookup: impl FnOnce(&str) -> Option<u64>,
) -> Value {
    let model = config
        .get("model")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    let mut windows = config
        .get("session_windows")
        .and_then(Value::as_object)
        .cloned()
        .unwrap_or_default();
    let key = window_key(config, &model);
    match value {
        Some(value) => {
            windows.insert(key, Value::from(value));
        }
        None => {
            windows.remove(&key);
        }
    }
    let mut merged = config.clone();
    if let Some(object) = merged.as_object_mut() {
        object.insert("session_windows".into(), Value::Object(windows.clone()));
    }
    let window = resolve(&merged, &model, lookup);
    let mut out = Map::new();
    out.insert("session_windows".into(), Value::Object(windows));
    out.insert(
        "context_window".into(),
        window.map(Value::from).unwrap_or(Value::Null),
    );
    Value::Object(out)
}

/// `fill_missing_window`: only resolves when `context_window` is still null/absent and a model exists.
pub fn fill_missing_window(
    config: &mut Value,
    lookup: impl FnOnce(&str) -> Option<u64>,
) -> Option<u64> {
    if config.get("context_window").is_some_and(|value| !value.is_null()) {
        return None;
    }
    let model = config.get("model").and_then(Value::as_str)?.to_string();
    if model.is_empty() {
        return None;
    }
    let window = resolve(config, &model, lookup).filter(|window| truthy(Some(&Value::from(*window))));
    if let Some(window) = window {
        if let Some(object) = config.as_object_mut() {
            object.insert("context_window".into(), Value::from(window));
        }
    }
    window
}

/// `apply_override(config, changes, removed)`: after moving a session to another connection, restore
/// the destination override if present and keep `context_window` out of the removed-key list.
pub fn apply_override(config: &Value, changes: &mut Value, removed: &mut Vec<String>) -> bool {
    let Some(model) = changes.get("model").and_then(Value::as_str) else {
        return false;
    };
    let key = window_key(changes, model);
    let window = config
        .get("session_windows")
        .and_then(|windows| windows.get(&key))
        .cloned();
    let Some(window) = window.filter(|value| truthy(Some(value))) else {
        return false;
    };
    if let Some(object) = changes.as_object_mut() {
        object.insert("context_window".into(), window);
    }
    removed.retain(|key| key != "context_window");
    true
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn resolve_prefers_override_then_model_then_defaults_then_catalog() {
        let mut config = json!({
            "connection_id": "conn",
            "model": "gpt-5",
            "session_windows": {"conn/gpt-5": 100},
            "model_options": {"gpt-5": {"context_window": 200}},
            "model_defaults": {"context_window": 300}
        });
        assert_eq!(window_key(&config, "gpt-5"), "conn/gpt-5");
        assert_eq!(resolve(&config, "gpt-5", |_| Some(400)), Some(100));
        config["session_windows"] = json!({});
        assert_eq!(resolve(&config, "gpt-5", |_| Some(400)), Some(200));
        config["model_options"] = json!({});
        assert_eq!(resolve(&config, "gpt-5", |_| Some(400)), Some(300));
        config["model_defaults"] = json!({});
        assert_eq!(resolve(&config, "gpt-5", |_| Some(400)), Some(400));
        // A zero/empty value is falsy and skipped like Python's `or`.
        config["session_windows"] = json!({"current/gpt-5": 0});
        assert_eq!(resolve(&config, "gpt-5", |_| Some(400)), Some(400));
        assert_eq!(window_key(&json!({}), "m"), "current/m");
        assert_eq!(resolve(&json!({}), "m", |_| None), None);
    }

    #[test]
    fn copilot_auto_does_not_use_shared_catalog_auto() {
        let config = json!({"provider": "copilot", "model": "auto"});
        assert_eq!(resolve(&config, "auto", |_| Some(1000)), None);
        assert_eq!(
            resolve(
                &json!({"provider": "copilot", "model": "auto", "model_options": {"auto": {"context_window": 500}}}),
                "auto",
                |_| Some(1000),
            ),
            Some(500)
        );
        assert_eq!(resolve(&json!({"provider": "openai", "model": "auto"}), "auto", |_| Some(1000)), Some(1000));
    }

    #[test]
    fn set_window_fill_missing_and_apply_override() {
        let config = json!({
            "connection_id": "c", "model": "m",
            "session_windows": {"c/m": 10, "x/m": 20},
            "model_options": {"m": {"context_window": 30}},
            "context_window": 10
        });
        let out = set_window(&config, Some(50), |_| Some(99));
        assert_eq!(out["session_windows"]["c/m"], 50);
        assert_eq!(out["session_windows"]["x/m"], 20);
        assert_eq!(out["context_window"], 50);
        let removed = set_window(&config, None, |_| Some(99));
        assert!(removed["session_windows"].get("c/m").is_none());
        assert_eq!(removed["context_window"], 30);

        let mut missing = json!({"model": "m"});
        assert_eq!(fill_missing_window(&mut missing, |_| Some(77)), Some(77));
        assert_eq!(missing["context_window"], 77);
        // Existing non-null windows are left untouched.
        let mut known = json!({"model": "m", "context_window": 1});
        assert_eq!(fill_missing_window(&mut known, |_| Some(77)), None);
        assert_eq!(known["context_window"], 1);

        let mut changes = json!({
            "connection_id": "c", "model": "m",
            "session_windows": {"c/m": 12}, "context_window": 99
        });
        let destination = json!({"session_windows": {"c/m": 12}});
        let mut removed = vec!["context_window".to_string(), "model".to_string()];
        assert!(apply_override(&destination, &mut changes, &mut removed));
        assert_eq!(changes["context_window"], 12);
        assert_eq!(removed, vec!["model".to_string()]);
        let mut removed = vec!["context_window".to_string()];
        assert!(!apply_override(&config, &mut json!({"connection_id": "c", "model": "zz"}), &mut removed));
        assert_eq!(removed, vec!["context_window".to_string()]);
    }
}
