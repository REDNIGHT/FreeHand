//! Markdown helpers beyond block/inline parsing: HTML escaping, web links, file kinds, inline math spans,
//! lightweight highlighters, code block markup and unified diff row models (`web/md.js`).

use serde::{Deserialize, Serialize};

pub fn esc(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    for ch in text.chars() {
        match ch {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' => out.push_str("&quot;"),
            '\'' => out.push_str("&#39;"),
            _ => out.push(ch),
        }
    }
    out
}

const PRIVATE_SUFFIXES: [&str; 18] = [
    "localhost", "local", "localdomain", "home.arpa", "arpa", "ts.net", "alt", "corp", "example", "home", "internal",
    "intranet", "invalid", "lan", "onion", "private", "test", "local",
];
const BRAND_HOSTS: [(&str, &str); 9] = [
    ("github.com", "github"),
    ("githubusercontent.com", "github"),
    ("ghe.com", "github"),
    ("gitlab.com", "gitlab"),
    ("bitbucket.org", "bitbucket"),
    ("codeberg.org", "codeberg"),
    ("gitea.com", "gitea"),
    ("gitee.com", "gitee"),
    ("sr.ht", "sourcehut"),
];

/// `publicHost(href)`: only public DNS hostnames get favicons; IPs and private names return None.
pub fn public_host(href: &str) -> Option<String> {
    let rest = href
        .strip_prefix("https://")
        .or_else(|| href.strip_prefix("http://"))?;
    let authority = rest.split(['/', '?', '#']).next().unwrap_or("");
    let hostport = authority.rsplit_once('@').map(|(_, h)| h).unwrap_or(authority);
    let host = if let Some(end) = hostport.rfind(']') {
        &hostport[..=end]
    } else {
        hostport.split(':').next().unwrap_or("")
    }
    .to_lowercase();
    let host = host.trim_end_matches('.');
    if !host.contains('.') || host.contains(':') || host.contains("..") {
        return None;
    }
    if host.chars().all(|c| c.is_ascii_digit() || c == '.') {
        return None;
    }
    if !host.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '.' || c == '-') {
        return None;
    }
    let labels: Vec<&str> = host.split('.').collect();
    let last = *labels.last().unwrap_or(&"");
    if !last.is_empty() && (last.chars().all(|c| c.is_ascii_digit()) || last.starts_with("0x")) {
        return None;
    }
    if PRIVATE_SUFFIXES.iter().any(|suffix| host == *suffix || host.ends_with(&format!(".{suffix}"))) {
        return None;
    }
    if labels.iter().any(|l| matches!(*l, "corp" | "internal" | "intranet")) {
        return None;
    }
    Some(host.to_string())
}

pub fn brand_of(host: &str) -> Option<&'static str> {
    BRAND_HOSTS
        .iter()
        .find(|(h, _)| host == *h || host.ends_with(&format!(".{h}")))
        .map(|(_, brand)| *brand)
}

/// `webLink`: anchor markup with icon lead element. `icon_html` is supplied by the renderer.
pub fn web_link(href: &str, text: &str, icon_html: &str) -> String {
    let first = lead_char(text);
    format!(
        "<a class=\"web-link\" href=\"{href}\" target=\"_blank\" rel=\"noopener noreferrer\" title=\"{href}\">\
<span class=\"web-lead\">{icon_html}{}</span>{}</a>",
        esc(first),
        esc(&text[first.len()..])
    )
}

fn lead_char(text: &str) -> &str {
    if text.starts_with("https://") || text.starts_with("http://") {
        return &text[..text.find("//").unwrap_or(0) + 2];
    }
    if text.starts_with('&') {
        if let Some(end) = text.find(';') {
            return &text[..=end];
        }
    }
    match text.chars().next() {
        Some(ch) => &text[..ch.len_utf8()],
        None => "",
    }
}

/// `bareWebLinks` segments: split prose into plain text and bare http(s) links, trimming sentence
/// punctuation and unmatched closing brackets from the destination.
#[derive(Debug, Clone, PartialEq)]
pub struct WebSegment {
    pub text: String,
    pub href: Option<String>,
}

pub fn bare_web_links(source: &str) -> Vec<WebSegment> {
    let mut out = Vec::new();
    let bytes = source.as_bytes();
    let mut i = 0;
    let mut plain_start = 0;
    while i + 4 < bytes.len() {
        let ok_start = i == 0 || !matches!(bytes[i - 1], b'w' | b'/' | b'@' | b'.' | b'+' | b'-')
            || !(bytes[i - 1].is_ascii_alphanumeric());
        let http = source[i..].starts_with("http://") || source[i..].starts_with("https://");
        if ok_start && http {
            let mut end = i;
            for (off, ch) in source[i + 4..].char_indices() {
                let stop = ch.is_whitespace()
                    || matches!(ch, '<' | '>' | '\u{0}'..='\u{3}' | '，' | '。' | '！' | '？' | '；' | '：' | '、' | '“' | '”' | '‘' | '’' | '（' | '）' | '【' | '】' | '《' | '》');
                if stop {
                    break;
                }
                end = i + 4 + off + ch.len_utf8();
            }
            let mut href = &source[i..end];
            loop {
                let trimmed = trim_trailing(href);
                if trimmed.len() == href.len() {
                    break;
                }
                href = trimmed;
            }
            if href.len() > "https://".len() && (href.starts_with("http://") || href.starts_with("https://")) {
                if plain_start < i {
                    out.push(WebSegment { text: source[plain_start..i].to_string(), href: None });
                }
                out.push(WebSegment { text: href.to_string(), href: Some(href.to_string()) });
                i += href.len();
                plain_start = i;
                continue;
            }
            i = end;
            continue;
        }
        i += source[i..].chars().next().map(char::len_utf8).unwrap_or(1);
    }
    if plain_start < source.len() {
        out.push(WebSegment { text: source[plain_start..].to_string(), href: None });
    }
    out
}

fn trim_trailing(href: &str) -> &str {
    let Some(last) = href.chars().last() else { return href };
    if let Some(open) = match last {
        ')' => Some('('),
        ']' => Some('['),
        '}' => Some('{'),
        _ => None,
    } {
        if href.matches(last).count() > href.matches(open).count() {
            return &href[..href.len() - last.len_utf8()];
        }
        return href;
    }
    if matches!(last, '.' | ',' | ';' | ':' | '!' | '?' | '*' | '~') {
        if href.ends_with("&quot;") || href.ends_with("&amp;") || href.ends_with("&lt;") || href.ends_with("&gt;") || href.ends_with("&#39;") {
            return href;
        }
        return &href[..href.len() - last.len_utf8()];
    }
    href
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FileKind {
    Markdown,
    Text,
    Json,
    Image,
    Spreadsheet,
    Pdf,
    Archive,
    Code,
    File,
}

impl FileKind {
    pub fn css_class(self) -> &'static str {
        match self {
            FileKind::Markdown => "markdown",
            FileKind::Text => "text",
            FileKind::Json => "json",
            FileKind::Image => "image",
            FileKind::Spreadsheet => "spreadsheet",
            FileKind::Pdf => "pdf",
            FileKind::Archive => "archive",
            FileKind::Code => "code",
            FileKind::File => "file",
        }
    }
}

pub fn legacy_kind(ext: &str) -> FileKind {
    match ext {
        "md" | "markdown" => FileKind::Markdown,
        "txt" | "log" | "csv" | "tsv" | "rst" => FileKind::Text,
        "json" | "jsonl" => FileKind::Json,
        "png" | "jpg" | "jpeg" | "gif" | "webp" | "svg" | "bmp" | "heic" => FileKind::Image,
        "xls" | "xlsx" | "xlsb" | "ods" | "numbers" => FileKind::Spreadsheet,
        "pdf" => FileKind::Pdf,
        "zip" | "gz" | "tar" | "7z" | "rar" | "bz2" | "xz" => FileKind::Archive,
        "js" | "ts" | "jsx" | "tsx" | "py" | "rb" | "rs" | "go" | "sh" | "c" | "h" | "cpp" | "java" | "swift"
        | "css" | "html" | "xml" | "sql" | "yaml" | "yml" | "toml" | "tex" | "latex" | "sty" | "cls" | "bib" => {
            FileKind::Code
        }
        _ => FileKind::File,
    }
}

pub fn file_name(path: &str) -> String {
    let clean = path.split(['?', '#']).next().unwrap_or(path);
    let clean = clean.trim_end_matches(['/', '\\']);
    clean.rsplit(['/', '\\']).next().unwrap_or(clean).to_string()
}

/// `fileIcon` broad kind for a path.
pub fn file_icon_kind(path: &str) -> FileKind {
    let name = file_name(path).to_lowercase();
    let ext = name.rsplit('.').next().unwrap_or("").to_string();
    legacy_kind(&ext)
}

pub fn lang_of(path: &str) -> &'static str {
    let name = file_name(path).to_lowercase();
    let by_name = match name.as_str() {
        "dockerfile" => Some("dockerfile"),
        "makefile" => Some("make"),
        _ => None,
    };
    by_name.unwrap_or_else(|| match name.rsplit('.').next().unwrap_or("") {
        "py" => "py",
        "js" | "mjs" | "cjs" | "jsx" => "js",
        "ts" | "tsx" => "ts",
        "sh" | "bash" | "zsh" => "sh",
        "rb" => "rb",
        "go" => "go",
        "rs" => "rs",
        "java" => "java",
        "kt" => "kt",
        "c" | "h" => "c",
        "cc" | "cpp" | "hpp" => "cpp",
        "cs" => "cs",
        "swift" => "swift",
        "php" => "php",
        "yaml" | "yml" => "yaml",
        "toml" => "toml",
        "json" | "jsonl" => "json",
        "jsonc" => "jsonc",
        "css" | "scss" => "css",
        "sql" => "sql",
        "lua" => "lua",
        "r" => "r",
        "ini" => "ini",
        "tex" | "latex" | "sty" | "cls" => "latex",
        "bib" => "bibtex",
        "html" | "htm" | "xml" | "svg" => "xml",
        _ => "",
    })
}

/// `fileLabel(key, escapedValue)`: replace `$1` placeholder after translating.
pub fn file_label(label: &str, value: &str) -> String {
    esc(label).replacen("$1", &esc(value), 1)
}

/// `looksLikeMath`.
pub fn looks_like_math(s: &str) -> bool {
    if s.chars().all(|c| c.is_ascii_digit()) && !s.is_empty() {
        return true;
    }
    if s.len() == 1 && s.chars().all(|c| c.is_ascii_alphabetic()) {
        return true;
    }
    let special = s.chars().any(|c| "\\^_=+<>{}|".contains(c));
    let short_name = {
        let letters: String = s.chars().take_while(|c| c.is_ascii_alphabetic()).collect();
        (1..=2).contains(&letters.chars().count()) && s[letters.len()..].chars().all(|c| c == '\'')
    };
    let simple_op = {
        let words: Vec<&str> = s.split_whitespace().collect();
        !words.is_empty() && s.chars().any(|c| matches!(c, '-' | '*' | '/')) && words.len() >= 2
    };
    let plain = {
        let has_letter_or_digit = s.chars().any(|c| c.is_ascii_alphanumeric());
        let has_three_letters = s
            .as_bytes()
            .windows(3)
            .any(|w| w.iter().all(|b| b.is_ascii_alphabetic()));
        let charset = s
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || "'()[],.!:;*/ \t\n\r-".contains(c));
        has_letter_or_digit && !has_three_letters && charset
    };
    let numeric = {
        let t = s.trim();
        !(t.chars().all(|c| c.is_ascii_digit() || c == '.' || c == ',') && t.contains('.'))
    };
    (special || short_name || simple_op || s.chars().any(|c| c.is_ascii_digit()) || plain) && numeric
}

/// `mathSpans`: (start, end) byte offsets of inline math candidates, ignoring code spans.
pub fn math_spans(line: &str) -> Vec<(usize, usize)> {
    let bytes = line.as_bytes();
    let mut masked: Vec<u8> = bytes.to_vec();
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'`' {
            if let Some(rel) = bytes[i + 1..].iter().position(|b| *b == b'`') {
                for byte in &mut masked[i..i + 1 + rel + 1] {
                    if *byte != b'\n' {
                        *byte = b' ';
                    }
                }
                i += rel + 2;
                continue;
            }
        }
        i += 1;
    }
    let text = String::from_utf8_lossy(&masked).to_string();
    let b = text.as_bytes();
    let mut spans = Vec::new();
    let mut at = 0;
    while at < b.len() {
        let start = at;
        let end = if b[at] == b'\\' && at + 1 < b.len() {
            if b[at + 1] == b'(' {
                find_unescaped(&text, at + 2, "\\)").map(|e| e + 2)
            } else if b[at + 1] == b'[' {
                find_unescaped(&text, at + 2, "\\]").map(|e| e + 2)
            } else {
                None
            }
        } else if b[at] == b'$' && at + 1 < b.len() && b[at + 1] == b'$' {
            find_double_dollar(&text, at + 2).map(|e| e + 2)
        } else if b[at] == b'$' {
            let prev_ok = at == 0 || !matches!(b[at - 1], b'\\' | b'$' | b'w');
            let after = b.get(at + 1).copied().unwrap_or(0);
            if prev_ok && !after.is_ascii_whitespace() && after != b'$' {
                find_inline_dollar(&text, at + 1).map(|e| e + 1)
            } else {
                None
            }
        } else {
            None
        };
        if let Some(end) = end {
            if end > start {
                let body = &text[math_body_range(&text, start, end)];
                if looks_like_math(body) || body.contains("\\") {
                    spans.push((start, end));
                    at = end;
                    continue;
                }
            }
        }
        at += text[at..].chars().next().map(char::len_utf8).unwrap_or(1);
    }
    spans
}

fn find_unescaped(text: &str, from: usize, needle: &str) -> Option<usize> {
    let mut idx = from;
    while let Some(rel) = text[idx..].find(needle) {
        let pos = idx + rel;
        // `\(...\)` closer itself starts with a backslash; require the opener escape is odd.
        let mut slashes = 0;
        let mut p = pos;
        while p > 0 && text.as_bytes()[p - 1] == b'\\' {
            slashes += 1;
            p -= 1;
        }
        if slashes % 2 == 1 || needle == "\\]" || needle == "\\)" {
            return Some(pos);
        }
        idx = pos + needle.len();
    }
    None
}

fn find_double_dollar(text: &str, from: usize) -> Option<usize> {
    text[from..].find("$$").map(|p| from + p)
}

fn find_inline_dollar(text: &str, from: usize) -> Option<usize> {
    let bytes = text.as_bytes();
    let mut i = from;
    while i < bytes.len() {
        match bytes[i] {
            b'\n' => return None,
            b'\\' => {
                i += 2;
                continue;
            }
            b'$' => {
                let prev_ok = i > from && !bytes[i - 1].is_ascii_whitespace();
                let next = bytes.get(i + 1).copied().unwrap_or(0);
                let next_ok = !(next.is_ascii_alphanumeric() || next == b'$' || next == b'(' || next == b'{');
                if prev_ok && next_ok {
                    return Some(i);
                }
            }
            _ => {}
        }
        i += 1;
    }
    None
}

fn math_body_range(text: &str, start: usize, end: usize) -> std::ops::Range<usize> {
    let head = text.as_bytes();
    let (lo, hi) = if head[start] == b'\\' {
        (start + 2, end - 2)
    } else if end - start >= 4 && &text[start..start + 2] == "$$" {
        (start + 2, end - 2)
    } else {
        (start + 1, end - 1)
    };
    lo..hi.max(lo)
}

/// Simple keyword/comment/string highlighter emitting `<span class="t-...">` runs.
pub fn highlight(code: &str, lang: &str) -> String {
    let lang = lang.to_lowercase();
    if code.len() > 60_000 || !supported_lang(&lang) {
        return esc(code);
    }
    let comments_hash = matches!(lang.as_str(), "python" | "bash" | "ruby" | "r" | "yaml" | "toml" | "ini" | "make" | "dockerfile");
    let keywords = keywords_for(&lang);
    let mut out = String::new();
    let chars: Vec<char> = code.chars().collect();
    let mut i = 0;
    while i < chars.len() {
        let ch = chars[i];
        if comments_hash && ch == '#' && (i == 0 || chars[i - 1].is_whitespace()) {
            let start = i;
            while i < chars.len() && chars[i] != '\n' {
                i += 1;
            }
            out.push_str(&tint("c", &chars[start..i].iter().collect::<String>()));
            continue;
        }
        if !comments_hash && ch == '/' && i + 1 < chars.len() && chars[i + 1] == '/' && lang != "json" && lang != "css" {
            let start = i;
            while i < chars.len() && chars[i] != '\n' {
                i += 1;
            }
            out.push_str(&tint("c", &chars[start..i].iter().collect::<String>()));
            continue;
        }
        if ch == '"' || ch == '\'' {
            let quote = ch;
            let start = i;
            i += 1;
            while i < chars.len() && chars[i] != quote && chars[i] != '\n' {
                if chars[i] == '\\' && i + 1 < chars.len() {
                    i += 1;
                }
                i += 1;
            }
            if i < chars.len() && chars[i] == quote {
                i += 1;
            }
            out.push_str(&tint("s", &chars[start..i].iter().collect::<String>()));
            continue;
        }
        if ch.is_ascii_digit() && (i == 0 || !(chars[i - 1].is_ascii_alphanumeric() || chars[i - 1] == '_')) {
            let start = i;
            while i < chars.len() && (chars[i].is_ascii_alphanumeric() || chars[i] == '.' || chars[i] == '_') {
                i += 1;
            }
            out.push_str(&tint("n", &chars[start..i].iter().collect::<String>()));
            continue;
        }
        if ch.is_ascii_alphabetic() || ch == '_' || ch == '$' {
            let start = i;
            while i < chars.len() && (chars[i].is_ascii_alphanumeric() || chars[i] == '_' || chars[i] == '$') {
                i += 1;
            }
            let word: String = chars[start..i].iter().collect();
            let probe: String = if matches!(lang.as_str(), "sql" | "yaml") { word.to_lowercase() } else { word.clone() };
            if keywords.iter().any(|k| *k == probe) {
                out.push_str(&tint("k", &word));
            } else {
                out.push_str(&esc(&word));
            }
            continue;
        }
        out.push_str(&esc(&ch.to_string()));
        i += 1;
    }
    out
}

fn supported_lang(lang: &str) -> bool {
    matches!(
        lang,
        "python" | "javascript" | "typescript" | "bash" | "c" | "cpp" | "java" | "csharp" | "go" | "rust" | "ruby"
            | "swift" | "php" | "sql" | "yaml" | "toml" | "ini" | "json" | "jsonc" | "css" | "lua" | "r" | "make"
            | "dockerfile" | "latex" | "bibtex" | "markup"
    )
}

fn keywords_for(lang: &str) -> Vec<&'static str> {
    const PY: &[&str] = &["and", "as", "assert", "async", "await", "break", "class", "continue", "def", "del", "elif", "else", "except", "finally", "for", "from", "global", "if", "import", "in", "is", "lambda", "nonlocal", "not", "or", "pass", "raise", "return", "try", "while", "with", "yield", "True", "False", "None"];
    const JS: &[&str] = &["async", "await", "break", "case", "catch", "class", "const", "continue", "debugger", "default", "delete", "do", "else", "export", "extends", "finally", "for", "from", "function", "get", "if", "import", "in", "instanceof", "let", "new", "of", "return", "set", "static", "super", "switch", "this", "throw", "try", "typeof", "var", "void", "while", "with", "yield", "true", "false", "null", "undefined"];
    const TS: &[&str] = &["abstract", "any", "as", "asserts", "boolean", "constructor", "declare", "enum", "implements", "infer", "interface", "is", "keyof", "module", "namespace", "never", "number", "override", "private", "protected", "public", "readonly", "require", "satisfies", "string", "symbol", "type", "unknown", "using"];
    const BASH: &[&str] = &["if", "then", "else", "elif", "fi", "for", "while", "until", "do", "done", "in", "case", "esac", "function", "select", "time", "coproc", "declare", "local", "export", "readonly", "return", "break", "continue", "source", "alias", "unalias", "unset", "set", "shift", "trap", "eval", "exec"];
    const C: &[&str] = &["auto", "break", "case", "char", "const", "continue", "default", "do", "double", "else", "enum", "extern", "float", "for", "goto", "if", "inline", "int", "long", "register", "restrict", "return", "short", "signed", "sizeof", "static", "struct", "switch", "typedef", "union", "unsigned", "void", "volatile", "while"];
    const CPP: &[&str] = &["alignas", "alignof", "and", "asm", "bool", "catch", "class", "concept", "constexpr", "consteval", "constinit", "decltype", "delete", "explicit", "export", "false", "friend", "mutable", "namespace", "new", "noexcept", "not", "nullptr", "operator", "or", "private", "protected", "public", "requires", "static_assert", "template", "this", "thread_local", "throw", "true", "try", "typename", "using", "virtual", "wchar_t"];
    const GO: &[&str] = &["break", "case", "chan", "const", "continue", "default", "defer", "else", "fallthrough", "for", "func", "go", "goto", "if", "import", "interface", "map", "package", "range", "return", "select", "struct", "switch", "type", "var", "true", "false", "nil", "iota"];
    const RUST: &[&str] = &["as", "async", "await", "break", "const", "continue", "crate", "dyn", "else", "enum", "extern", "false", "fn", "for", "if", "impl", "in", "let", "loop", "match", "mod", "move", "mut", "pub", "ref", "return", "self", "Self", "static", "struct", "super", "trait", "true", "type", "unsafe", "use", "where", "while"];
    const RUBY: &[&str] = &["alias", "and", "begin", "break", "case", "class", "def", "defined", "do", "else", "elsif", "end", "ensure", "false", "for", "if", "in", "module", "next", "nil", "not", "or", "redo", "rescue", "retry", "return", "self", "super", "then", "true", "undef", "unless", "until", "when", "while", "yield"];
    const SQL: &[&str] = &["select", "from", "where", "insert", "into", "values", "update", "set", "delete", "create", "table", "drop", "alter", "join", "left", "right", "inner", "outer", "on", "group", "by", "order", "having", "limit", "offset", "as", "and", "or", "not", "null", "is", "in", "like", "distinct", "union", "all", "case", "when", "then", "else", "end"];
    const YAML: &[&str] = &["true", "false", "null", "yes", "no", "on", "off"];
    match lang {
        "python" => PY.to_vec(),
        "javascript" => JS.to_vec(),
        "typescript" => JS.iter().chain(TS.iter()).copied().collect(),
        "bash" => BASH.to_vec(),
        "c" => C.to_vec(),
        "cpp" => C.iter().chain(CPP.iter()).copied().collect(),
        "go" => GO.to_vec(),
        "rust" => RUST.to_vec(),
        "ruby" => RUBY.to_vec(),
        "sql" => SQL.to_vec(),
        "yaml" => YAML.to_vec(),
        "json" | "jsonc" => vec!["true", "false", "null"],
        "toml" => vec!["true", "false"],
        _ => Vec::new(),
    }
}

fn tint(kind: &str, text: &str) -> String {
    if kind.is_empty() {
        esc(text)
    } else {
        format!("<span class=\"t-{kind}\">{}</span>", esc(text))
    }
}

/// `codeBlock` markup: header bar with copy/wrap buttons; markdown fences get preview/source tabs.
pub fn code_block_html(code: &str, lang: &str, preview_fences: bool, wrap_css: &str, wrap_label: &str, copy_label: &str) -> String {
    let preview = preview_fences && matches!(lang.to_lowercase().as_str(), "md" | "markdown");
    let modes = if preview {
        "<button type=\"button\" data-md-view=\"preview\" aria-pressed=\"true\">Preview</button>\
<button type=\"button\" data-md-view=\"source\" aria-pressed=\"false\">Source</button>"
    } else {
        ""
    };
    let wrap = if preview { "Unwrap lines" } else { wrap_label };
    let copy = if preview { "Copy Markdown" } else { copy_label };
    let rendered = if preview {
        format!("<div class=\"md-preview\"><p>{}</p></div>", esc(code))
    } else {
        String::new()
    };
    format!(
        "<div class=\"code{}\"><div class=\"code-bar\"><span>{}</span><span class=\"code-tools\">{}\
<button type=\"button\" data-wrap title=\"{}\" aria-label=\"{}\" aria-pressed=\"{}\"{}>{}</button>\
<button type=\"button\" data-copy title=\"{}\" aria-label=\"{}\">{}</button></span></div>\
<pre{}><code>{}</code></pre>{}</div>",
        if preview { " wrap" } else { "" },
        esc(lang),
        modes,
        wrap,
        wrap,
        preview,
        if preview { " hidden" } else { "" },
        wrap_css,
        copy,
        copy,
        copy_label,
        if preview { " hidden" } else { "" },
        highlight(code, lang),
        rendered
    )
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct DiffFile {
    pub path: String,
    pub rows: Vec<DiffFileRow>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct DiffFileRow {
    pub kind: String,
    pub line: String,
    pub number: u32,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct DiffPairRow {
    pub removed: Option<DiffFileRow>,
    pub added: Option<DiffFileRow>,
}

/// Parse a unified diff into files and rows with new/old line numbers.
pub fn parse_diff(patch: &str) -> Vec<DiffFile> {
    let mut files: Vec<DiffFile> = Vec::new();
    for line in patch.split('\n') {
        if let Some(rest) = line.strip_prefix("diff --git ") {
            let path = line
                .rsplit(" b/")
                .next()
                .filter(|_| line.contains(" b/"))
                .map(str::to_string)
                .unwrap_or_else(|| rest.to_string());
            files.push(DiffFile { path, rows: Vec::new() });
        } else if let Some(file) = files.last_mut() {
            let skip = line.starts_with("index ")
                || line.starts_with("--- ")
                || line.starts_with("+++ ")
                || line.starts_with("new file")
                || line.starts_with("deleted file")
                || line.starts_with("old mode")
                || line.starts_with("new mode")
                || line.starts_with("similarity");
            if !skip {
                file.rows.push(DiffFileRow { kind: String::new(), line: line.to_string(), number: 0 });
            }
        }
    }
    for file in files.iter_mut() {
        while file.rows.last().map(|r| r.line.is_empty()).unwrap_or(false) {
            file.rows.pop();
        }
        let (mut old_no, mut new_no) = (0u32, 0u32);
        for row in file.rows.iter_mut() {
            if row.line.starts_with("@@") {
                let mut parts = row.line.split(' ');
                let old = parts.nth(1).unwrap_or("");
                let new = parts.next().unwrap_or("");
                old_no = old.trim_start_matches('-').split(',').next().and_then(|v| v.parse().ok()).unwrap_or(0);
                new_no = new.trim_start_matches('+').split(',').next().and_then(|v| v.parse().ok()).unwrap_or(0);
                row.kind = "hunk".into();
            } else if row.line.starts_with('+') {
                row.number = new_no;
                new_no += 1;
                row.kind = "add".into();
            } else if row.line.starts_with('-') {
                row.number = old_no;
                old_no += 1;
                row.kind = "del".into();
            } else if row.line.starts_with(' ') {
                old_no += 1;
                row.number = new_no;
                new_no += 1;
                row.kind = "ctx".into();
            } else {
                row.kind = "ctx".into();
            }
        }
    }
    files
}

/// Side-by-side pairing of removed/added runs for split diff view.
pub fn split_diff_rows(rows: &[DiffFileRow]) -> Vec<DiffPairRow> {
    let mut out = Vec::new();
    let mut i = 0;
    while i < rows.len() {
        let row = &rows[i];
        if row.kind == "del" || row.kind == "add" {
            let mut removed = Vec::new();
            let mut added = Vec::new();
            while i < rows.len() && rows[i].kind == "del" {
                removed.push(rows[i].clone());
                i += 1;
            }
            while i < rows.len() && rows[i].kind == "add" {
                added.push(rows[i].clone());
                i += 1;
            }
            for n in 0..removed.len().max(added.len()) {
                out.push(DiffPairRow {
                    removed: removed.get(n).cloned(),
                    added: added.get(n).cloned(),
                });
            }
        } else if row.kind == "ctx" {
            out.push(DiffPairRow { removed: Some(row.clone()), added: Some(row.clone()) });
            i += 1;
        } else {
            out.push(DiffPairRow { removed: None, added: None });
            i += 1;
        }
    }
    out
}

/// `diffHtml`: render files to the page's details markup.
pub fn diff_html(patch: &str, split: bool) -> String {
    let mut out = String::new();
    for file in parse_diff(patch) {
        let lang = lang_of(&file.path);
        let path = esc(&file.path).replace('/', "/<wbr>");
        let width = file
            .rows
            .iter()
            .map(|r| r.line.chars().skip(1).map(|c| if (c as u32) > 255 { 2 } else { 1 }).sum::<usize>())
            .max()
            .unwrap_or(12)
            + 10;
        let cell = |row: Option<&DiffFileRow>| -> String {
            let Some(row) = row else { return "<div class=\"d-empty\"></div>".into() };
            if row.line.starts_with("Binary files") {
                return "<div class=\"d-note\">Binary file</div>".into();
            }
            let cls = match row.kind.as_str() {
                "hunk" => "d-hunk",
                "add" => "d-add",
                "del" => "d-del",
                _ => "d-ctx",
            };
            let text = if cls == "d-hunk" { row.line.as_str() } else { &row.line[1.min(row.line.len())..] };
            let body = if cls == "d-hunk" {
                esc(text)
            } else if !lang.is_empty() {
                highlight(text, lang)
            } else {
                esc(text)
            };
            let number = if cls == "d-hunk" {
                String::new()
            } else {
                format!(
                    "<span class=\"d-num\" data-line=\"{}\" title=\"{}\" role=\"button\" tabindex=\"-1\">{}</span>",
                    row.number,
                    file_label("Comment on line $1", &row.number.to_string()),
                    row.number
                )
            };
            let sign = match cls {
                "d-add" => "+",
                "d-del" => "−",
                _ => "",
            };
            let body = if body.is_empty() { " " } else { &body };
            format!("<div class=\"{cls}\">{number}<span class=\"d-sign\">{sign}</span><span class=\"d-text\">{body}</span></div>")
        };
        let mut body = String::new();
        if split {
            for pair in split_diff_rows(&file.rows) {
                if pair.removed.is_none() && pair.added.is_none() {
                    // hunk row spans across
                    body.push_str(&cell(file.rows.iter().find(|r| r.kind == "hunk" && r.line == "" )));
                } else if pair.removed == pair.added {
                    let c = cell(pair.removed.as_ref());
                    body.push_str(&format!("<div class=\"d-pair\">{c}{}</div>", cell(pair.added.as_ref())));
                } else {
                    body.push_str(&format!("<div class=\"d-pair\">{}{}</div>", cell(pair.removed.as_ref()), cell(pair.added.as_ref())));
                }
            }
        } else {
            for row in &file.rows {
                body.push_str(&cell(Some(row)));
            }
        }
        out.push_str(&format!(
            "<details class=\"d-file\" data-path=\"{}\" open><summary><span>{}</span></summary>\
<div class=\"d-body{}\" style=\"--split-width:{}ch\">{}</div></details>",
            esc(&file.path),
            path,
            if split { " split" } else { "" },
            width,
            body
        ));
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hosts_and_links() {
        assert_eq!(public_host("https://user@GitHub.com./x").as_deref(), Some("github.com"));
        assert_eq!(public_host("http://127.0.0.1:8080"), None);
        assert_eq!(public_host("https://0x7f.1/"), None);
        assert_eq!(public_host("https://printer.local/"), None);
        assert_eq!(public_host("https://foo.example/"), None);
        assert_eq!(brand_of("gist.github.com"), Some("github"));
        assert_eq!(brand_of("github.io"), None);
        let segs = bare_web_links("see https://example.com/a). and https://b.org/x.");
        assert_eq!(segs.iter().filter(|s| s.href.is_some()).count(), 2);
        assert_eq!(segs[1].href.as_deref(), Some("https://example.com/a"));
        assert_eq!(segs.last().unwrap().text, ".");
        let html = web_link("https://x.test", "https://x.test", "<svg></svg>");
        assert!(html.contains("web-lead") && html.contains("https://"));
    }

    #[test]
    fn math_spans_and_math_detection() {
        assert!(looks_like_math("123"));
        assert!(looks_like_math("x"));
        assert!(looks_like_math("x^2"));
        assert!(!looks_like_math("12.5"));
        assert!(!looks_like_math("hello"));
        let spans = math_spans("a $x^2$ and `$no$` and \\(y=1\\)");
        assert_eq!(spans.len(), 2);
        assert_eq!(&"a $x^2$ and `$no$` and \\(y=1\\)"[spans[0].0..spans[0].1], "$x^2$");
        assert!(math_spans("$5 and $6").is_empty() || math_spans("$5 and 6$").is_empty());
    }

    #[test]
    fn files_highlight_and_diff() {
        assert_eq!(file_icon_kind("/a/b/README.md"), FileKind::Markdown);
        assert_eq!(legacy_kind("zip").css_class(), "archive");
        assert_eq!(lang_of("src/main.rs"), "rs");
        assert_eq!(file_label("Comment on line $1", "12"), "Comment on line 12");
        let hl = highlight("fn main() { let x = \"hi\"; }", "rust");
        assert!(hl.contains("t-k") && hl.contains("t-s"));
        let patch = "diff --git a/a.rs b/a.rs\nindex 1..2\n--- a/a.rs\n+++ b/a.rs\n@@ -1,2 +1,2 @@\n-old\n+new\n ctx\n";
        let files = parse_diff(patch);
        assert_eq!(files[0].path, "a.rs");
        let kinds: Vec<&str> = files[0].rows.iter().map(|r| r.kind.as_str()).collect();
        assert_eq!(kinds, vec!["hunk", "del", "add", "ctx"]);
        assert_eq!(files[0].rows[2].number, 1);
        assert_eq!(files[0].rows[3].number, 2);
        let pairs = split_diff_rows(&files[0].rows);
        assert_eq!(pairs[1].removed.as_ref().unwrap().line, "-old");
        assert_eq!(pairs[1].added.as_ref().unwrap().line, "+new");
        let html = diff_html(patch, true);
        assert!(html.contains("d-file") && html.contains("d-pair"));
        let block = code_block_html("x = 1", "python", false, "<svg></svg>", "Wrap lines", "Copy code");
        assert!(block.contains("t-n") && block.contains("Copy code"));
    }
}
