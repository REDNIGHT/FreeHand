"""Drive the parent CLI through the local service. No worker talks to a model."""
from concurrent.futures import ThreadPoolExecutor
import io
import json
import sys
from types import SimpleNamespace

import pytest

from freehand import cli, daemon, session, usercommands
from freehand.commands import dispatch
from fakes import FakeResponses, say
from repl_driver import wait_until
from test_gitflow import repo
from test_server import Client
from test_user_input import QUESTIONS, ask, tool_results


@pytest.fixture
def team(tmp_path, monkeypatch, capsys):
    root = tmp_path / 'project'
    client = Client(root)
    session.set_trust(root, True)
    monkeypatch.setattr(daemon, 'read_state', lambda: dict(url=client.base, token=client.hub.token))

    def create():
        folder = session.create(root, interactive=True, web=True)
        return client.hub.controller(folder.name)

    parent, a, b = create(), create(), create()
    parent.busy = True
    parent.checkout_turn = object()
    monkeypatch.setenv('FREEHAND_SESSION', str(parent.dir))

    def run(*args, message='', success=True):
        monkeypatch.setattr(sys, 'stdin', io.StringIO(message))
        result = cli.main(['dispatch', *args])
        out, err = capsys.readouterr()
        assert result == (0 if success else 1), (err, out)
        assert not message or message not in out + err
        return json.loads(out) if out else None

    try:
        yield run, parent, a, b
    finally:
        client.close()


def test_worktree_handoff_then_follow_up_in_same_conversation(tmp_path, monkeypatch, capsys):
    root = tmp_path / 'project'
    root.mkdir()
    repo(root)
    monkeypatch.chdir(root)
    model = FakeResponses([[ask(wait=True)], [say('第一步已完成')], [say('已核实')]])
    session.save_setting('api_base', model.url)
    session.set_trust(root, True)
    client = Client(root)
    monkeypatch.setattr(daemon, 'read_state', lambda: dict(url=client.base, token=client.hub.token))
    parent = client.hub.controller(session.create(root, interactive=True, web=True).name)
    monkeypatch.setenv('FREEHAND_SESSION', str(parent.dir))

    def invoke(*args, text=''):
        monkeypatch.setattr(sys, 'stdin', io.StringIO(text))
        rc = cli.main(list(args))
        out, err = capsys.readouterr()
        assert rc == 0, err
        return json.loads(out)

    def turn(text, images):
        key = invoke('dispatch', 'start')['id']
        job = invoke('worktree', 'start', 'sample', text='执行第一步')
        assert job['parent'] == parent.dir.name
        sid = job['sid']
        child = client.hub.controller(sid)
        assert child.cwd != root
        invoke('dispatch', 'add', key, sid)
        wait_until(lambda: child.questions.snapshot(), what='member waiting on the question tool')
        state = invoke('dispatch', 'status', key)['members'][sid]
        request, = state['questions']
        assert state['state'] == 'waiting_input' and request['wait'] and request['questions'] == QUESTIONS
        answered = invoke('dispatch', 'answer', key, sid, request['id'], text='["CSV", "data.csv"]')
        assert answered == {'id': key, 'sid': sid, 'result': 'answered'}
        wait_until(lambda: not child.busy, what='first reply')
        assert invoke('dispatch', 'status', key)['members'][sid]['state'] == 'idle'
        assert invoke('dispatch', 'send', key, sid, text='继续核实')['result'] == 'started'
        wait_until(lambda: not child.busy, what='follow-up reply')
        assert invoke('dispatch', 'watch', key)['changed'] == [sid]
        assert invoke('dispatch', 'finish', key)['finished']
        return True

    try:
        parent.turn = turn
        parent.busy = True
        parent.work('dispatch', [])
        assert len(model.requests) == 3
        answer, = tool_results(model.requests[1])
        assert answer['status'] == 'answered' and [q['answer'] for q in answer['answers']] == ['CSV', 'data.csv']
        assert model.requests[-1]['input'][-1]['content'][0]['text'].endswith('继续核实')
    finally:
        client.close()
        model.close()


def test_panel_observes_only_public_member_status_without_consuming_changes(team, monkeypatch):
    run, parent, a, b = team
    monkeypatch.setattr(dispatch, 'time', SimpleNamespace(monotonic=lambda: 0))
    events = []
    parent.listeners.append(events.append)
    key = run('start', '--budget', '3600')['id']
    first, = events[-1]['dispatches']
    assert first['id'] == key and first['budget'] == 3600 and first['members'] == []
    session.set_title(a.dir, 'Export')
    a.busy = True
    a.questions.pending['ask'] = {'id': 'ask', 'wait': True, 'questions': QUESTIONS}
    run('add', key, a.dir.name, b.dir.name)
    member = {'id': a.dir.name, 'title': 'Export', 'state': 'waiting_input'}
    assert events[-1]['dispatches'][0]['members'][0] == member
    assert 'questions' not in str(events)
    run('remove', key, b.dir.name)
    assert events[-1]['dispatches'] == [{**first, 'members': [member]}]
    before = len(events)
    run('status', key)
    assert len(events) == before
    session.set_title(a.dir, 'Updated title')
    assert not run('status', key)['changed']
    assert events[-1]['dispatches'][0]['members'][0]['title'] == 'Updated title'
    a.questions.pending.clear()
    assert parent.opening_state()['dispatches'] == events[-1]['dispatches']
    assert run('watch', key)['changed'] == [a.dir.name]
    assert events[-1]['dispatches'][0]['members'][0]['state'] == 'running'
    other = run('start')['id']
    run('finish', key)
    last, = events[-1]['dispatches']
    assert last['id'] == other and last['budget'] is None
    run('finish', other)
    assert not events[-1]['dispatches'] and parent.state()['dispatches'] == []


def test_watch_only_registered_members_across_two_dispatches(team, monkeypatch):
    run, parent, a, b = team
    one, two = run('start')['id'], run('start')['id']
    assert one != two
    a.busy = b.busy = True
    run('add', one, a.dir.name)
    run('add', two, b.dir.name)
    sleeps = []

    def advance(seconds):
        sleeps.append(seconds)
        assert len(sleeps) <= 2
        if len(sleeps) == 1:
            b.busy = False
        else:
            a.busy = False
            a.emit({'type': 'turn_end', 'status': 'failed', 'summary': 'private result'})

    monkeypatch.setattr(dispatch, 'time', SimpleNamespace(monotonic=lambda: sum(sleeps), sleep=advance))
    result = run('watch', one)
    assert sleeps == [10, 10] and result['reason'] == 'changed'
    assert result['changed'] == [a.dir.name] and list(result['members']) == [a.dir.name]
    assert result['members'][a.dir.name]['state'] == 'failed' and 'private result' not in str(result)
    assert run('watch', two)['changed'] == [b.dir.name]
    assert run('watch', two)['reason'] == 'inactive'
    assert run('finish', one)['finished'] and two in parent.dispatches
    run('status', one, success=False)


def test_waiting_user_short_turn_and_removed_member(team):
    run, _, a, b = team
    key = run('start')['id']
    a.busy = b.busy = True
    run('add', key, a.dir.name, b.dir.name)
    a.questions.pending['ask'] = {'id': 'ask', 'wait': True, 'questions': QUESTIONS}
    change = run('watch', key)
    assert change['members'][a.dir.name] == {'state': 'waiting_input', 'questions': a.questions.snapshot()}
    assert change['members'][b.dir.name]['state'] == 'running'
    assert list(run('remove', key, a.dir.name)['members']) == [b.dir.name]
    b.busy = False
    assert run('watch', key)['changed'] == [b.dir.name]
    b.emit({'type': 'turn_end', 'status': 'replied'})
    assert run('watch', key)['changed'] == [b.dir.name]
    session.set_flag(b.dir, 'archived', True)
    assert run('watch', key)['members'][b.dir.name]['state'] == 'unavailable'
    run('send', key, b.dir.name, message='not sent', success=False)


def test_all_waiting_keep_polling_and_user_answer_wins(team, monkeypatch):
    run, _, a, b = team
    key = run('start')['id']
    for child in (a, b):
        child.busy = True
        child.questions.pending['q'] = {'id': 'q', 'wait': True, 'questions': QUESTIONS}
    run('add', key, a.dir.name, b.dir.name)
    sleeps = []

    def advance(seconds):
        sleeps.append(seconds)
        assert len(sleeps) == 1
        a.answer('q', ['JSON', 'chosen.json'])

    monkeypatch.setattr(dispatch, 'time', SimpleNamespace(monotonic=lambda: sum(sleeps), sleep=advance))
    state = run('watch', key)
    assert sleeps == [10] and state['changed'] == [a.dir.name]
    assert state['members'][a.dir.name] == {'state': 'running'}
    run('answer', key, a.dir.name, 'q', message='["CSV", "other.csv"]', success=False)
    assert a.questions.waiting['answers'][1]['answer'] == 'chosen.json'
    assert b.questions.snapshot() and not a.waiting


def test_watch_excludes_only_global_decision_wait_and_resumes_on_timeout(team, monkeypatch):
    run, parent, a, b = team
    now = [0]
    sleeps = []

    def tick(seconds):
        sleeps.append(seconds)
        assert len(sleeps) <= 4
        now[0] += seconds

    monkeypatch.setattr(dispatch, 'time', SimpleNamespace(monotonic=lambda: now[0], sleep=tick))
    key = run('start', '--budget', '20')['id']
    a.busy = b.busy = True
    a.questions.pending['q'] = {'id': 'q', 'wait': True, 'questions': QUESTIONS}
    run('add', key, a.dir.name, b.dir.name)
    assert run('watch', key, '--timeout', '10')['remaining'] == 10
    b.busy = False
    assert run('watch', key)['reason'] == 'changed'
    now[0] += 4  # The parent can still work even when none of the children can.
    assert run('status', key)['remaining'] == 6
    result = run('watch', key, '--timeout', '23')
    assert result['reason'] == 'timeout' and result['remaining'] == 6
    assert sleeps == [10, 10, 10, 3]
    assert not parent.state()['dispatches'][0]['paused']
    now[0] += 2
    assert run('status', key)['remaining'] == 4
    run('answer', key, a.dir.name, 'q', message='["CSV", "report.csv"]')
    now[0] += 4
    a.questions.pending['new'] = {'id': 'new', 'wait': True, 'questions': QUESTIONS}
    run('status', key)
    exhausted = run('watch', key)
    assert exhausted['reason'] == 'budget' and not exhausted['paused']
    run('send', key, b.dir.name, message='late', success=False)


def test_parent_input_ends_decision_wait_without_charging_the_wait(team, monkeypatch):
    run, parent, a, _ = team
    now = [0]

    def send_input(seconds):
        now[0] += seconds
        parent.waiting.append({'mode': 'steer', 'text': 'use CSV'})

    monkeypatch.setattr(dispatch, 'time', SimpleNamespace(monotonic=lambda: now[0], sleep=send_input))
    key = run('start', '--budget', '5')['id']
    a.busy = True
    a.questions.pending['q'] = {'id': 'q', 'wait': True, 'questions': QUESTIONS}
    run('add', key, a.dir.name)
    result = run('watch', key)
    assert now[0] == 10 and result['reason'] == 'input'
    assert result['remaining'] == 5 and not result['paused']


def test_blocking_parent_question_freezes_only_dispatches_without_active_work(team, monkeypatch):
    run, parent, a, _ = team
    now = [0]
    monkeypatch.setattr(dispatch, 'time', SimpleNamespace(monotonic=lambda: now[0]))
    one = run('start', '--budget', '30')['id']
    two = run('start', '--budget', '30')['id']
    a.busy = True
    run('add', two, a.dir.name)
    parent.questions({'questions': QUESTIONS}, lambda: None)
    now[0] += 5
    assert run('status', one)['remaining'] == 25
    request, = parent.questions.snapshot()
    with ThreadPoolExecutor(1) as executor:
        waiting = executor.submit(parent.questions, {'request_id': request['id'], 'wait': True}, lambda: None)
        try:
            wait_until(lambda: parent.questions.snapshot()[0]['wait'], what='parent waiting for a decision')
            now[0] += 60
            paused, active = parent.opening_state()['dispatches']
            assert paused['paused'] and paused['elapsed'] == 5 and not active['paused']
        finally:
            parent.answer(request['id'], ['CSV', 'report.csv'])
        assert json.loads(waiting.result())['status'] == 'answered'
    now[0] += 2
    assert run('status', one)['remaining'] == 23
    assert run('status', two)['remaining'] == 0
    assert not parent.state()['dispatches'][0]['paused']


def test_member_work_during_parent_question_is_charged_without_polling(team, monkeypatch):
    run, parent, a, b = team
    now = 0
    monkeypatch.setattr(dispatch, 'time', SimpleNamespace(monotonic=lambda: now))
    one, two = (run('start', '--budget', '10')['id'] for _ in range(2))
    a.busy = b.busy = True
    a.questions.pending['q'] = {'id': 'q', 'wait': True, 'questions': QUESTIONS}
    run('add', one, a.dir.name)
    run('add', two, b.dir.name)
    parent.questions({'questions': QUESTIONS}, lambda: None)
    request, = parent.questions.snapshot()
    with ThreadPoolExecutor(1) as executor:
        waiting = executor.submit(parent.questions, {'request_id': request['id'], 'wait': True}, lambda: None)
        try:
            wait_until(lambda: parent.questions.snapshot()[0]['wait'])
            now = 2
            a.answer('q', ['CSV', 'first.csv'])
            b.busy = False
            now = 14
            active, paused = parent.state()['dispatches']
            assert not active['paused'] and active['elapsed'] == 12
            assert paused['paused'] and paused['elapsed'] == 2
            a.busy = False
        finally:
            parent.answer(request['id'], ['CSV', 'parent.csv'])
        assert json.loads(waiting.result())['status'] == 'answered'
    assert run('watch', one)['reason'] == 'budget'
    result = run('watch', two)
    assert result['changed'] == [b.dir.name] and result['remaining'] == 8
    sent = []
    for child in (a, b):
        monkeypatch.setattr(child, 'send', lambda text: sent.append(text) or 'started')
    run('send', one, a.dir.name, message='expired', success=False)
    run('send', two, b.dir.name, message='in budget')
    assert sent == ['in budget']


def test_overlapping_member_work_is_counted_once_while_parent_waits(team, monkeypatch):
    run, parent, a, b = team
    now = 0
    monkeypatch.setattr(dispatch, 'time', SimpleNamespace(monotonic=lambda: now))
    key = run('start', '--budget', '20')['id']
    run('add', key, a.dir.name, b.dir.name)
    parent.questions.pending['q'] = {'id': 'q', 'wait': True, 'questions': QUESTIONS}
    parent.questions_changed()
    now = 3
    a.busy = True
    now = 6
    b.busy = True
    now = 8
    a.busy = False
    now = 12
    b.busy = False
    now = 40
    parent.answer('q', None)
    status = run('status', key)
    assert status['remaining'] == 11 and not status['changed']


def test_killed_watch_does_not_leave_the_clock_paused(team, monkeypatch):
    run, parent, a, _ = team
    now = [0]
    monkeypatch.setattr(dispatch, 'time', SimpleNamespace(monotonic=lambda: now[0]))
    key = run('start', '--budget', '10')['id']
    a.busy = True
    a.questions.pending['q'] = {'id': 'q', 'wait': True, 'questions': QUESTIONS}
    run('add', key, a.dir.name)
    data = dict(op='status', session=parent.dir.name, id=key, watching=True)
    assert parent.workbench.post('dispatch', data)['paused']
    now[0] += 30
    parent.observe('tool_end', {'name': 'bash', 'result': '[killed after 30s timeout]'})
    now[0] += 4
    assert run('status', key)['remaining'] == 6


def test_running_member_questions_change_without_leaking_withdrawn_drafts(team):
    run, _, a, _ = team
    a.busy = True
    key = run('start')['id']
    sid = a.dir.name
    run('add', key, sid)
    a.questions({'questions': QUESTIONS}, lambda: None)
    request, = a.questions.snapshot()
    first = run('watch', key)['members'][sid]
    assert first == {'state': 'running', 'questions': [request]}
    a.answer(request['id'], ['CSV', 'unpublished.csv'])
    a.unqueue('', a.state()['queued_messages'][0]['id'])
    assert 'draft' in a.questions.snapshot()[0]
    assert run('status', key)['members'][sid] == first
    a.questions({'questions': [{'title': 'New question?'}], 'append': True}, lambda: None)
    second = run('watch', key)['members'][sid]['questions']
    assert second[0] == request and len(second) == 2
    run('answer', key, sid, second[1]['id'], message='["second only"]')
    queued, = a.state()['queued']
    assert 'second only' in queued
    assert run('status', key)['members'][sid] == first


def test_answer_checks_membership_input_lock_body_and_budget(team, monkeypatch):
    run, parent, a, _ = team
    a.busy = True
    a.questions.pending['q'] = {'id': 'q', 'wait': True, 'questions': QUESTIONS}
    now = [0]
    monkeypatch.setattr(dispatch, 'time', SimpleNamespace(monotonic=lambda: now[0]))
    key = run('start', '--budget', '10')['id']
    args = 'answer', key, a.dir.name, 'q'
    valid = '["CSV", "report.csv"]'
    run(*args, message=valid, success=False)
    run('add', key, a.dir.name)
    for invalid in ('not json', 'null', '[]', '["CSV"]', '["CSV", " "]'):
        run(*args, message=invalid, success=False)
    a.agent.cfg['input_locked'] = True
    run(*args, message=valid, success=False)
    a.agent.cfg['input_locked'] = False
    parent.waiting.append({'mode': 'steer', 'text': 'wait'})
    run(*args, message=valid, success=False)
    parent.waiting.clear()
    now[0] = 10
    run(*args, message=valid, success=False)
    assert a.questions.snapshot() and not a.questions.ready.is_set()


def test_watch_defaults_to_five_minutes_without_changes(team, monkeypatch):
    run, _, a, _ = team
    sleeps = []
    monkeypatch.setattr(dispatch, 'time', SimpleNamespace(monotonic=lambda: sum(sleeps), sleep=sleeps.append))
    key = run('start')['id']
    a.busy = True
    run('add', key, a.dir.name)
    assert run('watch', key)['reason'] == 'timeout'
    assert sleeps == [10] * 30
    run('watch', key, '--timeout', '301', success=False)


def test_watch_bounds_and_shared_budget(team, monkeypatch):
    run, _, a, b = team
    sleeps = []
    monkeypatch.setattr(dispatch, 'time', SimpleNamespace(monotonic=lambda: sum(sleeps), sleep=sleeps.append))
    key = run('start', '--budget', '26')['id']
    a.busy = b.busy = True
    run('add', key, a.dir.name, b.dir.name)
    assert run('watch', key, '--timeout', '12')['reason'] == 'timeout'
    assert sleeps == [10, 2]
    assert run('watch', key)['reason'] == 'budget'
    assert sleeps == [10, 2, 10, 4]
    a.busy = False
    run('send', key, a.dir.name, message='over budget', success=False)
    assert run('finish', key)['finished'] and b.busy
    run('start', '--budget', '-2', success=False)


def test_add_is_atomic_and_scoped_to_active_parent(team, monkeypatch, tmp_path):
    run, parent, a, b = team
    other = session.create(tmp_path, interactive=True)
    key = run('start')['id']
    for sid in (other.name, parent.dir.name, 'missing', '../sessions'):
        run('add', key, a.dir.name, sid, success=False)
    assert run('status', key)['members'] == {}
    parent.stopping = True
    run('add', key, b.dir.name, success=False)
    parent.stopping = False
    parent.agent.cfg['read_only'] = True
    run('start', success=False)
    monkeypatch.setenv('FREEHAND_SESSION', str(a.dir))
    a.busy, a.checkout_turn = True, object()
    run('status', key, success=False)
    monkeypatch.delenv('FREEHAND_SESSION')
    run('start', success=False)


def test_send_only_idle_members_and_never_steer_or_queue(team, monkeypatch):
    run, parent, a, b = team
    sent = []

    def deliver(text):
        sent.append(text)
        a.busy = True
        return 'started'

    monkeypatch.setattr(a, 'send', deliver)
    key = run('start')['id']
    run('send', key, a.dir.name, message='unrelated', success=False)
    run('add', key, a.dir.name)
    a.agent.cfg['input_locked'] = True
    run('send', key, a.dir.name, message='locked', success=False)
    a.agent.cfg['input_locked'] = False
    assert run('send', key, a.dir.name, message='继续验证\n不要合并')['result'] == 'started'
    run('send', key, a.dir.name, message='busy', success=False)
    a.busy = False
    assert run('watch', key)['changed'] == [a.dir.name]
    assert sent == ['继续验证\n不要合并'] and not a.waiting
    assert not b.busy and not parent.waiting


def test_pending_input_and_interruption_yield_control_to_parent(team):
    run, parent, a, _ = team
    a.busy = True
    key = run('start')['id']
    run('add', key, a.dir.name)
    parent.waiting.append({'mode': 'steer', 'text': 'change course'})
    assert run('watch', key)['reason'] == 'input'
    parent.waiting.clear()
    a.busy = False
    a.emit({'type': 'turn_end', 'status': 'interrupted'})
    assert run('watch', key)['members'][a.dir.name]['state'] == 'interrupted'


def test_send_never_retries_when_response_is_lost(team, monkeypatch):
    run, _, a, _ = team
    key = run('start')['id']
    run('add', key, a.dir.name)
    sent = []
    monkeypatch.setattr(a, 'send', lambda text: sent.append(text) or 'started')
    call = daemon._call

    def dropped(server, path, *args, **kwargs):
        reply = call(server, path, *args, **kwargs)
        if path.endswith('/dispatch'):
            raise TimeoutError
        return reply

    monkeypatch.setattr(daemon, '_call', dropped)
    run('send', key, a.dir.name, message='send exactly once', success=False)
    assert sent == ['send exactly once']


@pytest.mark.parametrize('completed', [True, False])
def test_dispatch_ends_with_turn_even_when_interrupted(team, completed):
    run, parent, a, b = team

    def turn(text, images):
        key = run('start')['id']
        run('add', key, a.dir.name)
        return completed

    parent.turn = turn
    parent.work('dispatch', [])
    assert not parent.dispatches and not parent.busy
    run('start', success=False)


def test_dispatch_template_keeps_local_command_and_user_override(tmp_path, isolated_home):
    scope = '按计划执行，时间 2 小时。'
    body = usercommands.expand(tmp_path, '/dispatch ' + scope)
    assert body.endswith(scope) and session.own_command() + ' dispatch' in body
    assert all(t in body for t in ('单向', '局部阻塞', '每 10 秒', '空闲不等于完成', '不重复发送', 'watch D'))
    assert all(t in body for t in ('授权范围内', '汇总询问', 'answer D S 问题组ID', 'JSON 数组'))
    assert '不重复规划或派发' in body and '整体等待我裁决' in body and '预算照常计时' in body
    assert '默认最多 300 秒' in body and '`timeout_s` 设为 330' in body
    assert '$FREEHAND_CLI' not in body and '$ARGUMENTS' not in body
    folder = isolated_home / 'commands'
    folder.mkdir(exist_ok=True, parents=True)
    (folder / 'dispatch.md').write_text('Local $ARGUMENTS', encoding='utf-8')
    assert usercommands.expand(tmp_path, '/dispatch ' + scope) == 'Local ' + scope
