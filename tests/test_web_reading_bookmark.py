"""Reading bookmarks survive switching, reflow and a new server without storing message content."""
from __future__ import annotations

import json
import threading

from browser_ui import click
from freehand import server
import test_web_timeline as timeline
from test_web_reading_position import append_turns

page = timeline.page


def reopen(page, folder):
    page.eval(f"openSession('{folder.name}').then(() => true)")
    page.wait_for(f"view.session === '{folder.name}' && !!log.timelinePage && !log.timelinePage.restoring")
    timeline.next_paint(page)


def long_reply(page, tmp_path, count=20, n=5):
    events = timeline.history(count)
    events[n * 3 + 1]['text'] = '\n\n'.join(f'Reading paragraph {i}: ' + 'Text to wrap. ' * 14 for i in range(40))
    return timeline.paged_chat(page, tmp_path, count, events=events)


def read_paragraph(page, n=5):
    click(page, timeline.turn_target(page, n))
    page.wait_for(f"document.activeElement.dataset.n === '{n}'")
    page.eval("""window.para = () => [...log.querySelectorAll('.say p')].find(p =>
        p.textContent.startsWith('Reading paragraph 12:'));
        window.relative = node => node.getBoundingClientRect().top - log.getBoundingClientRect().top;
        log.scrollTop += relative(para()) - 17; followScroll()""")
    timeline.next_paint(page)
    return page.eval('relative(para())')


def test_switch_restores_each_conversation_and_bottom_follows_latest(page, tmp_path):
    a = long_reply(page, tmp_path)
    top = read_paragraph(page)
    b = timeline.paged_chat(page, tmp_path, 15)
    assert page.eval('view.stuck && fromBottom() < 2')
    timeline.wheel(page, -250)
    page.wait_for('!view.stuck && fromBottom() >= 249')
    distance = page.eval('fromBottom()')
    append_turns(a, 20)
    reopen(page, a)
    assert abs(page.eval('relative(para())') - top) < 2
    assert page.eval("!view.stuck && view.unseenContent && !$('latest').hidden")
    assert page.eval("!log.querySelector('.timeline-landing')")
    reopen(page, b)
    assert abs(page.eval('fromBottom()') - distance) < 2
    click(page, '#latest')
    page.wait_for('view.stuck && fromBottom() < 2')
    reopen(page, a)
    append_turns(b, 15)
    reopen(page, b)
    assert page.eval("view.stuck && fromBottom() < 2 && log.textContent.includes('Answer 16')")


def test_reopened_server_and_narrower_viewport_restore_same_character(page, tmp_path):
    a = long_reply(page, tmp_path)
    read_paragraph(page)
    paragraph, offset, top = page.eval("""(() => {
      log.scrollTop += 45; followScroll();
      const {range, element} = readingPosition();
      const index = [...element.querySelectorAll('p')].indexOf(range.startContainer.parentElement);
      return [index, range.startOffset, relative(range)];
    })()""")
    assert paragraph >= 12 and offset > 0
    page.eval('clearSession()')
    page.wait_for(f"api('/api/sessions/{a.name}?page=recent').then(data => !!data.reading)")
    saved = json.loads((a / 'reading-position.json').read_text())
    assert saved['turn'] == 5 and all(type(value) is int for value in saved.values())
    httpd, hub = server.make_server(tmp_path, 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        page.set_viewport(500, 780)
        page.navigate(server.address(httpd, hub))
        page.wait_for('Boolean(view.overview)')
        reopen(page, a)
        after = page.eval("""(() => {
          const p = log.querySelector('.you[data-n="5"] + .say').querySelectorAll('p')[INDEX];
          const r = document.createRange(); r.setStart(p.firstChild, OFFSET); r.setEnd(p.firstChild, OFFSET + 1);
          return r.getBoundingClientRect().top - log.getBoundingClientRect().top;
        })()""".replace('INDEX', str(paragraph)).replace('OFFSET', str(offset)))
        assert abs(after - top) < 2
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_expired_bookmark_stops_at_oldest_visible_turn(page, tmp_path):
    a = timeline.paged_chat(page, tmp_path, 64)
    click(page, '.timeline-mark:first-child')
    page.wait_for('log.scrollTop === 0 && !view.stuck')
    page.eval('clearSession()')
    append_turns(a, 64, 3)
    reopen(page, a)
    assert page.eval("log.scrollTop === 0 && log.querySelector('.you').dataset.n === '3' && !log.timelinePage.before")
    assert page.eval('!view.stuck && view.unseenContent')


def test_interrupted_restore_cannot_displace_new_scroll_or_new_session(page, tmp_path):
    a = long_reply(page, tmp_path)
    read_paragraph(page)
    b = timeline.paged_chat(page, tmp_path, 8)
    page.eval("""window.realApi = api; api = async (url,...args) => {
        const data = await realApi(url,...args);
        if (url.includes('history?around=5&')) await new Promise(resolve => {window.release = resolve});
        return data;
    }; true""")
    for switch in [True, False]:
        page.eval(f"window.release=null; void openSession('{a.name}')")
        page.wait_for('!!window.release')
        if switch:
            reopen(page, b)
        else:
            timeline.wheel(page, -150)
            page.wait_for('fromBottom() >= 149')
        page.eval('window.before = log.scrollTop; release()')
        timeline.next_paint(page)
        assert page.eval('log.scrollTop === before && !log.timelinePage.range')
        assert page.eval('view.session') == (b if switch else a).name


def test_reload_and_more_text_in_same_turn_keep_the_reading_line(page, tmp_path):
    folder = long_reply(page, tmp_path, count=3, n=2)
    top = read_paragraph(page, 2)
    page.wait_for(f"api('/api/sessions/{folder.name}?page=recent').then(d => d.reading?.turn === 2)")
    page.call('Page.reload')
    page.wait_for(f"typeof view !== 'undefined' && view.session === '{folder.name}' && !view.stuck")
    page.wait_for("!!log.timelinePage && !log.timelinePage.restoring && !log.classList.contains('arriving')")
    y = """[...log.querySelectorAll('.say p')].find(p=>p.textContent.startsWith('Reading paragraph 12:'))
             .getBoundingClientRect().top - log.getBoundingClientRect().top"""
    assert abs(page.eval(y) - top) < 2
    page.eval('clearSession()')
    journal = folder / 'log/journal.jsonl'
    lines = journal.read_text().splitlines()
    more = json.loads(lines[-2])
    more['text'] += '\n\nExtra words in the same reply.'
    lines[-2] = json.dumps(more)
    journal.write_text('\n'.join(lines) + '\n')
    reopen(page, folder)
    assert abs(page.eval(y) - top) < 2
    assert page.eval("view.unseenContent && !$('latest').hidden && !view.stuck")
    page.eval("show({type:'text',delta:'Streaming more '.repeat(120)}); scheduleRender()")
    page.wait_for('!view.pendingRender')
    assert abs(page.eval(y) - top) < 2


def test_sliced_reply_restores_after_loading_only_needed_pages(page, tmp_path):
    events = timeline.history(10)
    events[4:4] = [{'type': 'assistant', 'text': f'old block {i}', 'at': 1732500121} for i in range(220)]
    a = timeline.paged_chat(page, tmp_path, 10, events=events)
    click(page, timeline.turn_target(page, 1))
    page.wait_for("log.textContent.includes('old block 20')")
    page.eval('loadHistoryEdge(log.timelinePage, log.timelinePage.range.gap).then(()=>true)')
    top = page.eval("""(() => {
      window.markerY = () => [...log.querySelectorAll('.say p')].find(p => p.textContent === 'old block 119')
        .getBoundingClientRect().top - log.getBoundingClientRect().top;
      log.scrollTop += markerY() - 24; followScroll(); return markerY();
    })()""")
    page.eval('clearSession(); performance.clearResourceTimings()')
    reopen(page, a)
    assert abs(page.eval('markerY()') - top) < 2
    assert page.eval("!view.stuck && !!log.timelinePage.range && !log.textContent.includes('old block 215')")


def test_replaced_question_does_not_inherit_the_old_bookmark(page, tmp_path):
    a = long_reply(page, tmp_path)
    read_paragraph(page)
    page.eval('clearSession()')
    journal = a / 'log/journal.jsonl'
    lines = journal.read_text().splitlines()
    lines[15] = json.dumps({'kind': 'user', 'text': 'Different question', 'ts': 1732520202})
    journal.write_text('\n'.join(lines) + '\n')
    reopen(page, a)
    assert page.eval('view.stuck && fromBottom() < 2')


def test_a_reconnect_snapshot_keeps_an_already_saved_bookmark(page, tmp_path):
    a = long_reply(page, tmp_path)
    top = read_paragraph(page)
    page.wait_for(f"api('/api/sessions/{a.name}?page=recent').then(d => d.reading?.turn === 5)")
    page.eval("""api(at('').slice(0, -1) + '?page=recent').then(data => {
      const {state, history, before, total} = data;
      view.stream.onmessage({data: JSON.stringify({type: 'hello', state, snapshot: {history, before, total}})});
      return true;
    })""")
    page.wait_for("!!para() && !log.timelinePage.restoring")
    assert abs(page.eval('relative(para())') - top) < 2


def test_clipped_tail_restores_from_end_without_loading_earlier_slices(page, tmp_path):
    a = timeline.paged_chat(page, tmp_path, 1, long_tail=True)
    page.eval("""window.markerY = () => [...log.querySelectorAll('.say p')]
        .find(p => p.textContent === 'long answer 130').getBoundingClientRect().top - log.getBoundingClientRect().top;
        log.scrollTop += markerY() - 24; followScroll()""")
    timeline.next_paint(page)
    top = page.eval('markerY()')
    page.eval('clearSession(); performance.clearResourceTimings()')
    reopen(page, a)
    assert abs(page.eval('markerY()') - top) < 2
    assert page.eval("!performance.getEntriesByType('resource').some(r => r.name.includes('/history?'))")
