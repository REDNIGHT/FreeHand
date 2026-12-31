"""Repeated checkout removals in one open panel, using disposable Git and Hg repositories."""
from pathlib import Path

import pytest

from browser_ui import click, click_worktree, key, review_screenshots, save_worktrees
from freehand.vcs import hg
from test_gitflow import client as git_client, repo as init_git
from test_mercurial import client as hg_client, repo as hg_repo
from test_web_e2e import chrome_page as page_fixture
from test_web_workbench import start
from test_workbench import create, get, git, post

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
        click_worktree(page, action)
        page.wait_for('dialog.open')
        target = Path(page.eval("dialog.querySelector('p').textContent.split('\\n')[0]"))
        assert target in targets
        if kind == 'hg':
            assert '直接移到系统废纸篓' in page.eval('dialog.textContent')
            if remaining == 2:
                review_screenshots(page, 'hg-system-trash')
        assert page.eval("!dialog.querySelector('input[type=checkbox]')")
        click(page, 'dialog[open] button.danger')
        page.wait_for(count + f' === {remaining}', timeout=35)
        assert page.eval('originalRow.isConnected && snapshotReads === 0')
        assert target.name in page.eval("$('toasts').innerText")
        targets.remove(target)
        saved = get(server, 'worktree-snapshot', sid, cwd=root)[1]
        assert {Path(w['path']) for w in saved['worktrees']} == targets | {root}
        assert str(target) not in saved['occupancy']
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
    click_worktree(page, '.git-worktree:has(.what[title^=one]) .danger')
    page.wait_for('dialog.open')
    click(page, 'dialog[open] button.danger')
    page.wait_for('!!window.deletedCount')
    if delay == 'refresh':
        page.wait_for("document.querySelectorAll('.git-worktree').length === 2")
        page.eval("document.querySelector('#drawer .refresh').click()")
    page.wait_for('!!window.releaseRefresh')
    if delay == 'receipt':
        assert page.eval("document.querySelectorAll('.git-worktree').length") == 3
        first = "document.querySelector('.git-worktree:has(.what[title^=one]) .danger')"
        assert page.eval(first + '.ariaLabel') == 'Removing…'
        assert page.eval(first + ".querySelector('path').getAttribute('d') === ICONS.hourglass")
    x, y = page.eval('''(() => {
      const b = remaining().querySelector('.danger');
      const r = b.getBoundingClientRect();
      return [r.left + r.width / 2, r.top + r.height / 2];
    })()''')
    point = {'x': x, 'y': y, 'button': 'left', 'clickCount': 1}
    page.call('Input.dispatchMouseEvent', dict(point, type='mouseMoved'))
    page.call('Input.dispatchMouseEvent', dict(point, type='mousePressed', buttons=1))
    page.eval('releaseRefresh()')
    if delay == 'receipt':
        page.wait_for("!document.querySelector('.git-worktree + .git-worktree .danger:disabled')")
    else:
        page.wait_for("!document.querySelector('#drawer .refresh').disabled")
    page.call('Input.dispatchMouseEvent', dict(point, type='mouseReleased', buttons=0))
    assert page.eval('dialog.open'), 'The second click was dropped while the first removal refreshed the list'
    assert str(second) in page.eval("dialog.querySelector('p').textContent")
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
        click_worktree(page, f'.git-worktree:has(.what[title^={name}]) .danger')
        page.wait_for('dialog.open')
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


def test_snapshot_write_failure_does_not_report_a_failed_deletion(client, chrome_page, monkeypatch):
    from freehand import session, worktree_snapshot

    root, page = client.hub.cwd, chrome_page
    init_git(root)
    sid = create(client)
    target = root.parent / 'topic'
    git(root, 'worktree', 'add', '-b', 'topic', str(target))
    save_worktrees(client)
    start(page, client, sid)
    page.eval("freehandWorkbench.open('git', {worktrees:true})")
    page.wait_for("document.querySelectorAll('.git-worktree').length === 2")
    path = worktree_snapshot._project(root)[2]
    write = session._atomic_write_json

    def fail_snapshot(file, data):
        if file == path:
            raise OSError('read-only snapshot')
        write(file, data)

    monkeypatch.setattr(session, '_atomic_write_json', fail_snapshot)
    click_worktree(page, '.git-worktree .danger:not(:disabled)')
    click(page, 'dialog[open] button.danger')
    page.wait_for("document.querySelectorAll('.git-worktree').length === 1")
    messages = page.eval("$('toasts').innerText")
    assert 'Worktree removed: topic' in messages and 'Click refresh' in messages
    assert not target.exists() and not page.exceptions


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
    click_worktree(page, remove)
    page.wait_for('dialog.open')
    key(page, 'Escape')
    page.wait_for("!dialog.open && !!document.querySelector('.git-worktree:not([hidden]) .danger:enabled')")
    click_worktree(page, remove)
    page.wait_for('dialog.open')
    click(page, 'dialog[open] button.danger')
    page.wait_for("!!document.querySelector('.worktree-no-match')")
    assert page.eval("document.querySelector('.worktree-tools input').value") == 'only-match'
    assert page.eval("document.querySelectorAll('.git-worktree').length") == 1
    assert not Path(result['path']).exists() and not page.exceptions


@pytest.mark.parametrize('kind', ['git', 'hg'])
def test_ai_cleanup_drafts_only_and_keeps_the_snapshot_until_manual_refresh(request, chrome_page, monkeypatch, kind):
    server = request.getfixturevalue('client' if kind == 'git' else 'mercurial')
    root, page = server.hub.cwd, chrome_page
    if kind == 'git':
        init_git(root)
        with monkeypatch.context() as env:
            env.setenv('GIT_COMMITTER_DATE', '2000-01-01T00:00:00Z')
            git(root, 'commit', '--allow-empty', '-m', 'old Git commit')
        create_args, target_key = {'branch': 'old-topic'}, 'path'
    else:
        (root / 'code').write_text('old changeset\n')
        hg(root, 'commit', '-m', 'old Hg changeset', '--date', '2000-01-01 00:00 +0000')
        create_args, target_key = {'mode': 'bookmark', 'branch': 'old-topic', 'base': '1'}, 'share'
    sid = create(server)
    code, result = post(server, 'git', sid, action='worktree-add', **create_args)
    assert code == 200, result
    target = Path(result[target_key])
    save_worktrees(server)
    start(page, server, sid)
    page.eval("freehandLanguage('zh'); freehandWorkbench.open('git', {worktrees:true})")
    count = f"document.querySelectorAll('.{kind}-worktree').length"
    page.wait_for(count + ' === 2', timeout=35)
    new = '新工作树' if kind == 'git' else '新建 Hg Share…'
    assert page.eval("[...document.querySelector('.worktree-tools').children]"
                     ".filter(n => !n.matches('.hg-discover')).map(n => n.ariaLabel || "
                     "n.querySelector('input')?.placeholder)") == ['搜索工作树', new, 'AI清理', '刷新']
    assert page.eval("[...document.querySelectorAll('.worktree-tools button')].every(b => "
                     "!b.innerText && b.querySelector('svg')?.checkVisibility() && b.title)")
    review_screenshots(page, f'{kind}-worktree-ai-cleanup')
    page.eval('''setInput('原有草稿');
      window.snapshotReads = [];
      const fetchBeforeCleanup = window.fetch;
      window.fetch = (url, options) => {
        if (String(url).includes('/worktree-snapshot')) snapshotReads.push(options?.method || 'GET');
        return fetchBeforeCleanup(url, options);
      };''')
    click(page, '.worktree-cleanup')
    draft = page.eval('input.value')
    assert draft.startswith('原有草稿\n\n') and '至少 7 天没有新提交' in draft
    assert '本轮只做只读分析' in draft and '另发一条消息确认具体目标' in draft
    assert '提醒我手动刷新' in draft and 'web.json' in draft
    if kind == 'git':
        assert 'git worktree remove -- <path>' in draft
    else:
        assert '系统废纸篓' in draft
    assert page.eval('document.activeElement === input && !dialog.open && snapshotReads.length === 0')
    c = server.hub.controller(sid)
    assert c.agent.meta['model_calls'] == 0 and target.is_dir()
    code, preview = get(server, 'worktree-cleanup-preview', sid, cwd=root, path=target)
    assert code == 200 and preview.get('confirmation'), preview
    # Simulate the work done in a confirmed turn without using a real model.
    page.eval("view.state.busy = true; dispatchEvent(new Event('freehand-state'))")
    if kind == 'git':
        git(root, 'worktree', 'remove', '--', str(target))
        assert git(root, 'branch', '--list', 'old-topic').strip() == 'old-topic'
    else:
        code, result = post(server, 'git', sid, action='worktree-remove', expected_cwd=str(root), path=str(target),
                            confirm=True, cleanup_confirmation=preview['confirmation'])
        assert code == 200, result
        assert result == {'trashed': True}
    page.eval("view.state.busy = false; dispatchEvent(new Event('freehand-state'))")
    assert not target.exists() and page.eval(count + ' === 2')
    assert page.eval('snapshotReads.length === 0')
    click(page, '.worktree-tools .refresh')
    page.wait_for(count + ' === 1', timeout=35)
    assert page.eval("snapshotReads.join(',') === 'POST'")
    assert not page.exceptions
