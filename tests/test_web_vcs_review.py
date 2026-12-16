"""Git keeps its original tabs and actions even during a merge conflict."""
from test_gitflow import client as git_client, repo as init_git
from test_web_e2e import chrome_page as page_fixture
from test_web_workbench import start
from test_workbench import create, git

client = git_client
chrome_page = page_fixture


def test_git_tabs_and_original_actions(client, chrome_page):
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
    page.eval("document.querySelector('.git-options').click()")
    assert page.eval("[...document.querySelectorAll('.pop button')].map(b => b.textContent)") == [
        'Fetch', 'Pull', 'Push', 'Open in editor', 'Stash (including untracked)', 'Pop stash']
    assert not page.exceptions


def test_conflicts_stay_in_the_regular_changes_list(client, chrome_page):
    from test_vcs_review import git_conflict
    git_conflict(client.hub.cwd)
    page = chrome_page
    start(page, client, create(client))
    page.eval("freehandWorkbench.open('git')")
    assert page.eval("document.querySelector('.wb-tabs .on').dataset.name") == 'Changes'
    assert page.eval("document.querySelector('.git-files [data-path=\"a.txt\"] .git-st').textContent") == 'UU'
    assert 'Review conflicts' not in page.eval("document.querySelector('.git-content').textContent")
    assert not page.eval("!!document.querySelector('.vcs-conflict')")
    assert git(client.hub.cwd, 'ls-files', '-u', '--', 'a.txt')
    assert not page.exceptions
