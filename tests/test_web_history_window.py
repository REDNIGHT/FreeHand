"""The transcript and its navigation share a fixed display boundary, not a destructive history limit."""
from __future__ import annotations

from browser_ui import click
from freehand import control
import test_web_timeline as timeline
from test_web_reading_position import append_turns

page = timeline.page
QUESTIONS = "[...log.querySelectorAll('.you:not(.queued)')].map(node => +node.dataset.n)"
MARKS = "[...document.querySelectorAll('.timeline-mark')].flatMap(m => " \
        "Array.from({length: m.dataset.end - m.dataset.start + 1}, (_, i) => +m.dataset.start + i))"


def test_thousand_turn_chat_stops_at_oldest_visible_question_in_find_scroll_and_jump(page, tmp_path):
    folder = timeline.paged_chat(page, tmp_path, 1000)
    original = (folder / 'log/journal.jsonl').read_bytes()
    assert page.eval(QUESTIONS) == [997, 998, 999]
    assert page.eval(MARKS) == list(range(936, 1000))
    page.eval('performance.clearResourceTimings()')
    timeline.hover(page, '.timeline-mark:first-child')
    page.wait_for("document.querySelectorAll('.timeline-row').length === 16")
    assert page.eval("document.querySelector('.timeline-row').textContent.includes('问题 937 ')")
    click(page, '.timeline-mark:first-child')
    page.wait_for("document.activeElement.dataset.n === '936' && log.scrollTop === 0")
    assert page.eval('!log.timelinePage.before && !!log.timelinePage.range')
    timeline.wheel(page, -1200)
    timeline.next_paint(page)
    assert page.eval("performance.getEntriesByType('resource').filter(r=>r.name.includes('/history?')).length") == 1
    page.eval("openFind(); $('findtext').value = '问题 936 '; findMatches()")
    page.wait_for("!log.querySelector('.history-edge') && $('findcount').textContent !== 'Searching…'")
    assert page.eval(QUESTIONS) == list(range(936, 1000))
    assert page.eval('!finder.ranges.length && view.sent.length === 64 && !log.timelinePage.before')
    assert not page.eval("log.textContent.includes('Answer 936')")
    assert (folder / 'log/journal.jsonl').read_bytes() == original
    assert len([e for e in control.history(folder) if e['type'] == 'user']) == 1000


def test_live_window_evicts_whole_turn_and_not_the_reading_anchor(page):
    events = timeline.history(64)
    events.insert(1, {'type': 'user', 'text': 'queued in first turn', 'queued': True})
    events.insert(2, {'type': 'tool', 'name': 'bash', 'args': {'command': 'echo old'}, 'output': 'old output'})
    events.insert(3, {'type': 'tool', 'name': 'request_user_input', 'args': {'questions': [{'title': 'Format?'}]},
                      'answers': [{'question': 'Format?', 'answer': 'CSV'}], 'done': True, 'status': 'Answered'})
    timeline.draw(page, events)
    assert page.eval("log.querySelector('.you.reply .asked-answer').textContent") == 'CSV'
    # Initial composer resizing can move the preview between pointer down and release.
    page.wait_for("!log.classList.contains('arriving')")
    click(page, timeline.turn_target(page, 23))
    page.wait_for("document.activeElement.dataset.n === '23'")
    page.eval("""window.held = document.activeElement; window.y = held.getBoundingClientRect().top;
        show({type:'user', n:64, text:'Next'}); show({type:'text', delta:'Still streaming'});
        show({type:'user', n:0, text:'late echo'}); true""")
    page.wait_for("document.querySelector('.timeline-mark:first-child').dataset.start === '1'")
    assert page.eval(QUESTIONS) == page.eval(MARKS) == list(range(1, 65))
    assert page.eval("view.sent.length === 64 && !/queued in first turn|old output|late echo/.test(log.textContent)")
    assert page.eval("held.isConnected && !view.stuck && Math.abs(held.getBoundingClientRect().top - y) < 2")
    assert page.eval("view.text.node.isConnected && view.userMessages.size === 64")
    timeline.draw(page, timeline.history(12))
    page.wait_for("document.querySelector('.timeline-mark:last-child').dataset.end === '11'")
    assert page.eval(MARKS) == page.eval(QUESTIONS) == list(range(12))


def test_external_answer_keeps_one_timeline_target_and_the_existing_question(page):
    page.eval("""
      window.question = {type:'user', n:0, text:'Export', at:1};
      window.ask = {type:'tool', name:'request_user_input', args:{questions:[{title:'Format?'}]}, done:false};
      drawHistory([question, ask], true, {total:1});
      window.originalQuestion = log.querySelector('.you');
      const answer = {...ask, done:true, status:'Answered', at:60, asked_at:10,
                      answers:[{question:'Format?', answer:'JSON'}]};
      updateExternalHistory({total:1, history:[question,answer,{type:'assistant',text:'Done',at:63}],
                             state:{busy:false}});
    """)
    assert page.eval("originalQuestion.isConnected && !log.querySelector('.step.asked')")
    assert page.eval("log.querySelector('.asked-answer')?.textContent") == 'JSON'
    assert page.eval("view.sent") == ['Export']
    timeline.next_paint(page)
    assert page.eval(MARKS) == [0]


def test_external_append_and_pending_backward_page_cannot_restore_expired_turns(page, tmp_path):
    folder = timeline.paged_chat(page, tmp_path, 64)
    click(page, timeline.turn_target(page, 2))
    page.wait_for("document.activeElement.dataset.n === '2'")
    page.eval("""window.actualApi = api;
        api = async (url, ...args) => {
          const result = await actualApi(url, ...args);
          if (url.includes('history?before=')) await new Promise(resolve => { window.release = resolve; });
          return result;
        }; true""")
    timeline.wheel(page, -100)
    page.wait_for('!!window.release')
    append_turns(folder, 64)
    page.wait_for("document.querySelector('.timeline-mark:first-child').dataset.start === '1'")
    page.eval('release()')
    page.wait_for("!log.timelinePage.before")
    assert page.eval(QUESTIONS)[:4] == [1, 2, 3, 4]
    assert page.eval(MARKS) == list(range(1, 65))
    append_turns(folder, 65, 2)
    page.wait_for("document.querySelector('.timeline-mark:first-child').dataset.start === '3'")
    assert page.eval(QUESTIONS)[:2] == [3, 4]
    assert page.eval("!log.timelinePage.before && !view.stuck && view.unseenContent")


def test_oldest_retained_turn_keeps_its_own_reply_slices(page, tmp_path):
    events = timeline.history(65)
    events[4:4] = [{'type': 'assistant', 'text': f'slice {i}', 'at': 1732500121} for i in range(165)]
    timeline.paged_chat(page, tmp_path, 65, events=events)
    page.eval("openFind(); $('findtext').value = 'slice 0'; findMatches()")
    page.wait_for("!log.querySelector('.history-edge') && !$('findwork').hidden")
    assert not page.eval("finder.ranges.length")
    page.eval("$('findwork').click()")
    page.wait_for("finder.ranges.length === 1")
    assert page.eval("finder.ranges[0].toString()") == 'slice 0'
    assert page.eval(QUESTIONS) == list(range(1, 65))
    assert page.eval("(log.textContent.match(/slice /g) || []).length === 165 && !log.timelinePage.before")
    assert page.eval("log.querySelectorAll('.you[data-n=\"1\"] .back').length === 1")


def test_pending_jump_cannot_reopen_the_turn_evicted_during_fetch(page, tmp_path):
    timeline.paged_chat(page, tmp_path, 64)
    page.eval("""window.realApi = api;
        api = async (url, ...args) => {
          const result = await realApi(url, ...args);
          if (url.includes('history?around=0&')) await new Promise(resolve => { window.release = resolve; });
          return result;
        }; true""")
    click(page, '.timeline-mark:first-child')
    page.wait_for('!!window.release')
    page.eval("show({type:'user', n:64, text:'New question'}); release()")
    page.wait_for("!log.timelinePage.jump && document.querySelector('.timeline-mark').dataset.start === '1'")
    assert page.eval(QUESTIONS) == [61, 62, 63, 64]
    assert page.eval("!log.timelinePage.range && !log.querySelector('.timeline-landing')")
    assert page.eval(MARKS) == list(range(1, 65))
