"""Conversation navigation and nested scrolling in a real browser, without model calls."""
from __future__ import annotations

import base64
import json
import threading

import pytest

import test_web_e2e as e2e
from browser_ui import click, key
from freehand import server, session


@pytest.fixture()
def page(tmp_path, isolated_home, chrome_binary):
    page = e2e.CDPPage(chrome_binary)
    httpd, hub = server.make_server(tmp_path, 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        page.navigate(server.address(httpd, hub))
        page.wait_for("Boolean(view.overview) && document.querySelector('#log .welcome') !== null")
        page.call("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-reduced-motion", "value": "reduce"}]})
        # The draft controls can still change the transcript height after the welcome message appears.
        page.eval("freehandNewSession(false)")
        yield page
        assert not page.exceptions
    finally:
        page.close()
        httpd.shutdown()
        httpd.server_close()


def history(count):
    events = []
    for i in range(count):
        at = 1732500000 + i * 120
        events.extend([
            {"type": "user", "n": i, "at": at, "text": f"问题 {i + 1} <img src=x onerror=alert(1)>"},
            {"type": "assistant", "at": at + 1, "text": "\n\n".join([f"Answer {i + 1}"] * 8)},
            {"type": "turn_end", "at": at + 2, "status": "done"},
        ])
    return events


def draw(page, events):
    page.eval(f"drawHistory({json.dumps(events)})")
    turns = sum(1 for event in events if event.get("type") == "user" and not event.get("queued"))
    page.wait_for("document.querySelectorAll('.timeline-mark').length > 0" if turns
                  else "document.querySelector('.timeline').hidden")


def hover(page, selector):
    x, y = page.eval("(() => { const r = document.querySelector(" + json.dumps(selector)
                     + ").getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
    page.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})


def turn_target(page, n):
    """Resolve the same turn through a dot or the actual row of its folded group."""
    start = page.eval("[...document.querySelectorAll('.timeline-mark')]"
                      f".find(m => +m.dataset.end >= {n}).dataset.start")
    marker = f'.timeline-mark[data-start="{start}"]'
    if int(start) == n:
        return marker
    # A previous click can have closed this same bar's preview without leaving the bar.
    hover(page, '#input')
    hover(page, marker)
    row = f'.timeline-entry:has(.timeline-bookmark[data-start="{n}"]) .timeline-row'
    page.wait_for(f"!document.querySelector('.timeline-preview').hidden && !!document.querySelector('{row}')")
    return row


def test_group_after_16_even_on_tall_screens_and_keep_recent_dots(page):
    page.set_viewport(1280, 1200)
    draw(page, history(16))
    dots = "[...document.querySelectorAll('.timeline-mark:not(.group)')].map(m => +m.dataset.start)"
    assert page.eval(dots) == list(range(16))
    page.eval("show({type:'user',queued:true,text:'follow-up'})")
    next_paint(page)
    assert page.eval("!document.querySelector('.timeline-mark.group')")
    page.eval("show({type:'user',n:16,text:'Question 17'})")
    page.wait_for("!!document.querySelector('.timeline-mark.group')")
    assert page.eval(dots) == list(range(1, 17))
    hover(page, '.timeline-mark.group')
    page.wait_for("document.querySelectorAll('.timeline-row').length === 1")
    click(page, '.timeline-row')
    page.wait_for("document.activeElement.dataset.n === '0' && document.activeElement.matches('.timeline-landing')")
    draw(page, history(56))
    page.wait_for("document.querySelector('.timeline-mark:last-child')?.dataset.end === '55'")
    assert page.eval(dots) == list(range(40, 56))
    assert page.eval("[...document.querySelectorAll('.timeline-mark.group')].map(m => +m.dataset.end)") == [15, 31, 39]
    draw(page, history(16))
    page.wait_for("!document.querySelector('.timeline-mark.group')")
    assert page.eval(dots) == list(range(16))


def test_turn_previews_jump_follow_scroll_and_clear(page):
    draw(page, history(4))
    page.wait_for("document.querySelectorAll('.timeline-mark').length === 4")
    assert page.eval("document.querySelector('.timeline-mark[aria-current]').dataset.start") == "3"
    hover(page, '.timeline-mark[data-start="1"]')
    page.wait_for("!document.querySelector('.timeline-preview').hidden")
    assert "2 of 4" in page.eval("document.querySelector('.timeline-meta').textContent")
    assert "问题 2 <img" in page.eval("document.querySelector('.timeline-title').textContent")
    assert "2024" in page.eval("document.querySelector('.timeline-meta').textContent")
    assert not page.eval("document.querySelector('.timeline-preview img')")
    page.eval("document.querySelector('.timeline-mark[data-start=\"1\"]').click()")
    page.wait_for("document.querySelector('.timeline-mark[aria-current]').dataset.start === '1'")
    assert page.eval("!view.stuck && document.querySelector('.timeline-preview').hidden")
    assert page.eval("Math.abs(log.children[2].getBoundingClientRect().top - log.getBoundingClientRect().top) < 70")
    top = page.eval("log.scrollTop")
    page.eval("show({type:'text', delta:'Text arriving while reading an older turn'}); scheduleRender()")
    page.wait_for("!view.pendingRender")
    assert page.eval("log.scrollTop") == top
    page.eval("toBottom()")
    page.wait_for("document.querySelector('.timeline-mark[aria-current]').dataset.start === '3'")
    # A replayed echo is not another navigation point; another message with the same text is.
    page.eval("show({type:'user', n:3, text:'duplicate'}); show({type:'user', n:4, text:'duplicate'})")
    page.wait_for("document.querySelectorAll('.timeline-mark').length === 5")
    draw(page, history(2))  # rewinding or switching sessions replaces, rather than appends to, the rail
    page.wait_for("document.querySelectorAll('.timeline-mark').length === 2")
    hover(page, '.timeline-mark[data-start="0"]')
    page.eval("clearSession()")
    page.wait_for("document.querySelector('.timeline').hidden && document.querySelector('.timeline-preview').hidden")


def draw_long_reply(page):
    page.call("Emulation.setEmulatedMedia", {
        "features": [{"name": "prefers-reduced-motion", "value": "no-preference"}]})
    events = history(3)
    events[-2]["text"] = "A long reply.\n\n" * 140
    draw(page, events)


@pytest.mark.parametrize("position", ["before", "after"])
def test_last_turn_jump_finishes_when_an_image_loads_mid_scroll(page, position):
    draw_long_reply(page)
    # Start the image request on the way up, independent of the browser's lazy loading threshold.
    page.eval(f"window.chart = new Image(); log.querySelector('.you[data-n=\"2\"]').{position}(chart)")
    page.eval("""
      window.target = log.querySelector('.you[data-n="2"]');
      window.offset = () => target.getBoundingClientRect().top - log.getBoundingClientRect().top;
      log.addEventListener('scroll', function loadChart() {
        if (fromBottom() < 300) return;
        log.removeEventListener('scroll', loadChart);
        chart.src = document.createElement('canvas').toDataURL();
      });
    """)
    click(page, '.timeline-mark:last-child')
    page.wait_for("chart.naturalHeight > 0")
    page.wait_for("Math.abs(offset() - 16) < 2", timeout=3)
    assert page.eval("document.activeElement === target && !view.stuck")


def test_wheel_interrupts_a_timeline_jump(page):
    draw_long_reply(page)
    page.eval("""
      log.addEventListener('scroll', function interrupt() {
        if (fromBottom() < 300) return;
        log.removeEventListener('scroll', interrupt);
        log.dispatchEvent(new WheelEvent('wheel', {deltaY: 100}));
        window.interrupted = log.scrollTop;
      });
    """)
    click(page, '.timeline-mark:last-child')
    page.wait_for("window.interrupted > 0")
    page.eval("new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done(true))))")
    assert page.eval("log.scrollTop === interrupted && document.activeElement.getBoundingClientRect().top < 0")


def test_language_change_updates_open_timeline_and_keeps_the_original_excerpt(page):
    draw(page, history(143))
    page.wait_for("Boolean(document.querySelector('.timeline-mark.group'))")
    # The most recent 64 of 143 turns start at absolute turn 80.
    page.wait_for("!log.classList.contains('arriving')")
    hover(page, '.timeline-mark[data-start="79"]')
    page.wait_for("!document.querySelector('.timeline-preview').hidden")
    before = page.eval("document.querySelector('.timeline-title').textContent")
    page.eval("freehandLanguage('fr')")
    assert " tours · 80–" in page.eval("document.querySelector('.timeline-meta').textContent")
    assert page.eval("document.querySelector('.timeline-title').textContent") == before
    assert page.eval("document.querySelector('.timeline-row').getAttribute('aria-label')").startswith('Tour 80 :')


def test_long_chat_groups_preview_list_keyboard_and_mobile(page):
    draw(page, history(143))
    # The initial composer layout can still move the centered rail under the pointer.
    page.wait_for("!log.classList.contains('arriving') && "
                  "document.querySelector('.timeline-mark[aria-current]')?.dataset.start === '142'")
    # The retained window uses absolute journal numbers, including the three complete history groups.
    marks = page.eval("[...document.querySelectorAll('.timeline-mark')].map(m => "
                      "[m.classList.contains('group'), +m.dataset.start, +m.dataset.end])")
    size = 16
    assert marks[:3] == [[True, 79, 94], [True, 95, 110], [True, 111, 126]]
    assert marks[3:] == [[False, n, n] for n in range(127, 143)]
    assert page.eval("[...log.querySelectorAll('.you')].map(n => +n.dataset.n)") == list(range(79, 143))
    assert page.eval("document.querySelector('.timeline-marks').getBoundingClientRect().height <= log.clientHeight*.8")
    hover(page, '.timeline-mark[data-start="79"]')
    page.wait_for(f"document.querySelectorAll('.timeline-row').length === {size}")
    assert f"{size} turns" in page.eval("document.querySelector('.timeline-meta').textContent")
    # The preview stays open across the gap, and its own list can scroll.
    hover(page, '.timeline-list')
    page.eval("document.querySelector('.timeline-list').scrollTop = 90")
    assert page.eval("!document.querySelector('.timeline-preview').hidden")
    assert page.eval("document.querySelector('.timeline-mark[aria-expanded=true]').dataset.start") == '79'
    page.eval(f"document.querySelectorAll('.timeline-row')[{size - 2}].click()")
    hover(page, '#input')
    # Reading inside a folded run lights its bar; the rail does not reshuffle under the reader.
    page.wait_for("document.querySelector('.timeline-mark[aria-current]')?.dataset.start === '79'")
    assert page.eval("document.querySelector('.timeline-mark[aria-current]').classList.contains('group')")
    assert page.eval("document.querySelectorAll('.timeline-mark').length") == len(marks)
    page.eval("document.querySelector('.timeline-mark[aria-current]').focus()")
    e2e._press(page, "End", 35)
    assert page.eval("document.activeElement.dataset.start") == "142"
    e2e._press(page, "Home", 36)
    assert page.eval("document.activeElement.classList.contains('group')")
    e2e._press(page, "ArrowRight", 39)
    assert page.eval("document.activeElement.classList.contains('timeline-row')")
    page.eval("document.dispatchEvent(new KeyboardEvent('keydown', {key:'Escape', isComposing:true}))")
    assert page.eval("!document.querySelector('.timeline-preview').hidden")
    e2e._press(page, "Escape", 27)
    assert page.eval("document.querySelector('.timeline-preview').hidden && "
                     "document.activeElement.classList.contains('timeline-mark')")
    for width, height in [(390, 600), (740, 460)]:
        page.set_viewport(width, height)
        page.eval("document.activeElement.blur()")
        page.wait_for("document.querySelector('.timeline').getBoundingClientRect().bottom <= "
                      "log.getBoundingClientRect().bottom")
        hover(page, '.timeline-mark[aria-current]')
        page.wait_for("!document.querySelector('.timeline-preview').hidden")
        assert page.eval("(() => { const r = document.querySelector('.timeline-preview').getBoundingClientRect();"
                         "return r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight; })()")
        assert page.eval("document.documentElement.scrollWidth <= innerWidth")


def work_history():
    events = [{"type": "user", "n": 0, "at": 1732500000, "text": "Run commands"}]
    for i in range(24):
        events.append({"type": "tool", "name": "bash", "args": {"command": f"echo {i}"}, "ok": True,
                       "at": 1732500001 + i, "output": "\n".join(f"output line {k}" for k in range(150))})
    events.extend([{"type": "assistant", "text": "All done", "at": 1732500030},
                   {"type": "turn_end", "at": 1732500031, "status": "done"}])
    return events


def test_work_and_output_have_independent_bounded_scroll_areas(page):
    draw(page, work_history())
    page.eval("document.querySelector('.turn').open = true; document.querySelector('.work').open = true; "
              "document.querySelector('.step').open = true; view.stuck = false; log.scrollTop = 0")
    page.wait_for("document.querySelector('.turn > .body').clientHeight > 0")
    page.eval("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    page.eval("view.stuck = false; log.scrollTop = 0")
    assert "Worked for" in page.eval("document.querySelector('.turn > summary').textContent")
    assert page.eval("document.querySelector('.turn > .body').clientHeight") <= 320
    assert page.eval("document.querySelector('.step pre').getBoundingClientRect().height") <= 200
    assert page.eval("document.querySelector('.turn > .body').scrollHeight") > 400
    assert page.eval("document.querySelector('.step pre').scrollHeight") > 2000
    outer_top = page.eval("log.scrollTop")
    x, y = page.eval("(() => { const r = document.querySelector('.step pre').getBoundingClientRect(); "
                     "return [r.left + 50, r.top + 50]; })()")
    wheel = {"type": "mouseWheel", "x": x, "y": y, "deltaX": 0, "deltaY": 180}
    page.call("Input.dispatchMouseEvent", wheel)
    page.wait_for("document.querySelector('.step pre').scrollTop > 0")
    assert page.eval("document.querySelector('.turn > .body').scrollTop") == 0
    assert page.eval("log.scrollTop") == outer_top
    page.eval("document.querySelector('.step pre').scrollTop = 1e6")
    page.call("Input.dispatchMouseEvent", wheel)
    assert page.eval("log.scrollTop") == outer_top
    assert page.eval("document.querySelector('.turn > .body').scrollTop") == 0
    page.eval("document.querySelector('.turn > .body').scrollTop = 1e6")
    assert page.eval("document.querySelector('.turn > .body').scrollTop") > 0
    # The summary remains outside the scrollport, available to collapse it at any inner scroll offset.
    page.eval("document.querySelector('.turn > summary').click()")
    assert not page.eval("document.querySelector('.turn').open")
    page.set_viewport(390, 460)
    page.eval("document.querySelector('.turn').open = true")
    assert page.eval("document.querySelector('.turn > .body').clientHeight") <= 230
    assert page.eval("document.querySelector('.step pre').getBoundingClientRect().height") <= 161


@pytest.mark.parametrize("tool", [False, True])
@pytest.mark.parametrize("distance", [0, 150, 450])
def test_finishing_a_reply_keeps_the_reading_position_or_follows_the_bottom(page, tool, distance):
    draw(page, history(3))
    page.eval("show({type:'user', text:'A long reply', n:3}); show({type:'model_call'})")
    if tool:
        page.eval("show({type:'tool_start', name:'bash', args:{command:'echo ready'}}); "
                  "show({type:'tool_end', ok:true, output:'ready'}); show({type:'model_call'})")
    page.eval("show({type:'text', delta:'One long paragraph.\\n\\n'.repeat(60)}); show({type:'block_end'})")
    page.wait_for("view.text.node.querySelectorAll('p').length === 60 && fromBottom() < 2")
    if distance:
        page.eval(f"log.scrollTop -= {distance}")
        page.wait_for("!view.stuck")
        top = page.eval("window.answer = view.text.node; window.mark = [...answer.querySelectorAll('p')].findIndex("
                        "p => p.getBoundingClientRect().top > log.getBoundingClientRect().top + 40); "
                        "answer.querySelectorAll('p')[mark].getBoundingClientRect().top")
    page.eval("show({type:'turn_end', status:'replied'})")
    if distance:
        assert abs(page.eval("answer.querySelectorAll('p')[mark].getBoundingClientRect().top") - top) < 2
    else:
        assert page.eval("fromBottom() < 2 && view.stuck")


def test_live_output_does_not_drag_reader_back_to_bottom(page):
    page.eval("drawHistory([{type:'user', n:0, text:'Working'}], true); "
              "show({type:'tool_start', name:'bash', args:{command:'long-running command'}}); foldLive(); "
              "for (const d of log.querySelectorAll('details')) d.open = true; "
              "show({type:'tool_output', delta:'line\\n'.repeat(160)})")
    page.wait_for("view.tool.output.clientHeight > 0 && view.tool.output.scrollTop > 0")
    page.eval("view.tool.output.scrollTop = 30; show({type:'tool_output', delta:'more\\n'})")
    assert page.eval("view.tool.output.scrollTop") == 30
    page.eval("view.tool.output.scrollTop = view.tool.output.scrollHeight; "
              "show({type:'tool_output', delta:'tail\\n'})")
    assert page.eval("view.tool.output.scrollHeight - view.tool.output.clientHeight - view.tool.output.scrollTop") < 2
    assert page.eval("document.querySelector('.turn > .body').clientHeight") <= 320


def test_find_uses_original_offsets_when_lowercasing_would_expand_a_letter(page):
    draw(page, [{"type": "user", "n": 0, "text": "Example"},
                {"type": "assistant", "text": "Turkish test: İSTANBUL finalmark"}])
    page.eval("openFind()")
    for query in ("finalmark", "İSTANBUL"):
        page.eval(f"$('findtext').value = {json.dumps(query)}; findMatches()")
        assert page.eval("finder.ranges.map(r => r.toString())") == [query]


def test_find_spans_inline_formatting_but_not_separate_lines_or_paragraphs(page):
    reply = ("Build **release** package. Verify `module` path. Build release package.\n\n"
             "Build **release**\npackage.\n\nBuild release\n\npackage.\n\n**Check** *the* `a.b()` call.\n\n"
             "See [release notes](https://github.com/microsoft/FreeHand) today.")
    draw(page, [{"type": "user", "n": 0, "text": "Instructions"}, {"type": "assistant", "text": reply}])
    page.eval("openFind()")

    def matches(query):
        page.eval(f"$('findtext').value = {json.dumps(query)}; findMatches()")
        return page.eval("finder.ranges.map(r => r.toString())")

    assert matches("build release package") == ["Build release package"] * 2
    assert page.eval("$('findcount').textContent") == "1 of 2"
    page.eval("stepMatch(1)")
    assert page.eval("$('findcount').textContent") == "2 of 2"
    assert matches("Verify module path") == ["Verify module path"]
    assert matches("eck the a.b()") == ["eck the a.b()"]
    assert matches("releasepackage") == []
    assert matches("See release notes today") == ["See release notes today"]


def test_find_defaults_to_messages_and_can_include_work_without_retyping(page):
    draw(page, [{"type": "user", "n": 0, "text": "Check port 8000"},
                {"type": "assistant", "text": "Checking port 8000"},
                {"type": "tool", "name": "bash", "args": {"command": "echo 8000"}, "output": "8000", "ok": True},
                {"type": "assistant", "text": "Use this port:\n\n```sh\nPORT=8000\n```"},
                {"type": "turn_end", "status": "done"}])
    page.eval("openFind(); $('findtext').value = '8000'; findMatches()")
    assert page.eval("$('findcount').textContent") == "1 of 2"
    assert page.eval("$('findwork').hidden && !log.querySelector('.turn').open")
    page.eval("stepMatch(1)")
    assert page.eval("finder.ranges[1].startContainer.parentElement.closest('.say pre') !== null")
    page.eval("$('findscope').click()")
    page.wait_for("document.activeElement.matches('.find-scopes')")
    assert page.eval("document.querySelector('.find-scopes [aria-checked=true]').textContent") == "Conversation"
    key(page, "End")
    key(page, "Enter")
    assert page.eval("$('findcount').textContent") == "1 of 5"
    assert page.eval("document.activeElement === $('findtext') && $('findtext').value === '8000'")
    page.eval("stepMatch(1)")
    assert page.eval("log.querySelector('.turn').open")
    page.eval("$('findscope').click(); document.querySelector('.pop button:first-child').click()")
    assert page.eval("$('findcount').textContent") == "1 of 2"
    assert page.eval("log.querySelector('.turn').open && $('findwork').hidden")
    page.eval("$('findtext').value = 'absent'; findMatches()")
    assert page.eval("$('findwork').hidden")


def test_find_reveals_matches_inside_both_scroll_areas(page):
    draw(page, work_history())
    page.eval("openFind(); $('findtext').value = 'output line 149'; findMatches()")
    assert page.eval("!finder.ranges.length && !$('findwork').hidden && !log.querySelector('.turn').open")
    page.eval("$('findwork').click()")
    page.wait_for("finder.ranges.length === 24")
    assert page.eval("""(() => {
      const range = finder.ranges[finder.at], r = range.getBoundingClientRect();
      const output = range.startContainer.parentElement.getBoundingClientRect();
      const work = document.querySelector('.turn > .body').getBoundingClientRect();
      const outer = log.getBoundingClientRect();
      return [output, work, outer].every(b => r.top >= b.top && r.bottom <= b.bottom);
    })()""")
    page.eval("closeFind(); openFind()")
    assert page.eval("!finder.ranges.length && !$('findwork').hidden")


def paged_chat(page, tmp_path, count, long_tail=False, *, image=False, events=None):
    from freehand import session
    d = session.create(tmp_path, interactive=True, web=True)
    (d / 'messages.json').write_text('[{"time":1}]')
    (d / 'log').mkdir(exist_ok=True)
    if events is None:
        events = history(count)
    if image:
        session.set_trust(tmp_path, True)
        # A single-frame GIF exercises real image loading without the optional Pillow thumbnail decoder.
        (tmp_path / 'dot.gif').write_bytes(base64.b64decode('R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw=='))
        for event in events:
            if event['type'] == 'assistant':
                event['text'] *= 2
        events[1]['text'] = '![dot](dot.gif)\n\n' + events[1]['text']
    with (d / 'log/journal.jsonl').open('w') as f:
        for ev in events:
            ev['kind'] = ev.pop('type')
            ev['ts'] = ev.pop('at')
            f.write(json.dumps(ev) + '\n')
        if long_tail:
            for i in range(165):
                f.write(json.dumps({'kind': 'assistant', 'text': f'long answer {i}'}) + '\n')
    page.eval(f"openSession('{d.name}').then(() => true)")
    page.wait_for(f"document.querySelector('.timeline-mark:last-child')?.dataset.end === '{count - 1}'")
    return d


def wheel(page, delta):
    x, y = page.eval("(() => { const r = log.getBoundingClientRect(); return [r.left + 60, r.top + 100]; })()")
    page.call("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": x, "y": y, "deltaX": 0, "deltaY": delta})


def test_smooth_timeline_scroll_yields_to_wheel_new_target_and_latest(page, tmp_path):
    motion = {'name': 'prefers-reduced-motion', 'value': 'no-preference'}
    page.call('Emulation.setEmulatedMedia', {'features': [motion]})
    paged_chat(page, tmp_path, 30, image=True)
    page.eval("window.positions = []; log.addEventListener('scroll', () => positions.push(log.scrollTop))")
    click(page, '.timeline-mark:first-child')
    page.wait_for("document.activeElement.dataset.n === '0' && log.scrollTop === 0 && !log.timelinePage.glide")
    assert page.eval("new Set(positions).size >= 3 && log.querySelectorAll('.you').length === 6")
    click(page, turn_target(page, 2))
    page.wait_for('log.scrollTop > 100 && !!log.timelinePage.glide', timeout=2)
    assert page.eval("!log.querySelector('.timeline-landing')")
    wheel(page, -90)
    page.wait_for('!log.timelinePage.glide')
    next_paint(page)
    assert page.eval("!log.querySelector('.timeline-landing')")
    assert page.eval("log.querySelector('.you[data-n=\"2\"]').getBoundingClientRect().top "
                     "- log.getBoundingClientRect().top > 50")
    click(page, '.timeline-mark:first-child')
    click(page, turn_target(page, 1))
    page.wait_for("document.activeElement.dataset.n === '1' && !log.timelinePage.glide")
    assert page.eval("[...log.querySelectorAll('.timeline-landing')].map(n => n.dataset.n)") == ['1']
    y = page.eval("document.activeElement.getBoundingClientRect().top - log.getBoundingClientRect().top")
    assert abs(y - 16) < 2
    click(page, '.timeline-mark:first-child')
    click(page, '#latest')
    page.wait_for('view.stuck && fromBottom() < 2 && !log.timelinePage.glide')
    assert page.eval("!log.style.overflowAnchor && log.querySelectorAll('.you').length === 3")
    assert page.eval("!log.querySelector('.timeline-landing')")


def test_timeline_all_turns_hover_jump_page_and_keep_stream(page, tmp_path):
    page.set_viewport(1280, 900)
    paged_chat(page, tmp_path, 50)
    assert page.eval("document.querySelectorAll('.timeline-mark.group').length") > 0
    assert page.eval("log.querySelectorAll('.you').length") == 3
    page.eval("window.tail = log.querySelector('.you'); show({type:'text', delta:'Live'}); window.streamNode=view.text;"
              "performance.clearResourceTimings(); true")
    target = turn_target(page, 9)
    assert '问题 10' in page.eval(f"document.querySelector('{target}').textContent")
    assert 'of 50' in page.eval("document.querySelector('.timeline-meta').textContent")
    assert page.eval("log.querySelectorAll('.you').length") == 3
    click(page, target)
    page.wait_for("document.activeElement.dataset.n === '9' && !!document.querySelector('.group[aria-current]')")
    page.eval("new Promise(done => setTimeout(() => done(true), 200))")
    assert page.eval("performance.getEntriesByType('resource').filter(r => r.name.includes('/history?')).length") == 1
    assert page.eval("log.querySelectorAll('.you').length") == 6
    assert page.eval("streamNode === view.text && tail.isConnected && !view.stuck")
    wheel(page, page.eval("Math.round(log.querySelector('.you[data-n=\"47\"]').getBoundingClientRect().top "
                          "- log.getBoundingClientRect().top - log.clientHeight * 1.25)"))
    page.wait_for("log.querySelectorAll('.you').length === 9", timeout=4)
    wheel(page, -2000)
    page.wait_for("log.querySelectorAll('.you').length === 12", timeout=4)
    assert page.eval("[...log.querySelectorAll('.you')].map(n=>+n.dataset.n)") == [*range(6, 15), 47, 48, 49]
    click(page, turn_target(page, 22))
    page.wait_for("log.querySelector('.you').dataset.n === '22'", timeout=4)
    page.eval("$('latest').click()")
    page.wait_for("log.querySelectorAll('.you').length === 3 && view.stuck", timeout=4)
    assert page.eval("streamNode === view.text && tail.isConnected && !!log.querySelector('.history-edge')")


def test_jump_group_and_keep_one_real_question_for_oversized_tail(page, tmp_path):
    paged_chat(page, tmp_path, 500, long_tail=True)
    page.eval("window.liveAnswer = log.querySelector('.say'); true")
    hover(page, '.timeline-mark.group')
    page.wait_for("document.querySelectorAll('.timeline-row').length >= 2", timeout=4)
    page.eval("document.querySelectorAll('.timeline-row')[1].click()")
    page.wait_for("log.querySelector('.you').dataset.n === '437'", timeout=4)
    # Reduced motion still marks the chosen row, without animating or highlighting the entire group.
    assert page.eval("[...log.querySelectorAll('.timeline-landing')].map(n => n.dataset.n)") == ['437']
    assert page.eval("!document.activeElement.getAnimations().length && "
                     "getComputedStyle(document.activeElement).boxShadow !== 'none'")
    page.eval("document.querySelector('.timeline-mark[data-start=\"498\"]').click()")
    page.wait_for("log.querySelector('.you').dataset.n === '498'", timeout=4)
    assert page.eval("[...log.querySelectorAll('.timeline-landing')].map(n => n.dataset.n)") == ['498']
    assert page.eval("[...log.querySelectorAll('.you')].map(n=>+n.dataset.n)") == [498, 499]
    wheel(page, -2000)
    page.wait_for("log.querySelector('.you').dataset.n === '495'", timeout=4)
    assert page.eval("log.querySelectorAll('.you[data-n=\"499\"]').length") == 1
    wheel(page, page.eval("Math.round(liveAnswer.getBoundingClientRect().top "
                          "- log.getBoundingClientRect().top - log.clientHeight * 1.15)"))
    page.wait_for("(log.textContent.match(/long answer /g) || []).length === 165", timeout=4)
    replies = page.eval("[...log.querySelectorAll('.say p')].map(n=>n.textContent).filter(s=>s.startsWith('long '))")
    assert replies == [f"long answer {i}" for i in range(165)]
    assert page.eval("liveAnswer.isConnected && log.querySelectorAll('.you[data-n=\"499\"] .back').length === 1")
    page.eval("$('latest').click()")
    page.wait_for("view.stuck && fromBottom() < 2 && liveAnswer.isConnected")


def test_older_result_cannot_replace_new_session_or_newer_jump(page, tmp_path):
    paged_chat(page, tmp_path, 16)
    page.eval("""window.actualRequest=api; window.blocked=null;
      api=(url, ...args) => url.includes('history?around=1&') ? new Promise(resolve=>{
        window.blocked=()=>resolve(actualRequest(url, ...args));
      }) : actualRequest(url,...args);
      document.querySelector('.timeline-mark[data-start="1"]').click()""")
    page.wait_for("!!window.blocked")
    page.eval("document.querySelector('.timeline-mark[data-start=\"6\"]').click()")
    page.wait_for("log.querySelector('.you').dataset.n === '6'")
    page.eval("blocked(); new Promise(r=>setTimeout(()=>r(true),200))")
    assert page.eval("log.querySelector('.you').dataset.n") == '6'
    page.eval("window.blocked=null; document.querySelector('.timeline-mark[data-start=\"1\"]').click()")
    assert page.eval("!log.querySelector('.timeline-landing')")
    page.wait_for("!!window.blocked")
    draw(page, history(3))
    page.eval("blocked(); new Promise(r=>setTimeout(()=>r(true),200))")
    assert page.eval("log.querySelectorAll('.you').length") == 3
    assert page.eval("document.querySelectorAll('.timeline-mark').length") == 3


def test_cold_open_long_first_reply_and_switch_without_scrolling(page, tmp_path):
    paged_chat(page, tmp_path, 1, long_tail=True)
    assert page.eval("document.querySelector('.timeline-mark').getBoundingClientRect().height") > 0
    assert page.eval("log.querySelectorAll('.you').length") == 1
    hover(page, '.timeline-mark')
    page.wait_for("document.querySelector('.timeline-title').textContent.includes('问题 1')")
    page.eval("document.querySelector('.timeline-mark').click()")
    page.wait_for("log.scrollTop < 50")
    paged_chat(page, tmp_path, 20, long_tail=True)
    assert page.eval("log.querySelectorAll('.you').length") == 1
    assert page.eval("document.querySelectorAll('.timeline-mark').length") == 17
    assert page.eval("document.querySelector('.timeline-mark[aria-current]').dataset.start") == '19'


def test_wheel_prefetch_while_streaming_keeps_focus_and_reader_position(page, tmp_path):
    paged_chat(page, tmp_path, 15)
    page.eval("""window.anchor = log.querySelector('.you'); window.held = anchor.querySelector('.back');
        held.focus({preventScroll:true}); show({type:'text',delta:'In progress'}); window.stream = view.text;
        window.realApi = api; window.requests = 0;
        api = (url, ...args) => url.includes('history?before=') ? new Promise(resolve => {
          requests++; window.resumePage = () => resolve(realApi(url, ...args));
        }) : realApi(url, ...args); true""")
    assert not page.eval("log.querySelector('.history-edge button')")
    wheel(page, page.eval("Math.round(log.clientHeight * .35 - log.scrollTop)"))
    page.wait_for("requests === 1 && log.querySelector('.history-edge').textContent === 'Loading…'")
    assert page.eval("log.scrollTop > 100 && !view.stuck")
    before = page.eval("log.scrollTop")
    wheel(page, -55)
    page.wait_for(f"log.scrollTop < {before}")
    page.eval("window.y = anchor.getBoundingClientRect().top; show({type:'text',delta:' continuing'.repeat(200)});"
              "resumePage(); true")
    page.wait_for("log.querySelectorAll('.you').length === 6 && !view.pendingRender")
    assert page.eval("Math.abs(anchor.getBoundingClientRect().top - y)") < 2
    assert page.eval("document.activeElement === held && requests === 1 && stream === view.text && !view.stuck")
    assert page.eval("!$('latest').hidden && view.unseenContent && !log.querySelector('.history-edge').textContent")
    page.eval("$('latest').click()")
    page.wait_for("view.stuck && fromBottom() < 2 && $('latest').hidden")


def test_short_history_fills_until_scrollable_or_exhausted(page, tmp_path):
    page.set_viewport(1280, 2200)
    paged_chat(page, tmp_path, 24)
    page.wait_for("log.scrollHeight > log.clientHeight && fromBottom() < 2")
    assert page.eval("log.querySelectorAll('.you').length") == 6
    assert page.eval("view.stuck && !log.querySelector('.history-edge button')")
    paged_chat(page, tmp_path, 4)
    page.wait_for("log.querySelectorAll('.you').length === 4")
    assert page.eval("log.scrollHeight === log.clientHeight && !log.querySelector('.history-edge')")
    assert page.eval("view.sent.length === 4 && view.stuck")


def test_history_failure_requires_explicit_retry_in_both_directions(page, tmp_path):
    paged_chat(page, tmp_path, 20)
    page.eval("""window.realApi = api; window.attempts = 0;
        api = (url, ...args) => (url.includes('history?before=') || url.includes('&after=')) && ++attempts % 2
          ? Promise.reject(new Error('offline')) : realApi(url, ...args); true""")
    wheel(page, -2000)
    retry = "log.querySelector('.history-edge button')"
    page.wait_for(f"{retry}?.textContent === 'Retry loading earlier messages'")
    wheel(page, -100)
    page.eval("freehandLanguage('zh')")
    page.wait_for(f"{retry}?.textContent === '重试加载更早消息'")
    assert page.eval("attempts") == 1
    page.eval(f"{retry}.focus()")
    page.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Enter", "code": "Enter",
                                         "windowsVirtualKeyCode": 13, "text": "\r"})
    page.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13})
    page.wait_for("log.querySelectorAll('.you').length === 6")
    assert page.eval(f"!{retry} && attempts === 2 && log.contains(document.activeElement)")
    click(page, turn_target(page, 2))
    page.wait_for("log.querySelector('.you').dataset.n === '2'")
    wheel(page, 800)
    page.wait_for(f"{retry}?.textContent === '重试加载后续消息'")
    assert page.eval("attempts") == 3
    page.eval(f"{retry}.click()")
    page.wait_for("log.querySelectorAll('.you').length === 12")
    assert page.eval(f"!{retry} && attempts === 4")


def test_stale_page_after_latest_redraw_or_switch_cannot_insert(page, tmp_path):
    paged_chat(page, tmp_path, 20)
    page.eval("""window.realApi = api;
        api = async (url, body, signal) => {
          const result = await realApi(url, body, signal);
          if (url.includes('history?before=') || url.includes('&after=')) {
            window.pendingSignal = signal;
            await new Promise(resolve => { window.releasePage = resolve; });
          }
          return result;
        }; true""")
    click(page, turn_target(page, 3))
    page.wait_for("log.querySelector('.you').dataset.n === '3'")
    wheel(page, 800)
    page.wait_for("!!window.releasePage")
    page.eval("$('latest').click(); releasePage(); window.releasePage = null")
    assert page.eval("pendingSignal.aborted && view.stuck && log.querySelectorAll('.you').length === 3")
    for switch in (True, False):
        wheel(page, -2000)
        page.wait_for("!!window.releasePage")
        if switch:
            paged_chat(page, tmp_path, 10)
        else:
            draw(page, history(2))
        page.eval("releasePage(); window.releasePage = null")
        assert page.eval("pendingSignal.aborted && !log.querySelector('.history-edge button')")
        assert page.eval("[...log.querySelectorAll('.you')].map(n=>+n.dataset.n)") == ([7, 8, 9] if switch else [0, 1])


def test_continuous_scroll_to_both_ends_without_observer(page, tmp_path):
    page.eval("window.IntersectionObserver = undefined")
    paged_chat(page, tmp_path, 18)
    page.eval("window.tail = log.querySelector('.you'); "
              "document.querySelector('.timeline-mark[data-start=\"6\"]').click()")
    page.wait_for("log.querySelector('.you').dataset.n === '6'")
    for first in (3, 0):
        wheel(page, -2200)
        page.wait_for(f"log.querySelector('.you').dataset.n === '{first}'")
    for count in (15, 18):
        wheel(page, page.eval("Math.round(tail.getBoundingClientRect().top "
                              "- log.getBoundingClientRect().top - log.clientHeight * 1.15)"))
        page.wait_for(f"log.querySelectorAll('.you').length === {count}")
    assert page.eval("[...log.querySelectorAll('.you')].map(n=>+n.dataset.n)") == list(range(18))
    assert page.eval("tail.isConnected && !log.querySelector('.history-edge') && view.sent.length === 18")
    wheel(page, 4000)
    page.wait_for("view.stuck && fromBottom() < 2")


def test_stalled_cursor_stops_short_page_fill_until_retry(page, tmp_path):
    page.set_viewport(1280, 2200)
    page.eval("""window.realApi = api; window.requests = 0;
        api = async (url, ...args) => {
          const data = await realApi(url, ...args);
          if (url.includes('history?before=') && ++requests === 1) {
            data.before = new URL(url, location.origin).searchParams.get('before');
          }
          return data;
        }; true""")
    paged_chat(page, tmp_path, 10)
    page.wait_for("!!log.querySelector('.history-edge button')")
    page.set_viewport(1280, 2300)
    wheel(page, -50)
    page.eval("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))")
    assert page.eval("requests === 1 && log.querySelectorAll('.you').length === 3 && view.sent.length === 3")
    page.eval("log.querySelector('.history-edge button').click()")
    page.wait_for("log.querySelectorAll('.you').length === 6")
    assert page.eval("requests === 2 && view.sent.length === 6 && !log.querySelector('.history-edge button')")


def next_paint(page):
    page.eval("new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done(true))))")


def test_first_mark_replaces_reading_anchor_before_cached_image_load(page, tmp_path):
    page.set_viewport(1280, 820)
    paged_chat(page, tmp_path, 30, image=True)
    # Warm the local image cache, then jump from an actual reading position rather than the sticky bottom.
    for up in (0, 400, 850):
        if up:
            click(page, '#latest')
            page.wait_for("view.stuck && fromBottom() < 2 && log.querySelectorAll('.you').length === 3")
            wheel(page, -up)
            page.wait_for("!view.stuck && fromBottom() >= 399")
        page.eval("performance.clearResourceTimings()")
        click(page, '.timeline-mark:first-child')
        page.wait_for("log.querySelector('.md-img')?.naturalWidth === 1 && document.activeElement.dataset.n === '0'")
        next_paint(page)
        assert page.eval("log.scrollTop") == 0
        assert page.eval("log.querySelectorAll('.you').length === 6 && !view.stuck")
        assert page.eval("performance.getEntriesByType('resource').filter(r=>r.name.includes('/history?')).length") == 1
        page.set_viewport(1200, 800)
        next_paint(page)
        assert page.eval("log.scrollTop") == 0
        page.set_viewport(1280, 820)


def test_oversized_first_turn_keeps_question_at_top_when_wheeling_up(page, tmp_path):
    paged_chat(page, tmp_path, 1, long_tail=True)
    click(page, '.timeline-mark:first-child')
    page.wait_for("document.activeElement.dataset.n === '0'")
    for count in (160, 165):
        wheel(page, -35)
        page.wait_for(f"(log.textContent.match(/long answer /g) || []).length === {count}", timeout=4)
        next_paint(page)
        assert page.eval("log.scrollTop") == 0
        assert page.eval("document.activeElement === log.querySelector('.you')")
        assert page.eval("log.querySelectorAll('.back').length") == 1
    wheel(page, 140)
    page.wait_for("log.scrollTop > 100")
    assert page.eval("!view.stuck && !log.querySelector('.history-edge')")


def test_new_scroll_wins_over_pending_jump_and_image_restore(page, tmp_path):
    paged_chat(page, tmp_path, 30, image=True)
    page.eval("""window.realApi = api;
        api = async (url, ...args) => {
          const data = await realApi(url, ...args);
          if (url.includes('history?around=0&')) await new Promise(resolve => { window.resumeJump = resolve; });
          return data;
        }; true""")
    click(page, '.timeline-mark:first-child')
    page.wait_for('!!window.resumeJump')
    wheel(page, -200)
    page.wait_for('!view.stuck && fromBottom() >= 199')
    page.eval('window.readAt = log.scrollTop; resumeJump()')
    next_paint(page)
    assert page.eval("log.scrollTop === readAt && log.querySelector('.you').dataset.n === '27'")
    click(page, turn_target(page, 7))
    page.wait_for("document.activeElement.dataset.n === '7'")
    next_paint(page)
    y = page.eval("document.activeElement.getBoundingClientRect().top - log.getBoundingClientRect().top")
    assert abs(y - 16) < 2
    # The browser can deliver load before the scroll event for a newer movement.
    page.eval("log.scrollTop += 135; window.moved = log.scrollTop; "
              "log.querySelector('.say').dispatchEvent(new Event('load'))")
    next_paint(page)
    assert page.eval("log.scrollTop === moved")


def test_timeline_glides_to_first_and_local_turns_without_paging(page, tmp_path):
    motion = {'name': 'prefers-reduced-motion', 'value': 'no-preference'}
    page.call('Emulation.setEmulatedMedia', {'features': [motion]})
    paged_chat(page, tmp_path, 30, image=True)
    wheel(page, -400)
    page.wait_for('!view.stuck && fromBottom() >= 399')
    page.eval("window.steps = []; log.addEventListener('scroll', () => steps.push(log.scrollTop)); "
              "performance.clearResourceTimings()")
    for target in (0, 2, 0):
        page.eval('steps.length = 0')
        click(page, turn_target(page, target))
        page.wait_for(f"document.activeElement.dataset.n === '{target}'")
        if target:
            page.wait_for('Math.abs(document.activeElement.getBoundingClientRect().top - '
                          'log.getBoundingClientRect().top - 16) < 1', timeout=3)
        else:
            page.wait_for("log.scrollTop === 0 && log.querySelector('.md-img')?.naturalWidth === 1", timeout=3)
        next_paint(page)
        assert page.eval('new Set(steps).size') >= 3
        assert page.eval('!view.stuck && log.querySelectorAll(".you").length === 6')
    assert page.eval("performance.getEntriesByType('resource').filter(r=>r.name.includes('/history?')).length") == 1


def test_pointer_interrupts_glide_and_restores_scroll_anchoring(page):
    motion = {'name': 'prefers-reduced-motion', 'value': 'no-preference'}
    page.call('Emulation.setEmulatedMedia', {'features': [motion]})
    draw(page, history(8))
    start = page.eval('log.scrollTop')
    assert start > 0
    # Interrupt within one frame so this also exercises the first pending animation callback on slow hosts.
    assert page.eval("""(() => {
      log.style.overflowAnchor = 'auto';
      document.querySelector('.timeline-mark:first-child').click();
      if (!log.timelinePage.glide || log.style.overflowAnchor !== 'none') return false;
      log.dispatchEvent(new PointerEvent('pointerdown'));
      return !log.timelinePage.glide && log.style.overflowAnchor === 'auto';
    })()""")
    next_paint(page)
    assert page.eval('log.scrollTop') == start
    assert page.eval("!log.querySelector('.timeline-landing')")


def test_find_searches_the_conversation_that_replaced_the_one_on_screen(page):
    def said(*texts):
        return [{"type": "user", "n": i, "at": 1732500000 + i, "text": text} for i, text in enumerate(texts)]

    def count(expected):
        page.wait_for(f"document.getElementById('findcount').textContent === '{expected}'", timeout=5)

    draw(page, said("a needle here"))
    page.eval("openFind(); $('findtext').value = 'needle'; findMatches()")
    count("1 of 1")
    draw(page, said("nothing to see"))
    count("No matches")
    draw(page, said("needle one", "needle two"))
    count("1 of 2")
    page.eval("clearSession()")
    count("No matches")


def test_history_replay_scrolls_only_once(page):
    page.call('Performance.enable')

    def layouts():
        return next(m['value'] for m in page.call('Performance.getMetrics')['metrics'] if m['name'] == 'LayoutCount')

    before = layouts()
    page.eval(f'drawHistory({json.dumps(history(40))})')
    assert layouts() - before < 12
    assert page.eval('fromBottom() < 2')


def long_session(count=75):
    d = session.create(None, interactive=True)
    (d / 'log').mkdir(exist_ok=True)
    with (d / 'log' / 'journal.jsonl').open('w', encoding='utf-8') as journal:
        for i in range(count):
            for event in [dict(kind='user', text=f'Question {i}', ts=1700000000 + i * 10),
                          dict(kind='tool_call', tool='bash', args=json.dumps({'command': f'echo example-{i}'})),
                          dict(kind='tool_result', tool='bash', exit_code=0),
                          dict(kind='assistant', text=f'Answer {i}', ts=1700000005 + i * 10)]:
                journal.write(json.dumps(event) + '\n')
    return d.name


def watch_pages(page):
    """Count layout passes inside the 64-turn window, not the size of the entire conversation."""
    page.set_viewport(1280, 460)
    page.eval(f'openSession("{long_session(110)}")')
    page.eval("window.originalApi = api; window.originalNodes = earlierNodes; "
              "window.requests = window.insertions = 0; window.onPage = () => {}; "
              "api = async (...args) => { if (args[0].includes('history?before=')) { "
              "requests++; await onPage(requests); } return originalApi(...args); }; "
              "earlierNodes = (...args) => { insertions++; return originalNodes(...args); }; void 0")


def test_find_loads_every_older_page_but_lays_the_conversation_out_once(page):
    watch_pages(page)
    page.eval("openFind(); $('findtext').value = 'Question'; findMatches()")
    page.wait_for("$('findcount').textContent === '1 of 64'", timeout=20)
    assert page.eval("[requests, insertions]") == [21, 1]
    assert page.eval("[...log.querySelectorAll('.you')].map(n => Number(n.dataset.n))") == list(range(46, 110))
    assert page.eval("!log.timelinePage.before && view.sent.length === 64")


def test_typing_while_older_pages_load_shares_them_and_closing_find_stops_early(page):
    watch_pages(page)
    page.eval("openFind(); onPage = (n) => { if (n === 2) { $('findtext').value = 'Question 7'; "
              "findMatches(); } }; $('findtext').value = 'Q'; findMatches()")
    page.wait_for("$('findcount').textContent === '1 of 10'", timeout=20)
    assert page.eval("[requests, insertions]") == [21, 1]
    page.eval("closeFind(); requests = insertions = 0; onPage = () => closeFind(); void 0")
    page.eval(f'openSession("{long_session(110)}")')
    page.eval("openFind(); $('findtext').value = 'Question'; findMatches()")
    page.wait_for("insertions === 1 && !log.timelinePage.before.pending")
    assert page.eval("[requests, insertions]") == [1, 1]
    assert page.eval("$('findbar').hidden && !!log.timelinePage.before")


def test_a_failed_older_page_keeps_the_ones_before_it_and_can_be_retried(page):
    watch_pages(page)
    page.eval("onPage = (n) => { if (n === 2) throw new Error('offline'); }; "
              "openFind(); $('findtext').value = 'Question'; findMatches()")
    page.wait_for("!!log.timelinePage.before?.failed")
    assert page.eval("[requests, insertions, log.querySelectorAll('.you').length]") == [2, 1, 6]
    page.eval("log.timelinePage.before.querySelector('button').click()")
    page.wait_for("!log.timelinePage.before?.pending")
    page.eval("findMatches()")
    page.wait_for("$('findcount').textContent === '1 of 64'", timeout=20)
    assert page.eval("requests") == 22


def test_up_recalls_unloaded_session_inputs_before_other_sessions_without_rendering_work(page):
    d = session.create(None, interactive=True)
    (d / 'log').mkdir(exist_ok=True)
    first = 'First request ' + 'x' * 300  # the timeline preview alone cannot restore this
    events = [dict(kind='user', text=first), dict(kind='user', text='Follow-up', queued=True),
              dict(kind='user', text='Latest request')]
    for i in range(210):
        events.extend([dict(kind='tool_call', tool='bash', args='{}'), dict(kind='tool_result', tool='bash')])
    (d / 'log' / 'journal.jsonl').write_text(''.join(json.dumps(e) + '\n' for e in events))
    page.eval(f'openSession("{d.name}")')
    page.eval("rememberSent('Another conversation'); setInput('Draft', 0)")
    assert page.eval("log.querySelectorAll('.you').length") == 1
    for expected in ['Latest request', 'Follow-up', first, 'Another conversation']:
        e2e._press(page, 'ArrowUp', 38)
        page.wait_for(f'input.value === {json.dumps(expected)}', timeout=2)
    for expected in [first, 'Follow-up', 'Latest request', 'Draft']:
        e2e._press(page, 'ArrowDown', 40)
        assert page.eval('input.value') == expected
    assert page.eval("log.querySelectorAll('.you').length === 1 && !!log.timelinePage.before")


def test_rapid_recall_shares_a_page_request_and_never_replaces_new_typing(page):
    # Leave an unloaded page for recall rather than letting the initial viewport fill consume it.
    page.set_viewport(1280, 500)
    sid = long_session(6)
    page.eval(f'openSession("{sid}")')
    page.eval("window.originalFetch = fetch; window.requestCount = 0; "
              "fetch = async (...args) => {if (String(args[0]).includes('history=sent')) {requestCount++; await gate;} "
              "return originalFetch(...args)}")
    for edit in (False, True):
        page.eval("window.gate = new Promise(resolve => window.release = resolve); "
                  "input.focus(); for(let i=0; i<5; i++) backlogStep(true)")
        assert page.eval('input.value') == 'Question 3'
        if edit:
            e2e._type(page, ' edited')
        page.eval('release()')
        page.wait_for('!backlog.loading')
        assert page.eval('input.value') == ('Question 3 edited' if edit else 'Question 1')
        assert page.eval('requestCount') == (2 if edit else 1)
        if not edit:
            page.eval('for (let i=0; i<5; i++) backlogStep(false)')
            assert page.eval('input.value') == ''


def test_old_search_finishing_after_navigation_keeps_the_new_match_count(page):
    page.eval(f'openSession("{long_session()}")')
    page.eval("window.originalApi = api; window.gate = new Promise(resolve => window.release = resolve); "
              "api = async (...args) => { const data = await originalApi(...args); "
              "if (args[0].includes('history?before=')) { window.blocked = true; await gate; } return data; }; "
              "window.originalFind = findEarlier; findEarlier = (...args) => window.pending = originalFind(...args); "
              "openFind(); $('findtext').value = 'Question 0'; findMatches()")
    try:
        page.wait_for("window.blocked === true && Boolean(window.pending)")
        page.eval("findEarlier = originalFind")
        page.eval(f'openSession("{long_session(1)}")')
        page.wait_for("$('findcount').textContent === '1 of 1'")
    finally:
        page.eval("api = originalApi; release(); pending")
    assert page.eval("$('findcount').textContent") == "1 of 1"
    assert page.eval("finder.ranges.map(r => r.toString())") == ["Question 0"]


def jump_to_latest_with_pending_fill(page, tmp_path):
    page.set_viewport(1300, 680)
    events = history(30)
    for event in events[-9:]:
        if event['type'] == 'assistant':
            event['text'] = 'Short reply'
    paged_chat(page, tmp_path, 30, events=events)
    click(page, turn_target(page, 10))
    page.wait_for("document.activeElement.dataset.n === '10' && !log.timelinePage.glide")
    # More reading room (e.g. after closing a large draft) exposes the gap above the live tail.
    page.set_viewport(1300, 1060)
    next_paint(page)
    page.eval("""window.fills = []; window.realRequest = api;
      api = async (url, ...args) => {
        const result = await realRequest(url, ...args);
        if (url.includes('/history?')) {
          fills.push(url.includes('before=') ? 'before' : 'after');
          if (!window.releaseFill) await new Promise(done => { window.releaseFill = done; });
        }
        return result;
      }; true""")
    click(page, turn_target(page, 29))
    page.wait_for("!!window.releaseFill && !log.timelinePage.glide && fromBottom() < 2", timeout=4)


@pytest.mark.parametrize('motion', ['reduce', 'no-preference'])
def test_latest_dot_stays_at_target_when_a_visible_gap_fills(page, tmp_path, motion):
    page.call('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-reduced-motion', 'value': motion}]})
    jump_to_latest_with_pending_fill(page, tmp_path)
    page.eval("""window.latestAsk = document.activeElement;
        window.landedY = latestAsk.getBoundingClientRect().top; releaseFill()""")
    page.wait_for("!!log.querySelector('.you[data-n=\"24\"]')", timeout=4)
    next_paint(page)
    assert page.eval('fills') == ['before']
    assert page.eval('Math.abs(latestAsk.getBoundingClientRect().top - landedY)') < 2
    assert page.eval("fromBottom() < 2 && document.activeElement === latestAsk && latestAsk.dataset.n === '29'")
    assert page.eval("document.querySelector('.timeline-mark[aria-current]').dataset.start") == '29'
    assert page.eval("[...log.querySelectorAll('.you')].map(n => +n.dataset.n)") == list(range(24, 30))


@pytest.mark.parametrize('interrupt', ['wheel', 'jump'])
def test_latest_dot_pending_fill_yields_to_reader(page, tmp_path, interrupt):
    jump_to_latest_with_pending_fill(page, tmp_path)
    if interrupt == 'wheel':
        wheel(page, -260)
        page.wait_for('!view.stuck && fromBottom() > 200')
    else:
        click(page, turn_target(page, 6))
        page.wait_for("document.activeElement.dataset.n === '6' && !log.timelinePage.glide")
    page.eval('window.readAt = log.scrollTop; window.held = document.activeElement; releaseFill()')
    next_paint(page)
    assert page.eval('!view.stuck && document.activeElement === held && log.scrollTop === readAt')
    assert page.eval("!log.querySelector('.you[data-n=\"24\"]') && !log.querySelector('.history-edge button')")


def test_a_slow_find_replay_can_be_cancelled_before_it_touches_the_live_tail(page):
    watch_pages(page)
    # Make the first detached render consume a frame, then cancel as a new navigation would.
    page.eval('''(() => {
      const live = view, visible = log, draw = show, now = performance.now.bind(performance);
      const tail = log.querySelector('.you:last-of-type') || log.querySelector('.you');
      show = event => {
        draw(event);
        if (log === visible) return;
        show = draw;
        window.rendered = visible.timelinePage.before.pending;
        performance.now = () => now() + 100;
        setTimeout(() => {
          delete performance.now;
          closeFind();
          visible.timelinePage.cancel();
          window.atCancel = [view === live, log === visible, visible.contains(tail), live.sent.length];
        }, 0);
      };
      openFind(); $('findtext').value = 'Question'; findMatches();
    })()''')
    page.wait_for('!!window.atCancel')
    assert page.eval('rendered.then(() => atCancel)') == [True, True, True, 3]
    assert page.eval('log.querySelectorAll(".you").length') == 3
    page.eval("openFind(); $('findtext').value = 'Question'; findMatches()")
    page.wait_for("$('findcount').textContent === '1 of 64'", timeout=20)
    assert page.eval('view.sent.length') == 64
