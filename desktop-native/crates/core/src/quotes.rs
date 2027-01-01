//! Text quotes (`<q>`) and conversation references sent with a message — mirrors `web/text-quotes.js`.

use serde_json::{Value, json};
use std::collections::HashMap;

pub const QUOTE_OPEN: &str = "<q>";
pub const QUOTE_CLOSE: &str = "</q>";
pub const REFS_OPEN: &str = "<conversation_references>";
pub const REFS_CLOSE: &str = "</conversation_references>";
pub const LABEL_PREFIX: &str = "❝\u{2063}";
pub const LABEL_END: &str = "❞";

#[derive(Debug, Clone, PartialEq)]
pub struct ConversationRef {
    pub start: usize,
    pub end: usize,
    pub items: Vec<Value>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct ReferencePayload {
    pub text: String,
    pub references: Vec<String>,
    pub reference_offsets: Vec<usize>,
}

impl ReferencePayload {
    pub fn to_json(&self) -> Value {
        if self.references.is_empty() {
            json!({"text": self.text})
        } else {
            json!({
                "text": self.text,
                "references": self.references,
                "reference_offsets": self.reference_offsets,
            })
        }
    }
}

fn valid_ref_id(id: &str) -> bool {
    !id.is_empty() && id.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
}

/// All `<conversation_references>[...]</conversation_references>` blocks with valid items.
pub fn conversation_refs(text: &str) -> Vec<ConversationRef> {
    let mut refs = Vec::new();
    let mut offset = 0;
    while let Some(found) = text[offset..].find(REFS_OPEN) {
        let start = offset + found;
        let body_start = start + REFS_OPEN.len();
        let Some(close) = text[body_start..].find(REFS_CLOSE) else {
            break;
        };
        let body_end = body_start + close;
        let end = body_end + REFS_CLOSE.len();
        if let Ok(Value::Array(items)) = serde_json::from_str::<Value>(&text[body_start..body_end]) {
            let valid = !items.is_empty()
                && items.iter().all(|item| {
                    item.get("id").and_then(Value::as_str).map(valid_ref_id).unwrap_or(false)
                        && item.get("title").and_then(Value::as_str).is_some()
                });
            if valid {
                refs.push(ConversationRef { start, end, items });
            }
        }
        offset = end;
    }
    refs
}

/// Replace each reference block with `render(items)`, keeping the rest of the text.
pub fn replace_refs(text: &str, mut render: impl FnMut(&[Value]) -> String) -> String {
    let mut out = String::new();
    let mut offset = 0;
    for reference in conversation_refs(text) {
        out.push_str(&text[offset..reference.start]);
        out.push_str(&render(&reference.items));
        offset = reference.end;
    }
    out.push_str(&text[offset..]);
    out
}

/// Collapse references into IDs plus character offsets (Unicode scalar values, not UTF-16 units).
pub fn reference_payload(message: &str, refs: &[ConversationRef]) -> ReferencePayload {
    if refs.is_empty() {
        return ReferencePayload {
            text: message.to_string(),
            references: Vec::new(),
            reference_offsets: Vec::new(),
        };
    }
    let mut text = String::new();
    let mut references = Vec::new();
    let mut offsets = Vec::new();
    let mut start = 0;
    let mut characters = 0;
    for reference in refs {
        let part = &message[start..reference.start];
        text.push_str(part);
        characters += part.chars().count();
        for item in &reference.items {
            if let Some(id) = item.get("id").and_then(Value::as_str) {
                references.push(id.to_string());
                offsets.push(characters);
            }
        }
        start = reference.end;
    }
    text.push_str(&message[start..]);
    ReferencePayload {
        text,
        references,
        reference_offsets: offsets,
    }
}

pub fn quote_value(raw: &str) -> String {
    let safe = raw.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;");
    format!("{QUOTE_OPEN}{safe}{QUOTE_CLOSE}")
}

pub fn quote_source(escaped: &str) -> String {
    escaped.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
}

/// Replace `<q>...</q>` blocks with decoded raw values.
pub fn replace_quotes(text: &str, mut render: impl FnMut(&str) -> String) -> String {
    let mut out = String::new();
    let mut offset = 0;
    while let Some(found) = text[offset..].find(QUOTE_OPEN) {
        let start = offset + found;
        let body = start + QUOTE_OPEN.len();
        let Some(close) = text[body..].find(QUOTE_CLOSE) else {
            break;
        };
        let end = body + close + QUOTE_CLOSE.len();
        let raw = quote_source(&text[body..body + close]);
        out.push_str(&text[offset..start]);
        out.push_str(&render(&raw));
        offset = end;
    }
    out.push_str(&text[offset..]);
    out
}

pub fn base_name(path: &str) -> String {
    let path = if path.len() >= 2 && path.as_bytes()[1] == b':' && path.as_bytes()[0].is_ascii_alphabetic() {
        path.replace('\\', "/")
    } else {
        path.to_string()
    };
    path.split('/').filter(|part| !part.is_empty()).next_back().unwrap_or("/").to_string()
}

/// A short display label for a quoted value (`quoteLabel`). `query` keeps a search hit visible.
pub fn quote_label(raw: &str, query: &str) -> String {
    let text = raw
        .trim()
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .replace('❞', "”")
        .replace('❝', "“");
    let chars: Vec<char> = text.chars().collect();
    let limit = 10usize;
    let hit = if query.is_empty() {
        None
    } else {
        let needle = query.to_lowercase();
        text.to_lowercase().find(&needle)
    };
    let (start, end) = match hit {
        None => (0, limit.min(chars.len())),
        Some(byte_index) => {
            let hit_char = text[..byte_index].chars().count();
            let query_len = query.chars().count().max(1);
            let end = (hit_char + query_len).max(limit).min(chars.len());
            let start = end.saturating_sub(limit.max(query_len));
            (start, end)
        }
    };
    let body: String = chars[start..end].iter().collect();
    let leading = if start > 0 || (hit.is_some() && start > 0) { "…" } else { "" };
    let trailing = if end < chars.len() { "…" } else { "" };
    format!("❝{leading}{body}{trailing}❞")
}

pub fn quote_preview(text: &str, query: &str) -> String {
    let quoted = replace_quotes(text, |raw| quote_label(raw, query));
    replace_refs(&quoted, |items| {
        items
            .iter()
            .map(|item| {
                item.get("title")
                    .and_then(Value::as_str)
                    .filter(|title| !title.is_empty())
                    .or_else(|| item.get("id").and_then(Value::as_str))
                    .unwrap_or("")
                    .to_string()
            })
            .collect::<Vec<_>>()
            .join(" ")
    })
}

/// A title derived from the first message may end inside a quote (`titlePreview`).
pub fn title_preview(title: &str, quoted_title: bool) -> String {
    if !quoted_title {
        return title.to_string();
    }
    let mut fixed = title.to_string();
    if let Some(open) = fixed.rfind(QUOTE_OPEN) {
        if !fixed[open..].contains(QUOTE_CLOSE) {
            fixed.push_str(QUOTE_CLOSE);
        }
    }
    quote_preview(&fixed, "")
}

pub fn conversation_tag(id: &str, title: &str) -> String {
    let data = serde_json::to_string(&json!([{"id": id, "title": title}]))
        .unwrap_or_else(|_| "[]".into())
        .replace('<', "\\u003c")
        .replace('>', "\\u003e");
    format!("{REFS_OPEN}{data}{REFS_CLOSE}")
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SavedQuote {
    pub raw: String,
    pub value: String,
    pub conversation: Option<String>,
}

/// Maps short editable labels (`❝⁣...❞`) back to their full quote value (`rememberQuote`).
#[derive(Debug, Default, Clone)]
pub struct QuoteBook {
    labels: HashMap<String, SavedQuote>,
}

impl QuoteBook {
    pub fn remember(&mut self, raw: &str, conversation: Option<&str>) -> String {
        let preview = format!(
            "{}{}",
            if conversation.is_some() { "💬 " } else { "" },
            quote_label(raw, "").trim_start_matches('❝')
        );
        let value = match conversation {
            Some(id) => conversation_tag(id, raw),
            None => quote_value(raw),
        };
        let mut prefix = LABEL_PREFIX.to_string();
        while let Some(existing) = self.labels.get(&format!("{prefix}{preview}")) {
            if existing.value == value {
                return format!("{prefix}{preview}");
            }
            prefix.push('\u{2063}');
        }
        let label = format!("{prefix}{preview}");
        self.labels.insert(
            label.clone(),
            SavedQuote {
                raw: raw.to_string(),
                value,
                conversation: conversation.map(str::to_string),
            },
        );
        label
    }

    /// Replace tags and references with labels preserving full values in the book.
    pub fn compact_quotes(&mut self, text: &str) -> String {
        let quoted = replace_quotes(text, |raw| self.remember(raw, None));
        replace_refs(&quoted, |items| {
            items
                .iter()
                .map(|item| {
                    let title = item.get("title").and_then(Value::as_str).unwrap_or("");
                    let id = item.get("id").and_then(Value::as_str).unwrap_or("");
                    let name = if title.is_empty() { id } else { title };
                    self.remember(name, Some(id))
                })
                .collect::<Vec<_>>()
                .join(" ")
        })
    }

    /// Find label tokens in draft text, returning `(start, end, SavedQuote)`.
    pub fn draft_quotes(&self, text: &str) -> Vec<(usize, usize, SavedQuote)> {
        let mut found = Vec::new();
        let mut offset = 0;
        while let Some(start_rel) = text[offset..].find(LABEL_PREFIX) {
            let start = offset + start_rel;
            let tail = &text[start + LABEL_PREFIX.len()..];
            if let Some(end_rel) = tail.find(LABEL_END) {
                let end = start + LABEL_PREFIX.len() + end_rel + LABEL_END.len();
                if let Some(saved) = self.labels.get(&text[start..end]) {
                    found.push((start, end, saved.clone()));
                }
                offset = end;
            } else {
                break;
            }
        }
        found
    }

    /// Expand draft labels back into the full values sent to the service (`draftText`).
    pub fn draft_text(&self, text: &str) -> String {
        let mut out = String::new();
        let mut offset = 0;
        for (start, end, saved) in self.draft_quotes(text) {
            out.push_str(&text[offset..start]);
            out.push_str(&saved.value);
            offset = end;
        }
        out.push_str(&text[offset..]);
        out
    }

    pub fn entry(&self, label: &str) -> Option<&SavedQuote> {
        self.labels.get(label)
    }
}

/// Resolve an image reference to a local path (`quoteImagePath`).
pub fn quote_image_path(
    picture: Option<&str>,
    path: Option<&str>,
    images_dir: Option<&str>,
    home: &str,
    workdir: &str,
) -> Option<String> {
    if let Some(picture) = picture {
        if let Some(dir) = images_dir {
            return Some(format!("{}/{}", dir.trim_end_matches('/'), picture));
        }
        return None;
    }
    let path = path?.strip_prefix("file://").unwrap_or(path?);
    if path.starts_with('/') || (path.len() >= 2 && path.as_bytes()[1] == b':') || path.starts_with("\\\\") {
        return Some(path.to_string());
    }
    if let Some(rest) = path.strip_prefix("~/") {
        return Some(format!("{}/{}", home.trim_end_matches('/'), rest));
    }
    Some(format!("{}/{}", workdir.trim_end_matches('/'), path))
}

/// Build a quote value for a selection (plain text or with attached images described by callers).
pub fn selected_quotes(selection: &str, image_labels: &[String]) -> String {
    if image_labels.is_empty() {
        return quote_value(selection);
    }
    let mut out = String::new();
    for label in image_labels {
        out.push_str(&format!("{}\n", quote_value(label)));
    }
    out.push_str(selection);
    out
}

/// A clickable quote/reference chip in the draft marks layer. The chip itself no longer carries
/// the full raw text as its `title`; clicking opens the draft-quote detail popover instead.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DraftQuoteChip {
    pub start: usize,
    pub end: usize,
    pub raw: String,
    pub conversation: Option<String>,
    pub label: String,
    pub tab_index: i32,
    pub role: &'static str,
    pub aria_expanded: bool,
    pub has_title: bool,
}

/// `drawCommandMarks` quote chip: `span[role=button][aria-expanded=false]`, no title.
pub fn draft_quote_chip(start: usize, end: usize, saved: &SavedQuote, label: &str) -> DraftQuoteChip {
    DraftQuoteChip {
        start,
        end,
        raw: saved.raw.clone(),
        conversation: saved.conversation.clone(),
        label: label.to_string(),
        tab_index: 0,
        role: "button",
        aria_expanded: false,
        has_title: false,
    }
}

/// `QuoteBook::draft_quote_chips`: the interactive view of `draft_quotes`.
pub fn book_draft_quote_chips(book: &QuoteBook, text: &str) -> Vec<DraftQuoteChip> {
    book.draft_quotes(text)
        .into_iter()
        .map(|(start, end, saved)| {
            let label = text[start..end].to_string();
            draft_quote_chip(start, end, &saved, &label)
        })
        .collect()
}

/// The open draft-quote detail card (`showDraftQuote` creates `.pop.draft-quote-detail.raw`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DraftQuoteDetail {
    pub raw: String,
    pub anchor_start: usize,
    pub anchor_end: usize,
    pub class: &'static str,
    pub aria_expanded: bool,
    /// The textarea caret is moved to `token.end` before showing the card.
    pub cursor_after_token: usize,
}

impl DraftQuoteDetail {
    pub fn anchor_matches(&self, chip: &DraftQuoteChip) -> bool {
        self.anchor_start == chip.start && self.anchor_end == chip.end
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum DraftQuoteClick {
    /// `toggleMenuClosed(anchor)` closed an already-open detail; no card is shown.
    ToggledClosed,
    /// Closed other menus and opened this chip's detail card with the caret after the token.
    Opened(DraftQuoteDetail),
}

/// Composer-level popover/menu exclusivity state (`view.menuFrom`, `closeMenus`, `showDraftQuote`).
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct DraftQuotePopover {
    pub detail: Option<DraftQuoteDetail>,
    /// `view.menuFrom`: either the quote chip anchor or another menu anchor.
    pub menu_from_quote: Option<(usize, usize)>,
    pub menu_open: bool,
    pub cursor: Option<usize>,
}

impl DraftQuotePopover {
    /// Click a quote chip: toggle closed if it is the current menu anchor, otherwise close all
    /// menus and open the detail card for the full raw value.
    pub fn click(&mut self, chip: &DraftQuoteChip) -> DraftQuoteClick {
        if let Some(detail) = &self.detail {
            if detail.anchor_matches(chip) {
                self.close();
                return DraftQuoteClick::ToggledClosed;
            }
        }
        self.close();
        let detail = DraftQuoteDetail {
            raw: chip.raw.clone(),
            anchor_start: chip.start,
            anchor_end: chip.end,
            class: "pop draft-quote-detail raw",
            aria_expanded: true,
            cursor_after_token: chip.end,
        };
        self.detail = Some(detail.clone());
        self.menu_from_quote = Some((chip.start, chip.end));
        self.menu_open = true;
        self.cursor = Some(chip.end);
        DraftQuoteClick::Opened(detail)
    }

    /// `closeMenus`: clears the detail card, `menuFrom` and aria state.
    pub fn close(&mut self) -> bool {
        let was_open = self.menu_open || self.detail.is_some() || self.menu_from_quote.is_some();
        self.detail = None;
        self.menu_from_quote = None;
        self.menu_open = false;
        was_open
    }

    /// `leaveMenu`: when the menu came from the command marks layer, closing only refocuses the
    /// input (the quote detail had already moved the caret after the token).
    pub fn leave_menu(&mut self, from_in_command_marks: bool) -> MenuLeaveOutcome {
        let had_menu = self.close();
        if from_in_command_marks {
            MenuLeaveOutcome::FocusInput
        } else if had_menu {
            MenuLeaveOutcome::RestoreAnchorFocus
        } else {
            MenuLeaveOutcome::None
        }
    }

    /// `drawCommandMarks`: if the marks layer contains the current menu anchor, close menus.
    pub fn redraw_marks(&mut self, menu_from_in_marks: bool) -> bool {
        if menu_from_in_marks {
            self.close()
        } else {
            false
        }
    }

    /// `input.scroll`: scrolling the marks layer closes a menu anchored there.
    pub fn scroll_marks(&mut self, menu_from_in_marks: bool) -> bool {
        if menu_from_in_marks {
            self.close()
        } else {
            false
        }
    }

    /// Whether the open detail belongs to `chip`.
    pub fn aria_expanded(&self, chip: &DraftQuoteChip) -> bool {
        self.detail.as_ref().is_some_and(|detail| detail.anchor_matches(chip))
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MenuLeaveOutcome {
    None,
    FocusInput,
    RestoreAnchorFocus,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn refs_parse_and_payload_counts_characters() {
        let tag = conversation_tag("abc-1", "标题");
        let text = format!("看看 {tag} 和 {tag} 吧");
        let refs = conversation_refs(&text);
        assert_eq!(refs.len(), 2);
        let payload = reference_payload(&text, &refs);
        assert_eq!(payload.text, "看看  和  吧");
        assert_eq!(payload.references, vec!["abc-1", "abc-1"]);
        assert_eq!(payload.reference_offsets, vec![3, 6]);
        let json = payload.to_json();
        assert_eq!(json["reference_offsets"], json!([3, 6]));
        let bad = "<conversation_references>[{\"id\":\"a b\",\"title\":\"x\"}]</conversation_references>";
        assert!(conversation_refs(bad).is_empty());
        assert_eq!(replace_refs(&text, |items| items.len().to_string()), "看看 1 和 1 吧");
    }

    #[test]
    fn quotes_escape_and_preview_labels() {
        let value = quote_value("a < b && c");
        assert_eq!(value, "<q>a &lt; b &amp;&amp; c</q>");
        assert_eq!(quote_source("a &lt; b &amp;&amp; c"), "a < b && c");
        assert_eq!(quote_label("one two three four five six", ""), "❝one two th…❞");
        let text = format!("前 {value} 后");
        let preview = quote_preview(&text, "");
        assert!(preview.contains("❝a < b && c❞"));
        assert_eq!(title_preview("head <q>cut", true), "head ❝cut❞");
    }

    #[test]
    fn quote_book_round_trips_drafts() {
        let mut book = QuoteBook::default();
        let label = book.remember("hello world", None);
        assert!(label.starts_with(LABEL_PREFIX));
        let draft = format!("look {label} ok");
        let tokens = book.draft_quotes(&draft);
        assert_eq!(tokens.len(), 1);
        assert_eq!(book.draft_text(&draft), "look <q>hello world</q> ok");
        let tag = conversation_tag("s1", "Title");
        let compact = book.compact_quotes(&format!("see {tag}"));
        assert!(book.draft_text(&compact).contains(tag.as_str()));
        let dup = book.remember("hello world", None);
        assert_eq!(dup, label);
        let other = book.remember("hello world!", None);
        assert_ne!(other, label);
    }

    #[test]
    fn image_paths_and_selection() {
        assert_eq!(
            quote_image_path(Some("pic.png"), None, Some("/s/images"), "/h", "/w"),
            Some("/s/images/pic.png".into())
        );
        assert_eq!(
            quote_image_path(None, Some("~/a.png"), None, "/home/u", "/w"),
            Some("/home/u/a.png".into())
        );
        assert_eq!(
            quote_image_path(None, Some("rel/a.png"), None, "/home/u", "/w"),
            Some("/w/rel/a.png".into())
        );
        assert_eq!(base_name("/tmp/with space/a.txt"), "a.txt");
        assert_eq!(selected_quotes("text", &[]), "<q>text</q>");
        assert!(selected_quotes("text", &["img".into()]).starts_with("<q>img</q>"));
    }
    #[test]
    fn draft_quote_chip_click_opens_detail_and_is_exclusive_with_menus() {
        let mut book = QuoteBook::default();
        let label = book.remember("raw quote\nsecond line", None);
        let chat = book.remember("Title", Some("sid-1"));
        let draft = format!("a {label} b {chat}");
        let chips = book_draft_quote_chips(&book, &draft);
        assert_eq!(chips.len(), 2);
        assert_eq!(chips[0].raw, "raw quote\nsecond line");
        assert_eq!(chips[0].conversation, None);
        assert_eq!(chips[1].conversation.as_deref(), Some("sid-1"));
        assert!(!chips[0].has_title);
        assert_eq!(chips[0].role, "button");
        assert!(!chips[0].aria_expanded);
        assert_eq!(chips[0].tab_index, 0);
        assert_eq!(&draft[chips[0].start..chips[0].end], chips[0].label);

        let mut popover = DraftQuotePopover::default();
        let opened = popover.click(&chips[0]);
        let DraftQuoteClick::Opened(detail) = opened else { panic!("expected open") };
        assert_eq!(detail.class, "pop draft-quote-detail raw");
        assert_eq!(detail.raw, "raw quote\nsecond line");
        assert!(detail.aria_expanded);
        assert_eq!(detail.cursor_after_token, chips[0].end);
        assert_eq!(popover.cursor, Some(chips[0].end));
        assert!(popover.aria_expanded(&chips[0]));
        assert!(!popover.aria_expanded(&chips[1]));
        // Clicking the same anchor toggles it closed (menuFrom stays that anchor).
        assert_eq!(popover.click(&chips[0]), DraftQuoteClick::ToggledClosed);
        assert!(popover.detail.is_none() && !popover.menu_open && popover.menu_from_quote.is_none());
        // Opening another chip closes the previous detail.
        popover.click(&chips[0]);
        let opened = popover.click(&chips[1]);
        assert!(matches!(opened, DraftQuoteClick::Opened(_)));
        assert_eq!(popover.detail.as_ref().unwrap().raw, "Title");
        // A regular menu open is closed when the quote click arrives.
        popover.close();
        popover.menu_open = true;
        let opened = popover.click(&chips[0]);
        assert!(matches!(opened, DraftQuoteClick::Opened(_)));
        assert_eq!(popover.menu_from_quote, Some((chips[0].start, chips[0].end)));
        // Menu rules: command-marks menu closing only returns focus to the input.
        assert_eq!(popover.leave_menu(true), MenuLeaveOutcome::FocusInput);
        assert!(!popover.menu_open);
        assert_eq!(popover.leave_menu(false), MenuLeaveOutcome::None);
        popover.click(&chips[0]);
        assert!(popover.redraw_marks(true));
        assert!(popover.detail.is_none());
        popover.click(&chips[0]);
        assert!(popover.scroll_marks(true));
        assert!(!popover.redraw_marks(false));
        popover.click(&chips[0]);
        assert_eq!(popover.leave_menu(false), MenuLeaveOutcome::RestoreAnchorFocus);
    }
}
