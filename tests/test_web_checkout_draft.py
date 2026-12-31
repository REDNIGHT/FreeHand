"""Isolated real-browser tests for the new conversation checkout proposal."""
import json

import pytest

from browser_ui import save_worktrees
from browser_ui import click, key, review_screenshots
from freehand import merge_target, session
from test_gitflow import client as git_client, repo
from test_web_e2e import chrome_page as browser
from test_web_workbench import start
from test_workbench import create, git
from test_workspace_context import model as responses

client = git_client
chrome_page = browser
model = responses


def fields(page):
    return page.eval("[...document.querySelectorAll('.draft-summary input[name]')].map(e=>e.value)")


def edit(page, name, value):
    page.eval(f"document.querySelector('.draft-summary [name={name}]').select()")
    if value:
        page.call('Input.insertText', {'text': value})
    else:
        page.eval("document.execCommand('delete')")


def new_page(client, page):
    start(page, client, create(client))
    page.eval(f'openFolder({json.dumps(str(client.hub.cwd))})')
    page.wait_for("!!document.querySelector('.draft-trees button.draft-option')")


def test_create_named_conversation_without_sending(client, chrome_page, model):
    page = chrome_page
    repo(client.hub.cwd)
    page.set_viewport(1380, 850)
    new_page(client, page)
    page.eval("freehandLanguage('zh')")
    page.wait_for("$('create-session').innerText === '新建' && $('attach').hidden")
    edit(page, 'prefix', 'feature')
    edit(page, 'directory', 'login-ui')
    click(page, '#input')
    page.call('Input.insertText', {'text': '登录页面优化'})
    page.call('Input.insertText', {'text': '\n  第一版  '})
    page.eval("attach([new File(['notes'], 'notes.txt', {type:'text/plain'})])")
    page.wait_for("view.files.length === 1 && !$('create-session').disabled")
    review_screenshots(page, 'create-named')
    click(page, '#create-session')
    page.wait_for("view.session && !view.sending && !$('attach').hidden && $('create-session').hidden")
    page.wait_for("$('side').innerText.includes('登录页面优化 第一版')")
    assert page.eval("document.activeElement === input && !input.value && $('checkout-draft').hidden")
    assert page.eval("$('title').textContent") == '登录页面优化 第一版'
    assert page.eval("view.files[0].name") == 'notes.txt'
    c = client.hub.controller(page.eval('view.session'))
    info = session.info(c.dir)
    assert info['keep_empty'] and not info['turns'] and not info['has_messages'] and not model.requests
    assert c.cwd.parts[-2:] == ('feature', 'login-ui')
    assert git(c.cwd, 'branch', '--show-current').strip() == 'feature/login-ui'
    assert merge_target.choices(c, c.cwd)['target'] == 'main'
    review_screenshots(page, 'created-named')
    page.call('Input.insertText', {'text': 'First task'})
    key(page, 'Enter')
    page.wait_for("!view.sending && !view.state.busy && !input.value")
    assert len(model.requests) == 1 and session.info(c.dir)['title'] == '登录页面优化 第一版'
    assert not page.exceptions


def test_long_branch_leaves_room_for_worktree_and_status(client, chrome_page):
    root, page = client.hub.cwd, chrome_page
    repo(root)
    branch = 'feature/' + 'restore-reading-position-' * 5 + 'desktop'
    git(root, 'branch', '-m', branch)
    sid = create(client)
    save_worktrees(client)
    page.set_viewport(1340, 810)
    start(page, client, sid)
    page.wait_for("document.querySelector('.merge-target[data-status=merged]') !== null")
    fits = """(() => {
      const name = document.querySelector('.chip.worktree .checkout-label');
      return name.clientWidth >= name.scrollWidth && name.clientWidth > 0;
    })()"""
    assert page.eval(fits)
    page.eval("document.querySelectorAll('.chip.branch .checkout-label, .merge-target .checkout-label')"
              ".forEach(label => label.textContent = 'main')")
    assert page.eval(fits)
    page.eval(f'openFolder({json.dumps(str(root))})')
    page.wait_for("!!document.querySelector('.draft-option[aria-pressed=true]')")
    for width in (690, 390, 320):
        page.set_viewport(width, 720)
        assert page.eval("""(() => {
          const list = document.querySelector('.draft-list'), row = list.querySelector('[aria-pressed=true]');
          return list.scrollWidth <= list.clientWidth && row.scrollWidth <= row.clientWidth &&
            [...row.children].every(node => node.getBoundingClientRect().width > 0 &&
              node.getBoundingClientRect().right <= row.getBoundingClientRect().right + 1);
        })()"""), width
        assert page.eval("document.querySelector('.draft-ref').title") == branch


def test_layout_linked_first_send(client, chrome_page, model, tmp_path):
    root, page = client.hub.cwd, chrome_page
    repo(root)
    git(root, 'branch', '-m', 'trunk')
    for name in ['layout', 'history', 'search', 'attachments', 'keyboard', 'editor', 'sidebar']:
        git(root, 'worktree', 'add', '-b', 'feature/' + name, str(tmp_path / name))
    for name in ['integration', 'release', 'preview']:
        git(root, 'branch', name)
    before = git(root, 'worktree', 'list', '--porcelain')
    page.set_viewport(1480, 900)
    save_worktrees(client)
    new_page(client, page)
    assert page.eval("[...document.querySelectorAll('#checkout-draft input')].map(i=>i.name)") == [
        'prefix', 'directory', 'branch', 'target']
    assert not page.eval("document.querySelector('#checkout-draft input[type=search],.draft-more')")
    single_line = """[...document.querySelectorAll('.draft-trees .draft-option')].every((b, i, rows) => {
      const path = b.querySelector('.draft-path');
      const center = el => el.getBoundingClientRect().top + el.getBoundingClientRect().height / 2;
      const ref = b.querySelector('.draft-ref'), state = b.querySelector('small');
      const aligned = selector => b.querySelector(selector).getBoundingClientRect().left ===
        rows[0].querySelector(selector).getBoundingClientRect().left;
      const gap = state.getBoundingClientRect().left - ref.getBoundingClientRect().right;
      return path.textContent === b.title && gap >= 0 && gap < 10 &&
        aligned('.draft-ref .i') && aligned('.draft-ref bdi') && aligned('small') &&
        [ref, ...ref.querySelectorAll('bdi'), state].every(el =>
          el.clientWidth > 0 && el.scrollWidth <= el.clientWidth) &&
        state.getBoundingClientRect().right <= b.getBoundingClientRect().right &&
        [...b.children].every(el => Math.abs(center(el) - center(path)) < 1);
    })"""
    assert page.eval(single_line)
    click(page, '.draft-trees [title$="/layout"]')
    assert page.eval("document.querySelector('.draft-trees [aria-pressed=true]').title") == str(tmp_path / 'layout')
    click(page, '.draft-trees [title$="/history"]')
    assert fields(page) == ['', 'history', 'feature/history', 'trunk']
    assert not page.eval("document.querySelector('.draft-lock, #checkout-lock')")
    edit(page, 'target', 'Integ')
    assert page.eval("[...document.querySelectorAll('.draft-target')].map(b=>b.title)") == ['integration']
    key(page, 'Enter')
    assert fields(page) == ['', 'history', 'feature/history', 'integration']
    assert not page.eval("$('checkout-bar').offsetHeight")
    assert page.eval("$('model').offsetWidth > 0 && $('input').offsetHeight > 0")
    assert page.eval('''(() => {
      const r = sel => document.querySelector(sel).getBoundingClientRect();
      const l=r('.draft-targets'), c=r('#composer');
      return c.width === 1080 && l.x === c.x && l.right === c.right &&
        !document.querySelector('.draft-trees').checkVisibility() &&
        getComputedStyle(document.querySelector('.draft-summary')).borderTopWidth === '0px' &&
        Math.abs(r('.draft-summary label').top - r('#composer-tools').bottom -
          parseFloat(getComputedStyle($('checkout-draft')).lineHeight)) < 1 &&
        r('.draft-summary').bottom <= l.top && l.bottom < innerHeight;
    })()''')
    page.eval("freehandLanguage('zh')")
    page.wait_for("document.querySelector('.draft-targets')?.textContent.includes('主线')")
    assert not page.eval("document.querySelector('#checkout-draft .ai-merge-option')")
    assert 'aiMerge' not in page.eval('freehandNewSession(true)')['worktree']
    review_screenshots(page, 'checkout-targets')
    edit(page, 'directory', '')
    click(page, '.draft-trees [title$="/history"]')
    review_screenshots(page, 'new-checkout')
    for width, height in [(390, 680), (820, 410)]:
        page.set_viewport(width, height)
        assert page.eval(single_line)
        assert page.eval('''(() => {
          const panel = $('checkout-draft'), r = sel => document.querySelector(sel).getBoundingClientRect();
          const path = panel.querySelector('.draft-path'), style = getComputedStyle(path);
          return panel.scrollWidth <= panel.clientWidth && path.scrollWidth > path.clientWidth &&
            style.direction === 'rtl' && style.textOverflow === 'ellipsis' &&
            Math.abs(r('.draft-path bdi').right - r('.draft-path').right) < 1 &&
            r('.draft-summary').bottom <= r('.draft-trees').top &&
            r('#input').top > 0 && r('.draft-trees').bottom <= innerHeight;
        })()''')
        if width == 390:
            review_screenshots(page, 'checkout-narrow')
    page.set_viewport(1480, 900)
    assert before == git(root, 'worktree', 'list', '--porcelain') and not model.requests
    page.eval("setInput('First message'); grow()")
    click(page, '#send')
    page.wait_for("!!view.session && !$('checkout-bar').querySelector('.branch').hidden && !view.sending", timeout=20)
    assert page.eval("$('checkout-draft').hidden && !document.querySelector('.draft-summary')")
    c = client.hub.controller(page.eval('view.session'))
    assert c.cwd == tmp_path / 'history'
    state = merge_target.choices(c, c.cwd)
    assert state['target'] == 'integration' and not state['aiMerge']
    page.wait_for("document.querySelector('.chip.merge-target .checkout-label')?.textContent === 'integration'")
    assert not (c.dir / 'checkout-lock.json').exists()
    page.wait_for('!view.state.busy')
    assert len(model.requests) == 1 and not page.exceptions


def test_existing_branch_cannot_switch_and_new_branch_preserves_draft(client, chrome_page, model):
    root, page = client.hub.cwd, chrome_page
    repo(root)
    git(root, 'branch', 'other')
    new_page(client, page)
    edit(page, 'branch', 'other')
    assert not page.eval('dialog.open')
    assert fields(page) == ['', root.name, 'other', 'main']
    assert git(root, 'branch', '--show-current').strip() == 'main'
    assert page.eval("document.querySelector('.draft-summary [name=branch]').ariaInvalid") == 'true'
    page.eval("setInput('Keep draft'); grow()")
    click(page, '#send')
    page.wait_for("!view.sending && $('notice').innerText.includes('already exists')")
    assert not model.requests and git(root, 'branch', '--show-current').strip() == 'main'
    assert page.eval("!view.session && input.value === 'Keep draft' && !$('checkout-draft').hidden")
    edit(page, 'branch', 'created')
    (root / 'untracked').write_text('keep this too')
    (root / 'a.txt').write_text('local edit')
    click(page, '#send')
    page.wait_for('!!view.session && !view.sending && !view.state.busy', timeout=20)
    assert git(root, 'branch', '--show-current').strip() == 'created'
    assert page.eval("recall('freehand.branchPrefixes', [])") == []
    assert len(model.requests) == 1 and not page.exceptions
    assert (root / 'untracked').read_text() == 'keep this too' and (root / 'a.txt').read_text() == 'local edit'
    assert 'Keep draft' in model.requests[0]['input'][-1]['content'][0]['text']


def test_pending_creation_and_late_project_choices(client, tmp_path, chrome_page, model):
    root, page = client.hub.cwd, chrome_page
    repo(root)
    plain, other = tmp_path / 'plain', tmp_path / 'second'
    for folder in (plain, other):
        folder.mkdir()
        client.hub.list_project(folder, True)
    repo(other)
    git(other, 'branch', '-m', 'independent')
    git(root, 'branch', 'other')
    new_page(client, page)
    assert not page.eval("document.querySelector('.draft-header button:not(.tree-refresh)')")
    edit(page, 'branch', 'create-new')
    assert page.eval("ensureSession().catch(e=>e.message)").startswith('Send a first message')
    assert git(root, 'branch', '--show-current').strip() == 'main'
    page.eval('''window.originalFetch = window.fetch;
        window.fetch = async (...args) => {
          const result = await originalFetch(...args);
          if (String(args[0]).includes('worktree-snapshot?') && String(args[0]).includes('second')) {
            await new Promise(resolve => { (window.delayed ||= []).push(resolve); });
          }
          return result;
        }''')
    page.eval(f'openFolder({json.dumps(str(other))})')
    page.wait_for('window.delayed?.length')
    page.eval(f'openFolder({json.dumps(str(plain))})')
    assert page.eval('freehandNewSession(true)') == {}
    page.eval('window.fetch = originalFetch; delayed.forEach(resolve => resolve())')
    assert page.eval("$('checkout-draft').hidden && !$('model').hidden && $('checkout-bar').offsetHeight === 0")
    page.eval('openFolder(null)')
    assert page.eval("view.cwd === null && $('checkout-draft').hidden && !document.querySelector('.draft-summary')")
    page.eval(f'openFolder({json.dumps(str(root))})')
    page.wait_for("!!document.querySelector('.draft-trees .draft-option')")
    assert page.eval('freehandNewSession(true)')['worktree']['action'] == 'use'
    assert not model.requests and not page.exceptions


def test_new_repository_and_no_implicit_target(client, chrome_page, model):
    root, page = client.hub.cwd, chrome_page
    git(root, 'init', '-b', 'first-branch')
    new_page(client, page)
    assert fields(page) == ['', root.name, 'first-branch', '']
    assert page.eval('freehandNewSession(true)')['worktree']['target'] == ''
    assert not page.exceptions and not model.requests


def test_current_can_be_mainline_before_first_send(client, chrome_page, model):
    page, folder = chrome_page, client.hub.cwd
    repo(folder)
    git(folder, 'branch', '-m', 'integration')
    git(folder, 'branch', 'other')
    page.set_viewport(1380, 825)
    new_page(client, page)
    page.eval("freehandLanguage('zh')")
    edit(page, 'target', '')
    click(page, '.draft-targets [title=other]')
    edit(page, 'target', 'integ')
    click(page, '.draft-targets [title=integration]')
    assert fields(page) == ['', folder.name, 'integration', 'integration']
    assert page.eval("document.querySelector('.draft-targets [aria-pressed=true]').title") == 'integration'
    review_screenshots(page, 'same-mainline-draft')
    page.eval("setInput('First message'); grow()")
    click(page, '#send')
    page.wait_for("!!view.session && !view.sending && !view.state.busy && "
                  "document.querySelector('.merge-target')?.textContent === 'integration'", timeout=30)
    c = client.hub.controller(page.eval('view.session'))
    state = merge_target.choices(c, c.cwd)
    assert state['branch'] == state['target'] == 'integration'
    assert c.cwd == folder and len(model.requests) == 1 and not page.exceptions


def test_first_send_uses_live_branch_of_selected_worktree(client, chrome_page, model, tmp_path):
    from freehand import conversation_branch
    root, page = client.hub.cwd, chrome_page
    repo(root)
    linked = tmp_path / 'review'
    git(root, 'worktree', 'add', '-b', 'original', str(linked))
    save_worktrees(client)
    new_page(client, page)
    click(page, '.draft-trees [title$="/review"]')
    assert page.eval('freehandNewSession(true)')['worktree']['expected'] == 'original'
    git(linked, 'switch', '-c', 'changed-elsewhere')
    git(linked, 'commit', '--allow-empty', '-m', 'peer commit')
    page.eval("freehandLanguage('zh'); setInput('检查这个工作目录'); grow(); performance.clearResourceTimings()")
    click(page, '#send')
    page.wait_for("!!view.session && !view.sending && !view.state.busy && "
                  "document.querySelector('.chip.branch')?.textContent === 'changed-elsewhere'", timeout=35)
    c = client.hub.controller(page.eval('view.session'))
    assert c.cwd == linked and conversation_branch.assigned(c.dir, linked) == 'changed-elsewhere'
    assert git(linked, 'branch', '--show-current').strip() == 'changed-elsewhere'
    assert not page.eval("performance.getEntriesByType('resource').some(e=>e.name.includes('worktree-snapshot'))")
    assert page.eval("!dialog.open && $('notice').hidden && !input.value")
    assert len(model.requests) == 1 and not page.exceptions
    review_screenshots(page, 'git-live-first-send')


def project_plus(client, page):
    start(page, client, create(client))
    page.eval('''document.querySelector('.proj button[title^="New conversation in "]').click()''')
    page.wait_for("!view.session && !!document.querySelector('.draft-summary input')")
    assert not page.eval('view.newParent')


@pytest.mark.parametrize('case', ['switched', 'removed', 'released'])
def test_project_plus_resolves_names_against_live_repo(client, chrome_page, model, tmp_path, case):
    from test_web_hg_draft import send
    root, page = client.hub.cwd, chrome_page
    repo(root)
    previous = tmp_path / 'manual'
    if case == 'removed':
        source_tree = tmp_path / 'origin'
        git(root, 'worktree', 'add', '-b', 'source', str(source_tree))
        git(source_tree, 'commit', '--allow-empty', '-m', 'selected source tip')
        git(root, 'worktree', 'add', '-b', 'previous', str(previous))
    if case == 'released':
        git(root, 'branch', 'feature/manual')
    save_worktrees(client)
    if case == 'switched':
        git(root, 'switch', '-c', 'actual')
        git(root, 'commit', '--allow-empty', '-m', 'actual tip')
    if case == 'removed':
        git(root, 'worktree', 'remove', str(previous))
    project_plus(client, page)
    source = 'actual' if case == 'switched' else 'main'
    assert fields(page) == ['', root.name, source, source]
    if case == 'removed':
        click(page, '.draft-trees [title$="/origin"]')
    if case == 'released':
        git(root, 'branch', '-d', 'feature/manual')
    edit(page, 'directory', 'manual')
    edit(page, 'branch', 'feature/manual')
    if case == 'switched':
        review_screenshots(page, 'checkout-live-source')
    created = send(page, client).cwd
    assert created.name == 'manual' and git(created, 'branch', '--show-current').strip() == 'feature/manual'
    expected = 'source' if case == 'removed' else source
    assert git(created, 'rev-parse', 'HEAD') == git(root, 'rev-parse', expected)
    assert git(root, 'branch', '--show-current').strip() == source
    assert len(model.requests) == 1 and not page.exceptions


def test_typed_tree_does_not_adopt_replacement_with_same_name(client, chrome_page, model, tmp_path):
    root, page = client.hub.cwd, chrome_page
    repo(root)
    old = tmp_path / 'linked'
    git(root, 'worktree', 'add', '-b', 'original', str(old))
    save_worktrees(client)
    new_page(client, page)
    edit(page, 'directory', 'linked')
    git(root, 'worktree', 'move', str(old), str(tmp_path / 'relocated'))
    git(root, 'worktree', 'add', '-b', 'replacement', str(old))
    page.eval("setInput('Keep this'); grow()")
    click(page, '#send')
    page.wait_for("!view.sending && !$('notice').hidden")
    assert 'replaced' in page.eval("$('notice').innerText")
    assert not model.requests and page.eval("!view.session && input.value === 'Keep this'")
    assert git(old, 'branch', '--show-current').strip() == 'replacement'


def test_manual_worktree_branch_and_mainline(client, chrome_page, model):
    from test_web_hg_draft import send
    root, page = client.hub.cwd, chrome_page
    repo(root)
    save_worktrees(client)
    git(root, 'commit', '--allow-empty', '-m', 'after last snapshot')
    project_plus(client, page)
    git(root, 'branch', 'release')
    edit(page, 'directory', 'login')
    edit(page, 'branch', 'feature/login')
    edit(page, 'target', '')
    click(page, '.draft-targets [title="No mainline"]')
    assert fields(page) == ['feature', 'login', 'login', '']
    edit(page, 'target', 'release')
    page.eval("freehandLanguage('zh')")
    page.wait_for("document.querySelector('.draft-targets strong').textContent === '主线'")
    assert fields(page) == ['feature', 'login', 'login', 'release']
    assert not git(root, 'branch', '--list', 'feature/login')
    review_screenshots(page, 'manual-checkout-inputs')
    git(root, 'commit', '--allow-empty', '-m', 'after opening draft')
    c = send(page, client)
    assert git(c.cwd, 'rev-parse', 'HEAD') == git(root, 'rev-parse', 'HEAD')
    assert c.cwd.parts[-2:] == ('feature', 'login')
    assert git(c.cwd, 'branch', '--show-current').strip() == 'feature/login'
    assert merge_target.choices(c, c.cwd)['target'] == 'release'
    assert git(root, 'branch', '--show-current').strip() == 'main'


def test_occupied_branch_preserves_fields_and_message(client, chrome_page, model):
    root, page = client.hub.cwd, chrome_page
    repo(root)
    new_page(client, page)
    edit(page, 'directory', 'other')
    assert fields(page) == ['', 'other', 'other', 'main']
    edit(page, 'branch', 'main')
    assert page.eval("document.querySelector('.draft-summary [name=branch]').ariaInvalid") == 'true'
    assert page.eval("document.querySelector('.draft-summary [name=branch] + small').textContent") == 'Conflict'
    page.eval("setInput('Keep this'); grow()")
    click(page, '#send')
    page.wait_for("!view.sending && !$('notice').hidden")
    assert 'already checked out' in page.eval("$('notice').innerText")
    assert fields(page) == ['', 'other', 'main', 'main']
    assert not model.requests and page.eval("!view.session && input.value === 'Keep this'")
    assert git(root, 'worktree', 'list').count('[main]') == 1


def test_typed_existing_tree_without_snapshot(client, chrome_page, model, tmp_path):
    from test_web_hg_draft import send
    root, page = client.hub.cwd, chrome_page
    repo(root)
    tree = tmp_path / 'existing'
    git(root, 'worktree', 'add', '-b', 'review', str(tree))
    before = git(root, 'worktree', 'list')
    new_page(client, page)
    edit(page, 'directory', 'existing')
    edit(page, 'branch', 'review')
    assert send(page, client).cwd == tree
    assert git(root, 'worktree', 'list') == before


def test_typed_names_update_rows_and_status_without_writes(client, tmp_path, chrome_page, model):
    root, page = client.hub.cwd, chrome_page
    repo(root)
    git(root, 'branch', 'release')
    git(root, 'worktree', 'add', '-b', 'feature/login', str(tmp_path / 'login'))
    before = git(root, 'worktree', 'list')
    save_worktrees(client)
    new_page(client, page)
    page.eval("freehandLanguage('zh')")
    page.wait_for("document.querySelector('.draft-header strong').textContent === '工作树'")
    edit(page, 'directory', 'LoG')
    assert page.eval("[...document.querySelectorAll('.draft-option')].map(b=>b.title)") == [str(tmp_path / 'login')]
    edit(page, 'directory', 'login')
    assert fields(page) == ['', 'login', 'feature/login', 'main']
    assert page.eval("document.querySelector('.draft-trees [aria-pressed=true]').title").endswith('/login')
    edit(page, 'branch', 'feature')
    page.call('Input.insertText', {'text': '/'})
    page.call('Input.insertText', {'text': 'lo'})
    assert fields(page) == ['', 'login', 'feature/lo', 'main']
    assert page.eval("[...document.querySelectorAll('.draft-branches bdi')].map(b=>b.textContent)") == ['feature/login']
    review_screenshots(page, 'branch-filter')
    edit(page, 'branch', 'LeA')
    assert page.eval("[...document.querySelectorAll('.draft-branches bdi')].map(b=>b.textContent)") == ['release']
    assert not page.eval("document.querySelector('.draft-branches button')")
    edit(page, 'branch', '')
    assert page.eval("document.querySelectorAll('.draft-branch-row').length") == 3
    review_screenshots(page, 'checkout-branches')
    edit(page, 'branch', 'release')
    assert page.eval("document.querySelector('.draft-summary [name=branch]').ariaInvalid") == 'true'
    edit(page, 'branch', 'main')
    assert page.eval("document.querySelector('.draft-trees [aria-pressed=true]').title").endswith('/login')
    edit(page, 'target', 'feature/login')
    assert page.eval("document.querySelector('.draft-targets [aria-pressed=true]').title") == 'feature/login'
    edit(page, 'branch', 'broken..name')
    edit(page, 'directory', '../bad')
    edit(page, 'target', 'missing')
    assert not page.eval("document.querySelector('.draft-targets [aria-pressed=true]')")
    assert page.eval("document.querySelectorAll('.draft-summary [aria-invalid=true]').length") == 3
    edit(page, 'directory', 'login-ui')
    edit(page, 'branch', 'main')
    assert page.eval("[...document.querySelectorAll('.draft-summary small')].map(b=>b.textContent)") == [
        '新建', '冲突', '无效']
    review_screenshots(page, 'checkout-input-status')
    page.set_viewport(390, 680)
    assert page.eval('''[...document.querySelectorAll('.draft-summary > *')].every(el =>
        el.scrollWidth <= el.clientWidth && el.querySelector('input').clientWidth > 0)''')
    page.set_viewport(1280, 800)
    edit(page, 'directory', '')
    click(page, '.draft-trees [title$="/login"]')
    edit(page, 'target', '')
    click(page, '.draft-targets [title=main]')
    assert fields(page) == ['', 'login', 'feature/login', 'main']
    assert not page.eval("document.querySelector('.draft-summary small:not(:empty)')")
    assert not model.requests and git(root, 'worktree', 'list') == before and not page.exceptions


def test_prefix_panel_filters_only_saved_and_common_prefixes(client, chrome_page, model):
    root, page = client.hub.cwd, chrome_page
    repo(root)
    git(root, 'branch', 'fence/not-a-suggestion')
    new_page(client, page)
    page.eval("keep('freehand.branchPrefixes', ['features', 'ui-team']); freehandLanguage('zh')")
    page.wait_for("document.querySelector('.draft-header strong').textContent === '工作树'")
    names = "[...document.querySelectorAll('.draft-prefixes button')].map(b=>b.textContent)"
    headings = "[...document.querySelectorAll('.draft-prefixes .sub')].map(h=>h.textContent)"
    click(page, '.draft-summary [name=prefix]')
    assert page.eval(headings) == ['最近使用', '常用前缀']
    items = page.eval(names)
    assert items[:2] == ['features', 'ui-team'] and items.count('features') == 1 and 'fence' not in items
    assert {'feat', 'feature', 'fix', 'bugfix', 'hotfix', 'wip', 'task'} <= set(items)
    top = page.eval("document.querySelector('.draft-summary').getBoundingClientRect().top")
    review_screenshots(page, 'prefix-menu')
    edit(page, 'prefix', 'Fe')
    assert page.eval(names) == ['features', 'feat', 'feature'] and not page.eval(headings)
    assert page.eval("document.querySelector('.draft-summary').getBoundingClientRect().top") == top
    review_screenshots(page, 'prefix-filter')
    click(page, '.draft-summary [name=branch]')
    assert not page.eval(names)
    click(page, '.draft-summary [name=prefix]')
    assert page.eval(names) == ['features', 'feat', 'feature']
    click(page, '.draft-prefixes button')
    assert fields(page) == ['features', root.name, 'main', 'main']
    request = page.eval('freehandNewSession(true)')['worktree']
    assert request['action'] == 'worktree' and request['branch'] == 'features/main'
    assert request['directory'] == 'features/' + root.name
    edit(page, 'prefix', 'fix')
    assert page.eval(names) == ['fix']
    edit(page, 'prefix', '')
    assert page.eval(names) == items
    edit(page, 'prefix', 'FE')
    key(page, 'ArrowDown')
    key(page, 'ArrowDown')
    key(page, 'Enter')
    assert fields(page) == ['feat', root.name, 'main', 'main']
    edit(page, 'prefix', 'my-team')
    assert not page.eval(names)
    edit(page, 'directory', 'login')
    assert fields(page) == ['my-team', 'login', 'login', 'main']
    assert page.eval("recall('freehand.branchPrefixes', [])") == ['features', 'ui-team']
    assert page.eval('freehandNewSession(true)')['worktree']['branch'] == 'my-team/login'
    assert not model.requests and not page.exceptions


def test_prefix_history_only_records_success_and_preserves_nested_names(client, chrome_page, model):
    from test_web_hg_draft import send
    root, page = client.hub.cwd, chrome_page
    repo(root)
    git(root, 'branch', 'blocked/conflict')
    new_page(client, page)
    page.eval("keep('freehand.branchPrefixes', ['fix', 'team/web'])")
    edit(page, 'branch', 'blocked/conflict')
    assert fields(page)[:3] == ['blocked', root.name, 'conflict']
    page.eval("setInput('Keep draft'); grow()")
    click(page, '#send')
    page.wait_for("!view.sending && $('notice').innerText.includes('already exists')")
    assert page.eval("recall('freehand.branchPrefixes', [])") == ['fix', 'team/web']
    edit(page, 'branch', 'team/web/login')
    assert fields(page) == ['team/web', root.name, 'login', 'main']
    edit(page, 'directory', 'ui')
    assert fields(page) == ['team/web', 'ui', 'login', 'main']
    edit(page, 'prefix', '')
    assert page.eval('freehandNewSession(true)')['worktree']['branch'] == 'login'
    edit(page, 'prefix', 'team/web')
    request = page.eval('freehandNewSession(true)')['worktree']
    assert request['branch'] == 'team/web/login' and 'prefix' not in request
    c = send(page, client)
    assert c.cwd.parts[-3:] == ('team', 'web', 'ui')
    assert git(c.cwd, 'branch', '--show-current').strip() == 'team/web/login'
    assert page.eval("recall('freehand.branchPrefixes', [])") == ['team/web', 'fix']
    page.eval('newFromCurrent()')
    page.wait_for("!!document.querySelector('.draft-summary input')")
    assert fields(page) == ['', 'ui-01', 'team/web/login-01', 'team/web/login']
    click(page, '.draft-summary [name=prefix]')
    names = page.eval("[...document.querySelectorAll('.draft-prefixes button')].map(b=>b.textContent)")
    assert names[:2] == ['team/web', 'fix'] and names.count('fix') == 1
    assert not page.exceptions and len(model.requests) == 1


def test_same_leaf_different_prefixes_and_live_selection(client, chrome_page, model):
    from freehand import gitflow
    from test_web_hg_draft import send
    root, page = client.hub.cwd, chrome_page
    repo(root)
    feature = gitflow.new_worktree(root, 'feature/login', directory='feature/login')
    fix = gitflow.new_worktree(root, 'fix/sidebar', directory='fix/login')
    save_worktrees(client)
    new_page(client, page)
    edit(page, 'directory', 'login')
    edit(page, 'prefix', 'fix')
    assert fields(page) == ['fix', 'login', 'sidebar', 'main']
    click(page, '.draft-summary [name=directory]')
    assert page.eval("[...document.querySelectorAll('.draft-option')].map(b=>b.title)") == [str(fix), str(feature)]
    click(page, '.draft-trees [title$="/feature/login"]')
    assert fields(page) == ['feature', 'login', 'login', 'main']
    page.eval("freehandLanguage('zh')")
    page.wait_for("document.querySelector('.draft-header strong').textContent === '工作树'")
    click(page, '.draft-summary [name=directory]')
    assert page.eval("document.querySelectorAll('.draft-option').length") == 2
    review_screenshots(page, 'grouped-trees')
    edit(page, 'prefix', 'fix')
    assert page.eval('freehandNewSession(true)')['worktree']['path'] == str(fix)
    assert send(page, client).cwd == fix and git(fix, 'branch', '--show-current').strip() == 'fix/sidebar'
    assert len(model.requests) == 1 and not page.exceptions
