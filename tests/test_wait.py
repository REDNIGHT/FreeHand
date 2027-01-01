"""Conditional follow-ups use the normal message API, without taking a model turn while waiting."""
import base64
from contextlib import closing
import json
import threading

import pytest

from fakes import FakeResponses, call, say
from freehand import server
from freehand.commands import wait
from repl_driver import wait_until
from test_web_server_extras import PNG, _client


def with_references(text, *targets):
    return {'text': text, 'references': [t.dir.name for t in targets], 'reference_offsets': [len(text)] * len(targets)}


def test_wait_chain_and_ordinary_turns(tmp_path, monkeypatch):
    assert wait.CHECK_SECONDS == 5
    monkeypatch.setattr(wait, 'CHECK_SECONDS', 0.05)
    release = threading.Event()

    def slow(body):
        release.wait(15)
        return [say('done')]

    model = FakeResponses([slow, [say('normal')], [say('second')], [say('third')]])
    client = _client(tmp_path, model.url)
    try:
        a, b, c, d = [client.hub.create(client.hub.cwd) for _ in range(4)]
        a.send('first')
        wait_until(lambda: len(model.requests) == 1, what='first turn')
        at = f'/api/sessions/{b.dir.name}/message'
        request = with_references('/wait\n/review changes ', a, d, a)
        request['images'] = [{'name': 'a.png', 'data': base64.b64encode(PNG).decode()}]
        assert client.request(at, request) == (200, {'result': 'queued'})
        assert not b.busy and not server.history(b.dir)
        entry, = b.state()['queued_messages']
        assert entry['busy'] == [a.dir.name] and entry['images'][0]['name'] == 'a.png'
        assert entry['command']['kinds'] == {'wait': 'builtin', 'review': 'builtin'}
        assert client.request(at, request)[0] == 409
        later = with_references('/wait third task ', b)
        assert client.request(f'/api/sessions/{c.dir.name}/message', later)[1]['result'] == 'queued'
        cycle = with_references('/wait cycle ', c)
        assert '循环' in client.request(f'/api/sessions/{a.dir.name}/message', cycle)[1]['error']
        current = f'/api/sessions/{a.dir.name}'
        own = with_references('/wait after my turn ', d)
        assert client.request(current + '/message', own)[1]['result'] == 'queued'
        assert a.wait_message.entry['busy'] == [] and not a.waiting
        assert client.request(current + '/unqueue', {'queue_id': a.wait_message.entry['id']})[0] == 200
        assert client.request(at, {'text': 'ordinary message'})[1]['result'] == 'started'
        wait_until(lambda: not b.busy, what='ordinary message')
        assert b.state()['queued_messages'] == [entry] and len(model.requests) == 2
        release.set()
        wait_until(lambda: len(model.requests) == 4 and not c.busy, what='chain')
        second, third = [json.dumps(r['input']) for r in model.requests[2:]]
        assert 'changes' in second and '/wait' not in second and '/review changes' not in second
        assert 'input_image' in second and a.dir.name in second and d.dir.name in second
        assert 'third task' in third and b.dir.name in third
        assert not b.wait_message and not c.wait_message
        assert server.history(b.dir)[-2]['text'] == entry['text']
    finally:
        release.set()
        client.close()
        model.close()


def test_wait_validation_deleted_target_withdrawal_and_override(tmp_path, isolated_home, monkeypatch):
    monkeypatch.setattr(wait, 'CHECK_SECONDS', 0.05)
    model = FakeResponses([[say('immediate')], [say('custom')]])
    client = _client(tmp_path, model.url)
    try:
        a, b = [client.hub.create(client.hub.cwd) for _ in range(2)]
        at = f'/api/sessions/{b.dir.name}'
        req = with_references('/wait go ', a)
        for invalid in [with_references('/wait go'), with_references('/wait go ', b), with_references('/wait ', a),
                        {'text': 'go', 'references': [a.dir.name]}, {**req, 'reference_offsets': [99]}]:
            assert client.request(at + '/message', invalid)[0] == 409
        assert not model.requests and not b.wait_message and not server.history(b.dir)
        assert client.request(at + '/message', req)[1]['result'] == 'started'
        wait_until(lambda: not b.busy, what='immediate turn')
        assert '/wait' not in json.dumps(model.requests[0]['input'])
        a.busy = True
        assert client.request(at + '/message', req)[1]['result'] == 'queued'
        queue_id = b.wait_message.entry['id']
        monkeypatch.setattr(server, 'MAX_IDLE_CONTROLLERS', 1)

        def check_retained():
            idle = client.hub.create(None)
            client.hub.create(None)
            assert idle.closed
            assert client.hub.controller(b.dir.name) is b
            assert b.wait_message.entry['id'] == queue_id

        check_retained()
        assert b.wait_message.entry['busy'] == [a.dir.name]
        with client.hub.waits.lock:
            a.busy = False
            client.hub.remove(a.dir.name)
        wait_until(lambda: b.wait_message.entry.get('error'), what='deleted reference')
        check_retained()
        assert b.wait_message.entry['error'] and len(model.requests) == 1
        assert client.request(at + '/unqueue', {'queue_id': queue_id})[0] == 200
        assert not b.state()['queued_messages']
        mine = isolated_home / 'commands'
        mine.mkdir(exist_ok=True)
        (mine / 'wait.md').write_text('custom $ARGUMENTS')
        assert client.request(at + '/message', {'text': '/wait now'})[1]['result'] == 'started'
        wait_until(lambda: not b.busy, what='custom command')
        assert 'custom now' in json.dumps(model.requests[1]['input'])
    finally:
        client.close()
        model.close()


@pytest.mark.parametrize('withdraw', [False, True])
def test_wait_template_runs_only_in_its_original_checkout(tmp_path, monkeypatch, withdraw):
    from test_gitflow import linked, switch

    monkeypatch.setattr(wait, 'CHECK_SECONDS', 0.05)
    script = [[call('bash', 1, command='pwd', description='Check folder')], [say('done')]]
    with closing(FakeResponses(script)) as model, closing(_client(tmp_path, model.url)) as client:
        main, other, sid = linked(client)
        for root, marker in [(main, 'MAIN-TEMPLATE'), (other, 'OTHER-TEMPLATE')]:
            commands = root / '.freehand' / 'commands'
            commands.mkdir(parents=True)
            (commands / 'where.md').write_text(marker + ' $ARGUMENTS')
        c = client.hub.controller(sid)
        target = client.hub.create(main)
        target.busy = True
        at = f'/api/sessions/{sid}'
        message = with_references('/wait /where check ', target)
        assert client.request(at + '/message', message)[1]['result'] == 'queued'
        assert switch(client, sid, main, other)[0] == 409
        assert c.cwd == main and c.wait_message and not model.requests
        if withdraw:
            assert client.request(at + '/unqueue', {'queue_id': c.wait_message.entry['id']})[0] == 200
            assert switch(client, sid, main, other)[0] == 200
            assert client.request(at + '/message', message)[1]['result'] == 'queued'
        target.busy = False
        wait_until(lambda: not c.wait_message and not c.busy, what='waiting command')
        assert len(model.requests) == 2
        assert ('OTHER-TEMPLATE' if withdraw else 'MAIN-TEMPLATE') in str(model.requests[0]['input'])
        output, = [i['output'] for i in model.requests[1]['input'] if i['type'] == 'function_call_output']
        assert str(other if withdraw else main) in output
