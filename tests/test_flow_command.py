"""Exercise the project-scoped flow CLI through the local workbench, never a real provider."""
import io
import json
import sys
import threading

import pytest

from fakes import say
from freehand import cli, daemon, session
from repl_driver import wait_until
from test_waterfall import board as board_fixture
from test_workbench import create

board = board_fixture


@pytest.fixture
def flow(board, monkeypatch, capsys):
    client = board.client
    monkeypatch.setattr(daemon, 'read_state', lambda: dict(url=client.base, token=client.hub.token))

    def run(sid, *args, text='', error=''):
        monkeypatch.setenv('FREEHAND_SESSION', str(session.sessions_dir() / sid))
        monkeypatch.setattr(sys, 'stdin', io.StringIO(text))
        status = cli.main(['flow', *args])
        out, err = capsys.readouterr()
        assert not text or text not in out + err
        if error:
            assert status == 1 and error in err and not out, (err, out)
        else:
            assert status == 0, err
            return json.loads(out)

    return run


def test_flow_queries_use_project_not_worktree_and_preserve_queue_order(board, flow, tmp_path):
    main = board.create()
    side = board.post('add', directory='docs', branch='docs', **board.source)['id']
    manager, first, second, old = (board.post('create', flow=side)['id'] for _ in range(4))
    board.post('pin', flow=side, id=manager)
    board.post('edit', flow=side, id=first, run='private instructions')
    for sid in (second, first):
        board.post('move', flow=side, id=sid, stage='queued')
    board.client.hub.flag(old, 'archived', True)
    index = flow(manager, 'list')
    assert index['project'] == board.path
    assert index['current'] == dict(id=manager, flow=side, stage='pinned')
    assert [f['id'] for f in index['flows']] == [board.flow, side]
    assert all('tasks' not in f and 'order' not in f for f in index['flows'])
    detail = flow(manager, 'show')
    assert detail['flow']['branch'] == 'docs'
    assert [(r['id'], r['stage'], r.get('position')) for r in detail['tasks']] == [
        (manager, 'pinned', None), (second, 'queued', 1), (first, 'queued', 2)]
    assert 'private instructions' not in str(detail) and 'private instructions' not in str(index)
    assert flow(main, 'show', side, '--archived')['tasks'][-1]['id'] == old
    assert flow(manager, 'show', board.flow)['tasks'][0]['id'] == main
    ordinary = create(board.client)
    assert flow(ordinary, 'list')['current']['flow'] is None
    flow(ordinary, 'show', error='Choose a flow')
    other = tmp_path / 'foreign'
    other.mkdir()
    outsider = session.create(other, interactive=True, web=True).name
    assert flow(outsider, 'list')['flows'] == []
    flow(outsider, 'show', side, error='Choose a flow')


def test_pinned_turn_can_create_send_and_queue_without_starting_the_flow(board, flow, capsys):
    sid = board.create()
    board.post('pin', id=sid)
    parent = board.client.hub.controller(sid)
    head = board.create()
    board.queue(head)

    def turn(text, images):
        created = flow(sid, 'create', '  搜索建议  ')
        task = created['id']
        assert created['stage'] == 'prep' and board.config(task)['read_only']
        child = board.client.hub.controller(task)
        assert session.info(child.dir)['title'] == '搜索建议' and not board.fake.requests
        assert flow(sid, 'send', task, text='讨论实现方案')['result'] == 'started'
        wait_until(lambda: not child.busy)
        assert '讨论实现方案' in str(board.fake.requests[0])
        assert 'flow --help' not in str(board.fake.requests[0])
        assert '讨论实现方案' not in str(flow(sid, 'show'))
        assert cli.main(['conversation', 'show', task]) == 0
        assert '讨论实现方案' in capsys.readouterr().out
        assert flow(sid, 'queue', task) == {'id': task, 'stage': 'queued'}
        assert [(r['id'], r['position']) for r in flow(sid, 'show')['tasks'] if r['stage'] == 'queued'] == [
            (head, 1), (task, 2)]
        flow(sid, 'queue', task, error='preparation')
        flow(sid, 'send', task, text='not delivered', error='Pause')
        assert not board.state()['active'] and len(board.fake.requests) == 1
        assert cli.main(['dispatch', 'start']) == 1
        assert 'read-only' in capsys.readouterr().err
        return True

    parent.turn = turn
    parent.busy = True
    parent.work('安排任务', [])
    assert parent.agent.cfg['read_only'] and board.task(sid)['stage'] == 'prep'
    assert len(board.fake.requests) == 1


def test_flow_mutations_require_live_pin_and_same_flow_target(board, flow):
    sid, task, old = (board.create() for _ in range(3))
    other = board.post('add', directory='other', branch='other', **board.source)['id']
    outside = board.post('create', flow=other)['id']
    board.client.hub.flag(old, 'archived', True)
    board.post('pin', id=sid)
    parent = board.client.hub.controller(sid)
    flow(sid, 'create', 'inactive', error='active desktop')
    parent.busy = True
    parent.checkout_turn = object()
    for target in (outside, old, sid):
        flow(sid, 'queue', target, error='in your flow')
        flow(sid, 'send', target, text='must not send', error='in your flow')
    code, _ = board.client.request('/api/workbench/flow', dict(session=sid, op='create', flow=other, title='bad'))
    assert code == 409
    flow(sid, 'send', task, error='Supply a message')
    child = board.client.hub.controller(task)
    child.busy = True
    flow(sid, 'send', task, text='do not steer', error='model is done')
    child.busy = False
    board.post('unpin', id=sid)
    assert flow(sid, 'list')['current']['stage'] == 'prep'
    flow(sid, 'create', 'not pinned', error='pinned')
    flow(sid, 'queue', task, error='pinned')
    flow(sid, 'send', task, text='not pinned either', error='pinned')
    assert not board.fake.requests and not child.waiting
    assert all(r['stage'] == 'prep' for f in board.flows() for r in f['rows'])


def test_active_flow_waits_for_a_dispatched_preparation_message(board, flow):
    sid, first = board.create(), board.create()
    board.post('pin', id=sid)
    parent = board.client.hub.controller(sid)
    parent.busy = True
    parent.checkout_turn = object()
    finish, ready = threading.Event(), threading.Event()
    board.fake.script[:] = [lambda _: finish.wait(20) and [say('first')],
                            lambda _: ready.wait(20) and [say('prepared')], [say('done')]]
    try:
        board.queue(first)
        board.post('start')
        wait_until(lambda: board.fake.requests)
        task = flow(sid, 'create', '第二项')['id']
        flow(sid, 'send', task, text='确认第二项方案')
        wait_until(lambda: len(board.fake.requests) == 2)
        flow(sid, 'queue', task)
        finish.set()
        wait_until(lambda: board.task(first)['stage'] == 'done')
        waiting = next(r for r in flow(sid, 'show')['tasks'] if r['id'] == task)
        assert waiting['stage'] == 'queued' and waiting['waiting'] and waiting['status'] == 'running'
        assert len(board.fake.requests) == 2
    finally:
        finish.set()
        ready.set()
    wait_until(lambda: not board.state()['active'])
    assert board.task(task)['stage'] == 'done' and len(board.fake.requests) == 3
