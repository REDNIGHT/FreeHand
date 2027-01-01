//! Live text pacing and follow-scroll state from `app.js` (`PACE`, `paced`, `feed`, `closePaced`,
//! `finishPaced`, `catchUpReplies`, `paceFrame`, `followScroll`, `show` and `tick`).
//! The block stores characters instead of UTF-16 code units, so a frame never splits a character.
//! DOM drawing, layout timing and the `settle`/`catchUpReplies` call order stay in the display layer.

use serde_json::Value;

pub const PACE_MIN: f64 = 45.0;
pub const PACE_CATCHUP: f64 = 1.5;
pub const PACE_STREAM: f64 = 0.12;

#[derive(Debug, Clone, Default, PartialEq)]
pub struct PacedBlock {
    raw: Vec<char>,
    received: usize,
    shown: usize,
    drawn: usize,
    due: f64,
    budget: f64,
    rate: f64,
    closed: bool,
    finished: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FrameStep {
    /// Another frame is needed for this block (it still has text to pace or draw).
    pub more: bool,
    /// `p.drawn` advanced to `p.shown`; the caller should draw and schedule the layout-based `due`.
    pub drawn: bool,
    /// The block closed and reached its full raw length; the caller should end it.
    pub finished: bool,
}

impl PacedBlock {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn raw_len(&self) -> usize {
        self.raw.len()
    }

    pub fn shown(&self) -> usize {
        self.shown
    }

    pub fn drawn(&self) -> usize {
        self.drawn
    }

    pub fn received(&self) -> usize {
        self.received
    }

    pub fn rate(&self) -> f64 {
        self.rate
    }

    pub fn budget(&self) -> f64 {
        self.budget
    }

    pub fn due(&self) -> f64 {
        self.due
    }

    pub fn set_due(&mut self, due: f64) {
        self.due = due;
    }

    pub fn is_closed(&self) -> bool {
        self.closed
    }

    pub fn is_finished(&self) -> bool {
        self.finished
    }

    pub fn raw_text(&self) -> String {
        self.raw.iter().collect()
    }

    pub fn drawn_text(&self) -> String {
        self.raw.iter().take(self.drawn).collect()
    }

    /// `feed(p, delta, buffered)`: immediate applies replay/calm synchronously; otherwise a frame shows it.
    pub fn feed(&mut self, delta: &str, buffered: bool, immediate: bool) {
        self.closed = false;
        self.finished = false;
        if self.shown == self.raw.len() {
            self.rate = 0.0;
        }
        self.raw.extend(delta.chars());
        if buffered || immediate {
            self.shown = self.raw.len();
        }
    }

    /// `finishPaced`: reveal everything and return whether the renderer saw a partial block before.
    pub fn finish(&mut self) -> bool {
        if self.finished {
            return false;
        }
        let needs_render = self.drawn != self.raw.len();
        self.shown = self.raw.len();
        self.drawn = self.raw.len();
        self.finished = true;
        needs_render
    }

    /// `closePaced`: with immediate, finish now; otherwise let the next frames drain the backlog.
    pub fn close(&mut self, immediate: bool) -> Option<bool> {
        self.closed = true;
        if immediate {
            Some(self.finish())
        } else {
            None
        }
    }

    /// `catchUpReplies` for one block: closed blocks finish; open ones jump to the full raw length for
    /// the next frame (`due = 0`) and then pace new text.
    pub fn catch_up(&mut self) -> Option<bool> {
        if self.closed {
            Some(self.finish())
        } else {
            self.shown = self.raw.len();
            self.due = 0.0;
            None
        }
    }

    /// One `paceFrame` pass for this block. `immediate` covers replaying/calm/open disclosure.
    pub fn frame(&mut self, now: f64, dt: f64, immediate: bool) -> FrameStep {
        let len = self.raw.len();
        let behind = len.saturating_sub(self.shown);
        if behind > 0 && immediate {
            self.shown = len;
        } else if behind > 0 {
            let incoming = len.saturating_sub(self.received);
            let stream_rate = if self.rate != 0.0 && dt > 0.0 {
                ((incoming as f64) * 1000.0 / dt).min(behind as f64 / PACE_STREAM)
            } else {
                0.0
            };
            self.received = len;
            self.rate = self
                .rate
                .max(PACE_MIN)
                .max(behind as f64 / PACE_CATCHUP)
                .max(stream_rate);
            self.budget += self.rate * dt / 1000.0;
            let step = self.budget.floor();
            self.budget -= step;
            let step = if step <= 0.0 { 0usize } else { step as usize };
            self.shown = (self.shown + step).min(len);
        }
        if self.shown >= len && self.closed {
            self.finish();
            return FrameStep {
                more: false,
                drawn: false,
                finished: true,
            };
        }
        let mut drawn = false;
        if self.shown != self.drawn && now >= self.due {
            self.drawn = self.shown;
            drawn = true;
        }
        FrameStep {
            more: self.shown < len || self.shown != self.drawn,
            drawn,
            finished: false,
        }
    }
}

fn js_truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(flag) => *flag,
        Value::Number(number) => number.as_f64().map(|n| n != 0.0 && !n.is_nan()).unwrap_or(false),
        Value::String(text) => !text.is_empty(),
        Value::Array(_) | Value::Object(_) => true,
    }
}

/// `followScroll` + unseen-content marking from `show`/`followScroll`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ScrollFollow {
    /// `view.stuck !== false`: follow the newest line (default true).
    pub stuck: bool,
    /// `view.unseenContent`: buffered content arrived while the person was away from the bottom.
    pub unseen_content: bool,
}

impl Default for ScrollFollow {
    fn default() -> Self {
        Self {
            stuck: true,
            unseen_content: false,
        }
    }
}

impl ScrollFollow {
    pub fn near_bottom(&self) -> bool {
        self.stuck
    }

    /// `followScroll`: `text` is `(drawn, raw)` when a paced block is active.
    pub fn follow_scroll(&mut self, delta: f64, from_bottom: f64, text: Option<(usize, usize)>) {
        if delta == 0.0 {
            return;
        }
        if delta < 0.0 && from_bottom > 0.0 {
            self.stuck = false;
            if let Some((drawn, raw)) = text {
                if drawn < raw {
                    self.unseen_content = true;
                }
            }
        } else if from_bottom < 2.0 {
            self.stuck = true;
            self.unseen_content = false;
        }
    }

    /// `show` skips `followScroll` for a continuing text event while replaying.
    pub fn should_follow_scroll(replaying: bool, continuing_text: bool) -> bool {
        !replaying && !continuing_text
    }

    /// `show`: mark new content for a live event when not already unseen and away from the bottom.
    pub fn mark_event(&mut self, event: &Value, replaying: bool) -> bool {
        let kind = event.get("type").and_then(Value::as_str).unwrap_or("");
        let has_content = event.get("delta").map(js_truthy).unwrap_or(false)
            || event.get("text").map(js_truthy).unwrap_or(false)
            || kind.starts_with("tool_");
        let listed = matches!(
            kind,
            "text" | "assistant" | "user" | "tool_start" | "tool_end" | "tool_output" | "reasoning"
        );
        if !replaying && !self.unseen_content && !self.stuck && has_content && listed {
            self.unseen_content = true;
            true
        } else {
            false
        }
    }

    /// Label for the "Back to latest" button while unseen content is queued.
    pub fn back_label(&self) -> &'static str {
        if self.unseen_content {
            "New content · Back to latest ↓"
        } else {
            "Back to latest ↓"
        }
    }
}

/// Geometry input for `app.js::settle`: the element's old/new top position after a fold/flush.
#[derive(Debug, Clone, PartialEq)]
pub struct SettleItem {
    pub is_turn: bool,
    pub is_final_say: bool,
    pub old_top: f64,
    pub new_top: f64,
    pub height: f64,
    pub viewport_bottom: f64,
}

#[derive(Debug, Clone, PartialEq)]
pub enum SettleAnimation {
    Fade,
    Translate(f64),
}

/// Direct changes skip animation while replaying, away from the bottom, hidden, or with reduced motion.
/// A freshly flushed final answer sliding down past the viewport is left alone to avoid scrollable
/// overflow; the turn line fades in place while surviving elements slide from old to new top.
pub fn settle_animation(
    item: &SettleItem,
    replaying: bool,
    near_bottom: bool,
    hidden: bool,
    calm: bool,
) -> Option<SettleAnimation> {
    if replaying || !near_bottom || hidden || calm {
        return None;
    }
    let dy = item.old_top - item.new_top;
    if dy.abs() < 1.0 {
        return None;
    }
    if dy > 0.0 && item.old_top + item.height > item.viewport_bottom && item.is_final_say {
        return None;
    }
    Some(if item.is_turn { SettleAnimation::Fade } else { SettleAnimation::Translate(dy) })
}

/// A batch of paced replies: `close` folds `catchUpReplies()` and then clears `pacedChanged`.
#[derive(Debug, Clone, Default)]
pub struct PacedReplies {
    pub blocks: Vec<PacedBlock>,
    pub paced_changed: bool,
}

impl PacedReplies {
    pub fn push(&mut self) -> usize {
        self.blocks.push(PacedBlock::default());
        self.blocks.len() - 1
    }

    /// `finishPaced`: drop the block and mark `pacedChanged` when a frame needs to redraw layout.
    pub fn finish(&mut self, index: usize) -> Option<bool> {
        if index >= self.blocks.len() {
            return None;
        }
        let needs_render = self.blocks.remove(index).finish();
        self.paced_changed = true;
        Some(needs_render)
    }

    /// `catchUpReplies`: finish closed blocks, jump open ones to the full text and clear their due slot.
    pub fn catch_up_replies(&mut self) -> Vec<bool> {
        let mut finished = Vec::new();
        let mut remaining = Vec::with_capacity(self.blocks.len());
        for mut block in std::mem::take(&mut self.blocks) {
            if block.closed {
                if let Some(needs_render) = block.catch_up() {
                    finished.push(needs_render);
                    self.paced_changed = true;
                }
            } else {
                block.catch_up();
                remaining.push(block);
            }
        }
        self.blocks = remaining;
        finished
    }

    /// `settle(close)` order: catch up closed replies first, then clear the pending paced-changed flag.
    pub fn close_and_settle(&mut self) -> Vec<bool> {
        let finished = self.catch_up_replies();
        self.paced_changed = false;
        finished
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn pacing_rates_backlog_and_immediate_feed() {
        let mut block = PacedBlock::new();
        block.feed("abcdef", false, false);
        assert_eq!(block.raw_len(), 6);
        assert_eq!(block.shown(), 0);
        let step = block.frame(100.0, 1000.0 / 60.0, false);
        // 45 chars/s at 16.67ms = 0.75 -> floor 0, still pending.
        assert_eq!(block.shown(), 0);
        assert!(step.more && !step.drawn && !step.finished);
        let step = block.frame(116.0, 100.0, false);
        assert_eq!(block.received(), 6);
        // The first frame's 0.75 budget carries in; incoming 6 over 100ms gives stream rate 50,
        // so budget 0.75 + 5.0 = 5.75 -> 5 chars this frame.
        assert_eq!(block.shown(), 5);
        assert!(step.drawn && step.more);
        assert_eq!(block.drawn_text(), "abcde");
        let _ = block.frame(216.0, 100.0, false);
        assert_eq!(block.shown(), 6);
        assert_eq!(block.drawn_text(), "abcdef");

        let mut buffered = PacedBlock::new();
        buffered.feed("hello", true, false);
        assert_eq!(buffered.shown(), 5);
        assert_eq!(buffered.raw_len(), 5);
        let mut calm = PacedBlock::new();
        calm.feed("hi", false, true);
        assert_eq!(calm.shown(), 2);
    }

    #[test]
    fn stream_rate_catches_up_and_close_finishes_on_frame() {
        let mut block = PacedBlock::new();
        block.feed("abcd", false, false);
        // Seed a positive rate with a first paced frame (dt 10ms):
        // incoming 4, stream rate min(4*1000/10=400, behind/0.12=33.3) = 33.3;
        // rate = max(0, 45, 4/1.5=2.67, 33.3) = 45; budget 0.45, no char yet.
        block.frame(0.0, 10.0, false);
        assert_eq!(block.rate(), 45.0);
        assert_eq!(block.shown(), 0);
        // 1000 more chars arrive off-frame; next frame sees 1000 incoming over 10ms while
        // behind is 1004: streamRate = min(100000, 1004/0.12) = 8366.67, so rate becomes that.
        block.feed(&"x".repeat(1000), false, false);
        block.frame(10.0, 10.0, false);
        assert!((block.rate() - 1004.0 / PACE_STREAM).abs() < 1e-6);
        assert!(block.shown() > 0);
        assert!(block.shown() < block.raw_len());

        let mut closing = PacedBlock::new();
        closing.feed("abcdef", false, false);
        closing.frame(0.0, 1000.0, false);
        assert_eq!(closing.shown(), 6);
        assert_eq!(closing.close(false), None);
        let step = closing.frame(10.0, 1.0, false);
        assert!(step.finished && !step.more);
        assert!(closing.is_finished());
        assert_eq!(closing.drawn(), 6);

        let mut immediate = PacedBlock::new();
        immediate.feed("abcdef", false, false);
        assert_eq!(immediate.close(true), Some(true));
        assert_eq!(immediate.drawn(), 6);
    }

    #[test]
    fn catch_up_finishes_closed_and_jumps_open_blocks() {
        let mut open = PacedBlock::new();
        open.feed("hello world", false, false);
        assert_eq!(open.catch_up(), None);
        assert_eq!(open.shown(), 11);
        assert_eq!(open.due(), 0.0);
        let step = open.frame(1.0, 16.0, false);
        assert!(step.drawn && !step.finished);
        assert_eq!(open.drawn_text(), "hello world");

        let mut closed = PacedBlock::new();
        closed.feed("abc", false, false);
        closed.close(false);
        assert_eq!(closed.catch_up(), Some(true));
        assert_eq!(closed.drawn(), 3);

        // Unicode stays whole even when budget/step would slice a code point in UTF-16.
        let mut unicode = PacedBlock::new();
        unicode.feed("a😀b", false, false);
        unicode.frame(0.0, 1000.0 / 60.0, false);
        assert_eq!(unicode.shown(), 0);
        let _ = unicode.frame(16.7, 1000.0, false);
        assert_eq!(unicode.drawn_text(), "a😀b");
        assert_eq!(unicode.drawn(), 3);
    }

    #[test]
    fn follow_scroll_and_unseen_content() {
        let mut scroll = ScrollFollow::default();
        assert!(scroll.near_bottom());
        scroll.follow_scroll(10.0, 20.0, None);
        assert!(scroll.stuck);
        scroll.follow_scroll(-10.0, 20.0, Some((3, 8)));
        assert!(!scroll.stuck);
        assert!(scroll.unseen_content);
        assert_eq!(scroll.back_label(), "New content · Back to latest ↓");
        // Staying unseen while another event arrives does not report a fresh update.
        assert!(!scroll.mark_event(&json!({"type": "text", "delta": "x"}), false));
        scroll.follow_scroll(0.0, 20.0, None);
        assert!(scroll.unseen_content);
        scroll.follow_scroll(5.0, 1.0, None);
        assert!(scroll.stuck && !scroll.unseen_content);
        assert_eq!(scroll.back_label(), "Back to latest ↓");

        scroll.follow_scroll(-1.0, 10.0, Some((5, 5)));
        assert!(!scroll.stuck && !scroll.unseen_content);
        assert!(!scroll.mark_event(&json!({"type": "text", "delta": "x"}), true));
        assert!(!scroll.mark_event(&json!({"type": "text"}), false));
        assert!(scroll.mark_event(&json!({"type": "text", "delta": "x"}), false));
        assert!(scroll.unseen_content);

        let mut fresh = ScrollFollow::default();
        fresh.stuck = false;
        assert!(fresh.mark_event(&json!({"type": "tool_output", "delta": "o"}), false));
        let mut fresh = ScrollFollow::default();
        fresh.stuck = false;
        assert!(fresh.mark_event(&json!({"type": "tool_start"}), false));
        let mut other = ScrollFollow::default();
        other.stuck = false;
        assert!(!other.mark_event(&json!({"type": "title"}), false));
        assert!(ScrollFollow::should_follow_scroll(false, false));
        assert!(!ScrollFollow::should_follow_scroll(false, true));
        assert!(!ScrollFollow::should_follow_scroll(true, false));
    }

    #[test]
    fn settle_animation_and_close_settle_order() {
        let item = SettleItem {
            is_turn: false,
            is_final_say: true,
            old_top: 200.0,
            new_top: 150.0,
            height: 80.0,
            viewport_bottom: 300.0,
        };
        assert_eq!(settle_animation(&item, false, true, false, false), Some(SettleAnimation::Translate(50.0)));
        // A newly flushed final answer sliding down past the viewport is not animated.
        let flush = SettleItem { old_top: 260.0, new_top: 230.0, ..item.clone() };
        assert_eq!(settle_animation(&flush, false, true, false, false), None);
        assert_eq!(settle_animation(&item, true, true, false, false), None);
        assert_eq!(settle_animation(&item, false, false, false, false), None);
        assert_eq!(settle_animation(&item, false, true, true, false), None);
        assert_eq!(settle_animation(&item, false, true, false, true), None);
        let turn = SettleItem { is_turn: true, ..item.clone() };
        assert_eq!(settle_animation(&turn, false, true, false, false), Some(SettleAnimation::Fade));
        let still = SettleItem { new_top: 199.5, ..item };
        assert_eq!(settle_animation(&still, false, true, false, false), None);

        let mut replies = PacedReplies::default();
        let closed = replies.push();
        replies.blocks[closed].feed("abcdef", false, false);
        replies.blocks[closed].close(false);
        let open = replies.push();
        replies.blocks[open].feed("hello", false, false);
        replies.paced_changed = true;
        let finished = replies.close_and_settle();
        assert_eq!(finished, vec![true]);
        assert!(replies.blocks.len() == 1);
        assert_eq!(replies.blocks[0].shown(), 5);
        assert_eq!(replies.blocks[0].due(), 0.0);
        assert!(!replies.paced_changed);
        assert_eq!(replies.finish(0), Some(true));
        assert!(replies.blocks.is_empty() && replies.paced_changed);
    }
}
