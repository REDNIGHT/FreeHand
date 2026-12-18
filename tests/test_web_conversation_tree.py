"""Exercise tree drops, references and child creation in a real browser with a local scripted model."""
from __future__ import annotations

import json
import threading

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
        assert not drop(page, a.name, f'.tree-row[data-sid="{c.name}"]')
        assert not page.eval("Boolean(document.querySelector('.tree-fold'))")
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
        assert page.eval(menu) == ['New child conversation', 'Rename', 'Archive', 'Delete']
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
        assert labels == ['New child conversation', 'Rename', 'Archive', 'Delete']
        e2e.key(page, 'Escape', 'Escape', 27)
        page.eval("const parentRow = document.querySelector('.tree-row'); parentRow.focus(); parentRow.click()")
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
