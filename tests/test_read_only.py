"""Application-level read-only mode: prompt and command checks are scoped to one conversation."""
import json

import pytest

from fakes import FakeResponses, call, say
from freehand import control, session
from freehand.extensions import read_only
import test_workbench as wb

client = wb.client


@pytest.mark.parametrize('command', [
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
        with pytest.raises(ValueError, match='禁止输入'):
            scheduler.api(action, {**data, 'revision': paused['revision']})
    assert not c.busy and not c.wait_message and not c.agent.meta['model_calls']
    c.configure('read_only', False)
    assert not c.state()['input_locked'] and not c.state()['read_only']
    assert scheduler.api('save', {**data, 'revision': paused['revision']})['plan']['state'] == 'waiting'
