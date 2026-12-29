"""Suggest paired names from a child conversation's direct parent, without creating a checkout."""
from __future__ import annotations

from pathlib import Path

from freehand import checkout_guard, conversation_tree, hgflow, hgshares, vcs, workbench
from freehand.checkout_draft import _identity
from freehand.workbench import require


def parent_tree(cwd: Path, parent: str) -> Path:
    info = conversation_tree.member(parent, str(cwd))
    path = Path(info['cwd']).resolve()
    require(path.is_dir(), 'Parent folder not found. 父对话的工作目录不存在。', 409)
    workdir = workbench.read_json(info['path'] / 'config.json').get('workdir')
    require(workdir and Path(workdir).resolve() == path, 'Parent folder mismatch. 父对话工作目录记录不一致。', 409)
    return vcs.hg_root(path) or workbench.git_root(path)


def suggestion(cwd: Path, parent: str, data: dict) -> dict:
    tree = parent_tree(cwd, parent)
    root = Path(data['root'])
    base = checkout_guard.worktree_base(root, data['vcs'])
    if data['vcs'] == 'hg':
        main = hgshares.main_root(root)
        records = workbench.read_json(hgshares.registry(main))
        if root != main:
            hgshares._selectable(main, root, records)
        if tree not in (root, main):
            hgshares._selectable(main, tree, records)
        here = hgflow.current(tree)
        names = {checkout_guard.worktree_name(base, Path(path)) for path in records} | {main.name}
        branches = {b['branch'] for b in hgflow.refs(tree, 'branches', '--closed', fields='branch')}
        branches.update(hgshares.working_branches(main, records))
        target = here['branch']
    else:
        rows = workbench.registered_worktrees(root, details=True)
        here = next((w for w in rows if w['path'] == str(tree)), None)
        require(here and (tree == root or workbench.same_repository(root, tree)),
                'Parent worktree is not in this repository. 父对话工作树不属于当前仓库。', 409)
        names = {checkout_guard.worktree_name(base, Path(w['path'])) for w in rows}
        branches = data['heads']
        target = here['branch'] if here['branch'] in branches else ''
    if not here['node'].strip('0'):
        return {}
    stem = here['branch'] or tree.name
    number = 1
    while f'{tree.name}-{number:02}' in names or f'{stem}-{number:02}' in branches:
        number += 1
    source = dict(path=str(tree), identity=_identity(tree, data['vcs']),
                  branch=here['branch'], bookmark=here.get('bookmark'))
    return dict(source=source, directory=f'{tree.name}-{number:02}', branch=f'{stem}-{number:02}', target=target)
