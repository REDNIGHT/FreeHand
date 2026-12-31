"""Human-operated local Mercurial actions. Never accept a revset or pattern from the client."""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from freehand.vcs import HgError, hg
from freehand.workbench import inside, require


def current(root: Path) -> dict:
    template = ('{dict(branch,activebookmark,p1node,p1rev,p2rev,parent=join(p1 % "{branch}"),'
                'stamp=join(p1 % "{date|hgdate}"))|json}')
    w = json.loads(hg(root, 'log', '-r', 'wdir()', '-T', template))
    return {'branch': w['branch'], 'bookmark': w['activebookmark'], 'node': w['p1node'],
            'parent_branch': w['parent'],
            'committed': int(w['stamp'].split()[0]) if w['p1rev'] >= 0 and w['stamp'] else None,
            'rev': w['p1rev'], 'merging': w['p2rev'] != -1, 'new_branch': w['branch'] != w['parent']}


def files(root: Path) -> list[dict]:
    return [{'status': item[0], 'path': item[2:]} for item in hg(root, 'status', '-0').split('\0') if item]


def summary(root: Path) -> dict:
    info = {'repo': True, 'vcs': 'hg', 'root': str(root)}
    try:
        return {**info, **current(root)}
    except HgError as exc:
        return {**info, 'error': str(exc)}


def history(root: Path, *, checkout: bool = False) -> list[dict]:
    revisions = ['-r', 'reverse(ancestors(p1()))'] if checkout else []
    return json.loads(hg(root, 'log', *revisions, '-l', '30', '-Tjson'))


def status(root: Path) -> dict:
    return {'vcs': 'hg', 'root': str(root), **current(root), 'files': files(root),
            'history': history(root)}


def revision(root: Path, ref: str, *, candidate=None) -> tuple[str, str]:
    """Return the full changeset and, only for an explicitly selected bookmark, its name."""
    require(isinstance(ref, str) and ref and len(ref) <= 255, 'Choose a revision.')
    stale = 'Branch or bookmark changed. Refresh branches. 分支或书签已变化，请刷新分支。'
    if not candidate and ref == '.':
        node = current(root)['node']
        require(node != '0' * 40, 'Make a first commit before creating a Share.')
        return node, ''
    if not candidate and re.fullmatch(r'[a-fA-F0-9]{40}', ref):
        node = hg(root, 'log', '-r', f'id("{ref}")', '-T', '{node}')
        require(node and node != '0' * 40, 'Unknown changeset.')
        return node, ''
    for row in json.loads(hg(root, 'bookmarks', '-Tjson')):
        if ref == row['bookmark']:
            require(candidate != 'branch', stale, 409)
            return row['node'], ref
    require(candidate != 'bookmark', stale, 409)
    for row in json.loads(hg(root, 'branches', '-Tjson')):
        if ref == row['branch']:
            return row['node'], ''
    require(not candidate, stale, 409)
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


def switchable(root: Path) -> dict:
    here = current(root)
    require(not here['merging'] and not here['new_branch'],
            'Finish the merge or commit the pending branch first. 请先完成合并或提交待建分支。', 409)
    return here


def clean(root: Path) -> dict:
    here = switchable(root)
    require(not files(root),
            'Commit or move pending changes and untracked files first. 请先处理未提交改动及未跟踪文件。', 409)
    return here


def update(root: Path, node: str, *, timeout: int = 30, switching: bool = False) -> str:
    # Only explicit switches may keep local edits, and only if Hg would not need to merge them.
    flags = ['--config', 'commands.update.check=noconflict', 'update'] if switching else ['update', '--check']
    return hg(root, '--config', 'merge.checkignored=abort', '--config', 'merge.checkunknown=abort',
              *flags, '--rev', node, timeout=timeout)


def unresolved(root: Path) -> list[str]:
    return [s[2:] for s in hg(root, 'resolve', '-l').splitlines() if s.startswith('U ')]


def integrate(root: Path, node: str, base: str, *, target: dict | None = None) -> dict:
    ancestor = hg(root, 'log', '-r', f'ancestor(id("{node}"),id("{base}"))', '-T', '{node}')
    if ancestor == node:
        return {'result': 'integrated'}
    require(ancestor and ancestor != '0' * 40, 'The revisions have no common ancestor.', 409)
    # Updating across named branches would switch away from the selected destination.
    if ancestor == base and (not target or hg(root, 'log', '-r', node, '-T', '{branch}') == target['branch']):
        update(root, node)
        if target and target['bookmark']:
            # An explicit update deactivates the bookmark. Advance it without --force.
            hg(root, 'bookmark', '--', target['bookmark'])
        return {'result': 'fast-forward'}
    hg(root, '--config', 'merge.checkignored=abort', '--config', 'merge.checkunknown=abort',
       'merge', '--rev', node, '--tool', 'internal:merge', allowed=(0, 1))
    conflicts = unresolved(root)
    result = 'pending' if ancestor == base else 'diverged'
    return {'result': 'conflict' if conflicts else result, 'unresolved': conflicts}


def merge_ref(root: Path, data: dict) -> dict:
    kind = data.get('kind')
    require(kind in ('bookmark', 'branch'), 'Choose a bookmark or named branch.')
    here = clean(root)
    require(data.get('base') == here['node'] and data.get('branch') == here['branch']
            and data.get('bookmark') == here['bookmark'],
            'Merge destination changed. Refresh first. 合并目标已变更，请刷新。', 409)
    refs = json.loads(hg(root, 'bookmarks' if kind == 'bookmark' else 'branches', '-Tjson'))
    source = next((r for r in refs if r[kind] == data.get('name') and r['node'] == data.get('node')), None)
    require(source, 'Merge source changed. Refresh first. 合并来源已变更，请刷新。', 409)
    return integrate(root, source['node'], here['node'], target=here)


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
        switchable(root)
        node, bookmark = revision(root, data.get('branch'), candidate=data.get('candidate'))
        out = update(root, bookmark or node, switching=True)
    else:
        return manage(root, data)
    return {'output': out[-4000:]}


def refs(root: Path, *args: str, fields: str) -> list[dict]:
    template = '{dict(' + fields + ',node,rev,active,date)|json}\n'
    return [json.loads(line) for line in hg(root, *args, '-T', template).splitlines()]


def branch_view(root: Path, *, fields: str = 'branch,closed,current', include_branches: bool = True) -> dict:
    # Named branches are shared, unlike active bookmarks and working parents.
    with ThreadPoolExecutor(max_workers=3) as pool:
        here = pool.submit(current, root)
        if include_branches:
            branches = pool.submit(refs, root, 'branches', '--closed', fields=fields)
        bookmarks = pool.submit(refs, root, 'bookmarks', fields='bookmark,branch')
        result = {'bookmarks': bookmarks.result()}
        if include_branches:
            result['branches'] = branches.result()
        return {**here.result(), 'refs': result}


def cleanup_context(c, cwd: Path, root: Path) -> dict:
    from freehand import conversation_branch, hg_merge_target, hgshares

    state = hg_merge_target.choices(c, cwd, root, menu=False)
    require(state.get('targetId'), 'Set a local mainline first. 请先设置本地主线。', 409)
    main, destination = Path(state['mainRoot']), state['destination']
    page = branch_view(root)
    return {'root': str(root), 'mainRoot': str(main), 'mainline': destination, 'mainlineNode': state['targetId'],
            'branch': page['branch'], 'bookmark': page['bookmark'], 'refs': page['refs'],
            'settings': str(c.dir / conversation_branch.FILE), 'shares': str(hgshares.registry(main))}


def details(root: Path, data: dict) -> dict:
    tab = data.get('tab')
    if tab == 'refs':
        return {'branches': refs(root, 'branches', '--closed', fields='branch,closed,current'),
                'bookmarks': refs(root, 'bookmarks', fields='bookmark')}
    require(tab == 'remotes', 'Choose a Mercurial tab.')
    from freehand import hgremote
    return {'paths': hgremote.paths(root)}


def check_name(root: Path, name: str) -> None:
    require(isinstance(name, str) and re.fullmatch(r'[\w][\w ./-]{0,79}', name) and name == name.strip()
            and not name.isdecimal() and name not in ('tip', 'null', 'wdir'),
            'Choose a non-reserved name of up to 80 characters. 请使用不超过 80 个字符的非保留名称。')
    branches = json.loads(hg(root, 'branches', '--closed', '-Tjson'))
    require(not any(b['branch'] == name for b in branches),
            'Branch already exists. Choose another name. 分支已存在，请更换名称。', 409)


def close_branch(root: Path, data: dict) -> dict:
    name, node = data.get('name'), data.get('node')
    here = current(root)
    require(not here['merging'], 'Finish the merge first. 请先完成当前合并。', 409)
    require(data.get('branch', name) == here['branch'] and data.get('base', here['node']) == here['node'],
            'Working parent changed. Refresh first. 当前分支或修订已变化，请刷新。', 409)
    branches = json.loads(hg(root, 'branches', '-Tjson'))
    require(any(b['branch'] == name and b['node'] == node for b in branches),
            'Branch changed or closed. Refresh first. 分支已变化或关闭，请刷新。', 409)
    heads = hg(root, 'log', '-r', f'heads(branch(id("{node}"))) and not closed()', '-T', '{node}')
    require(heads == node, 'Multiple open heads. 分支有多个未关闭的头，无法直接关闭。', 409)
    message = 'Close branch ' + name
    if name == here['branch']:
        require(clean(root)['node'] == node, 'Switch to the branch head first. 请先切换到分支头。', 409)
        return {'output': hg(root, 'commit', '--close-branch', '-m', message)[-4000:]}
    # close-head commits against the selected head without updating files or advancing the working parent.
    out = hg(root, '--config', 'extensions.closehead=', 'close-head', '--rev', node, '-m', message)
    closed = hg(root, 'log', '-r', f'children(id("{node}")) and closed() and branch(id("{node}"))', '-T', '{node}')
    require(re.fullmatch('[0-9a-f]{40}', closed), 'Cannot verify closure. 请刷新并核对关闭提交。', 409)
    return {'output': out[-4000:], 'commit': closed}


def manage(root: Path, data: dict) -> dict:
    action = data.get('action')
    if action in ('pull', 'push', 'incoming', 'outgoing', 'remote-add', 'remote-remove'):
        from freehand import hgremote
        return hgremote.operate(root, data)
    require(data.get('confirm') is True, 'Confirm the Mercurial operation.')
    if action == 'merge-ref':
        return merge_ref(root, data)
    name = data.get('name', '')
    if action in ('bookmark-create', 'bookmark-rename', 'branch-create'):
        check_name(root, name)
    if action in ('branch-create', 'bookmark-create'):
        here = current(root)
        require(not here['merging'], 'Finish the merge first. 请先完成当前合并。', 409)
        expected_node = data.get('node') if action == 'branch-create' else data.get('node', here['node'])
        require(expected_node == here['node'],
                'Revision changed. Refresh first. 当前修订已变更，请刷新。', 409)
        require(not any(b['bookmark'] == name for b in json.loads(hg(root, 'bookmarks', '-Tjson'))),
                'A bookmark already uses this name. 已有同名书签。', 409)
        if here['new_branch']:
            require(name != here['branch'], 'This branch name is already in use. 当前已使用该分支名。', 409)
    if action == 'branch-create':
        pending = here['branch'] if here['new_branch'] else None
        require(data.get('replace') == pending,
                'Confirm replacing the pending branch name. 请确认更换尚未提交的分支名称。', 409)
        hg(root, 'branch', '--', name)
        try:
            # The first commit records the branch name without taking any of the user's file changes.
            out = hg(root, 'commit', '--message', f'Create branch {name}', '--exclude', 'glob:**')
        except HgError as exc:
            try:
                now = current(root)
                if now['node'] == here['node'] and now['branch'] == name:
                    restore = ('--', pending) if pending else ('--clean',)
                    hg(root, 'branch', *restore)
            except HgError as rollback:
                raise HgError(f'{exc}\nCould not restore the previous branch name: {rollback}') from None
            raise
    elif action == 'branch-close':
        return close_branch(root, data)
    elif action == 'bookmark-create':
        out = hg(root, 'bookmark', '--inactive', '--', name)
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
            switchable(root)
            out = update(root, old, switching=True)
    else:
        require(False, 'Unknown Mercurial operation.')
    return {'output': out[-4000:]}
