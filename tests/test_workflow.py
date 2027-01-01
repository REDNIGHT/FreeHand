"""Workflow uses real checkout and session storage, and a local scripted model."""
import json
from pathlib import Path
from queue import Queue
import threading
from urllib.parse import urlencode

import pytest

from fakes import FakeResponses, say
from freehand import conversation_tree, server, session, vcs, workflow, workbench
from repl_driver import wait_until
from test_gitflow import repo
from test_mercurial import repo as mercurial
from test_server import Client
from test_wait import with_references
from test_workbench import create

hg_repo = mercurial


class Board:
    def __init__(self, client):
        self.client = client
        self.path = str(client.hub.cwd)
        self.url = '/api/workflow/flows'
        self.flow = ''
        source = self.post('options')['worktrees'][0]
        self.source = dict(source=source['path'], identity=source['identity'], node=source['node'])
        self.flow = self.post('add', **self.source)['id']

    def post(self, action, status=200, **kw):
        if action == 'edit' and 'expected_run' not in kw:
            kw['expected_run'] = workbench.read_json(session.sessions_dir() / kw['id'] / workflow.FILE).get('run')
        code, result = self.client.request(f'{self.url}/{action}', {'path': self.path, 'flow': self.flow, **kw})
        assert code == status, result
        return result

    def flows(self):
        code, result = self.client.request(self.url + '?' + urlencode({'path': self.path}))
        assert code == 200, result
        return result['flows']

    def state(self):
        return self.client.hub.workflow.snapshot(self.path)['flows'][0]

    def create(self):
        return self.post('create')['id']

    def config(self, sid):
        return workbench.read_json(session.sessions_dir() / sid / 'config.json')

    def task(self, sid):
        return workflow.load_task(session.sessions_dir() / sid)

    def queue(self, sid):
        self.post('move', id=sid, stage='queued')


@pytest.fixture
def board(tmp_path, request):
    use_hg = getattr(request, 'param', 'git') == 'hg'
    client = Client(request.getfixturevalue('hg_repo') if use_hg else tmp_path / 'project')
    fake = FakeResponses([[say('done')], [say('next')]])
    try:
        session.save_setting('api_base', fake.url)
        session.set_trust(client.hub.cwd, True)
        if not use_hg:
            repo(client.hub.cwd)
        board = Board(client)
        board.fake = fake
        yield board
    finally:
        client.close()
        fake.close()


@pytest.fixture
def delayed_idle(board, monkeypatch):
    # The user can act after the controller has released its lock but before the flow handles idle.
    flow = board.client.hub.workflow
    idle, pending = flow.on_idle, Queue()
    monkeypatch.setattr(flow, 'on_idle', lambda *args: pending.put(args))
    return lambda: idle(*pending.get(timeout=5))


def execution_context(request):
    prompt = request['instructions']
    assert prompt.count('<flow_handoff>') == prompt.count('</flow_handoff>') == 1
    assert 'flow show' in prompt and '<flow_handoff>' not in str(request['input'])
    return json.loads(prompt.split('\n</flow_handoff>')[0].splitlines()[-1])


def test_create_board_and_flow(board):
    board.post('add', status=409, **board.source)
    other = board.post('add', directory='test-flow', branch='side', **board.source)['id']
    main, side = board.flows()
    assert 'history' not in main
    versions = board.post('versions', heads={board.flow: None, other: None})
    assert versions[board.flow]['history'][0]['message'] == 'initial'
    assert side['id'] == other and side['branch'] == 'side'
    assert Path(side['worktree']).is_dir()
    sid = board.create()
    assert board.config(sid)['read_only']
    assert board.flows()[0]['rows'][0]['id'] == sid
    assert conversation_tree.layout().parents[sid] == board.flow
    board.post('delete', flow=other)
    assert len(board.flows()) == 1 and Path(side['worktree']).is_dir()


def test_versions_are_independent_of_tasks_and_skip_unchanged_heads(board, monkeypatch):
    from test_workbench import git

    for _ in range(2):
        board.post('move', id=board.create(), stage='done')
    heads = {board.flow: board.source['node']}
    with monkeypatch.context() as patch:
        patch.setattr(workflow, 'history', lambda f: pytest.fail('unexpected history query'))
        assert board.post('versions', heads=heads) == {}
        assert len(board.flows()[0]['rows']) == 2
    git(board.path, 'commit', '--allow-empty', '-m', 'unrelated')
    commits = board.post('versions', heads=heads)[board.flow]['history']
    assert [c['message'] for c in commits] == ['unrelated', 'initial']


def test_order_and_automatic_execution(board):
    a, b = board.create(), board.create()
    assert board.state()['order'] == [a, b]
    board.queue(a)
    board.queue(b)
    board.post('move', id=b, stage='queued', anchor=a)
    board.post('edit', id=b, run='chosen')
    assert board.config(b)['read_only'] and not board.fake.requests
    assert board.state()['order'] == [b, a]
    board.post('start')
    wait_until(lambda: not board.state()['active'], timeout=5)
    assert len(board.fake.requests) == 2
    assert 'chosen' in str(board.fake.requests[0]) and workflow.RUN.splitlines()[0] in str(board.fake.requests[1])
    assert not board.config(a).get('read_only')
    assert all(r['stage'] == 'done' and 'commit' not in r for r in board.state()['rows'])


def test_automatic_handoff_reads_one_tree_and_one_task_list(board):
    from unittest.mock import patch

    a, b = board.create(), board.create()
    board.queue(a)
    board.queue(b)
    finish_a, finish_b = threading.Event(), threading.Event()
    board.fake.script[:] = [lambda body: finish_a.wait(15) and [say('A')],
                            lambda body: finish_b.wait(15) and [say('B')]]
    flow = board.client.hub.workflow
    try:
        board.post('start')
        wait_until(lambda: len(board.fake.requests) == 1)
        # Measure only the handoff. Asking the board for a snapshot would itself read the tree.
        with (patch.object(conversation_tree, 'layout', wraps=conversation_tree.layout) as tree,
              patch.object(flow, 'rows', wraps=flow.rows) as rows,
              patch.object(session, 'all_sessions', wraps=session.all_sessions) as full_scan):
            finish_a.set()
            board.client.hub.controller(a).worker.join(timeout=5)
            assert board.task(a)['stage'] == 'done' and board.task(b)['stage'] == 'running'
            wait_until(lambda: len(board.fake.requests) == 2)
            full_scan.assert_not_called()
            assert (tree.call_count, rows.call_count) == (1, 1)
        assert board.state()['order'] == [b, a]
    finally:
        finish_a.set()
        finish_b.set()
    board.client.hub.controller(b).worker.join(timeout=5)
    assert not board.state()['active']
    assert board.state()['order'] == [a, b]


def test_queue_change_preserves_concurrent_tree_rename(board, monkeypatch):
    sid = board.create()
    flow = board.client.hub.workflow
    save = flow.write_task

    def save_and_rename(controller, state):
        save(controller, state)
        tree = conversation_tree.layout()
        conversation_tree.layout(node=dict(action='rename', id=board.flow, project=board.path,
                                           title='Renamed', revision=tree.revision))

    monkeypatch.setattr(flow, 'write_task', save_and_rename)
    board.queue(sid)
    state = board.state()
    assert state['title'] == 'Renamed' and state['rows'][0]['stage'] == 'queued'


def test_pinned_conversations_chat_but_do_not_enter_the_queue(board):
    first, second, queued = [board.create() for _ in range(3)]
    other = board.post('add', directory='other', branch='other', **board.source)['id']
    board.queue(queued)
    board.post('pin', id=queued, status=409)
    board.post('pin', flow=other, id=first, status=409)
    order = board.state()['order']
    board.post('pin', id=first)
    board.post('pin', id=second)
    board.post('pin', id=first)
    expected = [(second, 'pinned'), (first, 'pinned'), (queued, 'queued')]
    main_flow, side_flow = board.flows()
    assert [(r['id'], r['stage']) for r in main_flow['rows']] == expected
    assert side_flow['rows'] == [] and main_flow['order'] == order
    restarted = workflow.Workflow(board.client.hub)
    try:
        assert [(r['id'], r['stage']) for r in restarted.snapshot(board.path)['flows'][0]['rows']] == expected
    finally:
        restarted.close()
    assert board.client.request(f'/api/sessions/{first}/flow')[1]['stage'] == 'pinned'
    assert board.client.request(f'/api/sessions/{queued}/flow')[1]['position'] == 1
    board.post('move', id=first, stage='queued', status=409)
    board.post('move', id=second, stage='done', status=409)
    board.post('edit', id=second, run='do not schedule', status=409)
    c = board.client.hub.controller(first)
    c.send('Plan the next task')
    wait_until(lambda: not c.busy)
    board.post('start')
    wait_until(lambda: not board.state()['active'])
    assert [(r['id'], r['stage']) for r in board.state()['rows']] == [*expected[:2], (queued, 'done')]
    assert len(board.fake.requests) == 2
    assert 'Plan the next task' in str(board.fake.requests[0])
    assert workflow.RUN.splitlines()[0] in str(board.fake.requests[1])
    board.post('unpin', id=first)
    assert board.client.request(f'/api/sessions/{first}/flow')[1]['stage'] == 'prep'
    board.queue(first)
    assert board.task(first)['stage'] == 'queued'


def test_only_flow_pins_can_wait_but_any_task_can_be_a_target(board):
    from freehand.commands import wait

    hub = board.client.hub
    sid, target = board.create(), hub.controller(board.create())
    sender = hub.controller(sid)
    ordinary = hub.create(Path(board.path))
    message = with_references('/WAIT check result ', target)
    url = f'/api/sessions/{sid}/message'
    hub.flag(sid, 'pinned', True)  # A sidebar pin is not a workflow pin.
    assert wait.COMMAND not in hub.commands(sender.cwd, sender)
    code, error = board.client.request(url, message)
    assert code == 409 and '置顶' in error['error']
    board.post('pin', id=sid)
    assert wait.COMMAND in hub.commands(sender.cwd, sender)
    target.busy = True
    try:
        for c in (sender, ordinary):
            assert board.client.request(f'/api/sessions/{c.dir.name}/message', message) == (200, {'result': 'queued'})
        board.post('unpin', id=sid, status=409)
        assert board.state()['rows'][0]['stage'] == 'pinned'
        for c in (sender, ordinary):
            entry = c.wait_message.entry
            assert board.client.request(f'/api/sessions/{c.dir.name}/unqueue', {'queue_id': entry['id']})[0] == 200
    finally:
        target.busy = False
    board.post('unpin', id=sid)
    assert board.client.request(url, message)[0] == 409
    assert not sender.wait_message and not board.fake.requests


@pytest.mark.parametrize('text', ['/DISPATCH run', '/worktree -s next', '先 /review 再 /dispatch run',
                                  '检查后 /worktree next'])
def test_workflow_task_rejects_builtin_delegation_before_sending(board, text):
    sid = board.create()
    board.post('move', id=sid, stage='done')
    code, error = board.client.request(f'/api/sessions/{sid}/message', dict(text=text))
    assert code == 409 and '置顶' in error['error']
    assert not board.fake.requests and not board.client.hub.controller(sid).busy


def test_workflow_task_cannot_open_a_dispatch_from_a_writable_turn(board, monkeypatch):
    sid = board.create()
    board.post('move', id=sid, stage='done')
    c = board.client.hub.controller(sid)
    monkeypatch.setattr(c, 'busy', True)
    monkeypatch.setattr(c, 'checkout_turn', object())
    code, error = board.client.request('/api/workbench/dispatch', dict(session=sid, op='start'))
    assert code == 409 and '置顶' in error['error'] and not c.dispatches


def test_workflow_restriction_only_applies_to_builtin_commands(board, isolated_home):
    sid = board.create()
    folder = isolated_home / 'commands'
    folder.mkdir(exist_ok=True)
    (folder / 'dispatch.md').write_text('Personal: $ARGUMENTS')
    result = board.client.request(f'/api/sessions/{sid}/message', dict(text='/dispatch show `/worktree`'))
    assert result == (200, {'result': 'started'})
    wait_until(lambda: not board.client.hub.controller(sid).busy)
    assert 'Personal: show `/worktree`' in str(board.fake.requests[0]['input'])


def test_workflow_unpin_pauses_schedule_and_blocks_manual_and_automatic_wakes(board):
    scheduler = board.client.hub.scheduler
    sid = board.create()
    data = dict(session=sid, prompt='检查', kind='delay', interval=300, confirm='conversation')
    board.client.hub.flag(sid, 'pinned', True)
    with pytest.raises(ValueError, match='置顶'):
        scheduler.api('save', data)
    board.post('pin', id=sid)
    plan = scheduler.api('save', data)['plan']
    board.post('unpin', id=sid)
    paused = scheduler.store.get(sid)
    assert paused['state'] == 'paused' and not paused['due'] and paused['spec'] == plan['spec']
    for action in ('run', 'save'):
        with pytest.raises(ValueError, match='置顶'):
            scheduler.api(action, dict(data, revision=paused['revision']))
    board.post('pin', id=sid)
    assert scheduler.store.get(sid)['state'] == 'paused'
    board.post('unpin', id=sid)
    # A plan saved before the restriction still has to pass the dispatch-time check.
    scheduler.store.change(sid, 'run', scheduler.store.get(sid)['revision'])
    scheduler.tick()
    assert scheduler.store.get(sid)['state'] == 'paused' and not board.fake.requests


def test_archiving_and_deleting_clear_flow_pins(board):
    archived, deleted = board.create(), board.create()
    for sid in (archived, deleted):
        board.post('pin', id=sid)
    board.client.hub.flag(archived, 'archived', True)
    code, _ = board.client.request(f'/api/sessions/{deleted}/delete', {})
    assert code == 200 and not board.state()['rows']
    assert [r['id'] for r in board.state()['archived']] == [archived]
    board.post('pin', id=archived, status=409)
    board.client.hub.flag(archived, 'archived', False)
    restore_from_trash(board, deleted)
    assert [(r['id'], r['stage']) for r in board.state()['rows']] == [(archived, 'prep'), (deleted, 'prep')]


def restore_from_trash(board, sid, status=200):
    code, result = board.client.request('/api/workbench/restore', {'id': sid})
    assert code == status, result
    return result


@pytest.mark.parametrize('next_task', [False, True])
def test_delete_completed_task_before_idle_notification(board, next_task, delayed_idle):
    hub = board.client.hub
    sid = board.create()
    board.queue(sid)
    if next_task:
        second = board.create()
        board.queue(second)
    board.post('start')
    c = hub.controller(sid)
    wait_until(lambda: not c.busy and (c._last_snap is None or c._last_snap.is_set()))
    assert board.task(sid)['stage'] == 'running'
    assert board.client.request(f'/api/sessions/{sid}/delete', {})[0] == 200
    state = board.state()
    assert state['active'] is next_task and not state['held'] and not state['problem']
    assert len(board.fake.requests) == 1 and not c.dir.exists()
    delayed_idle()
    if next_task:
        wait_until(lambda: not hub.controller(second).busy)
        assert board.task(second)['stage'] == 'running' and len(board.fake.requests) == 2
        delayed_idle()
    state = board.state()
    assert not state['active'] and not state['problem'] and not state['held']


def test_restore_deleted_queue_member_never_requeues_or_reorders(board):
    a, b, c = [board.create() for _ in range(3)]
    for sid, title in zip((a, b, c), 'ABC'):
        board.post('edit', id=sid, run=title)
        board.queue(sid)
    hub = board.client.hub
    workflow.queue_reply(hub.controller(b), pending=True)
    hub.remove(b)
    restore_from_trash(board, b)
    assert board.task(b) == dict(stage='prep', run='B', queued_at=None)
    assert board.config(b)['read_only'] and not hub.controller(b).state()['workflow_locked']
    assert [r['id'] for r in board.state()['rows'] if r['stage'] == 'queued'] == [a, c]
    board.post('start')
    wait_until(lambda: not board.state()['active'])
    assert [r['input'][-1]['content'][-1]['text'].splitlines()[-1] for r in board.fake.requests] == ['A', 'C']


def test_restore_after_flow_removal_opens_ordinary_conversation(board):
    sid = board.create()
    board.post('edit', id=sid, run='保存执行消息')
    board.queue(sid)
    board.client.hub.remove(sid)
    board.post('delete')
    board.post('add', **board.source)
    restore_from_trash(board, sid)
    assert board.client.request(f'/api/sessions/{sid}')[0] == 200
    assert board.task(sid) is None and not board.state()['rows']
    assert conversation_tree.layout().parents[sid] == ''
    info = session.info(session.sessions_dir() / sid)
    assert not info.get('tree_parent') and info['waterfall_run'] == '保存执行消息'
    assert not board.client.hub.controller(sid).state()['workflow_locked'] and not board.fake.requests


def test_restore_after_flow_switch_follows_binding_before_requeue(board, tmp_path):
    from freehand import conversation_branch

    sid = board.create()
    folder = session.sessions_dir() / sid
    board.post('edit', id=sid, run='只运行一次')
    board.queue(sid)
    board.client.hub.remove(sid)
    target = tmp_path / 'next'
    board.post('switch', **switch_target(board, target))
    restore_from_trash(board, sid)
    assert session.info(folder)['cwd'] == board.config(sid)['workdir'] == str(target)
    assert conversation_branch.assigned(folder, target) == 'next'
    assert session.info(folder)['worktree']['branch'] == 'next'
    assert board.task(sid) == dict(stage='prep', queued_at=None, run='只运行一次')
    assert board.config(sid)['read_only'] and not board.fake.requests
    board.queue(sid)
    board.post('start')
    wait_until(lambda: not board.state()['active'])
    assert board.task(sid)['stage'] == 'done' and len(board.fake.requests) == 1


@pytest.mark.parametrize('failure', ['missing', 'branch', 'move'])
def test_failed_restore_after_switch_keeps_original_in_trash(board, tmp_path, monkeypatch, failure):
    from test_workbench import git

    sid = board.create()
    board.queue(sid)
    board.client.hub.remove(sid)
    target = tmp_path / 'next'
    board.post('switch', **switch_target(board, target))
    trash = session.sessions_dir().parent / 'trash' / sid
    original = {p: p.read_bytes() for p in trash.glob('*.json')}
    if failure == 'move':
        def fail(*args):
            raise OSError('restore failed')

        monkeypatch.setattr(workflow.shutil, 'move', fail)
        with pytest.raises(OSError, match='restore failed'):
            board.client.hub.workbench.post('restore', dict(id=sid))
    elif failure == 'branch':
        git(target, 'switch', '-c', 'changed')
        assert '分支不一致' in restore_from_trash(board, sid, 409)['error']
    else:
        git(board.path, 'worktree', 'remove', str(target))
        assert restore_from_trash(board, sid, 409)['error']
        assert not target.exists()
    assert not (session.sessions_dir() / sid).exists()
    assert all(p.read_bytes() == data for p, data in original.items())
    assert not board.fake.requests


@pytest.mark.parametrize('action', ['pause', 'refresh', 'restart'])
def test_completed_turn_before_idle_notification_never_resumes(board, action, delayed_idle):
    hub = board.client.hub
    a, b = board.create(), board.create()
    session.set_title(hub.controller(a).dir, '第一项')
    board.queue(a)
    board.queue(b)
    board.post('edit', id=b, run='execute B')
    board.post('start')
    wait_until(lambda: not hub.controller(a).busy)
    assert board.task(a)['stage'] == 'running'
    board.post('edit', id=a, run='next time only')
    if action == 'restart':
        board.client.close()
        board.client = Client(Path(board.path))
    else:
        board.post(action)
    state = board.state()
    assert board.task(a) == dict(stage='done', queued_at=None, run='next time only')
    assert board.task(b)['stage'] == 'queued' and len(board.fake.requests) == 1
    if action == 'refresh':
        assert state['active'] and not state['held']
        board.post('refresh')
        assert len(board.fake.requests) == 1
        delayed_idle()
    else:
        assert state['held'] and not state['active']
        board.post('start')
        delayed_idle()  # A late notice from A must not consume B's result or redispatch it.
    wait_until(lambda: len(board.fake.requests) == 2 and not board.client.hub.controller(b).busy)
    assert board.fake.requests[1]['input'][-1]['content'][-1]['text'].endswith('execute B')
    assert execution_context(board.fake.requests[1])['previous'] == dict(id=a, title='第一项', reply='done')


def test_pause_after_final_reply_does_not_leave_a_stopped_task(board, delayed_idle):
    hub = board.client.hub
    a = board.create()
    board.queue(a)
    board.post('start')
    wait_until(lambda: not hub.controller(a).busy)
    board.post('pause')
    delayed_idle()
    state = board.state()
    assert board.task(a)['stage'] == 'done' and not state['held'] and not state['active']
    assert not hub.controller(a).state()['workflow_locked']
    board.post('start')
    assert len(board.fake.requests) == 1


@pytest.mark.parametrize('status,reason', [('error', 'failed'), ('interrupted', 'interrupted')])
def test_pause_after_unsuccessful_turn_preserves_cause(board, monkeypatch, status, reason, delayed_idle):
    hub = board.client.hub
    sid = board.create()
    c = hub.controller(sid)

    def failed(*args):
        c.emit(dict(type='turn_end', status=status, summary='original reason'))
        return False

    monkeypatch.setattr(c, 'turn', failed)
    board.queue(sid)
    board.post('start')
    wait_until(lambda: not c.busy)
    board.post('pause')
    delayed_idle()
    assert board.state()['held'] and board.task(sid)['stop'] == dict(reason=reason, detail='original reason')


@pytest.mark.parametrize('outcome', ['replied', 'interrupted', 'error', None])
def test_restart_defers_recovery_until_the_running_task_is_released(board, outcome):
    a, b = board.create(), board.create()
    board.queue(a)
    board.queue(b)
    hub = board.client.hub
    flow, c = hub.workflow, hub.controller(a)
    tree = flow.layout()
    rows = flow.rows(tree, board.flow)
    flow.change(tree, board.flow, rows, rows[0], 'running')
    board.client.close()
    with c.session_lock():
        board.client = Client(Path(board.path))
        assert board.state()['watching'] and not board.state()['active']
        board.post('start', status=409)
        if outcome:
            c.emit(dict(type='turn_end', status=outcome, summary='原回合结果'))
    wait_until(lambda: board.task(a)['stage'] != 'running', timeout=5)
    state = board.state()
    assert state['held'] and not state['active'] and not board.fake.requests
    assert board.task(b)['stage'] == 'queued'
    if outcome == 'replied':
        assert board.task(a)['stage'] == 'done'
    else:
        reason = {'error': 'failed', 'interrupted': 'interrupted', None: 'restart'}[outcome]
        assert board.task(a)['stage'] == 'stopped' and board.task(a)['stop']['reason'] == reason


def test_short_external_lock_after_reply_preserves_execution_result(board, delayed_idle):
    a, b = board.create(), board.create()
    board.queue(a)
    board.queue(b)
    board.post('edit', id=b, run='second task')
    board.post('start')
    c = board.client.hub.controller(a)
    c.worker.join(5)
    assert c.last_turn['status'] == 'replied'
    with c.session_lock():
        delayed_idle()
        assert c.elsewhere and board.task(b)['stage'] == 'queued'
    delayed_idle()  # The controller's external notification clears its in-memory last turn.
    assert board.task(a)['stage'] == 'done'
    delayed_idle()
    assert board.task(b)['stage'] == 'done' and not board.state()['active']
    assert len(board.fake.requests) == 2 and 'second task' in str(board.fake.requests[-1]['input'])


def test_restart_does_not_reuse_a_previous_reply(board):
    hub = board.client.hub
    sid = board.create()
    c = hub.controller(sid)
    c.send('previous chat')
    wait_until(lambda: not c.busy)
    board.queue(sid)
    # The new dispatch is persisted, but its own reply was never recorded.
    tree = hub.workflow.layout()
    rows = hub.workflow.rows(tree, board.flow)
    hub.workflow.change(tree, board.flow, rows, rows[0], 'running')
    board.client.close()
    board.client = Client(Path(board.path))
    assert board.task(sid)['stop'] == {'reason': 'restart'} and board.state()['held']
    assert len(board.fake.requests) == 1


def test_pause_and_manual_turn(board):
    release = threading.Event()
    board.fake.script[0] = lambda body: release.wait(5) and [say('slow')]
    a, b = board.create(), board.create()
    board.queue(a)
    board.queue(b)
    try:
        board.post('start')
        wait_until(lambda: board.fake.requests)
        board.post('pause')
        assert board.state()['held']
    finally:
        release.set()
    c = board.client.hub.controller(a)
    wait_until(lambda: not c.busy and board.task(a)['stage'] == 'stopped')
    assert board.task(a)['stop']['reason'] == 'paused'
    for sid, other in [(a, b), (b, a)]:
        message = with_references('/wait ask later ', board.client.hub.controller(other))
        code, error = board.client.request(f'/api/sessions/{sid}/message', message)
        assert code == 409 and '置顶' in error['error']
    assert execution_context(board.fake.requests[0])['next']['id'] == b
    session.set_title(board.client.hub.controller(b).dir, '更新后的任务名')
    board.post('edit', id=a, run='下一次排队的执行消息')
    c.send('manual')
    wait_until(lambda: not c.busy)
    assert board.state()['held'] and len(board.fake.requests) == 2
    assert '<flow_handoff>' not in board.fake.requests[1]['instructions']
    board.post('start')
    wait_until(lambda: not board.state()['active'])
    assert [r['stage'] for r in board.state()['rows']] == ['done', 'done']
    assert len(board.fake.requests) == 4
    assert board.fake.requests[2]['input'][-1]['content'][-1]['text'] == '继续执行未完成的任务'
    assert execution_context(board.fake.requests[2])['next'] == dict(id=b, title='更新后的任务名')
    assert board.task(a)['run'] == '下一次排队的执行消息'
    assert board.fake.requests[3]['input'][-1]['content'][-1]['text'].endswith(workflow.RUN)
    board.queue(a)
    board.post('start')
    wait_until(lambda: not board.state()['active'])
    assert board.fake.requests[4]['input'][-1]['content'][-1]['text'] == '下一次排队的执行消息'


@pytest.mark.parametrize('mode', ['steer', 'queue'])
def test_busy_flow_task_cannot_accept_a_followup_before_moving(board, mode):
    sid, other = board.create(), board.create()
    c = board.client.hub.controller(sid)
    board.post('move', id=sid, stage='done')
    release = threading.Event()
    board.fake.script[0] = lambda body: release.wait(12) and [say('done')]
    url = f'/api/sessions/{sid}'
    try:
        c.send('write')
        wait_until(lambda: board.fake.requests)
        assert board.client.request(url + '/message', {'text': 'follow up', 'mode': mode})[0] == 409
        assert not c.state()['queued'] and not c.deferred
        request = with_references('/wait ask later ', board.client.hub.controller(other))
        assert board.client.request(url + '/message', request)[0] == 409
        assert not c.wait_message
        board.post('move', id=sid, stage='prep')
        board.queue(sid)
    finally:
        release.set()
    c.worker.join(timeout=5)
    assert not c.busy and board.config(sid)['read_only']
    assert len(board.fake.requests) == 1 and board.task(sid)['stage'] == 'queued'


def test_busy_task_can_only_run_shell_commands_without_sharing(board):
    sid = board.create()
    c = board.client.hub.controller(sid)
    release = threading.Event()
    board.fake.script[0] = lambda body: release.wait(12) and [say('done')]
    url = f'/api/sessions/{sid}/shell'
    try:
        c.send('prepare')
        wait_until(lambda: board.fake.requests)
        assert board.client.request(url, {'command': 'echo hello'})[0] == 409
        code, result = board.client.request(url, {'command': 'echo hello', 'share': False})
        assert code == 200 and not result['shared']
    finally:
        release.set()
    wait_until(lambda: not c.busy)
    assert len(board.fake.requests) == 1


def test_busy_can_queue_but_cannot_start(board):
    release = threading.Event()
    board.fake.script[0] = lambda body: release.wait(10) and [say('ready')]
    sid = board.create()
    c = board.client.hub.controller(sid)
    try:
        c.send('manual')
        wait_until(lambda: board.fake.requests)
        board.queue(sid)
        board.post('start', status=409)
        assert board.task(sid)['stage'] == c.state()['workflow_stage'] == 'queued'
        board.post('edit', id=sid, run='edited while busy')
        saved = board.task(sid)
        assert saved.pop('awaiting_reply')
        assert saved['queued_at'] and saved['run'] == 'edited while busy'
        assert board.state()['rows'][0]['stage'] == 'queued'
        assert c.state()['workflow_locked']
        assert board.client.request(f'/api/sessions/{sid}/message', {'text': 'no'})[0] == 409
    finally:
        release.set()
    wait_until(lambda: not c.busy and board.task(sid)['stage'] == 'queued', timeout=5)
    assert len(board.fake.requests) == 1 and not board.state()['active'] and board.task(sid) == saved
    board.post('move', id=sid, stage='done')
    board.post('move', id=sid, stage='prep')
    assert board.config(sid)['read_only']
    board.post('move', id=sid, stage='running', status=400)


@pytest.mark.parametrize('board', ['git', 'hg'], indirect=True)
def test_interrupted_queue_preserves_dcb_until_d_gets_a_successful_reply(board):
    a, d, c, b = [board.create() for _ in range(4)]
    controller = board.client.hub.controller(d)
    session.set_title(controller.dir, 'D')
    release = threading.Event()
    board.fake.script[0] = lambda body: release.wait(10) and [say('interrupted')]
    try:
        controller.send('prepare D')
        wait_until(lambda: board.fake.requests)
        for sid, title in ((a, 'A'), (d, 'D'), (c, 'C'), (b, 'B')):
            board.post('edit', id=sid, run='run ' + title)
            board.queue(sid)
        queued_at = board.task(d)['queued_at']
        controller.interrupt()
    finally:
        release.set()
    wait_until(lambda: not controller.busy)
    assert not board.state()['held']
    assert [r['id'] for r in board.state()['rows']] == [a, d, c, b]
    assert board.client.hub.workflow.task_info(d)['blocked']
    board.post('start')
    wait_until(lambda: not board.state()['active'])
    assert board.state()['held'] and board.task(a)['stage'] == 'done'
    assert len(board.fake.requests) == 2
    assert not controller.state()['workflow_locked']
    board.post('edit', id=d, run='run edited D')
    assert 'D' in board.post('start', status=409)['error']
    assert [r['id'] for r in board.state()['rows'] if r['stage'] == 'queued'] == [d, c, b]
    assert board.task(d)['queued_at'] == queued_at and len(board.fake.requests) == 2
    controller.send('resolve D')
    wait_until(lambda: not controller.busy)
    assert not board.client.hub.workflow.task_info(d).get('blocked')
    assert board.state()['held'] and len(board.fake.requests) == 3
    board.post('start')
    wait_until(lambda: not board.state()['active'])
    sent = [r['input'][-1]['content'][-1]['text'].splitlines()[-1] for r in board.fake.requests[3:]]
    assert sent == ['run edited D', 'run C', 'run B']


def test_queue_waits_for_d_then_only_user_reordering_can_advance_c(board, monkeypatch):
    from test_workbench import post

    a, d, c, b = [board.create() for _ in range(4)]
    controller = board.client.hub.controller(d)
    finish_a, finish_d = threading.Event(), threading.Event()
    board.fake.script[0] = lambda body: finish_a.wait(15) and [say('first')]

    def fail_turn(*args):
        finish_d.wait(15)
        controller.emit(dict(type='turn_end', status='error', summary='service unavailable'))
        return False

    monkeypatch.setattr(controller, 'turn', fail_turn)
    board.queue(a)
    try:
        board.post('start')
        wait_until(lambda: board.fake.requests)
        controller.send('prepare D')
        for sid in (d, c, b):
            board.queue(sid)
        finish_a.set()
        wait_until(lambda: board.task(a)['stage'] == 'done')
        assert board.state()['active'] and controller.busy
        code, result = post(board.client, 'git', a, action='commit', message='should not run')
        assert code == 409 and '工作流' in result['error']
    finally:
        finish_a.set()
        finish_d.set()
    wait_until(lambda: not board.state()['active'])
    assert board.state()['held'] and len(board.fake.requests) == 1
    assert [r['id'] for r in board.state()['rows'] if r['stage'] == 'queued'] == [d, c, b]
    board.post('move', id=c, stage='queued', anchor=d)
    board.post('start')
    wait_until(lambda: not board.state()['active'])
    assert board.task(c)['stage'] == 'done' and len(board.fake.requests) == 2
    assert [r['id'] for r in board.state()['rows'] if r['stage'] == 'queued'] == [d, b]
    assert board.state()['held'] and board.client.hub.workflow.task_info(d)['blocked']


@pytest.mark.parametrize('change', ['reorder', 'cancel'])
def test_changed_queue_head_runs_before_old_head_replies(board, change):
    a, d, c = [board.create() for _ in range(3)]
    controller = board.client.hub.controller(d)
    finish_a, finish_d, finish_c = threading.Event(), threading.Event(), threading.Event()
    board.fake.script[:] = [lambda body: finish_a.wait(15) and [say('A')],
                            lambda body: finish_d.wait(15) and [say('manual D')],
                            lambda body: finish_c.wait(15) and [say('C')]]
    board.queue(a)
    try:
        board.post('start')
        wait_until(lambda: board.fake.requests)
        controller.send('prepare D')
        wait_until(lambda: len(board.fake.requests) == 2)
        board.queue(d)
        board.queue(c)
        finish_a.set()
        wait_until(lambda: board.task(a)['stage'] == 'done')
        assert board.state()['active'] and board.task(c)['stage'] == 'queued'
        assert board.client.hub.controller(a).state()['workflow_locked']
        assert [r['id'] for r in board.state()['rows'] if r.get('waiting')] == [d]
        if change == 'reorder':
            board.post('move', id=c, stage='queued', anchor=d)
        else:
            assert board.client.request(f'/api/sessions/{d}/flag', dict(name='archived', on=True))[0] == 409
            assert [r['id'] for r in board.state()['rows'] if r.get('waiting')] == [d]
            board.post('move', id=d, stage='prep')
        assert board.task(c)['stage'] == 'running'
        wait_until(lambda: len(board.fake.requests) == 3)
        context = execution_context(board.fake.requests[2])
        assert context['previous']['id'] == a and context['previous']['reply'] == 'A'
        assert context.get('next', {}).get('id') == (d if change == 'reorder' else None)
        assert controller.busy
        assert not any(r.get('waiting') for r in board.state()['rows'])
        finish_d.set()
        wait_until(lambda: not controller.busy)
        assert board.task(c)['stage'] == 'running'
    finally:
        finish_a.set()
        finish_d.set()
        finish_c.set()
    wait_until(lambda: not board.state()['active'])
    assert board.task(c)['stage'] == 'done'
    assert board.task(d)['stage'] == ('done' if change == 'reorder' else 'prep')
    assert len(board.fake.requests) == (4 if change == 'reorder' else 3)


def test_busy_external_head_resumes_on_release_even_without_new_journal_entries(board):
    a, b = board.create(), board.create()
    board.queue(a)
    board.queue(b)
    controller = board.client.hub.controller(b)
    release = threading.Event()
    board.fake.script[0] = lambda body: release.wait(15) and [say('A')]
    try:
        board.post('start')
        wait_until(lambda: board.fake.requests)
        with controller.session_lock():
            release.set()
            wait_until(lambda: board.task(a)['stage'] == 'done')
            assert board.state()['active'] and board.task(b)['stage'] == 'queued'
            assert controller.elsewhere
    finally:
        release.set()
    wait_until(lambda: not board.state()['active'])
    assert board.task(b)['stage'] == 'done' and len(board.fake.requests) == 2


def test_resume_without_another_queued_task(board):
    sid = board.create()
    board.queue(sid)
    c = board.client.hub.controller(sid)
    release = threading.Event()
    board.fake.script[0] = lambda body: release.wait(10) and [say('interrupted')]
    try:
        board.post('start')
        wait_until(lambda: board.fake.requests)
        assert board.client.request(f'/api/sessions/{sid}/message', {'text': 'no'})[0] == 409
        board.post('pause')
        release.set()
        wait_until(lambda: not c.busy)
        assert not c.state()['workflow_locked']
        board.post('start')
    finally:
        release.set()
    wait_until(lambda: not c.busy and not board.state()['active'])
    assert board.task(sid)['stage'] == 'done' and workflow.RESUME in str(board.fake.requests[-1])


@pytest.mark.parametrize('interrupt', [False, True])
def test_resume_follows_the_current_manual_turn_without_resending(board, interrupt):
    a, b = board.create(), board.create()
    board.queue(a)
    board.queue(b)
    controller = board.client.hub.controller(a)
    first, manual = threading.Event(), threading.Event()
    board.fake.script[:] = [lambda body: first.wait(15) and [say('first')],
                            lambda body: manual.wait(15) and [say('manual')], [say('next')]]
    try:
        board.post('start')
        wait_until(lambda: board.fake.requests)
        board.post('pause')
        first.set()
        wait_until(lambda: not controller.busy)
        controller.send('按新的方案处理')
        wait_until(lambda: len(board.fake.requests) == 2)
        assert '<flow_handoff>' not in board.fake.requests[1]['instructions']
        board.post('start')
        assert board.task(a)['stage'] == 'running' and board.task(b)['stage'] == 'queued'
        assert controller.state()['workflow_locked'] and not controller.waiting
        board.post('edit', id=a, run='下次执行')
        board.post('move', id=a, stage='prep', status=409)
        assert board.state()['active'] and not board.state()['held']
        if interrupt:
            controller.interrupt()
    finally:
        first.set()
        manual.set()
    wait_until(lambda: not board.state()['active'])
    assert board.task(a)['run'] == '下次执行'
    if interrupt:
        assert board.state()['held'] and board.task(a)['stop']['reason'] == 'interrupted'
        assert board.task(b)['stage'] == 'queued' and len(board.fake.requests) == 2
    else:
        assert all(row['stage'] == 'done' for row in board.state()['rows'])
        assert len(board.fake.requests) == 3
        assert board.fake.requests[2]['input'][-1]['content'][-1]['text'].endswith(workflow.RUN)


def test_resume_rejects_stopping_and_recognizes_a_reply_just_before_idle(board, monkeypatch):
    a = board.create()
    board.queue(a)
    c = board.client.hub.controller(a)
    stopped, replied, idle = threading.Event(), threading.Event(), threading.Event()

    def turn(text, images):
        if text == workflow.RUN:
            stopped.wait(10)
            return False
        c.emit({'type': 'turn_end', 'status': 'replied'})
        replied.set()
        idle.wait(10)
        return True

    monkeypatch.setattr(c, 'turn', turn)
    try:
        board.post('start')
        board.post('pause')
        assert '停止' in board.post('start', status=409)['error']
        assert board.state()['held'] and not board.state()['active']
        stopped.set()
        wait_until(lambda: not c.busy)
        c.send('manual')
        assert replied.wait(5)
        board.post('start')
        assert board.task(a)['stage'] == 'running' and not c.waiting
    finally:
        stopped.set()
        idle.set()
    wait_until(lambda: not board.state()['active'])
    assert board.task(a)['stage'] == 'done'


@pytest.mark.parametrize('busy_stage', ['queued', 'done'])
def test_pause_unlocks_tasks_and_resume_checks_writable_and_queued_tasks(board, busy_stage):
    a, b, c = board.create(), board.create(), board.create()
    for sid in (a, b, c):
        board.queue(sid)
    release = threading.Event()
    board.fake.script[0] = lambda body: release.wait(10) and [say('interrupted')]
    try:
        board.post('start')
        wait_until(lambda: board.fake.requests)
        board.post('pause')
    finally:
        release.set()
    wait_until(lambda: not board.client.hub.controller(a).busy)
    assert all(not board.client.hub.controller(sid).state()['workflow_locked'] for sid in (a, b, c))
    sid = c
    if busy_stage == 'done':
        sid = board.create()
        board.post('move', id=sid, stage='done')
    controller = board.client.hub.controller(sid)
    session.set_title(controller.dir, '处理中')
    ready = threading.Event()
    board.fake.script[1] = lambda body: ready.wait(10) and [say('manual')]
    try:
        assert board.client.request(f'/api/sessions/{sid}/message', {'text': 'manual'})[0] == 200
        wait_until(lambda: len(board.fake.requests) == 2)
        assert '处理中' in board.post('start', status=409)['error']
        assert board.state()['held'] and board.task(a)['stage'] == 'stopped'
        assert board.task(c)['stage'] == 'queued'
    finally:
        ready.set()
    wait_until(lambda: not controller.busy)
    board.post('start')
    wait_until(lambda: not board.state()['active'])
    assert all(r['stage'] == 'done' for r in board.state()['rows'])
    assert len(board.fake.requests) == 5


def test_start_and_advance_allow_read_only_prep_but_wait_for_writable_done(board):
    prep, done = board.create(), board.create()
    board.post('move', id=done, stage='done')
    session.set_title(board.client.hub.controller(done).dir, '更新文档')
    queued = [board.create(), board.create()]
    for sid in queued:
        board.queue(sid)
    release, finish = threading.Event(), threading.Event()
    board.fake.script[:2] = [lambda body: release.wait(15) and [say('prep')],
                            lambda body: finish.wait(15) and [say('done')]]
    try:
        for n, sid in enumerate((prep, done), 1):
            assert board.client.request(f'/api/sessions/{sid}/message', {'text': 'manual'})[0] == 200
            wait_until(lambda: len(board.fake.requests) == n)
        assert '更新文档' in board.post('start', status=409)['error']
        assert not board.state()['active'] and len(board.fake.requests) == 2
        assert [r['id'] for r in board.state()['rows'] if r['stage'] == 'queued'] == queued
        assert not board.client.hub.controller(done).state()['workflow_locked']
        board.post('move', id=done, stage='prep')
        assert '更新文档' in board.post('start', status=409)['error']
        finish.set()
        wait_until(lambda: board.config(done).get('read_only'))
        board.post('start')
        wait_until(lambda: not board.state()['active'])
        assert len(board.fake.requests) == 4 and board.client.hub.controller(prep).busy
    finally:
        release.set()
        finish.set()
    wait_until(lambda: not any(board.client.hub.controller(s).busy for s in (prep, done)))


@pytest.mark.parametrize('action', ['start', 'refresh', 'send', 'restart'])
def test_move_from_writable_done_enforces_prep_mode_before_idle_notification(board, action, delayed_idle):
    hub = board.client.hub
    sid, queued = board.create(), board.create()
    board.post('move', id=sid, stage='done')
    board.queue(queued)
    c = hub.controller(sid)
    finish = threading.Event()
    board.fake.script[0] = lambda body: finish.wait(10) and [say('ok')]
    try:
        c.send('write')
        wait_until(lambda: board.fake.requests)
        board.post('move', id=sid, stage='prep')
        assert board.task(sid)['stage'] == 'prep' and c.busy and not c.agent.cfg.get('read_only')
        board.post('start', status=409)
    finally:
        finish.set()
    wait_until(lambda: not c.busy)
    if action == 'restart':
        board.client.close()
        board.client = Client(Path(board.path))
        c = board.client.hub.controller(sid)
        assert c.opening_state()['read_only']
    if action in ('send', 'restart'):
        assert board.client.request(f'/api/sessions/{sid}/message', {'text': 'read'})[0] == 200
        wait_until(lambda: not c.busy)
    else:
        board.post(action)
    assert c.state()['read_only'] and board.config(sid)['read_only']
    if action == 'start':
        wait_until(lambda: not hub.controller(queued).busy)
    else:
        assert board.task(queued)['stage'] == 'queued'


def test_send_after_moving_a_busy_prep_task_to_done_uses_writable_mode(board):
    hub = board.client.hub
    sid = board.create()
    c = hub.controller(sid)
    finish = threading.Event()
    board.fake.script[0] = lambda body: finish.wait(10) and [say('ready')]
    try:
        c.send('prepare')
        wait_until(lambda: board.fake.requests)
        board.post('move', id=sid, stage='done')
        assert c.busy and c.agent.cfg['read_only']
    finally:
        finish.set()
    c.worker.join(timeout=5)
    assert not c.busy and not board.config(sid)['read_only']
    c.send('write')
    wait_until(lambda: not c.busy)
    assert not c.state()['read_only'] and not board.config(sid)['read_only']


def test_active_flow_locks_done_tasks_only_in_its_own_lane(board):
    from freehand.control import ControlError

    other = board.post('add', directory='other', branch='other', **board.source)['id']
    elsewhere = board.post('create', flow=other)['id']
    board.post('move', flow=other, id=elsewhere, stage='done')
    a, done, prep = board.create(), board.create(), board.create()
    board.post('move', id=done, stage='done')
    board.queue(a)
    controller = board.client.hub.controller(done)
    release = threading.Event()
    board.fake.script[0] = lambda body: release.wait(15) and [say('A')]
    try:
        board.post('start')
        wait_until(lambda: board.fake.requests)
        assert controller.state()['workflow_locked']
        assert board.client.request(f'/api/sessions/{done}/message', {'text': 'blocked'})[0] == 409
        with pytest.raises(ControlError, match='暂停'):
            controller.send('blocked', unattended=True)
        assert len(board.fake.requests) == 1 and not controller.busy
        for sid in (prep, elsewhere):
            assert board.client.request(f'/api/sessions/{sid}/message', {'text': 'allowed'})[0] == 200
            wait_until(lambda: not board.client.hub.controller(sid).busy)
    finally:
        release.set()
    wait_until(lambda: not board.state()['active'])
    assert not controller.state()['workflow_locked']
    assert board.client.request(f'/api/sessions/{done}/message', {'text': 'manual'})[0] == 200
    wait_until(lambda: not controller.busy)
    assert len(board.fake.requests) == 4


def test_queue_and_archive_reject_waiting_and_stopping_conversations(board, monkeypatch):
    sid = board.create()
    c = board.client.hub.controller(sid)
    for attr in ('wait_message', 'stopping', 'elsewhere', 'shell_proc'):
        with monkeypatch.context() as patch:
            patch.setattr(c, attr, True)
            assert board.client.request(f'/api/sessions/{sid}/flag', dict(name='archived', on=True))[0] == 409
            board.post('move', stage='queued', id=sid, status=409)
            assert board.task(sid)['stage'] == 'prep'


@pytest.mark.parametrize('board', ['git', 'hg'], indirect=True)
def test_restart_blocks_an_unfinished_queue_head_even_on_repeated_start(board):
    d, c = board.create(), board.create()
    board.queue(d)
    board.queue(c)
    controller = board.client.hub.controller(d)
    with controller.lock:
        workflow.queue_reply(controller, pending=True)
    original = board.task(d)
    board.client.close()
    board.client = Client(Path(board.path))
    assert board.client.hub.workflow.task_info(d)['blocked']
    for _ in range(2):
        board.post('start', status=409)
        state = board.state()
        assert state['held'] and not state['active'] and state['order'] == [d, c]
        assert board.task(d) == original and not board.fake.requests


def test_restart_holds_running_flow(board):
    sid = board.create()
    c = board.client.hub.controller(sid)
    with c.session_lock():
        session._atomic_write_json(c.dir / workflow.FILE, {**board.task(sid), 'stage': 'running'})
    board.client.hub.workflow.recover()
    assert board.state()['held'] and board.state()['rows'][0]['stage'] == 'stopped'
    assert board.task(sid)['stop']['reason'] == 'restart'
    assert not board.fake.requests


def test_delete_worktree_checks_occupancy_and_cleanliness(board):
    other = board.post('add', directory='clean', branch='side', **board.source)['id']
    preview = board.post('preview', flow=other)
    target = Path(preview['path'])
    assert 'confirmation' in preview, preview
    confirmation = preview['confirmation']
    dirty = target / 'keep'
    dirty.write_text('change')
    board.post('delete', flow=other, confirmation=confirmation, status=409)
    assert dirty.is_file()
    dirty.unlink()
    board.post('delete', flow=other, confirmation=confirmation)
    assert not target.exists()
    other = board.post('add', directory='occupied', branch='another', **board.source)['id']
    sid = board.post('create', flow=other)['id']
    preview = board.post('preview', flow=other)
    assert preview['occupants'][0]['id'] == sid and 'confirmation' not in preview
    board.post('delete', flow=other)
    assert conversation_tree.layout().parents[sid] == ''


def test_tree_rejects_new_children_and_drops_throughout_a_flow(board):
    from test_conversation_tree import saved

    task = board.create()
    ordinary = saved(board.client.hub.cwd, 'Ordinary', 1).name
    empty = conversation_tree.layout(node=dict(action='create', project=board.path,
                                               revision=conversation_tree.layout().revision)).created_id
    tree = conversation_tree.layout()
    edit = dict(project=board.path, revision=tree.revision)
    for parent in (board.flow, task):
        status, data = board.client.request('/api/sessions', dict(parent=parent, flow_task=True))
        assert status == 409 and 'workflow panel' in data['error']
        status, _ = board.client.request('/api/tree/node', dict(edit, action='create', parent=parent))
        assert status == 409
    for sid in (ordinary, empty):
        for target, placement in [(board.flow, 'inside'), (task, 'before'), (task, 'after'), (task, 'inside')]:
            move = dict(edit, id=sid, target=target, placement=placement)
            status, data = board.client.request('/api/tree/move', move)
            assert status == 409 and 'workflow panel' in data['error']
    assert conversation_tree.layout().parents == tree.parents
    assert tree.parents[task] == board.flow and tree.parents[ordinary] == tree.parents[empty] == ''
    assert board.client.request('/api/tree/move', dict(edit, id=empty, target=board.flow, placement='after'))[0] == 200


def test_flow_task_cannot_spawn_a_branch_or_task_panel_child(board):
    from test_task_panel import endpoint, seed

    sid = board.create()
    c = board.client.hub.controller(sid)
    c.send('plan')
    wait_until(lambda: not c.busy)
    before = set(session.sessions_dir().iterdir())
    status, data = board.client.request(f'/api/sessions/{sid}/branch', dict(n=0))
    assert status == 409 and 'workflow panel' in data['error']
    with pytest.raises(conversation_tree.TreeError, match='workflow panel'):
        conversation_tree.fork(c.dir)
    req = endpoint(board.client, sid)
    args = req('binding')
    task = seed(**args, item={'title': 'Child'})
    result = req('execute', 409, id=task['task']['id'], version=task['version'], child=True, **args)
    assert 'workflow panel' in result['error']
    assert set(session.sessions_dir().iterdir()) == before and len(board.fake.requests) == 1


def test_cli_cannot_fork_or_create_a_worktree_child_from_a_flow_task(board, monkeypatch, capsys):
    import io
    from freehand import cli, daemon

    sid = board.create()
    monkeypatch.chdir(board.path)
    monkeypatch.setenv('FREEHAND_SESSION', str(session.sessions_dir() / sid))
    monkeypatch.setattr(cli.sys.stdin, 'isatty', lambda: True)
    assert cli.main(['--resume', sid, '--fork']) == 1
    assert 'workflow panel' in capsys.readouterr().err
    # Reach the flow restriction after the CLI checks the local service.
    monkeypatch.setattr(daemon, 'read_state', lambda: dict(url=board.client.base, token=board.client.hub.token))
    monkeypatch.setattr(cli.sys, 'stdin', io.StringIO('Run in a child'))
    assert cli.main(['worktree', 'start', 'child']) == 1
    assert 'workflow panel' in capsys.readouterr().err
    assert len(board.post('options')['worktrees']) == 1
    assert not board.fake.requests


def existing_nested_node(board):
    # Seed an already nested empty node without going through the restricted creation path.
    def seed(tree):
        tree.edit_empty(dict(action='create', project=board.path))
        tree.children[''].remove(tree.created_id)
        tree.children.setdefault(board.flow, []).append(tree.created_id)
        tree.parents[tree.created_id] = board.flow
    return conversation_tree.layout(edit=seed).created_id


def existing_child(board, parent):
    folder = session.create(board.client.hub.cwd, interactive=True, metadata={'tree_parent': parent})
    (folder / 'messages.json').write_text('[{"time": 1}]')
    return folder


def test_deleting_nested_node_cannot_promote_ordinary_children_into_flow(board):
    inner = existing_nested_node(board)
    ordinary = existing_child(board, inner).name
    tree = conversation_tree.layout()
    edit = dict(project=board.path, revision=tree.revision)
    for parent in (inner, ordinary):
        assert board.client.request('/api/sessions', dict(parent=parent))[0] == 409
    status, data = board.client.request('/api/tree/node', dict(edit, action='delete', id=inner))
    assert status == 409 and 'promote' in data['error']
    assert conversation_tree.layout().parents == tree.parents
    assert tree.parents[ordinary] == inner and tree.parents[inner] == board.flow
    assert not board.state()['rows']


def test_tree_cannot_move_a_flow_or_its_conversations(board):
    task = board.create()
    nested = existing_child(board, task).name
    tree = conversation_tree.layout()
    for sid in (board.flow, task, nested):
        status, data = board.client.request('/api/tree/move', dict(
            id=sid, project=board.path, revision=tree.revision, placement='root'))
        assert status == 409 and 'Cannot move flow items' in data['error']
    assert conversation_tree.layout().parents == tree.parents


def test_archive_restore_and_reject_cross_stage_sort(board):
    a, b = board.create(), board.create()
    board.queue(b)
    board.post('move', id=b, stage='queued', anchor=a, status=409)
    board.client.hub.flag(b, 'archived', True)
    assert conversation_tree.layout().parents[b] == board.flow
    assert [r['id'] for r in board.state()['rows']] == [a]
    assert board.task(b) == dict(stage='prep', run=workflow.RUN, queued_at=None)
    controller = board.client.hub.controller(b)
    assert controller.state()['input_locked'] and not board.config(b)['read_only']
    url = f'/api/sessions/{b}'
    board.post('move', id=b, stage='queued', status=409)
    board.post('edit', id=b, run='保存执行消息')
    assert board.config(b)['input_locked']
    assert board.client.request(url + '/message', {'text': 'blocked'})[0] == 409
    assert board.client.request(url + '/shell', {'command': 'echo blocked'})[0] == 409
    assert board.client.request(url + '/config', dict(key='input_locked', value=False))[0] == 409
    assert not board.fake.requests
    board.client.hub.flag(b, 'archived', False)
    assert board.task(b)['run'] == '保存执行消息'
    assert not controller.state()['input_locked'] and board.config(b)['read_only']
    assert conversation_tree.layout().parents[b] == board.flow
    assert [r['stage'] for r in board.state()['rows']] == ['prep', 'prep']


def test_bot_organize_obeys_flow_input_lock_without_replacing_failures(board, monkeypatch, delayed_idle):
    from test_bot_panel import call as bot

    hub = board.client.hub
    sid, b = board.create(), board.create()
    c = hub.controller(sid)
    board.queue(sid)
    board.queue(b)
    assert bot(board.client, sid, action='set-enabled', enabled=True)[0] == 200
    assert bot(board.client, sid, action='memory', text='原文')[0] == 200
    board.fake.script[:] = [[say('```memory\n建议\n```')]]

    def organize():
        return bot(board.client, sid, action='organize', original='原文')

    assert organize()[0] == 409 and not board.fake.requests

    def failed(*args):
        c.emit(dict(type='turn_end', status='error', summary='original failure'))
        return False

    with monkeypatch.context() as patch:
        patch.setattr(c, 'turn', failed)
        board.post('start')
        wait_until(lambda: not c.busy)
    assert organize()[0] == 409 and not c.listeners and not board.fake.requests
    delayed_idle()
    assert board.task(sid)['stop'] == dict(reason='failed', detail='original failure')
    assert board.state()['held'] and board.task(b)['stage'] == 'queued'
    assert organize() == (200, {'memory': '建议'})
    wait_until(lambda: not c.busy)
    assert len(board.fake.requests) == 1 and board.state()['held']


@pytest.mark.parametrize('action', ['execute', 'discover'])
def test_task_panel_turn_respects_queue_until_paused(board, action):
    from freehand import task_panel
    from test_task_panel import endpoint, seed

    sid = board.create()
    c = board.client.hub.controller(sid)
    panel = endpoint(board.client, sid)
    (c.cwd / 'docs').mkdir()
    args = panel('bind', directory='docs', **panel('binding'))
    if action == 'execute':
        item = seed(item={'title': '核对排序'}, **args)
        args.update(id=item['task']['id'], version=item['version'])
    board.queue(sid)
    queued = board.task(sid)
    assert '暂停' in panel(action, 409, **args)['error']
    assert not board.fake.requests and task_panel.read_turn_state(c.dir) is None
    assert board.task(sid) == queued

    board.client.hub.workflow.update_flow(board.path, board.flow, held=True)
    board.fake.script[0] = [say('{"status":"in_progress"}' if action == 'execute' else '{"tasks":[]}')]
    assert panel(action, **args)['session'] == sid
    wait_until(lambda: not c.busy)
    assert len(board.fake.requests) == 1 and board.task(sid) == queued


@pytest.mark.parametrize('answers', [None, ['价格']])
def test_deferred_answers_and_skips_respect_flow_send_lock(board, answers):
    sid = board.create()
    c = board.client.hub.controller(sid)
    c.questions({'questions': [{'title': '按什么排序？'}]}, lambda: None)
    question, = c.questions.snapshot()
    board.queue(sid)
    url = f'/api/sessions/{sid}/answer'
    reply = dict(id=question['id'], answers=answers)
    assert board.client.request(url, reply)[0] == 409
    assert c.questions.snapshot() == [question] and not board.fake.requests
    board.post('move', id=sid, stage='prep')
    assert board.client.request(url, reply)[0] == 200
    wait_until(lambda: not c.busy)
    assert not c.questions.snapshot() and len(board.fake.requests) == 1


def test_queued_merge_conflict_rolls_back_without_sending_handoff(board):
    from test_merge_target import commit, status, submit
    from test_workbench import git

    board.flow = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    sid = board.create()
    c = board.client.hub.controller(sid)
    board.queue(sid)
    commit(c.cwd, 'feature change')
    commit(board.client.hub.cwd, 'main change')
    state = status(board.client, c)
    if not state['target']:
        assert submit(board.client, c, state, 'main')[0] == 200
        state = status(board.client, c)
    code, result = submit(board.client, c, state, incoming=True)
    assert code == 200 and not result['merged'] and '暂停' in result['deliveryError']
    assert not git(c.cwd, 'status', '--porcelain') and 'handoff' not in result
    assert not board.fake.requests and not c.busy and board.task(sid)['stage'] == 'queued'


def test_archived_task_rejects_task_panel_turn_even_during_flow_pause(board, monkeypatch):
    from freehand import cli
    from test_task_panel import endpoint, seed

    sid = board.create()
    board.queue(sid)
    panel = endpoint(board.client, sid)
    binding = panel('binding')
    item = seed(item={'title': '核对排序'}, **binding)
    monkeypatch.setenv('FREEHAND_SESSION', str(board.client.hub.controller(sid).dir))
    assert cli.main(['conversation', 'archive', sid]) == 0
    board.client.hub.workflow.update_flow(board.path, board.flow, held=True)
    assert panel('refresh', **binding)['tasks'][0]['title'] == '核对排序'
    panel('execute', 409, id=item['task']['id'], version=item['version'], **binding)
    assert not board.fake.requests


@pytest.mark.parametrize('stage', ['prep', 'queued', 'done'])
def test_cli_restore_does_not_requeue_task(board, monkeypatch, stage):
    from freehand import cli

    sid = board.create()
    board.post('move', id=sid, stage=stage)
    monkeypatch.setenv('FREEHAND_SESSION', str(board.client.hub.controller(sid).dir))
    assert cli.main(['conversation', 'archive', sid]) == 0
    assert board.task(sid)['stage'] == 'prep' and not board.state()['rows']
    assert board.config(sid)['input_locked'] and not board.config(sid)['read_only']
    if stage == 'prep':
        assert board.client.request(f'/api/sessions/{sid}/message', {'text': 'blocked'})[0] == 409
    assert cli.main(['conversation', 'unarchive', sid]) == 0
    assert not board.config(sid)['input_locked']
    state = board.client.hub.controller(sid).state()
    assert state['read_only'] and not state['input_locked'] and state['workflow_stage'] == 'prep'
    board.post('start')
    assert board.state()['rows'][0]['stage'] == 'prep' and not board.fake.requests
    assert board.config(sid)['read_only']


def test_web_unarchive_after_cli_archive_unlocks_open_task(board, monkeypatch):
    from freehand import cli

    sid = board.create()
    board.queue(sid)
    hub = board.client.hub
    c = hub.controller(sid)
    monkeypatch.setenv('FREEHAND_SESSION', str(c.dir))
    assert cli.main(['conversation', 'archive', sid]) == 0
    hub.flag(sid, 'archived', False)
    assert c.workflow_stage == 'prep' and not c.state()['workflow_locked']


@pytest.mark.parametrize('trash', [False, True])
def test_restore_paused_task_during_next_turn_does_not_resume_it(board, trash):
    a, b, c = [board.create() for _ in range(3)]
    for sid, text in ((a, 'task A'), (b, 'task B'), (c, 'task C')):
        board.post('edit', id=sid, run=text)
        board.queue(sid)
    first, second = threading.Event(), threading.Event()
    board.fake.script[:] = [lambda body: first.wait(10) and [say('A')],
                            lambda body: second.wait(10) and [say('B')], [say('C')]]
    hub = board.client.hub
    try:
        board.post('start')
        wait_until(lambda: board.fake.requests)
        board.post('pause')
        first.set()
        wait_until(lambda: not hub.controller(a).busy)
        assert board.task(a)['stage'] == 'stopped'
        if trash:
            snap = hub.controller(a)._last_snap
            if snap:
                assert snap.wait(5)
            hub.remove(a)
        else:
            hub.flag(a, 'archived', True)
        board.post('start')
        wait_until(lambda: len(board.fake.requests) == 2)
        if trash:
            restore_from_trash(board, a)
        else:
            hub.flag(a, 'archived', False)
        assert [(r['id'], r['stage']) for r in board.state()['rows']] == [(a, 'prep'), (c, 'queued'), (b, 'running')]
    finally:
        first.set()
        second.set()
    wait_until(lambda: not board.state()['active'])
    assert board.task(a) == dict(stage='prep', run='task A', queued_at=None)
    assert board.config(a)['read_only'] and conversation_tree.layout().parents[a] == board.flow
    assert board.task(b)['stage'] == board.task(c)['stage'] == 'done'
    assert [req['input'][-1]['content'][-1]['text'].splitlines()[-1] for req in board.fake.requests] == [
        'task A', 'task B', 'task C']


def test_busy_done_cannot_be_hidden_to_start_a_second_writable_turn(board, monkeypatch):
    from freehand import cli

    done, queued = board.create(), board.create()
    board.post('move', id=done, stage='done')
    board.queue(queued)
    c = board.client.hub.controller(done)
    monkeypatch.setenv('FREEHAND_SESSION', str(c.dir))
    scheduler = board.client.hub.scheduler
    spec = dict(session=done, prompt='检查', kind='delay', interval=300, confirm='conversation')
    # Simulate an existing schedule on a task created before the workflow restriction.
    scheduler.store.change(done, 'save', None, dict(spec, execution='conversation', auto=False, skip=True,
                                                    agreement=''))
    release = threading.Event()
    board.fake.script[0] = lambda body: release.wait(15) and [say('manual')]
    try:
        c.send('manual')
        wait_until(lambda: board.fake.requests)
        status, result = board.client.request(f'/api/sessions/{done}/flag', dict(name='archived', on=True))
        assert status == 409 and result['error'] == workflow.ARCHIVE_BUSY
        assert cli.main(['conversation', 'archive', done]) == 1
        assert scheduler.store.get(done)['state'] == 'waiting'
        assert c.busy and not c.state()['archived'] and not c.state()['read_only']
        assert board.task(done)['stage'] == 'done'
        board.post('start', status=409)
        assert board.task(queued)['stage'] == 'queued' and len(board.fake.requests) == 1
    finally:
        release.set()
    wait_until(lambda: not c.busy)
    board.client.hub.flag(done, 'archived', True)
    assert scheduler.store.get(done)['state'] == 'paused'
    board.post('start')
    wait_until(lambda: not board.state()['active'])
    assert board.task(queued)['stage'] == 'done' and len(board.fake.requests) == 2


@pytest.mark.parametrize('pause', [False, True])
def test_running_turn_rejects_archive_without_interrupting(board, pause):
    a = board.create()
    board.queue(a)
    release = threading.Event()
    board.fake.script[0] = lambda body: release.wait(10) and [say('finished')]
    hub = board.client.hub
    try:
        board.post('start')
        wait_until(lambda: board.fake.requests)
        assert board.client.request(f'/api/sessions/{a}/flag', dict(name='archived', on=True))[0] == 409
        assert board.task(a)['stage'] == 'running' and hub.controller(a).busy
        if pause:
            board.post('pause')
    finally:
        release.set()
    wait_until(lambda: not board.state()['active'] and not hub.controller(a).busy)
    assert board.state()['held'] is pause
    assert board.task(a)['stage'] == ('stopped' if pause else 'done') and len(board.fake.requests) == 1


def test_hg_board(hg_repo):
    client = Client(hg_repo)
    try:
        session.set_trust(hg_repo, True)
        vcs.hg(hg_repo, 'bookmark', 'start')
        (hg_repo / 'code').write_text('second')
        vcs.hg(hg_repo, 'commit', '-m', 'latest')
        board = Board(client)
        board.post('add', directory='review', branch='review', mode='branch', alsoBookmark='tip-review', **board.source)
        main, share = board.flows()
        history = board.post('versions', heads={board.flow: None})[board.flow]['history']
        assert [c['message'] for c in history] == ['latest', 'initial']
        assert history[0]['node'] == board.source['node']
        assert share['branch'] == 'review'
        sid = board.post('create', flow=share['id'])['id']
        assert board.config(sid)['workdir'] == share['worktree']
        deleted = board.post('create', flow=share['id'])['id']
        client.hub.remove(deleted)
        board.post('delete')
        target = next(w for w in board.post('switch-options', flow=share['id'])['worktrees'] if w['main'])
        board.post('switch', flow=share['id'], source=share['worktree'], target=target['path'],
                   identity=target['identity'], node=target['node'], branch=target['branch'])
        assert board.config(sid)['workdir'] == main['worktree']
        restore_from_trash(board, deleted)
        assert board.config(deleted)['workdir'] == main['worktree']
        assert 'worktree' not in session.info(session.sessions_dir() / deleted)
        assert board.task(deleted)['stage'] == 'prep'
    finally:
        client.close()


def test_interrupted_turn_stops_only_its_flow(board, tmp_path):
    change = switch_target(board, tmp_path / 'next')
    release = threading.Event()
    board.fake.script[0] = lambda body: release.wait(10) and [say('interrupted')]
    a, b = board.create(), board.create()
    board.queue(a)
    board.queue(b)
    try:
        board.post('start')
        wait_until(lambda: board.fake.requests)
        board.post('switch', **change, status=409)
        assert board.state()['active'] and board.config(a)['workdir'] == board.path
        board.client.hub.controller(a).interrupt()
    finally:
        release.set()
    wait_until(lambda: not board.state()['active'])
    assert board.state()['held'] and len(board.fake.requests) == 1
    assert [r['stage'] for r in board.state()['rows']] == ['queued', 'stopped']
    assert board.task(a)['stop']['reason'] == 'interrupted'
    other = board.post('add', directory='independent', branch='independent', **board.source)['id']
    c = board.post('create', flow=other, merge=True)['id']
    board.post('move', flow=other, id=c, stage='queued')
    board.post('start', flow=other)
    wait_until(lambda: board.task(c)['stage'] == 'done')
    assert '合并' in str(board.fake.requests[-1]) and board.state()['held']


@pytest.mark.parametrize('failure', ['send', 'configure', 'save'])
def test_automatic_dispatch_failure_keeps_queue_and_requires_manual_restart(board, monkeypatch, failure):
    a, b, c = board.create(), board.create(), board.create()
    for sid in (a, b, c):
        board.queue(sid)
    board.post('edit', id=b, run='second')
    original = board.task(b)
    controller = board.client.hub.controller(b)
    write = session._atomic_write_json

    def fail(*args, **kwargs):
        raise OSError('test dispatch failed')

    def fail_running(path, data):
        if path == controller.dir / workflow.FILE and data['stage'] == 'running':
            fail()
        write(path, data)

    with monkeypatch.context() as patch:
        if failure == 'save':
            patch.setattr(session, '_atomic_write_json', fail_running)
        else:
            patch.setattr(controller, failure, fail)
        board.post('start')
        wait_until(lambda: not board.state()['active'])
    state = board.state()
    assert state['held'] and state['problem'] == 'test dispatch failed'
    assert [row['id'] for row in state['rows'] if row['stage'] == 'queued'] == [b, c]
    assert board.task(a)['stage'] == 'done' and board.task(b) == original
    assert not board.client.hub.controller(a).state()['workflow_locked']
    assert board.config(b)['read_only'] and len(board.fake.requests) == 1
    board.post('start')
    wait_until(lambda: not board.state()['active'])
    assert not board.state()['problem'] and all(row['stage'] == 'done' for row in board.state()['rows'])
    assert len(board.fake.requests) == 3


@pytest.mark.parametrize('mismatch', ['worktree', 'branch'])
def test_manual_and_task_panel_turns_require_the_flow_checkout(board, tmp_path, mismatch):
    from freehand import conversation_branch, task_panel
    from test_task_panel import endpoint, seed
    from test_workbench import git

    sid = board.create()
    c = board.client.hub.controller(sid)
    # The conversation agrees with the checkout, but neither matches the flow.
    if mismatch == 'worktree':
        target = tmp_path / 'next'
        switch_target(board, target)
        c.switch_worktree(c.cwd, target, 'next')
        hint = '恢复流绑定的工作树'
    else:
        git(c.cwd, 'switch', '-c', 'changed')
        conversation_branch.save(c.dir, c.cwd, 'changed')
        hint = '恢复流绑定的分支'
    branch = conversation_branch.assigned(c.dir, c.cwd)
    assert branch == conversation_branch.current(c.cwd)
    status, error = board.client.request(f'/api/sessions/{sid}/message', {'text': 'manual'})
    assert status == 409 and hint in error['error']
    panel = endpoint(board.client, sid)
    args = panel('binding')
    item = seed(item={'title': '补充测试'}, **args)
    error = panel('execute', 409, id=item['task']['id'], version=item['version'], **args)
    assert hint in error['error'] and task_panel.read_turn_state(c.dir) is None
    assert conversation_branch.current(c.cwd) == branch and not board.fake.requests
    assert not c.busy and not board.state()['held'] and board.task(sid)['stage'] == 'prep'


@pytest.mark.parametrize('mismatch', ['worktree', 'assigned', 'actual'])
def test_checkout_mismatch_holds_before_entering_execution(board, mismatch, tmp_path):
    from freehand import conversation_branch
    from test_workbench import git

    sid = board.create()
    board.queue(sid)
    c = board.client.hub.controller(sid)
    original = board.task(sid)
    if mismatch == 'worktree':
        target = tmp_path / 'next'
        switch_target(board, target)
        c.switch_worktree(c.cwd, target, 'next')
    else:
        git(board.path, 'switch', '-c', 'changed')
        if mismatch == 'assigned':
            conversation_branch.save(c.dir, c.cwd, 'changed')
    events = []
    c.listeners.append(events.append)
    error = board.post('start', status=409)['error']
    assert ('Worktree mismatch' if mismatch == 'worktree' else 'Branch mismatch') in error
    assert board.state()['held'] and board.state()['problem'] == error
    assert board.task(sid) == original and board.config(sid)['read_only'] and not board.fake.requests
    assert not any(e.get('stage') == 'running' for e in events)
    assert git(c.cwd, 'branch', '--show-current').strip() == ('next' if mismatch == 'worktree' else 'changed')


@pytest.mark.parametrize('board', ['git', 'hg'], indirect=True)
def test_create_flow_task_requires_bound_branch(board):
    from test_workbench import git

    state = board.state()
    if state['vcs'] == 'git':
        git(board.path, 'switch', '-c', 'temporary')
    else:
        vcs.hg(Path(board.path), 'branch', 'temporary')
    assert 'temporary' in board.post('create', status=409)['error']
    assert board.state() == state and not list(session.sessions_dir().glob('*/session.json'))
    if state['vcs'] == 'git':
        git(board.path, 'switch', state['branch'])
    else:
        vcs.hg(Path(board.path), 'branch', '--clean')
    assert board.task(board.create())['stage'] == 'prep'


@pytest.mark.parametrize('board', ['git', 'hg'], indirect=True)
def test_active_flow_blocks_manual_checkout_writes_between_turns(board, delayed_idle):
    from test_workbench import get, git, post

    client = board.client
    root, other = client.hub.cwd, create(client)
    a, b = board.create(), board.create()
    board.queue(a)
    board.queue(b)
    is_git = board.state()['vcs'] == 'git'
    if is_git:
        git(root, 'branch', 'topic')
        node = git(root, 'rev-parse', 'HEAD').strip()
        merge = dict(action='merge', branch='refs/heads/topic', source_node=node,
                     expected_branch='main', expected_node=node)
    (root / 'draft.txt').write_text('draft')
    board.post('start')
    wait_until(lambda: not client.hub.controller(a).busy)
    board.post('refresh')
    assert board.state()['active'] and board.task(a)['stage'] == 'done' and board.task(b)['stage'] == 'queued'
    code, summary = get(client, 'git-summary', other, tab='Changes', cwd=root)
    assert code == 200 and summary['workflow_active']
    add = dict(action='stage' if is_git else 'add', paths=['draft.txt'])
    code, result = post(client, 'git', other, **add)
    assert code == 409 and '工作流' in result['error']
    if is_git:
        for operation in ('unstage', 'commit', 'discard', 'stash', 'stash-pop', 'pull'):
            assert post(client, 'git', b, action=operation, confirm=True)[0] == 409
        assert post(client, 'git', other, **merge)[0] == 409
        assert git(root, 'status', '--porcelain').strip() == '?? draft.txt'
    else:
        assert post(client, 'git', b, action='merge-ref', confirm=True)[0] == 409
        assert vcs.hg(root, 'status').strip() == '? draft.txt'
    board.post('pause')
    assert post(client, 'git', other, **add)[0] == 200
    delayed_idle()
    assert board.task(b)['stage'] == 'queued'


def test_running_flow_does_not_lock_another_worktree(board, delayed_idle):
    from test_merge_target import commit, status, submit
    from test_workbench import git, post

    side = board.post('add', directory='side', branch='side', **board.source)['id']
    other = board.post('create', flow=side)['id']
    controller = board.client.hub.controller(other)
    root = controller.cwd
    commit(root, 'new feature')
    sid = board.create()
    board.queue(sid)
    board.post('start')
    wait_until(lambda: not board.client.hub.controller(sid).busy)
    assert board.state()['active']
    assert post(board.client, 'git', other, action='merge-back', confirm=True)[0] == 409
    assert submit(board.client, controller, status(board.client, controller))[0] == 409
    assert git(board.path, 'rev-parse', 'HEAD').strip() == board.source['node']
    (root / 'a.txt').write_text('another worktree')
    assert post(board.client, 'git', other, action='stage', paths=['a.txt'])[0] == 200
    assert git(root, 'diff', '--cached', '--name-only').strip() == 'a.txt'
    delayed_idle()


@pytest.mark.parametrize('board', ['git', 'hg'], indirect=True)
def test_unresolved_merge_blocks_start_until_resolved(board):
    from test_vcs_review import git_conflict, hg_conflict
    from test_workbench import git

    sid = board.create()
    board.queue(sid)
    original = board.task(sid)
    root = board.client.hub.cwd
    is_git = board.state()['vcs'] == 'git'
    if is_git:
        git_conflict(root)
    else:
        hg_conflict(root)
    error = board.post('start', status=409)['error']
    assert '合并冲突' in error and board.state()['problem'] == error
    assert board.state()['held'] and board.task(sid) == original
    assert board.config(sid)['read_only'] and not board.fake.requests

    # A resolved but uncommitted merge is not a conflict.
    if is_git:
        (root / 'a.txt').write_text('resolved\n')
        git(root, 'add', 'a.txt')
    else:
        (root / 'code').write_text('resolved\n')
        vcs.hg(root, 'resolve', '--mark', 'code')
    board.post('start')
    wait_until(lambda: not board.state()['active'])
    assert board.task(sid)['stage'] == 'done' and len(board.fake.requests) == 1


def test_conflict_at_handoff_preserves_queue_and_stops_dispatch(board, delayed_idle):
    from test_vcs_review import git_conflict

    a, b, c = board.create(), board.create(), board.create()
    for sid in (a, b, c):
        board.queue(sid)
    pending = [board.task(b), board.task(c)]
    board.post('start')
    wait_until(lambda: not board.client.hub.controller(a).busy)
    git_conflict(board.client.hub.cwd)
    delayed_idle()
    state = board.state()
    assert state['held'] and not state['active'] and '合并冲突' in state['problem']
    assert board.task(a)['stage'] == 'done' and state['order'] == [b, c, a]
    assert [board.task(b), board.task(c)] == pending and len(board.fake.requests) == 1


def test_branch_change_between_tasks_holds_before_sending_next_message(board):
    from test_workbench import git

    a, b = board.create(), board.create()
    board.queue(a)
    board.queue(b)
    original = board.task(b)

    def first_turn(body):
        git(board.path, 'switch', '-c', 'changed')
        return [say('done')]

    board.fake.script[0] = first_turn
    board.post('start')
    wait_until(lambda: not board.state()['active'])
    assert board.state()['held'] and 'Branch mismatch' in board.state()['problem']
    assert board.task(a)['stage'] == 'done' and board.task(b) == original
    assert not board.client.hub.controller(a).state()['workflow_locked']
    assert board.config(b)['read_only'] and len(board.fake.requests) == 1


def test_failure_to_finish_holds_and_reports_without_taking_next_task(board, monkeypatch):
    a, b = board.create(), board.create()
    board.queue(a)
    board.queue(b)
    write = session._atomic_write_json

    def fail_done(path, data):
        if path.name == workflow.FILE and data['stage'] == 'done':
            raise OSError('cannot save result')
        write(path, data)

    monkeypatch.setattr(session, '_atomic_write_json', fail_done)
    board.post('start')
    wait_until(lambda: not board.state()['active'])
    assert board.state()['held'] and board.state()['problem'] == 'cannot save result'
    assert board.task(a)['stop'] == dict(reason='failed', detail='cannot save result')
    assert board.task(b)['stage'] == 'queued' and len(board.fake.requests) == 1


def test_model_failure_stops_and_keeps_detail_until_stage_changes(board, monkeypatch):
    a, b = board.create(), board.create()
    board.queue(a)
    board.queue(b)
    controller = board.client.hub.controller(a)

    def fail_turn(*args):
        controller.emit(dict(type='turn_end', status='error', summary='offline test error'))
        return False

    monkeypatch.setattr(controller, 'turn', fail_turn)
    board.post('start')
    wait_until(lambda: not board.state()['active'])
    assert board.state()['held'] and not board.fake.requests
    board.post('edit', id=a, run='updated')
    detail = board.client.hub.workflow.task_info(a)
    assert detail['stop'] == dict(reason='failed', detail='offline test error')
    assert board.task(b)['stage'] == 'queued'
    board.post('move', id=a, stage='prep')
    assert 'stop' not in board.task(a)


def test_delete_flow_checks_all_tasks_before_detaching_any(board):
    hub = board.client.hub
    queued, sid = board.create(), board.create()
    board.queue(queued)
    c = hub.controller(sid)
    session.set_title(c.dir, '准备任务')
    finish = threading.Event()
    board.fake.script[0] = lambda body: finish.wait(12) and [say('ready')]
    try:
        c.send('prepare')
        wait_until(lambda: board.fake.requests)
        state = board.state()
        assert '准备任务' in board.post('delete', status=409)['error']
        assert board.state() == state and c.busy and not c.stopping
        assert hub.controller(queued).state()['workflow_locked']
    finally:
        finish.set()
    wait_until(lambda: not c.busy and (c._last_snap is None or c._last_snap.is_set()))
    board.post('delete')
    assert board.task(queued) is None and board.task(sid) is None
    board.client.close()
    board.client = Client(Path(board.path))
    assert board.client.request(f'/api/sessions/{sid}/message', {'text': 'ordinary'})[0] == 200
    wait_until(lambda: not board.client.hub.controller(sid).busy)


def test_deleting_flow_releases_queued_child(board):
    sid = board.create()
    board.queue(sid)
    board.post('delete')
    assert conversation_tree.layout().parents[sid] == ''
    assert not (session.sessions_dir() / sid / workflow.FILE).exists()
    assert not board.client.hub.controller(sid).state()['workflow_stage']
    assert not board.fake.requests


def test_archive_excludes_ordinary_conversation_even_in_matching_worktree(board):
    sid = create(board.client)
    c = board.client.hub.controller(sid)
    c.send('existing conversation')
    wait_until(lambda: not c.busy)
    board.client.hub.flag(sid, 'archived', True)
    assert not board.state()['archived']
    board.post('move', id=sid, stage='prep', status=409)
    assert not conversation_tree.layout().parents[sid] and board.task(sid) is None
    assert session.info(c.dir)['archived'] and not c.state()['input_locked']


def test_archive_excludes_ordinary_conversation_already_under_a_flow(board):
    ordinary = existing_child(board, board.flow)
    session.set_flag(ordinary, 'archived', True)
    assert conversation_tree.layout().parents[ordinary.name] == board.flow
    assert not board.state()['archived']
    assert session.info(ordinary)['archived']


def test_archive_hidden_without_matching_flow(board):
    other = board.post('add', directory='other', branch='other', **board.source)['id']
    sid = board.post('create', flow=other)['id']
    board.client.hub.flag(sid, 'archived', True)
    main, side = board.flows()
    assert not main['archived'] and [row['id'] for row in side['archived']] == [sid]
    board.post('move', id=sid, stage='prep', status=409)
    board.post('delete', flow=other)
    assert not board.state()['archived']
    assert board.task(sid) is None and not board.config(sid)['input_locked']
    code, archived = board.client.request('/api/archived?' + urlencode({'path': board.path}))
    assert code == 200 and [row['id'] for row in archived['hits']] == [sid]


def switch_target(board, target):
    if board.state()['vcs'] == 'hg':
        from test_hgshares import share
        target = share(board.client, mode='branch', branch='next').cwd
    else:
        from test_workbench import git
        git(board.path, 'worktree', 'add', '-b', 'next', str(target))
    rows = board.post('switch-options')['worktrees']
    row = next(w for w in rows if w['path'] == str(target))
    return dict(source=board.path, target=str(target), identity=row['identity'], node=row['node'], branch=row['branch'])


def test_switch_clears_only_the_previous_checkout_problem(board, tmp_path):
    from test_vcs_review import git_conflict

    sid = board.create()
    board.queue(sid)
    target = switch_target(board, tmp_path / 'clean')
    git_conflict(board.client.hub.cwd)
    board.post('start', status=409)
    assert '合并冲突' in board.state()['problem']
    board.post('switch', status=409, **dict(target, identity='stale'))
    assert '合并冲突' in board.state()['problem']
    board.post('switch', **target)
    state = board.state()
    assert not state['problem'] and state['held'] and not state['active']
    assert board.task(sid)['stage'] == 'queued' and not board.fake.requests


def test_switch_keeps_unrelated_dispatch_failure(board, tmp_path):
    target = switch_target(board, tmp_path / 'clean')
    board.client.hub.workflow.fail(board.path, board.flow, OSError('cannot save result'))
    board.post('switch', **target)
    assert board.state()['problem'] == 'cannot save result'


@pytest.mark.parametrize('board', ['git', 'hg'], indirect=True)
def test_flow_switch_requires_withdrawing_wait_message(board, tmp_path):
    other, sid = board.create(), board.create()
    board.post('pin', id=sid)
    c = board.client.hub.controller(sid)
    dependency = board.client.hub.create(Path(board.path))
    change = switch_target(board, tmp_path / 'next')
    url = f'/api/sessions/{sid}/'
    dependency.busy = True
    try:
        message = with_references('/wait use this checkout ', dependency)
        assert board.client.request(url + 'message', message) == (200, {'result': 'queued'})
        pending = c.wait_message
        board.post('switch', status=409, **change)
        assert c.wait_message is pending and board.state()['worktree'] == board.path
        assert all(board.config(s)['workdir'] == board.path for s in (other, sid))
        assert board.client.request(url + 'unqueue', {'queue_id': pending.entry['id']})[0] == 200
    finally:
        dependency.busy = False
    board.post('switch', **change)
    assert str(c.cwd) == change['target'] and not board.fake.requests


@pytest.mark.parametrize('board', ['git', 'hg'], indirect=True)
def test_task_rejects_individual_checkout_or_branch_change(board, tmp_path):
    from test_workbench import post

    sid = board.create()
    board.queue(sid)
    target = switch_target(board, tmp_path / 'next')
    before = board.state()
    for route, data in [
        ('switch-worktree', {'from': board.path, 'path': target['target']}),
        ('git', dict(action='switch', branch='next')),
        ('git', dict(action='use-current-branch', branch=before['branch'], assigned_branch=before['branch'])),
        ('worktree-after-turn', dict(name='deferred', bookmark=False)),
    ]:
        status, error = post(board.client, route, sid, expected_cwd=board.path, **data)
        assert status == 409 and '流信息' in error['error']
    assert board.config(sid)['workdir'] == board.path and board.state() == before


def test_switch_whole_flow(board, tmp_path):
    from test_workbench import git
    hub = board.client.hub
    prep, queued, done, archived = [board.create() for _ in range(4)]
    board.queue(queued)
    board.post('move', id=done, stage='done')
    hub.flag(archived, 'archived', True)
    inner = existing_nested_node(board)
    plain = session.create(hub.cwd, interactive=True, metadata={'tree_parent': inner}).name
    nested = session.create(hub.cwd, interactive=True, metadata={'tree_parent': plain}).name
    hidden = session.create(hub.cwd, interactive=True, metadata={'tree_parent': archived}).name
    other = hub.create(hub.cwd).dir.name
    dest = tmp_path / 'next'
    change = switch_target(board, dest)
    ids = [prep, queued, done, archived, plain, nested, hidden]
    original = [board.task(s) for s in ids]
    hub.controller(nested).busy = True
    try:
        board.post('switch', **change, status=409)
        assert all(board.config(s)['workdir'] == board.path for s in ids)
    finally:
        hub.controller(nested).busy = False
    git(dest, 'switch', '-c', 'updated')
    git(dest, 'commit', '--allow-empty', '-m', 'after opening the switch menu')
    board.post('switch', **change)
    flow = board.state()
    assert flow['worktree'] == str(dest) and flow['branch'] == 'updated' and flow['title'] == 'project'
    assert all(hub.controller(s).cwd == dest and board.config(s)['workdir'] == str(dest) for s in ids)
    assert [board.task(s) for s in ids] == original
    assert session.info(hub.controller(archived).dir)['archived']
    assert board.config(other)['workdir'] == board.path and not board.fake.requests
    board.post('switch', **change, status=409)


@pytest.mark.parametrize('board', ['git', 'hg'], indirect=True)
def test_switch_failure_restores_members(board, tmp_path, monkeypatch):
    ids = [board.create(), board.create()]
    for sid in ids:
        board.queue(sid)
    before = board.state()
    change = switch_target(board, tmp_path / 'next')
    with board.client.hub.controller(ids[-1]).session_lock():
        assert '被占用' in board.post('switch', **change, status=409)['error']
    assert board.state() == before
    assert all(board.config(s)['workdir'] == board.path for s in ids)
    write = session._atomic_write_json

    def fail_layout(path, value):
        if path.name == 'conversation-tree.json':
            raise OSError('write failed')
        write(path, value)

    with monkeypatch.context() as patch:
        patch.setattr(session, '_atomic_write_json', fail_layout)
        with pytest.raises(OSError, match='write failed'):
            board.client.hub.workflow.action('switch', dict(path=board.path, flow=board.flow, **change))
    assert board.state() == before
    for sid in ids:
        c = board.client.hub.controller(sid)
        assert c.cwd == c.snaps.workdir == Path(board.path)
        assert session.info(c.dir)['cwd'] == board.config(sid)['workdir'] == board.path
        assert workbench.read_json(c.dir / 'worktree.json')['branch'] == before['branch']
    board.post('switch', **change)
    after = board.state()
    assert after['worktree'] == change['target'] and after['branch'] == 'next'
    assert after['order'] == before['order'] and not board.fake.requests
    assert all(board.config(s)['workdir'] == change['target'] for s in ids)


def test_switch_rejects_stale_or_already_bound_target(board, tmp_path):
    sid = board.create()
    change = switch_target(board, tmp_path / 'next')
    board.post('switch', **dict(change, identity='changed'), status=409)
    board.post('add', source=change['target'], identity=change['identity'], node=change['node'])
    assert [w['path'] for w in board.post('switch-options')['worktrees']] == [board.path]
    board.post('switch', **change, status=409)
    assert board.config(sid)['workdir'] == board.path


def test_flow_tab_only_returns_selected_task_without_history(board, monkeypatch):
    def info(sid):
        return board.client.request(f'/api/sessions/{sid}/flow')

    first, second = board.create(), board.create()
    board.queue(first)
    board.queue(second)
    monkeypatch.setattr(workflow, 'history', lambda f: pytest.fail('unexpected history query'))
    board.post('edit', id=second, run='本对话执行消息')
    status, detail = info(second)
    assert status == 200 and detail == dict(flow=board.flow, title=board.state()['title'], stage='queued',
                                             run='本对话执行消息', position=2,
                                             queued_at=board.task(second)['queued_at'])
    board.post('move', id=first, stage='prep')
    assert info(second)[1]['position'] == 1 and 'position' not in info(first)[1]
    assert info(create(board.client))[0] == 409


def test_edit_only_writes_the_task_file(board):
    sid = board.create()
    folder = session.sessions_dir() / sid
    assert not (session.sessions_dir() / create(board.client) / workflow.FILE).exists()
    config = folder / 'config.json'
    before = config.stat().st_ino, config.read_bytes()
    board.post('edit', id=sid, run='只修改流任务')
    assert (config.stat().st_ino, config.read_bytes()) == before
    assert 'workflow' not in board.config(sid)
    assert board.task(sid) == dict(stage='prep', queued_at=None, run='只修改流任务')
    task = folder / workflow.FILE
    task.write_text('{', encoding='utf-8')
    result = board.post('edit', id=sid, run='不可覆盖', status=409)
    assert workflow.FILE in result['error'] and task.read_text() == '{'


def test_started_flow_blocks_project_unload_even_while_waiting(board):
    hub = board.client.hub
    with hub.workflow.lock:
        hub.workflow.active[board.flow] = workflow.ActiveFlow(hub.cwd)
        try:
            with pytest.raises(server.ApiError, match='flow is running'):
                hub.set_project_loaded(board.path, False)
            assert not session.unloaded_projects()
        finally:
            hub.workflow.active.clear()


def test_unloaded_flow_keeps_tasks_for_explicit_edits_and_reload(board):
    sid = board.create()
    hub = board.client.hub
    hub.set_project_loaded(board.path, False)
    assert sid not in hub.workflow.layout(background=True).nodes
    assert hub.workflow.layout().parents[sid] == board.flow
    hub.set_project_loaded(board.path, True)
    assert board.state()['rows'][0]['id'] == sid


@pytest.mark.parametrize('operation', ['enqueue', 'cancel', 'reorder', 'finish'])
def test_failed_order_publication_keeps_queue_and_prevents_wrong_handoff(board, monkeypatch, operation):
    extra, first, second = [board.create() for _ in range(3)]
    for sid, run in [(first, 'EXEC_A'), (second, 'EXEC_B'), (extra, 'EXEC_C')]:
        board.post('edit', id=sid, run=run)
    board.queue(first)
    board.queue(second)
    if operation == 'reorder':
        board.queue(extra)
    release = threading.Event()
    board.fake.script[:] = [lambda _: release.wait(20) and [say('A')], [say('B')], [say('C')]]
    write = session._atomic_write_json
    failed = False

    def fail_once(path, data):
        nonlocal failed
        if path.name == 'conversation-tree.json' and not failed:
            failed = True
            raise OSError('queue unavailable')
        write(path, data)

    try:
        board.post('start')
        wait_until(lambda: board.fake.requests)
        before = board.task(extra), board.task(second), board.state()['order']
        with monkeypatch.context() as patch:
            patch.setattr(session, '_atomic_write_json', fail_once)
            if operation == 'finish':
                release.set()
                wait_until(lambda: not board.state()['active'])
                assert board.state()['held'] and board.task(first)['stage'] == 'stopped'
            elif operation == 'cancel':
                board.post('move', id=second, stage='prep', status=500)
            else:
                anchor = second if operation == 'reorder' else None
                board.post('move', id=extra, stage='queued', anchor=anchor, status=500)
        assert failed and (board.task(extra), board.task(second), board.state()['order']) == before
        assert [r['id'] for r in board.state()['rows'] if r['stage'] == 'queued'][0] == second
    finally:
        release.set()
    wait_until(lambda: not board.state()['active'])
    board.client.close()
    board.client = Client(Path(board.path))
    expected = ['EXEC_A'] if operation == 'finish' else ['EXEC_A', 'EXEC_B']
    if operation == 'reorder':
        expected.append('EXEC_C')
    assert [r['input'][-1]['content'][-1]['text'][-6:] for r in board.fake.requests] == expected
    assert board.task(extra)['stage'] == ('done' if operation == 'reorder' else 'prep')


@pytest.mark.parametrize('fault', ['first', 'last', 'layout'])
def test_switch_restores_schedules_and_all_bindings_before_retry(board, tmp_path, monkeypatch, fault):
    managers = sorted([board.create(), board.create()])
    queued = board.create()
    board.queue(queued)
    hub = board.client.hub
    store = hub.scheduler.store
    for sid in managers:
        board.post('pin', id=sid)
        hub.scheduler.api('save', dict(session=sid, kind='delay', interval=900, prompt='later', confirm='conversation'))
    before = board.state()
    plans = {sid: store._read(sid) for sid in managers}
    change = switch_target(board, tmp_path / 'next')
    events = []
    for sid in [*managers, queued]:
        hub.controller(sid).listeners.append(lambda event: events.append(event['type']))
    write = session._atomic_write_json

    def fail(path, value):
        if fault == 'layout' and path.name == 'conversation-tree.json':
            raise OSError('layout unavailable')
        if fault != 'layout' and path == store._file(managers[0 if fault == 'first' else -1]):
            raise OSError('schedule unavailable')
        write(path, value)

    with monkeypatch.context() as patch:
        patch.setattr(session, '_atomic_write_json', fail)
        board.post('switch', status=500, **change)
    assert 'worktree' not in events
    for reopen in (False, True):
        if reopen:
            board.client.close()
            board.client = Client(Path(board.path))
            hub = board.client.hub
            store = hub.scheduler.store
        assert board.state() == before
        for sid in [*managers, queued]:
            c = hub.controller(sid)
            assert c.cwd == c.snaps.workdir == Path(board.path)
            assert session.info(c.dir)['cwd'] == board.config(sid)['workdir'] == board.path
            assert workbench.read_json(c.dir / 'worktree.json')['cwd'] == board.path
        assert {sid: store._read(sid) for sid in managers} == plans
    board.post('switch', **change)
    assert board.state()['worktree'] == change['target'] and board.state()['order'] == before['order']
    for sid in managers:
        plan = store.get(sid)
        assert plan['state'] == 'paused' and plan['due'] is None and plan['spec'] == plans[sid]['spec']
        assert board.client.request('/api/scheduler/run', dict(session=sid, revision=plan['revision']))[0] == 409
    assert board.task(queued)['stage'] == 'queued' and not board.fake.requests
