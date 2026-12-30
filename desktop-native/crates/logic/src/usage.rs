//! Usage charts, plan limits, model cost rings, connection lists and snapshot restore payloads.
//! Mirrors the pure calculations of `web/workbench.js` around `usageBuckets` / `planLimits` / `modelRing`.

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

/// Format money the same way the usage panel does (`money`).
pub fn money(value: f64) -> String {
    if value > 0.0 && value < 0.01 {
        return "<$0.01".into();
    }
    format!("${value:.2}")
}

/// Days from the Unix epoch to a civil date (Howard Hinnant's algorithm, UTC).
pub fn civil_from_days(days: i64) -> (i64, u32, u32) {
    let z = days + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = (z - era * 146_097) as u64;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe as i64 + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = (doy - (153 * mp + 2) / 5 + 1) as u32;
    let m = if mp < 10 { mp + 3 } else { mp - 9 } as u32;
    (if m <= 2 { y + 1 } else { y }, m, d)
}

fn month_short(month: u32) -> &'static str {
    const NAMES: [&str; 12] = [
        "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
    ];
    NAMES.get(month as usize - 1).copied().unwrap_or("")
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct UsageBucket {
    pub key: String,
    pub label: String,
    pub cost: f64,
    pub total: f64,
}

fn bucket_key(seconds: u64, by_month: bool) -> (String, String) {
    let days = (seconds / 86_400) as i64;
    let (year, month, day) = civil_from_days(days);
    if by_month {
        (
            format!("{year}-{}", month - 1),
            format!("{} {}", month_short(month), year),
        )
    } else {
        (format!("{year}-{month}-{day}"), format!("{} {day}", month_short(month)))
    }
}

/// Bucket session costs by day (week/month period) or by month (year), with cumulative totals.
/// `sessions` entries need `updated` (epoch seconds) and optional `cost`.
pub fn usage_buckets(sessions: &[Value], period: &str, now: u64) -> Vec<UsageBucket> {
    let by_month = period == "year";
    let mut buckets: Vec<UsageBucket> = Vec::new();
    if by_month {
        let (year, _, _) = civil_from_days((now / 86_400) as i64);
        for month in 1..=12u32 {
            let key = format!("{year}-{}", month - 1);
            buckets.push(UsageBucket {
                key,
                label: format!("{} {year}", month_short(month)),
                cost: 0.0,
                total: 0.0,
            });
        }
    } else {
        let today = (now / 86_400) as i64;
        let (_, _, day_of_month) = civil_from_days(today);
        let days = if period == "week" { 7 } else { day_of_month.max(1) as i64 };
        for offset in (0..days).rev() {
            let (key, label) = bucket_key(((today - offset) * 86_400) as u64, false);
            buckets.push(UsageBucket {
                key,
                label,
                cost: 0.0,
                total: 0.0,
            });
        }
    }
    let mut at: std::collections::HashMap<String, usize> = std::collections::HashMap::new();
    for (index, bucket) in buckets.iter().enumerate() {
        at.insert(bucket.key.clone(), index);
    }
    for session in sessions {
        let Some(updated) = session.get("updated").and_then(Value::as_u64) else { continue };
        let (key, _) = bucket_key(updated, by_month);
        if let Some(index) = at.get(&key) {
            buckets[*index].cost += session.get("cost").and_then(Value::as_f64).unwrap_or(0.0);
        }
    }
    let mut sum = 0.0;
    for bucket in &mut buckets {
        sum += bucket.cost;
        bucket.total = sum;
    }
    buckets
}

#[derive(Debug, Clone, PartialEq)]
pub struct ChartLayout {
    pub heights: Vec<f64>,
    pub centres: Vec<f64>,
    pub axis: Vec<usize>,
    pub top: f64,
}

/// Layout numbers for the usage bar chart (`usageChart`).
pub fn usage_chart_layout(buckets: &[UsageBucket]) -> ChartLayout {
    let n = buckets.len().max(1);
    let top = buckets
        .iter()
        .map(|b| b.cost)
        .fold(0.01f64, |acc, value| acc.max(value));
    let heights = buckets
        .iter()
        .map(|b| if b.cost > 0.0 { b.cost / top * 100.0 } else { 0.0 })
        .collect();
    let centres = (0..n).map(|i| (i as f64 + 0.5) / n as f64 * 100.0).collect();
    let axis = if n > 2 {
        vec![0, (n - 1) / 2, n - 1]
    } else {
        (0..n).collect()
    };
    ChartLayout {
        heights,
        centres,
        axis,
        top,
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LimitWindow {
    pub minutes: u64,
    pub used_percent: f64,
    pub resets_at: Option<u64>,
}

impl LimitWindow {
    pub fn name(&self) -> String {
        if self.minutes >= 10_080 {
            "Weekly limit".into()
        } else if self.minutes >= 1_440 {
            format!("{}-day limit", (self.minutes as f64 / 1_440.0).round() as u64)
        } else if self.minutes > 0 {
            format!("{}h limit", (self.minutes as f64 / 60.0).round() as u64)
        } else {
            "Limit".into()
        }
    }

    pub fn left_percent(&self) -> i64 {
        (100.0 - self.used_percent).round() as i64
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PlanLimitItem {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub plan: Option<String>,
    #[serde(default)]
    pub state: String,
    #[serde(default)]
    pub source: String,
    #[serde(default)]
    pub detail: Option<String>,
    #[serde(default)]
    pub install: Option<String>,
    #[serde(default)]
    pub login: Option<String>,
    #[serde(default)]
    pub can_install: bool,
    #[serde(default)]
    pub manage: Option<String>,
    #[serde(default)]
    pub windows: Vec<LimitWindow>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct LimitRow {
    pub name: String,
    pub left: i64,
    pub low: bool,
    pub reset: String,
}

#[derive(Debug, Clone, PartialEq)]
pub struct LimitView {
    pub id: String,
    pub name: String,
    pub plan: Option<String>,
    pub state: String,
    pub rows: Vec<LimitRow>,
    /// Hint text for non-ok states.
    pub hint: Option<String>,
    /// Commands to show (`install`, `login`).
    pub commands: Vec<String>,
    pub show_install: bool,
    pub manage: Option<String>,
    pub footnote: String,
}

/// Format a reset countdown (`Resets in $1`).
pub fn reset_span(resets_at: u64, now: u64) -> String {
    let mins = (((resets_at as i64 - now as i64).max(0)) as f64 / 60.0).round() as u64;
    let d = mins / 1_440;
    let h = (mins % 1_440) / 60;
    let m = mins % 60;
    if d > 0 {
        format!("{d}d {h}h")
    } else if h > 0 {
        format!("{h}h {m}m")
    } else {
        format!("{m}m")
    }
}

/// Convert `/api/workbench/limits` items into display rows (`planLimits`).
pub fn plan_limits(items: &[PlanLimitItem], now: u64) -> Vec<LimitView> {
    items
        .iter()
        .map(|item| {
            if item.state == "ok" {
                let rows = item
                    .windows
                    .iter()
                    .map(|w| {
                        let left = w.left_percent();
                        LimitRow {
                            name: w.name(),
                            left,
                            low: left <= 10,
                            reset: w.resets_at.map(|t| format!("Resets in {}", reset_span(t, now))).unwrap_or_default(),
                        }
                    })
                    .collect();
                return LimitView {
                    id: item.id.clone(),
                    name: item.name.clone(),
                    plan: item.plan.clone(),
                    state: item.state.clone(),
                    rows,
                    hint: None,
                    commands: Vec::new(),
                    show_install: false,
                    manage: item.manage.clone(),
                    footnote: format!("Reported by the {} for the account it is signed in to. ", item.source),
                };
            }
            let missing = item.state == "missing";
            let hint = if missing {
                format!(
                    "{} reports what is left of a plan only through the {}, which is not installed on this computer. Install it and sign in to see your limits here.",
                    item.name, item.source
                )
            } else if item.state == "signed_out" {
                format!("The {} is installed but not signed in.", item.source)
            } else {
                let mut text = format!("The {} could not report your limits.", item.source);
                if let Some(detail) = &item.detail {
                    text.push(' ');
                    text.push_str(detail);
                }
                text
            };
            let commands = if missing {
                [item.install.clone(), item.login.clone()]
            } else {
                [item.login.clone(), None]
            }
            .into_iter()
            .flatten()
            .collect();
            LimitView {
                id: item.id.clone(),
                name: item.name.clone(),
                plan: item.plan.clone(),
                state: item.state.clone(),
                rows: Vec::new(),
                hint: Some(hint),
                commands,
                show_install: missing && item.can_install,
                manage: item.manage.clone(),
                footnote: String::new(),
            }
        })
        .collect()
}

pub const SPECTRUM: [&str; 8] = [
    "#ffc42e", "#ff8a2a", "#ff4a4a", "#ff4d8d", "#d43dd0", "#7a4dff", "#3a78ff", "#22c3f3",
];

fn rgb(hex: &str) -> [f64; 3] {
    let parse = |start: usize| u8::from_str_radix(&hex[start..start + 2], 16).unwrap_or(0) as f64;
    [parse(1), parse(3), parse(5)]
}

/// Interpolated ring colour for fraction `t` in 0..1.
pub fn ring_hue(t: f64) -> String {
    let x = t.clamp(0.0, 1.0) * (SPECTRUM.len() - 1) as f64;
    let index = (x.floor() as usize).min(SPECTRUM.len() - 2);
    let from = rgb(SPECTRUM[index]);
    let to = rgb(SPECTRUM[index + 1]);
    let local = x - index as f64;
    let channels: Vec<u8> = (0..3)
        .map(|k| (from[k] + (to[k] - from[k]) * local).round() as u8)
        .collect();
    format!("rgb({} {} {})", channels[0], channels[1], channels[2])
}

#[derive(Debug, Clone, PartialEq)]
pub struct RingModel {
    pub name: String,
    pub cost: f64,
    /// `None` means no cost (zero share).
    pub span: Option<(f64, f64)>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct ModelRing {
    pub total: f64,
    pub models: Vec<RingModel>,
    pub gap: f64,
    pub label: String,
}

/// Rank models by cost and compute their ring spans (`modelRing`).
pub fn model_ring(models: &[(String, f64)], cost: f64) -> ModelRing {
    let mut ranked: Vec<(String, f64)> = models.to_vec();
    ranked.sort_by(|a, b| b.1.partial_cmp(&a.1).unwrap_or(std::cmp::Ordering::Equal));
    let mut at = 0.0;
    let mut out = Vec::new();
    let mut parts = 0;
    for (name, value) in ranked {
        let part = if cost > 0.0 { value / cost } else { 0.0 };
        let span = (part > 0.0).then(|| {
            let span = (at, at + part);
            span
        });
        if span.is_some() {
            parts += 1;
        }
        at += part;
        out.push(RingModel {
            name,
            cost: value,
            span,
        });
    }
    let gap = if parts > 1 { 2.5 } else { 0.0 };
    let label = format!(
        "{} {}",
        money(cost),
        if out.len() == 1 { "model" } else { "models" }
    );
    ModelRing {
        total: cost,
        models: out,
        gap,
        label,
    }
}

/// One connection profile row returned by `/api/workbench/connections`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ConnectionProfile {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub config: Value,
    #[serde(default)]
    pub credential: Value,
}

impl ConnectionProfile {
    /// A profile offered in the picker needs setup when it has no ready credential (unless it is
    /// a compatible `openai-chat` endpoint that can run without one).
    pub fn needs_setup(&self) -> bool {
        let ready = self.credential.get("ready").and_then(Value::as_bool).unwrap_or(false);
        let provider = self.config.get("provider").and_then(Value::as_str).unwrap_or("");
        !ready && provider != "openai-chat"
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Connections {
    #[serde(default)]
    pub items: Vec<ConnectionProfile>,
    #[serde(default)]
    pub active: Option<String>,
}

impl Connections {
    pub fn parse(value: &Value) -> Self {
        serde_json::from_value(value.clone()).unwrap_or(Self {
            items: Vec::new(),
            active: None,
        })
    }

    /// Other connections offered beside the selected one (`items.length >= 2`).
    pub fn alternatives(&self, current_id: &str) -> Vec<&ConnectionProfile> {
        if self.items.len() < 2 {
            return Vec::new();
        }
        self.items.iter().filter(|item| item.id != current_id).collect()
    }
}

/// Body for `POST /api/workbench/connection` operations (activate/save/delete).
pub fn connection_operation(operation: &str, id: &str, fields: Value) -> Value {
    let mut body = fields.as_object().cloned().unwrap_or_default();
    body.insert("operation".into(), Value::String(operation.to_string()));
    body.insert("id".into(), Value::String(id.to_string()));
    Value::Object(body)
}

/// Restore a trash entry (`workbench/restore`): `{session: null, id}` for regular sessions.
pub fn restore_payload(id: &str) -> Value {
    json!({"session": null, "id": id})
}

/// Snapshot warm-up (`POST /api/warm-snapshot`).
pub fn warm_snapshot_payload(cwd: Option<&str>) -> Value {
    match cwd {
        Some(cwd) => json!({"cwd": cwd}),
        None => json!({}),
    }
}

/// Request body for `/api/workbench/limits-install`.
pub fn limits_install_payload(service: &str) -> Value {
    json!({"service": service, "confirm": true})
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn buckets_by_day_and_month() {
        let now = 1_735_603_200u64; // 2024-12-31 00:00 UTC
        let sessions = vec![
            json!({"updated": now, "cost": 1.5}),
            json!({"updated": now - 2 * 86_400, "cost": 0.5}),
            json!({"updated": now - 400 * 86_400, "cost": 9.0}),
        ];
        let week = usage_buckets(&sessions, "week", now);
        assert_eq!(week.len(), 7);
        assert!((week[6].cost - 1.5).abs() < 1e-9);
        assert!((week[4].cost - 0.5).abs() < 1e-9);
        assert!((week[6].total - 2.0).abs() < 1e-9);
        let year = usage_buckets(&sessions, "year", now);
        assert_eq!(year.len(), 12);
        assert!((year[11].cost - 2.0).abs() < 1e-9);
        let layout = usage_chart_layout(&week);
        assert_eq!(layout.axis, vec![0, 3, 6]);
        assert_eq!(layout.heights[6], 100.0);
        assert!(money(0.001) == "<$0.01");
    }

    #[test]
    fn limit_rows_and_hints() {
        let now = 1_000_000u64;
        let items = vec![
            PlanLimitItem {
                id: "a".into(),
                name: "Plan A".into(),
                plan: Some("Pro".into()),
                state: "ok".into(),
                source: "codex".into(),
                detail: None,
                install: None,
                login: None,
                can_install: false,
                manage: Some("https://x".into()),
                windows: vec![
                    LimitWindow { minutes: 300, used_percent: 95.0, resets_at: Some(now + 3600) },
                    LimitWindow { minutes: 10_080, used_percent: 20.0, resets_at: None },
                ],
            },
            PlanLimitItem {
                id: "b".into(),
                name: "Plan B".into(),
                plan: None,
                state: "missing".into(),
                source: "claude".into(),
                detail: None,
                install: Some("npm i -g x".into()),
                login: Some("x login".into()),
                can_install: true,
                manage: None,
                windows: Vec::new(),
            },
        ];
        let views = plan_limits(&items, now);
        assert_eq!(views[0].rows[0].left, 5);
        assert!(views[0].rows[0].low);
        assert_eq!(views[0].rows[0].reset, "Resets in 1h 0m");
        assert_eq!(views[0].rows[1].name, "Weekly limit");
        assert!(views[1].hint.as_ref().unwrap().contains("not installed"));
        assert_eq!(views[1].commands, vec!["npm i -g x", "x login"]);
        assert!(views[1].show_install);
    }

    #[test]
    fn ring_spans_and_connections_payloads() {
        let ring = model_ring(&[("a".into(), 1.0), ("b".into(), 3.0)], 4.0);
        assert_eq!(ring.models[0].name, "b");
        assert_eq!(ring.models[0].span, Some((0.0, 0.75)));
        assert_eq!(ring.models[1].span, Some((0.75, 1.0)));
        assert_eq!(ring.gap, 2.5);
        assert_eq!(ring.label, "$4.00 models");
        assert!(ring_hue(0.0).starts_with("rgb(255 196 46)"));
        let conns = Connections::parse(&json!({"items": [
            {"id": "a", "name": "A", "config": {"provider": "openai-chat"}, "credential": {}},
            {"id": "b", "name": "B", "config": {"provider": "anthropic"}, "credential": {"ready": false}}
        ], "active": "a"}));
        assert!(conns.items[0].needs_setup() == false);
        assert!(conns.items[1].needs_setup());
        assert_eq!(conns.alternatives("a").len(), 1);
        assert_eq!(connection_operation("activate", "b", json!(null))["operation"], "activate");
        assert_eq!(restore_payload("abc")["session"], Value::Null);
        assert_eq!(warm_snapshot_payload(Some("/w"))["cwd"], "/w");
    }
}
