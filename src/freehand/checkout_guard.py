"""Serialize publication of checkout bindings with the last occupancy check and removal."""
from __future__ import annotations

import contextlib
import ntpath
import re
import threading
import unicodedata
from pathlib import Path, PureWindowsPath

from freehand import session
from freehand.runtime import auth, osutil

_lock = threading.Lock()


class Busy(Exception):
    """A deletion must not wait on a checkout lock held by another operation."""


@contextlib.contextmanager
def exclusive(lock, path: Path, *, blocking: bool):
    if not lock.acquire(blocking=blocking):
        raise Busy
    try:
        with path.open('a+') as stream:
            try:
                osutil.lock(stream, blocking=blocking)
            except BlockingIOError:
                raise Busy from None
            yield
    finally:
        lock.release()


def valid_directory(name: object) -> bool:
    if not isinstance(name, str) or not re.fullmatch(r'[\w.-][\w .-]{0,99}', name):
        return False
    if name.endswith((' ', '.')) or name.casefold() in ('.git', '.hg'):
        return False
    if not osutil.WINDOWS:
        return True
    # Python 3.13 moved Windows device name checks from pathlib to ntpath.
    return not (ntpath.isreserved(name) if hasattr(ntpath, 'isreserved') else PureWindowsPath(name).is_reserved())


def worktree_base(root: Path, kind: str) -> Path:
    name = 'hg' if kind == 'hg' else re.sub(r'[^A-Za-z0-9_.-]', '-', root.name) or 'repository'
    return auth.home().resolve() / 'worktrees' / name


def worktree_name(base: Path, path: Path) -> str:
    return path.relative_to(base).as_posix() if path.is_relative_to(base) else path.name


def worktree_target(base: Path, directory: str) -> Path:
    from freehand.workbench import require
    parts = directory.split('/')
    # Prefixes are grouping folders, never links or the contents of another checkout.
    parent = base
    for part in parts[:-1]:
        parent /= part
        require(parent.resolve() == parent and not (parent / '.git').exists() and not (parent / '.hg').exists(),
                'Choose a separate prefix folder. 前缀不能指向链接或已有工作树。', 409)
        parent.mkdir(exist_ok=True)
    return parent / parts[-1]


def within(path: Path, target: Path) -> bool:
    if path.is_relative_to(target):
        return True
    # resolve() doesn't normalize case or Unicode on every filesystem. Avoid probing unrelated ancestors.
    if len(path.parts) < len(target.parts):
        return False
    prefix = Path(*path.parts[:len(target.parts)])
    return (unicodedata.normalize('NFC', str(prefix)).casefold() == unicodedata.normalize('NFC', str(target)).casefold()
            and prefix.exists() and prefix.samefile(target))


def publication(*, blocking: bool = True):
    return exclusive(_lock, auth.home().resolve() / 'checkout-bindings.lock', blocking=blocking)


@contextlib.contextmanager
def binding(cwd: Path, *, restore: bool = False, blocking: bool = True):
    home = auth.home().resolve()
    path = cwd.resolve()
    # External Git worktrees and Hg Shares can also have conversations bound to subfolders.
    if not within(path, home / 'worktrees') and not any(
            (p / '.git').is_file() or (p / '.hg/sharedpath').is_file() for p in (path, *path.parents)):
        yield
        return
    # Hg callers acquire the Share registry lock first. Never wait on that lock while publishing a binding.
    with publication(blocking=blocking):
        if not restore and (not path.is_dir() or cwd.resolve() != path):
            raise session.SettingsError('The working folder changed. Refresh and try again.')
        yield
