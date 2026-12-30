mod service;

use gpui::{
    App, Bounds, Context, FontWeight, KeyBinding, Menu, MenuItem, QuitMode, ScrollHandle, Task,
    Window, WindowBounds, WindowOptions, div, prelude::*, px, rgb, size,
};
use service::{Entry, Page, Service, Session};

gpui::actions!(freehand, [Quit]);

const ACCENT: u32 = 0xff8549;
const MUTED: u32 = 0xaaaab3;
const PANEL: u32 = 0x19191e;
const LINE: u32 = 0x303036;

#[derive(Default)]
struct Browser {
    service: Option<Service>,
    sessions: Vec<Session>,
    selected: Option<usize>,
    page: Option<Page>,
    scroll: ScrollHandle,
    error: Option<&'static str>,
    // Dropping the previous GPUI task prevents a late response from replacing a newer selection.
    pending: Option<Task<()>>,
}

impl Browser {
    fn refresh(&mut self, cx: &mut Context<Self>) {
        if self.pending.is_some() && self.service.is_none() {
            return;
        }
        let previous = self.selected.map(|i| self.sessions[i].id.clone());
        self.service = None;
        self.error = None;
        let request = cx.background_spawn(async {
            let service = Service::connect()?;
            let sessions = service.sessions()?;
            Ok((service, sessions))
        });
        self.pending = Some(cx.spawn(async move |this, cx| {
            let result = request.await;
            this.update(cx, |view, cx| {
                view.pending = None;
                match result {
                    Ok((service, sessions)) => {
                        view.service = Some(service);
                        view.selected = None;
                        view.page = None;
                        view.sessions = sessions;
                        if !view.sessions.is_empty() {
                            let i = view
                                .sessions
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
        self.selected = Some(i);
        self.error = None;
        self.page = None;
        let id = self.sessions[i].id.clone();
        let request = cx.background_spawn(async move { service.recent(&id) });
        self.pending = Some(cx.spawn(async move |this, cx| {
            let result = request.await;
            this.update(cx, |view, cx| {
                view.pending = None;
                match result {
                    Ok(page) => {
                        view.page = Some(page);
                        view.scroll.scroll_to_bottom();
                    }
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
        for (i, session) in self.sessions.iter().enumerate() {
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
        if let Some(message) = self.error {
            return body.text_color(rgb(ACCENT)).child(message);
        }
        if self.pending.is_some() {
            return body.text_color(rgb(MUTED)).child("Loading…");
        }
        let Some(page) = &self.page else {
            return body
                .text_color(rgb(MUTED))
                .child("No conversations yet. Start one in Freehand CLI or Web.");
        };
        if page.before.is_some() {
            body = body.child(
                div()
                    .mb_6()
                    .text_xs()
                    .text_color(rgb(MUTED))
                    .child("Showing recent messages only"),
            );
        }
        let mut empty = true;
        for event in &page.history {
            let (who, color, text) = match event {
                Entry::User { text } => ("You", ACCENT, text),
                Entry::Assistant { text } => ("Freehand", 0x83d8c0, text),
                Entry::Other => continue,
            };
            empty = false;
            body = body.child(
                div()
                    .mb_6()
                    .child(
                        div()
                            .text_color(rgb(color))
                            .font_weight(FontWeight::SEMIBOLD)
                            .mb_2()
                            .child(who),
                    )
                    .child(div().line_height(px(23.)).child(text.clone())),
            );
        }
        body.when(empty, |d| {
            d.text_color(rgb(MUTED))
                .child("No chat messages on this page.")
        })
    }
}

fn title(session: &Session) -> String {
    if session.title.is_empty() {
        "Untitled session".into()
    } else {
        session.title.clone()
    }
}

impl Render for Browser {
    fn render(&mut self, _: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        let heading = self
            .selected
            .map(|i| title(&self.sessions[i]))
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
