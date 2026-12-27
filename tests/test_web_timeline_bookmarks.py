"""Manual bookmarks stay separate from the automatic reading position and the normal dot action."""
from browser_ui import click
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
