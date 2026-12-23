"""The two tree underlines decay independently and only explicit selections count."""
import os
import time

import pytest

from test_conversation_tree import saved
import test_web_timeline as timeline

page = timeline.page


def test_tree_underlines(page, tmp_path):
    now = time.time()
    parent = saved(tmp_path, 'Half an hour ago', 2)
    child = saved(tmp_path, 'An hour ago', 1, parent.name)
    for folder, minutes in [(parent, 30), (child, 60)]:
        os.utime(folder / 'session.json', (now, now - minutes * 60))
    first = f'.tree-row[data-sid="{parent.name}"]'
    second = f'.tree-row[data-sid="{child.name}"]'

    def lines(selector):
        start, blue, green, width, time_line, click_line = page.eval(f'''(() => {{
          const row = document.querySelector('{selector}');
          const start = row.querySelector('.name').getBoundingClientRect().left - row.getBoundingClientRect().left;
          const green = getComputedStyle(row, '::before'), blue = getComputedStyle(row, '::after');
          return [start, parseFloat(blue.left), parseFloat(green.left), row.clientWidth,
                  parseFloat(green.width), parseFloat(blue.width)];
        }})()''')
        assert blue == pytest.approx(start, abs=.05)
        assert green == pytest.approx(start + click_line + (2 if click_line else 0), abs=.05)
        half = (width - start - 2) / 2
        return [time_line / half, click_line / half]

    page.eval("$('tree-view').click()")
    page.wait_for(f"!!document.querySelector('{second}')")
    assert lines(first) == pytest.approx([.5, 0], abs=.01)
    assert lines(second) == [0, 0]
    page.eval(f"document.querySelector('{first}').click()")
    page.wait_for(f"view.session === '{parent.name}' && !pendingSession")
    assert lines(first) == pytest.approx([.5, 1], abs=.01)
    assert page.eval("""['::before', '::after'].map(pseudo =>
        getComputedStyle(document.querySelector('.tree-row.current'), pseudo).opacity)""") == ['0.5', '0.5']
    page.eval(f"for (let i = 0; i < 7; i++) document.querySelector('{second}').click()")
    page.wait_for(f"view.session === '{child.name}' && !pendingSession")
    assert lines(first) == pytest.approx([.5, .125], abs=.01)
    page.eval(f"document.querySelector('{second}').click()")
    page.wait_for('!pendingSession')
    assert lines(first)[1] == 0
    assert lines(second) == pytest.approx([0, 1], abs=.01)
    page.eval(f"document.querySelector('{first}').click()")
    page.wait_for('!pendingSession')
    page.eval("document.querySelector('.tree-fold').click(); document.querySelector('.tree-fold').click()")
    assert lines(first)[1] == pytest.approx(1, abs=.01)
    assert lines(second)[1] == pytest.approx(.875, abs=.01)

    page.eval("void freehandWorkbench.open('appearance')")
    page.wait_for("!!document.querySelector('input[aria-label=\"Click decay\"]')")
    page.eval('''for (const [label, value] of [['Time decay', 120], ['Click decay', 2]]) {
      const box = document.querySelector(`input[aria-label="${label}"]`);
      box.value = value;
      box.dispatchEvent(new Event('change'));
    }''')
    assert lines(second) == pytest.approx([.5, .5], abs=.01)
    page.eval("""const lang = document.querySelector('select[aria-label=Language]');
        lang.value = 'zh'; lang.dispatchEvent(new Event('change'))""")
    page.wait_for("document.querySelector('input[aria-label=点击衰减次数]')?.value === '2'")
    page.eval('freehandStorage.flush()')
    page.call('Page.reload')
    page.wait_for(f"typeof view !== 'undefined' && view.session === '{parent.name}' && !pendingSession")
    assert lines(second) == pytest.approx([.5, .5], abs=.01)
