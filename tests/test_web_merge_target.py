"""Target selection does not switch the source branch or consume the draft."""
import threading

import pytest

from browser_ui import click, key, review_screenshots
from freehand import conversation_branch
from freehand.extensions.history import history
import test_web_e2e as e2e
import test_workbench as wb
import test_merge_target as targets
from test_conversation_tree import saved
from test_merge_target import commit
from test_web_workbench import start
from test_workspace_context import model as responses

model = responses

client = wb.client
checkout = targets.checkout
chrome_page = e2e.chrome_page


def check_arrows(page, forward, reverse):
    assert page.eval("""(() => {
      const target = document.querySelector('.merge-target');
      const arrows = [...document.querySelectorAll('.quick-merge .mainline-icon svg')];
      if (target.title !== target.getAttribute('aria-label')) return [];
      return arrows.map(a => [a.firstChild.getAttribute('d'), getComputedStyle(a).stroke,
                              Number(getComputedStyle(a).opacity)]);
    })()""") == page.eval(f"""(() => {{
      const color = key => {{
        const probe = document.createElement('span');
        probe.style.color = `var(--${{key}})`;
        document.body.append(probe);
        const result = getComputedStyle(probe).color;
        probe.remove();
        return result;
      }};
      const expected = (icon, status) => {{
        const active = icon === ICONS.fromMain ? 'accent' : 'ink';
        return [icon, color(status === 'pending' ? active : 'muted'), status === 'included' ? .2 : 1];
      }};
      return [expected(ICONS.toMain, '{forward}'), expected(ICONS.fromMain, '{reverse}')];
    }})()""")


@pytest.mark.parametrize('stale', [False, True])
def test_merge_pauses_sending_only_in_originating_chat(client, checkout, chrome_page, stale):
    c, sent = checkout
    other = saved(client.hub.cwd, 'Other conversation', 1)
    commit(client.hub.cwd, 'main change')
    page = chrome_page
    start(page, client, c.dir.name)
    page.wait_for("!!document.querySelector('.quick-merge:enabled')")
    page.eval("freehandLanguage('zh')")
    page.eval("""(() => {
      const request = api;
      api = async (url, ...args) => {
        if (url.endsWith('/merge-target') && !window.finishMerge) {
          await new Promise(resolve => window.finishMerge = resolve);
        }
        return request(url, ...args);
      };
    })()""")
    click(page, '.quick-merge')
    page.wait_for('!!window.finishMerge')
    click(page, '#input')
    page.call('Input.insertText', {'text': '合并后继续检查'})
    assert page.eval("$('send').disabled && $('send').title.includes('正在合并') && !$('attach').disabled")
    tip = "$('toasts').textContent === '正在合并，请等待合并完成后再发送。'"
    assert page.eval("!$('toasts').childElementCount")
    if not stale:
        x, y = page.eval("(() => { const r = $('send').getBoundingClientRect(); "
                         "return [r.x + r.width / 2, r.y + r.height / 2]; })()")
        for kind in ('mousePressed', 'mouseReleased'):
            page.call('Input.dispatchMouseEvent', {'type': kind, 'x': x, 'y': y, 'button': 'left', 'clickCount': 1})
        assert page.eval(tip)
        click(page, '#input')
    for modifier in (0, 2, 4):
        key(page, 'Enter', modifier)
        assert page.eval(tip)
    assert page.eval("$('input').value === '合并后继续检查' && $('send').disabled")
    if not stale:
        review_screenshots(page, 'merge-send-disabled')
        assert page.eval("""(() => {
          const tip = $('toasts').getBoundingClientRect(), dock = $('dock').getBoundingClientRect();
          return tip.bottom <= dock.top;
        })()""")
        page.wait_for("!$('toasts').childElementCount")
    page.eval(f"openSession('{other.name}')")
    page.wait_for(f"view.session === '{other.name}' && !$('send').disabled")
    assert page.eval("!$('toasts').childElementCount")
    page.eval(f"openSession('{c.dir.name}')")
    page.wait_for(f"view.session === '{c.dir.name}' && $('send').disabled")
    if stale:
        commit(client.hub.cwd, 'main advanced')
    page.eval('finishMerge()')
    page.wait_for("!$('send').disabled")
    if stale:
        page.wait_for("$('notice').textContent.includes('分支已变化')")
        click(page, '.merge-target')
        page.wait_for("!!document.querySelector('.merge-from-main:enabled')")
        click(page, '.merge-from-main')
        page.wait_for("!!document.querySelector('.merge-success') && !$('send').disabled")
        review_screenshots(page, 'merge-retried')
        assert page.eval("$('notice').hidden")
    else:
        page.wait_for("!!document.querySelector('.merge-success')")
        review_screenshots(page, 'merge-send-restored')
    assert page.eval("$('input').value") == '合并后继续检查'
    assert not sent and not page.exceptions


def test_blocked_quick_merge_shows_reason_without_handoff(client, checkout, chrome_page):
    c, sent = checkout
    commit(client.hub.cwd, 'main work')
    (c.cwd / 'a.txt').write_text('local work')
    page = chrome_page
    start(page, client, c.dir.name)
    page.eval("freehandLanguage('zh')")
    page.wait_for("!!document.querySelector('.quick-merge:enabled')")
    click(page, '.quick-merge')
    page.wait_for("$('toasts').textContent.includes('当前工作树存在未提交的修改')")
    assert page.eval("!$('send').disabled")
    review_screenshots(page, 'git-merge-blocked')
    assert not sent and not c.agent.items and (c.cwd / 'a.txt').read_text() == 'local work'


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
    }).map(b => b.className)""") == ['chip branch', 'chip quick-merge']
    check_arrows(page, 'pending', 'included')
    assert page.eval("document.querySelector('.quick-merge').disabled")
    assert page.eval("document.querySelector('.merge-target').title.split('\\n').slice(1)") == [
        '→ 主线尚未包含当前分支', '← 当前分支已包含主线']
    review_screenshots(page, 'checkout-dividers')
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.targets-menu[aria-busy=false] .merge-now:enabled')")
    assert page.eval("document.querySelectorAll('.merge-footer input[type=checkbox]').length") == 1
    assert page.eval("document.querySelector('.ai-merge-option input').checked") is False
    assert page.eval("[...document.querySelectorAll('.merge-actions button')].map(b => b.textContent)") == [
        'feature/login → main', 'feature/login ← main']
    assert page.eval("""(() => {
        const top = document.querySelector('.merge-now').getBoundingClientRect();
        const bottom = document.querySelector('.merge-from-main').getBoundingClientRect();
        return top.bottom < bottom.top && top.left === bottom.left && top.right === bottom.right;
    })()""")
    assert page.eval("[...document.querySelectorAll('.merge-footer .sub')].every(n => !n.textContent.includes('→'))")
    assert not page.eval("document.querySelector('.mainline-gap, .merge-from-main[data-count]')")
    assert page.eval("document.querySelector('.merge-now').dataset.count") == '1'
    rows = page.eval("[...document.querySelectorAll('.targets-menu [role=menuitem]')].map(b => b.title)")
    assert rows[0] == '无主线' and 'main' not in rows
    assert page.eval("document.querySelector('.targets-menu .checkout-current .ref-name').textContent") == 'main'
    review_screenshots(page, 'merge-target')
    page.call('Input.insertText', {'text': 'RELE'})
    assert page.eval("document.querySelector('.targets-menu .branch-list').textContent") == 'release'
    click(page, '.targets-menu .branch-list button')
    page.wait_for("document.querySelector('.merge-target').textContent === 'release'")
    assert page.eval("document.querySelector('.chip.branch').textContent") == 'feature/login'
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.merge-now:enabled')")
    assert page.eval("document.querySelector('.merge-now').title") == 'feature/login → release（1 个提交）'
    review_screenshots(page, 'merge-release')
    assert page.eval("document.querySelector('.merge-actions button:first-child.merge-now').textContent") == (
        'feature/login → release')
    assert page.eval("document.querySelector('.merge-from-main').textContent") == 'feature/login ← release'
    click(page, '.merge-now')
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged]')")
    assert not sent
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.merge-now:disabled')")
    assert page.eval("document.querySelectorAll('.merge-footer input[type=checkbox]').length") == 1
    assert page.eval("document.querySelector('.ai-merge-option input').checked") is False
    assert wb.git(c.cwd, 'rev-parse', 'HEAD') == wb.git(c.cwd, 'rev-parse', 'release')
    assert page.eval("document.querySelector('.merge-now').textContent") == 'feature/login → release'
    assert page.eval("document.querySelector('.merge-from-main').textContent") == 'feature/login ← release'
    assert page.eval("[...document.querySelectorAll('.merge-footer .sub')].every(n => !n.textContent.includes('→'))")
    page.wait_for("!!document.querySelector('.targets-menu button[title=main]')")
    review_screenshots(page, 'merge-success')
    click(page, '.targets-menu button[title=main]')
    page.wait_for("document.querySelector('.merge-target').textContent === 'main'")
    commit(client.hub.cwd, 'different')
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.targets-menu[aria-busy=false] .merge-now:enabled')")
    click(page, '.merge-now')
    page.wait_for("!!document.querySelector('.merge-target:enabled[data-status=pending]')")
    assert len(sent) == 1 and page.eval("$('input').value") == '保留这份草稿'
    assert page.eval("[...document.querySelectorAll('.merge-success')].map(n => n.textContent)") == [
        '合并成功：feature/login → release']


def test_merge_integrates_main_and_records_one_success_on_original_branch(client, checkout, chrome_page):
    c, sent = checkout
    main = client.hub.cwd
    (main / 'main-only').write_text('new on main')
    wb.git(main, 'add', 'main-only')
    wb.git(main, 'commit', '-m', 'main change')
    commit(c.cwd, 'feature')
    commit(c.cwd, 'feature again')
    source = wb.git(c.cwd, 'rev-parse', 'HEAD')
    c.agent.journal('user', text='请完成登录功能。')
    c.agent.journal('assistant', text='已完成登录功能，测试通过。')
    c.agent.journal('turn_end', status='replied')
    c.mine()
    page = chrome_page
    start(page, client, c.dir.name)
    page.wait_for("!!document.querySelector('.merge-target[data-status=pending]')")
    page.eval("freehandLanguage('zh')")
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.merge-now[data-count]')")
    assert page.eval("!document.querySelector('.merge-from-main').disabled")
    check_arrows(page, 'pending', 'pending')
    page.eval("keep('freehand.appearance', {...recall('freehand.appearance', {}), language:'zh'})")
    page.eval("freehandLanguage('zh')")
    assert page.eval("[...document.querySelectorAll('.merge-actions button')].map(b => b.dataset.count)") == ['2', '1']
    assert page.eval("[...document.querySelectorAll('.mainline-gap')].map(e => e.textContent)") == ['1']
    assert page.eval("getComputedStyle(document.querySelector('.merge-now'), '::after').content") == '"2"'
    assert not page.eval("!!document.querySelector('.merge-actions button > svg')")
    review_screenshots(page, 'both-directions')
    click(page, '.merge-now')
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged]')")
    check_arrows(page, 'included', 'included')
    assert page.eval("document.querySelector('.quick-merge').disabled")
    assert wb.git(c.cwd, 'rev-parse', 'HEAD^1') == source
    notes = "[...document.querySelectorAll('.merge-success')].map(n => n.textContent)"
    expected = ['合并成功：feature/login → main']
    page.wait_for(f"{notes}.length === 1")
    assert page.eval(notes) == expected
    assert page.eval("!$('toasts').childElementCount")
    review_screenshots(page, 'arrows-synced')
    assert (c.cwd / 'main-only').read_text() == 'new on main'
    assert wb.git(c.cwd, 'rev-parse', 'HEAD') == wb.git(main, 'rev-parse', 'HEAD') and not sent
    assert page.eval("document.querySelector('.chip.branch').textContent") == 'feature/login'
    page.wait_for('freehandStorage.flush()')
    page.call('Page.reload')
    page.wait_for("performance.getEntriesByType('navigation')[0].type === 'reload'")
    page.wait_for(f"{notes}.length === 1")
    assert page.eval(notes) == expected
    review_screenshots(page, 'merge-chat')


def test_merge_during_watch_does_not_replay_the_loaded_reply(client, checkout, chrome_page, monkeypatch):
    c, sent = checkout
    commit(client.hub.cwd, 'new on main')
    c.agent.journal('user', text='Long reply')
    for i in range(165):
        c.agent.journal('assistant', text=f'Paragraph {i}')
    c.mine()
    page = chrome_page
    start(page, client, c.dir.name)
    page.wait_for("!!document.querySelector('.quick-merge:enabled') && view.stream?.readyState === 1")
    page.eval('log.scrollTop = 0')
    page.wait_for("log.querySelectorAll('.say').length === 160 && !view.stuck")
    page.eval("""window.held = log.querySelectorAll('.say')[80];
        window.y = held.getBoundingClientRect().top;
        getSelection().selectAllChildren(held.querySelector('p')); true""")
    # Let the watch thread see this process's write before record_merge marks it as its own.
    observed, checked = threading.Event(), threading.Event()
    size, mine = c._journal_size, c.mine
    events = []
    c.listeners.append(lambda ev: events.append(ev['type']))

    def watch_size():
        value = size()
        if threading.current_thread().name == 'freehand-watch':
            if value != c.journal_size:
                observed.set()
            elif observed.is_set():
                checked.set()
        return value

    def mark_own():
        assert observed.wait(5)
        mine()

    monkeypatch.setattr(c, '_journal_size', watch_size)
    monkeypatch.setattr(c, 'mine', mark_own)
    click(page, '.quick-merge')
    assert checked.wait(7)
    page.wait_for("!!log.querySelector('.merge-success')")
    assert not sent and events.count('merge_success') == 1 and 'external' not in events
    assert sum(e['type'] == 'merge_success' for e in history(c.dir)) == 1
    assert page.eval("log.querySelectorAll('.merge-success').length === 1")
    assert page.eval("log.querySelectorAll('.say').length === 160")
    assert page.eval("held.isConnected && Math.abs(held.getBoundingClientRect().top - y) < 2 && !view.stuck")
    assert page.eval("getSelection().toString()") == 'Paragraph 85'
    # A genuine write immediately afterwards must still come through, without replaying the receipt.
    c.agent.journal('assistant', text='Paragraph 164')
    page.wait_for("[...log.querySelectorAll('.say')].filter(n => n.dataset.raw === 'Paragraph 164').length === 2",
                  timeout=4)
    assert page.eval("log.querySelectorAll('.merge-success').length === 1 && held.isConnected")
    assert page.eval("getSelection().toString() === 'Paragraph 85' && "
                     "Math.abs(held.getBoundingClientRect().top - y) < 2")


def test_quick_merge_only_when_main_has_incoming_commits(client, checkout, chrome_page):
    c, sent = checkout
    main = client.hub.cwd
    commit(main, 'main change')
    head = wb.git(main, 'rev-parse', 'HEAD')
    page = chrome_page
    start(page, client, c.dir.name)
    page.eval("freehandLanguage('zh')")
    page.wait_for("!!document.querySelector('.quick-merge:enabled .mainline-gap')")
    assert page.eval("document.querySelector('.quick-merge').title") == '将 main 合入 feature/login（落后主线 1 个提交）'
    assert page.eval("!!document.querySelector('.branch + .quick-merge + .merge-target')")
    check_arrows(page, 'included', 'pending')
    assert page.eval("document.querySelectorAll('#checkout-bar .mainline-icon').length === 1")
    assert page.eval("document.querySelector('.mainline-gap').textContent") == '1'
    review_screenshots(page, 'quick-merge')
    page.set_viewport(320, 720)
    assert page.eval("$('composer-tools').scrollWidth <= $('composer-tools').clientWidth")
    click(page, '.merge-target > .i')
    page.wait_for("!!document.querySelector('.merge-from-main:enabled')")
    click(page, '.merge-target')
    click(page, '.quick-merge .mainline-icon')
    page.wait_for("document.querySelector('.merge-success') && document.querySelector('.merge-target:enabled')"
                  " && document.querySelector('.quick-merge').disabled")
    assert page.eval("document.querySelector('.merge-success').textContent") == '合并成功：main → feature/login'
    assert wb.git(main, 'rev-parse', 'HEAD') == wb.git(c.cwd, 'rev-parse', 'HEAD') == head and not sent
    page.call('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': 10, 'y': 10})
    page.set_viewport(1280, 773)
    assert page.eval("!$('toasts').childElementCount")
    assert not page.eval("!!document.querySelector('.mainline-gap')")
    review_screenshots(page, 'quick-merged')


def test_main_to_current_leaves_main_unchanged(client, checkout, chrome_page):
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
    assert page.eval("document.querySelectorAll('.merge-footer input[type=checkbox]').length") == 1
    assert page.eval("document.querySelector('.ai-merge-option input').checked") is False
    check_arrows(page, 'included', 'pending')
    assert page.eval("document.querySelector('.merge-from-main').title") == 'feature/login ← main（1 个提交）'
    review_screenshots(page, 'incoming')
    click(page, '.merge-from-main')
    page.wait_for("!!document.querySelector('.merge-target:enabled')")
    assert wb.git(main, 'rev-parse', 'HEAD') == wb.git(c.cwd, 'rev-parse', 'HEAD') == head and not sent
    assert (c.cwd / 'a.txt').read_text() == 'main change'
    assert page.eval("!$('toasts').childElementCount")
    assert page.eval("document.querySelector('.merge-success').textContent") == '合并成功：main → feature/login'
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.merge-from-main:disabled')")
    assert page.eval("document.querySelector('.merge-now').disabled")


def test_no_mainline_persists_until_reselected(client, checkout, chrome_page, tmp_path):
    c, sent = checkout
    remote = tmp_path / 'upstream.git'
    wb.git(tmp_path, 'init', '--bare', str(remote))
    wb.git(c.cwd, 'remote', 'add', 'origin', str(remote))
    wb.git(c.cwd, 'push', '-u', 'origin', 'feature/login')
    page = chrome_page
    start(page, client, c.dir.name)
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged]')")
    page.eval("freehandLanguage('zh')")
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.merge-actions')")
    click(page, '.targets-menu .branch-list button.no-mainline')
    page.wait_for("document.querySelector('.merge-target').textContent === '无主线'")
    assert targets.status(client, c)['target'] == ''
    assert page.eval("document.querySelector('.quick-merge').disabled")
    click(page, '.merge-target')
    page.wait_for("document.querySelector('.targets-menu[aria-busy=false] .ref-heading')?.textContent === '无主线'")
    page.wait_for("!!document.querySelector('.mainline-pull:enabled')")
    assert page.eval("[...document.querySelectorAll('.merge-actions button')].map(b => b.textContent)") == [
        'feature/login → origin/feature/login', 'feature/login ← origin/feature/login']
    assert not page.eval("document.querySelector('.merge-now, .merge-from-main, .ai-merge-option, .mainline-gap, "
                         ".merge-target[data-status=merged]')")
    assert not page.eval("document.querySelector('.no-mainline, .checkout-current .checkout-tools')")
    check_arrows(page, 'unknown', 'unknown')
    assert page.eval("""[...document.querySelectorAll('.merge-actions button')].every(b => {
      const svg = b.querySelector(':scope > svg.i');
      const remote = svg.nextElementSibling;
      b.style.maxWidth = '150px';
      const visible = remote.scrollWidth > remote.clientWidth && svg.getBoundingClientRect().width === 14;
      b.style.maxWidth = '';
      return visible && remote.textContent === 'origin/feature/login' && svg.getAttribute('aria-hidden') === 'true'
        && svg.querySelector('path').getAttribute('d') === ICONS.cloud
        && getComputedStyle(svg).color === getComputedStyle(b).color;
    })""")
    review_screenshots(page, 'no-mainline')
    click(page, '.mainline-pull')
    page.wait_for("log.querySelector('.remote-result.ok')?.textContent === "
                  "'无需拉取：feature/login ← origin/feature/login（0 个提交）'")
    assert page.eval("!dialog.open && !document.querySelector('.targets-menu')")
    assert targets.status(client, c)['noMainline']
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.targets-menu button[title=release]')")
    click(page, '.targets-menu button[title=release]')
    page.wait_for("document.querySelector('.merge-target').textContent === 'release'")
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.merge-actions')")
    assert page.eval("document.querySelector('.merge-now').textContent") == 'feature/login → release'
    assert not page.eval("!!document.querySelector('.mainline-push, .mainline-pull')")
    assert not sent


def test_tree_shows_only_pending_merges_into_main(client, checkout, chrome_page):
    c, _ = checkout
    (c.dir / 'messages.json').write_text('[{"time": 2}]')
    other = saved(client.hub.cwd, 'Other conversation', 1)
    commit(c.cwd, 'new change')
    page = chrome_page
    start(page, client, c.dir.name)
    page.wait_for("!!document.querySelector('.merge-target[data-status=pending]')")
    queries = "performance.getEntriesByType('resource').filter(e => e.name.includes('picker=targets')).length"
    before = page.eval(queries)
    assert before > 0
    page.eval("$('tree-view').click()")
    mark = f'.tree-row[data-sid="{c.dir.name}"] .tree-status.mergePending'
    page.wait_for(f"!!document.querySelector('{mark}')")
    assert page.eval("document.querySelectorAll('.tree-status.mergePending').length") == 1
    arrows = f"[...document.querySelectorAll('{mark} svg')].map(a => a.dataset.included)"
    same_icon = (f"document.querySelector('{mark} .mainline-icon').isEqualNode("
                 "document.querySelector('.quick-merge .mainline-icon'))")
    assert page.eval(same_icon)
    assert page.eval(arrows) == ['false', 'true']
    assert page.eval(f"[...document.querySelectorAll('{mark} svg')].map(a => "
                     "Number(getComputedStyle(a).opacity))") == [1, .2]
    page.eval('loadOverview()')
    assert page.eval(queries) == before
    page.eval(f"openSession('{other.name}')")
    page.wait_for(f"view.session === '{other.name}' && !!document.querySelector('.tree-row.current')")
    # The old badge cached the opposite condition and must not light up on reload.
    legacy = saved(client.hub.cwd, 'Previously merged', 3)
    page.eval(f"keep('freehand.treeMerged', {{'{legacy.name}': {{incoming: true}}}})")
    page.wait_for('freehandStorage.flush()')
    page.call('Page.reload')
    page.wait_for("typeof view !== 'undefined' && "
                  f"view.session === '{other.name}' && !!document.querySelector('{mark}')")
    page.wait_for("!!document.querySelector('.merge-target[data-status=\"\"]:not([hidden])')")
    page.wait_for(queries + ' >= 1')
    assert not page.eval("!!document.querySelector('.tree-row.current .mergePending')")
    assert page.eval(queries) == 1
    assert page.eval(arrows) == ['false', 'true']
    assert page.eval(f"!!document.querySelector('.tree-row[data-sid=\"{legacy.name}\"]')")
    assert page.eval(arrows.replace(c.dir.name, legacy.name)) == []
    page.eval(f"openSession('{c.dir.name}')")
    page.wait_for("!!document.querySelector('.merge-target[data-status=pending]')")
    wb.git(client.hub.cwd, 'commit', '--allow-empty', '-m', 'both sides ahead')
    click(page, '.merge-target')
    page.wait_for(f"{arrows}.join() === 'false,false'")
    assert page.eval(same_icon)
    page.wait_for("!!document.querySelector('.merge-now:enabled')")
    click(page, '.merge-now')
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged]')")
    check_arrows(page, 'included', 'included')
    assert not page.eval(f"!!document.querySelector('{mark}')")
    # Incoming changes alone are not work to merge into main.
    wb.git(client.hub.cwd, 'commit', '--allow-empty', '-m', 'main advances')
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.merge-from-main:enabled')")
    assert not page.eval(f"!!document.querySelector('{mark}')")
    click(page, '.merge-target')
    commit(c.cwd, 'another change')
    click(page, '.merge-target')
    page.wait_for(f"!!document.querySelector('{mark}')")
    page.wait_for("!!document.querySelector('.targets-menu .no-mainline')")
    click(page, '.targets-menu .no-mainline')
    page.wait_for(f"!document.querySelector('{mark}')")
    assert not page.exceptions


def test_mainline_menu_pending_reopen_filter_and_retry(client, checkout, chrome_page):
    c, _ = checkout
    page = chrome_page
    start(page, client, c.dir.name)
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged]')")
    page.eval("freehandLanguage('zh')")
    # Hold the real response rather than racing the speed of Git or the browser on the test machine.
    assert page.eval("""(() => {
      const fetch = window.fetch, chip = document.querySelector('.merge-target');
      const blocked = new Promise(resolve => window.resumeTargets = resolve);
      window.targetReads = 0;
      window.fetch = async (path, ...args) => {
        if (String(path).includes('picker=targets')) {
          window.targetReads++;
          await blocked;
          if (window.targetReads === 2) throw Error('offline');
        }
        return fetch(path, ...args);
      };
      for (let i = 0; i < 10; ++i) {
        chip.click();
        if (!!document.querySelector('.targets-menu') !== (i % 2 === 0)) return false;
      }
      chip.click();
      return window.targetReads === 1 && !!document.querySelector('.targets-menu[aria-busy=true] input')
        && !document.querySelector('.targets-menu button[title=release]')
        && document.querySelector('.merge-now:disabled')
        && document.querySelector('.targets-menu .ref-heading')?.textContent === 'main';
    })()""")
    assert not page.eval("!!document.querySelector('.merge-actions [data-count]')")
    page.call('Input.insertText', {'text': 'RELE'})
    review_screenshots(page, 'mainline-loading')
    page.eval('resumeTargets()')
    page.wait_for("!!document.querySelector('.targets-menu[aria-busy=false] .merge-now')")
    assert page.eval("document.activeElement.value === 'RELE' && targetReads === 1")
    assert page.eval("document.querySelector('.targets-menu .branch-list').textContent") == 'release'
    page.eval("document.querySelector('.merge-target').click(); document.querySelector('.merge-target').click()")
    page.wait_for("!!document.querySelector('.targets-retry')")
    assert page.eval("!!document.querySelector('.targets-menu .ai-merge-option input:enabled')")
    click(page, '.targets-retry')
    page.wait_for("!!document.querySelector('.targets-menu[aria-busy=false] .merge-now')")
    assert page.eval('targetReads') == 3 and not page.exceptions


def test_late_mainline_response_cannot_replace_selection_or_next_chat(client, checkout, chrome_page):
    c, _ = checkout
    other = saved(client.hub.cwd, 'Another checkout', 1)
    page = chrome_page
    start(page, client, c.dir.name)
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged]')")
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.targets-menu button[title=release]')")
    click(page, '.merge-target')
    page.eval("""(() => {
      const read = api;
      window.releases = [];
      api = async (url, ...args) => {
        const data = await read(url, ...args);
        if (url.includes('picker=targets') && data.branch === 'feature/login') {
          await new Promise(resolve => releases.push(resolve));
        }
        return data;
      };
    })()""")
    click(page, '.merge-target')
    page.wait_for('releases.length === 1')
    click(page, '.targets-menu button[title=release]')
    page.wait_for("document.querySelector('.merge-target').textContent === 'release'")
    page.eval('releases[0](); new Promise(done => requestAnimationFrame(() => done(true)))')
    assert page.eval("document.querySelector('.merge-target').textContent === 'release' && !view.menuFrom")
    click(page, '.merge-target')
    page.wait_for('releases.length === 2')
    page.eval(f"openSession('{other.name}')")
    page.wait_for("document.querySelector('.chip.branch').textContent === 'main'")
    click(page, '.merge-target')
    page.wait_for("document.querySelector('.targets-menu[aria-busy=false] .ref-heading')?.textContent === 'main'")
    page.eval('releases[1](); new Promise(done => requestAnimationFrame(() => done(true)))')
    assert page.eval("document.querySelector('.targets-menu .ref-heading')?.textContent === 'main'")
    page.wait_for("document.querySelector('.mainline-remote')?.textContent === 'Add remote'")
    assert not page.exceptions


def test_add_remote_opens_project_management_not_conversation(client, chrome_page):
    targets.repo(client.hub.cwd)
    page = chrome_page
    start(page, client, wb.create(client))
    page.eval("freehandLanguage('zh')")
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged]')")
    click(page, '.merge-target')
    page.wait_for("document.querySelector('.mainline-remote')?.textContent === '添加远端'")
    click(page, '.mainline-remote')
    page.wait_for("document.querySelector('[data-section=projectRemotes]')?.textContent.includes('添加远程仓库')")
    assert page.eval('!view.session') and not page.exceptions


def test_select_current_mainline_updates_branches_and_shows_push(client, checkout, chrome_page):
    page, (c, sent) = chrome_page, checkout
    commit(c.cwd, 'pending')
    page.set_viewport(1460, 900)
    start(page, client, c.dir.name)
    page.eval("freehandLanguage('zh'); freehandWorkbench.open('git', {tab:'Branches'})")
    page.wait_for("document.querySelector('.branch-mainline')?.textContent === '主线分支 · main'")
    click(page, '.branch-mainline')
    page.wait_for("document.querySelector('.targets-menu[aria-busy=false] .ref-heading')?.textContent === 'main'")
    assert page.eval("view.menuFrom === document.querySelector('.branch-mainline')")
    assert not page.eval("!!document.querySelector('.merge-actions')")
    review_screenshots(page, 'branch-mainline-git')
    page.call('Input.insertText', {'text': 'LOGIN'})
    assert page.eval("document.querySelector('.targets-menu .branch-list').textContent") == 'feature/login'
    click(page, '.targets-menu button[title="feature/login"]')
    page.wait_for("document.querySelector('.branch-mainline')?.textContent === '主线分支 · feature/login'")
    check_arrows(page, 'included', 'included')
    click(page, '.merge-target')
    page.wait_for("document.querySelector('.mainline-remote')?.textContent === '添加远端'")
    assert page.eval("document.querySelector('.merge-target').disabled === false")
    assert not page.eval("!!document.querySelector('.merge-now, .merge-from-main, .merge-footer .ai-merge-option')")
    assert not page.eval("!!document.querySelector('.mainline-push, .mainline-pull')")
    review_screenshots(page, 'same-mainline-git')
    click(page, '.no-mainline')
    page.wait_for("document.querySelector('.branch-mainline')?.textContent === '无主线'")
    target = 'preview/desktop-release-with-a-long-branch-name'
    wb.git(c.cwd, 'branch', target, 'release')
    page.eval("document.documentElement.style.setProperty('--drawer-width', '340px')")
    click(page, '.branch-mainline')
    page.wait_for("document.querySelector('.targets-menu[aria-busy=false] .ref-heading')?.textContent === '无主线'")
    assert not page.eval(f"document.querySelector('.targets-menu button[title=\"{target}\"]')")
    page.call('Input.insertText', {'text': 'preview'})
    click(page, '.targets-menu .ref-refresh')
    page.wait_for("!!document.querySelector('.targets-menu[aria-busy=false] .branch-list button')")
    assert page.eval("document.querySelector('.targets-menu input').value") == 'preview'
    click(page, f'.targets-menu button[title="{target}"]')
    page.wait_for(f"document.querySelector('.merge-target[data-status=pending]')?.textContent === '{target}'")
    assert page.eval("document.querySelector('.branch-mainline').title") == target
    assert page.eval("""(() => {
        const row = document.querySelector('.branch-mainline'), text = row.querySelector('span');
        return text.scrollWidth > text.clientWidth && row.scrollWidth === row.clientWidth;
    })()""")
    review_screenshots(page, 'branch-mainline-narrow')
    assert wb.git(c.cwd, 'branch', '--show-current').strip() == 'feature/login'
    assert targets.status(client, c)['target'] == target
    assert not sent and not page.exceptions


def test_first_paint_shows_saved_labels_before_checkout_and_without_lists(client, checkout, chrome_page):
    c, _ = checkout
    conversation_branch.save_merge(c.dir, {'target': 'release'})
    page = chrome_page
    page.call('Page.addScriptToEvaluateOnNewDocument', {'source': r"""
      const realFetch = window.fetch;
      const hold = new Promise(resolve => window.resumeSummary = resolve);
      window.coldReads = [];
      window.fetch = async (url, ...args) => {
        if (/workbench\/(scripts|git-summary|checkout-picker)[?]/.test(String(url))) {
          coldReads.push(String(url));
          await hold;
        }
        return realFetch(url, ...args);
      };
    """})
    start(page, client, c.dir.name)
    page.wait_for('coldReads.length > 0')
    assert page.eval("[...document.querySelectorAll('#checkout-bar .chip:not([hidden]) .checkout-label')]"
                     ".map(e => e.textContent)") == [c.cwd.name, 'feature/login', 'release']
    assert page.eval("coldReads.length === 1 && coldReads[0].includes('picker=targets') && "
                     "coldReads[0].includes('summary=1') && !document.querySelector('.merge-target').dataset.status")
    review_screenshots(page, 'checkout-first-paint')
    click(page, '.merge-target')
    assert page.eval("!!document.querySelector('.targets-menu .no-mainline:first-child:disabled')")
    assert page.eval("document.querySelector('.targets-menu .ref-heading')?.textContent === 'release'")
    assert page.eval("document.querySelectorAll('.merge-actions button:disabled').length === 2")
    assert page.eval("document.querySelector('.ai-merge-option input').disabled")
    click(page, '.merge-target')
    page.eval('resumeSummary()')
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged]')")
    assert not page.exceptions


def test_select_mainline_while_first_summary_is_blocked(client, checkout, chrome_page):
    c, _ = checkout
    page = chrome_page
    page.call('Page.addScriptToEvaluateOnNewDocument', {'source': """
      const raw = window.fetch;
      window.fetch = async (url, ...args) => {
        const response = await raw(url, ...args);
        if (String(url).includes('picker=targets') && String(url).includes('summary=1')) {
          await new Promise(resolve => window.resumeBadge = resolve);
        }
        return response;
      };
    """})
    start(page, client, c.dir.name)
    page.wait_for('!!window.resumeBadge')
    assert page.eval("document.querySelector('.merge-target').textContent") == 'Mainline'
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.targets-menu button[title=release]')")
    click(page, '.targets-menu button[title=release]')
    page.wait_for("document.querySelector('.merge-target').textContent === 'release'")
    page.eval('resumeBadge(); new Promise(done => requestAnimationFrame(() => done(true)))')
    assert page.eval("document.querySelector('.merge-target').textContent === 'release'")
    assert page.eval('!freehandPanels.summary().preview') and not page.exceptions


def test_ai_merge_toggle_is_saved_without_merging(client, checkout, chrome_page):
    c, sent = checkout
    commit(c.cwd, 'feature')
    page = chrome_page
    start(page, client, c.dir.name)
    page.eval("freehandLanguage('zh')")
    page.wait_for("!!document.querySelector('.merge-target[data-status=pending]')")
    click(page, '.merge-target')
    ready = "!!document.querySelector('.ai-merge-option input:enabled')"
    page.wait_for(ready)
    click(page, '.ai-merge-option')
    page.wait_for(ready + " && document.querySelector('.merge-target').title.includes('AI 自动合并已开启')")
    assert page.eval("document.querySelectorAll('.merge-target > .i').length") == 2
    assert page.eval("document.querySelector('.merge-target').title.split('AI 自动合并已开启').length") == 2
    review_screenshots(page, 'ai-merge-enabled')
    click(page, '.merge-target')
    click(page, '.merge-target')
    page.wait_for(ready)
    assert page.eval("document.querySelector('.ai-merge-option input').checked")
    click(page, '.ai-merge-option input')
    page.wait_for(ready + " && !document.querySelector('.merge-target').title.includes('AI 自动合并已开启')")
    assert not targets.status(client, c)['aiMerge']
    assert (client.hub.cwd / 'a.txt').read_text() == 'one\n' and not sent


def test_manual_refresh_preserves_filter_and_rows_on_failure(client, checkout, chrome_page):
    c, sent = checkout
    page = chrome_page
    start(page, client, c.dir.name)
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged]')")
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.targets-menu[aria-busy=false] [title=release]')")
    wb.git(c.cwd, 'branch', 'release-next')
    page.call('Input.insertText', {'text': 'release'})
    page.eval("""(() => {
      const fetch = window.fetch;
      window.fetch = (url, ...args) => {
        if (!String(url).includes('refresh=1')) return fetch(url, ...args);
        window.fetch = fetch;
        return new Promise((resolve, reject) => window.failRefresh = () => reject(Error('offline')));
      };
    })()""")
    click(page, '.ref-refresh')
    page.wait_for("!!window.failRefresh && !!document.querySelector('.ref-refresh:disabled')")
    assert page.eval("document.querySelector('.branch-list').textContent") == 'release'
    page.eval('failRefresh()')
    page.wait_for("!!document.querySelector('.targets-retry')")
    assert page.eval("document.querySelector('.branch-list').textContent") == 'release'
    click(page, '.targets-retry')
    page.wait_for("!!document.querySelector('.branch-list [title=release-next]')")
    assert page.eval("document.querySelector('.targets-menu input').value") == 'release'
    click(page, '.merge-target')
    click(page, '.chip.branch')
    page.wait_for("!!document.querySelector('.branch-list [title=release-next]')")
    assert not sent and not page.exceptions


def test_builtin_merge_menu_and_message(client, chrome_page, model):
    targets.repo(client.hub.cwd)
    c = targets.worktree_controller(client, 'feature/search')
    page = chrome_page
    page.set_viewport(1150, 700)
    start(page, client, c.dir.name)
    page.eval("freehandLanguage('zh')")
    page.wait_for("view.commands.some(c => c.name === 'merge' && c.kind === 'builtin')")
    page.wait_for("document.querySelector('.merge-target .checkout-label')?.textContent === 'main'")
    click(page, '#input')
    page.call('Input.insertText', {'text': '/mer'})
    page.wait_for("$('popup').textContent.includes('/merge')")
    review_screenshots(page, 'merge-command')
    click(page, '#popup button')
    page.call('Input.insertText', {'text': '只同步主线'})
    click(page, '#send')
    page.wait_for("log.querySelector('.you .command-chip')?.textContent === '/merge' && !view.state.busy")
    assert '只同步主线' in page.eval("log.querySelector('.you').textContent")
    assert '工作树解决冲突' not in page.eval("log.querySelector('.you').textContent")
    assert len(model.requests) == 1 and not page.exceptions


def test_push_from_mainline_requires_confirmation(client, chrome_page, tmp_path):
    root, remote = client.hub.cwd, tmp_path / 'test.git'
    targets.repo(root, remote)
    sid = wb.create(client)
    original = wb.git(remote, 'rev-parse', 'main')
    commit(root, 'one')
    commit(root, 'two')
    page = chrome_page
    start(page, client, sid)
    page.eval("freehandLanguage('zh')")
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged]')")
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.mainline-push:enabled[data-count=\"2\"]')")
    assert page.eval("document.querySelector('.mainline-push').textContent.includes('origin/main')")
    assert not page.eval("!!document.querySelector('.merge-now, .merge-from-main, .merge-footer .ai-merge-option')")
    review_screenshots(page, 'push-git')
    click(page, '.mainline-push')
    page.wait_for("!!document.querySelector('dialog[open] .ink')")
    assert page.eval("dialog.textContent.includes('origin/main') && dialog.textContent.includes('2 个提交')")
    review_screenshots(page, 'push-confirm')
    click(page, 'dialog[open] .btn:not(.ink)')
    assert wb.git(remote, 'rev-parse', 'main') == original
    assert not history(client.hub.controller(sid).dir)
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.mainline-push:enabled')")
    click(page, '.mainline-push')
    page.wait_for("!!document.querySelector('dialog[open] .ink')")
    click(page, 'dialog[open] .ink')
    page.wait_for("!!document.querySelector('.merge-target:enabled')")
    assert wb.git(remote, 'rev-parse', 'main') == wb.git(root, 'rev-parse', 'HEAD')
    notes = "[...log.querySelectorAll('.remote-result.ok')].map(n => n.textContent)"
    expected = ['推送成功：main → origin/main（2 个提交）']
    page.wait_for(f"{notes}.length === 1")
    assert page.eval(notes) == expected
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.mainline-push:enabled')")
    click(page, '.mainline-push')
    expected.append('无需推送：main → origin/main（0 个提交）')
    page.wait_for(f"{notes}.length === 2")
    assert page.eval(notes) == expected
    assert page.eval("!dialog.open && !document.querySelector('.targets-menu')") and not page.exceptions
    page.eval("keep('freehand.appearance', {...recall('freehand.appearance', {}), language:'zh'})")
    page.wait_for('freehandStorage.flush()')
    page.call('Page.reload')
    page.wait_for("performance.getEntriesByType('navigation')[0].type === 'reload'")
    page.wait_for(f"{notes}.length === 2")
    assert page.eval(notes) == expected
    review_screenshots(page, 'push-reopened')


@pytest.mark.parametrize('action, scenario', [('push', 'confirm'), ('pull', 'confirm'), ('push', 'dialog'),
                                              ('push', 'unchanged'), ('pull', 'unchanged')])
def test_remote_preview_outlives_menu(client, chrome_page, tmp_path, action, scenario):
    changed = scenario != 'unchanged'
    root, remote, page = client.hub.cwd, tmp_path / 'test.git', chrome_page
    targets.repo(root, remote)
    if changed and action == 'push':
        commit(root, 'local change')
    if changed and action == 'pull':
        wb.git(tmp_path, 'clone', str(remote), 'peer')
        commit(tmp_path / 'peer', 'remote change')
        wb.git(tmp_path / 'peer', 'push', 'origin', 'main')
    sid = wb.create(client)
    other = saved(root, '另一个对话', 1).name
    start(page, client, sid)
    page.eval("freehandLanguage('zh')")
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged]')")
    page.eval("""(() => {
      const request = api;
      window.transfers = [];
      api = async (url, body, signal) => {
        if (url.endsWith('/merge-target')) {
          if (body.action.endsWith('-preview')) await new Promise(resolve => window.releasePreview = resolve);
          if (['pull', 'push'].includes(body.action)) transfers.push([body.action, body.session]);
        }
        return request(url, body, signal);
      };
    })()""")
    click(page, '.merge-target')
    page.wait_for(f"!!document.querySelector('.mainline-{action}:enabled')")
    click(page, f'.mainline-{action}')
    page.wait_for('!!window.releasePreview')
    assert page.eval("!document.querySelector('.targets-menu') && !dialog.open && "
                     "document.querySelector('.merge-target:disabled')?.textContent === '正在检查连接…'")
    if scenario == 'dialog':
        page.eval("void confirmDialog('保留此对话框', '', '确定')")
    else:
        if scenario == 'confirm' and action == 'push':
            review_screenshots(page, 'checking-remote')
        page.eval(f"openSession('{other}')")
        page.wait_for(f"view.session === '{other}' && !!document.querySelector('.merge-target:enabled')")
    page.eval('releasePreview()')
    label = '推送' if action == 'push' else '拉取'
    feedback = '等待你的回答' if changed else f'无需{label}'
    page.wait_for(f"$('toasts').textContent.includes('{feedback}')")
    assert page.eval("!transfers.length && !log.querySelector('.remote-result')")
    if scenario == 'dialog':
        assert page.eval("dialog.open && dialog.textContent.includes('保留此对话框')")
        click(page, 'dialog[open] .btn:not(.ink)')
    else:
        assert not page.eval('dialog.open')
        if changed:
            review_screenshots(page, f'{action}-awaiting')
            click(page, '.toast button')
    if changed:
        page.wait_for(f"view.session === '{sid}' && dialog.open && dialog.textContent.includes('origin/main')")
        assert not page.eval('transfers.length')
        click(page, 'dialog[open] .ink')
    else:
        page.eval(f"openSession('{sid}')")
    page.wait_for(f"view.session === '{sid}' && !!log.querySelector('.remote-result.ok')")
    assert page.eval('transfers') == ([[action, sid]] if changed else [])
    assert page.eval("log.querySelectorAll('.remote-result').length === 1 && !dialog.open")
    if not changed:
        assert not client.hub.controller(sid).agent.items
        assert '0 个提交' in page.eval("log.querySelector('.remote-result').textContent")
        review_screenshots(page, f'{action}-unchanged')
    assert not page.exceptions


@pytest.mark.parametrize('action, outcome', [('push', 'ok'), ('pull', 'ok'), ('pull', 'handoff'), ('push', 'stale')])
def test_remote_transfer_follows_original_chat(client, chrome_page, tmp_path, monkeypatch, action, outcome):
    root, remote, page = client.hub.cwd, tmp_path / 'test.git', chrome_page
    targets.repo(root, remote)
    if action == 'pull':
        wb.git(tmp_path, 'clone', str(remote), 'peer')
        commit(tmp_path / 'peer', 'remote change')
        wb.git(tmp_path / 'peer', 'push', 'origin', 'main')
        wb.git(root, 'fetch', 'origin')
    if action == 'push' or outcome == 'handoff':
        commit(root, 'local change')
    sid = wb.create(client)
    other = saved(root, '另一个对话', 1).name
    sent = []
    monkeypatch.setattr(client.hub.controller(sid), 'send', lambda text, *, mode: sent.append(text) or 'queued')
    start(page, client, sid)
    page.eval("freehandLanguage('zh')")
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged]')")
    page.eval("""(() => {
      const request = api;
      api = async (url, body, signal) => {
        if (url.endsWith('/merge-target') && ['push', 'pull'].includes(body.action)) {
          await new Promise(resolve => window.releaseTransfer = resolve);
        }
        return request(url, body, signal);
      };
    })()""")
    click(page, '.merge-target')
    page.wait_for(f"!!document.querySelector('.mainline-{action}:enabled')")
    click(page, f'.mainline-{action}')
    page.wait_for('dialog.open')
    click(page, 'dialog[open] .ink')
    page.wait_for('!!window.releaseTransfer')
    label, route = ('推送', 'main → origin/main') if action == 'push' else ('拉取', 'main ← origin/main')
    busy = f"document.querySelector('.merge-target:disabled[aria-busy=true]')?.textContent === '{label}中…'"
    assert page.eval(busy)
    for target in (other, sid, other):
        page.eval(f"openSession('{target}')")
        page.wait_for(f"view.session === '{target}' && !!document.querySelector('.merge-target[data-status=merged]')")
        page.wait_for(busy if target == sid else "!!document.querySelector('.merge-target:enabled')")
        if target == sid and outcome == 'ok':
            review_screenshots(page, f'{action}-busy')
    if outcome == 'stale':
        commit(root, 'advanced after confirmation')
    page.eval('releaseTransfer()')
    page.wait_for(f"$('toasts').textContent.includes('{route}')")
    assert page.eval(f"view.session === '{other}' && !dialog.open && !!document.querySelector('.merge-target:enabled')")
    assert not page.eval("!!log.querySelector('.remote-result')")
    message = page.eval("$('toasts').textContent")
    if outcome == 'ok':
        receipt = f'{label}成功：{route}（1 个提交）'
        assert f'已{label} · {route}（1 个提交）' in message and not sent
        review_screenshots(page, f'{action}-complete')
        assert wb.git(root, 'rev-parse', 'HEAD') == wb.git(remote, 'rev-parse', 'main')
    elif outcome == 'handoff':
        receipt = f'拉取失败：{route} · 需要整合远端提交，已交给 AI 处理'
        assert '已排队交给原对话的 AI 处理' in message and len(sent) == 1 and '拉取' in sent[0]
        assert '已拉取' not in message
    else:
        receipt = '推送失败：分支或远端已变化，请重新确认。'
        assert '分支已变化' in message and '已推送' not in message and not sent
        assert wb.git(remote, 'show', 'main:a.txt') == 'one\n'
    page.eval(f"openSession('{sid}')")
    page.wait_for(f"view.session === '{sid}' && !!document.querySelector('.merge-target:enabled[data-status=merged]')")
    page.wait_for("!!log.querySelector('.remote-result')")
    assert page.eval("[...log.querySelectorAll('.remote-result')].map(n => n.textContent)") == [receipt]
    assert page.eval("!!log.querySelector('.remote-result.ok')") == (outcome == 'ok')
    review_screenshots(page, f'{action}-{outcome}-receipt')
    click(page, '.merge-target')
    page.wait_for(f"!!document.querySelector('.mainline-{action}:enabled')")
    if outcome == 'ok':
        assert page.eval("document.querySelector('.merge-actions [data-count]') === null")
    assert not page.exceptions


def test_remote_pull_confirms_fast_forward_and_push_divergence_queues_once(client, chrome_page, tmp_path, monkeypatch):
    root, remote = client.hub.cwd, tmp_path / 'test.git'
    targets.repo(root, remote)
    wb.git(tmp_path, 'clone', str(remote), 'peer')
    peer = tmp_path / 'peer'
    commit(peer, 'from remote')
    wb.git(peer, 'push', 'origin', 'main')
    wb.git(root, 'fetch', 'origin')
    sid = wb.create(client)
    c = client.hub.controller(sid)
    sent = []
    monkeypatch.setattr(c, 'send', lambda text, *, mode: sent.append((text, mode)) or 'queued')
    page = chrome_page
    start(page, client, sid)
    page.eval("freehandLanguage('zh')")
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged]')")
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.mainline-pull:enabled[data-count=\"1\"]')")
    assert page.eval("[...document.querySelectorAll('.merge-actions button')].map(e => e.textContent)") == [
        'main → origin/main', 'main ← origin/main']
    review_screenshots(page, 'mainline-pull')
    click(page, '.mainline-pull')
    page.wait_for("!!document.querySelector('dialog[open] .ink')")
    assert page.eval("dialog.textContent.includes('origin/main') && dialog.textContent.includes('1 个提交')")
    review_screenshots(page, 'pull-confirm')
    click(page, 'dialog[open] .btn:not(.ink)')
    assert (root / 'a.txt').read_text() == 'one\n'
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.mainline-pull:enabled')")
    click(page, '.mainline-pull')
    page.wait_for("!!document.querySelector('dialog[open] .ink')")
    click(page, 'dialog[open] .ink')
    page.wait_for("!!document.querySelector('.merge-target:enabled')")
    assert (root / 'a.txt').read_text() == 'from remote' and not sent
    commit(root, 'local work')
    commit(peer, 'remote work')
    wb.git(peer, 'push', 'origin', 'main')
    wb.git(root, 'fetch', 'origin')
    page.eval('freehandPanels.refresh()')
    click(page, '.merge-target')
    page.wait_for("document.querySelectorAll('.merge-actions [data-count]').length === 2")
    review_screenshots(page, 'remote-diverged')
    click(page, '.mainline-push')
    page.wait_for("!document.querySelector('.targets-menu') && !!document.querySelector('.merge-target:enabled')")
    assert len(sent) == 1 and sent[0][1] == 'queue' and '不要推送' in sent[0][0]
    page.wait_for("log.querySelectorAll('.remote-result').length === 2")
    assert page.eval("[...log.querySelectorAll('.remote-result')].map(n => n.textContent)") == [
        '拉取成功：main ← origin/main（1 个提交）', '推送失败：main → origin/main · 需要整合远端提交，已交给 AI 处理']
    review_screenshots(page, 'transfer-receipts')
    assert wb.git(remote, 'show', 'main:a.txt') == 'remote work'
    assert not page.eval('dialog.open') and not page.exceptions


def test_remote_row_opens_remotes_and_describes_only_the_push_repository(client, chrome_page):
    root, page = client.hub.cwd, chrome_page
    targets.repo(root)
    wb.git(root, 'remote', 'add', 'origin', 'https://code.example.org/upstream/Editor.git')
    wb.git(root, 'remote', 'add', 'fork', 'git@code.example.org:team/Editor.git')
    start(page, client, wb.create(client))
    page.eval("freehandLanguage('zh')")
    page.wait_for("!!document.querySelector('.merge-target[data-status=merged]')")
    click(page, '.merge-target')
    page.wait_for("document.querySelector('.mainline-remote')?.textContent === '请选择远端'")
    assert not page.eval("!!document.querySelector('.mainline-push, .mainline-pull')")
    review_screenshots(page, 'remote-choose')
    click(page, '.mainline-remote')
    page.wait_for("freehandPanels.gitTab() === 'Remotes' && document.querySelector('.git-content')?.textContent"
                  ".includes('fork')")
    assert not page.eval("!!document.querySelector('.targets-menu')")
    wb.git(root, 'config', 'branch.main.remote', 'origin')
    wb.git(root, 'config', 'branch.main.merge', 'refs/heads/main')
    wb.git(root, 'config', 'branch.main.pushRemote', 'fork')
    click(page, '.merge-target')
    page.wait_for("document.querySelector('.mainline-remote')?.textContent === 'fork · team/Editor'")
    assert page.eval("document.querySelectorAll('.mainline-remote').length") == 1
    assert page.eval("document.querySelector('.mainline-remote').title.includes('code.example.org/team/Editor')")
    assert page.eval("document.querySelector('.mainline-push').title.includes('code.example.org/team/Editor')")
    assert page.eval("document.querySelector('.mainline-pull').title.includes('code.example.org/upstream/Editor')")
    assert page.eval("[...document.querySelectorAll('.merge-actions button')].map(b => b.textContent)") == [
        'main → fork/main', 'main ← origin/main']
    review_screenshots(page, 'remote-split')
    click(page, '.mainline-remote')
    page.wait_for("freehandPanels.gitTab() === 'Remotes' && !document.querySelector('.targets-menu')")
    assert not page.exceptions


def test_remote_buttons_render_before_status_and_update_in_place(client, chrome_page, tmp_path):
    root, page = client.hub.cwd, chrome_page
    targets.repo(root, tmp_path / 'test.git')
    c = client.hub.controller(wb.create(client))
    conversation_branch.save_merge(c.dir, {'target': ''})
    commit(root, 'local')
    page.call('Page.addScriptToEvaluateOnNewDocument', {'source': """
      const raw = window.fetch;
      const badge = new Promise(resolve => window.resumeCheckout = resolve);
      const info = new Promise(resolve => window.resumeInfo = resolve);
      window.reads = 0;
      window.fetch = async (url, options) => {
        if (String(url).includes('picker=targets')) await badge;
        if (String(url).endsWith('/merge-target') && JSON.parse(options.body).action === 'push-info') {
          window.controls = [...document.querySelectorAll('.mainline-remotes .merge-actions button:disabled')];
          window.reads++;
          await info;
        }
        return raw(url, options);
      };
    """})
    start(page, client, c.dir.name)
    page.eval("freehandLanguage('zh')")
    page.wait_for("document.querySelector('.merge-target')?.textContent === '无主线'")
    click(page, '.merge-target')
    buttons = "[...document.querySelectorAll('.mainline-remotes .merge-actions button:disabled')]"
    assert page.eval(buttons + '.map(b => b.textContent)') == ['推送', '拉取']
    assert page.eval('reads') == 0
    page.eval('resumeCheckout()')
    page.wait_for('reads === 1 && !!document.querySelector(\'.targets-menu[aria-busy=false]\')')
    assert page.eval('controls.length') == 2
    assert page.eval(buttons + '.every(b => !b.onclick && !b.dataset.count)')
    review_screenshots(page, 'remote-loading')
    page.eval('resumeInfo()')
    page.wait_for("!!document.querySelector('.mainline-push:enabled[data-count=\"1\"]')")
    assert page.eval('controls.every(b => b.isConnected && !b.disabled) && reads === 1')
    assert page.eval('controls.map(b => b.textContent)') == ['main → origin/main', 'main ← origin/main']
    review_screenshots(page, 'remote-loaded')
    assert not page.exceptions
