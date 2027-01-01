"""Git actions the person starts from the page's header and composer: the one-click action (commit, push, open a
pull request), the branch, and a worktree of its own for a new conversation. Nothing here runs for the model."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote

from freehand import checkout_guard, git_worktrees, gitpaths, workbench
from freehand.workbench import (WorkbenchError, filters, git, git_root, push_target, read_git, require, run,
                                status_rows)

_PRS: dict[tuple[str, str], tuple[float, dict[str, Any] | None]] = {}
_PRS_LOCK = threading.Lock()
PR_TTL = 60.0


def web_url(remote: str) -> str | None:
    """The web page of a GitHub (or GitHub-like) remote, for its compare and pull request pages."""
    remote = remote.strip()
    found = (re.fullmatch(r"[\w.-]+@([\w.-]+):([\w./-]+?)(?:\.git)?/?", remote)
             or re.fullmatch(r"(?:https|ssh)://(?:[^@/]+@)?([\w.-]+)(?::\d+)?/([\w./-]+?)(?:\.git)?/?", remote))
    return f"https://{found.group(1)}/{found.group(2)}" if found else None


def _try(root: Path, *args: str) -> str:
    """A read the header makes by itself: nothing the repository's config names is run (workbench.read_git)."""
    try:
        # names=[]: none of the commands the header reads with converts file contents, so no filter applies
        return read_git(root, *args, names=[]).strip()
    except WorkbenchError:
        return ""


def default_branch(root: Path, remote: str) -> str:
    head = _try(root, "symbolic-ref", "--quiet", "--short", f"refs/remotes/{remote}/HEAD") if remote else ""
    if head:
        return head.split("/", 1)[-1]
    branches = set(_try(root, "for-each-ref", "--format=%(refname:short)", "refs/heads").splitlines())
    return next((b for b in ("main", "master", "trunk") if b in branches), "")


def pull_request(root: Path, branch: str) -> dict[str, Any] | None:
    """The open or last pull request of *branch*, through the GitHub CLI when it is installed and signed in. A
    minute's cache: the header asks after every turn, and `gh` asks the network."""
    if not branch or branch.startswith("-") or not shutil.which("gh"):
        return None
    key = (str(root), branch)
    with _PRS_LOCK:
        cached = _PRS.get(key)
        if cached and time.monotonic() - cached[0] < PR_TTL:
            return cached[1]
    found = None
    try:
        out = run(root, ["gh", "pr", "view", branch, "--json", "number,url,state,title"], timeout=8)
        data = json.loads(out)
        if isinstance(data, dict) and data.get("url"):
            found = {k: data.get(k) for k in ("number", "url", "state", "title")}
    except (WorkbenchError, ValueError):
        found = None
    with _PRS_LOCK:
        _PRS[key] = (time.monotonic(), found)
    return found


def forget_pull_request(root: Path, branch: str) -> None:
    with _PRS_LOCK:
        _PRS.pop((str(root), branch), None)


def main_worktree(root: Path) -> Path:
    first = _try(root, "worktree", "list", "--porcelain").split("\n", 1)[0]
    return Path(first[len("worktree "):]).resolve() if first.startswith("worktree ") else root


def _tracking_counts(root: Path) -> tuple[int, int] | None:
    counts = _try(root, "rev-list", "--left-right", "--count", "HEAD...@{upstream}").split()
    if len(counts) == 2:
        return int(counts[0]), int(counts[1])
    return None


def branch_view(root: Path) -> dict[str, Any]:
    # :short can produce heads/name when a tag has the same name. Keep the exact local branch name.
    fmt = "%(HEAD)%(refname:strip=2)%09%(objectname)%09%(committerdate:unix)%09%(upstream:short)"
    refs = read_git(root, "for-each-ref", "--sort=-committerdate", "--format=" + fmt, "refs/heads", names=[])
    commits, dates = {}, {}
    branch = upstream = ""
    require(not refs or refs.endswith("\n"), "Incomplete branch list.", 409)
    for line in refs.split("\n")[:-1]:
        ref, oid, stamp, tracking = line.split("\t")
        name = ref[1:]
        commits[name] = oid
        if stamp.isdigit():
            dates[name] = int(stamp)
        if ref.startswith("*"):
            branch, upstream = name, tracking
    if not branch:  # Unborn branches have no ref; a detached HEAD has no branch.
        branch = read_git(root, "branch", "--show-current", names=[]).strip()
    # Only the current branch needs local tracking counts. Its configured upstream may have gone away.
    counts = _tracking_counts(root) if upstream else None
    if counts is None:
        upstream = ""
    ahead, behind = counts or (0, 0)
    node = commits.get(branch) if branch else read_git(root, "rev-parse", "HEAD", names=[]).strip()
    return {"repo": True, "root": str(root), "branch": branch, "node": node, "branches": list(commits),
            "branch_dates": dates, "branch_commits": commits, "upstream": upstream, "ahead": ahead, "behind": behind}


def cleanup_context(c, cwd: Path) -> dict:
    from freehand import conversation_branch, merge_target

    root = git_root(cwd)
    page = branch_view(root)
    mainline = merge_target.git_target(root, conversation_branch.merge_prefs(c.dir))
    require(mainline in page['branch_commits'], 'Set a local mainline first. 请先设置本地主线分支。', 409)
    return {'root': str(root), 'mainline': mainline, 'branch': page['branch'],
            'branches': {name: page['branch_dates'].get(name) for name in page['branches']},
            'settings': str(c.dir / conversation_branch.FILE)}


def history(root: Path) -> list[dict]:
    if not _try(root, 'rev-parse', '--verify', 'HEAD'):
        return []
    raw = workbench.read_git(root, 'log', '--first-parent', '-30', '-z',
                             '--format=%H%x00%P%x00%ct%x00%an%x00%B', names=[])
    fields = raw.split('\0')
    return [dict(node=node, parents=parents.split(), time=int(stamp), author=author, message=message.strip())
            for node, parents, stamp, author, message in zip(*[iter(fields)] * 5)]


def worktree_view(root: Path) -> dict[str, Any]:
    from freehand import checkout_activity
    view = branch_view(root)
    commits = view.pop("branch_commits")
    dates = view.pop("branch_dates")
    view.pop("branches")
    trees = workbench.listed_worktrees(root)
    checkout_activity.git_trees(root, trees, {commits[name]: stamp for name, stamp in dates.items()})
    main = trees[0]["worktree"] if trees else str(root)
    return {**view, "trees": trees, "main": main, "worktree": main != str(root)}


def summary(cwd: Path, pr: bool = True, *, tab: str = "") -> dict[str, Any]:
    """What the header and the composer show about the repository *cwd* is in, and the one action offered."""
    try:
        root = git_root(cwd)
    except WorkbenchError:
        # A visible tab should report broken installations and damaged checkouts, not hide them as empty.
        if tab and (not shutil.which(workbench.GIT[0]) or not workbench.outside_repository(cwd)):
            raise
        return {"repo": False}
    if tab == "Branches":
        return branch_view(root)
    if tab == "Worktrees":
        return worktree_view(root)
    branch = _try(root, "branch", "--show-current")
    rows = status_rows(root, filters(root))
    files = [r["path"] for r in rows]
    remotes = _try(root, "remote").splitlines()
    upstream = _try(root, "rev-parse", "--abbrev-ref", "@{upstream}")
    if upstream:
        ahead, behind = _tracking_counts(root) or (0, 0)
    else:
        behind = 0
        ahead = int(_try(root, "rev-list", "--count", "HEAD") or 0) if branch else 0
    remote = upstream.split("/", 1)[0] if upstream else ""
    from freehand import remote_choices
    if not upstream and branch and remotes:
        remote, _, _ = remote_choices.git_targets(root, branch, remotes)
    base = default_branch(root, remote)
    primary = main_checkout(root) if (root / '.git').is_file() else None
    main = Path(primary['path']) if primary else root
    refs = _try(root, "for-each-ref", "--sort=-committerdate", "--format=%(refname:short)", "refs/heads")
    branches = [ref.partition("\t")[0] for ref in refs.splitlines()]
    out = {"repo": True, "root": str(root), "branch": branch, "changes": len(files), "upstream": upstream,
           "node": read_git(root, "rev-parse", "--revs-only", "HEAD", names=[]).strip(), "changed": files[:20],
           "ahead": ahead, "behind": behind, "remote": remote, "default": base,
           "web": web_url(_try(root, "remote", "get-url", remote)) if remote else None,
           "worktree": main != root, "main": str(main), "gh": bool(shutil.which("gh")),
           "branches": branches,
           "pr": pull_request(root, branch) if pr and remote and branch and branch != base else None}
    target = push_target(root, branch) if branch and remotes else None
    out["push_to"] = (f"{target[0]}/{target[1][len('refs/heads/'):]}" if target
                      else f"{remote}/{branch}" if remote and branch and not upstream else "")
    if main != root:
        out['main_checkout'] = primary
    if branch and (remotes or upstream):
        out['pull_source'] = pull_source(root, branch)
    if out['push_to']:
        url = push_url(root, target[0] if target else remote)
        out.update(push_endpoint=endpoint(url), push_address=remote_choices.display_address(url))
    out["quick"] = quick_action(out)
    if tab:
        out["remotes"] = remotes
    if tab == "Changes":
        out["files"] = rows
    elif tab == "History":
        out.update(workbench.git_history(root, out["branches"]))
    return out


def quick_action(s: dict[str, Any]) -> dict[str, Any]:
    """The header's one button, after the state of the branch: what most people do next with it. The person still
    confirms what it does (a commit asks for its message, a push or a pull request says where it goes)."""
    def hint(label: str, why: str) -> dict[str, Any]:
        return {"label": label, "action": None, "hint": why}

    if not s.get("repo"):
        return hint("Commit", "This folder is not a Git repository.")
    if not s["branch"]:
        return hint("Commit", "Switch to a branch first (the repository is on a detached HEAD).")
    open_pr = bool(s.get("pr") and str(s["pr"].get("state", "")).upper() == "OPEN")
    on_default = s["branch"] == s.get("default")
    if s["changes"]:
        if not s["remote"] or s["behind"]:
            return {"label": "Commit", "action": "commit"}
        if open_pr or on_default:
            return {"label": "Commit & push", "action": "commit-push"}
        return {"label": "Commit, push & PR", "action": "commit-push-pr"}
    if not s["remote"]:
        return hint("Commit", "Nothing to commit, and no remote to push to.")
    if s["behind"] and s["ahead"]:
        return hint("Sync", "The branch and its upstream have diverged: pull or rebase in the terminal.")
    if s["behind"]:
        return {"label": "Pull", "action": "pull"}
    if s["ahead"]:
        if open_pr or on_default:
            return {"label": "Push", "action": "push"}
        return {"label": "Push & create PR", "action": "push-pr"}
    if open_pr:
        return {"label": "View PR", "action": "view-pr"}
    if not on_default and s.get("upstream"):
        return {"label": "Create PR", "action": "pr"}
    return hint("Up to date", "Nothing to commit or push.")


def commit_all(root: Path, message: str) -> str:
    require(isinstance(message, str) and message.strip(), "Write a commit message.")
    git(root, "add", "--all")
    return git(root, "commit", "-m", message[:10000], timeout=120)


REMOTE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,199}")


def remote_name(raw: Any, remotes: list[str]) -> str:
    """A remote the repository has configured, by its exact name: never an option, an empty or an unknown name."""
    require(isinstance(raw, str) and REMOTE_NAME.fullmatch(raw) and ".." not in raw, "Invalid remote name.")
    require(raw in remotes, "Choose a configured remote.")
    return raw


def _valid_branch(root: Path, name: str) -> bool:
    return bool(name) and not name.startswith("-") and _try(root, "check-ref-format", "--branch", name) == name


def push_plan(root: Path, upstream: Any = None) -> tuple[str, str, str, bool]:
    """Where a push of the current branch goes: (branch, remote, remote branch, set upstream). Read from the
    repository's state alone, so it can be shown before the person confirms and checked again right before."""
    branch = _try(root, "branch", "--show-current")
    require(branch, "Switch to a branch before pushing.")
    require(_valid_branch(root, branch), "Invalid branch name.")
    remotes = _try(root, "remote").splitlines()
    require(remotes, "Add a remote in the Git panel before pushing.")
    if upstream is not None:
        return branch, remote_name(upstream, remotes), branch, True
    if _try(root, "rev-parse", "--abbrev-ref", "@{upstream}"):
        target = push_target(root, branch)
        require(target, "Git's configuration does not name one branch this push would update. Push from a terminal.",
                409)
        into = target[1][len("refs/heads/"):]
        # A branch that tracks another name on its own remote starts tracking the one it is pushed to.
        merge = _try(root, "config", "--get", f"branch.{branch}.merge")
        track = (into == branch and merge != target[1]
                 and target[0] == _try(root, "config", "--get", f"branch.{branch}.remote"))
        return branch, remote_name(target[0], remotes), into, track
    # A newly selected upstream may not yet have a remote-tracking ref. Never replace a separate pull target.
    from freehand import remote_choices
    remote, pull, into = remote_choices.git_targets(root, branch, remotes)
    track = remote == pull and not _try(root, "config", "--get", f"branch.{branch}.remote")
    return branch, remote_name(remote, remotes), into, track


def endpoint(url: str) -> str:
    # Only a fingerprint and a sanitized address belong in the review, not a credential-bearing URL.
    return hashlib.sha256(url.encode()).hexdigest()


def pull_source(root: Path, branch: str) -> dict | None:
    from freehand import remote_choices

    name = _try(root, 'config', '--get', f'branch.{branch}.remote')
    if not name:
        return None
    ref = _try(root, 'config', '--get-all', f'branch.{branch}.merge')
    url = '.' if name == '.' else _try(root, 'remote', 'get-url', '--', name)
    if url and ref.startswith('refs/heads/') and '\n' not in ref:
        return {'remote': name, 'ref': ref, 'endpoint': endpoint(url), 'address': remote_choices.display_address(url)}
    return None


def push_url(root: Path, remote: str) -> str:
    urls = _try(root, 'remote', 'get-url', '--push', '--all', '--', remote).splitlines()
    return urls[0] if len(urls) == 1 else ''


def push_destination(root: Path, upstream=None, expect=None, *, review=None) -> tuple[str, str, str, bool, str]:
    branch, remote, into, track = push_plan(root, upstream)
    if expect is not None:
        require(isinstance(expect, str) and expect == f"{remote}/{into}",
                f"The push target changed to {remote}/{into} after you confirmed. Nothing was pushed; "
                "check the branch and remote, then push again.", 409)
    require(_valid_branch(root, into), "Invalid remote branch name.")
    url = push_url(root, remote)
    require(url, 'Choose a single push destination. 请配置唯一推送地址。', 409)
    if review is not None:
        require(review.get('expected_branch') == branch and review.get('expect') == f'{remote}/{into}'
                and review.get('endpoint') == endpoint(url),
                'Remote target changed. Review it again. 远端目标已改变，请重新确认。', 409)
    return branch, remote, into, track, url


def send_push(root: Path, url: str, node: str, remote: str, ref: str) -> str:
    # An empty source in a push refspec means deletion, not an unborn branch.
    require(node, 'Create an initial commit first. 请先创建首次提交。', 409)
    # A bare URL would reapply pushInsteadOf, while the original alias could acquire more push URLs.
    # Scope one explicit pushurl to this command. Keep Git's own ref mapping for tracking updates.
    name = 'freehand-' + uuid.uuid4().hex
    config = ['-c', 'protocol.ext.allow=never', '-c', f'remote.{name}.pushurl={url}']
    for mapping in _try(root, 'config', '--get-all', f'remote.{remote}.fetch').splitlines():
        config.extend(['-c', f'remote.{name}.fetch={mapping}'])
    try:
        return run(root, [*workbench.GIT, *config, 'push', '--no-follow-tags', '--recurse-submodules=no',
                          '--receive-pack=git-receive-pack', '--', name, f'{node}:{ref}'], timeout=120)
    except WorkbenchError:
        raise WorkbenchError('Push failed. Check remote access. 推送失败，请检查远端权限。', 409) from None


def push(root: Path, upstream: Any = None, expect: Any = None, *, review: dict | None = None) -> str:
    branch, remote, into, track, url = push_destination(root, upstream, expect, review=review)
    node = checked_head(root, review) if review is not None else read_git(root, 'rev-parse', 'HEAD', names=[]).strip()
    out = send_push(root, url, node, remote, f'refs/heads/{into}')
    if track and push_url(root, remote) == url:
        git(root, 'config', '--local', f'branch.{branch}.remote', remote)
        git(root, 'config', '--local', f'branch.{branch}.merge', f'refs/heads/{into}')
    return out


def create_pr(root: Path, title: str = "", body: str = "", expect: Any = None, *, review=None) -> dict[str, Any]:
    """A pull request of the current branch into the default one: with the GitHub CLI when there is one, else the
    compare page in the browser, where the person writes it."""
    s = summary(root, pr=False)
    require(s["branch"] and s["branch"] != s["default"],
            f"Create a branch for this work first: pull requests go into {s['default'] or 'the default branch'}.")
    if not s["upstream"] or s["ahead"]:
        push(root, expect=expect, review=review)
    forget_pull_request(root, s["branch"])
    if s["gh"]:
        args = ["gh", "pr", "create", "--head", s["branch"]]
        args += ["--base", s["default"]] if s["default"] else []
        args += ["--title", title[:300], "--body", body[:20000]] if title.strip() else ["--fill"]
        out = run(root, args, timeout=120)
        url = next((w for w in reversed(out.split()) if w.startswith("https://")), "")
        return {"url": url, "output": out, "created": True}
    require(s["web"], "Install the GitHub CLI (gh), or add a GitHub remote, to open a pull request from here.")
    base, head = quote(s["default"] or "main", safe=""), quote(s["branch"], safe="")
    return {"url": f"{s['web']}/compare/{base}...{head}?expand=1", "created": False}


def branch_name(raw: Any) -> str:
    require(isinstance(raw, str) and raw.strip(), "Name the branch.")
    name = raw.strip()
    require(not name.startswith("-") and len(name) <= 200, "Invalid branch name.")
    return name


def worktree_source(root: Path) -> dict:
    """Only read live refs and names when opening the form, never the display snapshot."""
    from freehand import merge_target

    rows = workbench.registered_worktrees(root, details=True, snapshot=True)
    here = next((row for row in rows if row['path'] == str(root)), None)
    require(here and here['node'].strip('0'), 'Create an initial commit first. 请先创建首次提交。', 409)
    heads, _ = merge_target.local_heads(root)
    names = {Path(row['path']).name for row in rows}
    names.update(name.split('/', 1)[0] for name in heads)
    parent = checkout_guard.worktree_base(root, 'git')
    if parent.is_dir() and parent.resolve() == parent:
        names.update(entry.name for entry in parent.iterdir())
    return {**here, 'reserved': sorted(name for name in names if re.search(r'-[0-9]+$', name))}


def checked_head(root: Path, data: dict) -> str:
    branch = read_git(root, 'branch', '--show-current', names=[]).strip()
    # --revs-only reports an empty list on an unborn branch, where a first commit is still valid.
    node = read_git(root, 'rev-parse', '--revs-only', 'HEAD', names=[]).strip()
    require(branch == data.get('expected_branch') and node == data.get('expected_node'),
            'Checkout changed. Refresh first. 当前分支或提交已变化，请刷新后重试。', 409)
    return node


def check_new_branch(root: Path, name: str) -> None:
    try:
        git(root, "check-ref-format", "--branch", name)
    except WorkbenchError:
        raise WorkbenchError("Invalid branch name.") from None
    require(name not in _try(root, "for-each-ref", "--format=%(refname:strip=2)", "refs/heads").splitlines(),
            f"A branch named {name} already exists. Choose another name.", 409)


def new_worktree(project: Path, branch: str, base: str = "", *, prefer_name: bool = False,
                 directory: str | None = None) -> Path:
    """A worktree of *project*'s repository on *branch* (from *base*, else from what is checked out), in
    ~/.freehand/worktrees/<repository>/: its own files and index, the same history."""
    root = git_root(project)
    branch = branch_name(branch)
    check_new_branch(root, branch)
    if base:
        require(not base.startswith("-"), "Invalid base branch.")
        git(root, "rev-parse", "--verify", "--quiet", base + "^{commit}")
    prefer_name = prefer_name or bool(directory)
    return add_worktree(root, branch, base, prefer_name=prefer_name, directory=directory)


def add_worktree(root: Path, branch: str, base: str, *, prefer_name: bool,
                 directory: str | None = None) -> Path:
    """Publish a checkout for an already validated branch and revision. Git -b still refuses a raced creation."""
    parent = checkout_guard.worktree_base(root, 'git')
    if prefer_name:
        require(parent.resolve() == parent and not parent.is_relative_to(root), "Choose a separate Freehand home.")
    parent.mkdir(parents=True, exist_ok=True)
    if prefer_name:
        target = checkout_guard.worktree_target(parent, directory) if directory else parent / branch.replace('/', '-')
        try:
            target.mkdir()  # Git would otherwise reuse an existing empty directory.
        except FileExistsError:
            require(not directory, "Directory already exists. 工作树目录已存在。", 409)
            target = Path(tempfile.mkdtemp(prefix=target.name + "-", dir=parent))
    else:
        leaf = re.sub(r"[^A-Za-z0-9_.-]", "-", branch)[:60]
        target = parent / (leaf + "-" + format(time.time_ns() % 16**6, "06x"))
    created = target.lstat() if prefer_name else None
    try:
        git(root, "worktree", "add", "-b", branch, str(target), *([base] if base else []), timeout=120)
    except WorkbenchError:
        # A failed command may still have registered a checkout. Release only our own unused reservation.
        if created:
            with contextlib.suppress(OSError, WorkbenchError):
                rows = workbench.registered_worktrees(root, snapshot=True)
                if (rows and all(row['path'] != str(target) for row in rows)
                        and os.path.samestat(created, target.lstat())):
                    target.rmdir()
        raise
    git_worktrees.register(target)
    return target.resolve()


def protect_merge(root: Path, node: str) -> None:
    # --no-overwrite-ignore protects a fast-forward but not Git's three-way merge. Ask Git about
    # untracked files (including ignored ones) only at incoming paths missing from the index.
    incoming = read_git(root, 'diff', '--cached', '--no-renames', '--diff-filter=D', '--name-only', '-z',
                        node, '--', names=[])
    if not incoming:
        return
    require(incoming.endswith('\0') and len(incoming) < 1_000_000, git_worktrees.DIRTY, 409)
    args = ['ls-files', '--others', '-z', '--']
    for paths in gitpaths.batches([*workbench.GIT, *workbench.READ_ONLY, *args], incoming[:-1].split('\0')):
        require(not read_git(root, *args, *paths, names=[]), git_worktrees.DIRTY, 409)


def main_checkout(root: Path) -> dict:
    rows = workbench.registered_worktrees(root, details=True, main_only=True)
    require(rows, 'This conversation is not in a linked worktree.', 409)
    return rows[0]


def merge_back(worktree: Path, review: dict) -> dict[str, Any]:
    """Merge the branch of a linked worktree into the branch checked out in the repository's main folder. Refused,
    not half done, when the main folder has changes of its own; a merge that conflicts is aborted."""
    root = git_root(worktree)
    primary = main_checkout(root)
    require(primary == review.get('main_checkout'), 'Checkout changed. Refresh first.', 409)
    main = Path(primary['path'])
    require(main != root, "This conversation is not in a linked worktree.")
    node = checked_head(root, review)
    branch = review['expected_branch']
    require(branch, "The worktree is not on a branch.")
    require(not branch.startswith("-"), "Invalid branch name.")
    require(not git(root, "status", "--porcelain=v1", "--untracked-files=no").strip(),
            "Commit the worktree's changes first: only commits are merged.", 409)
    target = primary['branch']
    require(target, "The main folder is not on a branch.", 409)
    require(target != branch, "The main folder has this branch checked out already.", 409)
    require(not git(main, "status", "--porcelain=v1", "--untracked-files=no").strip(),
            f"The main folder ({main}) has uncommitted changes. Commit or stash them, then merge again.", 409)
    protect_merge(main, node)
    require(main_checkout(root) == primary, 'Checkout changed. Refresh first.', 409)
    try:
        out = git(main, "merge", "--no-ff", "--no-edit", "--no-overwrite-ignore", node, timeout=120)
    except WorkbenchError as exc:
        _try(main, "merge", "--abort")
        raise WorkbenchError(f"The merge into {target} conflicts, so it was undone; nothing changed in {main}. "
                             f"Merge in a terminal to resolve it.\n\n{exc}", 409) from None
    return {"output": out, "into": target, "main": str(main), "branch": branch}
