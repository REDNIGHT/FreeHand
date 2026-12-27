"""Inline transcript quotes in a real browser with a disposable session and an offline provider."""
import json

from browser_ui import key
from fakes import FakeResponses, say
from freehand import server
from test_web_e2e import CDPPage
import test_web_e2e_more as e2e
import test_web_timeline as timeline

page = e2e.page


def select(page, selector, drag=False):
    page.eval(f"window.sourceNode = log.querySelector({json.dumps(selector)}); true")
    if drag:
        x, end, y = page.eval("""(() => {
          const range = new Range(); range.selectNodeContents(sourceNode);
          const r = range.getBoundingClientRect(); return [r.left + 1, r.right - 1, r.top + r.height / 2];
        })()""")
        for kind, pos in [('mousePressed', x), ('mouseMoved', end), ('mouseReleased', end)]:
            page.call('Input.dispatchMouseEvent', {'type': kind, 'x': pos, 'y': y, 'button': 'left',
                                                   'buttons': 0 if kind == 'mouseReleased' else 1, 'clickCount': 1})
    else:
        page.eval("input.blur(); getSelection().selectAllChildren(sourceNode); "
                  "sourceNode.dispatchEvent(new MouseEvent('mouseup', {bubbles:true,button:0}))")
    timeline.next_paint(page)
    return page.eval('getSelection().toString()')


def test_space_quotes_once_at_caret_preserves_draft_and_reading(page, tmp_path):
    httpd, hub = e2e.serve(tmp_path, '', page)
    try:
        timeline.paged_chat(page, tmp_path, 9)
        page.eval("freehandLanguage('zh'); setInput('前面后面', 2); grow(); log.scrollTop -= 250")
        page.wait_for('!view.stuck')
        page.eval("window.originalTop = log.scrollTop; true")
        which = page.eval("[...log.querySelectorAll('.say p')].findIndex(p => "
                          "p.getBoundingClientRect().top > log.getBoundingClientRect().top + 80)")
        page.eval(f"log.querySelectorAll('.say p')[{which}].classList.add('selected-line')")
        text = select(page, '.selected-line', drag=True)
        assert text and page.eval("document.querySelector('.quote-hint')?.textContent.includes('空格')")
        key(page, ' ')
        page.wait_for("!!document.querySelector('#command-marks .quote-chip')", timeout=3)
        assert page.eval("document.activeElement === input && input.value.startsWith('前面') && "
                         "input.value.endsWith('后面') && !document.querySelector('.quote-hint')")
        assert page.eval("document.querySelector('.quote-chip').title") == text
        e2e._type(page, '继续')
        assert page.eval("input.value.endsWith('继续后面') && log.scrollTop === originalTop && !view.stuck")
        select(page, '.selected-line', drag=True)
        assert not page.eval("!!document.querySelector('.quote-hint')")
        key(page, ' ')
        assert page.eval("document.querySelectorAll('#command-marks .quote-chip').length") == 2
        e2e._press(page, 'Backspace', 8)
        assert page.eval("document.querySelectorAll('#command-marks .quote-chip').length") == 1
        page.eval("document.querySelector('#command-marks .quote-chip button').click()")
        assert page.eval('input.value') == '前面继续后面'
        page.eval("document.execCommand('undo')")
        assert page.eval("document.querySelector('#command-marks .quote-chip').title") == text
        page.eval("document.execCommand('redo')")
        e2e._type(page, f'❝{text}❞')
        assert not page.eval("draftText().includes('<q>')")
        assert not page.exceptions
    finally:
        e2e.stop(httpd)


def test_quote_round_trip_commands_and_history(page, tmp_path, isolated_home):
    commands = isolated_home / 'commands'
    commands.mkdir(parents=True, exist_ok=True)
    (commands / 'collect.md').write_text('Collect [$ARGUMENTS]')
    srv = FakeResponses([[say('first')], [say('received')]])
    httpd, hub = e2e.serve(tmp_path, srv.url, page)
    try:
        e2e._type(page, 'Start')
        key(page, 'Enter')
        page.wait_for("view.state && !view.state.busy && log.innerText.includes('first')")
        raw = '很长的引用内容只需要显示开头的几个字，保留完整选中的内容。\n  /collect hidden </q> & more'
        page.eval(f"log.querySelector('.say p').textContent = {json.dumps(raw)}; setInput('/collect '); grow()")
        selected = select(page, '.say p')
        key(page, ' ')
        page.wait_for("!!document.querySelector('#command-marks .quote-chip')", timeout=3)
        preview = f'❝{selected[:10]}…❞'
        label = page.eval("document.querySelector('#command-marks .quote-chip').textContent")
        assert label.replace('\u2063', '') == preview
        assert not page.eval("input.value.includes('hidden')")
        e2e._type(page, '解释一下')
        page.eval("keepDraft(); saveDrafts(); window.sid = view.session; clearSession(); true")
        page.eval("openSession(window.sid).then(()=>true)")
        assert page.eval("document.querySelector('#command-marks .quote-chip').title") == selected
        key(page, 'Enter')
        page.wait_for("!view.state.busy && log.innerText.includes('received')")
        sent = srv.requests[-1]['input'][-1]['content'][0]['text']
        assert sent.count('Collect [') == 1 and '<q>' in sent
        assert '/collect hidden &lt;/q&gt; &amp; more</q>' in sent and '解释一下' in sent
        page.eval("openSession(window.sid).then(()=>true)")
        assert page.eval("log.querySelector('.you .quote-chip').textContent") == preview
        assert page.eval("log.querySelector('.you .quote-chip').title") == selected
        assert page.eval("!log.innerText.includes('<q>') && log.innerText.includes('解释一下')")
        assert not page.exceptions
    finally:
        e2e.stop(httpd, srv)


def test_quote_keeps_literal_paths_and_distinct_tails_and_restores_failed_send(page, tmp_path):
    httpd, hub = e2e.serve(tmp_path, '', page)
    try:
        timeline.paged_chat(page, tmp_path, 4)
        first = 'The same long initial sentence.\n\n/tmp/example.py\n\nFirst tail'
        second = 'The same long initial sentence. Second tail'
        for text in (first, second):
            page.eval(f"log.querySelector('.say').replaceChildren(el('pre','sample',{json.dumps(text)}))")
            assert select(page, '.sample') == text
            key(page, ' ')
        page.eval("window.sentText = draftText(); window.realApi = api; "
                  "api = (url,...a) => url.endsWith('/message') ? Promise.reject(Error('offline')) : realApi(url,...a);"
                  "send().then(()=>true)")
        assert page.eval("draftText() === sentText && !view.files.length")
        labels = page.eval("[...document.querySelectorAll('#command-marks .quote-chip')].map(n=>n.title)")
        assert labels == [first, second]
        page.eval("show({type:'user',n:4,text:sentText});true")
        assert page.eval("log.querySelectorAll('.you .quote-chip').length === 2 && !log.querySelector('.sent-file')")
        assert not page.exceptions
    finally:
        e2e.stop(httpd)


def test_space_does_not_steal_typing_ime_or_other_selections(page, tmp_path):
    httpd, hub = e2e.serve(tmp_path, '', page)
    try:
        timeline.paged_chat(page, tmp_path, 4)
        select(page, '.you .text')
        assert page.eval("document.dispatchEvent(new KeyboardEvent('keydown', "
                         "{key:' ',isComposing:true,bubbles:true,cancelable:true}))")
        assert not page.eval('input.value')
        key(page, ' ')
        assert page.eval("document.querySelectorAll('.quote-chip').length") == 1
        e2e._type(page, 'a')
        key(page, ' ')
        assert page.eval("input.value.endsWith('a ')")
        page.eval("input.blur(); getSelection().selectAllChildren($('title'))")
        key(page, ' ')
        assert page.eval("document.querySelectorAll('.quote-chip').length") == 1
        assert not page.exceptions
    finally:
        e2e.stop(httpd)


def test_hint_once_per_window_not_per_selection_or_conversation(page, tmp_path, chrome_binary):
    httpd, hub = e2e.serve(tmp_path, '', page)
    try:
        timeline.paged_chat(page, tmp_path, 5)
        select(page, '.you .text')
        assert page.eval("!!document.querySelector('.quote-hint')")
        timeline.paged_chat(page, tmp_path, 7)
        page.eval("getSelection().removeAllRanges()")
        timeline.next_paint(page)
        select(page, '.you .text')
        assert not page.eval("!!document.querySelector('.quote-hint')")
        sid = page.eval('view.session')
        page.call('Page.reload')
        page.wait_for("!!document.querySelector('#log .you') && !getSelection().toString()")
        select(page, '.you .text')
        assert not page.eval("!!document.querySelector('.quote-hint')")
        other = CDPPage(chrome_binary)
        try:
            other.navigate(server.address(httpd, hub) + '#' + sid)
            other.wait_for("!!document.querySelector('#log .you')")
            select(other, '.you .text')
            assert other.eval("!!document.querySelector('.quote-hint')")
            assert not other.exceptions
        finally:
            other.close()
    finally:
        e2e.stop(httpd)
