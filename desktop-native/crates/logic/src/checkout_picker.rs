//! Pure state rules of the shared checkout `picker` in `web/checkout-bar.js`: placeholder and
//! empty text, filtered rows with group headings, focus restoration across async redraws and
//! popup placement math. DOM creation and event listeners stay in the display layer.

pub const PICKER_MAX_LIST_HEIGHT: f64 = 320.0;
pub const PICKER_EDGE_GAP: f64 = 8.0;
pub const PICKER_ANCHOR_GAP: f64 = 16.0;
pub const PICKER_OPEN_GAP: f64 = 6.0;

/// One entry passed to `picker(...)`; only fields that affect pure picker behavior are required,
/// the rest mirror the object passed for row rendering.
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct PickerChoice {
    pub label: String,
    pub title: String,
    pub match_text: String,
    pub group: Option<String>,
    pub cls: String,
    pub disabled: bool,
    pub selected: bool,
    pub description: Option<String>,
    pub copy_value: Option<String>,
}

impl PickerChoice {
    /// Entry with `label` and `title` set to the visible label and `match_text` used for search.
    pub fn new(label: impl Into<String>, match_text: impl Into<String>) -> Self {
        let label = label.into();
        Self { title: label.clone(), label, match_text: match_text.into(), ..Self::default() }
    }
}

/// One child drawn into the picker list: a group heading (`div.sub`) or the index of a choice in
/// the input slice.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum PickerRow {
    Group(String),
    Item(usize),
}

#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct PickerListing {
    pub rows: Vec<PickerRow>,
    pub empty: Option<&'static str>,
}

/// Search placeholder from `picker(...)`: branch-comparison menus search the *other* refs.
pub fn picker_placeholder(trees: bool, hg: bool, comparison: bool) -> &'static str {
    if comparison {
        if hg {
            "Search other branches and bookmarks"
        } else {
            "Search other branches"
        }
    } else if trees {
        "Search worktrees"
    } else if hg {
        "Search branches or bookmarks"
    } else {
        "Search branches"
    }
}

/// Empty-list text from `picker(...)`; `query` is the raw search input (trimmed before checking).
pub fn picker_empty(trees: bool, hg: bool, query: &str) -> &'static str {
    let has_query = !query.trim().is_empty();
    match (trees, hg, has_query) {
        (true, _, true) => "No worktrees match",
        (true, _, false) => "No other worktrees",
        (false, true, true) => "No branches or bookmarks match",
        (false, true, false) => "No other branches or bookmarks",
        (false, false, true) => "No branches match",
        (false, false, false) => "No other branches",
    }
}

/// Popup classes from `picker(...)`: `pop checkout-menu worktrees-menu|branches-menu`, plus
/// `targets-menu` only when a footer is present on an anchor other than the branch chip.
pub fn picker_menu_classes(trees: bool, has_footer: bool, branch_anchor: bool) -> String {
    let mut class = format!("pop checkout-menu {}-menu", if trees { "worktrees" } else { "branches" });
    if has_footer && !branch_anchor {
        class.push_str(" targets-menu");
    }
    class
}

/// `pop.setAttribute("aria-label", title || (trees ? tr("Choose a worktree") : refs))` with
/// `refs = hg ? tr("Branches and bookmarks") : tr("Branches")`; empty titles also fall back.
pub fn picker_menu_aria_label(trees: bool, hg: bool, title: Option<&str>) -> String {
    match title.filter(|text| !text.is_empty()) {
        Some(text) => text.to_string(),
        None if trees => "Choose a worktree".to_string(),
        None if hg => "Branches and bookmarks".to_string(),
        None => "Branches".to_string(),
    }
}

/// `draw()` in `picker(...)`: filter choices by `match.toLowerCase().includes(trimmedLowerQuery)`
/// while preserving choice order. A group heading is emitted before the first visible row of a
/// non-empty group; an empty or missing group resets grouping (matching the JS `group` variable).
/// The empty-state paragraph is omitted while `loading` (the async mainline refresh is pending).
pub fn picker_listing(
    choices: &[PickerChoice],
    query: &str,
    loading: bool,
    trees: bool,
    hg: bool,
) -> PickerListing {
    let q = query.trim().to_lowercase();
    let mut rows = Vec::new();
    let mut group: Option<&str> = None;
    for (index, item) in choices.iter().enumerate() {
        if !item.match_text.to_lowercase().contains(&q) {
            continue;
        }
        let item_group = item.group.as_deref();
        if let Some(name) = item_group {
            if !name.is_empty() && Some(name) != group {
                rows.push(PickerRow::Group(name.to_string()));
            }
        }
        group = item_group;
        rows.push(PickerRow::Item(index));
    }
    let empty = if rows.is_empty() && !loading { Some(picker_empty(trees, hg, &q)) } else { None };
    PickerListing { rows, empty }
}

/// Where focus should return after `update(rows, pending)` redraws the list: the first visible
/// item button whose `title` matches the previously focused row title, otherwise the search field.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum PickerFocus {
    None,
    Search,
    Item(usize),
}

/// Focused element inside the list. `option_title` is the first button title of the enclosing
/// `.checkout-option` row (shortcut buttons report their own title, but the option title wins);
/// `title` is the focused element's own `title` property. An element without a title has `""`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PickerActive<'a> {
    pub title: &'a str,
    pub option_title: Option<&'a str>,
}

/// Focus preservation across picker redraws: only an element inside the list (Some active) is
/// re-focused; a missing match falls back to the search input. An active element outside the list
/// leaves focus where it is (`None`).
pub fn picker_restore_focus(
    listing: &PickerListing,
    choices: &[PickerChoice],
    active: Option<PickerActive<'_>>,
) -> PickerFocus {
    let Some(active) = active else {
        return PickerFocus::None;
    };
    let focused = active.option_title.unwrap_or(active.title);
    for row in &listing.rows {
        if let PickerRow::Item(index) = row {
            if choices.get(*index).is_some_and(|choice| choice.title == focused) {
                return PickerFocus::Item(*index);
            }
        }
    }
    PickerFocus::Search
}

/// Geometry of the popup placement step in `picker(...)`: the anchor rect, popup size and viewport.
#[derive(Debug, Clone, PartialEq)]
pub struct PickerGeometry {
    pub box_left: f64,
    pub box_top: f64,
    pub box_right: f64,
    pub box_bottom: f64,
    pub popup_width: f64,
    pub popup_height: f64,
    pub inner_width: f64,
    pub inner_height: f64,
    pub has_footer: bool,
}

#[derive(Debug, Clone, PartialEq)]
pub struct PickerPlacement {
    pub below: bool,
    pub below_room: f64,
    pub above_room: f64,
    pub left: f64,
    pub top: f64,
}

fn js_min(a: f64, b: f64) -> f64 {
    if a.is_nan() || b.is_nan() {
        f64::NAN
    } else if a < b {
        a
    } else {
        b
    }
}

fn js_max(a: f64, b: f64) -> f64 {
    if a.is_nan() || b.is_nan() {
        f64::NAN
    } else if a > b {
        a
    } else {
        b
    }
}

/// `below`, `left` and `top` formulas from `picker(...)`. A footer menu (mainline targets) opens
/// on the side with more room even when the popup height would fit below.
pub fn picker_placement(geometry: &PickerGeometry) -> PickerPlacement {
    let below_room = geometry.inner_height - geometry.box_bottom - PICKER_ANCHOR_GAP;
    let above_room = geometry.box_top - PICKER_ANCHOR_GAP;
    let below = below_room >= above_room
        || (!geometry.has_footer && below_room >= geometry.popup_height);
    let left = js_min(
        js_max(geometry.box_right - geometry.popup_width, PICKER_EDGE_GAP),
        geometry.inner_width - geometry.popup_width - PICKER_EDGE_GAP,
    );
    let top = if below {
        geometry.box_bottom + PICKER_OPEN_GAP
    } else {
        js_max(geometry.box_top - geometry.popup_height - PICKER_OPEN_GAP, PICKER_EDGE_GAP)
    };
    PickerPlacement { below, below_room, above_room, left, top }
}

/// `fit()` in `picker(...)`: max list height from the chosen side's room minus popup chrome,
/// clamped to `[0, 320]` (NaN stays NaN, as JS `Math.max`/`Math.min` propagate it).
pub fn picker_list_max_height(
    below: bool,
    below_room: f64,
    above_room: f64,
    chrome: f64,
) -> f64 {
    let room = if below { below_room } else { above_room };
    let available = room - chrome;
    if available.is_nan() {
        return f64::NAN;
    }
    let clamped = if available < PICKER_MAX_LIST_HEIGHT { available } else { PICKER_MAX_LIST_HEIGHT };
    if clamped > 0.0 {
        clamped
    } else {
        0.0
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn choices() -> Vec<PickerChoice> {
        let mut a = PickerChoice::new("Bookmark A", "alpha");
        a.group = Some("Bookmarks".into());
        let mut b = PickerChoice::new("Branch B", "beta");
        b.group = Some("Branches".into());
        let mut c = PickerChoice::new("Bookmark C", "gamma");
        c.group = Some("Bookmarks".into());
        let d = PickerChoice::new("Loose", "delta");
        vec![a, b, c, d]
    }

    #[test]
    fn menu_classes_and_aria_labels_cover_footer_targets_and_titles() {
        assert_eq!(picker_menu_classes(true, false, false), "pop checkout-menu worktrees-menu");
        assert_eq!(
            picker_menu_classes(false, true, false),
            "pop checkout-menu branches-menu targets-menu"
        );
        assert_eq!(
            picker_menu_classes(false, true, true),
            "pop checkout-menu branches-menu"
        );
        assert_eq!(
            picker_menu_classes(true, true, true),
            "pop checkout-menu worktrees-menu"
        );
        assert_eq!(picker_menu_aria_label(true, false, None), "Choose a worktree");
        assert_eq!(picker_menu_aria_label(false, true, None), "Branches and bookmarks");
        assert_eq!(picker_menu_aria_label(false, false, None), "Branches");
        assert_eq!(picker_menu_aria_label(false, false, Some("Custom")), "Custom");
        assert_eq!(picker_menu_aria_label(true, true, Some("")), "Choose a worktree");
    }

    #[test]
    fn placeholder_and_empty_text_cover_trees_hg_and_comparison() {
        assert_eq!(picker_placeholder(false, false, false), "Search branches");
        assert_eq!(picker_placeholder(false, true, false), "Search branches or bookmarks");
        assert_eq!(picker_placeholder(true, false, false), "Search worktrees");
        assert_eq!(picker_placeholder(false, true, true), "Search other branches and bookmarks");
        assert_eq!(picker_placeholder(true, false, true), "Search other branches");
        assert_eq!(picker_empty(true, false, ""), "No other worktrees");
        assert_eq!(picker_empty(true, false, " x "), "No worktrees match");
        assert_eq!(picker_empty(false, true, ""), "No other branches or bookmarks");
        assert_eq!(picker_empty(false, true, "x"), "No branches or bookmarks match");
        assert_eq!(picker_empty(false, false, ""), "No other branches");
        assert_eq!(picker_empty(false, false, "x"), "No branches match");
    }

    #[test]
    fn listing_filters_case_insensitively_and_reemits_group_headings() {
        let choices = choices();
        let all = picker_listing(&choices, "  ", false, false, true);
        assert_eq!(
            all.rows,
            vec![
                PickerRow::Group("Bookmarks".into()),
                PickerRow::Item(0),
                PickerRow::Group("Branches".into()),
                PickerRow::Item(1),
                PickerRow::Group("Bookmarks".into()),
                PickerRow::Item(2),
                PickerRow::Item(3),
            ]
        );
        assert_eq!(all.empty, None);
        let marked = picker_listing(&choices, " A ", false, false, true);
        assert_eq!(
            marked.rows,
            vec![
                PickerRow::Group("Bookmarks".into()),
                PickerRow::Item(0),
                PickerRow::Group("Branches".into()),
                PickerRow::Item(1),
                PickerRow::Group("Bookmarks".into()),
                PickerRow::Item(2),
                PickerRow::Item(3),
            ]
        );
        let none = picker_listing(&choices, "zzz", false, false, false);
        assert!(none.rows.is_empty());
        assert_eq!(none.empty, Some("No branches match"));
        let pending = picker_listing(&choices, "zzz", true, false, false);
        assert!(pending.rows.is_empty());
        assert_eq!(pending.empty, None);
        let no_query = picker_listing(&choices, "", false, false, false);
        assert_eq!(no_query.empty, None);
    }

    #[test]
    fn focus_restore_matches_option_title_then_falls_back_to_search() {
        let choices = choices();
        let listing = picker_listing(&choices, "a", false, false, true);
        assert_eq!(picker_restore_focus(&listing, &choices, None), PickerFocus::None);
        let direct = PickerActive { title: "Bookmark C", option_title: None };
        assert_eq!(picker_restore_focus(&listing, &choices, Some(direct)), PickerFocus::Item(2));
        let shortcut = PickerActive { title: "Copy", option_title: Some("Branch B") };
        assert_eq!(picker_restore_focus(&listing, &choices, Some(shortcut)), PickerFocus::Item(1));
        let filtered = PickerActive { title: "Branch B", option_title: None };
        let no_match = picker_restore_focus(
            &picker_listing(&choices, "alph", false, false, true),
            &choices,
            Some(filtered),
        );
        assert_eq!(no_match, PickerFocus::Search);
        let same_title = PickerActive { title: "", option_title: None };
        assert_eq!(picker_restore_focus(&listing, &choices, Some(same_title)), PickerFocus::Search);
    }

    #[test]
    fn placement_prefers_room_and_footer_changes_side_choice() {
        let geometry = PickerGeometry {
            box_left: 100.0,
            box_top: 700.0,
            box_right: 180.0,
            box_bottom: 730.0,
            popup_width: 260.0,
            popup_height: 200.0,
            inner_width: 800.0,
            inner_height: 800.0,
            has_footer: false,
        };
        let placement = picker_placement(&geometry);
        assert!(!placement.below);
        assert_eq!(placement.below_room, 54.0);
        assert_eq!(placement.above_room, 684.0);
        // below_room < above_room; without a footer, the popup does not fit below either.
        assert_eq!(placement.left, 8.0);
        assert_eq!(placement.top, 494.0);

        let top_geometry = PickerGeometry { box_top: 100.0, box_bottom: 130.0, ..geometry.clone() };
        let top_placement = picker_placement(&top_geometry);
        assert!(top_placement.below);
        assert_eq!(top_placement.top, 136.0);
        assert_eq!(top_placement.left, 8.0);
        let right_geometry = PickerGeometry { box_right: 850.0, ..top_geometry };
        assert_eq!(picker_placement(&right_geometry).left, 532.0);

        let fitting = PickerGeometry {
            box_top: 300.0,
            box_bottom: 600.0,
            popup_height: 150.0,
            ..geometry
        };
        // Without a footer, a popup that fits below opens below even with more room above.
        assert!(picker_placement(&fitting).below);
        let footer = PickerGeometry { has_footer: true, ..fitting };
        let footer_placement = picker_placement(&footer);
        assert!(!footer_placement.below);
        assert_eq!(footer_placement.top, 144.0);
    }

    #[test]
    fn list_max_height_clamps_and_propagates_nan() {
        assert_eq!(picker_list_max_height(true, 600.0, 100.0, 50.0), 320.0);
        assert_eq!(picker_list_max_height(false, 600.0, 100.0, 50.0), 50.0);
        assert_eq!(picker_list_max_height(true, 40.0, 100.0, 80.0), 0.0);
        assert!(picker_list_max_height(true, f64::NAN, 100.0, 50.0).is_nan());
    }
}
