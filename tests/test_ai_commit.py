"""AI commit permission is scoped to one conversation and checkout, not a background write."""
import json
import threading

import pytest

from fakes import say
from freehand import conversation_branch, usercommands
from freehand.extensions import auto_commit
from freehand.vcs import hg
from repl_driver import wait_until
from test_ai_merge import send_command
from test_gitflow import repo as git_repo
from test_mercurial import client as hg_client, repo as hg_repo
from test_workbench import client as git_client, create, get, git, post
from test_workflow import board as workflow_board
from test_workspace_context import model as responses

project = git_client
mercurial = hg_client
repo = hg_repo
model = responses
board = workflow_board


def choices(client, c):
    code, result = get(client, 'checkout-picker', c.dir.name, picker='branches', cwd=c.cwd)
    assert code == 200, result
    return result


def toggle(client, c, value, **overrides):
    state = choices(client, c)
    data = {key: state.get(key) for key in ('root', 'branch', 'bookmark')}
    data.update(expected_cwd=str(c.cwd), aiCommit=value)
    return post(client, 'ai-commit', c.dir.name, **(data | overrides))


def test_git_auto_commit_controls_next_turn_without_writing(project, model, monkeypatch):
    root = project.hub.cwd
    git_repo(root)
    sid = create(project)
    c = project.hub.controller(sid)
    other = project.hub.controller(create(project))
    head = git(root, 'rev-parse', 'HEAD')
    initial = c.agent.prompt
    assert not choices(project, c)['aiCommit']
    assert toggle(project, c, 'true')[0] == 400
    assert toggle(project, c, True, branch='obsolete')[0] == 409
    assert toggle(project, c, True, expected_cwd=str(root.parent))[0] == 409
    assert toggle(project, c, True) == (200, {'aiCommit': True})
    assert choices(project, c)['aiCommit'] and not choices(project, other)['aiCommit']
    assert not model.requests and git(root, 'rev-parse', 'HEAD') == head
    prompt, message = send_command(project, c, model, 'Implement a change')
    assert message.endswith('Implement a change') and '<ai_commit>' not in message
    assert prompt.startswith(initial) and c.agent.prompt == initial
    assert '<ai_commit>' not in (c.dir / 'transcript.json').read_text()
    assert prompt.count('<ai_commit>') == 1 and usercommands.builtin('commit') in prompt
    data = json.loads(prompt.split('\n</ai_commit>')[0].splitlines()[-1])
    assert data == {'path': str(root), 'branch': 'main', 'bookmark': ''}
    for command in ('/commit', '/merge'):
        instructions, _ = send_command(project, c, model, command)
        assert '<ai_commit>' not in instructions
    monkeypatch.setitem(c.agent.cfg, 'read_only', True)
    assert not auto_commit.prompt_suffix(c)
    monkeypatch.setitem(c.agent.cfg, 'read_only', False)
    assert toggle(project, c, False) == (200, {'aiCommit': False})

    def unexpected(*args):
        raise AssertionError('Disabled auto-commit should not query the repository')

    monkeypatch.setattr(auto_commit, '_source', unexpected)
    assert not choices(project, c)['aiCommit'] and not auto_commit.prompt_suffix(c)
    assert git(root, 'rev-parse', 'HEAD') == head


def test_git_switch_does_not_transfer_auto_commit(project):
    root = project.hub.cwd
    git_repo(root)
    git(root, 'branch', 'side')
    c = project.hub.controller(create(project))
    assert toggle(project, c, True)[0] == 200
    git(root, 'switch', 'side')
    assert not auto_commit.prompt_suffix(c) and not choices(project, c)['aiCommit']
    assert toggle(project, c, True)[0] == 409
    assert post(project, 'git', c.dir.name, action='use-current-branch', expected_cwd=str(c.cwd),
                branch='side', assigned_branch='main')[0] == 200
    assert 'aiCommit' not in conversation_branch.read(c.dir)


def test_hg_auto_commit_checks_active_bookmark(mercurial, repo):
    hg(repo, 'bookmark', 'task')
    c = mercurial.hub.controller(create(mercurial))
    assert toggle(mercurial, c, True, bookmark='different')[0] == 409
    assert toggle(mercurial, c, True)[0] == 200
    assert choices(mercurial, c)['aiCommit']
    assert '"bookmark": "task"' in auto_commit.prompt_suffix(c)
    hg(repo, 'bookmark', 'new-task')
    assert not choices(mercurial, c)['aiCommit'] and not auto_commit.prompt_suffix(c)


@pytest.mark.parametrize('board,manual', [('git', False), ('git', True), ('hg', False)], indirect=['board'])
def test_workflow_auto_commit_is_scoped_to_dispatch(board, manual):
    c = board.client.hub.controller(board.create())
    if board.flows()[0]['vcs'] == 'hg':
        hg(c.cwd, 'bookmark', 'task')
    if manual:
        assert toggle(board.client, c, True)[0] == 200
    original = conversation_branch.read(c.dir)
    board.queue(c.dir.name)
    checkout = choices(board.client, c)
    assert checkout['aiCommit'] is manual
    release = threading.Event()
    board.fake.script[0] = lambda body: release.wait(15) and [say('done')]
    try:
        board.post('start')
        wait_until(lambda: board.fake.requests)
        assert choices(board.client, c)['aiCommit']
        assert conversation_branch.read(c.dir) == original
        prompt = board.fake.requests[0]['instructions']
        assert prompt.count('<ai_commit>') == 1 and '<ai_merge>' not in prompt
        source = json.loads(prompt.split('\n</ai_commit>')[0].splitlines()[-1])
        assert source == dict(path=checkout['root'], branch=checkout['branch'], bookmark=checkout.get('bookmark') or '')
    finally:
        release.set()
    wait_until(lambda: not board.state()['active'])
    assert board.task(c.dir.name)['stage'] == 'done'
    assert choices(board.client, c)['aiCommit'] is manual
    assert conversation_branch.read(c.dir) == original
    c.send('manual follow-up')
    wait_until(lambda: not c.busy)
    assert ('<ai_commit>' in board.fake.requests[1]['instructions']) is manual
