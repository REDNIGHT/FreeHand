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


@pytest.mark.parametrize('busy', [True, False])
def test_not_started_turn_does_not_reserve_the_next_image_or_rewind_position(client, model, busy):
    from freehand import control
    from freehand.runtime.agent import Agent
    from test_web_server_extras import PNG

    c = client.hub.controller(wb.create(client))
    if busy:
        with Agent(c.dir)._session_lock():
            assert not c.turn('not started', [('old.png', PNG + b'old')])
        c.elsewhere = False
    else:
        c.agent.cancel()
        c.busy = True
        c.work('not started', [('old.png', PNG + b'old')])
        returned, = c.pending_returns.values()
        assert returned['texts'] == ['not started'] and returned['images'][0]['name'] == 'old.png'
        c.agent.reset_cancel()
    c._wait_snapshot()
    assert not model.requests and not c.messages() and not c.asked() and not c.snaps.entries()
    assert c.turn('delivered', [('new.png', PNG + b'new')])
    c._wait_snapshot()
    user, = [event for event in control.history(c.dir) if event['type'] == 'user']
    assert (c.dir / 'images' / user['pictures'][0]).read_bytes() == PNG + b'new'
    assert len(c.messages()) == 1 and '<environment>' in str(model.requests[0]['input'])


def test_missing_last_image_leaves_a_hole_after_sending_another(client, model):
    from freehand import control
    from test_web_server_extras import PNG

    c = client.hub.controller(wb.create(client))
    assert c.turn('first', [('lost.png', PNG)])
    (c.dir / 'images' / '0001.png').unlink()
    assert c.turn('second', [('actual.png', PNG + b'new')])
    c._wait_snapshot()
    visible = [event['pictures'] for event in control.history(c.dir) if event['type'] == 'user']
    assert visible == [[], ['0002.png']]
    assert (c.dir / 'images' / '0002.png').read_bytes() == PNG + b'new'


@pytest.mark.parametrize('message', ['/merge inbound', '/review A /merge inbound', '/commit only'])
def test_failed_message_retry_uses_the_command_identity_even_after_reopen(client, model, message, monkeypatch):
    import fakes
    import test_merge_target as targets
    from freehand import control
    from freehand.extensions import auto_merge

    targets.repo(client.hub.cwd)
    c = targets.worktree_controller(client, 'retry-command')
    sid = c.dir.name
    state = targets.status(client, c)
    assert wb.post(client, 'ai-commit', sid, expected_cwd=str(c.cwd), root=str(c.cwd),
                   branch=state['branch'], aiCommit=True)[0] == 200
    def rejected(handler, *args):
        fakes.send_json(handler, 400, {'error': {'message': 'test interruption'}})

    with monkeypatch.context() as patch:
        patch.setattr(fakes, 'send_sse', rejected)
        assert client.request('/api/sessions/' + sid + '/message', {'text': message})[0] == 200
        c.worker.join(15)
    c._wait_snapshot()
    assert c.agent.can_resume(1) and len(model.requests) == 1
    c.closed = True
    resumed = control.Controller(c.dir, c.cwd)
    try:
        resumed.send(control.Resume(1))
        resumed.worker.join(15)
        resumed._wait_snapshot()
        assert len(model.requests) == 2 and resumed.asked_count() == 1
        for req in model.requests:
            assert '<ai_commit>' not in req['instructions']
            assert (auto_merge.MANUAL in req['instructions']) == ('/merge' in message)
    finally:
        resumed.closed = True
