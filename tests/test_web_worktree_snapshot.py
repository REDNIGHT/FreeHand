"""The three visible worktree lists share the same manually refreshed project snapshot."""
from browser_ui import click, key
from freehand import session
from test_gitflow import client as git_client, linked
from test_web_e2e import chrome_page as browser
from test_web_workbench import start
from test_workbench import git

client = git_client
chrome_page = browser


def test_manual_worktree_menu_panel_and_draft(client, chrome_page, tmp_path):
    root, other, sid = linked(client)
    user = session.create(other, interactive=True)
    session.set_title(user, 'Review')
    page = chrome_page
    start(page, client, sid)
    page.wait_for("document.querySelector('.chip.worktree')?.checkVisibility()")
    page.eval("freehandWorkbench.open('git', {worktrees:true})")
    page.wait_for("!!document.querySelector('.snapshot-empty')")
    click(page, '.chip.worktree')
    page.wait_for("!!document.querySelector('.worktrees-menu .tree-refresh')")
    assert not page.eval("!!document.querySelector('.chip.worktree .tree-count, .other-tree')")
    page.call('Input.insertText', {'text': 'linked'})
    click(page, '.worktrees-menu .tree-refresh')
    page.wait_for("document.querySelector('.other-tree .tree-count')?.textContent === '1'")
    page.wait_for("document.querySelectorAll('.git-worktree time').length === 2")
    assert page.eval("document.querySelector('.worktrees-menu input').value") == 'linked'
    assert page.eval("document.querySelector('.other-tree .tree-count').title") == 'Review'
    assert not page.eval("!!document.querySelector('.git-worktree .tree-count')")
    assert page.eval("document.querySelectorAll('.git-worktree .checkout-users a').length") == 2
    key(page, 'Escape')
    git(root, 'worktree', 'add', '-b', 'extra', str(tmp_path / 'extra'))
    session.set_title(user, 'Updated')
    page.eval('freehandPanels.refresh()')
    assert page.eval("document.querySelectorAll('.git-worktree').length") == 2
    assert 'Review' in page.eval("document.querySelector('.git-content').textContent")
    click(page, '#drawer .refresh')
    page.wait_for("document.querySelectorAll('.git-worktree time').length === 3")
    assert 'Updated' in page.eval("document.querySelector('.git-content').textContent")
    page.eval(f'openFolder({str(root)!r})')
    page.wait_for("document.querySelectorAll('.draft-trees .draft-option').length === 3")
    assert page.eval("document.querySelector('.draft-trees [title*=linked] small').title") == 'Updated'
    session.set_title(user, 'Again')
    click(page, '.draft-trees .tree-refresh')
    page.wait_for("document.querySelector('.draft-trees [title*=linked] small')?.title === 'Again'")
    assert not page.exceptions


def test_path_then_users_then_commits_and_failed_refresh_restores_snapshot(client, chrome_page, monkeypatch):
    import threading
    from freehand import checkout_activity, worktree_snapshot
    root, other, sid = linked(client)
    peer = session.create(other, interactive=True)
    session.set_title(peer, 'Occupant')
    page = chrome_page
    start(page, client, sid)
    page.eval("freehandWorkbench.open('git', {worktrees:true})")
    page.wait_for("!!document.querySelector('.snapshot-empty')")
    users, commits = threading.Event(), threading.Event()
    occupancy, git_trees = checkout_activity.occupancy, checkout_activity.git_trees

    def delayed_users(*a, **kw):
        assert users.wait(15)
        return occupancy(*a, **kw)

    def delayed_commits(*a, **kw):
        assert commits.wait(15)
        return git_trees(*a, **kw)

    monkeypatch.setattr(checkout_activity, 'occupancy', delayed_users)
    monkeypatch.setattr(checkout_activity, 'git_trees', delayed_commits)
    click(page, '#drawer .refresh')
    try:
        page.wait_for("document.querySelectorAll('.git-worktree').length === 2")
        assert not page.eval("!!document.querySelector('.checkout-users a, .git-worktree time')")
        assert not worktree_snapshot.read(root)['worktrees']
        users.set()
        page.wait_for("document.querySelectorAll('.git-worktree .checkout-users a').length === 2")
        assert not page.eval("!!document.querySelector('.git-worktree time')")
    finally:
        users.set()
        commits.set()
    page.wait_for("document.querySelectorAll('.git-worktree time').length === 2 && !document.querySelector("
                  "'#drawer .refresh').disabled")
    git(root, 'worktree', 'add', '-b', 'third', str(root.parent / 'third'))

    def refuse(path, data):
        raise PermissionError('Could not write snapshot')

    monkeypatch.setattr(session, '_atomic_write_json', refuse)
    click(page, '#drawer .refresh')
    page.wait_for("$('notice').textContent.includes('Could not write snapshot')")
    assert page.eval("document.querySelectorAll('.git-worktree').length") == 2
    assert len(worktree_snapshot.read(root)['worktrees']) == 2
    assert not page.exceptions


def test_refresh_survives_menu_close_and_cannot_repaint_another_project(client, chrome_page, tmp_path, monkeypatch):
    import threading
    from freehand import checkout_activity, worktree_snapshot
    from test_gitflow import repo
    root, _, sid = linked(client)
    other = tmp_path / 'different'
    other.mkdir()
    repo(other)
    client.hub.list_project(other, True)
    session.set_trust(other, True)
    page = chrome_page
    start(page, client, sid)
    page.wait_for("document.querySelector('.chip.worktree')?.checkVisibility()")
    release = threading.Event()
    original = checkout_activity.occupancy

    def block(*args, **kwargs):
        assert release.wait(20)
        return original(*args, **kwargs)

    monkeypatch.setattr(checkout_activity, 'occupancy', block)
    click(page, '.chip.worktree')
    page.wait_for("!!document.querySelector('.worktrees-menu .tree-refresh')")
    click(page, '.worktrees-menu .tree-refresh')
    try:
        page.wait_for("!!document.querySelector('.worktrees-menu .other-tree')")
        key(page, 'Escape')
        page.eval(f'openFolder({str(other)!r})')
        page.wait_for("document.querySelector('.draft-trees .draft-option')?.title.endsWith('/different')")
    finally:
        release.set()
    page.wait_for("performance.getEntriesByType('resource').some(r => r.name.endsWith('/worktree-snapshot'))")
    assert len(worktree_snapshot.read(root)['worktrees']) == 2
    assert not worktree_snapshot.read(other)['worktrees']
    assert page.eval("document.querySelectorAll('.draft-trees .draft-option').length") == 1
    assert not page.exceptions
