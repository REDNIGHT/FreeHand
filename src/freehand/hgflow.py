"""Human-operated local Mercurial actions. Never accept a revset or pattern from the client."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from freehand.vcs import HgError, hg
from freehand.workbench import inside, require


def current(root: Path) -> dict:
    template = '{dict(branch,activebookmark,p1node,p1rev,p2rev,parent=join(p1 % "{branch}"))|json}'
    w = json.loads(hg(root, 'log', '-r', 'wdir()', '-T', template))
    return {'branch': w['branch'], 'bookmark': w['activebookmark'], 'node': w['p1node'],
            'rev': w['p1rev'], 'merging': w['p2rev'] != -1, 'new_branch': w['branch'] != w['parent']}


def files(root: Path) -> list[dict]:
    return [{'status': item[0], 'path': item[2:]} for item in hg(root, 'status', '-0').split('\0') if item]


def summary(root: Path) -> dict:
    info = {'repo': True, 'vcs': 'hg', 'root': str(root)}
    try:
        return {**info, **current(root)}
    except HgError as exc:
        return {**info, 'error': str(exc)}


def status(root: Path) -> dict:
    return {'vcs': 'hg', 'root': str(root), **current(root), 'files': files(root),
            'history': json.loads(hg(root, 'log', '-l', '30', '-Tjson'))}


def revision(root: Path, ref: str) -> tuple[str, str]:
    """Return the full changeset and, only for an explicitly selected bookmark, its name."""
    require(isinstance(ref, str) and ref and len(ref) <= 255, 'Choose a revision.')
    if ref == '.':
        node = current(root)['node']
        require(node != '0' * 40, 'Make a first commit before creating a Share.')
        return node, ''
    if re.fullmatch(r'[a-fA-F0-9]{40}', ref):
        node = hg(root, 'log', '-r', f'id("{ref}")', '-T', '{node}')
        require(node and node != '0' * 40, 'Unknown changeset.')
        return node, ''
    for row in json.loads(hg(root, 'bookmarks', '-Tjson')):
        if ref == row['bookmark']:
            return row['node'], ref
    for row in json.loads(hg(root, 'branches', '-Tjson')):
        if ref == row['branch']:
            return row['node'], ''
    require(re.fullmatch(r'[0-9]+|[a-fA-F0-9]{6,39}', ref), 'Unknown branch, bookmark or revision.')
    spec = f'rev({int(ref)})' if ref.isdigit() and len(ref) <= 10 else f'id("{ref}")'
    node = hg(root, 'log', '-r', spec, '-T', '{node}')
    require(re.fullmatch('[0-9a-f]{40}', node), 'Unknown or ambiguous revision.')
    return node, ''


def diff(root: Path, data: dict, history: bool) -> dict:
    if history:
        node, _ = revision(root, data.get('commit'))
        patch = hg(root, 'diff', '--git', '--change', node)
    else:
        path = data.get('path')
        entry = next((f for f in files(root) if f['path'] == path), None)
        require(entry, 'Choose a changed file.')
        file = inside(root, path, exists=False)
        if entry['status'] == '?':
            require(file.is_file() and file.stat().st_size <= 1_000_000 and not (root / path).is_symlink(),
                    'Cannot preview this file.')
            patch = '\n'.join('+' + line for line in file.read_text(errors='replace').splitlines())
        else:
            patch = hg(root, 'diff', '--git', '--', 'path:' + path)
    return {'patch': patch[:400_000], 'cut': len(patch) > 400_000}


def clean(root: Path) -> dict:
    here = current(root)
    require(not here['merging'] and not here['new_branch'] and not files(root),
            'Commit or move pending changes and untracked files first. 请先处理未提交改动及未跟踪文件。', 409)
    return here


def update(root: Path, node: str) -> str:
    return hg(root, '--config', 'merge.checkignored=abort', '--config', 'merge.checkunknown=abort',
              'update', '--check', '--rev', node)


def operate(root: Path, data: dict) -> dict:
    action = data.get('action')
    if action == 'add':
        paths = data.get('paths')
        unknown = {f['path'] for f in files(root) if f['status'] == '?'}
        require(isinstance(paths, list) and paths and all(isinstance(p, str) and p in unknown for p in paths),
                'Select untracked files.')
        out = hg(root, 'add', '--', *('path:' + p for p in paths))
    elif action == 'commit':
        message = data.get('message')
        require(isinstance(message, str) and message.strip() and len(message) <= 10000, 'Write a commit message.')
        out = hg(root, 'commit', '--message', message)
    elif action == 'switch':
        clean(root)
        node, bookmark = revision(root, data.get('branch'))
        out = update(root, bookmark or node)
    else:
        return manage(root, data)
    return {'output': out[-4000:]}


def details(root: Path, data: dict) -> dict:
    tab = data.get('tab')
    if tab == 'refs':
        return {'branches': json.loads(hg(root, 'branches', '--closed', '-Tjson')),
                'bookmarks': json.loads(hg(root, 'bookmarks', '-Tjson'))}
    if tab == 'remotes':
        from freehand import hgremote
        return {'paths': hgremote.paths(root)}
    require(tab == 'shelves', 'Choose a Mercurial tab.')
    if 'name' in data:
        name = shelf(root, data)
        patch = hg(root, 'shelve', '--list', '--patch', '--', name)
        return {'patch': patch[:400_000], 'cut': len(patch) > 400_000}
    return {'shelves': shelves(root)}


def shelves(root: Path) -> list[dict]:
    result = []
    for name in hg(root, 'shelve', '--list', '--quiet').splitlines():
        patch = root / '.hg/shelved' / (name + '.patch')
        require(patch.resolve() == patch and patch.is_file(), 'Refresh the shelf list.', 409)
        stat = patch.stat()
        key = hashlib.sha256(str((stat.st_ino, stat.st_mtime_ns, stat.st_size)).encode()).hexdigest()
        result.append({'name': name, 'key': key})
    return result


def shelf(root: Path, data: dict) -> str:
    entry = {'name': data.get('name'), 'key': data.get('key')}
    require(entry in shelves(root), 'This shelf changed. Refresh the list.', 409)
    return entry['name']


def manage(root: Path, data: dict) -> dict:
    action = data.get('action')
    if action in ('pull', 'push', 'incoming', 'outgoing', 'remote-add', 'remote-remove'):
        from freehand import hgremote
        return hgremote.operate(root, data)
    require(data.get('confirm') is True, 'Confirm the Mercurial operation.')
    name = data.get('name', '')
    if action in ('bookmark-create', 'bookmark-rename', 'branch-create', 'shelve'):
        require(isinstance(name, str) and re.fullmatch(r'[\w][\w .-]{0,79}', name) and name == name.strip(),
                'Choose a short name starting with a letter or number.')
    if action == 'shelve':
        require(not current(root)['merging'] and files(root), 'Choose a working folder with pending changes.')
        out = hg(root, 'shelve', '--unknown', '--name', name)
    elif action in ('unshelve', 'shelf-delete'):
        name = shelf(root, data)
        if action == 'shelf-delete':
            out = hg(root, 'shelve', '--delete', '--', name)
        else:
            clean(root)
            try:
                out = hg(root, '--config', 'merge.checkignored=abort', 'unshelve', '--tool', 'internal:merge',
                         '--name', name, *(['--keep'] if data.get('keep') is True else []))
            except HgError:
                if not (root / '.hg/shelvedstate').is_file():
                    raise
                from freehand.conflicts import unresolved
                return {'result': 'conflict', 'unresolved': list(unresolved(root, True))}
    elif action == 'unshelve-continue':
        require((root / '.hg/shelvedstate').is_file(), 'There is no unshelve to continue.', 409)
        out = hg(root, 'unshelve', '--continue')
    elif action == 'branch-create':
        clean(root)
        out = hg(root, 'branch', '--', name)
    elif action == 'branch-close':
        here = clean(root)
        require(name == here['branch'] and data.get('node') == here['node'], 'The branch has changed.', 409)
        out = hg(root, 'commit', '--close-branch', '-m', 'Close branch ' + name)
    elif action == 'bookmark-create':
        out = hg(root, 'bookmark', '--', name)
    elif action in ('bookmark-rename', 'bookmark-delete', 'bookmark-deactivate', 'bookmark-activate'):
        old = data.get('old')
        bookmarks = json.loads(hg(root, 'bookmarks', '-Tjson'))
        match = next((b for b in bookmarks if b['bookmark'] == old and b['node'] == data.get('node')), None)
        require(match, 'The bookmark changed. Refresh first.', 409)
        if action == 'bookmark-rename':
            out = hg(root, 'bookmark', '--rename', old, '--', name)
        elif action == 'bookmark-delete':
            require(not match['active'], 'Deactivate the bookmark first.')
            out = hg(root, 'bookmark', '--delete', '--', old)
        elif action == 'bookmark-deactivate':
            require(match['active'], 'Select the active bookmark.')
            out = hg(root, 'bookmark', '--inactive')
        else:
            clean(root)
            out = update(root, old)
    else:
        require(False, 'Unknown Mercurial operation.')
    return {'output': out[-4000:]}
