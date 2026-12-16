"""On-demand history and review actions shared by the Git and Mercurial panels."""
from __future__ import annotations

import json
import re
from pathlib import Path

from freehand import hgflow, hgshares, vcs
from freehand.vcs import hg
from freehand.workbench import WorkbenchError, git, git_root, registered_worktrees, require, same_repository


def patch(text: str) -> dict:
    return {'patch': text[:400_000], 'cut': len(text) > 400_000}


def compare(root: Path, mercurial: bool, data: dict) -> dict:
    revisions = [data.get('base'), data.get('target')]
    require(all(isinstance(ref, str) and re.fullmatch('[a-fA-F0-9]{1,64}', ref) for ref in revisions),
            'Enter two changeset IDs.')
    if mercurial:
        left, right = [hgflow.revision(root, ref)[0] for ref in revisions]
        return patch(hg(root, 'diff', '--git', '-r', left, '-r', right))
    commits = [git(root, 'rev-parse', '--verify', ref + '^{commit}').strip() for ref in revisions]
    return patch(git(root, 'diff', '--no-ext-diff', '--no-textconv', '--no-color', *commits, '--'))


def history(root: Path, mercurial: bool) -> dict:
    # Both VCSs provide a topologically ordered graph including branches not reachable from HEAD.
    if mercurial:
        graph = hg(root, 'log', '-G', '-l', '80', '-T', '{node|short} {branch} {bookmarks} {desc|firstline}\\n')
        rows = json.loads(hg(root, 'heads', '-Tjson', allowed=(0, 1)) or '[]')
        return {'graph': graph, 'heads': [{'name': r['branch'], 'node': r['node']} for r in rows]}
    graph = git(root, 'log', '--graph', '--branches', '--remotes', '--no-color', '--decorate=short',
                '-80', '--format=%h %d %s')
    heads = git(root, 'for-each-ref', '--no-merged=HEAD', '--format=%(objectname) %(refname:short)', 'refs/heads')
    return {'graph': graph, 'heads': [{'node': line.split()[0], 'name': line.split()[1]}
                                      for line in heads.splitlines()]}


def overview(cwd: Path, root: Path, mercurial: bool) -> dict:
    if mercurial:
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
    rows = []
    for item in registered_worktrees(cwd):
        path = Path(item['path'])
        try:
            require(path == root or same_repository(cwd, path), 'Unavailable worktree.')
            node = git(path, 'rev-parse', '--verify', 'HEAD').strip()
            count = int(git(root, 'rev-list', '--count', 'HEAD..' + node))
            changes = git(path, 'status', '--porcelain=v1', '--no-renames', '-z').count('\0')
            rows.append({**item, 'changes': changes, 'node': node, 'pending': bool(count), 'ahead': count})
        except WorkbenchError as exc:
            rows.append({**item, 'error': str(exc)})
    return {'rows': rows}


def stashes(root: Path) -> list[dict]:
    lines = git(root, 'stash', 'list', '--format=%gd%x09%H%x09%gs').splitlines()
    return [dict(zip(('name', 'node', 'title'), line.split('\t', 2))) for line in lines]


def stash(root: Path, data: dict, action: str) -> dict:
    if action == 'stash-create':
        message = data.get('message')
        require(isinstance(message, str) and 0 < len(message.strip()) <= 1000, 'Name this stash.')
        return {'output': git(root, 'stash', 'push', '-u', '-m', message)}
    row = next((r for r in stashes(root) if r['name'] == data.get('name') and r['node'] == data.get('node')), None)
    require(row and re.fullmatch(r'stash@\{\d+\}', row['name']), 'Stash list changed. Refresh first.', 409)
    if action == 'stash-show':
        return patch(git(root, 'stash', 'show', '--no-ext-diff', '--no-textconv', '--no-color',
                         '--include-untracked', '-p', row['name']))
    require(data.get('confirm') is True, 'Confirm the selected stash.')
    if action == 'stash-drop':
        return {'output': git(root, 'stash', 'drop', row['name'])}
    require(action in ('stash-apply', 'stash-restore'), 'Choose a stash operation.')
    require(not git(root, 'status', '--porcelain'), 'Commit or stash pending changes first.', 409)
    return {'output': git(root, 'stash', 'apply' if action == 'stash-apply' else 'pop', row['name'])}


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
    if action == 'history':
        return history(root, bool(folder))
    if action == 'compare':
        return compare(root, bool(folder), data)
    if action == 'overview':
        return overview(cwd, root, bool(folder))
    require(not folder and action in ('stashes', 'stash-show'), 'Unknown review view.')
    return {'stashes': stashes(root)} if action == 'stashes' else stash(root, data, action)
