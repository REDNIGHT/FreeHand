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
STALE = 'Lock changed. Refresh and try again. 分支锁已变化，请刷新后重试。'
UNKNOWN = 'Cannot read the checkout lock. 无法读取分支锁。'


def state(folder: Path) -> dict:
    try:
        row = json.loads((folder / FILE).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {'session': folder.name, 'locked': False, 'version': 'initial'}
    except (OSError, ValueError):
        raise WorkbenchError(UNKNOWN, 409) from None
    require(isinstance(row, dict) and isinstance(row.get('version'), str), UNKNOWN, 409)
    # Only the old full lock covered the branch. Never promote a worktree-only preference.
    locked = row.get('locked', row.get('level') == 'all' if 'level' in row else bool(row.get('target')))
    require(isinstance(locked, bool), UNKNOWN, 409)
    return {'session': folder.name, 'locked': locked, 'version': row['version']}


def _save(folder: Path, locked: bool) -> dict:
    row = {'locked': locked, 'version': uuid.uuid4().hex}
    session._atomic_write_json(folder / FILE, row)
    return {'session': folder.name, **row}


def default_locked(*, task: bool = False) -> bool:
    prefs = read_json(auth.home() / 'checkout-defaults.json')
    if 'level' in prefs:
        return prefs['level'] == 'all'
    return prefs.get('locked', prefs.get('auto', task)) is True


def initialize(folder: Path, cwd: Path, *, task: bool = False) -> None:
    if default_locked(task=task) and any((p / '.git').exists() or (p / '.hg').is_dir() for p in (cwd, *cwd.parents)):
        _save(folder, True)


def _user(sid: str, locked: bool) -> dict:
    folder = session.sessions_dir() / sid
    info = read_json(folder / 'session.json')
    title = info.get('title') or session.first_user_text(folder) or sid
    return {'id': sid, 'locked': locked, 'title': title[:100], 'archived': bool(info.get('archived'))}


def occupancy(paths: list[str], *, ids_only: bool = False) -> dict:
    """Only called for rows already listed by the workbench, never for arbitrary client paths."""
    from freehand import checkout_guard
    roots = {raw: Path(raw).resolve() for raw in paths}
    result = {raw: {'users': []} for raw in roots}
    if not session.sessions_dir().is_dir():
        return result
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
                if ids_only:
                    result[raw]['users'].append({'id': d.name})
                else:
                    try:
                        locked = state(d)['locked']
                    except WorkbenchError:
                        locked = False
                    result[raw]['users'].append(_user(d.name, locked))
                # Match the sidebar's session update time without reading the transcript or changing the lock.
                meta = d / '.state' / 'meta.json'
                with contextlib.suppress(OSError):
                    updated = (meta if meta.is_file() else d / 'session.json').stat().st_mtime
                    result[raw]['conversation'] = max(updated, result[raw].get('conversation', 0))
    return result


def api(hub, data: dict, *, write: bool = False) -> dict:
    sid = data.get('session')
    locked = data.get('locked')
    if write:
        require(isinstance(locked, bool), 'Choose whether to lock the branch.')
    if not sid:
        if write:
            session._atomic_write_json(auth.home() / 'checkout-defaults.json', {'locked': locked})
        return {'locked': default_locked(), 'task': default_locked(task=True)}
    require(isinstance(sid, str), 'Select a conversation.')
    c = hub.controller(sid)
    if not write:
        return state(c.dir)
    # Do not queue behind unrelated workbench operations, or probe Git/Hg on a UI click.
    with c.folder_lock, c.lock:
        c.idle()
        require(not c.closed and c.dir.is_dir(), STALE, 409)
        with c.session_lock():
            before = state(c.dir)
            require(before['version'] == data.get('version') and before['locked'] != locked, STALE, 409)
            return _save(c.dir, locked)
