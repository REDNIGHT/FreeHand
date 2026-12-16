"""The model's location follows the real checkout, not the UI's last Git or Hg summary."""
import json

import pytest

from fakes import FakeResponses, developer_texts, say
from freehand import cli, session, ui, vcs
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
    assert 'revision: 0:' in first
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
    assert locations(model.requests[1]) == [vcs.workspace(tmp_path)]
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
    assert locations(model.requests[2]) == [vcs.workspace(target)]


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
