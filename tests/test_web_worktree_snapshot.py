"""The three visible worktree lists share the same manually refreshed project snapshot."""
from browser_ui import click, key, refresh_worktrees, review_screenshots, save_worktrees
from freehand import session
from test_gitflow import client as git_client, linked
from test_mercurial import client as hg_client, repo as hg_repo
from test_web_e2e import chrome_page as browser
from test_web_workbench import start
from test_workbench import git

client = git_client
mercurial = hg_client
repo = hg_repo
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
    assert page.eval("""['.chip.worktree .checkout-icon', '.checkout-current .tree-path', '.other-tree .tree-path',
        '.git-worktree .what b'].every(s => document.querySelector(s + ' path')?.getAttribute('d') === ICONS.worktree)
        && document.querySelector('.tree-open path').getAttribute('d') === ICONS.folderOpen""")
    review_screenshots(page, 'worktree-icon-menu')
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
    assert not page.eval("!!document.querySelector('.draft-trees .hg-discover')")
    assert page.eval("""document.querySelector('.draft-summary [name=directory]').previousElementSibling
        .querySelector('path').getAttribute('d') === ICONS.worktree""")
    review_screenshots(page, 'worktree-icon-draft')
    session.set_title(user, 'Again')
    click(page, '.draft-trees .tree-refresh')
    page.wait_for("document.querySelector('.draft-trees [title*=linked] small')?.title === 'Again'")
    assert not page.exceptions


def test_invalid_snapshot_offers_manual_refresh_at_each_entry(client, chrome_page, isolated_home):
    root, _, sid = linked(client)
    save_worktrees(client, root)
    cache, = (isolated_home / 'cache/worktrees/git').glob('*.json')
    cache.write_text('{')
    page = chrome_page
    start(page, client, sid)
    page.wait_for("document.querySelector('.chip.worktree')?.checkVisibility()")
    page.eval('window.freehandLanguage("zh")')
    page.eval("freehandWorkbench.open('git', {worktrees:true})")
    page.wait_for("document.querySelector('.snapshot-empty')?.textContent.includes('无法读取')")
    click(page, '.chip.worktree')
    page.wait_for("document.querySelector('.worktrees-menu .empty')?.textContent.includes('无法读取')")
    review_screenshots(page, 'snapshot')
    key(page, 'Escape')
    page.eval(f'openFolder({str(root)!r})')
    page.wait_for("document.querySelector('.draft-trees')?.textContent.includes('无法读取')")
    assert cache.read_text() == '{'
    click(page, '.draft-trees .tree-refresh')
    page.wait_for("document.querySelectorAll('.draft-trees .draft-option').length === 2")
    page.wait_for("!document.querySelector('.draft-trees').textContent.includes('无法读取')")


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


def test_worktree_toolbar_search_and_tab_switch(client, chrome_page, tmp_path):
    root, other, sid = linked(client)
    peer = session.create(other, interactive=True)
    session.set_title(peer, '登录检查')
    for i in range(8):
        git(root, 'worktree', 'add', '-b', f'topic-{i}', str(tmp_path / f'task-{i}'))
    save_worktrees(client)
    page = chrome_page
    start(page, client, sid)
    page.eval("freehandWorkbench.open('git', {worktrees:true})")
    page.wait_for("!!document.querySelector('.worktree-tools input')")
    assert page.eval("document.querySelectorAll('#drawer .refresh').length === 1 && "
                     "!document.querySelector('#drawer-tools .refresh')")
    buttons = page.eval("[...document.querySelectorAll('.worktree-tools button')].map(b => b.ariaLabel)")
    assert buttons == ['New worktree', 'AI Cleanup', 'Refresh']
    page.eval("""window.filterBox = document.querySelector('.worktree-tools input');
        window.results = () => [...document.querySelectorAll('.git-worktree:not([hidden]) .what b')]
          .map(node => node.textContent);
        window.filterTrees = text => { filterBox.value = text; filterBox.dispatchEvent(new Event('input'));
          return results(); };
        window.treeRequests = 0;
        const original = window.fetch;
        window.fetch = (...args) => {
          if (String(args[0]).includes('worktree-snapshot')) treeRequests++;
          return original(...args);
        };""")
    before = page.eval('results()')
    assert len(before) == 10
    for query in (' LINKED 中文 ', 'feature/natIVE', '登录'):
        assert page.eval(f'filterTrees({query!r})') == ['feature/native']
    assert page.eval("filterTrees('no-matches')") == []
    assert page.eval("document.querySelector('.worktree-no-match').checkVisibility()")
    assert page.eval("filterTrees('')") == before
    assert page.eval("filterTrees('登录')") == ['feature/native']
    assert page.eval('treeRequests') == 0
    session.set_title(peer, 'Updated')
    refresh_worktrees(page)
    assert page.eval("filterBox.isConnected && filterBox.value === '登录' && !results().length")
    assert page.eval('treeRequests') == 1
    assert page.eval("filterTrees('')") == before
    page.eval("document.querySelector('.workbench').style.width = '280px'")
    assert page.eval("""(() => {
        const bar = document.querySelector('.worktree-tools'), list = document.querySelector('.git-content');
        const top = bar.getBoundingClientRect().top;
        list.scrollTop = list.scrollHeight;
        return list.scrollTop > 0 && top === bar.getBoundingClientRect().top && bar.scrollWidth <= bar.clientWidth
          && !bar.querySelector('.worktree-new').innerText && bar.querySelector('.worktree-new').title;
    })()""")
    click(page, '.wb-tabs [data-name=Branches]')
    page.wait_for("!!document.querySelector('.branch-tools .refresh')")
    assert page.eval("""(() => {
        const bar = document.querySelector('.branch-tools'), buttons = [...bar.querySelectorAll('button.icon')];
        return bar.scrollWidth <= bar.clientWidth && bar.querySelector('.branch-mainline').offsetWidth > 0
          && bar.querySelector('input').offsetWidth >= 60 && buttons.length === 3 && buttons.every(b =>
            b.title && b.getAttribute('aria-label') && b.querySelector('.i').checkVisibility()
            && !b.innerText);
    })()""")
    assert page.eval("!document.querySelector('.worktree-tools')")
    click(page, '.wb-tabs [data-name=Changes]')
    page.wait_for("document.querySelector('#drawer-tools .refresh')?.title === 'Refresh'")
    assert page.eval("!document.querySelector('#drawer-tools .refresh span')")
    assert page.eval("document.querySelectorAll('#drawer .refresh').length") == 1
    assert not page.exceptions


def test_hg_collect_during_refresh_finds_external_share(mercurial, repo, chrome_page, tmp_path, monkeypatch):
    import threading
    from freehand import worktree_snapshot
    from freehand.vcs import hg
    from test_workbench import create

    other = tmp_path / 'fresh-share'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(other))
    session.set_trust(other, True)
    page = chrome_page
    start(page, mercurial, create(mercurial))
    page.wait_for("document.querySelector('.chip.worktree')?.checkVisibility()", 30)
    click(page, '.chip.worktree')
    page.wait_for("!!document.querySelector('.worktrees-menu .hg-discover')")
    entered, release = threading.Event(), threading.Event()
    info = worktree_snapshot._hg_info

    def pause(*args):
        entered.set()
        assert release.wait(20)
        return info(*args)

    monkeypatch.setattr(worktree_snapshot, '_hg_info', pause)
    click(page, '.worktrees-menu .tree-refresh')
    try:
        assert entered.wait(10)
        assert page.eval("!!document.querySelector('.worktrees-menu .hg-discover:enabled')")
        click(page, '.worktrees-menu .hg-discover')
        assert page.eval("!!document.querySelector('.worktrees-menu .hg-discover:disabled')")
    finally:
        release.set()
    page.wait_for("document.querySelector('.worktrees-menu .other-tree')?.textContent.includes('fresh-share')", 30)
    page.wait_for("!!document.querySelector('.worktrees-menu .tree-refresh:enabled')", 30)
    assert any(row['path'] == str(other) for row in worktree_snapshot.read(repo)['worktrees'])
    assert not page.exceptions
