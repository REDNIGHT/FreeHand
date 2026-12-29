"""Closing a new conversation must release its private objects, not just hide its controls."""
import json

from browser_ui import click, key, review_screenshots
from freehand.vcs import hg
from test_gitflow import client as git_client, many_branches
from test_mercurial import client as hg_client, repo as hg_repo
from test_web_e2e import chrome_page as browser
from test_web_hg_draft import send
from test_web_workbench import start
from test_workbench import create
from test_workspace_context import model as responses

client = hg_client
repo = hg_repo
project = git_client
chrome_page = browser
model = responses


def watch(page, client):
    start(page, client, create(client))
    page.eval('''(() => {
      const original = api;
      window.watched = [];
      window.watchDraft = (key, node) => watched.push([key, new WeakRef(node)]);
      window.api = async (...args) => {
        const result = await original(...args);
        const url = new URL(args[0], location.href);
        if (url.pathname.endsWith('/worktree-snapshot') && url.searchParams.has('folder')) {
          watchDraft('snapshot', result);
          if (result.heads) watchDraft('heads', result.heads);
        }
        if (url.searchParams.get('picker') === 'hg-refs') watchDraft('refs', result.refs);
        return result;
      };
    })()''')


def open_draft(page, client):
    page.eval(f'void openFolder({json.dumps(str(client.hub.cwd))})')
    page.wait_for("!!document.querySelector('.draft-trees .draft-option') && "
                  "!document.querySelector('.draft-message p')", timeout=40)
    page.eval('''for (const name of ['trees', 'options', 'summary']) {
        watchDraft(name, document.querySelector('.draft-' + name));
      }''')


def assert_released(page):
    assert page.eval("$('checkout-draft').hidden && !$('checkout-draft').childElementCount")
    assert page.eval('!dialog.open && !dialog.childElementCount && !dialog.oncancel && !dialog.onkeydown')
    # WeakRefs keep objects alive until the end of the current JS job. Collect from outside the renderer.
    page.eval('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))')
    page.call('HeapProfiler.collectGarbage')
    assert page.eval('watched.filter(([,ref]) => ref.deref()).map(([key]) => key)') == []
    assert not page.exceptions


def test_hg_form_cancel_and_submit_release_whole_draft(client, repo, chrome_page, model):
    page = chrome_page
    hg(repo, 'bookmark', 'trunk')
    watch(page, client)
    for confirm in (False, True):
        open_draft(page, client)
        assert page.eval("['snapshot','refs'].every(k => watched.some(([name])=>name===k))")
        click(page, '.draft-header [title="New bookmark"]')
        page.eval("watchDraft('form', dialog.querySelector('form'))")
        if confirm:
            page.eval("dialog.querySelector('[name=name]').value = 'review'")
            click(page, 'dialog .ink')
        else:
            click(page, 'dialog .btn:not(.ink)')
        page.wait_for('!dialog.open')
        if confirm:
            review_screenshots(page, 'hg-draft-before-send')
        send(page, client)
        page.wait_for('!!freehandPanels.summary()?.repo', timeout=35)
        assert_released(page)
        if confirm:
            review_screenshots(page, 'hg-draft-after-send')
    assert len(model.requests) == 2


def test_mainline_panel_and_pressed_row_release_on_navigation(project, chrome_page):
    page = chrome_page
    many_branches(project.hub.cwd, 200)
    watch(page, project)
    open_draft(page, project)
    assert page.eval("watched.some(([name])=>name==='heads')")
    click(page, '.draft-summary [name=target]')
    page.eval("watchDraft('targets', document.querySelector('.draft-targets'))")
    click(page, '.draft-summary [name=directory]')
    page.eval('''(() => {
      const host = document.querySelector('.draft-trees');
      host.querySelector('.draft-option').dispatchEvent(new PointerEvent('pointerdown',
        {bubbles:true, isPrimary:true, pointerId:41}));
      host.snapshotPress.signal.addEventListener('abort', () => { window.pressReleased = true; }, {once:true});
    })()''')
    page.eval('openFolder(null)')
    page.wait_for('window.pressReleased && view.cwd === null')
    assert_released(page)


def test_prefix_panel_released_on_navigation(project, chrome_page):
    from test_gitflow import repo
    page = chrome_page
    repo(project.hub.cwd)
    watch(page, project)
    open_draft(page, project)
    click(page, '.draft-summary [name=prefix]')
    page.eval("watchDraft('prefix', document.querySelector('.draft-prefixes'))")
    page.eval('openFolder(null)')
    page.wait_for('view.cwd === null && !document.querySelector(".draft-prefixes")')
    assert_released(page)


def test_navigation_cancels_only_draft_reads(client, repo, chrome_page):
    page = chrome_page
    watch(page, client)
    page.eval('''const fetchBefore = window.fetch;
      window.fetch = (...args) => {
        if (!String(args[0]).includes('picker=hg-refs')) return fetchBefore(...args);
        window.readStarted = true;
        return new Promise((resolve, reject) => args[1].signal.addEventListener('abort', () => {
          window.readCancelled = true;
          reject(new DOMException('Aborted', 'AbortError'));
        }, {once:true}));
      }; void openFolder(view.cwd)''')
    page.wait_for('!!window.readStarted')
    page.eval('openFolder(null)')
    page.wait_for('window.readCancelled && view.cwd === null')
    assert page.eval("$('notice').hidden && !$('toasts').innerText")
    assert_released(page)


def test_open_draft_form_closes_but_unrelated_replacement_stays(client, repo, chrome_page):
    page = chrome_page
    watch(page, client)
    open_draft(page, client)
    click(page, '.draft-header [title="New bookmark"]')
    page.eval('openFolder(null)')
    page.wait_for('!dialog.open')
    assert_released(page)
    open_draft(page, client)
    click(page, '.draft-header [title="New bookmark"]')
    page.eval("void confirmDialog('Other', 'Unrelated dialog', 'OK'); void openFolder(null)")
    page.wait_for("view.cwd === null && dialog.open && dialog.textContent.includes('Unrelated dialog')")
    key(page, 'Escape')
    assert_released(page)


def test_delayed_snapshot_is_cancelled_when_project_changes(project, chrome_page):
    page = chrome_page
    watch(page, project)
    page.eval('''const fetchBefore = window.fetch;
      window.fetch = (...args) => {
        const u = new URL(args[0], location.href);
        if (!u.pathname.endsWith('/worktree-snapshot') || !u.searchParams.has('folder')) return fetchBefore(...args);
        window.snapshotStarted = true;
        return new Promise((resolve, reject) => args[1].signal.addEventListener('abort', () => {
          window.snapshotCancelled = true;
          reject(new DOMException('Aborted', 'AbortError'));
        }, {once:true}));
      }; void openFolder(view.cwd)''')
    page.wait_for('window.snapshotStarted')
    page.eval('openFolder(null)')
    page.wait_for('window.snapshotCancelled && view.cwd === null')
    assert page.eval("$('notice').hidden && !$('toasts').innerText")
    assert_released(page)


def test_native_close_before_replacement_does_not_keep_old_callbacks(project, chrome_page):
    page = chrome_page
    watch(page, project)
    page.eval('''window.firstSettled = false;
      void openDialog(box => {
        const old = el('form');
        box.onkeydown = () => old.focus();
        box.append(old);
        watchDraft('old form', old);
      }).then(() => { firstSettled = true; });
      dialog.close();
      void confirmDialog('Replacement', 'Still open', 'OK')''')
    page.wait_for("firstSettled && dialog.open && dialog.textContent.includes('Still open')")
    assert page.eval('dialog.onkeydown === null')
    click(page, 'dialog .ink')
    assert_released(page)
