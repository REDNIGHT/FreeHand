"""Git keeps its original tabs and actions even during a merge conflict."""
import os
import time

from browser_ui import check_checkout_times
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
    page.wait_for("!!document.querySelector('.commit-row')")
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


def test_git_worktree_remove_only_deletes_when_checked(client, chrome_page, tmp_path):
    root, page = client.hub.cwd, chrome_page
    init_git(root)
    target = tmp_path / 'linked 中文'
    git(root, 'worktree', 'add', '-b', 'side', str(target))
    start(page, client, create(client))
    count = "document.querySelectorAll('.git-worktree').length"
    checkbox = "dialog.querySelector('input[type=checkbox]')"
    page.eval("freehandWorkbench.open('git', {worktrees:true})")
    for delete in (False, True):
        page.wait_for(count + ' === 2')
        assert page.eval("document.querySelector('.git-worktree .danger').disabled")
        page.eval("document.querySelector('.git-worktree .danger:not(:disabled)').click()")
        page.wait_for('dialog.open')
        assert 'Delete worktree' in page.eval('dialog.textContent')
        assert not page.eval(checkbox + '.checked') and not page.eval(checkbox + '.disabled')
        if delete:
            page.eval(checkbox + '.click()')
        page.eval("dialog.querySelector('.danger').click()")
        page.wait_for(count + ' === 1')
        if not delete:
            assert (target / 'a.txt').read_text() == 'one\n'
            assert str(target) in git(root, 'worktree', 'list', '--porcelain')
            page.eval("freehandWorkbench.open('git', {worktrees:true})")
            assert page.eval(count) == 1
            page.eval("document.querySelector('.git-show-hidden').click()")
    assert not target.exists() and (root / 'a.txt').is_file()
    assert git(root, 'branch', '--list', 'side').strip() == 'side'
    assert not page.exceptions


def test_git_worktrees_sort_by_activity_after_current_on_refresh(client, chrome_page, tmp_path):
    from freehand import session
    root, page = client.hub.cwd, chrome_page
    init_git(root)
    for name in ('a', 'b', 'c'):
        git(root, 'worktree', 'add', '-b', name, str(tmp_path / name))
    start(page, client, create(client))
    page.eval("freehandWorkbench.open('git', {worktrees:true})")
    titles = "[...document.querySelectorAll('.git-worktree .what b')].map(b => b.textContent)"
    assert page.eval(titles) == ['main', 'a', 'b', 'c']
    session.create(tmp_path / 'c', interactive=True, web=True)
    page.eval('freehandPanels.refresh()')
    assert page.eval(titles) == ['main', 'c', 'a', 'b']
    file = tmp_path / 'b' / 'a.txt'
    file.write_text('edited')
    future = time.time() + 120
    os.utime(file, (future, future))
    page.eval('freehandPanels.refresh()')
    assert page.eval(titles) == ['main', 'b', 'c', 'a']
    times = "[...document.querySelectorAll('.git-worktree time')].map(t => t.title)"
    assert 'Uncommitted file' in page.eval(times)[1] and 'Conversation' in page.eval(times)[2]
    check_checkout_times(page)
    page.eval("document.querySelector('[data-name=Branches]').click()")
    page.wait_for("document.querySelectorAll('.checkout-ref time').length === 4")
    assert 'Branch tip commit' in page.eval("document.querySelector('.checkout-ref time').title")
    check_checkout_times(page)
    assert not page.exceptions
