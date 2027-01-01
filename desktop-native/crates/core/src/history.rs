//! History windowing and paging: keeps the recent 64 turns, prepends older pages, and stores reading positions.

use crate::model::{SessionPage, event_kind};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use std::collections::BTreeMap;
use std::path::Path;

/// The display keeps at most this many turns; older entries are fetched on demand.
pub const HISTORY_LIMIT: usize = 64;

pub fn first_visible_turn(total: u64) -> u64 {
    total.saturating_sub(HISTORY_LIMIT as u64)
}

fn user_turn(event: &Value) -> Option<u64> {
    if event_kind(event) == "user"
        && !event
            .get("queued")
            .and_then(Value::as_bool)
            .unwrap_or(false)
    {
        event.get("n").and_then(Value::as_u64)
    } else {
        None
    }
}

fn last_user_turn(events: &[Value]) -> Option<u64> {
    events.iter().rev().find_map(user_turn)
}

/// Apply the 64-turn display boundary to a recent page (same rules as `web/history-window.js`).
pub fn recent_page(page: SessionPage, first: u64) -> SessionPage {
    if let Some(asked_n) = page
        .asked
        .as_ref()
        .and_then(|asked| asked.get("n"))
        .and_then(Value::as_u64)
    {
        if asked_n >= first {
            return page;
        }
    }
    let at = page
        .history
        .iter()
        .position(|event| user_turn(event).map(|n| n >= first).unwrap_or(false));
    let at = match at {
        Some(index) if index == 0 => {
            if page
                .history
                .first()
                .and_then(|event| event.get("n"))
                .and_then(Value::as_u64)
                .map(|n| n > first)
                .unwrap_or(false)
            {
                return page;
            }
            index
        }
        Some(index) => index,
        None => page.history.len(),
    };
    SessionPage {
        history: if at >= page.history.len() {
            Vec::new()
        } else {
            page.history[at..].to_vec()
        },
        asked: None,
        before: None,
        ..page
    }
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct ReadingPosition {
    pub session: String,
    #[serde(default)]
    pub anchor: Value,
    #[serde(default)]
    pub offset: f64,
    #[serde(default)]
    pub updated: u64,
}

/// Persistent per-session reading coordinates (never part of the session log).
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct ReadingBookmarks {
    #[serde(default)]
    pub sessions: BTreeMap<String, ReadingPosition>,
}

impl ReadingBookmarks {
    pub fn load(path: &Path) -> Self {
        std::fs::read_to_string(path)
            .ok()
            .and_then(|text| serde_json::from_str(&text).ok())
            .unwrap_or_default()
    }

    pub fn save(&self, path: &Path) -> std::io::Result<()> {
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent)?;
        }
        let text = serde_json::to_string(self).unwrap_or_else(|_| "{}".into());
        std::fs::write(path, text)
    }

    pub fn remember(&mut self, position: ReadingPosition) {
        if position.session.is_empty() {
            return;
        }
        self.sessions.insert(position.session.clone(), position);
    }

    pub fn forget(&mut self, session: &str) {
        self.sessions.remove(session);
    }

    pub fn get(&self, session: &str) -> Option<&ReadingPosition> {
        self.sessions.get(session)
    }
}

/// The locally loaded history slice for the open session.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct HistoryWindow {
    pub events: Vec<Value>,
    pub before: Option<String>,
    pub after: Option<String>,
    pub total: Option<u64>,
    pub asked: Option<Value>,
    pub has_older: bool,
    /// Disjoint jump window metadata: turns before `until` belong to the old page, newer ones are live.
    #[serde(default)]
    pub range: Option<HistoryRange>,
    #[serde(default)]
    pub replayed: Vec<Value>,
    #[serde(default)]
    pub positions: Vec<Value>,
    #[serde(default)]
    pub jump: bool,
    #[serde(default)]
    pub glide: bool,
    #[serde(default)]
    pub near_bottom: bool,
    #[serde(default)]
    pub clock: u64,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct HistoryRange {
    pub start: u64,
    pub until: u64,
    pub gap_pending: bool,
    pub gap_below_view: bool,
}

/// Effect of a live event on the open timeline page (`app.js::show`).
#[derive(Debug, Clone, PartialEq)]
pub enum TimelinePageUpdate {
    /// Replay or no timeline page: nothing to update.
    None,
    /// Workspace receipts stay in the overlap with only their receipt field preserved.
    Keep(Value),
    /// Any other live event invalidates the page (`timelinePage.replayed = null`).
    Reset,
}

/// `show(ev)` timeline-page filter: ignored state events do not disturb the page; only
/// `merge_success` (with `merge`) and `remote_result` (with `transfer`) survive into the overlap.
pub fn timeline_live_event(ev: &Value, replaying: bool, has_timeline_page: bool) -> TimelinePageUpdate {
    if replaying || !has_timeline_page {
        return TimelinePageUpdate::None;
    }
    let kind = ev.get("type").and_then(Value::as_str).unwrap_or("");
    if ["external", "hello", "idle", "flags", "suggestion"].contains(&kind) {
        return TimelinePageUpdate::None;
    }
    if kind == "merge_success" || kind == "remote_result" {
        let field = if kind == "merge_success" { "merge" } else { "transfer" };
        let mut kept = Map::new();
        kept.insert("type".into(), Value::String(kind.to_string()));
        kept.insert(field.into(), ev.get(field).cloned().unwrap_or(Value::Null));
        kept.insert("at".into(), ev.get("at").cloned().unwrap_or(Value::Null));
        return TimelinePageUpdate::Keep(Value::Object(kept));
    }
    TimelinePageUpdate::Reset
}

/// `display_events` / export timeline passthrough: workspace receipts keep `merge`/`transfer`.
pub fn display_event_passthrough(ev: &Value) -> bool {
    matches!(ev.get("type").and_then(Value::as_str), Some("merge_success" | "remote_result"))
}

impl HistoryRange {
    fn cancel_condition(&self, first: u64) -> bool {
        self.start < first && self.until <= first
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ExternalOutcome {
    Appended,
    Merged,
    Replaced,
    Rewound,
}

impl HistoryWindow {
    /// Replace the window with a fresh `page=recent` response.
    pub fn load_recent(&mut self, page: SessionPage) {
        let total = page
            .total
            .or_else(|| last_user_turn(&page.history).map(|n| n + 1));
        let first = total.map(first_visible_turn).unwrap_or(0);
        let mut page = recent_page(page, first);
        if page.total.is_none() {
            page.total = total;
        }
        self.events = page.history;
        self.before = page.before;
        self.after = None;
        self.total = page.total.or(total);
        self.asked = page.asked;
        self.has_older = self.before.is_some();
    }

    /// Prepend an older page fetched with `history_before`. Events already present stay once.
    pub fn merge_older(&mut self, older: SessionPage) {
        let mut merged = older.history;
        let existing_start = self.events.first().cloned();
        if let (Some(last_older), Some(existing)) = (merged.last(), existing_start.as_ref()) {
            if last_older == existing {
                merged.pop();
            }
        }
        merged.extend(std::mem::take(&mut self.events));
        self.events = merged;
        self.before = older.before;
        if older.total.is_some() {
            self.total = older.total;
        }
        self.has_older = self.before.is_some();
    }

    /// Keep only the newest 64 turns (called when total moved forward).
    pub fn trim_to_window(&mut self) {
        let Some(total) = self.total else {
            return;
        };
        let first = first_visible_turn(total);
        if first == 0 {
            return;
        }
        let Some(index) = self
            .events
            .iter()
            .position(|event| user_turn(event).map(|n| n >= first).unwrap_or(false))
        else {
            return;
        };
        if index > 0 {
            self.events.drain(..index);
        }
    }

    pub fn turn_count(&self) -> usize {
        self.events
            .iter()
            .filter(|event| user_turn(event).is_some())
            .count()
    }

    pub fn needs_older(&self) -> bool {
        self.has_older && self.before.is_some()
    }
}

fn event_n(event: &Value) -> Option<u64> {
    event.get("n").and_then(Value::as_u64)
}

fn event_text(event: &Value) -> Option<&str> {
    event.get("text").and_then(Value::as_str)
}

fn is_user_event(event: &Value) -> bool {
    event_kind(event) == "user"
        && !event.get("queued").and_then(Value::as_bool).unwrap_or(false)
}

fn same_turn(a: &Value, b: &Value) -> bool {
    let Some(na) = event_n(a) else { return false };
    if Some(na) != event_n(b) || event_text(a) != event_text(b) {
        return false;
    }
    match (
        a.get("at").and_then(Value::as_u64),
        b.get("at").and_then(Value::as_u64),
    ) {
        (Some(x), Some(y)) => x == y,
        _ => true,
    }
}

fn data_history(data: &Value) -> Vec<Value> {
    data.get("history").and_then(Value::as_array).cloned().unwrap_or_default()
}

fn data_first(data: &Value, history: &[Value]) -> Option<Value> {
    data.get("asked").filter(|v| !v.is_null()).cloned().or_else(|| history.first().cloned())
}

fn data_total(data: &Value) -> Option<u64> {
    data.get("total").and_then(Value::as_u64)
}

fn apply_data_header(window: &mut HistoryWindow, data: &Value) {
    if let Some(total) = data_total(data) {
        window.total = Some(total);
    }
    window.before = data.get("before").and_then(Value::as_str).map(str::to_string);
    window.has_older = window.before.is_some();
    window.asked = data.get("asked").filter(|v| !v.is_null()).cloned();
    if let Some(positions) = data.get("positions").and_then(Value::as_array) {
        window.positions = positions.clone();
    }
}

/// `replaceRecentPage`: while reading a disjoint jump window, only swap the recent page beyond the gap.
pub fn replace_recent_page(window: &mut HistoryWindow, data: &Value) -> bool {
    let history = data_history(data);
    let Some(range) = window.range.clone() else { return false };
    let before = data.get("before").and_then(Value::as_str);
    let first = data_first(data, &history);
    let Some(first_n) = first.as_ref().and_then(event_n) else { return false };
    if before.is_none()
        || first_n >= range.until
        || window.jump
        || window.glide
        || range.gap_pending
        || !range.gap_below_view
    {
        return false;
    }
    window.events = history;
    if let Some(asked) = data.get("asked").filter(|v| !v.is_null()) {
        if !window.events.iter().any(|event| is_user_event(event) && event_n(event) == Some(first_n)) {
            window.events.insert(0, asked.clone());
        }
    }
    window.asked = data.get("asked").filter(|v| !v.is_null()).cloned();
    window.before = before.map(str::to_string);
    window.has_older = window.before.is_some();
    window.total = data_total(data);
    if let Some(range) = window.range.as_mut() {
        range.until = first_n;
    }
    window.replayed = window.events.clone();
    true
}

/// `replaceLastAnswer`: contiguous history keeps everything through the last known question; only its
/// answer (the tail after that question) is refreshed.
pub fn replace_last_answer(window: &mut HistoryWindow, data: &Value) -> bool {
    let last = window.asked.clone().or_else(|| {
        window
            .events
            .iter()
            .rev()
            .find(|event| is_user_event(event))
            .cloned()
    });
    let Some(last) = last else { return false };
    let Some(last_n) = event_n(&last) else { return false };
    let Some(question_index) = window
        .events
        .iter()
        .position(|event| is_user_event(event) && event_n(event) == Some(last_n))
    else {
        return false;
    };
    let history = data_history(data);
    let index = history
        .iter()
        .position(|event| is_user_event(event) && event_n(event) == Some(last_n))
        .map(|i| i as isize)
        .unwrap_or(-1);
    let has_asked = data.get("asked").map(|v| !v.is_null()).unwrap_or(false);
    if has_asked {
        let pinned = window.asked.as_ref();
        let same_question = pinned
            .and_then(|p| event_n(p))
            .map(|n| n == last_n)
            .unwrap_or(false);
        if !same_question || window.jump {
            return false;
        }
        // The page starts inside the answer; its pinned question is not a second sent message.
        if !window.events[question_index + 1..].iter().any(|e| event_kind(e) == "history-edge") {
            // Without an explicit edge marker the pinned boundary is equivalent to the question.
        }
    } else if index < 0 {
        return false;
    }
    let tail_start = if has_asked {
        0
    } else {
        index as usize + 1
    };
    window.events.truncate(question_index + 1);
    window.events.extend(history.into_iter().skip(tail_start));
    if let Some(at) = event_n(&last) {
        window.clock = last.get("at").and_then(Value::as_u64).unwrap_or(at);
    }
    window.before = data.get("before").and_then(Value::as_str).map(str::to_string);
    window.has_older = window.before.is_some();
    window.total = data_total(data);
    if has_asked {
        window.asked = data.get("asked").cloned();
    }
    window.replayed = data_history(data);
    true
}

/// `mergeExternalPage`: append a new page or refresh the turn that is still in progress.
pub fn merge_external_page(window: &mut HistoryWindow, data: &Value) -> bool {
    let history = data_history(data);
    let last = window.asked.clone().or_else(|| {
        window
            .events
            .iter()
            .rev()
            .find(|event| is_user_event(event))
            .cloned()
    });
    let Some(last) = last else { return false };
    let Some(last_n) = event_n(&last) else { return false };
    let index = history
        .iter()
        .position(|event| is_user_event(event) && event_n(event) == Some(last_n));
    let shared = data
        .get("asked")
        .filter(|v| !v.is_null())
        .cloned()
        .or_else(|| index.and_then(|i| history.get(i).cloned()));
    let same = shared.as_ref().map(|s| same_turn(s, &last)).unwrap_or(false);
    let first = data_first(data, &history);
    let Some(first_n) = first.as_ref().and_then(event_n) else { return false };
    if !same && !(first_n > last_n) {
        return false;
    }
    if replace_recent_page(window, data) {
        return true;
    }
    if same {
        return replace_last_answer(window, data);
    }
    if data.get("asked").map(|v| !v.is_null()).unwrap_or(false) || first_n != last_n + 1 {
        return false;
    }
    window.events.extend(history);
    window.replayed = data_history(data);
    apply_data_header(window, data);
    true
}

/// `appendExternal`: compare overlapping recent pages before appending; older pages stay in place.
pub fn append_external(window: &mut HistoryWindow, data: &Value) -> bool {
    let previous = &window.replayed;
    let history = data_history(data);
    if previous.is_empty() || history.is_empty() {
        return false;
    }
    let asked = data.get("asked").filter(|v| !v.is_null());
    let (from, start) = if let Some(asked) = asked {
        let Some(last) = window.asked.as_ref() else { return false };
        if !same_turn(asked, last) {
            return false;
        }
        let positions = data.get("positions").and_then(Value::as_array);
        let pos = positions.and_then(|p| p.first());
        let from = pos
            .and_then(|p| window.positions.iter().position(|x| x == p))
            .unwrap_or(usize::MAX);
        (from, 0usize)
    } else {
        if window.range.is_some() {
            return false;
        }
        let first = previous
            .first()
            .and_then(event_n)
            .zip(history.first().and_then(event_n))
            .map(|(a, b)| a.max(b));
        let Some(first) = first else { return false };
        let is_question = |event: &Value| is_user_event(event) && event_n(event) == Some(first);
        let from = previous.iter().position(is_question);
        let start = history.iter().position(is_question);
        match (from, start) {
            (Some(f), Some(s)) => (f, s),
            _ => return false,
        }
    };
    if from == usize::MAX || from >= previous.len() {
        return false;
    }
    let end = start + previous.len() - from;
    if history.len() < end {
        return false;
    }
    if previous[from..] != history[start..end] {
        return false;
    }
    window.events.extend_from_slice(&history[end..]);
    window.replayed = history;
    if let Some(total) = data_total(data) {
        advance_history(window, total);
    }
    window.before = data.get("before").and_then(Value::as_str).map(str::to_string);
    window.has_older = window.before.is_some();
    true
}

/// `updateExternalHistory`: choose incremental update vs a full replacement (rewind resets cursors).
pub fn update_external_history(window: &mut HistoryWindow, data: &Value) -> ExternalOutcome {
    let history = data_history(data);
    let last = window.asked.clone().or_else(|| {
        window
            .events
            .iter()
            .rev()
            .find(|event| is_user_event(event))
            .cloned()
    });
    let total = data_total(data);
    let rewind = total
        .zip(window.total)
        .map(|(t, p)| t < p)
        .unwrap_or(false)
        || total.zip(last.as_ref().and_then(event_n)).map(|(t, n)| t <= n).unwrap_or(false);
    if !rewind && last.is_some() && window.total.is_some() {
        if append_external(window, data) {
            return ExternalOutcome::Appended;
        }
        if merge_external_page(window, data) {
            return ExternalOutcome::Merged;
        }
    } else if !rewind && last.is_some() && merge_external_page(window, data) {
        return ExternalOutcome::Merged;
    }
    if rewind {
        window.range = None;
        window.positions.clear();
        window.asked = None;
    }
    window.events = history;
    apply_data_header(window, data);
    window.replayed = window.events.clone();
    if let Some(total) = total {
        advance_history(window, total);
    }
    if rewind { ExternalOutcome::Rewound } else { ExternalOutcome::Replaced }
}

/// `recentTranscript`: bound a full replay the same way as an initial three-turn page.
pub fn recent_transcript(history: Vec<Value>, page: SessionPage) -> SessionPage {
    let last = history.iter().rev().find_map(|event| user_turn(event));
    let total = page.total.or_else(|| last.map(|n| n + 1));
    let page = SessionPage {
        history,
        total,
        ..page
    };
    recent_page(page, total.map(first_visible_turn).unwrap_or(0))
}

/// `advanceHistory`: apply the moved 64-turn boundary. Returns the turn numbers that fell out.
pub fn advance_history(window: &mut HistoryWindow, total: u64) -> Vec<u64> {
    let first = first_visible_turn(total);
    let previous = first_visible_turn(window.total.unwrap_or(0));
    window.total = Some(total);
    if first <= previous {
        return Vec::new();
    }
    if let Some(range) = window.range.as_ref() {
        if range.cancel_condition(first) {
            window.range = None;
        } else if let Some(range) = window.range.as_mut() {
            range.start = range.start.max(first);
        }
    }
    let mut removed = Vec::new();
    let keep_from = window
        .events
        .iter()
        .position(|event| is_user_event(event) && event_n(event).map(|n| n >= first).unwrap_or(false));
    let Some(keep_from) = keep_from else { return removed };
    // Do not drop the boundary question when only its reply is older than the window.
    if keep_from == 0 {
        return removed;
    }
    for event in &window.events[..keep_from] {
        if let Some(n) = user_turn(event) {
            removed.push(n);
        }
    }
    window.events.drain(..keep_from);
    removed
}

/// `foldPagedTurn`: describe how a seam-crossing run is stitched. Indices refer to the slice after
/// the preceding boundary; `box` is the disclosure kept (preferring a live box), `prefix` gets
/// earlier sequence numbers when a live/partial box precedes a queued follow-up.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FoldPlan {
    pub ordered: Vec<usize>,
    pub box_index: Option<usize>,
    pub live: bool,
    pub prefix: Vec<usize>,
    pub answer: Option<usize>,
}

pub fn fold_paged_turn(events: &[Value], right: usize, prepend: bool) -> FoldPlan {
    let is_boundary = |event: &Value| event_kind(event) == "user";
    if right >= events.len() || is_boundary(&events[right]) {
        return FoldPlan {
            ordered: Vec::new(),
            box_index: None,
            live: false,
            prefix: Vec::new(),
            answer: None,
        };
    }
    let mut first = right;
    while first > 0 && !is_boundary(&events[first - 1]) {
        first -= 1;
    }
    let mut left = Vec::new();
    let mut tail = Vec::new();
    let mut in_tail = false;
    for index in first..events.len() {
        if is_boundary(&events[index]) {
            break;
        }
        if index == right {
            in_tail = true;
        }
        if in_tail {
            tail.push(index);
        } else {
            left.push(index);
        }
    }
    let is_box = |index: usize| {
        matches!(
            event_kind(&events[index]),
            "turn" | "part" | "live" | "turn_group"
        )
    };
    let live_box = (first..events.len())
        .take_while(|i| !is_boundary(&events[*i]))
        .find(|i| is_box(*i) && event_kind(&events[*i]) == "live");
    let box_index = live_box.or_else(|| {
        let boxes: Vec<usize> = (first..events.len())
            .take_while(|i| !is_boundary(&events[*i]))
            .filter(|i| is_box(*i))
            .collect();
        if prepend { boxes.last().copied() } else { boxes.first().copied() }
    });
    let live = box_index.map(|i| event_kind(&events[i]) == "live").unwrap_or(false);
    let prefix = if !tail.is_empty() && box_index.map(|i| i < right).unwrap_or(false) {
        left.clone()
    } else {
        Vec::new()
    };
    let mut ordered = left;
    ordered.extend(tail);
    let answer = ordered
        .iter()
        .rev()
        .find(|i| matches!(event_kind(&events[**i]), "assistant" | "text" | "say"))
        .copied();
    FoldPlan {
        ordered,
        box_index,
        live,
        prefix,
        answer,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn user(n: u64) -> Value {
        json!({"type": "user", "text": format!("q{n}"), "n": n, "queued": false})
    }

    fn assistant(text: &str) -> Value {
        json!({"type": "assistant", "text": text})
    }

    #[test]
    fn recent_page_trims_turns_before_the_window() {
        let mut history = Vec::new();
        for n in 0..70 {
            history.push(user(n));
            history.push(assistant(&format!("a{n}")));
        }
        let page = SessionPage {
            history,
            before: Some("0:0".into()),
            total: Some(70),
            ..SessionPage::default()
        };
        let trimmed = recent_page(page, first_visible_turn(70));
        assert_eq!(first_visible_turn(70), 6);
        // 70 turns in the page, keep turns 6..69 -> first event is user(6)
        assert_eq!(trimmed.history[0]["n"], 6);
        assert_eq!(trimmed.history.len(), 64 * 2);
        assert!(trimmed.before.is_none());
        assert!(trimmed.asked.is_none());
    }

    #[test]
    fn recent_page_keeps_a_pinned_question_inside_the_oldest_reply() {
        let page = SessionPage {
            history: vec![user(10), assistant("reply")],
            asked: Some(json!({"n": 10, "text": "q10"})),
            before: Some("x".into()),
            total: Some(70),
            ..SessionPage::default()
        };
        let kept = recent_page(page, 6);
        assert_eq!(kept.history.len(), 2);
        assert_eq!(kept.before.as_deref(), Some("x"));
    }

    #[test]
    fn history_window_loads_merges_and_trims() {
        let mut window = HistoryWindow::default();
        let recent = SessionPage {
            history: vec![user(6), assistant("six"), user(7), assistant("seven")],
            before: Some("5:0".into()),
            total: Some(8),
            ..SessionPage::default()
        };
        window.load_recent(recent);
        assert!(window.needs_older());
        assert_eq!(window.turn_count(), 2);

        window.merge_older(SessionPage {
            history: vec![user(4), assistant("four"), user(5), assistant("five")],
            before: Some("3:0".into()),
            total: Some(8),
            ..SessionPage::default()
        });
        assert_eq!(window.events.len(), 8);
        assert_eq!(window.events[0]["n"], 4);
        assert_eq!(window.before.as_deref(), Some("3:0"));

        // Without overlap events are kept as-is.
        window.merge_older(SessionPage {
            history: vec![user(5), assistant("five")],
            before: Some("4:0".into()),
            total: Some(8),
            ..SessionPage::default()
        });
        assert_eq!(window.events.len(), 10);
    }

    #[test]
    fn trimming_removes_expired_turns_only() {
        let mut events = Vec::new();
        for n in 0..80 {
            events.push(user(n));
            events.push(assistant("a"));
        }
        let mut window = HistoryWindow {
            events,
            total: Some(80),
            before: Some("0:0".into()),
            has_older: true,
            ..HistoryWindow::default()
        };
        window.trim_to_window();
        assert_eq!(window.turn_count() as u64, HISTORY_LIMIT as u64);
        assert_eq!(window.events[0]["n"], 16);
    }

    #[test]
    fn reading_bookmarks_roundtrip() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("state/reading.json");
        let mut bookmarks = ReadingBookmarks::default();
        bookmarks.remember(ReadingPosition {
            session: "s1".into(),
            anchor: json!({"n": 3}),
            offset: 12.5,
            updated: 100,
        });
        bookmarks.save(&path).unwrap();
        let loaded = ReadingBookmarks::load(&path);
        assert_eq!(loaded.get("s1").unwrap().offset, 12.5);
        assert_eq!(loaded.get("s1").unwrap().anchor["n"], 3);
    }
}

#[cfg(test)]
mod update_tests {
    use super::*;
    use serde_json::json;

    fn u(n: u64, text: &str) -> Value {
        json!({"type": "user", "text": text, "n": n, "queued": false, "at": 100 + n})
    }
    fn a(text: &str) -> Value {
        json!({"type": "assistant", "text": text})
    }
    fn window() -> HistoryWindow {
        let mut w = HistoryWindow::default();
        w.events = vec![u(1, "q1"), a("a1"), u(2, "q2"), a("a2")];
        w.asked = Some(u(2, "q2"));
        w.total = Some(3);
        w.before = Some("0:0".into());
        w.has_older = true;
        w.replayed = w.events.clone();
        w
    }

    #[test]
    fn replace_last_answer_keeps_question_and_replaces_tail() {
        let mut w = window();
        let data = json!({"history": [u(2, "q2"), a("a2 final")], "total": 3});
        assert!(merge_external_page(&mut w, &data));
        assert_eq!(w.events.last().unwrap()["text"], "a2 final");
        assert_eq!(w.events.iter().filter(|e| event_kind(e) == "user").count(), 2);
        assert_eq!(w.events.len(), 4);
    }

    #[test]
    fn merge_appends_next_page_only_when_contiguous() {
        let mut w = window();
        let next = json!({"history": [u(3, "q3"), a("a3")], "before": "2:0", "total": 4});
        assert!(merge_external_page(&mut w, &next));
        assert_eq!(w.events.last().unwrap()["text"], "a3");
        assert_eq!(w.total, Some(4));
        let skipped = json!({"history": [u(5, "q5"), a("a5")], "total": 6});
        let mut w2 = window();
        assert!(!merge_external_page(&mut w2, &skipped));
        assert_eq!(w2.events.len(), 4);
    }

    #[test]
    fn append_external_checks_overlap_and_advances_window() {
        let mut w = window();
        let data = json!({
            "history": [u(2, "q2"), a("a2"), u(3, "q3"), a("a3")],
            "total": 4
        });
        assert!(append_external(&mut w, &data));
        assert_eq!(w.events.len(), 6);
        assert_eq!(w.total, Some(4));
        let mismatch = json!({"history": [u(2, "q2"), a("changed"), u(4, "q4")], "total": 5});
        assert!(!append_external(&mut w, &mismatch));
    }

    #[test]
    fn update_external_rewinds_on_smaller_total_or_last_turn() {
        let mut w = window();
        let data = json!({"history": [u(1, "q1"), a("a1")], "total": 2});
        assert_eq!(update_external_history(&mut w, &data), ExternalOutcome::Rewound);
        assert!(w.range.is_none());
        assert_eq!(w.total, Some(2));
        assert_eq!(w.asked, None);
        assert_eq!(w.events.len(), 2);
    }

    #[test]
    fn replace_recent_page_requires_visible_gap_and_until_boundary() {
        let mut w = window();
        w.range = Some(HistoryRange {
            start: 1,
            until: 12,
            gap_pending: false,
            gap_below_view: true,
        });
        let data = json!({"history": [u(10, "q10"), a("a10")], "before": "9:0", "total": 11});
        assert!(replace_recent_page(&mut w, &data));
        assert_eq!(w.range.as_ref().unwrap().until, 10);
        assert_eq!(w.events[0]["n"], 10);
        let mut pending = window();
        pending.range = Some(HistoryRange { start: 1, until: 9, gap_pending: true, gap_below_view: true });
        assert!(!replace_recent_page(&mut pending, &data));
    }

    #[test]
    fn recent_transcript_bounds_and_fold_plan_orders_seam() {
        let mut history = Vec::new();
        for n in 0..70 {
            history.push(u(n, &format!("q{n}")));
            history.push(a("x"));
        }
        let page = SessionPage { history, total: None, ..SessionPage::default() };
        let history = page.history.clone();
        let bounded = recent_transcript(history, page);
        assert_eq!(bounded.total, Some(70));
        assert_eq!(bounded.history[0]["n"], 6);
        let events = vec![u(1, "q"), a("left"), json!({"type":"live"}), a("tail"), json!({"type":"user","n":2,"text":"q2"})];
        let plan = fold_paged_turn(&events, 3, false);
        assert_eq!(plan.ordered, vec![1, 2, 3]);
        assert_eq!(plan.box_index, Some(2));
        assert!(plan.live);
        assert_eq!(plan.prefix, vec![1, 2]);
        assert_eq!(plan.answer, Some(3));
    }
    #[test]
    fn timeline_page_filter_keeps_only_workspace_receipts() {
        let merge = json!({"type": "merge_success", "merge": {"incoming": true}, "at": 10, "extra": 1});
        let transfer = json!({"type": "remote_result", "transfer": {"action": "push", "status": "ok"}, "at": 11});
        let text = json!({"type": "text", "text": "hi", "at": 12});
        assert_eq!(timeline_live_event(&merge, true, true), TimelinePageUpdate::None);
        assert_eq!(timeline_live_event(&merge, false, false), TimelinePageUpdate::None);
        assert_eq!(timeline_live_event(&json!({"type": "flags"}), false, true), TimelinePageUpdate::None);
        assert_eq!(
            timeline_live_event(&merge, false, true),
            TimelinePageUpdate::Keep(json!({"type": "merge_success", "merge": {"incoming": true}, "at": 10}))
        );
        assert_eq!(
            timeline_live_event(&transfer, false, true),
            TimelinePageUpdate::Keep(json!({"type": "remote_result", "transfer": {"action": "push", "status": "ok"}, "at": 11}))
        );
        assert_eq!(timeline_live_event(&text, false, true), TimelinePageUpdate::Reset);
        assert!(display_event_passthrough(&merge));
        assert!(display_event_passthrough(&transfer));
        assert!(!display_event_passthrough(&text));
        // History window replay keeps the receipt verbatim with its transfer payload.
        let mut window = HistoryWindow::default();
        let data = json!({"history": [transfer.clone()], "total": 1});
        update_external_history(&mut window, &data);
        assert_eq!(window.replayed[0]["transfer"]["status"], "ok");
    }
}
