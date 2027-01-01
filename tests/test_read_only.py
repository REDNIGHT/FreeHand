"""Application-level read-only mode: prompt and command checks are scoped to one conversation."""
import json

import pytest

from fakes import FakeResponses, call, say
from freehand import control, session
from freehand.extensions import read_only
import test_workbench as wb
from test_workspace_context import model as responses

client = wb.client
model = responses


@pytest.mark.parametrize('command', [
    'freehand worktree start fix -s', '/opt/bin/python3.12 -m freehand worktree start fix',
    'bash -lc "rm a"', 'ls | xargs -n 1 rm', 'hg commit',
    'rm file', 'cat a && mv a b', 'ls; /bin/cp a b', 'cat a # read\nrm a', 'ls | tee out', 'echo hi>file',
    'echo hi >> file', 'echo hi >& file', 'sed -i.bak s/a/b/ a', 'sed -Ei s/a/b/ a', 'perl -pi -e s/a/b/ a',
    'git -C dir reset --hard', 'git checkout main', 'git commit -m x', 'git diff --output=changes',
    'find . -delete', 'find . | xargs rm', 'env FOO=bar touch new', 'uv pip install x', 'python3 -m pip install x',
    'cat a || mkdir dir', 'ls\nsudo chmod 755 file', 'git branch -D feature', 'npm install', 'apply_patch',
])
def test_writes(command):
    assert read_only.blocked(command)


@pytest.mark.parametrize('command', [
    'freehand worktree status abc', 'python -m freehand worktree status abc', 'echo freehand worktree start fix',
    'hg status', 'sh -c "cat a"',
    'cat a && head b', 'ls | grep "rm"', 'grep ">" file', "sed -n '1,10p' file", 'git -C dir diff -- a',
    'git status 2>/dev/null', 'git log -n 2', 'git branch --show-current', 'git worktree list', 'ls 2>&1 | head',
    'rg "rm -rf|mv a b" .', 'python3 -c "print(2 > 1)"', 'find . -name file',
])
def test_reads(command):
    assert not read_only.blocked(command)


def test_windows_executable_names_follow_existing_rules(monkeypatch):
    from freehand.runtime import osutil

    monkeypatch.setattr(osutil, 'WINDOWS', True)
    assert read_only.blocked('"C:/Program Files/Git/bin/GIT.EXE" commit')
    assert read_only.blocked('Bash.exe -c "Hg.Exe update"')
    assert read_only.blocked('RM file')
    assert not read_only.blocked('git.exe status')
    monkeypatch.setattr(osutil, 'WINDOWS', False)
    assert not read_only.blocked('GIT.EXE commit')


def test_only_this_session_blocks_ai_writes_and_restores_the_original_prompt(client):
    srv = FakeResponses([[call('bash', 1, command='cat existing && rm existing')],
                         [call('bash', 2, command='cat existing')], [say('Read.')],
                         [call('bash', 3, command='rm existing')], [say('Done.')]])
    try:
        session.save_setting('api_base', srv.url)
        sid = wb.create(client)
        c = client.hub.controller(sid)
        file = c.cwd / 'existing'
        file.write_text('still here')
        path = f'/api/sessions/{sid}/config'
        original = c.agent.prompt
        assert not c.state()['read_only']
        assert client.request(path, {'key': 'read_only', 'value': 'true'})[0] == 409
        assert client.request(path, {'key': 'read_only', 'value': True})[1]['state']['read_only']
        assert 'read_only' not in session.read_settings()
        assert not client.hub.controller(wb.create(client)).state()['read_only']
        unattended = control.Controller(c.dir, c.cwd)
        assert unattended.state()['read_only'] and unattended.agent.prompt.endswith(read_only.PROMPT)
        assert 'request_user_input' not in unattended.agent.prompt
        unattended.closed = True
        restored = control.Controller(c.dir, c.cwd, user_input=True)
        assert restored.state()['read_only'] and restored.agent.prompt == original + read_only.PROMPT
        restored.closed = True
        c.send('inspect')
        c.worker.join(15)
        assert file.read_text() == 'still here'
        assert read_only.PROMPT in srv.requests[0]['instructions']
        assert read_only.BLOCKED in json.dumps(srv.requests[1]['input'], ensure_ascii=False)
        assert 'still here' in json.dumps(srv.requests[2]['input'])
        assert not client.request(path, {'key': 'read_only', 'value': False})[1]['state']['read_only']
        assert c.agent.prompt == original
        c.send('now delete it')
        c.worker.join(15)
        assert not file.exists() and read_only.PROMPT not in srv.requests[3]['instructions']
    finally:
        srv.close()


def test_busy_turn_rejects_a_switch_and_existing_hooks_still_apply(client, monkeypatch):
    c = client.hub.controller(wb.create(client))
    c.configure('read_only', True)
    monkeypatch.setattr(c, 'busy', True)
    with pytest.raises(control.ControlError):
        c.configure('read_only', False)
    assert not c.pending and c.state()['read_only']
    monkeypatch.setattr('freehand.hooks.run_event', lambda *a, **kw: 'user hook')
    assert c.agent.pre_bash_hook('cat file') == 'user hook'
    assert c.agent.pre_bash_hook('rm file') == read_only.BLOCKED


def test_web_queue_checks_the_input_lock_once_at_delivery(client, monkeypatch):
    c = client.hub.controller(wb.create(client))
    monkeypatch.setattr(c, 'busy', True)
    checked = []
    check = c.check_input

    def count():
        checked.append(True)
        check()

    monkeypatch.setattr(c, 'check_input', count)
    at = f'/api/sessions/{c.dir.name}/message'
    assert client.request(at, {'text': 'one', 'mode': 'queue'})[0] == 200
    assert len(checked) == 1
    c.agent.cfg['input_locked'] = True
    assert client.request(at, {'text': 'two', 'mode': 'queue'})[0] == 409
    assert c.state()['queued'] == ['one']


def test_input_lock_blocks_manual_messages_and_pauses_an_unstarted_wake(client):
    sid = wb.create(client)
    at = f'/api/sessions/{sid}'
    scheduler = client.hub.scheduler
    data = {'session': sid, 'prompt': '检查', 'kind': 'delay', 'interval': 300, 'confirm': 'conversation'}
    plan = scheduler.api('save', data)['plan']
    scheduler.api('run', {'session': sid, 'revision': plan['revision']})
    c = client.hub.controller(sid)
    c.configure('read_only', True)
    locked = client.request(at + '/config', {'key': 'input_locked', 'value': True})[1]['state']
    assert locked['input_locked'] and not locked['read_only'] and read_only.PROMPT not in c.agent.prompt
    for mode in ('steer', 'queue'):
        assert client.request(at + '/message', {'text': '不能发送', 'mode': mode})[0] == 409
    assert client.request(at + '/shell', {'command': 'echo test'})[0] == 409
    waiting = {'text': '/wait 等待', 'references': [wb.create(client)], 'reference_offsets': [8]}
    assert client.request(at + '/message', waiting)[0] == 409
    paused = scheduler.store.get(sid)
    assert paused['state'] == 'paused' and paused['due'] is None and paused['spec'] == plan['spec']
    assert not scheduler.store.dispatch()
    for action in ('save', 'run'):
        with pytest.raises(ValueError, match='禁止发送'):
            scheduler.api(action, {**data, 'revision': paused['revision']})
    assert not c.busy and not c.wait_message and not c.agent.meta['model_calls']
    c.configure('read_only', False)
    assert not c.state()['input_locked'] and not c.state()['read_only']
    assert scheduler.api('save', {**data, 'revision': paused['revision']})['plan']['state'] == 'waiting'


@pytest.mark.parametrize('answers', [None, ['CSV', 'report.csv']])
def test_input_lock_preserves_late_answer_until_unlocked(client, model, answers):
    from test_user_input import ask

    model.script[:] = [[ask()], [say('Ready')], [say('Received')]]
    sid = wb.create(client)
    c = client.hub.controller(sid)

    def retain(event):
        if event['type'] == 'tool_end' and event.get('request'):
            c.questions.draft(event['request'], True)

    c.listeners.append(retain)
    c.send('Export')
    c.worker.join(10)
    question, = c.questions.snapshot()
    c.configure('input_locked', True)
    url = f'/api/sessions/{sid}/answer'
    reply = {'id': question['id'], 'answers': answers}
    assert client.request(url, reply)[0] == 409
    assert c.questions.snapshot() == [question] and len(model.requests) == 2 and c.asked_count() == 1
    c.configure('input_locked', False)
    assert client.request(url, reply)[0] == 200
    c.worker.join(10)
    assert not c.questions.snapshot() and len(model.requests) == 3 and c.asked_count() == 2
    assert ('report.csv' if answers else 'Skipped.') in str(model.requests[-1]['input'])


@pytest.mark.parametrize('action', ['execute', 'discover'])
def test_input_lock_blocks_task_turn_without_importing_or_authorizing_updates(client, model, action):
    from freehand import task_panel
    from test_task_panel import endpoint, seed

    model.script[0] = [say('{"tasks":[{"title":"New"}]}')]
    sid = wb.create(client)
    c = client.hub.controller(sid)
    panel = endpoint(client, sid)
    (c.cwd / 'docs').mkdir()
    args = panel('bind', directory='docs', **panel('binding'))
    old = seed(item={'title': 'Existing'}, **args)
    if action == 'execute':
        args.update(id=old['task']['id'], version=old['version'])
    c.configure('input_locked', True)
    assert '禁止发送' in panel(action, 409, **args)['error']
    assert not model.requests and not c.asked_count() and not task_panel.read_turn_state(c.dir)
    assert panel('refresh', **args)['tasks'] == [old['task']]
    c.configure('input_locked', False)
    assert panel(action, **args)['session'] == sid
    c.worker.join(10)
    assert len(model.requests) == 1 and c.asked_count() == 1
    titles = {t['title'] for t in panel('refresh', **args)['tasks']}
    assert titles == ({'Existing', 'New'} if action == 'discover' else {'Existing'})


def test_input_lock_blocks_conflict_handoff_but_keeps_merge_result(client, model):
    from test_gitflow import repo, worktree_controller
    from test_merge_target import commit, status, submit

    root = client.hub.cwd
    repo(root)
    c = worktree_controller(client, 'feature/test')
    commit(c.cwd, 'feature')
    commit(root, 'main')
    heads = [wb.git(path, 'rev-parse', 'HEAD') for path in (root, c.cwd)]
    state = status(client, c)
    c.configure('input_locked', True)
    code, result = submit(client, c, state, incoming=True)
    assert code == 200 and not result['merged'] and '禁止发送' in result['deliveryError']
    assert 'handoff' not in result and not model.requests and not c.asked_count()
    for path, head in zip((root, c.cwd), heads):
        assert wb.git(path, 'rev-parse', 'HEAD') == head and not wb.git(path, 'status', '--porcelain')
    c.configure('input_locked', False)
    assert submit(client, c, state, incoming=True)[1]['handoff'] == 'started'
    c.worker.join(10)
    assert len(model.requests) == 1 and c.asked_count() == 1
