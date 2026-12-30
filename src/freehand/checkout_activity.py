"""Read-only worktree commit times and conversation links. Neither grants permission to change a checkout."""
from __future__ import annotations

import contextlib
import re
import unicodedata
from pathlib import Path


def _key(path: Path) -> str:
    return unicodedata.normalize('NFC', str(path)).casefold()


def occupancy(paths: list[str], *, ids_only: bool = False, running=None) -> dict:
    """Only called for rows already listed by the workbench, never for arbitrary client paths."""
    from freehand import checkout_guard, session
    from freehand.workbench import read_json

    roots: dict[str, list[tuple[str, Path]]] = {}
    for raw in dict.fromkeys(paths):
        root = Path(raw).resolve()
        roots.setdefault(_key(root), []).append((raw, root))
    result = {raw: {'users': []} for raw in paths}
    if not session.sessions_dir().is_dir():
        return result
    # Many conversations use exactly the same working folder. Match its ancestors once per request.
    matches: dict[str, list[str]] = {}
    for d in session.sessions_dir().iterdir():
        if d.is_symlink() or not d.is_dir():
            continue
        info = read_json(d / 'session.json')
        if info.get('archived'):
            continue
        cwd = info.get('cwd')
        if not isinstance(cwd, str) or not Path(cwd).is_absolute():
            continue
        if cwd not in matches:
            path = Path(cwd).resolve()
            # Include every enclosing tree. A case-folded match alone doesn't imply the same directory.
            matches[cwd] = [raw for parent in (path, *path.parents) for raw, root in roots.get(_key(parent), ())
                            if checkout_guard.within(path, root)]
        if not matches[cwd]:
            continue
        user = {'id': d.name}
        updated = 0
        if ids_only or running is not None:
            meta = d / '.state' / 'meta.json'
            with contextlib.suppress(OSError):
                updated = (meta if meta.is_file() else d / 'session.json').stat().st_mtime
        if running is not None:
            user.update(updated=updated, running=running(d))
        if not ids_only:
            title = info.get('title') or (session.first_user_text(d) if running is None else '') or d.name
            user.update(title=title[:100], archived=False)
        for raw in matches[cwd]:
            result[raw]['users'].append(user)
            if ids_only and updated:
                result[raw]['conversation'] = max(updated, result[raw].get('conversation', 0))
    return result


def git_trees(root: Path, trees: list[dict], stamps: dict) -> None:
    from freehand import workbench as wb
    # Detached HEADs may not be branch tips. Query their commits in the shared repository, never in a neighbour.
    missing = {w['HEAD'] for w in trees if re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', w.get('HEAD', ''))
               and w['HEAD'].strip('0') and w['HEAD'] not in stamps}
    if missing:
        try:
            rows = wb.read_git(root, 'log', '--no-walk=unsorted', '--format=%H %ct', *missing, '--', names=[])
            for line in rows.splitlines():
                oid, _, value = line.partition(' ')
                if oid in missing and value.isdigit():
                    stamps[oid] = int(value)
        except wb.WorkbenchError:
            pass  # Unavailable commits have no time; the rest of the list is still usable.
    for tree in trees:
        tree['committed'] = stamps.get(tree.get('HEAD'))
