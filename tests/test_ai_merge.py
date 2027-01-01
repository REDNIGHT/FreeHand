"""The model receives one scoped request, never a background VCS mutation."""
import json

from fakes import call
from freehand import merge_target, ui, usercommands
from freehand.extensions import auto_merge
from repl_driver import wait_until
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


def request(c, model, message, *, enabled=True):
    base = c.agent.prompt
    assert c.turn(message, [])
    assert c.agent.prompt == base
    c._wait_snapshot()
    assert c.messages()[-1]['text'] == message
    text = ui.user_item_text(model.requests[-1]['input'][-1])
    assert text == message or text.endswith('</context>\n\n' + message)
    assert '<ai_merge>' not in json.dumps(model.requests[-1]['input'])
    prompt = model.requests[-1]['instructions']
    if enabled:
        assert prompt.startswith(base) and prompt.count('<ai_merge>') == 1
    else:
        assert prompt == base
    return prompt


def test_default_off_adds_nothing_on_first_turn_or_after_selecting_main(project, model):
    git_targets.repo(project.hub.cwd)
    c = git_targets.worktree_controller(project, 'topic')
    request(c, model, 'First task', enabled=False)
    assert git_targets.submit(project, c, git_targets.status(project, c), 'main')[0] == 200
    request(c, model, 'Mainline selected', enabled=False)


def test_each_turn_rechecks_main_and_disabling_removes_instructions(project, model):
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
    body = usercommands.expand(c.cwd, '/merge')
    assert text.count(body) == 1 and '解决后继续本次合并' in body
    assert '开发前' not in body and '交付前' not in body and '讨论' not in body
    assert '不得在主线上解决冲突' in body and '回同步失败不得重复合入' in body
    git_targets.commit(main, 'new on main')
    note = request(c, model, 'Second task')
    data = json.loads(note.split('\n</ai_merge>')[0].splitlines()[-1])
    assert data['mainline'] == {'branch': 'main', 'path': str(main), 'node': git(main, 'rev-parse', 'HEAD').strip()}
    assert data['current']['node'] == initial['sourceId'] and data['current']['branch'] == 'feature/login'
    assert toggle(project, c, initial, False)[0] == 200
    request(c, model, 'Third task', enabled=False)
    assert not git_targets.status(project, c)['aiMerge']


def test_wrong_target_and_checkout_do_not_inherit_permission(project):
    git_targets.repo(project.hub.cwd)
    c = git_targets.worktree_controller(project, 'topic')
    state = git_targets.status(project, c)
    assert toggle(project, c, dict(state, target='other'), True)[0] == 409
    assert toggle(project, c, state, True)[0] == 200
    git(c.cwd, 'switch', '-c', 'other')
    assert auto_merge.SKIP in auto_merge.prompt_suffix(c)
    assert not git_targets.status(project, c)['aiMerge']
    assert git_targets.submit(project, c, git_targets.status(project, c), 'other')[0] == 200
    assert toggle(project, c, git_targets.status(project, c), True)[0] == 409
    assert auto_merge.prompt_suffix(c) == ''


def test_hg_context_keeps_both_bookmarks(client, repo, model, task):
    c, sent = task
    state = hg_targets.info(client, c)
    assert toggle(client, c, state, True)[0] == 200
    note = request(c, model, 'Only discuss the task')
    data = json.loads(note.split('\n</ai_merge>')[0].splitlines()[-1])
    assert usercommands.builtin('merge') in note
    assert data['vcs'] == 'hg' and data['current']['bookmark'] == 'topic'
    assert data['mainline']['bookmark'] == 'stable' and data['mainline']['path'] == str(repo)
    assert not sent


def test_git_draft_cannot_authorize_auto_merge(project):
    root = project.hub.cwd
    git_targets.repo(root)
    git(root, 'branch', 'integration')
    data = proposal(project, target='integration', aiMerge=True)
    code, made = submit(project, data)
    assert code == 200, made
    assert not git_targets.status(project, project.hub.controller(made['id']))['aiMerge']


def test_hg_draft_cannot_authorize_auto_merge(client, repo):
    hg(repo, 'bookmark', 'stable')
    ref = target(proposal(client), 'bookmark', 'stable')
    hg(repo, 'bookmark', 'feature')
    data = proposal(client, target=ref, aiMerge=True)
    code, made = submit(client, data)
    assert code == 200, made
    c = client.hub.controller(made['id'])
    assert not merge_target.choices(c, c.cwd, menu=False)['aiMerge']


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
    request(c, model, 'No repository lookup', enabled=False)
    assert len(calls) == 1


def test_prompt_reused_for_tool_followup_but_not_saved(project, model):
    git_targets.repo(project.hub.cwd)
    c = git_targets.worktree_controller(project, 'topic')
    assert toggle(project, c, git_targets.status(project, c), True)[0] == 200
    model.script[0] = [call('bash', 1, command='pwd')]
    base = c.agent.prompt
    assert c.turn('Check the directory', [])
    c._wait_snapshot()
    first, followup = model.requests
    assert first['instructions'] == followup['instructions']
    assert first['instructions'].count(auto_merge.RULES) == 1
    assert '<ai_merge>' not in (c.agent.h / 'transcript.json').read_text()
    assert c.agent.prompt == base


def test_first_send_cannot_authorize_auto_merge_for_new_hg_share(client, repo):
    data = proposal(client, action='worktree', directory='review-files', branch='review', aiMerge=True)
    code, made = submit(client, data | {'target': target(data, 'branch', 'default')})
    assert code == 200, made
    c = client.hub.controller(made['id'])
    state = merge_target.choices(c, c.cwd, menu=False)
    assert c.cwd != repo and not state['aiMerge'] and state['branch'] == 'review'
    assert state['destination']['path'] == str(repo)


def send_command(project, c, model, message):
    code, result = project.request(f'/api/sessions/{c.dir.name}/message', {'text': message})
    assert code == 200 and result['result'] == 'started'
    wait_until(lambda: not c.busy, what='command reply')
    c._wait_snapshot()
    req = model.requests[-1]
    return req['instructions'], ui.user_item_text(req['input'][-1])


def test_manual_merge_uses_selected_mainline_once_without_changing_auto_setting(project, model):
    root = project.hub.cwd
    git_targets.repo(root)
    git(root, 'branch', 'integration')
    c = git_targets.worktree_controller(project, 'topic')
    assert git_targets.submit(project, c, git_targets.status(project, c), 'integration')[0] == 200
    body = usercommands.builtin('merge')
    assert body and '$ARGUMENTS' not in body and 'description:' not in body
    for enabled, prefix in [(False, ''), (True, '/review 检查后\n')]:
        if enabled:
            assert toggle(project, c, git_targets.status(project, c), True)[0] == 200
        prompt, text = send_command(project, c, model, prefix + '/merge 只同步主线')
        assert text.endswith(body + '\n\n只同步主线')
        assert auto_merge.MANUAL in prompt and body not in prompt and auto_merge.RULES not in prompt
        data = json.loads(prompt.split('\n</ai_merge>')[0].splitlines()[-1])
        assert data['mainline']['branch'] == 'integration' and data['current']['branch'] == 'topic'
        assert git_targets.status(project, c)['aiMerge'] is enabled
    assert auto_merge.RULES in request(c, model, 'Next task')
    assert post(project, 'merge-target', c.dir.name, expected_cwd=str(c.cwd), action='select',
                branch='topic', target='')[0] == 200
    prompt, text = send_command(project, c, model, '/merge')
    assert auto_merge.SKIP in prompt and 'integration' not in prompt and text.endswith(body)


def test_auto_merge_never_promotes_overrides_to_instructions(project, model, monkeypatch, tmp_path):
    git_targets.repo(project.hub.cwd)
    c = git_targets.worktree_controller(project, 'topic')
    assert toggle(project, c, git_targets.status(project, c), True)[0] == 200
    commands = c.cwd / '.freehand' / 'commands'
    commands.mkdir(parents=True)
    (commands / 'merge.md').write_text('Project replacement', encoding='utf-8')
    prompt, text = send_command(project, c, model, '/merge')
    assert text.endswith('Project replacement') and 'Project replacement' not in prompt
    assert auto_merge.MANUAL not in prompt and usercommands.builtin('merge') in prompt
    monkeypatch.setattr(usercommands, 'BUILTIN_DIR', tmp_path / 'missing')
    assert auto_merge.SKIP in request(c, model, 'No packaged merge')


def test_hg_switch_between_named_branch_and_initial_bookmark_revokes_permission(client, repo, model):
    hg(repo, 'bookmark', 'release')
    data = proposal(client, action='worktree', directory='feature', branch='feature')
    code, made = submit(client, data | {'target': target(data, 'branch', 'default')})
    assert code == 200, made
    c = client.hub.controller(made['id'])
    hg_targets.edit(c.cwd, 'feature')
    state = hg_targets.info(client, c)
    assert not state['destination']['bookmark'] and toggle(client, c, state, True)[0] == 200
    hg(repo, 'bookmark', '--inactive')
    hg_targets.edit(repo, 'advance default')
    live = hg_targets.info(client, c)
    assert live['targetId'] != state['targetId'] and live['aiMerge']
    for bookmark in ('release', ''):
        ref = next(row for row in live['targets'] if row['bookmark'] == bookmark)
        code, changed = hg_targets.submit(client, c, live, ref)
        assert code == 200 and not changed['aiMerge']
        selected = hg_targets.info(client, c)
        assert selected['targetId'] != live['targetId'] and not selected['aiMerge']
        request(c, model, 'Check the selected destination', enabled=False)
        assert toggle(client, c, selected, True)[0] == 200
        assert hg_targets.submit(client, c, selected, ref)[1]['aiMerge']
        live = selected
