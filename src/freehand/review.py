"""Mercurial history and worktree overview, and conflict review for both Git and Mercurial."""
from __future__ import annotations

import json
import re
from pathlib import Path

from freehand import hgflow, hgshares, vcs
from freehand.vcs import hg
from freehand.workbench import git_root, require


def compare(root: Path, data: dict) -> dict:
    revisions = [data.get('base'), data.get('target')]
    require(all(isinstance(ref, str) and re.fullmatch('[a-fA-F0-9]{1,64}', ref) for ref in revisions),
            'Enter two changeset IDs.')
    left, right = [hgflow.revision(root, ref)[0] for ref in revisions]
    patch = hg(root, 'diff', '--git', '-r', left, '-r', right)
    return {'patch': patch[:400_000], 'cut': len(patch) > 400_000}


def history(root: Path) -> dict:
    graph = hg(root, 'log', '-G', '-l', '80', '-T', '{node|short} {branch} {bookmarks} {desc|firstline}\\n')
    rows = json.loads(hg(root, 'heads', '-Tjson', allowed=(0, 1)) or '[]')
    return {'graph': graph, 'heads': [{'name': r['branch'], 'node': r['node']} for r in rows]}


def overview(root: Path) -> dict:
    rows = hgshares.locations(root, hgflow.status(root)).get('worktrees', [])
    # A single revset resolves all parents against the selected working folder.
    nodes = {row['node'] for row in rows if row.get('node')}
    require(all(re.fullmatch('[0-9a-f]{40}', n) for n in nodes), 'Invalid changeset.')
    if nodes:
        revset = ' or '.join(f'id("{n}")' for n in nodes)
        pending = hg(root, 'log', '-r', f'({revset}) - ancestors(.)', '-T', '{node}\\n').splitlines()
        for row in rows:
            row['pending'] = row.get('node') in pending
    return {'rows': rows}


def read(cwd: Path, data: dict) -> dict:
    require(str(cwd) == data.get('cwd'), 'Refresh the version control panel.', 409)
    folder = vcs.hg_root(cwd)
    root = folder or git_root(cwd)
    action = data.get('view')
    if action in ('conflicts', 'conflict'):
        from freehand import conflicts
        if action == 'conflict':
            return conflicts.review(root, bool(folder), data.get('path'))
        return {'paths': list(conflicts.unresolved(root, bool(folder))),
                'unshelving': bool(folder and (root / '.hg/shelvedstate').is_file())}
    require(folder and action in ('history', 'compare', 'overview'), 'Unknown review view.')
    if action == 'history':
        return history(root)
    if action == 'compare':
        return compare(root, data)
    return overview(root)
