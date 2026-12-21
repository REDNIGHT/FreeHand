"""Offer local version control only for a known, writable, unmanaged project."""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from freehand import gitflow, hgflow, session, workbench
from freehand.vcs import hg
from freehand.workbench import git, read_git, require

STALE = 'Project or tools changed. Reopen the project. 项目或工具已变化，请重新打开项目。'


def _identity(folder: Path) -> str:
    # A marker may be a file, broken link or unreadable checkout. A failed Git probe alone isn't enough.
    try:
        if not os.access(folder, os.W_OK | os.X_OK):
            return ''
        for parent in (folder, *folder.parents):
            if parent.name in ('.git', '.hg'):
                return ''
            for name in ('.git', '.hg', 'HEAD'):
                try:
                    (parent / name).lstat()
                except FileNotFoundError:
                    continue
                if name != 'HEAD' or (parent / 'objects').is_dir():  # Also exclude bare Git repositories.
                    return ''
        info = folder.stat()
        return f'{info.st_dev}:{info.st_ino}'
    except OSError:
        return ''


def offer(folder: Path) -> dict:
    identity = _identity(folder)
    if not identity:
        return {}
    tools = {}
    if shutil.which('git'):
        try:
            default = read_git(folder, 'config', '--default', 'main', '--get', 'init.defaultBranch', names=[])
        except workbench.WorkbenchError:
            return {}  # Invalid configuration or an unusable Git installation.
        tools['git'] = default.strip() or 'main'
    if shutil.which('hg'):
        tools['hg'] = 'default'
    if not tools:
        return {}
    return {'init': {'identity': identity, 'tools': tools, 'trust': session.trust(folder)}}


def _git(stage: Path, branch: str, empty: bool) -> None:
    name = gitflow.branch_name(branch)
    git(stage, 'check-ref-format', '--branch', name)
    git(stage, 'init', '--template=', '--initial-branch=' + name)
    if empty:
        git(stage, '-c', f'core.hooksPath={os.devnull}', 'commit', '--allow-empty', '-m', 'Initial commit')
    require(read_git(stage, 'branch', '--show-current', names=[]).strip() == name, STALE, 409)


def _hg(stage: Path, branch: str, empty: bool, bookmark: str) -> None:
    require(not bookmark or (empty and branch != bookmark),
            'A distinct bookmark needs an initial commit. 书签需与分支不同名，并创建初始提交。')
    hg(stage, 'init')
    if branch != 'default':
        hgflow.check_name(stage, branch)
        hg(stage, 'branch', '--', branch)
    if empty:
        hg(stage, '--config', 'ui.allowemptycommit=true', 'commit', '-m', 'Initial commit')
        require(hgflow.current(stage)['rev'] == 0, 'Empty commit unavailable. 当前 Hg 不支持空提交。', 409)
    if bookmark:
        hgflow.check_name(stage, bookmark)
        hg(stage, 'bookmark', '--', bookmark)


def create(bench, data: dict) -> dict:
    require(not data.get('session') and data.get('confirm') is True, 'Confirm project initialization.')
    _, folder, _ = bench.place(data)
    require(str(folder) == data['folder'], STALE, 409)
    state = offer(folder).get('init')
    tool, branch = data.get('vcs'), data.get('branch')
    require(state and state['identity'] == data.get('identity') and tool in ('git', 'hg')
            and tool in state['tools'], STALE, 409)
    empty, bookmark = data.get('empty'), data.get('bookmark', '')
    require(isinstance(branch, str) and branch.strip() and isinstance(empty, bool) and isinstance(bookmark, str)
            and (not bookmark or tool == 'hg'), 'Choose a branch and valid commit options.')
    require(state['trust'] is True or data.get('trust') is True, 'Trust this project first. 请先信任此项目。', 403)
    bench.idle_folder(folder, terminals=True, tree_action='merge')
    if state['trust'] is not True:
        session.set_trust(folder, True)
    try:
        # Stage in an empty sibling of the project files: never add, commit or clean up any of those files.
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            stage = Path(temp)
            if tool == 'git':
                _git(stage, branch.strip(), empty)
            else:
                _hg(stage, branch.strip(), empty, bookmark)
            require(_identity(folder) == state['identity'] and session.trust(folder) is True, STALE, 409)
            marker = '.' + tool
            (stage / marker).rename(folder / marker)
    except OSError as exc:
        raise workbench.WorkbenchError(f'Could not initialize project. 无法初始化项目：{exc}', 409) from None
    return {'ok': True}
