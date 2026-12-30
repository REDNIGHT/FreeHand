"""Explicit, reviewed pushes from a checkout that is itself the selected mainline."""
from __future__ import annotations

import hashlib
from pathlib import Path

from freehand import conversation_branch, gitflow, hgremote, merge_target
from freehand.workbench import GIT, WorkbenchError, read_git, require, run


CHANGED = 'Push target changed. Review it again. 推送目标已改变，请重新确认。'


def operate(bench, c, cwd: Path, data: dict) -> dict:
    state = merge_target.choices(c, cwd, menu=False)
    branch, node = state.get('branch'), state.get('sourceId')
    require(branch and branch == state.get('target') == data.get('branch') == conversation_branch.assigned(c.dir, cwd)
            and node and node == state.get('targetId') == data.get('sourceId')
            and state.get('destination') == data.get('destination'), merge_target.STALE, 409)
    if data['action'] != 'push-info':
        require(data.get('confirm') is True, 'Confirm the remote operation.')
        bench.idle_folder(cwd)
    if state.get('vcs') == 'hg':
        dest = state['destination']
        require(dest['path'] == state['root'] and dest['bookmark'] == state['bookmark'], merge_target.STALE, 409)
        return _hg(Path(state['mainRoot']), node, data)
    return _git(Path(state['root']), branch, node, data)


def _hg(root: Path, node: str, data: dict) -> dict:
    paths = {path['name']: path for path in hgremote.paths(root)}
    if not paths:
        require(data['action'] == 'push-info', CHANGED, 409)
        return {}
    name = next((key for key in ('default-push', 'default') if key in paths), None)
    require(name or len(paths) == 1, 'Choose a path in the Mercurial panel. 请先选择推送目标。')
    path = paths[name or next(iter(paths))]
    plan = {'remote': path['name'], 'url': path['url']}
    if data['action'] == 'push-info':
        return plan
    require(data.get('plan') == plan, CHANGED, 409)
    action = 'push' if data['action'] == 'push' else 'outgoing'
    result = hgremote.operate(root, dict(path, action=action, confirm=True, preview=data.get('preview')), revision=node)
    return {k: result[k] for k in ('total', 'preview') if k in result}


def _git(root: Path, branch: str, node: str, data: dict) -> dict:
    if not read_git(root, 'remote', names=[]).strip():
        require(data['action'] == 'push-info', CHANGED, 409)
        return {}
    source, remote, into, _ = gitflow.push_plan(root)
    require(source == branch and gitflow._valid_branch(root, into), CHANGED, 409)
    urls = read_git(root, 'remote', 'get-url', '--push', '--all', remote, names=[]).splitlines()
    require(len(urls) == 1, 'Choose a single push destination. 请配置唯一推送地址。')
    # Never return a Git URL containing credentials or include it in diagnostics.
    plan = {'remote': f'{remote}/{into}', 'endpoint': hashlib.sha256(urls[0].encode()).hexdigest()}
    if data['action'] == 'push-info':
        ref = gitflow._try(root, 'rev-parse', '--verify', f'refs/remotes/{remote}/{into}')
        if ref:
            plan['ahead'] = int(read_git(root, 'rev-list', '--count', f'{ref}..{node}', names=[]))
        return plan
    expected = data.get('plan')
    require(isinstance(expected, dict) and all(expected.get(k) == v for k, v in plan.items()), CHANGED, 409)
    ref = f'refs/heads/{into}'
    try:
        result = run(root, [*GIT, '-c', 'protocol.ext.allow=never', 'ls-remote', '--heads', '--', urls[0], ref])
    except WorkbenchError:
        raise WorkbenchError('Cannot check the push destination. 无法检查推送目标。', 409) from None
    tip = result.split()[0] if result else ''
    if tip:
        require(gitflow._try(root, 'merge-base', tip, node) == tip,
                'Fetch and integrate remote changes first. 远端有新提交，请先同步。', 409)
    total = int(read_git(root, 'rev-list', '--count', f'{tip}..{node}' if tip else node, names=[]))
    if data['action'] == 'push-preview':
        return {'total': total, 'preview': tip or 'new'}
    require(total and data.get('preview') == (tip or 'new'), CHANGED, 409)
    try:
        # Push the reviewed commit, not whatever HEAD points at after a concurrent commit.
        run(root, [*GIT, '-c', 'protocol.ext.allow=never', 'push', '--no-follow-tags', '--recurse-submodules=no',
                   '--receive-pack=git-receive-pack', '--', remote, f'{node}:{ref}'], timeout=120)
    except WorkbenchError:
        raise WorkbenchError('Push failed. Check remote access. 推送失败，请检查远端权限。', 409) from None
    return {'total': total}
