"""A model switch moves the open workspace without changing conversation or losing a draft."""
import json

import pytest

from fakes import call
from test_web_e2e import chrome_page as page_fixture
from test_web_workbench import start
from test_workbench import create
from test_workspace_context import (checkout_call, client as hg_client, git_repo, model as fake_model,
                                    project as git_client, repo as hg)

client = hg_client
repo = hg
project = git_client
model = fake_model
chrome_page = page_fixture


@pytest.mark.parametrize('vcs', ['git', 'hg'])
def test_create_and_enter_during_turn(request, vcs, chrome_page):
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
    responses.script[0] = [checkout_call(1, 'create', 'login', '--switch'),
                           call('bash', 2, command=f'echo changed > {filename}')]
    c.send('Create login and work there')
    page.wait_for("document.querySelector('.chip.branch')?.textContent.includes('login · worktree')", timeout=35)
    page.wait_for("!view.state.busy && document.querySelector('.git-branch')?.textContent.includes('login')",
                  timeout=30)
    page.wait_for(f"document.querySelector('.git-files')?.textContent.includes('{filename}')", timeout=20)
    assert page.eval('view.session') == sid
    assert page.eval('view.state.project') == str(source)
    assert page.eval('input.value') == 'Keep my draft'
    assert page.eval('view.state.cwd') == str(c.cwd) != str(source)
    assert page.eval("document.querySelector('.git-branch').title").startswith(str(c.cwd))
    assert 'worktree create login' in page.eval('log.textContent')
    assert (c.cwd / filename).read_text() == 'changed\n'
    assert (source / filename).read_text() != 'changed\n'
    page.eval("document.querySelector('.chip.branch').click()")
    page.wait_for(f"document.querySelector('.branch-path, .hg-location')?.title === {json.dumps(str(c.cwd))}")
