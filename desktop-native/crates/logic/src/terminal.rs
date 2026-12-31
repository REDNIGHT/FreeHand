//! Integrated terminal screen model ported from `web/terminal.js`: colours, cursor movement,
//! scroll regions, alternate screen, wide characters and key encoding. No DOM.

use serde_json::{Value, json};

const BASE16: [&str; 16] = [
    "#1e1e1e", "#cd3131", "#0dbc79", "#e5e510", "#2472c8", "#bc3fbc", "#11a8cd", "#e5e5e5", "#666666", "#f14c4c",
    "#23d18b", "#f5f543", "#3b8eea", "#d670d6", "#29b8db", "#ffffff",
];

pub fn palette(n: u32) -> String {
    if (n as usize) < 16 {
        return BASE16[n as usize].to_string();
    }
    if n < 232 {
        let v = [0, 95, 135, 175, 215, 255];
        let i = n - 16;
        return format!("rgb({},{},{})", v[(i / 36) as usize], v[((i / 6) % 6) as usize], v[(i % 6) as usize]);
    }
    let g = 8 + (n - 232) * 10;
    format!("rgb({g},{g},{g})")
}

pub fn wide(code: u32) -> bool {
    code >= 0x1100
        && (code <= 0x115f
            || code == 0x2329
            || code == 0x232a
            || (0x2e80..=0xa4cf).contains(&code) && code != 0x303f
            || (0xac00..=0xd7a3).contains(&code)
            || (0xf900..=0xfaff).contains(&code)
            || (0xfe30..=0xfe4f).contains(&code)
            || (0xff00..=0xff60).contains(&code)
            || (0xffe0..=0xffe6).contains(&code)
            || (0x1f300..=0x1f64f).contains(&code)
            || (0x1f900..=0x1f9ff).contains(&code)
            || (0x20000..=0x3fffd).contains(&code))
}

fn is_combining(ch: char) -> bool {
    let c = ch as u32;
    matches!(c, 0x0300..=0x036f | 0x1ab0..=0x1aff | 0x1dc0..=0x1dff | 0x20d0..=0x20ff | 0xfe20..=0xfe2f)
}

const MAX_CELL_UNITS: usize = 64;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Attr {
    pub fg: Option<String>,
    pub bg: Option<String>,
    pub bold: bool,
    pub dim: bool,
    pub italic: bool,
    pub underline: bool,
    pub inverse: bool,
}

impl Default for Attr {
    fn default() -> Self {
        Self {
            fg: None,
            bg: None,
            bold: false,
            dim: false,
            italic: false,
            underline: false,
            inverse: false,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Cell {
    pub ch: String,
    pub attr: Attr,
}

type Grid = Vec<Vec<Cell>>;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum State {
    Text,
    Esc,
    Csi,
    Osc,
    OscEsc,
    Charset,
}

#[derive(Debug, Clone, Copy, Default)]
struct Saved {
    x: usize,
    y: usize,
    attr: Option<&'static Attr>,
}

#[derive(Debug, Clone)]
pub struct Screen {
    pub rows: usize,
    pub cols: usize,
    pub scrollback_max: usize,
    attr: Attr,
    main: Grid,
    alt: Option<Grid>,
    on_alt: bool,
    scrollback: Grid,
    x: usize,
    y: usize,
    pending_wrap: bool,
    top: usize,
    bottom: usize,
    saved_x: usize,
    saved_y: usize,
    saved_attr: Attr,
    pub cursor_visible: bool,
    pub app_cursor: bool,
    pub bracketed_paste: bool,
    state: State,
    params: String,
    osc: String,
    pub title: String,
    pub version: u64,
    responses: Vec<String>,
}

impl Screen {
    pub fn new(rows: usize, cols: usize) -> Self {
        let rows = rows.max(2);
        let cols = cols.max(10);
        let mut screen = Self {
            rows,
            cols,
            scrollback_max: 3000,
            attr: Attr::default(),
            main: Vec::new(),
            alt: None,
            on_alt: false,
            scrollback: Vec::new(),
            x: 0,
            y: 0,
            pending_wrap: false,
            top: 0,
            bottom: rows - 1,
            saved_x: 0,
            saved_y: 0,
            saved_attr: Attr::default(),
            cursor_visible: true,
            app_cursor: false,
            bracketed_paste: false,
            state: State::Text,
            params: String::new(),
            osc: String::new(),
            title: String::new(),
            version: 0,
            responses: Vec::new(),
        };
        screen.reset();
        screen
    }

    fn blank(&self) -> Cell {
        Cell {
            ch: " ".into(),
            attr: Attr::default(),
        }
    }

    fn bg_only(&self) -> Attr {
        Attr {
            bg: self.attr.bg.clone(),
            ..Attr::default()
        }
    }

    fn new_row(&self) -> Vec<Cell> {
        vec![self.blank(); self.cols]
    }

    fn new_grid(&self) -> Grid {
        (0..self.rows).map(|_| self.new_row()).collect()
    }

    pub fn reset(&mut self) {
        self.attr = Attr::default();
        self.main = self.new_grid();
        self.alt = None;
        self.on_alt = false;
        self.scrollback.clear();
        self.x = 0;
        self.y = 0;
        self.pending_wrap = false;
        self.top = 0;
        self.bottom = self.rows - 1;
        self.saved_x = 0;
        self.saved_y = 0;
        self.saved_attr = Attr::default();
        self.cursor_visible = true;
        self.app_cursor = false;
        self.bracketed_paste = false;
        self.state = State::Text;
        self.params.clear();
        self.osc.clear();
        self.title.clear();
        self.version += 1;
    }

    fn lines(&self) -> &Grid {
        if self.on_alt {
            self.alt.as_ref().unwrap()
        } else {
            &self.main
        }
    }

    fn lines_mut(&mut self) -> &mut Grid {
        if self.on_alt {
            self.alt.as_mut().unwrap()
        } else {
            &mut self.main
        }
    }

    pub fn take_responses(&mut self) -> Vec<String> {
        std::mem::take(&mut self.responses)
    }

    pub fn resize(&mut self, rows: usize, cols: usize) {
        let rows = rows.max(2);
        let cols = cols.max(10);
        if rows == self.rows && cols == self.cols {
            return;
        }
        let fit = |grid: &mut Grid, cols: usize, blank: &Cell| {
            for line in grid.iter_mut() {
                line.resize(cols, blank.clone());
            }
        };
        let blank = self.blank();
        self.cols = cols;
        fit(&mut self.main, cols, &blank);
        fit(&mut self.scrollback, cols, &blank);
        if let Some(alt) = self.alt.as_mut() {
            fit(alt, cols, &blank);
        }
        let on_alt = self.on_alt;
        // Main grid adjustment keeps the cursor line visible using scrollback.
        if !on_alt {
            while self.main.len() > rows {
                if self.y > 0 {
                    let gone = self.main.remove(0);
                    self.scrollback.push(gone);
                    self.y -= 1;
                } else {
                    self.main.pop();
                }
            }
            while self.main.len() < rows {
                if !self.scrollback.is_empty() {
                    let back = self.scrollback.pop().unwrap();
                    self.main.insert(0, back);
                    self.y += 1;
                } else {
                    self.main.push(self.new_row());
                }
            }
        } else {
            let blank = self.blank();
            self.main.resize_with(rows, || vec![blank.clone(); cols]);
            if let Some(alt) = self.alt.as_mut() {
                alt.resize_with(rows, || vec![blank.clone(); cols]);
            }
            if self.y >= rows {
                self.y = rows - 1;
            }
        }
        self.rows = rows;
        self.top = 0;
        self.bottom = rows - 1;
        self.x = self.x.min(cols - 1);
        self.y = self.y.min(rows - 1);
        self.pending_wrap = false;
        self.version += 1;
    }

    pub fn scroll_up(&mut self, n: usize, top: usize, bottom: usize) {
        for _ in 0..n {
            if top >= self.lines().len() || bottom >= self.lines().len() || top > bottom {
                break;
            }
            let gone = self.lines_mut().remove(top);
            let keep = !self.on_alt && top == 0;
            if keep {
                self.scrollback.push(gone);
                if self.scrollback.len() > self.scrollback_max {
                    self.scrollback.remove(0);
                }
            }
            let attr = self.bg_only();
            let row = vec![Cell { ch: " ".into(), attr }; self.cols];
            self.lines_mut().insert(bottom, row);
        }
    }

    pub fn scroll_down(&mut self, n: usize, top: usize, bottom: usize) {
        for _ in 0..n {
            if top >= self.lines().len() || bottom >= self.lines().len() || top > bottom {
                break;
            }
            self.lines_mut().remove(bottom);
            let attr = self.bg_only();
            let row = vec![Cell { ch: " ".into(), attr }; self.cols];
            self.lines_mut().insert(top, row);
        }
    }

    fn newline(&mut self) {
        if self.y == self.bottom {
            let (t, b) = (self.top, self.bottom);
            self.scroll_up(1, t, b);
        } else if self.y < self.rows - 1 {
            self.y += 1;
        }
    }

    fn put(&mut self, ch: char) {
        if is_combining(ch) {
            if !self.pending_wrap && self.x == 0 {
                return;
            }
            let mut at = if self.pending_wrap { self.x } else { self.x - 1 };
            let y = self.y;
            let line = &mut self.lines_mut()[y];
            if at < line.len() && line[at].ch.is_empty() && at > 0 {
                at -= 1;
            }
            if let Some(cell) = line.get_mut(at) {
                if cell.ch.len() + ch.len_utf8() <= MAX_CELL_UNITS {
                    cell.ch.push(ch);
                }
            }
            return;
        }
        let width = if wide(ch as u32) { 2 } else { 1 };
        if self.pending_wrap || self.x + width > self.cols {
            self.x = 0;
            self.newline();
            self.pending_wrap = false;
        }
        let attr = self.attr.clone();
        let cols = self.cols;
        let (x, y) = (self.x, self.y);
        {
            let line = &mut self.lines_mut()[y];
            line[x] = Cell { ch: ch.to_string(), attr: attr.clone() };
            if width == 2 && x + 1 < cols {
                line[x + 1] = Cell { ch: String::new(), attr };
            }
        }
        self.x += width;
        if self.x >= cols {
            self.x = cols - 1;
            self.pending_wrap = true;
        }
    }

    pub fn write(&mut self, data: &str) {
        for ch in data.chars() {
            self.step(ch);
        }
        self.version += 1;
    }

    fn step(&mut self, ch: char) {
        match self.state {
            State::Esc => return self.escape(ch),
            State::Csi => {
                if ch.is_ascii_digit() || ";?>=!:<".contains(ch) || (' '..='/').contains(&ch) {
                    self.params.push(ch);
                    return;
                }
                self.state = State::Text;
                let raw = std::mem::take(&mut self.params);
                return self.csi(ch, &raw);
            }
            State::Osc => {
                if ch == '\x07' {
                    return self.end_osc();
                }
                if ch == '\x1b' {
                    self.state = State::OscEsc;
                    return;
                }
                if self.osc.chars().count() < 4000 {
                    self.osc.push(ch);
                }
                return;
            }
            State::OscEsc => {
                self.end_osc();
                if ch != '\\' {
                    self.step(ch);
                }
                return;
            }
            State::Charset => {
                self.state = State::Text;
                return;
            }
            State::Text => {}
        }
        match ch {
            '\x1b' => self.state = State::Esc,
            '\r' => {
                self.x = 0;
                self.pending_wrap = false;
            }
            '\n' | '\x0b' | '\x0c' => {
                self.pending_wrap = false;
                self.newline();
            }
            '\x08' => {
                if self.x > 0 {
                    self.x -= 1;
                }
                self.pending_wrap = false;
            }
            '\t' => self.x = ((self.x / 8 + 1) * 8).min(self.cols - 1),
            '\x07' | '\x00' | '\x0e' | '\x0f' => {}
            c if c < ' ' || c == '\x7f' => {}
            c => self.put(c),
        }
    }

    fn end_osc(&mut self) {
        let mut parts = self.osc.splitn(2, ';');
        let code = parts.next().unwrap_or("");
        if code == "0" || code == "2" {
            self.title = parts.next().unwrap_or("").to_string();
        }
        self.osc.clear();
        self.state = State::Text;
    }

    fn escape(&mut self, ch: char) {
        self.state = State::Text;
        match ch {
            '[' => {
                self.state = State::Csi;
                self.params.clear();
            }
            ']' => {
                self.state = State::Osc;
                self.osc.clear();
            }
            '(' | ')' | '*' | '+' => self.state = State::Charset,
            '7' => {
                self.saved_x = self.x;
                self.saved_y = self.y;
                self.saved_attr = self.attr.clone();
            }
            '8' => {
                self.x = self.saved_x;
                self.y = self.saved_y;
                self.attr = self.saved_attr.clone();
                self.pending_wrap = false;
            }
            'D' => self.newline(),
            'E' => {
                self.x = 0;
                self.newline();
            }
            'M' => {
                if self.y == self.top {
                    let (t, b) = (self.top, self.bottom);
                    self.scroll_down(1, t, b);
                } else if self.y > 0 {
                    self.y -= 1;
                }
            }
            'c' => self.reset(),
            _ => {}
        }
    }

    fn clear(&mut self, row: usize, from: usize, to: usize) {
        let attr = self.bg_only();
        let cols = self.cols;
        if let Some(line) = self.lines_mut().get_mut(row) {
            for i in from..to.min(cols) {
                line[i] = Cell { ch: " ".into(), attr: attr.clone() };
            }
        }
    }

    fn csi(&mut self, final_ch: char, raw: &str) {
        let priv_mode = raw.starts_with('?');
        let stripped = raw.trim_start_matches(['?', '>', '=', '!']);
        let args: Vec<i32> = if stripped.is_empty() {
            Vec::new()
        } else {
            stripped.split(';').map(|v| v.parse::<i32>().unwrap_or(-1)).collect()
        };
        let n = |i: usize, d: i32| -> usize {
            args.get(i).copied().filter(|v| *v > 0).unwrap_or(d) as usize
        };
        self.pending_wrap = false;
        let rows = self.rows;
        let cols = self.cols;
        match final_ch {
            'A' => {
                let floor = if self.y < self.top { 0 } else { self.top };
                self.y = floor.max(self.y.saturating_sub(n(0, 1)));
            }
            'B' | 'e' => {
                let ceil = if self.y > self.bottom { rows - 1 } else { self.bottom };
                self.y = ceil.min(self.y + n(0, 1));
            }
            'C' | 'a' => self.x = (cols - 1).min(self.x + n(0, 1)),
            'D' => self.x = self.x.saturating_sub(n(0, 1)),
            'E' => {
                self.x = 0;
                self.y = (rows - 1).min(self.y + n(0, 1));
            }
            'F' => {
                self.x = 0;
                self.y = self.y.saturating_sub(n(0, 1));
            }
            'G' | '`' => self.x = (cols - 1).min(n(0, 1) - 1),
            'd' => self.y = (rows - 1).min(n(0, 1) - 1),
            'H' | 'f' => {
                self.y = (rows - 1).min(n(0, 1) - 1);
                self.x = (cols - 1).min(n(1, 1) - 1);
            }
            'J' => {
                let mode = args.first().copied().unwrap_or(0);
                if mode == 0 {
                    let (x, y) = (self.x, self.y);
                    self.clear(y, x, cols);
                    for r in y + 1..rows {
                        self.clear(r, 0, cols);
                    }
                } else if mode == 1 {
                    let (x, y) = (self.x, self.y);
                    self.clear(y, 0, x + 1);
                    for r in 0..y {
                        self.clear(r, 0, cols);
                    }
                } else if mode == 2 || mode == 3 {
                    for r in 0..rows {
                        self.clear(r, 0, cols);
                    }
                    if mode == 3 {
                        self.scrollback.clear();
                    }
                }
            }
            'K' => {
                let mode = args.first().copied().unwrap_or(0);
                let (x, y) = (self.x, self.y);
                if mode == 0 {
                    self.clear(y, x, cols);
                } else if mode == 1 {
                    self.clear(y, 0, x + 1);
                } else {
                    self.clear(y, 0, cols);
                }
            }
            'L' => {
                if self.y >= self.top && self.y <= self.bottom {
                    let (y, b) = (self.y, self.bottom);
                    self.scroll_down(n(0, 1), y, b);
                }
            }
            'M' => {
                if self.y >= self.top && self.y <= self.bottom {
                    let (y, b) = (self.y, self.bottom);
                    self.scroll_up(n(0, 1), y, b);
                }
            }
            'P' => {
                let x = self.x;
                let count = n(0, 1).min(cols - x);
                let attr = self.bg_only();
                let y = self.y;
                let line = &mut self.lines_mut()[y];
                line.drain(x..x + count);
                line.resize(cols, Cell { ch: " ".into(), attr });
            }
            '@' => {
                let x = self.x;
                let count = n(0, 1).min(cols - x);
                let attr = self.bg_only();
                let y = self.y;
                let line = &mut self.lines_mut()[y];
                for _ in 0..count {
                    line.insert(x, Cell { ch: " ".into(), attr: attr.clone() });
                }
                line.truncate(cols);
            }
            'X' => {
                let (x, y) = (self.x, self.y);
                self.clear(y, x, cols.min(x + n(0, 1)));
            }
            'S' => {
                let (t, b) = (self.top, self.bottom);
                self.scroll_up(n(0, 1), t, b);
            }
            'T' => {
                let (t, b) = (self.top, self.bottom);
                self.scroll_down(n(0, 1), t, b);
            }
            'r' => {
                let top = n(0, 1).saturating_sub(1);
                let bottom = args
                    .get(1)
                    .copied()
                    .filter(|v| *v > 0)
                    .unwrap_or(rows as i32) as usize
                    - 1;
                if top < bottom && bottom < rows {
                    self.top = top;
                    self.bottom = bottom;
                    self.x = 0;
                    self.y = 0;
                }
            }
            's' => {
                self.saved_x = self.x;
                self.saved_y = self.y;
                self.saved_attr = self.attr.clone();
            }
            'u' => {
                self.x = self.saved_x;
                self.y = self.saved_y;
                self.attr = self.saved_attr.clone();
            }
            'm' => {
                if raw.is_empty() {
                    self.sgr(&[0]);
                } else {
                    self.sgr(&args);
                }
            }
            'n' => {
                if args.first() == Some(&6) {
                    self.responses.push(format!("\x1b[{};{}R", self.y + 1, self.x + 1));
                } else if args.first() == Some(&5) {
                    self.responses.push("\x1b[0n".into());
                }
            }
            'c' => {
                if !raw.starts_with('>') {
                    self.responses.push("\x1b[?1;2c".into());
                }
            }
            'h' | 'l' => {
                if priv_mode {
                    self.mode(&args, final_ch == 'h');
                }
            }
            _ => {}
        }
    }

    fn mode(&mut self, args: &[i32], on: bool) {
        for &m in args {
            match m {
                25 => self.cursor_visible = on,
                1 => self.app_cursor = on,
                2004 => self.bracketed_paste = on,
                1049 | 1047 | 47 => {
                    if on && self.alt.is_none() {
                        if m == 1049 {
                            self.saved_x = self.x;
                            self.saved_y = self.y;
                            self.saved_attr = self.attr.clone();
                        }
                        self.alt = Some(self.new_grid());
                        self.on_alt = true;
                        self.top = 0;
                        self.bottom = self.rows - 1;
                    } else if !on && self.alt.is_some() {
                        self.alt = None;
                        self.on_alt = false;
                        self.top = 0;
                        self.bottom = self.rows - 1;
                        if m == 1049 {
                            self.x = self.saved_x;
                            self.y = self.saved_y;
                            self.attr = self.saved_attr.clone();
                        }
                    }
                }
                _ => {}
            }
        }
    }

    fn sgr(&mut self, args: &[i32]) {
        let mut a = self.attr.clone();
        let mut i = 0;
        while i < args.len() {
            let v = if args[i] >= 0 { args[i] } else { 0 };
            match v {
                0 => a = Attr::default(),
                1 => a.bold = true,
                2 => a.dim = true,
                3 => a.italic = true,
                4 => a.underline = true,
                7 => a.inverse = true,
                22 => {
                    a.bold = false;
                    a.dim = false;
                }
                23 => a.italic = false,
                24 => a.underline = false,
                27 => a.inverse = false,
                30..=37 => a.fg = Some(palette((v - 30) as u32)),
                90..=97 => a.fg = Some(palette((v - 90 + 8) as u32)),
                39 => a.fg = None,
                40..=47 => a.bg = Some(palette((v - 40) as u32)),
                100..=107 => a.bg = Some(palette((v - 100 + 8) as u32)),
                49 => a.bg = None,
                38 | 48 => {
                    let next = args.get(i + 1).copied();
                    if next == Some(5) {
                        if let Some(idx) = args.get(i + 2).copied().filter(|x| *x >= 0) {
                            let color = Some(palette((idx & 255) as u32));
                            if v == 38 { a.fg = color } else { a.bg = color }
                            i += 2;
                        }
                    } else if next == Some(2) {
                        let c = |k: usize| args.get(i + k).copied().unwrap_or(0).max(0) & 255;
                        let color = Some(format!("rgb({},{},{})", c(2), c(3), c(4)));
                        if v == 38 { a.fg = color } else { a.bg = color }
                        i += 4;
                    }
                }
                _ => {}
            }
            i += 1;
        }
        self.attr = a;
    }

    fn all_lines(&self, with_scrollback: bool) -> Vec<&Vec<Cell>> {
        let mut out: Vec<&Vec<Cell>> = Vec::new();
        if with_scrollback && !self.on_alt {
            out.extend(self.scrollback.iter());
        }
        out.extend(self.lines().iter());
        out
    }

    pub fn text(&self, with_scrollback: bool) -> String {
        let rows: Vec<String> = self
            .all_lines(with_scrollback)
            .iter()
            .map(|line| {
                let raw: String = line.iter().map(|c| c.ch.as_str()).collect();
                raw.trim_end().to_string()
            })
            .collect();
        rows.join("\n").trim_end_matches('\n').to_string()
    }

    pub fn runs(&self, with_scrollback: bool) -> Vec<Vec<(String, String, bool)>> {
        let lines = self.all_lines(with_scrollback);
        let offset = lines.len() as isize - self.rows as isize;
        lines
            .iter()
            .enumerate()
            .map(|(r, line)| {
                let mut out: Vec<(String, String, bool)> = Vec::new();
                for (c, cell) in line.iter().enumerate() {
                    if cell.ch.is_empty() {
                        continue;
                    }
                    let cursor = self.cursor_visible
                        && r as isize - offset == self.y as isize
                        && c == self.x;
                    let style = style_of(&cell.attr, cursor);
                    if let Some(last) = out.last_mut() {
                        if last.1 == style && !cursor && !last.2 {
                            last.0.push_str(&cell.ch);
                            continue;
                        }
                    }
                    out.push((cell.ch.clone(), style, cursor));
                }
                out
            })
            .collect()
    }
}

pub fn style_of(a: &Attr, cursor: bool) -> String {
    let mut fg = a.fg.clone();
    let mut bg = a.bg.clone();
    if a.inverse != cursor {
        let f = fg.take();
        fg = Some(bg.take().unwrap_or_else(|| "var(--term-bg)".into()));
        bg = Some(f.unwrap_or_else(|| "var(--term-fg)".into()));
    }
    let mut parts = Vec::new();
    if let Some(fg) = fg {
        parts.push(format!("color:{fg}"));
    }
    if let Some(bg) = bg {
        parts.push(format!("background:{bg}"));
    }
    if a.bold {
        parts.push("font-weight:700".into());
    }
    if a.dim {
        parts.push("opacity:.65".into());
    }
    if a.italic {
        parts.push("font-style:italic".into());
    }
    if a.underline {
        parts.push("text-decoration:underline".into());
    }
    parts.join(";")
}

#[derive(Debug, Clone, Default)]
pub struct KeyEvent {
    pub key: String,
    pub ctrl: bool,
    pub alt: bool,
    pub shift: bool,
    pub meta: bool,
    pub composing: bool,
}

/// Keys as a terminal sends them (`keyInput` in terminal.js).
pub fn key_input(event: &KeyEvent, app_cursor: bool) -> String {
    if event.meta || event.composing {
        return String::new();
    }
    let arrow = |code: &str| {
        format!("{}{code}", if app_cursor { "\x1bO" } else { "\x1b[" })
    };
    let mut value = match event.key.as_str() {
        "ArrowUp" => arrow("A"),
        "ArrowDown" => arrow("B"),
        "ArrowRight" => arrow("C"),
        "ArrowLeft" => arrow("D"),
        "Home" => arrow("H"),
        "End" => arrow("F"),
        "Enter" => "\r".into(),
        "Backspace" => "\x7f".into(),
        "Tab" => if event.shift { "\x1b[Z".into() } else { "\t".into() },
        "Escape" => "\x1b".into(),
        "Delete" => "\x1b[3~".into(),
        "PageUp" => "\x1b[5~".into(),
        "PageDown" => "\x1b[6~".into(),
        "Insert" => "\x1b[2~".into(),
        "F1" => "\x1bOP".into(),
        "F2" => "\x1bOQ".into(),
        "F3" => "\x1bOR".into(),
        "F4" => "\x1bOS".into(),
        "F5" => "\x1b[15~".into(),
        "F6" => "\x1b[17~".into(),
        "F7" => "\x1b[18~".into(),
        "F8" => "\x1b[19~".into(),
        "F9" => "\x1b[20~".into(),
        "F10" => "\x1b[21~".into(),
        "F11" => "\x1b[23~".into(),
        "F12" => "\x1b[24~".into(),
        other if other.chars().count() == 1 => other.to_string(),
        _ => String::new(),
    };
    if event.ctrl && !event.alt {
        let k = event.key.as_str();
        if k.len() == 1 && k.as_bytes()[0].is_ascii_alphabetic() {
            value = (((k.as_bytes()[0].to_ascii_uppercase() - 64) as char)).to_string();
        } else if k == " " || k == "@" {
            value = "\x00".into();
        } else if k == "[" {
            value = "\x1b".into();
        } else if k == "\\" {
            value = "\x1c".into();
        } else if k == "]" {
            value = "\x1d".into();
        } else if k == "/" || k == "_" {
            value = "\x1f".into();
        }
    }
    if event.alt && !value.is_empty() && !event.ctrl {
        value = format!("\x1b{value}");
    }
    value
}

/// Request bodies for `/api/workbench/terminal` actions.
pub fn terminal_start_payload(command: Option<&str>, name: &str) -> Value {
    json!({"action": "terminal", "op": "start", "command": command, "name": name})
}

pub fn terminal_input_payload(id: &str, text: &str) -> Value {
    json!({"action": "terminal", "op": "input", "id": id, "text": text})
}

pub fn terminal_resize_payload(id: &str, rows: usize, cols: usize) -> Value {
    json!({"action": "terminal", "op": "resize", "id": id, "rows": rows, "cols": cols})
}

pub fn terminal_close_payload(id: &str) -> Value {
    json!({"action": "terminal", "op": "close", "id": id})
}

/// Client-side constraints mirrored from `workbench.py` terminal start.
pub fn validate_terminal_start(count: usize, command: Option<&str>) -> Result<(), String> {
    if count >= 12 {
        return Err("Close a terminal before opening another (maximum 12).".into());
    }
    if let Some(command) = command {
        if command.chars().count() > 4000 {
            return Err("A script is one command line of up to 4000 characters.".into());
        }
    }
    Ok(())
}

/// Merge an incremental output chunk into a terminal summary (id + text, capped for display).
#[derive(Debug, Clone, Default, PartialEq)]
pub struct TerminalSummary {
    pub id: String,
    pub output: String,
    pub exited: bool,
}

impl TerminalSummary {
    pub fn append(&mut self, chunk: &str, max_chars: usize) {
        self.output.push_str(chunk);
        let count = self.output.chars().count();
        if count > max_chars {
            let skip = count - max_chars;
            self.output = self.output.chars().skip(skip).collect();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn writes_text_wraps_and_scrolls() {
        let mut s = Screen::new(2, 10);
        s.write("hello\r\nworld");
        assert_eq!(s.text(false), "hello\nworld");
        s.write("!");
        assert_eq!(s.text(false), "hello\nworld!");
        let mut w = Screen::new(2, 10);
        w.write("abcdefghij");
        assert_eq!(w.text(false), "abcdefghij");
        w.write("k");
        assert_eq!(w.text(false), "abcdefghij\nk");
        w.write("lmnopqrstu");
        assert_eq!(w.text(false), "klmnopqrst\nu");
        assert_eq!(w.text(true), "abcdefghij\nklmnopqrst\nu");
        w.write("\x1b[1;31mR\x1b[0m");
        let runs = w.runs(false);
        assert!(runs.iter().flatten().any(|(text, style, _)| text == "R" && style.contains("color:#cd3131")));
    }

    #[test]
    fn cursor_csi_and_modes() {
        let mut s = Screen::new(4, 10);
        s.write("abc\x1b[2;3HX");
        assert_eq!(s.text(false), "abc\n  X");
        s.write("\x1b[6n");
        assert_eq!(s.take_responses(), vec!["\x1b[2;4R"]);
        s.write("\x1b[?1h\x1b[?25l");
        assert!(s.app_cursor);
        assert!(!s.cursor_visible);
        s.write("\x1b[?1049hALT\x1b[?1049l");
        assert_eq!(s.text(false), "abc\n  X");
        s.write("\x1b[2J\x1b[Hnew");
        assert_eq!(s.text(false), "new");
        s.write("\x1b[2;3r\x1b[2;1H\x1b[2S");
        assert_eq!(s.top, 1);
        assert_eq!(s.bottom, 2);
    }

    #[test]
    fn wide_and_keys_and_palette() {
        assert!(wide('中' as u32));
        let mut s = Screen::new(2, 6);
        s.write("中a");
        assert_eq!(s.text(false), "中a");
        let key = KeyEvent { key: "ArrowUp".into(), ..Default::default() };
        assert_eq!(key_input(&key, false), "\x1b[A");
        assert_eq!(key_input(&key, true), "\x1bOA");
        let ctrl_c = KeyEvent { key: "c".into(), ctrl: true, ..Default::default() };
        assert_eq!(key_input(&ctrl_c, false), "\x03");
        let tab = KeyEvent { key: "Tab".into(), shift: true, ..Default::default() };
        assert_eq!(key_input(&tab, false), "\x1b[Z");
        assert_eq!(palette(16), "rgb(0,0,0)");
        assert_eq!(palette(231), "rgb(255,255,255)");
        assert_eq!(palette(232), "rgb(8,8,8)");
        assert!(validate_terminal_start(12, None).is_err());
        let mut summary = TerminalSummary { id: "t".into(), ..Default::default() };
        summary.append("abcdef", 4);
        assert_eq!(summary.output, "cdef");
    }
}
