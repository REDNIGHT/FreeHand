//! Named connection profiles from `connections.py` and `session.py`: `config_of`, `identity`, `label`,
//! `materialize`, `activate`, `switch_provider` and `set_default_provider`.

use crate::service_presets::{service_label, service_of, service_preset_config};
use crate::session_settings::{
    CONNECTION_SETTINGS, ConnectionIdentity, PROVIDER_SETTINGS, connection_identity, lock_settings, python_truthy,
    read_settings, sync_connection, write_settings,
};
use serde_json::{Map, Value, json};
use std::collections::hash_map::DefaultHasher;
use std::hash::{Hash, Hasher};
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

#[cfg(test)]
mod tests {
    use super::*;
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
                    "api_base": "https://aiplatform.googleapis.com/v1/projects/my-project-1/locations/global/endpoints/openapi",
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
}
