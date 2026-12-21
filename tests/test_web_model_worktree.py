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
