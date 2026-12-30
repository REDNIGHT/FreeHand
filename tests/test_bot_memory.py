"""Only a Bot panel click turns an ordinary chat reply into an editable memory preview."""
import json

from fakes import say
from freehand import bot_panel
from test_bot_panel import call as bot, enabled
from freehand.extensions import bot_memory
from repl_driver import wait_until
import test_workbench as wb
from test_workspace_context import model as responses

client = wb.client
model = responses


def test_organize_is_a_normal_turn_with_prior_context_and_explicit_apply(client, model):
    sid = enabled(client)
    c = client.hub.controller(sid)
    model.script[:] = [[say('普通回复')]] * 5 + [[say('整理完成。\n```memory\n用中文回复\n```')]]
    for n in range(5):
        assert c.turn(f'历史问题 {n}', [])
    assert bot(client, sid, action='duty', text='审查')[0] == 200
    assert bot(client, sid, action='organize', original='') == (200, {'memory': '用中文回复'})
    wait_until(lambda: not c.busy)
    request = model.requests[-1]
    assert len(model.requests) == 6
    tools = model.requests[0]['tools']
    assert any(t['name'] == 'request_user_input' for t in tools)
    assert request['tools'] == [t for t in tools if t['name'] != 'request_user_input']
    assert '历史问题 0' in json.dumps(request['input'], ensure_ascii=False)
    assert '审查' in request['instructions'] and bot_memory.TITLE in request['input'][-1]['content'][0]['text']
    assert '保留原有 /命令、/技能名、//网络技能 引用和使用条件' in request['input'][-1]['content'][0]['text']
    assert c.asked()[-1]['display']['text'] == bot_memory.TITLE and not c.listeners
    assert bot_panel.load(c.dir)['memory'] == ''
    assert bot(client, sid, action='apply-memory', original='', text='编辑后的结果')[0] == 200
    assert bot_panel.load(c.dir)['memory'] == '编辑后的结果'
    assert len(model.requests) == 6


def test_no_auto_collection_stale_or_disabled_updates(client, model):
    sid = enabled(client)
    assert bot(client, sid, action='organize', original='')[0] == 409
    assert bot(client, sid, action='memory', text='原文')[0] == 200
    assert bot(client, sid, action='organize', original='旧版本')[0] == 409
    assert bot(client, sid, action='apply-memory', original='旧版本', text='覆盖')[0] == 409
    assert bot(client, sid, action='apply-memory', original='原文', text='x' * 2001)[0] == 409
    bot(client, sid, action='set-enabled', enabled=False)
    assert bot(client, sid, action='organize', original='原文')[0] == 409
    assert bot(client, sid, action='apply-memory', original='原文', text='覆盖')[0] == 409
    assert bot_panel.load(client.hub.controller(sid).dir)['memory'] == '原文'
    assert not model.requests


def test_only_the_organizing_turn_can_propose_memory(client, model):
    sid = enabled(client)
    c = client.hub.controller(sid)
    memory = '需要整理' * 600
    assert bot(client, sid, action='memory', text=memory)[0] == 200
    model.script[:] = [[say('```memory\n普通回复\n```')], [say('没有建议')],
                       [say('```memory\n' + 'x' * 2001 + '\n```')]]
    assert c.turn('普通问题', [])
    for _ in range(2):
        assert bot(client, sid, action='organize', original=memory)[0] == 409
        wait_until(lambda: not c.busy)
        assert bot_panel.load(c.dir)['memory'] == memory and not c.listeners
    assert memory in model.requests[1]['input'][-1]['content'][0]['text']
    assert len(model.requests) == 3


def test_busy_or_rejected_turn_does_not_leave_a_listener(client, model, monkeypatch):
    sid = enabled(client)
    c = client.hub.controller(sid)
    bot(client, sid, action='memory', text='原文')
    with monkeypatch.context() as patch:
        patch.setattr(c, 'busy', True)
        assert bot(client, sid, action='organize', original='原文')[0] == 409
        assert not c.waiting and not c.listeners

    def reject(*args, **kwargs):
        raise ValueError('拒绝发送')

    monkeypatch.setattr(c, 'send', reject)
    assert bot(client, sid, action='organize', original='原文')[0] == 409
    assert not c.listeners and not model.requests
