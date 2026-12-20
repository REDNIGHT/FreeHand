"""Explicit checkout handoff: disposable repositories and a local server with submit intercepted."""
from concurrent.futures import ThreadPoolExecutor
import http.client
import io
import json
from pathlib import Path
import sys

import pytest

from freehand import checkout_lock, cli, control, daemon, git_worktrees, hgflow, hgshares, session, workbench
from freehand.commands import worktree_task as handoff
from freehand.vcs import hg
from test_gitflow import repo as init_git
from test_mercurial import repo as hg_repo
from test_server import Client
from test_workbench import git

repo = hg_repo
NAME = '历史自动加载'
MESSAGE = '  请调整历史加载。\n\n验证后提交，不合并。  \n'


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.delenv('FREEHAND_SESSION', raising=False)
    client = Client(tmp_path / 'server')
    received = []

    def send(controller, text, images, mode, *, display=None):
        assert display is None
        received.append((controller.dir, text))
        return 'started'

    monkeypatch.setattr(control.Controller, 'send', send)
    monkeypatch.setattr(daemon, 'read_state', lambda: dict(url=client.base, token=client.hub.token))
    try:
        yield received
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


@pytest.fixture
def run(monkeypatch, capsys):
    def invoke(*args, message=MESSAGE, success=True):
        monkeypatch.setattr(sys, 'stdin', io.StringIO(message))
        rc = cli.main(['worktree-task', *args])
        out, err = capsys.readouterr()
        assert rc == (0 if success else 1), err
        return json.loads(out) if out else None
    return invoke


def test_named_git_child_and_one_verbatim_delivery(main, service, run, monkeypatch, isolated_home):
    parent = session.create(main, interactive=True)
    monkeypatch.setenv('FREEHAND_SESSION', str(parent))
    (main / 'a.txt').write_text('uncommitted')
    git(main, 'add', 'a.txt')
    (main / 'untracked').touch()
    before = git(main, 'status', '--porcelain')
    job = run('start', NAME)
    assert job['phase'] == 'started' and job['parent'] == parent.name
    tree = Path(job['tree'])
    pin = checkout_lock.check(tree, session.sessions_dir() / job['sid'])
    assert pin['root'] == str(tree) and pin['branch'] == NAME
    assert tree.name == git(tree, 'branch', '--show-current').strip() == job['title'] == NAME
    assert git(tree, 'rev-parse', 'HEAD').strip() == job['base'] == git(main, 'rev-parse', 'HEAD').strip()
    git_worktrees.verified(main, tree)
    assert (tree / 'a.txt').read_text() == 'one\n' and not (tree / 'untracked').exists()
    assert git(main, 'status', '--porcelain') == before and (main / 'a.txt').read_text() == 'uncommitted'
    assert run('start', NAME, success=False)['id'] == job['id']
    assert run('status', job['id'])['sid'] == job['sid']
    (child, text), = service
    info = session.info(child)
    assert text == MESSAGE and child.name == job['sid'] and info['tree_parent'] == parent.name
    assert info['cwd'] == str(tree) and info['project'] == str(main) and info['title'] == NAME
    receipt = json.loads((isolated_home / 'worktree-tasks' / (job['id'] + '.json')).read_text())
    assert '请调整历史' not in str(receipt) and 'merge' not in receipt


def test_explicit_revision_title_and_collision_do_not_reuse_empty_directory(main, service, run, isolated_home):
    existing = isolated_home / 'worktrees' / 'project-with-spaces' / 'feature-history'
    existing.mkdir(parents=True)
    initial = git(main, 'rev-parse', 'HEAD').strip()
    git(main, 'commit', '--allow-empty', '-m', 'next')
    job = run('start', 'feature/history', '--base', 'HEAD~1', '--title', '历史加载')
    tree = Path(job['tree'])
    pin = checkout_lock.check(tree, session.sessions_dir() / job['sid'])
    assert pin['root'] == str(tree) and pin['branch'] == 'feature/history'
    assert job['parent'] is None and session.info(service[0][0])['title'] == '历史加载'
    assert tree.name.startswith('feature-history-') and not list(existing.iterdir())
    assert git(tree, 'rev-parse', 'HEAD').strip() == initial != git(main, 'rev-parse', 'HEAD').strip()


@pytest.mark.parametrize('older, bookmark', [(False, False), (True, False), (False, True)])
def test_hg_share_uses_bookmark_only_on_request(repo, service, run, monkeypatch, older, bookmark):
    monkeypatch.chdir(repo)
    session.set_trust(repo, True)
    hg(repo, 'bookmark', 'stable' if bookmark else NAME)
    initial = hgflow.current(repo)['node']
    if older:
        (repo / 'code').write_text('second')
        hg(repo, 'commit', '-m', 'second')
    (repo / 'code').write_text('uncommitted')
    before = hgflow.current(repo)
    args = ['--base', '0'] if older else []
    if bookmark:
        args.append('--bookmark')
    job = run('start', NAME, *args)
    tree = Path(job['tree'])
    pin = checkout_lock.check(tree, session.sessions_dir() / job['sid'])
    assert pin['root'] == str(tree) and pin['branch'] == 'default'
    assert pin['bookmark'] == (NAME if bookmark else '')
    here = hgflow.current(tree)
    assert job['base'] == here['node'] == initial
    assert tree.name == NAME and here['branch'] == 'default'
    assert (here['bookmark'] or None) == job['bookmark'] == (NAME if bookmark else None)
    assert hg(tree, 'bookmarks', '-T', '{bookmark}') == (NAME if bookmark else '')
    assert session.info(service[0][0])['worktree']['branch'] == (NAME if bookmark else 'default')
    assert (tree / 'code').read_text() == 'initial\n' and (repo / 'code').read_text() == 'uncommitted'
    assert hgflow.current(repo) == before and service[0][1] == MESSAGE
    records = workbench.read_json(hgshares.registry(repo))
    assert list(records) == [str(tree)] and hgshares.verified(repo, tree, records)['managed']


def test_failed_preflight_does_not_create_checkout_or_claim(main, service, run, monkeypatch, tmp_path, isolated_home):
    for name in ['../escape', 'main', 'feature/']:
        run('start', name, success=False)
    run('start', NAME, '--bookmark', success=False)
    run('start', NAME, '--base', 'missing', success=False)
    run('start', NAME, message=' ', success=False)
    session.set_trust(main, False)
    run('start', NAME, success=False)
    session.set_trust(main, True)
    monkeypatch.setenv('FREEHAND_SESSION', str(session.create(tmp_path, interactive=True)))
    run('start', NAME, success=False)
    monkeypatch.delenv('FREEHAND_SESSION')
    monkeypatch.setattr(daemon, 'read_state', lambda: None)
    run('start', NAME, success=False)
    assert not service and not (isolated_home / 'worktrees').exists()
    assert not (isolated_home / 'worktree-tasks').exists()


def test_unavailable_git_listing_stops_before_creating_branch(main, service, monkeypatch, capsys, isolated_home):
    def unsupported(root):
        raise workbench.WorkbenchError('unsupported option')

    monkeypatch.setattr(workbench, 'registered_worktrees', unsupported)
    monkeypatch.setattr(sys, 'stdin', io.StringIO(MESSAGE))
    assert cli.main(['worktree-task', 'start', NAME]) == 1
    assert 'worktree list -z' in capsys.readouterr().err
    assert not (isolated_home / 'worktree-tasks').exists() and not git(main, 'branch', '--list', NAME)
    assert not service


@pytest.mark.parametrize('error', [TimeoutError, http.client.IncompleteRead])
def test_unconfirmed_delivery_is_never_retried(main, service, run, monkeypatch, isolated_home, error):
    def disconnect(*args, **kwargs):
        service.append('attempt')
        raise error(b'')

    monkeypatch.setattr(daemon, '_call', disconnect)
    monkeypatch.setattr(daemon, 'ping', lambda state: True)
    run('start', NAME, success=False)
    record, = (isolated_home / 'worktree-tasks').glob('*.json')
    assert run('start', NAME, success=False)['phase'] == 'delivery_unconfirmed'
    assert run('status', record.stem)['sid'] and service == ['attempt']


def test_concurrent_claim_publishes_exactly_one_complete_record(tmp_path):
    path = tmp_path / 'claims' / 'test.json'

    def claim(i):
        try:
            handoff.claim(path, {'sender': i})
            return i
        except handoff.HandoffError:
            assert 'sender' in json.loads(path.read_text())
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        winners = [i for i in pool.map(claim, range(12)) if i is not None]
    assert winners == [json.loads(path.read_text())['sender']]


def test_status_preserves_existing_personal_receipts(run, isolated_home):
    record = dict(id='a' * 20, base=['commit', 'local-dev', ''], phase='merged', merge=True, sid='gone')
    path = isolated_home / 'worktree-tasks' / (record['id'] + '.json')
    session._atomic_write_json(path, record)
    original = path.read_bytes()
    status = run('status', record['id'])
    assert status['phase'] == 'merged' and status['session_status'] == 'missing'
    assert path.read_bytes() == original
