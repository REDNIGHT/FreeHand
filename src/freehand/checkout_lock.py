"""A per-conversation instruction for the AI, not a lock on the repository or the user's controls."""
from __future__ import annotations

import contextlib
import json
import uuid
from pathlib import Path

from freehand import session
from freehand.runtime import auth
from freehand.workbench import WorkbenchError, read_json, require

FILE = 'checkout-lock.json'
LEVELS = ('none', 'worktree', 'all')
STALE = 'Lock changed. Refresh and try again. 锁定级别已变化，请刷新后重试。'
UNKNOWN = 'Cannot read the checkout lock. 无法读取工作位置锁。'


def state(folder: Path) -> dict:
    try:
        row = json.loads((folder / FILE).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {'session': folder.name, 'level': 'none', 'version': 'initial'}
    except (OSError, ValueError):
        raise WorkbenchError(UNKNOWN, 409) from None
    require(isinstance(row, dict) and isinstance(row.get('version'), str), UNKNOWN, 409)
    # Older files saved a physical target. Read its level but never reapply an old checkout.
    level = row.get('level', 'all' if row.get('target') else 'none')
    require(level in LEVELS, UNKNOWN, 409)
    return {'session': folder.name, 'level': level, 'version': row['version']}


def _save(folder: Path, level: str) -> dict:
    row = {'level': level, 'version': uuid.uuid4().hex}
    session._atomic_write_json(folder / FILE, row)
    return {'session': folder.name, **row}


def default_level(*, task: bool = False) -> str:
    prefs = read_json(auth.home() / 'checkout-defaults.json')
    if prefs.get('level') in LEVELS:
        return prefs['level']
    if 'auto' in prefs:
        return 'all' if prefs['auto'] is True else 'none'
    return 'all' if task else 'none'


def initialize(folder: Path, cwd: Path, *, task: bool = False) -> None:
    level = default_level(task=task)
    if level != 'none' and any((p / '.git').exists() or (p / '.hg').is_dir() for p in (cwd, *cwd.parents)):
        _save(folder, level)


def _user(sid: str, level: str = 'none') -> dict:
    folder = session.sessions_dir() / sid
    info = read_json(folder / 'session.json')
    title = info.get('title') or session.first_user_text(folder) or sid
    return {'id': sid, 'level': level, 'title': title[:100], 'archived': bool(info.get('archived'))}


def occupancy(paths: list[str]) -> dict:
    """Only called for rows already listed by the workbench, never for arbitrary client paths."""
    from freehand import checkout_guard
    roots = {raw: Path(raw).resolve() for raw in paths}
    result = {raw: {'users': []} for raw in roots}
    for d in session.sessions_dir().iterdir():
        if d.is_symlink() or not d.is_dir():
            continue
        cwd = read_json(d / 'session.json').get('cwd')
        if not isinstance(cwd, str) or not Path(cwd).is_absolute():
            continue
        path = Path(cwd).resolve()
        for raw, root in roots.items():
            if checkout_guard.within(path, root):
                # A peer's pin is just a label here; it must not prevent listing or using this tree.
                try:
                    level = state(d)['level']
                except WorkbenchError:
                    level = 'none'
                result[raw]['users'].append(_user(d.name, level))
                # Match the sidebar's session update time without reading the transcript or changing the lock.
                meta = d / '.state' / 'meta.json'
                with contextlib.suppress(OSError):
                    updated = (meta if meta.is_file() else d / 'session.json').stat().st_mtime
                    result[raw]['conversation'] = max(updated, result[raw].get('conversation', 0))
    return result


def api(hub, data: dict, *, write: bool = False) -> dict:
    sid = data.get('session')
    if not sid:
        if write:
            level = data.get('level')
            require(level in LEVELS, 'Choose a default lock level.')
            session._atomic_write_json(auth.home() / 'checkout-defaults.json', {'level': level})
        return {'level': default_level(), 'task': default_level(task=True)}
    require(isinstance(sid, str), 'Select a conversation.')
    c = hub.controller(sid)
    if not write:
        return state(c.dir)
    action = data.get('action')
    require(action in ('set', 'lock', 'unlock'), 'Choose a lock action.')
    level = {'lock': 'all', 'unlock': 'none'}.get(action, data.get('level'))
    require(level in LEVELS, 'Choose a lock level.')
    # Do not queue behind unrelated workbench operations, or probe Git/Hg on a UI click.
    with c.folder_lock, c.lock:
        c.idle()
        require(not c.closed and c.dir.is_dir(), STALE, 409)
        with c.session_lock():
            before = state(c.dir)
            require(before['version'] == data.get('version') and before['level'] != level, STALE, 409)
            return _save(c.dir, level)
