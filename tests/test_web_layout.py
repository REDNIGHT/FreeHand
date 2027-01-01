"""The simplified navigation keeps project tools reachable, including in narrow windows; no model APIs."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

import test_web_e2e as e2e
import test_workbench as wb
from browser_ui import review_screenshots
from freehand import server, session
from test_web_workbench import start

chrome_page = e2e.chrome_page
client = wb.client


def menu_item(page, label):
    page.eval("[...document.querySelectorAll('.pop button')].find(b => "
              "(b.querySelector('.menu-label') || b).textContent === "
              + json.dumps(label) + ").click()")


def workspace_menu(page):
    page.eval("document.querySelector('.workspace-menu').click()")
    page.wait_for("Boolean(document.querySelector('.pop [role=menuitem]'))")


def pointer(page, x, y, kind):
    page.call("Input.dispatchMouseEvent", {"type": kind, "x": x, "y": y, "button": "left", "clickCount": 1})


def click_at(page, x, y):
    pointer(page, x, y, "mousePressed")
    pointer(page, x, y, "mouseReleased")


def click_control(page, selector):
    x, y = page.eval("(() => {const r = document.querySelector(" + json.dumps(selector)
                     + ").getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]})()")
    click_at(page, x, y)


def press_enter(page):
    page.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Enter", "code": "Enter",
                                         "windowsVirtualKeyCode": 13, "text": "\r"})
    page.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Enter", "code": "Enter",
                                         "windowsVirtualKeyCode": 13})


def assert_three_header_icons(page):
    assert page.eval("(() => {const buttons = [...document.querySelectorAll('.head-tools button')]; "
                     "const boxes = buttons.map(b => b.getBoundingClientRect()); "
                     "return buttons.length === 3 && buttons.every(b => b.checkVisibility() && !b.textContent) "
                     "&& boxes.every(b => b.width === 30 && b.height === 30 && b.top === boxes[0].top) "
                     "&& boxes[1].left - boxes[0].right === boxes[2].left - boxes[1].right "
                     "&& boxes[2].right <= innerWidth && $('title').getBoundingClientRect().right <= boxes[0].left})()")


def test_mark_unread_survives_sidebar_refresh_until_reviewed_or_opened(client, chrome_page):
    from test_no_project import record

    page = chrome_page
    sid, other = wb.create(client, True), wb.create(client, True)
    record(client.hub.controller(sid).dir, "Review notes", 1)
    record(client.hub.controller(other).dir, "Prepare slides", 2)
    start(page, client, sid)
    row = f"document.querySelector('[data-menu=\"session:{sid}\"]').closest('.row')"
    page.eval("$('more').click()")
    menu_item(page, "Mark as unread")
    page.eval("loadOverview()")
    assert page.eval(f"{row}.matches('.current.unread') && Boolean({row}.querySelector('.dot.unread'))")
    assert page.eval("document.querySelector('#inbox .badge.unread').textContent") == "1"
    page.eval("$('inbox').click()")
    page.wait_for("document.querySelector('.act-tabs .on')?.dataset.filter === 'unread' && "
                  f"document.querySelector('.act-card')?.dataset.id === {sid!r}")
    page.eval(f"{row}.querySelector('button').click(); freehandLanguage('zh')")
    assert page.eval("document.querySelector('#inbox .badge.unread').title") == "待查看：1"
    assert page.eval("[...document.querySelectorAll('.pop button')].map(b => b.textContent)") == [
        "重命名", "置顶", "归档", "导出…", "删除"]
    page.eval("closeMenus(); document.querySelector('.act-review').click()")
    assert page.eval("document.querySelector('.act-tabs .on .count').textContent") == ""
    assert page.eval("!document.querySelector('.act-card:not(.leaving)')")
    page.eval("freehandLanguage('en')")
    assert page.eval(f"!{row}.classList.contains('unread') && $('inbox').classList.contains('quiet-nav')")
    page.eval(f"document.querySelector('[data-menu=\"session:{other}\"]').closest('.row').click()")
    page.wait_for(f"view.session === {other!r}")
    order = "[...document.querySelectorAll('#conversation-list .row .name')].map(n => n.textContent)"
    assert page.eval(order) == ["Prepare slides", "Review notes"]
    page.eval(f"{row}.querySelector('button').click()")
    menu_item(page, "Mark as unread")
    assert page.eval(f"{row}.matches('.unread')")
    assert page.eval(order) == ["Prepare slides", "Review notes"]
    page.eval(f"{row}.click()")
    page.wait_for(f"view.session === {sid!r} && !{row}.matches('.unread')")
    assert page.eval("$('inbox').classList.contains('quiet-nav')")
    assert not page.exceptions


def open_review_queue(page, client, count):
    from test_no_project import record

    ids = [wb.create(client, True) for _ in range(count)]
    for i, sid in enumerate(ids):
        c = client.hub.controller(sid)
        title = f"Check report {i}"
        record(c.dir, title)
        c.agent.journal("user", text=title)
        c.agent.journal("assistant", text=f"Result for {sid}")
        c.emit({"type": "turn_end", "status": "replied"})
        c.mine()
    start(page, client, wb.create(client, True))
    page.set_viewport(1100, 800)
    page.eval(f"for (const id of {json.dumps(ids)}) unmarkSeen(id, MANUAL_UNREAD); drawSessions()")
    click_control(page, "#inbox")
    page.wait_for("document.querySelector('.act-tabs .on')?.dataset.filter === 'unread' && "
                  f"document.querySelectorAll('.act-card').length === {count}")


@pytest.mark.parametrize("count, index", [(3, 0), (16, 6)])
def test_activity_keeps_the_review_queue_beside_consecutive_conversations(client, chrome_page, count, index):
    page = chrome_page
    open_review_queue(page, client, count)
    cards = "[...document.querySelectorAll('.act-card:not(.leaving)')].map(c => c.dataset.id)"
    remaining = page.eval(cards)
    page.eval(f"document.querySelectorAll('.act-card')[{index}].scrollIntoView({{block: 'center'}})")
    position = page.eval("$('drawer-body').scrollTop")
    if index:
        assert position > 0
    for _ in range(3):
        sid = remaining.pop(index)
        click_control(page, f'.act-card[data-id="{sid}"]')
        page.wait_for(f"view.session === {sid!r} && log.textContent.includes('Result for {sid}')")
        assert page.eval("$('drawer').checkVisibility() && $('side').inert")
        assert page.eval("document.querySelector('.act-tabs .on').dataset.filter") == "unread"
        assert page.eval(cards) == remaining
        page.wait_for("!document.querySelector('.act-card.leaving')")
        assert page.eval("$('drawer-body').scrollTop") == position
    assert not page.exceptions


def test_activity_closes_when_it_covers_the_opened_conversation(client, chrome_page):
    page = chrome_page
    open_review_queue(page, client, 1)
    page.set_viewport(390, 844)
    sid = page.eval("document.querySelector('.act-card').dataset.id")
    click_control(page, ".act-card")
    page.wait_for(f"view.session === {sid!r}")
    assert page.eval("$('drawer').hidden && !view.drawer")
    assert not page.exceptions


def test_activity_does_not_keep_files_opened_while_a_conversation_loads(client, chrome_page):
    page = chrome_page
    open_review_queue(page, client, 1)
    sid = page.eval("document.querySelector('.act-card').dataset.id")
    page.eval("const readApi = api; api = async (path, ...args) => { const data = await readApi(path, ...args); "
              "if (path.endsWith('?page=recent')) await new Promise(resolve => window.releaseRead = resolve); "
              "return data; }")
    click_control(page, ".act-card")
    page.wait_for("typeof releaseRead === 'function'")
    page.eval("freehandWorkbench.open('files')")
    assert page.eval("document.querySelector('.workbench[data-section=files]').checkVisibility()")
    page.eval("api = readApi; releaseRead()")
    page.wait_for(f"view.session === {sid!r} && log.textContent.includes('Result for {sid}')")
    assert page.eval("$('drawer').hidden && !view.drawer")
    assert not page.exceptions


@pytest.mark.parametrize("width", [1100, 390])
def test_activity_cards_work_without_check_visibility(client, chrome_page, width):
    page = chrome_page
    open_review_queue(page, client, 1)
    page.set_viewport(width, 844)
    sid = page.eval("document.querySelector('.act-card').dataset.id")
    assert page.eval("delete Element.prototype.checkVisibility")
    click_control(page, ".act-card")
    page.wait_for(f"view.session === {sid!r} && log.textContent.includes('Result for {sid}')")
    assert page.eval("$('drawer').hidden") == (width == 390)
    assert not page.exceptions


def test_switching_conversations_closes_files_git_and_previews(client, chrome_page):
    page = chrome_page
    first, second = wb.create(client), wb.create(client)
    (client.hub.cwd / "notes.txt").write_text("Notes")
    start(page, client, first)
    page.set_viewport(1100, 800)
    for panel, target in (("files", second), ("git", first), ("preview", second)):
        page.eval(f"freehandWorkbench.open({panel!r})")
        assert page.eval(f"document.querySelector('.workbench[data-section={panel}]').checkVisibility()")
        assert page.eval(f"openSession({target!r})")
        assert page.eval("$('drawer').hidden && !view.drawer"), panel
    page.eval("previewFile(view.session, 'notes.txt')")
    page.wait_for("view.drawer === 'files' && $('drawer-body').textContent.includes('Notes')")
    assert page.eval(f"openSession({first!r})")
    assert page.eval("$('drawer').hidden && !view.drawer")
    assert not page.exceptions


def test_menu_triggers_toggle_with_real_pointer_and_keyboard_events(client, chrome_page):
    sid = wb.create(client)
    start(chrome_page, client, sid)
    for selector in ["#more", ".workspace-menu", "#model"]:
        for _ in range(2):
            click_control(chrome_page, selector)
            chrome_page.wait_for("Boolean(document.querySelector('.pop'))")
            click_control(chrome_page, selector)
            assert chrome_page.eval("!document.querySelector('.pop')")
            assert chrome_page.eval(f"document.querySelector({json.dumps(selector)}).getAttribute('aria-expanded')") \
                == "false"
        press_enter(chrome_page)
        chrome_page.wait_for("Boolean(document.querySelector('.pop'))")
        chrome_page.eval(f"document.querySelector({json.dumps(selector)}).focus()")
        press_enter(chrome_page)
        assert chrome_page.eval("!document.querySelector('.pop')")
    click_control(chrome_page, "#more")
    assert chrome_page.eval("[...document.querySelectorAll('.pop button')].map(b => b.textContent)") == [
        "Rename", "Pin to the top", "Mark as unread", "Archive", "More actions…", "Delete"]
    menu_item(chrome_page, "More actions…")
    assert {"Undo those changes", "Go back to an earlier message", "Look inside the model's context",
            "Copy the last reply", "Copy working directory", "Export as Markdown", "Export as a web page"} <= set(
        chrome_page.eval("[...document.querySelectorAll('.pop button')].map(b => b.textContent)"))
    click_control(chrome_page, "#more")
    assert chrome_page.eval("!document.querySelector('.pop')")
    workspace_menu(chrome_page)
    click_control(chrome_page, "#input")
    assert chrome_page.eval("!document.querySelector('.pop')")
    assert client.hub.controller(sid).agent.meta["model_calls"] == 0
    assert not chrome_page.exceptions


def test_menu_focus_is_quiet_for_pointer_and_visible_for_keyboard(client, chrome_page):
    sid = wb.create(client)
    start(chrome_page, client, sid)

    def focus_style():
        return chrome_page.eval("(() => { const s = getComputedStyle(document.activeElement); "
                                "return {outline: s.outlineStyle, color: s.outlineColor, "
                                "background: s.backgroundColor, border: s.borderTopColor} })()")

    for theme, neutral in [("light", "rgb(92, 92, 101)"), ("dark", "rgb(164, 164, 173)")]:
        chrome_page.eval(f"applyTheme({json.dumps(theme)})")
        click_control(chrome_page, "#input")
        chrome_page.call("Input.insertText", {"text": "draft"})
        for selector in ["#more", ".workspace-menu"]:
            click_control(chrome_page, selector)
            chrome_page.wait_for("document.activeElement.matches('.pop')")
            assert focus_style()["outline"] == "none"
            e2e._press(chrome_page, "ArrowDown", 40)
            assert chrome_page.eval("document.activeElement.matches('.pop [role=menuitem]:focus-visible')")
            assert focus_style()["outline"] == "none"
            assert focus_style()["background"] != "rgba(0, 0, 0, 0)"
            e2e._press(chrome_page, "Escape", 27)
            assert chrome_page.eval(f"document.activeElement === document.querySelector({json.dumps(selector)})")
            assert focus_style()["outline"] == "solid"
            assert focus_style()["color"] == neutral
            press_enter(chrome_page)
            chrome_page.wait_for("document.activeElement.matches('.pop')")
            assert focus_style()["outline"] == "none"
            click_control(chrome_page, selector)
            assert chrome_page.eval("!document.querySelector('.pop')")
            assert focus_style()["outline"] == "none"
        click_control(chrome_page, "#model")
        chrome_page.wait_for("document.activeElement.matches('.pop.models input')")
        assert focus_style()["outline"] == "none"
        assert focus_style()["border"] == neutral
        click_control(chrome_page, "#model")
        assert chrome_page.eval("!document.querySelector('.pop')")
        assert focus_style()["outline"] == "none"
    assert client.hub.controller(sid).agent.meta["model_calls"] == 0
    assert not chrome_page.exceptions


def test_panel_opens_immediately_and_ignores_closed_or_outdated_requests(client, chrome_page):
    sid = wb.create(client)
    start(chrome_page, client, sid)
    chrome_page.eval("window.changesFetch = fetch; window.changesReplies = []; "
                     "window.fetch = (url, opts) => String(url).includes('/changes') "
                     "? new Promise(resolve => changesReplies.push(resolve)) : changesFetch(url, opts); "
                     "keep('freehand.panelTab', 'changes')")
    click_control(chrome_page, ".panel-toggle")
    assert chrome_page.eval("!$('drawer').hidden && $('drawer-body').textContent === 'Loading changes…'")
    assert chrome_page.eval("document.querySelector('.panel-toggle').getAttribute('aria-pressed')") == "true"
    click_control(chrome_page, ".panel-toggle")
    chrome_page.eval("changesReplies.splice(0).forEach(done => done(new Response(JSON.stringify({files:[]}))))")
    assert chrome_page.eval("$('drawer').hidden")
    click_control(chrome_page, ".panel-toggle")
    chrome_page.eval("freehandPanels.openPanel('files')")
    chrome_page.eval("changesReplies.splice(0).forEach(done => done(new Response(JSON.stringify({files:[]}))))")
    assert chrome_page.eval("Boolean(document.querySelector('.workbench[data-section=files]'))")
    chrome_page.eval("closeDrawer(); keep('freehand.panelTab', 'changes')")
    click_control(chrome_page, ".panel-toggle")
    chrome_page.eval("changesReplies.splice(0).forEach(done => done(new Response("
                     "JSON.stringify({error:'Changes unavailable'}), {status:503})))")
    chrome_page.wait_for("$('drawer-body').textContent.includes('Changes unavailable')")
    click_control(chrome_page, "#drawer-body button")
    chrome_page.eval("changesReplies.splice(0).forEach(done => done(new Response(JSON.stringify({files:[]}))))")
    chrome_page.wait_for("$('drawer-body').textContent.includes('No file has changed')")
    chrome_page.eval("window.fetch = changesFetch; closeDrawer(); keep('freehand.panelTab', 'old-panel')")
    click_control(chrome_page, ".panel-toggle")
    assert chrome_page.eval("Boolean(document.querySelector('.workbench[data-section=files]'))")
    chrome_page.eval("clearSession(); view.cwd = null; keep('freehand.panelTab', 'changes'); "
                     "dispatchEvent(new Event('freehand-state'))")
    click_control(chrome_page, ".panel-toggle")
    assert chrome_page.eval("!$('drawer').hidden && Boolean(document.querySelector('.workbench[data-section=files]'))")
    assert chrome_page.eval("$('drawer-body').textContent.includes('Start a conversation')")
    assert client.hub.controller(sid).agent.meta["model_calls"] == 0
    assert not chrome_page.exceptions


def test_settings_dismisses_only_a_complete_backdrop_click(client, chrome_page):
    sid = wb.create(client)
    start(chrome_page, client, sid)
    chrome_page.set_viewport(1440, 900)
    chrome_page.eval("window.settingsFinished = false; "
                     "void openSettings('appearance').then(() => { settingsFinished = true })")
    chrome_page.wait_for("Boolean(document.querySelector('dialog.settings .card select'))")
    x, y = chrome_page.eval("(() => {const r = dialog.getBoundingClientRect(); return [r.left + 5, r.top + 5]})()")
    click_at(chrome_page, x, y)
    assert chrome_page.eval("dialog.open")
    pointer(chrome_page, x, y, "mousePressed")
    chrome_page.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": 4, "y": 4, "buttons": 1})
    pointer(chrome_page, 4, 4, "mouseReleased")
    assert chrome_page.eval("dialog.open")
    chrome_page.eval("void confirmDialog('Test confirmation', 'Keep settings open underneath', 'Continue')")
    chrome_page.wait_for("Boolean(document.querySelector('dialog.stacked[open]'))")
    click_at(chrome_page, 4, 4)
    assert chrome_page.eval("dialog.open && !document.querySelector('dialog.stacked')")
    click_at(chrome_page, 4, 4)
    chrome_page.wait_for("!dialog.open && settingsFinished")
    assert client.hub.controller(sid).agent.meta["model_calls"] == 0
    assert not chrome_page.exceptions


def test_header_has_three_aligned_icons_with_and_without_a_project(client, chrome_page):
    project = wb.create(client)
    conversation = wb.create(client, True)
    start(chrome_page, client, project)
    for sid in [project, conversation]:
        chrome_page.eval(f"openSession({json.dumps(sid)})")
        chrome_page.eval("setChanges({files:[{path:'example.txt'}], label:'Current turn'})")
        for width, height in [(1440, 900), (800, 700), (390, 700), (320, 620)]:
            chrome_page.set_viewport(width, height)
            assert_three_header_icons(chrome_page)
        workspace_menu(chrome_page)
        assert chrome_page.eval("document.querySelector('.overview-changes .overview-hint').textContent") == "1 file"
        menu_item(chrome_page, "Terminal")
        chrome_page.wait_for("!document.querySelector('.termdock').hidden")
        workspace_menu(chrome_page)
        menu_item(chrome_page, "Hide terminal")
        assert chrome_page.eval("document.querySelector('.termdock').hidden")
        chrome_page.set_viewport(1440, 900)
        chrome_page.eval("document.querySelector('.panel-toggle').click()")
        chrome_page.wait_for("!$('drawer').hidden")
        assert_three_header_icons(chrome_page)
        assert chrome_page.eval("document.querySelector('.panel-toggle').getAttribute('aria-pressed')") == "true"
        chrome_page.eval("document.querySelector('.panel-toggle').click(); clearSession()")
        assert_three_header_icons(chrome_page)
        assert chrome_page.eval("$('more').disabled && view.changes === null")
        if sid == project:
            chrome_page.eval("keep('freehand.panelTab', 'changes'); document.querySelector('.panel-toggle').click()")
            chrome_page.wait_for("Boolean(document.querySelector('.workbench[data-section=files]'))")
            chrome_page.eval("closeDrawer()")
    assert not chrome_page.exceptions


def test_projects_toggle_and_add_button_are_separate_keyboard_controls(client, chrome_page):
    page = chrome_page
    start(page, client, wb.create(client))
    page.set_viewport(1440, 900)
    assert page.eval("!$('add-project').parentElement.closest('button, [role=button]')")
    page.eval("document.querySelector('#projects .side-head [aria-expanded]').focus()")
    press_enter(page)
    assert page.eval("$('projects').classList.contains('folded') && document.activeElement.ariaExpanded === 'false'")
    e2e._press(page, " ", 32)
    assert page.eval("!$('projects').classList.contains('folded') && document.activeElement.ariaExpanded === 'true'")
    for name in ("list-view", "tree-view", "workflow-view", "add-project"):
        e2e._press(page, "Tab", 9)
        assert page.eval("document.activeElement.id") == name


def test_sidebar_section_titles_and_add_buttons_share_alignment(client, chrome_page):
    sid = wb.create(client)
    start(chrome_page, client, sid)
    chrome_page.set_viewport(1440, 900)
    chrome_page.eval("$('input').focus()")
    assert chrome_page.eval("$('conversations').hidden")              # no heading over an empty list
    chrome_page.eval("const now = Date.now() / 1000; view.overview.no_project = {...view.overview.no_project, "
                     "sessions: [{id: 'loose', title: 'A loose one', updated: now, asked: now}], count: 1}; "
                     "drawSessions()")
    assert not chrome_page.eval("$('conversations').hidden")
    for language in ["en", "zh"]:
        chrome_page.eval(f"freehandLanguage({json.dumps(language)})")
        assert chrome_page.eval("(() => {const titles = [...document.querySelectorAll("
                                "'section:not([hidden]) > .side-head h2')]"
                                ".map(e => e.getBoundingClientRect()); "
                                "const add = [$('new-conversation'), $('add-project')]; "
                                "const boxes = add.map(e => e.getBoundingClientRect()); "
                                "return titles[0].left === titles[1].left && boxes[0].right === boxes[1].right "
                                "&& boxes.every((b,i) => Math.abs(b.top + b.height/2 "
                                "- titles[i].top - titles[i].height/2) < 1) "
                                "&& add.every(e => e.checkVisibility({checkOpacity:true}))})()")
    x, y = chrome_page.eval("(() => {const r = $('conversations-heading').getBoundingClientRect(); "
                            "return [r.x + r.width / 2, r.y + r.height / 2]})()")
    chrome_page.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
    assert chrome_page.eval("document.querySelectorAll('#conversations .side-tools button').length") == 1
    assert chrome_page.eval("!$('search') && !$('conversations-menu')")
    chrome_page.eval("$('new-conversation').click()")
    chrome_page.wait_for("view.session === null && view.cwd === null")
    assert not chrome_page.exceptions


def assert_sidebar_controls(page, tree):
    assert page.eval("""(() => {
      const nav = document.querySelector('.primary-nav'), bounds = nav.getBoundingClientRect();
      const logo = [...document.querySelectorAll('.brand .logo img')].find(i => i.offsetWidth).getBoundingClientRect();
      const hide = $('hide-side').getBoundingClientRect(), side = $('side').getBoundingClientRect();
      const buttons = [...nav.querySelectorAll('button')], boxes = buttons.map(b => b.getBoundingClientRect());
      const icons = buttons.map(b => b.querySelector('svg.i'));
      const centers = icons.map(i => { const r = i.getBoundingClientRect(); return r.left + r.width / 2; });
      return buttons.map(b => b.id).join() === 'settings,quick,inbox,new,hide-side'
        && !nav.innerText.trim() && find.parentNode.hidden
        && logo.width === Math.min(94, document.querySelector(".brand .logo").clientWidth)
        && logo.width >= 60 && logo.left >= side.left && logo.right <= bounds.left
        && bounds.right === hide.right && side.right - hide.right <= 10 && nav.scrollWidth <= nav.clientWidth
        && [logo, hide].every(r => Math.abs(r.top + r.height / 2 - bounds.top - bounds.height / 2) < 1)
        && $('hide-side').contains(document.elementFromPoint(hide.left + hide.width / 2, hide.top + hide.height / 2))
        && boxes.every((b, i) => b.width >= (side.width >= 264 ? 30 : 25) && b.height >= 36 && b.top === boxes[0].top
          && b.left >= (i ? boxes[i-1].right : bounds.left) && b.right <= bounds.right
          && icons[i].checkVisibility({checkOpacity: true, checkVisibilityCSS: true})
          && Math.abs(centers[i] - b.left - b.width / 2) < 1
          && (!i || Math.abs(centers[i] - centers[i-1] - (centers[1] - centers[0])) < 1));
    })()""")
    assert page.eval("""(() => {
      const add = $(view.tree ? 'tree-add' : 'add-project'), head = add.closest('.side-head');
      const bounds = head.getBoundingClientRect(), title = head.querySelector('h2').getBoundingClientRect();
      const buttons = [...head.querySelectorAll('.side-tools button')];
      const boxes = buttons.map(b => b.getBoundingClientRect());
      const views = head.querySelector('.session-views');
      return document.querySelectorAll('.session-views').length === 1 && !head.closest('.folded')
        && buttons.map(b => b.id).join() === 'list-view,tree-view,workflow-view,' + add.id
        && getComputedStyle(views).backgroundColor === 'rgba(0, 0, 0, 0)'
        && buttons.every(b => getComputedStyle(b).boxShadow === 'none')
        && bounds.height === 35 && Math.abs(title.top + title.bottom - bounds.top - bounds.bottom) < 1
        && title.width > 0 && title.right <= boxes[0].left && boxes[3].right <= bounds.right
        && bounds.right - boxes[3].right < 8 && bounds.right <= $('side').getBoundingClientRect().right
        && boxes.every((b, i) => buttons[i].offsetWidth === 34 && buttons[i].offsetHeight === 34
          && buttons[i].querySelector('svg.i').getBoundingClientRect().width === 20
          && Math.abs(b.top + b.bottom - bounds.top - bounds.bottom) < 1
          && (!i || (b.left >= boxes[i-1].right && b.left - boxes[i-1].right <= 8))
          && buttons[i].querySelector('svg.i').checkVisibility({checkOpacity: true, checkVisibilityCSS: true})
          && buttons[i].contains(document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2)));
    })()""")
    assert page.eval("[...document.querySelectorAll('.session-views [aria-pressed=true]')].map(b => b.id)") == (
        ["tree-view"] if tree else ["list-view"])


def test_service_fits_beside_logo_or_hides_without_moving_navigation(client, chrome_page):
    page = chrome_page
    start(page, client, wb.create(client))
    page.set_viewport(1440, 900)
    page.wait_for("!!view.overview && !serviceLimits.asking")
    page.eval("""window.setServiceLabel = name => {
        view.overview.connection_names = {[pickerConnection()]: name};
        serviceLimits.name = 'OpenAI';
        serviceLimits.item = {state:'ok', windows:[{minutes:300, used_percent:25}]};
        paintService();
    };
    $('app').style.setProperty('--sidebar-width', '360px'); setServiceLabel('for OpenAI')""")
    visible = "$('service').checkVisibility({checkVisibilityCSS:true})"
    page.wait_for(visible)
    assert page.eval("""(() => {
        const logo = [...document.querySelectorAll('.logo img')].find(i => i.offsetWidth).getBoundingClientRect();
        const service = $('service').getBoundingClientRect();
        return logo.width === 94 && logo.right <= service.left
            && service.right <= $('settings').getBoundingClientRect().left
            && Math.abs(logo.top + logo.height / 2 - service.top - service.height / 2) < 1
            && !!$('service').querySelector('.quota-ring');
    })()""")
    review_screenshots(page, 'sidebar-service-wide')
    page.eval("$('app').style.setProperty('--sidebar-width', '264px')")
    page.wait_for('!' + visible)
    assert_sidebar_controls(page, False)
    review_screenshots(page, 'sidebar-service-narrow')
    page.eval("$('app').style.setProperty('--sidebar-width', '360px')")
    page.wait_for(visible)
    page.eval("setServiceLabel('for OpenAI'.repeat(20))")
    page.wait_for('!' + visible)
    assert_sidebar_controls(page, False)
    page.eval("setServiceLabel('for OpenAI')")
    page.wait_for(visible)
    assert not page.exceptions


@pytest.mark.parametrize("desktop", [False, True])
def test_sidebar_navigation_and_project_controls_in_both_views(client, chrome_page, desktop):
    page = chrome_page
    if desktop:
        page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform:'darwin'}"})
    sid = wb.create(client)
    start(page, client, sid)
    page.set_viewport(1440, 900)
    if desktop:
        page.wait_for("getComputedStyle($('side')).paddingTop === '24px'")
        assert page.eval("document.querySelector('.drag').offsetHeight") == 24
        assert page.eval("document.querySelector('.primary-nav').offsetHeight") == 36
        assert page.eval("document.querySelector('#projects .side-head').offsetHeight") == 35
    assert page.eval("!!document.querySelector('.brand #service') && !document.querySelector('.side-foot')")
    assert page.eval("$('service').getBoundingClientRect().bottom <= "
                     "$('list-view').getBoundingClientRect().top")
    assert page.eval("$('side').getBoundingClientRect().bottom - $('sessions').getBoundingClientRect().bottom <= 12")
    click_control(page, '#settings')
    page.wait_for("dialog.open && dialog.classList.contains('settings')")
    e2e._press(page, 'Escape', 27)
    page.wait_for('!dialog.open')
    for anchor, names in [("#settings", ("quick", "inbox", "new", "hide-side")),
                          ("#projects-heading button", ("list-view", "tree-view", "workflow-view", "add-project"))]:
        page.eval(f"document.querySelector('{anchor}').focus()")
        for name in names:
            e2e._press(page, "Tab", 9)
            assert page.eval("document.activeElement.id") == name
            assert page.eval("getComputedStyle(document.activeElement).outlineStyle !== 'none'")
    for width, language in [(264, "en"), (210, "zh")]:
        if width == 210:
            page.eval("document.querySelector('.resize-side').focus()")
            e2e._press(page, "Home", 36)
        assert page.eval("$('side').offsetWidth") == width
        page.eval(f"freehandLanguage('{language}')")
        labels, hints = page.eval("""(() => {
          const buttons = [...document.querySelectorAll('.primary-nav button, .session-views button')];
          return [buttons.map(b => b.ariaLabel), buttons.map(b => b.title)];
        })()""")
        if language == "en":
            assert labels == ["Settings", "Search", "Activity", "New conversation", "Hide the sidebar",
                              "List", "Tree", "Workflow"]
            prefixes = ["Settings", "Search", "Activity", "New conversation", "Hide the sidebar",
                        "List", "Tree", "Workflow"]
        else:
            assert labels == ["设置", "搜索", "活动", "新建会话", "隐藏侧栏", "对话列表", "对话树", "工作流"]
            prefixes = ["设置", "搜索", "活动", "新建会话", "隐藏侧栏", "对话列表", "对话树", "工作流"]
        assert all(hint.startswith(prefix) for hint, prefix in zip(hints, prefixes))
        for tree in (False, True):
            click_control(page, "#tree-view" if tree else "#list-view")
            page.wait_for("!$('conversation-tree').hidden" if tree else "!$('projects').hidden")
            assert_sidebar_controls(page, tree)
            click_control(page, "#quick")
            page.wait_for("dialog.open && document.activeElement.matches('.palette-search')")
            e2e._press(page, "Escape", 27)
            assert page.eval("view.tree") is tree
    # Even two 99+ counts must stay on one line without moving the pulse or covering adjacent icons.
    assert page.eval("""(() => {
      const pinned = view.overview.pinned;
      const link = $('inbox'), box = link.getBoundingClientRect();
      const icon = link.querySelector('svg'), initial = icon.getBoundingClientRect();
      const left = $('quick').querySelector('svg').getBoundingClientRect().right;
      const right = $('new').querySelector('svg').getBoundingClientRect().left;
      const fits = () => {
        drawActivity();
        const current = icon.getBoundingClientRect();
        if (current.x !== initial.x || current.y !== initial.y) return false;
        const pulse = link.querySelector('svg path').getBoundingClientRect();
        const counts = link.querySelector('.activity-counts').getBoundingClientRect();
        if (box.bottom - counts.bottom !== 7) return false;
        return [...link.querySelectorAll('.badge:not([hidden])')].every(badge => {
          const count = badge.getBoundingClientRect();
          return badge.innerText === '99+' && count.width > 0 && count.left >= left && count.right <= right
            && count.top === counts.top && count.top >= pulse.top + pulse.height / 2 && count.bottom <= box.bottom;
        });
      };
      view.overview.pinned = Array.from({length: 100}, (_, id) => ({id, busy: true}));
      const single = fits() && link.querySelectorAll('.badge:not([hidden])').length === 1;
      for (let id = 100; id < 200; id++) { seen[id] = 0; view.overview.pinned.push({id}); }
      const both = fits() && link.querySelectorAll('.badge:not([hidden])').length === 2;
      for (let id = 100; id < 200; id++) delete seen[id];
      view.overview.pinned = pinned;
      drawActivity();
      return single && both;
    })()""")
    click_control(page, "#inbox")
    page.wait_for("Boolean(document.querySelector('.workbench[data-section=tasks]'))")
    page.eval("closeDrawer(); $('new').focus()")
    press_enter(page)
    assert page.eval("[view.session, view.newParent]") == [None, sid]
    assert client.hub.controller(sid).agent.meta["model_calls"] == 0
    assert not page.exceptions


def test_workflow_sidebar_remembers_selection(client, chrome_page):
    page = chrome_page
    sid = wb.create(client)
    start(page, client, sid)
    page.set_viewport(1440, 900)
    page.eval("input.focus()")
    page.call("Input.insertText", {"text": "keep my draft"})
    page.eval("document.querySelector('.resize-side').focus()")
    e2e._press(page, "Home", 36)
    positions = """[...$('list-view').closest('.side-head').querySelectorAll('h2, .side-tools button')].map(node => {
        const box = node.getBoundingClientRect(); return [box.left, box.top];
    })"""
    expected = page.eval(positions)
    assert expected[1][1] > page.eval("document.querySelector('.primary-nav').getBoundingClientRect().bottom")
    for target in ("tree", "list"):
        page.eval("$('workflow-view').focus()")
        press_enter(page)
        page.wait_for("!$('workflow').hidden")
        assert page.eval("document.activeElement.id") == "workflow-view"
        assert page.eval("[...$('sessions').children].filter(n => !n.hidden).map(n => n.id)") == ["workflow"]
        page.wait_for("!!document.querySelector('#wf-projects button')")
        # The workflow heading is 40px tall, while the project toolbar is 35px.
        assert page.eval("document.querySelector('#workflow .side-head').offsetHeight") == 40
        assert all(abs(y - expected[1][1]) <= 0.5 for _, y in page.eval(positions)[1:])
        assert page.eval("[...document.querySelectorAll('#workflow .session-views button')]"
                         ".map(b => [b.id, b.ariaPressed])") == [
            ["list-view", "false"], ["tree-view", "false"], ["workflow-view", "true"]]
        assert page.eval("[view.session, input.value]") == [sid, "keep my draft"]
        if target == "tree":
            page.eval("saveDrafts(); freehandStorage.flush()")
            page.eval("window.beforeReload = true")
            page.call("Page.reload")
            page.wait_for("!window.beforeReload && typeof view !== 'undefined' && view.state && !$('workflow').hidden")
        click_control(page, f"#{target}-view")
        page.wait_for("!$('conversation-tree').hidden" if target == "tree" else "!$('projects').hidden")
        assert page.eval("$('workflow').hidden")
        assert page.eval(positions) == expected
        assert_sidebar_controls(page, target == "tree")
        assert page.eval("[view.session, input.value]") == [sid, "keep my draft"]
    assert client.hub.controller(sid).agent.meta["model_calls"] == 0
    assert not page.exceptions


def test_empty_narrow_sidebar_switches_by_keyboard_and_adds_projects_in_both_views(client, chrome_page, tmp_path):
    page = chrome_page
    page.navigate(server.address(client.httpd, client.hub))
    page.wait_for("Boolean(view.overview)")
    page.set_viewport(1440, 900)
    page.eval("openFolder(null)")
    page.wait_for("view.overview.cwd === null && !view.overview.projects.length")
    page.eval("document.querySelector('.resize-side').focus()")
    e2e._press(page, "Home", 36)
    assert page.eval("$('side').offsetWidth") == 210
    assert_sidebar_controls(page, False)
    for tree in (True, False):
        button = "tree-view" if tree else "list-view"
        page.eval(f"$('{button}').focus()")
        press_enter(page)
        page.wait_for("!$('conversation-tree').hidden" if tree else "!$('projects').hidden")
        assert page.eval("document.activeElement.id") == button
        if tree:
            assert page.eval("$('tree-groups').textContent") == "No projects yet"
            page.eval("window.beforeReload = true")
            page.call("Page.reload")
            page.wait_for("!window.beforeReload && typeof view !== 'undefined' && view.tree && Boolean(view.overview)")
        assert_sidebar_controls(page, tree)
        folder = tmp_path / button
        folder.mkdir()
        click_control(page, "#tree-add" if tree else "#add-project")
        page.wait_for("dialog.open && dialog.querySelector('h2')?.textContent === 'Add a project'")
        path = json.dumps(str(folder))
        page.eval(f"dialog.querySelector('input').value = {path}; dialog.querySelector('input').focus()")
        press_enter(page)
        page.wait_for(f"!dialog.open && !view.opening && view.cwd === {path}")
        assert page.eval("view.tree") is tree
        assert page.eval("document.querySelector('#sessions .proj.here .name').textContent") == folder.name
    assert not page.exceptions


def test_sidebar_search_accessible_name_matches_the_search_icon(client, chrome_page):
    page = chrome_page
    start(page, client, wb.create(client))
    root = page.call("DOM.getDocument")["root"]["nodeId"]
    button = page.call("DOM.querySelector", {"nodeId": root, "selector": "#quick"})["nodeId"]
    for language in ("ru", "en", "zh"):
        page.eval(f"freehandLanguage('{language}')")
        label = page.eval("freehandI18n.tr('Search')")
        tree = page.call("Accessibility.getPartialAXTree", {"nodeId": button, "fetchRelatives": False})
        name = tree["nodes"][0]["name"]["value"]
        assert name == label and name


def test_sidebar_search_and_inbox_are_reachable_without_project_tabs(client, chrome_page):
    sid = wb.create(client, True)
    start(chrome_page, client, sid)
    chrome_page.eval("$('quick').click()")
    chrome_page.wait_for("Boolean(document.querySelector('.palette-search'))")
    e2e._press(chrome_page, "Escape", 27)
    chrome_page.eval("$('inbox').click()")
    chrome_page.wait_for("Boolean(document.querySelector('.workbench[data-section=tasks]'))")
    assert chrome_page.eval("$('inbox').getAttribute('aria-current')") == "page"
    assert chrome_page.eval("document.querySelector('.drawer-tabs').hidden")
    chrome_page.eval("closeDrawer(); $('quick').click()")
    chrome_page.eval("[...document.querySelectorAll('.palette-option')].find(b => "
                     "b.querySelector('.name').textContent === 'Filter sessions').click()")
    assert chrome_page.eval("document.activeElement.id") == "find"
    assert chrome_page.eval("$('inbox').hasAttribute('aria-current')") is False
    assert client.hub.controller(sid).agent.meta["model_calls"] == 0
    assert not chrome_page.exceptions


def test_workspace_menu_retains_git_editor_scripts_and_panels(client, chrome_page):
    sid = wb.create(client)
    cwd = client.hub.cwd
    wb.git(cwd, "init", "-b", "main")
    (cwd / "notes.md").write_text("First draft\n")
    wb.git(cwd, "add", ".")
    wb.git(cwd, "commit", "-m", "Initial")
    (cwd / "notes.md").write_text("Updated draft\n")
    start(chrome_page, client, sid)
    chrome_page.eval("freehandPanels.refresh({pr:false})")
    workspace_menu(chrome_page)
    labels = chrome_page.eval("[...document.querySelectorAll('.pop button')]"
                              ".map(b => (b.querySelector('.menu-label') || b).textContent)")
    # one flat list, no "More tools…"; the web preview is a tab of the side panel, not repeated here
    assert labels == ["Files", "Changes", "Terminal", "Open in VS Code", "Commit", "Git actions…", "Project scripts…"]
    mark = ".overview-editor svg.fi-vscode"
    assert chrome_page.eval(f"getComputedStyle(document.querySelector('{mark}')).color") in (
        "rgb(26, 133, 212)", "rgb(105, 177, 255)")                      # VS Code's blue, light or dark theme
    menu_item(chrome_page, "Git actions…")
    assert "Commit all changes…" in chrome_page.eval("document.querySelector('.pop').textContent")
    menu_item(chrome_page, "Open the Git panel")
    chrome_page.wait_for("Boolean(document.querySelector('.git-files'))")
    assert chrome_page.eval("document.querySelector('.git-selection').hidden")
    chrome_page.eval("document.querySelector('.git-options').click()")
    assert {"Fetch", "Pull", "Push", "Stash (including untracked)", "Pop stash"} <= set(chrome_page.eval(
        "[...document.querySelectorAll('.pop button')].map(b => b.textContent)"))
    e2e._press(chrome_page, "Escape", 27)
    chrome_page.eval("document.querySelector('.git-files input[type=checkbox]').click()")
    assert chrome_page.eval("document.querySelector('.git-selection').checkVisibility()")
    chrome_page.eval("document.querySelector('.git-selection button').click()")
    chrome_page.wait_for("[...document.querySelectorAll('.git-files button')].some(b => b.textContent === 'Staged')")
    assert wb.git(cwd, "diff", "--cached", "--name-only").strip() == "notes.md"
    workspace_menu(chrome_page)
    menu_item(chrome_page, "Files")
    chrome_page.wait_for("Boolean(document.querySelector('.workbench[data-section=files]'))")
    chrome_page.eval("closeDrawer(); window.openedEditor = null; "
                     "freehandWorkbench.editor = async path => {openedEditor = path}")
    workspace_menu(chrome_page)
    menu_item(chrome_page, "Open in VS Code")
    assert chrome_page.eval("openedEditor") == "."
    chrome_page.eval("localStorage.setItem('freehand.editor', JSON.stringify('cursor'))")
    workspace_menu(chrome_page)
    assert not chrome_page.eval("document.querySelector('.overview-editor svg.fi-vscode')")
    menu_item(chrome_page, "Open in Cursor")
    assert chrome_page.eval("openedEditor") == "."
    workspace_menu(chrome_page)
    menu_item(chrome_page, "Project scripts…")
    menu_item(chrome_page, "Add script…")
    chrome_page.wait_for("Boolean(document.querySelector('dialog.scripts .script-row'))")
    assert not chrome_page.eval("document.querySelector('.script-row input[type=checkbox]')")
    chrome_page.eval("(() => {const inputs = document.querySelectorAll('.script-row input'); "
                     "inputs[0].value='Quick check'; inputs[1].value='printf layout-script-ok'; "
                     "inputs[0].dispatchEvent(new Event('input')); inputs[1].dispatchEvent(new Event('input')); "
                     "document.querySelector('dialog.scripts .primary').click()})()")
    chrome_page.wait_for("!dialog.open && $('toasts').textContent.includes('Scripts saved')")
    chrome_page.eval("freehandPanels.refresh({pr:false})")
    workspace_menu(chrome_page)
    menu_item(chrome_page, "Project scripts…")
    menu_item(chrome_page, "Quick check")
    chrome_page.wait_for("document.querySelector('.terminal-screen').textContent.includes('layout-script-ok')")
    chrome_page.eval("freehandPanels.terminal.hide()")
    # The same overview stays usable in narrow windows.
    chrome_page.set_viewport(390, 844)
    workspace_menu(chrome_page)
    assert "Git actions…" in chrome_page.eval("document.querySelector('.pop').textContent")
    assert "Commit" in chrome_page.eval("document.querySelector('.pop').textContent")
    e2e._press(chrome_page, "Escape", 27)
    assert chrome_page.eval("document.activeElement.matches('.workspace-menu')")
    assert client.hub.controller(sid).agent.meta["model_calls"] == 0
    assert not chrome_page.exceptions


def test_start_page_keeps_project_and_composer_together_without_suggestions(client, chrome_page):
    sid = wb.create(client)
    start(chrome_page, client, sid)
    chrome_page.set_viewport(1440, 960)
    chrome_page.eval("clearSession(); view.overview.ready = true; log.replaceChildren(welcome())")
    assert chrome_page.eval("document.querySelector('.welcome .ideas')") is None
    assert chrome_page.eval("document.querySelector('.welcome .where').firstElementChild.outerHTML").count("<svg") == 1
    assert chrome_page.eval("input.value") == ""
    assert chrome_page.eval("view.session") is None
    assert chrome_page.eval("(() => {const w = document.querySelector('.welcome').getBoundingClientRect(); "
                            "const c = $('composer').getBoundingClientRect(); "
                            "return c.top >= w.bottom && c.top - w.bottom < 65 && c.bottom < innerHeight - 100})()")
    for width, height in [(1100, 800), (800, 700), (390, 700), (320, 620)]:
        chrome_page.set_viewport(width, height)
        assert chrome_page.eval("document.documentElement.scrollWidth <= innerWidth")
        assert chrome_page.eval("$('composer').getBoundingClientRect().bottom <= innerHeight")
        assert chrome_page.eval("$('title').getBoundingClientRect().right <= "
                                "document.querySelector('.head-tools').getBoundingClientRect().left")
        assert chrome_page.eval("$('send').getBoundingClientRect().right <= innerWidth")
    assert client.hub.controller(sid).agent.meta["model_calls"] == 0
    assert not chrome_page.exceptions


def test_long_workspace_menu_and_script_editor_fit_small_windows(client, chrome_page):
    sid = wb.create(client)
    items = [{"name": f"Project check {i}", "command": "true"} for i in range(30)]
    assert client.request("/api/workbench/scripts", {"session": sid, "items": items})[0] == 200
    start(chrome_page, client, sid)
    chrome_page.eval("freehandPanels.refresh({pr:false})")
    chrome_page.set_viewport(390, 600)
    workspace_menu(chrome_page)
    menu_item(chrome_page, "Project scripts…")
    assert chrome_page.eval("(() => {const m = document.querySelector('.pop'); "
                            "return m.scrollHeight > m.clientHeight && m.getBoundingClientRect().bottom <= innerHeight"
                            " && m.getBoundingClientRect().right <= innerWidth})()")
    chrome_page.wait_for("document.activeElement.matches('.pop')")
    e2e._press(chrome_page, "ArrowUp", 38)
    assert chrome_page.eval("document.activeElement.textContent") == "Edit scripts…"
    press_enter(chrome_page)
    chrome_page.wait_for("Boolean(document.querySelector('dialog.scripts[open]'))")
    assert chrome_page.eval("document.querySelector('.script-row').scrollWidth <= "
                            "document.querySelector('.script-row').clientWidth")
    assert chrome_page.eval("document.querySelector('.script-list').scrollHeight > "
                            "document.querySelector('.script-list').clientHeight")
    assert client.hub.controller(sid).agent.meta["model_calls"] == 0
    assert not chrome_page.exceptions


def test_grouped_settings_mobile_picker_shortcuts_and_chinese_labels(client, chrome_page):
    sid = wb.create(client)
    start(chrome_page, client, sid)
    chrome_page.eval("void openSettings('appearance')")
    chrome_page.wait_for("Boolean(document.querySelector('dialog.settings .card select'))")
    assert chrome_page.eval("document.querySelectorAll('.settings-group').length") == 3
    assert chrome_page.eval("[...document.querySelectorAll('.settings-select option')].map(o => o.value)") == [
        "defaults", "appearance", "shortcuts", "account", "context", "mcp", "skills", "netSkills", "usage",
        "workspaces", "trash", "about"]
    # the keys have a page of their own, each shortcut a row with its keys to press
    chrome_page.eval("document.querySelector('.settings nav button[data-tab=shortcuts]').click()")
    chrome_page.wait_for("Boolean(document.querySelector('.keys-button'))")
    assert chrome_page.eval("document.querySelector('.keys-button').checkVisibility()")
    chrome_page.eval("document.querySelector('.settings nav button[data-tab=appearance]').click()")
    chrome_page.wait_for("Boolean(document.querySelector('dialog.settings select[aria-label=Language]'))")
    chrome_page.eval("(() => {const s = document.querySelector('dialog.settings select[aria-label=Language]'); "
                     "s.value='zh'; s.dispatchEvent(new Event('change'))})()")
    chrome_page.wait_for("$('quick').title.includes('搜索') && input.placeholder.includes('问个问题')")
    assert chrome_page.eval("document.querySelector('.workspace-menu').getAttribute('aria-label')") == "工作区总览"
    chrome_page.set_viewport(390, 700)
    assert chrome_page.eval("document.querySelector('.settings-select').checkVisibility()")
    assert not chrome_page.eval("document.querySelector('dialog.settings nav').checkVisibility()")
    chrome_page.eval("(() => {const s = document.querySelector('.settings-select'); s.value='trash'; "
                     "s.dispatchEvent(new Event('change'))})()")
    chrome_page.wait_for("Boolean(document.querySelector('.workbench[data-section=trash]'))")
    assert chrome_page.eval("$('dialog').scrollWidth <= $('dialog').clientWidth")
    assert chrome_page.eval("$('dialog').getBoundingClientRect().bottom <= innerHeight")
    chrome_page.eval("document.querySelector('.settings-close').click()")
    assert not chrome_page.eval("dialog.open")
    assert client.hub.controller(sid).agent.meta["model_calls"] == 0
    assert not chrome_page.exceptions


def test_sidebar_resize_handle_hover_shows_only_a_thin_line(client, chrome_page):
    sid = wb.create(client)
    start(chrome_page, client, sid)
    chrome_page.set_viewport(1440, 900)
    x, y = chrome_page.eval("(() => {const r = document.querySelector('.resize-side').getBoundingClientRect(); "
                            "return [r.x + r.width / 2, r.y + r.height / 2]})()")
    chrome_page.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
    chrome_page.wait_for("getComputedStyle(document.querySelector('.resize-side'), '::after').opacity === '1'")
    style = chrome_page.eval("(() => {const h = document.querySelector('.resize-side'); "
                             "return [getComputedStyle(h).backgroundColor, "
                             "getComputedStyle(h, '::after').width]})()")
    assert style == ["rgba(0, 0, 0, 0)", "1px"]
    assert not chrome_page.exceptions


def test_the_composer_keeps_to_the_column_of_the_text_at_every_width(client, chrome_page):
    start(chrome_page, client, wb.create(client))
    chrome_page.eval("show({type:'user', n:0, text:'Hi'}); "
                     "show({type:'text', delta:'## Heading\\n\\n' + 'A reply. '.repeat(60)}); "
                     "show({type:'turn_end', status:'done'})")
    chrome_page.wait_for("Boolean(log.querySelector('.say'))")
    for width in (1440, 900, 390):
        chrome_page.set_viewport(width, 844)
        edges = chrome_page.eval("[log.querySelector('.say'), $('composer')].map(n => n.getBoundingClientRect())"
                                 ".map(b => [Math.round(b.left), Math.round(b.right)])")
        assert edges[0] == edges[1], width
        assert edges[1][0] + edges[1][1] == width or width > 760        # a phone's margins are the same on both sides
    # The heading should follow the chosen reading size, not stay fixed when body text grows.
    for size in (14, 20):
        chrome_page.eval(f"document.documentElement.style.setProperty('--user-font-size', '{size}px')")
        height = chrome_page.eval("parseFloat(getComputedStyle(log.querySelector('.say h2')).fontSize)")
        assert abs(height - 1.2 * size) < 0.1
    assert not chrome_page.exceptions


def new_icon_contrast(page):
    page.wait_for("!$('new').getAnimations({subtree: true}).some(a => a instanceof CSSTransition)")
    return page.eval("""(() => {
      const button = $('new'), key = button.querySelector('svg.i');
      if (!key.checkVisibility()) throw Error('Missing New conversation icon');
      // Composite the translucent hover/press background over the sidebar before measuring the text.
      const ctx = document.createElement('canvas').getContext('2d');
      function paint(color) {
        ctx.fillStyle = color;
        ctx.fillRect(0, 0, 1, 1);
        const [r, g, b] = Array.from(ctx.getImageData(0, 0, 1, 1).data, c => c / 255)
          .map(c => c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4);
        return .2126 * r + .7152 * g + .0722 * b;
      }
      paint(getComputedStyle($('side')).backgroundColor);
      const bg = paint(getComputedStyle(button).backgroundColor), fg = paint(getComputedStyle(key).color);
      return (Math.max(bg, fg) + .05) / (Math.min(bg, fg) + .05);
    })()""")


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_new_icon_contrast_on_hover_press_and_selection(client, chrome_page, theme):
    page = chrome_page
    session.save_setting("web_theme", theme)
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.freehandDesktop = {platform: 'win32'}"})
    start(page, client, wb.create(client))
    page.wait_for(f"document.documentElement.dataset.theme === '{theme}'")
    assert page.eval("!$('new').hasAttribute('aria-current')")
    assert new_icon_contrast(page) >= 4.5
    assert page.eval("getComputedStyle($('new').querySelector('svg.i')).color === "
                     "getComputedStyle($('quick').querySelector('svg.i')).color")
    x, y = page.eval("(() => {const r = $('new').getBoundingClientRect(); return [r.x + 12, r.y + 12]})()")
    pointer(page, x, y, "mouseMoved")
    page.wait_for("$('new').matches(':hover')")
    assert new_icon_contrast(page) >= 4.5
    pointer(page, x, y, "mousePressed")
    try:
        assert page.eval("$('new').matches(':active')")
        assert new_icon_contrast(page) >= 4.5
    finally:
        pointer(page, x, y, "mouseReleased")
    page.wait_for("$('new').getAttribute('aria-current') === 'page'")
    pointer(page, 4, 4, "mouseMoved")
    page.wait_for("!$('new').matches(':hover')")
    assert new_icon_contrast(page) >= 4.5


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_new_icon_contrast_during_keyboard_press_with_system_theme(client, chrome_page, scheme):
    page = chrome_page
    session.save_setting("web_theme", "system")
    page.call("Emulation.setEmulatedMedia", {"features": [
        {"name": "prefers-color-scheme", "value": scheme}, {"name": "prefers-reduced-motion", "value": "reduce"},
    ]})
    start(page, client, wb.create(client))
    page.wait_for("!document.documentElement.hasAttribute('data-theme')")
    page.eval("$('new').focus()")
    space = {"key": " ", "code": "Space", "windowsVirtualKeyCode": 32}
    page.call("Input.dispatchKeyEvent", {"type": "keyDown", **space})
    try:
        assert page.eval("$('new').matches(':active:not(:hover):not([aria-current])')")
        assert new_icon_contrast(page) >= 4.5
    finally:
        page.call("Input.dispatchKeyEvent", {"type": "keyUp", **space})
    page.wait_for("$('new').getAttribute('aria-current') === 'page'")
    assert new_icon_contrast(page) >= 4.5


def test_grey_words_can_be_read_on_every_surface_of_both_themes():
    css = (Path(__file__).parents[1] / "src/freehand/web/app.css").read_text(encoding="utf-8")

    def light(colour):
        parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = [c / 12.92 if c <= .03928 else ((c + .055) / 1.055) ** 2.4 for c in parts]
        return .2126 * r + .7152 * g + .0722 * b

    blocks = [css[css.index(start):] for start in (":root {", "@media (prefers-color-scheme: dark)",
                                                   ':root[data-theme="dark"] {')]
    for block in blocks:
        colour = {name: re.search(rf"--{name}: (#[0-9a-f]{{6}})", block).group(1)
                  for name in ("bg", "side", "raised", "muted", "faint")}
        for words in ("muted", "faint"):
            for ground in ("bg", "side", "raised"):
                dim, bright = sorted((light(colour[words]), light(colour[ground])))
                assert (bright + .05) / (dim + .05) >= 4.5, (words, ground, colour)
def test_long_names_give_way_and_leave_what_is_beside_them_whole(client, chrome_page):
    sid = wb.create(client)
    cwd = client.hub.cwd
    branch = "feature/" + "-".join(["checkout-redesign-with-new-rounding"] * 3)
    folders = ["src", "components-for-the-storefront-checkout-" * 3 + "end"]
    path = "/".join(folders + ["apply_discount.py"])
    wb.git(cwd, "init", "-b", branch)
    (cwd / path).parent.mkdir(parents=True)
    (cwd / path).write_text("rate = 1\n")
    wb.git(cwd, "add", ".")
    wb.git(cwd, "commit", "-m", "Initial")
    (cwd / path).write_text("rate = 2\n")
    start(chrome_page, client, sid)
    chrome_page.set_viewport(1280, 800)
    chrome_page.eval("freehandPanels.refresh({pr:false})")
    chrome_page.eval("freehandPanels.openPanel('git')")
    chrome_page.wait_for("Boolean(document.querySelector('.git-files .file-base'))")
    chrome_page.eval("document.documentElement.style.setProperty('--drawer-width', '340px')")     # its narrowest
    chrome_page.wait_for("Math.round($('drawer').getBoundingClientRect().width) === 340")
    cut = "((n) => n.scrollWidth > n.clientWidth)"
    look = chrome_page.eval(f"""(() => {{
      const row = document.querySelector('.git-files .file-name'), q = (css) => row.querySelector(css);
      const head = document.querySelector('.git-branch b'), chip = document.querySelector('#checkout-bar .chip.branch');
      return {{base: q('.file-base').textContent, dir: q('.file-dir').textContent, hint: row.title,
        folders: {cut}(q('.file-dir')), name: {cut}(q('.file-base')),
        heading: [{cut}(head), head.title],
        chip: [{cut}(chip.querySelector('.checkout-label')), chip.title.endsWith({json.dumps(branch)})],
        close: $('drawer-close').getBoundingClientRect().right <= innerWidth,
        tools: $('drawer-tools').getBoundingClientRect().right <= $('drawer-close').getBoundingClientRect().left}};
    }})()""")
    # a path gives up its folders, not the name that tells one row from the next; the whole of it is in the hint
    assert (look["dir"] + look["base"], look["hint"]) == (path, path)
    assert look["folders"] and not look["name"]
    # the branch is cut with a mark wherever it is shown, and named in full in the hint
    assert look["heading"] == [True, branch] and look["chip"] == [True, True]
    # the tabs give way before the panel's own controls leave the window
    assert look["close"] and look["tools"]
    # over the diff the path takes the lines it needs, and a name that fits on one is not broken in two
    chrome_page.wait_for("Boolean(document.querySelector('#drawer .d-file > summary > span'))")
    head = chrome_page.eval("""(() => {
      const span = document.querySelector('#drawer .d-file > summary > span'), icon = span.previousElementSibling;
      const lines = (node) => { const r = document.createRange(); r.selectNodeContents(node);
        return new Set([...r.getClientRects()].map((box) => Math.round(box.top))).size; };
      const parts = [...span.childNodes].filter((n) => n.nodeType === 3);
      return {text: span.textContent, lines: lines(span), name: lines(parts[parts.length - 1]), first: lines(parts[0]),
        beside: Math.abs(icon.getBoundingClientRect().top - span.getClientRects()[0].top) < 6};
    })()""")
    assert head["text"] == path and head["lines"] > 1
    assert (head["first"], head["name"], head["beside"]) == (1, 1, True)
    chrome_page.eval("freehandPanels.openPanel('files')")
    for name in folders:
        chrome_page.wait_for("[...document.querySelectorAll('.file-row .file-name')]"
                             f".some(b => b.textContent === {json.dumps(name)})")
        chrome_page.eval("[...document.querySelectorAll('.file-row .file-name')]"
                         f".find(b => b.textContent === {json.dumps(name)}).click()")
    chrome_page.wait_for(f"document.querySelector('.wb-breadcrumb .crumb:disabled')?.textContent === "
                         f"{json.dumps(folders[-1])}")
    # the folder being looked at is longer than the panel: it ends in a mark, inside the row
    assert chrome_page.eval(f"""(() => {{
      const here = document.querySelector('.wb-breadcrumb .crumb:disabled'), bar = here.parentElement;
      return {cut}(here) && here.getBoundingClientRect().right <= bar.getBoundingClientRect().right + 1;
    }})()""")
    assert not chrome_page.exceptions


def test_phone_project_buttons_clear_the_scrollbar_and_work_by_keyboard(client, chrome_page):
    page = chrome_page
    start(page, client, wb.create(client))
    page.set_viewport(320, 568)
    page.eval("freehandLanguage('de')")
    page.eval("$('menu').click(); $('project-list').style.minHeight = '900px'")
    page.wait_for("$('side').getBoundingClientRect().left === 0")
    page.eval("$('sessions').scrollTop = 80")
    page.wait_for("$('sessions').scrollTop > 0")
    for name in ('add-project', 'tree-add'):
        if name == 'tree-add':
            page.eval("$('tree-view').click()")
            page.wait_for("!$('conversation-tree').hidden")
        page.eval("$('workflow-view').focus()")
        e2e._press(page, 'Tab', 9)
        assert page.eval('document.activeElement.id') == name
        assert page.eval("""(() => {
            const b = document.activeElement, r = b.getBoundingClientRect(), y = r.y + r.height / 2;
            return r.right <= $('sessions').clientWidth - 14 && r.width === 34 &&
                [r.left + .5, r.left + 17, r.right - .5].every(x => b.contains(document.elementFromPoint(x, y)));
        })()""")
        press_enter(page)
        page.wait_for("dialog.open && dialog.querySelector('h2').textContent === freehandI18n.tr('Add a project')")
        click_control(page, 'dialog .btn:not(.ink)')
        page.wait_for('!dialog.open')
    assert not page.exceptions
