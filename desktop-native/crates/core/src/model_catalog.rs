//! Catalog pricing and sync from `session.py`: `_catalog_price`, `catalog_prices`, `sync_catalog`
//! (with an injected fetcher), `catalog_due` and `models_stale`.

use crate::model_metadata;
use crate::session_model::models_cache_at;
use crate::session_settings::{atomic_write_json, load_settings, lock_settings, python_string, python_truthy};
use serde_json::{Map, Value, json};
use std::collections::BTreeMap;
use std::fs;
use std::io::ErrorKind;
use std::path::Path;

pub const DEFAULT_CATALOG_URL: &str = "https://models.dev/api.json";
pub const CATALOG_TTL_S: f64 = 24.0 * 3600.0;
pub const CATALOG_RETRY_S: f64 = 3600.0;
pub const MODELS_TTL_S: f64 = 24.0 * 3600.0;

fn python_number(value: &Value) -> Option<f64> {
    match value {
        Value::Bool(true) => Some(1.0),
        Value::Bool(false) => Some(0.0),
        Value::Number(number) => number.as_f64(),
        _ => None,
    }
}

fn python_int_size(value: &Value) -> Option<Value> {
    match value {
        Value::Bool(flag) => Some(Value::Bool(*flag)),
        Value::Number(number) if !number.is_f64() && (number.is_i64() || number.is_u64()) => {
            Some(Value::Number(number.clone()))
        }
        _ => None,
    }
}

/// `session._catalog_price`: per-token costs from a catalog `cost` object, optionally with one
/// context-size tier (`long` + `long_above`).
pub fn catalog_price(cost: &Value, tiers: bool) -> Option<Value> {
    let cost = cost.as_object()?;
    let input = python_number(cost.get("input")?)?;
    let output = python_number(cost.get("output")?)?;
    let inp = input / 1e6;
    let cached_input = cost.get("cache_read").and_then(python_number).unwrap_or(0.0) / 1e6;
    let cache_write = match cost.get("cache_write").and_then(python_number) {
        Some(write) => write / 1e6,
        None => inp,
    };
    let mut price = Map::new();
    price.insert("input".to_string(), json!(inp));
    price.insert("cached_input".to_string(), json!(cached_input));
    price.insert("cache_write".to_string(), json!(cache_write));
    price.insert("output".to_string(), json!(output / 1e6));
    if tiers {
        let mut steps: Vec<(&Value, Value)> = Vec::new();
        if let Some(Value::Array(items)) = cost.get("tiers") {
            for item in items {
                let Some(object) = item.as_object() else {
                    continue;
                };
                let Some(tier) = object.get("tier").and_then(Value::as_object) else {
                    continue;
                };
                if tier.get("type").and_then(Value::as_str) != Some("context") {
                    continue;
                }
                let Some(size) = tier.get("size").and_then(python_int_size) else {
                    continue;
                };
                steps.push((item, size));
            }
        }
        if steps.len() == 1
            && let Some(long) = catalog_price(steps[0].0, false)
        {
            price.insert("long".to_string(), long);
            price.insert("long_above".to_string(), steps[0].1.clone());
        }
    }
    Some(Value::Object(price))
}

/// `session.catalog_prices`: maker prices win, else the most-asked price (first encountered wins ties).
/// Provider/model iteration follows `serde_json::Map` key order, not the original JSON text order.
pub fn catalog_prices(raw: &Value) -> Map<String, Value> {
    let Some(providers) = raw.as_object() else {
        return Map::new();
    };
    let mut offers: BTreeMap<String, Vec<(bool, Value)>> = BTreeMap::new();
    let mut key_order: Vec<String> = Vec::new();
    for (pid, provider) in providers {
        let Some(models) = provider.get("models").and_then(Value::as_object) else {
            continue;
        };
        for (slug, info) in models {
            let Some(info) = info.as_object() else {
                continue;
            };
            let Some(price) = info.get("cost").and_then(|cost| catalog_price(cost, true)) else {
                continue;
            };
            let canonical = match info.get("canonical_model_id").filter(|value| python_truthy(Some(value))) {
                Some(value) => python_string(value),
                None => String::new(),
            };
            let maker = canonical.split('/').next().unwrap_or("") == pid;
            let bare = slug.rsplit('/').next().unwrap_or(slug);
            let mut keys = vec![slug.clone()];
            if bare != slug {
                keys.push(bare.to_string());
            }
            for key in keys {
                let entries = offers.entry(key.clone()).or_insert_with(|| {
                    key_order.push(key.clone());
                    Vec::new()
                });
                entries.push((maker, price.clone()));
            }
        }
    }
    let mut prices = Map::new();
    for key in key_order {
        let Some(found) = offers.get(&key) else {
            continue;
        };
        let has_maker = found.iter().any(|(maker, _)| *maker);
        let asked: Vec<&Value> = found
            .iter()
            .filter(|(maker, _)| !has_maker || *maker)
            .map(|(_, price)| price)
            .collect();
        let mut counts: Vec<(&Value, usize)> = Vec::new();
        for price in asked {
            if let Some(entry) = counts.iter_mut().find(|(seen, _)| *seen == price) {
                entry.1 += 1;
            } else {
                counts.push((price, 1));
            }
        }
        let mut best: Option<(&Value, usize)> = None;
        for (price, count) in counts {
            if best.is_none_or(|(_, top)| count > top) {
                best = Some((price, count));
            }
        }
        if let Some((price, _)) = best {
            prices.insert(key, price.clone());
        }
    }
    prices
}

/// Entries merged into `models.json` by `session.sync_catalog`: capabilities, display names,
/// prices and the efforts table.
pub fn catalog_updates(raw: &Value) -> Map<String, Value> {
    let mut updates: Map<String, Value> = model_metadata::build(raw)
        .into_iter()
        .map(|(key, entry)| (key, Value::Object(entry)))
        .collect();
    if let Some(providers) = raw.as_object() {
        for provider in providers.values() {
            let Some(models) = provider.get("models").and_then(Value::as_object) else {
                continue;
            };
            for (slug, info) in models {
                let Some(info) = info.as_object() else {
                    continue;
                };
                let Some(name) = info.get("name").filter(|value| python_truthy(Some(value))) else {
                    continue;
                };
                let display = python_string(name);
                let bare = slug.rsplit('/').next().unwrap_or(slug);
                let mut keys = vec![slug.clone()];
                if bare != slug {
                    keys.push(bare.to_string());
                }
                for key in keys {
                    let entry = updates.entry(key).or_insert_with(|| Value::Object(Map::new()));
                    if let Some(entry) = entry.as_object_mut() {
                        entry.insert("display_name".to_string(), Value::String(display.clone()));
                    }
                }
            }
        }
    }
    for (key, price) in catalog_prices(raw) {
        let entry = updates.entry(key).or_insert_with(|| Value::Object(Map::new()));
        if let Some(entry) = entry.as_object_mut() {
            entry.insert("pricing".to_string(), price);
        }
    }
    updates
}

fn read_models_raw(home: &Path) -> Result<Map<String, Value>, String> {
    let path = home.join("models.json");
    let text = match fs::read_to_string(&path) {
        Ok(text) => text,
        Err(error) if error.kind() == ErrorKind::NotFound => return Ok(Map::new()),
        Err(error) => return Err(format!("{} cannot be read ({error}).", path.display())),
    };
    match serde_json::from_str::<Value>(&text) {
        Ok(Value::Object(data)) => Ok(data),
        _ => Ok(Map::new()),
    }
}

fn efforts_value(table: &BTreeMap<String, BTreeMap<String, String>>) -> Value {
    serde_json::to_value(table).unwrap_or_else(|_| json!({}))
}

fn apply_catalog_cache(home: &Path, raw: &Value, now: f64) -> Result<usize, String> {
    let updates = catalog_updates(raw);
    if updates.is_empty() {
        return Ok(0);
    }
    let _lock = lock_settings(home)?;
    let cache = read_models_raw(home)?;
    let mut known = cache.get("models").and_then(Value::as_object).cloned().unwrap_or_default();
    for (slug, entry) in &updates {
        let mut merged = known
            .get(slug)
            .and_then(Value::as_object)
            .cloned()
            .unwrap_or_default();
        if let Some(entry) = entry.as_object() {
            for (key, value) in entry {
                merged.insert(key.clone(), value.clone());
            }
        }
        known.insert(slug.clone(), Value::Object(merged));
    }
    let mut output = Map::new();
    if let Some(fetched) = cache.get("fetched").filter(|value| python_truthy(Some(value))) {
        output.insert("fetched".to_string(), fetched.clone());
    }
    output.insert("catalog_synced".to_string(), json!(now));
    output.insert("models".to_string(), Value::Object(known));
    let built_efforts = model_metadata::build_efforts(raw);
    let efforts = if built_efforts.is_empty() {
        cache
            .get("efforts")
            .filter(|value| python_truthy(Some(value)))
            .cloned()
            .unwrap_or_else(|| json!({}))
    } else {
        efforts_value(&built_efforts)
    };
    output.insert("efforts".to_string(), efforts);
    atomic_write_json(&home.join("models.json"), &Value::Object(output))?;
    Ok(updates.len())
}

fn now_seconds() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|duration| duration.as_secs_f64())
        .unwrap_or(0.0)
}

/// `session.sync_catalog` with the network fetch injected and the wall clock for `catalog_synced`.
pub fn sync_catalog_with<F>(home: &Path, url: Option<&str>, fetch: F) -> Result<usize, String>
where
    F: FnOnce(&str) -> Result<Value, String>,
{
    sync_catalog_at(home, url, now_seconds(), fetch)
}

/// `session.sync_catalog` writing `catalog_synced` from the supplied clock instead of the wall clock.
pub fn sync_catalog_at<F>(home: &Path, url: Option<&str>, now: f64, fetch: F) -> Result<usize, String>
where
    F: FnOnce(&str) -> Result<Value, String>,
{
    let settings = load_settings(home);
    let target = match url {
        Some(url) => Some(Value::String(url.to_string())),
        None => match settings.as_object() {
            Some(object) => Some(
                object
                    .get("model_catalog_url")
                    .cloned()
                    .unwrap_or_else(|| json!(DEFAULT_CATALOG_URL)),
            ),
            None => Some(json!(DEFAULT_CATALOG_URL)),
        },
    };
    let Some(target) = target.filter(|value| python_truthy(Some(value))) else {
        return Ok(0);
    };
    let raw = fetch(&python_string(&target))?;
    if !raw.is_object() {
        return Ok(0);
    }
    apply_catalog_cache(home, &raw, now)
}

fn since(cache: &Map<String, Value>, key: &str, now: f64) -> f64 {
    match cache.get(key).and_then(python_number) {
        Some(value) => now - value,
        None => now,
    }
}

/// `session.catalog_due`: opt-in auto sync, enabled address, stale copy and retry backoff expired.
pub fn catalog_due_at(home: &Path, now: f64) -> bool {
    let settings = load_settings(home);
    let Some(settings) = settings.as_object() else {
        return false;
    };
    if settings.get("model_catalog_auto") != Some(&Value::Bool(true)) {
        return false;
    }
    let url = settings
        .get("model_catalog_url")
        .cloned()
        .unwrap_or_else(|| json!(DEFAULT_CATALOG_URL));
    if !python_truthy(Some(&url)) {
        return false;
    }
    let cache = models_cache_at(home);
    since(&cache, "catalog_synced", now) > CATALOG_TTL_S
        && since(&cache, "catalog_tried", now) > CATALOG_RETRY_S
}

fn python_float(value: &Value) -> Result<f64, String> {
    match value {
        Value::Bool(true) => Ok(1.0),
        Value::Bool(false) => Ok(0.0),
        Value::Number(number) => number.as_f64().ok_or_else(|| format!("invalid float {value}")),
        Value::String(text) => {
            let trimmed = text.trim();
            match trimmed {
                "inf" | "+inf" | "Infinity" | "+Infinity" => Ok(f64::INFINITY),
                "-inf" | "-Infinity" => Ok(f64::NEG_INFINITY),
                "nan" | "+nan" | "-nan" | "NaN" | "NAN" => Ok(f64::NAN),
                _ => trimmed.parse::<f64>().map_err(|_| format!("could not convert string to float: '{text}'")),
            }
        }
        _ => Err(format!("float() argument must be a string or a real number, not {value}")),
    }
}

/// `session.models_stale`: whether the service's own model list is older than a day.
pub fn models_stale_at(home: &Path, now: f64) -> Result<bool, String> {
    let cache = models_cache_at(home);
    let fetched = match cache.get("fetched").filter(|value| python_truthy(Some(value))) {
        Some(value) => python_float(value)?,
        None => 0.0,
    };
    Ok(now - fetched > MODELS_TTL_S)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::session_settings::write_settings;
    use tempfile::tempdir;

    fn listing(slug: &str, canonical: &str, input: f64, output: f64, more: Value) -> Value {
        let mut cost = Map::new();
        cost.insert("input".to_string(), json!(input));
        cost.insert("output".to_string(), json!(output));
        if let Some(extra) = more.as_object() {
            for (key, value) in extra {
                cost.insert(key.clone(), value.clone());
            }
        }
        let mut model = Map::new();
        model.insert("id".to_string(), json!(slug));
        model.insert("name".to_string(), json!(slug));
        model.insert("canonical_model_id".to_string(), json!(canonical));
        model.insert("limit".to_string(), json!({"context": 400_000}));
        model.insert("cost".to_string(), Value::Object(cost));
        let mut models = Map::new();
        models.insert(slug.to_string(), Value::Object(model));
        Value::Object(models)
    }

    fn catalog() -> Value {
        json!({
            "maker": {"models": listing("new-model", "maker/new-model", 8.0, 40.0, json!({
                "cache_read": 0.4, "cache_write": 10.0,
                "tiers": [{"input": 16.0, "output": 60.0, "cache_read": 0.8, "cache_write": 20.0,
                           "tier": {"type": "context", "size": 272_000}}]
            }))},
            "cheap-reseller": {"models": listing("new-model", "maker/new-model", 2.0, 10.0, json!({}))},
            "router": {"models": listing("maker/new-model", "maker/new-model", 8.44, 42.2, json!({}))},
            "host-a": {"models": listing("open-model", "lab/open-model", 1.0, 2.0, json!({}))},
            "host-b": {"models": listing("open-model", "lab/open-model", 1.0, 2.0, json!({}))},
            "host-c": {"models": listing("open-model", "lab/open-model", 3.0, 6.0, json!({}))},
        })
    }

    fn close(actual: &Value, expected: f64) {
        assert!((actual.as_f64().unwrap() - expected).abs() <= expected.abs() * 1e-12 + 1e-18);
    }

    #[test]
    fn catalog_prices_prefers_maker_and_most_asked_price() {
        let prices = catalog_prices(&catalog());
        let new_model = prices["new-model"].as_object().unwrap();
        close(&new_model["input"], 8e-6);
        close(&new_model["cached_input"], 0.4e-6);
        close(&new_model["cache_write"], 10e-6);
        close(&new_model["output"], 40e-6);
        assert_eq!(new_model["long_above"], 272_000);
        let long = new_model["long"].as_object().unwrap();
        close(&long["input"], 16e-6);
        close(&long["cached_input"], 0.8e-6);
        close(&long["cache_write"], 20e-6);
        close(&long["output"], 60e-6);
        close(&prices["maker/new-model"]["input"], 8.44e-6);
        let open = prices["open-model"].as_object().unwrap();
        close(&open["input"], 1e-6);
        close(&open["cached_input"], 0.0);
        close(&open["cache_write"], 1e-6);
        close(&open["output"], 2e-6);
    }

    #[test]
    fn catalog_price_handles_bools_tiers_and_malformed_costs() {
        assert_eq!(catalog_price(&json!(null), true), None);
        assert_eq!(catalog_price(&json!({}), true), None);
        let bool_price = catalog_price(&json!({"input": true, "output": 2}), true).unwrap();
        close(&bool_price["input"], 1e-6);
        close(&bool_price["cache_write"], 1e-6);
        let cached = catalog_price(
            &json!({"input": 1, "output": 2, "cache_read": true, "cache_write": "x"}),
            true,
        )
        .unwrap();
        close(&cached["cached_input"], 1e-6);
        close(&cached["cache_write"], 1e-6);
        let bool_size = catalog_price(
            &json!({"input": 1, "output": 2, "tiers": [
                {"input": 3, "output": 4, "tier": {"type": "context", "size": true}}
            ]}),
            true,
        )
        .unwrap();
        assert_eq!(bool_size["long_above"], true);
        let two_tiers = catalog_price(
            &json!({"input": 1, "output": 2, "tiers": [
                {"input": 3, "output": 4, "tier": {"type": "context", "size": 100}},
                {"input": 5, "output": 6, "tier": {"type": "context", "size": 200}}
            ]}),
            true,
        )
        .unwrap();
        assert!(two_tiers.get("long").is_none());
        let missing_cost = catalog_price(
            &json!({"input": 1, "output": 2, "tiers": [
                {"tier": {"type": "context", "size": 100}},
                {"input": 5, "output": 6, "tier": {"type": "context", "size": 200}}
            ]}),
            true,
        )
        .unwrap();
        assert!(missing_cost.get("long").is_none());
    }

    #[test]
    fn catalog_updates_and_sync_merge_the_models_cache() {
        let raw = json!({
            "maker": {"models": {
                "maker/new-model": {
                    "name": "New Model", "canonical_model_id": "maker/new-model",
                    "limit": {"context": 400_000, "output": 12_000},
                    "reasoning": true,
                    "cost": {"input": 8, "output": 40}
                }
            }}
        });
        let updates = catalog_updates(&raw);
        assert_eq!(updates["new-model"]["display_name"], "New Model");
        assert_eq!(updates["new-model"]["context_window"], 400_000);
        assert_eq!(updates["new-model"]["max_output_tokens"], 12_000);
        assert_eq!(updates["new-model"]["reasoning"], true);
        assert!(updates["new-model"]["pricing"].is_object());
        assert_eq!(updates["maker/new-model"]["display_name"], "New Model");

        let dir = tempdir().unwrap();
        let home = dir.path();
        std::fs::create_dir_all(home).unwrap();
        std::fs::write(
            home.join("models.json"),
            json!({
                "fetched": 123.0,
                "models": {"new-model": {"display_name": "Old", "context_window": 1}, "other": {"x": 1}},
                "efforts": {"api.example": {"old": "low"}}
            })
            .to_string(),
        )
        .unwrap();
        let count = sync_catalog_at(home, None, 5000.0, |url| {
            assert_eq!(url, DEFAULT_CATALOG_URL);
            Ok(raw.clone())
        })
        .unwrap();
        assert_eq!(count, 2);
        let saved: Value = serde_json::from_str(&std::fs::read_to_string(home.join("models.json")).unwrap()).unwrap();
        assert_eq!(saved["fetched"], 123.0);
        assert_eq!(saved["catalog_synced"], 5000.0);
        assert_eq!(saved["models"]["other"]["x"], 1);
        assert_eq!(saved["models"]["new-model"]["display_name"], "New Model");
        assert_eq!(saved["models"]["new-model"]["context_window"], 400_000);
        assert!(saved["models"]["new-model"]["pricing"]["input"].is_number());
        assert_eq!(saved["models"]["maker/new-model"]["display_name"], "New Model");
        assert_eq!(saved["efforts"], json!({"api.example": {"old": "low"}}));

        write_settings(home, &json!({"model_catalog_url": "https://catalog.example/api.json"})).unwrap();
        let count = sync_catalog_with(home, None, |url| {
            assert_eq!(url, "https://catalog.example/api.json");
            Ok(json!({"other": {
                "api": "https://api.example/v1",
                "models": {"m": {
                    "name": "M",
                    "reasoning_options": [{"type": "effort", "values": ["low", "high"]}]
                }}
            }}))
        })
        .unwrap();
        assert_eq!(count, 1);
        let saved: Value = serde_json::from_str(&std::fs::read_to_string(home.join("models.json")).unwrap()).unwrap();
        assert_eq!(saved["efforts"], json!({"api.example": {"m": "low high"}}));
        let called = std::cell::Cell::new(false);
        assert_eq!(
            sync_catalog_with(home, Some(""), |_| {
                called.set(true);
                Ok(json!({}))
            })
            .unwrap(),
            0
        );
        assert!(!called.get());
        assert_eq!(
            sync_catalog_with(home, Some("https://x"), |_| Ok(json!([1, 2]))).unwrap(),
            0
        );
        assert_eq!(
            sync_catalog_with(home, Some("https://x"), |_| Ok(json!({}))).unwrap(),
            0
        );
        write_settings(home, &json!({"model_catalog_url": null})).unwrap();
        assert_eq!(sync_catalog_with(home, None, |_| panic!("disabled")).unwrap(), 0);
    }

    #[test]
    fn catalog_due_and_models_stale_follow_ttls_and_retry_backoff() {
        let dir = tempdir().unwrap();
        let home = dir.path();
        std::fs::create_dir_all(home).unwrap();
        assert!(!catalog_due_at(home, 100_000.0)); // model_catalog_auto missing -> not opt-in
        write_settings(home, &json!({"model_catalog_auto": true})).unwrap();
        assert!(catalog_due_at(home, 100_000.0));
        assert!(!catalog_due_at(home, 80_000.0));
        std::fs::write(
            home.join("models.json"),
            json!({"catalog_synced": 90_000.0, "catalog_tried": 99_000.0}).to_string(),
        )
        .unwrap();
        assert!(!catalog_due_at(home, 100_000.0)); // both recent
        std::fs::write(home.join("models.json"), json!({"catalog_synced": 1.0}).to_string()).unwrap();
        assert!(catalog_due_at(home, 100_000.0)); // never tried: since("catalog_tried") is now
        std::fs::write(
            home.join("models.json"),
            json!({"catalog_synced": 1.0, "catalog_tried": 99_000.0}).to_string(),
        )
        .unwrap();
        assert!(!catalog_due_at(home, 100_000.0)); // recent failure: retry backoff
        std::fs::write(
            home.join("models.json"),
            json!({"catalog_synced": 1.0, "catalog_tried": 95_000.0}).to_string(),
        )
        .unwrap();
        assert!(catalog_due_at(home, 100_000.0));
        write_settings(
            home,
            &json!({"model_catalog_auto": true, "model_catalog_url": null}),
        )
        .unwrap();
        assert!(!catalog_due_at(home, 100_000.0));
        write_settings(home, &json!({"model_catalog_auto": true})).unwrap();
        std::fs::write(home.join("models.json"), json!({"fetched": 10_000.0}).to_string()).unwrap();
        assert!(models_stale_at(home, 100_000.0).unwrap());
        assert!(!models_stale_at(home, 40_000.0).unwrap());
        assert!(models_stale_at(home, 100_000.0).unwrap());
        std::fs::write(home.join("models.json"), json!({}).to_string()).unwrap();
        assert!(models_stale_at(home, 100_000.0).unwrap());
        assert!(!models_stale_at(home, 0.0).unwrap());
    }
}
