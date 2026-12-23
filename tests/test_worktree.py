"""Explicit checkout handoff: disposable repositories and a local server with submit intercepted."""
from concurrent.futures import ThreadPoolExecutor
import http.client
import io
import json
from pathlib import Path
import sys

import pytest

from freehand import cli, control, daemon, git_worktrees, hgflow, hgshares, session, workbench
from freehand.commands import worktree as handoff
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
        rc = cli.main(['worktree', *args])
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


@pytest.mark.parametrize('from_parent', [False, True])
def test_git_parent_current_checkout_overrides_main_and_old_branch_hint(main, service, run, monkeypatch, from_parent):
    tree = main.parent / 'parent tree'
    git(main, 'worktree', 'add', '-b', 'original', str(tree))
    parent = session.create(tree, interactive=True, worktree={'project': main, 'branch': 'original'})
    monkeypatch.setenv('FREEHAND_SESSION', str(parent))
    git(tree, 'switch', '-c', 'current')
    (tree / 'a.txt').write_text('from parent')
    git(tree, 'commit', '-am', 'parent changes')
    tip = git(tree, 'rev-parse', 'HEAD').strip()
    (tree / 'a.txt').write_text('parent draft')
    git(main, 'commit', '--allow-empty', '-m', 'main moved')
    other = git(main, 'rev-parse', 'HEAD').strip()
    if from_parent:
        monkeypatch.chdir(tree)
    job = run('start', NAME)
    child = Path(job['tree'])
    assert job['main'] == str(main) and job['parent'] == parent.name and job['base'] == tip != other
    assert git(child, 'rev-parse', 'HEAD').strip() == tip and (child / 'a.txt').read_text() == 'from parent'
    assert git(child, 'branch', '--show-current').strip() == NAME
    assert run('start', 'override', '--base', 'main')['base'] == other
    assert (tree / 'a.txt').read_text() == 'parent draft' and git(tree, 'branch', '--show-current').strip() == 'current'
    assert len(service) == 2 and session.info(service[0][0])['project'] == str(main)


def test_unavailable_parent_checkout_does_not_fall_back(main, service, run, monkeypatch, isolated_home):
    tree = main.parent / 'parent'
    git(main, 'worktree', 'add', '-b', 'original', str(tree))
    parent = session.create(tree, interactive=True,
                            worktree={'project': main, 'branch': 'original'})
    monkeypatch.setenv('FREEHAND_SESSION', str(parent))
    tree.rename(main.parent / 'moved')
    run('start', NAME, success=False)
    assert not service and not (isolated_home / 'worktree-tasks').exists()


def test_hg_parent_share_uses_checked_out_commit_not_branch_tip(repo, service, run, monkeypatch):
    session.set_trust(repo, True)
    hg(repo, 'bookmark', 'main-start')
    parent = hgshares.bind(repo, dict(vcs='hg', mode='folder'))
    tree = Path(session.info(parent)['cwd'])
    monkeypatch.setenv('FREEHAND_SESSION', str(parent))
    hg(tree, 'branch', 'parent-work')
    (tree / 'code').write_text('parent version')
    hg(tree, 'commit', '-m', 'parent work')
    tip = hgflow.current(tree)['node']
    (tree / 'code').write_text('later tip')
    hg(tree, 'commit', '-m', 'later tip')
    hg(tree, 'update', '-r', tip)
    monkeypatch.chdir(tree)
    job = run('start', NAME)
    child = Path(job['tree'])
    assert job['main'] == str(repo) and job['parent'] == parent.name and job['base'] == tip
    assert hgflow.current(child)['branch'] == 'parent-work' and not hgflow.current(child)['bookmark']
    assert (child / 'code').read_text() == 'parent version'
    monkeypatch.chdir(repo)
    assert run('start', 'from-main')['base'] == tip
    assert run('start', 'override', '--base', 'main-start')['base'] == hgflow.current(repo)['node'] != tip
    assert len(service) == 3


def test_explicit_revision_title_and_collision_do_not_reuse_empty_directory(main, service, run, isolated_home):
    existing = isolated_home / 'worktrees' / 'project-with-spaces' / 'feature-history'
    existing.mkdir(parents=True)
    initial = git(main, 'rev-parse', 'HEAD').strip()
    git(main, 'commit', '--allow-empty', '-m', 'next')
    job = run('start', 'feature/history', '--base', 'HEAD~1', '--title', '历史加载')
    tree = Path(job['tree'])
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
    assert cli.main(['worktree', 'start', NAME]) == 1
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


def test_mainline_does_not_change_child_starting_commit(main, service, run):
    git(main, 'branch', 'integration')
    git(main, 'commit', '--allow-empty', '-m', 'newer')
    before = git(main, 'rev-parse', 'HEAD').strip()
    run('start', NAME, '--mainline', 'missing', success=False)
    job = run('start', NAME, '--mainline', 'integration')
    assert job['base'] == before and job['mainline'] == 'integration'
    assert workbench.read_json(service[0][0] / 'merge-target.json') == {'target': 'integration'}
    job = run('start', 'other', '--no-mainline', '--base', 'integration')
    assert job['base'] != before and job['mainline'] == ''
    assert workbench.read_json(service[1][0] / 'merge-target.json') == {'target': ''}
    assert git(main, 'branch', '--show-current').strip() == 'main'


def test_hg_child_mainline_by_bookmark_and_ambiguous_branch(repo, service, run, monkeypatch):
    session.set_trust(repo, True)
    monkeypatch.chdir(repo)
    hg(repo, 'bookmark', 'stable')
    job = run('start', NAME, '--mainline', 'stable')
    assert job['mainline'] == 'stable' and not job['bookmark']
    target = workbench.read_json(service[0][0] / 'merge-target.json')['hg']
    assert target == dict(path=str(repo), branch='default', bookmark='stable')
    run('start', 'more', '--mainline', 'default', success=False)
    run('start', 'more', '--mainline', str(repo))
    assert workbench.read_json(service[1][0] / 'merge-target.json')['hg'] == target
    run('start', 'no-target', '--no-mainline')
    assert workbench.read_json(service[2][0] / 'merge-target.json') == {'hg': {}}


@pytest.fixture
def live(monkeypatch, tmp_path):
    client = Client(tmp_path / 'local')
    monkeypatch.setattr(daemon, 'read_state', lambda: dict(url=client.base, token=client.hub.token))

    def open_session(root, tree=None):
        session.set_trust(root, True)
        folder = session.create(tree or root, interactive=True, web=True,
                                worktree=dict(project=root, branch='parent') if tree else None)
        monkeypatch.setenv('FREEHAND_SESSION', str(folder))
        monkeypatch.chdir(tree or root)
        return client.hub.controller(folder.name)

    try:
        yield open_session
    finally:
        client.close()


def exercise(c, run, *args, after=None, success=True):
    original, events, job = c.cwd, [], {}
    c.listeners.append(events.append)

    def turn(text, images):
        job.update(run('start', NAME, '--no-child', *args, message=''))
        assert job['phase'] == 'switch_pending' and job['sid'] == c.dir.name
        assert c.cwd == c.snaps.workdir == original and c.busy
        assert session.info(c.dir)['cwd'] == str(original)
        assert not any(e['type'] == 'worktree' for e in events)
        if after:
            after(Path(job['tree']))
        return success

    c.turn = turn
    c.busy = True
    c.work('create a checkout', [])
    assert not c.busy and events[-1]['type'] == 'idle'
    return run('status', job['id']), events


def test_no_child_switch_after_turn_preserves_conversation_and_starting_branch(main, live, run):
    tree = main.parent / 'parent'
    git(main, 'worktree', 'add', '-b', 'parent', str(tree))
    git(tree, 'commit', '--allow-empty', '-m', 'parent commit')
    c = live(main, tree)
    session.set_title(c.dir, 'Original')
    c.save_messages([dict(text='remember', time=1)])
    session._atomic_write_json(c.dir / 'merge-target.json', {'syncBack': False, 'target': 'old'})
    job, events = exercise(c, run, '--mainline', 'main')
    assert job['phase'] == 'switched' and job['base'] == git(tree, 'rev-parse', 'HEAD').strip()
    assert c.cwd == c.snaps.workdir == Path(job['tree']) and c.agent.cfg['workdir'] == job['tree']
    assert session.info(c.dir)['title'] == 'Original' and c.messages()[0]['text'] == 'remember'
    assert list(session.sessions_dir().iterdir()) == [c.dir]
    assert [e['type'] for e in events][-2:] == ['worktree', 'idle']
    assert events[-1]['state']['cwd'] == job['tree']
    assert workbench.read_json(c.dir / 'conversation-branch.json')['branch'] == NAME
    assert workbench.read_json(c.dir / 'merge-target.json') == {'syncBack': False, 'target': 'main'}
    assert git(tree, 'branch', '--show-current').strip() == 'parent'


def test_hg_switch_retains_named_branch_and_does_not_make_bookmark(repo, live, run):
    hg(repo, 'bookmark', 'stable')
    c = live(repo)
    old = {'kind': 'bookmark', 'name': 'old', 'path': str(repo)}
    session._atomic_write_json(c.dir / 'merge-target.json', {'hgRef': old, 'hg': {}})
    job, events = exercise(c, run, '--mainline', 'default')
    assert job['phase'] == 'switched' and c.cwd.name == NAME
    assert not hgflow.current(c.cwd)['bookmark']
    assert workbench.read_json(c.dir / 'conversation-branch.json')['branch'] == 'default'
    saved = workbench.read_json(c.dir / 'merge-target.json')
    assert saved['hg']['bookmark'] == 'stable' and 'hgRef' not in saved
    assert len(list(session.sessions_dir().iterdir())) == 1


@pytest.mark.parametrize('action', ['failed', 'stop', 'drift', 'write_error', 'duplicate', 'clear', 'new_choice'])
def test_switch_checks_turn_and_checkout_and_rolls_back(main, live, run, monkeypatch, action):
    c = live(main)
    prefs = c.dir / 'merge-target.json'
    session._atomic_write_json(prefs, {'target': 'prior', 'syncBack': False})

    def after(tree):
        if action == 'new_choice':
            session._atomic_write_json(prefs, {'target': 'main', 'syncBack': False})
        if action == 'stop':
            c.stopping = True
        if action == 'drift':
            git(tree, 'commit', '--allow-empty', '-m', 'changed')
        if action == 'duplicate':
            run('start', 'second', '--no-child', success=False)
            assert not git(main, 'branch', '--list', 'second')
        if action == 'write_error':
            write = session._atomic_write_json

            def fail(path, data):
                if path.name == 'conversation-branch.json':
                    raise OSError('cannot save branch')
                write(path, data)
            monkeypatch.setattr(session, '_atomic_write_json', fail)

    job, events = exercise(c, run, '--no-mainline', after=after, success=action != 'failed')
    if action in ('clear', 'duplicate'):
        assert job['phase'] == 'switched' and workbench.read_json(prefs) == {'target': '', 'syncBack': False}
    else:
        assert job['phase'] == ('switch_cancelled' if action in ('stop', 'failed') else 'switch_failed')
        assert c.cwd == c.snaps.workdir == main and session.info(c.dir)['cwd'] == str(main)
        assert workbench.read_json(c.dir / 'config.json')['workdir'] == str(main)
        expected = 'main' if action == 'new_choice' else 'prior'
        assert workbench.read_json(prefs) == {'target': expected, 'syncBack': False}
        assert events[-1]['problem'] and c.pending_checkout is None


def test_no_child_requires_a_running_web_turn(main, live, run, monkeypatch, isolated_home):
    c = live(main)
    run('start', NAME, '--no-child', success=False)
    monkeypatch.delenv('FREEHAND_SESSION')
    run('start', NAME, '--no-child', success=False)
    assert not (isolated_home / 'worktree-tasks').exists()
    assert not git(main, 'branch', '--list', NAME) and c.cwd == main


def test_queued_followup_does_not_inherit_checkout_request(main, live, run):
    c = live(main)
    job, seen = {}, []

    def turn(text, images):
        seen.append((text, c.cwd))
        if text == 'first':
            job.update(run('start', NAME, '--no-child'))
            assert c.send('queued', mode='queue') == 'queued'
        return True

    c.turn, c.busy = turn, True
    c.work('first', [])
    assert seen == [('first', main), ('queued', main)]
    assert c.cwd == main and c.pending_checkout is None
    assert run('status', job['id'])['phase'] == 'switch_cancelled'


def test_no_child_rejects_terminal_and_invalid_mainline_before_creation(main, live, run, monkeypatch, isolated_home):
    from types import SimpleNamespace
    c = live(main)
    terminal = SimpleNamespace(owner=c.dir.name, process=SimpleNamespace(poll=lambda: None))

    def turn(text, images):
        run('start', NAME, '--no-child', '--mainline', 'missing', success=False)
        with monkeypatch.context() as patch:
            patch.setitem(c.workbench.terminals, 'open', terminal)
            run('start', NAME, '--no-child', success=False)
        return True

    c.turn, c.busy = turn, True
    c.work('first', [])
    assert not (isolated_home / 'worktree-tasks').exists() and not git(main, 'branch', '--list', NAME)
