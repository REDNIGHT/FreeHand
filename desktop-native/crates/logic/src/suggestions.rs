//! Next-question suggestion state machine from `web/suggestions.js` (no DOM).
//! Suggestions are not drafts: only `accept` hands text back to the composer; nothing sends a message.

use serde::Serialize;

#[derive(Debug, Clone, PartialEq)]
pub struct SuggestionJob {
    pub session: String,
    pub turn: u64,
    pub text: String,
    pub dismissed: bool,
    pub requested: bool,
}

/// External composer/view conditions that decide whether a suggestion may be shown or requested.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct SuggestContext {
    pub session: Option<String>,
    pub suggestion_turn: Option<u64>,
    pub next_question: bool,
    pub input_locked: bool,
    pub at_work: bool,
    pub popup_open: bool,
    pub file_suggest_pending: bool,
    pub input_empty: bool,
    pub has_attachments: bool,
    pub composing: bool,
}

impl SuggestContext {
    fn empty(&self) -> bool {
        self.input_empty && !self.has_attachments
    }
}

/// Side effects the display layer must perform; the state machine itself never calls the API.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(tag = "effect", rename_all = "kebab-case")]
pub enum SuggestionEffect {
    Show { text: String },
    Hide,
    CancelRequest { session: String, turn: u64 },
    Schedule { session: String, turn: u64, delay_ms: u64 },
}

pub const SUGGESTION_DELAY_MS: u64 = 250;

#[derive(Debug, Default)]
pub struct SuggestionState {
    job: Option<SuggestionJob>,
    navigating: bool,
    pub visible: bool,
}

impl SuggestionState {
    fn current(&self, ctx: &SuggestContext, item: &SuggestionJob) -> bool {
        ctx.session.as_deref() == Some(item.session.as_str())
            && ctx.suggestion_turn == Some(item.turn)
            && ctx.next_question
            && !ctx.at_work
    }

    fn matches(&self, ctx: &SuggestContext, item: &SuggestionJob) -> bool {
        self.current(ctx, item) && self.eligible(ctx)
    }

    fn restorable(&self, ctx: &SuggestContext) -> bool {
        self.job
            .as_ref()
            .map(|job| !job.text.is_empty() && !job.dismissed && self.current(ctx, job) && !ctx.has_attachments)
            .unwrap_or(false)
    }

    /// `eligible`: when a brand new suggestion request is allowed.
    pub fn eligible(&self, ctx: &SuggestContext) -> bool {
        ctx.session.is_some()
            && !ctx.input_locked
            && ctx.next_question
            && ctx.suggestion_turn.is_some()
            && !ctx.at_work
            && !ctx.composing
            && !ctx.popup_open
            && !ctx.file_suggest_pending
            && ctx.empty()
    }

    fn hide(&mut self) {
        self.visible = false;
    }

    fn show(&mut self, ctx: &SuggestContext, text: &str) -> Vec<SuggestionEffect> {
        let Some(copy) = self.job.clone() else { return Vec::new() };
        if !self.matches(ctx, &copy) || copy.dismissed || text.is_empty() {
            return Vec::new();
        }
        if let Some(job) = self.job.as_mut() {
            job.text = text.to_string();
        }
        self.visible = true;
        vec![SuggestionEffect::Show { text: text.to_string() }]
    }

    /// Hide and return a cancel request when the job was already requested.
    fn cancel(&mut self) -> Vec<SuggestionEffect> {
        self.hide();
        let Some(job) = self.job.as_mut() else { return vec![SuggestionEffect::Hide] };
        if job.dismissed {
            return vec![SuggestionEffect::Hide];
        }
        job.dismissed = true;
        if job.requested {
            vec![SuggestionEffect::CancelRequest { session: job.session.clone(), turn: job.turn }]
        } else {
            vec![SuggestionEffect::Hide]
        }
    }

    fn display_visible(&mut self, ctx: &SuggestContext, text: &str) -> Vec<SuggestionEffect> {
        if self.restorable(ctx) {
            let turn = self.job.as_ref().map(|j| j.turn).unwrap_or(0);
            self.display(ctx, turn, "ready", text)
        } else {
            self.hide();
            Vec::new()
        }
    }

    /// `sync`: react to a state/input change.
    pub fn sync(&mut self, ctx: &SuggestContext) -> Vec<SuggestionEffect> {
        if self.navigating {
            return Vec::new();
        }
        if !self.eligible(ctx) {
            return if self.restorable(ctx) {
                self.hide();
                vec![SuggestionEffect::Hide]
            } else {
                self.cancel()
            };
        }
        if let Some(job) = self.job.clone() {
            if ctx.session.as_deref() == Some(job.session.as_str())
                && ctx.suggestion_turn == Some(job.turn)
            {
                if self.restorable(ctx) {
                    return self.display(ctx, job.turn, "ready", &job.text);
                }
                return Vec::new();
            }
        }
        let mut effects = self.cancel();
        let (Some(session), Some(turn)) = (ctx.session.clone(), ctx.suggestion_turn) else {
            return effects;
        };
        self.job = Some(SuggestionJob {
            session: session.clone(),
            turn,
            text: String::new(),
            dismissed: false,
            requested: false,
        });
        effects.push(SuggestionEffect::Schedule {
            session,
            turn,
            delay_ms: SUGGESTION_DELAY_MS,
        });
        effects
    }

    /// Timer fired: proceed with the optional request unless conditions changed or it was dismissed.
    pub fn timer_fire(&mut self, ctx: &SuggestContext) -> Option<(String, u64)> {
        let copy = self.job.clone()?;
        if !self.matches(ctx, &copy) || copy.dismissed {
            return None;
        }
        if let Some(job) = self.job.as_mut() {
            job.requested = true;
        }
        Some((copy.session, copy.turn))
    }

    /// Response arrived: only ready responses with text for the current turn are shown.
    pub fn display(
        &mut self,
        ctx: &SuggestContext,
        turn: u64,
        status: &str,
        text: &str,
    ) -> Vec<SuggestionEffect> {
        let Some(job) = self.job.as_ref() else { return Vec::new() };
        if !self.matches(ctx, job) || job.dismissed || job.turn != turn {
            return Vec::new();
        }
        if status != "ready" || text.is_empty() {
            return Vec::new();
        }
        self.show(ctx, text)
    }

    /// `accept`: hand the suggestion text to the composer. `None` when nothing is currently offered.
    pub fn accept(&self, ctx: &SuggestContext) -> Option<String> {
        if !self.visible {
            return None;
        }
        let job = self.job.as_ref()?;
        if job.text.is_empty() || !self.matches(ctx, job) || job.dismissed {
            return None;
        }
        Some(job.text.clone())
    }

    pub fn editing(&mut self, ctx: &SuggestContext) -> Vec<SuggestionEffect> {
        if self.restorable(ctx) {
            self.hide();
            vec![SuggestionEffect::Hide]
        } else {
            self.cancel()
        }
    }

    pub fn draft_changed(&mut self, ctx: &SuggestContext) -> Vec<SuggestionEffect> {
        if self.restorable(ctx) {
            if self.eligible(ctx) {
                let job = self.job.as_ref().unwrap().clone();
                self.display_visible(ctx, &job.text)
            } else {
                self.hide();
                vec![SuggestionEffect::Hide]
            }
        } else if !ctx.empty() {
            self.cancel()
        } else {
            Vec::new()
        }
    }

    /// Navigation is not dismissal: finished results stay on the server; only an unanswered request is cancelled.
    pub fn leave(&mut self) -> Vec<SuggestionEffect> {
        self.navigating = true;
        self.hide();
        let has_text = self.job.as_ref().map(|j| !j.text.is_empty()).unwrap_or(false);
        let mut effects = if has_text { vec![SuggestionEffect::Hide] } else { self.cancel() };
        self.job = None;
        if !effects.contains(&SuggestionEffect::Hide) {
            effects.insert(0, SuggestionEffect::Hide);
        }
        effects
    }

    pub fn resume(&mut self, ctx: &SuggestContext) -> Vec<SuggestionEffect> {
        self.navigating = false;
        self.sync(ctx)
    }

    pub fn job(&self) -> Option<&SuggestionJob> {
        self.job.as_ref()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ctx() -> SuggestContext {
        SuggestContext {
            session: Some("s1".into()),
            suggestion_turn: Some(4),
            next_question: true,
            input_empty: true,
            ..Default::default()
        }
    }

    #[test]
    fn schedules_displays_and_accepts() {
        let mut state = SuggestionState::default();
        let c = ctx();
        let effects = state.sync(&c);
        assert_eq!(
            effects,
            vec![
                SuggestionEffect::Hide,
                SuggestionEffect::Schedule { session: "s1".into(), turn: 4, delay_ms: 250 }
            ]
        );
        assert_eq!(state.timer_fire(&c), Some(("s1".into(), 4)));
        assert!(state.job().unwrap().requested);
        let effects = state.display(&c, 4, "ready", "Try this");
        assert_eq!(effects, vec![SuggestionEffect::Show { text: "Try this".into() }]);
        assert!(state.visible);
        assert_eq!(state.accept(&c).as_deref(), Some("Try this"));
        // A stale turn response is ignored.
        assert!(state.display(&c, 3, "ready", "Old").is_empty());
        // Editing hides a paid suggestion without cancelling it on the server.
        let mut edited = c.clone();
        edited.input_empty = false;
        assert_eq!(state.editing(&edited), vec![SuggestionEffect::Hide]);
        assert!(!state.visible);
        // Restored when the draft becomes empty again.
        let effects = state.draft_changed(&c);
        assert_eq!(effects, vec![SuggestionEffect::Show { text: "Try this".into() }]);
    }

    #[test]
    fn cancels_only_requested_jobs_and_navigation_keeps_results() {
        let mut state = SuggestionState::default();
        let c = ctx();
        state.sync(&c);
        // Cancelled before the timer fires: no API cancellation needed.
        assert_eq!(state.cancel(), vec![SuggestionEffect::Hide]);
        assert_eq!(state.timer_fire(&c), None);
        // Next turn creates a fresh job, requested, then input gains attachments -> cancel request.
        let mut next_turn = c.clone();
        next_turn.suggestion_turn = Some(5);
        assert_eq!(
            state.sync(&next_turn),
            vec![
                SuggestionEffect::Hide,
                SuggestionEffect::Schedule { session: "s1".into(), turn: 5, delay_ms: 250 }
            ]
        );
        assert_eq!(state.timer_fire(&next_turn), Some(("s1".into(), 5)));
        let mut attached = c.clone();
        attached.has_attachments = true;
        let effects = state.draft_changed(&attached);
        assert_eq!(
            effects,
            vec![SuggestionEffect::CancelRequest { session: "s1".into(), turn: 5 }]
        );
        // Leave clears the job without cancelling a finished result; resume schedules a fresh fetch
        // (the server keeps the per-session result cache).
        state.sync(&next_turn);
        state.timer_fire(&next_turn);
        state.display(&next_turn, 5, "ready", "Keep me");
        assert_eq!(state.leave(), vec![SuggestionEffect::Hide]);
        assert!(!state.visible);
        let effects = state.resume(&next_turn);
        assert_eq!(
            effects,
            vec![
                SuggestionEffect::Hide,
                SuggestionEffect::Schedule { session: "s1".into(), turn: 5, delay_ms: 250 }
            ]
        );
        // Composing or popups block eligibility and hide a restorable hint.
        let mut blocked = c.clone();
        blocked.composing = true;
        assert!(!state.eligible(&blocked));
        assert_eq!(state.sync(&blocked), vec![SuggestionEffect::Hide]);
        assert!(state.accept(&next_turn).is_none());
        assert!(state.sync(&next_turn).is_empty());
        assert_eq!(state.timer_fire(&next_turn), None);
    }
}
