"""The model's location follows the real checkout, not the UI's last Git or Hg summary."""
import json
import shlex

import pytest

from fakes import FakeResponses, call, developer_texts, say
from freehand import cli, control, hgflow, session, ui, vcs
from test_gitflow import client as git_client, linked, repo as git_repo, switch
from test_hgshares import share
from test_mercurial import client as hg_client, repo as hg_repo
from test_workbench import create, git, post

project = git_client
client = hg_client
repo = hg_repo


@pytest.fixture
def model(monkeypatch):
    srv = FakeResponses([[say('OK')] for _ in range(6)])
    try:
        session.save_setting('api_base', srv.url)
        monkeypatch.setattr(session, 'auto_titles', lambda: False)
        yield srv
    finally:
        srv.close()


def locations(request):
    notes = [s for s in developer_texts(request['input']) if 'Current workspace: ' in s]
    return [json.loads(s.split('Current workspace: ')[1].splitlines()[0]) for s in notes]


def test_web_switch_resume_and_external_git_changes(project, model):
    root, target, sid = linked(project)
    c = project.hub.controller(sid)
    assert c.turn('first', [])
    c._wait_snapshot()
    first = ui.user_item_text(model.requests[0]['input'][0])
    assert f'git repository: {root}\n' in first and 'branch: main\n' in first
    assert 'checkout_lock: none\n' in first
    assert f'main_worktree: {root}' in first and not locations(model.requests[0])
    (target / 'AGENTS.md').write_text('Instructions from the other checkout')
    assert switch(project, sid, root, target)[0] == 200
    assert c.turn('continue', [])
    c._wait_snapshot()
    here, = locations(model.requests[1])
    assert here['branch'] == 'feature/native' and here['worktree'] == str(target)
    assert here['main_worktree'] == str(root) and here['vcs'] == 'git'
    assert 'Instructions from the other checkout' not in json.dumps(model.requests[1]['input'])
    assert ui.user_item_text(model.requests[1]['input'][-1]) == 'continue'
    assert c.messages()[-1]['text'] == 'continue'
    c.closed = True
    project.hub.controllers.pop(sid)
    resumed = project.hub.controller(sid)
    git(target, 'commit', '--allow-empty', '-m', 'same branch')
    assert resumed.turn('same branch', [])
    resumed._wait_snapshot()
    assert locations(model.requests[2]) == locations(model.requests[1])
    git(target, 'switch', '-c', 'external')
    assert resumed.turn('another branch', [])
    resumed._wait_snapshot()
    notes = locations(model.requests[3])
    assert len(notes) == 2 and notes[-1]['branch'] == 'external' and notes[-1]['cwd'] == str(target)
    assert len(model.requests) == 4


def test_git_subdirectory_detached_and_missing_tool(tmp_path, monkeypatch):
    git_repo(tmp_path)
    sub = tmp_path / 'sub'
    sub.mkdir()
    git(sub, 'switch', '--detach')
    here = vcs.workspace(sub)
    assert here['cwd'] == str(sub) and here['worktree'] == str(tmp_path)
    assert here['branch'] == '(detached HEAD)' and here['revision'] == git(sub, 'rev-parse', 'HEAD')[:12]
    monkeypatch.setenv('PATH', '')
    assert vcs.workspace(sub) == {'cwd': str(sub)}


def test_hg_share_and_external_bookmark_change(client, repo, model):
    vcs.hg(repo, 'bookmark', 'origin')
    c = client.hub.controller(create(client))
    target = share(client, branch='task').cwd
    assert c.turn('first', [])
    c._wait_snapshot()
    first = ui.user_item_text(model.requests[0]['input'][0])
    assert 'vcs: mercurial' in first and 'branch: default' in first and 'bookmark: origin' in first
    assert 'revision: 0:' in first and 'checkout_lock: none\n' in first
    assert post(client, 'switch-worktree', c.dir.name, **{'from': str(repo), 'path': str(target)})[0] == 200
    assert c.turn('share', [])
    c._wait_snapshot()
    here, = locations(model.requests[1])
    assert here['worktree'] == str(target) and here['main_worktree'] == str(repo) and here['bookmark'] == 'task'
    vcs.hg(target, 'bookmark', 'other')
    vcs.hg(target, 'branch', 'draft')
    assert c.turn('changed externally', [])
    c._wait_snapshot()
    latest = locations(model.requests[2])
    assert len(latest) == 2 and latest[-1]['bookmark'] == 'other' and latest[-1]['branch'] == 'draft'


def test_headless_resume_from_another_folder_uses_saved_checkout(tmp_path, model):
    root = tmp_path / 'repo'
    root.mkdir()
    git_repo(root)
    assert cli.run_print('start', root, {}) == 0
    d, = session.sessions_dir().iterdir()
    assert 'checkout_lock: none\n' in ui.user_item_text(model.requests[0]['input'][0])
    assert cli.run_print('again', tmp_path, {}, resume=d.name) == 0
    assert not locations(model.requests[1])
    git(root, 'switch', '-c', 'new')
    assert cli.run_print('follow up', tmp_path, {}, resume=d.name) == 0
    here, = locations(model.requests[2])
    assert here['branch'] == 'new' and here['cwd'] == str(root)


def test_older_terminal_session_and_temporarily_unavailable_git(tmp_path, model, monkeypatch):
    git_repo(tmp_path)
    d = session.create(tmp_path, interactive=True)
    app = ui.Interactive(d, tmp_path)
    assert app.send('start')
    app._wait_snapshot()
    assert 'branch: main' in ui.user_item_text(model.requests[0]['input'][0])
    app.agent.meta.pop('workspace')
    app.agent.save_meta()
    resumed = ui.Interactive(d, tmp_path)
    assert resumed.send('back')
    resumed._wait_snapshot()
    assert locations(model.requests[1]) == [{**vcs.workspace(tmp_path), 'checkout_lock': 'none'}]
    with monkeypatch.context() as patch:
        patch.setenv('PATH', '')
        session.turn_context(resumed.agent, tmp_path, fresh=False)
        assert not resumed.agent.notes
    git(tmp_path, 'switch', '-c', 'later')
    assert resumed.send('verify')
    resumed._wait_snapshot()
    assert [w['branch'] for w in locations(model.requests[2])] == ['main', 'later']


def test_rewind_rechecks_the_location_in_the_remaining_conversation(project, model):
    root, target, sid = linked(project)
    c = project.hub.controller(sid)
    assert c.turn('first', [])
    c._wait_snapshot()
    assert switch(project, sid, root, target)[0] == 200
    assert c.turn('move', [])
    c._wait_snapshot()
    assert c.rewind(1, 'conversation')['conversation']
    assert c.turn('retry', [])
    c._wait_snapshot()
    assert locations(model.requests[2]) == [{**vcs.workspace(target), 'checkout_lock': 'none'}]


def test_unborn_git_branch_and_environment_field_boundaries(tmp_path):
    root = tmp_path / '中文 <folder>\nnew'
    root.mkdir()
    git(root, 'init', '-b', 'main')
    env = session.environment(root)
    assert 'branch: main' in env
    assert r'中文 \u003cfolder\u003e\nnew' in env and '<folder>' not in env


def test_command_folder_does_not_extend_project_trust(tmp_path):
    trusted, other = tmp_path / 'trusted', tmp_path / 'other'
    trusted.mkdir()
    other.mkdir()
    git_repo(other)
    (trusted / 'AGENTS.md').write_text('Trusted rules')
    (other / 'AGENTS.md').write_text('Other rules')
    d = session.create(trusted, interactive=True, overrides={'workdir': str(other)})
    app = ui.Interactive(d, trusted)
    block = session.turn_context(app.agent, trusted, fresh=True, project=True)
    assert f'cwd: {other}' in block and 'branch: main' in block
    assert 'Trusted rules' in block and 'Other rules' not in block


def checkout_call(k, action, *args):
    cmd = session.own_command() + ' worktree ' + shlex.join([action, *map(str, args)])
    return call('bash', k, command=cmd, timeout_s=45)


def send_turn(c, message):
    # The web worker marks the session busy so its watcher does not mistake our own lock for another process.
    assert c.send(message) == 'started'
    c.worker.join(timeout=60)
    assert not c.worker.is_alive() and not c.busy


def test_model_switches_in_turn_and_rewinds_both_folders_separately(project, model):
    root, target, sid = linked(project)
    c = project.hub.controller(sid)
    model.script[0] = [call('bash', 1, command='echo before > a.txt'),
                       checkout_call(2, 'switch', target),
                       call('bash', 3, command='echo after > a.txt')]
    send_turn(c, 'use the linked worktree')
    assert [tool['name'] for tool in model.requests[0]['tools']] == ['bash']
    assert 'worktree switch PATH' in ui.user_item_text(model.requests[0]['input'][0])
    assert c.cwd == c.snaps.workdir == target
    assert c.agent.cfg['workdir'] == session.info(c.dir)['cwd'] == str(target)
    outputs = [x['output'] for x in model.requests[1]['input'] if x['type'] == 'function_call_output']
    assert json.loads(ui.bash_parts(outputs[1])[0])['branch'] == 'feature/native'
    assert (root / 'a.txt').read_text() == 'before\n' and (target / 'a.txt').read_text() == 'after\n'
    assert any('worktree switch' in e.get('args', {}).get('command', '') and e['ok'] for e in control.history(c.dir))
    assert len(c.messages()) == 1
    assert len(set(c.messages()[0]['worktree_commits'].values())) == 2
    assert c.rewind_preview(0)['files']
    assert c.rewind(0, 'code')['files'] == 1
    assert (root / 'a.txt').read_text() == 'before\n' and (target / 'a.txt').read_text() == 'one\n'
    assert switch(project, sid, target, root, 'main')[0] == 200
    assert c.rewind(0, 'code')['files'] == 1
    assert (root / 'a.txt').read_text() == 'one\n'


def test_model_create_and_enter_hg_share(client, repo, model):
    c = client.hub.controller(create(client))
    model.script[0] = [checkout_call(1, 'create', 'login', '--switch'),
                       call('bash', 2, command='echo work > code')]
    send_turn(c, 'create a Share and work there')
    assert c.cwd != repo and c.cwd == c.snaps.workdir
    assert hgflow.current(c.cwd)['bookmark'] == 'login'
    assert not hgflow.current(repo)['bookmark']
    assert (repo / 'code').read_text() == 'initial\n' and (c.cwd / 'code').read_text() == 'work\n'
    assert c.undo()['files']
    assert (c.cwd / 'code').read_text() == 'initial\n'
    assert hgflow.current(c.cwd)['bookmark'] == 'login'
    model.script[2] = [checkout_call(3, 'switch', repo)]
    send_turn(c, 'go back')
    assert c.cwd == repo


def test_rejected_switch_skips_remaining_commands(project, model, tmp_path):
    root, target, sid = linked(project)
    c = project.hub.controller(sid)
    other = tmp_path / 'unrelated'
    other.mkdir()
    git_repo(other)
    model.script[0] = [checkout_call(1, 'switch', other),
                       call('bash', 2, command='echo wrong > a.txt')]
    send_turn(c, 'stay in this repo')
    assert c.cwd == c.snaps.workdir == root
    assert (root / 'a.txt').read_text() == 'one\n'
    assert 'preceding worktree switch failed' in json.dumps(model.requests[1]['input'])
    assert len(c.snaps.entries()) == 1
    assert not any(e['type'] == 'worktree' for e in c.buffer)
    assert any('worktree switch' in e.get('args', {}).get('command', '') and not e['ok']
               for e in control.history(c.dir))


def test_model_switch_save_failure_preserves_binding_and_rewind(project, model, monkeypatch):
    root, target, sid = linked(project)
    c = project.hub.controller(sid)
    write = session._atomic_write_json

    def fail_metadata(path, data):
        if path.name == 'session.json' and data.get('cwd') == str(target):
            raise OSError('Cannot save working folder')
        write(path, data)

    monkeypatch.setattr(session, '_atomic_write_json', fail_metadata)
    model.script[0] = [call('bash', 1, command='echo before > a.txt'),
                       checkout_call(2, 'switch', target),
                       call('bash', 3, command='echo wrong > a.txt')]
    send_turn(c, 'try moving')
    assert 'Cannot save working folder' in json.dumps(model.requests[1]['input'])
    assert c.cwd == c.snaps.workdir == root
    assert 'worktree_commits' not in c.messages()[-1]
    assert not control.Snapshots(c.dir, target).entries()
    assert (root / 'a.txt').read_text() == 'before\n'
    assert c.rewind(0, 'code')['files'] == 1
    assert (root / 'a.txt').read_text() == 'one\n'
    c.agent.load_config()
    assert c.agent.cfg['workdir'] == session.info(c.dir)['cwd'] == str(root)


def test_model_cannot_override_trust_or_enter_busy_target(project, model):
    root, target, sid = linked(project)
    c = project.hub.controller(sid)
    session.set_trust(target, False)
    model.script[0] = [checkout_call(1, 'switch', target)]
    send_turn(c, 'try switching')
    assert c.cwd == root
    assert 'different trust decisions' in json.dumps(model.requests[1]['input'])
    assert session.trust(target) is False
    session.set_trust(target, True)
    other = project.hub.controller(create(project))
    assert switch(project, other.dir.name, root, target)[0] == 200
    other.busy = True
    try:
        model.script[2] = [checkout_call(2, 'switch', target)]
        send_turn(c, 'try again')
        assert c.cwd == root
        assert 'waits until the model is done' in json.dumps(model.requests[3]['input'])
    finally:
        other.busy = False


def test_plain_folder_has_no_model_worktree_tool(project, model):
    c = project.hub.controller(create(project))
    send_turn(c, 'ordinary folder')
    assert [tool['name'] for tool in model.requests[0]['tools']] == ['bash']
    first = ui.user_item_text(model.requests[0]['input'][0])
    assert 'worktree switch PATH' not in first and 'checkout_lock' not in first


def test_worktree_cli_requires_a_live_controller(tmp_path, monkeypatch, capsys):
    git_repo(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv('FREEHAND_WORKTREE_SOCKET', raising=False)
    assert cli.main(['worktree', 'create', 'orphan']) == 1
    assert 'active Freehand' in capsys.readouterr().err
    assert git(tmp_path, 'branch', '--list', 'orphan') == ''


def test_worktree_cli_must_run_alone_and_next_batch_can_retry(project, model):
    root, target, sid = linked(project)
    c = project.hub.controller(sid)
    cmd = session.own_command() + ' worktree switch ' + shlex.quote(str(target))
    model.script[0] = [call('bash', 1, command=cmd + ' && echo wrong > a.txt'),
                       call('bash', 2, command='echo wrong > a.txt')]
    model.script[1] = [checkout_call(3, 'switch', target),
                       call('bash', 4, command='test -z "$FREEHAND_WORKTREE_SOCKET" && echo right > a.txt')]
    send_turn(c, 'work in the other checkout')
    assert 'standalone worktree command' in json.dumps(model.requests[1]['input'])
    assert 'preceding worktree switch failed' in json.dumps(model.requests[1]['input'])
    assert (root / 'a.txt').read_text() == 'one\n' and (target / 'a.txt').read_text() == 'right\n'
    assert c.cwd == target


def test_existing_conversation_gets_the_cli_instructions_once(project, model):
    root, _, sid = linked(project)
    c = project.hub.controller(sid)
    c.agent.add_user_context('Older project conversation')
    c.agent.save_meta()
    c.closed = True
    project.hub.controllers.pop(sid)
    resumed = project.hub.controller(sid)
    model.script[0] = [checkout_call(1, 'create', 'new', '--base', 'main', '--switch')]
    send_turn(resumed, 'create new and enter it')
    assert resumed.cwd != root and git(resumed.cwd, 'branch', '--show-current').strip() == 'new'
    send_turn(resumed, 'continue')
    assert sum(note.count('worktree switch PATH') for note in developer_texts(model.requests[-1]['input'])) == 1


def checkout_results(request):
    return [json.loads(x['output'].splitlines()[0]) for x in request['input'] if x['type'] == 'function_call_output']


def test_git_create_only_and_switch_by_branch(project, model):
    root, _, sid = linked(project)
    c = project.hub.controller(sid)
    model.script[0] = [checkout_call(1, 'create', 'task/login'), checkout_call(2, 'current'), checkout_call(3, 'list')]
    send_turn(c, 'create only and inspect')
    created, current, listing = checkout_results(model.requests[1])
    assert not created['switched'] and current['cwd'] == str(root) == str(c.cwd)
    assert len(listing['worktrees']) == 3 and len(c.snaps.entries()) == 1
    assert [r['path'] for r in listing['worktrees'] if r['current']] == [str(root)]
    model.script[2] = [checkout_call(4, 'switch', 'task/login'), call('bash', 5, command='echo login > a.txt')]
    send_turn(c, 'switch by name')
    assert str(c.cwd) == created['created'] and (c.cwd / 'a.txt').read_text() == 'login\n'
    assert (root / 'a.txt').read_text() == 'one\n'


def test_hg_create_only_and_switch_by_unique_bookmark(client, repo, model):
    c = client.hub.controller(create(client))
    model.script[0] = [checkout_call(1, 'create', 'login'), checkout_call(2, 'list')]
    send_turn(c, 'create only')
    created, listing = checkout_results(model.requests[1])
    assert not created['switched'] and c.cwd == repo
    assert any(r.get('bookmark') == 'login' and not r['current'] for r in listing['worktrees'])
    model.script[2] = [checkout_call(3, 'switch', 'default'), call('bash', 4, command='echo wrong > code')]
    send_turn(c, 'try ambiguous name')
    assert 'unique worktree name' in json.dumps(model.requests[3]['input'])
    assert c.cwd == repo and (repo / 'code').read_text() == 'initial\n'
    model.script[4] = [checkout_call(5, 'switch', 'login')]
    send_turn(c, 'switch to login')
    assert str(c.cwd) == created['created'] and hgflow.current(c.cwd)['bookmark'] == 'login'
