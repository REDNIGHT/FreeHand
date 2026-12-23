"""The model receives one scoped request, never a background VCS mutation."""
import json

from freehand import merge_target, ui
from freehand.extensions import auto_merge
from test_checkout_draft import proposal, submit
from test_hg_draft import target
from freehand.vcs import hg
import test_merge_target as git_targets
import test_hg_merge_target as hg_targets
from test_workbench import git, post
from test_workspace_context import model as responses

project = git_targets.client
client = hg_targets.client
repo = hg_targets.repo
task = hg_targets.task
model = responses


def toggle(client, c, state, value):
    return post(client, 'merge-target', c.dir.name, action='ai-merge', expected_cwd=str(c.cwd),
                aiMerge=value, branch=state['branch'], bookmark=state.get('bookmark'),
                target=state.get('target'), destination=state.get('destination'))


def request(c, model, message):
    assert c.turn(message, [])
    c._wait_snapshot()
    assert c.messages()[-1]['text'] == message
    text = ui.user_item_text(model.requests[-1]['input'][-1])
    assert text.count('<context>') == 1 and text.endswith('</context>\n\n' + message)
    return text


def test_each_turn_rechecks_main_and_disabling_overrides_old_instructions(project, model):
    main = project.hub.cwd
    git_targets.repo(main)
    c = git_targets.worktree_controller(project, 'feature/login')
    initial = git_targets.status(project, c)
    assert not initial['aiMerge'] and toggle(project, c, initial, 'true')[0] == 400
    assert toggle(project, c, initial, True)[0] == 200
    text = request(c, model, 'First task')
    stages = ['开发前核对', '交付前再次', '只在开发工作树解决冲突', '重新测试', '复核主线', '合入所选主线', '同步回当前分支']
    assert [text.index(s) for s in stages] == sorted(text.index(s) for s in stages)
    assert '用户明确限制优先' in text and '不推送' in text
    git_targets.commit(main, 'new on main')
    note = request(c, model, 'Second task')
    data = json.loads(note.split('\n</ai_merge>')[0].splitlines()[-1])
    assert data['mainline'] == {'branch': 'main', 'path': str(main), 'node': git(main, 'rev-parse', 'HEAD').strip()}
    assert data['current']['node'] == initial['sourceId'] and data['current']['branch'] == 'feature/login'
    assert toggle(project, c, initial, False)[0] == 200
    assert auto_merge.OFF in request(c, model, 'Third task')
    assert not git_targets.status(project, c)['aiMerge']


def test_wrong_target_and_checkout_do_not_inherit_permission(project):
    git_targets.repo(project.hub.cwd)
    c = git_targets.worktree_controller(project, 'topic')
    state = git_targets.status(project, c)
    assert toggle(project, c, dict(state, target='other'), True)[0] == 409
    assert toggle(project, c, state, True)[0] == 200
    git(c.cwd, 'switch', '-c', 'other')
    assert auto_merge.SKIP in auto_merge.turn_context(c, '')
    assert not git_targets.status(project, c)['aiMerge']
    assert git_targets.submit(project, c, git_targets.status(project, c), 'other')[0] == 200
    assert toggle(project, c, git_targets.status(project, c), True)[0] == 409
    assert auto_merge.OFF in auto_merge.turn_context(c, '')


def test_hg_context_keeps_both_bookmarks(client, repo, model, task):
    c, sent = task
    state = hg_targets.info(client, c)
    assert toggle(client, c, state, True)[0] == 200
    note = request(c, model, 'Only discuss the task')
    data = json.loads(note.split('\n</ai_merge>')[0].splitlines()[-1])
    assert data['vcs'] == 'hg' and data['current']['bookmark'] == 'topic'
    assert data['mainline']['bookmark'] == 'stable' and data['mainline']['path'] == str(repo)
    assert not sent


def test_draft_rechecks_git_source_before_authorizing(project):
    root = project.hub.cwd
    git_targets.repo(root)
    git(root, 'branch', 'integration')
    data = proposal(project, target='integration', aiMerge=True)
    git(root, 'switch', '-c', 'other')
    assert submit(project, data)[0] == 409
    assert submit(project, data | {'aiMerge': False})[0] == 200


def test_draft_rechecks_hg_bookmark_before_authorizing(client, repo):
    hg(repo, 'bookmark', 'stable')
    ref = target(proposal(client), 'bookmark', 'stable')
    hg(repo, 'bookmark', 'feature')
    data = proposal(client, target=ref, aiMerge=True)
    hg(repo, 'bookmark', 'other')
    assert submit(client, data)[0] == 409
    assert submit(client, data | {'aiMerge': False})[0] == 200


def test_lookup_failure_skips_authorization_and_off_does_not_probe(project, model, monkeypatch):
    git_targets.repo(project.hub.cwd)
    c = git_targets.worktree_controller(project, 'topic')
    state = git_targets.status(project, c)
    assert toggle(project, c, state, True)[0] == 200
    calls = []

    def unavailable(*args, **kwargs):
        calls.append(1)
        raise OSError('lookup failed')

    monkeypatch.setattr(merge_target, 'choices', unavailable)
    assert auto_merge.SKIP in request(c, model, 'Still send this')
    assert toggle(project, c, state, False)[0] == 200
    assert auto_merge.OFF in request(c, model, 'No repository lookup')
    assert len(calls) == 1
