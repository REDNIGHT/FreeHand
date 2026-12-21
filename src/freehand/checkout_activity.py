"""Read-only activity signals for the visible worktree list. No checkout scans on a composer refresh."""
from __future__ import annotations

import contextlib
import re
import stat
from pathlib import Path

from freehand import safepath


def occupancy(paths: list[str], *, ids_only: bool = False) -> dict:
    """Only called for rows already listed by the workbench, never for arbitrary client paths."""
    from freehand import checkout_guard, session
    from freehand.workbench import read_json

    roots = {raw: Path(raw).resolve() for raw in paths}
    result = {raw: {'users': []} for raw in roots}
    if not session.sessions_dir().is_dir():
        return result
    for d in session.sessions_dir().iterdir():
        if d.is_symlink() or not d.is_dir():
            continue
        info = read_json(d / 'session.json')
        cwd = info.get('cwd')
        if not isinstance(cwd, str) or not Path(cwd).is_absolute():
            continue
        path = Path(cwd).resolve()
        for raw, root in roots.items():
            if checkout_guard.within(path, root):
                user = {'id': d.name}
                if not ids_only:  # The new conversation picker never needs to open the transcript for titles.
                    title = info.get('title') or session.first_user_text(d) or d.name
                    user.update(title=title[:100], archived=bool(info.get('archived')))
                result[raw]['users'].append(user)
                meta = d / '.state' / 'meta.json'
                with contextlib.suppress(OSError):
                    updated = (meta if meta.is_file() else d / 'session.json').stat().st_mtime
                    result[raw]['conversation'] = max(updated, result[raw].get('conversation', 0))
    return result


def modified(root: Path, files: list[dict]) -> float | None:
    latest = None
    for item in files:
        try:
            info = safepath.check_within(root, root / item['path']).lstat()
        except (OSError, ValueError):
            continue  # A deletion has no reliable file timestamp. Don't substitute the parent's mtime.
        if stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
            latest = max(latest, info.st_mtime) if latest is not None else info.st_mtime
    return latest


def git_trees(root: Path, trees: list[dict], current_files: list[dict], stamps: dict) -> None:
    from freehand import workbench as wb
    for tree in trees:
        oid = tree.get('HEAD', '')
        if re.fullmatch(r'[0-9a-f]{40,64}', oid) and oid.strip('0') and oid not in stamps:
            try:
                stamps[oid] = int(wb.read_git(root, 'log', '-1', '--format=%ct', oid, '--', names=[]))
            except ValueError:
                stamps[oid] = None
        tree['committed'] = stamps.get(oid)
        if 'bare' in tree or 'prunable' in tree:
            continue
        path = Path(tree['worktree'])
        try:
            if path == root:
                files = current_files
                if any(f['path'].endswith('/') for f in files):
                    files = wb.status_rows(root, wb.filters(root), all_untracked=True)
            elif path.is_absolute() and path.resolve() == path and wb.same_repository(root, path):
                files = wb.status_rows(path, wb.filters(path), all_untracked=True)
            else:
                continue
            tree['modified'] = modified(path, files)
        except (OSError, ValueError, RuntimeError):
            continue  # A missing or busy neighbour must not prevent listing the remaining worktrees.
