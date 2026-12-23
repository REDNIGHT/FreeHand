"""Execute only the Mercurial choices confirmed on the new-conversation page."""
from __future__ import annotations

from pathlib import Path

from freehand import hgflow, hgshares, merge_target, session, workbench
from freehand.checkout_draft import STALE, _identity
from freehand.vcs import hg, hg_root
from freehand.workbench import require


def _ref(tree: Path, ref: dict, *, follow: bool = False) -> dict:
    # A branch and a private bookmark may have the same name. Never pass a name as a revset.
    kind = ref.get('kind')
    require(kind in ('branch', 'bookmark'), STALE, 409)
    if kind == 'bookmark':
        rows = hgflow.refs(tree, 'bookmarks', fields='bookmark,branch')
    else:
        rows = hgflow.refs(tree, 'branches', fields='branch')
    row = next((r for r in rows if r[kind] == ref.get('name')), None)
    require(row and (follow or row['node'] == ref.get('node')), STALE, 409)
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
    if dest != source and (dest == main or str(dest) in records):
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
    if action in ('branch', 'bookmark'):
        name = data.get('branch' if action == 'branch' else 'newBookmark')
        hgflow.check_name(tree, name)
        marks = hgflow.refs(tree, 'bookmarks', fields='bookmark')
        require(not any(r['bookmark'] == name for r in marks), 'Name already in use. 名称已被使用。', 409)
    if action == 'branch':
        require(hgflow.clean(tree)['node'] == here['node'], STALE, 409)
        if here['bookmark']:
            hg(tree, 'bookmark', '--inactive')
        hg(tree, 'branch', '--', name)
        return hgflow.current(tree)
    if action == 'update':
        start = {'kind': 'bookmark' if data.get('isBookmark') else 'branch',
                 'name': data.get('branch'), 'node': data.get('head')}
        bookmark = start['name'] if data.get('isBookmark') else ''
    else:
        start = data.get('start')
        require(start is None or isinstance(start, dict), STALE, 409)
        bookmark = data['newBookmark']
    base = _ref(tree, start) if start is not None else here
    require(hgflow.clean(tree)['node'] == here['node'], STALE, 409)
    if action == 'update':
        hgflow.update(tree, bookmark or base['node'])
    else:
        if base['node'] != here['node']:
            hgflow.update(tree, base['node'])
        hg(tree, 'bookmark', '--', bookmark)
    final = hgflow.current(tree)
    require((final['node'], final['branch'], final['bookmark']) ==
            (base['node'], base['branch'], bookmark), STALE, 409)
    return final


def bind(bench, cwd: Path, data: dict, metadata: dict) -> Path:
    root = hg_root(cwd)
    action = data['action']
    require(root and action in ('use', 'update', 'deactivate', 'bookmark', 'branch', 'worktree'), STALE, 409)
    path = Path(str(data.get('path')))
    require(path.is_absolute() and path.resolve() == path and data['identity'] == _identity(path, 'hg'), STALE, 409)
    creating = action == 'worktree'
    target = _target(root, None if creating else path, data.get('target', ''), follow=action == 'use')

    def prepare(tree):
        here = hgflow.current(tree)
        if action != 'use':
            require((here['node'], here['branch'], here['bookmark']) ==
                    (data.get('node'), data.get('expected'), data.get('bookmark')), STALE, 409)
            if creating:
                return here
            here = _apply(bench, tree, data, here)
        ref = target.get('hgRef')
        if (ref and ref['path'] == str(tree) and not here['new_branch']
                and ref['name'] == here[ref['kind']]):
            target['hg'] = {'path': str(tree), 'branch': here['branch'], 'bookmark': here['bookmark']}
        return here

    if creating:
        main = hgshares.main_root(root)
        records = workbench.read_json(hgshares.registry(main))
        if path not in (root, main):
            hgshares._selectable(main, path, records)
        name = data['directory']
        require(name != main.name and all(Path(p).name != name for p in records),
                'Share name in use. 工作树名称已占用。', 409)
        here = prepare(path)
        branch = data.get('branch')
        require(isinstance(branch, str) and branch, 'Name the branch. 请填写分支名。')
        base = here['node']
        mode = 'branch'
        if data.get('head'):
            base = _ref(path, {'kind': 'branch', 'name': branch, 'node': data['head']})['node']
            mode = 'folder'
        elif branch == here['parent_branch']:
            mode = 'folder'
        options = dict(vcs='hg', mode=mode, branch=branch, base=base)
        folder = hgshares.bind(cwd, options, metadata=metadata, directory=name)
    elif path == root:
        here = prepare(root)
        folder = session.create(cwd, interactive=True, web=True, metadata=metadata, hg_branch=here['branch'])
    else:
        folder = hgshares.bind(cwd, data, metadata=metadata, prepare=prepare)
    session._atomic_write_json(folder / merge_target.FILE, target)
    return folder
