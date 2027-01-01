"""Manual bookmarks stay separate from the automatic reading position and the normal dot action."""
from contextlib import closing
import json

import pytest

from browser_ui import click, review_screenshots
from fakes import FakeResponses, say
from freehand import session, workbench_state
import test_web_reading_bookmark as reading
import test_web_timeline as timeline

page = timeline.page


def test_bookmark_restores_a_line_across_paging_and_sessions(page, tmp_path):
    folder = reading.long_reply(page, tmp_path)
    top = reading.read_paragraph(page)
    dot = '.timeline-mark[data-start="5"]'
    mark = '.timeline-bookmark[data-start="5"]'
    assert page.eval(f"""(() => {{
        const dot = document.querySelector('{dot}').getBoundingClientRect();
        const mark = document.querySelector('{mark}').getBoundingClientRect();
        return mark.left >= dot.right && mark.top === dot.top && mark.height === dot.height;
    }})()""")
    timeline.hover(page, dot)
    page.wait_for(f"getComputedStyle(document.querySelector('{mark}')).opacity === '1'")
    click(page, mark)
    assert page.eval(f"document.querySelector('{mark}').classList.contains('saved')")
    assert 'Reading paragraph' in page.eval(f"document.querySelector('{mark}').title")
    assert abs(page.eval('relative(para())') - top) < 2
    click(page, '#latest')
    page.wait_for('view.stuck && !para()')
    timeline.paged_chat(page, tmp_path, 20)
    assert page.eval("!document.querySelector('.timeline-bookmark.saved')")
    reading.reopen(page, folder)
    assert page.eval('view.stuck && !para()')
    motion = {'name': 'prefers-reduced-motion', 'value': 'no-preference'}
    page.call('Emulation.setEmulatedMedia', {'features': [motion]})
    page.eval("window.steps = new Set(); log.addEventListener('scroll', () => {"
              "if (log.timelinePage?.glide) steps.add(log.scrollTop); })")
    click(page, mark)
    page.wait_for('!!para() && !log.timelinePage.restoring && !log.timelinePage.glide')
    assert page.eval('steps.size') >= 2
    assert abs(page.eval('relative(para())') - top) < 2
    click(page, mark, button='right')
    assert not page.eval(f"document.querySelector('{mark}').classList.contains('saved')")
    click(page, dot)
    page.wait_for("document.activeElement.dataset.n === '5' && !log.timelinePage.glide")
    assert page.eval('relative(para())') > 100
    page.eval('freehandStorage.flush()')
    page.call('Page.reload')
    page.wait_for("typeof view !== 'undefined' && !!document.querySelector('.timeline-mark')")
    assert page.eval("!document.querySelector('.timeline-bookmark.saved')")


def test_grouped_bookmarks_have_independent_targets(page, tmp_path):
    timeline.paged_chat(page, tmp_path, 22)
    group = '.timeline-mark.group'
    timeline.hover(page, group)
    page.wait_for("document.querySelectorAll('.timeline-entry').length === 6")
    for n in (1, 3):
        click(page, f'.timeline-entry .timeline-bookmark[data-start="{n}"]')
    assert page.eval("document.querySelectorAll('.timeline-entry .saved').length") == 2
    assert page.eval("!!document.querySelector('.timeline-bookmark.group.saved')")
    page.eval('freehandStorage.flush()')
    page.call('Page.reload')
    page.wait_for("!!document.querySelector('.timeline-bookmark.group.saved')")
    click(page, '.timeline-bookmark.group')
    page.wait_for("document.querySelectorAll('.timeline-entry .saved').length === 2")
    click(page, '.timeline-entry .timeline-bookmark[data-start="1"]')
    page.wait_for("document.querySelector('.you[data-n=\"1\"]') && !log.timelinePage.restoring")
    assert abs(page.eval('''document.querySelector('.you[data-n="1"]').getBoundingClientRect().top
        - log.getBoundingClientRect().top - 16''')) < 2


def test_unloaded_dot_saves_question_without_moving_the_reader(page, tmp_path):
    timeline.paged_chat(page, tmp_path, 12)
    mark = '.timeline-bookmark[data-start="2"]'
    assert page.eval("!log.querySelector('.you[data-n=\"2\"]')")
    click(page, mark)
    page.wait_for(f"document.querySelector('{mark}').title.includes('问题 3')")
    assert page.eval("view.stuck && fromBottom() < 2")
    click(page, mark)
    page.wait_for("!!log.querySelector('.you[data-n=\"2\"]') && !log.timelinePage.restoring")
    assert not page.eval('view.stuck')


@pytest.mark.parametrize('first', [0, 1])
def test_tabs_add_and_delete_different_bookmarks(page, tmp_path, first):
    folder = timeline.paged_chat(page, tmp_path, 3)
    key = f'freehand.turnBookmarks.{folder.name}'
    script = f"window.other = open('/#{folder.name}'); void 0"
    page.call('Runtime.evaluate', {'expression': script, 'userGesture': True})
    page.wait_for("other.document.readyState === 'complete' && !!other.document.querySelector('.timeline-bookmark')")
    page.call('Page.bringToFront')
    for tab, n in [('window', first), ('other', 1 - first)]:
        page.eval(f"""{tab}.document.querySelector('.timeline-bookmark[data-start="{n}"]').click()""")
        assert page.eval(f'{tab}.freehandStorage.flush()')
        page.wait_for(f"JSON.parse(other.localStorage.getItem('{key}'))?.['{n}']")
    assert set(json.loads(workbench_state.read()[key])) == {'0', '1'}
    click(page, f'.timeline-bookmark[data-start="{first}"]', button='right')
    assert page.eval('freehandStorage.flush()')
    page.eval('other.close()')
    page.call('Page.reload')
    page.wait_for("!!document.querySelector('.timeline-bookmark.saved')")
    marks = page.eval("[...document.querySelectorAll('.timeline-bookmark.saved')].map(b => +b.dataset.start)")
    assert marks == [1 - first]
    assert set(json.loads(workbench_state.read()[key])) == {str(1 - first)}
    review_screenshots(page, 'bookmarks-two-tabs')


@pytest.mark.parametrize('current', [False, True])
def test_live_bookmark_uses_journal_time_and_does_not_follow_rewind(page, tmp_path, current):
    with closing(FakeResponses([[say('First paragraph\n\n' * 40)], [say('Old paragraph\n\n' * 40)],
                                [say('Replacement paragraph\n\n' * 40)]])) as model:
        session.save_setting('api_base', model.url)
        session.set_trust(tmp_path, True)
        folder = session.create(tmp_path, interactive=True, web=True)
        reading.reopen(page, folder)

        def send(n, text):
            page.eval(f"setInput('{text}'); grow(); send().then(() => true)")
            page.wait_for(f'''!view.state.busy && fromBottom() < 2 &&
                !!document.querySelector('.timeline-mark[data-start="{n}"][aria-current]')''')

        send(0, 'First question')
        send(1, 'Old question')
        n = int(current)
        mark = f'.timeline-bookmark[data-start="{n}"]'
        key = f'freehand.turnBookmarks.{folder.name}'
        click(page, mark)
        page.wait_for(f"!!document.querySelector('{mark}.saved')")
        assert page.eval('freehandStorage.flush()')
        saved = json.loads(workbench_state.read()[key])[str(n)]
        journal = [json.loads(line) for line in (folder / 'log/journal.jsonl').read_text().splitlines()]
        asked = [entry for entry in journal if entry['kind'] == 'user']
        assert saved['at'] == round(asked[n]['ts'] * 1000)
        assert ('Old paragraph' if current else 'First question') in saved['excerpt']
        reading.reopen(page, folder)
        if current:
            click(page, '.timeline-mark[data-start="0"]')
            page.wait_for('fromBottom() > 100 && !log.timelinePage.glide')
        click(page, mark)
        page.wait_for('!log.timelinePage.restoring && !log.timelinePage.glide')
        if current:
            assert page.eval('fromBottom() < 2')
        else:
            assert abs(page.eval('''log.querySelector('.you[data-n="0"]').getBoundingClientRect().top
                - log.getBoundingClientRect().top - 16''')) < 2
        review_screenshots(page, f'live-bookmark-{n}')
        page.eval("void rewind(1, 'Old question')")
        page.wait_for("dialog.open && !dialog.querySelector('.rewind-confirm').disabled")
        click(page, '.rewind-confirm')
        page.wait_for("input.value === 'Old question' && !log.querySelector('.you[data-n=\"1\"]')")
        send(1, 'Replacement question')
        assert page.eval('freehandStorage.flush()')
        reading.reopen(page, folder)
        assert page.eval(f"!!document.querySelector('{mark}.saved')") == (not current)
        assert 'Old paragraph' not in page.eval(f"document.querySelector('{mark}').title")
        assert len(model.requests) == 3
