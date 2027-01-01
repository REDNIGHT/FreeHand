//! Git/Hg workbench actions, project scripts, cleanup drafts and worktree switching.
//! Mirrors the request-building rules of `web/panels.js` and the Git handling in `workbench.py`.

use serde_json::{Map, Value, json};

/// Every `action` value the Git branch of `Workbench.post("git", ...)` accepts.
pub const GIT_ACTIONS: [&str; 26] = [
    "stage",
    "unstage",
    "discard",
    "commit-all",
    "commit-push",
    "push-auto",
    "create-pr",
    "merge-back",
    "commit",
    "remote-add",
    "remote-remove",
    "remote-select",
    "remote-edit",
    "branch-new",
    "branch-delete",
    "fetch",
    "pull",
    "push",
    "switch",
    "branch",
    "merge",
    "worktree-add",
    "worktree-remove",
    "stash",
    "stash-pop",
    "resolve-file",
];

fn valid_remote_name(name: &str) -> bool {
    let mut chars = name.chars();
    match chars.next() {
        Some(first) if first.is_ascii_alphanumeric() => {}
        _ => return false,
    }
    chars.all(|c| c.is_ascii_alphanumeric() || matches!(c, '_' | '.' | '-'))
}

pub(crate) fn valid_remote_url(url: &str) -> bool {
    // `remote_choices.git_url`: at most 2047 characters, no whitespace, then HTTPS or scp syntax.
    if url.chars().count() >= 2048 || url.chars().any(char::is_whitespace) {
        return false;
    }
    if let Some(rest) = url.strip_prefix("https://") {
        return valid_https_endpoint(rest);
    }
    let Some((user, rest)) = url.split_once('@') else { return false };
    let Some((host, repo)) = rest.split_once(':') else { return false };
    let allowed = |text: &str, extra: &str| {
        !text.is_empty()
            && text
                .chars()
                .all(|c| c.is_ascii_alphanumeric() || extra.contains(c))
    };
    allowed(user, "_.-") && allowed(host, "_.-") && allowed(repo, "_./-")
}

/// `workbench.endpoint` guard after `remote_choices.git_url` accepted an `https://` URL.
fn valid_https_endpoint(rest: &str) -> bool {
    let (rest, fragment) = rest.split_once('#').unwrap_or((rest, ""));
    if !fragment.is_empty() {
        return false;
    }
    let (rest, query) = rest.split_once('?').unwrap_or((rest, ""));
    if !query.is_empty() {
        return false;
    }
    let authority = rest.split('/').next().unwrap_or("");
    let host_port = match authority.rsplit_once('@') {
        Some((userinfo, host_port)) => {
            let (user, password) = userinfo.split_once(':').unwrap_or((userinfo, ""));
            if !user.is_empty() || !password.is_empty() {
                return false;
            }
            host_port
        }
        None => authority,
    };
    if let Some(bracketed) = host_port.strip_prefix('[') {
        return bracketed
            .split_once(']')
            .is_some_and(|(host, _)| !host.is_empty());
    }
    let host = host_port.split(':').next().unwrap_or("");
    !host.is_empty()
}

fn paths_of(data: &Value) -> Result<Vec<String>, String> {
    match data.get("paths") {
        None | Some(Value::Null) => Ok(Vec::new()),
        Some(Value::Array(items)) => items
            .iter()
            .map(|item| item.as_str().map(str::to_string))
            .collect::<Option<Vec<_>>>()
            .ok_or_else(|| "Invalid paths.".to_string()),
        _ => Err("Invalid paths.".into()),
    }
}

/// Validate and complete a `POST /api/workbench/git` request body.
pub fn git_payload(cwd: &str, action: &str, data: Value) -> Result<Value, String> {
    if !GIT_ACTIONS.contains(&action) {
        return Err(format!("Unknown Git action: {action}"));
    }
    let mut body: Map<String, Value> = data.as_object().cloned().unwrap_or_default();
    body.insert("action".into(), Value::String(action.to_string()));
    body.entry("expected_cwd".to_string()).or_insert_with(|| Value::String(cwd.to_string()));
    let paths = paths_of(&Value::Object(body.clone()))?;
    let confirm = body.get("confirm").and_then(Value::as_bool) == Some(true);
    match action {
        "stage" | "unstage" | "discard" => {
            if paths.is_empty() {
                return Err("Select at least one file.".into());
            }
            if action == "discard" && !confirm {
                return Err("Confirm discarding these unstaged changes.".into());
            }
        }
        "commit-all" | "push-auto" | "create-pr" | "merge-back" => {
            if action != "commit-all" && !confirm {
                return Err("Confirm the push.".into());
            }
        }
        "commit-push" => {
            if !confirm {
                return Err("Confirm the push.".into());
            }
            if let Some(message) = body.get("message").and_then(Value::as_str) {
                if message.trim().is_empty() {
                    return Err("Write a commit message.".into());
                }
            }
        }
        "commit" => {
            if !body
                .get("message")
                .and_then(Value::as_str)
                .map(|m| !m.trim().is_empty())
                .unwrap_or(false)
            {
                return Err("Write a commit message.".into());
            }
        }
        "remote-add" | "remote-remove" => {
            let name = body.get("name").and_then(Value::as_str).unwrap_or("");
            if !valid_remote_name(name) {
                return Err("Choose a valid remote name.".into());
            }
            if !confirm {
                return Err("Confirm the remote configuration change.".into());
            }
            if action == "remote-add" {
                let url = body.get("url").and_then(Value::as_str).unwrap_or("");
                if !valid_remote_url(url) {
                    return Err("Use an HTTPS or user@host:repository Git URL.".into());
                }
            }
        }
        "remote-select" | "remote-edit" => {
            if !confirm {
                return Err("Confirm the remote configuration change.".into());
            }
            if action == "remote-edit" {
                let url = body.get("url").and_then(Value::as_str).unwrap_or("");
                if !valid_remote_url(url) {
                    return Err("Use an HTTPS or user@host:repository Git URL.".into());
                }
            } else {
                let direction = body.get("direction").and_then(Value::as_str).unwrap_or("");
                if !matches!(direction, "push" | "pull" | "both") {
                    return Err(crate::remote_rows::STALE.into());
                }
            }
        }
        "branch-new" => {
            if body
                .get("branch")
                .and_then(Value::as_str)
                .map(|b| b.trim().is_empty())
                .unwrap_or(true)
            {
                return Err("Choose a branch name.".into());
            }
        }
        "branch-delete" => {
            let name = body.get("branch").and_then(Value::as_str).unwrap_or("");
            if name.is_empty() || name.starts_with('-') || !confirm {
                return Err("Confirm deleting the merged branch.".into());
            }
        }
        "fetch" | "pull" | "push" => {
            if !confirm {
                return Err("Confirm the remote operation.".into());
            }
        }
        "switch" | "branch" | "merge" | "worktree-add" => {
            if body
                .get("branch")
                .or_else(|| body.get("path"))
                .and_then(Value::as_str)
                .map(|s| s.trim().is_empty())
                .unwrap_or(true)
            {
                return Err("Choose a branch or worktree.".into());
            }
        }
        "worktree-remove" => {
            if body
                .get("path")
                .and_then(Value::as_str)
                .map(|p| p.is_empty())
                .unwrap_or(true)
            {
                return Err("Choose a worktree.".into());
            }
        }
        _ => {}
    }
    Ok(Value::Object(body))
}

/// UI action (`runGit`) → request body; `None` means the action is purely local (view-pr).
pub fn run_git_body(action: &str, state: Option<&Value>, summary: Option<&Value>, message: Option<&str>) -> Option<Value> {
    let s = summary?;
    let cwd = s.get("cwd").and_then(Value::as_str).unwrap_or("");
    let to = s
        .get("push_to")
        .and_then(Value::as_str)
        .or_else(|| s.get("upstream").and_then(Value::as_str))
        .map(str::to_string)
        .or_else(|| {
            let remote = s.get("remote").and_then(Value::as_str).unwrap_or("");
            let branch = s.get("branch").and_then(Value::as_str).unwrap_or("");
            Some(format!("{remote}/{branch}"))
        });
    let expect = s.get("push_to").cloned().unwrap_or(Value::Null);
    let mut body = Map::new();
    body.insert("expected_cwd".into(), Value::String(cwd.to_string()));
    let _ = state;
    match action {
        "commit" => {
            let title = commit_title(state, Some(s));
            body.insert("action".into(), json!("commit-all"));
            body.insert("message".into(), Value::String(message.unwrap_or(&title).to_string()));
        }
        "commit-push" => {
            let title = commit_title(state, Some(s));
            body.insert("action".into(), json!("commit-push"));
            body.insert("message".into(), Value::String(message.unwrap_or(&title).to_string()));
            body.insert("confirm".into(), Value::Bool(true));
            body.insert("expect".into(), expect);
        }
        "commit-push-pr" | "push-pr" | "pr" => {
            let title = commit_title(state, Some(s));
            body.insert("action".into(), json!("create-pr"));
            let msg = if action == "commit-push-pr" {
                message.unwrap_or(&title)
            } else {
                ""
            };
            body.insert("message".into(), Value::String(msg.to_string()));
            body.insert("confirm".into(), Value::Bool(true));
            body.insert("expect".into(), expect);
        }
        "push" => {
            body.insert("action".into(), json!("push-auto"));
            body.insert("confirm".into(), Value::Bool(true));
            body.insert("expect".into(), expect);
        }
        "pull" => {
            body.insert("action".into(), json!("pull"));
            body.insert("confirm".into(), Value::Bool(true));
        }
        "merge-back" => {
            body.insert("action".into(), json!("merge-back"));
            body.insert("confirm".into(), Value::Bool(true));
        }
        "view-pr" => return None,
        _ => {
            body.insert("action".into(), Value::String(action.to_string()));
        }
    }
    let _ = to;
    Some(Value::Object(body))
}

/// Starting commit message (`commitMessage`): the conversation title, else touched file names.
pub fn commit_title(state: Option<&Value>, summary: Option<&Value>) -> String {
    if let Some(title) = state
        .and_then(|s| s.get("title"))
        .and_then(Value::as_str)
        .filter(|t| !t.is_empty())
    {
        return title.to_string();
    }
    let changed: Vec<&str> = summary
        .and_then(|s| s.get("changed"))
        .and_then(Value::as_array)
        .map(|items| items.iter().filter_map(Value::as_str).collect())
        .unwrap_or_default();
    let names: Vec<&str> = changed
        .iter()
        .map(|p| p.split('/').filter(|x| !x.is_empty()).next_back().unwrap_or(p))
        .collect();
    if names.is_empty() {
        return String::new();
    }
    let total = summary
        .and_then(|s| s.get("changes"))
        .and_then(Value::as_u64)
        .unwrap_or(names.len() as u64);
    let mut title = format!("Update {}", names.iter().take(3).cloned().collect::<Vec<_>>().join(", "));
    if total > 3 {
        title.push_str(&format!(" and {} more", total - 3));
    }
    title
}

/// Filter script rows kept by `editScripts` (rows with a name or command).
pub fn clean_scripts(items: &[Value]) -> Vec<Value> {
    items
        .iter()
        .filter(|item| {
            let name = item.get("name").and_then(Value::as_str).unwrap_or("").trim();
            let command = item.get("command").and_then(Value::as_str).unwrap_or("").trim();
            !name.is_empty() || !command.is_empty()
        })
        .cloned()
        .collect()
}

pub fn scripts_payload(items: &[Value]) -> Value {
    json!({"items": clean_scripts(items)})
}

pub fn start_script_payload(command: &str, name: &str) -> Value {
    json!({"command": command, "name": name})
}

pub fn trust_payload(path: &str) -> Value {
    json!({"cwd": path, "trusted": true})
}

pub fn switch_worktree_payload(from: &str, path: &str, identity: Value) -> Value {
    json!({"from": from, "path": path, "snapshot_identity": identity})
}

pub fn switch_branch_payload(cwd: &str, branch: &str, candidate: Option<&str>) -> Result<Value, String> {
    let branch = branch.trim();
    if branch.is_empty() {
        return Err("Choose a branch.".into());
    }
    let mut body = Map::new();
    body.insert("action".into(), json!("switch"));
    body.insert("expected_cwd".into(), Value::String(cwd.to_string()));
    body.insert("branch".into(), Value::String(branch.to_string()));
    if let Some(candidate) = candidate {
        body.insert("candidate".into(), Value::String(candidate.to_string()));
    }
    Ok(Value::Object(body))
}

fn draft_fact(name: &str, stamp: &str) -> String {
    format!("{} · {}", json!(name), stamp)
}

fn cleanup_text(english: &str, chinese: &str) -> Value {
    json!({"en": english, "zh": chinese})
}

/// Prompt draft for reviewing local Git branches (`gitCleanupDraft`).
pub fn git_cleanup_draft(
    root: &str,
    mainline: &str,
    branch: &str,
    branches: &[(String, String)],
    settings: &Value,
) -> Value {
    let facts = branches
        .iter()
        .map(|(name, stamp)| draft_fact(name, stamp))
        .collect::<Vec<_>>()
        .join("\n");
    let en = format!(
        "Review local Git branches in {} for cleanup. Mainline: {}. Current branch: {}.\n\
         In this turn, only inspect and list recommended deletions with their tip IDs, last commit times and reasons. \
         Do not delete anything until I send a separate message confirming specific branches.\n\
         Recommend only tips with no new commits for at least 7 days (use the tip's committer time, not branch \
         creation time) that Git confirms are ancestors of the selected mainline. Keep the mainline, known default \
         branches, branches checked out in any worktree, and branches assigned to or used as merge targets by any \
         Freehand conversation in this repository, including archived conversations. Start with {} and check sibling \
         session folders' worktree.json metadata for this Git common directory only. Do not read transcripts or \
         credentials.\nAfter my separate confirmation, recheck these conditions and the listed tip IDs. Skip changed or \
         unverifiable branches. Use only non-forced local branch deletion; do not modify remotes or worktrees.\n\n\
         Local branches and last commit times (snapshot; verify live):\n{facts}",
        json!(root),
        json!(mainline),
        json!(branch),
        json!(settings)
    );
    let zh = format!(
        "请分析 {} 里的本地 Git 分支。主线：{}；当前分支：{}。\n\
         本轮只做只读分析，列出建议删除的分支、提交 ID、最后提交时间和理由；\
         等我另发一条消息确认具体分支后，再开始删除。\n\
         只建议清理至少 7 天没有新提交、且 Git 能确认已合入所选主线的分支。\
         时间按分支末端提交的提交者时间算，不按分支创建时间算。\
         保留主线、已知默认分支、任何工作树已检出的分支，\
         以及本仓库任何对话（含归档）绑定或用作合并目标的分支。\
         从 {} 开始检查同级会话目录的 worktree.json，\
         只核对同一 Git 共享目录的工作树配置，不读会话正文或凭据。\n\
         收到我的确认后，复核上述条件和所列提交 ID，跳过已变化或无法核实的分支。\
         仅非强制删除确认的本地分支，不修改远程分支或工作树。\n\n\
         本地分支及最后提交时间（快照，请实时复核）：\n{facts}",
        json!(root),
        json!(mainline),
        json!(branch),
        json!(settings)
    );
    cleanup_text(&en, &zh)
}

/// Prompt draft for reviewing Mercurial refs (`hgCleanupDraft`).
pub fn hg_cleanup_draft(
    root: &str,
    main_root: &str,
    mainline: &Value,
    mainline_node: &str,
    branch: &str,
    bookmark: &str,
    bookmarks: &[Value],
    named_branches: &[Value],
    settings: &Value,
    shares: &Value,
) -> Value {
    let facts = |items: &[Value], key: &str| {
        items
            .iter()
            .map(|item| {
                let name = item.get(key).cloned().unwrap_or(Value::Null);
                let date = item
                    .get("date")
                    .and_then(Value::as_array)
                    .and_then(|d| d.first())
                    .cloned()
                    .unwrap_or(Value::Null);
                let node = item.get("node").and_then(Value::as_str).unwrap_or("");
                let state = if key == "bookmark" && item.get("active").and_then(Value::as_bool) == Some(true) {
                    "active"
                } else if item.get("closed").and_then(Value::as_bool) == Some(true) {
                    "closed"
                } else {
                    ""
                };
                format!(
                    "{} · {} · {}{}",
                    name,
                    date.as_str().map(str::to_string).unwrap_or_else(|| date.to_string()),
                    node,
                    if state.is_empty() { String::new() } else { format!(" · {state}") }
                )
            })
            .collect::<Vec<_>>()
            .join("\n")
    };
    let mut target = mainline.clone();
    if let Some(map) = target.as_object_mut() {
        map.insert("node".into(), Value::String(mainline_node.to_string()));
    }
    let current = json!({"branch": branch, "bookmark": bookmark});
    let en = format!(
        "Review Mercurial refs in {} (main checkout {}). Selected mainline: {}. Current checkout: {}.\n\
         This turn is read-only. List bookmarks to delete and named branches to close separately, with names, \
         changeset IDs, dates and reasons. Do not act until I send a separate message confirming specific items.\n\
         Only recommend refs with no new commits for at least 7 days, using the changeset date (not ref creation \
         time), whose changeset is an ancestor of the selected mainline. Keep the mainline and refs used by other \
         Freehand conversations, including archived ones. Resolve bookmarks by checkout path, not name alone. \
         Check same-store worktree.json metadata alongside {} and the Share registry at {} if present. Do not read \
         transcripts or credentials.\n\
         Only delete bookmarks in this checkout; do not affect other Shares or remove any changesets. Skip active \
         bookmarks by default. Only if I explicitly confirm deactivating and deleting a specific eligible bookmark \
         may you deactivate it before deletion.\n\
         Only close an unused named branch with exactly one open head. Closing creates a closing commit on that \
         head; do it without switching checkouts or changing files. Recheck the conditions and changeset IDs after \
         confirmation. Skip changed or unverifiable refs. Do not push.\n\n\
         Bookmarks (snapshot; verify live):\n{}\n\n\
         Named branches (snapshot; verify live):\n{}",
        json!(root),
        json!(main_root),
        target,
        current,
        json!(settings),
        json!(shares),
        facts(bookmarks, "bookmark"),
        facts(named_branches, "branch")
    );
    cleanup_text(&en, &en)
}

/// Prompt draft for reviewing worktrees (`worktreeCleanupDraft`).
pub fn worktree_cleanup_draft(cwd: &str, vcs: &str, port: u16) -> Value {
    let kind = if vcs == "hg" { "Hg" } else { "Git" };
    let tree_get = if vcs == "hg" {
        "/api/workbench/git-summary?session=<id>&cwd=<cwd>"
    } else {
        "/api/workbench/git-summary?tab=Worktrees&session=<id>&cwd=<cwd>"
    };
    let preview = "/api/workbench/worktree-cleanup-preview?session=<id>&cwd=<cwd>&path=<path>";
    let auth = format!(
        "Use $FREEHAND_SESSION for <id> (folder name). For the workbench API, use the same local service on port {port}; \
         read its URL and Bearer token from the instance's web.json (two levels above the session folder) within a \
         script. Send requests only to that loopback port, URL-encode query values, and never print credentials or \
         include them in command arguments."
    );
    let en = format!(
        "Inspect the {kind} worktrees of this conversation ({}). This turn is read-only: list recommended cleanup \
         targets with their numbered paths, commit IDs, last commit times and reasons. Wait for a separate message \
         from me confirming which targets to clean.\n\nOnly consider worktrees with no new commits for at least 7 days \
         (Git HEAD committer time or Hg first parent changeset time, not directory creation time). Keep the main and \
         current worktrees, unmanaged or unverifiable folders, dirty worktrees and worktrees used by conversations \
         (including archived) or terminals.\nRead the live list with {tree_get}. Use GET {preview} for \
         each suggested target; only suggest targets with a successful confirmation fingerprint, and retain it to detect \
         changes.\n\nAfter my separate confirmation, rerun the same checks and skip targets with changed commits or \
         fingerprints.\n\n{auth}",
        json!(cwd), tree_get = tree_get
    );
    cleanup_text(&en, &en)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn git_payload_validates_required_fields() {
        let empty = json!({});
        assert!(git_payload("/w", "stage", empty.clone()).is_err());
        let stage = git_payload("/w", "stage", json!({"paths": ["a.rs"]})).unwrap();
        assert_eq!(stage["expected_cwd"], "/w");
        assert_eq!(stage["action"], "stage");
        assert!(git_payload("/w", "discard", json!({"paths": ["a.rs"]})).is_err());
        assert!(git_payload("/w", "discard", json!({"paths": ["a.rs"], "confirm": true})).is_ok());
        assert!(git_payload("/w", "commit-all", json!({})).is_ok());
        assert!(git_payload("/w", "push-auto", empty.clone()).is_err());
        assert!(git_payload("/w", "remote-add", json!({"name": "origin", "url": "https://x/y", "confirm": true})).is_ok());
        assert!(git_payload("/w", "remote-add", json!({"name": "-bad", "url": "https://x/y", "confirm": true})).is_err());
        assert!(git_payload("/w", "nope", empty).is_err());
        let select = json!({"name": "origin", "expected": {}, "confirm": true, "direction": "both"});
        assert_eq!(git_payload("/w", "remote-select", select.clone()).unwrap()["action"], "remote-select");
        assert!(git_payload("/w", "remote-select", json!({"name": "origin", "direction": "both"})).is_err());
        let mut bad_direction = select;
        bad_direction["direction"] = json!("sideways");
        assert!(git_payload("/w", "remote-select", bad_direction).is_err());
        let edit = json!({"name": "origin", "expected": {}, "confirm": true, "url": "https://x/y"});
        assert_eq!(git_payload("/w", "remote-edit", edit).unwrap()["action"], "remote-edit");
        assert!(git_payload(
            "/w",
            "remote-edit",
            json!({"name": "origin", "expected": {}, "confirm": true, "url": "http://x/y"})
        )
        .is_err());
    }

    #[test]
    fn git_remote_url_requires_https_or_scp_without_credentials_or_extras() {
        for valid in [
            "https://example.com/org/repo.git",
            "https://example.com:8443/repo",
            "https://@example.com/repo",
            "https://example.com/repo?",
            "git@github.com:org/repo.git",
            "user.name@host-name:path/to/repo",
        ] {
            assert!(valid_remote_url(valid), "expected valid: {valid}");
        }
        let too_long = format!("https://example.com/{}", "a".repeat(2048));
        for invalid in [
            "http://example.com/repo",
            "file:///srv/repo",
            "https://",
            "https:///repo",
            "https://user:pass@example.com/repo",
            "https://user@example.com/repo",
            "https://example.com/repo?token=1",
            "https://example.com/repo#frag",
            "https://example.com/re po",
            "https://example.com:8443/path with space",
            "git@:org/repo",
            "git@host:",
            "git@host:org/repo extra",
            "@host:repo",
            "host:repo",
            too_long.as_str(),
        ] {
            assert!(!valid_remote_url(invalid), "expected invalid: {invalid}");
        }
    }

    #[test]
    fn run_git_bodies_cover_push_and_pr() {
        let summary = json!({"cwd": "/w", "branch": "feat", "remote": "origin", "push_to": "origin/feat"});
        let push = run_git_body("push", None, Some(&summary), None).unwrap();
        assert_eq!(push["action"], "push-auto");
        assert_eq!(push["expect"], "origin/feat");
        assert_eq!(push["confirm"], true);
        let pr = run_git_body("pr", None, Some(&summary), None).unwrap();
        assert_eq!(pr["action"], "create-pr");
        assert_eq!(pr["message"], "");
        let pull = run_git_body("pull", None, Some(&summary), None).unwrap();
        assert_eq!(pull["action"], "pull");
        assert!(run_git_body("view-pr", None, Some(&summary), None).is_none());
        assert_eq!(commit_title(Some(&json!({"title": "Fix"})), Some(&summary)), "Fix");
        assert_eq!(
            commit_title(None, Some(&json!({"changed": ["a/x.rs", "b/y.rs"], "changes": 5}))),
            "Update x.rs, y.rs and 2 more"
        );
    }

    #[test]
    fn scripts_cleanup_and_switch_payloads() {
        let scripts = clean_scripts(&[json!({"name": " ", "command": "npm run dev"}), json!({"name": "", "command": ""})]);
        assert_eq!(scripts.len(), 1);
        assert_eq!(scripts_payload(&scripts)["items"].as_array().unwrap().len(), 1);
        let draft = git_cleanup_draft("/w", "main", "feat", &[("feat".into(), "2h".into())], &json!({}));
        assert!(draft["en"].as_str().unwrap().contains("feat"));
        assert!(draft["zh"].as_str().unwrap().contains("主线"));
        let hg = hg_cleanup_draft(
            "/w",
            "/w",
            &json!({"name": "default"}),
            "abc",
            "default",
            "bm",
            &[json!({"bookmark": "bm", "active": true, "node": "abc"})],
            &[],
            &json!({}),
            &json!(null),
        );
        assert!(hg["en"].as_str().unwrap().contains("active"));
        let wt = worktree_cleanup_draft("/w", "git", 8123);
        assert!(wt["en"].as_str().unwrap().contains("port 8123"));
        assert_eq!(trust_payload("/w")["trusted"], true);
        assert_eq!(
            switch_worktree_payload("/a", "/b", json!({"id": "x"}))["snapshot_identity"]["id"],
            "x"
        );
        assert!(switch_branch_payload("/w", " main ", Some("c")).unwrap()["branch"] == "main");
        assert!(switch_branch_payload("/w", "  ", None).is_err());
    }
}
