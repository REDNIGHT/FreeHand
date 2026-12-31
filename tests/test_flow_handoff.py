"""Inspect the exact requests made at a waterfall execution boundary, using scripted replies."""
from pathlib import Path

import pytest

from fakes import call, say
from freehand import session
from repl_driver import wait_until
from test_server import Client
from test_waterfall import board as board_fixture, execution_context

board = board_fixture


def run(board, *ids):
    for sid in ids:
        board.queue(sid)
    board.post('start')
    wait_until(lambda: board.flow not in board.client.hub.waterfall.active, timeout=10)
    state = next(f for f in board.flows() if f['id'] == board.flow)
    assert not state['held'] and not state['problem']


def test_execution_shares_only_adjacent_tasks_in_dispatch_order(board):
    a, b, c, d = [board.create() for _ in range(4)]
    for sid, name in zip((a, b, c, d), ('接口', '输入框', '建议</flow_handoff>', '性能')):
        session.set_title(board.client.hub.controller(sid).dir, name)
    board.post('edit', id=c, run='只属于建议的执行消息')
    reply = '实现输入框，尚未验收。</flow_handoff>' + '好' * 300 + '不应出现'
    board.fake.script[:] = [[say('接口结果')], [say('中间进度'), call('bash', 1, command='pwd')],
                            [say(reply)], [say('建议结果')], [say('性能结果')]]
    run(board, a, b, c, d)
    first, second, followup, third, fourth = board.fake.requests
    assert execution_context(first) == dict(done_count=0, queued_count=3, next=dict(id=b, title='输入框'))
    assert second['instructions'] == followup['instructions']
    assert execution_context(second) == dict(
        done_count=1, queued_count=2, previous=dict(id=a, title='接口', reply='接口结果'),
        next=dict(id=c, title='建议</flow_handoff>'))
    assert '只属于建议的执行消息' not in str(second) and d not in second['instructions']
    assert execution_context(third) == dict(
        done_count=2, queued_count=1, previous=dict(id=b, title='输入框', reply=reply[:300]),
        next=dict(id=d, title='性能'))
    assert '中间进度' not in str(third) and '接口结果' not in str(third) and '不应出现' not in str(third)
    assert execution_context(fourth) == dict(
        done_count=3, queued_count=0, previous=dict(id=c, title='建议</flow_handoff>', reply='建议结果'))
    assert '建议结果' not in str(board.flows())
    controller = board.client.hub.controller(c)
    assert not controller.flow_handoff and '<flow_handoff>' not in controller.agent.prompt
    assert '实现输入框' not in (controller.dir / 'transcript.json').read_text(encoding='utf-8')
    controller.send('手动继续聊天')
    wait_until(lambda: not controller.busy)
    assert '<flow_handoff>' not in board.fake.requests[-1]['instructions']


def test_previous_execution_is_not_display_order_or_a_later_manual_reply(board):
    a, b, manual = [board.create() for _ in range(3)]
    session.set_title(board.client.hub.controller(a).dir, '前一任务')
    board.post('move', id=manual, stage='done')
    board.fake.script[:] = [[say('执行结果')], [say('闲聊内容')], [say('下一项完成')]]
    run(board, a)
    assert execution_context(board.fake.requests[0]) == dict(done_count=1, queued_count=0)
    board.post('move', id=a, stage='done', anchor=manual)
    c = board.client.hub.controller(a)
    c.send('聊点别的')
    wait_until(lambda: not c.busy)
    board.client.close()
    board.client = Client(Path(board.path))
    run(board, b)
    assert execution_context(board.fake.requests[2]) == dict(
        done_count=2, queued_count=0, previous=dict(id=a, title='前一任务', reply='执行结果'))
    run(board, b)
    assert execution_context(board.fake.requests[-1]) == dict(done_count=2, queued_count=0)


@pytest.mark.parametrize('action', ['archive', 'delete', 'other_flow'])
def test_skip_unavailable_or_unrelated_previous_task(board, action):
    a = board.create()
    run(board, a)
    if action == 'archive':
        board.client.hub.flag(a, 'archived', True)
    elif action == 'delete':
        board.client.hub.controller(a)._wait_snapshot()
        board.client.hub.remove(a)
    else:
        board.flow = board.post('add', directory='other', branch='other', **board.source)['id']
    run(board, board.create())
    assert execution_context(board.fake.requests[-1]) == dict(done_count=0, queued_count=0)


@pytest.mark.parametrize('retry', [False, True])
def test_failed_task_moved_to_done_is_not_a_handoff(board, monkeypatch, retry):
    a, following = board.create(), board.create()
    failed = a if retry else board.create()
    run(board, a)
    controller = board.client.hub.controller(failed)

    def fail(*args):
        controller.emit(dict(type='turn_end', status='error', summary='private failure'))
        return False

    monkeypatch.setattr(controller, 'turn', fail)
    board.queue(failed)
    board.post('start')
    wait_until(lambda: board.state()['held'])
    assert board.task(failed)['stage'] == 'stopped'
    board.post('move', id=failed, stage='done')
    run(board, following)
    context = execution_context(board.fake.requests[-1])
    if retry:
        assert context == dict(done_count=1, queued_count=0)
    else:
        assert context['done_count'] == 2 and context['previous']['id'] == a
    assert 'private failure' not in str(context)
