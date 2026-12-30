"""Reviewed transfers for the current branch when there is no separate local mainline."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from freehand import conversation_branch, gitflow, hgflow, hgremote, merge_target
from freehand.vcs import hg
from freehand.workbench import GIT, WorkbenchError, git, push_target, read_git, require, run


CHANGED = 'Remote target changed. Review it again. 远端目标已改变，请重新确认。'
NETWORK = [*GIT, '-c', 'protocol.ext.allow=never']


def operate(bench, c, cwd: Path, data: dict) -> dict:
    state = merge_target.choices(c, cwd, menu=False, remote=True)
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


def _display_address(url: str) -> str:
    # Git URLs may contain credentials. Never send userinfo, query strings or fragments to the browser.
    if Path(url).is_absolute():
        return url
    scp = re.fullmatch(r'(?:[\w.-]+@)?([\w.-]+):(?!//)([\w./-]+)', url)
    if scp:
        return f'ssh://{scp[1]}/{scp[2]}'
    try:
        parts = urlsplit(url)
        if parts.scheme in ('https', 'http', 'ssh', 'git') and parts.hostname:
            return parts._replace(netloc=parts.netloc.rsplit('@', 1)[-1], query='', fragment='').geturl()
    except ValueError:
        return ''
    return ''


def _display(name: str, push: str, pull: str) -> dict:
    address = _display_address(push)
    path = Path(address).name if Path(address).is_absolute() else urlsplit(address).path.strip('/')
    return {'remoteName': name, 'repository': path.removesuffix('.git'),
            'pushAddress': address, 'pullAddress': _display_address(pull)}


def _check_plan(data: dict, plan: dict) -> None:
    expected = data.get('plan')
    require(isinstance(expected, dict) and all(expected.get(k) == v for k, v in plan.items()), CHANGED, 409)


def _hg_checkout(state: dict) -> dict:
    here = hgflow.clean(Path(state['root']))
    require(here['node'] == state['sourceId'] and here['branch'] == state['branch']
            and here['bookmark'] == state['bookmark'], merge_target.STALE, 409)
    return here


def _hg(bench, state: dict, data: dict) -> dict:
    main, root = Path(state['mainRoot']), Path(state['root'])
    node, branch, action = state['sourceId'], state['branch'], data['action']
    paths = {path['name']: path for path in hgremote.paths(main)}
    if not paths:
        require(action == 'push-info', CHANGED, 409)
        return {}
    if len(paths) > 1 and not {'default', 'default-push'}.intersection(paths):
        require(action == 'push-info', CHANGED, 409)
        return {'chooseRemote': True}
    push = paths.get('default-push') or paths.get('default') or next(iter(paths.values()))
    pull = paths.get('default') or push
    plan = {'remote': push['name'], 'url': push['url'], 'pullRemote': pull['name'], 'pullUrl': pull['url']}
    if action == 'push-info':
        return {**plan, **_display(push['name'], push['url'], pull['url'])}
    _check_plan(data, plan)
    if action.startswith('pull'):
        preview = action == 'pull-preview'
        if not preview:
            _hg_checkout(state)
        request = dict(pull, action='incoming' if preview else 'pull', confirm=True, preview=data.get('preview'))
        result = hgremote.operate(main, request, branch=branch)
        if preview:
            return {'total': result['total'], 'preview': result['preview']}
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
    incoming = hgremote.operate(main, dict(push, action='incoming', confirm=True), check_branch=branch)
    if incoming['total']:
        return {'integrate': '远端有未整合提交', 'remote': push['name'], 'incoming': incoming['total']}
    request = dict(push, action='push' if action == 'push' else 'outgoing', confirm=True, preview=data.get('preview'))
    result = hgremote.operate(main, request, revision=node)
    return {k: result[k] for k in ('total', 'preview') if k in result}


def _git_checkout(root: Path, branch: str, node: str) -> None:
    merge_target._check_head(root, branch, node)
    try:
        merge_target._check_clean(root, '当前')
    except merge_target.MergeBlocked as exc:
        raise WorkbenchError(str(exc), 409) from None
    require(not git(root, 'ls-files', '--others', '--exclude-standard'), '请先处理未跟踪文件。', 409)


def _endpoint(url: str) -> str:
    # Never return a Git URL containing credentials or include it in diagnostics.
    return hashlib.sha256(url.encode()).hexdigest()


def _counts(root: Path, node: str, tip: str) -> tuple[int, int]:
    counts = read_git(root, 'rev-list', '--left-right', '--count', f'{node}...{tip}', names=[])
    ahead, behind = map(int, counts.split())
    return ahead, behind


def _remote_tip(root: Path, url: str, ref: str, update: str | None) -> str:
    fetch = [*NETWORK, 'fetch', '--no-tags', '--no-recurse-submodules', '--no-write-fetch-head', '--refmap=', '--']
    try:
        if update:
            # The confirmation fetch both rechecks the remote tip and updates just its tracking ref.
            tracking = f'refs/remotes/{update}'
            run(root, [*fetch, url, f'{ref}:{tracking}'], timeout=120)
            return read_git(root, 'rev-parse', '--verify', tracking, names=[]).strip()
        result = run(root, [*NETWORK, 'ls-remote', '--heads', '--', url, ref])
        tip = result.split()[0] if result else ''
        if tip and not gitflow._try(root, 'rev-parse', '--verify', f'{tip}^{{commit}}'):
            # The preview only needs ancestry. Leave refs and the checkout unchanged on cancellation.
            run(root, [*fetch, url, ref], timeout=120)
        return tip
    except WorkbenchError:
        raise WorkbenchError('Cannot check the remote. 无法检查远端。', 409) from None


def _git(bench, root: Path, branch: str, node: str, data: dict) -> dict:
    action = data['action']
    remotes = read_git(root, 'remote', names=[]).splitlines()
    if not remotes:
        require(action == 'push-info', CHANGED, 409)
        return {}
    require(gitflow._try(root, 'branch', '--show-current') == branch and gitflow._valid_branch(root, branch),
            CHANGED, 409)
    target = push_target(root, branch, names=[])
    if target:
        remote, ref = target
        into = ref.removeprefix('refs/heads/')
    else:
        remote = (gitflow._try(root, 'config', '--get', f'branch.{branch}.pushRemote')
                  or gitflow._try(root, 'config', '--get', 'remote.pushDefault'))
        if not remote and len(remotes) > 1:
            require(action == 'push-info', CHANGED, 409)
            return {'chooseRemote': True}
        remote, into = remote or remotes[0], branch
    gitflow.remote_name(remote, remotes)
    require(gitflow._valid_branch(root, into), CHANGED, 409)
    urls = read_git(root, 'remote', 'get-url', '--push', '--all', remote, names=[]).splitlines()
    require(len(urls) == 1, 'Choose a single push destination. 请配置唯一推送地址。')
    upstream = gitflow._try(root, 'config', '--get', f'branch.{branch}.remote') or remote
    tracking = gitflow._try(root, 'config', '--get', f'branch.{branch}.merge') or f'refs/heads/{into}'
    tracked = tracking.removeprefix('refs/heads/')
    require(upstream != '.' and tracked != tracking and gitflow._valid_branch(root, tracked),
            'Check the upstream branch. 请检查上游分支。', 409)
    fetch_url = read_git(root, 'remote', 'get-url', '--', upstream, names=[]).strip()
    plan = {'remote': f'{remote}/{into}', 'endpoint': _endpoint(urls[0]),
            'pullRemote': f'{upstream}/{tracked}', 'pullEndpoint': _endpoint(fetch_url)}
    if action == 'push-info':
        for name in {plan['remote'], plan['pullRemote']}:
            tip = gitflow._try(root, 'rev-parse', '--verify', f'refs/remotes/{name}')
            if tip:
                ahead, behind = _counts(root, node, tip)
                if name == plan['remote']:
                    plan['ahead'] = ahead
                if name == plan['pullRemote']:
                    plan['behind'] = behind
        return {**plan, **_display(remote, urls[0], fetch_url)}
    _check_plan(data, plan)
    pull = action.startswith('pull')
    url, ref = (fetch_url, tracking) if pull else (urls[0], f'refs/heads/{into}')
    if action == 'pull':
        _git_checkout(root, branch, node)
    tip = _remote_tip(root, url, ref, plan['pullRemote'] if action == 'pull' else None)
    require(tip or not pull, 'Remote branch not found. 远端分支不存在。', 409)
    if action in ('pull', 'push'):
        require(data.get('preview') == (tip or 'new'), CHANGED, 409)
    if tip:
        require(gitflow._try(root, 'merge-base', tip, node), 'No common ancestor. 没有共同祖先。', 409)
        ahead, behind = _counts(root, node, tip)
        if behind and (not pull or (ahead and action == 'pull')):
            return {'integrate': '双方分叉' if ahead else '远端领先', 'remote': plan['pullRemote' if pull else 'remote'],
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
        git(root, 'merge', '--ff-only', '--no-overwrite-ignore', tip, timeout=120)
    else:
        try:
            run(root, [*NETWORK, 'push', '--no-follow-tags', '--recurse-submodules=no',
                       '--receive-pack=git-receive-pack', '--', remote, f'{node}:{ref}'], timeout=120)
        except WorkbenchError:
            raise WorkbenchError('Push failed. Check remote access. 推送失败，请检查远端权限。', 409) from None
    return {'total': total}
