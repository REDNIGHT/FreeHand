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


def toggle(client, c, value, *, worktree=False, **overrides):
    state = choices(client, c)
    data = {key: state.get(key) for key in ('root', 'branch', 'bookmark')}
    action, key = ('ai-worktree', 'aiWorktree') if worktree else ('ai-commit', 'aiCommit')
    data.update(expected_cwd=str(c.cwd), **{key: value})
    return post(client, action, c.dir.name, **(data | overrides))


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
    assert toggle(project, c, True, worktree=True)[0] == 200
    git(root, 'switch', 'side')
    assert not auto_commit.prompt_suffix(c) and not choices(project, c)['aiCommit']
    assert toggle(project, c, True)[0] == 409
    assert post(project, 'git', c.dir.name, action='use-current-branch', expected_cwd=str(c.cwd),
                branch='side', assigned_branch='main')[0] == 200
    assert not {'aiCommit', 'aiWorktree'} & conversation_branch.read(c.dir).keys()


def test_hg_auto_commit_checks_active_bookmark(mercurial, repo):
    hg(repo, 'bookmark', 'task')
    c = mercurial.hub.controller(create(mercurial))
    assert toggle(mercurial, c, True, bookmark='different')[0] == 409
    assert toggle(mercurial, c, True)[0] == 200
    assert choices(mercurial, c)['aiCommit']
    assert '"bookmark": "task"' in auto_commit.prompt_suffix(c)
    hg(repo, 'bookmark', 'new-task')
    assert not choices(mercurial, c)['aiCommit'] and not auto_commit.prompt_suffix(c)


def test_temporary_worktree_targets_the_original_checkout_and_only_instructs(project, model, monkeypatch):
    from test_gitflow import worktree_controller
    from test_ai_merge import toggle as toggle_merge
    from test_merge_target import status

    main = project.hub.cwd
    git_repo(main)
    c = worktree_controller(project, 'topic')
    other = project.hub.controller(create(project))
    origin = c.cwd
    before = git(main, 'worktree', 'list', '--porcelain')
    assert not choices(project, c)['aiWorktree']
    assert toggle(project, c, 'true', worktree=True)[0] == 400
    assert toggle(project, c, True, worktree=True)[0] == 409
    assert 'aiWorktree' not in conversation_branch.read(c.dir)
    assert toggle(project, c, True)[0] == 200
    assert toggle(project, c, True, worktree=True, branch='main')[0] == 409
    assert toggle(project, c, True, worktree=True) == (200, {'aiWorktree': True})
    assert choices(project, c)['aiWorktree'] and not choices(project, other)['aiWorktree']
    assert choices(project, c)['aiCommit'] and not model.requests
    with monkeypatch.context() as patch:
        patch.setattr(c, 'workflow_stage', 'running')
        assert '<ai_worktree>' not in auto_commit.prompt_suffix(c)
        assert post(project, 'ai-worktree', c.dir.name, aiWorktree=True, expected_cwd=str(origin))[0] == 409
    base = c.agent.prompt
    prompt, message = send_command(project, c, model, 'Implement a change')
    assert prompt.count('<ai_worktree>') == 1 and '<ai_merge>' not in prompt
    assert json.loads(prompt.split('\n</ai_worktree>')[0].splitlines()[-1]) == {
        'path': str(origin), 'branch': 'topic', 'bookmark': ''}
    assert '合回目标是原工作树' in prompt and '禁止强删' in prompt and '仅清理本轮创建' in prompt
    assert '<ai_worktree>' not in message and c.agent.prompt == base
    assert '<ai_worktree>' not in (c.dir / 'transcript.json').read_text()
    assert toggle_merge(project, c, status(project, c), True)[0] == 200
    prompt, _ = send_command(project, c, model, 'Another change')
    assert prompt.index('<ai_worktree>') < prompt.index('<ai_merge>')
    assert '<ai_commit>' not in prompt and prompt.count(usercommands.builtin('commit')) == 1
    for command in ('/worktree new', '/commit', '/merge'):
        assert '<ai_worktree>' not in send_command(project, c, model, command)[0]
    c.configure('read_only', True)
    assert not auto_commit.prompt_suffix(c)
    c.configure('read_only', False)
    assert toggle(project, c, False, worktree=True)[0] == 200
    assert '<ai_commit>' in auto_commit.prompt_suffix(c) and '<ai_worktree>' not in auto_commit.prompt_suffix(c)
    assert toggle(project, c, True, worktree=True)[0] == 200
    assert toggle(project, c, False)[0] == 200
    saved = conversation_branch.read(c.dir)
    assert 'aiCommit' not in saved and 'aiWorktree' not in saved and saved['merge']['aiMerge']
    assert not auto_commit.prompt_suffix(c)
    assert toggle(project, c, True)[0] == 200
    assert not choices(project, c)['aiWorktree']
    assert c.cwd == origin and git(main, 'worktree', 'list', '--porcelain') == before


def test_hg_temporary_worktree_permission_disallows_changed_bookmark(mercurial, repo):
    hg(repo, 'bookmark', 'work')
    c = mercurial.hub.controller(create(mercurial))
    assert toggle(mercurial, c, True)[0] == 200
    assert toggle(mercurial, c, True, worktree=True)[0] == 200
    assert '<ai_worktree>' in auto_commit.prompt_suffix(c)
    hg(repo, 'bookmark', 'other')
    assert not auto_commit.prompt_suffix(c) and not choices(mercurial, c)['aiWorktree']
    assert toggle(mercurial, c, True, worktree=True)[0] == 409
    assert toggle(mercurial, c, True)[0] == 200
    assert '<ai_commit>' in auto_commit.prompt_suffix(c)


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
        board.post('edit', id=c.dir.name, auto_commit=False, status=409)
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


@pytest.mark.parametrize('board', ['git', 'hg'], indirect=True)
def test_workflow_worktree_permission_is_fixed_for_one_dispatch(board):
    first, second = board.create(), board.create()
    c = board.client.hub.controller(first)
    original = conversation_branch.read(c.dir)
    board.post('ai-worktree', enabled=True)
    board.queue(first)
    board.queue(second)
    assert not choices(board.client, c)['aiWorktree']
    release = threading.Event()
    board.fake.script[0] = lambda body: release.wait(30) and [say('done')]
    try:
        board.post('start')
        wait_until(lambda: board.fake.requests)
        prompt = board.fake.requests[0]['instructions']
        assert prompt.count('<ai_worktree>') == 1 and '<ai_commit>' not in prompt
        assert prompt.count(usercommands.builtin('commit')) == 1 and 'aiWorktree' not in prompt
        assert str(c.cwd) in prompt and '续跑' in prompt
        board.post('ai-worktree', enabled=False)
        state = choices(board.client, c)
        assert state['aiWorktree'] and state['aiCommit']
        assert conversation_branch.read(c.dir) == original
    finally:
        release.set()
    wait_until(lambda: not board.state()['active'], timeout=30)
    assert not choices(board.client, c)['aiWorktree'] and c.flow_handoff is None
    assert conversation_branch.read(c.dir) == original
    prompt = board.fake.requests[1]['instructions']
    assert '<ai_worktree>' not in prompt and '<ai_commit>' in prompt


def test_workflow_auto_commit_switch_is_per_task(board):
    first, second = board.create(), board.create()
    c = board.client.hub.controller(first)
    assert toggle(board.client, c, True)[0] == 200
    board.post('edit', id=first, auto_commit='false', status=400)
    board.post('edit', id=first, auto_commit=False)
    board.post('edit', id=first, run='first task')
    board.client.hub.flag(first, 'archived', True)
    board.client.hub.flag(first, 'archived', False)
    board.queue(first)
    board.queue(second)
    board.post('start')
    wait_until(lambda: not board.state()['active'], timeout=10)
    assert [r['instructions'].count('<ai_commit>') for r in board.fake.requests] == [0, 1]
    assert board.task(first)['auto_commit'] is False and choices(board.client, c)['aiCommit']
    board.post('edit', id=first, auto_commit=True)
    board.queue(first)
    board.post('start')
    wait_until(lambda: not board.state()['active'])
    assert board.fake.requests[2]['instructions'].count('<ai_commit>') == 1


def test_task_auto_commit_off_overrides_flow_worktree(board):
    first, second = board.create(), board.create()
    c = board.client.hub.controller(first)
    assert toggle(board.client, c, True)[0] == 200
    board.post('ai-worktree', enabled=True)
    board.post('edit', id=first, auto_commit=False)
    board.queue(first)
    board.queue(second)
    release = threading.Event()
    board.fake.script[0] = lambda body: release.wait(15) and [say('done')]
    try:
        board.post('start')
        wait_until(lambda: board.fake.requests)
        flags = choices(board.client, c)
        assert not flags['aiCommit'] and not flags['aiWorktree']
        prompt = board.fake.requests[0]['instructions']
        assert '<ai_commit>' not in prompt and '<ai_worktree>' not in prompt
    finally:
        release.set()
    wait_until(lambda: not board.state()['active'])
    assert '<ai_worktree>' in board.fake.requests[1]['instructions']
    assert board.state()['aiWorktree'] and choices(board.client, c)['aiCommit']
