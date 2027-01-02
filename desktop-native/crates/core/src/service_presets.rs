//! Built-in key services from `session.py`: `SERVICES`, `PLACES`, `service_places`, `place_problem`,
//! `service_settings` and `service_of`.

use serde_json::{Map, Value, json};
use std::collections::HashSet;

struct ServicePreset {
    name: &'static str,
    label: &'static str,
    provider: &'static str,
    api_key_env: Option<&'static str>,
    api_base: Option<&'static str>,
    model: Option<&'static str>,
    auth: Option<&'static str>,
    region: Option<&'static str>,
}

const SERVICES: &[ServicePreset] = &[
    ServicePreset {
        name: "openai",
        label: "OpenAI",
        provider: "openai-responses",
        api_key_env: Some("OPENAI_API_KEY"),
        api_base: None,
        model: None,
        auth: None,
        region: None,
    },
    ServicePreset {
        name: "anthropic",
        label: "Anthropic",
        provider: "anthropic",
        api_key_env: Some("ANTHROPIC_API_KEY"),
        api_base: None,
        model: None,
        auth: None,
        region: None,
    },
    ServicePreset {
        name: "openrouter",
        label: "OpenRouter",
        provider: "openai-chat",
        api_key_env: Some("OPENROUTER_API_KEY"),
        api_base: Some("https://openrouter.ai/api/v1"),
        model: Some("anthropic/claude-opus-5.5"),
        auth: None,
        region: None,
    },
    ServicePreset {
        name: "aimlapi",
        label: "AI/ML API",
        provider: "openai-chat",
        api_key_env: Some("AIMLAPI_API_KEY"),
        api_base: Some("https://api.aimlapi.com/v1"),
        model: Some("anthropic/claude-opus-5.5"),
        auth: None,
        region: None,
    },
    ServicePreset {
        name: "gemini",
        label: "Google Gemini",
        provider: "openai-chat",
        api_key_env: Some("GEMINI_API_KEY"),
        api_base: Some("https://generativelanguage.googleapis.com/v1beta/openai"),
        model: Some("gemini-4-neon"),
        auth: None,
        region: None,
    },
    ServicePreset {
        name: "deepseek",
        label: "DeepSeek",
        provider: "openai-chat",
        api_key_env: Some("DEEPSEEK_API_KEY"),
        api_base: Some("https://api.deepseek.com/v1"),
        model: Some("deepseek-v4-pro"),
        auth: None,
        region: None,
    },
    ServicePreset {
        name: "kimi",
        label: "Moonshot Kimi",
        provider: "openai-chat",
        api_key_env: Some("MOONSHOT_API_KEY"),
        api_base: Some("https://api.moonshot.ai/v1"),
        model: Some("kimi-k3.1-pro"),
        auth: None,
        region: None,
    },
    ServicePreset {
        name: "kimi-cn",
        label: "Moonshot Kimi (CN)",
        provider: "openai-chat",
        api_key_env: Some("MOONSHOT_API_KEY"),
        api_base: Some("https://api.moonshot.cn/v1"),
        model: Some("kimi-k3.1-pro"),
        auth: None,
        region: None,
    },
    ServicePreset {
        name: "qwen",
        label: "Alibaba Qwen",
        provider: "openai-chat",
        api_key_env: Some("DASHSCOPE_API_KEY"),
        api_base: Some("https://dashscope-intl.aliyuncs.com/compatible-mode/v1"),
        model: Some("qwen3.8-max"),
        auth: None,
        region: None,
    },
    ServicePreset {
        name: "qwen-cn",
        label: "Alibaba Qwen (CN)",
        provider: "openai-chat",
        api_key_env: Some("DASHSCOPE_API_KEY"),
        api_base: Some("https://dashscope.aliyuncs.com/compatible-mode/v1"),
        model: Some("qwen3.8-max"),
        auth: None,
        region: None,
    },
    ServicePreset {
        name: "zai",
        label: "Z.ai GLM",
        provider: "openai-chat",
        api_key_env: Some("ZAI_API_KEY"),
        api_base: Some("https://api.z.ai/api/paas/v4"),
        model: Some("glm-5.3"),
        auth: None,
        region: None,
    },
    ServicePreset {
        name: "zhipu",
        label: "Zhipu GLM (CN)",
        provider: "openai-chat",
        api_key_env: Some("ZHIPU_API_KEY"),
        api_base: Some("https://open.bigmodel.cn/api/paas/v4"),
        model: Some("glm-5.3"),
        auth: None,
        region: None,
    },
    ServicePreset {
        name: "minimax",
        label: "MiniMax",
        provider: "openai-chat",
        api_key_env: Some("MINIMAX_API_KEY"),
        api_base: Some("https://api.minimax.io/v1"),
        model: Some("MiniMax-M3"),
        auth: None,
        region: None,
    },
    ServicePreset {
        name: "minimax-cn",
        label: "MiniMax (CN)",
        provider: "openai-chat",
        api_key_env: Some("MINIMAX_API_KEY"),
        api_base: Some("https://api.minimax.cn/v1"),
        model: Some("MiniMax-M3"),
        auth: None,
        region: None,
    },
    ServicePreset {
        name: "xai",
        label: "xAI",
        provider: "openai-chat",
        api_key_env: Some("XAI_API_KEY"),
        api_base: Some("https://api.x.ai/v1"),
        model: Some("grok-4.7"),
        auth: None,
        region: None,
    },
    ServicePreset {
        name: "groq",
        label: "Groq",
        provider: "openai-chat",
        api_key_env: Some("GROQ_API_KEY"),
        api_base: Some("https://api.groq.com/openai/v1"),
        model: Some("openai/gpt-oss-120b"),
        auth: None,
        region: None,
    },
    ServicePreset {
        name: "mistral",
        label: "Mistral",
        provider: "openai-chat",
        api_key_env: Some("MISTRAL_API_KEY"),
        api_base: Some("https://api.mistral.ai/v1"),
        model: Some("mistral-large-4"),
        auth: None,
        region: None,
    },
    ServicePreset {
        name: "bedrock",
        label: "Amazon Bedrock",
        provider: "anthropic",
        api_key_env: Some("AWS_BEARER_TOKEN_BEDROCK"),
        api_base: Some("https://bedrock-runtime.{region}.amazonaws.com/anthropic"),
        model: Some("global.anthropic.claude-opus-5-5"),
        auth: None,
        region: Some("us-east-1"),
    },
    ServicePreset {
        name: "bedrock-openai",
        label: "Bedrock (OpenAI API)",
        provider: "openai-chat",
        api_key_env: Some("AWS_BEARER_TOKEN_BEDROCK"),
        api_base: Some("https://bedrock-runtime.{region}.amazonaws.com/openai/v1"),
        model: Some("openai.gpt-oss-120b-1:0"),
        auth: None,
        region: Some("us-east-1"),
    },
    ServicePreset {
        name: "azure",
        label: "Azure OpenAI",
        provider: "openai-responses",
        api_key_env: Some("AZURE_OPENAI_API_KEY"),
        api_base: Some("https://{resource}.openai.azure.com/openai/v1"),
        model: Some("gpt-6.1-sol"),
        auth: None,
        region: None,
    },
    ServicePreset {
        name: "azure-claude",
        label: "Azure Foundry Claude",
        provider: "anthropic",
        api_key_env: Some("ANTHROPIC_FOUNDRY_API_KEY"),
        api_base: Some("https://{resource}.services.ai.azure.com/anthropic"),
        model: Some("claude-opus-5-5"),
        auth: None,
        region: None,
    },
    ServicePreset {
        name: "vertex",
        label: "Google Vertex AI",
        provider: "openai-chat",
        api_key_env: None,
        api_base: Some("https://aiplatform.googleapis.com/v1/projects/{project}/locations/global/endpoints/openapi"),
        model: Some("google/gemini-4-neon"),
        auth: Some("google"),
        region: None,
    },
    ServicePreset {
        name: "vertex-claude",
        label: "Vertex AI Claude",
        provider: "anthropic",
        api_key_env: None,
        api_base: Some("https://aiplatform.googleapis.com/v1/projects/{project}/locations/global"),
        model: Some("claude-opus-5-5"),
        auth: Some("google"),
        region: None,
    },
];

/// Built-in service names in `session.SERVICES` order.
pub(crate) fn service_names() -> Vec<&'static str> {
    SERVICES.iter().map(|entry| entry.name).collect()
}

/// `(label, auth, api_base, deployment)` for `connections.service_preset`.
pub(crate) fn service_preset_header(
    service: &str,
) -> Option<(&'static str, Option<&'static str>, Option<&'static str>, bool)> {
    let entry = preset(service)?;
    let deployment = matches!(entry.name, "azure" | "azure-claude");
    Some((entry.label, entry.auth, entry.api_base, deployment))
}

/// The Python regex text for a service address place (`session.PLACES[place][0].pattern`).
pub(crate) fn place_pattern(place: &str) -> Option<&'static str> {
    match place {
        "region" => Some("[a-z]{2}(?:-[a-z]+)+-\\d{1,2}"),
        "resource" => Some("[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?"),
        "project" => Some("[a-z][a-z0-9-]{4,28}[a-z0-9]"),
        _ => None,
    }
}

/// The display label of a built-in service.
pub fn service_label(service: &str) -> Option<&'static str> {
    preset(service).map(|entry| entry.label)
}

/// The built-in preset fields that define its connection identity and defaults.
pub fn service_preset_config(service: &str) -> Option<Map<String, Value>> {
    let entry = preset(service)?;
    let mut config = Map::new();
    config.insert("provider".to_string(), json!(entry.provider));
    if let Some(value) = entry.api_key_env {
        config.insert("api_key_env".to_string(), json!(value));
    }
    if let Some(value) = entry.api_base {
        config.insert("api_base".to_string(), json!(value));
    }
    if let Some(value) = entry.model {
        config.insert("model".to_string(), json!(value));
    }
    if let Some(value) = entry.auth {
        config.insert("auth".to_string(), json!(value));
    }
    if let Some(value) = entry.region {
        config.insert("region".to_string(), json!(value));
    }
    Some(config)
}

fn preset(service: &str) -> Option<&'static ServicePreset> {
    SERVICES.iter().find(|entry| entry.name == service)
}

fn provider_default_base(provider: &str) -> Option<&'static str> {
    match provider {
        "openai-responses" => Some("https://api.openai.com/v1"),
        "anthropic" => Some("https://api.anthropic.com"),
        "openai-chat" => Some(""),
        "copilot" => Some("https://api.githubcopilot.com"),
        _ => None,
    }
}

fn valid_region(value: &str) -> bool {
    let parts: Vec<&str> = value.split('-').collect();
    if parts.len() < 3 {
        return false;
    }
    let first_ok = parts[0].len() == 2 && parts[0].bytes().all(|byte| byte.is_ascii_lowercase());
    let middle_ok = parts[1..parts.len() - 1]
        .iter()
        .all(|part| !part.is_empty() && part.bytes().all(|byte| byte.is_ascii_lowercase()));
    let last = parts[parts.len() - 1];
    let last_ok = matches!(last.len(), 1 | 2) && last.bytes().all(|byte| byte.is_ascii_digit());
    first_ok && middle_ok && last_ok
}

fn valid_resource(value: &str) -> bool {
    let length = value.len();
    if !(1..=64).contains(&length) {
        return false;
    }
    let bytes = value.as_bytes();
    let alnum = |byte: u8| byte.is_ascii_lowercase() || byte.is_ascii_digit();
    alnum(bytes[0])
        && alnum(bytes[length - 1])
        && bytes.iter().all(|byte| alnum(*byte) || *byte == b'-')
}

fn valid_project(value: &str) -> bool {
    let length = value.len();
    if !(6..=30).contains(&length) {
        return false;
    }
    let bytes = value.as_bytes();
    bytes[0].is_ascii_lowercase()
        && (bytes[length - 1].is_ascii_lowercase() || bytes[length - 1].is_ascii_digit())
        && bytes
            .iter()
            .all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit() || *byte == b'-')
}

fn valid_place(place: &str, value: &str) -> bool {
    match place {
        "region" => valid_region(value),
        "resource" => valid_resource(value),
        "project" => valid_project(value),
        _ => false,
    }
}

pub(crate) fn place_description(place: &str) -> Option<&'static str> {
    match place {
        "region" => Some("a region name like us-east-1"),
        "resource" => Some("a resource name like my-resource"),
        "project" => Some("a Google Cloud project ID like my-project"),
        _ => None,
    }
}

fn python_repr(text: &str) -> String {
    let quote = if text.contains('\'') && !text.contains('"') { '"' } else { '\'' };
    let mut out = String::new();
    out.push(quote);
    for ch in text.chars() {
        match ch {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            ch if ch == quote => {
                out.push('\\');
                out.push(quote);
            }
            ch if ch.is_control() => {
                let code = ch as u32;
                if code <= 0xff {
                    out.push_str(&format!("\\x{code:02x}"));
                } else {
                    out.push_str(&format!("\\u{code:04x}"));
                }
            }
            ch => out.push(ch),
        }
    }
    out.push(quote);
    out
}

fn placeholders(api_base: &str) -> Vec<String> {
    let mut found = Vec::new();
    let mut seen = HashSet::new();
    let mut rest = api_base;
    while let Some(start) = rest.find('{') {
        let after = &rest[start + 1..];
        let Some(end) = after.find('}') else {
            break;
        };
        let name = &after[..end];
        if !name.is_empty() && name.chars().all(|ch| ch.is_alphanumeric() || ch == '_') && seen.insert(name.to_string())
        {
            found.push(name.to_string());
        }
        rest = &after[end + 1..];
    }
    found
}

/// `session.service_places` with an injected environment reader.
pub fn service_places_with_env<F>(service: &str, env: F) -> Vec<(String, String)>
where
    F: Fn(&str) -> Option<String>,
{
    let Some(preset) = preset(service) else {
        return Vec::new();
    };
    let mut places = Vec::new();
    for place in placeholders(preset.api_base.unwrap_or("")) {
        let names: &[&str] = match place.as_str() {
            "region" => &["AWS_REGION", "AWS_DEFAULT_REGION"],
            "project" => &["GOOGLE_CLOUD_PROJECT", "CLOUDSDK_CORE_PROJECT", "GCLOUD_PROJECT"],
            _ => &[],
        };
        let mut value = String::new();
        for name in names {
            let candidate = env(name).unwrap_or_default();
            let trimmed = candidate.trim();
            if valid_place(&place, trimmed) {
                value = trimmed.to_string();
                break;
            }
        }
        if value.is_empty() {
            value = match place.as_str() {
                "region" => preset.region.unwrap_or("").to_string(),
                _ => String::new(),
            };
        }
        places.push((place, value));
    }
    places
}

/// `session.service_places`: what a service's address leaves open, with the offered value first.
pub fn service_places(service: &str) -> Vec<(String, String)> {
    service_places_with_env(service, |name| std::env::var(name).ok())
}

/// `session.place_problem`: why a place value is unacceptable, or `None` when it is valid.
pub fn place_problem(place: &str, value: &str) -> Option<String> {
    let what = place_description(place)?;
    if value.is_empty() {
        return Some(format!("Enter {what}."));
    }
    if valid_place(place, value) {
        None
    } else {
        Some(format!("{} is not {what}.", python_repr(value)))
    }
}

fn python_truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(flag) => *flag,
        Value::Number(number) => number.as_f64().is_some_and(|value| value != 0.0 && !value.is_nan()),
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(map) => !map.is_empty(),
    }
}

fn python_string(value: &Value) -> String {
    match value {
        Value::Null => "None".to_string(),
        Value::Bool(flag) => if *flag { "True" } else { "False" }.to_string(),
        Value::Number(number) => number.to_string(),
        Value::String(text) => text.clone(),
        other => other.to_string(),
    }
}

/// `session.service_settings` with an injected environment reader.
pub fn service_settings_with_env<F>(
    service: &str,
    places: Option<&Map<String, Value>>,
    model: Option<&str>,
    env: F,
) -> Result<Map<String, Value>, String>
where
    F: Fn(&str) -> Option<String>,
{
    let Some(preset) = preset(service) else {
        return Ok(Map::new());
    };
    let Some(api_base) = preset.api_base else {
        return Ok(Map::new());
    };
    let mut base = api_base.to_string();
    for (place, offered) in service_places_with_env(service, env) {
        let chosen = places
            .and_then(|map| map.get(&place))
            .filter(|value| python_truthy(value))
            .map(python_string)
            .unwrap_or(offered);
        let value = chosen.trim().to_string();
        if let Some(problem) = place_problem(&place, &value) {
            return Err(problem);
        }
        base = base.replace(&format!("{{{place}}}"), &value);
    }
    let mut result = Map::new();
    result.insert("api_base".to_string(), Value::String(base));
    if let Some(key_env) = preset.api_key_env {
        result.insert("api_key_env".to_string(), json!(key_env));
    }
    if let Some(default_model) = preset.model {
        result.insert("model".to_string(), json!(default_model));
    }
    if let Some(auth) = preset.auth {
        result.insert("auth".to_string(), json!(auth));
    }
    if let Some(model) = model.filter(|name| !name.is_empty()) {
        result.insert("model".to_string(), json!(model));
    }
    Ok(result)
}

/// `session.service_settings`: address fields with open places filled, key env, model and auth.
pub fn service_settings(
    service: &str,
    places: Option<&Map<String, Value>>,
    model: Option<&str>,
) -> Result<Map<String, Value>, String> {
    service_settings_with_env(service, places, model, |name| std::env::var(name).ok())
}

fn match_template(template: &str, value: &str) -> bool {
    let Some(start) = template.find('{') else {
        return template == value;
    };
    let Some(relative_end) = template[start + 1..].find('}') else {
        return template == value;
    };
    let end = start + 1 + relative_end;
    let prefix = &template[..start];
    let Some(rest) = value.strip_prefix(prefix) else {
        return false;
    };
    let place = &template[start + 1..end];
    let suffix = &template[end + 1..];
    let mut boundaries: Vec<usize> = rest.char_indices().map(|(index, _)| index).collect();
    boundaries.push(rest.len());
    for index in boundaries.into_iter().rev() {
        if valid_place(place, &rest[..index]) && match_template(suffix, &rest[index..]) {
            return true;
        }
    }
    false
}

/// `session.service_of`: the built-in service a provider/address pair belongs to, if any.
pub fn service_of(provider: &str, api_base: &str) -> Option<String> {
    let base = api_base.trim_end_matches('/');
    for spec in SERVICES {
        if spec.provider != provider {
            continue;
        }
        let own = match spec.api_base {
            Some(api_base) if !api_base.is_empty() => api_base,
            _ => provider_default_base(spec.provider)?,
        };
        if match_template(own.trim_end_matches('/'), base) {
            return Some(spec.name.to_string());
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashMap;

    fn env_map(pairs: &[(&str, &str)]) -> impl Fn(&str) -> Option<String> {
        let map: HashMap<String, String> = pairs.iter().map(|(key, value)| ((*key).into(), (*value).into())).collect();
        move |name: &str| map.get(name).cloned()
    }

    #[test]
    fn places_use_valid_environment_values_else_preset_defaults() {
        assert_eq!(service_places_with_env("bedrock", env_map(&[])), vec![("region".into(), "us-east-1".into())]);
        assert_eq!(
            service_places_with_env("bedrock", env_map(&[("AWS_REGION", " eu-west-1 ")])),
            vec![("region".into(), "eu-west-1".into())]
        );
        assert_eq!(
            service_places_with_env(
                "bedrock",
                env_map(&[("AWS_REGION", "us-east-1.evil.com"), ("AWS_DEFAULT_REGION", "ap-south-2")])
            ),
            vec![("region".into(), "ap-south-2".into())]
        );
        assert_eq!(
            service_places_with_env("bedrock", env_map(&[("AWS_REGION", "us-east-1.evil.com")])),
            vec![("region".into(), "us-east-1".into())]
        );
        assert_eq!(service_places_with_env("azure", env_map(&[])), vec![("resource".into(), "".into())]);
        assert_eq!(
            service_places_with_env("vertex", env_map(&[("CLOUDSDK_CORE_PROJECT", "MY-PROJECT")])),
            vec![("project".into(), "".into())]
        );
        assert_eq!(
            service_places_with_env(
                "vertex",
                env_map(&[("GOOGLE_CLOUD_PROJECT", "bad"), ("CLOUDSDK_CORE_PROJECT", "my-project-1")])
            ),
            vec![("project".into(), "my-project-1".into())]
        );
        assert!(service_places_with_env("missing", env_map(&[])).is_empty());
        assert!(service_places_with_env("openai", env_map(&[])).is_empty());
    }

    #[test]
    fn place_problems_match_python_wording_and_patterns() {
        assert_eq!(place_problem("region", "").unwrap(), "Enter a region name like us-east-1.");
        assert_eq!(place_problem("region", "us-east-1"), None);
        assert_eq!(place_problem("region", "us-gov-west-1"), None);
        assert_eq!(place_problem("region", "us-east-1"), None);
        assert_eq!(place_problem("region", "u-1"), Some("'u-1' is not a region name like us-east-1.".into()));
        assert_eq!(
            place_problem("region", "us-east-1.evil.com"),
            Some("'us-east-1.evil.com' is not a region name like us-east-1.".into())
        );
        assert_eq!(place_problem("resource", "a"), None);
        assert_eq!(place_problem("resource", "my-resource"), None);
        assert_eq!(
            place_problem("resource", "-bad"),
            Some("'-bad' is not a resource name like my-resource.".into())
        );
        assert_eq!(place_problem("project", "my-project"), None);
        assert_eq!(
            place_problem("project", "abcde"),
            Some("'abcde' is not a Google Cloud project ID like my-project.".into())
        );
        assert_eq!(
            place_problem("project", "Abcdef"),
            Some("'Abcdef' is not a Google Cloud project ID like my-project.".into())
        );
        assert_eq!(place_problem("unknown", "x"), None);
    }

    #[test]
    fn service_settings_fills_places_and_rejects_bad_values() {
        let empty = env_map(&[]);
        let bedrock = service_settings_with_env("bedrock", None, None, &empty).unwrap();
        assert_eq!(bedrock["api_base"], "https://bedrock-runtime.us-east-1.amazonaws.com/anthropic");
        assert_eq!(bedrock["api_key_env"], "AWS_BEARER_TOKEN_BEDROCK");
        assert_eq!(bedrock["model"], "global.anthropic.claude-opus-5-5");
        assert!(!bedrock.contains_key("auth"));
        let places = json!({"region": "eu-central-1"}).as_object().unwrap().clone();
        let custom = service_settings_with_env("bedrock", Some(&places), Some("deploy-model"), &empty).unwrap();
        assert_eq!(custom["api_base"], "https://bedrock-runtime.eu-central-1.amazonaws.com/anthropic");
        assert_eq!(custom["model"], "deploy-model");
        let blank_places = json!({"region": ""}).as_object().unwrap().clone();
        let blank = service_settings_with_env("bedrock", Some(&blank_places), Some(""), &empty).unwrap();
        assert_eq!(blank["api_base"], "https://bedrock-runtime.us-east-1.amazonaws.com/anthropic");
        assert_eq!(blank["model"], "global.anthropic.claude-opus-5-5");
        let bad = json!({"region": "us-east-1.evil.com"}).as_object().unwrap().clone();
        assert_eq!(
            service_settings_with_env("bedrock", Some(&bad), None, &empty).unwrap_err(),
            "'us-east-1.evil.com' is not a region name like us-east-1."
        );
        assert_eq!(
            service_settings_with_env("azure", None, None, &empty).unwrap_err(),
            "Enter a resource name like my-resource."
        );
        let resource = json!({"resource": "my-resource"}).as_object().unwrap().clone();
        let azure = service_settings_with_env("azure", Some(&resource), None, &empty).unwrap();
        assert_eq!(azure["api_base"], "https://my-resource.openai.azure.com/openai/v1");
        assert_eq!(azure["api_key_env"], "AZURE_OPENAI_API_KEY");
        assert_eq!(azure["model"], "gpt-6.1-sol");
        assert!(!azure.contains_key("auth"));
        assert_eq!(
            service_settings_with_env("vertex", None, None, &empty).unwrap_err(),
            "Enter a Google Cloud project ID like my-project."
        );
        let project = json!({"project": "my-project-1"}).as_object().unwrap().clone();
        let vertex = service_settings_with_env("vertex", Some(&project), None, &empty).unwrap();
        assert_eq!(
            vertex["api_base"],
            "https://aiplatform.googleapis.com/v1/projects/my-project-1/locations/global/endpoints/openapi"
        );
        assert_eq!(vertex["auth"], "google");
        assert_eq!(vertex["model"], "google/gemini-4-neon");
        assert!(!vertex.contains_key("api_key_env"));
        assert!(service_settings_with_env("openai", None, None, &empty).unwrap().is_empty());
        assert!(service_settings_with_env("unknown", None, None, &empty).unwrap().is_empty());
    }

    #[test]
    fn service_of_matches_only_builtin_addresses_and_place_filled_hosts() {
        let cases = [
            ("anthropic", "https://api.anthropic.com", Some("anthropic")),
            ("anthropic", "https://api.anthropic.com/", Some("anthropic")),
            ("openai-responses", "https://api.openai.com/v1", Some("openai")),
            ("openai-chat", "https://api.deepseek.com/v1/", Some("deepseek")),
            ("openai-chat", "https://api.deepseek.com/v1/extra", None),
            ("anthropic", "https://api.deepseek.com/v1", None),
            ("anthropic", "https://bedrock-runtime.eu-west-1.amazonaws.com/anthropic", Some("bedrock")),
            ("openai-chat", "https://bedrock-runtime.us-east-1.amazonaws.com/openai/v1", Some("bedrock-openai")),
            ("openai-chat", "https://bedrock-runtime.us-east-1.amazonaws.com/anthropic", None),
            ("openai-responses", "https://contoso-ai.openai.azure.com/openai/v1", Some("azure")),
            ("openai-responses", "https://contoso-ai.openai.azure.com.evil.com/openai/v1", None),
            ("anthropic", "https://contoso-ai.services.ai.azure.com/anthropic", Some("azure-claude")),
            (
                "openai-chat",
                "https://aiplatform.googleapis.com/v1/projects/my-project-1/locations/global/endpoints/openapi",
                Some("vertex"),
            ),
            (
                "anthropic",
                "https://aiplatform.googleapis.com/v1/projects/my-project-1/locations/global",
                Some("vertex-claude"),
            ),
            ("openai-responses", "https://api.openai.com/v1/", Some("openai")),
            ("openai-responses", "http://127.0.0.1:4000/v1", None),
            ("openai-chat", "", None),
        ];
        for (provider, base, expected) in cases {
            assert_eq!(service_of(provider, base).as_deref(), expected, "{provider} {base}");
        }
    }
}
