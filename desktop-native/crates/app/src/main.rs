use freehand_logic::api::Service;
use freehand_logic::model::{Overview, SessionRow, event_kind, event_text};
use freehand_logic::state::AppState;
use gpui::{
    App, Bounds, Context, FontWeight, KeyBinding, Menu, MenuItem, QuitMode, ScrollHandle, Task,
    Window, WindowBounds, WindowOptions, div, prelude::*, px, rgb, size,
};
use std::time::{SystemTime, UNIX_EPOCH};

gpui::actions!(freehand, [Quit]);

const ACCENT: u32 = 0xff8549;
const MUTED: u32 = 0xaaaab3;
const PANEL: u32 = 0x19191e;
const LINE: u32 = 0x303036;

#[derive(Default)]
struct Browser {
    service: Option<Service>,
    state: AppState,
    selected: Option<usize>,
    scroll: ScrollHandle,
    error: Option<String>,
    // Dropping the previous GPUI task prevents a late response from replacing a newer selection.
    pending: Option<Task<()>>,
}

impl Browser {
    fn sessions(&self) -> Vec<SessionRow> {
        self.state
            .overview
            .as_ref()
            .map(Overview::all_sessions)
            .unwrap_or_default()
    }

    fn refresh(&mut self, cx: &mut Context<Self>) {
        if self.pending.is_some() && self.service.is_none() {
            return;
        }
        let sessions = self.sessions();
        let previous = self.selected.and_then(|i| sessions.get(i)).map(|s| s.id.clone());
        self.service = None;
        self.error = None;
        let request = cx.background_spawn(async {
            let service = Service::connect().map_err(|error| error.to_string())?;
            let mut state = AppState::new();
            state
                .refresh_overview(&service)
                .map_err(|error| error.to_string())?;
            Ok((service, state))
        });
        self.pending = Some(cx.spawn(async move |this, cx| {
            let result = request.await;
            this.update(cx, |view, cx| {
                view.pending = None;
                match result {
                    Ok((service, state)) => {
                        view.service = Some(service);
                        view.selected = None;
                        view.state = state;
                        let sessions = view.sessions();
                        if !sessions.is_empty() {
                            let i = sessions
                                .iter()
                                .position(|s| Some(&s.id) == previous.as_ref())
                                .unwrap_or(0);
                            view.select(i, cx);
                        }
                    }
                    Err(message) => view.error = Some(message),
                }
                cx.notify();
            })
            .ok();
        }));
        cx.notify();
    }

    fn select(&mut self, i: usize, cx: &mut Context<Self>) {
        let Some(service) = self.service.clone() else {
            return;
        };
        let sessions = self.sessions();
        let Some(row) = sessions.get(i) else {
            return;
        };
        let id = row.id.clone();
        self.selected = Some(i);
        self.error = None;
        let mut next = AppState::new();
        next.overview = self.state.overview.clone();
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|duration| duration.as_secs())
            .unwrap_or(0);
        let request = cx.background_spawn(async move {
            let result = next.open_session(&service, &id, now);
            (next, result.map_err(|error| error.to_string()))
        });
        self.pending = Some(cx.spawn(async move |this, cx| {
            let (state, result) = request.await;
            this.update(cx, |view, cx| {
                view.pending = None;
                view.state = state;
                match result {
                    Ok(()) => view.scroll.scroll_to_bottom(),
                    Err(message) => view.error = Some(message),
                }
                cx.notify();
            })
            .ok();
        }));
        cx.notify();
    }

    fn sidebar(&self, cx: &mut Context<Self>) -> impl IntoElement {
        let mut list = div()
            .id("sessions")
            .flex_1()
            .min_h_0()
            .overflow_y_scroll()
            .p_2();
        for (i, session) in self.sessions().iter().enumerate() {
            let active = Some(i) == self.selected;
            let state = if session.busy { "  ·  Running" } else { "" };
            list = list.child(
                div()
                    .id(("session", i))
                    .cursor_pointer()
                    .px_3()
                    .py_2()
                    .mb_1()
                    .rounded_lg()
                    .when(active, |row| row.bg(rgb(0x37302e)))
                    .when(!active, |row| row.hover(|s| s.bg(rgb(0x26262b))))
                    .child(
                        div()
                            .truncate()
                            .text_xs()
                            .text_color(rgb(if active { ACCENT } else { MUTED }))
                            .child(format!("{}{state}", session.project)),
                    )
                    .child(div().mt_1().truncate().child(title(session)))
                    .on_click(cx.listener(move |view, _, _, cx| view.select(i, cx))),
            );
        }
        div()
            .flex()
            .flex_col()
            .w(px(270.))
            .flex_shrink_0()
            .bg(rgb(PANEL))
            .border_r_1()
            .border_color(rgb(LINE))
            .child(
                div()
                    .px_5()
                    .py_5()
                    .text_lg()
                    .font_weight(FontWeight::BOLD)
                    .child("Freehand")
                    .child(
                        div()
                            .text_xs()
                            .text_color(rgb(ACCENT))
                            .child("NATIVE  /  SESSION READER"),
                    ),
            )
            .child(list)
            .child(
                div()
                    .id("refresh")
                    .m_3()
                    .p_2()
                    .rounded_md()
                    .bg(rgb(LINE))
                    .text_center()
                    .cursor_pointer()
                    .hover(|s| s.bg(rgb(0x414148)))
                    .child("Refresh")
                    .on_click(cx.listener(|view, _, _, cx| view.refresh(cx))),
            )
    }

    fn conversation(&self) -> impl IntoElement {
        let mut body = div()
            .id("history")
            .track_scroll(&self.scroll)
            .flex_1()
            .min_h_0()
            .overflow_y_scroll()
            .p_6();
        if let Some(message) = &self.error {
            return body.text_color(rgb(ACCENT)).child(message.clone());
        }
        if self.pending.is_some() {
            return body.text_color(rgb(MUTED)).child("Loading…");
        }
        if self.state.selected.is_none() {
            return body
                .text_color(rgb(MUTED))
                .child("No conversations yet. Start one in Freehand CLI or Web.");
        }
        if self.state.history.before.is_some() {
            body = body.child(
                div()
                    .mb_6()
                    .text_xs()
                    .text_color(rgb(MUTED))
                    .child("Showing recent messages only"),
            );
        }
        let mut empty = true;
        for line in visible_messages(&self.state) {
            empty = false;
            body = body.child(
                div()
                    .mb_6()
                    .child(
                        div()
                            .text_color(rgb(line.color))
                            .font_weight(FontWeight::SEMIBOLD)
                            .mb_2()
                            .child(line.who),
                    )
                    .child(div().line_height(px(23.)).child(line.text)),
            );
        }
        body.when(empty, |d| {
            d.text_color(rgb(MUTED))
                .child("No chat messages on this page.")
        })
    }
}

struct MessageLine {
    who: &'static str,
    color: u32,
    text: String,
}

fn visible_messages(state: &AppState) -> Vec<MessageLine> {
    state
        .history
        .events
        .iter()
        .filter_map(|event| match event_kind(event) {
            "user" => Some(MessageLine {
                who: "You",
                color: ACCENT,
                text: event_text(event).to_string(),
            }),
            "assistant" => Some(MessageLine {
                who: "Freehand",
                color: 0x83d8c0,
                text: event_text(event).to_string(),
            }),
            _ => None,
        })
        .collect()
}

fn title(session: &SessionRow) -> String {
    if session.title.is_empty() {
        "Untitled session".into()
    } else {
        session.title.clone()
    }
}

impl Render for Browser {
    fn render(&mut self, _: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        let sessions = self.sessions();
        let heading = self
            .selected
            .and_then(|i| sessions.get(i))
            .map(title)
            .unwrap_or_else(|| "Sessions".into());
        div()
            .flex()
            .size_full()
            .bg(rgb(0x121215))
            .text_color(rgb(0xededf0))
            .text_sm()
            .child(self.sidebar(cx))
            .child(
                div()
                    .flex()
                    .flex_col()
                    .flex_1()
                    .min_w_0()
                    .child(
                        div()
                            .p_5()
                            .truncate()
                            .flex_shrink_0()
                            .border_b_1()
                            .border_color(rgb(LINE))
                            .font_weight(FontWeight::SEMIBOLD)
                            .child(heading),
                    )
                    .child(self.conversation()),
            )
    }
}

fn main() {
    gpui_platform::application()
        .with_quit_mode(QuitMode::LastWindowClosed)
        .run(|cx: &mut App| {
            cx.on_action(|_: &Quit, cx| cx.quit());
            let shortcut = if cfg!(target_os = "macos") {
                "cmd-q"
            } else {
                "ctrl-q"
            };
            cx.bind_keys([KeyBinding::new(shortcut, Quit, None)]);
            cx.set_menus([Menu::new("Freehand").items([MenuItem::action("Quit Freehand", Quit)])]);
            let bounds = Bounds::centered(None, size(px(1060.), px(720.)), cx);
            let opening = cx.open_window(
                WindowOptions {
                    window_bounds: Some(WindowBounds::Windowed(bounds)),
                    window_min_size: Some(size(px(620.), px(380.))),
                    ..Default::default()
                },
                |window, cx| {
                    window.set_window_title("Freehand Native");
                    cx.new(|cx| {
                        let mut view = Browser::default();
                        view.refresh(cx);
                        view
                    })
                },
            );
            cx.spawn(async move |cx| match opening.await {
                Ok(_) => cx.update(|cx| cx.activate(true)),
                Err(error) => {
                    eprintln!("Cannot open the Freehand window: {error:#}");
                    cx.update(|cx| cx.quit());
                }
            })
            .detach();
        });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sessions_projection_lists_project_and_loose_sessions() {
        let data = r#"{
            "projects":[{"sessions":[{"id":"one","project":"demo","title":"One","busy":false}]}],
            "no_project":{"sessions":[{"id":"two","project":"No project","title":"Two","busy":true}]},
            "sessions":[{"id":"two"}], "pinned":[{"id":"one"}]
        }"#;
        let browser = Browser {
            state: AppState {
                overview: Some(serde_json::from_str::<Overview>(data).unwrap()),
                ..AppState::new()
            },
            ..Browser::default()
        };
        let rows = browser.sessions();
        assert_eq!(rows.len(), 2);
        assert_eq!(rows[0].id, "one");
        assert!(rows[1].busy);
    }

    #[test]
    fn message_projection_skips_internal_events_and_reads_logic_history() {
        let events: Vec<serde_json::Value> = serde_json::from_str(
            r#"[{"type":"user","text":"你好"}, {"type":"tool"}, {"type":"assistant","text":"Hi"}]"#,
        )
        .unwrap();
        let mut state = AppState::new();
        state.history.events = events;
        let lines = visible_messages(&state);
        assert_eq!(lines.len(), 2);
        assert_eq!((lines[0].who, lines[0].text.as_str()), ("You", "你好"));
        assert_eq!((lines[1].who, lines[1].text.as_str()), ("Freehand", "Hi"));
    }
}
