//! Offline model capability metadata: pure port of `freehand/modelmetadata.py`.
//!
//! The bundled snapshot is the repository's `src/freehand/model-metadata.json`, compiled in so the core layer
//! stays headless and offline. Catalog sync tables arrive as plain JSON values from callers.

use serde_json::{Map, Value, json};
use std::collections::{BTreeMap, BTreeSet};
use std::sync::OnceLock;

pub const LIMITS: [&str; 2] = ["context_window", "max_output_tokens"];
pub const LEVELS: [&str; 6] = ["none", "low", "medium", "high", "xhigh", "max"];
pub const DEFAULT_EFFORTS: [&str; 5] = ["low", "medium", "high", "xhigh", "max"];

pub const HOST_PROVIDERS: [(&str, &str); 13] = [
    ("api.openai.com", "openai"),
    ("chatgpt.com", "openai"),
    ("api.anthropic.com", "anthropic"),
    ("generativelanguage.googleapis.com", "google"),
    ("api.x.ai", "xai"),
    ("api.groq.com", "groq"),
    ("api.mistral.ai", "mistral"),
    ("amazonaws.com", "amazon-bedrock"),
    ("openai.azure.com", "azure"),
    ("services.ai.azure.com", "azure-cognitive-services"),
    ("services.ai.azure.com", "azure"),
    ("aiplatform.googleapis.com", "google-vertex"),
    ("aiplatform.googleapis.com", "google-vertex-anthropic"),
];

pub type EffortTable = BTreeMap<String, BTreeMap<String, String>>;

const BUNDLED_JSON: &str = include_str!("../../../../src/freehand/model-metadata.json");

fn positive_limit(value: Option<&Value>) -> Option<i64> {
    match value {
        Some(Value::Number(number)) if !number.is_f64() => {
            number.as_i64().filter(|value| *value > 0 && *value <= 100_000_000)
        }
        _ => None,
    }
}

/// `modelmetadata.clean`: only public, well-formed capability fields pass.
pub fn clean(value: &Value) -> Map<String, Value> {
    let mut result = Map::new();
    let Some(object) = value.as_object() else {
        return result;
    };
    for key in LIMITS {
        if let Some(limit) = positive_limit(object.get(key)) {
            result.insert(key.to_string(), json!(limit));
        }
    }
    if let Some(Value::Array(items)) = object.get("input_modalities") {
        let valid = !items.is_empty() && items.iter().all(|item| item.as_str().is_some_and(|text| !text.is_empty()));
        if valid {
            let sorted: BTreeSet<String> = items
                .iter()
                .filter_map(|item| item.as_str().map(str::to_string))
                .collect();
            result.insert(
                "input_modalities".to_string(),
                Value::Array(sorted.into_iter().map(Value::String).collect()),
            );
        }
    }
    if let Some(Value::Bool(flag)) = object.get("reasoning") {
        result.insert("reasoning".to_string(), Value::Bool(*flag));
    }
    result
}

/// `modelmetadata.capabilities`: flatten a catalog entry's limit/modalities blocks before cleaning.
pub fn capabilities(info: &Value) -> Map<String, Value> {
    let mut raw = Map::new();
    if let Some(limits) = info.get("limit").and_then(Value::as_object) {
        if let Some(context) = limits.get("context") {
            raw.insert("context_window".to_string(), context.clone());
        }
        if let Some(output) = limits.get("output") {
            raw.insert("max_output_tokens".to_string(), output.clone());
        }
    }
    if let Some(modalities) = info.get("modalities").and_then(Value::as_object) {
        if let Some(input) = modalities.get("input") {
            raw.insert("input_modalities".to_string(), input.clone());
        }
    }
    if let Some(reasoning) = info.get("reasoning") {
        raw.insert("reasoning".to_string(), reasoning.clone());
    }
    clean(&Value::Object(raw))
}

/// `modelmetadata.build`: exact IDs win; bare aliases only appear when they cannot shadow one.
pub fn build(catalog: &Value) -> BTreeMap<String, Map<String, Value>> {
    let Some(providers) = catalog.as_object() else {
        return BTreeMap::new();
    };
    let mut groups: BTreeMap<String, Vec<Map<String, Value>>> = BTreeMap::new();
    for provider in providers.values() {
        let Some(models) = provider.get("models").and_then(Value::as_object) else {
            continue;
        };
        for (name, info) in models {
            if name.is_empty() || !info.is_object() {
                continue;
            }
            let entry = capabilities(info);
            if !entry.is_empty() {
                groups.entry(name.clone()).or_default().push(entry);
            }
        }
    }
    let mut aliases: BTreeMap<String, Vec<Map<String, Value>>> = BTreeMap::new();
    for (name, entries) in &groups {
        let bare = name.rsplit('/').next().unwrap_or("");
        if !bare.is_empty() && !groups.contains_key(bare) {
            aliases.entry(bare.to_string()).or_default().extend(entries.iter().cloned());
        }
    }
    let mut all = groups;
    for (bare, entries) in aliases {
        all.entry(bare).or_default().extend(entries);
    }
    let mut result = BTreeMap::new();
    for (name, entries) in all {
        let mut merged = Map::new();
        for key in LIMITS {
            let values: Vec<i64> = entries
                .iter()
                .filter_map(|entry| entry.get(key).and_then(Value::as_i64))
                .collect();
            if let Some(min) = values.into_iter().min() {
                merged.insert(key.to_string(), json!(min));
            }
        }
        let inputs: Vec<BTreeSet<String>> = entries
            .iter()
            .filter_map(|entry| entry.get("input_modalities").and_then(Value::as_array))
            .map(|items| {
                items
                    .iter()
                    .filter_map(|item| item.as_str().map(str::to_string))
                    .collect()
            })
            .collect();
        if let Some((first, rest)) = inputs.split_first() {
            let intersection: BTreeSet<String> = first
                .iter()
                .filter(|item| rest.iter().all(|other| other.contains(*item)))
                .cloned()
                .collect();
            merged.insert(
                "input_modalities".to_string(),
                Value::Array(intersection.into_iter().map(Value::String).collect()),
            );
        }
        let reasoning: Vec<bool> = entries
            .iter()
            .filter_map(|entry| entry.get("reasoning").and_then(Value::as_bool))
            .collect();
        if !reasoning.is_empty() {
            merged.insert("reasoning".to_string(), Value::Bool(reasoning.iter().all(|flag| *flag)));
        }
        result.insert(name, clean(&Value::Object(merged)));
    }
    result
}

/// `modelmetadata.effort_levels`: levels as one string, `""` when thinking cannot be set, `None` when unknown.
pub fn effort_levels(options: Option<&Value>) -> Option<String> {
    let Some(Value::Array(options)) = options else {
        return None;
    };
    if options.is_empty() {
        return Some(String::new());
    }
    let mut levels: BTreeSet<String> = BTreeSet::new();
    let mut toggle = false;
    let mut known = false;
    for option in options {
        let Some(object) = option.as_object() else {
            continue;
        };
        match object.get("type").and_then(Value::as_str) {
            Some("effort") => {
                if let Some(Value::Array(values)) = object.get("values") {
                    known = true;
                    for value in values {
                        if let Some(level) = value.as_str().filter(|level| LEVELS.contains(level)) {
                            levels.insert(level.to_string());
                        }
                    }
                }
            }
            Some("toggle") => {
                known = true;
                toggle = true;
            }
            _ => {}
        }
    }
    if !known {
        return None;
    }
    if toggle {
        levels.insert("none".to_string());
        if levels.len() == 1 && levels.contains("none") {
            levels.insert("high".to_string());
        }
    }
    let ordered: Vec<&str> = LEVELS
        .iter()
        .filter(|level| levels.contains(**level))
        .copied()
        .collect();
    Some(ordered.join(" "))
}

/// `modelmetadata.clean_efforts`: validate a synced `{service: {model: "low high"}}` table.
pub fn clean_efforts(value: &Value) -> EffortTable {
    let mut result = EffortTable::new();
    let Some(services) = value.as_object() else {
        return result;
    };
    for (service, models) in services {
        let Some(models) = models.as_object() else {
            continue;
        };
        let mut cleaned = BTreeMap::new();
        for (name, levels) in models {
            let Some(text) = levels.as_str() else {
                continue;
            };
            if text.split_whitespace().all(|level| LEVELS.contains(&level)) {
                cleaned.insert(name.clone(), text.to_string());
            }
        }
        result.insert(service.clone(), cleaned);
    }
    result
}

/// `urllib.parse.urlparse(url).hostname`: lowercased host, or `None` without a network location.
fn url_hostname(url: &str) -> Option<String> {
    // urllib strips leading/trailing C0 controls and spaces, then removes tab/CR/LF anywhere.
    let stripped = url.trim_matches(|c: char| (c as u32) <= 0x20);
    let cleaned: String = stripped.chars().filter(|c| !matches!(c, '\t' | '\r' | '\n')).collect();
    let bytes = cleaned.as_bytes();
    let mut rest = cleaned.as_str();
    if bytes.first().is_some_and(|byte| byte.is_ascii_alphabetic()) {
        let mut scheme_end = None;
        for (index, byte) in bytes.iter().enumerate().skip(1) {
            if *byte == b':' {
                scheme_end = Some(index);
                break;
            }
            if !(byte.is_ascii_alphanumeric() || matches!(byte, b'+' | b'-' | b'.')) {
                break;
            }
        }
        if let Some(index) = scheme_end {
            rest = &cleaned[index + 1..];
        }
    }
    let rest = rest.strip_prefix("//")?;
    let end = rest.find(['/', '?', '#']).unwrap_or(rest.len());
    let netloc = &rest[..end];
    let host_port = netloc.rsplit('@').next().unwrap_or(netloc);
    let host = if let Some(bracketed) = host_port.strip_prefix('[') {
        bracketed.split(']').next().unwrap_or("")
    } else {
        host_port.split(':').next().unwrap_or("")
    };
    if host.is_empty() {
        None
    } else {
        Some(host.to_lowercase())
    }
}

/// `modelmetadata.build_efforts`: service tables keyed by API host (or provider name when it has no address).
pub fn build_efforts(catalog: &Value) -> EffortTable {
    let Some(providers) = catalog.as_object() else {
        return EffortTable::new();
    };
    let mut names: Vec<&String> = providers.keys().collect();
    names.sort();
    let mut result = EffortTable::new();
    for name in names {
        let Some(provider) = providers.get(name) else {
            continue;
        };
        let Some(models) = provider.get("models").and_then(Value::as_object) else {
            continue;
        };
        let host = provider
            .get("api")
            .and_then(Value::as_str)
            .and_then(url_hostname)
            .filter(|host| !host.is_empty());
        let service_name = host.unwrap_or_else(|| name.clone());
        let service = result.entry(service_name).or_default();
        for (model, info) in models {
            let levels = if info.is_object() {
                effort_levels(info.get("reasoning_options"))
            } else {
                None
            };
            let Some(levels) = levels else {
                continue;
            };
            if let Some(existing) = service.get(model) {
                let accepted: Vec<&str> = levels.split_whitespace().collect();
                let shared: Vec<&str> = existing
                    .split_whitespace()
                    .filter(|level| accepted.contains(level))
                    .collect();
                service.insert(model.clone(), shared.join(" "));
            } else {
                service.insert(model.clone(), levels);
            }
        }
    }
    result.retain(|_, models| !models.is_empty());
    result
}

/// `modelmetadata.efforts`: the levels the service at `api_base` publishes for `model`.
pub fn efforts(tables: &[&EffortTable], api_base: &str, model: &str) -> Option<Vec<String>> {
    let host = url_hostname(api_base).map(|host| host.to_lowercase()).unwrap_or_default();
    if host.is_empty() || model.is_empty() {
        return None;
    }
    let mut services: Vec<String> = HOST_PROVIDERS
        .iter()
        .filter(|(suffix, _)| host == *suffix || host.ends_with(&format!(".{suffix}")))
        .map(|(_, name)| (*name).to_string())
        .collect();
    services.push(host);
    let plain = model.split_once('@').map(|(before, _)| before).unwrap_or(model);
    let bare = plain.rsplit('/').next().unwrap_or("");
    let mut names: Vec<String> = Vec::new();
    for candidate in [model.to_string(), plain.to_string(), bare.to_string(), format!("{plain}@default")] {
        if !names.contains(&candidate) {
            names.push(candidate);
        }
    }
    for table in tables {
        for service in &services {
            let Some(found) = table.get(service) else {
                continue;
            };
            for name in &names {
                if let Some(levels) = found.get(name) {
                    return Some(levels.split_whitespace().map(str::to_string).collect());
                }
            }
        }
    }
    None
}

static BUNDLED_DATA: OnceLock<Value> = OnceLock::new();
static BUNDLED_EFFORTS: OnceLock<EffortTable> = OnceLock::new();
static BUNDLED_MODELS: OnceLock<BTreeMap<String, Map<String, Value>>> = OnceLock::new();

fn bundled_data() -> &'static Value {
    BUNDLED_DATA.get_or_init(|| serde_json::from_str(BUNDLED_JSON).unwrap_or(Value::Null))
}

/// `modelmetadata.bundled_efforts`: the compiled-in snapshot's per-service effort levels.
pub fn bundled_efforts() -> &'static EffortTable {
    BUNDLED_EFFORTS.get_or_init(|| clean_efforts(bundled_data().get("efforts").unwrap_or(&Value::Null)))
}

/// `modelmetadata.bundled`: the compiled-in snapshot's cleaned model capabilities.
pub fn bundled() -> &'static BTreeMap<String, Map<String, Value>> {
    BUNDLED_MODELS.get_or_init(|| {
        let Some(models) = bundled_data().get("models").and_then(Value::as_object) else {
            return BTreeMap::new();
        };
        models.iter().map(|(name, info)| (name.clone(), clean(info))).collect()
    })
}

/// `modelmetadata.lookup`: bundled capabilities for an exact model ID.
pub fn lookup(model: &str) -> Map<String, Value> {
    let value = bundled().get(model).cloned().unwrap_or_default();
    clean(&Value::Object(value))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn effort(values: &[&str]) -> Value {
        json!({"type": "effort", "values": values})
    }

    #[test]
    fn reasoning_options_become_freehand_levels() {
        assert_eq!(effort_levels(Some(&json!([effort(&["low", "high", "max"])]))), Some("low high max".into()));
        assert_eq!(effort_levels(Some(&json!([{"type": "toggle"}]))), Some("none high".into()));
        assert_eq!(
            effort_levels(Some(&json!([{"type": "toggle"}, effort(&["max", "minimal", "high"])]))),
            Some("none high max".into())
        );
        assert_eq!(effort_levels(Some(&json!([effort(&["max", "none", "low"])]))), Some("none low max".into()));
        assert_eq!(effort_levels(Some(&json!([]))), Some(String::new()));
        assert_eq!(effort_levels(Some(&json!([{"type": "budget_tokens", "min": 1024}]))), None);
        assert_eq!(effort_levels(None), None);
        assert_eq!(effort_levels(Some(&json!("toggle"))), None);
        assert_eq!(effort_levels(Some(&json!([{"type": "effort", "values": "low"}]))), None);
        assert_eq!(effort_levels(Some(&json!([{"type": "toggle"}, effort(&["minimal"])]))), Some("none high".into()));
    }

    #[test]
    fn clean_and_capabilities_keep_only_public_well_formed_fields() {
        let cleaned = clean(&json!({
            "context_window": 128000, "max_output_tokens": 8192, "extra": "ignored",
            "input_modalities": ["text", "image", "text"], "reasoning": true
        }));
        assert_eq!(cleaned["context_window"], 128000);
        assert_eq!(cleaned["max_output_tokens"], 8192);
        assert_eq!(cleaned["input_modalities"], json!(["image", "text"]));
        assert_eq!(cleaned["reasoning"], true);
        assert!(!cleaned.contains_key("extra"));
        // Booleans are not ints here (`type(value) is int`), and floats/zero/over-limit fail the range.
        assert!(clean(&json!({"context_window": true, "max_output_tokens": 1.0})).is_empty());
        assert!(clean(&json!({"context_window": 0, "max_output_tokens": 100_000_001})).is_empty());
        assert!(clean(&json!({"input_modalities": ["text", ""]})).is_empty());
        assert!(clean(&json!({"input_modalities": []})).is_empty());
        assert!(clean(&json!({"reasoning": "yes"})).is_empty());
        assert!(clean(&json!(["not", "a", "dict"])).is_empty());
        let caps = capabilities(&json!({
            "limit": {"context": 1000, "output": 100},
            "modalities": {"input": ["text"]},
            "reasoning": false
        }));
        assert_eq!(caps, clean(&json!({
            "context_window": 1000, "max_output_tokens": 100, "input_modalities": ["text"], "reasoning": false
        })));
    }

    #[test]
    fn build_merges_duplicates_into_smallest_limits_and_safe_aliases() {
        let catalog = json!({
            "one": {"models": {
                "vendor/model": {"limit": {"context": 200, "output": 80}, "modalities": {"input": ["text", "image"]},
                                 "reasoning": true},
                "vendor/only": {"limit": {"context": 50}}
            }},
            "two": {"models": {
                "vendor/model": {"limit": {"context": 100, "output": 90}, "modalities": {"input": ["text"]},
                                 "reasoning": false},
                "model": {"limit": {"context": 30}},
                "empty": {"limit": {"context": 0}},
                "bad": "not a dict"
            }}
        });
        let built = build(&catalog);
        assert_eq!(built["vendor/model"]["context_window"], 100);
        assert_eq!(built["vendor/model"]["max_output_tokens"], 80);
        assert_eq!(built["vendor/model"]["input_modalities"], json!(["text"]));
        assert_eq!(built["vendor/model"]["reasoning"], false);
        // `model` is an exact ID, so `vendor/model` must not add a bare `model` alias for it.
        assert_eq!(built["model"]["context_window"], 30);
        assert_eq!(built["only"]["context_window"], 50);
        assert!(!built.contains_key("empty"));
        assert!(!built.contains_key("bad"));
        assert_eq!(
            built.keys().cloned().collect::<Vec<_>>(),
            vec!["model", "only", "vendor/model", "vendor/only"]
        );
    }

    #[test]
    fn build_efforts_groups_by_host_and_intersects_providers_sharing_one() {
        let entry = |options: Value| json!({"reasoning_options": options});
        let catalog = json!({
            "moonshotai": {"api": "https://api.moonshot.ai/v1",
                           "models": {"kimi-k3": entry(json!([effort(&["low", "high", "max"])]))}},
            "resale": {"api": "https://resale.example/v1",
                       "models": {"kimi-k3": entry(json!([{"type": "toggle"}]))}},
            "anthropic": {"models": {"claude-x": entry(json!([effort(&["low", "max"])]))}},
            "google-vertex": {"models": {"claude-x@default": entry(json!([]))}},
            "twins-a": {"api": "https://twins.example/a",
                        "models": {"m": entry(json!([effort(&["low", "high"])]))}},
            "twins-b": {"api": "https://twins.example/b",
                        "models": {"m": entry(json!([effort(&["high", "max"])]))}},
            "budget": {"api": "https://budget.example",
                       "models": {"m": entry(json!([{"type": "budget_tokens"}]))}},
            "broken": null
        });
        let table = build_efforts(&catalog);
        let expected: EffortTable = [
            ("api.moonshot.ai", [("kimi-k3", "low high max")]),
            ("resale.example", [("kimi-k3", "none high")]),
            ("anthropic", [("claude-x", "low max")]),
            ("google-vertex", [("claude-x@default", "")]),
            ("twins.example", [("m", "high")]),
        ]
        .into_iter()
        .map(|(service, models)| {
            (service.to_string(), models.into_iter().map(|(m, l)| (m.to_string(), l.to_string())).collect())
        })
        .collect();
        assert_eq!(table, expected);

        let kimi = "https://api.moonshot.ai/v1";
        assert_eq!(efforts(&[&table], kimi, "kimi-k3"), Some(vec!["low".into(), "high".into(), "max".into()]));
        assert_eq!(
            efforts(&[&table], "https://resale.example/v1", "moonshotai/kimi-k3"),
            Some(vec!["none".into(), "high".into()])
        );
        assert_eq!(efforts(&[&table], "https://api.anthropic.com", "claude-x"), Some(vec!["low".into(), "max".into()]));
        let vertex = "https://aiplatform.googleapis.com/v1/projects/p/locations/global";
        assert_eq!(efforts(&[&table], vertex, "claude-x"), Some(Vec::new()));
        assert_eq!(efforts(&[&table], "http://127.0.0.1:4000/v1", "kimi-k3"), None);
        assert_eq!(efforts(&[&table], "", "kimi-k3"), None);
        assert_eq!(efforts(&[&table], kimi, ""), None);
        assert_eq!(efforts(&[&table], "https://api.minimax.io/v1", "MiniMax-M3"), None);
    }

    #[test]
    fn url_hostname_matches_urlparse_hosts() {
        assert_eq!(url_hostname("https://API.Example.com:8443/v1?x=1#y").as_deref(), Some("api.example.com"));
        assert_eq!(url_hostname("http://user:pass@Host.example/v1").as_deref(), Some("host.example"));
        assert_eq!(url_hostname("https://[::1]:443/v1").as_deref(), Some("::1"));
        assert_eq!(url_hostname("//Host.Example/v1").as_deref(), Some("host.example"));
        assert_eq!(url_hostname("api.example.com/v1"), None);
        assert_eq!(url_hostname("https:///path"), None);
        assert_eq!(url_hostname("  https://Ex ample \t/v1 ").as_deref(), Some("ex ample "));
        assert_eq!(url_hostname("https://Ex\tample.com/v1").as_deref(), Some("example.com"));
        assert_eq!(url_hostname(" \thttps://Host.Example/v1\n").as_deref(), Some("host.example"));
        assert_eq!(url_hostname(""), None);
    }

    #[test]
    fn clean_efforts_validates_values_and_drops_invalid_shapes() {
        let cleaned = clean_efforts(&json!({
            "h": {"m": "low max", "bad": "loud", "n": 3, "empty": ""},
            "x": [],
            "y": {}
        }));
        let expected: EffortTable = BTreeMap::from([
            (
                "h".to_string(),
                BTreeMap::from([
                    ("empty".to_string(), String::new()),
                    ("m".to_string(), "low max".to_string()),
                ]),
            ),
            ("y".to_string(), BTreeMap::new()),
        ]);
        assert_eq!(cleaned, expected);
        assert!(clean_efforts(&json!(null)).is_empty());
    }

    #[test]
    fn bundled_snapshot_exposes_services_and_model_capabilities() {
        let table = bundled_efforts();
        let kimi = "https://api.moonshot.ai/v1";
        assert_eq!(
            efforts(&[table], kimi, "kimi-k3.1-pro"),
            Some(vec!["low".into(), "high".into(), "max".into()])
        );
        assert_eq!(
            efforts(&[table], "https://open.bigmodel.cn/api/paas/v4", "glm-5.2"),
            Some(vec!["none".into(), "high".into(), "max".into()])
        );
        assert_eq!(
            efforts(&[table], "https://api.minimax.io/v1", "MiniMax-M3"),
            Some(vec!["none".into(), "high".into()])
        );
        assert_eq!(
            efforts(&[table], "https://api.minimax.cn/v1", "MiniMax-M4"),
            Some(vec!["low".into(), "medium".into(), "high".into(), "xhigh".into(), "max".into()])
        );
        let astra = lookup("gpt-6-astra");
        assert_eq!(astra["context_window"], 1_000_000);
        assert_eq!(astra["max_output_tokens"], 128_000);
        assert_eq!(astra["reasoning"], true);
        assert!(lookup("not-a-real-model").is_empty());
        assert_eq!(bundled()["kimi-k3.1-pro"]["context_window"], 1_000_000);
    }
}
