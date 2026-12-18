"""Serialize publication of managed checkout bindings with the last occupancy check and removal."""
from __future__ import annotations

import contextlib
import threading
import unicodedata
from pathlib import Path

from freehand import session
from freehand.runtime import auth

_lock = threading.Lock()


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
def binding(cwd: Path, *, restore: bool = False):
    home = auth.home().resolve()
    path = cwd.resolve()
    if not within(path, home / 'worktrees'):
        yield
        return
    # Hg callers acquire the Share registry lock first. Never wait on that lock while publishing a binding.
    with _lock, (home / 'checkout-bindings.lock').open('a+') as stream:
        if session.fcntl:
            session.fcntl.flock(stream, session.fcntl.LOCK_EX)
        if not restore and (not path.is_dir() or cwd.resolve() != path):
            raise session.SettingsError('The working folder changed. Refresh and try again.')
        yield
