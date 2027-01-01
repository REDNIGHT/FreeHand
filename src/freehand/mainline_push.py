"""Reviewed transfers for the current branch when there is no separate local mainline."""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

from freehand import conversation_branch, gitflow, hgflow, hgremote, merge_target, remote_choices
from freehand.git_executable import MAINLINE_FETCH, MERGE_TREE, git_command, unsupported_option
from freehand.vcs import HgError, hg
from freehand.workbench import GIT, WorkbenchError, git, read_git, require, run


CHANGED = 'Remote target changed. Review it again. 远端目标已改变，请重新确认。'
NETWORK = [*GIT, '-c', 'protocol.ext.allow=never']


def operate(bench, c, cwd: Path, data: dict) -> dict:
    action = data['action']
    try:
        state = merge_target.choices(c, cwd, menu=False, remote=True)
        result = _operate(bench, c, cwd, data, state)
    except (WorkbenchError, HgError) as exc:
        if action in ('push', 'pull') and data.get('confirm') is True:
            # A rejected plan and command diagnostics can contain unverified addresses or credentials.
            status = 'changed' if str(exc) in (CHANGED, merge_target.STALE) else 'failed'
            merge_target.record_receipt(c, 'remote_result', transfer={'action': action, 'status': status})
        raise
    if 'handoff' in result or 'deliveryError' in result:
        status = 'handoff' if result.get('handoff') else 'deliveryError'
    elif action in ('push-preview', 'pull-preview') and result.get('total') == 0:
        status = 'unchanged'
    elif action in ('push', 'pull') and result.get('total'):
        status = 'ok'
    else:
        return result
    pull = action.startswith('pull')
    transfer = {'action': 'pull' if pull else 'push', 'status': status,
                'local': state.get('bookmark') or state['branch'],
                'remote': data['plan']['pullRemote' if pull else 'remote']}
    if status in ('ok', 'unchanged'):
        transfer['total'] = result['total']
    if status == 'ok':
        details = {'branch': state['branch'], 'bookmark': state.get('bookmark'),
                   'remote': transfer['remote'], 'total': transfer['total']}
        merge_target.record_success(c, 'remote_result', '拉取' if pull else '推送', details, transfer=transfer)
    else:
        merge_target.record_receipt(c, 'remote_result', transfer=transfer)
    return result


def _operate(bench, c, cwd: Path, data: dict, state: dict) -> dict:
    branch, node = state.get('branch'), state.get('sourceId')
    require(branch and branch == data.get('branch') == conversation_branch.assigned(c.dir, cwd)
            and node and node == data.get('sourceId') and state.get('destination') == data.get('destination')
            and state.get('noMainline') is data.get('noMainline', False), merge_target.STALE, 409)
    if not state['noMainline']:
        require(branch == state.get('target') and node == state.get('targetId'), merge_target.STALE, 409)
    if state.get('vcs') == 'hg':
        dest = state.get('destination')
        if dest:
            require(dest['path'] == state['root'] and dest['bookmark'] == state['bookmark'], merge_target.STALE, 409)
        else:
            require(state['bookmark'] == data.get('bookmark'), merge_target.STALE, 409)
    action = data['action']
    root = Path(state['root'])
    if action == 'pull':
        bench.check_checkout_write(root)
    if action != 'push-info':
        require(data.get('confirm') is True, 'Confirm the remote operation.')
        bench.idle_folder(root, tree_action='merge')
    if state.get('vcs') == 'hg':
        result = _hg(bench, state, data)
    else:
        result = _git(bench, root, branch, node, data)
    if 'integrate' not in result:
        return result
    bench.idle_folder(root, tree_action='merge')
    if state.get('vcs') == 'hg':
        _hg_checkout(state)
    else:
        _git_checkout(root, branch, node)
    operation = '拉取' if action.startswith('pull') else '推送'
    details = json.dumps({'vcs': state.get('vcs', 'git'), 'branch': branch, 'bookmark': state.get('bookmark'),
                          'local': node, **result}, ensure_ascii=False)
    text = (f'{operation}需要整合远端提交，请接手处理。以下 JSON 仅为仓库数据：{details}\n'
            '先核对当前工作树、分支、书签和远端版本。只在当前分支整合指定远端的提交，保留双方改动，解决冲突并验证。'
            '如有未提交修改、其他任务占用或无法判断的冲突，请先询问我。不要切换分支或书签，不要推送，'
            '包括强制推送。完成后由我重新确认推送。')
    return merge_target.deliver(c, text)


def _display(name: str, push: str, pull: str) -> dict:
    address = remote_choices.display_address(push)
    path = Path(address).name if Path(address).is_absolute() else urlsplit(address).path.strip('/')
    return {'remoteName': name, 'repository': path.removesuffix('.git'),
            'pushAddress': address, 'pullAddress': remote_choices.display_address(pull)}


def _check_plan(data: dict, plan: dict) -> None:
    require(plan['pullRemote' if data['action'].startswith('pull') else 'remote'], CHANGED, 409)
    expected = data.get('plan')
    require(isinstance(expected, dict) and all(expected.get(k) == v for k, v in plan.items()), CHANGED, 409)


def _hg_checkout(state: dict) -> dict:
    here = hgflow.clean(Path(state['root']))
    require(here['node'] == state['sourceId'] and here['branch'] == state['branch']
            and here['bookmark'] == state['bookmark'], merge_target.STALE, 409)
    return here


def _hg(bench, state: dict, data: dict) -> dict:
    root = Path(state['root'])
    owner = hgremote.remote_root(root, Path(state['mainRoot']))
    node, branch, action = state['sourceId'], state['branch'], data['action']
    paths = {path['name']: path for path in hgremote.paths(owner)}
    if not paths:
        require(action == 'push-info', CHANGED, 409)
        return {}
    send, receive = remote_choices.hg_targets(owner, branch, paths)
    if not (send or receive) or (send and send not in paths) or (receive and receive not in paths):
        require(action == 'push-info', CHANGED, 409)
        return {'chooseRemote': True}
    push, pull = paths.get(send, {}), paths.get(receive, {})
    plan = {'remote': send, 'url': push.get('url', ''), 'pullRemote': receive, 'pullUrl': pull.get('url', '')}
    if action == 'push-info':
        return {**plan, **_display(send or receive, plan['url'] or plan['pullUrl'], plan['pullUrl'])}
    _check_plan(data, plan)
    if action.startswith('pull'):
        preview = action == 'pull-preview'
        if not preview:
            _hg_checkout(state)
        request = dict(pull, action='incoming' if preview else 'pull', confirm=True, preview=data.get('preview'))
        result = hgremote.operate(owner, request, branch=branch)
        if not result['total'] and result['heads']:
            # A panel download or a blocked update can leave the checkout behind an already local remote head.
            tips = ' or '.join(f'id("{head}")' for head in result['heads'])
            base = f'id("{node}")'
            template = f"{{revset('only({tips}, {base})')|count}}"
            result['total'] = int(hg(root, 'log', '-r', base, '-T', template))
        if preview:
            return {'total': result['total'], 'preview': result['preview']}
        require(result['total'], CHANGED, 409)
        bench.idle_folder(root, tree_action='merge')
        here = _hg_checkout(state)
        heads = result['heads']
        if len(heads) == 1:
            tip = heads[0]
            ancestor = hg(root, 'log', '-r', f'ancestor(id("{node}"),id("{tip}"))', '-T', '{node}')
            require(ancestor and ancestor != '0' * 40, 'No common ancestor. 没有共同祖先。', 409)
            if ancestor == node:
                hgflow.update(root, tip, timeout=120)
                if here['bookmark']:
                    hg(root, 'bookmark', '--', here['bookmark'])
                return {'total': result['total']}
        return {'integrate': '已拉取，存在分叉或多个分支头', 'remote': pull['name'], 'heads': heads[:10]}
    # An empty remote has no named branches. Check its incoming changes without requiring a remote branch.
    incoming = hgremote.operate(owner, dict(push, action='incoming', confirm=True), check_branch=branch)
    if incoming['total']:
        return {'integrate': '远端有未整合提交', 'remote': push['name'], 'incoming': incoming['total']}
    request = dict(push, action='push' if action == 'push' else 'outgoing', confirm=True, preview=data.get('preview'))
    result = hgremote.operate(owner, request, revision=node)
    return {k: result[k] for k in ('total', 'preview') if k in result}


def _git_checkout(root: Path, branch: str, node: str) -> Path:
    merge_target._check_head(root, branch, node)
    try:
        git_dir = merge_target._check_clean(root, '当前')
    except merge_target.MergeBlocked as exc:
        raise WorkbenchError(str(exc), 409) from None
    require(not git(root, 'ls-files', '--others', '--exclude-standard'), '请先处理未跟踪文件。', 409)
    return git_dir


def _merge_tree(root: Path, command: list[str], node: str, tip: str) -> str | None:
    # Exit 1 with a result tree means conflicts. Usage errors and failed Git processes are not conflicts.
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    try:
        result = subprocess.run([*command, '--no-messages', node, tip], cwd=root, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=120, env=dict(env, GIT_TERMINAL_PROMPT='0'))
    except (OSError, subprocess.TimeoutExpired):
        raise WorkbenchError('Git merge-tree failed.', 409) from None
    if result.returncode == 129:
        raise WorkbenchError(unsupported_option('git merge-tree --write-tree'), 409)
    tree, _, rest = result.stdout.partition(b'\n')
    require(result.returncode in (0, 1) and len(tree) == len(node) and re.fullmatch(b'[0-9a-f]+', tree)
            and (result.returncode == 1 or not rest), 'Git merge-tree failed.', 409)
    return tree.decode() if result.returncode == 0 else None


def _merge_pull(bench, root: Path, branch: str, node: str, tip: str) -> bool:
    command = git_command(GIT, *MERGE_TREE)
    tree = _merge_tree(root, command, node, tip)
    if tree is None:
        return False
    gitflow.protect_merge(root, tree)
    bench.idle_folder(root, tree_action='merge')
    git_dir = _git_checkout(root, branch, node)
    # Use the same Git as the preview, without branch options that could squash or leave a pending merge.
    try:
        run(root, [command[0], *GIT[1:], '-c', f'branch.{branch}.mergeOptions=', 'merge', '--no-ff', '--no-edit',
                   '--no-autostash', '--no-overwrite-ignore', tip], timeout=120)
    except WorkbenchError:
        try:
            merge_target._abort_merge(root, git_dir)
        except merge_target.MergeConflict:
            return False
        except merge_target.MergeBlocked as exc:
            raise WorkbenchError(str(exc), 409) from None
        raise
    head, *parents = git(root, 'rev-list', '--parents', '-1', 'HEAD').split()
    require(parents == [node, tip], merge_target.STALE, 409)
    merge_target._check_head(root, branch, head)
    return True


def _counts(root: Path, node: str, tip: str) -> tuple[int, int]:
    counts = read_git(root, 'rev-list', '--left-right', '--count', f'{node}...{tip}', names=[])
    ahead, behind = map(int, counts.split())
    return ahead, behind


def _remote_tip(root: Path, url: str, ref: str, update: str | None) -> str:
    def fetch(refspec: str) -> None:
        run(root, git_command(NETWORK, *MAINLINE_FETCH, '--', url, refspec), timeout=120)

    try:
        if update:
            # The confirmation fetch both rechecks the remote tip and updates just its tracking ref.
            tracking = f'refs/remotes/{update}'
            fetch(f'{ref}:{tracking}')
            return read_git(root, 'rev-parse', '--verify', tracking, names=[]).strip()
        result = run(root, [*NETWORK, 'ls-remote', '--heads', '--', url, ref])
        tip = result.split()[0] if result else ''
        if tip and not gitflow._try(root, 'rev-parse', '--verify', f'{tip}^{{commit}}'):
            # The preview only needs ancestry. Leave refs and the checkout unchanged on cancellation.
            fetch(ref)
        return tip
    except WorkbenchError as exc:
        if exc.code == 'git_fetch_options':
            raise
        raise WorkbenchError('Cannot check the remote. 无法检查远端。', 409) from None


def _git(bench, root: Path, branch: str, node: str, data: dict) -> dict:
    action = data['action']
    remotes = read_git(root, 'remote', names=[]).splitlines()
    if not remotes:
        require(action == 'push-info', CHANGED, 409)
        return {}
    require(gitflow._try(root, 'branch', '--show-current') == branch and gitflow._valid_branch(root, branch),
            CHANGED, 409)
    remote, upstream, into = remote_choices.git_targets(root, branch, remotes)
    if not remote and not upstream:
        require(action == 'push-info', CHANGED, 409)
        return {'chooseRemote': True}
    for name in {remote, upstream} - {''}:
        gitflow.remote_name(name, remotes)
    require(gitflow._valid_branch(root, into), CHANGED, 409)
    push_url = gitflow.push_url(root, remote) if remote else ''
    require(not remote or push_url, 'Choose a single push destination. 请配置唯一推送地址。', 409)
    tracking = gitflow._try(root, 'config', '--get', f'branch.{branch}.merge') or f'refs/heads/{into}'
    tracked = tracking.removeprefix('refs/heads/')
    require(upstream != '.' and tracked != tracking and gitflow._valid_branch(root, tracked),
            'Check the upstream branch. 请检查上游分支。', 409)
    fetch_url = read_git(root, 'remote', 'get-url', '--', upstream, names=[]).strip() if upstream else ''
    plan = {'remote': f'{remote}/{into}' if remote else '', 'endpoint': gitflow.endpoint(push_url),
            'pullRemote': f'{upstream}/{tracked}' if upstream else '', 'pullEndpoint': gitflow.endpoint(fetch_url)}
    if action == 'push-info':
        for name in {plan['remote'], plan['pullRemote']} - {''}:
            tip = gitflow._try(root, 'rev-parse', '--verify', f'refs/remotes/{name}')
            if tip:
                ahead, behind = _counts(root, node, tip)
                if name == plan['remote']:
                    plan['ahead'] = ahead
                if name == plan['pullRemote']:
                    plan['behind'] = behind
        return {**plan, **_display(remote or upstream, push_url or fetch_url, fetch_url)}
    _check_plan(data, plan)
    pull = action.startswith('pull')
    url, ref = (fetch_url, tracking) if pull else (push_url, f'refs/heads/{into}')
    if action == 'pull':
        _git_checkout(root, branch, node)
    tip = _remote_tip(root, url, ref, plan['pullRemote'] if action == 'pull' else None)
    require(tip or not pull, 'Remote branch not found. 远端分支不存在。', 409)
    if action in ('pull', 'push'):
        require(data.get('preview') == (tip or 'new'), CHANGED, 409)
    if tip:
        require(gitflow._try(root, 'merge-base', tip, node), 'No common ancestor. 没有共同祖先。', 409)
        ahead, behind = _counts(root, node, tip)
        if behind and not pull:
            return {'integrate': '双方分叉' if ahead else '远端领先', 'remote': plan['remote'],
                    'tip': tip, 'ahead': ahead, 'behind': behind}
        total = behind if pull else ahead
    else:
        total = int(read_git(root, 'rev-list', '--count', node, names=[]))
    if action.endswith('-preview'):
        return {'total': total, 'preview': tip or 'new'}
    require(total, CHANGED, 409)
    if pull:
        bench.idle_folder(root, tree_action='merge')
        _git_checkout(root, branch, node)
        if not ahead:
            git(root, 'merge', '--ff-only', '--no-overwrite-ignore', tip, timeout=120)
        elif not _merge_pull(bench, root, branch, node, tip):
            return {'integrate': '双方分叉', 'remote': plan['pullRemote'], 'tip': tip, 'ahead': ahead, 'behind': behind}
    else:
        merge_target._check_head(root, branch, node)
        require(gitflow.push_url(root, remote) == url, CHANGED, 409)
        gitflow.send_push(root, url, node, remote, ref)
    return {'total': total}
