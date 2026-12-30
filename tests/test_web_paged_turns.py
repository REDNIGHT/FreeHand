"""Long tool turns must fold in journal order, not in the order their pages arrived."""
import json

from freehand import session
import test_web_timeline as timeline

page = timeline.page


def long_turn(page, tmp_path, *, later=0, earlier=0, paragraphs=40):
    folder = session.create(tmp_path, interactive=True, web=True)
    (folder / 'messages.json').write_text('[{"time":1}]')
    outputs = folder / 'log' / 'outputs'
    outputs.mkdir(parents=True, exist_ok=True)
    events = []
    for n in range(earlier):
        events.extend([dict(kind='user', text=f'Earlier {n}'), dict(kind='assistant', text='Earlier answer')])
    events.append(dict(kind='user', text='Question'))
    for i in range(126):
        command = f'echo step-{i}'
        path = outputs / f't001_c{i + 1}.txt'
        path.write_text(f'$ {command}\nresult-{i}')
        events.extend([dict(kind='assistant', text=f'Checking {i}'),
                       dict(kind='tool_call', tool='bash', args=json.dumps({'command': command})),
                       dict(kind='tool_result', tool='bash', output=str(path), exit_code=0)])
    events.append(dict(kind='assistant', text='Final conclusion\n\n' + 'Answer paragraph\n\n' * paragraphs))
    for n in range(later):
        events.extend([dict(kind='user', text=f'Later {n}'), dict(kind='assistant', text='Later answer\n\n' * 15)])
    with (folder / 'log' / 'journal.jsonl').open('w') as stream:
        for i, event in enumerate(events):
            stream.write(json.dumps(dict(event, ts=1700000000 + i)) + '\n')
    page.eval(f"openSession('{folder.name}').then(() => true)")
    timeline.next_paint(page)
    return folder


def check_answer(page):
    assert page.eval("log.innerText.includes('Final conclusion') && !log.querySelector('.turn .say.final')")
    assert page.eval("[...log.querySelectorAll(':scope > .say.final')]"
                     ".some(n=>n.dataset.raw.startsWith('Final conclusion'))")
    assert page.eval("[...log.querySelectorAll('.say')].filter(x=>x.dataset.raw?.startsWith('Final conclusion'))"
                     ".length") == 1


def test_new_message_leaves_previous_conclusion_visible_after_prepend(page, tmp_path):
    long_turn(page, tmp_path)
    page.eval("log.scrollTop = 0")
    page.wait_for("log.querySelectorAll('.step').length === 80", timeout=4)
    assert page.eval("log.innerText.includes('Final conclusion')")
    for i in (1, 2):
        page.eval(f"show({{type:'user', n:{i}, text:'Next'}}); show({{type:'model_call'}}); "
                  "show({type:'text', delta:'New reply'}); show({type:'turn_end', status:'done'})")
        timeline.next_paint(page)
        check_answer(page)
    assert page.eval("log.querySelectorAll('.turn').length === 1 && !log.querySelector('.turn').open")


def test_prepend_keeps_one_open_fold_and_lazy_output_in_order(page, tmp_path):
    long_turn(page, tmp_path)
    assert page.eval("log.querySelectorAll(':scope > .turn:not([open])').length") == 1
    assert page.eval("log.querySelectorAll('.step').length === 40 && !log.querySelector(':scope > .work')")
    check_answer(page)
    assert not page.eval("performance.getEntriesByType('resource').some(r=>r.name.includes('tool-output'))")
    page.eval("window.work = log.querySelector('.turn'); work.querySelector('summary').click(); "
              "window.openedStep = work.querySelector('.step'); openedStep.open = true")
    page.wait_for("openedStep.querySelector('pre').textContent.includes('result-86')")
    for count in (80, 120, 126):
        timeline.wheel(page, -4000)
        page.wait_for(f"log.querySelectorAll('.step').length === {count}", timeout=4)
        assert page.eval("work.isConnected && work.open && openedStep.open && work.contains(openedStep)")
        assert page.eval("log.querySelectorAll('.turn').length === 1 && !log.querySelector(':scope > .work')")
        check_answer(page)
    checks = page.eval("[...work.querySelectorAll('.say')].map(x=>x.dataset.raw)")
    assert checks == [f'Checking {i}' for i in range(126)]
    page.eval("work.querySelector('summary').click()")
    assert page.eval("!work.open && !log.innerText.includes('Checking') && log.innerText.includes('Final conclusion')")
    assert page.eval("performance.getEntriesByType('resource').filter(r=>r.name.includes('tool-output')).length") == 1


def test_forward_timeline_pages_join_the_same_tool_turn(page, tmp_path):
    long_turn(page, tmp_path, later=6)
    page.eval("document.querySelector('.timeline-mark:first-child').click()")
    page.wait_for("log.querySelector('.you').dataset.n === '0'")
    page.wait_for("log.innerText.includes('Final conclusion')", timeout=4)
    assert page.eval("log.querySelectorAll('.turn').length === 1 && log.querySelectorAll('.turn .step').length === 126")
    assert page.eval("!log.querySelector(':scope > .work') && !log.innerText.includes('Checking')")
    check_answer(page)


def test_live_slice_stays_live_then_folds_before_the_answer(page, tmp_path):
    long_turn(page, tmp_path)
    page.eval("""(async () => {
      const data = await api(`/api/sessions/${view.session}?page=recent`);
      drawHistory(data.history, true, data);
      window.liveFold = log.querySelector('.turn.live'); liveFold.open = true;
      log.scrollTop = 0;
    })()""")
    page.wait_for("log.querySelectorAll('.step').length === 80", timeout=4)
    assert page.eval("liveFold.isConnected && liveFold.open && liveFold.classList.contains('live')")
    page.eval("show({type:'turn_end',status:'done'})")
    check_answer(page)
    assert page.eval("liveFold.nextElementSibling.matches('.say.final') && !liveFold.classList.contains('live')")
    assert page.eval("[...liveFold.querySelectorAll('.cmd')].map(c=>c.textContent)") == [
        f'echo step-{i}' for i in range(46, 126)]


def test_external_refresh_of_sliced_tail_keeps_one_fold(page, tmp_path):
    long_turn(page, tmp_path)
    page.eval("log.scrollTop -= 200")
    page.wait_for('!view.stuck')
    page.eval("""(async () => {
      const data = await api(`/api/sessions/${view.session}?page=recent`);
      show({type:'external', ...data});
    })()""")
    check_answer(page)
    assert page.eval("log.querySelectorAll('.turn').length === 1 && log.querySelectorAll('.turn .step').length === 40")
    assert page.eval("!log.querySelector(':scope > .work') && !log.innerText.includes('Checking')")


def test_timeline_joins_sliced_tail_without_losing_the_open_disclosure(page, tmp_path):
    long_turn(page, tmp_path, earlier=112)
    page.eval("window.original = log.querySelector('.turn'); original.open = true; "
              "window.conclusion = log.querySelector('.say.final'); true")
    page.eval("document.querySelector('.timeline-mark[data-start=\"111\"]').click()")
    page.wait_for("log.querySelector('.you').dataset.n === '111' && !log.timelinePage.range", timeout=5)
    check_answer(page)
    assert page.eval("original.open && original.isConnected && conclusion.isConnected && "
                     "log.querySelectorAll('.turn').length === 1 && original.querySelectorAll('.step').length === 126")
    page.eval("original.querySelector('summary').click(); show({type:'user', n:113, text:'New message'})")
    assert page.eval("!original.open && !log.innerText.includes('Checking')")
    assert page.eval("original.nextElementSibling === conclusion")
    check_answer(page)


def test_short_conclusion_does_not_drain_hidden_work_pages(page, tmp_path):
    long_turn(page, tmp_path, paragraphs=0)
    assert page.eval("log.scrollHeight === log.clientHeight && log.querySelectorAll('.step').length === 40")
    page.eval("window.fold = log.querySelector('.turn'); fold.querySelector('summary').click()")
    assert page.eval("fold.open && fold.querySelector('.cmd').getClientRects().length > 0")
    page.eval("fold.querySelector('summary').click()")
    timeline.next_paint(page)
    timeline.wheel(page, -70)
    page.wait_for("log.querySelectorAll('.step').length === 80", timeout=4)
    timeline.next_paint(page)
    assert page.eval("!fold.open && fold.isConnected && fold.querySelectorAll('.step').length === 80")
    check_answer(page)


def test_external_merge_preserves_open_steps_and_selection_in_long_reply(page, tmp_path):
    folder = long_turn(page, tmp_path)
    page.eval("""window.work = log.querySelector('.turn'); work.open = true;
        window.openedStep = work.querySelector('.step'); openedStep.open = true""")
    page.wait_for("openedStep.querySelector('pre').textContent.includes('result-86')")
    page.eval('log.scrollTop = 0')
    page.wait_for("work.querySelectorAll('.step').length === 80 && !view.stuck")
    page.eval("""window.selected = log.querySelector('.say.final p');
        getSelection().selectAllChildren(selected); window.topBefore = selected.getBoundingClientRect().top;
        performance.clearResourceTimings()""")
    with (folder / 'log/journal.jsonl').open('a') as stream:
        note = {'kind': 'merge_success', 'merge': {'branch': 'topic', 'target': 'main', 'incoming': False},
                'ts': 1700001000}
        stream.write(json.dumps(note) + '\n')
    page.wait_for("!!log.querySelector('.merge-success')")
    timeline.next_paint(page)
    assert page.eval('work.isConnected && work.open && openedStep.open && work.contains(openedStep)')
    assert page.eval("work.querySelectorAll('.step').length === 80")
    assert page.eval("log.querySelectorAll('.merge-success').length === 1")
    assert page.eval("getSelection().toString() === 'Final conclusion' && "
                     "Math.abs(selected.getBoundingClientRect().top - topBefore) < 2")
    assert not page.eval("performance.getEntriesByType('resource').some(e=>e.name.includes('tool-output'))")
