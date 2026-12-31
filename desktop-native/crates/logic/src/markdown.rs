//! Markdown parser producing a renderer-neutral block/inline tree (the structure half of `web/md.js`).
//! No HTML, no styling: the display layer decides how each node looks.

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub enum Inline {
    Text(String),
    Code(String),
    Strong(Vec<Inline>),
    Emph(Vec<Inline>),
    Link { text: String, url: String },
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub enum Block {
    Paragraph(Vec<Inline>),
    Heading {
        level: u8,
        content: Vec<Inline>,
    },
    CodeBlock {
        lang: Option<String>,
        code: String,
    },
    List {
        ordered: bool,
        start: u64,
        items: Vec<Vec<Inline>>,
    },
    Quote(Vec<Block>),
    Table {
        headers: Vec<String>,
        rows: Vec<Vec<String>>,
    },
    Rule,
}

fn is_rule(line: &str) -> bool {
    let trimmed = line.trim();
    trimmed.len() >= 3
        && (trimmed.chars().all(|c| c == '-')
            || trimmed.chars().all(|c| c == '*')
            || trimmed.chars().all(|c| c == '_'))
}

fn fence_marker(line: &str) -> Option<(char, usize, Option<String>)> {
    let trimmed = line.trim_start();
    let indent = line.len() - trimmed.len();
    if indent > 3 {
        return None;
    }
    let first = trimmed.chars().next()?;
    if first != '`' && first != '~' {
        return None;
    }
    let count = trimmed.chars().take_while(|c| *c == first).count();
    if count < 3 {
        return None;
    }
    if first == '`' && trimmed[count..].contains('`') {
        return None;
    }
    let lang = trimmed[count..].trim();
    let lang = if lang.is_empty() {
        None
    } else {
        Some(lang.to_string())
    };
    Some((first, count, lang))
}

fn heading(line: &str) -> Option<(u8, &str)> {
    let trimmed = line.trim_start();
    let hashes = trimmed.chars().take_while(|c| *c == '#').count();
    if hashes == 0 || hashes > 6 {
        return None;
    }
    let rest = &trimmed[hashes..];
    if !rest.starts_with(' ') {
        return None;
    }
    Some((hashes as u8, rest.trim().trim_end_matches('#').trim()))
}

fn list_item(line: &str) -> Option<(bool, u64, &str)> {
    let trimmed = line.trim_start();
    if let Some(rest) = trimmed
        .strip_prefix("- ")
        .or_else(|| trimmed.strip_prefix("* "))
        .or_else(|| trimmed.strip_prefix("+ "))
    {
        return Some((false, 0, rest));
    }
    let digits = trimmed.chars().take_while(|c| c.is_ascii_digit()).count();
    if digits > 0 {
        let rest = &trimmed[digits..];
        if let Some(content) = rest.strip_prefix(". ").or_else(|| rest.strip_prefix(") ")) {
            let start = trimmed[..digits].parse::<u64>().unwrap_or(1);
            return Some((true, start, content));
        }
    }
    None
}

fn table_cells(line: &str) -> Vec<String> {
    let trimmed = line.trim();
    let mut text = trimmed.strip_prefix('|').unwrap_or(trimmed);
    if text.ends_with('|') && !text.ends_with("\\|") {
        text = &text[..text.len() - 1];
    }
    // A `|` inside `code` or math is not a cell edge (matches `cells` in `md.js`).
    let spans = crate::markdown_ext::math_spans(text);
    let mut out = Vec::new();
    let mut cell = String::new();
    let mut code = false;
    for (index, ch) in text.char_indices() {
        if ch == '`' {
            code = !code;
        }
        let in_math = spans.iter().any(|(from, to)| index >= *from && index < *to);
        if ch != '|' || in_math {
            cell.push(ch);
        } else if cell.ends_with('\\') {
            cell.pop();
            cell.push('|');
        } else if code {
            cell.push('|');
        } else {
            out.push(cell.trim().to_string());
            cell.clear();
        }
    }
    out.push(cell.trim().to_string());
    out
}

fn is_table_separator(line: &str) -> bool {
    let trimmed = line.trim();
    !trimmed.is_empty()
        && trimmed.chars().all(|c| matches!(c, '|' | '-' | ':' | ' '))
        && trimmed.contains('-')
}

/// `/^\s*\|.*\|\s*$/`: a table row wrapped by two outer pipes.
fn has_outer_pipes(line: &str) -> bool {
    let trimmed = line.trim();
    trimmed.len() >= 2 && trimmed.starts_with('|') && trimmed.ends_with('|')
}

fn parse_blocks(lines: &[&str]) -> Vec<Block> {
    let mut blocks = Vec::new();
    let mut index = 0;
    while index < lines.len() {
        let line = lines[index];
        if line.trim().is_empty() {
            index += 1;
            continue;
        }
        if let Some((marker, count, lang)) = fence_marker(line) {
            let mut code = String::new();
            index += 1;
            while index < lines.len() {
                let closing = fence_marker(lines[index]).is_some_and(|(m, c, _)| {
                    m == marker
                        && c >= count
                        && lines[index]
                            .trim()
                            .trim_start_matches(marker)
                            .trim()
                            .is_empty()
                });
                if closing {
                    index += 1;
                    break;
                }
                code.push_str(lines[index]);
                code.push('\n');
                index += 1;
            }
            blocks.push(Block::CodeBlock { lang, code });
            continue;
        }
        if let Some((level, content)) = heading(line) {
            blocks.push(Block::Heading {
                level,
                content: parse_inline(content),
            });
            index += 1;
            continue;
        }
        if is_rule(line) && !line.trim_start().starts_with("- ") {
            blocks.push(Block::Rule);
            index += 1;
            continue;
        }
        if line.trim_start().starts_with('>') {
            let mut quoted = Vec::new();
            while index < lines.len() && lines[index].trim_start().starts_with('>') {
                let inner = lines[index].trim_start();
                quoted.push(
                    inner
                        .strip_prefix('>')
                        .unwrap_or(inner)
                        .trim_start()
                        .to_string(),
                );
                index += 1;
            }
            let refs: Vec<&str> = quoted.iter().map(String::as_str).collect();
            blocks.push(Block::Quote(parse_blocks(&refs)));
            continue;
        }
        if line.contains('|') && index + 1 < lines.len() && is_table_separator(lines[index + 1]) {
            let headers = table_cells(line);
            index += 2;
            let mut rows = Vec::new();
            // Outer pipes are optional on data rows; a single-cell line without both outer
            // pipes ends the table instead of becoming a row (as the JS `cells`/regex checks do).
            while index < lines.len() && lines[index].contains('|') {
                let row = table_cells(lines[index]);
                if row.len() == 1 && !has_outer_pipes(lines[index]) {
                    break;
                }
                rows.push(row);
                index += 1;
            }
            blocks.push(Block::Table { headers, rows });
            continue;
        }
        if let Some((ordered, start, _)) = list_item(line) {
            let mut items = Vec::new();
            while index < lines.len() {
                if let Some((item_ordered, _, content)) = list_item(lines[index]) {
                    if item_ordered != ordered {
                        break;
                    }
                    items.push(parse_inline(content));
                    index += 1;
                } else if lines[index].trim().is_empty() {
                    break;
                } else if lines[index].starts_with(' ') || lines[index].starts_with('\t') {
                    let continuation = lines[index].trim();
                    if let Some(last) = items.last_mut() {
                        if let Some(Inline::Text(text)) = last.last_mut() {
                            text.push(' ');
                            text.push_str(continuation);
                            index += 1;
                            continue;
                        }
                    }
                    break;
                } else {
                    break;
                }
            }
            blocks.push(Block::List {
                ordered,
                start,
                items,
            });
            continue;
        }
        // Paragraph: gather until blank line or the start of another block.
        let mut text = String::new();
        while index < lines.len() && !lines[index].trim().is_empty() {
            let current = lines[index];
            if !text.is_empty()
                && (fence_marker(current).is_some()
                    || heading(current).is_some()
                    || current.trim_start().starts_with('>')
                    || list_item(current).is_some()
                    || is_rule(current))
            {
                break;
            }
            if !text.is_empty() {
                text.push('\n');
            }
            text.push_str(current.trim());
            index += 1;
        }
        blocks.push(Block::Paragraph(parse_inline(&text)));
    }
    blocks
}

pub fn parse(text: &str) -> Vec<Block> {
    let lines: Vec<&str> = text.lines().collect();
    parse_blocks(&lines)
}

/// Parse inline emphasis, code spans and links. Unclosed markers stay as literal text.
pub fn parse_inline(text: &str) -> Vec<Inline> {
    let mut out = Vec::new();
    let mut buffer = String::new();
    let mut rest = text;
    while let Some(offset) = rest.find(|c| matches!(c, '`' | '*' | '_' | '[' | '~')) {
        if offset > 0 {
            buffer.push_str(&rest[..offset]);
            rest = &rest[offset..];
        }
        if let Some(after) = rest.strip_prefix('`') {
            let ticks = rest.chars().take_while(|c| *c == '`').count();
            let marker = "`".repeat(ticks);
            if let Some(end) = after.find(&marker) {
                if !buffer.is_empty() {
                    out.push(Inline::Text(std::mem::take(&mut buffer)));
                }
                out.push(Inline::Code(after[..end].trim().to_string()));
                rest = &after[end + ticks..];
                continue;
            }
        } else if rest.starts_with("**") || rest.starts_with("__") {
            let marker = &rest[..2];
            if let Some(end) = rest[2..].find(marker) {
                if !buffer.is_empty() {
                    out.push(Inline::Text(std::mem::take(&mut buffer)));
                }
                out.push(Inline::Strong(parse_inline(&rest[2..2 + end])));
                rest = &rest[2 + end + 2..];
                continue;
            }
        } else if rest.starts_with('*') || rest.starts_with('_') {
            let marker = &rest[..1];
            if let Some(end) = rest[1..].find(marker) {
                if end > 0 {
                    if !buffer.is_empty() {
                        out.push(Inline::Text(std::mem::take(&mut buffer)));
                    }
                    out.push(Inline::Emph(parse_inline(&rest[1..1 + end])));
                    rest = &rest[1 + end + 1..];
                    continue;
                }
            }
        } else if rest.starts_with('[') {
            if let Some(close) = rest.find("](") {
                if let Some(end) = rest[close + 2..].find(')') {
                    let label = &rest[1..close];
                    let url = &rest[close + 2..close + 2 + end];
                    if !label.is_empty() && !url.is_empty() {
                        if !buffer.is_empty() {
                            out.push(Inline::Text(std::mem::take(&mut buffer)));
                        }
                        out.push(Inline::Link {
                            text: label.to_string(),
                            url: url.to_string(),
                        });
                        rest = &rest[close + 2 + end + 1..];
                        continue;
                    }
                }
            }
        } else if rest.starts_with("~~") {
            if let Some(end) = rest[2..].find("~~") {
                if !buffer.is_empty() {
                    out.push(Inline::Text(std::mem::take(&mut buffer)));
                }
                out.push(Inline::Text(rest[2..2 + end].to_string()));
                rest = &rest[2 + end + 2..];
                continue;
            }
        }
        // The marker had no closing pair: consume one character literally.
        let ch = rest.chars().next().unwrap();
        buffer.push(ch);
        rest = &rest[ch.len_utf8()..];
    }
    buffer.push_str(rest);
    if !buffer.is_empty() {
        out.push(Inline::Text(buffer));
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_headings_paragraphs_and_rules() {
        let blocks = parse("# Title\n\nHello **world**.\n\n---\n\n## Sub `code`");
        assert_eq!(blocks.len(), 4);
        assert_eq!(
            blocks[0],
            Block::Heading {
                level: 1,
                content: vec![Inline::Text("Title".into())]
            }
        );
        assert_eq!(
            blocks[1],
            Block::Paragraph(vec![
                Inline::Text("Hello ".into()),
                Inline::Strong(vec![Inline::Text("world".into())]),
                Inline::Text(".".into()),
            ])
        );
        assert_eq!(blocks[2], Block::Rule);
        assert_eq!(
            blocks[3],
            Block::Heading {
                level: 2,
                content: vec![Inline::Text("Sub ".into()), Inline::Code("code".into())]
            }
        );
    }

    #[test]
    fn parses_fenced_code_and_unclosed_fence() {
        let blocks = parse("before\n\n```rust\nfn main() {}\nlet x = 1;\n```\n\nafter");
        assert_eq!(blocks.len(), 3);
        assert_eq!(
            blocks[1],
            Block::CodeBlock {
                lang: Some("rust".into()),
                code: "fn main() {}\nlet x = 1;\n".into()
            }
        );
        // A still-streaming fence keeps the partial code as a block.
        let partial = parse("```py\nprint(1)");
        assert!(
            matches!(&partial[0], Block::CodeBlock { lang: Some(lang), code } if lang == "py" && code == "print(1)\n")
        );
    }

    #[test]
    fn parses_lists_quotes_and_tables() {
        let blocks =
            parse("1. one\n2. two\n\n> quoted **text**\n\n| a | b |\n|---|---|\n| 1 | 2 |");
        assert_eq!(
            blocks[0],
            Block::List {
                ordered: true,
                start: 1,
                items: vec![
                    vec![Inline::Text("one".into())],
                    vec![Inline::Text("two".into())]
                ]
            }
        );
        assert!(matches!(&blocks[1], Block::Quote(inner) if !inner.is_empty()));
        assert_eq!(
            blocks[2],
            Block::Table {
                headers: vec!["a".into(), "b".into()],
                rows: vec![vec!["1".into(), "2".into()]]
            }
        );
    }

    #[test]
    fn table_data_rows_do_not_require_outer_pipes() {
        let blocks = parse("| a | b |\n|---|---|\n1 | 2\n3 | 4\n\nafter");
        assert_eq!(
            blocks[0],
            Block::Table {
                headers: vec!["a".into(), "b".into()],
                rows: vec![
                    vec!["1".into(), "2".into()],
                    vec!["3".into(), "4".into()]
                ]
            }
        );
        assert_eq!(blocks[1], Block::Paragraph(vec![Inline::Text("after".into())]));
        let lone = parse("| a | b |\n|---|---|\n1 |\n\nafter");
        assert_eq!(
            lone[0],
            Block::Table {
                headers: vec!["a".into(), "b".into()],
                rows: vec![]
            }
        );
        assert_eq!(
            lone[1],
            Block::Paragraph(vec![Inline::Text("1 |".into())])
        );
        let code_pipe = parse("| a | b |\n|---|---|\n`x|y`\n\nafter");
        assert_eq!(
            code_pipe[0],
            Block::Table {
                headers: vec!["a".into(), "b".into()],
                rows: vec![]
            }
        );
        assert_eq!(
            code_pipe[1],
            Block::Paragraph(vec![Inline::Code("x|y".into())])
        );
        assert_eq!(
            table_cells("| a \\| b | c |"),
            vec!["a | b".to_string(), "c".to_string()]
        );
    }

    #[test]
    fn inline_code_links_and_unclosed_markers() {
        assert_eq!(
            parse_inline("see [docs](https://example.com) and `x*y`"),
            vec![
                Inline::Text("see ".into()),
                Inline::Link {
                    text: "docs".into(),
                    url: "https://example.com".into()
                },
                Inline::Text(" and ".into()),
                Inline::Code("x*y".into()),
            ]
        );
        assert_eq!(parse_inline("**open"), vec![Inline::Text("**open".into())]);
        assert_eq!(
            parse_inline("_it_ and *em*"),
            vec![
                Inline::Emph(vec![Inline::Text("it".into())]),
                Inline::Text(" and ".into()),
                Inline::Emph(vec![Inline::Text("em".into())]),
            ]
        );
        assert_eq!(
            parse_inline("中文 **加粗** 正常"),
            vec![
                Inline::Text("中文 ".into()),
                Inline::Strong(vec![Inline::Text("加粗".into())]),
                Inline::Text(" 正常".into()),
            ]
        );
    }

    #[test]
    fn empty_input_is_empty() {
        assert!(parse("").is_empty());
        assert!(parse("   \n\n").is_empty());
        assert!(parse_inline("").is_empty());
    }
}
