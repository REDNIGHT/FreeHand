"""Exercise typed Mercurial refs and first-send behavior with Chrome and an isolated fake provider."""
import json
from pathlib import Path

from browser_ui import refresh_worktrees, save_worktrees
from browser_ui import click, key, review_screenshots
from freehand import conversation_branch, hgflow, hgshares, merge_target, server, session, workbench
from freehand.vcs import hg
from test_mercurial import client as hg_client, repo as hg_repo
from test_web_checkout_draft import edit, fields
from test_web_e2e import chrome_page as browser
from test_web_workbench import start
from test_workbench import create
from test_workspace_context import model as responses

client = hg_client
chrome_page = browser
repo = hg_repo
model = responses


def open_new(page, client):
    start(page, client, create(client))
    page.eval(f'openFolder({json.dumps(str(client.hub.cwd))})')
    page.wait_for("!!document.querySelector('.draft-message:empty')", timeout=45)


def send(page, client):
    page.eval("setInput('First message'); grow()")
    click(page, '#send')
    page.wait_for('!!view.session && !view.sending && !view.state.busy', timeout=60)
    assert page.eval("$('checkout-draft').hidden") and not page.exceptions
    return client.hub.controller(page.eval('view.session'))


def selected(page):
    return fields(page)[2:4]


def test_optional_bookmarks_and_mainline(client, repo, chrome_page, model):
    page = chrome_page
    hg(repo, 'bookmark', 'trunk')
    hg(repo, 'bookmark', '--inactive')
    hg(repo, 'branch', 'release')
    (repo / 'code').write_text('release\n')
    hg(repo, 'commit', '-m', 'release')
    hg(repo, 'bookmark', 'publish')
    hg(repo, 'update', 'default')
    hg(repo, 'bookmark', 'review')
    before = hgflow.current(repo)
    page.set_viewport(1480, 900)
    open_new(page, client)
    assert selected(page) == ['default', 'review']
    edit(page, 'branch', 'release')
    assert page.eval("document.querySelector('.draft-summary [name=branch]').ariaInvalid") == 'true'
    page.eval("setInput('Keep draft'); grow()")
    click(page, '#send')
    page.wait_for("!view.sending && $('notice').innerText.includes('already exists')", timeout=30)
    assert page.eval("!view.session && input.value === 'Keep draft'")
    click(page, '.draft-summary [name=directory]')
    click(page, '.draft-trees .draft-option')
    edit(page, 'target', 'TrUnK')
    key(page, 'Enter')
    assert page.eval("document.querySelector('.draft-summary').title").endswith('review → trunk')
    assert selected(page) == ['default', 'review']
    click(page, '.draft-summary [name=directory]')
    edit(page, 'bookmark', '')
    click(page, '.draft-bookmarks [title="No bookmark"]')
    assert selected(page) == ['default', '']
    assert hgflow.current(repo) == before and not model.requests
    c = send(page, client)
    assert c.cwd == repo and hgflow.current(repo)['bookmark'] == ''
    assert hg(repo, 'log', '-r', 'review', '-T', '{node}') == before['node']
    saved = conversation_branch.merge_prefs(c.dir)
    assert saved['hgRef'] == {'kind': 'bookmark', 'name': 'trunk', 'path': str(repo)}
    assert len(model.requests) == 1
    page.eval(f'openFolder({json.dumps(str(repo))})')
    page.wait_for("document.querySelector('.draft-summary [name=target]')?.value === 'trunk'", timeout=30)
    edit(page, 'target', '')
    click(page, '.draft-targets [title="No mainline"]')
    assert page.eval('freehandNewSession(true)')['worktree']['target'] == ''


def test_share_bookmark_layout(client, repo, chrome_page, model):
    page = chrome_page
    hg(repo, 'bookmark', 'review')
    hg(repo, 'bookmark', 'trunk')
    for name in ('login', 'search', 'trunk'):
        hgshares.bind(repo, {'vcs': 'hg', 'mode': 'bookmark', 'branch': name}, prefer_name=True)
    page.set_viewport(1480, 900)
    save_worktrees(client)
    open_new(page, client)
    assert not page.eval("document.querySelector('.draft-branches')")
    assert not page.eval("document.querySelector('.draft-header .draft-add')")
    assert page.eval("[...document.querySelectorAll('.draft-summary input')].map(i=>i.name)") == [
        'prefix', 'directory', 'branch', 'bookmark', 'target']
    edit(page, 'target', 'trunk')
    assert not page.eval("document.querySelector('.hg-load-marks')")
    page.wait_for("document.querySelectorAll('.draft-targets .draft-target').length === 2", timeout=30)
    assert page.eval("document.querySelector('[name=target]').ariaInvalid") == 'true'
    assert not page.eval("document.querySelector('.draft-targets [aria-pressed=true]')")
    click(page, '.draft-targets .draft-target[title$="/trunk"]')
    assert fields(page)[-1] == 'trunk'
    assert page.eval("document.querySelector('[name=target]').title").endswith('/trunk')
    assert page.eval("document.querySelector('[name=target]').previousElementSibling.isEqualNode(icon('bookmark'))")
    assert page.eval("document.querySelectorAll('.draft-targets [aria-pressed=true]').length") == 1
    chosen = page.eval('freehandNewSession(true)')['worktree']['target']
    assert chosen['name'] == 'trunk' and chosen['path'].endswith('/trunk')
    edit(page, 'target', '')
    assert page.eval("[...document.querySelectorAll('.draft-targets .sub')].map(e=>e.innerText)") == [
        'Branches', 'Bookmarks']
    click(page, '.draft-targets [title=default]')
    assert page.eval("document.querySelector('[name=target]').previousElementSibling.isEqualNode(icon('gitbranch'))")
    edit(page, 'directory', '')
    click(page, '.draft-trees [title$="/login"]')
    page.wait_for("!!document.querySelector('.draft-message:empty')", timeout=30)
    assert selected(page) == ['default', 'login']
    edit(page, 'bookmark', '')
    assert not page.eval("document.querySelector('.draft-bookmarks [title=trunk]')")
    edit(page, 'bookmark', 'feature/login')
    assert selected(page) == ['default', 'feature/login']
    assert page.eval("document.querySelector('[name=bookmark] + small').innerText") == 'New'
    page.eval("freehandLanguage('zh')")
    page.wait_for("document.querySelector('.draft-summary [name=target]')?.ariaLabel === '主线'")
    click(page, '.draft-summary [name=target]')
    assert page.eval("document.querySelector('.draft-targets strong').textContent === '主线'")
    click(page, '.draft-summary [name=directory]')
    assert not page.eval("document.querySelector('#checkout-draft .ai-merge-option')")
    assert 'aiMerge' not in page.eval('freehandNewSession(true)')['worktree']
    review_screenshots(page, 'hg-draft')
    for width, height in [(390, 700), (820, 410)]:
        page.set_viewport(width, height)
        assert page.eval('''(() => {
          const panel = $('checkout-draft'), r = sel => document.querySelector(sel).getBoundingClientRect();
          return panel.scrollWidth <= panel.clientWidth && r('.draft-trees').width === panel.clientWidth &&
            r('.draft-summary').bottom <= r('.draft-trees').top &&
            r('#input').top > 0 && r('.draft-trees').bottom <= innerHeight;
        })()''')
    page.set_viewport(1480, 900)
    c = send(page, client)
    assert c.cwd.name == 'login' and hgflow.current(c.cwd)['bookmark'] == 'feature/login'
    assert hgflow.current(repo)['bookmark'] == 'trunk'
    state = merge_target.choices(c, c.cwd, menu=False)
    assert state['destination'] == {'path': str(repo), 'branch': 'default', 'bookmark': ''}
    assert not state['aiMerge']
    assert '<ai_merge>' not in json.dumps(model.requests[0]['input'])
    page.wait_for("document.querySelector('.chip.merge-target')?.textContent === 'default'", timeout=40)
    assert len(model.requests) == 1


def test_collect_external_share_from_draft(client, repo, tmp_path, chrome_page):
    target = tmp_path / 'studio-docs'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(target))
    page = chrome_page
    open_new(page, client)
    page.eval("freehandLanguage('zh')")
    assert page.eval("!!document.querySelector('.draft-trees .hg-discover + .tree-refresh')")
    refresh_worktrees(page, '.draft-trees .tree-refresh')
    assert page.eval("document.querySelectorAll('.draft-trees .draft-option').length") == 1
    click(page, '.draft-trees .hg-discover')
    page.wait_for("document.querySelectorAll('.draft-trees .draft-option').length === 2 && "
                  "!document.querySelector('.draft-trees button:disabled.icon')", timeout=35)
    assert page.eval("document.querySelector('.draft-option[aria-pressed=true]').title") == str(repo)
    assert page.eval("document.querySelector('.draft-option[aria-pressed=false]').title") == str(target)
    review_screenshots(page, 'hg-draft-collect')
    assert not page.exceptions


def test_native_share_keeps_its_own_ref_scope(client, repo, tmp_path, chrome_page, model):
    page = chrome_page
    native = tmp_path / 'native'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(native))
    session.set_trust(native, True)
    client.hub.list_project(native, True)
    start(page, client, create(client))
    page.eval(f'openFolder({json.dumps(str(native))})')
    page.wait_for("!!document.querySelector('.draft-message:empty')", timeout=45)
    assert page.eval('freehandNewSession(true)')['worktree']['target']['path'] == str(native)
    assert send(page, client).cwd == native
    assert not hgshares.registry(repo).exists() and len(model.requests) == 1


def test_missing_hg_hides_picker_and_allows_first_send(client, repo, chrome_page, model, monkeypatch):
    page = chrome_page
    monkeypatch.setenv('PATH', '')
    page.set_viewport(1380, 825)
    page.navigate(server.address(client.httpd, client.hub))
    page.wait_for("!!view.overview && !!window.freehandNewSession && !$('model').hidden")
    assert page.eval('freehandNewSession(true)') == {}
    page.eval("freehandLanguage('zh'); setInput('请介绍一下这个项目'); grow()")
    assert page.eval("$('checkout-draft').hidden && $('notice').hidden && !$('checkout-bar').offsetHeight")
    review_screenshots(page, 'missing-hg')
    click(page, '#send')
    page.wait_for('!!view.session && !view.sending && !view.state.busy && !freehandPanels.summary()?.repo')
    assert client.hub.controller(page.eval('view.session')).cwd == repo
    assert page.eval("$('notice').hidden && !$('checkout-bar').offsetHeight && !input.value")
    assert len(model.requests) == 1 and not page.exceptions


def test_hg_disappears_after_share_selection_keeps_draft(client, repo, chrome_page, model, monkeypatch):
    page = chrome_page
    hgshares.bind(repo, {'vcs': 'hg', 'mode': 'bookmark', 'branch': 'review'}, prefer_name=True)
    save_worktrees(client)
    open_new(page, client)
    click(page, '.draft-trees [title$="/review"]')
    page.wait_for("!!document.querySelector('.draft-message:empty')", timeout=30)
    before = set(session.sessions_dir().iterdir())
    monkeypatch.setenv('PATH', '')
    page.eval("setInput('Keep this draft'); grow()")
    click(page, '#send')
    page.wait_for("!view.sending && $('notice').innerText.includes('Mercurial')")
    assert page.eval("!view.session && input.value === 'Keep this draft' && !$('checkout-draft').hidden")
    assert set(session.sessions_dir().iterdir()) == before
    assert not model.requests and not page.exceptions


def test_lazy_share_refs_belong_to_one_draft(client, repo, chrome_page, model):
    page = chrome_page
    for name in ('first', 'second'):
        hgshares.bind(repo, {'vcs': 'hg', 'mode': 'bookmark', 'branch': name}, prefer_name=True)
    save_worktrees(client)
    start(page, client, create(client))
    page.set_viewport(1380, 825)
    page.eval('''window.refReads = []; window.releaseRef = {};
      const originalFetch = window.fetch;
      window.fetch = async (...args) => {
        const url = new URL(args[0], location.href);
        if (url.searchParams.get('picker') === 'hg-refs') {
          const name = url.searchParams.get('path').split('/').at(-1);
          refReads.push(name);
          if (name !== 'second' && !releaseRef[name]) {
            await new Promise(resolve => releaseRef[name] = resolve);
          }
        }
        return originalFetch(...args);
      }; freehandLanguage('zh')''')
    page.eval(f'openFolder({json.dumps(str(repo))})')
    page.wait_for("document.querySelectorAll('.draft-trees .draft-option').length === 3 && !!releaseRef.source")
    assert page.eval('refReads') == ['source']
    assert page.eval("document.querySelector('.draft-message').textContent.includes('正在加载')")
    review_screenshots(page, 'hg-lazy-loading')
    page.eval('releaseRef.source()')
    page.wait_for("!!document.querySelector('.draft-message:empty')", timeout=30)
    first, second = '.draft-trees [title$="/first"]', '.draft-trees [title$="/second"]'
    click(page, first)
    click(page, first)
    assert page.eval('refReads') == ['source', 'first']
    assert page.eval("document.querySelector('.draft-summary [name=bookmark]').disabled")
    click(page, second)
    page.wait_for("!!document.querySelector('.draft-message:empty')", timeout=30)
    assert selected(page) == ['default', 'second']
    page.eval('releaseRef.first()')
    page.wait_for("performance.getEntriesByType('resource').filter(e=>e.name.includes('picker=hg-refs')).length >= 3",
                  timeout=30)
    assert selected(page) == ['default', 'second']
    click(page, first)
    page.wait_for("!!document.querySelector('.draft-message:empty')")
    click(page, second)
    assert selected(page) == ['default', 'second']
    assert page.eval('refReads') == ['source', 'first', 'second']
    review_screenshots(page, 'hg-lazy-selected')
    page.eval(f'openFolder({json.dumps(str(repo))})')
    page.wait_for("!!document.querySelector('.draft-message:empty')", timeout=30)
    assert page.eval('refReads') == ['source', 'first', 'second', 'source']
    assert not page.exceptions and not model.requests


def test_failed_share_read_retries_without_sending_elsewhere(client, repo, chrome_page, model, monkeypatch):
    page = chrome_page
    hgshares.bind(repo, {'vcs': 'hg', 'mode': 'bookmark', 'branch': 'retry'}, prefer_name=True)
    save_worktrees(client)
    open_new(page, client)
    original = hgflow.branch_view
    reads = []

    def fail_once(folder, **kwargs):
        if folder.name == 'retry':
            reads.append(folder)
            if len(reads) == 1:
                raise workbench.WorkbenchError('Share temporarily unavailable', 409)
        return original(folder, **kwargs)

    monkeypatch.setattr(hgflow, 'branch_view', fail_once)
    click(page, '.draft-trees [title$="/retry"]')
    page.wait_for("!!document.querySelector('.draft-message [role=status] button')")
    page.eval("setInput('Keep this draft'); grow()")
    click(page, '#send')
    page.wait_for("!view.sending && $('notice').innerText.includes('Share temporarily unavailable')")
    assert page.eval("!view.session && input.value === 'Keep this draft'")
    assert len(reads) == 1 and not model.requests
    click(page, '.draft-message [role=status] button')
    page.wait_for("!!document.querySelector('.draft-message:empty')", timeout=30)
    assert len(reads) == 2 and not page.exceptions
    assert page.eval('freehandNewSession(true)')['worktree']['path'] == str(reads[0])


def test_draft_reads_and_redraws_are_local(client, repo, chrome_page, model, monkeypatch):
    page = chrome_page
    hg(repo, 'bookmark', 'trunk')
    for name in ('review', 'design'):
        hgshares.bind(repo, {'vcs': 'hg', 'mode': 'bookmark', 'branch': name}, prefer_name=True)
    save_worktrees(client)
    start(page, client, create(client))
    page.wait_for('!!freehandPanels.summary()?.repo')
    # Don't count the previous conversation's asynchronous mainline lookup as a draft read.
    page.wait_for("!!document.querySelector('.chip.merge-target[data-status=merged]')", timeout=30)
    commands = []
    original = hgflow.hg

    def counted(folder, action, *args, **kwargs):
        commands.append((folder.name, action))
        return original(folder, action, *args, **kwargs)

    monkeypatch.setattr(hgflow, 'hg', counted)
    page.eval(f'void openFolder({json.dumps(str(repo))})')
    page.wait_for("!!document.querySelector('.draft-message:empty') && "
                  "document.querySelector('.draft-trees small').textContent.includes('chats') && "
                  "freehandPanels.summary()?.vcs === 'hg'", timeout=35)
    assert commands.count(('source', 'log')) == 1
    assert commands.count(('source', 'branches')) == 1
    assert commands.count(('source', 'bookmarks')) == 1
    click(page, '.draft-trees [title$="/review"]')
    page.wait_for("!!document.querySelector('.draft-message:empty')", timeout=30)
    assert ('review', 'branches') not in commands
    assert commands.count(('review', 'bookmarks')) == 1 and commands.count(('review', 'log')) == 1
    assert selected(page) == ['default', 'review']
    page.eval("window.markNode = document.querySelector('.draft-summary [name=bookmark]'); "
              "window.targetNode = document.querySelector('.draft-summary [name=target]')")
    edit(page, 'directory', 'rev')
    assert page.eval('markNode.isConnected && targetNode.isConnected')
    page.eval("window.leftNode = document.querySelector('.draft-trees .draft-option')")
    edit(page, 'target', '')
    click(page, '.draft-targets .draft-target[title$="/review"]')
    assert page.eval("document.querySelector('.draft-summary [name=target]').value") == 'review'
    edit(page, 'target', 'tru')
    click(page, '.draft-targets .draft-target:has(.ref-bookmark)')
    assert fields(page)[-1] == 'trunk'
    assert page.eval('markNode.isConnected && leftNode.isConnected')
    assert not model.requests and not page.exceptions


def test_panel_share_fields_link_independently_and_create_together(client, repo, chrome_page):
    page = chrome_page
    hg(repo, 'bookmark', 'feature/login')
    page.set_viewport(1380, 825)
    start(page, client, create(client))
    page.eval("freehandLanguage('zh'); freehandWorkbench.open('git', {worktrees:true})")
    refresh_worktrees(page)
    click(page, '.worktree-tools .worktree-new')
    page.wait_for("dialog.open && document.activeElement?.name === 'directory'")
    assert page.eval("!dialog.querySelector('select, input[type=checkbox]')")
    assert page.eval("$('share-branch').readOnly && $('share-bookmark').readOnly")
    assert page.eval("$('share-branch').value === 'default' && $('share-bookmark').value === '无书签'")
    assert page.eval("[...dialog.querySelectorAll('.ref-modes [aria-pressed=true]')].map(b=>b.innerText)") == [
        '沿用', '不使用']
    assert page.eval("[...dialog.querySelectorAll('.checkout-preview bdi')].map(e=>e.innerText)") == [
        'source-01', 'default', '无书签']
    assert page.eval("""['.checkout-preview', '.hg-worktree .what b', '.chip.worktree .checkout-icon']
        .every(s => document.querySelector(s + ' path')?.getAttribute('d') === ICONS.worktree)""")
    review_screenshots(page, 'share-default')
    page.set_viewport(360, 640)
    assert page.eval('dialog.scrollWidth <= dialog.clientWidth')
    click(page, 'dialog [name=with-branch]')
    click(page, 'dialog [name=with-bookmark]')
    assert page.eval('dialog.scrollWidth <= dialog.clientWidth')
    assert page.eval("document.activeElement === $('share-bookmark')")
    review_screenshots(page, 'share-narrow')
    click(page, 'dialog .btn:not(.ink)')
    page.set_viewport(1380, 825)
    click(page, '.worktree-tools .worktree-new')
    page.wait_for("dialog.open && document.activeElement?.name === 'directory'")
    page.call('Input.insertText', {'text': 'ui'})
    click(page, 'dialog [name=with-branch]')
    assert page.eval("!$('share-branch').readOnly && $('share-bookmark').readOnly")
    assert page.eval("$('share-branch').value") == 'source-ui'
    page.eval("$('share-branch').select()")
    page.call('Input.insertText', {'text': 'ui-task'})
    page.eval("$('share-directory').select()")
    page.call('Input.insertText', {'text': 'source-panel'})
    assert page.eval("$('share-branch').value") == 'ui-task'
    click(page, 'dialog [name=with-bookmark]')
    assert page.eval("$('share-bookmark').value") == 'feature/login-panel'
    page.eval("$('share-bookmark').select()")
    page.call('Input.insertText', {'text': 'ui-task'})
    click(page, 'dialog .ink')
    assert page.eval("dialog.open && !!dialog.querySelector('[role=alert]').textContent")
    page.eval("$('share-bookmark').select()")
    page.call('Input.insertText', {'text': 'review/ui'})
    page.eval("$('share-directory').select()")
    page.call('Input.insertText', {'text': 'panel'})
    assert page.eval("$('share-bookmark').value") == 'review/ui'
    click(page, 'dialog [name=without-branch]')
    assert page.eval("$('share-branch').readOnly && !$('share-bookmark').readOnly")
    assert page.eval("$('share-branch').value") == 'default'
    click(page, 'dialog [name=with-branch]')
    assert page.eval("!$('share-branch').readOnly && $('share-branch').value === 'ui-task'")
    click(page, 'dialog [name=without-bookmark]')
    assert page.eval("$('share-bookmark').readOnly && !$('share-branch').readOnly")
    click(page, 'dialog [name=with-bookmark]')
    assert page.eval("!$('share-bookmark').readOnly && $('share-bookmark').value === 'review/ui'")
    assert page.eval("[...dialog.querySelectorAll('.checkout-preview bdi')].map(e=>e.innerText)") == [
        'panel', 'ui-task', 'review/ui']
    review_screenshots(page, 'share-both')
    click(page, 'dialog .ink')
    page.wait_for('!dialog.open', timeout=30)
    tree = next(Path(path) for path in workbench.read_json(hgshares.registry(repo)) if Path(path).name == 'panel')
    here = hgflow.current(tree)
    assert here['branch'] == 'ui-task' and here['bookmark'] == 'review/ui'
    assert hgflow.current(repo)['bookmark'] == 'feature/login'


def test_first_send_follows_current_share_and_bookmark(client, repo, chrome_page, model):
    from freehand import conversation_branch
    page = chrome_page
    hgshares.bind(repo, {'vcs': 'hg', 'mode': 'bookmark', 'branch': 'original'}, prefer_name=True)
    save_worktrees(client)
    open_new(page, client)
    click(page, '.draft-trees [title$="/original"]')
    page.wait_for("!!document.querySelector('.draft-message:empty')", timeout=30)
    before = page.eval('freehandNewSession(true)')['worktree']
    assert before['action'] == 'use' and before['bookmark'] == 'original'
    share = Path(before['path'])
    hg(share, 'bookmark', 'active-now')
    hg(share, 'branch', 'release')
    (share / 'code').write_text('another conversation changed this')
    hg(share, 'commit', '-m', 'advance')
    live = hgflow.current(share)
    page.eval("freehandLanguage('zh'); performance.clearResourceTimings()")
    c = send(page, client)
    page.wait_for("document.querySelector('.chip.branch .ref-bookmark')?.textContent === 'active-now'", timeout=30)
    assert c.cwd == share and conversation_branch.assigned(c.dir, share) == 'release'
    assert hgflow.current(share) == live and session.info(c.dir)['worktree']['base'] == live['node']
    assert not page.eval("performance.getEntriesByType('resource').some(e=>e.name.includes('worktree-snapshot'))")
    assert len(model.requests) == 1 and not page.exceptions
    review_screenshots(page, 'hg-live-first-send')


def test_hg_child_uses_parent_branch_instead_of_main_bookmark(client, repo, chrome_page, model):
    page = chrome_page
    hg(repo, 'bookmark', 'trunk')
    folder = hgshares.bind(repo, {'vcs': 'hg', 'mode': 'bookmark', 'branch': 'login'}, prefer_name=True)
    parent = client.hub.controller(folder.name)
    start(page, client, folder.name)
    page.eval('newFromCurrent()')
    page.wait_for("!!document.querySelector('.draft-message:empty')", timeout=45)
    assert fields(page) == ['', 'login-01', 'default-01', '', 'default']
    assert not (parent.cwd.parent / 'login-01').exists()
    (parent.cwd / 'code').write_text('parent change')
    hg(parent.cwd, 'commit', '-m', 'parent')
    child = send(page, client)
    assert child.cwd.name == 'login-01' and (child.cwd / 'code').read_text() == 'parent change'
    assert hgflow.current(child.cwd)['branch'] == 'default-01' and hgflow.current(parent.cwd)['bookmark'] == 'login'
    assert conversation_branch.merge_prefs(child.dir)['hgRef']['name'] == 'default'


def test_hg_child_overrides_private_mainline_without_snapshot(client, repo, chrome_page, model):
    d = hgshares.bind(repo, {'vcs': 'hg', 'mode': 'bookmark', 'branch': 'review'}, prefer_name=True)
    parent = client.hub.controller(d.name)
    ref = {'path': str(parent.cwd), 'kind': 'bookmark', 'name': 'review'}
    conversation_branch.save_merge(d, {'hgRef': ref})
    start(chrome_page, client, d.name)
    chrome_page.eval('newFromCurrent()')
    chrome_page.wait_for("!!document.querySelector('.draft-message:empty')", timeout=45)
    assert fields(chrome_page) == ['', 'review-01', 'default-01', '', 'default']
    assert not chrome_page.eval("document.querySelector('.draft-trees .draft-option[aria-pressed=true]')")
    child = send(chrome_page, client)
    assert conversation_branch.merge_prefs(child.dir)['hgRef']['name'] == 'default'


def test_hg_new_child_keeps_pending_parent_mainline(client, repo, chrome_page, model):
    page = chrome_page
    page.set_viewport(1380, 850)
    open_new(page, client)
    page.eval("freehandLanguage('zh')")
    edit(page, 'prefix', 'feature')
    edit(page, 'directory', 'login')
    page.eval("setInput('登录页面优化'); grow()")
    click(page, '#create-session')
    page.wait_for('!!view.session && !view.sending', timeout=45)
    parent = client.hub.controller(page.eval('view.session'))
    assert parent.cwd.parts[-2:] == ('feature', 'login') and hgflow.current(parent.cwd)['new_branch']
    hgshares.bind(repo, dict(vcs='hg', mode='branch', branch='feature/login-01'), prefer_name=True)
    page.eval('newFromCurrent()')
    page.wait_for("!!document.querySelector('.draft-message:empty')", timeout=45)
    assert fields(page) == ['', 'login-02', 'feature/login-02', '', 'feature/login']
    click(page, '.draft-summary [name=target]')
    assert page.eval("document.querySelector('.draft-target[aria-pressed=true]').title") == 'feature/login'
    edit(page, 'bookmark', 'review/layout')
    page.eval("setInput('登录页布局'); grow()")
    review_screenshots(page, 'hg-pending-parent-draft')
    click(page, '#create-session')
    page.wait_for('!!view.session && !view.sending', timeout=45)
    child = client.hub.controller(page.eval('view.session'))
    assert session.info(child.dir)['tree_parent'] == parent.dir.name and not model.requests
    assert child.cwd.name == 'login-02' and hgflow.current(child.cwd)['branch'] == 'feature/login-02'
    assert hgflow.current(child.cwd)['bookmark'] == 'review/layout'
    assert conversation_branch.merge_prefs(child.dir)['hgRef']['name'] == 'feature/login'
    assert 'targetId' not in merge_target.choices(child, child.cwd, menu=False)
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.targets-menu[aria-busy=false]')", timeout=35)
    assert page.eval("document.querySelector('.merge-target .checkout-label').textContent") == 'feature/login'
    assert not page.eval("document.querySelector('.merge-actions button:enabled, .quick-merge:enabled')")
    review_screenshots(page, 'hg-pending-parent-created')
    assert hgflow.current(parent.cwd)['new_branch'] and hgflow.current(repo)['rev'] == 0
    (parent.cwd / 'code').write_text('first parent change')
    hg(parent.cwd, 'commit', '-m', 'first parent commit')
    state = merge_target.choices(child, child.cwd, menu=False)
    assert state['target'] == 'feature/login' and state['targetId'] == hgflow.current(parent.cwd)['node']
    click(page, '.targets-menu .ref-refresh')
    page.wait_for("!!document.querySelector('.targets-menu[aria-busy=false] .merge-from-main:enabled')", 35)
    assert page.eval("document.querySelector('.merge-target .checkout-label').textContent") == 'feature/login'
    review_screenshots(page, 'hg-parent-first-commit')
    assert not page.exceptions


def test_bookmark_field_filters_and_activates_only_on_create(client, repo, chrome_page, model):
    page = chrome_page
    hg(repo, 'branch', 'release')
    hg(repo, 'commit', '-m', 'release')
    hg(repo, 'bookmark', 'review/release')
    hg(repo, 'update', 'default')
    hg(repo, 'bookmark', 'review/login')
    hg(repo, 'bookmark', 'work')
    page.set_viewport(1380, 850)
    open_new(page, client)
    page.eval("freehandLanguage('zh')")
    assert fields(page)[3] == 'work'
    options = "[...document.querySelectorAll('.draft-bookmarks button')].map(b=>b.title)"
    edit(page, 'bookmark', '')
    assert page.eval(options) == ['review/login', 'work', '无书签']
    review_screenshots(page, 'hg-available-bookmarks')
    edit(page, 'bookmark', 'review/release')
    assert not page.eval(options)
    assert page.eval("document.querySelector('[name=bookmark]').parentNode.dataset.state") == 'conflict'
    edit(page, 'bookmark', 'ReV')
    assert page.eval(options) == ['review/login']
    review_screenshots(page, 'hg-bookmark-filter')
    key(page, 'Enter')
    assert selected(page) == ['default', 'review/login']
    assert hgflow.current(repo)['bookmark'] == 'work' and not model.requests
    page.eval("setInput('登录功能检查'); grow()")
    click(page, '#create-session')
    page.wait_for('!!view.session && !view.sending', timeout=45)
    assert hgflow.current(repo)['bookmark'] == 'review/login'
    assert not model.requests and not page.exceptions


def test_hg_share_branch_bookmark_from_five_fields(client, repo, chrome_page, model):
    page = chrome_page
    hg(repo, 'bookmark', 'original')
    page.set_viewport(1380, 850)
    open_new(page, client)
    page.eval("freehandLanguage('zh')")
    edit(page, 'prefix', 'feature')
    edit(page, 'directory', 'login')
    assert fields(page) == ['feature', 'login', 'login', '', 'default']
    edit(page, 'bookmark', 'feature/login')
    assert page.eval("document.querySelector('.draft-summary [name=bookmark]').ariaInvalid") == 'true'
    edit(page, 'bookmark', 'review/login')
    edit(page, 'directory', 'login-ui')
    assert fields(page) == ['feature', 'login-ui', 'login-ui', 'review/login', 'default']
    click(page, '.draft-summary [name=bookmark]')
    page.eval("setInput('登录界面优化'); grow()")
    assert not hgshares.registry(repo).exists()
    assert page.eval("document.querySelector('.draft-bookmarks .raw').innerText") == 'review/login'
    review_screenshots(page, 'hg-five-fields')
    page.set_viewport(390, 700)
    assert page.eval('''(() => {
      const row = document.querySelector('.draft-summary');
      return row.scrollWidth <= row.clientWidth && [...row.querySelectorAll('input')].every(i => i.offsetWidth > 0);
    })()''')
    review_screenshots(page, 'hg-five-fields-narrow')
    page.set_viewport(1380, 850)
    click(page, '#create-session')
    page.wait_for('!!view.session && !view.sending', timeout=45)
    child = client.hub.controller(page.eval('view.session'))
    here = hgflow.current(child.cwd)
    assert child.cwd.parts[-2:] == ('feature', 'login-ui')
    assert here['branch'] == 'feature/login-ui' and here['bookmark'] == 'review/login'
    assert hgflow.current(repo)['bookmark'] == 'original' and not model.requests
    assert conversation_branch.merge_prefs(child.dir)['hgRef']['name'] == 'default'
    page.wait_for("document.querySelector('.chip.branch .ref-bookmark')?.textContent === 'review/login'", 30)
    review_screenshots(page, 'hg-five-fields-created')
    assert not page.exceptions


def test_grouped_share_bookmark_uses_actual_branch_until_edited(client, repo, chrome_page, model):
    page = chrome_page
    folder = hgshares.bind(repo, dict(vcs='hg', mode='bookmark', branch='review'),
                           prefer_name=True, directory='feature/login')
    tree = client.hub.controller(folder.name).cwd
    save_worktrees(client)
    open_new(page, client)
    click(page, '.draft-trees [title$="/feature/login"]')
    page.wait_for("!!document.querySelector('.draft-message:empty')", timeout=30)
    assert fields(page)[:4] == ['feature', 'login', 'default', 'review']
    click(page, '.draft-summary [name=bookmark]')
    assert page.eval("!!document.querySelector('.draft-bookmarks [title=review]:enabled')")
    edit(page, 'branch', 'login-ui')
    assert selected(page) == ['login-ui', '']
    edit(page, 'bookmark', 'review/ui')
    assert hgflow.current(tree)['bookmark'] == 'review'
    assert send(page, client).cwd == tree
    here = hgflow.current(tree)
    assert here['branch'] == 'feature/login-ui' and here['bookmark'] == 'review/ui'
    assert len(model.requests) == 1


def test_draft_mainline_groups_same_bookmark_in_two_folders(client, repo, chrome_page, model):
    page = chrome_page
    hg(repo, 'bookmark', 'stable')
    private = hgshares.bind(repo, {'vcs': 'hg', 'branch': 'release'}, directory='worktree-01')
    folder = client.hub.controller(private.name).cwd
    hg(folder, 'bookmark', '-i', 'stable')
    page.set_viewport(1380, 870)
    open_new(page, client)
    page.eval("freehandLanguage('zh')")
    page.wait_for("document.querySelector('.draft-summary [name=target]')?.ariaLabel === '主线'")
    reads = "performance.getEntriesByType('resource').filter(e=>e.name.includes('picker=hg-mainline-bookmarks')).length"
    assert not page.eval(reads)
    edit(page, 'target', '')
    page.wait_for("document.querySelectorAll('.draft-targets .ref-bookmark').length === 3", 30)
    assert not page.eval("document.querySelector('.hg-load-marks, .hg-target:has(.ref-bookmark) .ref-branch')")
    assert page.eval("[...document.querySelectorAll('.draft-targets .hg-target-folder')].map(e=>e.innerText)") == [
        '主工作树', folder.name]
    assert page.eval("document.querySelector('.draft-targets .hg-target-folder').parentNode.title").endswith(str(repo))
    groups = page.eval("[...document.querySelectorAll('.draft-targets .sub')].map(e=>e.innerText)")
    assert groups == ['分支', '书签']
    assert page.eval("document.querySelector('.draft-targets [aria-pressed=true]').title") == '无主线'
    review_screenshots(page, 'hg-draft-groups')
    edit(page, 'target', 'stable')
    assert page.eval("document.querySelector('[name=target]').ariaInvalid") == 'true'
    assert not page.eval("document.querySelector('.draft-targets [aria-pressed=true]')")
    key(page, 'Enter')
    assert not page.eval("document.querySelector('.draft-targets [aria-pressed=true]')")
    key(page, 'ArrowDown')
    key(page, 'Enter')
    assert page.eval(reads) == 1
    assert fields(page)[3:] == ['stable', 'stable']
    assert page.eval("document.querySelector('.draft-targets [aria-pressed=true] .hg-target-folder').innerText") == (
        folder.name)
    review_screenshots(page, 'hg-draft-private')
    page.set_viewport(390, 730)
    assert page.eval("document.querySelector('.draft-choices').scrollWidth <= $('checkout-draft').clientWidth")
    review_screenshots(page, 'hg-draft-private-narrow')
    page.set_viewport(1380, 870)
    page.eval("setInput('测试主线书签'); grow()")
    click(page, '#create-session')
    page.wait_for('!!view.session && !view.sending', timeout=45)
    c = client.hub.controller(page.eval('view.session'))
    assert conversation_branch.merge_prefs(c.dir)['hgRef'] == {
        'kind': 'bookmark', 'path': str(folder), 'name': 'stable'}
    assert hgflow.current(repo)['bookmark'] == 'stable' and hgflow.current(folder)['bookmark'] == 'release'
    assert not page.exceptions and not model.requests
