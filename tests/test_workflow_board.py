"""Task files, saved flow layouts and edits shared by multiple views."""
from pathlib import Path
from urllib.parse import urlencode

import pytest

from freehand import session, workflow
from repl_driver import wait_until
from test_server import Client
from test_workflow import board as fixture, delayed_idle as idle_fixture

board = fixture
delayed_idle = idle_fixture


def test_run_edit_rejects_an_older_view_after_a_manager_change(board):
    sid, manager = board.create(), board.create()
    original = board.task(sid)['run']
    board.post('pin', id=manager)
    hub = board.client.hub
    parent = hub.controller(manager)
    parent.busy = True
    parent.checkout_turn = object()
    hub.workbench.post('flow', dict(session=manager, op='config', target=sid, run='review only'))
    parent.busy = False
    board.queue(sid)
    board.post('edit', id=sid, expected_run=original, run='old plan', status=409)
    assert board.task(sid)['run'] == 'review only'
    board.post('start')
    wait_until(lambda: not board.state()['active'])
    assert len(board.fake.requests) == 1
    assert board.fake.requests[0]['input'][-1]['content'][-1]['text'].endswith('review only')


@pytest.mark.parametrize('kind', ['empty', 'answered', 'queued', 'running', 'archived'])
def test_unreadable_task_blocks_only_its_flow_across_restart(board, tmp_path, kind):
    hub = board.client.hub
    sid, tail = board.create(), board.create()
    if kind == 'answered':
        conversation = hub.controller(sid)
        conversation.send('before damage')
        conversation.worker.join(10)
        assert not conversation.busy
    elif kind in ('queued', 'running'):
        board.queue(sid)
    elif kind == 'archived':
        hub.flag(sid, 'archived', True)
    board.queue(tail)
    if kind == 'running':
        tree = hub.workflow.layout()
        rows = hub.workflow.rows(tree, board.flow)
        hub.workflow.change(tree, board.flow, rows, rows[0], 'running')
    side = board.post('add', directory='side', branch='side', **board.source)['id']
    good = board.post('create', flow=side)['id']
    other = tmp_path / 'healthy'
    other.mkdir()
    session.set_trust(other, True)
    normal = hub.create(other).dir.name
    task = session.sessions_dir() / sid / workflow.FILE
    valid = task.read_bytes()
    bad = valid[:17]
    task.write_bytes(bad)
    calls = len(board.fake.requests)
    assert board.client.request('/api/state')[0] == 200
    assert board.client.request('/api/state?tree=1')[0] == 200
    assert sid in [s['id'] for s in session.all_sessions()]
    snapshot = board.post('refresh', session=sid)
    assert snapshot['flows'][0]['problem'] and not snapshot['flows'][1]['problem']
    board.client.close()
    if kind == 'running':
        # Recovery must still reach a running task in a later lane.
        running = dict(board.task(good), stage='running')
        session._atomic_write_json(session.sessions_dir() / good / workflow.FILE, running)
    restarted = Client(Path(board.path))
    try:
        assert restarted.request('/api/state')[0] == 200
        assert restarted.request(f'/api/sessions/{normal}')[0] == 200
        path = dict(path=board.path)
        broken, healthy = restarted.request(board.url + '?' + urlencode(path))[1]['flows']
        assert broken['held'] and not broken['active']
        assert sid in broken['problem'] and workflow.FILE in broken['problem']
        assert not healthy['problem'] and healthy['rows'][0]['id'] == good
        if kind == 'running':
            assert board.task(good)['stop'] == {'reason': 'restart'}
        assert restarted.request(f'/api/sessions/{good}/flow')[0] == 200
        assert restarted.request(f'/api/sessions/{sid}/flow')[0] == 409
        assert restarted.request(board.url + '/start', dict(path, flow=board.flow))[0] == 409
        assert board.task(tail)['stage'] == 'queued' and len(board.fake.requests) == calls
        assert task.read_bytes() == bad
        task.write_bytes(valid)
        repaired = restarted.request(board.url + '/refresh', path)[1]['flows'][0]
        assert not repaired['problem'] and len(board.fake.requests) == calls
    finally:
        restarted.close()


def test_corrupt_layout_is_not_replaced_by_an_empty_board(board, isolated_home):
    sid = board.create()
    board.queue(sid)
    layout = isolated_home / 'conversation-tree.json'
    valid = layout.read_bytes()
    bad = valid + b'!'
    layout.write_bytes(bad)
    url = board.url + '?' + urlencode(dict(path=board.path))
    for _ in range(2):
        status, error = board.client.request(url)
        assert status == 409 and layout.name in error['error']
    assert board.client.request('/api/state?tree=1')[0] == 200
    board.post('start', status=409)
    assert board.client.request(f'/api/sessions/{sid}/flow')[0] == 409
    board.client.close()
    restarted = Client(Path(board.path))
    try:
        assert restarted.request('/api/state')[0] == 200
        assert restarted.request(url)[0] == 409
        assert [p.read_bytes() for p in isolated_home.glob('conversation-tree.json.corrupt-*')] == [bad]
        assert not layout.exists()
        assert board.task(sid)['stage'] == 'queued' and not board.fake.requests
        layout.write_bytes(valid)
        flow = restarted.request(url)[1]['flows'][0]
        assert flow['order'] == [sid] and not flow['active'] and not board.fake.requests
    finally:
        restarted.close()


@pytest.mark.parametrize('damage', ['truncated', 'missing'])
def test_handoff_never_passes_a_damaged_queue_head(board, delayed_idle, damage):
    running, head, tail = board.create(), board.create(), board.create()
    for sid in (running, head, tail):
        board.queue(sid)
    board.post('start')
    board.client.hub.controller(running).worker.join(10)
    task = session.sessions_dir() / head / workflow.FILE
    if damage == 'missing':
        task.unlink()
    else:
        task.write_bytes(b'{')
    delayed_idle()
    state = board.state()
    assert state['held'] and not state['active'] and head in state['problem']
    assert board.task(tail)['stage'] == 'queued' and len(board.fake.requests) == 1
    board.post('start', status=409)
