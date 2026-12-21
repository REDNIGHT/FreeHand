"""Target selection does not switch the source branch or consume the draft."""
from browser_ui import click, review_screenshots
import test_web_e2e as e2e
import test_workbench as wb
import test_merge_target as targets
from test_merge_target import commit
from test_web_workbench import start

client = wb.client
checkout = targets.checkout
chrome_page = e2e.chrome_page


def test_target_menu_search_merge_and_handoff(client, checkout, chrome_page):
    c, sent = checkout
    page = chrome_page
    commit(c.cwd, 'feature')
    start(page, client, c.dir.name)
    page.wait_for("!!document.querySelector('.merge-target[data-status=pending]')")
    page.eval("freehandLanguage('zh')")
    click(page, '#input')
    page.call('Input.insertText', {'text': '保留这份草稿'})
    assert page.eval("""[...$('checkout-bar').children].filter(b => {
      const rule = getComputedStyle(b, '::before');
      return rule.content !== 'none' && rule.width === '1px';
    }).map(b => b.className)""") == ['chip branch', 'chip merge-target']
    review_screenshots(page, 'checkout-dividers')
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.targets-menu .merge-now:enabled')")
    assert page.eval("document.querySelector('.merge-sync input').checked")
    assert page.eval("[...document.querySelectorAll('.merge-actions button')].map(b => b.textContent)") == [
        'feature/login ↔ main', 'main → feature/login']
    assert page.eval("""(() => {
        const top = document.querySelector('.merge-now').getBoundingClientRect();
        const bottom = document.querySelector('.merge-from-main').getBoundingClientRect();
        return top.bottom < bottom.top && top.left === bottom.left && top.right === bottom.right;
    })()""")
    assert page.eval("[...document.querySelectorAll('.merge-footer .sub')].every(n => !n.textContent.includes('→'))")
    review_screenshots(page, 'merge-target')
    page.call('Input.insertText', {'text': 'RELE'})
    assert page.eval("document.querySelector('.targets-menu .branch-list').textContent") == 'release'
    click(page, '.targets-menu .branch-list button')
    page.wait_for("document.querySelector('.merge-target').textContent === 'release'")
    assert page.eval("document.querySelector('.chip.branch').textContent") == 'feature/login'
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.merge-now:enabled')")
    assert page.eval("document.querySelector('.merge-now').title") == 'feature/login ↔ release'
    review_screenshots(page, 'merge-checked')
    click(page, '.merge-sync')
    page.wait_for("!!document.querySelector('.merge-sync input:enabled:not(:checked)')")
    assert page.eval("document.querySelector('.merge-now').title") == 'feature/login → release'
    review_screenshots(page, 'merge-unchecked')
    assert page.eval("document.querySelector('.merge-actions button:first-child.merge-now').textContent") == (
        'feature/login → release')
    assert page.eval("document.querySelector('.merge-from-main').textContent") == 'release → feature/login'
    click(page, '.merge-now')
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged]')")
    assert not sent
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.merge-now:disabled')")
    assert not page.eval("document.querySelector('.merge-sync input').checked")
    assert wb.git(c.cwd, 'rev-parse', 'HEAD') != wb.git(c.cwd, 'rev-parse', 'release')
    assert page.eval("document.querySelector('.merge-now').textContent") == 'feature/login → release'
    click(page, '.merge-sync')
    page.wait_for("!!document.querySelector('.merge-sync input:enabled:checked')")
    assert page.eval("document.querySelector('.merge-now').textContent") == 'feature/login ↔ release'
    assert page.eval("document.querySelector('.merge-from-main').textContent") == 'release → feature/login'
    assert page.eval("[...document.querySelectorAll('.merge-footer .sub')].every(n => !n.textContent.includes('→'))")
    review_screenshots(page, 'merge-success')
    click(page, '.targets-menu button[title=main]')
    page.wait_for("document.querySelector('.merge-target').textContent === 'main'")
    commit(client.hub.cwd, 'different')
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.merge-now:enabled')")
    click(page, '.merge-now')
    page.wait_for("!!document.querySelector('.merge-target:enabled[data-status=pending]')")
    assert len(sent) == 1 and page.eval("$('input').value") == '保留这份草稿'


def test_default_sync_back_updates_source_after_merge(client, checkout, chrome_page):
    c, sent = checkout
    main = client.hub.cwd
    (main / 'main-only').write_text('new on main')
    wb.git(main, 'add', 'main-only')
    wb.git(main, 'commit', '-m', 'main change')
    commit(c.cwd, 'feature')
    page = chrome_page
    start(page, client, c.dir.name)
    page.wait_for("!!document.querySelector('.merge-target[data-status=pending]')")
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.merge-sync input:checked')")
    assert page.eval("!document.querySelector('.merge-from-main').disabled")
    review_screenshots(page, 'both-directions')
    click(page, '.merge-now')
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged]')")
    assert (c.cwd / 'main-only').read_text() == 'new on main'
    assert wb.git(c.cwd, 'rev-parse', 'HEAD') == wb.git(main, 'rev-parse', 'HEAD') and not sent
    assert page.eval("document.querySelector('.chip.branch').textContent") == 'feature/login'


def test_main_to_current_independent_of_merge_and_sync_back(client, checkout, chrome_page):
    c, sent = checkout
    main = client.hub.cwd
    commit(main, 'main change')
    head = wb.git(main, 'rev-parse', 'HEAD')
    page = chrome_page
    start(page, client, c.dir.name)
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged]')")
    page.eval("freehandLanguage('zh')")
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.merge-from-main:enabled')")
    assert page.eval("document.querySelector('.merge-now').disabled")
    assert page.eval("document.querySelector('.merge-sync input').checked")
    review_screenshots(page, 'incoming')
    click(page, '.merge-from-main')
    page.wait_for("!!document.querySelector('.merge-target:enabled')")
    assert wb.git(main, 'rev-parse', 'HEAD') == wb.git(c.cwd, 'rev-parse', 'HEAD') == head and not sent
    assert (c.cwd / 'a.txt').read_text() == 'main change'
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.merge-from-main:disabled')")
    assert page.eval("document.querySelector('.merge-now').disabled")


def test_no_mainline_persists_without_resetting_sync(client, checkout, chrome_page):
    c, sent = checkout
    page = chrome_page
    start(page, client, c.dir.name)
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged]')")
    page.eval("freehandLanguage('zh')")
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.merge-sync input:checked')")
    click(page, '.merge-sync')
    page.wait_for("!!document.querySelector('.merge-sync input:enabled:not(:checked)')")
    click(page, '.targets-menu .branch-list button:first-child.no-mainline')
    page.wait_for("document.querySelector('.merge-target').textContent === '无主线'")
    assert targets.status(client, c)['target'] == ''
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.no-mainline .i')")
    assert not page.eval("document.querySelector('.merge-actions, .merge-sync, .merge-target[data-status=merged]')")
    assert page.eval("document.querySelector('.no-mainline').textContent") == '无主线'
    review_screenshots(page, 'no-mainline')
    click(page, '.targets-menu button[title=release]')
    page.wait_for("document.querySelector('.merge-target').textContent === 'release'")
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.merge-sync input:not(:checked)')")
    assert page.eval("document.querySelector('.merge-now').textContent") == 'feature/login → release'
    assert not sent
