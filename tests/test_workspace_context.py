"""Native VCS commands use the bound cwd without private checkout instructions or mid-turn rebinding."""
import json
import shlex

import pytest

from fakes import FakeResponses, call, developer_texts, say
from freehand import cli, session, ui, vcs
from test_gitflow import client as git_client, linked, repo as git_repo, switch, worktree_controller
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


def assert_basic_environment(first):
    env = first.split('</environment>', 1)[0]
    assert 'cwd: ' in env and 'shell: ' in env and 'date: ' in env
    for key in ('vcs', 'branch', 'bookmark', 'worktree', 'main_worktree', 'revision'):
        assert f'\n{key}:' not in env
    assert 'worktree current' not in first and 'worktree switch PATH' not in first


def assert_no_updates(model):
    for request in model.requests:
        for note in developer_texts(request['input']):
            assert 'Current workspace:' not in note and 'worktree current' not in note


def test_web_switch_resume_and_external_git_changes(project, model):
    root, target, sid = linked(project)
    c = project.hub.controller(sid)
    assert c.turn('first', [])
    c._wait_snapshot()
    first = ui.user_item_text(model.requests[0]['input'][0])
    assert f'git repository: {root}\n' in first
    assert_basic_environment(first)
    assert 'workspace' not in c.agent.meta
    (target / 'AGENTS.md').write_text('Instructions from the other checkout')
    assert switch(project, sid, root, target)[0] == 200
    assert c.turn('continue', [])
    c._wait_snapshot()
    assert_no_updates(model)
    assert 'Instructions from the other checkout' not in json.dumps(model.requests[1]['input'])
    assert ui.user_item_text(model.requests[1]['input'][-1]) == 'continue'
    assert c.messages()[-1]['text'] == 'continue'
    c.closed = True
    project.hub.controllers.pop(sid)
    resumed = project.hub.controller(sid)
    git(target, 'commit', '--allow-empty', '-m', 'same branch')
    assert resumed.turn('same branch', [])
    resumed._wait_snapshot()
    git(target, 'switch', '-c', 'external')
    assert resumed.turn('another branch', [])
    resumed._wait_snapshot()
    assert_no_updates(model)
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
    assert_basic_environment(first)
    assert post(client, 'switch-worktree', c.dir.name, **{'from': str(repo), 'path': str(target)})[0] == 200
    assert c.turn('share', [])
    c._wait_snapshot()
    assert c.cwd == target
    vcs.hg(target, 'bookmark', 'other')
    vcs.hg(target, 'branch', 'draft')
    assert c.turn('changed externally', [])
    c._wait_snapshot()
    assert_no_updates(model)


def test_headless_resume_from_another_folder_uses_saved_checkout(tmp_path, model):
    root = tmp_path / 'repo'
    root.mkdir()
    git_repo(root)
    assert cli.run_print('start', root, {}) == 0
    d, = session.sessions_dir().iterdir()
    assert cli.run_print('again', tmp_path, {}, resume=d.name) == 0
    assert_basic_environment(ui.user_item_text(model.requests[0]['input'][0]))
    git(root, 'switch', '-c', 'new')
    assert cli.run_print('follow up', tmp_path, {}, resume=d.name) == 0
    assert_no_updates(model)


def test_older_terminal_session_and_temporarily_unavailable_git(tmp_path, model, monkeypatch):
    git_repo(tmp_path)
    d = session.create(tmp_path, interactive=True)
    app = ui.Interactive(d, tmp_path)
    assert app.send('start')
    app._wait_snapshot()
    assert_basic_environment(ui.user_item_text(model.requests[0]['input'][0]))
    app.agent.meta['workspace'] = {'branch': 'legacy'}
    app.agent.save_meta()
    resumed = ui.Interactive(d, tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(vcs, 'workspace', lambda *_: pytest.fail('unexpected checkout probe'))
        assert resumed.send('back')
        resumed._wait_snapshot()
        assert not resumed.agent.notes
    git(tmp_path, 'switch', '-c', 'later')
    assert resumed.send('verify')
    resumed._wait_snapshot()
    assert_no_updates(model)


def test_rewind_keeps_ui_binding_without_injecting_workspace(project, model):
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
    assert c.cwd == target
    assert_no_updates(model)


def test_unborn_git_branch_and_environment_field_boundaries(tmp_path):
    root = tmp_path / '中文 <folder>\nnew'
    root.mkdir()
    git(root, 'init', '-b', 'main')
    env = session.environment(root)
    assert 'branch:' not in env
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
    block = ui.interactive_context(app.agent, trusted, fresh=True, project=True)
    assert f'cwd: {other}' in block and 'branch:' not in block
    assert 'Trusted rules' in block and 'Other rules' not in block


def send_turn(c, message):
    # The web worker marks the session busy so its watcher does not mistake our own lock for another process.
    assert c.send(message) == 'started'
    c.worker.join(timeout=60)
    assert not c.worker.is_alive() and not c.busy


def test_plain_folder_has_no_model_worktree_tool(project, model):
    c = project.hub.controller(create(project))
    send_turn(c, 'ordinary folder')
    assert [tool['name'] for tool in model.requests[0]['tools']] == ['bash', 'request_user_input']
    assert 'worktree switch PATH' not in ui.user_item_text(model.requests[0]['input'][0])


def test_model_can_use_another_checkout_without_moving_the_conversation(project, model):
    root, target, sid = linked(project)
    c = project.hub.controller(sid)
    cmd = f'git -C {shlex.quote(str(target))} switch -c native'
    model.script[0] = [call('bash', 1, command=cmd), call('bash', 2, command='echo here > a.txt')]
    send_turn(c, 'switch there; edit here')
    assert git(target, 'branch', '--show-current').strip() == 'native'
    assert git(root, 'branch', '--show-current').strip() == 'main'
    assert c.cwd == root and (root / 'a.txt').read_text() == 'here\n'
    assert (target / 'a.txt').read_text() != 'here\n'
    assert_no_updates(model)


def test_no_model_switch_command(capsys):
    with pytest.raises(SystemExit) as stopped:
        cli.main(['worktree', 'current'])
    err = capsys.readouterr().err
    assert stopped.value.code == 2 and 'current' in err and 'start' in err and 'status' in err


def bash(c, cmd):
    c.agent.meta['turn'] += 1
    return c.agent.tool_bash({'command': cmd}, 1)


def test_native_commands_keep_user_hooks_without_parsing_other_checkout(project):
    client, main = project, project.hub.cwd
    git_repo(main)
    peer = worktree_controller(client, 'sibling')
    calls = []
    peer.agent.pre_bash_hook = lambda cmd: calls.append(cmd)
    peer.agent.post_bash_hook = lambda cmd, rc, dt: calls.append(rc)
    cmd = f'git -C {shlex.quote(str(main))} switch -c peer'
    assert '[exit 0,' in bash(peer, cmd)
    assert calls == [cmd, 0]
    assert '[exit 0,' in bash(peer, 'git branch -m peer renamed')
    assert git(main, 'branch', '--show-current').strip() == 'renamed'


def test_can_enter_peer_tree_without_overriding_official_deletion_check(project):
    client, main = project, project.hub.cwd
    git_repo(main)
    c = worktree_controller(client, 'held')
    sid = create(client)
    source = client.hub.controller(sid)
    assert post(client, 'git', sid, action='worktree-remove', path=str(c.cwd), confirm=True)[0] == 409
    git(c.cwd, 'switch', '-c', 'outside')
    assert switch(client, sid, main, c.cwd, 'outside')[0] == 200
    assert source.cwd == c.cwd


def test_hg_bound_share_remains_protected_from_ui_removal(client, repo):
    sid = create(client)
    c = share(client, branch='pinned')
    assert post(client, 'git', sid, action='worktree-remove', path=str(c.cwd), confirm=True)[0] == 409
    assert c.cwd.exists()


def test_shell_cd_does_not_rebind_the_conversation(project):
    main = project.hub.cwd
    git_repo(main)
    sub = main / 'src'
    sub.mkdir()
    c = project.hub.controller(session.create(sub, interactive=True).name)
    assert bash(c, 'cd .. && pwd -P').splitlines()[0] == str(main.resolve())
    assert bash(c, 'pwd -P').splitlines()[0] == str(sub.resolve())


def test_legacy_checkout_preferences_do_not_affect_new_or_existing_turns(project, model, isolated_home, monkeypatch):
    git_repo(project.hub.cwd)
    session._atomic_write_json(isolated_home / 'checkout-defaults.json', {'locked': True})
    c = project.hub.create(project.hub.cwd)
    old = c.dir / 'checkout-lock.json'
    assert not old.exists()
    session._atomic_write_json(old, {'locked': True, 'version': 'legacy'})
    monkeypatch.setattr(vcs, 'workspace', lambda *_: pytest.fail('Unexpected checkout probe'))
    send_turn(c, 'hello')
    assert 'Branch locked' not in json.dumps(model.requests[0])
    assert project.request('/api/checkout-lock?session=' + c.dir.name)[0] == 404
    assert project.request('/api/checkout-lock', {'session': c.dir.name, 'locked': True})[0] == 404
