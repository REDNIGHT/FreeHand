"""Git selection with a graphical-session PATH, without depending on the host's Apple Git."""
from __future__ import annotations

import os
import shlex
import shutil

import pytest

from freehand import git_executable as selection, gitflow, mainline_push, project_init, snapshots, vcs, workbench
from test_gitflow import client as git_client, repo, switch
from test_workbench import create, get, git


client = git_client


def wrapper(folder, script):
    folder.mkdir()
    binary = folder / 'git'
    binary.write_text(f'#!/bin/sh\n{script}\nexec {shlex.quote(shutil.which("git"))} "$@"\n')
    binary.chmod(0o755)
    return str(binary)


def graphical_path(monkeypatch, system, *candidates):
    monkeypatch.setattr(selection, 'MACOS', True)
    monkeypatch.setattr(selection, 'SYSTEM_GIT', system)
    monkeypatch.setattr(selection, 'LOCAL_GITS', candidates)
    monkeypatch.setenv('PATH', os.path.dirname(system) + os.pathsep + os.environ['PATH'])


OLD_GIT = '''
case "$*" in
    --version) echo 'git version 2.24.3 (Apple Git-128)'; exit 0 ;;
    *'worktree list --porcelain -z') exit 129 ;;
    *'worktree '*) exit 1 ;;
esac
'''


def test_panel_creation_and_switch_share_a_verified_git(client, tmp_path, monkeypatch):
    root = client.hub.cwd
    repo(root)
    system = wrapper(tmp_path / 'Apple Git', OLD_GIT)
    malformed = wrapper(tmp_path / 'broken', 'echo "worktree /without-nul"; exit 0')
    local = wrapper(tmp_path / 'local git', '')
    graphical_path(monkeypatch, system, malformed, local)
    sid = create(client)
    target = gitflow.new_worktree(root, 'feature/native', 'main')
    assert [row['worktree'] for row in workbench.listed_worktrees(root)] == [str(root), str(target)]
    status, summary = get(client, 'checkout-picker', sid, cwd=root, picker='trees')
    assert status == 200 and summary['worktrees'] == [{'path': str(target), 'branch': 'feature/native'}]
    assert switch(client, sid, root, target)[0] == 200
    assert client.hub.controller(sid).cwd == target
    assert vcs.workspace(target)['main_worktree'] == str(root)
    assert switch(client, sid, target, root, 'main')[0] == 200
    assert shutil.which('git') == system
    assert selection.git_command(vcs.GIT, 'status') == [*vcs.GIT, 'status']


def test_commit_stats_select_git_independently_of_worktree_support(client, tmp_path, monkeypatch):
    root = client.hub.cwd
    repo(root)
    unsupported = 'case "$*" in *--since-as-filter=*) exit 128 ;; esac'
    system = wrapper(tmp_path / 'Apple Git', unsupported)
    old = wrapper(tmp_path / 'also old', unsupported)
    local = wrapper(tmp_path / 'local git', '')
    graphical_path(monkeypatch, system, old, local)
    status, data = get(client, 'project-commits', folder=root)
    assert status == 200 and data['summary'] == [1, 1, 1]
    assert selection.git_command(vcs.GIT, 'log', '--since-as-filter=@123')[0] == local
    assert selection.git_command(vcs.GIT, 'log', '--format=%ct')[0] == 'git'
    assert selection.git_command(vcs.GIT, *selection.WORKTREE_LIST)[0] == 'git'
    assert shutil.which('git') == system


OLD_ADD = 'case "$*" in *--pathspec-from-file=*) exit 129 ;; esac'
OLD_INIT = 'case "$*" in *--initial-branch=*) exit 129 ;; esac'


def test_snapshot_add_and_project_init_select_git_independently(tmp_path, monkeypatch):
    work, session = tmp_path / 'work', tmp_path / 'session'
    work.mkdir()
    session.mkdir()
    system = wrapper(tmp_path / 'Apple Git', OLD_ADD + '\n' + OLD_INIT)
    add_only = wrapper(tmp_path / 'supports add', OLD_INIT)
    init_only = wrapper(tmp_path / 'supports init', OLD_ADD)
    graphical_path(monkeypatch, system, add_only, init_only)
    project_init._git(work, 'trunk', False)
    assert git(work, 'branch', '--show-current').strip() == 'trunk'
    file = work / 'notes.txt'
    file.write_text('before')
    snaps = snapshots.Snapshots(session, work)
    assert snaps.checkpoint('edit'), snaps.disabled
    file.write_text('after')
    snaps.undo()
    assert file.read_text() == 'before' and not git(work, 'ls-files')
    assert snaps._command('-c', 'core.bigFileThreshold=0', *selection.SNAPSHOT_ADD)[0] == add_only
    assert snaps._command('init', '-q')[0] == selection.git_command(vcs.GIT, 'add', '--all')[0] == 'git'
    assert shutil.which('git') == system


def test_unsupported_snapshot_and_initial_branch_report_upgrade(tmp_path, monkeypatch):
    work, session = tmp_path / 'work', tmp_path / 'session'
    work.mkdir()
    session.mkdir()
    (work / 'notes.txt').write_text('keep')
    graphical_path(monkeypatch, wrapper(tmp_path / 'Apple Git', OLD_ADD + '\n' + OLD_INIT))
    snaps = snapshots.Snapshots(session, work)
    assert snaps.checkpoint('edit') is None
    assert '--pathspec-from-file' in snaps.disabled and 'Upgrade Git' in snaps.disabled
    with pytest.raises(workbench.WorkbenchError, match='--initial-branch.*Upgrade Git'):
        project_init._git(work, 'trunk', False)
    assert not (work / '.git').exists() and (work / 'notes.txt').read_text() == 'keep'


OLD_FETCH = 'case "$*" in *--no-write-fetch-head*) exit 129 ;; esac'


def test_merge_tree_selects_capable_git_without_changing_path(tmp_path, monkeypatch):
    old = 'case "$*" in *"merge-tree --write-tree"*) exit 129 ;; esac'
    system = wrapper(tmp_path / 'Apple Git', old)
    local = wrapper(tmp_path / 'local git', '')
    graphical_path(monkeypatch, system, wrapper(tmp_path / 'old', old), local)
    assert selection.git_command(vcs.GIT, *selection.MERGE_TREE)[0] == local
    assert selection.git_command(vcs.GIT, 'merge', '--ff-only', 'main')[0] == 'git'
    assert shutil.which('git') == system


def test_mainline_fetch_selects_a_capable_git_without_changing_preview_state(tmp_path, monkeypatch):
    remote, root = tmp_path / 'remote', tmp_path / 'checkout'
    remote.mkdir()
    repo(remote)
    git(tmp_path, 'clone', str(remote), str(root))
    before = git(root, 'show-ref', '--head')
    fetch_head = root / '.git' / 'FETCH_HEAD'
    fetch_head.write_text('previous fetch')
    (remote / 'a.txt').write_text('new work')
    git(remote, 'commit', '-am', 'remote update')
    tip = git(remote, 'rev-parse', 'HEAD').strip()
    system = wrapper(tmp_path / 'Apple Git', OLD_FETCH)
    local = wrapper(tmp_path / 'local git', '')
    graphical_path(monkeypatch, system, wrapper(tmp_path / 'old', OLD_FETCH), local)
    ref = 'refs/heads/main'
    assert mainline_push._remote_tip(root, str(remote), ref, None) == tip
    assert git(root, 'rev-parse', '--verify', f'{tip}^{{commit}}').strip() == tip
    assert git(root, 'show-ref', '--head') == before
    assert fetch_head.read_text() == 'previous fetch'
    assert (root / 'a.txt').read_text() == 'one\n' and not git(root, 'status', '--porcelain')
    assert mainline_push._remote_tip(root, str(remote), ref, 'origin/main') == tip
    assert git(root, 'rev-parse', 'origin/main').strip() == tip
    assert fetch_head.read_text() == 'previous fetch'
    assert selection.git_command(vcs.GIT, 'fetch', 'origin')[0] == 'git'
    assert shutil.which('git') == system


def test_unsupported_mainline_fetch_reports_options_without_the_remote(tmp_path, monkeypatch):
    repo(tmp_path)
    system = wrapper(tmp_path / 'Apple Git', OLD_FETCH)
    graphical_path(monkeypatch, system)
    remote = str(tmp_path / 'private-remote')
    with pytest.raises(workbench.WorkbenchError, match='Cannot check the remote') as missing:
        mainline_push._remote_tip(tmp_path, remote, 'refs/heads/main', None)
    assert remote not in str(missing.value)
    with pytest.raises(workbench.WorkbenchError, match='--no-write-fetch-head') as exc:
        mainline_push._remote_tip(tmp_path, remote, 'refs/heads/main', 'origin/main')
    assert exc.value.status == 409 and remote not in str(exc.value)


def test_no_compatible_git_retains_strict_error(tmp_path, monkeypatch):
    repo(tmp_path)
    system = wrapper(tmp_path / 'Apple Git', OLD_GIT)
    graphical_path(monkeypatch, system, wrapper(tmp_path / 'also old', OLD_GIT))
    with pytest.raises(workbench.WorkbenchError, match='2.24.3') as exc:
        workbench.registered_worktrees(tmp_path)
    assert system in str(exc.value) and 'worktree list -z' in str(exc.value)


@pytest.mark.parametrize('scenario', ['compatible', 'custom', 'not-macos', 'other-error'])
def test_unrelated_git_choices_are_preserved(tmp_path, monkeypatch, scenario):
    scripts = {'compatible': '', 'other-error': OLD_GIT.replace('129', '128')}
    system = wrapper(tmp_path / 'system', scripts.get(scenario, OLD_GIT))
    local = wrapper(tmp_path / 'local', '')
    graphical_path(monkeypatch, system, local)
    if scenario == 'custom':
        monkeypatch.setattr(selection, 'SYSTEM_GIT', '/usr/bin/git')
    if scenario == 'not-macos':
        monkeypatch.setattr(selection, 'MACOS', False)
    assert selection.git_command(vcs.GIT, *selection.WORKTREE_LIST) == [*vcs.GIT, *selection.WORKTREE_LIST]
