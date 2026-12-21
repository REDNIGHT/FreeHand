"""Read-only checkout proposals, validated again under the workbench lock at session creation."""
from __future__ import annotations

from pathlib import Path

from freehand import checkout_lock, gitflow, hgflow, hgshares, merge_target, session, vcs, workbench
from freehand.workbench import git, registered_worktrees, require, same_repository

STALE = 'Checkout changed. Refresh and choose again. 工作位置已变化，请刷新后重选。'


def _identity(path: Path, vcs_name: str) -> str:
    # Directory and metadata can both be recreated at the same path and branch.
    try:
        stats = [p.lstat() for p in (path, path / ('.' + vcs_name))]
    except OSError:
        return ''
    return ':'.join(f'{s.st_dev}:{s.st_ino}' for s in stats)


def _shares(root: Path) -> dict:
    here = hgflow.branch_view(root)
    locations = hgshares.locations(root, include_saved=True)
    main = hgshares.main_root(root)
    records = workbench.read_json(hgshares.registry(main))
    for row in locations['worktrees']:
        path = Path(row['path'])
        if row.get('unregistered') and not row.get('selectable'):
            continue  # Discovery does not authorize running Hg in another folder.
        try:
            if path == root:
                row.update(here)
            else:
                if path != main:
                    hgshares._selectable(main, path, records)
                row.update(hgflow.branch_view(path))
        except (workbench.WorkbenchError, vcs.HgError, OSError) as exc:
            row['error'] = str(exc)
    return {'vcs': 'hg', **locations}


def choices(bench, cwd: Path) -> dict:
    root = vcs.hg_root(cwd)
    if root:
        data = _shares(root)
    else:
        try:
            root = workbench.git_root(cwd)
        except workbench.WorkbenchError:
            return {'repo': False}
        rows = registered_worktrees(root, details=True)
        require(rows, STALE, 409)
        rows[0]['main'] = True
        heads, _ = merge_target.local_heads(root)
        data = {'vcs': 'git', 'worktrees': rows, 'heads': heads}
    rows = data['worktrees']
    users = checkout_lock.occupancy([r['path'] for r in rows], ids_only=True)

    def busy(sid):
        c = bench.hub.controllers.get(sid)
        return bool(c and c.busy) or workbench.locked(session.sessions_dir() / sid)

    for row in rows:
        group = users[row['path']]
        row['count'] = len(group['users'])
        row['recent'] = group.get('conversation', 0)
        row['busy'] = any(busy(u['id']) for u in group['users'])
        row['identity'] = _identity(Path(row['path']), data['vcs'])
    rows.sort(key=lambda w: (not w.get('main'), -w['recent']))
    return {'repo': True, 'cwd': str(cwd), 'root': str(root), 'locked': checkout_lock.default_locked(), **data}


def _git(bench, cwd: Path, data: dict, metadata: dict) -> Path:
    root = workbench.git_root(cwd)
    rows = registered_worktrees(root, details=True)
    row = next((r for r in rows if r['path'] == data.get('path')), None)
    require(row and row['branch'] == data.get('expected') and row['node'] == data.get('node'), STALE, 409)
    tree = Path(row['path'])
    require(tree == tree.resolve() and data['identity'] == _identity(tree, 'git')
            and (tree == root or same_repository(root, tree)), STALE, 409)
    require(session.trust(tree) in (None, session.trust(cwd)), 'Conflicting worktree trust decisions.', 403)
    action = data['action']
    require(action in ('use', 'switch', 'create', 'isolate', 'new'), 'Choose a checkout action.')
    branch = row['branch'] if action == 'use' else gitflow.branch_name(data.get('branch'))
    heads, _ = merge_target.local_heads(root)
    target = data.get('target')
    require(target == '' or (isinstance(target, str) and target in heads and target != branch),
            merge_target.STALE, 409)
    if action != 'use':
        require(not any(r['branch'] == branch for r in rows), 'Branch already checked out. 分支已绑定工作树。', 409)
        git(root, 'check-ref-format', '--branch', branch)
        if action in ('switch', 'isolate'):
            require(branch in heads and heads[branch] == data.get('head'), STALE, 409)
        else:
            require(branch not in heads, 'Branch already exists. 分支已存在。', 409)
        if action in ('isolate', 'new'):
            base = '' if action == 'isolate' else row['node']
            tree = gitflow.new_worktree(cwd, branch, base, existing=action == 'isolate')
            require(same_repository(root, tree), STALE, 409)
        else:
            require(not row['locked'], 'Worktree locked. 工作树已锁定。', 409)
            bench.idle_folder(tree, terminals=True, tree_action='merge')
            require(not git(tree, 'status', '--porcelain=v1', '--untracked-files=normal').strip(),
                    'Commit or move pending changes first. 请先处理未提交改动。', 409)
            git(tree, 'switch', '--no-guess', '--no-overwrite-ignore', *(['-c'] if action == 'create' else []), branch)
        require(git(tree, 'branch', '--show-current').strip() == branch, STALE, 409)
    info = None if tree == root else {'project': cwd, 'branch': branch, 'base': row['node']}
    folder = session.create(cwd if tree == root else tree, interactive=True, worktree=info, web=True, metadata=metadata)
    session._atomic_write_json(folder / merge_target.FILE, {'target': target})
    return folder


def _hg(bench, cwd: Path, data: dict, metadata: dict) -> Path:
    root = vcs.hg_root(cwd)
    require(root and data['action'] in ('use', 'share', 'update'), STALE, 409)
    path = Path(str(data.get('path')))
    require(path.is_absolute() and path.resolve() == path and data['identity'] == _identity(path, 'hg'), STALE, 409)

    def prepare(tree):
        here = hgflow.current(tree)
        if 'node' in data:
            require((here['node'], here['branch'], here['bookmark']) ==
                    (data['node'], data.get('expected'), data.get('bookmark')), STALE, 409)
        if data['action'] == 'update':
            bench.idle_folder(tree, terminals=True, tree_action='merge')
            hgflow.clean(tree)
            node, bookmark = hgflow.revision(tree, data.get('branch'))
            require(node == data.get('head') and bool(bookmark) == data.get('isBookmark'), STALE, 409)
            hgflow.update(tree, bookmark or node)

    if data['action'] == 'share':
        require(data.get('mode') in ('folder', 'bookmark', 'branch') and path == root, STALE, 409)
        require(data['mode'] == 'folder' or data.get('branch'), 'Name the branch or bookmark.')
        prepare(root)
        options = {k: data.get(k) for k in ('vcs', 'mode', 'branch', 'base')}
        return hgshares.bind(cwd, options, metadata=metadata)
    if path == root:
        prepare(root)
        return session.create(cwd, interactive=True, web=True, metadata=metadata)
    return hgshares.bind(cwd, data, metadata=metadata, prepare=prepare)


def bind(bench, cwd: Path | None, data: dict, metadata: dict) -> Path:
    require(cwd and str(cwd) == data.get('cwd') and data.get('identity'), STALE, 409)
    require(type(data.get('locked')) is bool, 'Choose a branch lock setting.')
    hg = bool(vcs.hg_root(cwd))
    require(data.get('vcs') == ('hg' if hg else 'git'), STALE, 409)
    folder = (_hg if hg else _git)(bench, cwd, data, metadata)
    if checkout_lock.state(folder)['locked'] != data['locked']:
        checkout_lock._save(folder, data['locked'])
    return folder
