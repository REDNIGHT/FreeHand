"""Session-owned checkout pins. They are not Git worktree locks, trust grants or Agent configuration."""
from __future__ import annotations

import contextlib
import hashlib
import json
import uuid
from pathlib import Path

from freehand import session, vcs
from freehand.runtime import auth
from freehand.workbench import WorkbenchError, git, read_json, require

FILE = 'checkout-lock.json'
LEVELS = ('none', 'worktree', 'all')
TREE = ('root', 'vcs', 'tree', 'admin', 'store')
LOCKED = 'Checkout locked. Unlock manually in Freehand. 工作位置受锁保护，仅用户可在界面解锁。'
DRIFT = 'Checkout differs from the lock. Recheck in Freehand. 工作位置偏离锁定目标，请复核。'
STALE = 'Checkout or lock changed. Refresh and review it again. 工作位置或锁已变化，请刷新核对。'
DETACHED = 'Detached HEAD supports only a worktree lock. 游离 HEAD 只能锁定工作树。'
UNKNOWN = 'Cannot verify the checkout lock. 无法核实工作位置锁。'


def _identity(path: Path) -> list[int]:
    st = path.stat()
    # Directory mtimes change on every edit. Birth time, where available, also guards against inode reuse.
    return [st.st_dev, st.st_ino, getattr(st, 'st_birthtime_ns', int(getattr(st, 'st_birthtime', 0) * 1e9))]


def _root(cwd: Path) -> Path | None:
    path = cwd.resolve()
    return next((p for p in (path, *path.parents) if (p / '.git').exists() or (p / '.hg').is_dir()), None)


def inspect(cwd: Path) -> dict:
    """Resolve the actual tree, private metadata and shared store. Never use a saved branch hint."""
    root = _root(cwd)
    if not root or not cwd.is_dir():
        return {}
    here = {'root': str(root)}
    try:
        tree = _identity(root)
        if vcs.hg_root(cwd):
            from freehand import hgflow, hgshares
            admin = root / '.hg'
            store = hgshares.main_root(root) / '.hg/store'
            current = hgflow.current(root)
            here.update(vcs='hg', branch=current['branch'], bookmark=current['bookmark'] or '')
        else:
            top, meta, common = git(cwd, 'rev-parse', '--show-toplevel', '--absolute-git-dir',
                                    '--git-common-dir', timeout=3).splitlines()
            require(Path(top).samefile(root), UNKNOWN, 409)
            admin, store = Path(meta), (cwd / common).resolve()
            branch = git(cwd, 'branch', '--show-current', timeout=3).rstrip('\n')
            here.update(vcs='git', branch=branch)
            if not branch:
                here.update(detached=git(cwd, 'rev-parse', '--verify', 'HEAD', timeout=3).strip())
        require(tree == _identity(root) and admin.is_dir() and store.is_dir(), UNKNOWN, 409)
        here.update(tree=tree, admin=_identity(admin), store=_identity(store))
    except (OSError, ValueError, TypeError, RuntimeError, KeyError):
        return {'root': str(root), 'error': True}
    return here


def _tree(actual: dict) -> dict:
    return {key: actual.get(key) for key in TREE}


def _matches(row: dict, actual: dict) -> bool:
    return row['target'] == (_tree(actual) if row['level'] == 'worktree' else actual)


def _record(folder: Path) -> dict:
    try:
        item = json.loads((folder / FILE).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise WorkbenchError(UNKNOWN, 409) from None
    require(isinstance(item, dict) and item.get('version') and isinstance(item.get('target'), dict), UNKNOWN, 409)
    target = item['target']
    level = item.setdefault('level', 'all' if target else 'none')
    require(level in LEVELS and bool(target) == (level != 'none'), UNKNOWN, 409)
    if target:
        require(all(target.get(k) for k in TREE) and (level == 'worktree' or target.get('branch')), UNKNOWN, 409)
    return item


def _binding(folder: Path, cwd: Path) -> bool:
    return (read_json(folder / 'session.json').get('cwd') == str(cwd)
            and read_json(folder / 'config.json').get('workdir') == str(cwd))


def check(cwd: Path, folder: Path) -> dict:
    """Only the conversation being used can require a review. Never consult a sibling's pin."""
    row = _record(folder)
    if not row.get('target'):
        return {}
    actual = inspect(cwd)
    require(not row.get('pending') and _matches(row, actual) and row['cwd'] == str(cwd)
            and _binding(folder, cwd), DRIFT, 409)
    return actual if row['level'] == 'all' else {}


def pinned(folder: Path) -> bool:
    return bool(_record(folder).get('target'))


def matches(folder: Path, cwd: Path) -> bool:
    row = _record(folder)
    return (not row.get('pending') and row.get('cwd') == str(cwd) and _binding(folder, cwd)
            and bool(row.get('target')) and _matches(row, inspect(cwd)))


def can_leave(folder: Path) -> None:
    require(not pinned(folder), LOCKED, 409)


SWITCH = {'switch', 'branch', 'branch-create', 'bookmark-create', 'bookmark-activate', 'bookmark-deactivate'}


@contextlib.contextmanager
def operation(cwd: Path, folder: Path, data: dict):
    action = data.get('action')
    pin = check(cwd, folder)
    if pin:
        require(action not in SWITCH, LOCKED, 409)
        if action in ('bookmark-rename', 'bookmark-delete'):
            require(data.get('old') != pin.get('bookmark'), LOCKED, 409)
    yield
    if pin:
        check(cwd, folder)


def default_level(*, task: bool = False) -> str:
    prefs = read_json(auth.home() / 'checkout-defaults.json')
    if prefs.get('level') in LEVELS:
        return prefs['level']
    if 'auto' in prefs:
        return 'all' if prefs['auto'] is True else 'none'
    return 'worktree' if task else 'none'


def _save(folder: Path, cwd: Path, level: str, target: dict, *, pending: bool = False) -> None:
    if level == 'worktree':
        target = _tree(target)
    session._atomic_write_json(folder / FILE, {'version': uuid.uuid4().hex, 'cwd': str(cwd), 'level': level,
                                                'target': target, 'pending': pending})


@contextlib.contextmanager
def creating(folder: Path, cwd: Path, enabled: bool, *, task: bool = False):
    level = default_level(task=task) if enabled else 'none'
    if level == 'none' or not _root(cwd):
        yield
        return
    actual = inspect(cwd)
    yield
    if actual.get('branch') or (level == 'worktree' and actual.get('detached')):
        _save(folder, cwd, level, actual)


@contextlib.contextmanager
def restoring(folder: Path, cwd: Path):
    row = _record(folder)
    if not row.get('target'):
        yield
        return
    pending = (row['cwd'] != str(cwd) or not _binding(folder, cwd) or not _matches(row, inspect(cwd))
               or row.get('pending', False))
    _save(folder, Path(row['cwd']), row['level'], row['target'], pending=pending)
    yield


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
                    row = _record(d)
                except WorkbenchError:
                    row = {}
                level = row.get('level', 'none') if not row.get('pending') else 'none'
                result[raw]['users'].append(_user(d.name, level))
                # Match the sidebar's session update time without reading the transcript or changing the lock.
                meta = d / '.state' / 'meta.json'
                with contextlib.suppress(OSError):
                    updated = (meta if meta.is_file() else d / 'session.json').stat().st_mtime
                    result[raw]['conversation'] = max(updated, result[raw].get('conversation', 0))
    return result


def state(c) -> dict:
    folder, cwd = c.dir, c.cwd
    row = _record(folder)
    target = row.get('target') or {}
    actual = inspect(cwd)
    bound = _binding(folder, cwd) and c.agent.cfg.get('workdir') == str(cwd)
    level = row.get('level', 'none')
    same = bound and row.get('cwd') == str(cwd) and _tree(target) == _tree(actual)
    drift = bool(target and (row.get('pending') or not same or not _matches(row, actual)))
    version = json.dumps([folder.name, str(cwd), row.get('version'), actual, bound], sort_keys=True)
    return {'level': level, 'canDowngrade': level == 'all' and same,
            'session': folder.name, 'cwd': str(cwd), 'target': target or None, 'actual': actual or None,
            'saved': read_json(folder / 'session.json').get('cwd'), 'bound': bound, 'drift': drift,
            'pending': row.get('pending', False), 'version': hashlib.sha256(version.encode()).hexdigest()}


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
        return state(c)
    action = data.get('action')
    require(action in ('set', 'lock', 'unlock', 'relock'), 'Choose a lock action.')
    with hub.workbench.lock, c.folder_lock, c.lock:
        c.idle()
        require(not c.closed and c.shell_proc is None and c.dir.is_dir(), STALE, 409)
        with c.session_lock():
            before = state(c)
            require(before['version'] == data.get('version'), STALE, 409)
            old = before['level']
            if action == 'set':
                level = data.get('level')
                require(level in LEVELS and level != old, 'Choose a different lock level.')
            else:
                require((old == 'none') == (action == 'lock'), STALE, 409)
                level = {'lock': 'all', 'unlock': 'none', 'relock': old}[action]
            target = {}
            if level != 'none':
                downgrade = level == 'worktree' and before['canDowngrade']
                require(before['bound'] and (downgrade or before['drift'] == (action == 'relock')), STALE, 409)
                target = before['actual'] or {}
                require(level != 'all' or not target.get('detached'), DETACHED, 409)
                require(target.get('branch') or target.get('detached'), UNKNOWN, 409)
            _save(c.dir, c.cwd, level, target)
            return state(c)
