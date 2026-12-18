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


def records() -> dict[str, dict]:
    # Only published sessions participate. The same rename that trashes a session releases its pin, not
    # a best-effort second write. Include empty, archived and other processes' sessions, unlike all_sessions().
    base = session.sessions_dir()
    if not base.is_dir():
        return {}
    return {d.name: row for d in base.iterdir() if not d.is_symlink() and (d / FILE).is_file()
            and (row := _record(d)) and row['target']}


def _same_tree(target: dict, root: Path) -> bool:
    # A retained path may veto an operation, but never authorizes one, even after replacement.
    if target['root'] == str(root):
        return True
    try:
        return target['tree'] == _identity(root)
    except OSError:
        return False


def holders(rows: dict, root: Path) -> dict:
    return {sid: row for sid, row in rows.items() if not row.get('pending') and _same_tree(row['target'], root)}


def _binding(folder: Path, cwd: Path) -> bool:
    return (read_json(folder / 'session.json').get('cwd') == str(cwd)
            and read_json(folder / 'config.json').get('workdir') == str(cwd))


def check(cwd: Path, folder: Path | None = None, *, rows: dict | None = None) -> dict:
    """Verify all pins, returning the protected branch only for a full lock. Only our own pin prevents leaving."""
    if rows is None:
        rows = records()
    if not rows:
        return {}
    own = rows.get(folder.name) if folder else None
    root = _root(cwd) or cwd.resolve()
    others = holders(rows, root)
    if not (own or others):
        return {}
    actual = inspect(cwd)
    if own:
        require(not own.get('pending') and _matches(own, actual) and own['cwd'] == str(cwd)
                and _binding(folder, cwd), DRIFT, 409)
    require(all(_matches(row, actual) for row in others.values()), DRIFT, 409)
    return actual if any(row['level'] == 'all' for row in others.values()) else {}


def pinned(folder: Path) -> bool:
    return bool(_record(folder).get('target'))


def matches(folder: Path, cwd: Path) -> bool:
    row = _record(folder)
    return (not row.get('pending') and row.get('cwd') == str(cwd) and _binding(folder, cwd)
            and bool(row.get('target')) and _matches(row, inspect(cwd)))


def can_leave(folder: Path) -> None:
    require(not pinned(folder), LOCKED, 409)


def removable(path: Path, *, rows: dict | None = None) -> None:
    require(not holders(records() if rows is None else rows, path.resolve()), LOCKED, 409)


@contextlib.contextmanager
def changing(*paths: Path):
    """Last lock in the order. Serialize pin publication and identity changes, not ordinary edits/turns.

    A rename in a sibling Git worktree can affect our branch, so serialize per common store. Never wait
    for another shell (it could itself be waiting for the workbench).
    """
    keys = set()
    for path in paths:
        root = _root(path)
        if root:
            actual = inspect(path)
            keys.add('-'.join(map(str, actual.get('store') or _identity(root))))
    with contextlib.ExitStack() as stack:
        for key in sorted(keys):
            base = auth.home() / 'checkout-guards'
            base.mkdir(parents=True, exist_ok=True)
            f = stack.enter_context((base / key).open('a+'))
            if session.fcntl:
                try:
                    session.fcntl.flock(f, session.fcntl.LOCK_EX | session.fcntl.LOCK_NB)
                except BlockingIOError:
                    raise WorkbenchError('Checkout busy. 工作位置正在变更，请重试。', 409) from None
        yield


SWITCH = {'switch', 'branch', 'branch-create', 'bookmark-create', 'bookmark-activate', 'bookmark-deactivate'}


@contextlib.contextmanager
def operation(cwd: Path, folder: Path, data: dict):
    action = data.get('action')
    changes = action in SWITCH or action in ('bookmark-rename', 'bookmark-delete', 'merge-back')
    with changing(cwd) if changes else contextlib.nullcontext():
        pin = check(cwd, folder)
        if pin:
            require(action not in SWITCH, LOCKED, 409)
            if action in ('bookmark-rename', 'bookmark-delete'):
                require(data.get('old') != pin.get('bookmark'), LOCKED, 409)
        yield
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
    with changing(cwd):
        actual = inspect(cwd)
        check(cwd)
        yield
        if actual.get('branch') or (level == 'worktree' and actual.get('detached')):
            _save(folder, cwd, level, actual)


@contextlib.contextmanager
def restoring(folder: Path, cwd: Path):
    row = _record(folder)
    if not row.get('target'):
        yield
        return
    with changing(cwd):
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
    rows = records()
    result = {}
    roots = {raw: Path(raw).resolve() for raw in paths}
    for raw, root in roots.items():
        locks = [_user(sid, r['level']) for sid, r in holders(rows, root).items()]
        result[raw] = {'holders': locks, 'users': []}
    for d in session.sessions_dir().iterdir():
        if d.is_symlink() or not d.is_dir():
            continue
        cwd = read_json(d / 'session.json').get('cwd')
        if not isinstance(cwd, str) or not Path(cwd).is_absolute():
            continue
        path = Path(cwd).resolve()
        for raw, root in roots.items():
            if checkout_guard.within(path, root):
                result[raw]['users'].append(_user(d.name))
    return result


def state(c) -> dict:
    folder, cwd = c.dir, c.cwd
    row = _record(folder)
    target = row.get('target') or {}
    actual = inspect(cwd)
    rows = records()
    shared = holders(rows, Path(actual.get('root') or cwd))
    conflict = next((r['target'] for r in shared.values() if not _matches(r, actual)), None)
    related = {}
    for sid, record in rows.items():
        if not record.get('pending') and record['target']['store'] == actual.get('store'):
            related.setdefault(record['target']['root'], []).append(_user(sid, record['level']))
    bound = _binding(folder, cwd) and c.agent.cfg.get('workdir') == str(cwd)
    level = row.get('level', 'none')
    same = bound and row.get('cwd') == str(cwd) and _tree(target) == _tree(actual)
    drift = bool(target and (row.get('pending') or not same or not _matches(row, actual)))
    version = json.dumps([folder.name, str(cwd), row.get('version'), actual, bound], sort_keys=True)
    return {'level': level, 'canDowngrade': level == 'all' and same,
            'session': folder.name, 'cwd': str(cwd), 'target': target or None, 'actual': actual or None,
            'conflict': conflict, 'saved': read_json(folder / 'session.json').get('cwd'),
            'holders': [_user(sid, r['level']) for sid, r in shared.items()],
            'bound': bound, 'drift': drift, 'related': related,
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
        with c.session_lock(), changing(c.cwd):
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
                if not downgrade:
                    check(c.cwd, rows={k: v for k, v in records().items() if k != sid})
            _save(c.dir, c.cwd, level, target)
            return state(c)
