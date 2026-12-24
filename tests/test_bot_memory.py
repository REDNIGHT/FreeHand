"""Manual Bot memory suggestions never run a chat turn or replace notes without an explicit apply."""
import json

from fakes import call, say
from freehand import bot_panel
from test_bot_panel import call as bot, enabled
from test_trim import history, record
import test_workbench as wb
from test_workspace_context import model as responses

client = wb.client
model = responses


def test_memory_uses_only_recent_display_text_and_requires_apply(client, model, tmp_path):
    folder = history(tmp_path)
    sid = folder.name
    record(folder, 'reasoning', text='private reasoning')
    assert bot(client, sid, action='set-enabled', enabled=True)[0] == 200
    assert bot(client, sid, action='duty', text='审查')[0] == 200
    transcript = (folder / 'transcript.json').read_bytes()
    model.script[0] = [say(json.dumps({'memory': '用中文回复'}))]
    assert bot(client, sid, action='organize', original='') == (200, {'memory': '用中文回复'})
    request, = model.requests
    assert request['tools'] == [] and len(request['input']) == 1
    text = request['input'][0]['content'][0]['text']
    data = json.loads(text)
    assert data['memory'] == '' and data['duty'] == '审查'
    assert len(data['recent']) == 8 and data['recent'][-1] == {'role': 'assistant', 'text': 'Reply 4'}
    assert all(s not in text for s in ['private reasoning', 'private tool output', 'Question 0', 'image_url'])
    assert bot_panel.load(folder)['memory'] == ''
    assert bot(client, sid, action='apply-memory', original='', text='编辑后的结果')[0] == 200
    assert bot_panel.load(folder)['memory'] == '编辑后的结果'
    assert (folder / 'transcript.json').read_bytes() == transcript
    assert len(model.requests) == 1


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


def test_bad_or_oversized_suggestions_never_replace_memory(client, model):
    sid = enabled(client)
    folder = client.hub.controller(sid).dir
    memory = '需要整理' * 600
    assert bot(client, sid, action='memory', text=memory)[0] == 200
    model.script[:] = [[call('bash', 1, command='pwd')], [say('invalid')], [say('{"memory":""}')],
                       [say(json.dumps({'memory': 'x' * 2001}))]]
    for i in range(4):
        assert bot(client, sid, action='organize', original=memory)[0] == 409
        assert len(model.requests) == i + 1 and bot_panel.load(folder)['memory'] == memory
    assert json.loads(model.requests[0]['input'][0]['content'][0]['text'])['memory'] == memory
