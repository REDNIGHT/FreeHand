"""Read-only checkout proposals, validated again under the workbench lock at session creation."""
from __future__ import annotations

import shutil
from pathlib import Path

from freehand import checkout_activity, checkout_guard, conversation_branch, gitflow, hgflow, hgshares
from freehand import merge_target, session, vcs, workbench
from freehand.workbench import git, registered_worktrees, require, same_repository

STALE = 'Checkout changed. Refresh and choose again. 工作位置已变化，请刷新后重选。'
REPLACED = 'Worktree folder or metadata replaced. 工作树目录或元数据已被替换。'
BRANCH_CHANGED = 'Source branch changed. Select the worktree again. 来源分支已切换，请重新选择工作树。'


def _identity(path: Path, vcs_name: str) -> str:
    # Directory and metadata can both be recreated at the same path and branch.
    try:
        stats = [p.lstat() for p in (path, path / ('.' + vcs_name))]
    except OSError:
        return ''
    return ':'.join(f'{s.st_dev}:{s.st_ino}' for s in stats)


def hg_refs(cwd: Path, data: dict) -> dict:
    root = vcs.hg_root(cwd)
    require(root and str(root) == data.get('root'), STALE, 409)
    path = Path(str(data.get('path')))
    if path != root:
        # Listing a saved location does not authorize executing Hg in an arbitrary neighbour.
        locations = hgshares.locations(root, include_saved=True)
        row = next((w for w in locations['worktrees'] if w['path'] == str(path)), None)
        require(row and (not row.get('unregistered') or row.get('selectable')), STALE, 409)
        main = Path(locations['main']) if locations.get('main') else hgshares.main_root(root)
        if path != main:
            hgshares._selectable(main, path, workbench.read_json(hgshares.registry(main)))
    require(path.resolve() == path and data.get('identity') and _identity(path, 'hg') == data['identity'], STALE, 409)
    if data.get('shared') == '1':
        return hgflow.branch_view(path, include_branches=False)
    return hgflow.branch_view(path)


def choices(cwd: Path) -> dict:
    root = vcs.hg_root(cwd)
    if root:
        # Only initial discovery is optional. A submitted checkout still has to pass every Hg check.
        if shutil.which('hg') is None:
            return {'repo': False}
        data = {'vcs': 'hg', **hgshares.locations(root, include_saved=True)}
    else:
        try:
            root = workbench.git_root(cwd)
        except workbench.WorkbenchError:
            from freehand import project_init
            return {'repo': False, **project_init.offer(cwd)}
        rows = registered_worktrees(root, details=True)
        require(rows, STALE, 409)
        rows[0]['main'] = True
        heads, _ = merge_target.local_heads(root)
        data = {'vcs': 'git', 'worktrees': rows, 'heads': heads}
    rows = data['worktrees']
    for row in rows:
        row['identity'] = _identity(Path(row['path']), data['vcs'])
    rows.sort(key=lambda w: not w.get('main'))
    return {'repo': True, 'cwd': str(cwd), 'root': str(root), **data}


def activity(bench, cwd: Path) -> dict:
    # Never accept client-provided paths for an occupancy lookup.
    if root := vcs.hg_root(cwd):
        rows = hgshares.locations(root, include_saved=True)['worktrees']
        name = 'hg'
    else:
        rows = registered_worktrees(workbench.git_root(cwd))
        name = 'git'
    users = checkout_activity.occupancy([w['path'] for w in rows], ids_only=True)

    def busy(sid):
        c = bench.hub.controllers.get(sid)
        return bool(c and c.busy) or workbench.locked(session.sessions_dir() / sid)

    return {'worktrees': [{'path': raw, 'identity': _identity(Path(raw), name), 'count': len(group['users']),
                           'recent': group.get('conversation', 0), 'busy': any(busy(u['id']) for u in group['users'])}
                          for raw, group in users.items()]}


def _git(bench, cwd: Path, data: dict, metadata: dict, **session_options) -> Path:
    root = workbench.git_root(cwd)
    rows = registered_worktrees(root, details=True)
    row = next((r for r in rows if r['path'] == data.get('path')), None)
    require(row, 'Source worktree not registered. 来源工作树已移除或未登记。', 409)
    tree = Path(row['path'])
    require(tree == tree.resolve() and data['identity'] == _identity(tree, 'git'), REPLACED, 409)
    require(tree == root or same_repository(root, tree), 'Different repository. 来源工作树不属于当前仓库。', 409)
    require(session.trust(tree) in (None, session.trust(cwd)), 'Conflicting worktree trust decisions.', 403)
    action = data['action']
    require(action in ('use', 'branch', 'worktree'), 'Choose a checkout action.')
    branch = row['branch'] if action == 'use' else gitflow.branch_name(data.get('branch'))
    heads, _ = merge_target.local_heads(root)
    target = data.get('target')
    require(target == '' or (isinstance(target, str) and target in heads),
            merge_target.STALE, 409)
    if action != 'use':
        require(row['branch'] == data.get('expected'), BRANCH_CHANGED, 409)
        require(not any(r['branch'] == branch for r in rows), 'Branch already checked out. 分支已绑定工作树。', 409)
        gitflow.check_new_branch(root, branch)
        if action == 'worktree':
            name = data['directory']
            base = checkout_guard.worktree_base(root, 'git')
            require(not any(checkout_guard.worktree_name(base, Path(r['path'])) == name for r in rows),
                    'Worktree name in use. 工作树名称已占用。', 409)
            require(row['node'].strip('0'), 'Make a first commit. 请先完成首次提交。')
            tree = gitflow.add_worktree(root, branch, row['node'], prefer_name=True, directory=name)
            require(same_repository(root, tree), STALE, 409)
        else:
            require(not row['locked'], 'Worktree locked. 工作树已锁定。', 409)
            bench.idle_folder(tree, terminals=True, tree_action='merge')
            git(tree, 'switch', '--no-guess', '--no-overwrite-ignore', '-c', branch)
        require(git(tree, 'branch', '--show-current').strip() == branch, STALE, 409)
    info = None if tree == root else {'project': cwd, 'branch': branch, 'base': row['node']}
    folder = session.create(cwd if tree == root else tree, interactive=True, worktree=info, web=True,
                            metadata=metadata, **session_options)
    conversation_branch.save_merge(folder, {'target': target})
    return folder


def bind(bench, cwd: Path | None, data: dict, metadata: dict, **session_options) -> Path:
    require(cwd and str(cwd) == data.get('cwd'), 'Project folder changed. 项目目录已变化。', 409)
    require(data.get('identity'), 'Missing worktree identity. 无法确认工作树目录身份。', 409)
    if data['action'] == 'worktree':
        name = data.get('directory')
        require(isinstance(name, str) and all(checkout_guard.valid_directory(part) for part in name.split('/')),
                'Invalid worktree path. 工作树路径无效。')
        if data.get('fromParent'):
            from freehand import child_checkout
            parent = metadata.get('tree_parent')
            require(parent and str(child_checkout.parent_tree(cwd, parent)) == data.get('path'),
                    'Parent worktree changed. 父对话已切换工作树，请重新选择。', 409)
    hg = bool(vcs.hg_root(cwd))
    require(data.get('vcs') == ('hg' if hg else 'git'), 'Repository type changed. 仓库类型已变化。', 409)
    if hg:
        from freehand import hg_draft
        return hg_draft.bind(bench, cwd, data, metadata, **session_options)
    return _git(bench, cwd, data, metadata, **session_options)
