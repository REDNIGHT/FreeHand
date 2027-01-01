"""Task files, saved flow layouts and edits shared by multiple views."""
from pathlib import Path
from urllib.parse import urlencode

import pytest

from fakes import say
from freehand import session, workflow
from repl_driver import wait_until
from test_server import Client
from test_workflow import board as fixture, delayed_idle as idle_fixture, hg_repo as hg_fixture

board = fixture
hg_repo = hg_fixture
delayed_idle = idle_fixture


def test_task_counts_follow_each_checkout_without_archiving(board, monkeypatch):
    from freehand import task_panel

    side = board.post('add', directory='search', branch='search', **board.source)['id']
    root, other = [Path(flow['worktree']) / '.tasks' for flow in board.flows()]
    tasks = task_panel.Board(root)
    tasks.add([dict(title=status, status=status, progress=100) for status in task_panel.STATUSES])
    broken = tasks.directory / 'broken-00000000.json'
    broken.write_bytes(b'{')
    tasks.archive.mkdir()
    duplicate = next(tasks.directory.glob('todo-*.json'))
    (tasks.archive / duplicate.name).write_bytes(b'{}')
    before = {p: p.read_bytes() for p in tasks.directory.iterdir()}
    read = task_panel.load_task

    def active_only(path, *args, **kwargs):
        assert path.parent.name == 'active'
        return read(path, *args, **kwargs)

    monkeypatch.setattr(task_panel, 'load_task', active_only)
    assert board.post('task-counts', flows=[board.flow, side]) == {
        board.flow: {'count': 5, 'todo': None}, side: {'count': 0, 'todo': None}}
    assert not other.exists() and before == {p: p.read_bytes() for p in tasks.directory.iterdir()}
    task = task_panel.Board(other).add([dict(title='side task')])[0]
    todo = dict(id=task['id'], title=task['title'], filename=task_panel.task_name(task), priority=None)
    assert board.post('task-counts', flows=[side]) == {side: {'count': 1, 'todo': todo}}
    assert not board.fake.requests


def test_next_todo_is_stable_until_started_and_uses_the_stored_filename(board):
    from freehand import task_panel

    root = Path(board.path) / '.tasks'
    tasks = task_panel.Board(root)
    items = tasks.add([dict(title='未评级'), dict(title='需要等待', priority='P0', status='blocked'),
                       dict(title='稍后', priority='P1'), dict(title='先创建', priority='P0'),
                       dict(title='后创建', priority='P0')])
    first = items[3]
    filename = f"原任务名-{first['id'][2:10]}.json"
    (tasks.directory / tasks.names[first['id']]).rename(tasks.directory / filename)

    def summary():
        return board.post('task-counts', flows=[board.flow])[board.flow]

    expected = dict(id=first['id'], title='先创建', priority='P0', filename=filename)
    assert summary() == summary() == {'count': 5, 'todo': expected}
    for index in (3, 4, 2, 0):
        item = items[index]
        assert summary()['todo']['id'] == item['id']
        task_panel.update_task(root, item['id'], {'status': 'in_progress'}, expected=task_panel.digest(item))
    assert summary() == {'count': 5, 'todo': None}
    assert not board.fake.requests


def flow_panel(board, action, status=200, **data):
    request = dict(path=board.path, flow=board.flow, action=action) | data
    code, result = board.client.request(board.url + '/task-panel', request)
    assert code == status, result
    return result


@pytest.mark.parametrize('board', ['git', 'hg'], indirect=True)
def test_flow_task_panel_owns_its_folders_even_before_the_first_conversation(board):
    from freehand import task_panel
    from test_task_panel import endpoint
    import test_workbench as wb

    def panel(action, status=200, **data):
        return flow_panel(board, action, status, **data)

    normal = endpoint(board.client, wb.create(board.client))
    normal('bind', directory='ordinary', **normal('binding'))
    root = Path(board.path) / '.tasks'
    initial = panel('binding')
    assert initial['directories'] == [] and initial['cwd'] == board.path
    assert not root.exists() and not board.state()['rows']
    bound = panel('bind', cwd=board.path, directories=[], directory='todo；design')
    assert bound['directories'] == ['todo', 'design']
    assert normal('binding')['directories'] == ['ordinary']
    sid = board.create()
    private = endpoint(board.client, sid)
    private('binding', 409)
    private('bind', 409, **bound, directory='forbidden')
    panel('bind', 409, cwd=board.path, directories=[], directory='stale')
    panel('bind', 409, **bound, directory='../outside')
    panel('bind', **bound, directory='sources')
    assert panel('binding')['directories'] == ['sources']
    task = task_panel.Board(root).add([dict(title='查找日志')])[0]
    listed = panel('binding')['board']
    assert listed['tasks'] == [task]
    target = dict(id=task['id'], version=listed['versions'][task['id']], filename=listed['filenames'][task['id']])
    draft = panel('draft', cwd=board.path, session=sid, **target)
    assert draft['directories'] == ['sources'] and draft['status'] == 'todo'
    panel('edit', 409, cwd='/wrong', **target, item={'status': 'cancelled'})
    panel('edit', cwd=board.path, **target, item={'status': 'completed'})
    assert panel('binding')['board']['count'] == 0  # Opening the panel does not archive files.
    assert panel('refresh', cwd=board.path)['count'] == 1
    archive = panel('completed', cwd=board.path)
    panel('reopen', cwd=board.path, **dict(target, version=archive['versions'][task['id']]))
    assert panel('refresh', cwd=board.path)['tasks'][0]['status'] == 'todo'
    assert not board.fake.requests


def test_flow_panel_files_do_not_load_the_whole_conversation_tree(board, monkeypatch):
    from freehand import task_panel

    manager = board.create()
    board.post('pin', id=manager)
    task = task_panel.Board(Path(board.path) / '.tasks').add([dict(title='检查库存')])[0]
    monkeypatch.setattr(board.client.hub.workflow, 'layout', lambda: pytest.fail('unexpected full layout'))
    listing = flow_panel(board, 'binding', manager=manager)['board']
    flow_panel(board, 'edit', manager=manager, cwd=board.path, id=task['id'],
               version=listing['versions'][task['id']], item={'status': 'completed'})
    refreshed = flow_panel(board, 'refresh', manager=manager, cwd=board.path)
    assert refreshed['count'] == 1 and refreshed['tasks'] == []


def test_flow_panel_only_requires_the_first_manager_for_discovery(board):
    from freehand import task_panel
    from test_task_panel import endpoint

    outside = board.create()
    board.post('pin', id=outside)
    other = board.flow
    board.flow = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    cwd = Path(board.flows()[1]['worktree'])
    (cwd / 'plan').mkdir()
    binding = flow_panel(board, 'bind', directories=[], directory='plan', cwd=str(cwd))
    assert flow_panel(board, 'binding', flow=other)['directories'] == []
    old, manager = board.create(), board.create()
    for sid in (old, manager):
        board.post('pin', id=sid)
    task = task_panel.Board(cwd / '.tasks').add([dict(title='商品高亮', priority='P1')])[0]
    target = dict(id=task['id'], version=task_panel.digest(task), filename=task_panel.task_name(task))
    for sid in (outside, old, None):
        flow_panel(board, 'discover', 409, manager=sid, **binding)
    flow_panel(board, 'execute', 409, manager=manager, **target, **binding)
    flow_panel(board, 'arrange', 409, manager=old, **target, **binding)
    flow_panel(board, 'edit', 409, flow=other, **target, **binding, item={'title': 'wrong'})
    for sid in (outside, None):
        flow_panel(board, 'draft', 409, session=sid, **target, **binding)
    for sid in (old, manager, board.create()):
        private = endpoint(board.client, sid)
        for action in ('binding', 'refresh', 'edit', 'discover', 'draft', 'execute'):
            assert '工作流' in private(action, 409, **target, **binding)['error']
        selected = flow_panel(board, 'draft', session=sid, **target, **binding)
        assert selected == dict(id=task['id'], title=task['title'], priority='P1', filename=target['filename'],
                                status='todo', directories=['plan'])
    assert not board.fake.requests
    board.fake.script[0] = [say('{"tasks":[{"title":"补充排序"}]}')]
    sent = flow_panel(board, 'discover', manager=manager, **binding)
    assert sent['session'] == manager
    wait_until(lambda: not board.client.hub.controller(manager).busy)
    assert len(board.fake.requests) == 1
    assert task_panel.Board(cwd / '.tasks').titles() == {'商品高亮', '补充排序'}
    assert not (Path(board.path) / '.tasks').exists()
    assert not board.state()['active']


def test_last_saved_run_wins_between_manager_and_board(board):
    sid, manager = board.create(), board.create()
    board.post('pin', id=manager)
    hub = board.client.hub
    parent = hub.controller(manager)
    parent.busy = True
    parent.checkout_turn = object()
    hub.workbench.post('flow', dict(session=manager, op='config', target=sid, run='review only'))
    parent.busy = False
    board.queue(sid)
    queued = board.task(sid)
    assert queued['run'] == 'review only'
    board.post('edit', id=sid, run='check inventory')
    assert board.task(sid) == dict(queued, run='check inventory')
    board.post('start')
    wait_until(lambda: not board.state()['active'])
    assert len(board.fake.requests) == 1
    assert board.fake.requests[0]['input'][-1]['content'][-1]['text'].endswith('check inventory')


@pytest.mark.parametrize('kind', ['empty', 'answered', 'queued', 'running', 'done'])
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
    elif kind == 'done':
        board.post('move', id=sid, stage='done')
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


def damage_task(sid, damage):
    task = session.sessions_dir() / sid / workflow.FILE
    if damage == 'missing':
        task.unlink()
    else:
        task.write_bytes(b'{')
    return task


@pytest.mark.parametrize('damage', ['truncated', 'missing'])
def test_damaged_archive_does_not_block_live_tasks_or_other_archives(board, damage):
    hub = board.client.hub
    broken, healthy = board.create(), board.create()
    for sid in (broken, healthy):
        hub.flag(sid, 'archived', True)
    task = damage_task(broken, damage)
    queued = board.create()

    snapshot = board.post('refresh', session=broken)['flows'][0]
    assert not snapshot['problem'] and [r['id'] for r in snapshot['rows']] == [queued]
    assert {r['id'] for r in snapshot['archived']} == {broken, healthy}
    board.post('edit', id=healthy, run='保留执行消息')
    hub.flag(healthy, 'archived', False)
    assert board.task(healthy)['run'] == '保留执行消息'
    board.queue(queued)
    board.post('start')
    wait_until(lambda: not board.state()['active'])
    assert board.task(queued)['stage'] == 'done' and len(board.fake.requests) == 1
    assert broken in board.state()['order']

    url = f'/api/sessions/{broken}'
    for endpoint, body in [(url, None), (url + '/flow', None), (url + '/flag', dict(name='archived', on=False))]:
        status, error = board.client.request(endpoint, body)
        assert status == 409 and workflow.FILE in error['error']
    board.post('move', id=broken, stage='prep', status=409)
    assert session.info(task.parent)['archived'] and board.config(broken)['input_locked']
    if damage == 'missing':
        assert not task.exists()
    else:
        assert task.read_bytes() == b'{'


@pytest.mark.parametrize('damage', ['truncated', 'missing'])
def test_archive_damaged_during_execution_does_not_interrupt_handoff(board, delayed_idle, damage):
    archived, first, second = board.create(), board.create(), board.create()
    board.client.hub.flag(archived, 'archived', True)
    messages = ['检查排序', '检查高亮']
    for sid, run in zip((first, second), messages):
        board.post('edit', id=sid, run=run)
        board.queue(sid)
    board.post('start')
    board.client.hub.controller(first).worker.join(10)
    damage_task(archived, damage)
    delayed_idle()
    assert board.task(first)['stage'] == 'done' and board.task(second)['stage'] == 'running'
    board.client.hub.controller(second).worker.join(10)
    delayed_idle()
    state = board.state()
    assert not state['held'] and not state['problem'] and not state['active']
    assert [r['stage'] for r in state['rows']] == ['done', 'done']
    assert len(board.fake.requests) == 2
    for request, run in zip(board.fake.requests, messages):
        assert request['input'][-1]['content'][-1]['text'].endswith(run)


def test_restart_recovers_running_task_beside_a_damaged_archive(board):
    archived, running = board.create(), board.create()
    board.client.hub.flag(archived, 'archived', True)
    board.queue(running)
    board.client.close()
    state = dict(board.task(running), stage='running')
    session._atomic_write_json(session.sessions_dir() / running / workflow.FILE, state)
    damage_task(archived, 'missing')
    restarted = Client(Path(board.path))
    try:
        assert board.task(running)['stop'] == {'reason': 'restart'}
        assert restarted.request(f'/api/sessions/{archived}')[0] == 409
        assert not board.fake.requests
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
    path = session.sessions_dir() / head / workflow.FILE
    original = path.read_bytes()
    damage_task(head, damage)
    delayed_idle()
    state = board.state()
    assert state['held'] and not state['active'] and head in state['problem']
    assert board.task(tail)['stage'] == 'queued' and len(board.fake.requests) == 1
    board.post('start', status=409)
    assert board.task(running)['stage'] == 'done'
    path.write_bytes(original)
    repaired = board.post('refresh')['flows'][0]
    assert not repaired['active'] and repaired['held'] and not repaired['problem']
    board.post('start')
    assert board.task(head)['stage'] == 'running' and board.task(tail)['stage'] == 'queued'
    board.client.hub.controller(head).worker.join(10)
    assert len(board.fake.requests) == 2
    assert workflow.RESUME not in str(board.fake.requests[1]['input'])


@pytest.mark.parametrize('damage', ['truncated', 'missing'])
@pytest.mark.parametrize('refresh', [False, True])
def test_unreadable_running_task_releases_flow_and_recovers_from_reply(board, damage, refresh):
    from threading import Event
    from fakes import say

    running, head = board.create(), board.create()
    board.queue(running)
    board.queue(head)
    release = Event()
    board.fake.script[0] = lambda body: release.wait(10) and [say('已完成第一条')]
    c = board.client.hub.controller(running)
    try:
        board.post('start')
        wait_until(lambda: board.fake.requests)
        task = c.dir / workflow.FILE
        original = task.read_bytes()
        damage_task(running, damage)
    finally:
        release.set()
    c.worker.join(10)
    state = board.state()
    assert not c.busy and not state['active'] and state['held'] and running in state['problem']
    assert any(e['type'] == 'idle' and not e['state']['busy'] for e in c.buffer)
    assert board.task(head)['stage'] == 'queued' and len(board.fake.requests) == 1
    if damage == 'missing':
        assert not task.exists()
    else:
        assert task.read_bytes() == b'{'
    task.write_bytes(original)
    if refresh:
        repaired = board.post('refresh')['flows'][0]
        assert board.task(running)['stage'] == 'done' and len(board.fake.requests) == 1
        assert repaired['held'] and not repaired['active'] and not repaired['problem']
    board.post('start')
    wait_until(lambda: not board.state()['active'])
    assert board.task(running)['stage'] == board.task(head)['stage'] == 'done'
    assert len(board.fake.requests) == 2 and workflow.RESUME not in str(board.fake.requests[1]['input'])
