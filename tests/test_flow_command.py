"""Exercise the project-scoped flow CLI through the local workbench, never a real provider."""
import io
import json
from pathlib import Path
import sys
import threading

import pytest

from fakes import say
from freehand import cli, daemon, session, task_panel, vcs
from freehand.extensions import read_only
from repl_driver import wait_until
from test_workflow import board as board_fixture, hg_repo as hg_fixture
from test_workbench import create, git

board = board_fixture
hg_repo = hg_fixture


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


def test_flow_identity_follows_pinning_without_entering_history(board):
    sid = board.create()
    c = board.client.hub.controller(sid)
    command = session.own_command()
    task = f'\n\n当前对话属于工作流，可通过 `{command} flow --help` 查询相关流和对话信息。'

    def check_turn(expected):
        base = c.agent.prompt
        c.send('继续讨论')
        wait_until(lambda: not c.busy)
        request = board.fake.requests[-1]
        if expected == 'manager':
            prompt = request['instructions']
            assert read_only.PROMPT not in prompt and '置顶管理对话' in prompt
            assert f'`{command} flow doc --help`' in prompt and f'`{command} flow task --help`' in prompt
            assert '不得直接编辑任务文件' in prompt
            assert c.agent.cfg['read_only'] and c.agent.pre_bash_hook('rm file') == read_only.BLOCKED
            assert not c.agent.pre_bash_hook(f'printf %s notes | {command} flow doc docs/todo/x.md --write new')
        else:
            assert request['instructions'] == base + expected
        assert c.agent.prompt == base and 'flow --help' not in str(request['input'])

    board.client.hub.flag(sid, 'pinned', True)  # Sidebar pinning does not make a flow manager.
    check_turn(task)
    board.post('pin', id=sid)
    check_turn('manager')
    board.post('unpin', id=sid)
    check_turn(task)
    board.post('delete')
    check_turn('')
    assert 'flow --help' not in (c.dir / 'transcript.json').read_text(encoding='utf-8')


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
        assert 'flow --help' in board.fake.requests[0]['instructions']
        assert 'flow --help' not in str(board.fake.requests[0]['input'])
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
    flow(sid, 'doc', 'docs/todo/a.md', '--write', 'new', text='disabled', error='active desktop')
    parent.busy = True
    parent.checkout_turn = object()
    for target in (outside, old, sid):
        flow(sid, 'config', target, error='in your flow')
        flow(sid, 'config', target, '--compact', 'off', error='in your flow')
        flow(sid, 'queue', target, error='in your flow')
        flow(sid, 'move', target, 'done', error='in your flow')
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
    for op in ('start', 'pause', 'resume'):
        flow(sid, op, error='pinned')
    flow(sid, 'create', 'not pinned', error='pinned')
    flow(sid, 'doc', 'docs/todo/a.md', '--write', 'new', text='disabled', error='pinned')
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
    assert '当前对话属于工作流' in board.fake.requests[-1]['instructions']


@pytest.fixture
def manager(board):
    sid = board.create()
    board.post('pin', id=sid)
    parent = board.client.hub.controller(sid)
    parent.busy = True
    parent.checkout_turn = object()
    return sid


@pytest.mark.parametrize('board', ['git', 'hg'], indirect=True)
def test_flow_creation_uses_pinned_settings_not_new_global_defaults(board, flow, manager):
    from freehand import workflow
    parent = board.client.hub.controller(manager)
    parent.configure('session_compaction', dict(enabled=False, threshold_percent=62.5), between_turns=True)
    cfg = parent.agent.cfg
    session.save_setting('model', 'different-default')
    defaults = session.read_settings()
    task = flow(manager, 'create', '实现搜索')['id']
    info = flow(manager, 'config', task)
    assert info['title'] == '实现搜索' and info['run'] == workflow.RUN
    assert info['model'] == cfg['model'] and info['connection'] == cfg['connection_id']
    assert info['effort'] == cfg['reasoning_effort']
    assert info['compaction'] == dict(enabled=False, threshold_tokens=round(cfg['context_window'] * .625))
    assert 'compaction_percent' not in board.config(task)
    assert board.config(task)['read_only'] and info['stage'] == 'prep'
    assert not board.fake.requests and session.read_settings() == defaults


def test_flow_create_rejects_changed_branch_before_creating_task(board, flow, manager):
    git(board.path, 'switch', '-c', 'temporary')
    flow(manager, 'create', '检查排序', error='temporary')
    flow(manager, 'doc', 'docs/todo/a.md', '--write', 'new', text='disabled', error='temporary')
    assert [r['id'] for r in board.state()['rows']] == [manager]


def test_create_and_edit_flow_options(board, flow, manager):
    parent = board.client.hub.controller(manager)
    cfg = parent.agent.cfg
    key = f"{cfg['provider']}/{cfg['model']}"
    budgets = {key: dict(threshold_tokens=1000, reserve_tokens=500)}
    parent.configure('session_compaction', dict(enabled=False, threshold_tokens=9999, model_overrides=budgets),
                     between_turns=True)
    defaults = session.read_settings()
    message = '按方案实现。\n运行测试。'
    task = flow(manager, 'create', '实现搜索', '--run', '-', '--compact', '65.5%', text=message)['id']
    child = board.client.hub.controller(task)
    assert child.state()['compaction_status']['threshold_tokens'] == int(child.state()['context_window'] * .655 + .5)
    assert child.state()['compaction_status']['reserve_tokens'] == 500
    assert flow(manager, 'config', task)['run'] == message
    flow(manager, 'queue', task)
    queued = board.task(task)['queued_at']
    flow(manager, 'config', task, '--compact', '58000', '--run', '按最新方案执行')
    assert board.task(task)['queued_at'] == queued
    detail = flow(manager, 'config', task)
    assert detail['compaction']['threshold_tokens'] == 58000 and 'threshold_percent' not in detail['compaction']
    assert detail['stage'] == 'queued' and detail['run'] == '按最新方案执行'
    flow(manager, 'config', task, '--compact', 'off')
    assert not child.state()['compaction']['enabled']
    flow(manager, 'config', task, '--compact', 'auto')
    assert child.state()['compaction']['enabled'] and child.state()['compaction']['threshold_tokens'] is None
    assert not board.fake.requests and session.read_settings() == defaults
    assert not parent.state()['compaction']['enabled']
    board.post('start')
    wait_until(lambda: board.task(task)['stage'] == 'done')
    assert '按最新方案执行' in str(board.fake.requests[0]['input'])
    flow(manager, 'config', task, '--run', '-', text='下次再执行')
    assert board.task(task)['run'] == '下次再执行'


def test_invalid_flow_settings_leave_no_task_or_partial_edit(board, flow, manager):
    task = board.create()
    before = board.config(task), board.task(task)
    for flag, value, error in [('--connection', 'missing-profile', 'not found'), ('--model', 'missing model', 'Model'),
                               ('--effort', 'invalid', 'effort'), ('--compact', '101%', '100'),
                               ('--run', ' ', 'non-empty'), ('--compact', '0', 'positive')]:
        flow(manager, 'create', '无效任务', flag, value, error=error)
    assert len(board.state()['rows']) == 2
    flow(manager, 'config', task, '--run', '不应保存', '--compact', 'bad', error='token count')
    assert (board.config(task), board.task(task)) == before
    child = board.client.hub.controller(task)
    child._save_config({'context_window': None})
    flow(manager, 'config', task, '--compact', '70%', error='Unknown context window')
    flow(manager, 'config', task, '--compact', '32000')
    assert board.config(task)['compaction']['threshold_tokens'] == 32000
    assert not board.fake.requests


def test_flow_pending_changes_take_effect_between_turns(board, flow, manager):
    task = board.create()
    child = board.client.hub.controller(task)
    defaults = session.read_settings()
    before = board.config(task)
    effort = next(e for e in child.state()['efforts'] if e != before['reasoning_effort'])
    ready = threading.Event()
    board.fake.script[0] = lambda _: ready.wait(20) and [say('ok')]
    try:
        board.queue(task)
        board.post('start')
        wait_until(lambda: board.fake.requests)
        result = flow(manager, 'config', task, '--effort', effort, '--compact', '32000', '--run', '下次使用')
        assert result['pending'] and result['stage'] == 'running'
        info = flow(manager, 'config', task)
        assert info['pending']['effort'] == effort and info['effort'] == before['reasoning_effort']
        assert info['pending']['compaction']['threshold_tokens'] == 32000
        assert '下次使用' not in str(board.fake.requests[0])
    finally:
        ready.set()
    wait_until(lambda: board.task(task)['stage'] == 'done')
    after = flow(manager, 'config', task)
    assert 'pending' not in after and after['effort'] == effort and after['run'] == '下次使用'
    assert after['compaction']['threshold_tokens'] == 32000
    assert session.read_settings() == defaults


def test_flow_selects_saved_connection_by_name_or_id_and_applies_model_defaults(board, flow, manager):
    settings = session.load_settings()
    options = dict(small=dict(context_window=80000, reasoning_effort='low'),
                   large=dict(context_window=160000, reasoning_effort='high'))
    profile = dict(provider='openai-chat', api_base=board.fake.url, model='small', auth='none', model_options=options)
    settings.setdefault('connections', {})['dev'] = dict(name='开发', config=profile, models=['small', 'large'])
    session.write_settings(settings)
    defaults = session.read_settings()
    task = flow(manager, 'create', '实现搜索', '--connection', '开发', '--model', 'large', '--effort', 'medium',
                '--compact', '70%', '--run', '确认后执行')['id']
    detail = flow(manager, 'config', task)
    assert detail['connection'] == 'dev' and detail['model'] == 'large' and detail['effort'] == 'medium'
    assert detail['run'] == '确认后执行' and board.config(task)['compaction']['threshold_tokens'] == 112000
    assert 'api_base' not in str(detail) and 'model_options' not in str(detail)
    flow(manager, 'config', task, '--model', 'small')
    assert board.config(task)['compaction']['threshold_tokens'] == 112000
    assert 'compaction_percent' not in board.config(task)
    assert flow(manager, 'config', task)['effort'] == 'low'
    other = board.create()
    flow(manager, 'config', other, '--connection', 'dev')
    updated = flow(manager, 'config', other)
    assert updated['model'] == 'small' and updated['effort'] == 'low' and updated['connection'] == 'dev'
    flow(manager, 'config', other, '--model', 'large')
    assert flow(manager, 'config', other)['effort'] == 'high'
    assert session.read_settings() == defaults and not board.fake.requests


def test_manager_moves_tasks_and_orders_queue_by_execution(board, flow, manager):
    a, b, c = (board.create() for _ in range(3))

    def queue():
        return [r['id'] for r in flow(manager, 'show')['tasks'] if r['stage'] == 'queued']

    flow(manager, 'move', a, 'done')
    assert board.task(a)['stage'] == 'done' and not board.config(a)['read_only']
    flow(manager, 'move', a, 'prep')
    assert board.task(a)['stage'] == 'prep' and board.config(a)['read_only']
    flow(manager, 'move', a, 'queued')
    flow(manager, 'queue', b)
    flow(manager, 'move', c, 'done')
    flow(manager, 'queue', c, '--before', b, '--run', '-', text='只检查手机号注册')
    assert queue() == [a, c, b]
    saved = board.task(c)
    assert saved['run'] == '只检查手机号注册'
    flow(manager, 'queue', c, '--first')
    assert queue() == [c, a, b]
    flow(manager, 'queue', c, '--last')
    assert queue() == [a, b, c]
    flow(manager, 'queue', c, '--after', a)
    assert queue() == [a, c, b] and board.task(c) == saved
    flow(manager, 'move', c, 'prep')
    flow(manager, 'move', b, 'done')
    assert queue() == [a] and board.task(c)['queued_at'] is None
    assert board.task(c)['run'] == saved['run'] and board.task(b)['stage'] == 'done'
    assert not board.state()['active'] and not board.fake.requests


def test_manager_invalid_moves_leave_tasks_and_order_alone(board, flow, manager):
    a, b = board.create(), board.create()
    board.queue(a)
    before = board.task(a), board.task(b), board.state()['order']
    for target in (b, manager, 'missing'):
        flow(manager, 'queue', b, '--after', target, '--run', '不应保存', error='Flow changed')
    flow(manager, 'queue', a, '--before', a, error='Flow changed')
    flow(manager, 'queue', b, '--run', ' ', error='non-empty')
    child = board.client.hub.controller(b)
    child.stopping = True
    try:
        flow(manager, 'queue', b, '--first', '--run', '不应保存', error='Wait until idle')
    finally:
        child.stopping = False
    assert (board.task(a), board.task(b), board.state()['order']) == before
    assert not board.fake.requests


def test_manager_controls_flow_and_resumes_before_next_task(board, flow, manager):
    from freehand import workflow

    a, b = board.create(), board.create()
    board.queue(b)
    flow(manager, 'move', a, 'done')
    flow(manager, 'queue', a, '--first', '--run', '执行新版检查')
    release = threading.Event()
    board.fake.script[:] = [lambda _: release.wait(20) and [say('interrupted')], [say('resumed')], [say('next')]]
    flow(manager, 'resume', error='not paused')
    try:
        assert flow(manager, 'start')['running'] == a
        wait_until(lambda: board.fake.requests)
        assert '执行新版检查' in str(board.fake.requests[0]['input'])
        flow(manager, 'start', error='Already running')
        flow(manager, 'move', a, 'done', error='can be moved')
        assert not flow(manager, 'pause')['active']
        assert board.state()['held'] and board.task(a)['stop']['reason'] == 'paused'
        flow(manager, 'queue', a, error='can be moved')
    finally:
        release.set()
    wait_until(lambda: not board.client.hub.controller(a).busy)
    assert flow(manager, 'resume')['running'] == a
    wait_until(lambda: not board.state()['active'])
    assert workflow.RESUME in str(board.fake.requests[1]['input'])
    assert len(board.fake.requests) == 3 and board.task(a)['stage'] == board.task(b)['stage'] == 'done'


def test_start_receipt_with_and_without_a_queue_head(board, manager):
    def start():
        return board.client.request('/api/workbench/flow', dict(session=manager, op='start'))

    assert start() == (200, dict(flow=board.flow, active=False, running=None))
    assert not board.fake.requests
    task = board.create()
    board.queue(task)
    release = threading.Event()
    board.fake.script[0] = lambda _: release.wait(20) and [say('done')]
    try:
        assert start() == (200, dict(flow=board.flow, active=True, running=task))
        wait_until(lambda: board.fake.requests)
        assert board.task(task)['stage'] == 'running' and start()[0] == 409
    finally:
        release.set()
    wait_until(lambda: not board.state()['active'])
    assert board.task(task)['stage'] == 'done' and len(board.fake.requests) == 1


@pytest.mark.parametrize('operation', ['first', 'before', 'after', 'last', 'cancel', 'pause'])
def test_manager_changes_waiting_head_before_its_reply(board, flow, manager, operation):
    first, busy, next_task = [board.create() for _ in range(3)]
    finish, reply, release = [threading.Event() for _ in range(3)]
    board.fake.script[:] = [lambda _: finish.wait(20) and [say('first')],
                            lambda _: reply.wait(20) and [say('prepared')],
                            lambda _: release.wait(20) and [say('next')], [say('last')]]
    board.queue(first)
    try:
        board.post('start')
        wait_until(lambda: board.fake.requests)
        flow(manager, 'send', busy, text='prepare the old head')
        wait_until(lambda: len(board.fake.requests) == 2)
        board.queue(busy)
        board.queue(next_task)
        finish.set()
        wait_until(lambda: any(r.get('waiting') for r in board.state()['rows']))
        if operation == 'pause':
            flow(manager, 'pause')
            flow(manager, 'queue', next_task, '--first')
            assert board.state()['held'] and board.task(next_task)['stage'] == 'queued'
        else:
            args = {'first': ('queue', next_task, '--first'), 'before': ('queue', next_task, '--before', busy),
                    'after': ('queue', busy, '--after', next_task), 'last': ('queue', busy, '--last'),
                    'cancel': ('move', busy, 'prep')}
            flow(manager, *args[operation])
            assert board.task(next_task)['stage'] == 'running'
            wait_until(lambda: len(board.fake.requests) == 3)
        reply.set()
        board.client.hub.controller(busy).worker.join(5)
    finally:
        finish.set()
        reply.set()
        release.set()
    wait_until(lambda: not board.state()['active'])
    assert len(board.fake.requests) == (2 if operation == 'pause' else 3 if operation == 'cancel' else 4)


def test_failed_queue_with_run_preserves_message_and_mode(board, manager, monkeypatch):
    task = board.create()
    board.post('move', id=task, stage='done')
    before = board.task(task), board.config(task), board.state()['order']
    write = session._atomic_write_json

    def fail_order(path, data):
        if path.name == 'conversation-tree.json':
            raise OSError('queue unavailable')
        write(path, data)

    with monkeypatch.context() as patch:
        patch.setattr(session, '_atomic_write_json', fail_order)
        code, _ = board.client.request('/api/workbench/flow', dict(session=manager, op='queue', target=task,
                                                                  run='not accepted'))
        assert code == 500
    assert (board.task(task), board.config(task), board.state()['order']) == before
    assert board.client.hub.controller(task).workflow_stage == 'done'
    board.post('start')
    assert not board.fake.requests


def sources(board, text, fid=None):
    fid = fid or board.flow
    cwd = Path(next(f['worktree'] for f in board.flows() if f['id'] == fid))
    settings = task_panel.flow_settings(fid)
    current = task_panel.location(cwd, settings)
    task_panel.location(cwd, settings, dict(current, directory=text))


@pytest.mark.parametrize('board', ['git', 'hg'], indirect=True)
def test_pinned_doc_writes_immediately_while_flow_runs(board, flow, manager):
    sources(board, 'docs/todo；待办')
    assert flow(manager, 'doc')['directories'] == ['docs/todo', '待办']
    first, second = board.create(), board.create()
    board.queue(first)
    board.queue(second)
    release = threading.Event()
    board.fake.script[0] = lambda _: release.wait(30) and [say('finished')]
    name = 'docs/todo/设计/搜索.md'
    target = board.client.hub.cwd / name
    try:
        board.post('start')
        wait_until(lambda: board.fake.requests)
        before = board.state()
        assert before['active'] and board.task(first)['stage'] == 'running'
        assert flow(manager, 'doc', name) == dict(version='new', text=None)
        receipt = flow(manager, 'doc', name, '--write', 'new', text='# 搜索\r\n')
        assert target.read_bytes() == '# 搜索\r\n'.encode()
        previous = flow(manager, 'doc', name)
        assert previous == dict(receipt, text='# 搜索\r\n')
        flow(manager, 'doc', name, '--write', previous['version'], text='# 搜索\n- [ ] 验证\n')
        assert target.read_bytes() == '# 搜索\r\n- [ ] 验证\r\n'.encode()
        flow(manager, 'doc', name, '--write', previous['version'], text='stale', error='未覆盖')
        flow(manager, 'doc', name, '--write', 'new', text='duplicate', error='未覆盖')
        assert '验证' in target.read_text(encoding='utf-8')
        assert board.state() == before and board.task(second)['stage'] == 'queued'
        assert board.config(manager)['read_only'] and len(board.fake.requests) == 1
    finally:
        release.set()
    wait_until(lambda: not board.state()['active'])
    assert board.task(first)['stage'] == board.task(second)['stage'] == 'done'
    assert len(board.fake.requests) == 2
    root = board.client.hub.cwd
    if before['vcs'] == 'git':
        assert git(root, 'rev-parse', 'HEAD').strip() == board.source['node']
        assert not git(root, 'diff', '--cached', '--name-only').strip()
    else:
        assert vcs.hg(root, 'log', '-r', '.', '-T', '{node}') == board.source['node']
        assert not vcs.hg(root, 'status', '-a')


def test_pinned_doc_is_bound_to_the_current_flow_and_live_sources(board, flow):
    hub = board.client.hub
    side = board.post('add', directory='side', branch='feature/side', **board.source)['id']
    manager = board.post('create', flow=side)['id']
    board.post('pin', flow=side, id=manager)
    c = hub.controller(manager)
    c.busy = True
    c.checkout_turn = object()
    assert c.cwd != hub.cwd and flow(manager, 'doc') == {'directories': []}
    name = 'todo/开发.md'
    flow(manager, 'doc', name, '--write', 'new', text='outside', error='配置任务资料目录')
    sources(board, 'todo')
    assert flow(manager, 'doc')['directories'] == []
    sources(board, 'todo', side)
    version = flow(manager, 'doc', name, '--write', 'new', text='本流')['version']
    assert not (hub.cwd / name).exists() and (c.cwd / name).read_text(encoding='utf-8') == '本流'
    sources(board, '资料', side)
    flow(manager, 'doc', name, '--write', version, text='old location', error='配置任务资料目录')
    assert (c.cwd / name).read_text(encoding='utf-8') == '本流'
    status, _ = board.client.request('/api/workbench/flow', dict(session=manager, flow=board.flow, op='doc',
                                                                document='资料/a.md', write='new', text='other'))
    assert status == 409 and not (hub.cwd / '资料').exists() and not (c.cwd / '资料').exists()


def test_pinned_doc_rejects_non_documents_and_outside_paths(board, flow, manager):
    sources(board, 'docs/todo')
    root = Path(board.path)
    for name, error in [('docs/todo2/a.md', '配置任务资料目录'), ('docs/todo/../a.md', '普通子目录'),
                        ('docs/todo/a.txt', '.md file'), ('docs/todo/code.py', '.md file'),
                        ('docs/todo/AGENTS.md', 'instruction'), ('docs/todo/agents.MD', 'instruction'),
                        ('docs/todo/.git/config.md', '普通子目录'), ('docs/todo/.hg/x.md', '普通子目录'),
                        ('.tasks/active/a.md', 'Task data'), ('docs/todo/.tasks/a.md', 'Task data')]:
        flow(manager, 'doc', name, '--write', 'new', text='not allowed', error=error)
    assert not (root / 'docs').exists() and not (root / '.tasks').exists()
    folder = root / 'docs/todo'
    (folder / 'nested/.git').mkdir(parents=True)
    flow(manager, 'doc', 'docs/todo/nested/a.md', '--write', 'new', text='其他工作树', error='checkout')
    file = folder / 'broken.md'
    file.write_bytes(b'\xff')
    flow(manager, 'doc', 'docs/todo/broken.md', '--write', 'new', text='overwrite', error='decode')
    assert file.read_bytes() == b'\xff'


def test_pinned_doc_rejects_links(board, flow, manager, tmp_path):
    sources(board, 'docs/todo')
    folder = board.client.hub.cwd / 'docs/todo'
    folder.mkdir(parents=True)
    outside = tmp_path / 'outside.md'
    outside.write_text('original')
    try:
        (folder / 'link.md').symlink_to(outside)
        (folder / 'redirect').symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        pytest.skip('symlinks unavailable')
    flow(manager, 'doc', 'docs/todo/link.md', '--write', 'new', text='禁止写入链接', error='regular Markdown')
    flow(manager, 'doc', 'docs/todo/redirect/outside.md', '--write', 'new', text='禁止写入链接', error='link')
    assert outside.read_text() == 'original'


@pytest.mark.parametrize('board', ['git', 'hg'], indirect=True)
def test_pinned_doc_can_read_but_not_write_during_unresolved_merge(board, flow, manager):
    from test_vcs_review import git_conflict, hg_conflict

    root = board.client.hub.cwd
    sources(board, 'todo')
    name = 'todo/a.md'
    flow(manager, 'doc', name, '--write', 'new', text='保留原文')
    if board.state()['vcs'] == 'git':
        git_conflict(root)
    else:
        hg_conflict(root)
    original = flow(manager, 'doc', name)
    assert original['text'] == '保留原文'
    flow(manager, 'doc', name, '--write', original['version'], text='不可写入', error='merge conflicts')
    assert flow(manager, 'doc', name) == original
