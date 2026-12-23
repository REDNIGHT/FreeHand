"""Suggest paired names from a child conversation's direct parent, without creating a checkout."""
from __future__ import annotations

from pathlib import Path

from freehand import conversation_tree, hgflow, hgshares, merge_target, session, vcs, workbench
from freehand.checkout_draft import STALE, _identity
from freehand.workbench import require


def parent_tree(cwd: Path, parent: str) -> Path:
    info = conversation_tree.member(parent, str(cwd))
    path = Path(info['cwd'])
    config = workbench.read_json(info['path'] / 'config.json')
    require(path.is_dir() and path.resolve() == path and config.get('workdir') == str(path), STALE, 409)
    return vcs.hg_root(path) or workbench.git_root(path)


def suggestion(cwd: Path, parent: str, data: dict) -> dict:
    tree = parent_tree(cwd, parent)
    root = Path(data['root'])
    prefs = workbench.read_json(session.sessions_dir() / parent / merge_target.FILE)
    if data['vcs'] == 'hg':
        main = hgshares.main_root(root)
        records = workbench.read_json(hgshares.registry(main))
        if root != main:
            hgshares._selectable(main, root, records)
        if tree not in (root, main):
            hgshares._selectable(main, tree, records)
        here = hgflow.current(tree)
        names = {Path(path).name for path in records} | {main.name}
        branches = {b['branch'] for b in hgflow.refs(tree, 'branches', '--closed', fields='branch')}
        ref = prefs.get('hgRef')
        if not ref:
            saved = prefs.get('hg')
            if saved is None:
                saved = dict(here if tree == main else hgflow.current(main), path=str(main))
            if saved:
                kind = 'bookmark' if saved['bookmark'] else 'branch'
                ref = {'kind': kind, 'name': saved[kind], 'path': saved['path']}
        if ref and ref['kind'] == 'bookmark' and ref['path'] != str(root):
            dest = Path(ref['path'])
            if dest != main:
                hgshares.verified(main, dest, records)
            marks = hgflow.refs(dest, 'bookmarks', fields='bookmark')
            mark = next((r for r in marks if r['bookmark'] == ref['name']), None)
            ref = dict(ref, identity=_identity(dest, 'hg'), node=mark['node']) if mark else None
        target = ref or ''
    else:
        rows = workbench.registered_worktrees(root, details=True)
        here = next((w for w in rows if w['path'] == str(tree)), None)
        require(here and (tree == root or workbench.same_repository(root, tree)), STALE, 409)
        names = {Path(w['path']).name for w in rows}
        branches = data['heads']
        target = prefs.get('target', rows[0]['branch'])
        if target not in branches:
            target = ''
    if not here['node'].strip('0'):
        return {}
    stem = here['branch'] or tree.name
    number = 1
    while f'{tree.name}-{number:02}' in names or f'{stem}-{number:02}' in branches:
        number += 1
    source = dict(path=str(tree), identity=_identity(tree, data['vcs']), node=here['node'],
                  branch=here['branch'], bookmark=here.get('bookmark'))
    return dict(source=source, directory=f'{tree.name}-{number:02}', branch=f'{stem}-{number:02}', target=target)
