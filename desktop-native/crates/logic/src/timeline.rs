//! Timeline rail summaries, manual turn bookmarks and reading-position capture/restore.
//! Mirrors the non-DOM rules of `web/timeline.js`, `web/timeline-bookmarks.js` and
//! `web/reading-bookmark.js`.

use crate::history::first_visible_turn;
use crate::model::event_kind;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::BTreeMap;
use std::path::Path;

pub const RECENT_TURNS: u64 = 16;
pub const GROUP_SIZE: u64 = 16;

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TimelineTurn {
    pub n: u64,
    pub text: String,
    #[serde(default)]
    pub at: u64,
    #[serde(default)]
    pub has_tools: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TimelineSummary {
    pub turns: Vec<TimelineTurn>,
    pub total: u64,
    pub recent: u64,
    pub earlier: u64,
    pub visible_start: u64,
    pub visible_end: u64,
}

impl TimelineSummary {
    /// Dot range shown for the rail: recent 16 turns, grouped in blocks of 16 when scrolled older.
    pub fn groups(&self) -> Vec<(u64, u64)> {
        let mut groups = Vec::new();
        if self.turns.is_empty() {
            return groups;
        }
        let first = self.turns.iter().map(|t| t.n).min().unwrap_or(0);
        let last = self.turns.iter().map(|t| t.n).max().unwrap_or(first);
        let mut start = first;
        while start <= last {
            let end = (start + GROUP_SIZE - 1).min(last);
            groups.push((start, end));
            start = end + 1;
        }
        groups
    }

    pub fn turn(&self, n: u64) -> Option<&TimelineTurn> {
        self.turns.iter().find(|turn| turn.n == n)
    }
}

/// Summarize turns from transcript history (user questions, timestamps and whether tools ran).
pub fn summarize_timeline(events: &[Value], total: Option<u64>) -> TimelineSummary {
    let mut turns: Vec<TimelineTurn> = Vec::new();
    for event in events {
        match event_kind(event) {
            "user" => {
                if event.get("queued").and_then(Value::as_bool).unwrap_or(false) {
                    continue;
                }
                let Some(n) = event.get("n").and_then(Value::as_u64) else { continue };
                let text = event
                    .get("text")
                    .and_then(Value::as_str)
                    .or_else(|| event.get("title").and_then(Value::as_str))
                    .unwrap_or("")
                    .to_string();
                turns.push(TimelineTurn {
                    n,
                    text,
                    at: event.get("at").and_then(Value::as_u64).unwrap_or(0),
                    has_tools: false,
                });
            }
            "tool" | "tool_call" | "shell" => {
                if let Some(last) = turns.last_mut() {
                    last.has_tools = true;
                }
            }
            _ => {}
        }
    }
    let last_n = turns.last().map(|t| t.n);
    let total = total.or_else(|| last_n.map(|n| n + 1)).unwrap_or(0);
    let visible_start = first_visible_turn(total);
    let recent = total.saturating_sub(visible_start);
    TimelineSummary {
        turns,
        total,
        recent,
        earlier: visible_start,
        visible_start: visible_start + 1,
        visible_end: total,
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TurnBookmark {
    pub turn: u64,
    #[serde(default)]
    pub at: u64,
    #[serde(default)]
    pub block: i64,
    #[serde(default)]
    pub offset: i64,
    #[serde(default)]
    pub top: f64,
    #[serde(default)]
    pub excerpt: String,
}

/// Manual per-turn bookmarks stored under `freehand.turnBookmarks.<session>`.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct TurnBookmarks {
    #[serde(default)]
    pub sessions: BTreeMap<String, BTreeMap<String, TurnBookmark>>,
}

impl TurnBookmarks {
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
        std::fs::write(path, serde_json::to_string(self).unwrap_or_else(|_| "{}".into()))
    }

    pub fn bookmarks(&self, session: &str) -> BTreeMap<u64, TurnBookmark> {
        self.sessions
            .get(session)
            .map(|map| {
                map.iter()
                    .filter_map(|(n, b)| n.parse::<u64>().ok().map(|n| (n, b.clone())))
                    .collect()
            })
            .unwrap_or_default()
    }

    pub fn change(&mut self, session: &str, n: u64, value: Option<TurnBookmark>) {
        let map = self.sessions.entry(session.to_string()).or_default();
        match value {
            Some(bookmark) => {
                map.insert(n.to_string(), bookmark);
            }
            None => {
                map.remove(&n.to_string());
            }
        }
        if map.is_empty() {
            self.sessions.remove(session);
        }
    }

    /// Title/action for a dot or group button (`refresh` in timeline-bookmarks.js).
    pub fn button_label(&self, session: &str, start: u64, end: u64, group: bool) -> ButtonLabel {
        let saved = self.bookmarks(session);
        let marked: Vec<&TurnBookmark> = saved
            .iter()
            .filter(|(n, _)| **n >= start && **n <= end)
            .map(|(_, b)| b)
            .collect();
        let action = if group {
            "Show turns".to_string()
        } else if !marked.is_empty() {
            "Jump to bookmark · Right-click to delete".to_string()
        } else {
            "Add bookmark".to_string()
        };
        let excerpt = marked
            .iter()
            .map(|b| b.excerpt.as_str())
            .filter(|text| !text.is_empty())
            .collect::<Vec<_>>()
            .join("\n");
        ButtonLabel {
            saved: !marked.is_empty(),
            title: if excerpt.is_empty() {
                action.clone()
            } else {
                format!("{action}\n{excerpt}")
            },
            aria: format!("{action} · {}", start + 1),
        }
    }

    /// Create a bookmark for an unloaded or current turn; returns the stored value.
    pub fn bookmark_turn(
        &mut self,
        session: &str,
        n: u64,
        at: Option<u64>,
        text: &str,
        current: bool,
        top: f64,
    ) -> TurnBookmark {
        let value = if current {
            TurnBookmark {
                turn: n,
                at: at.unwrap_or(0),
                block: 0,
                offset: -1,
                top,
                excerpt: text.to_string(),
            }
        } else {
            TurnBookmark {
                turn: n,
                at: at.unwrap_or(0),
                block: 0,
                offset: -1,
                top: 16.0,
                excerpt: text.to_string(),
            }
        };
        self.change(session, n, Some(value.clone()));
        value
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ButtonLabel {
    pub saved: bool,
    pub title: String,
    pub aria: String,
}

/// Persisted reading position (`reading-position` request body).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ReadingPoint {
    #[serde(default, skip_serializing_if = "is_false")]
    pub bottom: bool,
    #[serde(default)]
    pub turn: u64,
    #[serde(default)]
    pub at: u64,
    #[serde(default)]
    pub block: i64,
    #[serde(default)]
    pub offset: i64,
    #[serde(default)]
    pub top: f64,
    #[serde(default)]
    pub line: f64,
    #[serde(default)]
    pub total: Option<u64>,
    #[serde(default)]
    pub tail: u64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub excerpt: Option<String>,
}

fn is_false(value: &bool) -> bool {
    !*value
}

impl ReadingPoint {
    pub fn bottom(total: Option<u64>) -> Self {
        Self {
            bottom: true,
            turn: 0,
            at: 0,
            block: 0,
            offset: -1,
            top: 0.0,
            line: 0.0,
            total,
            tail: 0,
            excerpt: None,
        }
    }

    pub fn to_json(&self) -> Value {
        serde_json::to_value(self).unwrap_or(Value::Null)
    }

    pub fn from_json(value: &Value) -> Option<Self> {
        if value.get("bottom").and_then(Value::as_bool).unwrap_or(false) {
            return Some(Self::bottom(value.get("total").and_then(Value::as_u64)));
        }
        serde_json::from_value(value.clone()).ok()
    }
}

/// Inputs from the display layer needed to compute a reading point without touching the DOM.
#[derive(Debug, Clone, PartialEq)]
pub struct ReadingView {
    pub session: String,
    pub total: Option<u64>,
    pub near_bottom: bool,
    pub restoring: bool,
    pub jump: bool,
    pub glide: bool,
    pub reading_error: bool,
    /// Current position relative to the log element.
    pub turn: u64,
    pub at: u64,
    pub block: i64,
    pub offset: i64,
    pub top: f64,
    pub line: f64,
    pub element_top: f64,
    pub excerpt: Option<String>,
    /// Length of the last answer block (the `tailSize()` comparison).
    pub tail: u64,
    /// True when the reply containing the position is a clipped/sliced page.
    pub before_question_matches: bool,
}

/// `capture(page, explicit)`: near-bottom returns `{bottom: true}` unless an explicit bookmark is
/// requested. Clipped replies address their suffix with negative block indices.
pub fn capture_reading(view: &ReadingView, explicit: bool) -> Option<ReadingPoint> {
    if view.restoring || view.jump || view.glide || view.reading_error {
        return None;
    }
    if !explicit && view.near_bottom {
        return Some(ReadingPoint::bottom(view.total));
    }
    if view.turn == 0 && view.at == 0 && view.top == 0.0 && view.excerpt.is_none() {
        return None;
    }
    let block = if view.block != 0 && view.before_question_matches {
        -1
    } else {
        view.block
    };
    let mut point = ReadingPoint {
        bottom: false,
        turn: view.turn,
        at: view.at,
        block,
        offset: view.offset,
        top: view.element_top,
        line: view.top,
        total: view.total,
        tail: view.tail,
        excerpt: None,
    };
    if explicit {
        let text = view.excerpt.clone().unwrap_or_default();
        let trimmed = text.split_whitespace().collect::<Vec<_>>().join(" ");
        let chars: Vec<char> = trimmed.chars().collect();
        let start = if chars.len() > 90 { chars.len() - 30 } else { 0 };
        let excerpt: String = chars[start..(start + 100).min(chars.len())].iter().collect();
        point.excerpt = Some(format!("{}{}", if start > 0 { "…" } else { "" }, excerpt));
    }
    Some(point)
}

/// Whether a capture differs from the saved bookmark (avoids redundant writes).
pub fn reading_changed(saved: Option<&ReadingPoint>, current: &ReadingPoint) -> bool {
    saved != Some(current)
}

#[derive(Debug, Clone, PartialEq)]
pub struct RestoreTarget {
    pub turn: u64,
    pub expired: bool,
    pub at_mismatch: bool,
    pub point: ReadingPoint,
}

/// `go(value)`: clamp to the first visible turn, flag expired turns and changed timestamps.
pub fn restore_target(value: &ReadingPoint, total: u64, current_at: u64) -> Option<RestoreTarget> {
    if value.bottom {
        return None;
    }
    let first = first_visible_turn(total);
    let turn = value.turn.max(first);
    let expired = value.turn < first;
    let at_mismatch = !expired && value.at != 0 && current_at != value.at;
    let mut point = value.clone();
    point.turn = turn;
    Some(RestoreTarget {
        turn,
        expired,
        at_mismatch,
        point,
    })
}

/// `locateBlock`: map a positive (from start) or negative (from end) block index to the block
/// position in the turn's blocks, and whether it falls on a paging edge.
pub fn locate_block(index: i64, len: usize, before_edge: bool) -> (Option<usize>, bool) {
    if len == 0 {
        return (None, true);
    }
    let position = if index > 0 {
        let at = (index - 1) as usize;
        (at < len).then_some(at)
    } else {
        let at = len as i64 + index;
        (at >= 0 && at < len as i64).then_some(at as usize)
    };
    let edge = before_edge && (position.is_none() || index <= 0);
    (position, edge)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn turn(n: u64) -> Value {
        json!({"type": "user", "n": n, "text": format!("question {n}"), "at": 1000 + n})
    }

    #[test]
    fn timeline_summary_counts_and_groups() {
        let mut events = Vec::new();
        for n in 0..40 {
            events.push(turn(n));
            events.push(json!({"type": "assistant", "text": "answer"}));
            if n == 35 {
                events.push(json!({"type": "tool", "name": "bash"}));
            }
        }
        let summary = summarize_timeline(&events, None);
        assert_eq!(summary.total, 40);
        assert_eq!(summary.visible_start, 1);
        assert_eq!(summary.visible_end, 40);
        assert_eq!(summary.turns.len(), 40);
        assert!(summary.turn(35).unwrap().has_tools);
        assert_eq!(summary.groups().first(), Some(&(0, 15)));
        assert_eq!(summary.groups().last(), Some(&(32, 39)));
    }

    #[test]
    fn bookmarks_toggle_and_label() {
        let mut bookmarks = TurnBookmarks::default();
        let value = bookmarks.bookmark_turn("s1", 3, Some(33), "question 3", false, 16.0);
        assert_eq!(value.turn, 3);
        assert!(bookmarks.button_label("s1", 0, 15, false).saved);
        let label = bookmarks.button_label("s1", 0, 15, false);
        assert!(label.title.contains("Jump to bookmark"));
        assert!(label.title.contains("question 3"));
        assert!(bookmarks.button_label("s1", 0, 15, true).title.starts_with("Show turns"));
        bookmarks.change("s1", 3, None);
        assert!(!bookmarks.button_label("s1", 0, 15, false).saved);
    }

    #[test]
    fn reading_capture_restore_and_block_location() {
        let view = ReadingView {
            session: "s1".into(),
            total: Some(80),
            near_bottom: true,
            restoring: false,
            jump: false,
            glide: false,
            reading_error: false,
            turn: 70,
            at: 1070,
            block: 2,
            offset: 5,
            top: 10.0,
            line: 20.0,
            element_top: 15.0,
            excerpt: Some("some excerpt text".into()),
            tail: 3,
            before_question_matches: false,
        };
        assert_eq!(capture_reading(&view, false), Some(ReadingPoint::bottom(Some(80))));
        let explicit = capture_reading(&view, true).unwrap();
        assert_eq!(explicit.turn, 70);
        assert_eq!(explicit.top, 15.0);
        assert!(explicit.excerpt.clone().unwrap().contains("some excerpt"));
        let cropped = ReadingView {
            block: 1,
            before_question_matches: true,
            near_bottom: false,
            ..view
        };
        assert_eq!(capture_reading(&cropped, false).unwrap().block, -1);
        let target = restore_target(&explicit, 80, 1070).unwrap();
        assert!(!target.expired);
        assert!(!target.at_mismatch);
        assert_eq!(target.turn, 70);
        let expired = restore_target(&explicit, 140, 0).unwrap();
        assert!(expired.expired);
        assert_eq!(expired.turn, first_visible_turn(140));
        assert_eq!(locate_block(2, 3, false), (Some(1), false));
        assert_eq!(locate_block(-1, 3, true), (Some(2), true));
        assert_eq!(locate_block(5, 3, true), (None, true));
    }
}
