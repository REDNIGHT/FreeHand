"""One manually refreshed display snapshot per local Git common directory or Hg store."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from pathlib import Path

from freehand import checkout_activity, checkout_guard, hgflow, hgshares, session, vcs, workbench
from freehand.checkout_draft import _identity
from freehand.runtime import auth
from freehand.workbench import require, WorkbenchError

STALE = 'Worktree changed. Refresh and try again. 工作树已变化，请刷新后重试。'
_VERSION = 2


class _Refresh(Future):
    def __init__(self, discover):
        super().__init__()
        self.discover = discover
        self.removed = []


_active: dict[Path, _Refresh] = {}
_lock = threading.Lock()


def _project(cwd: Path):
    # Resolve only the local metadata on a cache hit. Do not list checkouts or run a status command.
    root = next((p for p in (cwd, *cwd.parents) if (p / '.git').exists() or (p / '.hg').is_dir()), None)
    if root is None:
        return None
    if vcs.hg_root(cwd):
        kind = 'hg'
        meta = root / '.hg'
        pointer = meta / 'sharedpath'
        if pointer.is_file():
            target = Path(os.fsdecode(pointer.read_bytes().rstrip(b'\r\n')))
            meta = (meta / target).resolve()
            require(meta.name == '.hg' and hgshares._points_to(root, meta.parent), STALE, 409)
        store = meta / 'store'
    else:
        kind = 'git'
        store = root / '.git'
        if store.is_file():
            raw = store.read_text(encoding='utf-8').rstrip('\r\n')
            require(raw.startswith('gitdir: '), STALE, 409)
            store = (root / raw[8:]).resolve()
            common = store / 'commondir'
            if common.is_file():
                store = (store / common.read_text(encoding='utf-8').rstrip('\r\n')).resolve()
    store = store.resolve()
    st = store.stat()
    key = hashlib.sha256(os.fsencode(store) + f':{st.st_dev}:{st.st_ino}'.encode()).hexdigest()
    path = auth.home() / 'cache' / 'worktrees' / kind / (key + '.json')
    return root, kind, path


def _read(path: Path) -> dict:
    data = workbench.read_json(path)
    rows = data.get('worktrees')
    if (data.get('version') != _VERSION or not isinstance(rows, list) or not isinstance(data.get('occupancy'), dict)
            or not all(isinstance(w, dict) and isinstance(w.get('path'), str) for w in rows)):
        return {'worktrees': [], 'occupancy': {}, 'invalidSnapshot': path.exists()}
    return data


def _view(data: dict, cwd: Path, project) -> dict:
    root, kind, path = project
    main = data.get('main')
    return {**data, 'repo': True, 'vcs': kind, 'projectKey': path.stem, 'cwd': str(cwd), 'root': str(root),
            'worktree': bool(main and main != str(root))}


def project_info(cwd: Path) -> dict:
    from freehand import gitflow, project_init
    project = _project(cwd)
    if not project:
        return project_init.offer(cwd)
    root, kind, _ = project
    main = hgshares.main_root(root) if kind == 'hg' else (
        root if (root / '.git').is_dir() else gitflow.main_worktree(root))
    return {'vcs': kind, 'main': str(main)}


def read(cwd: Path) -> dict:
    project = _project(cwd)
    if not project:
        return {'repo': False}
    root, kind, path = project
    data = _read(path)
    if kind == 'hg' and data.get('main') and data['main'] != str(root):
        main = Path(data['main'])
        records = hgshares.registrations(main)
        if str(root) in records:
            hgshares.registered(main, root, records)
        elif session.trust(root) is not True or session.trust(main) is not True:
            return _view({'worktrees': [], 'occupancy': {}}, cwd, project)
    return _view(data, cwd, project)


def draft(cwd: Path) -> dict:
    """The active folder can start a conversation even before the first manual refresh."""
    from freehand import merge_target, project_init
    data = read(cwd)
    if not data['repo']:
        return {'repo': False, **project_init.offer(cwd)}
    root = Path(data['root'])
    if data['vcs'] == 'hg' and not shutil.which('hg'):
        return {'repo': False}
    here = {'path': str(root), 'identity': _identity(root, data['vcs']), 'main': data.get('main') == str(root)}
    if data['vcs'] == 'git':
        if 'main' not in data:
            here['main'] = (root / '.git').is_dir()
        heads, branch = merge_target.local_heads(root)
        if not branch:
            branch = workbench.read_git(root, 'branch', '--show-current', names=[]).strip()
        node = heads.get(branch)
        if not node:
            node = ('0' * 40 if branch else workbench.read_git(root, 'rev-parse', 'HEAD', names=[]).strip())
        here.update(branch=branch, node=node)
        data['heads'] = heads
    elif 'can_create' not in data:
        here['main'] = data['can_create'] = not (root / '.hg/sharedpath').is_file()
    data['worktreeBase'] = checkout_guard.worktree_base(root, data['vcs']).as_posix()
    data['here'] = here
    return data


def verify_selection(cwd: Path, data: dict) -> None:
    # A stale UI must not act on a different directory recreated under the same name.
    if 'snapshot_identity' not in data:
        return
    kind = 'hg' if vcs.hg_root(cwd) else 'git'
    target = Path(str(data.get('path', '')))
    require(target.is_absolute() and target.is_dir(), 'Worktree folder not found. 工作树目录不存在。', 409)
    require(target.resolve() == target and data['snapshot_identity'] == _identity(target, kind)
            and data['snapshot_identity'], 'Worktree folder or metadata replaced. 工作树目录或元数据已被替换。', 409)
    if kind == 'git' and data.get('action') == 'worktree-remove':
        rows = workbench.registered_worktrees(cwd)
        require(any(w['path'] == str(target) for w in rows[1:]) and workbench.same_repository(cwd, target),
                'Not a linked worktree of this repository. 目标不是当前仓库的附加工作树。', 409)


def _drop(data: dict, target: str, identity: str) -> bool:
    for row in data['worktrees']:
        if row['path'] == target and row.get('identity') == identity:
            data['worktrees'].remove(row)
            data['occupancy'].pop(target, None)
            return True
    return False


def removed(cwd: Path, selection: dict, result: dict) -> None:
    if 'snapshot_identity' not in selection:
        return
    target, identity = selection['path'], selection['snapshot_identity']
    try:
        project = _project(cwd)
        if not project:
            return
        path = project[2]
        with _lock:
            # A manual refresh already in flight may still have the old row in memory.
            if path in _active:
                _active[path].removed.append((target, identity))
            data = _read(path)
            if _drop(data, target, identity):
                session._atomic_write_json(path, data)
    except (OSError, ValueError):
        # Do not report a failed deletion or invite a retry after a successful checkout operation.
        result['snapshot_error'] = True


def _paths(root: Path, kind: str, discover: bool) -> dict:
    if kind == 'git':
        rows = workbench.registered_worktrees(root, details=True, snapshot=True)
        require(rows and any(w['path'] == str(root) for w in rows), STALE, 409)
        rows[0]['main'] = True
        return {'main': rows[0]['path'], 'worktrees': rows}
    main = hgshares.main_root(root)
    if root != main:
        hgshares._selectable(main, root, hgshares.registrations(main))
    data = hgshares.locations(main, include_saved=True, scan=discover, paths_only=True)
    data.pop('worktree', None)
    if not any(w['path'] == str(root) for w in data['worktrees']):
        data['worktrees'].append({'path': str(root), 'unregistered': True, 'selectable': True})
    return data


def _hg_info(main: Path, records: dict, row: dict) -> dict:
    path = Path(row['path'])
    if row.get('unregistered') and not row.get('selectable'):
        return {}
    if path != main:
        hgshares._selectable(main, path, records)
    here = hgflow.current(path)
    if path != main and not row.get('managed'):
        here['canTrash'] = row.get('selectable') or hgshares.trusted_native(main, path)
    return here


def _build(bench, project, discover):
    root, kind, path = project
    saved = _read(path)
    old = {w['path']: w for w in saved['worktrees']}
    data = _paths(root, kind, discover)
    rows = data['worktrees']
    data.update(version=_VERSION, occupancy={})
    for row in rows:
        raw = row['path']
        row['identity'] = _identity(Path(raw), kind)
        prior = old.get(raw)
        if not prior or not row['identity'] or prior.get('identity') != row['identity']:
            continue
        if raw in saved['occupancy']:
            data['occupancy'][raw] = saved['occupancy'][raw]
        if not row.get('unregistered') or row.get('selectable'):
            for key in ('branch', 'bookmark', 'node', 'rev', 'committed', 'merging', 'new_branch'):
                if key in prior and key not in row:
                    row[key] = prior[key]
    yield 'paths', data

    def running(folder):
        c = bench.hub.controllers.get(folder.name)
        return bool(c and c.busy) or workbench.locked(folder)

    data['occupancy'] = checkout_activity.occupancy([w['path'] for w in rows], running=running)
    yield 'users', data
    if kind == 'git':
        commits = [{'HEAD': row['node']} for row in rows]
        checkout_activity.git_trees(root, commits, {})
        for row, commit in zip(rows, commits):
            if commit['committed'] is not None or not row['node'].strip('0'):
                row['committed'] = commit['committed']
            else:
                row['error'] = 'Commit unavailable. 无法读取提交。'
    else:
        main = Path(data['main'])
        records = hgshares.registrations(main)
        with ThreadPoolExecutor(max_workers=4) as pool:
            pending = {pool.submit(_hg_info, main, records, row): row for row in rows}
            for future in as_completed(pending):
                row = pending[future]
                try:
                    row.update(future.result())
                except (vcs.HgError, WorkbenchError, OSError):
                    row['error'] = 'Refresh failed. 更新失败。'
                yield 'ref', row
    require(_project(root) == project, STALE, 409)
    data['refreshed'] = time.time()
    with _lock:
        for target, identity in _active[path].removed:
            _drop(data, target, identity)
        session._atomic_write_json(path, data)
    yield 'done', data


def refresh(bench, cwd: Path, discover: bool = False):
    project = _project(cwd)
    require(project, STALE, 409)
    _, kind, path = project
    require(not discover or kind == 'hg', STALE, 409)
    while True:
        with _lock:
            job = _active.get(path)
            if job is None:
                job = _active[path] = _Refresh(discover)
                break
        if discover and not job.discover:
            # A plain refresh cannot satisfy a scan, even if it succeeds. Rejoin after its slot is released.
            job.exception()
            continue
        job.result()
        yield {'stage': 'done', **read(cwd)}
        return
    error = None
    try:
        for stage, data in _build(bench, project, discover):
            if stage == 'ref':
                yield {'stage': stage, 'row': data, 'projectKey': path.stem}
            else:
                yield {'stage': stage, **_view(data, cwd, project)}
    except BaseException as exc:
        error = exc
        raise
    finally:
        with _lock:
            _active.pop(path)
        if error is None:
            job.set_result(None)
        else:
            job.set_exception(error)


def stream(handler, body: dict) -> None:
    bench = handler.hub.workbench
    controller, cwd, _ = bench.place(body)
    require(not controller or str(cwd) == body.get('cwd'), STALE, 409)
    if body.get('projectKey'):
        project = _project(cwd)
        require(project and project[2].stem == body['projectKey'], STALE, 409)
    handler.send_response(200)
    handler.send_header('Content-Type', 'application/x-ndjson; charset=utf-8')
    handler.send_header('Cache-Control', 'no-store')
    handler.send_header('Connection', 'close')
    handler.end_headers()
    handler.close_connection = True
    connected = True

    def emit(message):
        nonlocal connected
        if connected:
            try:
                handler.wfile.write((json.dumps(message) + '\n').encode())
                handler.wfile.flush()
            except OSError:
                connected = False  # Closing a menu or window does not cancel the user's explicit refresh.

    try:
        for message in refresh(bench, cwd, body.get('discover') is True):
            emit(message)
    except (OSError, ValueError, RuntimeError) as exc:
        emit({'stage': 'error', 'error': str(exc)})
