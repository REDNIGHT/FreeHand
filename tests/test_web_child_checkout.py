"""New child conversations can select an existing checkout without creating one."""
from browser_ui import click, save_worktrees
from freehand import session
from test_gitflow import client as git_client, repo as git_repo
from test_web_e2e import chrome_page as browser
from test_web_hg_draft import send
from test_web_workbench import start
from test_workbench import create, git
from test_workspace_context import model as responses

client = git_client
chrome_page = browser
model = responses


def test_child_selects_existing_checkout(client, tmp_path, model, chrome_page):
    root, page = client.hub.cwd, chrome_page
    git_repo(root)
    parent = create(client)
    other = tmp_path / 'other'
    git(root, 'worktree', 'add', '-b', 'topic', str(other))
    save_worktrees(client)
    before = git(root, 'worktree', 'list')
    start(page, client, parent)
    page.eval('newFromCurrent()')
    page.wait_for("!!document.querySelector('.draft-trees [data-key$=\"/other\"]')")
    assert not page.eval("document.querySelector('.draft-header button:not(.tree-refresh)')")
    click(page, '.draft-trees [data-key$="/other"]')
    child = send(page, client)
    assert child.cwd == other and session.info(child.dir)['tree_parent'] == parent
    assert git(root, 'worktree', 'list') == before and len(model.requests) == 1
