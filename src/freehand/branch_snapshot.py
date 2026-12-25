"""Manual composer candidates. Never use these files to resolve a switch or a merge."""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from freehand import hgflow, merge_target, session, workbench, worktree_snapshot
from freehand.checkout_draft import _identity
from freehand.runtime import auth


def _directory(root: Path, kind: str) -> Path:
    project = worktree_snapshot._project(root)
    workbench.require(project and project[:2] == (root, kind), worktree_snapshot.STALE, 409)
    return auth.home() / 'cache' / 'branches' / kind / project[2].stem


def _read(path: Path, refresh: bool) -> dict:
    data = {} if refresh else workbench.read_json(path)
    if not isinstance(data.get('refreshed'), (int, float)) or not isinstance(data.get('rows'), list):
        return {}
    return data


def git(root: Path, refresh: bool) -> tuple[dict, str | None]:
    path = _directory(root, 'git') / 'branches.json'
    data = _read(path, refresh)
    current = None
    if not data or not all(isinstance(name, str) for name in data['rows']):
        heads, current = merge_target.local_heads(root)
        data = {'rows': list(heads), 'refreshed': time.time()}
        session._atomic_write_json(path, data)
    return {'branches': data['rows'], 'refreshed': data['refreshed']}, current


def hg(root: Path, refresh: bool, *, current=False) -> dict:
    folder = _directory(root, 'hg')
    identity = _identity(root, 'hg')
    workbench.require(identity, worktree_snapshot.STALE, 409)
    # Branch names belong to the store. A Share may have a completely private bookmark namespace.
    paths = {'branches': folder / 'branches.json',
             'bookmarks': folder / ('bookmarks-' + identity.replace(':', '-') + '.json')}
    cached = {key: _read(path, refresh) for key, path in paths.items()}
    missing = [key for key, data in cached.items() if not data or not all(
        isinstance(row, dict) and all(isinstance(row.get(k), str) for k in ('branch', 'node', 'bookmark'))
        for row in data['rows'])]
    result = {}
    if missing:
        from freehand.hg_merge_target import _refs
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = {key: pool.submit(_refs, root, 'branch' if key == 'branches' else 'bookmark') for key in missing}
            if current:
                result = hgflow.current(root)
            rows = {key: job.result() for key, job in jobs.items()}
        # Do not publish a partial refresh when either command fails.
        stamp = time.time()
        for key in missing:
            cached[key] = {'refreshed': stamp, 'rows': [{k: row[k] for k in ('branch', 'node', 'bookmark')}
                                                       for row in rows[key]]}
            session._atomic_write_json(paths[key], cached[key])
    elif current:
        result = hgflow.current(root)
    result['fresh'] = bool(missing)
    result['refreshed'] = min(data['refreshed'] for data in cached.values())
    result['refs'] = {key: data['rows'] for key, data in cached.items()}
    for row in result['refs']['bookmarks']:
        row['active'] = row['bookmark'] == result.get('bookmark')
    return result
