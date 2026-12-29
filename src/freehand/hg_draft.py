"""Execute only the Mercurial choices confirmed on the new-conversation page."""
from __future__ import annotations

from pathlib import Path

from freehand import checkout_guard, conversation_branch, hgflow, hgshares, session, workbench
from freehand.checkout_draft import BRANCH_CHANGED, REPLACED, STALE, _identity
from freehand.vcs import hg, hg_root
from freehand.workbench import require


def _ref(tree: Path, ref: dict, *, follow: bool = False) -> dict | None:
    # A branch and a private bookmark may have the same name. Never pass a name as a revset.
    kind = ref.get('kind')
    require(kind in ('branch', 'bookmark'), STALE, 409)
    if kind == 'bookmark':
        rows = hgflow.refs(tree, 'bookmarks', fields='bookmark,branch')
    else:
        rows = hgflow.refs(tree, 'branches', fields='branch')
    row = next((r for r in rows if r[kind] == ref.get('name')), None)
    if not row and follow and kind == 'branch':
        here = hgflow.current(tree)
        if here['new_branch'] and here['branch'] == ref.get('name'):
            return None
    require(row, 'Mainline not found. 所选主线已不存在。', 409)
    require(follow or row['node'] == ref.get('node'), 'Mainline moved. 主线指向已变化。', 409)
    return row


def _target(root: Path, source: Path | None, ref, *, follow: bool) -> dict:
    # An explicit empty destination suppresses the main-folder fallback in the Hg merge menu.
    result = {'hg': {}}
    if ref == '':
        return result
    require(isinstance(ref, dict), STALE, 409)
    main = hgshares.main_root(root)
    records = workbench.read_json(hgshares.registry(main))
    dest = Path(str(ref.get('path')))
    if dest != root:
        if root != main:
            hgshares.verified(main, root, records)
        if dest != main:
            hgshares.verified(main, dest, records)
            require(not records[str(dest)].get('hidden'), STALE, 409)
    require(dest.resolve() == dest and ref.get('identity') == _identity(dest, 'hg'), STALE, 409)
    row = _ref(dest, ref, follow=follow)
    result['hgRef'] = {key: ref[key] for key in ('kind', 'name', 'path')}
    # A logical target is not permission to switch any folder. Only an exact active match is mergeable.
    if row and dest != source and (dest == main or str(dest) in records):
        here = hgflow.current(dest)
        if (not here['new_branch'] and here['node'] == row['node'] and here['branch'] == row['branch']
                and (ref['kind'] == 'branch' or here['bookmark'] == ref['name'])):
            result['hg'] = {'path': str(dest), 'branch': here['branch'], 'bookmark': here['bookmark']}
    return result


def _apply(bench, tree: Path, data: dict, here: dict) -> dict:
    action = data['action']
    bench.idle_folder(tree, terminals=True, tree_action='merge')
    if action == 'deactivate':
        require(here['bookmark'] and not here['merging'], STALE, 409)
        hgflow.manage(tree, {'action': 'bookmark-deactivate', 'confirm': True,
                             'old': here['bookmark'], 'node': here['node']})
        final = hgflow.current(tree)
        require(not final['bookmark'] and final['node'] == here['node'] and final['branch'] == here['branch'],
                STALE, 409)
        return final
    name = data.get('branch' if action == 'branch' else 'newBookmark')
    hgflow.check_name(tree, name)
    marks = hgflow.refs(tree, 'bookmarks', fields='bookmark')
    require(not any(r['bookmark'] == name for r in marks), 'Name already in use. 名称已被使用。', 409)
    require(hgflow.switchable(tree)['node'] == here['node'], STALE, 409)
    if action == 'branch':
        if here['bookmark']:
            hg(tree, 'bookmark', '--inactive')
        hg(tree, 'branch', '--', name)
        return hgflow.current(tree)
    require('start' not in data, STALE, 409)
    hg(tree, 'bookmark', '--', name)
    final = hgflow.current(tree)
    require((final['node'], final['branch'], final['bookmark']) == (here['node'], here['branch'], name), STALE, 409)
    return final


def bind(bench, cwd: Path, data: dict, metadata: dict, **session_options) -> Path:
    root = hg_root(cwd)
    action = data['action']
    require(root and action in ('use', 'deactivate', 'bookmark', 'branch', 'worktree'), STALE, 409)
    path = Path(str(data.get('path')))
    require(path.is_absolute() and path.resolve() == path and data['identity'] == _identity(path, 'hg'), REPLACED, 409)
    creating = action == 'worktree'
    # Only explicit bookmark operations are tied to a particular revision.
    pinned = action in ('bookmark', 'deactivate')
    target = _target(root, None if creating else path, data.get('target', ''), follow=not pinned)

    if action in ('branch', 'worktree'):
        main = hgshares.main_root(root)
        records = workbench.read_json(hgshares.registry(main))
        branch = data.get('branch')
        require(isinstance(branch, str) and branch, 'Name the branch. 请填写分支名。')
        require(branch not in hgshares.working_branches(main, records),
                'Branch already exists. Choose another name. 分支已存在，请更换名称。', 409)

    def prepare(tree):
        here = hgflow.current(tree)
        if action != 'use':
            require(here['branch'] == data.get('expected'), BRANCH_CHANGED, 409)
            require(here['bookmark'] == data.get('bookmark'), 'Active bookmark changed. 活动书签已切换。', 409)
            if pinned:
                require(here['node'] == data.get('node'), 'Bookmark start changed. 书签起点已变化。', 409)
            if creating:
                return here
            here = _apply(bench, tree, data, here)
        ref = target.get('hgRef')
        if (ref and ref['path'] == str(tree) and not here['new_branch']
                and ref['name'] == here[ref['kind']]):
            target['hg'] = {'path': str(tree), 'branch': here['branch'], 'bookmark': here['bookmark']}
        return here

    if creating:
        if path not in (root, main):
            hgshares._selectable(main, path, records)
        name = data['directory']
        base = checkout_guard.worktree_base(main, 'hg')
        require(name != main.name and all(checkout_guard.worktree_name(base, Path(p)) != name for p in records),
                'Share name in use. 工作树名称已占用。', 409)
        here = prepare(path)
        options = dict(vcs='hg', mode='branch', branch=branch, base=here['node'])
        folder = hgshares.bind(cwd, options, metadata=metadata, directory=name, prefer_name=True, **session_options)
    elif path == root:
        here = prepare(root)
        folder = session.create(cwd, interactive=True, web=True, metadata=metadata,
                                hg_branch=here['branch'], **session_options)
    else:
        folder = hgshares.bind(cwd, data, metadata=metadata, prepare=prepare, **session_options)
    conversation_branch.save_merge(folder, target)
    return folder
