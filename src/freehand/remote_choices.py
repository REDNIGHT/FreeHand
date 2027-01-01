"""Per-branch remote choices shared by the Remotes panel and the composer."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from urllib.parse import urlsplit

from freehand import gitflow, hgflow, hgremote, hgshares, session
from freehand.vcs import hg_root
from freehand.workbench import endpoint, git, git_root, push_target, read_git, require


STALE = 'Remote or branch changed. Refresh first. 远端或分支已改变，请刷新。'


def display_address(url: str) -> str:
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


def git_targets(root: Path, branch: str, remotes: list[str]) -> tuple[str, str, str]:
    target = push_target(root, branch, names=[])
    if target:
        remote, ref = target
        into = ref.removeprefix('refs/heads/')
    else:
        remote = (gitflow._try(root, 'config', '--get', f'branch.{branch}.pushRemote')
                  or gitflow._try(root, 'config', '--get', 'remote.pushDefault'))
        if not remote:
            # Native Git inherits a pull remote for pushes. Keep an incomplete pair separate until both are chosen.
            pending = gitflow._try(root, 'config', '--local', '--get', f'branch.{branch}.freehandRemote')
            direction, _, value = pending.partition(' ')
            # A deleted choice is not consent to the only remaining remote.
            if pending == 'none' or (value and value not in remotes):
                return '', '', branch
            if value and direction in ('push', 'pull'):
                return (value, '', branch) if direction == 'push' else ('', value, branch)
            remote = remotes[0] if len(remotes) == 1 else ''
        into = branch
    upstream = gitflow._try(root, 'config', '--get', f'branch.{branch}.remote') or remote
    return remote, upstream, into


def _hg_settings(main: Path) -> Path:
    return hgshares.registry(main).with_suffix('.remotes.json')


def _hg_preferences(path: Path) -> dict:
    def valid(branch, row):
        return (branch and row.keys() == {'push', 'pull'}
                and all(isinstance(v, str) and (not v or hgremote.NAME.fullmatch(v)) for v in row.values()))

    return hgshares.read_records(path, valid)


def hg_targets(main: Path, branch: str, paths: dict) -> tuple[str, str]:
    # Hg has no per-named-branch counterpart of Git's branch.remote.
    choices = _hg_preferences(_hg_settings(main)).get(branch, {})
    default = 'default' if 'default' in paths else next(iter(paths)) if len(paths) == 1 else ''
    push = 'default-push' if 'default-push' in paths else default
    return choices.get('push', push), choices.get('pull', default or push)


def _git_address(root: Path, name: str) -> dict:
    url = gitflow._try(root, 'remote', 'get-url', '--all', '--', name)
    push = gitflow._try(root, 'remote', 'get-url', '--push', '--all', '--', name)
    # Do not replace a list of URLs or round-trip a sanitized address into the Git configuration.
    editable = '\n' not in url and url == gitflow._try(root, 'config', '--get', f'remote.{name}.url')
    safe = display_address(url.split('\n')[0])
    if re.fullmatch(r'git@[\w.-]+:[\w./-]+', url):
        safe = url
    return {'name': name, 'address': safe, 'pushAddress': display_address(push.split('\n')[0]),
            'pushEndpoint': gitflow.endpoint(push) if '\n' not in push else '',
            'editable': editable and safe == url, 'version': hashlib.sha256(f'{url}\0{push}'.encode()).hexdigest()}


def panel(root: Path, branch: str | None, *, main: Path | None = None, remotes: list[str] | None = None) -> dict:
    if main:
        owner = hgremote.remote_root(root, main) if branch is not None else main
        items = [dict(path, address=path['url'], editable=True) for path in hgremote.paths(owner)]
    else:
        if remotes is None:
            remotes = read_git(root, 'remote', names=[]).splitlines()
        items = [_git_address(root, name) for name in remotes]
    if branch is None:
        return {'items': items}
    if main:
        push, pull = hg_targets(owner, branch, {item['name']: item for item in items})
        return {'push': push, 'pull': pull, 'branch': branch, 'items': items, 'private': owner != main}
    push, pull, _ = git_targets(root, branch, remotes) if branch else ('', '', '')
    return {'push': push, 'pull': pull, 'branch': branch, 'items': items}


def project_panel(cwd: Path) -> dict:
    if root := hg_root(cwd):
        return {'cwd': str(cwd), 'vcs': 'hg', 'remotePanel': panel(root, None, main=hgshares.main_root(root))}
    return {'cwd': str(cwd), 'vcs': 'git', 'remotePanel': panel(git_root(cwd), None)}


def git_url(url: str) -> None:
    require(isinstance(url, str) and len(url) < 2048 and not re.search(r'\s', url)
            and (url.startswith('https://') or re.fullmatch(r'[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+:[A-Za-z0-9_./-]+', url)),
            'Use an HTTPS or user@host:repository Git URL.')
    if url.startswith('https://'):
        endpoint(url)


def configure(root: Path, data: dict, *, main: Path | None = None) -> dict:
    require(data.get('confirm') is True, 'Confirm the remote configuration change.')
    branch = None
    if data.get('session'):
        branch = (hgflow.current(root)['branch'] if main
                  else read_git(root, 'branch', '--show-current', names=[]).strip())
    info = panel(root, branch, main=main)
    require(data.get('expected') == info, STALE, 409)
    name = data.get('name')
    item = next((row for row in info['items'] if row['name'] == name), None)
    require(item, STALE, 409)
    if not main:
        gitflow.remote_name(name, [row['name'] for row in info['items']])
        if data['action'] == 'remote-remove':
            # Git removes its own branch tracking keys, but not our branch-local partial choices.
            keys = gitflow._try(root, 'config', '--local', '--name-only', '--get-regexp',
                                r'^branch\..*\.freehandremote$', rf'^(push|pull) {re.escape(name)}$')
            out = git(root, 'remote', 'remove', '--', name)
            for key in keys.splitlines():
                git(root, 'config', '--local', key, 'none')
            return {'output': out}
    if data['action'] == 'remote-edit':
        url = data.get('url')
        require(item['editable'], STALE, 409)
        if main:
            hgremote.edit(main, name, url, False, previous=item['url'])
        else:
            git_url(url)
            git(root, 'remote', 'set-url', '--', name, url)
        return {'ok': True}
    direction = data.get('direction')
    require(branch and direction in ('push', 'pull', 'both'), STALE, 409)
    selected = {key: name if direction in (key, 'both') else info[key] for key in ('push', 'pull')}
    if main:
        path = _hg_settings(root if info['private'] else main)
        prefs = _hg_preferences(path)
        prefs[branch] = selected
        session._atomic_write_json(path, prefs)
    else:
        _save_git(root, branch, selected)
    return {'ok': True}


def _save_git(root: Path, branch: str, selected: dict) -> None:
    require(gitflow._valid_branch(root, branch), STALE, 409)
    prefix = f'branch.{branch}.'
    pending = prefix + 'freehandRemote'
    push, pull = selected['push'], selected['pull']
    if not push or not pull:
        git(root, 'config', '--local', pending, f'push {push}' if push else f'pull {pull}')
        return
    # Pin both directions to avoid silently redirecting an inherited push when changing the upstream.
    git(root, 'config', '--local', prefix + 'pushRemote', push)
    if not gitflow._try(root, 'config', '--get', prefix + 'merge'):
        git(root, 'config', '--local', prefix + 'merge', f'refs/heads/{branch}')
    git(root, 'config', '--local', prefix + 'remote', pull)
    if gitflow._try(root, 'config', '--local', '--get', pending):
        git(root, 'config', '--local', '--unset', pending)
