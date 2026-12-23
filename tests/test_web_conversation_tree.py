"""Exercise tree drops, references and child creation in a real browser with a local scripted model."""
from __future__ import annotations

import base64
import json
import re
import threading

import pytest

import browser_ui as ui
from fakes import FakeResponses, say
from freehand import session
from test_conversation_tree import saved
import test_web_e2e_more as e2e

page = e2e.page


def drop(page, source, dest, fraction=.5):
    return drag(page, f'.tree-row[data-sid="{source}"]', dest, fraction)


def drag(page, source, dest, fraction=.5):
    return page.eval('''(() => {
      const src = document.querySelector(SOURCE);
      const dst = document.querySelector(DEST);
      const dataTransfer = new DataTransfer();
      const rect = dst.getBoundingClientRect();
      const fire = (node, type) => node.dispatchEvent(new DragEvent(type, {dataTransfer, bubbles: true,
        cancelable: true, clientY: rect.top + FRACTION * rect.height}));
      fire(src, 'dragstart');
      const allowed = !fire(dst, 'dragover');
      fire(dst, 'drop');
      fire(src, 'dragend');
      return allowed;
    })()'''.replace('SOURCE', json.dumps(source)).replace('DEST', json.dumps(dest)).replace('FRACTION', str(fraction)))


def test_tree_drops_keep_order_and_update_the_shared_layout(tmp_path, page):
    a = saved(tmp_path, 'Root A', 3)
    b = saved(tmp_path, 'Root B', 2)
    c = saved(tmp_path, 'Node C', 1, b.name)
    loose = saved(None, 'Unrelated', 4)
    model = FakeResponses([])
    httpd, hub = e2e.serve(tmp_path, model.url, page)
    try:
        page.eval("$('tree-view').click()")
        page.wait_for("document.querySelectorAll('.tree-row').length === 4")
        sel = f'.tree-row[data-sid="{a.name}"]'
        assert page.eval("$('pinned').hidden && $('quick').checkVisibility() && find.parentNode.hidden")
        assert not drop(page, loose.name, sel)
        assert drop(page, b.name, sel)
        page.wait_for("document.querySelectorAll('.tree-children .tree-children .tree-row').length === 2")
        leaf = f'.tree-row[data-sid="{c.name}"]'
        assert not drop(page, a.name, leaf)
        assert page.eval("[...document.querySelectorAll('.tree-fold')].map(b => b.parentNode.dataset.sid)") == [
            a.name, b.name]
        ui.click(page, f'.tree-row[data-sid="{b.name}"] .tree-fold')
        assert not page.eval(f"document.querySelector('{leaf}').offsetHeight")
        page.eval(f"document.querySelector('{sel}').focus()")
        e2e.key(page, 'ArrowLeft', 'ArrowLeft', 37)
        assert page.eval('document.activeElement.dataset.sid') == a.name
        assert page.eval("[...document.querySelectorAll('.tree-row')].filter(n => n.offsetHeight).length") == 2
        page.call('Page.reload')
        page.wait_for("typeof view !== 'undefined' && view.tree && document.querySelectorAll('.tree-row').length === 4")
        assert page.eval(f"document.querySelector('{sel}').getAttribute('aria-expanded')") == 'false'
        page.eval(f"document.querySelector('{sel}').focus()")
        e2e.key(page, 'ArrowRight', 'ArrowRight', 39)
        assert page.eval("document.activeElement.getAttribute('aria-expanded')") == 'true'
        child_button = f'.tree-row[data-sid="{b.name}"] .tree-fold'
        assert page.eval(f"document.querySelector('{child_button}').getAttribute('aria-expanded')") == 'false'
        ui.click(page, child_button)
        assert page.eval("[...document.querySelectorAll('.tree-row')].every(n => n.offsetHeight)")
        assert drop(page, b.name, sel, .1)
        page.wait_for("view.overview.projects[0].sessions[0].title === 'Root B'")
        page.eval("$('list-view').click()")
        page.wait_for("!$('projects').hidden && !view.tree && view.overview.tree_revision === undefined")
        assert page.eval("view.overview.projects[0].sessions[0].title") == 'Root A'
        right_click = "dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true}))"
        menu = "[...document.querySelectorAll('.pop button')].map(b => b.textContent)"
        page.eval(f"document.querySelector('#project-list .row').{right_click}")
        assert 'Export…' in page.eval(menu)
        e2e.key(page, 'Escape', 'Escape', 27)
        page.eval("$('tree-view').click()")
        page.wait_for("view.overview.projects[0].sessions[0].title === 'Root B'")
        page.eval(f"document.querySelector('.tree-row').{right_click}")
        assert page.eval(menu) == ['New child conversation', 'Mark as unread', 'Rename', 'Archive', 'Delete']
        assert not page.exceptions
    finally:
        e2e.stop(httpd, model)


def test_project_drag_persists_through_activity_without_changing_list_order(tmp_path, page):
    other = tmp_path / 'other'
    other.mkdir()
    saved(tmp_path, 'Current', 3)
    parent = saved(other, 'Parent', 2)
    saved(other, 'Child', 1, parent.name)
    release = threading.Event()

    def finish(_body):
        release.wait(20)
        return [say('finished task')]

    model = FakeResponses([finish])
    httpd, hub = e2e.serve(tmp_path, model.url, page)
    try:
        first = '#tree-groups .proj:first-child .proj-head'
        last = '#tree-groups .proj:last-child .proj-head'
        order = 'view.overview.projects.map(p => p.path)'
        regular = [str(tmp_path), str(other)]
        page.eval("$('tree-view').click()")
        page.wait_for("document.querySelectorAll('#tree-groups .proj-head[draggable=true]').length === 2")
        assert page.eval(order) == regular
        assert not drag(page, first, '#input')
        assert not page.eval('view.files.length')
        assert not drag(page, last, '.tree-row')
        assert not drag(page, first, first)
        page.eval(f"document.querySelector('{last}').click()")
        assert drag(page, last, first, .2)
        page.wait_for(f"document.querySelector('{first}').getAttribute('aria-expanded') === 'false'")
        assert page.eval(order) == regular[::-1]
        assert page.eval('view.overview.projects[0].sessions[1].parent') == parent.name
        e2e.send(page, 'new task')
        page.wait_for('view.state?.busy && view.overview.projects.some(p => p.sessions.some(s => s.busy))')
        assert page.eval(order) == regular[::-1]
        release.set()
        page.wait_for("!view.state?.busy && document.body.textContent.includes('finished task')")
        page.call('Page.reload')
        page.wait_for("typeof view !== 'undefined' && view.tree && document.querySelectorAll('.tree-row').length === 4")
        assert page.eval(order) == regular[::-1]
        assert page.eval(f"document.querySelector('{first}').getAttribute('aria-expanded')") == 'false'
        page.eval("$('list-view').click()")
        page.wait_for("!$('projects').hidden && !view.tree && view.overview.tree_revision === undefined")
        assert page.eval(order) == regular
        assert not page.eval("Boolean(document.querySelector('#project-list .proj-head[draggable=true]'))")
        page.eval("$('tree-view').click()")
        page.wait_for(f"Boolean(document.querySelector('{first}'))")
        assert drag(page, first, last, .8)
        page.wait_for(f"document.querySelector('{last}').getAttribute('aria-expanded') === 'false'")
        assert page.eval(order) == regular
        assert not page.exceptions
    finally:
        release.set()
        e2e.stop(httpd, model)


def test_drag_reference_keeps_draft_and_new_session_is_a_child(tmp_path, page):
    model = FakeResponses([[say('parent reply')], [say('child reply')], [say('another reply')]])
    httpd, hub = e2e.serve(tmp_path, model.url, page)
    try:
        page.eval("$('tree-view').click()")
        page.wait_for("view.overview.tree_revision !== undefined")
        e2e.send(page, 'parent topic')
        page.wait_for("!view.state?.busy && document.body.textContent.includes('parent reply')")
        page.wait_for("Boolean(document.querySelector('.tree-row'))")
        parent = page.eval('view.session')
        page.eval("$('new').click()")
        page.wait_for('!view.session')
        for _ in range(2):
            assert drop(page, parent, '#input')
        assert page.eval("$('thumbs').querySelectorAll('.conversation-chip').length") == 1
        page.eval("$('thumbs').querySelector('.icon').click()")
        assert page.eval('view.files.length') == 0
        assert drop(page, parent, '#input')
        page.eval('keepDraft(); saveDrafts(); view.files = []; bringDraft()')
        assert page.eval('view.files[0].conversation') == parent
        e2e.send(page, 'use reference')
        page.wait_for("!view.state?.busy && document.body.textContent.includes('child reply')")
        page.wait_for("Boolean(document.querySelector('.you .conversation-chip'))")
        child = page.eval('view.session')
        assert session.info(session.sessions_dir() / child)['tree_parent'] == parent
        assert page.eval("document.querySelector('.you .conversation-chip').textContent") == 'parent topic'
        assert page.eval("""(() => {
          const message = document.querySelector('.you');
          return message.querySelector('.conversation-chip').getBoundingClientRect().left ===
            message.querySelector('.text').getBoundingClientRect().left;
        })()""")
        e2e.send(page, 'follow up')
        page.wait_for("document.body.textContent.includes('another reply')")
        text = json.dumps(model.requests[-1]['input'])
        assert parent in text and 'parent reply' not in text
        assert text.count('tree --help') == 1
        page.call('Page.reload')
        page.wait_for("typeof view !== 'undefined' && Boolean(document.querySelector('.you .conversation-chip'))")
        page.eval("document.querySelector('.you .conversation-chip button').click()")
        page.wait_for(f"view.session === '{parent}'")
        assert not page.exceptions
    finally:
        e2e.stop(httpd, model)


def test_list_new_and_project_plus_keep_distinct_parents(tmp_path, page):
    model = FakeResponses([[say('one')], [say('two')], [say('three')]])
    httpd, hub = e2e.serve(tmp_path, model.url, page)
    try:
        assert page.eval('!view.tree')
        e2e.send(page, 'original')
        page.wait_for("view.session && !view.busy && Boolean(document.querySelector('#project-list .row'))")
        parent = page.eval('view.session')
        page.eval("$('new').click()")
        e2e.send(page, 'from list')
        page.wait_for("document.querySelectorAll('#project-list .row').length === 2")
        child = page.eval('view.session')
        assert session.info(session.sessions_dir() / child)['tree_parent'] == parent
        page.eval("$('tree-view').click()")
        page.wait_for("Boolean(document.querySelector('.tree-children .tree-children .tree-row'))")
        assert page.eval("sessionMenu(view.session, '', {}).every(item => !String(item[0]).includes('Pin'))")
        page.eval("document.querySelector('#tree-groups .proj-head .tools button:last-child').click()")
        page.wait_for('!view.session && !view.opening')
        e2e.send(page, 'project level')
        page.wait_for("document.querySelectorAll('.tree-row').length === 3")
        root = page.eval('view.session')
        assert 'tree_parent' not in session.info(session.sessions_dir() / root)
        assert page.eval("[...document.querySelectorAll('.tree-row')].map(n => n.dataset.sid)") == [parent, child, root]
        assert not page.exceptions
    finally:
        e2e.stop(httpd, model)


def test_tree_click_survives_overview_redraw_and_coalesces_repeated_selection(tmp_path, page):
    model = FakeResponses([])
    target = saved(tmp_path, 'Selected conversation', 1)
    httpd, hub = e2e.serve(tmp_path, model.url, page)
    try:
        page.eval("$('tree-view').click()")
        page.wait_for("document.querySelector('.tree-row .name')?.checkVisibility()")
        page.eval(f"window.choiceId = '{target.name}'")
        page.eval("""(() => {
          const fetch = window.fetch.bind(window);
          window.opens = 0;
          const gate = new Promise(resolve => { window.resumeOpen = resolve; });
          window.fetch = async (path, options) => {
            if (path === `/api/sessions/${choiceId}?page=recent`) { opens++; await gate; }
            return fetch(path, options);
          };
          window.pressedRow = document.querySelector('.tree-row');
        })()""")
        x, y = page.eval("""(() => {
          const rect = pressedRow.querySelector('.name').getBoundingClientRect();
          return [rect.left + 10, rect.top + rect.height / 2];
        })()""")
        point = {'x': x, 'y': y, 'button': 'left', 'clickCount': 1}
        page.call('Input.dispatchMouseEvent', dict(point, type='mousePressed', buttons=1))
        page.eval('loadOverview().then(() => true)')
        assert page.eval('pressedRow.isConnected')
        page.call('Input.dispatchMouseEvent', dict(point, type='mouseReleased', buttons=0))
        page.wait_for('opens === 1 && !pressedRow.isConnected')
        ui.click(page, '.tree-row .name')
        ui.click(page, '.tree-row .name')
        assert page.eval('opens') == 1
        page.eval('resumeOpen()')
        page.wait_for('view.session === choiceId && view.stream?.readyState === 1')
        assert not page.exceptions
    finally:
        e2e.stop(httpd, model)


def test_tree_keyboard_after_open_and_menu_without_folding_actions(tmp_path, page):
    model = FakeResponses([[say('first reply')], [say('second reply')]])
    httpd, hub = e2e.serve(tmp_path, model.url, page)
    try:
        page.eval("$('tree-view').click()")
        e2e.send(page, 'parent')
        page.wait_for("!view.state?.busy && document.body.textContent.includes('first reply')")
        parent = page.eval('view.session')
        page.eval("$('new').click()")
        e2e.send(page, 'child')
        page.wait_for("!view.state?.busy && document.body.textContent.includes('second reply')")
        page.wait_for("document.querySelectorAll('.tree-row').length === 2")
        page.eval("document.querySelector('.tree-row .x').click()")
        labels = page.eval("[...document.querySelectorAll('.pop button')].map(b => b.textContent)")
        assert labels == ['New child conversation', 'Mark as unread', 'Rename', 'Archive', 'Delete']
        e2e.key(page, 'Escape', 'Escape', 27)
        child = page.eval('view.session')
        fold = '.tree-row .tree-fold'
        ui.click(page, fold)
        assert page.eval('view.session') == child
        assert page.eval('document.activeElement.dataset.sid') == parent
        assert page.eval("document.querySelector('.tree-row.current').offsetHeight") == 0
        assert page.eval("document.querySelector('.tree-fold').title") == 'Expand child conversations'
        ui.click(page, fold)
        assert page.eval('view.session') == child
        assert page.eval("document.querySelector('.tree-row.current').offsetHeight")
        assert page.eval("document.querySelector('.tree-fold').title") == 'Collapse child conversations'
        ui.click(page, '.tree-row .name')
        page.wait_for(f"view.session === '{parent}' && view.state && !view.state.busy")
        assert page.eval('document.activeElement.dataset.sid') == parent
        e2e.key(page, 'ArrowLeft', 'ArrowLeft', 37)
        assert page.eval("document.activeElement.getAttribute('aria-expanded')") == 'false'
        e2e.key(page, 'ArrowRight', 'ArrowRight', 39)
        assert page.eval("document.activeElement.getAttribute('aria-expanded')") == 'true'
        page.eval("$('input').focus(); $('input').value = 'abc'")
        e2e.key(page, 'ArrowLeft', 'ArrowLeft', 37)
        assert page.eval("$('input').selectionStart") == 2
        assert page.eval("document.querySelector('.tree-row').getAttribute('aria-expanded')") == 'true'
        page.eval("document.querySelector('#tree-groups .proj-head').focus()")
        e2e.key(page, 'ArrowLeft', 'ArrowLeft', 37)
        assert page.eval("document.activeElement.getAttribute('aria-expanded')") == 'false'
        e2e.key(page, 'ArrowRight', 'ArrowRight', 39)
        assert page.eval("document.activeElement.getAttribute('aria-expanded')") == 'true'
        assert not page.exceptions
    finally:
        e2e.stop(httpd, model)


def test_child_drafts_keep_their_parent_text_and_references_after_reload(tmp_path, page):
    a = saved(tmp_path, 'Parent A', 2)
    b = saved(tmp_path, 'Parent B', 1)
    model = FakeResponses([[say('child saved')]])
    httpd, hub = e2e.serve(tmp_path, model.url, page)
    try:
        def child(parent):
            page.eval(f'''document.querySelector('.tree-row[data-sid="{parent.name}"] .tree-new').click()''')

        page.eval("$('tree-view').click(); setInput('root draft')")
        page.wait_for("document.querySelectorAll('.tree-row').length === 2")
        child(a)
        assert page.eval('input.value') == ''
        page.eval("setInput('draft for A')")
        assert drop(page, b.name, '#input')
        child(b)
        assert page.eval('[input.value, view.files.length]') == ['', 0]
        page.eval("setInput('draft for B')")
        child(a)
        assert page.eval('[input.value, view.files[0].conversation]') == ['draft for A', b.name]
        page.call('Page.reload')
        page.wait_for("typeof view !== 'undefined' && Boolean(view.overview) && input.value === 'draft for A'")
        assert page.eval('view.files[0].conversation') == b.name
        page.eval("$('send').click()")
        page.wait_for("view.session && !view.busy && document.body.textContent.includes('child saved')")
        assert session.info(session.sessions_dir() / page.eval('view.session'))['tree_parent'] == a.name
        child(b)
        assert page.eval('input.value') == 'draft for B'
        page.eval("document.querySelector('#tree-groups .proj-head .tools button:last-child').click()")
        page.wait_for("!view.opening && input.value === 'root draft'")
        child(a)
        assert page.eval('[input.value, view.files.length]') == ['', 0]
        assert not page.exceptions
    finally:
        e2e.stop(httpd, model)


def test_references_only_title_lists_every_conversation_in_drop_order(tmp_path, page):
    names = ['布局 <A>', '输入框引用', 'Status icons ' * 6 + 'end', 'Final review']
    refs = [saved(tmp_path, name, i + 1) for i, name in enumerate(names)]
    model = FakeResponses([[say('received references')]])
    httpd, hub = e2e.serve(tmp_path, model.url, page)
    try:
        page.eval("$('tree-view').click()")
        page.wait_for("document.querySelectorAll('.tree-row').length === 4")
        for ref in refs:
            assert drop(page, ref.name, '#input')
        page.eval("$('send').click()")
        page.wait_for("view.session && !view.busy && document.body.textContent.includes('received references')")
        page.wait_for("document.querySelectorAll('.tree-row').length === 5")
        title = ' · '.join(names)
        assert page.eval("document.querySelector('.tree-row.current').title") == title
        assert page.eval("[...document.querySelectorAll('.you .conversation-chip')].map(c => c.textContent)") == names
        d = session.sessions_dir() / page.eval('view.session')
        assert page.eval("""(() => {
          const message = document.querySelector('.you');
          const [a, b] = [...message.querySelectorAll('.conversation-chip')].map(c => c.getBoundingClientRect());
          const box = message.getBoundingClientRect();
          return a.left - box.left < 20 && a.top === b.top && b.left > a.right;
        })()""")
        assert session.info(d)['title'] == title
        assert session.auto_title(d) is None
        assert len(model.requests) == 1
        assert not page.exceptions
    finally:
        e2e.stop(httpd, model)


# A delayed sidebar refresh must not rescue a missed composer or turn event.
NO_POLL = '''const interval = window.setInterval;
window.setInterval = (fn, ms, ...args) => ms === 3000 ? 0 : interval(fn, ms, ...args);'''
CURRENT = '.tree-row.current'


def check_line(page, selector, expected, *, spinning=True):
    line = page.eval('''(() => {
      const row = document.querySelector(SELECTOR), box = row.getBoundingClientRect();
      const visible = el => el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true});
      const parts = [...row.querySelectorAll('.tree-fold,.name,.meta,.tree-status,.tree-new,.x,.tools')]
        .filter(visible);
      let edge = box.left;
      return parts.map(el => {
        const r = el.getBoundingClientRect(), x = r.x + r.width / 2, y = r.y + r.height / 2;
        const key = el.classList.contains('icon') || el.classList.contains('tree-status')
          ? el.classList[1] : el.classList[0];
        const fits = r.width > 0 && r.height > 0 && r.left >= edge && r.right <= box.right &&
          r.top >= box.top && r.bottom <= box.bottom && Math.abs(y - (box.y + box.height / 2)) < 1 &&
          el.contains(document.elementFromPoint(x, y));
        edge = r.right;
        if (!fits) return [key, 'clipped, overlapping or covered', r.toJSON()];
        if (el.matches('.tree-status') && (!visible(el.querySelector('svg')) || !el.title ||
            el.title !== el.getAttribute('aria-label') || el.getAttribute('role') !== 'img')) return [key, 'bad icon'];
        if (key === 'running' && el.getAnimations().some(a => a.playState === 'running') !== SPINNING)
          return [key, 'unexpected motion'];
        return key;
      });
    })()'''.replace('SELECTOR', json.dumps(selector)).replace('SPINNING', json.dumps(spinning)))
    parent = page.eval(f"document.querySelector('{selector}').matches('.tree-row[aria-expanded]')")
    assert line == (['tree-fold'] if parent else []) + ['name', *expected.split()]


def test_tree_running_draft_stays_visible_through_actions_and_completion(tmp_path, page):
    ref = saved(tmp_path, 'Reference', 1)
    release = threading.Event()

    def finish(_body):
        release.wait(30)
        return [say('finished in the tree')]

    model = FakeResponses([finish, [say('sent the draft')]])
    httpd, _ = e2e.serve(tmp_path, model.url, page, before=NO_POLL)
    try:
        page.eval("$('tree-view').click()")
        page.wait_for("Boolean(document.querySelector('.tree-row'))")
        e2e.send(page, 'Long running turn')
        page.wait_for("view.state?.busy && document.querySelector('.tree-row.current .running') && !view.sending")
        check_line(page, CURRENT, 'running')
        page.eval("window.activeRow = document.querySelector('.tree-row.current'); window.h = activeRow.offsetHeight")
        e2e._type(page, 'draft')
        check_line(page, CURRENT, 'pencil running')
        assert page.eval('activeRow.isConnected && document.activeElement === input && input.selectionStart === 5')
        page.eval('input.select()')
        e2e._type(page, '   ')
        check_line(page, CURRENT, 'running')
        page.eval('input.select()')
        e2e.key(page, 'Backspace', 'Backspace', 8)
        page.eval("attach([new File(['note'], 'note.txt', {type:'text/plain'})])")
        page.wait_for("view.files.length === 1")
        check_line(page, CURRENT, 'pencil running')
        ui.click(page, '#thumbs .file button')
        check_line(page, CURRENT, 'running')
        png = base64.b64encode(e2e.PNG).decode()
        page.eval(f"attach([new File([Uint8Array.from(atob('{png}'), c => c.charCodeAt(0))],"
                  " 'one.png', {type:'image/png'})])")
        page.wait_for('view.images.length === 1')
        check_line(page, CURRENT, 'pencil running')
        ui.click(page, '#thumbs .image-remove')
        check_line(page, CURRENT, 'running')
        assert drop(page, ref.name, '#input')
        check_line(page, CURRENT, 'pencil running')
        ui.click(page, '#thumbs .conversation-chip .icon')
        check_line(page, CURRENT, 'running')
        e2e._type(page, 'save for later')
        page.eval("window.currentRow = document.querySelector('.tree-row.current'); currentRow.focus()")
        ui.key(page, 'Tab')
        assert page.eval("document.activeElement.matches('.tree-new')")
        check_line(page, CURRENT, 'pencil running tree-new x')
        page.eval('input.focus()')
        x, y = page.eval('const rect = currentRow.getBoundingClientRect(); [rect.x + 9, rect.y + 10]')
        page.call('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': x, 'y': y})
        page.wait_for("currentRow.matches(':hover')")
        check_line(page, CURRENT, 'pencil running tree-new x')
        assert page.eval('currentRow.offsetHeight === h')
        ui.click(page, CURRENT + ' .x')
        page.wait_for("Boolean(document.querySelector('.pop'))")
        check_line(page, CURRENT, 'pencil running tree-new x')
        ui.key(page, 'Escape')
        page.eval("currentRow.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true}))")
        page.call('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': 600, 'y': 300})
        page.wait_for("document.activeElement.matches('.pop') && !currentRow.matches(':hover')")
        check_line(page, CURRENT, 'pencil running x')
        page.eval("const ring = currentRow.querySelector('.running'); const angle = getComputedStyle(ring).transform")
        page.wait_for('getComputedStyle(ring).transform !== angle')
        page.call('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-reduced-motion', 'value': 'reduce'}]})
        check_line(page, CURRENT, 'pencil running x', spinning=False)
        ui.key(page, 'Escape')
        page.eval("input.focus(); $('list-view').click()")
        page.wait_for("Boolean(document.querySelector('#project-list .row.current .dot.working'))")
        assert not page.eval("Boolean(document.querySelector('.tree-status, #project-list .row.current .draft'))")
        page.eval("$('tree-view').click()")
        page.wait_for("Boolean(document.querySelector('.tree-row.current'))")
        check_line(page, CURRENT, 'pencil running', spinning=False)
        release.set()
        page.wait_for("!view.state.busy && document.body.textContent.includes('finished in the tree')")
        check_line(page, CURRENT, 'pencil')
        assert page.eval('input.value') == 'save for later'
        ui.click(page, '#send')
        page.wait_for("!view.state.busy && document.body.textContent.includes('sent the draft')")
        assert page.eval('input.value') == ''
        check_line(page, CURRENT, '')
        assert not page.exceptions
    finally:
        release.set()
        e2e.stop(httpd, model)


def test_tree_folded_status_counts_and_narrow_layout(tmp_path, page):
    model = FakeResponses([])
    httpd, _ = e2e.serve(tmp_path, model.url, page, before=NO_POLL)
    try:
        page.eval("$('tree-view').click()")
        page.wait_for('view.overview.tree_revision !== undefined')
        page.eval('''(() => {
          document.documentElement.style.setProperty('--sidebar-width', '210px');
          const sessions = [];
          const add = (id, parent, status = 'idle') => {
            sessions.push({id, parent, title: id.repeat(18), status, busy: status === 'running', updated: 100});
          };
          for (let i = 0; i < 6; i++) add('depth' + i, 'depth' + (i - 1));
          add('root', 'depth5', 'running');
          add('child', 'root');
          add('failure', 'child', 'failed');
          add('nested', 'failure', 'running');
          add('unread', 'nested');
          add('broken', 'root', 'failed');
          add('other', null, 'running');
          Object.assign(drafts, {root: 'pending', failure: 'fix', unread: 'reply'});
          Object.assign(seen, {root: 1, child: 1, failure: 1, unread: 1, broken: 1});
          view.overview.projects = [{name: 'A long project title', path: view.cwd, sessions, count: sessions.length}];
          drawSessions();
        })()''')
        project = '#tree-groups .proj-head'
        root = '.tree-row[data-sid="root"]'
        labels = f"[...document.querySelectorAll('{root} .tree-status')].map(el => el.title)"
        check_line(page, root, 'pencil running')
        check_line(page, '.tree-row[data-sid="failure"]', 'pencil failed')
        unread = '.tree-row[data-sid="unread"]'
        check_line(page, unread, 'pencil checkCircle')
        page.eval("view.treeUI.mergeChanged('unread', true, false); drawSessions()")
        check_line(page, unread, 'pencil mergePending checkCircle')
        page.eval("delete drafts.unread; view.treeUI.draftChanged('unread')")
        check_line(page, unread, 'mergePending checkCircle')
        page.eval("drafts.unread = 'reply'; view.treeUI.draftChanged('unread')")
        check_line(page, unread, 'pencil mergePending checkCircle')
        page.eval("view.treeUI.mergeChanged('unread', false)")
        page.eval(f"document.querySelector('{root}').focus()")
        ui.key(page, 'ArrowLeft')
        assert page.eval('document.activeElement.offsetHeight') == 30
        assert page.eval("document.activeElement.querySelector('.meta').textContent") == '5'
        assert page.eval("$('sessions').scrollWidth === $('sessions').clientWidth")
        assert page.eval("const nameEl = document.activeElement.querySelector('.name'); "
                         "nameEl.scrollWidth > nameEl.clientWidth && "
                         "getComputedStyle(nameEl).textOverflow === 'ellipsis'")
        page.eval("view.treeUI.mergeChanged('child', true, false)")
        check_line(page, root, 'meta pencil checkCircle failed running tree-new x')
        page.eval("view.treeUI.mergeChanged('root', true, false)")
        check_line(page, root, 'meta pencil mergePending checkCircle failed running tree-new x')
        page.eval("delete drafts.root; view.treeUI.draftChanged('root')")
        check_line(page, root, 'meta pencil mergePending checkCircle failed running tree-new x')
        page.eval("drafts.root = 'pending'; view.treeUI.draftChanged('root')")
        page.eval("view.treeUI.mergeChanged('root', false)")
        assert page.eval(labels) == [
            'Unsent draft (3)', 'Finished, unread (2)', 'Conversation failed (2)', 'Running (2)']
        page.eval("freehandLanguage('zh')")
        assert page.eval(labels) == ['未发送的草稿（3）', '已完成，未读（2）', '执行失败（2）', '运行中（2）']
        page.eval(f"document.querySelector('{project}').focus()")
        ui.key(page, 'ArrowLeft')
        check_line(page, project, 'pencil checkCircle failed running tools')
        page.eval("freehandLanguage('en')")
        assert page.eval(labels.replace(root, project)) == [
            'Unsent draft (3)', 'Finished, unread (2)', 'Conversation failed (2)', 'Running (3)']
        ui.key(page, 'ArrowRight')
        check_line(page, project, 'tools')
        page.eval("markSeen('unread', 100); drawSessions()")
        check_line(page, root, 'meta pencil checkCircle failed running')
        assert page.eval(labels)[1] == 'Finished, unread (1)'
        page.eval(f"document.querySelector('{root}').focus()")
        ui.key(page, 'ArrowRight')
        check_line(page, root, 'pencil running tree-new x')
        check_line(page, '.tree-row[data-sid="unread"]', 'pencil')
        assert not page.exceptions
    finally:
        e2e.stop(httpd, model)


def test_tree_draft_updates_folded_ancestors_without_rebuilding_the_drag_source(tmp_path, page):
    parent = saved(tmp_path, 'Parent', 100)
    for i in range(25):
        saved(tmp_path, f'Other {i}', i + 1)
    model = FakeResponses([[say('child ready')]])
    httpd, _ = e2e.serve(tmp_path, model.url, page, before=NO_POLL)
    try:
        page.eval("$('tree-view').click()")
        root = f'.tree-row[data-sid="{parent.name}"]'
        page.wait_for(f"Boolean(document.querySelector('{root}'))")
        page.eval(f"document.querySelector('{root} .tree-new').click()")
        e2e.send(page, 'Child')
        page.wait_for("!view.state?.busy && document.body.textContent.includes('child ready')")
        page.wait_for("view.overview.projects[0].sessions.some(s => s.id === view.session && !s.busy)")
        page.eval(f"document.querySelector('{root}').focus()")
        ui.key(page, 'ArrowLeft')
        page.eval(f'''window.sourceRow = document.querySelector('{root}');
          $('sessions').scrollTop = 80;
          sourceRow.dispatchEvent(new DragEvent('dragstart', {{dataTransfer: new DataTransfer()}}))''')
        e2e._type(page, 'New draft')
        assert page.eval("view.treeDragging && sourceRow.isConnected && $('sessions').scrollTop === 80")
        assert page.eval("sourceRow.querySelector('.pencil').title") == 'Unsent draft (1)'
        page.eval("sourceRow.dispatchEvent(new DragEvent('dragend')); $('sessions').scrollTop = 0")
        project = '#tree-groups .proj-head'
        page.eval(f"document.querySelector('{project}').focus()")
        ui.key(page, 'ArrowLeft')
        check_line(page, project, 'pencil tools')
        page.eval('input.focus(); input.select()')
        e2e.key(page, 'Backspace', 'Backspace', 8)
        check_line(page, project, '')
        page.eval('''attach([{name: 'slow.txt', type: 'text/plain', size: 7,
          text: () => new Promise(resolve => window.finishRead = resolve)}]); $('new').click()''')
        page.wait_for('!view.session')
        page.eval("finishRead('delayed')")
        page.wait_for(f"Boolean(document.querySelector('{project} .pencil'))")
        check_line(page, project, 'pencil')
        assert not page.eval('view.files.length')
        assert not page.exceptions
    finally:
        e2e.stop(httpd, model)


def test_tree_failure_clears_on_open_and_mark_unread_survives_refresh(tmp_path, page):
    parent = saved(tmp_path, 'Parent', 100)
    child = saved(tmp_path, 'Failed child', 101, parent.name)
    (child / '.state').mkdir(exist_ok=True)
    (child / '.state' / 'workbench.json').write_text(json.dumps({'outcome': 'error'}))
    model = FakeResponses([])
    httpd, _ = e2e.serve(tmp_path, model.url, page, before=NO_POLL)
    try:
        root = f'.tree-row[data-sid="{parent.name}"]'
        failed = f'.tree-row[data-sid="{child.name}"]'
        page.eval(f"seen['{child.name}'] = 2; drafts['{child.name}'] = 'fix later'; $('tree-view').click()")
        page.wait_for(f"Boolean(document.querySelector('{failed} .failed'))")
        check_line(page, failed, 'pencil failed')
        ui.click(page, failed + ' .name')
        page.wait_for(f"view.state?.id === '{child.name}' && !document.querySelector('{failed} .failed')")
        page.call('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': 600, 'y': 300})
        page.eval('input.focus()')
        check_line(page, failed, 'pencil')
        assert page.eval('input.value') == 'fix later'

        def mark_unread(selector, label):
            page.eval(f'''document.querySelector('{selector}').dispatchEvent(
              new MouseEvent('contextmenu', {{bubbles:true, cancelable:true}}))''')
            page.wait_for(f"[...document.querySelectorAll('.pop button')].some(b => b.textContent === '{label}')")
            ui.click(page, '.pop button:nth-child(2)')
            page.call('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': 600, 'y': 300})
            page.eval('input.focus()')

        page.eval("freehandLanguage('zh')")
        mark_unread(failed, '标记未读')
        check_line(page, failed, 'pencil failed')
        page.eval('loadOverview().then(() => true)')
        check_line(page, failed, 'pencil failed')
        page.eval(f"document.querySelector('{root}').focus()")
        ui.key(page, 'ArrowLeft')
        check_line(page, root, 'meta pencil failed tree-new x')
        ui.key(page, 'ArrowRight')
        page.eval("freehandLanguage('en')")
        mark_unread(root, 'Mark as unread')
        check_line(page, root, 'checkCircle')
        assert page.eval('view.session') == child.name
        ui.click(page, failed + ' .name')
        page.wait_for(f"!document.querySelector('{failed} .failed')")
        page.eval(f"document.querySelector('{root}').focus()")
        ui.key(page, 'ArrowLeft')
        check_line(page, root, 'meta pencil checkCircle tree-new x')
        assert not model.requests and not page.exceptions
    finally:
        e2e.stop(httpd, model)


def contrast(rgb_a, rgb_b):
    def luminance(rgb):
        channels = [int(value) / 255 for value in re.findall(r'\d+', rgb)[:3]]
        linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in channels]
        return .2126 * linear[0] + .7152 * linear[1] + .0722 * linear[2]

    high, low = sorted((luminance(rgb_a), luminance(rgb_b)), reverse=True)
    return (high + .05) / (low + .05)


def project_dividers(page):
    return page.eval("""[...document.querySelectorAll('#tree-groups > .proj')].map(group => {
      const rule = getComputedStyle(group, '::before'), rect = group.getBoundingClientRect();
      const matrix = /matrix\\(1, 0, 0, 1, 0, (-?[\\d.]+)\\)/.exec(rule.transform);
      const shift = matrix ? parseFloat(matrix[1]) : 0;
      const top = rect.top + parseFloat(rule.top) + shift;
      return {content: rule.content, color: rule.backgroundColor, height: parseFloat(rule.height),
        top, bottom: top + parseFloat(rule.height), left: rect.left + parseFloat(rule.left),
        right: rect.right - parseFloat(rule.right), pointer: rule.pointerEvents,
        position: rule.position, after: getComputedStyle(group, '::after').content};
    })""")


def test_project_dividers_appear_only_between_adjacent_tree_projects(tmp_path, page):
    alpha, beta = tmp_path / 'alpha', tmp_path / 'beta'
    alpha.mkdir()
    beta.mkdir()
    root = saved(alpha, 'Alpha root', 3)
    child = saved(alpha, 'Alpha child', 2, root.name)
    saved(beta, 'Beta root', 1)
    model = FakeResponses([])
    httpd, _ = e2e.serve(alpha, model.url, page)
    try:
        page.eval("$('tree-view').click()")
        page.wait_for("document.querySelectorAll('#tree-groups > .proj').length === 2"
                      " && document.querySelectorAll('.tree-row').length === 3")
        assert page.eval("[...document.querySelectorAll('#tree-groups > .proj > .proj-head .name')]"
                         ".map(n => n.textContent)") == ['alpha', 'beta']
        assert page.eval(f"Boolean(document.querySelector('.tree-row[data-sid=\"{child.name}\"]'))")
        assert page.eval("""[...document.querySelectorAll('#tree-groups .tree-children')].every(
          n => getComputedStyle(n).borderTopStyle === 'none'
            && getComputedStyle(n).borderBottomStyle === 'none')""")
        initial_side = page.eval("getComputedStyle($('side')).backgroundColor")

        for theme, expected_line in [('light', 'rgb(161, 161, 170)'), ('dark', 'rgb(255, 255, 255)')]:
            page.eval(f"applyTheme('{theme}')")
            expected_side = 'rgb(20, 20, 23)' if theme == 'dark' else 'rgb(247, 247, 248)'
            page.wait_for(f"getComputedStyle($('side')).backgroundColor === {expected_side!r}")
            boxes = page.eval("""[...document.querySelectorAll('#tree-groups > .proj')].map(g => {
              const r = g.getBoundingClientRect();
              return [r.top, r.bottom, r.left, r.right];
            })""")
            first, second = project_dividers(page)
            assert first['content'] == 'none' and first['after'] == 'none'
            assert second['after'] == 'none'
            assert second['content'] != 'none' and second['height'] == 1
            assert second['position'] == 'absolute' and second['pointer'] == 'none'
            assert second['color'] == expected_line
            side_box = page.eval("""(() => {
              const s = $('side'), r = s.getBoundingClientRect();
              return [r.left, r.right - parseFloat(getComputedStyle(s).borderRightWidth)];
            })()""")
            assert second['left'] == pytest.approx(side_box[0], abs=.01)
            assert second['right'] == pytest.approx(side_box[1], abs=.01)
            gap_center = (boxes[0][1] + boxes[1][0]) / 2
            assert (second['top'] + second['bottom']) / 2 == pytest.approx(gap_center, abs=.01)
            assert boxes[0][1] < second['top'] < second['bottom'] < boxes[1][0]
            side, hair = page.eval("(() => { const s = getComputedStyle($('side'));"
                                   " return [s.backgroundColor, s.borderRightColor]; })()")
            assert contrast(second['color'], side) > contrast(hair, side) * 1.5
            assert contrast(second['color'], side) >= 2
            # The full-width tree divider must not move project heads or rows inside the sidebar.
            assert boxes[1][2] == pytest.approx(side_box[0] + 12, abs=.01)

        ui.review_screenshots(page, 'tree-project-dividers')
        page.eval("applyTheme('system')")
        page.wait_for(f"getComputedStyle($('side')).backgroundColor === {initial_side!r}")

        for selector in ['#tree-groups > .proj:nth-child(1) .proj-head',
                         '#tree-groups > .proj:nth-child(2) .proj-head']:
            ui.click(page, selector)
            page.wait_for(f"document.querySelector('{selector}').getAttribute('aria-expanded') === 'false'")
            groups = project_dividers(page)
            assert groups[0]['content'] == 'none' and groups[1]['content'] != 'none'
            assert groups[0]['after'] == 'none' and groups[1]['after'] == 'none'
            ui.click(page, selector)
            page.wait_for(f"document.querySelector('{selector}').getAttribute('aria-expanded') === 'true'")

        page.eval("$('list-view').click()")
        page.wait_for("!$('projects').hidden && document.querySelectorAll('#project-list .proj').length === 2")
        assert page.eval("""[...document.querySelectorAll('#project-list .proj')].every(group =>
          getComputedStyle(group, '::before').content === 'none'
            && getComputedStyle(group, '::after').content === 'none')""")
        assert not page.exceptions
    finally:
        e2e.stop(httpd, model)


def test_single_project_tree_leaves_no_project_divider(tmp_path, page):
    alpha = tmp_path / 'alpha'
    alpha.mkdir()
    saved(alpha, 'Only project', 1)
    model = FakeResponses([])
    httpd, _ = e2e.serve(alpha, model.url, page)
    try:
        page.eval("$('tree-view').click()")
        page.wait_for("document.querySelectorAll('#tree-groups > .proj').length === 1")
        groups = project_dividers(page)
        assert groups[0]['content'] == 'none' and groups[0]['after'] == 'none'
        assert not page.exceptions
    finally:
        e2e.stop(httpd, model)
