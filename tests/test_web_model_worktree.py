"""Native branch commands refresh the current workspace without switching the conversation."""
import pytest

from fakes import call
from test_web_e2e import chrome_page as page_fixture
from test_web_workbench import start
from test_workbench import create
from test_workspace_context import (client as hg_client, git_repo, model as fake_model,
                                    project as git_client, repo as hg)

client = hg_client
repo = hg
project = git_client
model = fake_model
chrome_page = page_fixture


@pytest.mark.parametrize('vcs', ['git', 'hg'])
def test_native_branch_change_during_turn(request, vcs, chrome_page):
    page = chrome_page
    server = request.getfixturevalue('project' if vcs == 'git' else 'client')
    responses = request.getfixturevalue("model")
    source = server.hub.cwd
    if vcs == 'git':
        git_repo(source)
    filename = 'a.txt' if vcs == 'git' else 'code'
    sid = create(server)
    c = server.hub.controller(sid)
    start(page, server, sid)
    page.eval("freehandWorkbench.open('git')")
    page.wait_for("!!document.querySelector('.git-branch')")
    page.eval("input.value = 'Keep my draft'")
    command = 'git switch -c login' if vcs == 'git' else 'hg bookmark login'
    responses.script[0] = [call('bash', 1, command=command),
                           call('bash', 2, command=f'echo changed > {filename}')]
    c.send('Create login and work there')
    if vcs == 'git':
        # Native commands change the repository, not the conversation's explicitly assigned branch.
        page.wait_for("!!document.querySelector('.chip.branch .branch-warning')", timeout=35)
        assert page.eval("document.querySelector('.chip.branch .checkout-label').textContent") == 'main'
        assert 'login' in page.eval("document.querySelector('.chip.branch').title")
    else:
        page.wait_for("document.querySelector('.chip.branch')?.textContent.includes('login')", timeout=35)
    page.wait_for("!view.state.busy && document.querySelector('.git-branch')?.textContent.includes('login')",
                  timeout=30)
    page.wait_for(f"document.querySelector('.git-files')?.textContent.includes('{filename}')", timeout=20)
    assert page.eval('view.session') == sid
    assert page.eval('view.state.project') == str(source)
    assert page.eval('input.value') == 'Keep my draft'
    assert page.eval('view.state.cwd') == str(c.cwd) == str(source)
    assert page.eval("document.querySelector('.git-branch').title").startswith(str(source))
    assert command in page.eval('log.textContent')
    assert (source / filename).read_text() == 'changed\n'


@pytest.mark.parametrize('vcs', ['git', 'hg'])
def test_worktree_after_turn_refreshes_all_three_chips(request, vcs, chrome_page, monkeypatch):
    import json
    import threading
    from browser_ui import review_screenshots
    from freehand import cli, daemon, session
    from freehand.vcs import hg
    from test_workbench import git

    page = chrome_page
    server = request.getfixturevalue('project' if vcs == 'git' else 'client')
    responses = request.getfixturevalue('model')
    root = server.hub.cwd
    if vcs == 'git':
        git_repo(root)
        git(root, 'branch', 'integration')
    else:
        hg(root, 'bookmark', 'integration')
    sid = create(server)
    c = server.hub.controller(sid)
    monkeypatch.setenv('FREEHAND_SESSION', str(c.dir))
    monkeypatch.chdir(root)
    monkeypatch.setattr(daemon, 'read_state', lambda: dict(url=server.base, token=server.hub.token))
    start(page, server, sid)
    page.wait_for("!!document.querySelector('.chip.worktree .checkout-label')", timeout=30)
    page.eval("freehandLanguage('zh')")
    page.eval("input.value = '保留草稿'")
    ready, finish = threading.Event(), threading.Event()
    result = []
    native = c.agent.tool_bash

    def run(args, k):
        if args['command'] != 'request-switch':
            return native(args, k)
        result.append(cli.main(['worktree', 'start', 'history-autoload', '-s', '--mainline', 'integration']))
        ready.set()
        finish.wait(30)
        return 'switch_pending'

    monkeypatch.setattr(c.agent, 'tool_bash', run)
    responses.script[0] = [call('bash', 1, command='request-switch')]
    try:
        c.send('请在本对话创建独立工作树')
        assert ready.wait(40) and result == [0]
        assert c.cwd == root and page.eval('view.state.cwd') == str(root)
    finally:
        finish.set()
    page.wait_for("!view.state.busy && view.state.cwd.endsWith('history-autoload')", timeout=45)
    labels = "[...document.querySelectorAll('#checkout-bar .chip .checkout-label')].map(e => e.textContent)"
    expected = ['history-autoload', 'history-autoload', 'integration'] if vcs == 'git' else [
        'history-autoload', 'history-autoload', 'default']
    page.wait_for(f"JSON.stringify({labels}) === JSON.stringify({json.dumps(expected)})", timeout=40)
    if vcs == 'hg':
        page.wait_for("document.querySelector('.merge-target .ref-bookmark')?.textContent === 'integration'", 30)
    assert page.eval('view.session') == sid and page.eval('input.value') == '保留草稿'
    assert page.eval('view.state.project') == str(root)
    assert len(list(session.sessions_dir().iterdir())) == 1
    review_screenshots(page, f'worktree-after-turn-{vcs}')
    responses.script[len(responses.requests)] = [call('bash', 2, command='echo switched > after.txt')]
    c.send('检查当前目录')
    c.worker.join(30)
    assert not c.busy and not (root / 'after.txt').exists()
    assert (c.cwd / 'after.txt').read_text() == 'switched\n'
    assert not page.exceptions


@pytest.mark.parametrize('cross_connection', [False, True])
def test_child_model_and_effort_are_used_from_the_first_request(
        project, model, chrome_page, monkeypatch, capsys, request, cross_connection):
    import io
    import json
    import sys
    from browser_ui import review_screenshots
    from freehand import cli, connections, daemon, session

    root = project.hub.cwd
    git_repo(root)
    monkeypatch.chdir(root)
    monkeypatch.setattr(daemon, 'read_state', lambda: dict(url=project.base, token=project.hub.token))
    session.save_setting('model', 'standard')
    session.save_setting('reasoning_effort', 'medium')
    data = connections.materialize(session.read_settings())
    profile = data['connections'][data['active_connection']]
    profile['models'] = ['standard', 'fast-code']
    target, flags = model, []
    if cross_connection:
        from fakes import FakeResponses, say
        target = FakeResponses([[say('OK')]])
        request.addfinalizer(target.close)
        data['connections']['second'] = dict(name='Development B', models=['fast-code'],
                                             config=dict(api_base=target.url, model='fast-code', auth='none'))
        flags = ['--connection', 'Development B']
    session.write_settings(data)
    parent = project.hub.controller(create(project))
    monkeypatch.setenv('FREEHAND_SESSION', str(parent.dir))
    monkeypatch.setattr(sys, 'stdin', io.StringIO('Check the menu label.'))
    assert cli.main(['models', '--json', *flags]) == 0
    assert 'fast-code' in {m['model'] for m in json.loads(capsys.readouterr().out)['models']}
    assert not model.requests and not target.requests
    assert cli.main(['worktree', 'start', 'menu-label', *flags, '--model', 'fast-code', '--effort', 'low']) == 0
    job = json.loads(capsys.readouterr().out)
    child = project.hub.controller(job['sid'])
    child.worker.join(20)
    assert not child.busy and len(target.requests) == 1
    assert target.requests[0]['model'] == 'fast-code' and target.requests[0]['reasoning']['effort'] == 'low'
    start(chrome_page, project, job['sid'])
    chrome_page.wait_for("modelNow() === 'fast-code' && effortNow() === 'low' && "
                         "!!document.querySelector('#model .effort')")
    assert 'fast-code' in chrome_page.eval("$('model').title")
    assert parent.state()['model'] == 'standard' and parent.state()['reasoning_effort'] == 'medium'
    assert session.read_settings()['model'] == 'standard'
    assert session.read_settings()['active_connection'] == parent.state()['connection'] == data['active_connection']
    if cross_connection:
        assert not model.requests and child.state()['connection'] == job['connection'] == 'second'
        chrome_page.wait_for("pickerName() === 'Development B' && $('model').title.includes('Development B')")
    review_screenshots(chrome_page, 'child-connection' if cross_connection else 'child-model-effort')
