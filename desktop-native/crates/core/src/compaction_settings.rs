//! `extensions/compaction_settings.py`: the parts new sessions use, plus the shared percentage
//! to native token budget conversion.

use serde_json::{Map, Value, json};

/// `compaction_settings.defaults`: enabled interactive default, with percent 80 unless the saved
/// compaction settings already carry a token threshold.
pub fn defaults(settings: &Map<String, Value>) -> Result<Map<String, Value>, String> {
    let mut value = Map::new();
    value.insert("enabled".to_string(), Value::Bool(true));
    if let Some(compaction) = settings.get("compaction").filter(|value| crate::session_settings::python_truthy(
        Some(value),
    )) {
        let object = compaction
            .as_object()
            .ok_or_else(|| "compaction must be a JSON object".to_string())?;
        for (key, item) in object {
            value.insert(key.clone(), item.clone());
        }
    }
    if !value.contains_key("threshold_tokens") {
        value.entry("threshold_percent".to_string()).or_insert_with(|| json!(80));
    }
    Ok(value)
}

fn percent_number(value: &Value) -> Option<f64> {
    match value {
        Value::Bool(flag) => Some(if *flag { 1.0 } else { 0.0 }),
        Value::Number(number) => number.as_f64(),
        _ => None,
    }
}

/// `compaction_settings.for_window`: turn a saved `threshold_percent` into `threshold_tokens` for
/// an explicit context window (`None` when the window is unknown or zero).
pub fn for_window(value: &Map<String, Value>, window: Option<u64>) -> Result<Map<String, Value>, String> {
    let mut native = value.clone();
    let percent = native.remove("threshold_percent");
    match percent {
        None | Some(Value::Null) => {}
        Some(percent_value) => {
            let percent = percent_number(&percent_value)
                .ok_or_else(|| "compaction.threshold_percent must be greater than 0 and at most 100".to_string())?;
            let tokens = match window.filter(|size| *size > 0) {
                Some(size) => {
                    let scaled = size as f64 * percent / 100.0 + 0.5;
                    if !scaled.is_finite() {
                        return Err("compaction.threshold_tokens must be a positive safe integer".to_string());
                    }
                    Some((scaled.floor() as u64).max(1))
                }
                None => None,
            };
            native.insert(
                "threshold_tokens".to_string(),
                tokens.map(Value::from).unwrap_or(Value::Null),
            );
        }
    }
    Ok(native)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn defaults_seed_enabled_and_percent_only_when_no_token_threshold_is_saved() {
        let empty = Map::new();
        assert_eq!(
            Value::Object(defaults(&empty).unwrap()),
            json!({"enabled": true, "threshold_percent": 80})
        );
        let saved = json!({"compaction": {"threshold_percent": 65, "reserve_tokens": 100}});
        assert_eq!(
            Value::Object(defaults(saved.as_object().unwrap()).unwrap()),
            json!({"enabled": true, "threshold_percent": 65, "reserve_tokens": 100})
        );
        let tokens = json!({"compaction": {"enabled": false, "threshold_tokens": 5000}});
        assert_eq!(
            Value::Object(defaults(tokens.as_object().unwrap()).unwrap()),
            json!({"enabled": false, "threshold_tokens": 5000})
        );
        let disabled = json!({"compaction": null});
        assert_eq!(
            Value::Object(defaults(disabled.as_object().unwrap()).unwrap()),
            json!({"enabled": true, "threshold_percent": 80})
        );
        assert!(defaults(json!({"compaction": ["x"]}).as_object().unwrap()).is_err());
        assert_eq!(
            Value::Object(defaults(json!({"compaction": []}).as_object().unwrap()).unwrap()),
            json!({"enabled": true, "threshold_percent": 80})
        );
    }

    #[test]
    fn for_window_rounds_half_up_and_removes_percent() {
        let value = json!({"enabled": true, "threshold_percent": 65}).as_object().unwrap().clone();
        assert_eq!(
            Value::Object(for_window(&value, Some(100000)).unwrap()),
            json!({"enabled": true, "threshold_tokens": 65000})
        );
        assert_eq!(
            Value::Object(for_window(&value, Some(10)).unwrap()),
            json!({"enabled": true, "threshold_tokens": 7})
        );
        assert_eq!(
            Value::Object(for_window(&value, Some(1)).unwrap()),
            json!({"enabled": true, "threshold_tokens": 1})
        );
        assert_eq!(
            Value::Object(for_window(&value, None).unwrap()),
            json!({"enabled": true, "threshold_tokens": null})
        );
        assert_eq!(
            Value::Object(for_window(&value, Some(0)).unwrap()),
            json!({"enabled": true, "threshold_tokens": null})
        );
        let no_percent = json!({"enabled": true, "threshold_tokens": 42}).as_object().unwrap().clone();
        assert_eq!(
            Value::Object(for_window(&no_percent, Some(100)).unwrap()),
            json!({"enabled": true, "threshold_tokens": 42})
        );
        let null_percent = json!({"threshold_percent": null, "threshold_tokens": 42});
        assert_eq!(
            Value::Object(for_window(null_percent.as_object().unwrap(), Some(100)).unwrap()),
            json!({"threshold_tokens": 42})
        );
    }
}
