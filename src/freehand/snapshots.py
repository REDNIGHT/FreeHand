"""Per-turn snapshots of the working directory, for /undo.

Every folder worked in has one private git repository under ~/.freehand/snapshots/, shared by all its sessions: its
work tree is the folder, and before every turn the current files are committed there; /undo compares that
checkpoint with the files now and restores what the turn changed. A session only keeps the list of its own
checkpoints (snapshots.json), so a second session in a folder adds what changed, not another copy of everything.
In a git repository the private one borrows the project's object store (objects/info/alternates): files the project
has committed are already there and are not stored again. The project may drop what it has not committed (a file that
was staged and then unstaged), so the store keeps its own copy of that. Nothing is ever written
to the project's own repository, index or branches. Files the project's .gitignore excludes are not snapshotted (and
so not restored); a checkpoint lists them, so that undo does not take one for a new file once the rules change.
Sessions from before this keep their own <session>/snapshots.git.
"""
from __future__ import annotations

import contextlib
import difflib
import hashlib
import itertools
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import time
import uuid
from collections.abc import Iterable
from pathlib import Path, PurePath, PurePosixPath
from typing import Any

from freehand import gitpaths, safepath, session, vcs
from freehand.git_executable import SNAPSHOT_ADD, git_command, unsupported_option
from freehand.runtime import osutil

# Apply to old trees as well as new snapshots, even if a project negates a gitignore pattern.
NO_HG = (":(exclude,icase,glob)**/.hg", ":(exclude,icase,glob)**/.hg/**")
TIMEOUT_S = 30
# Left out of snapshots: a file larger than this (data, media, archives: rarely what a turn edits, and copying them
# into every session cost seconds before the first model call and hundreds of megabytes per session), and what
# can be made again. A file once left out stays out for the session, so undo never mistakes it for a new file.
MAX_FILE_BYTES = 10 * 1024**2
MIN_FREE_BYTES = 512 * 1024**2
DOWNLOAD_SUFFIXES = (".part", ".crdownload", ".download")
PIN = "refs/freehand/"
ALWAYS_LEFT_OUT = ["node_modules/", ".venv/", "venv/", "__pycache__/", "*.pyc", ".mypy_cache/", ".pytest_cache/",
                   ".ruff_cache/", ".tox/", ".DS_Store"]
# The project's own .git/config is read by rev-parse here, and core.fsmonitor there would run a command it names.
GIT = ("git", "-c", "core.fsmonitor=false", "-c", "core.quotePath=false")   # paths as they are: 说明.md, not "\350…"
LEFT_OUT = "left out: "                          # the last line of a checkpoint's message, before a JSON list of paths
IDENTITY = ["-c", "user.name=freehand", "-c", "user.email=freehand@localhost", "-c", "commit.gpgsign=false"]


class SnapshotError(Exception):
    pass


class SnapshotIndexError(session.SettingsError):
    """An interactive index is unreadable or a rewind has not published its replacement."""


REWIND_INCOMPLETE = "Rewind incomplete. Some changes may be saved. Check the conversation, files and rewind index."


class SnapshotTimeout(SnapshotError):
    pass


class SnapshotConflict(SnapshotError):
    """Someone changed the same lines a turn changed. Nothing was restored; force=True overwrites *paths*."""

    def __init__(self, paths: list[str]) -> None:
        self.paths = paths
        shown = ", ".join(paths[:10]) + (f" and {len(paths) - 10} more" if len(paths) > 10 else "")
        super().__init__(f"{shown} changed after the agent edited {'them' if len(paths) > 1 else 'it'}, in the same "
                         "places. Nothing was restored, so those changes are kept.")


class SnapshotBlocked(SnapshotError):
    """Files that could not be put back afterwards sit where a file is to return. Nothing was restored, forced or
    not: the person moves *paths* away first."""

    def __init__(self, paths: list[str]) -> None:
        self.paths = paths
        shown = ", ".join(paths[:10]) + (f" and {len(paths) - 10} more" if len(paths) > 10 else "")
        many = len(paths) > 1
        super().__init__(f"{shown} {'are' if many else 'is'} in the way of {'files' if many else 'a file'} the agent "
                         f"removed, and {'hold' if many else 'holds'} files that could not be put back afterwards. "
                         f"Nothing was restored. Move {'them' if many else 'it'} somewhere else, then try again.")


def _folder_key(workdir: Path) -> str:
    return hashlib.sha256(str(workdir.resolve()).encode("utf-8")).hexdigest()[:16]


def store_for(workdir: Path) -> Path:
    """The folder's snapshot repository, shared by every session that works in it."""
    try:
        from freehand.runtime.auth import home
        root = home()
    except ImportError:                              # pragma: no cover  (the runtime copied without its package)
        root = Path.home() / ".freehand"
    key = _folder_key(workdir)
    return root / "snapshots" / f"{workdir.resolve().name or 'root'}-{key}"


def ignores_case(folder: Path) -> bool:
    """Whether names in *folder* ignore case, as on a Windows drive in WSL. An entry with a letter in its name tells
    (the same file under the name with its case swapped); the folder's own name speaks for its parent, as a fallback."""
    try:
        entries = list(itertools.islice(folder.iterdir(), 200))
    except OSError:
        return False
    for path in [*entries, folder]:
        swapped = path.name.swapcase()
        if swapped == path.name:
            continue
        try:
            own = os.lstat(path)
        except OSError:
            continue
        try:
            other = os.lstat(path.with_name(swapped))
        except OSError:
            return False
        return (own.st_dev, own.st_ino) == (other.st_dev, other.st_ino)
    return False


def _at_root(folder: PurePath) -> bool:
    return folder.is_absolute() and folder.parent == folder


def warm_async(workdir: Path) -> threading.Thread:
    """Prepare only a cold shared store. Opening a project must not create a session or an undo point."""
    def run() -> None:
        try:
            store = _Store(workdir, store_for(workdir))
            # Never scan Freehand's private state, even when a parent of FREEHAND_HOME is trusted.
            home = store.git_dir.parent.parent.resolve()
            if store.disabled or not osutil.can_lock():
                return
            if home.is_relative_to(workdir.resolve()) or workdir.resolve().is_relative_to(home):
                return
            if (store.git_dir / "HEAD").exists() or session.trust(workdir) is not True:
                return
            with store._locked(blocking=False):
                # A terminal, another tab or the actual first turn may already have started the scan.
                if not (store.git_dir / "HEAD").exists():
                    store._stage(warm=True)
        except (OSError, SnapshotError, session.SettingsError):
            pass  # Optional: the first turn always makes its own attempt.

    thread = threading.Thread(target=run, name="freehand-snapshot-warm", daemon=True)
    thread.start()
    return thread


class _Store:
    def __init__(self, workdir: Path, git_dir: Path) -> None:
        self.git_dir = git_dir
        self.workdir = workdir
        self.disabled: str | None = None
        self._permanent_disabled = False
        self._consecutive_timeouts = 0
        self.overwritten: tuple[str, list[str]] | None = None   # (commit of the files before, paths) after force
        self.lock = threading.RLock()                # a diff asked for from another thread while a turn checkpoints
        self._held = 0                               # how deep this process is inside the file lock
        self._flocked = False
        self._ignore_case: bool | None = None
        home = Path.home().resolve()
        root = workdir.resolve()
        private = session.sessions_dir().parent.resolve()
        self._private = private.relative_to(root) if private.is_relative_to(root) else None
        self._exclude = list(NO_HG)
        if self._private:
            self._exclude.append(f":(exclude,literal){self._private.as_posix()}")
        if root in (home, private) or _at_root(root) or ".hg" in (p.lower() for p in root.parts):
            self.disabled = f"undo is off when working directly in {workdir}"
            self._permanent_disabled = True

    def _clear_stale_index_lock(self) -> None:
        try:
            (self.git_dir / "index.lock").unlink(missing_ok=True)
            (self.git_dir / "warm-index.lock").unlink(missing_ok=True)
        except OSError:
            pass

    @contextlib.contextmanager
    def _locked(self, *, blocking: bool = True, cleanup: bool = True) -> Any:
        """One git at a time in the repository: across threads (the lock) and across processes (a file lock, as the
        terminal and the browser may work in the same folder at once)."""
        with self.lock:
            if self._held:
                self._held += 1
                try:
                    yield
                finally:
                    self._held -= 1
                return
            self.git_dir.mkdir(parents=True, exist_ok=True)
            with open(self.git_dir / "freehand.lock", "a+") as f:
                flocked = False
                try:
                    if osutil.can_lock():
                        osutil.lock(f, blocking=blocking)
                        flocked = True
                except OSError:   # pragma: no cover  (no file lock: the thread lock still holds)
                    if not blocking:
                        raise
                self._held = 1
                self._flocked = flocked
                try:
                    if flocked and cleanup:
                        self._clear_stale_index_lock()
                    yield
                finally:
                    self._held = 0
                    self._flocked = False

    def _command(self, *args: str) -> list[str]:
        # The repository sits on FREEHAND_HOME's file system. Where the work tree's ignores case and that one does
        # not (a Windows drive in WSL), git must compare names as the work tree does: otherwise a case-only rename
        # looks like a new file beside the old one, and undo deletes the only copy. Given on every call, so
        # repositories made before this are covered too.
        if self._ignore_case is None:
            self._ignore_case = ignores_case(self.workdir)
        case = ["-c", "core.ignorecase=true"] if self._ignore_case else []
        # Snapshot blobs must keep the original bytes, not Git for Windows' global checkout preferences.
        prefix = [*GIT, *case, "-c", "core.autocrlf=false", f"--git-dir={self.git_dir}",
                  f"--work-tree={self.workdir}", *IDENTITY]
        return git_command(prefix, *args)

    def _batches(self, command: list[str], paths: list[str]) -> list[list[str]]:
        try:
            return [command + group for group in gitpaths.batches(self._command(*command), paths)]
        except gitpaths.TooLong as exc:
            raise SnapshotError(str(exc)) from None

    def _checkout_plan(self, sources: dict[str, list[str]]) -> list[list[str]]:
        # Validate every batch before the first deletion, including the longer :(literal) form.
        plan = []
        for source, paths in sources.items():
            plan.extend(self._batches(["checkout", source, "--"], [f":(literal){p}" for p in paths]))
        return plan

    def _git(self, *args: str, check: bool = True, warm: bool = False, stdin: str | None = None,
             objects: Path | None = None, staging: Path | None = None) -> str:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        if objects:
            env["GIT_OBJECT_DIRECTORY"] = str(objects)
        if warm:
            env["GIT_INDEX_FILE"] = str((self.git_dir / "warm-index").resolve())
        with self._locked():
            try:
                command = self._command(*args) if staging is None else self._command(f"--work-tree={staging}", *args)
                out = subprocess.run(command, cwd=staging or self.workdir, capture_output=True, encoding="utf-8",
                                     errors="replace", timeout=TIMEOUT_S, env=env, input=stdin)
            except FileNotFoundError:
                self._permanent_disabled = True
                raise SnapshotError("git is not installed") from None
            except subprocess.TimeoutExpired:
                if self._flocked:
                    self._clear_stale_index_lock()
                raise SnapshotTimeout(f"snapshot took longer than {TIMEOUT_S}s (too many files?)") from None
        if check and out.returncode != 0:
            if out.returncode == 129 and args[-len(SNAPSHOT_ADD):] == SNAPSHOT_ADD:
                raise SnapshotError(unsupported_option("git add --pathspec-from-file --pathspec-file-nul"))
            raise SnapshotError((out.stderr or out.stdout).strip()[:500])
        return out.stdout

    def _stage(self, *, warm: bool = False, only: list[str] | None = None) -> list[str]:
        """Git must only read bounded copies: a download can grow between the scan and git add."""
        try:
            if shutil.disk_usage(self.git_dir).free < MIN_FREE_BYTES:
                raise SnapshotError("Not enough disk space for a file snapshot (512 MiB reserve).")
        except OSError as exc:
            raise SnapshotError(f"Cannot check free space for a file snapshot: {exc}") from None
        try:
            with tempfile.TemporaryDirectory(prefix="stage-", dir=self.git_dir) as scratch:
                return self._stage_changes(Path(scratch).resolve(), warm, only)
        except OSError as exc:
            raise SnapshotError(str(exc)) from None

    def _stage_changes(self, staging: Path, warm: bool, only: list[str] | None) -> list[str]:
        if not (self.git_dir / "HEAD").exists():
            self._git("init", "-q")
            (self.git_dir / "info").mkdir(exist_ok=True)
            with open(self.git_dir / "info" / "exclude", "a", encoding="utf-8", newline="\n") as f:
                f.write("\n".join(ALWAYS_LEFT_OUT) + "\n")
            (self.git_dir / "workdir").write_text(str(self.workdir.resolve()) + "\n", encoding="utf-8")
            self._borrow_objects()
        # Clean filters and text conversions could change the bytes (and their size) after the bounded read.
        attrs = self.git_dir / "info" / "attributes"
        if not attrs.exists():
            attrs.write_text("* -text -crlf -filter -ident -working-tree-encoding\n", encoding="utf-8")
        prepared = self.git_dir / "warm-index"
        index = self.git_dir / "index"
        reuse = not warm and prepared.is_file() and not index.exists()
        ignored = set()
        if reuse:
            try:
                # Tagged entries let us check Hg exclusions on cached paths but stat only changed/new files.
                paths = self._git("ls-files", "-t", "--cached", "--modified", "--others", "--exclude-standard",
                                  "-z", "--", *self._exclude, warm=True).split("\0")
                ignored = set(self._git("ls-files", "--cached", "--ignored", "--exclude-standard", "-z",
                                        warm=True).split("\0")[:-1])
                cached = {p[2:] for p in paths if p.startswith("H ")}
                others = [p[2:] for p in paths if p.startswith(("C ", "? "))]
            except SnapshotError:
                # A failed background scan must not disable the first real checkpoint.
                prepared.unlink(missing_ok=True)
                reuse = False
        scoped = only and not reuse and index.is_file()
        if scoped:
            # Capture only paths this restore owns, including tracked deletions.
            scan = ["ls-files", "-t", "--cached", "--modified", "--others", "--exclude-standard", "-z",
                    "--", *self._exclude]
            batches = self._batches(scan, [f":(literal){p}" for p in only])
            rows = [row for args in batches for row in self._git(*args).split("\0") if row]
            cached = {row[2:] for row in rows if row.startswith("H ")}
            others = [row[2:] for row in rows]
        elif not reuse:
            cached = set() if warm else set(self._git("ls-files", "-z").split("\0"))
            others = self._git("ls-files", "--modified", "--others", "--exclude-standard", "-z", "--",
                               *self._exclude).split("\0")[:-1]
        warm_index = warm or reuse
        remove = set()
        if self._private:
            # An existing index may already contain session data or even this store's own objects.
            tracked = self._git("ls-files", "--cached", "-z", "--", f":(literal){self._private.as_posix()}",
                                warm=warm_index)
            remove.update(tracked.split("\0")[:-1])
            cached -= remove
        hg_root = vcs.hg_root(self.workdir)
        omitted = self._hg_exclusions(itertools.chain(cached, others), hg_root).copy()
        if self._private:
            omitted.add(self._private.as_posix() + "/")
        # A permanently excluded file no longer appears in ls-files. Keep marking it at later boundaries too.
        exclude = self.git_dir / "info" / "exclude"
        rules = osutil.read_text(exclude).splitlines() if exclude.is_file() else []
        left_out = {re.sub(r"\\(.)", r"\1", rule[1:]) for rule in rules if rule.startswith("/")}
        big = {p for p in cached if p.lower().endswith(DOWNLOAD_SUFFIXES)}
        remove.update(cached & (omitted | ignored | big | left_out))
        added, links = [], {}
        for path in dict.fromkeys(p.rstrip("/") for p in others):
            if path in remove or path in omitted or path in left_out:
                continue
            source = self.workdir / path
            try:
                info = source.lstat()
            except (FileNotFoundError, NotADirectoryError):
                remove.add(path)
                continue
            safepath.check_within(self.workdir, source)
            target = safepath.check_within(staging, staging / path)
            if stat.S_ISDIR(info.st_mode):
                if (source / ".git").exists():
                    if head := self._nested_head(path):
                        links[path] = head
                        continue
                    omitted.add(path + "/")
                remove.add(path)  # A file was replaced by a directory.
                continue
            if stat.S_ISLNK(info.st_mode):
                target.parent.mkdir(parents=True, exist_ok=True)
                target.symlink_to(os.readlink(source))
            elif not self._copy_bounded(source, target, info):
                remove.add(path)
                big.add(path)
                continue
            added.append(path)
        if big and not warm:
            # Only the size at send time counts towards the permanent exclusions for this store.
            with open(exclude, "a", encoding="utf-8", newline="\n") as f:
                f.write("".join("/" + _literal(p) + "\n" for p in big))
            self.left_out = getattr(self, "left_out", 0) + len(big)
        if remove:
            self._git("update-index", "--force-remove", "-z", "--stdin", warm=warm_index,
                      stdin="\0".join(remove) + "\0")
        for path, head in links.items():
            self._git("update-index", "--add", "--replace", "--cacheinfo", "160000", head, path, warm=warm_index)
        if added:
            # Hg has no Git objects to borrow. Stream the first large import into a pack.
            bulk = hg_root and not reuse and len(others) > 256 and not index.exists()
            options = ("-c", "core.bigFileThreshold=0") if bulk else ()
            self._git(*options, *SNAPSHOT_ADD, warm=warm_index, staging=staging,
                      stdin="".join(f":(literal){p}\0" for p in added))
            if not hg_root:
                self._keep_uncommitted(set(added), warm_index)
        if reuse:
            osutil.replace(prepared, index)
        return sorted(omitted | left_out | big)

    @staticmethod
    def _copy_bounded(source: Path, target: Path, info: os.stat_result) -> bool:
        if (not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE_BYTES
                or source.name.lower().endswith(DOWNLOAD_SUFFIXES)):
            return False
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(source, flags), "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return False
            data = stream.read(info.st_size + 1)
        if len(data) != info.st_size:
            return False
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        if info.st_mode & stat.S_IXUSR:
            target.chmod(0o700)
        return True

    def _hg_exclusions(self, paths: Iterable[str], root: Path | None) -> set[str]:
        # Old private indexes can already track metadata. Never remove anything from the actual work tree.
        omitted: set[str] = set()
        roots = {root} if root else set()
        for path in paths:
            if ".hg" not in path.lower():
                continue
            parts = path.split("/")
            for i, name in enumerate(parts):
                if name.lower() == ".hg":
                    omitted.add(path)
                    roots.add(self.workdir.joinpath(*parts[:i]))
                    break
                if name == ".hgignore":
                    roots.add(self.workdir.joinpath(*parts[:i]))
        for root in roots:
            if not (root / ".hgignore").is_file() or not (root / ".hg").is_dir():
                continue
            try:
                # Mercurial handles regexp/glob syntax, includes and, importantly, tracked exceptions.
                ignored = vcs.hg(root, "status", "-ni0")
            except vcs.HgError as exc:
                raise SnapshotError(str(exc)) from None
            for name in ignored.split("\0"):
                if name and (root / name).is_relative_to(self.workdir):
                    omitted.add((root / name).relative_to(self.workdir).as_posix())
        self._hg_omitted = omitted
        return omitted

    def _project_tree(self) -> str:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        try:
            return subprocess.run([*GIT, "rev-parse", "--verify", "-q", "HEAD:./"], cwd=self.workdir,
                                  capture_output=True, timeout=TIMEOUT_S, env=env, text=True, check=True).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ""  # No commit yet, or this folder is new.

    def _borrow_objects(self) -> None:
        """In a git repository: read the project's objects instead of storing a copy (never written to)."""
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        try:
            out = subprocess.run([*GIT, "rev-parse", "--git-common-dir"], cwd=self.workdir, capture_output=True,
                                 text=True, encoding="utf-8", timeout=TIMEOUT_S, env=env)
        except (OSError, subprocess.SubprocessError):
            return
        common = out.stdout.strip() if out.returncode == 0 else ""
        objects = (self.workdir / common).resolve() / "objects" if common else None
        if objects and objects.is_dir() and objects.resolve() != (self.git_dir / "objects").resolve():
            (self.git_dir / "objects" / "info").mkdir(parents=True, exist_ok=True)
            # Git reads this file as bytes: the "\r" a text file gets on Windows would be part of the path.
            (self.git_dir / "objects" / "info" / "alternates").write_text(str(objects) + "\n", encoding="utf-8",
                                                                          newline="\n")

    def _project_objects(self) -> Path | None:
        alternates = self.git_dir / "objects" / "info" / "alternates"
        objects = Path(osutil.read_text(alternates).rstrip("\r\n")) if alternates.is_file() else None
        return objects if objects and objects.is_dir() else None

    def _borrowed(self, oids: set[str], objects: Path) -> set[str]:
        """Which of *oids* the project's repository has. Git never stores those here by itself."""
        return oids - self._missing(oids, objects) if oids else set()

    def _missing(self, oids: set[str], objects: Path | None = None) -> set[str]:
        rows = self._git("cat-file", "--batch-check", objects=objects, stdin="".join(f"{oid}\n" for oid in oids))
        return {row.split()[0] for row in rows.splitlines() if row.endswith(" missing")}

    def _keep_uncommitted(self, paths: set[str], warm: bool) -> None:
        """Copy what *paths* borrow and the project has not committed: its next `git gc` may delete that. What is in
        HEAD stays borrowed, as the reflog holds it for 30 days even when the commit is amended away."""
        objects = self._project_objects()
        if not objects:
            return
        rows = (row.partition("\t") for row in self._git("ls-files", "--stage", "-z", warm=warm).split("\0")[:-1])
        blobs = {meta.split()[1] for meta, _, path in rows if path in paths and not meta.startswith("160000 ")}
        borrowed = self._borrowed(blobs, objects)
        tree = self._project_tree() if borrowed else ""
        if tree:
            listed = self._git("ls-tree", "-r", "-z", "--full-tree", tree).split("\0")[:-1]
            borrowed -= {row.split("\t", 1)[0].split()[2] for row in listed}
        self._keep(borrowed)

    def _keep(self, oids: set[str]) -> Path | None:
        """Pack copies of *oids* here. `git gc` drops an object the project has too, unless its pack is marked."""
        if not oids:
            return None
        packs = self.git_dir / "objects" / "pack"
        name = self._git("pack-objects", "-q", str(packs.resolve() / "pack"),
                         stdin="".join(f"{oid}\n" for oid in sorted(oids))).strip()
        mark = packs / f"pack-{name}.keep"
        mark.touch()
        return mark

    def keep_live(self, commits: set[str]) -> None:
        """Before a `git gc` here: mark only the copies that *commits* need, so that it reclaims the others."""
        objects, project = self.git_dir / "objects", self._project_objects()
        kept = self._keep(self._borrowed(self._own(commits), project)) if project and commits else None
        for mark in objects.glob("pack/pack-*.keep"):
            if mark != kept:
                mark.unlink()

    def _own(self, commits: set[str]) -> set[str]:
        """The objects of *commits* that are stored here, whether or not the project has them too."""
        objects = self.git_dir / "objects"
        own = {path.parent.name + path.name for path in objects.glob("[0-9a-f][0-9a-f]/*")}
        for index in objects.glob("pack/pack-*.idx"):
            with index.open("rb") as stream:
                try:
                    out = subprocess.run(self._command("show-index"), stdin=stream, capture_output=True,
                                         text=True, timeout=TIMEOUT_S)
                except subprocess.TimeoutExpired:
                    raise SnapshotTimeout("Reading the snapshot pack index timed out.") from None
            if out.returncode != 0:
                raise SnapshotError(out.stderr.strip()[:500])
            own.update(row.split()[1] for row in out.stdout.splitlines())
        walk = ["rev-list", "--objects", "--no-walk", "--missing=allow-any"]
        return own & {row.split(" ", 1)[0] for args in self._batches(walk, sorted(commits))
                      for row in self._git(*args).splitlines()}

    def _nested_head(self, path: str) -> str:
        # Resolve a submodule's relative gitfile in its real folder, not in the staging directory.
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        try:
            return subprocess.run([*GIT, "rev-parse", "--verify", "-q", "HEAD"], cwd=self.workdir / path,
                                  capture_output=True, timeout=TIMEOUT_S, env=env, text=True, check=True).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ""


class Snapshots(_Store):
    def __init__(self, session_dir: Path, workdir: Path) -> None:
        own = session_dir / "snapshots.git"
        super().__init__(workdir, own if (own / "HEAD").exists() else store_for(workdir))
        self.index = session_dir / "snapshots.json"
        self.message_index = session_dir / "messages.json"
        self._pending = session_dir / ".state" / "rewind-messages.json"
        self._left_out_at: dict[str, set[str]] = {}

    def _read_index(self, path: Path, field: str, turns: int | None = None) -> list[dict[str, Any]]:
        if self._pending.exists():
            raise SnapshotIndexError(REWIND_INCOMPLETE)
        problem = f"Cannot read {path.name}. The index was not overwritten."
        try:
            rows = json.loads(osutil.read_text(path))
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as exc:
            raise SnapshotIndexError(problem) from exc
        if not isinstance(rows, list) or not all(isinstance(r, dict) and isinstance(r.get(field), str) for r in rows):
            raise SnapshotIndexError(problem)
        # A headless index may start late. A negative offset would target a later turn's checkpoint.
        if turns is not None and len(rows) > turns:
            raise SnapshotIndexError(problem)
        return rows

    def _all_entries(self) -> list[dict[str, Any]]:
        return self._read_index(self.index, "commit")

    def messages(self, turns: int | None = None) -> list[dict[str, Any]]:
        return self._read_index(self.message_index, "text", turns)

    def check_indexes(self) -> None:
        self.messages()
        self._all_entries()

    @contextlib.contextmanager
    def rewind_index(self, kept: list[dict[str, Any]]) -> Any:
        # A crash or I/O failure between cutting the transcript and publishing the index would otherwise
        # align stale checkpoints with the wrong questions on reopen. Never guess which writes succeeded.
        try:
            session._atomic_write_json(self._pending, kept)
            yield
        except OSError as exc:
            raise SnapshotIndexError(REWIND_INCOMPLETE) from exc
        try:
            osutil.replace(self._pending, self.message_index)
        except OSError as exc:
            problem = "Rewind saved the conversation but not its index. File restore is blocked."
            raise SnapshotIndexError(problem) from exc

    def _split_entries(self, check: str | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        # Partition one read of the shared index; never reuse it across lock acquisitions.
        folder = str(self.workdir.resolve())
        here, other = [], []
        for entry in self._all_entries():
            if entry.get("workdir", folder) == folder:
                here.append(entry)
            elif entry["commit"] == check:
                raise SnapshotError("This checkpoint belongs to another worktree. Switch back to restore its files.")
            else:
                other.append(entry)
        return here, other

    def entries(self) -> list[dict[str, Any]]:
        return self._split_entries()[0]

    def bind_workdir(self) -> None:
        """Older checkpoints implicitly belong to the session's first directory, even after it moves."""
        if any("workdir" not in e for e in self._all_entries()):
            with self._locked():
                self._save(*self._split_entries())

    def _save(self, entries: list[dict[str, Any]], other: list[dict[str, Any]] | None = None) -> None:
        # File restoration can outlast an update under another checkout's lock. Only reuse adjacent reads.
        if other is None:
            _, other = self._split_entries()
        elif self._pending.exists():
            raise SnapshotIndexError(REWIND_INCOMPLETE)
        folder = str(self.workdir.resolve())
        session._atomic_write_json(self.index, other + [dict(e, workdir=folder) for e in entries])

    def has_checkpoint(self, commit: str) -> bool:
        """Whether *commit* is still one of this session's checkpoints (an undo drops it)."""
        return any(entry.get("commit") == commit for entry in self.entries())

    # The message record can outlive the checkpoint after an undo. Treating an unknown commit as "restore
    # everything since it" would bypass the conflict check and overwrite later edits.
    def _checkpoint_index(self, commit: str, entries: list[dict[str, Any]]) -> int:
        at = next((i for i, entry in enumerate(entries) if entry.get("commit") == commit), None)
        if at is None:
            raise SnapshotError("That file checkpoint is no longer in this session; only the conversation can go back.")
        return at

    def _commit(self, message: str, list_left_out: bool = False, *, paths: list[str] | None = None) -> str:
        # Direct restore and diff calls can bypass checkpoint(), including for a relocated old session.
        if self._private == Path("."):
            raise SnapshotBlocked([str(self.workdir)])
        if any(part.lower() == ".hg" for part in self.workdir.resolve().parts):
            raise SnapshotError("Cannot snapshot or restore Mercurial metadata.")
        with self._locked():
            skipped = self._stage(only=paths) if paths else self._stage()
            if list_left_out or skipped:
                ignored = self._ignored() if list_left_out else []
                message += f"\n\n{LEFT_OUT}{json.dumps(ignored + skipped)}"
            # Parentless pins let manual GC collect unused snapshots without rewriting older history.
            # Even identical checkpoints in the same second need unique IDs.
            tree = self._git("write-tree").strip()
            commit = self._git("commit-tree", tree, stdin=f"{uuid.uuid4().hex} {message}\n").strip()
            # Put-back handles are kept in memory, not in snapshots.json. Retain them for their session.
            owner = _folder_key(self.index.parent) + "/" if message.startswith("before ") else ""
            self._git("update-ref", PIN + owner + commit, commit)
            return commit

    def _ignored(self) -> list[str]:
        """The ignored files, and as "name/" the folders ignored as a whole. Unlike `ls-files --directory`, this does
        not name a folder that only happens to hold nothing but ignored files: a turn may add others there."""
        rows = self._git("status", "--porcelain", "-z", "--no-renames", "--untracked-files=all", "--ignored=matching",
                         "--ignore-submodules=all", "--", *self._exclude).split("\0")
        return [row[3:] for row in rows if row.startswith("!! ")]

    def _left_out(self, commit: str) -> set[str]:
        """What was there at checkpoint *commit* but not saved in it; empty for a checkpoint from before this list."""
        if commit not in self._left_out_at:
            last = self._git("show", "-s", "--format=%B", commit).strip().rpartition("\n")[2]
            self._left_out_at[commit] = set(json.loads(last[len(LEFT_OUT):]) if last.startswith(LEFT_OUT) else [])
        return self._left_out_at[commit]

    def _was_left_out(self, commit: str, path: str) -> bool:
        """Whether *path*, absent from checkpoint *commit*, may be older than it. The rules that ignored it can change
        during the turn (an edited .gitignore, another branch); it then looks like a file the turn added."""
        left_out = self._left_out(commit)
        return path in left_out or any(f"{folder}/" in left_out for folder in PurePosixPath(path).parents)

    def checkpoint_async(self, label: str, then: Any, lock: Any = None, *,
                         after: threading.Event | None = None) -> threading.Event:
        """checkpoint() in a thread of its own, so a turn's first model call does not wait for it; *then* gets the
        commit. The event is set once both are done: the agent runs no command before (Agent.tools_gate)."""
        done = threading.Event()
        # Reserve before scheduling: a reply can finish even before the worker gets its first timeslice.
        guard = contextlib.ExitStack()
        guard.enter_context(session.checkpointing(self.index.parent))

        def run() -> None:
            try:
                with guard:
                    commit = None
                    try:
                        if after is not None:
                            after.wait()
                        with lock if lock is not None else contextlib.nullcontext():
                            commit = self.checkpoint(label)
                    finally:
                        then(commit)
            except SnapshotIndexError as exc:
                self.disabled = str(exc)
            finally:
                done.set()

        try:
            threading.Thread(target=run, name="freehand-snapshot", daemon=True).start()
        except BaseException:
            guard.close()
            raise
        return done

    def checkpoint(self, label: str) -> str | None:
        """Record the files as they are before a turn. Returns the commit, or None when undo is unavailable."""
        if self._permanent_disabled:
            return None
        try:
            # Identical new checkouts can take their first checkpoint with the same label in the same second.
            # Their IDs must still be distinct in the conversation's shared checkpoint index.
            commit = self._commit(f"before: {label[:200]}\n\nFolder: {_folder_key(self.workdir)}", list_left_out=True)
        except SnapshotTimeout as exc:
            self._consecutive_timeouts += 1
            if self._consecutive_timeouts >= 2:
                self._permanent_disabled = True
                self.disabled = f"undo is off for this session: {exc}"
            else:
                self.disabled = f"undo is off until the next checkpoint succeeds: {exc}"
            return None
        except SnapshotError as exc:
            self._consecutive_timeouts = 0
            reason = "for this session" if self._permanent_disabled else "until the next checkpoint succeeds"
            self.disabled = f"undo is off {reason}: {exc}"
            return None
        self._consecutive_timeouts = 0
        self.disabled = None
        with self._locked():                          # read, append and write as one step across processes
            entries, other = self._split_entries()
            entries.append({"commit": commit, "label": label[:200], "time": time.time(),
                            "owner": self.index.parent.name})
            self._save(entries, other)
        return commit

    def drop(self, commit: str) -> bool:
        """Forget one checkpoint, under the lock so a checkpoint another process adds meanwhile is not lost."""
        with self._locked():
            entries, other = self._split_entries()
            kept = [entry for entry in entries if entry.get("commit") != commit]
            if len(kept) == len(entries):
                return False
            self._save(kept, other)
            return True

    def finish(self, commit: str, end: str) -> None:
        """Record the end of a turn, so undo cannot claim later edits as that turn's work."""
        with self._locked():
            entries, other = self._split_entries()
            for entry in entries:
                if entry["commit"] == commit:
                    entry.update(end=end, end_time=time.time())
            self._save(entries, other)

    def plan(self, entries: list[dict[str, Any]]) -> tuple[str, list[tuple[str, str, Any, str]]] | None:
        """What going back before *entries* (oldest first) does to each file they changed, as (path, how, result,
        source). The turns' own edits are taken back newest first, as `git revert` would, so what changed between
        and after them stays. *how*: "restore" (no one else touched it), "kept" (taken back around someone else's
        change), "conflict" (someone changed the same lines; *result* is then the first known version).
        *result*: (mode, object) from commit *source*, merged bytes, or None (no file). Also returns the commit of
        the files now. None for older checkpoints without an end boundary."""
        if not entries or not all(e.get("end") for e in entries):
            return None  # Older snapshots have no end boundary; their original semantics are retained.
        first, last = entries[0], entries[-1]
        owned = sorted({p for e in entries if e["commit"] != e["end"] for _, p in self._pairs(self._git(
            "diff", "--name-status", "--no-renames", "-z", e["commit"], e["end"], "--", *self._exclude))})
        if not owned:
            return last["end"], []
        # Checkpoints can overlap across processes. A whole-folder snapshot cannot establish authorship then.
        root = self.index.parent.parent
        folder = str(self.workdir.resolve())
        for index in root.glob("*/snapshots.json"):
            if index == self.index:
                continue
            try:
                others = json.loads(osutil.read_text(index))
                cfg = json.loads(osutil.read_text(index.parent / "config.json"))
            except (OSError, ValueError):
                continue
            default = str(Path(cfg.get("workdir") or "/").resolve())
            for other in others:
                if other.get("workdir", default) != folder:
                    continue
                if other.get("owner") != index.parent.name or other.get("commit") in {e["commit"] for e in entries}:
                    continue
                if other.get("time", 0) < last["end_time"] and other.get("end_time", float("inf")) > first["time"]:
                    raise SnapshotError("Another session overlapped this turn in the same folder. Authorship is "
                                        "ambiguous; review the diff and restore individual changes in Git, or use "
                                        "separate worktrees for parallel work.")
        # Validate before Git resolves literal pathspecs, and recheck immediately before applying the plan.
        for path in owned:
            self._check_restore_path(path)
        now = self._commit("before safe restore", paths=owned)
        owned = [p for p in owned if p not in self._hg_omitted]
        trees = {c: self._tree(c, owned) for c in {now, *(e[k] for e in entries for k in ("commit", "end"))}}
        out = []
        for path in owned:
            if (path not in trees[now] and self._was_left_out(now, path)) or any(
                    path in trees[e["commit"]] and path not in trees[e["end"]] and self._was_left_out(e["end"], path)
                    for e in entries):
                continue  # Growing past the file limit is not a deletion, even for a forced rewind.
            result: Any = trees[now].get(path)
            how, source = "restore", now
            for entry in reversed(entries):
                before, after = trees[entry["commit"]].get(path), trees[entry["end"]].get(path)
                if before == after or before is None and self._was_left_out(entry["commit"], path):
                    continue
                if result == after:
                    result, source = before, entry["commit"]
                    continue
                merged = self._merge(result, after, before)
                if merged is None:
                    how, source = "conflict", first["commit"]
                    # A forced rewind may only go back as far as the first known version of an ignored file.
                    if path not in trees[source] and self._was_left_out(source, path):
                        source = next((e["commit"] for e in entries if path in trees[e["commit"]]), now)
                    result = trees[source].get(path)
                    break
                result, how = merged, "kept"
            unchanged = (result == trees[now].get(path) or isinstance(result, bytes)
                         and result == self._text(trees[now].get(path)))
            if not unchanged:
                out.append((path, how, result, source))
        return now, out

    def _tree(self, commit: str, paths: list[str]) -> dict[str, tuple[str, str]]:
        """path -> (mode, object id) in *commit*, for those of *paths* it has."""
        wanted, found = set(paths), {}
        for args in self._batches(["ls-tree", "-r", "-z", "--full-tree", commit, "--"], paths):
            for row in self._git(*args).split("\0"):
                meta, _, path = row.partition("\t")
                if path in wanted:
                    mode, _, oid = meta.split(" ")
                    found[path] = (mode, oid)
        return found

    def _blob(self, oid: str) -> bytes:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        out = subprocess.run([*GIT, f"--git-dir={self.git_dir}", "cat-file", "blob", oid], capture_output=True,
                             timeout=TIMEOUT_S, env=env)
        if out.returncode != 0:
            raise SnapshotError(out.stderr.decode("utf-8", "replace").strip()[:500])
        return out.stdout

    def _text(self, version: Any) -> bytes | None:
        """A version's bytes when lines can be merged: not absent, binary, a link or a nested repository."""
        if isinstance(version, tuple):
            version = self._blob(version[1]) if version[0] in ("100644", "100755") else None
        return version if isinstance(version, bytes) and b"\0" not in version else None

    def _merge(self, ours: Any, base: Any, theirs: Any) -> bytes | None:
        """*ours* with the change from *base* to *theirs* applied, or None when they overlap."""
        texts = [self._text(v) for v in (ours, base, theirs)]
        if any(t is None for t in texts):
            return None
        with tempfile.TemporaryDirectory(prefix="freehand-merge-") as tmp:
            names = []
            for name, data in zip(("current", "turn-end", "turn-start"), texts):
                (Path(tmp) / name).write_bytes(data)
                names.append(str(Path(tmp) / name))
            try:
                out = subprocess.run([*GIT, "merge-file", "-p", *names], capture_output=True, timeout=TIMEOUT_S)
            except (OSError, subprocess.SubprocessError):
                return None
        return out.stdout if out.returncode == 0 else None

    def changes_since(self, commit: str, now: str | None = None) -> list[tuple[str, str]]:
        """(status, path) for every file that differs between *commit* and the files now: A added, M modified,
        D deleted since the checkpoint. Previously ignored files do not count as additions."""
        self._split_entries(commit)
        now = now or self._commit("now")
        out = self._git("diff", "--name-status", "--no-renames", "-z", commit, now, "--", *self._exclude)
        return [(s, p) for s, p in self._pairs(out)
                if p not in self._hg_omitted and (s != "A" or not self._was_left_out(commit, p))
                and (s != "D" or not self._was_left_out(now, p))]

    def diff(self, commit: str, to: str | None = None, max_chars: int = 400_000, path: str = "",
             paths: list[str] | None = None) -> dict[str, Any]:
        """What changed between *commit* and *to* (the files now when None): each file with its status and line
        counts, and the unified diff (cut at *max_chars*). *path* narrows it to a file or a folder."""
        spec = ["--", *(f":(literal){p}" for p in ([path] if path else paths or [])), *self._exclude]
        with self._locked():
            to = to or self._commit("now")
            status = dict(reversed(pair) for pair in self._pairs(
                self._git("diff", "--name-status", "--no-renames", "-z", commit, to, *spec)))
            excluded = [p for p, kind in status.items() if kind == "D" and self._was_left_out(to, p)]
            for omitted in excluded:
                del status[omitted]
                spec.append(f":(exclude,literal){omitted}")
            # Git Bash often writes LF into a CRLF checkout. Show the edited lines, not a rewrite of the file.
            # If ignoring CR would hide a changed file entirely, keep the exact diff instead.
            for options in (("--ignore-cr-at-eol",), ()):
                stats = self._git("diff", "--numstat", "--no-renames", "-z", *options, commit, to, *spec)
                if stats.count("\0") == len(status):
                    break
            files = []
            for row in stats.split("\0"):
                added, _, rest = row.partition("\t")
                deleted, _, path = rest.partition("\t")
                if path:
                    files.append({"path": path, "status": status.get(path, "M"), "binary": added == "-",
                                  "added": int(added) if added.isdigit() else 0,
                                  "deleted": int(deleted) if deleted.isdigit() else 0})
            patch = (self._git("diff", "--no-renames", "--no-color", "--no-ext-diff", "--unified=3", *options,
                               commit, to, *spec) if max_chars else "")
        cut = len(patch) > max_chars
        return {"commit": commit, "to": to, "files": files, "patch": patch[:max_chars], "cut": cut}

    @staticmethod
    def _pairs(out: str) -> list[tuple[str, str]]:
        parts = [p for p in out.split("\0") if p]
        return [(parts[i], parts[i + 1]) for i in range(0, len(parts) - 1, 2)]

    def undo(self, require_end: bool = False, force: bool = False, *, expected: str | None = None
             ) -> tuple[dict[str, Any], list[tuple[str, str]]] | None:
        """Take back the last turn's edits only if the confirmed checkpoint is still the latest."""
        with self._locked():
            entries = self.entries()
            if not entries or expected is not None and entries[-1]["commit"] != expected:
                return None
            last = entries[-1]
            planned = self.plan([last])
            if require_end and planned is None:
                raise SnapshotError("This checkpoint has no recorded turn end. Its authorship cannot be established; "
                                    "inspect the diff and restore individual files in Git instead.")
            changes = self._restore(last["commit"]) if planned is None else self._apply(*planned, force=force)
            self._save(entries[:-1])
        return last, changes

    def preview_restore_to(self, commit: str) -> list[dict[str, Any]]:
        """What rewinding to *commit* would do to each file, without doing it: its status and line counts, and
        whether someone else's change in it is "kept" or in "conflict" with the turns' own edits."""
        with self._locked():
            entries, _ = self._split_entries(commit)
            at = self._checkpoint_index(commit, entries)
            planned = self.plan(entries[at:])
            if planned is None:
                raise SnapshotError("These checkpoints have no recorded turn end. Use Git to restore reviewed files.")
            now, steps = planned
            current = self._tree(now, [path for path, *_ in steps])
            changes = [(_status(current.get(path), result), path) for path, _, result, _ in steps]
            empty = self._check_restore(changes, planned=True)
            stats: dict[str, dict[str, Any]] = {}
            for source in {source for _, how, result, source in steps if not isinstance(result, bytes)}:
                paths = [path for path, _, result, s in steps if s == source and not isinstance(result, bytes)]
                stats.update({f["path"]: f for f in self.diff(now, source, max_chars=0, paths=paths)["files"]})
            files = []
            for path, how, result, _ in steps:
                row = {"path": path, "status": _status(current.get(path), result), "kept": how == "kept",
                       "conflict": how == "conflict" or path in empty, "binary": False, "added": 0, "deleted": 0}
                if isinstance(result, bytes):
                    old = self._text(current.get(path)) or b""
                    row.update(zip(("added", "deleted"), _counts(old, result)))
                elif path in stats:
                    row.update({k: stats[path][k] for k in ("binary", "added", "deleted")})
                files.append(row)
            return files

    def restore_to(self, commit: str, require_end: bool = False, force: bool = False) -> list[tuple[str, str]]:
        """Rewind: take back the edits of the turns from *commit* on, which and the later checkpoints are dropped.
        A change someone else made to the same lines stops it (SnapshotConflict) unless *force*; the files as they
        were are then in `overwritten` for restore_paths()."""
        with self._locked():
            entries, _ = self._split_entries(commit)
            at = self._checkpoint_index(commit, entries)
            planned = self.plan(entries[at:])
            if require_end and planned is None:
                raise SnapshotError("These checkpoints have no recorded turn end. Use Git to restore reviewed files.")
            changes = self._restore(commit) if planned is None else self._apply(*planned, force=force)
            if changes or not require_end:
                self._save(entries[:at])
        return changes

    def _apply(self, now: str, steps: list[tuple[str, str, Any, str]], force: bool = False) -> list[tuple[str, str]]:
        current = self._tree(now, [path for path, *_ in steps])
        changes = [(_status(current.get(path), result), path) for path, _, result, _ in steps]
        empty = self._check_restore(changes, planned=True)
        conflicts = [path for path, how, _, _ in steps if how == "conflict" or path in empty]
        if conflicts and not force:
            raise SnapshotConflict(conflicts)
        by_source: dict[str, list[str]] = {}
        for path, _, result, source in steps:
            if result is not None and not isinstance(result, bytes):
                by_source.setdefault(source, []).append(path)
        self._check_saved(by_source)
        plan = self._checkout_plan(by_source)
        for path, _, result, _ in steps:
            if result is None:
                self._remove(path)
            elif isinstance(result, bytes):
                self._clear_dir(path)
                safepath.write_bytes(self.workdir, self.workdir / path, result)
            else:
                self._clear_dir(path)
        for args in plan:
            self._git(*args)
        # The files as they were, should the person want back what the overwrite replaced.
        self.overwritten = (now, conflicts) if conflicts else None
        return changes

    def restore_paths(self, commit: str, paths: list[str]) -> list[tuple[str, str]]:
        """Put back only *paths*, of the files that changed since *commit*; the checkpoint stays."""
        return self.restore_selected(commit, paths)[1]

    def restore_selected(self, commit: str, paths: list[str], expected: str | None = None
                         ) -> tuple[str, list[tuple[str, str]]]:
        """Return the pre-restore snapshot too, so recovery can use exactly the version we checked."""
        wanted = set(paths)
        with self._locked():
            now = self._commit("before file restore")
            if expected and self._tree(expected, paths) != self._tree(now, paths):
                raise SnapshotError("The selected files changed. Review the latest changes and try again.")
            changes = [c for c in self.changes_since(commit, now) if c[1] in wanted]
            return now, self._restore(commit, changes)

    def restore(self, commit: str) -> list[tuple[str, str]]:
        """Put back every file that changed since *commit*. Returns those changes."""
        with self._locked():
            return self._restore(commit)

    def _check_saved(self, sources: dict[str, list[str]]) -> None:
        """Git deletes the file in place before it finds that it cannot read the one to put there."""
        lost = []
        for commit, paths in sources.items():
            saved = {path: oid for path, (mode, oid) in self._tree(commit, paths).items() if mode != "160000"}
            missing = self._missing(set(saved.values())) if saved else set()
            lost += [path for path, oid in saved.items() if oid in missing]
        if lost:
            shown = ", ".join(lost[:10]) + (f" and {len(lost) - 10} more" if len(lost) > 10 else "")
            raise SnapshotError(f"Cannot restore {shown}: the saved content is gone, probably because Git cleaned up "
                                "the project's repository. No files were changed; checkpoints were kept.")

    def _check_restore_path(self, path: str) -> None:
        if self._private and (Path(path).is_relative_to(self._private) or self._private.is_relative_to(path)):
            raise SnapshotBlocked([path])
        if ".hg" in path.lower().split("/"):
            raise SnapshotError(f"Cannot restore a protected path: {path}")
        # Every path is checked before anything changes: a link on the way would carry the restore out of
        # the working folder, so the whole restore is refused rather than done in part.
        try:
            safepath.check_within(self.workdir, self.workdir / path)
        except safepath.OutsideRoot:
            raise SnapshotError(f"Cannot restore files: {path} is reached through a link or lies outside "
                                f"{self.workdir}. No files were changed; checkpoints were kept.") from None

    def _check_restore(self, changes: list[tuple[str, str]], *, planned: bool = False) -> set[str]:
        """Reject unprotected content before writing anything. Empty obstructions require confirmation."""
        def check(directory: Path) -> None:
            try:
                (directory / ".git").lstat()
            except (FileNotFoundError, NotADirectoryError):
                return
            path = directory.relative_to(self.workdir).as_posix()
            raise SnapshotError(f"Cannot restore files: nested Git repository at {path}. "
                                "The checkpoint does not contain its files or history. "
                                "No files were changed; checkpoints were kept. "
                                "Restore other files individually or use Git for this repository.")

        def unreadable(error: OSError) -> None:
            raise error

        # A missing snapshot entry need not be an empty path. Reuse the repository walk to check for
        # files outside the undo plan, including ignored files and links to directories.
        removed = {self.workdir / p for status, p in changes if status == "A"} if planned else set()
        blocked: list[str] = []
        empty: set[str] = set()
        checked: set[Path] = set()
        try:
            for status, path in changes:
                target = self.workdir / path
                self._check_restore_path(path)
                # Old file paths can now be inside a repository, even when that repository is not selected.
                for parent in target.parents:
                    if parent == self.workdir or parent in checked:
                        break
                    check(parent)
                    checked.add(parent)
                returning = planned and status == "D"
                if not osutil.is_link(target) and target.is_dir():
                    found = unexpected = False
                    # Do not follow links: removing a link does not remove the repository it points to.
                    for directory, dirs, names in os.walk(target, onerror=unreadable, followlinks=False):
                        if any(name.lower() == ".hg" for name in itertools.chain(dirs, names)):
                            raise SnapshotError(f"Cannot replace a Mercurial repository at {directory}.")
                        check(Path(directory))
                        if osutil.WINDOWS:
                            for child in dirs[:]:
                                if osutil.is_link(Path(directory) / child):
                                    dirs.remove(child)
                                    names.append(child)
                        if returning:
                            links = (d for d in dirs if osutil.is_link(Path(directory) / d))
                            for name in itertools.chain(names, links):
                                found = True
                                if Path(directory) / name not in removed:
                                    unexpected = True
                    if unexpected:
                        blocked.append(path)
                    elif returning and not found:
                        empty.add(path)
                elif returning and os.path.lexists(target):
                    # On case-insensitive filesystems undoing a case-only rename removes the same file.
                    if not self._ignore_case or not any(
                        str(p).casefold() == str(target).casefold()
                        and os.path.samestat(p.lstat(), target.lstat()) for p in removed
                    ):
                        blocked.append(path)
        except OSError as exc:
            raise SnapshotError(f"Cannot check restore paths: {exc}. "
                                "No files were changed; checkpoints were kept.") from None

        if blocked:
            raise SnapshotBlocked(blocked)
        return empty

    def _remove(self, path: str) -> None:
        target = self.workdir / path
        safepath.remove(self.workdir, target)
        parent = target.parent
        while parent != self.workdir and not osutil.is_link(parent) and parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent

    def _clear_dir(self, path: str) -> None:
        target = self.workdir / path
        if target.is_dir() and not osutil.is_link(target):
            safepath.remove(self.workdir, target)

    def _restore(self, commit: str, changes: list[tuple[str, str]] | None = None) -> list[tuple[str, str]]:
        selected = changes is not None
        if changes is None:
            changes = self.changes_since(commit)
        self._check_restore(changes, planned=not selected)
        if selected:
            # Children (including ignored files) aren't part of a single-file restore or its recovery record.
            for status, path in changes:
                target = self.workdir / path
                if not osutil.is_link(target) and target.is_dir():
                    raise SnapshotError(f"Cannot restore {path}: a folder is in the way. No files were changed.")
                if status == "D" and os.path.lexists(target):
                    raise SnapshotError(f"Cannot restore {path}: the current file is not in the snapshot.")
        sources = {commit: [path for status, path in changes if status != "A"]}
        self._check_saved(sources)
        plan = self._checkout_plan(sources)
        for status, path in changes:
            if status == "A":
                self._remove(path)
            elif not selected:
                self._clear_dir(path)
        for args in plan:
            self._git(*args)
        return changes


def _status(now: Any, result: Any) -> str:
    """As changes_since() says it: A (the file is there now, and goes), D (it is not, and comes back), M."""
    return "D" if now is None else "A" if result is None else "M"


def _counts(old: bytes, new: bytes) -> tuple[int, int]:
    added = deleted = 0
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old.splitlines(), new.splitlines(),
                                                      autojunk=False).get_opcodes():
        deleted += (i2 - i1) if op in ("replace", "delete") else 0
        added += (j2 - j1) if op in ("replace", "insert") else 0
    return added, deleted


def _literal(path: str) -> str:
    """A path as a gitignore pattern that matches only itself."""
    out = "".join("\\" + ch if ch in "*?[]\\!#" else ch for ch in path)
    return out[:-1] + "\\ " if out.endswith(" ") else out
