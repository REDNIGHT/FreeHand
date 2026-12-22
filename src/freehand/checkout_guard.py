"""Serialize publication of managed checkout bindings with the last occupancy check and removal."""
from __future__ import annotations

import contextlib
import re
import threading
import unicodedata
from pathlib import Path

from freehand import session
from freehand.runtime import auth

_lock = threading.Lock()


class Busy(Exception):
    """A deletion must not wait on a checkout lock held by another operation."""


@contextlib.contextmanager
def exclusive(lock, path: Path, *, blocking: bool):
    if not lock.acquire(blocking=blocking):
        raise Busy
    try:
        with path.open('a+') as stream:
            if session.fcntl:
                flags = session.fcntl.LOCK_EX | (0 if blocking else session.fcntl.LOCK_NB)
                try:
                    session.fcntl.flock(stream, flags)
                except BlockingIOError:
                    raise Busy from None
            yield
    finally:
        lock.release()


def valid_directory(name: object) -> bool:
    return (isinstance(name, str) and bool(re.fullmatch(r'[\w.-][\w .-]{0,99}', name))
            and not name.endswith((' ', '.')) and name.casefold() not in ('.git', '.hg'))


def within(path: Path, target: Path) -> bool:
    if path.is_relative_to(target):
        return True
    # resolve() doesn't normalize case or Unicode on every filesystem. Avoid probing unrelated ancestors.
    if len(path.parts) < len(target.parts):
        return False
    prefix = Path(*path.parts[:len(target.parts)])
    return (unicodedata.normalize('NFC', str(prefix)).casefold() == unicodedata.normalize('NFC', str(target)).casefold()
            and prefix.exists() and prefix.samefile(target))


@contextlib.contextmanager
def binding(cwd: Path, *, restore: bool = False, blocking: bool = True):
    home = auth.home().resolve()
    path = cwd.resolve()
    if not within(path, home / 'worktrees'):
        yield
        return
    # Hg callers acquire the Share registry lock first. Never wait on that lock while publishing a binding.
    with exclusive(_lock, home / 'checkout-bindings.lock', blocking=blocking):
        if not restore and (not path.is_dir() or cwd.resolve() != path):
            raise session.SettingsError('The working folder changed. Refresh and try again.')
        yield
