"""Only a delivered turn consumes first-turn context, an undo position or a pending model choice."""
import json
import threading

import pytest

from fakes import say
from freehand import session
from repl_driver import wait_until
import test_workbench as wb
from test_workspace_context import model as scripted_model

client, model = wb.client, scripted_model


def test_failed_first_memory_preparation_preserves_the_initial_context(client, model):
    root = client.hub.cwd
    (root / 'AGENTS.md').write_text('independent project rule')
    c = client.hub.controller(wb.create(client))
    session.save_setting('project_memory', {str(root): {'enabled': True, 'memory': []}})
    c.send('unsubmitted')
    c.worker.join(10)
    c._wait_snapshot()
    assert c.last_turn['status'] == 'error' and not c.busy and not model.requests
    assert not c.messages() and not c.asked() and not c.snaps.entries()
    session.save_setting('project_memory', {})
    c.send('delivered')
    c.worker.join(10)
    c._wait_snapshot()
    assert [e['text'] for e in c.messages()] == ['delivered']
    assert len(model.requests) == 1 and 'independent project rule' in str(model.requests[0]['input'])


def test_history_read_failure_allows_a_real_retry_in_the_same_service(client, model, monkeypatch):
    c = client.hub.controller(wb.create(client))
    journal = c.dir / 'log' / 'journal.jsonl'
    original = type(journal).open

    def fail(path, *args, **kwargs):
        if path == journal and args == ('rb',):
            raise PermissionError('test history not readable')
        return original(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(type(journal), 'open', fail)
        with pytest.raises(OSError, match='history not readable'):
            c.send('no delivery')
    assert not c.busy and not c.waiting and not model.requests
    assert c.send('retry') == 'started'
    c.worker.join(10)
    assert not c.busy and len(model.requests) == 1 and [x['text'] for x in c.asked()] == ['retry']


def test_manual_queue_after_unattended_turn_restores_interactive_questions(client, model):
    release = threading.Event()
    model.script[:1] = [lambda _: release.wait(15) and [say('automated')]]
    c = client.hub.controller(wb.create(client))
    try:
        c.send('automatic', unattended=True)
        wait_until(lambda: bool(model.requests))
        assert c.send('manual', mode='queue') == 'queued'
    finally:
        release.set()
    c.worker.join(15)
    tools = [{t['name'] for t in request['tools']} for request in model.requests]
    assert len(tools) == 2 and 'request_user_input' not in tools[0] and 'request_user_input' in tools[1]


def test_window_edit_stays_with_displayed_model_when_queue_borrows_another(client, model):
    release = threading.Event()
    model.script[:1] = [lambda _: release.wait(15) and [say('initial')]]
    session.save_setting('model', 'gpt-6-astra')
    c = client.hub.controller(wb.create(client))
    try:
        c.send('first')
        wait_until(lambda: bool(model.requests))
        c.configure('session_window', 123456)
        c.configure('model', 'gpt-6.1-sol')
        c.send('second', mode='queue')
        c.configure('model', 'gpt-6-astra')
    finally:
        release.set()
    c.worker.join(15)
    assert [r['model'] for r in model.requests] == ['gpt-6-astra', 'gpt-6.1-sol']
    cfg = json.loads((c.dir / 'config.json').read_text())
    assert cfg['session_windows'] == {'current/gpt-6-astra': 123456}
    assert c.state()['model'] == 'gpt-6-astra' and c.state()['context_window'] == 123456
