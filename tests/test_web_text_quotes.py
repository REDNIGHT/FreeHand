"""Inline transcript quotes in a real browser with a disposable session and an offline provider."""
import base64
import json

from browser_ui import click, key, review_screenshots
from fakes import FakeResponses, say
from test_conversation_tree import saved
import test_web_e2e_more as e2e
import test_web_timeline as timeline

page = e2e.page


def drag_between(page, start, end, button='left', modifiers=0):
    buttons = 4 if button == 'middle' else 1
    for kind, (x, y) in [('mousePressed', start), ('mouseMoved', end), ('mouseReleased', end)]:
        page.call('Input.dispatchMouseEvent', {'type': kind, 'x': x, 'y': y, 'button': button,
                                               'buttons': 0 if kind == 'mouseReleased' else buttons,
                                               'modifiers': modifiers, 'clickCount': 1})


def image_edges(page, selector):
    return page.eval(f"""(() => {{
      const r = log.querySelector({json.dumps(selector)}).getBoundingClientRect();
      return [[r.left + 4, r.y + r.height / 2], [r.right - 4, r.y + r.height / 2]];
    }})()""")


def select(page, selector, drag=False):
    page.eval(f"window.sourceNode = log.querySelector({json.dumps(selector)}); true")
    if drag:
        x, end, y = page.eval("""(() => {
          const range = new Range(); range.selectNodeContents(sourceNode);
          const r = range.getBoundingClientRect(); return [r.left + 1, r.right - 1, r.top + r.height / 2];
        })()""")
        drag_between(page, (x, y), (end, y))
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
        assert text and not page.eval("!!document.querySelector('.quote-hint')")
        key(page, ' ')
        page.wait_for("!!document.querySelector('#command-marks .quote-chip')", timeout=3)
        assert page.eval("document.activeElement === input && input.value.startsWith('前面') && "
                         "input.value.endsWith('后面') && !document.querySelector('.quote-hint')")
        assert page.eval("draftQuotes(input.value)[0].raw") == text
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
        assert page.eval("draftQuotes(input.value)[0].raw") == text
        page.eval("document.execCommand('redo')")
        e2e._type(page, f'❝{text}❞')
        assert not page.eval("draftText().includes('<q>')")
        assert not page.exceptions
    finally:
        e2e.stop(httpd)


def test_reuse_sent_references_after_reload(page, tmp_path):
    title = '同名对话'
    a, b = [saved(tmp_path, title, n) for n in (1, 2)]
    raw = '引用的原文比摘要长得多。\n保留 <标记> & /review'
    region = '/project/test.gif\n480 × 240 px\nRegion (px, top-left origin): x=1, y=2, width=80, height=60'
    region += '\n@ 0:01.250 · Frame 3/12'
    srv = FakeResponses([[say('已收到')], [say('已复用')]])
    httpd, _ = e2e.serve(tmp_path, srv.url, page)
    try:
        page.eval(f"""setInput('比较🔍' + conversationTag('{b.name}', '{title}')
          + '和' + conversationTag('{a.name}', '{title}')
          + '，参考' + quoteValue({json.dumps(raw)}) + '\\n以及' + quoteValue({json.dumps(region)}) + '再检查。'); grow()""")
        original = page.eval('draftText()')
        key(page, 'Enter')
        page.wait_for("!view.state?.busy && log.innerText.includes('已收到')")
        sid = page.eval('view.session')
        page.call('Page.reload')
        page.wait_for("document.querySelectorAll('.you .text [data-conversation]').length === 2")

        # Dragging a chip recovers its value, not the visible label or another chat with the same name.
        for selector, value in [('.you .reference .raw', b.name), ('.you .quote-chip', raw)]:
            assert select(page, selector, drag=True)
            assert not page.eval("!!document.querySelector('.draft-quote-detail')")
            key(page, ' ')
            assert page.eval('view.session') == sid
            assert page.eval('draftQuotes(input.value).map(q => q.conversation || q.raw)') == [value]
            page.eval("document.execCommand('undo')")

        page.eval("input.blur(); window.msg = log.querySelector('.you .text'); "
                  "getSelection().setBaseAndExtent(msg.firstChild, 0, msg.firstChild, 2)")
        key(page, ' ')
        assert page.eval('draftText().trim()') == '<q>比较</q>'
        page.eval("setInput(''); input.blur(); getSelection().setBaseAndExtent("
                  "msg.firstChild, 1, msg.lastChild, msg.lastChild.length - 1)")
        click(page, '.you .quote-chip', button='right')
        click(page, '.quote-menu .add-quote')
        assert page.eval('draftText()') == original[1:-1]

        page.eval("setInput('前后', 1); grow()")
        select(page, '.you .text')
        key(page, ' ')
        assert page.eval('draftText()') == '前' + original + '后'
        assert page.eval('draftQuotes(input.value).map(q => q.conversation || q.raw)') == [b.name, a.name, raw, region]
        assert page.eval('document.activeElement === input && input.selectionEnd === input.value.length - 1')
        page.eval("document.execCommand('undo')")
        assert page.eval('draftText()') == '前后'
        page.eval("document.execCommand('redo')")
        e2e._type(page, '补充')
        key(page, 'Enter')
        page.wait_for("!view.state?.busy && log.innerText.includes('已复用')")
        sent = srv.requests[-1]['input'][-1]['content'][0]['text']
        assert sent.startswith('前比较🔍') and sent.endswith('再检查。补充后')
        assert sent.index(b.name) < sent.index(a.name) and sent.count('<q>') == 2
        assert '保留 &lt;标记&gt; &amp; /review' in sent and region in sent
        click(page, '.you .reference')
        assert page.eval('view.session') == sid
        assert page.eval("document.querySelector('.draft-quote-detail .raw').textContent") == title
        click(page, '.draft-quote-detail button')
        page.wait_for(f"view.session === '{b.name}'")
        assert not page.exceptions
    finally:
        e2e.stop(httpd, srv)


def test_click_draft_quotes_for_details_without_changing_commands_or_draft(page, tmp_path):
    httpd, _ = e2e.serve(tmp_path, '', page)
    try:
        page.eval("loadCommands().then(() => true)")
        raw = '选中图片后按空格插入引用。\n框选区域时，保留原图坐标。'
        image = '/project/design.png\n480 × 240 px\n框选区域 (像素，左上角为原点): x=20, y=30, width=80, height=60'
        page.eval(f"""freehandLanguage('zh');
          view.commands = [{{name:'plan', kind:'file'}}, {{name:'review', kind:'skill'}}];
          setInput('/plan /review 请参考 ' + quoteValue({json.dumps(raw)}) + ' ' + quoteValue({json.dumps(image)})
            + ' ' + conversationTag('notes', '界面交互设计和验收记录')); grow(); true""")
        draft = page.eval('draftText()')
        first = '#command-marks .quote-chip'
        detail = "document.querySelector('.draft-quote-detail .raw')?.textContent"
        assert page.eval("[...$('command-marks').children].every(n => !n.title)")
        assert page.eval("[...$('command-marks').querySelectorAll('.file,.skill')].length === 2 && "
                         "!$('command-marks').querySelector('.file [aria-expanded],.skill [aria-expanded]')")
        x, y = page.eval("""(() => { const r = $('command-marks').querySelector('.quote-chip').getBoundingClientRect();
          return [r.x + r.width / 2, r.y + r.height / 2]; })()""")
        page.call('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': x, 'y': y})
        assert not page.eval(detail)
        click(page, first)
        assert page.eval(detail) == raw
        assert page.eval("input.selectionStart === draftQuotes(input.value)[0].end")
        review_screenshots(page, 'draft-quote-detail')
        click(page, first)
        assert not page.eval(detail)
        click(page, first)
        click(page, first + ' + .quote-chip')
        assert page.eval(detail) == image
        page.eval("getSelection().selectAllChildren(document.querySelector('.draft-quote-detail'))")
        assert page.eval('getSelection().toString()') == image
        click(page, '#command-marks [data-conversation]')
        assert page.eval(detail) == '界面交互设计和验收记录'
        key(page, 'Escape')
        assert not page.eval(detail) and page.eval('draftText()') == draft
        assert page.eval('document.activeElement === input')
        click(page, first)
        click(page, '#input')
        assert not page.eval(detail)
        click(page, first)
        click(page, first + ' button')
        assert not page.eval(detail) and raw not in page.eval('draftText()')
        page.set_viewport(390, 700)
        page.eval("setInput(quoteValue('检查很长的记录。\\n'.repeat(50))); grow()")
        timeline.next_paint(page)
        click(page, first)
        assert page.eval("""(() => {
          const card = document.querySelector('.draft-quote-detail'), r = card.getBoundingClientRect();
          return r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight
            && card.scrollHeight > card.clientHeight;
        })()""")
        e2e._type(page, '继续')
        assert not page.eval(detail) and page.eval("draftText().endsWith('继续')")
        assert not page.exceptions
    finally:
        e2e.stop(httpd)


def image_pair(tmp_path):
    diagram = tmp_path / 'design.svg'
    diagram.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="240" height="96">'
                       '<rect width="240" height="96" fill="#e9efff"/>'
                       '<circle cx="48" cy="48" r="27" fill="#496be5"/>'
                       '<path d="M96 36h120M96 60h80" stroke="#7484ba" stroke-width="10"/></svg>')
    other = tmp_path / 'variant.svg'
    other.write_text(diagram.read_text().replace('496be5', '16a085').replace('e9efff', 'e2f6f0'))
    return diagram, other


def test_middle_and_alt_drag_quote_one_region_in_original_pixels(page, tmp_path):
    diagram, _ = image_pair(tmp_path)
    srv = FakeResponses([[say('![设计稿](design.svg) ![对照图](variant.svg)')], [say('收到')]])
    httpd, _ = e2e.serve(tmp_path, srv.url, page)
    try:
        page.eval("freehandLanguage('zh')")
        e2e.send(page, '请展示设计稿')
        page.wait_for("view.state && !view.state.busy && !!log.querySelector('.say img.md-img')?.naturalWidth")
        click(page, '.say img.md-img')
        page.wait_for("picture.open && !picture.querySelector('.picture-copy').disabled")
        assert not page.eval("!!picture.querySelector('.quote-hint')")
        area = """(() => {
          const frame = document.querySelector('.picture-region');
          const r = frame.parentElement.querySelector('img').getBoundingClientRect();
          const b = frame.getBoundingClientRect();
          return [(b.left-r.left)/r.width*240, (b.top-r.top)/r.height*96,
                  b.width/r.width*240, b.height/r.height*96].map(Math.round);
        })()"""
        points = page.eval("""(() => {
          const r = picture.querySelector('.picture-stage img').getBoundingClientRect();
          return [[16,16], [80,80], [90,24], [222,72]].map(([x,y]) => [r.x+x*r.width/240, r.y+y*r.height/96]);
        })()""")
        a, b, c, d = points
        drag_between(page, a, b, 'middle')
        assert page.eval(area) == [16, 16, 64, 64]
        click(page, '.picture-stage img', button='middle')
        assert not page.eval("!!picture.querySelector('.picture-region')")
        drag_between(page, c, (0, 0), 'middle')
        assert page.eval(area) == [0, 0, 90, 24]
        drag_between(page, b, a, 'middle')
        assert page.eval("picture.querySelectorAll('.picture-region').length") == 1
        assert page.eval(area) == [16, 16, 64, 64]
        review_screenshots(page, 'region-selected')
        key(page, '+')
        position = "picture.querySelector('img').getBoundingClientRect().left"
        before = page.eval(position)
        drag_between(page, c, d, modifiers=1)
        assert page.eval(position) == before and page.eval("!!picture.querySelector('.picture-region')")
        drag_between(page, c, c, modifiers=1)  # CDP Alt / Option
        assert not page.eval("!!picture.querySelector('.picture-region')")
        zoomed = page.eval("""(() => {
          const r = picture.querySelector('img').getBoundingClientRect();
          return [80, 16].map(n => [r.x+n*r.width/240, r.y+n*r.height/96]);
        })()""")
        drag_between(page, *zoomed, modifiers=1)
        assert page.eval(position) == before and page.eval(area) == [16, 16, 64, 64]
        review_screenshots(page, 'option-region')
        drag_between(page, c, b)
        assert page.eval(position) != before
        assert page.eval(area) == [16, 16, 64, 64]
        key(page, ' ')
        assert page.eval("picture.open && !picture.querySelector('.picture-region') && !view.images.length")
        assert page.eval("document.querySelectorAll('#command-marks .quote-chip').length") == 1
        assert page.eval("input.value.includes('design.svg · 框选区域')")
        raw = f'{diagram}\n240 × 96 px\n框选区域 (像素，左上角为原点): x=16, y=16, width=64, height=64'
        assert page.eval('draftText().trim()') == f'<q>{raw}</q>'
        key(page, '0')
        drag_between(page, c, d, 'middle')
        click(page, '.picture-stage img', button='right')
        page.wait_for("picture.querySelector('.add-quote')?.firstChild.textContent === '添加引用'")
        review_screenshots(page, 'region-quote')
        click(page, '.picture-menu .add-quote')
        assert page.eval("document.querySelectorAll('#command-marks .quote-chip').length") == 2
        assert page.eval('draftText()').endswith('x=90, y=24, width=132, height=48</q> ')
        drag_between(page, a, b, 'middle')
        key(page, 'ArrowRight')
        assert not page.eval("!!picture.querySelector('.picture-region')")
        key(page, 'Escape')
        click(page, '#input')
        key(page, 'Enter')
        page.wait_for("!view.state.busy && log.innerText.includes('收到')")
        parts = srv.requests[-1]['input'][-1]['content']
        assert len(parts) == 1 and parts[0]['type'] == 'input_text' and f'<q>{raw}</q>' in parts[0]['text']
        click(page, '.you .quote-chip')
        page.wait_for("document.querySelector('.draft-quote-detail img')?.naturalWidth === 240")
        assert page.eval("document.querySelector('.draft-quote-detail .raw').textContent") == raw
        assert page.eval(area) == [16, 16, 64, 64]
        assert not page.exceptions
    finally:
        e2e.stop(httpd, srv)


def test_space_quotes_current_preview_without_closing_or_stealing_typing(page, tmp_path):
    diagram, other = image_pair(tmp_path)
    srv = FakeResponses([[say('![设计稿](design.svg) ![对照图](variant.svg)')]])
    httpd, hub = e2e.serve(tmp_path, srv.url, page)
    try:
        page.eval("freehandLanguage('zh')")
        e2e.send(page, '请展示两张设计稿')
        page.wait_for("view.state && !view.state.busy && log.querySelectorAll('.say img.md-img').length === 2 "
                      "&& [...log.querySelectorAll('.say img.md-img')].every(img => img.naturalWidth)")
        page.eval("setInput('对比差异', 2); grow()")
        click(page, '.say img.md-img')
        page.wait_for("picture.open && !picture.querySelector('.picture-copy').disabled")
        assert not page.eval("!!picture.querySelector('.quote-hint')")
        key(page, ' ')
        assert page.eval('draftText()') == f'对比<q>{diagram}</q> 差异'
        assert page.eval("picture.open && document.activeElement === picture && !picture.querySelector('.quote-hint')")
        page.eval("picture.dispatchEvent(new KeyboardEvent('keydown', {key:' ', repeat:true, bubbles:true}))")
        key(page, 'ArrowRight')
        page.wait_for("picture.querySelector('.picture-name').textContent === '对照图' && "
                      "!picture.querySelector('.picture-copy').disabled")
        assert not page.eval("!!picture.querySelector('.quote-hint')")
        key(page, ' ')
        expected = f'对比<q>{diagram}</q> <q>{other}</q> 差异'
        assert page.eval('draftText()') == expected
        assert page.eval('picture.open && !view.images.length')
        review_screenshots(page, 'preview-quotes')
        key(page, 'Escape')
        assert not page.eval('picture.open') and page.eval('draftText()') == expected
        click(page, '.say img.md-img')
        page.wait_for("!picture.querySelector('.picture-copy').disabled")
        assert not page.eval("!!picture.querySelector('.quote-hint')")
        click(page, '#input')
        page.eval('input.setSelectionRange(input.value.length, input.value.length)')
        key(page, ' ')
        assert page.eval('draftText()') == expected + ' '
        assert not page.exceptions
    finally:
        e2e.stop(httpd, srv)


def test_space_quotes_selected_images_in_order_as_paths(page, tmp_path):
    diagram, other = image_pair(tmp_path)
    srv = FakeResponses([[say('设计稿 ![卡片](design.svg) 对照图 ![原图](variant.svg) 请确认')], [say('收到')]])
    httpd, hub = e2e.serve(tmp_path, srv.url, page)
    try:
        data = base64.b64encode(e2e.PNG).decode()
        page.eval(f"freehandLanguage('zh'); attach([new File([Uint8Array.from(atob('{data}'), c => c.charCodeAt(0))], "
                  "'shot.png', {type: 'image/png'})])")
        page.wait_for('view.images.length === 1')
        page.eval("setInput('请参考' + quoteValue('完整保留这一段很长的设计要求')); grow()")
        key(page, 'Enter')
        page.wait_for("view.state && !view.state.busy && log.querySelectorAll('.say img.md-img').length === 2 "
                      "&& [...log.querySelectorAll('.say img.md-img')].every(img => img.naturalWidth)")
        stored = hub.controller(page.eval('view.session')).dir / 'images' / '0001.png'
        assert stored.exists()
        select(page, '.you')
        key(page, ' ')
        assert page.eval('draftText()') == f'<q>{stored}</q> 请参考<q>完整保留这一段很长的设计要求</q>'
        page.eval("setInput(''); grow()")
        click(page, '.you .pics img')
        page.wait_for("picture.open && !picture.querySelector('.picture-copy').disabled")
        key(page, ' ')
        assert page.eval('draftText().trim()') == f'<q>{stored}</q>'
        key(page, 'Escape')
        page.eval("setInput(''); grow()")
        drag_between(page, *image_edges(page, '.you .pics img'))
        assert not page.eval("!!document.querySelector('.quote-hint')")
        key(page, ' ')
        assert page.eval('draftText().trim()') == f'<q>{stored}</q>'
        page.call('Page.reload')
        page.wait_for("!!document.querySelector('#command-marks .quote-chip') && "
                      "!!log.querySelector('.you .pics img')?.naturalWidth && "
                      "!!log.querySelector('.say img.md-img')?.naturalWidth")
        assert page.eval("draftQuotes(input.value)[0].raw") == str(stored)
        e2e._press(page, 'Backspace', 8)
        select(page, '.you .pics')
        key(page, ' ')
        assert page.eval('draftText().trim()') == f'<q>{stored}</q>'
        page.eval("setInput('请参考'); grow()")
        left, right = image_edges(page, '.say img.md-img')
        drag_between(page, left, right)
        assert page.eval("getSelection().containsNode(log.querySelector('.say img.md-img'))")
        assert page.eval("!closePicture && !document.querySelector('.quote-hint')")
        key(page, ' ')
        assert page.eval('draftText().trim()') == f'请参考<q>{diagram}</q>'
        assert page.eval('!closePicture')
        page.eval("setInput(''); grow()")
        _, second = image_edges(page, '.say img.md-img:last-of-type')
        drag_between(page, second, left)
        key(page, ' ')
        assert page.eval("draftQuotes(input.value).map(n => n.raw.trim())") == [
            str(diagram), '对照图', str(other)]
        page.eval("setInput('请参考'); grow()")
        select(page, '.say p')
        click(page, '.say img.md-img', button='right')
        page.wait_for("!!document.querySelector('.pop .add-quote')")
        click(page, '.pop .add-quote')
        titles = page.eval("draftQuotes(input.value).map(n => n.raw.trim())")
        assert titles == ['设计稿', str(diagram), '对照图', str(other), '请确认']
        assert page.eval("input.value.includes('▧ design.svg') && !view.images.length")
        review_screenshots(page, 'image-quotes')
        key(page, 'Enter')
        page.wait_for("!view.state.busy && log.innerText.includes('收到')")
        parts = srv.requests[-1]['input'][-1]['content']
        assert len(parts) == 1 and parts[0]['type'] == 'input_text' and str(diagram) in parts[0]['text']
        assert not page.exceptions
    finally:
        e2e.stop(httpd, srv)


def test_reply_image_quotes_follow_the_displayed_version_after_deletion_and_reuse(page, tmp_path):
    from PIL import Image

    source = tmp_path / '预览&图.png'
    text = f'![预览]({source.name})'
    srv = FakeResponses([[say(text)], [say(text)], [say('收到')]])
    httpd, hub = e2e.serve(tmp_path, srv.url, page)
    try:
        page.eval("freehandLanguage('zh')")
        Image.new('RGB', (224, 96), '#5778ce').save(source)
        original = source.read_bytes()
        e2e.send(page, '查看第一版')
        images = "log.querySelectorAll('.say img.md-img')"
        page.wait_for(f"view.state && !view.state.busy && {images}[0]?.naturalWidth === 224")
        c = hub.controller(page.eval('view.session'))
        folder = c.dir / 'image-blobs'
        [first] = folder.glob('reply-*')
        assert first.read_bytes() == original
        source.unlink()
        page.call('Page.reload')
        page.wait_for(f"typeof view !== 'undefined' && view.state && {images}[0]?.naturalWidth === 224")
        select(page, '.say p')
        key(page, ' ')
        page.wait_for("!!document.querySelector('#command-marks .quote-chip')")
        assert page.eval('draftText().trim()') == f'<q>{first}</q>'
        click(page, '#command-marks .quote-chip')
        page.wait_for("document.querySelector('.draft-quote-detail img')?.naturalWidth === 224")
        assert page.eval("document.querySelector('.draft-quote-detail .raw').textContent") == str(first)
        key(page, 'Escape')
        page.eval("setInput(''); grow()")
        click(page, '.say img.md-img')
        page.wait_for("picture.querySelector('img')?.naturalWidth === 224 && "
                      "!picture.querySelector('.picture-copy').disabled")
        x, y = page.eval("""(() => { const r = picture.querySelector('img').getBoundingClientRect();
          return [r.left, r.top]; })()""")
        drag_between(page, (x + 16, y + 16), (x + 80, y + 80), 'middle')
        key(page, ' ')
        page.wait_for("!!document.querySelector('#command-marks .quote-chip')")
        assert page.eval('draftText()').startswith(f'<q>{first}\n224 × 96 px\n')
        assert 'x=16, y=16, width=64, height=64' in page.eval('draftText()')
        key(page, 'Escape')
        page.eval("setInput(''); grow()")

        Image.new('RGB', (96, 144), '#269677').save(source)
        e2e.send(page, '更新同一文件')
        page.wait_for(f"!view.state.busy && {images}[1]?.naturalWidth === 96")
        [second] = set(folder.glob('reply-*')) - {first}
        assert first.read_bytes() == original and second.read_bytes() == source.read_bytes()
        page.eval("setInput('对比两张图：'); grow()")
        for i in (0, 1):
            page.eval(f"input.blur(); getSelection().selectAllChildren({images}[{i}].parentElement)")
            key(page, ' ')
            page.wait_for(f"document.querySelectorAll('#command-marks .quote-chip').length === {i + 1}")
        expected = f'对比两张图：<q>{first}</q> <q>{second}</q>'
        assert page.eval('draftText().trim()') == expected
        assert page.eval('!closePicture && !view.images.length')
        assert page.eval("input.value.includes('▧ reply-1-') && input.value.includes('▧ reply-2-')")
        review_screenshots(page, 'reply-image-quotes')
        assert page.eval('saveDrafts(); freehandStorage.flush()')
        page.call('Page.reload')
        page.wait_for("document.querySelectorAll('#command-marks .quote-chip').length === 2")
        assert page.eval('draftText().trim()') == expected
        page.eval('input.focus()')
        key(page, 'Enter')
        page.wait_for("!view.state.busy && log.innerText.includes('收到')")
        parts = srv.requests[-1]['input'][-1]['content']
        assert len(parts) == 1 and parts[0]['type'] == 'input_text' and expected in parts[0]['text']
        assert set(folder.glob('reply-*')) == {first, second}
        first.unlink()
        click(page, '.you .quote-chip')
        page.wait_for("document.querySelector('.quote-picture')?.textContent === "
                      "freehandI18n.tr('Could not load this image.')")
        page.eval("getSelection().selectAllChildren(document.querySelector('.draft-quote-detail .raw'))")
        assert page.eval('getSelection().toString()') == str(first)
        assert not page.exceptions
    finally:
        e2e.stop(httpd, srv)


def test_missing_reply_copy_does_not_quote_a_replacement_or_change_the_draft(page, tmp_path):
    source = tmp_path / 'chart.png'
    source.write_bytes(e2e.PNG)
    srv = FakeResponses([[say('![Chart](chart.png)')]])
    httpd, hub = e2e.serve(tmp_path, srv.url, page)
    try:
        e2e.send(page, 'Show chart')
        page.wait_for("view.state && !view.state.busy && log.querySelector('.say img.md-img')?.naturalWidth")
        folder = hub.controller(page.eval('view.session')).dir / 'image-blobs'
        [saved] = folder.glob('reply-*')
        saved.unlink()
        source.write_bytes(b'replacement')
        page.eval("freehandLanguage('zh'); setInput('保留输入'); grow()")
        select(page, '.say p')
        key(page, ' ')
        page.wait_for("$('notice').textContent.includes('图片副本不可用')")
        assert page.eval('draftText()') == '保留输入'
        assert not saved.exists() and len(srv.requests) == 1 and not page.exceptions
    finally:
        e2e.stop(httpd, srv)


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
        page.wait_for("!!document.querySelector('#command-marks .file')")
        click(page, '#command-marks .quote-chip')
        assert page.eval("document.querySelector('.draft-quote-detail').textContent") == selected
        key(page, 'Escape')
        key(page, 'Enter')
        page.wait_for("!view.state.busy && log.innerText.includes('received')")
        sent = srv.requests[-1]['input'][-1]['content'][0]['text']
        assert sent.count('Collect [') == 1 and '<q>' in sent
        assert '/collect hidden &lt;/q&gt; &amp; more</q>' in sent and '解释一下' in sent
        page.eval("openSession(window.sid).then(()=>true)")
        assert page.eval("log.querySelector('.you .quote-chip').textContent") == preview
        assert not page.eval("log.querySelector('.you .quote-chip').title")
        click(page, '.you .quote-chip')
        assert page.eval("document.querySelector('.draft-quote-detail .raw').textContent") == selected
        click(page, '.you .quote-chip')
        assert not page.eval("document.querySelector('.draft-quote-detail')")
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
        labels = page.eval("draftQuotes(input.value).map(n => n.raw)")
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


def test_selection_menu_quotes_at_caret_and_keeps_copy_and_normal_right_click(page, tmp_path):
    srv = FakeResponses([[say('选中**这段文字**，右键就可以添加引用。')]])
    httpd, _ = e2e.serve(tmp_path, srv.url, page)
    try:
        page.eval("freehandLanguage('zh')")
        e2e.send(page, '如何引用对话中的内容？')
        page.wait_for("view.state && !view.state.busy && log.querySelector('.say p')?.textContent.endsWith('。')")
        page.eval("setInput('请解释一下', 3); grow()")
        text = select(page, '.say strong', drag=True)
        assert text and not page.eval("!!document.querySelector('.quote-hint')")
        page.eval("document.addEventListener('copy', e => { e.preventDefault(); "
                  "window.copied = getSelection().toString(); }, {once:true})")
        click(page, '.say strong', button='right')
        page.wait_for("document.querySelector('.quote-menu .add-quote')?.firstChild.textContent === '添加引用'")
        assert page.eval("document.querySelector('.quote-menu .add-quote kbd').textContent") == '空格'
        review_screenshots(page, 'selection-quote-menu')
        click(page, '.quote-menu button:first-child')
        assert page.eval('window.copied') == text
        assert page.eval('input.value') == '请解释一下'
        assert page.eval('getSelection().toString()') == text
        click(page, '.say strong', button='right')
        click(page, '.quote-menu .add-quote')
        assert page.eval('draftText()') == f'请解释<q>{text}</q> 一下'
        assert page.eval('document.activeElement === input && getSelection().isCollapsed')
        review_screenshots(page, 'selection-quote-inserted')
        assert page.eval("sourceNode.dispatchEvent(new MouseEvent('contextmenu', {bubbles:true, cancelable:true}))")
        assert not page.eval("!!document.querySelector('.quote-menu')")
        assert not page.exceptions
    finally:
        e2e.stop(httpd, srv)


def test_recalled_first_message_previews_the_quote_and_returns_it_intact_on_failure(page, tmp_path):
    httpd, _ = e2e.serve(tmp_path, '', page)
    try:
        page.eval("""freehandLanguage('zh'); view.overview.ready = true;
          const realApi = api;
          api = (url, ...args) => url === '/api/sessions' && args[0]
            ? new Promise((ok, fail) => window.refuse = () => fail(Error('offline'))) : realApi(url, ...args);
          rememberSent(quoteValue('项目进展与回归验证结果\\n需要保留完整引用') + ' 请核对时间线');
          input.focus();""")
        e2e._press(page, 'ArrowUp', 38)
        page.wait_for("!!document.querySelector('#command-marks .quote-chip')")
        original = page.eval('draftText()')
        assert '需要保留完整引用' in original
        key(page, 'Enter')
        page.wait_for("!!window.refuse && !!log.querySelector('.pending-first .starting')")
        preview = page.eval("log.querySelector('.pending-first .text').textContent")
        click(page, '.pending-first .quote-chip')
        assert page.eval("document.querySelector('.draft-quote-detail .raw').textContent.includes('需要保留完整引用')")
        key(page, 'Escape')
        assert preview == '❝项目进展与回归验证结…❞ 请核对时间线'
        review_screenshots(page, 'quoted-first-send')
        page.eval('refuse()')
        page.wait_for('!view.sending')
        assert page.eval('draftText()') == original
        assert not page.exceptions
    finally:
        e2e.stop(httpd)


def test_both_searches_compact_multiline_quotes_and_highlight_matches_inside_or_after_them(page, tmp_path):
    from test_session_search import append, conversation
    log = conversation(tmp_path, '项目记录')
    quote = '第一部分的项目检查结果' + '记录' * 65 + '\n' + '进度' * 45 + '关键发现' + '内容' * 65
    text = f'<q>{quote}</q> 后续任务'
    append(log, {'kind': 'user', 'text': text})
    httpd, _ = e2e.serve(tmp_path, '', page)
    try:
        page.eval("freehandLanguage('zh')")
        for palette in (False, True):
            page.eval('commandPalette()' if palette else 'search(true)')
            field = '.palette-search' if palette else '#find'
            result = '.palette-option.hit .line' if palette else '#session-search .hit .line'
            page.wait_for(f"document.activeElement.matches('{field}')")
            for query in ('后续任务', '关键发现'):
                page.eval("document.activeElement.select()")
                page.call('Input.insertText', {'text': query})
                page.wait_for(f"document.querySelector('{result} mark')?.textContent === '{query}'")
                row = page.eval(f"document.querySelector('{result}').textContent")
                assert '<q>' not in row and '</q>' not in row and '记录' * 6 not in row
                if query == '后续任务':
                    assert '❝第一部分的项目检查结…❞' in row
                else:
                    assert row.index('❝') < row.index(query) < row.index('❞')
                if palette == (query == '关键发现'):
                    review_screenshots(page, 'quote-palette' if palette else 'quote-sidebar')
            e2e._press(page, 'Escape', 27)
        assert not page.exceptions
    finally:
        e2e.stop(httpd)


def test_first_quote_title_is_a_preview_but_manual_titles_are_literal(page, tmp_path):
    project = tmp_path / 'Atlas'  # The test directory's own name contains 'q'.
    project.mkdir()
    srv = FakeResponses([[say('已收到。')]])
    httpd, hub = e2e.serve(project, srv.url, page)
    try:
        text = '<q>请保留完整引用并检查工作树\n第二行内容</q> 继续'
        page.eval(f'setInput({json.dumps(text)}); grow()')
        key(page, 'Enter')
        page.wait_for("view.state && !view.state.busy && !view.sending && !!view.state.title")
        page.eval('loadOverview().then(() => true)')
        label = '❝请保留完整引用并检查…❞'
        titles = "[$('title').textContent, document.querySelector('#sessions .row.current .name').textContent]"
        assert page.eval(titles) == [label, label]
        assert text in srv.requests[0]['input'][-1]['content'][0]['text']
        assert not hub.search('q')
        manual = '文档里的 <q>标签</q>'
        page.eval(f"api(at('title'), {{title:{json.dumps(manual)}}}).then(d => setState(d.state))")
        page.eval('loadOverview().then(() => true)')
        assert page.eval(titles) == [manual, manual]
        assert hub.search('q')[0]['title'] == manual
        assert not page.exceptions
    finally:
        e2e.stop(httpd, srv)
