"""Isolated real-browser tests for the new conversation checkout proposal."""
import json

from browser_ui import save_worktrees
from browser_ui import click, key, review_screenshots
from freehand import merge_target
from test_gitflow import client as git_client, repo
from test_web_e2e import chrome_page as browser
from test_web_workbench import start
from test_workbench import create, git
from test_workspace_context import model as responses

client = git_client
chrome_page = browser
model = responses


def new_page(client, page):
    start(page, client, create(client))
    page.eval(f'openFolder({json.dumps(str(client.hub.cwd))})')
    page.wait_for("!!document.querySelector('.draft-trees button.draft-option')")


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
    click(page, '.draft-branches [title="feature/layout"]')
    assert page.eval("document.querySelector('.draft-trees [aria-pressed=true]').title") == str(tmp_path / 'layout')
    click(page, '.draft-trees [title$="/history"]')
    assert page.eval("document.querySelector('.draft-branches [aria-pressed=true]').title") == 'feature/history'
    assert not page.eval("document.querySelector('.draft-lock, #checkout-lock')")
    click(page, '.draft-more')
    page.call('Input.insertText', {'text': 'Integ'})
    key(page, 'Enter')
    assert page.eval("document.querySelector('.draft-summary').title").endswith('feature/history → integration')
    assert not page.eval("$('checkout-bar').offsetHeight")
    assert page.eval("$('model').offsetWidth > 0 && $('input').offsetHeight > 0")
    assert page.eval('''(() => {
      const r = sel => document.querySelector(sel).getBoundingClientRect();
      const l=r('.draft-trees'), b=r('.draft-branches'), c=r('#composer'), t=r('.draft-targets');
      return c.width === 1080 && l.x === c.x && b.right === c.right && b.y === l.y &&
        Math.abs(l.width/c.width - .45) < .01 && t.y > l.bottom && t.width === c.width &&
        r('.draft-summary').bottom < innerHeight;
    })()''')
    page.eval("freehandLanguage('zh')")
    page.wait_for("document.querySelector('.draft-targets')?.textContent.includes('主线')")
    review_screenshots(page, 'new-checkout')
    for width, height in [(390, 680), (820, 410)]:
        page.set_viewport(width, height)
        assert page.eval('''(() => {
          const panel = $('checkout-draft'), r = sel => document.querySelector(sel).getBoundingClientRect();
          return panel.scrollWidth <= panel.clientWidth && r('.draft-trees').top === r('.draft-branches').top &&
            r('#input').top > 0 && r('.draft-summary').bottom <= innerHeight;
        })()''')
    page.set_viewport(1480, 900)
    assert before == git(root, 'worktree', 'list', '--porcelain') and not model.requests
    page.eval("setInput('First message'); grow()")
    click(page, '#send')
    page.wait_for("!!view.session && !$('checkout-bar').querySelector('.branch').hidden && !view.sending", timeout=20)
    assert page.eval("$('checkout-draft').hidden && !document.querySelector('.draft-summary')")
    c = client.hub.controller(page.eval('view.session'))
    assert c.cwd == tmp_path / 'history'
    state = merge_target.choices(c, c.cwd)
    assert state['target'] == 'integration' and state['syncBack']
    page.wait_for("document.querySelector('.chip.merge-target .checkout-label')?.textContent === 'integration'")
    assert not (c.dir / 'checkout-lock.json').exists()
    page.wait_for('!view.state.busy')
    assert len(model.requests) == 1 and not page.exceptions


def test_switch_failed_send_keeps_draft(client, chrome_page, model):
    root, page = client.hub.cwd, chrome_page
    repo(root)
    git(root, 'branch', 'other')
    new_page(client, page)
    click(page, '.draft-branches [title="other"]')
    click(page, 'dialog .choices button:last-child')
    assert git(root, 'branch', '--show-current').strip() == 'main'
    (root / 'untracked').touch()
    page.eval("setInput('Keep draft'); grow()")
    click(page, '#send')
    page.wait_for("!view.sending && !$('notice').hidden")
    assert 'pending changes' in page.eval("$('notice').innerText")
    assert page.eval("!view.session && input.value === 'Keep draft' && !$('checkout-draft').hidden")
    assert not model.requests and git(root, 'branch', '--show-current').strip() == 'main'
    (root / 'untracked').unlink()
    click(page, '#send')
    page.wait_for('!!view.session && !view.sending && !view.state.busy', timeout=20)
    assert git(root, 'branch', '--show-current').strip() == 'other'
    assert len(model.requests) == 1 and not page.exceptions


def test_pending_new_tree_and_late_project_choices(client, tmp_path, chrome_page, model):
    root, page = client.hub.cwd, chrome_page
    repo(root)
    plain, other = tmp_path / 'plain', tmp_path / 'second'
    for folder in (plain, other):
        folder.mkdir()
        client.hub.list_project(folder, True)
    repo(other)
    git(other, 'branch', '-m', 'independent')
    new_page(client, page)
    click(page, '.draft-trees .draft-add')
    page.eval("$('share-branch').select()")
    page.call('Input.insertText', {'text': 'feature/new-tree'})
    key(page, 'Enter')
    page.wait_for("document.querySelector('.draft-summary').title.includes('feature/new-tree')")
    assert page.eval("ensureSession().catch(e=>e.message)").startswith('Send a first message')
    assert not git(root, 'branch', '--list', 'feature/new-tree')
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
    page.wait_for("!!document.querySelector('.draft-branches [title=main]')")
    assert page.eval('freehandNewSession(true)')['worktree']['action'] == 'use'
    click(page, '.draft-branches .draft-add')
    page.eval("dialog.querySelector('input').select()")
    page.call('Input.insertText', {'text': 'feature/new-tree'})
    key(page, 'Enter')
    click(page, 'dialog .choices button')
    assert not git(root, 'branch', '--list', 'feature/new-tree')
    page.eval("setInput('Create only now'); grow()")
    click(page, '#send')
    page.wait_for('!!view.session && !view.sending && !view.state.busy', timeout=25)
    folder = client.hub.controller(page.eval('view.session')).cwd
    assert folder != root and git(folder, 'branch', '--show-current').strip() == 'feature/new-tree'
    assert len(model.requests) == 1 and not page.exceptions


def test_new_repository_and_no_implicit_target(client, chrome_page, model):
    root, page = client.hub.cwd, chrome_page
    git(root, 'init', '-b', 'first-branch')
    new_page(client, page)
    assert page.eval("document.querySelector('.draft-branches [aria-pressed=true]').title") == 'first-branch'
    assert page.eval('freehandNewSession(true)')['worktree']['target'] == ''
    assert not page.exceptions and not model.requests


def test_git_worktree_form_uses_preview_names(client, chrome_page, model):
    root, page = client.hub.cwd, chrome_page
    repo(root)
    new_page(client, page)
    page.set_viewport(1380, 825)
    page.eval("freehandLanguage('zh')")
    click(page, '.draft-trees .draft-add')
    page.wait_for("document.activeElement?.name === 'directory'")
    assert not page.eval("dialog.querySelector('.ref-modes')")
    page.eval("$('share-directory').select()")
    page.call('Input.insertText', {'text': 'login-01'})
    assert page.eval("$('share-branch').value") == 'login-01'
    page.eval("$('share-branch').select()")
    page.call('Input.insertText', {'text': 'feature/login-01'})
    assert page.eval("[...dialog.querySelectorAll('.checkout-preview bdi')].map(e=>e.innerText)") == [
        'login-01', 'feature/login-01']
    review_screenshots(page, 'git-unified')
    click(page, 'dialog .ink')
    assert not git(root, 'branch', '--list', 'feature/login-01') and not model.requests
    page.eval("setInput('First message'); grow()")
    click(page, '#send')
    page.wait_for('!!view.session && !view.sending && !view.state.busy', timeout=30)
    tree = client.hub.controller(page.eval('view.session')).cwd
    assert tree.name == 'login-01' and git(tree, 'branch', '--show-current').strip() == 'feature/login-01'
    assert len(model.requests) == 1 and not page.exceptions


def test_current_can_be_mainline_before_first_send(client, chrome_page, model):
    page, folder = chrome_page, client.hub.cwd
    repo(folder)
    git(folder, 'branch', '-m', 'integration')
    git(folder, 'branch', 'other')
    page.set_viewport(1380, 825)
    new_page(client, page)
    page.eval("freehandLanguage('zh')")
    page.wait_for("!!document.querySelector('.draft-targets [title=other]')")
    click(page, '.draft-targets [title=other]')
    click(page, '.draft-more')
    click(page, '.branches-menu button[title=integration]')
    assert page.eval("document.querySelector('.draft-summary').title").endswith('integration → integration')
    assert page.eval("document.querySelector('.draft-branches [title=integration]').textContent.includes('主线')")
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
