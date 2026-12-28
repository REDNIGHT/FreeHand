"""Reading the transcript during local and external turns in an isolated Chrome profile."""
from __future__ import annotations

import json

import pytest

from browser_ui import click
import test_web_timeline as timeline

page = timeline.page


def chat(page, tmp_path, motion):
    page.call('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-reduced-motion', 'value': motion}]})
    folder = timeline.paged_chat(page, tmp_path, 30, image=True)
    page.eval("""window.y = node => node.getBoundingClientRect().top - log.getBoundingClientRect().top;
        window.requests = []; window.realApi = api;
        api = (url, ...args) => {
          if (url.includes('/history?')) requests.push(url);
          return realApi(url, ...args);
        }; true""")
    return folder


def start_turn(page):
    page.eval("show({type:'user', n:30, text:'New question'}); show({type:'model_call'})")
    page.wait_for("view.stuck && fromBottom() < 2 && !!log.querySelector('.turn.live')")


def stream(page, text):
    page.eval(f"show({{type:'text', delta:{json.dumps(text)}}}); show({{type:'block_end'}})")
    page.wait_for('!view.paced.size')
    timeline.next_paint(page)


def run_tool(page):
    stream(page, 'Checking now.\n\nOne more step.')
    page.eval("""show({type:'tool_start', name:'bash', args:{command:'echo hello'}});
        show({type:'tool_output', delta:'hello'}); show({type:'tool_end', ok:true, output:'hello'});
        show({type:'model_call'})""")
    timeline.next_paint(page)


@pytest.mark.parametrize('motion', ['no-preference', 'reduce'])
@pytest.mark.parametrize('tool', [False, True])
def test_turn_end_keeps_visible_question(page, tmp_path, motion, tool):
    chat(page, tmp_path, motion)
    start_turn(page)
    page.eval("""window.question = log.querySelector('.you[data-n="29"]'); log.scrollTop += y(question) - 80""")
    page.wait_for('!view.stuck')
    before = page.eval('y(question)')
    assert abs(before - 80) < 2
    if tool:
        run_tool(page)
        assert abs(page.eval('y(question)') - before) < 2
    stream(page, 'Final reply.')
    assert abs(page.eval('y(question)') - before) < 2
    after = page.eval("show({type:'turn_end', status:'done'}); y(question)")
    assert abs(after - before) < 2
    timeline.next_paint(page)
    assert abs(page.eval('y(question)') - before) < 2
    assert page.eval("!view.stuck && view.unseenContent && !$('latest').hidden && requests.length === 0")
    assert not page.eval("!!log.querySelector('.turn.live')")
    if tool:
        page.eval("log.querySelector('.turn > summary').click()")
        page.wait_for("log.querySelector('.turn[open] .say')?.textContent.includes('Checking now')")


@pytest.mark.parametrize('motion', ['no-preference', 'reduce'])
def test_reading_inside_final_reply_during_fold(page, tmp_path, motion):
    chat(page, tmp_path, motion)
    start_turn(page)
    run_tool(page)
    # One short line per paragraph so the test can sample a particular line well inside a long answer.
    stream(page, '\n\n'.join(str(i) for i in range(48)))
    page.eval("window.line = view.text.node.querySelectorAll('p')[17]; log.scrollTop += y(line) - 32")
    page.wait_for('!view.stuck')
    before = page.eval('y(line)')
    assert abs(before - 32) < 2
    page.eval("show({type:'turn_end', status:'done'}); true")
    # Check both the transition and its final layout, not just an inverted first animation frame.
    timeline.next_paint(page)
    assert abs(page.eval('y(line)') - before) < 2
    page.wait_for("!log.querySelector(':scope > .say:last-child').getAnimations().length")
    assert abs(page.eval('y(line)') - before) < 2
    assert page.eval('!view.stuck && requests.length === 0 && log.scrollTop === lastScrollTop')


def test_follow_latest_yields_before_scroll_event_and_resumes(page, tmp_path):
    chat(page, tmp_path, 'reduce')
    start_turn(page)
    run_tool(page)
    stream(page, 'First.\n\n' * 40)
    assert page.eval('view.stuck && fromBottom() < 2')
    # The compositor's new offset can be visible to a render before Chrome delivers its scroll event.
    page.eval("""log.scrollTop -= 5; window.readAt = log.scrollTop;
        show({type:'text',delta:'More.\\n\\n'.repeat(12)}); show({type:'block_end'}); scheduleRender()""")
    page.wait_for('!view.pendingRender')
    assert page.eval("!view.stuck && log.scrollTop === readAt && view.unseenContent && !$('latest').hidden")
    timeline.wheel(page, 2000)
    page.wait_for("view.stuck && fromBottom() < 2 && $('latest').hidden && !view.unseenContent")
    stream(page, 'Tail.\n\n' * 20)
    page.eval("show({type:'turn_end',status:'done'})")
    timeline.next_paint(page)
    assert page.eval('view.stuck && fromBottom() < 2')
    timeline.wheel(page, -250)
    page.wait_for('!view.stuck')
    page.eval("window.topBefore = log.scrollTop; show({type:'user',n:31,text:'From another window'})")
    assert page.eval('log.scrollTop === topBefore && !view.stuck && view.unseenContent')
    page.eval("$('latest').click(); show({type:'model_call'})")
    stream(page, 'After returning.\n\n' * 20)
    assert page.eval("view.stuck && fromBottom() < 2 && $('latest').hidden && !requests.length")


def append_turns(folder, n, count=1):
    with (folder / 'log/journal.jsonl').open('a') as f:
        for event in timeline.history(n + count)[3 * n:]:
            event['kind'] = event.pop('type')
            event['ts'] = event.pop('at')
            f.write(json.dumps(event) + '\n')


@pytest.mark.parametrize('motion', ['no-preference', 'reduce'])
def test_external_append_keeps_history_window_and_paging(page, tmp_path, motion):
    folder = chat(page, tmp_path, motion)
    click(page, timeline.turn_target(page, 7))
    page.wait_for("document.activeElement.dataset.n === '7' && !log.timelinePage.glide")
    page.eval("""window.line = log.querySelector('.say p'); window.topBefore = y(line);
        window.gap = log.timelinePage.range.gap; requests.length = 0""")
    append_turns(folder, 30)
    page.wait_for("log.querySelector('.you[data-n=\"30\"]') && log.textContent.includes('Answer 31')")
    timeline.next_paint(page)
    assert page.eval('line.isConnected && gap.isConnected && Math.abs(y(line) - topBefore) < 2')
    assert page.eval("!view.stuck && view.unseenContent && !$('latest').hidden && !requests.length")
    timeline.wheel(page, -2000)
    page.wait_for("log.querySelector('.you').dataset.n === '4'")
    timeline.wheel(page, page.eval('Math.round(y(gap) - log.clientHeight * 1.15)'))
    page.wait_for("!!log.querySelector('.you[data-n=\"12\"]')")
    assert page.eval('requests.length') == 2
    page.eval("$('latest').click()")
    page.wait_for('view.stuck && fromBottom() < 2 && !log.timelinePage.range')
    assert page.eval("!view.unseenContent && log.textContent.includes('Answer 31')")


def test_external_keeps_prefetched_history_and_latest_answer(page, tmp_path):
    folder = chat(page, tmp_path, 'reduce')
    timeline.wheel(page, -3000)
    page.wait_for("log.querySelector('.you').dataset.n === '24'")
    page.eval("""window.held = log.querySelector('.you[data-n="27"]'); window.atY = y(held);
        requests.length = 0""")
    append_turns(folder, 30)
    page.wait_for("log.textContent.includes('Answer 31')")
    assert page.eval("held.isConnected && Math.abs(y(held) - atY) < 2 && view.sent.length === 7 && !requests.length")
    # Keep the same answer in view even if folding a tool above it changes its document offset.
    page.eval("""window.currentLine = () => log.querySelector('.you[data-n="30"] ~ .say p');
        show({type:'assistant', text:'more\\n\\n'.repeat(24)});
        log.scrollTop += y(currentLine()) - 32""")
    timeline.next_paint(page)
    assert abs(page.eval('y(currentLine())') - 32) < 2
    page.eval("""(async () => {
        const data = await api(at('?page=recent'));
        data.history.splice(-2, 0, {type:'tool', name:'bash', args:{command:'echo hi'}, ok:true, done:true});
        data.history.push({type:'assistant', text:'more\\n\\n'.repeat(24)});
        show({...data, type:'external'});
    })()""")
    timeline.next_paint(page)
    assert abs(page.eval('y(currentLine())') - 32) < 2
    assert page.eval('view.sent.length === 7 && !view.stuck && !requests.length && log.scrollTop === lastScrollTop')


def test_external_during_jump_and_rewind_cannot_restore_an_old_window(page, tmp_path):
    folder = chat(page, tmp_path, 'no-preference')
    page.eval("""api = async (url, ...args) => {
        const result = await realApi(url, ...args);
        if (url.includes('history?around=7&')) await new Promise(resolve => {window.resume = resolve});
        return result;
      }; true""")
    click(page, timeline.turn_target(page, 7))
    page.wait_for('!!window.resume')
    append_turns(folder, 30)
    page.wait_for("log.textContent.includes('Answer 31')")
    page.eval('resume()')
    page.wait_for("document.activeElement.dataset.n === '7' && !log.timelinePage.glide")
    assert abs(page.eval('y(document.activeElement)') - 16) < 2
    # Rewind past the selected question, then deliver an obsolete snapshot after switching sessions.
    page.eval(f"window.rewound = {{type:'external', history:{json.dumps(timeline.history(2))}, "
              "state:view.state, total:2}; show(rewound)")
    timeline.next_paint(page)
    assert page.eval("view.stuck && !log.timelinePage.range && log.querySelectorAll('.you').length === 2")
    other = timeline.paged_chat(page, tmp_path, 9)
    page.eval('show(rewound)')
    assert page.eval('view.state.id') == other.name
    assert page.eval("log.querySelector('.you').dataset.n === '6' && !log.textContent.includes('Answer 2')")


def test_external_append_to_sliced_reply_keeps_history_window(page, tmp_path):
    folder = timeline.paged_chat(page, tmp_path, 30, long_tail=True)
    click(page, timeline.turn_target(page, 3))
    page.wait_for("document.activeElement.dataset.n === '3'")
    page.eval('window.held = document.activeElement; window.beforeY = held.getBoundingClientRect().top')
    with (folder / 'log/journal.jsonl').open('a') as f:
        f.write(json.dumps({'kind': 'assistant', 'text': 'Another slice'}) + '\n')
    page.wait_for("log.textContent.includes('Another slice')")
    assert page.eval('held.isConnected && Math.abs(held.getBoundingClientRect().top - beforeY) < 2')
    page.eval("$('latest').click()")
    page.wait_for('view.stuck && fromBottom() < 2')
    assert page.eval("log.querySelectorAll('.you').length === 1 && log.querySelector('.you').dataset.n === '29'")


def test_wheel_takes_over_while_answer_is_still_flowing(page, tmp_path):
    chat(page, tmp_path, 'no-preference')
    start_turn(page)
    page.eval("show({type:'text', delta:'abc '.repeat(65)})")
    page.wait_for('view.text.drawn > 0 && view.paced.size > 0 && fromBottom() < 2')
    timeline.wheel(page, -280)
    page.wait_for('!view.stuck && fromBottom() >= 279')
    assert page.eval('view.paced.size > 0')
    page.eval("""window.line = [...log.querySelectorAll('.you[data-n="29"] + .say p')]
        .find(p => y(p) > 80 && y(p) + p.offsetHeight < log.clientHeight); true""")
    assert page.eval('!!window.line && view.paced.size > 0')
    page.eval("""window.beforeY = y(line); show({type:'text', delta:'finished'});
        show({type:'block_end'}); show({type:'turn_end', status:'done'})""")
    page.wait_for('!view.paced.size')
    assert page.eval('Math.abs(y(line) - beforeY)') < 2
    assert page.eval("view.unseenContent && !view.stuck && !$('latest').hidden && !requests.length")
    page.eval("$('latest').click()")
    page.wait_for('view.stuck && fromBottom() < 2')


def test_downward_wheel_at_rounded_timeline_limit_resumes_following(page):
    # The final reply must fit in the viewport for a jump to hit the bottom clamp.
    page.set_viewport(1280, 1200)
    timeline.draw(page, timeline.history(3))
    click(page, '.timeline-mark:last-child')
    page.wait_for("document.activeElement.dataset.n === '2' && !view.stuck && fromBottom() < 2")
    # Deliver the wheel before the scroll event for the compositor's one-pixel correction.
    assert page.eval("""(() => {
      log.scrollTop = lastScrollTop - 1;
      if (fromBottom() !== 1 || log.scrollTop === lastScrollTop) return false;
      log.dispatchEvent(new WheelEvent('wheel', {deltaY: 100}));
      return view.stuck && fromBottom() < 2 && !view.unseenContent;
    })()""")


def test_external_next_three_turns_do_not_discard_contiguous_page(page, tmp_path):
    folder = chat(page, tmp_path, 'reduce')
    timeline.wheel(page, -350)
    page.wait_for('!view.stuck && fromBottom() >= 349')
    page.eval("""window.held = log.querySelector('.you[data-n="29"]'); window.beforeY = y(held)""")
    assert page.eval('beforeY >= 0 && beforeY < log.clientHeight')
    append_turns(folder, 30, 3)
    page.wait_for("document.querySelector('.timeline-mark:last-child')?.dataset.end === '32'")
    assert page.eval('held.isConnected && Math.abs(y(held) - beforeY) < 2 && !requests.length')
    assert page.eval("[...log.querySelectorAll('.you')].map(node => +node.dataset.n)") == list(range(27, 33))
    assert page.eval('!view.stuck && view.unseenContent && view.sent.length === 6')
    # Jumping to a short last turn can land at the limit. A wheel there produces no scroll event.
    page.eval("""document.querySelector('.timeline-mark[data-start="32"]').click()""")
    page.wait_for("document.activeElement.dataset.n === '32' && !view.stuck && fromBottom() < 2")
    timeline.wheel(page, 100)
    page.wait_for('view.stuck && !view.unseenContent', timeout=3)
    append_turns(folder, 33)
    page.wait_for("log.textContent.includes('Answer 34')")
    assert page.eval('view.stuck && fromBottom() < 2 && !requests.length')


@pytest.mark.parametrize('pages', [1, 2])
def test_external_rolling_slice_preserves_preloaded_replies_and_selection(page, tmp_path, pages):
    folder = timeline.paged_chat(page, tmp_path, 30, long_tail=True)
    for count in (160, 168)[:pages]:
        page.eval('log.scrollTop = 0')
        page.wait_for(f"log.querySelectorAll('.say').length === {count} && !view.stuck")
    page.eval("""window.beforePage = log.timelinePage; window.beforeEdge = beforePage.before;
        window.held = [...log.querySelectorAll('.say p')].find(n => n.getBoundingClientRect().top >
            log.getBoundingClientRect().top + 40);
        window.y = held.getBoundingClientRect().top; window.selected = held.textContent;
        getSelection().selectAllChildren(held); performance.clearResourceTimings(); true""")
    with (folder / 'log/journal.jsonl').open('a') as f:
        f.write(json.dumps({'kind': 'assistant', 'text': 'External addition'}) + '\n')
    page.wait_for("log.textContent.includes('External addition')")
    timeline.next_paint(page)
    assert page.eval('held.isConnected && Math.abs(held.getBoundingClientRect().top - y) < 2')
    assert page.eval('getSelection().toString() === selected && !view.stuck && view.unseenContent')
    assert page.eval('log.timelinePage === beforePage && beforePage.before === beforeEdge')
    assert page.eval("log.querySelectorAll('.say').length") == count + 1
    assert not page.eval("performance.getEntriesByType('resource').some(e => e.name.includes('/history?'))")
