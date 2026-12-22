"""Read the direct parent's live checkout only when a child opens the creation form."""
from __future__ import annotations

import re
from pathlib import Path

from freehand import checkout_guard, conversation_tree, git_worktrees, hgflow, hgshares, session, vcs, workbench
from freehand.checkout_draft import STALE, _identity
from freehand.workbench import require


def parent_path(cwd: Path, parent: str) -> Path:
    info = conversation_tree.member(parent, str(cwd))
    path = Path(info['cwd'])
    config = workbench.read_json(session.sessions_dir() / parent / 'config.json')
    require(path.is_dir() and path.resolve() == path and config.get('workdir') == str(path), STALE, 409)
    return path


def suggestion(cwd: Path, parent: str) -> dict:
    path = parent_path(cwd, parent)
    if root := vcs.hg_root(cwd):
        kind = 'hg'
        main = hgshares.main_root(root)
        tree = vcs.hg_root(path)
        require(tree and (tree == root or tree == path), STALE, 409)
        records = workbench.read_json(hgshares.registry(main))
        names = [Path(p).name for p in records]
        if tree != root:
            if root != main:
                hgshares._selectable(main, root, records)
            if tree != main:
                hgshares._selectable(main, tree, records)
        here = hgflow.current(tree)
        branch = here['bookmark'] or here['branch']
        node = here['node']
        stem = tree.name
        if records.get(str(tree), {}).get('managed'):
            for name in ('freehand', branch.replace('/', '-')[:48]):
                if re.fullmatch(re.escape(name) + '-[0-9a-f]{10}', stem):
                    stem = name
    else:
        kind = 'git'
        root = workbench.git_root(cwd)
        tree = workbench.git_root(path)
        require(tree == root or (tree == path and workbench.same_repository(root, tree)), STALE, 409)
        rows = workbench.registered_worktrees(root, details=True)
        row = next((w for w in rows if w['path'] == str(tree)), None)
        require(row, STALE, 409)
        branch, node = row['branch'], row['node']
        names = [Path(w['path']).name for w in rows]
        stem = tree.name
        slug = re.sub(r'[^A-Za-z0-9_.-]', '-', branch)[:60]
        if slug and re.fullmatch(re.escape(slug) + '-[0-9a-f]{6}', stem) and git_worktrees.receipt(tree).is_file():
            stem = slug
    require(node and node.strip('0'), 'Make a first commit in the parent checkout. 请先在父工作目录完成首次提交。')
    source = {'path': str(tree), 'branch': branch, 'node': node, 'identity': _identity(tree, kind)}
    return {'source': source, 'names': names, 'stem': stem, 'namedBranch': here['branch'] if kind == 'hg' else branch,
            'parentBranch': here['parent_branch'] if kind == 'hg' else branch}


def validate(cwd: Path, data: dict, parent: str | None) -> None:
    if data['action'] == 'share' and not data.get('parentSource'):
        return  # The Share creator validates the directory for both drafts and workbench operations.
    require(data['action'] in ('new', 'share') and checkout_guard.valid_directory(data['directory'])
            and (parent or not data.get('parentSource')),
            'Choose a single directory name. 请输入单层目录名。')
    if data.get('parentSource'):
        here = suggestion(cwd, parent)['source']
        require(here == data['parentSource'], STALE, 409)
        if data['action'] == 'share':
            require(data.get('base') == here['node'], STALE, 409)
