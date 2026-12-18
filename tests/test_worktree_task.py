"""Disposable repositories, isolated home and local service. No provider calls."""
from __future__ import annotations

import io
import json
from pathlib import Path
import sys

import pytest

from freehand import cli, control, daemon, hgflow, session, worktree_task as tasks
from freehand.vcs import hg
from test_gitflow import repo as init_git
from test_mercurial import repo as hg_repo
from test_server import Client
from test_workbench import git

repo = hg_repo
PLAN = 'Implement the agreed feature and verify the new contents.'
TEST = [sys.executable, '-c', 'from pathlib import Path; assert Path("a.txt").read_text() == "updated"']


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.delenv('FREEHAND_SESSION', raising=False)
    client = Client(tmp_path / 'server')
    sent = []

    def send(controller, text, images, mode):
        sent.append((controller.dir, text))
        return 'started'

    monkeypatch.setattr(control.Controller, 'send', send)
    monkeypatch.setattr(daemon, 'read_state', lambda: dict(url=client.base, token=client.hub.token))
    try:
        yield sent
    finally:
        client.close()


@pytest.fixture
def main(tmp_path, monkeypatch):
    root = tmp_path / 'project with spaces'
    root.mkdir()
    init_git(root)
    session.set_trust(root, True)
    monkeypatch.chdir(root)
    return root


def start(monkeypatch, capsys, *flags, target='main', name='feature/history', success=True, plan=PLAN):
    monkeypatch.setattr(sys, 'stdin', io.StringIO(plan))
    rc = cli.main(['worktree-task', 'start', name, '--target', target, '--title', 'Load history', *flags])
    out, err = capsys.readouterr()
    assert rc == (0 if success else 1), err
    return json.loads(out) if out else None


def status(task, capsys):
    assert cli.main(['worktree-task', 'status', task]) == 0
    return json.loads(capsys.readouterr().out)


def finish(job, *test):
    return cli.main(['worktree-task', 'finish', job['id'], '--', *test])


def commit(tree):
    (tree / 'a.txt').write_text('updated')
    git(tree, 'commit', '-am', 'update')
    return git(tree, 'rev-parse', 'HEAD').strip()


def test_child_handoff_once_and_merge_exact_tested_commit(main, service, monkeypatch, capsys):
    parent = session.create(main, interactive=True)
    (parent / 'messages.json').write_text('[{"text":"unrelated parent history", "time":1}]')
    monkeypatch.setenv('FREEHAND_SESSION', str(parent))
    job = start(monkeypatch, capsys)
    assert job['phase'] == 'started' and job['parent'] == parent.name
    assert start(monkeypatch, capsys, success=False)['id'] == job['id']
    assert status(job['id'], capsys)['sid'] == job['sid']
    (child, text), = service
    assert child.name == job['sid'] and session.info(child)['tree_parent'] == parent.name
    assert session.info(child)['project'] == str(main) and not session.info(child)['has_messages']
    assert PLAN in text and 'unrelated parent history' not in text
    assert f"{session.own_command()} worktree-task finish {job['id']} --" in text
    assert PLAN not in tasks.path_for(job['id']).read_text()
    monkeypatch.setenv('FREEHAND_SESSION', str(child))
    start(monkeypatch, capsys, name='another', success=False)  # Even if the child cd's back to main.
    assert len(service) == 1
    tree = Path(job['tree'])
    monkeypatch.chdir(tree)
    with pytest.raises(tasks.TaskError, match='Git 主工作目录'):
        tasks.primary(tree)
    assert finish(job, *TEST) == 1
    tip = commit(tree)
    assert finish(job, *TEST) == 0
    merged = json.loads(capsys.readouterr().out)
    assert merged['phase'] == 'merged' and merged['tested'] == tip
    assert git(main, 'rev-parse', 'main').strip() == tip and (main / 'a.txt').read_text() == 'updated'
    assert finish(job, *TEST) == 1


def test_preflight_blocks_without_mutation(main, service, monkeypatch, capsys, tmp_path):
    start(monkeypatch, capsys, target='other', success=False)
    start(monkeypatch, capsys, plan=' ', success=False)
    start(monkeypatch, capsys, name='../escape', success=False)
    session.set_trust(main, False)
    start(monkeypatch, capsys, success=False)
    session.set_trust(main, True)
    pending = main / 'untracked'
    pending.write_text('mine')
    start(monkeypatch, capsys, success=False)
    pending.unlink()
    other = session.create(tmp_path, interactive=True)
    monkeypatch.setenv('FREEHAND_SESSION', str(other))
    start(monkeypatch, capsys, success=False)
    monkeypatch.delenv('FREEHAND_SESSION')
    with tasks.lock(main):
        start(monkeypatch, capsys, success=False)
    monkeypatch.setattr(daemon, 'read_state', lambda: None)
    start(monkeypatch, capsys, success=False)
    assert not service and not list(tasks.state().glob('*.json'))
    assert git(main, 'branch', '--list').strip() == '* main'


def test_busy_fallback_without_posix_locks(tmp_path, monkeypatch):
    monkeypatch.setattr(session, 'fcntl', None)
    assert not tasks.busy(tmp_path)
    session._atomic_write_json(tmp_path / '.state/meta.json', {'status': 'running'})
    assert tasks.busy(tmp_path)


def test_uncertain_delivery_and_duplicate_never_resend(main, service, monkeypatch, capsys):
    def timeout(*args, **kwargs):
        service.append('attempt')
        raise TimeoutError

    monkeypatch.setattr(daemon, '_call', timeout)
    monkeypatch.setattr(daemon, 'ping', lambda state: True)
    start(monkeypatch, capsys, success=False)
    job = start(monkeypatch, capsys, success=False)
    assert status(job['id'], capsys)['phase'] == 'delivery_unconfirmed'
    assert service == ['attempt']
    monkeypatch.chdir(job['tree'])
    commit(Path(job['tree']))
    assert finish(job, *TEST) == 1


def test_no_merge_is_enforced_and_terminal_has_no_parent(main, service, monkeypatch, capsys):
    job = start(monkeypatch, capsys, '--no-merge')
    assert job['parent'] is None and not job['merge']
    assert 'worktree-task finish' not in service[0][1]
    monkeypatch.chdir(job['tree'])
    commit(Path(job['tree']))
    assert finish(job, *TEST) == 1
    assert git(main, 'rev-parse', 'HEAD').strip() == job['base'][0]


def test_refuses_failed_tests_dirty_checkout_busy_session_and_moving_tip(main, service, monkeypatch, capsys):
    job = start(monkeypatch, capsys)
    tree = Path(job['tree'])
    commit(tree)
    assert finish(job, *TEST) == 1  # wrong checkout
    monkeypatch.chdir(tree)
    assert finish(job) == 1
    assert finish(job, 'true') == 1
    assert finish(job, sys.executable, '-c', 'raise SystemExit(1)') == 1
    (main / 'untracked').touch()
    assert finish(job, *TEST) == 1
    (main / 'untracked').unlink()
    other = session.create(main, interactive=True)
    with monkeypatch.context() as patch:
        patch.setattr(tasks, 'busy', lambda path: path == other)
        assert finish(job, *TEST) == 1
    assert finish(job, 'git', 'commit', '--allow-empty', '-m', 'changed during acceptance') == 1
    assert git(main, 'rev-parse', 'HEAD').strip() == job['base'][0]
    changed = commit(main)
    assert finish(job, *TEST) == 1
    assert git(main, 'rev-parse', 'HEAD').strip() == changed
    assert status(job['id'], capsys)['phase'] == 'started'


def test_hg_child_share_and_fast_forward_without_switching_branch(repo, service, monkeypatch, capsys):
    monkeypatch.chdir(repo)
    session.set_trust(repo, True)
    hg(repo, 'bookmark', 'stable')
    parent = session.create(repo, interactive=True)
    monkeypatch.setenv('FREEHAND_SESSION', str(parent))
    job = start(monkeypatch, capsys, target='stable')
    tree = Path(job['tree'])
    child = service[0][0]
    assert session.info(child)['tree_parent'] == parent.name
    assert hgflow.current(tree)['bookmark'] == job['name']
    monkeypatch.setenv('FREEHAND_SESSION', str(child))
    monkeypatch.chdir(tree)
    (tree / 'code').write_text('updated')
    hg(tree, 'commit', '-m', 'change')
    tip = hgflow.current(tree)['node']
    assert finish(job, sys.executable, '-c', 'assert open("code").read() == "updated"') == 0
    assert hgflow.current(repo)['bookmark'] == 'stable' and hgflow.current(repo)['node'] == tip
    assert hgflow.current(tree)['bookmark'] == job['name']
