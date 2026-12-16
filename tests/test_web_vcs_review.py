"""Git keeps its five original tabs while review tools remain accessible."""
from test_gitflow import client as git_client, repo as init_git
from test_web_e2e import chrome_page as page_fixture
from test_web_workbench import start
from test_workbench import create, git

client = git_client
chrome_page = page_fixture


def open_review(page, label):
    page.eval("document.querySelector('.git-options').click()")
    page.eval(f"[...document.querySelectorAll('.pop button')].find(b => b.textContent === '{label}').click()")


def test_git_tabs_and_review_actions(client, chrome_page):
    root = client.hub.cwd
    init_git(root)
    (root / 'a.txt').write_text('second\n')
    git(root, 'commit', '-am', 'next')
    (root / 'a.txt').write_text('stashed\n')
    git(root, 'stash', 'push', '-m', 'saved')
    page = chrome_page
    start(page, client, create(client))
    page.eval("freehandWorkbench.open('git')")
    assert page.eval("[...document.querySelectorAll('.wb-tabs button')].map(b => b.dataset.name)") == [
        'Changes', 'History', 'Branches', 'Remotes', 'Worktrees']
    page.eval("document.querySelector('.wb-tabs [data-name=History]').click()")
    assert 'saved' in page.eval("document.querySelector('.git-content').textContent")
    open_review(page, 'Graph')
    page.wait_for("document.querySelector('.vcs-graph')?.textContent.includes('initial')")
    for index, ref in enumerate(('HEAD~', 'HEAD')):
        node = git(root, 'rev-parse', ref).strip()
        page.eval(f"document.querySelectorAll('.vcs-pane input')[{index}].value = '{node}'")
    page.eval("document.querySelector('.vcs-pane button').click()")
    page.wait_for("document.querySelector('.git-patch').textContent.includes('second')")
    open_review(page, 'Overview')
    page.wait_for("document.querySelector('.vcs-pane').textContent.includes('Integrated')")
    open_review(page, 'Stashes')
    page.wait_for("document.querySelector('.vcs-pane').textContent.includes('saved')")
    page.eval("[...document.querySelectorAll('.vcs-pane button')].find(b=>b.textContent==='Preview').click()")
    page.wait_for("document.querySelector('.git-patch').textContent.includes('stashed')")
    assert not page.exceptions


def test_review_and_resolve(client, chrome_page):
    from test_vcs_review import git_conflict
    git_conflict(client.hub.cwd)
    page = chrome_page
    start(page, client, create(client))
    page.eval("freehandWorkbench.open('git')")
    page.eval("[...document.querySelectorAll('.git-content button')]"
              ".find(b => b.textContent === 'Review conflicts…').click()")
    page.wait_for("document.querySelectorAll('.vcs-sides textarea').length === 3")
    assert page.eval("[...document.querySelectorAll('.vcs-sides textarea')].map(t=>t.value)") == [
        'local\n', 'one\n', 'incoming\n']
    page.eval("document.querySelectorAll('.vcs-sides button')[2].click()")
    assert page.eval("document.querySelector('.vcs-conflict > label textarea').value") == 'incoming\n'
    page.eval("document.querySelector('.vcs-conflict > button').click()")
    page.wait_for('dialog.open')
    page.eval("dialog.querySelector('.ink').click()")
    page.wait_for("!document.querySelector('.vcs-conflict') && !!document.querySelector('.git-files')")
    assert git(client.hub.cwd, 'show', ':a.txt') == 'incoming\n'
    assert not page.exceptions
