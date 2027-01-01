"""The person's workbench: files, Git, terminals and app management."""
from __future__ import annotations

from contextlib import ExitStack
import csv
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Iterator, Literal
from urllib.parse import urlsplit

from freehand import (__version__, attachments, checkout_guard, gitpaths, limits, safepath, session, vcs,
                      workbench_state)
from freehand.git_executable import MAINLINE_FETCH, WORKTREE_LIST, git_command, unsupported_option
from freehand.extensions import compaction_settings
from freehand.runtime import auth, osutil
from freehand.terminals import Terminal


class WorkbenchError(ValueError):
    def __init__(self, message: str, status: int = 400, *, code: str = "workbench") -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def require(condition: Any, message: str, status: int = 400) -> None:
    if not condition:
        raise WorkbenchError(message, status)


def read_json(path: Path) -> dict:
    try:
        value = json.loads(osutil.read_text(path))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def inside(root: Path, raw: str = ".", exists: bool = True) -> Path:
    require(isinstance(raw, str) and not any(ord(c) < 32 for c in raw), "Invalid path.")
    root = root.resolve()
    path = (root / raw).resolve()
    require(path == root or root in path.parents, "That path is outside this working folder.", 403)
    require(not exists or path.exists(), "That path no longer exists.", 404)
    return path


def inventory(root: Path) -> tuple[int, int, bool]:
    size = count = 0
    for folder, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = [d for d in dirs if not (Path(folder) / d).is_symlink()]
        for name in files:
            path = Path(folder) / name
            if path.is_symlink():
                continue
            try:
                size += path.stat().st_size
                count += 1
            except OSError:
                pass
            if count >= 200_000:
                return size, count, True
    return size, count, False


def _session_folders(trash: bool = False) -> Iterator[Path]:
    root = auth.home() / ("trash" if trash else "sessions")
    for folder in root.glob("*"):
        if folder.is_dir() and not folder.is_symlink() and (folder / "session.json").is_file():
            yield folder


def all_records(trash: bool = False) -> list[dict]:
    return [{**session.info(p), "id": p.name, "trash": trash} for p in _session_folders(trash)]


def windows_editor_command(editor: str, path: Path, line: int | None = None) -> list[str] | str:
    """How to start an editor's command on Windows, where it is a .cmd file (code.cmd) that cmd.exe runs. cmd.exe reads
    & | < > ^ in an unquoted argument as its own syntax, so the path is always quoted; a quote cannot occur in a
    Windows file name, and % (which is expanded even inside quotes) is refused."""
    program = shutil.which(editor)
    if not program:
        raise WorkbenchError(f"The {editor} command was not found. Add it to PATH and restart Freehand.", 409)
    goto = line is not None and editor != "zed"
    target = f"{path}:{max(1, line)}" if goto else str(path)
    if not program.lower().endswith((".cmd", ".bat")):
        return [program, "--goto", target] if goto else [program, target]
    if "%" in str(path) or '"' in str(path):
        raise WorkbenchError("This name cannot be passed to the editor on Windows. Use Copy path instead.", 415)
    flag = " --goto" if goto else ""
    return f'"{program}"{flag} "{target}"'


def run(cwd: Path, args: list[str] | str, timeout: int = 20, *, literal: bool = True) -> str:
    try:
        result = subprocess.run(args, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                                encoding="utf-8", errors="replace", timeout=timeout,
                                env={**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
                                     "GIT_LITERAL_PATHSPECS": "1" if literal else "0", "GIT_TERMINAL_PROMPT": "0"})
    except subprocess.TimeoutExpired:
        raise WorkbenchError("The operation timed out. Check the terminal before trying it again.", 409) from None
    except OSError:
        name = args[0] if isinstance(args, list) else "the editor"
        raise WorkbenchError(f"Could not start {name}. Is it installed?", 409) from None
    # Git reports unsupported options as usage errors (129), even when stderr is localized.
    if result.returncode == 129 and "init" in args and any(arg.startswith("--initial-branch=") for arg in args):
        raise WorkbenchError(unsupported_option("git init --initial-branch"), 409)
    if result.returncode == 129 and set(MAINLINE_FETCH).issubset(args):
        raise WorkbenchError("Git does not support the required fetch options (--no-write-fetch-head, --refmap=). "
                             "Upgrade Git or check Freehand's PATH, then restart Freehand. "
                             "Git 不支持所需的拉取参数。请升级 Git 或检查 Freehand 的 PATH，然后重启 Freehand。",
                             409, code="git_fetch_options")
    if result.returncode == 129 and args == git_command(GIT, *WORKTREE_LIST):
        executable = shutil.which(args[0]) or args[0]
        try:
            version = run(cwd, [executable, "--version"], timeout=2).strip().removeprefix("git version ")
        except WorkbenchError:
            version = ""
        installed = f"Git {version}" if version else "Git"
        raise WorkbenchError(f"{installed} ({executable}) does not support git worktree list -z. "
                             "Upgrade Git or check Freehand's PATH, then restart Freehand.", 409) from None
    require(result.returncode == 0, (result.stderr or result.stdout or "The operation failed.")[-4000:], 409)
    return result.stdout[:1_000_000]


GIT = [*session.GIT, "-c", "credential.interactive=false"]
# What reading a repository never needs, and what its own config could otherwise make a read start: hooks (a status
# that refreshes the index runs post-index-change), a signature check (log.showSignature runs gpg.program), an
# external diff. A refresh only reads, so it takes no optional lock and writes no index either.
READ_ONLY = ["--no-optional-locks", "-c", f"core.hooksPath={os.devnull}", "-c", "log.showSignature=false"]


def git(cwd: Path, *args: str, timeout: int = 20) -> str:
    """Git for what the person asked for (commit, push, merge...): their hooks, signing and credentials apply."""
    # Stash uses its own pathspecs to clean untracked files. We never pass user paths to it.
    return run(cwd, git_command(GIT, *args), timeout, literal=args[:1] != ("stash",))


def filters(cwd: Path) -> list[str]:
    """The content filters Git is configured with here (`filter.<name>.clean/smudge/process`), from any config file."""
    try:
        out = subprocess.run([*GIT, "config", "-z", "--includes", "--get-regexp", r"^filter\."], cwd=cwd,
                             stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace",
                             timeout=5, env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")})
    except (OSError, subprocess.SubprocessError):
        return []
    names = set()
    for entry in out.stdout.split("\0"):
        key = entry.split("\n", 1)[0]
        if key.startswith("filter.") and key.count(".") >= 2:
            names.add(key[len("filter."):key.rindex(".")])
    return sorted(names)


def no_filters(names: list[str]) -> list[str]:
    return [arg for name in names for var, value in (("clean", ""), ("smudge", ""), ("process", ""),
                                                      ("required", "false"))
            for arg in ("-c", f"filter.{name}.{var}={value}")]


def read_git(cwd: Path, *args: str, timeout: int = 20, names: list[str] | None = None) -> str:
    """Git that only reads, for what the panels show by themselves (opening, switching, refreshing): no command the
    repository's config names is run. Content filters are turned off, so a file one of them would have to convert
    may look changed; git_status() marks such files as not checked rather than guess."""
    names = filters(cwd) if names is None else names
    return run(cwd, git_command([*GIT, *READ_ONLY, *no_filters(names)], *args), timeout)


def registered_worktrees(cwd: Path, *, details: bool = False, main_only: bool = False,
                         snapshot: bool = False) -> list[dict]:
    # NUL framing preserves spaces, quotes and Unicode; truncated output must not grant access.
    listing = git(cwd, *WORKTREE_LIST, timeout=2)
    if not listing.endswith("\0\0"):
        return []
    rows = []
    blocks = [listing.partition("\0\0")[0]] if main_only else listing[:-2].split("\0\0")
    for block in blocks:
        fields = dict(field.split(" ", 1) if " " in field else (field, "") for field in block.split("\0"))
        raw = fields.get("worktree")
        if raw and (snapshot or ("bare" not in fields and "prunable" not in fields and Path(raw).is_dir())):
            # Git for Windows emits forward slashes; checkout bindings and snapshots use native paths.
            rows.append({"path": raw.replace("/", os.sep),
                         "branch": fields.get("branch", "").removeprefix("refs/heads/")})
            if details:
                rows[-1].update(node=fields.get('HEAD', ''), locked='locked' in fields)
            if snapshot:
                rows[-1].update({k: True for k in ('bare', 'prunable', 'detached') if k in fields})
    return rows


def same_repository(cwd: Path, root: Path) -> bool:
    def identity(folder: Path) -> tuple[Path, Path] | None:
        lines = git(folder, "rev-parse", "--show-toplevel", "--git-common-dir", timeout=2).splitlines()
        if len(lines) != 2 or not all(lines):
            return None
        return (folder / lines[0]).resolve(), (folder / lines[1]).resolve()

    # A stale registration or a replaced/symlinked directory is not an authorization.
    source = identity(cwd)
    return bool(source and root != source[0] and identity(root) == (root, source[1]))


def open_folder(cwd: Path) -> None:
    if osutil.WINDOWS:
        try:
            os.startfile(str(cwd))
        except OSError:
            raise WorkbenchError("Windows could not open this folder. Use Copy path instead.", 409) from None
    else:
        run(cwd, ["/usr/bin/open" if sys.platform == "darwin" else "xdg-open", str(cwd)])


def worktree_folder(cwd: Path, raw: str) -> Path:
    require(isinstance(raw, str), "Select a worktree.")
    target = Path(raw)
    require(target.is_absolute() and target.is_dir() and target.resolve() == target,
            'Worktree folder not found. 工作树目录不存在。', 409)
    if root := vcs.hg_root(cwd):
        from freehand import hgshares
        main = hgshares.main_root(root)
        # Opening a discovered Share must not execute Mercurial in an untrusted directory.
        valid = target == main or hgshares._points_to(target, main)
    else:
        valid = any(w['path'] == raw for w in registered_worktrees(cwd)) and (
            git_root(cwd) == target or same_repository(cwd, target))
    require(valid, 'Not a worktree of this repository. 目标不属于当前仓库。', 409)
    return target


def related_worktree_root(cwd: Path, path: Path) -> Path | None:
    """Allow a resolved reply file only in another live, registered worktree of cwd's repository."""
    try:
        for row in registered_worktrees(cwd):
            root = Path(row["path"]).resolve()
            if root in path.parents and same_repository(cwd, root):
                return root
    except (WorkbenchError, OSError, ValueError, RuntimeError):
        return None
    return None


def outside_repository(folder: Path) -> bool:
    """A failed Git probe alone cannot distinguish a plain folder from a broken or unreadable checkout."""
    try:
        for parent in (folder, *folder.parents):
            if parent.name in ('.git', '.hg'):
                return False
            for name in ('.git', '.hg', 'HEAD'):
                try:
                    (parent / name).lstat()
                except FileNotFoundError:
                    continue
                if name != 'HEAD' or (parent / 'objects').is_dir():  # Also exclude bare Git repositories.
                    return False
    except OSError:
        return False
    return True


def git_root(cwd: Path) -> Path:
    return Path(read_git(cwd, "rev-parse", "--show-toplevel", names=[]).strip()).resolve()


def check_git_binding(c, cwd: Path) -> None:
    # Another service can move this conversation without updating our cached controller.
    require(c.cwd == cwd and c.agent.cfg.get('workdir') == str(cwd)
            and read_json(c.dir / 'session.json').get('cwd') == str(cwd)
            and read_json(c.dir / 'config.json').get('workdir') == str(cwd),
            'Working folder changed. Reopen this conversation. 工作目录已变化，请重新打开对话。', 409)


def git_entry(root: Path, raw: str) -> Path:
    """Git tracks the link at the selected path. Its target may be missing or outside the repository."""
    require(isinstance(raw, str) and not any(ord(c) < 32 for c in raw), "Invalid path.")
    path = root / raw
    require(path.is_relative_to(root) and ".." not in path.parts, "That path is outside this working folder.", 403)
    require(path == root or path.parent.resolve() == path.parent, "Git does not traverse symbolic links.", 403)
    return path


def status_rows(root: Path, names: list[str], *, all_untracked: bool = False) -> list[dict]:
    """`git status`, read only. Submodules are compared by the commit they are at, not by running a status in each
    (their own config is not read). A changed file whose attributes name a filter that was turned off is marked
    `unchecked`: it may not really have changed."""
    untracked = "all" if all_untracked else "normal"
    fields = read_git(root, "status", "--porcelain=v1", "-z", f"--untracked-files={untracked}",
                      "--ignore-submodules=dirty", names=names).split("\0")
    rows = []
    while fields:
        row = fields.pop(0)
        if not row:
            continue
        old = fields.pop(0) if row[0] in "RC" or row[1] in "RC" else None
        rows.append({"index": row[0], "worktree": row[1], "path": row[3:], "from": old})
    if names and rows:
        wanted, filtered = set(names), set()
        paths = [r["path"] for r in rows]
        command = ["check-attr", "-z", "filter", "--"]
        try:
            groups = gitpaths.batches([*GIT, *READ_ONLY, *no_filters(names), *command], paths)
        except gitpaths.TooLong as exc:
            raise WorkbenchError(str(exc), 409) from None
        for group in groups:
            out = read_git(root, *command, *group, names=names).split("\0")
            filtered |= {out[j] for j in range(0, len(out) - 2, 3) if out[j + 2] in wanted}
        for r in rows:
            r["unchecked"] = r["path"] in filtered and r["worktree"] not in "?D"
    return rows


def push_target(root: Path, branch: str, names: list[str] | None = None) -> tuple[str, str] | None:
    """(remote, remote ref) a push of *branch* that has an upstream goes to: the remote Git pushes to
    (branch.<name>.pushRemote, remote.pushDefault, else its upstream's remote), and there the branch it tracks
    when that is the upstream's remote and has this branch's name (or push.default says to push to the upstream),
    else the same name: a branch started from origin/main tracks main, and must not be pushed onto it. Freehand
    pushes exactly this one refspec, so it is also
    what the person is shown before confirming. None without an upstream."""
    if not branch or branch.startswith("-"):
        return None

    def config(key: str) -> str:
        try:
            return read_git(root, "config", "--get", key, names=[]).strip()
        except WorkbenchError:
            return ""

    upstream_remote = config(f"branch.{branch}.remote")
    if not upstream_remote or upstream_remote == ".":
        return None
    remote = config(f"branch.{branch}.pushRemote") or config("remote.pushDefault") or upstream_remote
    merge = config(f"branch.{branch}.merge")
    own = f"refs/heads/{branch}"
    tracked = remote == upstream_remote and merge.startswith("refs/heads/")
    ref = merge if tracked and (merge == own or config("push.default") in ("upstream", "tracking")) else own
    return remote, ref


def listed_worktrees(root: Path) -> list[dict[str, str]]:
    # The desktop's system Git may lack -z. Use the same rows as the panel, not as a grant of file access.
    listing = read_git(root, "worktree", "list", "--porcelain", names=[])
    rows = []
    for block in listing.rstrip("\n").split("\n\n"):
        entry = dict(line.partition(" ")[::2] for line in block.split("\n"))
        if entry.get("worktree"):
            entry["worktree"] = entry["worktree"].replace("/", os.sep)
            rows.append(entry)
    return rows


def git_history(root: Path, branches: list[str]) -> dict:
    log = read_git(root, "log", "-30", "--format=%h%x09%an%x09%ar%x09%s", names=[]) if branches else ""
    return {"log": log, "stashes": read_git(root, "stash", "list", names=[]).splitlines()}


def git_status(cwd: Path) -> dict:
    root = git_root(cwd)
    names = filters(root)
    rows = status_rows(root, names)

    def read(*args: str) -> str:
        return read_git(root, *args, names=[])        # refs and history only: no file contents are converted

    branch = read("branch", "--show-current").strip()
    branches = read("for-each-ref", "--format=%(refname:short)", "refs/heads").splitlines()
    worktrees = listed_worktrees(root)
    upstream, ahead, behind = "", 0, 0
    try:
        upstream = read("rev-parse", "--abbrev-ref", "@{upstream}").strip()
        ahead, behind = map(int, read("rev-list", "--left-right", "--count", "HEAD...@{upstream}").split())
    except WorkbenchError:
        pass
    target = push_target(root, branch, names) if upstream else None
    return {"root": str(root), "branch": branch, "branches": branches, "files": rows,
            "upstream": upstream, "ahead": ahead, "behind": behind, "worktrees": worktrees,
            "push_to": f"{target[0]}/{target[1][len('refs/heads/'):]}" if target else "",
            "remotes": read("remote").splitlines(), **git_history(root, branches)}


def endpoint(value: Any) -> str:
    require(isinstance(value, str), "An endpoint must be a URL.")
    try:
        parsed = urlsplit(value)
        require(parsed.scheme in ("http", "https") and parsed.hostname and not parsed.username
                and not parsed.password and not parsed.query and not parsed.fragment,
                "Use an http(s) endpoint without credentials, query parameters or fragments.")
        require(parsed.scheme == "https" or parsed.hostname in ("127.0.0.1", "localhost", "::1"),
                "Remote endpoints must use HTTPS. HTTP is allowed only on loopback.")
    except ValueError:
        raise WorkbenchError("Invalid endpoint URL.") from None
    return value.rstrip("/")


def parse_mcp(command: str, pairs: str) -> tuple[list[str], dict[str, str]]:
    try:
        argv, entries = osutil.split_command(command), osutil.split_command(pairs)
    except ValueError as exc:
        raise WorkbenchError(f"Check the quotes: {exc}") from None
    require(all("=" in item and item.split("=", 1)[0] for item in entries), "Use NAME=VALUE for each entry.")
    return argv, dict(item.split("=", 1) for item in entries)


def scripts(project: str | None) -> list[dict]:
    """The person's own commands for a project (Run in the header), from their config.json, never from the
    repository: opening a folder runs nothing from it."""
    saved = session.load_settings().get("project_scripts")
    items = saved.get(project) if project and isinstance(saved, dict) else None
    return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []


def save_scripts(project: str, items: Any) -> list[dict]:
    require(isinstance(items, list) and len(items) <= 30, "Save up to 30 scripts.")
    clean = []
    for item in items:
        require(isinstance(item, dict), "Invalid script.")
        name, command = str(item.get("name") or "").strip(), str(item.get("command") or "").strip()
        require(name and command and len(name) <= 60 and len(command) <= 4000 and "\n" not in command,
                "Each script needs a name (up to 60 characters) and one command line.")
        clean.append({"name": name, "command": command})
    saved = session.load_settings().get("project_scripts")
    saved = dict(saved) if isinstance(saved, dict) else {}
    if clean:
        saved[project] = clean
    else:
        saved.pop(project, None)
    session.save_setting("project_scripts", saved)
    return clean


ADVANCED = {"provider", "model", "api_base", "api_key_env", "auth", "reasoning_effort", "gateway",
            "request_extra", "bash_timeout_s", "retry_budget_s", "shell_environment_policy", "request_max_retries",
            "stream_max_retries", "unbounded_connection_retries", "stream_idle_timeout_ms", "compaction",
            "context_window", "max_output_tokens", "image_max_bytes", "model_options", "service_tier"}


def validate_advanced(values: dict) -> None:
    for key, value in values.items():
        if value is None:
            continue
        if key == "compaction":
            compaction_settings.validate(value)
        elif key == "api_base":
            endpoint(value)
        elif key == "gateway":
            require(isinstance(value, dict)
                    and set(value) <= {"api_base", "api_key_env", "accounts", "anthropic_api_base", "model_providers"},
                    "Gateway uses api_base, api_key_env, accounts, anthropic_api_base and model_providers.")
            try:
                session.validate_model_providers(value.get("model_providers", {}))
            except session.SettingsError as exc:
                raise WorkbenchError(str(exc)) from None
            endpoint(value.get("api_base"))
            if "anthropic_api_base" in value:
                endpoint(value["anthropic_api_base"])
            accounts = value.get("accounts", {})
            require(isinstance(accounts, dict) and len(accounts) <= 100
                    and all(isinstance(k, str) and isinstance(v, str) for k, v in accounts.items()),
                    "Gateway accounts must map model prefixes to account names.")
            key_env = value.get("api_key_env", "OPENAI_API_KEY")
            require(isinstance(key_env, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key_env),
                    "Choose the environment variable containing the gateway key.")
        elif key == "provider":
            from freehand.runtime import providers
            require(value in providers.PROVIDERS, "Unknown provider.")
        elif key == "auth":
            require(value in ("auto", "chatgpt", "api_key", "google", "none"), "Unknown authentication method.")
        elif key == "api_key_env":
            require(isinstance(value, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value),
                    "Choose the environment variable containing the API key.")
        elif key == "service_tier":
            require(isinstance(value, str) and 0 < len(value) <= 100 and not any(c.isspace() for c in value),
                    "Service tier must be a nonempty name, or null to leave it unspecified.")
        elif key in ("context_window", "max_output_tokens"):
            require(type(value) is int and 1 <= value <= 100_000_000, f"Invalid {key} token limit.")
        elif key == "image_max_bytes":
            require(type(value) is int and attachments.OUTPUT_MIN <= value <= attachments.OUTPUT_MAX,
                    "Invalid image byte limit.")
        elif key == "model_options":
            require(isinstance(value, dict) and len(value) <= 200, "Model options must be an object of model IDs.")
            allowed = {"context_window", "max_output_tokens", "image_max_bytes", "reasoning_effort",
                       "request_extra", "service_tier"}
            for model, options in value.items():
                require(isinstance(model, str) and 0 < len(model) <= 1000 and isinstance(options, dict)
                        and set(options) <= allowed, "Invalid model options.")
                validate_advanced(options)
        elif key in ("request_extra", "shell_environment_policy"):
            require(isinstance(value, dict), f"{key} must be a JSON object.")
        elif key == "bash_timeout_s":
            require(type(value) in (int, float) and 1 <= value <= 86400, f"{key} must be 1–86400 seconds.")
        elif key == "retry_budget_s":
            # A wait cap, not a timeout: 0 and fractional seconds are meaningful, with no upper bound.
            require(type(value) in (int, float) and math.isfinite(value) and value >= 0,
                    f"{key} must be 0 or more seconds.")
        elif key in ("request_max_retries", "stream_max_retries"):
            require(type(value) is int and 0 <= value <= 100, f"{key} must be 0–100 retries.")
        elif key == "stream_idle_timeout_ms":
            require(type(value) is int and 1 <= value <= 86400000, f"{key} must be 1–86400000 milliseconds.")
        elif key == "unbounded_connection_retries":
            require(type(value) is bool, f"{key} must be true or false.")
        else:
            require(isinstance(value, str) and len(value) <= 1000, f"Invalid {key}.")


def locked(path: Path) -> bool:
    try:
        with session.session_lock_path(path).open("r") as stream:
            try:
                osutil.lock(stream, exclusive=False, blocking=False)
                osutil.unlock(stream)
            except BlockingIOError:
                return True
    except OSError:
        pass
    return False


def require_skill_name(name: str) -> None:
    from freehand import usercommands
    key = name.lower()
    require(usercommands.NAME.fullmatch(key) and key not in usercommands.PAGE_COMMANDS,
            "Use a non-reserved skill name: 1–40 characters (A–Z, a–z, 0–9, _, -), starting with a letter or digit.")


class Workbench:
    def __init__(self, hub: Any) -> None:
        self.hub = hub
        auth.home().mkdir(parents=True, exist_ok=True, mode=0o700)
        self.started = time.time()
        self.terminals: dict[str, Terminal] = {}
        self._activity: dict[Path, tuple[tuple, dict]] = {}
        self.lock = threading.RLock()
        self._checkout_writes = ExitStack()

    def _activity_details(self, path: Path) -> tuple[tuple, dict]:
        # Other windows can replace either file. Cache only the fields a card uses, never the config.
        config, ended = path / "config.json", path / ".state" / "workbench.json"
        stamp = (session._stamp(config), session._stamp(ended))
        cached = self._activity.get(path)
        if cached and cached[0] == stamp:
            return cached
        result = read_json(ended)
        return stamp, {"model": read_json(config).get("model", ""), "outcome": result.get("outcome"),
                       "summary": result.get("summary")}

    def context(self, data: dict) -> tuple[Any, Path]:
        sid = data.get("session")
        require(isinstance(sid, str) and sid, "Open or create a conversation first.", 409)
        c = self.hub.controller(sid)
        cwd = Path(c.agent.cfg.get("workdir") or c.cwd).resolve()
        require(cwd.is_dir(),
          "The working folder is missing. Restore it or start a conversation in another folder.", 409)
        return c, cwd

    def place(self, data: dict) -> tuple[Any, Path, str | None]:
        """A conversation's folder and project, or, before there is a conversation, a project of the sidebar."""
        if data.get("session"):
            c, cwd = self.context(data)
            return c, cwd, session.project_path(session.info(c.dir))
        raw = data.get("folder")
        require(isinstance(raw, str) and raw, "Choose a project first.", 409)
        folder = Path(raw).expanduser().resolve()
        from freehand import project_access
        if not project_access.listed(self.hub, folder, data.get('project_session')):
            raise WorkbenchError("That folder is not a project of the sidebar.", 404, code="unlisted_project")
        return None, folder, str(folder)

    def check_checkout_write(self, root: Path) -> None:
        from freehand.workflow import reservation
        # Keep all accepted destinations reserved until the native operation has returned.
        require(self._checkout_writes.enter_context(reservation(root, shared=True)),
                "Pause the workflow before changing this worktree. 请先暂停工作流，再修改该工作树。", 409)

    def idle_folder(self, cwd: Path, terminals: bool = False, *, exclude: str | None = None,
                    tree_action: Literal["merge", "remove"] | None = None) -> None:
        root = cwd.resolve()
        removing = tree_action == "remove"

        def matches(raw: str | Path | None) -> bool:
            if not raw:
                return False
            path = Path(raw).resolve()
            return checkout_guard.within(path, root) if tree_action else path == root

        if terminals or removing:
            require(not any(matches(t.cwd) and t.process.poll() is None for t in list(self.terminals.values())),
                    "Close terminals in this working folder before moving or removing it.", 409)
        for c in list(self.hub.controllers.values()):
            if matches(c.agent.cfg.get("workdir") or c.cwd):
                c.idle()
        for folder in _session_folders():
            # Removal needs every binding, even idle and archived ones. Other operations only need live owners.
            if folder.name == exclude or (not removing and not locked(folder)):
                continue
            if matches(session._header(folder).get("cwd")) or (
                    tree_action and matches(read_json(folder / "config.json").get("workdir"))):
                require(not removing, "Move active conversations to Trash before removing their worktree.", 409)
                raise WorkbenchError("A session is working in this folder.", 409)

    def remove_git_worktree(self, root: Path, target: Path, *, exclude: str | None = None, verify) -> str:
        require(target != root, "Cannot remove the current worktree.")
        self.idle_folder(target, exclude=exclude, tree_action="remove")
        verify()
        return git(root, "worktree", "remove", "--", str(target))

    def get(self, action: str, data: dict) -> dict:
        from freehand import checkout_activity
        if action == "connections":
            from freehand import connections
            return connections.overview()
        if action == "state":
            return workbench_state.read()
        if action == "health":
            return {"version": __version__, "pid": os.getpid(), "started": self.started,
                    "busy": self.hub.busy(), "build": self.hub.build, "home": str(auth.home()),
                    "git": bool(shutil.which("git")), "disk_free": shutil.disk_usage(auth.home()).free,
                    "ui_bytes": workbench_state.size(), "terminals": len(self.terminals),
                    "config_ok": self.config_problem() is None, "config_error": self.config_problem()}
        if action == "trash":
            return {"items": [{"id": s["id"], "title": s.get("title"), "cwd": s.get("cwd"),
                               "updated": s.get("updated")} for s in all_records(True)]}
        if action == "workspaces":
            records = all_records() + all_records(True)
            rows = []
            for path in sorted((auth.home() / "workspaces").glob("*")):
                if not path.is_dir() or path.is_symlink():
                    continue
                size, count, cut = inventory(path)
                owners = [{"id": s["id"], "title": s.get("title"), "trash": s["trash"]} for s in records
                          if Path(s.get("cwd") or "/").resolve() == path.resolve()]
                rows.append({"id": path.name, "path": str(path), "bytes": size, "files": count,
                             "partial": cut, "owners": owners})
            return {"items": rows, "free": shutil.disk_usage(auth.home()).free}
        if action in ("usage", "tasks"):
            from freehand import ui                 # here, not at the top: ui is heavy and imports half the package
            rows = []
            seen = json.loads(workbench_state.read().get("freehand.seen", "{}"))
            # Filter before resolving missing titles: a headless job can have a large untitled transcript.
            names = None
            if action == "tasks":
                unloaded = session.unloaded_projects()
                sessions = self.hub.listed_sessions(
                    lambda s: bool(s.get("interactive")) and session.project_path(s) not in unloaded)
                projects = self.hub.projects(self.hub.cwd, limit=10**6, found=sessions, sessions=False)
                names = {p["path"]: p["name"] for p in projects}
            else:
                sessions = self.hub.listed_sessions()
            activity = {}
            for s in sessions:
                row = self.hub.row(s, names)
                meta = s.get("meta") or {}
                row["busy"] = row["busy"] or locked(s["path"])
                if action == "tasks":
                    entry = self._activity_details(s["path"])
                    activity[s["path"]] = entry
                    ended = entry[1]
                    row["model"] = ended["model"]
                else:
                    ended = read_json(s["path"] / ".state" / "workbench.json")
                outcome = ended.get("outcome")
                state = outcome or meta.get("status", "")
                if not row["busy"] and meta.get("status") == "running":
                    state = "interrupted"
                if action == "usage":
                    config = read_json(s["path"] / "config.json")
                    service = ui.service_text(config, str(meta.get("auth") or ""))
                    # A plan's cost is what the same use would cost by key, not a token bill.
                    row.update(cost=meta.get("cost_usd", 0), cost_known=meta.get("cost_known", True),
                               model=config.get("model", ""), service=service, plan=service in ui.PLAN_SERVICES,
                               input=meta.get("input_tokens", 0), output=meta.get("output_tokens", 0))
                row.update(status=state, seen=seen.get(s["id"], 0),
                           summary=str(ended.get("summary") or "") if outcome == state else "")
                c = self.hub.controllers.get(s["id"])
                if row["busy"]:                         # for Activity: since when, and what it is at now
                    live = (c.agent.meta if c else None) or meta
                    row.update({"since": (c and (c.asked_at or c.elsewhere_since)) or s.get("asked") or s["updated"],
                                "doing": c.doing if c and c.busy else None,
                                "steps": live.get("model_calls", 0), "commands": live.get("bash_calls", 0)})
                rows.append(row)
            if action == "tasks":
                self._activity = activity  # drop deleted conversations after each complete scan
                return {"items": rows}
            return {"items": rows,
              "note": "Local session estimates, not a provider bill or remaining subscription quota."}
        if action == "limits":
            rows = []
            for cred in self.hub.credentials():      # a service nothing can report on has no row: none is made up
                found = limits.read(cred["id"], data.get("fresh") == "1") if cred["present"] else None
                if found:
                    rows.append({"id": cred["id"], "name": cred["name"], **found})
            return {"items": rows}
        if action == "model-metadata":
            model = data.get("model", "")
            require(isinstance(model, str) and len(model) <= 500, "Invalid model ID.")
            return {"model": model, "metadata": session.model_metadata(model)}
        if action == "advanced":
            settings = session.read_settings()
            settings["compaction"] = compaction_settings.defaults(settings)
            # Arbitrary request bodies may contain credentials. Only the routing/knob allowlist is returned.
            return {"values": {k: v for k, v in settings.items() if k in ADVANCED},
                    "defaults": {"models": session.DEFAULT_MODELS,
                                 "reasoning_effort": session.DEFAULT_CONFIG["reasoning_effort"]},
                    "providers": ["openai-responses", "openai-chat", "anthropic", "copilot"]}
        if action == "skills":
            root = auth.home() / "skills"
            rows = []
            for path in sorted(root.glob("*/SKILL.md")):
                if path.is_symlink() or path.parent.is_symlink() or path.stat().st_size > 1_000_000:
                    continue
                rows.append({"name": path.parent.name, "text": path.read_text(encoding="utf-8"), "path": str(path)})
            return {"items": rows}
        if action in ("project-info", "project-branches", "project-remotes", "project-commits", "project-agents",
                      "project-references", "project-skills"):
            from freehand.extensions import project_memory
            from freehand import gitflow, hgflow, project_rules, task_panel, worktree_snapshot
            controller, cwd, project = self.place(data)
            if controller:
                require(action == "project-references", "Choose a project folder.")
            else:
                require(project and cwd.is_dir(), "Choose a project folder.")
            if action == "project-skills":
                from freehand import project_skills
                return project_skills.catalog(cwd)
            if action == "project-references":
                return project_memory.suggestions(cwd, controller, data.get('prefix'))
            if action == "project-remotes":
                from freehand import remote_choices
                return remote_choices.project_panel(cwd)
            if action == "project-commits":
                from freehand import commit_stats
                return commit_stats.read(cwd, data)
            if action == "project-branches":
                if root := vcs.hg_root(cwd):
                    return {"root": str(root), **hgflow.branch_view(root)}
                return gitflow.branch_view(git_root(cwd))
            if action == "project-agents":
                if "name" not in data:
                    return project_rules.catalog(cwd)
                try:
                    return {"text": project_rules.read(cwd, data["name"])}
                except (UnicodeError, OSError) as exc:
                    raise WorkbenchError(str(exc)) from None
            info = worktree_snapshot.project_info(cwd)
            info["trusted"] = session.trust(cwd)
            info["additional_directories"] = [str(path) for path in session.additional_directories(cwd)]
            try:
                info.update(task_panel.location(cwd, task_panel.project_settings(project)))
            except (ValueError, OSError) as exc:
                info["directory_error"] = str(exc)
            return {**info, "scripts": scripts(project), "memory": project_memory.read(project)}
        if action == "worktree-source":
            from freehand import gitflow
            _, cwd, _ = self.place(data)
            require(data.get("cwd") == str(cwd), "The working folder changed.", 409)
            return gitflow.worktree_source(git_root(cwd))
        if action == "worktree-snapshot":
            from freehand import worktree_snapshot
            controller, cwd, _ = self.place(data)
            require(not controller or data.get('cwd') == str(cwd), worktree_snapshot.STALE, 409)
            if controller:
                snapshot = worktree_snapshot.read(cwd)
                if snapshot.get("root"):
                    snapshot["workflow_active"] = self.hub.workflow.uses_worktree(Path(snapshot["root"]))
                return snapshot
            result = worktree_snapshot.draft(cwd)
            if data.get('parent') and result['repo']:
                from freehand import child_checkout
                try:
                    result['child'] = child_checkout.suggestion(cwd, data['parent'], result)
                except (WorkbenchError, vcs.HgError, OSError) as exc:
                    result['child'] = {'error': str(exc)}
            return result
        if action == "checkout-picker":
            from freehand import checkout_picker, conversation_branch
            controller, cwd, project = self.place(data)
            require(not controller or data.get("cwd") == str(cwd), "The working folder changed.", 409)
            if data.get('picker') == 'hg-mainline-bookmarks':
                from freehand import hg_merge_target
                return hg_merge_target.mainline_bookmarks(cwd, draft=not controller)
            if not controller and data.get('picker') in ('draft', 'hg-refs'):
                from freehand import checkout_draft
                if data['picker'] == 'hg-refs':
                    return checkout_draft.hg_refs(cwd, data)
                return checkout_draft.choices(cwd)
            if controller and data.get('picker') == 'targets':
                from freehand import merge_target
                from freehand.control_events import ControlError
                if data.get('candidates') == '1':
                    from freehand import hg_merge_target
                    return hg_merge_target.candidates(cwd, data.get('mainRoot', ''), refresh=data.get('refresh') == '1')
                summary = data.get('summary') == '1'
                try:
                    if not summary and data.get('snapshot') == '1' and not vcs.hg_root(cwd):
                        result = merge_target.menu_snapshot(controller, cwd, data.get('refresh') == '1')
                    else:
                        result = merge_target.choices(controller, cwd, menu=not summary)
                except ControlError as exc:
                    if not summary:
                        raise
                    # The composer needs the configuration warning even when no mainline can be read.
                    root = vcs.hg_root(cwd)
                    return {'repo': True, 'cwd': str(cwd), 'root': str(root or git_root(cwd)),
                            'vcs': 'hg' if root else 'git', 'branch_error': str(exc)}
            else:
                result = checkout_picker.choices(cwd, data.get("picker"), session=bool(controller),
                                                 project=bool(project), refresh=data.get('refresh') == '1')
            return conversation_branch.describe(controller, cwd, result)
        if action in ("git-summary", "scripts"):
            controller, cwd, project = self.place(data)
            if action == "scripts":
                return {"items": scripts(project), "project": project}
            from freehand import conversation_branch

            def describe(result):
                if tab and result.get("root"):
                    result["workflow_active"] = self.hub.workflow.uses_worktree(Path(result["root"]))
                return conversation_branch.describe(controller, cwd, result)

            # Reuse the composer's status read. Only a session can request details of its visible tab.
            tab = data.get("tab", "") if controller else ""
            if tab:
                require(data.get("cwd") == str(cwd), "The working folder changed.", 409)
            if root := vcs.hg_root(cwd):
                if not tab and shutil.which("hg") is None:
                    return {"repo": False}
                from freehand import hgflow, hgshares
                if tab == "Branches":
                    result = {"repo": True, "vcs": "hg", "root": str(root), "cwd": str(cwd), **hgflow.branch_view(root)}
                    return describe(result)
                if tab == "Worktrees":
                    result = hgshares.locations(root, panel=True)
                    result["occupancy"] = checkout_activity.occupancy([w["path"] for w in result["worktrees"]])
                    page = {"repo": True, "vcs": "hg", "root": str(root), "cwd": str(cwd), **result}
                    return describe(page)
                result = {**hgflow.summary(root), "cwd": str(cwd)}
                if result.get("error"):
                    return result
                if tab == "Changes":
                    result["files"] = hgflow.files(root)
                elif tab == "History":
                    result["history"] = hgflow.history(root)
                elif tab == "Remotes":
                    from freehand import remote_choices
                    result['remotePanel'] = remote_choices.panel(root, result['branch'], main=hgshares.main_root(root))
                    result['paths'] = [{'name': r['name'], 'url': r['url']} for r in result['remotePanel']['items']]
                if not controller:
                    # A new conversation can have a Share selected before it has a bound directory.
                    result.update(hgshares.locations(root, include_saved=True))
                return describe(result)
            from freehand import gitflow
            result = gitflow.summary(cwd, pr=tab != 'Remotes' and data.get("pr") != "0", tab=tab)
            if tab == 'Remotes' and result['repo']:
                from freehand import remote_choices
                result['remotePanel'] = remote_choices.panel(Path(result['root']), result['branch'],
                                                             remotes=result['remotes'])
            if controller and result["repo"]:
                result["cwd"] = str(cwd)
                if tab == "Worktrees":
                    paths = [w["worktree"] for w in result["trees"]]
                    result["occupancy"] = checkout_activity.occupancy(paths)
            return describe(result)
        c, cwd = self.context(data)
        if action == "worktree-cleanup-preview":
            from freehand import tree_delete
            require(data.get("cwd") == str(cwd), tree_delete.CHANGED, 409)
            return tree_delete.cleanup_preview(self.hub, c, cwd, data.get("path"))
        if action == "git-cleanup-context":
            from freehand import gitflow
            require(str(cwd) == data.get("cwd"), "The working folder changed.", 409)
            require(not vcs.hg_root(cwd), "Branch cleanup is only available for Git.")
            return gitflow.cleanup_context(c, cwd)
        if action == "hg-cleanup-context":
            from freehand import hgflow
            require(str(cwd) == data.get("cwd"), "The working folder changed.", 409)
            root = vcs.hg_root(cwd)
            require(root is not None, "Branch cleanup here requires Mercurial.")
            return hgflow.cleanup_context(c, cwd, root)
        if action == "files":
            base = c.dir if data.get("root") == "session" else cwd
            folder = inside(base, data.get("path") or ".")
            require(folder.is_dir(), "Select a directory.")
            rows = []
            for path in sorted(folder.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
                if len(rows) >= 2000:
                    break
                if path.name in (".git", ".hg") or not (path.resolve() == base or base in path.resolve().parents):
                    continue
                try:
                    stat = path.stat()
                    rows.append({"name": path.name, "path": str(path), "directory": path.is_dir(),
                                 "bytes": stat.st_size, "modified": stat.st_mtime, "symlink": path.is_symlink()})
                except OSError:
                    pass
            return {"root": str(base), "folder": str(folder), "items": rows, "cut": len(rows) == 2000}
        if action == "vcs-review":
            from freehand import conflicts
            require(str(cwd) == data.get("cwd"), "Refresh the version control panel.", 409)
            require(data.get("view") in ("conflicts", "conflict"), "Unknown review view.")
            require(not vcs.hg_root(cwd), "Conflict review is only available for Git.")
            root = git_root(cwd)
            if data["view"] == "conflict":
                return conflicts.review(root, data.get("path"))
            return {"paths": list(conflicts.unresolved(root))}
        if action == "hg-info":
            from freehand import hgflow
            root = vcs.hg_root(cwd)
            require(root and data.get("cwd") == str(cwd), "Refresh the Mercurial panel.", 409)
            return hgflow.details(root, data)
        if action in ("git", "git-commit", "git-diff") and (root := vcs.hg_root(cwd)):
            from freehand import hgflow, hgshares
            if action == "git":
                status = hgflow.status(root)
                locations = hgshares.locations(root, status)
                users = checkout_activity.occupancy([w["path"] for w in locations["worktrees"]])
                return {**status, "cwd": str(cwd), **locations, "occupancy": users}
            return hgflow.diff(root, data, action == "git-commit")
        if action == "git":
            try:
                status = git_status(cwd)
            except WorkbenchError:
                if not shutil.which(GIT[0]) or not outside_repository(cwd):
                    raise
                return {"repo": False}
            users = checkout_activity.occupancy([w["worktree"] for w in status["worktrees"]])
            return {**status, "cwd": str(cwd), "occupancy": users}
        if action == "git-commit":
            revision = data.get("commit", "")
            require(isinstance(revision, str) and re.fullmatch(r"[a-fA-F0-9]{4,64}", revision), "Invalid commit ID.")
            patch = read_git(git_root(cwd), "-c", "core.quotePath=false", "show", "--no-ext-diff", "--no-textconv",
                             "--no-color", revision, "--")
            return {"patch": patch[:400_000], "cut": len(patch) > 400_000}
        if action == "git-diff":
            root = git_root(cwd)
            file = git_entry(root, data.get("path") or ".")
            path = str(file.relative_to(root))
            staged = data.get("staged") == "1"
            if data.get("untracked") == "1" and file.is_symlink():
                patch = "+" + os.readlink(file)
            elif data.get("untracked") == "1":
                require(file.exists(), "That path no longer exists.", 404)
                require(file.is_file() and file.stat().st_size <= 1_000_000,
                  "This file is too large to show as a diff.")
                try:
                    patch = "\n".join("+" + line for line in file.read_text(encoding="utf-8").splitlines())
                except UnicodeError:
                    patch = "Binary file. Open the file preview instead."
            else:
                patch = read_git(root, "-c", "core.quotePath=false", "diff", "--no-ext-diff", "--no-textconv",
                                 "--no-color", "--ignore-submodules=dirty", *(["--cached"] if staged else []),
                                 "--", path)
            return {"patch": patch[:400_000], "cut": len(patch) > 400_000, "path": path}
        if action == "terminals":
            return {"items": [t.read(int(data.get("after") or 0)) for t in self.terminals.values()
                              if t.owner == c.dir.name and (not data.get("id") or data["id"] == t.id)]}
        if action == "csv":
            path = inside(cwd, data.get("path", ""))
            require(path.is_file() and path.stat().st_size <= 2_000_000, "CSV preview is limited to 2 MB.")
            try:
                text = path.read_text(encoding="utf-8-sig")
            except UnicodeError:
                raise WorkbenchError("CSV must be UTF-8 encoded.") from None
            delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
            rows = []
            for row in csv.reader(io.StringIO(text), delimiter=delimiter):
                rows.append(row[:100])
                if len(rows) > 1000:
                    break
            return {"rows": rows[:1000], "cut": len(rows) > 1000, "path": str(path)}
        raise WorkbenchError("Not found.", 404)

    @staticmethod
    def config_problem() -> str | None:
        try:
            session.read_settings()
        except session.SettingsError as exc:
            return str(exc)
        return None

    def _check_switch(self, c) -> list[Terminal]:
        require(session.project_path(session.info(c.dir)), "Select a project conversation first.", 409)
        owned = [t for t in self.terminals.values() if t.owner == c.dir.name]
        require(not any(t.process.poll() is None for t in owned),
                "Close this conversation’s terminals before switching worktrees.", 409)
        return owned

    def _switch(self, c, cwd: Path, data: dict, *, move=None) -> dict:
        owned = self._check_switch(c)
        move = move or c.switch_worktree
        if root := vcs.hg_root(cwd):
            from freehand import hgshares
            state = hgshares.switch(move, cwd, root, data)
        else:
            row = next((r for r in registered_worktrees(cwd) if r["path"] == data.get("path")), None)
            require(row, "Not a registered worktree of this repository. 目标不是当前仓库的有效工作树。", 409)
            target = Path(row["path"])
            require(target == target.resolve() and same_repository(cwd, target),
                    "Choose another registered worktree of this repository.", 409)
            state = move(cwd, target, row["branch"])
        self.hub.scheduler.revoke(c.dir.name)
        for term in owned:
            term.close()
            self.terminals.pop(term.id, None)
        return state

    def post(self, action: str, data: dict) -> dict:
        if action in ("state", "endpoint-key", "advanced", "connection", "connection-models", "limits-install"):
            return self._post(action, data)
        if action in ("restore", "flow"):
            # Match the scheduler’s lock order when restoring or managing tasks.
            with self.hub.workflow.lock, self.lock:
                return self._post(action, data)
        with self.lock, self._checkout_writes:
            if action == "git" and data.get("action") in (
                    "switch", "branch", "branch-create", "bookmark-activate", "use-current-branch"):
                from freehand import conversation_branch
                return conversation_branch.change(self, data)
            return self._post(action, data)

    def _post(self, action: str, data: dict) -> dict:
        if action == "project-init":
            from freehand import project_init
            return project_init.create(self, data)
        if action in ("connection", "connection-models"):
            from freehand import connections
            if action == "connection-models":
                return connections.models(data, self.hub.cwd)
            return connections.mutate(data)
        if action == "limits-install":           # minutes of npm: not under the lock the other actions share
            require(data.get("confirm") is True, "Confirm the installation first.")
            return limits.install(str(data.get("service") or ""))
        if action == "state":
            result = workbench_state.patch(data.get("changes"), data.get("client", ""), data.get("seq", 0))
            # A failed save must leave the follow-up available on the next open.
            receipts = data.get("returns")
            if isinstance(receipts, dict):
                for return_id, sid in receipts.items():
                    controller = self.hub.controllers.get(sid) if isinstance(sid, str) else None
                    if controller is not None:
                        with controller.lock:
                            controller.pending_returns.pop(return_id, None)
            return result
        if action == "restore":
            name = data.get("id")
            require(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_.-]+", name), "Invalid trash entry.")
            source = inside(auth.home() / "trash", name)
            require(source.is_dir() and (source / "session.json").is_file(), "Not a session.")
            target = session.sessions_dir() / name
            require(not target.exists(), "A session already has this name; nothing was overwritten.", 409)
            from freehand import workflow
            task = workflow.load_task(source)
            if task:
                self.hub.workflow.restore(source, target, task, data.get("client"))
            else:
                cwd = Path(read_json(source / "config.json").get("workdir") or source)
                with checkout_guard.binding(cwd, restore=True):
                    session.set_flow_pin(source, False)
                    shutil.move(str(source), str(target))
            return {"id": name}
        if action == "cleanup":
            root = auth.home() / "workspaces"
            path = inside(root, data.get("id", ""))
            require(path.parent == root.resolve() and path.is_dir(), "Select a workspace.")
            require(data.get("confirm") == path.name, "Type the workspace ID to confirm removal.")
            refs = [s for s in all_records() + all_records(True)
                    if Path(s.get("cwd") or "/").resolve() == path.resolve()]
            require(not refs,
              "This workspace is still owned by sessions (including Trash). Restore or remove them first.",
                    409)
            self.idle_folder(path, terminals=True)
            # By its own name under the folder, not the resolved path: a link there is removed, never followed.
            safepath.remove(root, root / path.name)
            return {"ok": True}
        if action == "purge":
            name = data.get("id")
            require(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_.-]+", name), "Invalid trash entry.")
            require(data.get("confirm") == name, "Type the session ID to permanently delete it.")
            path = inside(auth.home() / "trash", name)
            require((path / "session.json").is_file(), "Not a session.")
            trash = auth.home() / "trash"
            require(not (trash / name).is_symlink(), "Not a session.")
            safepath.remove(trash, trash / name)
            return {"ok": True}
        if action == "endpoint-key":
            name, key = data.get("name"), data.get("key")
            require(isinstance(name, str) and re.fullmatch(r"[A-Z_][A-Z0-9_]{0,100}", name),
                    "Use an uppercase environment-variable name, such as CUSTOM_API_KEY.")
            require(key is None or isinstance(key, str) and 0 < len(key.strip()) <= 20000, "Invalid API key.")
            auth.Store().set_api_key(name, key.strip() if key else None)
            return {"ok": True}
        if action == "advanced":
            values = data.get("values")
            require(isinstance(values, dict) and not (set(values) - ADVANCED), "Unknown advanced setting.")
            require(len(json.dumps(values)) <= 100_000, "Settings are too large.")
            validate_advanced(values)
            with session._settings_lock():
                settings = session.read_settings()
                for key, value in values.items():
                    if value is None:
                        settings.pop(key, None)
                    else:
                        settings[key] = value
                session.sync_connection(settings)
                session.write_settings(settings)
            return {"ok": True}
        if action == "skill":
            name = data.get("name", "")
            require(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,80}", name),
                    "Use letters, numbers, dots, underscores or dashes for the skill name.")
            root = auth.home() / "skills"
            path = inside(root, name, exists=False)
            require(path.parent == root.resolve() and not path.is_symlink(), "Invalid skill folder.")
            target = path / "SKILL.md"
            require(not target.is_symlink(), "A linked skill cannot be edited here.")
            if data.get("remove"):
                require(data.get("confirm") is True, "Confirm removal.")
                target.unlink()
            else:
                text = data.get("text")
                raw = text.encode() if isinstance(text, str) else b""
                require(0 < len(raw) <= 1_000_000, "Skill text is empty or too large.")
                meta, _ = session._parse_header(session._skill_lines(io.BytesIO(raw)))
                require_skill_name(meta.get("name") or name)
                require(not target.exists() or data.get("replace") is True,
                  "This skill exists. Confirm replacement.", 409)
                path.mkdir(parents=True, exist_ok=True)
                temp = path / ".SKILL.md.tmp"
                temp.write_text(text, encoding="utf-8")
                os.replace(temp, target)
            return {"ok": True}
        if action == "repair-config":
            require(data.get("confirm") is True and self.config_problem(), "Only an invalid config can be reset here.")
            path = session.settings_path()
            backup = path.with_name(f"config.recovery-{time.time_ns()}.json")
            path.rename(backup)
            session.write_settings({})
            return {"backup": str(backup)}
        if action == "scripts":
            _, _, project = self.place(data)
            require(project, "Project scripts belong to a project; this conversation has none.", 409)
            return {"items": save_scripts(project, data.get("items"))}
        if action in ("project-sources", "project-agents", "project-memory", "project-skills"):
            from freehand import task_panel
            controller, cwd, project = self.place(data)
            require(not controller and project and cwd.is_dir(), "Choose a project folder.")
            if action == "project-skills":
                from freehand import project_skills
                try:
                    return project_skills.operate(cwd, data)
                except (OSError, UnicodeError) as exc:
                    raise WorkbenchError(str(exc), 409) from None
            if action == "project-memory":
                from freehand.extensions import project_memory
                return project_memory.save(project, data)
            if action == "project-agents":
                from freehand import project_rules
                try:
                    return {"text": project_rules.save(cwd, data)}
                except OSError as exc:
                    raise WorkbenchError(str(exc)) from None
            with task_panel.locked():
                return task_panel.location(cwd, task_panel.project_settings(project), data)
        address_actions = {'remote-add', 'remote-edit', 'remote-remove'}
        if action == 'git' and data.get('session') and data.get('action') in address_actions:
            raise WorkbenchError('Manage remote addresses in Project → Remotes. 请在项目的远程仓库分页管理地址。', 409)
        if action == "git" and not data.get("session"):
            _, cwd, _ = self.place(data)
            require(data.get("expected_cwd") == str(cwd) and session.trust(cwd) is True,
                    "Select a trusted project first. 请先选择受信任的项目。", 403)
            allowed = {"worktree-add", "worktree-remove"} | address_actions
            if vcs.hg_root(cwd):
                allowed.update({"worktree-register", "worktree-forget", "worktree-hide", "worktree-dismiss"})
                if data.get('action') in ('remote-add', 'remote-remove'):
                    require(data.get('mainPaths') is True, 'Choose the project repository.', 409)
            require(data.get("action") in allowed, "Select a conversation first.", 409)
        else:
            c, cwd = self.context(data)
        if action in ('ai-commit', 'ai-worktree'):
            from freehand.extensions import auto_commit
            key = 'aiCommit' if action == 'ai-commit' else 'aiWorktree'
            return auto_commit.set_enabled(c, cwd, data, key)
        if action == 'merge-target':
            from freehand import merge_target
            if not vcs.hg_root(cwd):
                check_git_binding(c, cwd)
            return merge_target.operate(self, c, cwd, data)
        if action == "hg-discover":
            from freehand import checkout_activity, hgshares
            root = vcs.hg_root(cwd)
            require(root and data.get("expected_cwd") == str(cwd), "Refresh the Mercurial panel.", 409)
            locations = hgshares.locations(root, scan=True)
            locations["occupancy"] = checkout_activity.occupancy([w["path"] for w in locations["worktrees"]])
            return locations
        if action == "flow":
            from freehand.commands import flow
            return flow.operate(self.hub, c, data)
        if action == "dispatch":
            from freehand.commands import dispatch
            return dispatch.operate(self.hub, c, data)
        if action == "worktree-after-turn":
            from freehand.commands import worktree_switch
            return worktree_switch.queue(self, c, cwd, data)
        if action == "switch-worktree":
            from freehand import conversation_branch, worktree_snapshot
            require(not c.workflow_stage, conversation_branch.FLOW_CHECKOUT, 409)
            worktree_snapshot.verify_selection(cwd, data)
            require(data.get("from") == str(cwd), "The working folder changed. Refresh and try again.", 409)
            return {"state": self._switch(c, cwd, data)}
        if action == "terminal":
            operation = data.get("action")
            if operation == "start":
                require(len(self.terminals) < 12,
                        "Close a terminal before opening another (maximum 12).", 409)
                command, name = data.get("command"), data.get("name")
                require(command is None or (isinstance(command, str) and len(command) <= 4000),
                        "A script is one command line of up to 4000 characters.")
                term = Terminal(cwd, c.dir.name)
                term.name = str(name)[:60] if isinstance(name, str) else ""
                self.terminals[term.id] = term
                if command:
                    term.write(command.strip() + "\r")
                return term.read()
            term = self.terminals.get(data.get("id"))
            require(term and term.owner == c.dir.name, "No such terminal in this session.", 404)
            if operation == "input":
                require(isinstance(data.get("text"), str), "Terminal input must be text.")
                term.write(data["text"])
            elif operation == "resize":
                term.resize(int(data.get("rows", 30)), int(data.get("cols", 100)))
            elif operation == "close":
                term.close()
                self.terminals.pop(term.id)
            else:
                raise WorkbenchError("Unknown terminal operation.")
            return {"ok": True}
        if action == "open-folder":
            if "worktree" in data:
                cwd = worktree_folder(cwd, data["worktree"])
            open_folder(cwd)
            return {"ok": True}
        if action == "editor":
            editor = data.get("editor") or "code"
            require(editor in ("code", "cursor", "windsurf", "zed"), "Choose a supported editor.")
            target = inside(cwd, data.get("path") or ".")
            line = int(data.get("line") or 1)
            args: list[str] | str = [editor, str(target)]
            if osutil.WINDOWS:
                args = windows_editor_command(editor, target, line if target.is_file() else None)
            elif target.is_file() and editor != "zed":
                args = [editor, "--goto", f"{target}:{max(1, line)}"]
            run(cwd, args)
            return {"ok": True}
        if action in ("save-as", "promote"):
            self.idle_folder(cwd)
            source = inside(cwd, data.get("path") or ".")
            raw = data.get("destination")
            require(isinstance(raw, str) and (raw.startswith("~") or os.path.isabs(raw)),     # C:\... on Windows
                    "Choose an absolute destination path.")
            target = Path(raw).expanduser().resolve()
            require(not target.exists(),
              "The destination already exists. Choose a new name; nothing was overwritten.", 409)
            require(target.parent.is_dir(), "The destination's parent folder does not exist.")
            require(target != source and source not in target.parents, "Choose a destination outside the source.")
            if action == "promote":
                require(session.project_path(session.info(c.dir)) is None,
                  "Only No project workspaces can be moved here.")
                require(source == cwd, "Move the whole workspace, not a subdirectory.")
            if action == "promote" and data.get("move"):
                self.idle_folder(cwd, terminals=True)
                require(data.get("confirm") is True, "Confirm moving the files; the old conversation stays in place.")
                refs = [s for s in all_records() + all_records(True)
                        if Path(s.get("cwd") or "/").resolve() == cwd]
                require(len(refs) == 1, "This workspace is shared with another conversation or Trash entry. "
                        "Copy it instead, so the other conversation keeps its files.", 409)
                require(not (cwd / ".git").is_file(), "This is a linked worktree. Manage its location in Git instead.")
                require(not (cwd / ".hg/sharedpath").exists(), "Manage this Hg Share from the main project.")
                shutil.move(str(cwd), str(target))
                cwd.mkdir(parents=True, exist_ok=True)
                self.hub.list_project(str(target), True)
                return {"path": str(target), "needs_trust": True, "original_kept": False}
            # Never follow links out of the selected tree while exporting an artifact.
            if source.is_dir():
                shutil.copytree(source, target, symlinks=True, ignore=shutil.ignore_patterns(".git", ".hg"))
            else:
                shutil.copy2(source, target)
            if action == "promote":
                # Preserve the old working directory/context. The new project gets a fresh conversation.
                self.hub.list_project(str(target), True)
                return {"path": str(target), "needs_trust": True, "original_kept": True}
            return {"path": str(target)}
        if action == "git":
            from freehand import worktree_snapshot
            operation = data.get("action")
            hg_root = vcs.hg_root(cwd)
            if hg_root or operation != "worktree-remove":
                worktree_snapshot.verify_selection(cwd, data)
            require(data.get("expected_cwd", str(cwd)) == str(cwd),
                    "The working folder changed. Review the Git operation again.", 409)
            if data.get("action") == "worktree-remove" and "cleanup_confirmation" in data:
                from freehand import tree_delete
                require(data.get("session") and data.get("expected_cwd") == str(cwd), tree_delete.CHANGED, 409)
                # Only the target is retired; the requesting conversation may be running in another checkout.
                return tree_delete.retire_confirmed_share(self.hub, c, cwd, data)
            root = hg_root or git_root(cwd)
            if (operation in ("stage", "unstage", "discard", "resolve-file", "stash", "stash-pop", "add",
                              "commit", "commit-all", "commit-push", "merge", "merge-ref", "switch", "branch",
                              "branch-create", "branch-close", "bookmark-activate", "bookmark-deactivate")
                    or (operation == "create-pr" and data.get("message"))
                    or (operation == "pull" and not hg_root)
                    or (operation == "merge-back" and hg_root)):
                self.check_checkout_write(root)
            if hg_root:
                self.idle_folder(cwd)
                from freehand import hgshares
                result = hgshares.operate(self, root, data)
                if data.get("action") in ("worktree-remove", "worktree-dismiss", "worktree-forget"):
                    worktree_snapshot.removed(cwd, data, result)
                return result
            from freehand import gitflow
            if operation in address_actions or operation in ("remote-select", "fetch"):
                self.idle_folder(cwd)
            else:
                self.idle_folder(root, tree_action="merge")
            message = data.get("message")
            committing = operation in ("commit", "commit-all", "commit-push") or (
                operation == "create-pr" and isinstance(message, str) and message.strip())
            if data.get("session") and not committing:
                check_git_binding(c, cwd)
            paths = data.get("paths") or []
            require(isinstance(paths, list) and all(isinstance(p, str) for p in paths), "Invalid paths.")
            paths = [str(git_entry(root, p).relative_to(root)) for p in paths]
            ref = str(data.get("branch") or "")
            if operation in ("commit-push", "push-auto", "create-pr", "merge-back", "pull", "push"):
                require(data.get("confirm") is True, "Confirm the remote operation.")
            panel_row = operation in ("stage", "unstage", "switch", "stash", "stash-pop") and "expected_node" in data
            if committing or panel_row or operation in ("push-auto", "create-pr", "merge-back", "pull", "push",
                                                        "merge", "branch-new", "branch-delete", "discard"):
                require(data.get("expected_cwd") == str(cwd) and data.get("expected_root") == str(root),
                        "The working folder changed. Review the Git operation again.", 409)
            if panel_row or operation in ("branch-new", "branch-delete", "discard", "pull"):
                gitflow.checked_head(root, data)
            if operation == "resolve-file":
                from freehand import conflicts
                return conflicts.resolve(root, data)
            if operation in ("stage", "unstage", "discard"):
                require(paths, "Select at least one file.")
                if operation == "stage":
                    out = git(root, "add", "--", *paths)
                elif operation == "unstage":
                    try:
                        git(root, "rev-parse", "--verify", "HEAD")
                        out = git(root, "restore", "--staged", "--", *paths)
                    except WorkbenchError:
                        out = git(root, "rm", "--cached", "--", *paths)
                else:
                    require(data.get("confirm") is True, "Confirm discarding these unstaged changes.")
                    out = git(root, "restore", "--worktree", "--", *paths)
            elif committing or operation == "create-pr":
                out = ""
                if operation in ("commit-push", "create-pr"):
                    gitflow.push_destination(root, review=data)
                if committing:
                    with c.session_lock():
                        check_git_binding(c, cwd)
                        gitflow.checked_head(root, data)
                        if operation == "commit":
                            require(isinstance(message, str) and message.strip(), "Write a commit message.")
                            out = git(root, "commit", "-m", message[:10000], timeout=120)
                        else:
                            out = gitflow.commit_all(root, message)
                    if operation in ("commit-push", "create-pr"):
                        node, *parents = read_git(root, "rev-list", "--parents", "-1", "HEAD", names=[]).split()
                        require((parents[0] if parents else "") == data["expected_node"],
                                "Checkout changed. Refresh first.", 409)
                        data = {**data, "expected_node": node}
                if operation == "commit-push":
                    out += gitflow.push(root, review=data)
                if operation == "create-pr":
                    gitflow.checked_head(root, data)
                    return {**gitflow.create_pr(root, str(data.get("title") or ""), str(data.get("body") or ""),
                                                review=data), "commit": out}
            elif operation == "merge-back":
                self.check_checkout_write(gitflow.main_worktree(root))
                return gitflow.merge_back(root, data)
            elif operation in ('remote-select', 'remote-edit', 'remote-remove'):
                from freehand import remote_choices
                return remote_choices.configure(root, data)
            elif operation == "remote-add":
                from freehand import remote_choices
                name = data.get("name", "")
                require(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name),
                        "Choose a valid remote name.")
                require(data.get("confirm") is True, "Confirm the remote configuration change.")
                url = data.get("url", "")
                remote_choices.git_url(url)
                out = git(root, "remote", "add", name, url)
            elif operation == "branch-new":
                name = gitflow.branch_name(data.get("branch"))
                out = git(root, "branch", "--no-track", "--", name)
            elif operation == "branch-delete":
                git(root, "check-ref-format", "--branch", ref)
                require(data.get("confirm") is True and not ref.startswith("-"), "Confirm deleting the merged branch.")
                out = git(root, "branch", "--delete", "--", ref)
            elif operation in ("push", "push-auto"):
                upstream = data.get("upstream") if operation == "push" else None
                out = gitflow.push(root, upstream=upstream or None, review=data)
            elif operation == "fetch":
                require(data.get("confirm") is True, "Confirm the remote operation.")
                out = git(root, "fetch", timeout=120)
            elif operation == "pull":
                # Keep Git's configured fetch and upstream mapping, but never let pull overwrite ignored files.
                source = gitflow.pull_source(root, data["expected_branch"])
                require(source and source == data.get("pull_source"), "Checkout changed. Refresh first.", 409)
                git(root, "check-ref-format", source["ref"])
                git(root, "fetch", "--", source["remote"], source["ref"], timeout=120)
                tip = read_git(root, "rev-parse", "--verify", "FETCH_HEAD", names=[]).strip()
                self.idle_folder(root, tree_action="merge")
                check_git_binding(c, cwd)
                gitflow.checked_head(root, data)
                require(gitflow.pull_source(root, data["expected_branch"]) == source,
                        "Checkout changed. Refresh first.", 409)
                out = git(root, "merge", "--ff-only", "--no-overwrite-ignore", tip, timeout=120)
            elif operation in ("switch", "branch", "merge", "worktree-add"):
                git(root, "check-ref-format", "--branch", ref)
                require(not ref.startswith("-"), "Invalid branch.")
                if operation == "worktree-add":
                    if "directory" in data:
                        require(checkout_guard.valid_directory(data["directory"]), "Choose a single directory name.")
                        base = gitflow.checked_head(root, data)
                        target = gitflow.new_worktree(root, ref, base, directory=data["directory"])
                        self.hub.list_project(str(target), True)
                        return {"path": str(target)}
                    parent = auth.home() / "worktrees"
                    parent.mkdir(parents=True, exist_ok=True)
                    target = parent / (re.sub(r"[^A-Za-z0-9_.-]", "-", ref)[:60] + "-" + str(time.time_ns()))
                    out = git(root, "worktree", "add", "-b", ref, str(target))
                    from freehand import git_worktrees
                    git_worktrees.register(target)
                    self.hub.list_project(str(target), True)
                    return {"output": out, "path": str(target)}
                if operation == "merge":
                    require(ref.startswith("refs/heads/") and ref != "refs/heads/" + str(data.get("expected_branch")),
                            "Choose another local branch.")
                    node = read_git(root, "rev-parse", "--verify", ref, names=[]).strip()
                    require(node == data.get("source_node"),
                            "Source branch changed. 来源分支已变化，请刷新。", 409)
                    gitflow.protect_merge(root, node)
                    gitflow.checked_head(root, data)
                    out = git(root, "merge", "--no-edit", "--no-overwrite-ignore", node, timeout=120)
                    return {"output": out}
                switch = ['switch', '--no-overwrite-ignore', ref]
                if operation == 'switch' and data.get('candidate'):
                    name = 'refs/heads/' + ref
                    found = read_git(root, 'for-each-ref', '--format=%(refname)', name, names=[])
                    require(name in found.splitlines(),
                            'Branch no longer available. Refresh branches. 分支已失效，请刷新分支。', 409)
                    switch.insert(1, '--no-guess')
                out = git(root, *(switch if operation == "switch" else ["switch", "-c", ref]), timeout=120)
            elif operation == "worktree-remove":
                raw = data.get("path")
                require(isinstance(raw, str), "Select a worktree.")
                target = Path(raw).resolve()
                require(data.get("confirm") is True, "Confirm removing the clean worktree.")
                from freehand import git_worktrees, tree_delete

                def verify() -> None:
                    worktree_snapshot.verify_selection(cwd, data)
                    rows = registered_worktrees(root)
                    require(any(w["path"] == str(target) for w in rows[1:]), "Unknown worktree.", 409)
                    record = git_worktrees.verified(Path(rows[0]["path"]), target, managed=False)
                    git_worktrees.check_clean(target, record)

                try:
                    with checkout_guard.publication(blocking=False):
                        tree_delete.occupants(self.hub, target, "", [])
                        result = {"output": self.remove_git_worktree(root, target, verify=verify)}
                except checkout_guard.Busy:
                    raise WorkbenchError("The worktree is busy. Please try again shortly.", 409) from None
                worktree_snapshot.removed(cwd, data, result)
                return result
            elif operation in ("stash", "stash-pop"):
                out = git(root, "stash", *(["push", "-u"] if operation == "stash" else ["pop"]))
            else:
                raise WorkbenchError("Unknown Git operation.")
            return {"output": out}
        raise WorkbenchError("Not found.", 404)

    def terminals_running(self) -> bool:
        return any(t.process.poll() is None for t in list(self.terminals.values()))

    def close(self) -> None:
        for term in list(self.terminals.values()):
            term.close()
