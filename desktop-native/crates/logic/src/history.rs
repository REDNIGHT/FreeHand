//! History windowing and paging: keeps the recent 64 turns, prepends older pages, and stores reading positions.

use crate::model::{SessionPage, event_kind};
use serde::{Deserialize, Serialize};
use serde_json::Value;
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
