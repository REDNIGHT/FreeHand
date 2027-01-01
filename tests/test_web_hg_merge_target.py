"""Exercise a real Hg Share and both target identities in the composer."""
import pytest

from browser_ui import click, review_screenshots
from freehand import hgflow
from test_hgshares import share
import test_hg_merge_target as targets
from test_web_e2e import chrome_page as chrome
from test_web_workbench import start

client = targets.client
repo = targets.repo
task = targets.task
native_source = targets.native_source
chrome_page = chrome


@pytest.mark.parametrize('explicit', [False, True])
def test_hg_mainline_labels_before_live_summary(client, repo, task, chrome_page, explicit):
    c, sent = task
    targets.edit(repo, 'ahead')
    if explicit:
        state = targets.info(client, c)
        assert targets.submit(client, c, state, state['destination'])[0] == 200
    page = chrome_page
    start(page, client, c.dir.name)
    page.wait_for("!!document.querySelector('.quick-merge:enabled .mainline-gap')", 35)
    page.wait_for('freehandStorage.flush()')
    targets.hg(repo, 'bookmark', 'new-main')
    page.call('Page.addScriptToEvaluateOnNewDocument', {'source': """
      const raw = window.fetch;
      window.fetch = async (url, ...args) => {
        if (String(url).includes('summary=1')) await new Promise(resolve => window.resumeHg = resolve);
        return raw(url, ...args);
      };
    """})
    page.call('Page.reload')
    page.wait_for('!!window.resumeHg')
    page.eval("freehandLanguage('zh')")
    assert page.eval("document.querySelector('.merge-target .checkout-label').textContent") == 'default'
    assert page.eval("document.querySelector('.merge-target .ref-bookmark').textContent") == 'stable'
    assert page.eval("document.querySelector('.quick-merge').disabled")
    assert not page.eval("document.querySelector('.quick-merge [data-included], .mainline-gap, .merge-actions')")
    if not explicit:
        review_screenshots(page, 'hg-mainline-preview')
        click(page, '.merge-target')
        assert page.eval("document.querySelector('.targets-menu .ref-bookmark').textContent") == 'stable'
        assert page.eval("document.querySelectorAll('.merge-actions button:disabled').length") == 2
        assert page.eval("document.querySelector('.ai-merge-option input').disabled")
    page.eval('resumeHg()')
    page.wait_for("document.querySelector('.quick-merge:enabled .mainline-gap')?.textContent === '1'", 35)
    expected = 'stable' if explicit else 'new-main'
    assert page.eval("document.querySelector('.merge-target .ref-bookmark').textContent") == expected
    if not explicit:
        page.wait_for("!!document.querySelector('.targets-menu[aria-busy=false] .merge-from-main:enabled')", 35)
        rows = page.eval("[...document.querySelectorAll('.targets-menu [role=menuitem]')].map(b => b.title)")
        assert rows[0] == '无主线' and expected not in rows
        assert page.eval("document.querySelector('.ref-heading .ref-bookmark').textContent") == expected
        review_screenshots(page, 'hg-mainline-refreshed')
    assert not sent and not page.exceptions


def test_open_refreshes_moved_main_bookmark(client, repo, task, chrome_page):
    c, sent = task
    page = chrome_page
    start(page, client, c.dir.name)
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged] .ref-bookmark')", 35)
    targets.edit(repo, 'advance stable outside Freehand')
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.targets-menu[aria-busy=false] .merge-from-main:enabled')", 35)
    assert page.eval("document.querySelector('.merge-from-main').dataset.count") == '1'
    assert page.eval("document.querySelector('.mainline-gap').textContent") == '1'
    assert not sent and not page.exceptions


def test_hg_target_menu(client, repo, task, chrome_page):
    page = chrome_page
    c, sent = task
    (c.dir / 'messages.json').write_text('[{"time": 1}]')
    share(client, branch='private-release')
    targets.hg(repo, 'bookmark', '-i', 'release')
    targets.edit(c.cwd, 'changes')
    start(page, client, c.dir.name)
    page.eval("freehandLanguage('zh')")
    page.wait_for("!!document.querySelector('.merge-target[data-status=pending] .ref-bookmark')", 40)
    page.eval("$('tree-view').click()")
    page.wait_for("document.querySelector('.tree-row.current .mergePending')?.title === '待合入主线'", 35)
    assert page.eval("document.querySelector('.tree-row.current .mergePending .mainline-icon').isEqualNode("
                     "document.querySelector('.quick-merge .mainline-icon'))")
    page.eval("""(() => {
      const raw = window.fetch;
      window.fetch = async (url, ...args) => {
        if (String(url).includes('candidates=1')) await new Promise(resolve => window.resumeChoices = resolve);
        return raw(url, ...args);
      };
      window.restoreFetch = () => { window.fetch = raw; resumeChoices(); };
    })()""")
    click(page, '.merge-target')
    page.wait_for('!!window.resumeChoices')
    assert page.eval("!!document.querySelector('.targets-menu[aria-busy=true] .merge-now:enabled')")
    assert page.eval("[...document.querySelectorAll('.targets-menu [role=menuitem]')].map(b => b.title)") == [
        '无主线']
    assert page.eval("document.querySelector('.ref-heading .ref-bookmark').textContent") == 'stable'
    assert page.eval("document.querySelector('.ai-merge-option input:enabled').checked") is False
    assert page.eval("document.querySelector('.merge-now').dataset.count") == '1'
    review_screenshots(page, 'hg-mainline-first')
    page.call('Input.insertText', {'text': 'release'})
    page.eval('restoreFetch()')
    page.wait_for("!!document.querySelector('.targets-menu[aria-busy=false] button[title=release]')", 35)
    assert page.eval("document.activeElement.value === 'release'")
    page.eval("document.activeElement.value = ''; document.activeElement.dispatchEvent(new Event('input'))")
    assert page.eval("[...document.querySelectorAll('.hg-target')].map(b => b.firstChild.textContent)") == [
        'stable', 'default', 'release', 'topic', 'private-release']
    assert not page.eval("document.querySelector('.branch-list [title=stable]')")
    assert page.eval("document.querySelector('.targets-menu input').placeholder") == '搜索分支或书签'
    assert page.eval("document.querySelectorAll('.merge-footer input[type=checkbox]').length") == 1
    assert page.eval("document.querySelector('.ai-merge-option input').checked") is False
    assert page.eval("[...document.querySelectorAll('.merge-actions button')].map(b => b.textContent)") == [
        'topic → stable', 'topic ← stable']
    arrows = "[...document.querySelectorAll('.quick-merge [data-included]')].map(a => a.dataset.included)"
    assert page.eval(arrows) == ['false', 'true']
    assert page.eval("[...document.querySelectorAll('.quick-merge [data-included]')]"
                     ".map(a => Number(getComputedStyle(a).opacity))") == [1, .2]
    assert page.eval("document.querySelector('.merge-now').dataset.count") == '1'
    review_screenshots(page, 'hg-target')
    page.call('Input.insertText', {'text': 'release'})
    assert page.eval("document.querySelectorAll('.branch-list .hg-target').length") == 2
    assert page.eval("document.querySelector('.ref-heading .ref-bookmark').textContent") == 'stable'
    click(page, '.targets-menu .branch-list button')
    page.wait_for("document.querySelector('.merge-target .ref-bookmark')?.textContent === 'release'", 35)
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.merge-now:enabled')", 35)
    assert page.eval("document.querySelector('.merge-actions button:first-child.merge-now').textContent") == (
        'topic → release')
    assert page.eval("document.querySelector('.merge-from-main').textContent") == 'topic ← release'
    click(page, '.merge-now')
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged]')", 40)
    assert page.eval("document.querySelector('.chip.branch .ref-bookmark').textContent") == 'topic'
    assert page.eval("document.querySelector('.merge-success').textContent") == '合并成功：topic → release'
    assert hgflow.current(repo)['bookmark'] == 'stable'
    assert targets.hg(repo, 'log', '-r', 'release', '-T', '{node}') == hgflow.current(c.cwd)['node']
    assert (repo / 'code').read_text() == 'initial\n' and not sent
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.merge-now:disabled')", 35)
    assert not page.eval("!!document.querySelector('.mainline-gap, .merge-actions [data-count]')")
    review_screenshots(page, 'hg-merged')
    assert page.eval(arrows) == ['true', 'true']
    assert not page.eval("!!document.querySelector('.tree-row.current .mergePending')")


def test_hg_blocked_merge_shows_reason_without_handoff(client, repo, task, chrome_page):
    c, sent = task
    targets.edit(c.cwd, 'topic work')
    (repo / 'code').write_text('local work')
    page = chrome_page
    start(page, client, c.dir.name)
    page.eval("freehandLanguage('zh')")
    page.wait_for("!!document.querySelector('.merge-target[data-status=pending]')", 35)
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.merge-now:enabled')", 35)
    click(page, '.merge-now')
    page.wait_for("$('toasts').textContent.includes('未提交修改')", 35)
    review_screenshots(page, 'hg-merge-blocked')
    assert not sent and not c.agent.items and (repo / 'code').read_text() == 'local work'


def test_hg_main_to_current(client, repo, task, chrome_page):
    c, sent = task
    (c.dir / 'messages.json').write_text('[{"time": 1}]')
    targets.edit(repo, 'from main')
    main = hgflow.current(repo)
    page = chrome_page
    start(page, client, c.dir.name)
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged]')", 40)
    page.eval("freehandLanguage('zh')")
    page.eval("$('tree-view').click()")
    page.wait_for("!!document.querySelector('.tree-row.current')", 35)
    assert not page.eval("!!document.querySelector('.tree-row.current .mergePending')")
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.merge-from-main:enabled')", 35)
    assert page.eval("document.querySelector('.merge-now').disabled")
    assert page.eval("document.querySelector('.merge-target').title.split('\\n').slice(1, 3)") == [
        '→ 主线已包含当前分支', '← 当前分支尚未包含主线']
    assert page.eval("document.querySelector('.quick-merge:enabled').title") == '将 stable 合入 topic（落后主线 1 个提交）'
    review_screenshots(page, 'hg-incoming')
    click(page, '.merge-from-main')
    page.wait_for("!!document.querySelector('.merge-target:enabled')", 40)
    page.wait_for("document.querySelectorAll('.quick-merge [data-included=true]').length === 2", 40)
    assert not page.eval("!!document.querySelector('.tree-row.current .mergePending')")
    assert (c.cwd / 'code').read_text() == 'from main' and hgflow.current(repo) == main
    assert hgflow.current(c.cwd)['bookmark'] == 'topic' and not sent
    assert page.eval("document.querySelector('.merge-success').textContent") == '合并成功：stable → topic'
    assert page.eval("document.querySelector('.quick-merge').disabled")


def test_hg_named_round_trip_clears_both_arrows(client, repo, chrome_page, monkeypatch):
    targets.hg(repo, 'branch', 'main')
    targets.edit(repo, 'base')
    c = share(client, mode='branch', branch='A')
    targets.edit(c.cwd, 'work on A')
    (c.dir / 'messages.json').write_text('[{"time": 1}]')
    sent = []
    monkeypatch.setattr(c, 'send', lambda *args, **kw: sent.append(args))
    page = chrome_page
    start(page, client, c.dir.name)
    page.eval("freehandLanguage('zh')")
    page.eval("$('tree-view').click()")
    page.wait_for("!!document.querySelector('.tree-row.current .mergePending')", 40)
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.merge-now:enabled')", 35)
    click(page, '.merge-now')
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged]')", 40)
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.merge-from-main:enabled')", 35)
    assert page.eval("document.querySelector('.merge-now').disabled")
    review_screenshots(page, 'hg-before-return')
    click(page, '.merge-from-main')
    page.wait_for("document.querySelectorAll('.quick-merge [data-included=true]').length === 2", 40)
    assert page.eval("!$('toasts').childElementCount")
    page.wait_for("freehandPanels.summary()?.behind === 0", 35)
    click(page, '.merge-target')
    page.wait_for("document.querySelectorAll('.merge-actions button:disabled').length === 2", 35)
    assert not page.eval("!!document.querySelector('.tree-row.current .mergePending')")
    assert hgflow.current(c.cwd)['branch'] == 'A' and hgflow.current(repo)['branch'] == 'main' and not sent
    assert not page.eval("!!document.querySelector('.mainline-gap, .merge-actions [data-count]')")
    assert page.eval("document.querySelector('.merge-footer').textContent.includes('无需再合入主线')")
    review_screenshots(page, 'hg-after-return')


def test_hg_no_mainline_rejects_old_merge(client, repo, task, chrome_page, tmp_path):
    from freehand import hgremote, session
    c, sent = task
    remote = tmp_path / 'remote'
    targets.hg(repo, 'clone', str(repo), str(remote))
    session.set_trust(remote, True)
    hgremote.edit(repo, 'default', str(remote), True)
    targets.edit(c.cwd, 'commit on topic')
    before = targets.info(client, c)
    page = chrome_page
    start(page, client, c.dir.name)
    page.eval("freehandLanguage('zh')")
    page.wait_for("!!document.querySelector('.merge-target[data-status=pending] .ref-bookmark')", 40)
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.targets-menu .no-mainline')", 35)
    click(page, '.targets-menu .no-mainline')
    page.wait_for("document.querySelector('.merge-target').textContent === '无主线'", 35)
    click(page, '.merge-target')
    page.wait_for("document.querySelector('.targets-menu[aria-busy=false] .ref-heading')?.textContent === '无主线'", 35)
    assert not page.eval("document.querySelector('.no-mainline, .checkout-current .checkout-tools')")
    page.wait_for("!!document.querySelector('.mainline-push:enabled')", 35)
    assert page.eval("[...document.querySelectorAll('.merge-actions button')].map(b => b.textContent)") == [
        'topic → default', 'topic ← default']
    assert not page.eval("document.querySelector('.merge-target .ref-bookmark, .merge-now, .ai-merge-option')")
    assert page.eval("document.querySelector('.chip.branch .ref-bookmark').textContent") == 'topic'
    assert page.eval("document.querySelectorAll('.merge-actions button > svg.i + .raw').length") == 2
    review_screenshots(page, 'hg-no-mainline')
    click(page, '.mainline-push')
    page.wait_for("!!document.querySelector('dialog[open] .ink')", 35)
    assert page.eval("dialog.textContent.includes('topic') && dialog.textContent.includes('default')")
    click(page, 'dialog[open] .btn:not(.ink)')
    assert targets.info(client, c)['noMainline']
    assert targets.submit(client, c, before)[0] == 409
    assert (repo / 'code').read_text() == 'initial\n' and not sent


def test_native_share_mainline_menu(client, native_source, chrome_page):
    c, dest = native_source
    page = chrome_page
    start(page, client, c.dir.name)
    page.eval("freehandLanguage('zh')")
    page.wait_for("document.querySelector('.merge-target[data-status=pending]')?.textContent === 'main'", 35)
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.merge-now:enabled')", 35)
    assert page.eval("document.querySelector('.targets-menu .no-mainline').textContent") == '无主线'
    assert page.eval("document.querySelector('.hg-target .picker-ref').textContent") == 'main'
    assert page.eval("document.querySelector('.merge-footer .raw').textContent") == str(dest)
    assert page.eval("!!document.querySelector('.merge-from-main:enabled')")
    review_screenshots(page, 'native-source')


def test_latest_branch_head_as_mainline_in_branches(client, repo, task, chrome_page):
    page, (c, sent) = chrome_page, task
    targets.edit(c.cwd, 'divergent')
    page.set_viewport(1460, 900)
    start(page, client, c.dir.name)
    page.eval("freehandLanguage('zh'); freehandWorkbench.open('git', {tab:'Branches'})")
    page.wait_for("document.querySelector('.branch-mainline')?.textContent === '主线 · default · stable'", 40)
    click(page, '.branch-mainline')
    page.wait_for("!!document.querySelector('.targets-menu[aria-busy=false] .hg-target')", 40)
    assert not page.eval("!!document.querySelector('.merge-actions')")
    review_screenshots(page, 'branch-mainline-hg')
    click(page, '.targets-menu button[title=default]')
    page.wait_for("document.querySelector('.branch-mainline')?.textContent === '主线 · default'", 40)
    assert page.eval("document.querySelector('.merge-target .ref-bookmark') === null")
    assert page.eval("document.querySelectorAll('.quick-merge [data-included=true]').length") == 2
    click(page, '.merge-target')
    page.wait_for("document.querySelectorAll('.merge-actions button:disabled').length === 2", 40)
    review_screenshots(page, 'same-mainline-hg')
    assert not sent and not page.exceptions


def test_hg_manual_ref_refresh_keeps_search_and_private_bookmarks(client, repo, task, chrome_page):
    page, (c, sent) = chrome_page, task
    targets.hg(repo, 'bookmark', '-i', 'release')
    targets.hg(c.cwd, 'bookmark', '-i', 'review')
    start(page, client, c.dir.name)
    page.eval("freehandLanguage('zh')")
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged] .ref-bookmark')", 35)
    for chip, old, new, folder, name in (
        ('.chip.branch', 'review', 'review-next', c.cwd, 'hg-branch-snapshot'),
        ('.merge-target', 'release', 'release-next', repo, 'hg-mainline-snapshot'),
    ):
        click(page, chip)
        page.wait_for(f"!!document.querySelector('.branch-list [title={old}]')", 35)
        click(page, chip)
        targets.hg(folder, 'bookmark', '-i', new)
        click(page, chip)
        page.wait_for("!!document.querySelector('.ref-refresh:enabled')", 35)
        assert '上次刷新' in page.eval("document.querySelector('.ref-refresh').title")
        assert not page.eval(f"document.querySelector('.branch-list [title={new}]')")
        assert page.eval("!!document.querySelector('.ref-refresh svg path')")
        page.call('Input.insertText', {'text': old})
        if folder == repo:
            page.eval("""(() => {
              const fetch = window.fetch;
              window.fetch = async (url, ...args) => {
                if (String(url).includes('summary=1')) await new Promise(done => window.resumeStatus = done);
                return fetch(url, ...args);
              };
            })()""")
        click(page, '.ref-refresh')
        page.wait_for(f"!!document.querySelector('.branch-list [title={new}]')", 35)
        assert page.eval('document.activeElement.value') == old
        assert page.eval(f"!!document.querySelector('.branch-list [title={old}]')")
        page.eval("document.activeElement.value = ''; document.activeElement.dispatchEvent(new Event('input'))")
        if folder == repo:
            page.wait_for("[...document.querySelectorAll('.branch-list .ref-bookmark')]"
                          ".some(b => b.textContent === 'review-next')", 35)
            assert page.eval("!!window.resumeStatus && !!document.querySelector('.ref-refresh:disabled')")
            page.eval('resumeStatus()')
            page.wait_for("!!document.querySelector('.targets-menu[aria-busy=false] [title=release-next]')", 35)
        review_screenshots(page, name)
        click(page, chip)
    assert not sent and not page.exceptions


def test_private_mainline_menu(client, repo, task, chrome_page):
    page, (c, sent) = chrome_page, task
    private_dir = targets.hgshares.bind(repo, {'vcs': 'hg', 'branch': 'release'}, directory='worktree-01')
    dest = client.hub.controller(private_dir.name).cwd
    targets.hg(dest, 'bookmark', '-i', 'stable')
    before = [hgflow.current(path) for path in (repo, c.cwd, dest)]
    page.set_viewport(1440, 930)
    start(page, client, c.dir.name)
    page.eval("freehandLanguage('zh')")
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged] .ref-bookmark')", 40)
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.targets-menu[aria-busy=false] .hg-target-folder')", 35)
    assert page.eval("[...document.querySelectorAll('.branch-list .sub')].map(e=>e.innerText)") == ['分支', '书签']
    assert not page.eval("document.querySelector('.hg-load-marks, .hg-target:has(.ref-bookmark) .ref-branch')")
    assert page.eval("document.querySelectorAll('.targets-menu .hg-target-folder').length") == 2
    assert page.eval("[...document.querySelectorAll('.targets-menu .hg-target-folder')]"
                     ".every(e => e.closest('.hg-target').querySelector('.ref-name').innerText === 'stable')")
    assert page.eval("[...document.querySelectorAll('.targets-menu .ref-bookmark')].map(e=>e.innerText)").count(
        'stable') == 2
    assert page.eval("document.querySelectorAll('.branch-list .hg-target-folder').length") == 1
    review_screenshots(page, 'hg-grouped-mainlines')
    page.call('Input.insertText', {'text': 'stable'})
    private = '.branch-list button[title$="/worktree-01"]:has(.ref-bookmark)'
    assert page.eval(f"document.querySelector('{private} .hg-target').title").endswith('/worktree-01')
    assert page.eval(f"document.querySelector('{private} .hg-target-folder').textContent") == dest.name
    click(page, private)
    page.wait_for("document.querySelector('.merge-target:enabled')?.title.includes('/worktree-01')", 40)
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.targets-menu[aria-busy=false]')", 35)
    assert page.eval("document.querySelector('.ref-heading .hg-target').title").endswith(str(dest))
    assert page.eval("document.querySelector('.ref-heading .hg-target-folder').textContent") == dest.name
    assert page.eval("document.querySelectorAll('.branch-list .hg-target-folder').length") == 1
    review_screenshots(page, 'hg-private-selected')
    click(page, '.branch-list button[title=default]')
    page.wait_for("document.querySelector('.merge-target:enabled')?.textContent === 'default'", 40)
    assert [hgflow.current(path) for path in (repo, c.cwd, dest)] == before
    assert not sent and not page.exceptions


def test_push_mainline_active_bookmark(client, repo, chrome_page, tmp_path):
    from freehand import hgremote, session
    remote = tmp_path / 'remote'
    targets.hg(repo, 'init', str(remote))
    session.set_trust(remote, True)
    hgremote.edit(repo, 'default', str(remote), True)
    targets.hg(repo, 'bookmark', 'stable')
    sid = targets.create(client)
    page = chrome_page
    start(page, client, sid)
    page.eval("freehandLanguage('zh')")
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged] .ref-bookmark')", 40)
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.targets-menu[aria-busy=false] .mainline-push:enabled')", 40)
    assert not page.eval("!!document.querySelector('.merge-now, .merge-from-main')")
    assert page.eval("document.querySelector('.mainline-remote').textContent") == 'default · remote'
    review_screenshots(page, 'push-hg')
    click(page, '.mainline-push')
    page.wait_for("!!document.querySelector('dialog[open] .ink')", 35)
    assert page.eval("dialog.textContent.includes('stable') && dialog.textContent.includes('default')")
    click(page, 'dialog[open] .ink')
    page.wait_for("!!document.querySelector('.merge-target:enabled')", 35)
    page.wait_for("log.querySelector('.remote-result.ok')?.textContent.startsWith('推送成功：stable → default')")
    assert targets.hg(remote, 'log', '-r', 'tip', '-T', '{node}') == hgflow.current(repo)['node']
    assert hgflow.current(repo)['bookmark'] == 'stable' and not page.exceptions


def test_hg_remote_pull_confirmation_keeps_active_bookmark(client, repo, chrome_page, tmp_path):
    from freehand import hgremote, session
    remote = tmp_path / 'remote'
    targets.hg(repo, 'clone', str(repo), str(remote))
    session.set_trust(remote, True)
    hgremote.edit(repo, 'default', str(remote), True)
    targets.hg(repo, 'bookmark', 'stable')
    targets.edit(remote, 'new')
    sid = targets.create(client)
    page = chrome_page
    start(page, client, sid)
    page.eval("freehandLanguage('zh')")
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged] .ref-bookmark')", 40)
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.targets-menu[aria-busy=false] .mainline-pull:enabled')", 40)
    assert page.eval("document.querySelector('.mainline-pull').textContent") == 'stable ← default'
    review_screenshots(page, 'hg-remote')
    click(page, '.mainline-pull')
    page.wait_for("!!document.querySelector('dialog[open] .ink')", 35)
    assert page.eval("dialog.textContent.includes('default')")
    click(page, 'dialog[open] .ink')
    page.wait_for("!!document.querySelector('.merge-target:enabled')", 35)
    page.wait_for("log.querySelector('.remote-result.ok')?.textContent === '拉取成功：stable ← default（1 个提交）'")
    assert (repo / 'code').read_text() == 'new'
    assert hgflow.current(repo)['bookmark'] == 'stable' and not page.exceptions


def test_share_private_remote_in_composer_and_panel(client, repo, task, tmp_path, chrome_page):
    from freehand import conversation_branch, hgremote, session
    c, sent = task
    remote = tmp_path / 'share-remote'
    targets.hg(repo, 'init', str(remote))
    session.set_trust(remote, True)
    session.set_trust(c.cwd, True)
    hgremote.edit(c.cwd, 'private', str(remote), True)
    conversation_branch.save_merge(c.dir, {'hg': {}})
    page = chrome_page
    start(page, client, c.dir.name)
    page.eval("freehandLanguage('zh'); freehandPanels.openPanel('git', {tab: 'Remotes'})")
    page.wait_for("document.querySelector('.remote-alias')?.textContent === 'private'", 30)
    assert page.eval("document.querySelector('.remote-address').textContent") == str(remote)
    page.eval("document.querySelector('.remote-copy').focus()")
    review_screenshots(page, 'hg-private-path')
    click(page, '.merge-target')
    page.wait_for("document.querySelector('.targets-menu[aria-busy=false] .mainline-remote')?.textContent "
                  "=== 'private · share-remote'", 35)
    assert str(remote) in page.eval("document.querySelector('.mainline-pull').title")
    review_screenshots(page, 'hg-private-target')
    click(page, '.mainline-push')
    page.wait_for('dialog.open', 35)
    assert str(remote) in page.eval('dialog.textContent')
    click(page, 'dialog[open] .btn:not(.ink)')
    assert not sent and not page.exceptions


def hold_private_bookmarks(page):
    page.eval("""(() => {
      const fetch = window.fetch;
      window.privateFolder = name => [...document.querySelectorAll('.branch-list .ref-bookmark')]
        .find(el => el.textContent === name)?.closest('button').title;
      window.privateReads = window.mainReads = 0;
      window.fetch = async (url, ...args) => {
        const params = new URL(url, location.href).searchParams;
        if (params.get('picker') === 'hg-mainline-bookmarks') {
          const n = ++window.privateReads;
          if (window.failPrivate) throw new Error('temporary failure');
          const response = await fetch(url, ...args);
          if (n === 1) await new Promise(resolve => window.releasePrivate = resolve);
          return response;
        }
        const response = await fetch(url, ...args);
        if (params.has('candidates')) window.mainReads++;
        return response;
      };
    })()""")
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged] .ref-bookmark')", 40)
    click(page, '.merge-target')
    page.wait_for('!!window.releasePrivate', 30)
    click(page, '.merge-target')
    page.wait_for("!document.querySelector('.targets-menu')")


def test_hg_private_bookmark_reopen_only_reuses_inflight_read(client, repo, task, chrome_page):
    page, (c, _) = chrome_page, task
    start(page, client, c.dir.name)
    hold_private_bookmarks(page)
    click(page, '.merge-target')
    page.wait_for('mainReads === 2', 30)
    page.eval('releasePrivate()')
    ready = "!!document.querySelector('.targets-menu[aria-busy=false] .ref-refresh:enabled')"
    page.wait_for(ready, 30)
    assert page.eval('privateReads') == 1
    assert page.eval("privateFolder('topic')") == str(c.cwd)
    targets.hg(c.cwd, 'bookmark', '-i', 'after-refresh')
    click(page, '.targets-menu .ref-refresh')
    page.wait_for(ready + " && !!privateFolder('after-refresh')", 35)
    assert page.eval('privateReads') == 2
    click(page, '.merge-target')
    page.eval('window.failPrivate = true')
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.targets-retry')", 30)
    page.eval('window.failPrivate = false')
    click(page, '.targets-retry')
    page.wait_for(ready, 30)
    assert page.eval('privateReads') == 4 and page.eval("privateFolder('topic')") == str(c.cwd)
    assert not page.exceptions


def test_hg_private_bookmark_read_does_not_follow_a_checkout_switch(client, repo, task, chrome_page):
    from browser_ui import save_worktrees

    page, (c, _) = chrome_page, task
    save_worktrees(client)
    start(page, client, c.dir.name)
    hold_private_bookmarks(page)
    share_dir = c.cwd
    targets.hg(share_dir, 'bookmark', '-i', 'after-switch')
    click(page, '.chip.worktree')
    page.wait_for("!!document.querySelector('.worktrees-menu .other-tree')", 30)
    click(page, '.worktrees-menu .other-tree')
    page.wait_for('dialog.open')
    click(page, 'dialog .ink')
    page.wait_for("document.querySelector('.chip.branch .ref-bookmark')?.textContent === 'stable'", 35)
    assert c.cwd == repo
    click(page, '.merge-target')
    page.wait_for("!!privateFolder('after-switch')", 35)
    page.eval('releasePrivate()')
    assert page.eval('privateReads') == 2
    assert page.eval("privateFolder('after-switch')") == str(share_dir)
    assert not page.exceptions
