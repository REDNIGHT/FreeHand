"""Independent local services must agree on queue ownership and accepted checkout writes."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import multiprocessing
from pathlib import Path
import threading

import pytest

from fakes import call, say
from freehand import conflicts, hgflow, session, vcs, workbench
from repl_driver import wait_until
from test_server import Client
from test_workbench import create, git, post
from test_workflow import board as board_fixture, delayed_idle as delay_fixture, hg_repo as hg_fixture

board = board_fixture
delayed_idle = delay_fixture
hg_repo = hg_fixture


def serve(root, pipe):
    client = Client(root)
    try:
        pipe.send(True)
        while request := pipe.recv():
            pipe.send(client.request(*request))
    finally:
        client.close()


@contextmanager
def peer(board, *, crash=False):
    session.save_setting('session_titles', 'off')
    ctx = multiprocessing.get_context('spawn')
    parent, child = ctx.Pipe()
    process = ctx.Process(target=serve, args=(Path(board.path), child))
    process.start()
    child.close()

    def request(path, data=None):
        parent.send((path, data))
        assert parent.poll(20)
        return parent.recv()

    try:
        assert parent.poll(15) and parent.recv()
        yield request
    finally:
        if crash:
            process.kill()
        else:
            parent.send(None)
        process.join(10)
        parent.close()
        if process.is_alive():
            process.kill()
            process.join()
        assert crash or process.exitcode == 0


def test_competing_start_during_checkout_check_dispatches_once(board, monkeypatch):
    task = board.create()
    board.queue(task)
    data = dict(path=board.path, flow=board.flow)
    selected, resume = threading.Event(), threading.Event()
    check = conflicts.unresolved

    def delayed(root):
        selected.set()
        assert resume.wait(20)
        return check(root)

    monkeypatch.setattr(conflicts, 'unresolved', delayed)
    with peer(board) as request, ThreadPoolExecutor(1) as pool:
        first = pool.submit(board.client.request, board.url + '/start', data)
        try:
            assert selected.wait(10)
            lock = board.client.hub.controller(task).lock
            assert lock.acquire(blocking=False)
            lock.release()
            status, _ = request(board.url + '/start', data)
            if status == 200:
                wait_until(lambda: board.task(task)['stage'] == 'done')
        finally:
            resume.set()
        assert first.result()[0] == 200
        wait_until(lambda: not board.state()['active'])
        assert len(board.fake.requests) == 1 and status == 409
        assert board.task(task)['stage'] == 'done'


def test_peer_with_cached_tasks_respects_owner_through_handoff(board, delayed_idle):
    first, queued, done = [board.create() for _ in range(3)]
    board.post('move', id=done, stage='done')
    board.queue(first)
    data = dict(path=board.path, flow=board.flow)
    root = Path(board.path)
    with peer(board) as request:
        for sid in (queued, done):
            assert request('/api/sessions/' + sid)[0] == 200
        board.queue(queued)
        board.post('start')
        board.client.hub.controller(first).worker.join(10)
        assert board.task(first)['stage'] == 'running'
        assert request(board.url + '/refresh', data)[1]['flows'][0]['active']
        for sid in (queued, done):
            assert request(f'/api/sessions/{sid}/message', dict(text='not accepted'))[0] == 409
            assert request('/api/sessions/' + sid)[1]['state']['workflow_locked']
        assert request(board.url + '/move', dict(data, id=queued, stage='prep'))[0] == 409
        (root / 'a.txt').write_text('not staged')
        stage = dict(session=done, action='stage', paths=['a.txt'])
        assert request('/api/workbench/git', stage)[0] == 409
        assert not git(root, 'diff', '--cached', '--name-only')
        delayed_idle()
        delayed_idle()
        assert not board.state()['active'] and board.task(queued)['stage'] == 'done'
        assert request('/api/workbench/git', stage)[0] == 200
        assert not request('/api/sessions/' + queued)[1]['state']['workflow_locked']
    assert len(board.fake.requests) == 2


def test_crashed_owner_releases_claim_without_replaying_turn(board):
    first, second = board.create(), board.create()
    board.queue(first)
    board.queue(second)
    release = threading.Event()
    board.fake.script[:] = [lambda _: release.wait(20) and [say('lost')], [say('continued')], [say('next')]]
    try:
        with peer(board, crash=True) as request:
            assert request(board.url + '/start', dict(path=board.path, flow=board.flow))[0] == 200
            wait_until(lambda: board.fake.requests)
            assert board.state()['active']
            assert board.post('refresh')['flows'][0]['active']
    finally:
        release.set()
    wait_until(lambda: board.post('refresh')['flows'][0]['held'])
    assert board.task(first)['stage'] == 'stopped' and board.task(second)['stage'] == 'queued'
    assert len(board.fake.requests) == 1
    board.post('start')
    wait_until(lambda: not board.state()['active'])
    assert board.task(second)['stage'] == 'done' and len(board.fake.requests) == 3
    assert '继续执行未完成的任务' in str(board.fake.requests[1]['input'])


@pytest.mark.parametrize('board', ['git', 'hg'], indirect=True)
def test_accepted_switch_and_flow_reservation_exclude_each_other(board, monkeypatch):
    root = board.client.hub.cwd
    is_git = board.state()['vcs'] == 'git'
    original = board.state()['branch']
    if is_git:
        git(root, 'branch', 'topic')
    else:
        vcs.hg(root, 'branch', 'topic')
        vcs.hg(root, 'commit', '-m', 'topic')
        vcs.hg(root, 'update', original)
    task, other = board.create(), create(board.client)
    board.queue(task)
    entered, proceed = threading.Event(), threading.Event()
    native = workbench.git if is_git else hgflow.update

    def delayed(cwd, *args, **kwargs):
        if not is_git or args[0] == 'switch':
            entered.set()
            assert proceed.wait(20)
        return native(cwd, *args, **kwargs)

    monkeypatch.setattr(workbench if is_git else hgflow, 'git' if is_git else 'update', delayed)
    with peer(board) as request, ThreadPoolExecutor(1) as pool:
        switch = pool.submit(post, board.client, 'git', other, action='switch', branch='topic')
        try:
            assert entered.wait(10)
            assert request(board.url + '/start', dict(path=board.path, flow=board.flow))[0] == 409
            board.post('start', status=409)
            assert not board.fake.requests and board.task(task)['stage'] == 'queued'
        finally:
            proceed.set()
        assert switch.result()[0] == 200
    board.post('start', status=409)
    assert not board.fake.requests
    assert post(board.client, 'git', other, action='switch', branch=original)[0] == 200
    command = 'pwd; ' + ('git branch --show-current' if is_git else 'hg branch')
    release = threading.Event()
    tool = call('bash', 1, command=command, description='Verify the working tree and branch')
    board.fake.script[:] = [lambda _: release.wait(20) and [tool], [say('checked')]]
    try:
        board.post('start')
        wait_until(lambda: board.fake.requests)
        assert post(board.client, 'git', other, action='switch', branch='topic')[0] == 409
    finally:
        release.set()
    wait_until(lambda: not board.state()['active'], timeout=10)
    history = board.client.request('/api/sessions/' + task)[1]['history']
    output = next(e['output'] for e in history if e['type'] == 'tool')
    assert output.splitlines() == [str(root), original] and board.task(task)['stage'] == 'done'


def test_other_service_cannot_claim_an_unpublished_queue_entry(board, monkeypatch):
    extra, queued = board.create(), board.create()
    board.queue(queued)
    write = session._atomic_write_json
    data = dict(path=board.path, flow=board.flow)
    with peer(board) as request:
        def fail_order(path, value):
            if path.name == 'conversation-tree.json':
                assert board.task(extra)['stage'] == 'queued'
                assert request(board.url + '/start', data)[0] == 409
                assert request(board.url + '/move', dict(data, id=queued, stage='prep'))[0] == 409
                raise OSError('unpublished')
            write(path, value)

        with monkeypatch.context() as patch:
            patch.setattr(session, '_atomic_write_json', fail_order)
            error = board.post('move', id=extra, stage='queued', status=500)
            assert 'unpublished' in error['detail']
        assert board.task(extra)['stage'] == 'prep' and board.task(queued)['stage'] == 'queued'
        assert request(board.url + '/start', data)[0] == 200
        wait_until(lambda: board.task(queued)['stage'] == 'done')
        assert board.task(extra)['stage'] == 'prep' and len(board.fake.requests) == 1


def test_failed_task_rollback_stops_handoff(board, monkeypatch):
    first, second, extra = [board.create() for _ in range(3)]
    board.queue(first)
    board.queue(second)
    release = threading.Event()
    board.fake.script[0] = lambda _: release.wait(20) and [say('finished')]
    write = session._atomic_write_json

    def fail(path, value):
        if path.name == 'conversation-tree.json' and not value['empty_nodes'][board.flow]['flow']['held']:
            raise OSError('order failed')
        if path.name == 'waterfall.json' and path.parent.name == extra and value['stage'] == 'prep':
            raise OSError('rollback failed')
        write(path, value)

    try:
        board.post('start')
        wait_until(lambda: board.fake.requests)
        with monkeypatch.context() as patch:
            patch.setattr(session, '_atomic_write_json', fail)
            board.post('move', id=extra, stage='queued', status=500)
        assert board.state()['held'] and board.state()['problem'] == 'rollback failed'
    finally:
        release.set()
    board.client.hub.controller(first).worker.join(10)
    assert not board.state()['active'] and board.task(second)['stage'] == 'queued'
    assert len(board.fake.requests) == 1
