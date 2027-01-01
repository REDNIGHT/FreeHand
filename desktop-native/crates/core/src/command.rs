//! Slash commands, command tokens and composer input classification — mirrors `web/command-chips.js`.

use serde::{Deserialize, Serialize};
use serde_json::Value;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct CommandToken {
    pub name: String,
    pub kind: String,
    pub start: usize,
    pub end: usize,
}

/// Attributes painted on a draft mark chip. Quote chips become a clickable
/// `span[role=button][aria-expanded=false]` (no `title`); command chips keep their plain text and
/// expose the command kind only through the chip class/title tooltip model.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CommandMarkAttributes {
    pub title: Option<String>,
    pub role: Option<&'static str>,
    pub aria_expanded: Option<bool>,
    pub tab_index: Option<i32>,
    pub clickable: bool,
}

/// Quote/reference chip: no native title (the old `mark.title = token.raw` is gone), keyboard
/// focusable button whose expanded state reflects the open detail popover.
pub fn quote_mark_attributes(expanded: bool) -> CommandMarkAttributes {
    CommandMarkAttributes {
        title: None,
        role: Some("button"),
        aria_expanded: Some(expanded),
        tab_index: Some(0),
        clickable: true,
    }
}

/// Command/skill chip: non-interactive text token, no title on the marks-layer chip.
pub fn command_mark_attributes(_kind: &str) -> CommandMarkAttributes {
    CommandMarkAttributes {
        title: None,
        role: None,
        aria_expanded: None,
        tab_index: None,
        clickable: false,
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum InputKind {
    Message,
    Shell { command: String, share: bool },
    Command { name: String, text: String },
}

/// Hide inline code and fenced code with spaces, keeping offsets identical (`commandProse`).
pub fn command_prose(text: &str) -> String {
    if !text.contains('`') && !text.contains("~~~") {
        return text.to_string();
    }
    let mut fence = String::new();
    let mut ticks = String::new();
    let mut lines = Vec::new();
    for line in text.split('\n') {
        if !fence.is_empty() {
            let marker = line.trim();
            if marker.starts_with(&fence) && marker.replace(fence.chars().next().unwrap(), "").is_empty() {
                fence.clear();
            }
            lines.push(" ".repeat(line.len()));
            continue;
        }
        if let Some(opener) = fence_opener(line) {
            fence = opener;
            ticks.clear();
            lines.push(" ".repeat(line.len()));
            continue;
        }
        let mut out = String::new();
        for (index, part) in split_ticks(line).into_iter().enumerate() {
            if index % 2 == 1 {
                if ticks == part {
                    ticks.clear();
                } else if ticks.is_empty() {
                    ticks = part.clone();
                }
                out.push_str(&part);
            } else if ticks.is_empty() {
                out.push_str(&part);
            } else {
                out.push_str(&" ".repeat(part.len()));
            }
        }
        lines.push(out);
    }
    lines.join("\n")
}

fn fence_opener(line: &str) -> Option<String> {
    let trimmed = line.trim_start();
    let mut chars = trimmed.chars();
    let first = chars.next()?;
    if first != '`' && first != '~' {
        return None;
    }
    let count = trimmed.chars().take_while(|c| *c == first).count();
    if count < 3 {
        return None;
    }
    Some(trimmed.chars().take(count).collect())
}

fn split_ticks(line: &str) -> Vec<String> {
    let mut parts = Vec::new();
    let mut current = String::new();
    let mut i = 0;
    let bytes = line.as_bytes();
    while i < bytes.len() {
        if bytes[i] == b'`' {
            if !current.is_empty() {
                parts.push(std::mem::take(&mut current));
            }
            let mut j = i;
            while j < bytes.len() && bytes[j] == b'`' {
                j += 1;
            }
            parts.push(line[i..j].to_string());
            i = j;
        } else {
            let ch = line[i..].chars().next().unwrap();
            current.push(ch);
            i += ch.len_utf8();
        }
    }
    if !current.is_empty() {
        parts.push(current);
    }
    parts
}

fn is_name_start(byte: u8) -> bool {
    byte.is_ascii_alphanumeric()
}

fn is_name_char(byte: u8) -> bool {
    byte.is_ascii_alphanumeric() || byte == b'_' || byte == b'-'
}

/// Match command tokens `/(name)` or `//skill` outside code; names are lower-cased.
pub fn command_tokens(text: &str, kinds: &[(String, String)]) -> Vec<CommandToken> {
    let prose = command_prose(text);
    let bytes = prose.as_bytes();
    let lower = prose.to_ascii_lowercase();
    let mut tokens = Vec::new();
    let mut i = 0;
    while i < bytes.len() {
        let at_boundary = i == 0 || bytes[i - 1].is_ascii_whitespace();
        if !at_boundary || bytes[i] != b'/' {
            i += 1;
            continue;
        }
        // Prefix form: `//...` (network skills and `/ns/cmd`).
        let mut j = i + 1;
        let double = j < bytes.len() && bytes[j] == b'/';
        if double {
            j += 1;
            if j < bytes.len() && bytes[j] == b'/' {
                j += 1;
            }
        }
        let name_start = j;
        if double {
            // Optional `namespace/`
            let mut k = j;
            while k < bytes.len() && is_name_char(bytes[k]) {
                k += 1;
            }
            if k < bytes.len() && bytes[k] == b'/' && k > j {
                j = k + 1;
                while j < bytes.len() && is_name_char(bytes[j]) {
                    j += 1;
                }
            } else {
                j = k;
            }
        } else {
            while j < bytes.len() && is_name_char(bytes[j]) {
                j += 1;
            }
        }
        let max_len = if double { 40 } else { 41 };
        if j > name_start
            && (is_name_start(bytes[name_start]) || double)
            && j - name_start <= max_len
            && (j == bytes.len() || bytes[j].is_ascii_whitespace())
        {
            let name = lower[i + 1..j].to_string();
            if let Some((_, kind)) = kinds.iter().find(|(n, _)| n.eq_ignore_ascii_case(&name)) {
                tokens.push(CommandToken {
                    name,
                    kind: kind.clone(),
                    start: i,
                    end: j,
                });
            }
            i = j;
        } else {
            i += 1;
        }
    }
    tokens
}

/// Tokens a draft would run (`draftCommands`): skips shell prefixes, and hides builtin `/wait`
/// unless it is the whole first token.
pub fn draft_commands(text: &str, commands: &[Value], net_skills: &[String]) -> Vec<CommandToken> {
    if !text.contains('/') || text.trim_start().starts_with('!') {
        return Vec::new();
    }
    let mut kinds: Vec<(String, String)> = commands
        .iter()
        .filter_map(|command| {
            let name = command.get("name")?.as_str()?.to_string();
            let kind = command.get("kind")?.as_str()?.to_string();
            Some((name, kind))
        })
        .collect();
    if text.contains("//") {
        for skill in net_skills {
            kinds.push((format!("/{}", skill.to_lowercase()), "skill".into()));
        }
    }
    command_tokens(text, &kinds)
        .into_iter()
        .filter(|token| !(token.name == "wait" && token.kind == "builtin" && token.start == 0))
        .collect()
}

/// Replace quoted ranges with `x` without changing offsets (`maskQuotes`).
pub fn mask_quotes(text: &str, quotes: &[(usize, usize)]) -> String {
    let mut masked = String::new();
    let mut offset = 0;
    for (start, end) in quotes {
        if *start < offset || *end > text.len() || start > end {
            continue;
        }
        masked.push_str(&text[offset..*start]);
        masked.push_str(&"x".repeat(end - start));
        offset = *end;
    }
    masked.push_str(&text[offset..]);
    masked
}

/// Classify composer text the way `send()` dispatches it before any HTTP request.
pub fn classify_input(text: &str, commands: &[String]) -> InputKind {
    let trimmed = text.trim();
    if let Some(rest) = trimmed.strip_prefix("!!") {
        return InputKind::Shell {
            command: rest.trim().to_string(),
            share: false,
        };
    }
    if let Some(rest) = trimmed.strip_prefix('!') {
        return InputKind::Shell {
            command: rest.trim().to_string(),
            share: true,
        };
    }
    if trimmed.starts_with('/') {
        let name = trimmed
            .split_whitespace()
            .next()
            .unwrap_or("")
            .to_lowercase();
        if commands.iter().any(|command| command.eq_ignore_ascii_case(&name)) {
            return InputKind::Command {
                name,
                text: trimmed.to_string(),
            };
        }
    }
    InputKind::Message
}

/// Static English captions for built-in slash commands (`command-chips.js::commandNames`).
/// The display layer translates these keys with the UI catalog.
pub const COMMAND_NAMES: &[(&str, &str)] = &[
    ("/new", "New conversation"),
    ("/model", "Model"),
    ("/effort", "Reasoning"),
    ("/diff", "Changes"),
    ("/undo", "Undo"),
    ("/rewind", "Rewind"),
    ("/context", "Context"),
    ("/rename", "Rename"),
    ("/export", "Export"),
    ("/copy", "Copy"),
    ("/pin", "Pin"),
    ("/archive", "Archive"),
    ("/mcp", "MCP"),
    ("/skills", "Skills"),
    ("/add-dir", "Add a folder"),
    ("/remove-dir", "Remove folder"),
    ("/login", "Sign in"),
    ("/settings", "Settings"),
    ("/help", "Help"),
    ("/acceptance", "Acceptance testing"),
    ("/architecture", "Architecture"),
    ("/cleanup", "Cleanup"),
    ("/commit", "Commit"),
    ("/compare", "Compare"),
    ("/debug", "Debugging"),
    ("/dispatch", "Task dispatch"),
    ("/docs", "Documentation"),
    ("/explore", "Project exploration"),
    ("/handoff", "Handoff"),
    ("/impact", "Impact analysis"),
    ("/init", "Initialization"),
    ("/investigate", "Technical investigation"),
    ("/logic-review", "Logic review"),
    ("/merge", "Merge"),
    ("/optimize", "Performance optimization"),
    ("/plan", "Plan"),
    ("/qa", "Quality assurance"),
    ("/refactor", "Refactoring"),
    ("/regression", "Regression check"),
    ("/release-check", "Release check"),
    ("/review", "Code review"),
    ("/simple-design", "Simple design"),
    ("/simplify", "Code simplification"),
    ("/tdd", "Test-driven development"),
    ("/test", "Testing"),
    ("/test-review", "Test review"),
    ("/ui-polish", "UI polish"),
    ("/verify", "Verification"),
    ("/wait", "Wait"),
    ("/worktree", "Worktree"),
];

pub fn command_name(key: &str) -> Option<&'static str> {
    COMMAND_NAMES
        .iter()
        .find(|(name, _)| *name == key)
        .map(|(_, label)| *label)
}

/// Pure view model for `command-chips.js::commandDetail`: built-in commands with a known caption
/// prepend that caption plus `": "`; non-built-ins mark the detail as `raw`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CommandDetail {
    pub command_name: Option<&'static str>,
    pub description: String,
    pub raw: bool,
}

pub fn command_detail(key: &str, description: &str, builtin: bool) -> CommandDetail {
    CommandDetail {
        command_name: if builtin { command_name(key) } else { None },
        description: description.to_string(),
        raw: !builtin,
    }
}

/// `commandMenuHeader(menu, prefix, refresh)` label, or `None` when there is no prefix.
pub fn command_menu_header(prefix: &str, empty: bool) -> Option<&'static str> {
    if prefix.is_empty() {
        None
    } else if empty {
        Some("No matches")
    } else if prefix == "//" {
        Some("Network skills")
    } else {
        Some("Commands · Skills")
    }
}

/// Slash token at the caret (`app.js::suggest` regex), including whether this is the first word
/// and whether it is a `//` network-skill query.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SlashQuery {
    pub word: String,
    pub start: usize,
    pub first: bool,
    pub network: bool,
}

fn slash_name_char(ch: char) -> bool {
    ch.is_ascii_alphanumeric() || ch == '_' || ch == '-'
}

fn slash_name(text: &str) -> bool {
    text.chars().all(slash_name_char)
}

/// Match `(?<!\S)\/(?:\/(?:[\w-]+\/)?)?[\w-]*$` in the prose part of the text before the caret.
pub fn slash_query(before: &str) -> Option<SlashQuery> {
    if before.trim_start().starts_with('!') {
        return None;
    }
    let start = before
        .char_indices()
        .rev()
        .find(|(_, ch)| ch.is_whitespace())
        .map(|(index, ch)| index + ch.len_utf8())
        .unwrap_or(0);
    let candidate = &before[start..];
    if !candidate.starts_with('/') {
        return None;
    }
    let rest = &candidate[1..];
    let (network, rest) = match rest.strip_prefix('/') {
        Some(rest) => (true, rest),
        None => (false, rest),
    };
    if network {
        if let Some((namespace, name)) = rest.split_once('/') {
            if namespace.is_empty() || !slash_name(namespace) || !slash_name(name) {
                return None;
            }
        } else if !slash_name(rest) {
            return None;
        }
    } else if !slash_name(rest) {
        return None;
    }
    if !command_prose(before).ends_with(candidate) {
        return None;
    }
    Some(SlashQuery {
        word: candidate.to_ascii_lowercase(),
        start,
        first: start == 0,
        network,
    })
}

/// One slash-command popup entry. `app.js::suggest` carries `kind` through for command detail
/// rendering (`builtin` commands show their localized name; skills keep their raw description).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CommandSuggestionItem {
    pub key: String,
    pub detail: String,
    pub kind: String,
    pub message: bool,
}

/// Items shown for a slash query: command entries from `view.commands` / `//` network skills,
/// skipping the builtin `/wait` entry after the first word. Both carry the server `kind`.
pub fn slash_suggestions(
    query: &SlashQuery,
    commands: &[Value],
    network_commands: &[Value],
) -> Vec<CommandSuggestionItem> {
    let source = if query.network { network_commands } else { commands };
    let mut items = Vec::new();
    for command in source {
        let Some(name) = command.get("name").and_then(Value::as_str) else { continue };
        let kind = command
            .get("kind")
            .and_then(Value::as_str)
            .unwrap_or(if query.network { "skill" } else { "" })
            .to_string();
        if !query.first && !query.network && name == "wait" && kind == "builtin" {
            continue;
        }
        let key = format!("{}{}", if query.network { "//" } else { "/" }, name);
        let tail = if query.network {
            name.split('/').next_back().unwrap_or(name)
        } else {
            name
        };
        let matches = key.to_ascii_lowercase().starts_with(&query.word)
            || (query.network && query.word.len() >= 2
                && tail.to_ascii_lowercase().starts_with(&query.word[2..]));
        if !matches {
            continue;
        }
        items.push(CommandSuggestionItem {
            key,
            detail: command
                .get("description")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string(),
            kind,
            message: true,
        });
    }
    items
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn command_names_detail_and_menu_header() {
        assert_eq!(command_name("/test-review"), Some("Test review"));
        assert_eq!(command_name("/nope"), None);
        let detail = command_detail("/regression", "Check regressions", true);
        assert_eq!(detail.command_name, Some("Regression check"));
        assert_eq!(detail.description, "Check regressions");
        assert!(!detail.raw);
        let skill = command_detail("/pdf", "Read PDFs", false);
        assert_eq!(skill.command_name, None);
        assert!(skill.raw);
        assert_eq!(command_menu_header("", false), None);
        assert_eq!(command_menu_header("/", true), Some("No matches"));
        assert_eq!(command_menu_header("//", false), Some("Network skills"));
        assert_eq!(command_menu_header("/", false), Some("Commands · Skills"));
    }

    #[test]
    fn slash_query_and_suggestions_keep_command_kind() {
        let query = slash_query("/pl").unwrap();
        assert_eq!(query.word, "/pl");
        assert_eq!(query.start, 0);
        assert!(query.first && !query.network);
        let commands = vec![
            json!({"name": "plan", "kind": "builtin", "description": "Make a plan"}),
            json!({"name": "pdf", "kind": "skill", "description": "Read PDFs"}),
            json!({"name": "wait", "kind": "builtin", "description": "Wait"}),
        ];
        let items = slash_suggestions(&query, &commands, &[]);
        assert_eq!(items.len(), 1);
        assert_eq!(items[0].key, "/plan");
        assert_eq!(items[0].kind, "builtin");
        assert!(items[0].message);

        // Builtin wait is only offered as the first word; kind is preserved for skills too.
        let wait = slash_query("please /w").unwrap();
        assert!(!wait.first);
        assert!(slash_suggestions(&wait, &commands, &[]).is_empty());
        let first_wait = slash_query("/wa").unwrap();
        assert_eq!(slash_suggestions(&first_wait, &commands, &[])[0].kind, "builtin");

        let network = slash_query("//ns/pdf").unwrap();
        assert!(network.network);
        let net_skills = vec![json!({"name": "ns/pdf", "kind": "skill", "description": "PDF tools"})];
        let items = slash_suggestions(&network, &commands, &net_skills);
        assert_eq!(items.len(), 1);
        assert_eq!(items[0].key, "//ns/pdf");
        assert_eq!(items[0].kind, "skill");
        let tail = slash_query("//pdf").unwrap();
        assert_eq!(slash_suggestions(&tail, &commands, &net_skills)[0].key, "//ns/pdf");

        // Inline code, shell prefixes and mid-word slashes are not command queries.
        assert!(slash_query("run `/pl`").is_none());
        assert!(slash_query("!ls /p").is_none());
        assert!(slash_query("x/pl").is_none());
    }

    #[test]
    fn prose_masks_code_without_moving_offsets() {
        let text = "run `/not` and\n```\n/cmd\n```\n/cmd";
        let prose = command_prose(text);
        assert_eq!(prose.len(), text.len());
        assert!(!prose.contains("/not"));
        assert!(prose.ends_with("/cmd"));
    }

    #[test]
    fn tokens_find_builtin_and_skill_commands() {
        let kinds = vec![
            ("plan".to_string(), "builtin".to_string()),
            ("/pdf".to_string(), "skill".to_string()),
        ];
        let tokens = command_tokens("please /plan then //pdf and `x /plan`", &kinds);
        assert_eq!(tokens.len(), 2);
        assert_eq!(tokens[0].name, "plan");
        assert_eq!(tokens[1].kind, "skill");
        let draft = draft_commands(
            "/plan x",
            &[json!({"name": "plan", "kind": "builtin"}), json!({"name": "/pdf", "kind": "skill"})],
            &["pdf".into()],
        );
        assert_eq!(draft.len(), 1);
        // A builtin trim entry supplied by an old service is no longer special-cased away.
        let old = draft_commands(
            "/trim",
            &[json!({"name": "trim", "kind": "builtin"})],
            &[],
        );
        assert_eq!(old[0].name, "trim");
    }

    #[test]
    fn classifies_shell_and_commands() {
        let commands = vec!["/plan".to_string()];
        assert_eq!(
            classify_input("! ls -la", &commands),
            InputKind::Shell {
                command: "ls -la".into(),
                share: true
            }
        );
        assert_eq!(
            classify_input("!! ls", &commands),
            InputKind::Shell {
                command: "ls".into(),
                share: false
            }
        );
        assert!(matches!(classify_input("/plan now", &commands), InputKind::Command { .. }));
        assert_eq!(classify_input("/nope", &commands), InputKind::Message);
        // Builtin /trim no longer exists: it is an ordinary unknown slash message.
        assert_eq!(classify_input("/trim", &commands), InputKind::Message);
        assert_eq!(classify_input("/TRIM now", &commands), InputKind::Message);
        assert_eq!(classify_input("确认裁剪", &commands), InputKind::Message);
        assert_eq!(classify_input("取消裁剪", &commands), InputKind::Message);
        assert_eq!(command_name("/trim"), None);
    }

    #[test]
    fn mask_quotes_keeps_length() {
        assert_eq!(mask_quotes("hello /plan", &[(6, 11)]), "hello xxxxx");
    }

    #[test]
    fn mark_attributes_drop_title_and_make_quotes_clickable() {
        let quote = quote_mark_attributes(false);
        assert_eq!(quote.title, None);
        assert_eq!(quote.role, Some("button"));
        assert_eq!(quote.aria_expanded, Some(false));
        assert_eq!(quote.tab_index, Some(0));
        assert!(quote.clickable);
        assert_eq!(quote_mark_attributes(true).aria_expanded, Some(true));
        let command = command_mark_attributes("skill");
        assert_eq!(command.title, None);
        assert_eq!(command.role, None);
        assert!(!command.clickable);
    }
}
