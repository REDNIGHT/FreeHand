//! Commit trend panel logic from `web/commit-stats.js` (DOM-free): navigation requests,
//! summary/period statistics and chart geometry. The caller owns fetching and drawing.

use serde::{Deserialize, Serialize};
use serde_json::Value;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum CommitUnit {
    Day,
    Week,
}

impl CommitUnit {
    pub fn as_str(self) -> &'static str {
        match self {
            CommitUnit::Day => "day",
            CommitUnit::Week => "week",
        }
    }
}

/// One async load requested by the panel. `refresh` first reloads `project-commits` without params.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct CommitRequest {
    pub mode: CommitUnit,
    pub page: u64,
    pub refresh: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PeriodPoint {
    pub start: String,
    pub end: String,
    pub count: f64,
}

#[derive(Debug, Clone, PartialEq)]
pub struct PeriodStats {
    pub total: f64,
    pub average: f64,
    pub peak: f64,
}

/// `date(value)`: project-local calendar dates avoid timezone shifts, so just swap dashes.
pub fn date_label(value: &str) -> String {
    value.replace('-', "/")
}

pub fn range_label(first: &str, last: &str) -> String {
    if first == last {
        date_label(first)
    } else {
        format!("{} – {}", date_label(first), date_label(last))
    }
}

/// `periodStats(points)`: empty input yields the JS `NaN` average and `-Infinity` peak.
pub fn period_stats(points: &[PeriodPoint]) -> PeriodStats {
    let values: Vec<f64> = points.iter().map(|p| p.count).collect();
    let total: f64 = values.iter().sum();
    let average = total / values.len() as f64;
    let peak = values.iter().copied().fold(f64::NEG_INFINITY, f64::max);
    PeriodStats { total, average, peak }
}

#[derive(Debug, Clone, PartialEq)]
pub struct CommitStatsView {
    pub unit: CommitUnit,
    pub page: u64,
    pub current: Value,
    pub latest: Value,
    pub exclude_merges: bool,
}

impl CommitStatsView {
    pub fn new(latest: Value, exclude_merges: bool) -> Self {
        Self {
            unit: CommitUnit::Day,
            page: 0,
            current: latest.clone(),
            latest,
            exclude_merges,
        }
    }

    pub fn show_day(&self) -> CommitRequest {
        CommitRequest { mode: CommitUnit::Day, page: 0, refresh: false }
    }

    pub fn show_week(&self) -> CommitRequest {
        CommitRequest { mode: CommitUnit::Week, page: 0, refresh: false }
    }

    pub fn previous(&self) -> CommitRequest {
        CommitRequest { mode: self.unit, page: self.page + 1, refresh: false }
    }

    /// Next period button is disabled on page 0.
    pub fn next(&self) -> Option<CommitRequest> {
        if self.page == 0 {
            None
        } else {
            Some(CommitRequest { mode: self.unit, page: self.page - 1, refresh: false })
        }
    }

    pub fn reload(&self) -> CommitRequest {
        CommitRequest { mode: self.unit, page: self.page, refresh: true }
    }

    /// Apply a completed load. `latest_data` is present only after a refresh fetch.
    pub fn apply(&mut self, request: &CommitRequest, latest_data: Option<Value>, data: Value) {
        if request.refresh {
            if let Some(latest) = latest_data {
                self.latest = latest;
            }
        }
        self.unit = request.mode;
        self.page = request.page;
        self.current = data;
    }

    fn selected<'a>(&self, exclude: bool, data: &'a Value) -> &'a Value {
        if exclude {
            data.get("without_merges").unwrap_or(data)
        } else {
            data
        }
    }

    pub fn summary_counts(&self) -> Vec<Value> {
        let data = self.selected(self.exclude_merges, &self.latest);
        data.get("summary")
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default()
    }

    pub fn points(&self) -> Result<Vec<PeriodPoint>, String> {
        let data = self.selected(self.exclude_merges, &self.current);
        let points = data.get(self.unit.as_str()).ok_or("Missing commit trend points")?;
        serde_json::from_value(points.clone()).map_err(|err| err.to_string())
    }
}

/// Geometry for the SVG chart. Coordinates use the JS viewBox percentages directly.
#[derive(Debug, Clone, PartialEq)]
pub struct ChartGeometry {
    /// Four horizontal grid lines with `label` (step * i) and `bottom` percentage.
    pub grid: Vec<(f64, f64)>,
    /// Five ticks: point index, left percentage and MM/DD label.
    pub ticks: Vec<(usize, f64, String)>,
    pub path: String,
    pub aria_label: String,
}

fn js_num(value: f64) -> String {
    if value == 0.0 {
        return "0".into();
    }
    format!("{value}")
}

/// `chart(points, peak)`: horizontal Bezier handles keep each segment within its two counts.
pub fn chart_geometry(points: &[PeriodPoint], peak: f64) -> ChartGeometry {
    let step = (peak / 4.0).ceil().max(1.0);
    let last = points.len().saturating_sub(1);
    let x = |i: f64| 100.0 * i / last.max(1) as f64;
    let y = |i: usize| 100.0 - 25.0 * points[i].count / step;
    let mut grid = Vec::new();
    let mut ticks = Vec::new();
    for i in 0..=4 {
        grid.push((step * i as f64, 25.0 * i as f64));
        if !points.is_empty() {
            let at = ((i * last) as f64 / 4.0).round() as usize;
            let date = date_label(&points[at].start);
            let label: String = date.chars().skip(5).collect();
            ticks.push((at, x(at as f64), label));
        }
    }
    let mut path = String::new();
    if !points.is_empty() {
        path.push_str(&format!("M0 {}", js_num(y(0))));
        for i in 1..points.len() {
            let mid = x(i as f64 - 0.5);
            path.push_str(&format!(
                " C{} {} {} {} {} {}",
                js_num(mid),
                js_num(y(i - 1)),
                js_num(mid),
                js_num(y(i)),
                js_num(x(i as f64)),
                js_num(y(i))
            ));
        }
    }
    let aria_label = points
        .iter()
        .map(|p| format!("{}: {}", range_label(&p.start, &p.end), js_num(p.count)))
        .collect::<Vec<_>>()
        .join(", ");
    ChartGeometry { grid, ticks, path, aria_label }
}

/// Pointer hover resolves to the nearest point index.
pub fn hover_index(pointer_x: f64, width: f64, len: usize) -> Option<usize> {
    if len == 0 || width == 0.0 {
        return None;
    }
    let at = ((pointer_x / width) * (len.saturating_sub(1)) as f64).round() as isize;
    if at < 0 || at as usize >= len {
        None
    } else {
        Some(at as usize)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn points(counts: &[f64]) -> Vec<PeriodPoint> {
        counts
            .iter()
            .enumerate()
            .map(|(i, &count)| PeriodPoint {
                start: format!("2026-12-{:02}", 10 + i),
                end: format!("2026-12-{:02}", 10 + i),
                count,
            })
            .collect()
    }

    #[test]
    fn stats_range_and_geometry_match_js() {
        assert_eq!(date_label("2026-12-31"), "2026/12/31");
        assert_eq!(range_label("2026-12-31", "2026-12-31"), "2026/12/31");
        assert_eq!(range_label("2026-12-01", "2026-12-07"), "2026/12/01 – 2026/12/07");
        let pts = points(&[0.0, 1.0, 2.0, 6.0, 4.0]);
        let stats = period_stats(&pts);
        assert_eq!(stats.total, 13.0);
        assert_eq!(stats.average, 2.6);
        assert_eq!(stats.peak, 6.0);
        let chart = chart_geometry(&pts, stats.peak);
        // step = ceil(6/4) = 2; y = 100 - 25 * count / 2.
        assert_eq!(chart.grid.len(), 5);
        assert_eq!(chart.grid[4], (8.0, 100.0));
        assert_eq!(
            chart.path,
            "M0 100 C12.5 100 12.5 87.5 25 87.5 C37.5 87.5 37.5 75 50 75 \
             C62.5 75 62.5 25 75 25 C87.5 25 87.5 50 100 50"
        );
        assert_eq!(chart.ticks.len(), 5);
        assert_eq!(chart.ticks[0], (0, 0.0, "12/10".into()));
        assert_eq!(chart.ticks[4], (4, 100.0, "12/14".into()));
        assert_eq!(chart.aria_label, "2026/12/10: 0, 2026/12/11: 1, 2026/12/12: 2, 2026/12/13: 6, 2026/12/14: 4");
        assert_eq!(hover_index(50.0, 100.0, 5), Some(2));
        assert_eq!(hover_index(0.0, 0.0, 5), None);
    }

    #[test]
    fn navigation_and_merge_filter() {
        let latest = json!({
            "summary": [1, 2, 3],
            "day": [{"start":"2026-12-31","end":"2026-12-31","count":1}],
            "without_merges": {
                "summary": [0, 1, 2],
                "day": [{"start":"2026-12-31","end":"2026-12-31","count":0}]
            }
        });
        let mut view = CommitStatsView::new(latest, false);
        assert_eq!(view.summary_counts()[0], 1);
        assert_eq!(view.points().unwrap()[0].count, 1.0);
        view.exclude_merges = true;
        assert_eq!(view.summary_counts()[0], 0);
        assert_eq!(view.points().unwrap()[0].count, 0.0);
        assert_eq!(view.show_week(), CommitRequest { mode: CommitUnit::Week, page: 0, refresh: false });
        assert_eq!(view.next(), None);
        let prev = view.previous();
        assert_eq!(prev.page, 1);
        let data = json!({
            "summary": [1, 2, 3],
            "day": [{"start":"2026-12-30","end":"2026-12-30","count":9}],
            "without_merges": {"summary": [0,1,2], "day": [{"start":"2026-12-30","end":"2026-12-30","count":5}]}
        });
        view.apply(&prev, None, data.clone());
        assert_eq!(view.page, 1);
        assert_eq!(view.points().unwrap()[0].count, 5.0);
        assert_eq!(view.next().unwrap().page, 0);
        let refresh = view.reload();
        assert!(refresh.refresh);
        let fresh = json!({
            "summary": [7, 8, 9],
            "day": [{"start":"2026-12-30","end":"2026-12-30","count":2}],
            "without_merges": {"summary": [0,0,0], "day": [{"start":"2026-12-30","end":"2026-12-30","count":0}]}
        });
        view.apply(&refresh, Some(fresh), data);
        assert_eq!(view.summary_counts(), vec![json!(0), json!(0), json!(0)]);
    }
}
