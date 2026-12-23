"""Repeated checkout removals in one open panel, using disposable Git and Hg repositories."""
from pathlib import Path

import pytest

from browser_ui import click, key, save_worktrees
from test_gitflow import client as git_client, repo as init_git
from test_mercurial import client as hg_client, repo as hg_repo
from test_web_e2e import chrome_page as page_fixture
from test_web_workbench import start
from test_workbench import create, git, post

client = git_client
mercurial = hg_client
repo = hg_repo
chrome_page = page_fixture


@pytest.mark.parametrize('kind', ['git', 'hg'])
def test_remove_two_worktrees_without_reopening(request, chrome_page, kind):
    server = request.getfixturevalue('client' if kind == 'git' else 'mercurial')
    root, page = server.hub.cwd, chrome_page
    if kind == 'git':
        init_git(root)
    sid = create(server)
    targets = set()
    for name in ('first', 'second'):
        data = {'branch': name} if kind == 'git' else {'mode': 'folder', 'base': '0'}
        code, result = post(server, 'git', sid, action='worktree-add', **data)
        assert code == 200, result
        targets.add(Path(result['path' if kind == 'git' else 'share']))
    assert len(targets) == 2
    save_worktrees(server)
    start(page, server, sid)
    page.eval("freehandLanguage('zh'); freehandWorkbench.open('git', {worktrees:true})")
    count = f"document.querySelectorAll('.{kind}-worktree').length"
    action = f'.{kind}-worktree .danger:not(:disabled)'
    page.wait_for(count + ' === 3', timeout=35)
    page.eval("""window.originalRow = document.querySelector('.git-worktree, .hg-worktree');
        window.snapshotReads = 0;
        const priorFetch = window.fetch;
        window.fetch = (url, ...args) => {
          if (String(url).includes('/worktree-snapshot')) snapshotReads++;
          return priorFetch(url, ...args);
        }""")
    for remaining in (2, 1):
        click(page, action)
        page.wait_for('dialog.open')
        target = Path(page.eval("dialog.querySelector('p').textContent.split('\\n')[0]"))
        assert target in targets
        assert page.eval("!!dialog.querySelector('input[type=checkbox]:enabled:not(:checked)')")
        click(page, 'dialog[open] input[type=checkbox]')
        assert page.eval("dialog.querySelector('input[type=checkbox]').checked")
        click(page, 'dialog[open] button.danger')
        page.wait_for(count + f' === {remaining}', timeout=35)
        assert page.eval('originalRow.isConnected && snapshotReads === 0')
        targets.remove(target)
        assert not target.exists() and all(path.exists() for path in targets)
        assert root.is_dir() and page.eval('view.session') == sid
    assert not page.exceptions


@pytest.mark.parametrize('delay', ['receipt', 'refresh'])
def test_second_remove_click_during_first_refresh(client, chrome_page, delay):
    root, page = client.hub.cwd, chrome_page
    init_git(root)
    sid = create(client)
    for name in ('one', 'two'):
        status, result = post(client, 'git', sid, action='worktree-add', branch=name)
        assert status == 200
    second = Path(result['path'])
    save_worktrees(client)
    start(page, client, sid)
    page.eval("freehandWorkbench.open('git', {worktrees:true})")
    page.wait_for("document.querySelectorAll('.git-worktree').length === 3")
    page.eval(f"window.delay = '{delay}'")
    page.eval('''(() => {
      const fetch = window.fetch.bind(window);
      window.deleting = false;
      window.fetch = async (path, options) => {
        const response = await fetch(path, options);
        if (path === '/api/workbench/git' && JSON.parse(options.body).action === 'worktree-remove') {
          window.deletedCount = (window.deletedCount || 0) + 1;
          deleting = true;
          if (delay === 'receipt' && !window.releaseRefresh) await new Promise(done => window.releaseRefresh = done);
        } else if (deleting && path === '/api/workbench/worktree-snapshot'
                   && options.method === 'POST' && !window.releaseRefresh) {
          await new Promise(done => window.releaseRefresh = done);
        }
        return response;
      };
      window.remaining = () => [...document.querySelectorAll('.git-worktree')].find(row =>
        row.querySelector('.what b').textContent === 'two');
    })()''')
    click(page, '.git-worktree:has(.what[title^=one]) .danger')
    page.wait_for('dialog.open')
    click(page, 'dialog[open] input[type=checkbox]')
    click(page, 'dialog[open] button.danger')
    page.wait_for('!!window.deletedCount')
    if delay == 'refresh':
        page.wait_for("document.querySelectorAll('.git-worktree').length === 2")
        page.eval("document.querySelector('#drawer .refresh').click()")
    page.wait_for('!!window.releaseRefresh')
    if delay == 'receipt':
        assert page.eval("document.querySelectorAll('.git-worktree').length") == 3
    x, y = page.eval('''(() => {
      const b = remaining().querySelector('.danger');
      const r = b.getBoundingClientRect();
      return [r.left + r.width / 2, r.top + r.height / 2];
    })()''')
    point = {'x': x, 'y': y, 'button': 'left', 'clickCount': 1}
    page.call('Input.dispatchMouseEvent', dict(point, type='mousePressed', buttons=1))
    page.eval('releaseRefresh()')
    if delay == 'receipt':
        page.wait_for("!document.querySelector('.git-worktree + .git-worktree .danger:disabled')")
    else:
        page.wait_for("!document.querySelector('#drawer .refresh').disabled")
    page.call('Input.dispatchMouseEvent', dict(point, type='mouseReleased', buttons=0))
    assert page.eval('dialog.open'), 'The second click was dropped while the first removal refreshed the list'
    assert str(second) in page.eval("dialog.querySelector('p').textContent")
    assert not page.eval("dialog.querySelector('input[type=checkbox]').checked")
    click(page, 'dialog[open] input[type=checkbox]')
    click(page, 'dialog[open] button.danger')
    page.wait_for('deletedCount === 2')
    page.wait_for("document.querySelectorAll('.git-worktree').length === 1")
    assert not second.exists() and git(root, 'branch', '--list', 'two').strip() == 'two'
    assert not page.exceptions


def test_failed_second_removal_keeps_the_row_and_can_retry(client, chrome_page):
    root, page = client.hub.cwd, chrome_page
    init_git(root)
    sid = create(client)
    for name in ('clean', 'dirty'):
        status, result = post(client, 'git', sid, action='worktree-add', branch=name)
        assert status == 200
    target = Path(result['path'])
    untracked = target / 'keep-me'
    untracked.write_text('not committed')
    save_worktrees(client)
    start(page, client, sid)
    page.eval("freehandWorkbench.open('git', {worktrees:true})")

    def remove(name):
        click(page, f'.git-worktree:has(.what[title^={name}]) .danger')
        page.wait_for('dialog.open')
        click(page, 'dialog[open] input[type=checkbox]')
        click(page, 'dialog[open] button.danger')

    remove('clean')
    page.wait_for("!document.querySelector('.git-worktree + .git-worktree .danger:disabled')")
    page.wait_for("document.querySelectorAll('.git-worktree').length === 2")
    remove('dirty')
    page.wait_for("!$('notice').hidden && !!document.querySelector('.git-worktree .danger:enabled')")
    assert untracked.read_text() == 'not committed'
    assert page.eval("document.querySelectorAll('.git-worktree').length") == 2
    untracked.unlink()
    remove('dirty')
    page.wait_for("!document.querySelector('.git-worktree + .git-worktree .danger:disabled')")
    page.wait_for("document.querySelectorAll('.git-worktree').length === 1")
    assert not target.exists() and (root / 'a.txt').is_file()
    assert not page.exceptions


def test_filtered_removal_keeps_query_and_cancel_preserves_row(client, chrome_page):
    root, page = client.hub.cwd, chrome_page
    init_git(root)
    sid = create(client)
    status, result = post(client, 'git', sid, action='worktree-add', branch='only-match')
    assert status == 200
    save_worktrees(client)
    start(page, client, sid)
    page.eval("freehandWorkbench.open('git', {worktrees:true})")
    click(page, '.worktree-tools input')
    page.call('Input.insertText', {'text': 'only-match'})
    remove = '.git-worktree:not([hidden]) .danger'
    click(page, remove)
    page.wait_for('dialog.open')
    key(page, 'Escape')
    page.wait_for("!dialog.open && !!document.querySelector('.git-worktree:not([hidden]) .danger:enabled')")
    click(page, remove)
    page.wait_for('dialog.open')
    click(page, 'dialog[open] button.danger')
    page.wait_for("!!document.querySelector('.worktree-no-match')")
    assert page.eval("document.querySelector('.worktree-tools input').value") == 'only-match'
    assert page.eval("document.querySelectorAll('.git-worktree').length") == 1
    assert Path(result['path']).is_dir() and not page.exceptions
