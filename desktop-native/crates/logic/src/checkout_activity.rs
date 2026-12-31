//! Checkout activity view models from `web/checkout-activity.js`: ref rows, copy buttons,
//! relative captions for stamps, tree ordering and conversation occupancy tags. DOM creation and
//! locale `Intl` formatting stay in the display layer; `relative_time` returns the unit and amount.

use serde_json::Value;

pub const MAX_STAMP: f64 = 8_640_000_000_000.0;
pub const UNITS: [(f64, &str); 5] = [
    (31_536_000.0, "year"),
    (2_592_000.0, "month"),
    (86_400.0, "day"),
    (3_600.0, "hour"),
    (60.0, "minute"),
];

/// `valid(stamp)`: finite and within the date range supported by JavaScript Date.
pub fn valid_stamp(stamp: Option<f64>) -> bool {
    stamp.map(|value| value.is_finite() && value.abs() <= MAX_STAMP).unwrap_or(false)
}

/// `show(node)`: choose the largest relative unit and truncate toward zero.
/// `None` means the "Just now" fallback (or an invalid stamp).
pub fn relative_time(stamp: f64, now_secs: f64) -> Option<(i64, &'static str)> {
    if !valid_stamp(Some(stamp)) {
        return None;
    }
    let delta = stamp - now_secs;
    UNITS
        .iter()
        .find(|(seconds, _)| delta.abs() >= *seconds)
        .map(|(seconds, unit)| ((delta / seconds).trunc() as i64, *unit))
}

/// `entry(cls)`: returns the line class and whether a touch pointerdown focuses the first
/// enabled button (only when the target itself is not a button).
pub fn touch_focuses_button(pointer_type: &str, target_is_button: bool) -> bool {
    pointer_type == "touch" && !target_is_button
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CopyButtonView {
    pub class: String,
    pub title: String,
    pub aria: String,
    pub disabled: bool,
    pub icon: &'static str,
    pub prevent_mousedown: bool,
}

/// `copyButton(value, title, cls)`.
pub fn copy_button(value: &str, title: Option<&str>, cls: Option<&str>) -> CopyButtonView {
    let title = title.unwrap_or("Copy");
    let cls = cls.unwrap_or("ref-copy");
    CopyButtonView {
        class: format!("icon {cls}"),
        title: title.to_string(),
        aria: title.to_string(),
        disabled: value.is_empty(),
        icon: "copy",
        prevent_mousedown: true,
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct RefEntry {
    pub class: &'static str,
    pub name: String,
    pub name_title: String,
    /// `Some("true")` when the ref is current (`aria-current` attribute).
    pub aria_current: Option<&'static str>,
    pub current_title: Option<&'static str>,
    pub current_icon: Option<&'static str>,
    pub icon: &'static str,
    /// Only present when `valid(stamp)` is true.
    pub stamp: Option<f64>,
    pub caption_class: Option<&'static str>,
    /// Tooltip prefix: `Bookmark target commit` or `Branch tip commit`.
    pub caption_source: Option<&'static str>,
    pub copy: CopyButtonView,
}

/// `ref(name, stamp, bookmark, current)`.
pub fn ref_entry(name: &str, stamp: Option<f64>, bookmark: bool, current: bool) -> RefEntry {
    let has_stamp = valid_stamp(stamp);
    RefEntry {
        class: "vcs-entry checkout-ref",
        name: name.to_string(),
        name_title: name.to_string(),
        aria_current: current.then_some("true"),
        current_title: current.then_some("Current"),
        current_icon: current.then_some("check"),
        icon: if bookmark { "bookmark" } else { "gitbranch" },
        stamp: if has_stamp { stamp } else { None },
        caption_class: has_stamp.then_some("checkout-time vcs-caption"),
        caption_source: has_stamp.then_some(if bookmark {
            "Bookmark target commit"
        } else {
            "Branch tip commit"
        }),
        copy: copy_button(name, None, None),
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct SortedTree {
    pub tree: Value,
    pub path: String,
    pub stamp: Option<f64>,
    pub current: bool,
}

/// `sorted(rows, data)`: current tree first, then by committed stamp descending; ties keep input order.
pub fn sorted_trees(rows: &[Value], root: Option<&str>, main: Option<&str>, project_view: bool) -> Vec<SortedTree> {
    let current_path = if project_view { main } else { root };
    let mut items: Vec<SortedTree> = rows
        .iter()
        .map(|tree| {
            let path = tree
                .get("path")
                .and_then(Value::as_str)
                .or_else(|| tree.get("worktree").and_then(Value::as_str))
                .unwrap_or("")
                .to_string();
            let committed = tree.get("committed").and_then(Value::as_f64);
            let stamp = valid_stamp(committed).then(|| committed.unwrap_or(0.0));
            let current = current_path.map(|current| path == current).unwrap_or(false);
            SortedTree {
                tree: tree.clone(),
                path,
                stamp,
                current,
            }
        })
        .collect();
    items.sort_by(|a, b| {
        b.current.cmp(&a.current).then_with(|| {
            let a_stamp = a.stamp.unwrap_or(f64::NEG_INFINITY);
            let b_stamp = b.stamp.unwrap_or(f64::NEG_INFINITY);
            b_stamp.total_cmp(&a_stamp)
        })
    });
    items
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ConversationLink {
    pub title: String,
    pub id: String,
    pub href: String,
    pub tooltip: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ConversationUsers {
    pub label: String,
    pub users: Vec<ConversationLink>,
}

/// `encodeURIComponent` for a session id used in an in-page `#id` href.
fn encode_uri_component(text: &str) -> String {
    let mut out = String::new();
    for byte in text.as_bytes() {
        match *byte {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'!' | b'~' | b'*'
            | b'\'' | b'(' | b')' => out.push(*byte as char),
            other => out.push_str(&format!("%{other:02X}")),
        }
    }
    out
}

/// `conversations(row, path, occupancy, count)`: occupancy tags for sessions using a tree path.
pub fn conversation_users(
    occupancy: Option<&Value>,
    path: &str,
    count: bool,
) -> Option<ConversationUsers> {
    let users = occupancy?.get(path)?.get("users")?.as_array()?;
    if users.is_empty() {
        return None;
    }
    let links = users
        .iter()
        .map(|user| {
            let title = user.get("title").and_then(Value::as_str).unwrap_or("").to_string();
            let id = user.get("id").and_then(Value::as_str).unwrap_or("").to_string();
            let tooltip = format!("{title}\n{id}");
            let href = format!("#{}", encode_uri_component(&id));
            ConversationLink {
                title,
                id,
                href,
                tooltip,
            }
        })
        .collect();
    let label = if count {
        format!("In use ({}):", users.len())
    } else {
        "In use:".to_string()
    };
    Some(ConversationUsers { label, users: links })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn stamps_and_relative_units_cover_boundaries() {
        assert!(valid_stamp(Some(0.0)));
        assert!(valid_stamp(Some(MAX_STAMP)));
        assert!(!valid_stamp(Some(MAX_STAMP + 1.0)));
        assert!(!valid_stamp(Some(f64::NAN)));
        assert!(!valid_stamp(None));
        assert_eq!(relative_time(1000.0, 1030.0), None);
        assert_eq!(relative_time(1000.0, 1125.0), Some((-2, "minute")));
        // Truncation toward zero, not floor: -1.9 hours becomes -1 hour.
        assert_eq!(relative_time(1000.0, 1000.0 + 3_600.0 * 1.9), Some((-1, "hour")));
        assert_eq!(relative_time(1000.0 + 86_400.0, 1000.0), Some((1, "day")));
        assert_eq!(relative_time(1000.0 + 31_536_000.0, 1000.0), Some((1, "year")));
    }

    #[test]
    fn ref_entries_copy_buttons_and_entries() {
        let copy = copy_button("main", None, None);
        assert_eq!(copy.class, "icon ref-copy");
        assert_eq!(copy.title, "Copy");
        assert_eq!(copy.aria, "Copy");
        assert!(!copy.disabled);
        assert!(copy.icon == "copy" && copy.prevent_mousedown);
        assert!(copy_button("", Some("Copy ref"), Some("custom")).disabled);
        assert_eq!(copy_button("x", Some("Copy ref"), Some("custom")).class, "icon custom");
        assert!(touch_focuses_button("touch", false));
        assert!(!touch_focuses_button("touch", true));
        assert!(!touch_focuses_button("mouse", false));

        let branch = ref_entry("main", Some(1_700_000_000.0), false, true);
        assert_eq!(branch.class, "vcs-entry checkout-ref");
        assert_eq!(branch.aria_current, Some("true"));
        assert_eq!(branch.current_title, Some("Current"));
        assert_eq!(branch.current_icon, Some("check"));
        assert_eq!(branch.icon, "gitbranch");
        assert_eq!(branch.stamp, Some(1_700_000_000.0));
        assert_eq!(branch.caption_class, Some("checkout-time vcs-caption"));
        assert_eq!(branch.caption_source, Some("Branch tip commit"));
        assert!(!branch.copy.disabled);

        let bookmark = ref_entry("", None, true, false);
        assert_eq!(bookmark.icon, "bookmark");
        assert_eq!(bookmark.aria_current, None);
        assert_eq!(bookmark.stamp, None);
        assert_eq!(bookmark.caption_source, None);
        assert!(bookmark.copy.disabled);
        let bookmark = ref_entry("tip", Some(12.0), true, false);
        assert_eq!(bookmark.caption_source, Some("Bookmark target commit"));
        let invalid = ref_entry("tip", Some(f64::INFINITY), false, false);
        assert_eq!(invalid.stamp, None);
    }

    #[test]
    fn trees_sort_current_then_stamp_and_conversations_link() {
        let rows = vec![
            json!({"path": "/a", "committed": 100.0}),
            json!({"worktree": "/b", "committed": 300.0}),
            json!({"path": "/c", "committed": 200.0}),
            json!({"path": "/d"}),
            json!({"path": "/e", "committed": 200.0}),
        ];
        let sorted = sorted_trees(&rows, Some("/a"), Some("/b"), false);
        let paths: Vec<_> = sorted.iter().map(|item| item.path.as_str()).collect();
        assert_eq!(paths, vec!["/a", "/b", "/c", "/e", "/d"]);
        assert!(sorted[0].current);
        assert_eq!(sorted[3].stamp, Some(200.0));
        assert_eq!(sorted[4].stamp, None);
        let sorted = sorted_trees(&rows, Some("/a"), Some("/b"), true);
        assert_eq!(sorted[0].path, "/b");
        assert!(sorted[0].current);
        assert!(!sorted[1].current);

        let occupancy = json!({
            "/a": {"users": [
                {"id": "s 1", "title": "One"},
                {"id": "s/2", "title": "Two"}
            ]},
            "/empty": {"users": []}
        });
        let users = conversation_users(Some(&occupancy), "/a", true).unwrap();
        assert_eq!(users.label, "In use (2):");
        assert_eq!(users.users[0].href, "#s%201");
        assert_eq!(users.users[0].tooltip, "One\ns 1");
        assert_eq!(users.users[1].href, "#s%2F2");
        assert_eq!(conversation_users(Some(&occupancy), "/a", false).unwrap().label, "In use:");
        assert!(conversation_users(Some(&occupancy), "/empty", true).is_none());
        assert!(conversation_users(Some(&occupancy), "/missing", true).is_none());
        assert!(conversation_users(None, "/a", true).is_none());
    }
}
