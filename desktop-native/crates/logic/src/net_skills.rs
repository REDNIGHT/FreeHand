//! Network skill libraries: GitHub URL parsing, request payloads and command qualification.
//! Mirrors `web/net-skills.js` and the pure parts of `src/freehand/net_skills.py`.

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::collections::HashMap;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct GitHubSource {
    pub owner: String,
    pub repo: String,
    /// Branch/tag/ref, "HEAD" when the URL has no `/tree/...` part.
    pub reference: String,
    pub directory: String,
}

impl GitHubSource {
    pub fn codeload_url(&self) -> String {
        format!(
            "https://codeload.github.com/{}/{}/zip/{}",
            self.owner, self.repo, self.reference
        )
    }
}

fn word_char(ch: char) -> bool {
    ch.is_alphanumeric() || ch == '_'
}

fn name_char(ch: char) -> bool {
    word_char(ch) || ch == '.' || ch == '-'
}

fn take_while(text: &str, pred: impl Fn(char) -> bool) -> (&str, &str) {
    let len = text.char_indices().find(|(_, c)| !pred(*c)).map(|(i, _)| i).unwrap_or(text.len());
    text.split_at(len)
}

/// Python `_GITHUB` fullmatch on `url.rstrip('/')`:
/// `https://github\.com/([\w.-]+)/([\w.-]+)(?:/tree/([\w.-]+)(?:/(.+))?)?`
pub fn parse_github_url(url: &str) -> Result<GitHubSource, String> {
    let error = || "Enter a public GitHub repository or /tree/branch/folder URL.".to_string();
    let trimmed = url.trim_end_matches('/');
    let rest = trimmed.strip_prefix("https://github.com/").ok_or_else(error)?;
    let (owner, rest) = take_while(rest, name_char);
    if owner.is_empty() || !rest.starts_with('/') {
        return Err(error());
    }
    let rest = &rest[1..];
    let (repo_raw, rest) = take_while(rest, name_char);
    if repo_raw.is_empty() {
        return Err(error());
    }
    let repo = repo_raw.strip_suffix(".git").unwrap_or(repo_raw).to_string();
    let mut reference = "HEAD".to_string();
    let mut directory = String::new();
    if !rest.is_empty() {
        let tree = rest.strip_prefix("/tree/").ok_or_else(error)?;
        let (r, tail) = take_while(tree, word_char);
        if r.is_empty() {
            return Err(error());
        }
        reference = r.to_string();
        if !tail.is_empty() {
            let dir = tail.strip_prefix('/').ok_or_else(error)?;
            if dir.is_empty() {
                return Err(error());
            }
            directory = dir.to_string();
        }
    }
    if [owner, repo.as_str(), reference.as_str()].iter().any(|p| matches!(*p, "" | "." | "..")) {
        return Err("Invalid GitHub URL.".into());
    }
    Ok(GitHubSource {
        owner: owner.to_string(),
        repo,
        reference,
        directory,
    })
}

/// The client's name placeholder: `url.split("/")[4]?.replace(/\.git$/, "") || ""`.
pub fn name_placeholder(url: &str) -> String {
    url.split('/')
        .nth(4)
        .map(|part| part.strip_suffix(".git").unwrap_or(part).to_string())
        .unwrap_or_default()
}

/// `POST /api/net-skills` request body.
pub fn net_skill_payload(
    action: &str,
    id: Option<&str>,
    url: &str,
    name: &str,
    description: &str,
) -> Value {
    match action {
        "add" => json!({"action": "add", "url": url, "name": name, "description": description}),
        "edit" => json!({"action": "edit", "id": id, "name": name, "description": description, "url": url}),
        "activate" => json!({"action": "activate", "id": id}),
        "update" => json!({"action": "update", "id": id}),
        "remove" => json!({"action": "remove", "id": id}),
        "list" => json!({"action": "list"}),
        "commands" => json!({"action": "commands"}),
        _ => json!({"action": action}),
    }
}

pub fn activation_payload(id: &str, enabled: bool) -> Value {
    json!({"action": "activate", "id": id, "enabled": enabled})
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct NetworkSkill {
    pub name: String,
    #[serde(default)]
    pub description: String,
    #[serde(default)]
    pub path: String,
    #[serde(default)]
    pub model_invocation: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct NetworkLibrary {
    pub id: String,
    pub name: String,
    #[serde(default)]
    pub enabled: bool,
    #[serde(default)]
    pub skills: Vec<NetworkSkill>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct NetworkCommand {
    pub name: String,
    pub kind: String,
    pub path: String,
    pub description: String,
}

fn command_prefix(library: &NetworkLibrary) -> String {
    let mut out = String::new();
    let mut pending_dash = false;
    for ch in library.name.chars() {
        if ch.is_ascii_alphanumeric() || ch == '_' || ch == '-' {
            if pending_dash && !out.is_empty() {
                out.push('-');
            }
            pending_dash = false;
            out.push(ch);
        } else {
            pending_dash = true;
        }
    }
    if out.is_empty() {
        library.id.chars().take(8).collect()
    } else {
        out
    }
}

fn valid_skill_name(name: &str) -> bool {
    let mut chars = name.chars();
    match chars.next() {
        Some(c) if c.is_ascii_lowercase() || c.is_ascii_digit() => {}
        _ => return false,
    }
    chars.all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_' || c == '-')
}

/// `commands(for_model)`: qualify ambiguous names, then sort case-insensitively by token.
pub fn network_commands(libraries: &[NetworkLibrary], for_model: bool) -> Vec<NetworkCommand> {
    struct Entry {
        name: String,
        prefix: String,
        key: String,
        skill: NetworkSkill,
        library: String,
    }
    let mut items: Vec<Entry> = Vec::new();
    for library in libraries.iter().filter(|lib| lib.enabled) {
        let prefix = command_prefix(library);
        for skill in &library.skills {
            let name = skill.name.to_lowercase();
            if !valid_skill_name(&name) {
                continue;
            }
            items.push(Entry {
                name,
                prefix: prefix.clone(),
                key: library.id.clone(),
                skill: skill.clone(),
                library: library.name.clone(),
            });
        }
    }
    let mut counts: HashMap<&str, usize> = HashMap::new();
    let mut qualified: HashMap<(String, &str), usize> = HashMap::new();
    for item in &items {
        *counts.entry(item.name.as_str()).or_default() += 1;
        *qualified
            .entry((item.prefix.to_lowercase(), item.name.as_str()))
            .or_default() += 1;
    }
    let mut result: Vec<NetworkCommand> = Vec::new();
    for item in &items {
        if for_model && !item.skill.model_invocation {
            continue;
        }
        let mut prefix = item.prefix.clone();
        if qualified.get(&(prefix.to_lowercase(), item.name.as_str())).copied().unwrap_or(0) > 1 {
            let key8: String = item.key.chars().take(8).collect();
            prefix = format!("{prefix}-{key8}");
        }
        let token = if counts.get(item.name.as_str()).copied().unwrap_or(0) > 1 {
            format!("{prefix}/{}", item.name)
        } else {
            item.name.clone()
        };
        let desc: String = format!("[{}] {}", item.library, item.skill.description)
            .chars()
            .take(200)
            .collect();
        result.push(NetworkCommand {
            name: token,
            kind: "skill".into(),
            path: item.skill.path.clone(),
            description: desc,
        });
    }
    result.sort_by(|a, b| a.name.to_lowercase().cmp(&b.name.to_lowercase()));
    result
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_github_urls_like_python() {
        let src = parse_github_url("https://github.com/affaan-m/ECC/").unwrap();
        assert_eq!((src.owner.as_str(), src.repo.as_str()), ("affaan-m", "ECC"));
        assert_eq!(src.reference, "HEAD");
        assert_eq!(src.codeload_url(), "https://codeload.github.com/affaan-m/ECC/zip/HEAD");
        let tree = parse_github_url("https://github.com/o/r.git/tree/dev/skills/a/").unwrap();
        assert_eq!(tree.repo, "r");
        assert_eq!(tree.reference, "dev");
        assert_eq!(tree.directory, "skills/a");
        let bare_tree = parse_github_url("https://github.com/o/r/tree/main").unwrap();
        assert_eq!(bare_tree.reference, "main");
        assert!(bare_tree.directory.is_empty());
        assert!(parse_github_url("https://gitlab.com/o/r").is_err());
        assert!(parse_github_url("https://github.com/o/r/blob/main/x").is_err());
        assert_eq!(name_placeholder("https://github.com/o/repo.git"), "repo");
        assert_eq!(name_placeholder("https://github.com/o"), "");
    }

    #[test]
    fn payloads_and_command_qualification() {
        let body = net_skill_payload("add", None, "https://github.com/o/r", "R", "desc");
        assert_eq!(body["action"], "add");
        assert_eq!(body["url"], "https://github.com/o/r");
        assert_eq!(activation_payload("id", true)["enabled"], true);
        assert_eq!(net_skill_payload("update", Some("id"), "", "", "")["id"], "id");
        assert_eq!(net_skill_payload("list", None, "", "", "")["action"], "list");

        let libs = vec![
            NetworkLibrary {
                id: "aaaaaaaa1111".into(),
                name: "Alpha Lib".into(),
                enabled: true,
                skills: vec![
                    NetworkSkill {
                        name: "Deploy".into(),
                        description: "d1".into(),
                        path: "p1".into(),
                        model_invocation: true,
                    },
                    NetworkSkill {
                        name: "unique".into(),
                        description: "u".into(),
                        path: "p2".into(),
                        model_invocation: false,
                    },
                ],
            },
            NetworkLibrary {
                id: "bbbbbbbb2222".into(),
                name: "Beta".into(),
                enabled: true,
                skills: vec![NetworkSkill {
                    name: "deploy".into(),
                    description: "d2".into(),
                    path: "p3".into(),
                    model_invocation: true,
                }],
            },
            NetworkLibrary {
                id: "cccccccc3333".into(),
                name: "Off".into(),
                enabled: false,
                skills: vec![NetworkSkill {
                    name: "hidden".into(),
                    description: "".into(),
                    path: "".into(),
                    model_invocation: true,
                }],
            },
        ];
        let all = network_commands(&libs, false);
        let names: Vec<&str> = all.iter().map(|c| c.name.as_str()).collect();
        assert_eq!(names, vec!["Alpha-Lib/deploy", "Beta/deploy", "unique"]);
        assert_eq!(all[0].description, "[Alpha Lib] d1");
        let model = network_commands(&libs, true);
        let model_names: Vec<&str> = model.iter().map(|c| c.name.as_str()).collect();
        assert_eq!(model_names, vec!["Alpha-Lib/deploy", "Beta/deploy"]);
        // Duplicate name and prefix across libraries gets the library-key suffix.
        let dup = network_commands(&[
            NetworkLibrary {
                id: "key12345678".into(),
                name: "L".into(),
                enabled: true,
                skills: vec![NetworkSkill {
                    name: "x".into(),
                    description: "".into(),
                    path: "".into(),
                    model_invocation: true,
                }],
            },
            NetworkLibrary {
                id: "key99999999".into(),
                name: "L".into(),
                enabled: true,
                skills: vec![NetworkSkill {
                    name: "x".into(),
                    description: "".into(),
                    path: "".into(),
                    model_invocation: true,
                }],
            },
        ], false);
        let dup_names: Vec<&str> = dup.iter().map(|c| c.name.as_str()).collect();
        assert_eq!(dup_names, vec!["L-key12345/x", "L-key99999/x"]);
    }
}
