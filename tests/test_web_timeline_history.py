"""An icon-only summary for turns outside the transcript's display window."""
from __future__ import annotations

from browser_ui import click, key
import test_web_timeline as timeline

page = timeline.page
ICON = "document.querySelector('.timeline-history')"
VALUES = "[...document.querySelectorAll('.timeline-stats .timeline-value')].map(n => n.textContent)"


def test_history_icon_appears_only_when_older_turns_are_hidden(page):
    timeline.draw(page, timeline.history(64))
    assert page.eval(f"{ICON}.hidden")
    page.eval("show({type:'user',queued:true,text:'not another turn'})")
    timeline.next_paint(page)
    assert page.eval(f"{ICON}.hidden")
    page.eval("show({type:'user',n:64,text:'Question 65'})")
    page.wait_for(f"!{ICON}.hidden && !log.classList.contains('arriving')")
    assert page.eval(f"{ICON}.textContent === '' && !!{ICON}.querySelector('svg')")
    assert page.eval("document.querySelector('.timeline-preview').hidden && "
                     "document.querySelectorAll('.timeline-mark').length === 19")
    timeline.hover(page, '.timeline-history')
    page.wait_for(f"{ICON}.getAttribute('aria-expanded') === 'true'")
    assert page.eval(VALUES) == ['65', '64', '1', '2–65']
    for code, labels in [('es', ['Turnos totales', 'Turnos recientes', 'Turnos anteriores']),
                         ('pl', ['Liczba tur', 'Ostatnie tury', 'Wcześniejsze tury']),
                         ('ru', ['Всего ходов', 'Недавние ходы', 'Более ранние ходы'])]:
        page.eval(f"freehandLanguage('{code}')")
        assert page.eval("[...document.querySelectorAll('.timeline-value')].slice(0, 3)"
                         ".map(n => n.previousElementSibling.textContent)") == labels
        assert page.eval(VALUES) == ['65', '64', '1', '2–65']
    timeline.hover(page, '#input')
    page.wait_for("document.querySelector('.timeline-preview').hidden")
    assert page.eval(f"!{ICON}.hasAttribute('aria-describedby')")
    timeline.hover(page, '.timeline-history')
    page.eval("show({type:'user',n:65,text:'Question 66'})")
    page.wait_for(f"{VALUES}[0] === '66'")
    assert page.eval(VALUES) == ['66', '64', '2', '3–66']
    timeline.draw(page, timeline.history(64))
    page.wait_for(f"{ICON}.hidden && document.querySelector('.timeline-preview').hidden")
    assert page.eval(f"{ICON}.getAttribute('aria-expanded') === 'false'")


def test_history_summary_is_local_and_accessible_without_jumping(page, tmp_path):
    timeline.paged_chat(page, tmp_path, 1000)
    page.wait_for("!log.classList.contains('arriving')")
    page.eval("freehandLanguage('zh'); applyTheme('dark'); performance.clearResourceTimings()")
    assert page.eval(f"{ICON}.getAttribute('aria-label')") == '对话历史'
    for width, height in [(1280, 860), (390, 480)]:
        page.set_viewport(width, height)
        before = page.eval('[log.scrollTop, view.stuck, log.childElementCount]')
        assert page.eval("""(() => {
          const box = s => document.querySelector(s).getBoundingClientRect();
          const history = box('.timeline-history'), first = box('.timeline-mark.group'), logBox = box('#log');
          const icon = box('.timeline-history svg');
          const height = s => parseFloat(getComputedStyle(document.querySelector(s), '::before').height);
          const dot = '.timeline-mark:not(.group)';
          const gap = box(dot).height - height(dot);
          const barTop = first.top + (first.height - height('.timeline-mark.group')) / 2;
          const path = document.querySelector('.timeline-history path');
          const stroke = parseFloat(getComputedStyle(path).strokeWidth) * path.getScreenCTM().d;
          const clockBottom = path.getBoundingClientRect().bottom + stroke / 2;
          return icon.width === 10 && icon.height === 10 && history.width === 30 && history.height === 24
            && Math.abs(barTop - clockBottom - gap) < .5
            && history.top >= logBox.top && history.bottom <= first.top
            && Math.abs(history.left + history.width / 2 - first.left - first.width / 2) < 1;
        })()""")
        click(page, '.timeline-history')
        page.wait_for("document.querySelector('.timeline-stats')?.textContent.includes('总对话轮数')")
        assert page.eval(VALUES) == ['1,000', '64', '936', '937–1,000']
        assert page.eval("""(() => {
          const r = document.querySelector('.timeline-preview').getBoundingClientRect();
          return r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight;
        })()""")
        assert page.eval('[log.scrollTop, view.stuck, log.childElementCount]') == before
        key(page, 'Escape')
        assert page.eval("document.querySelector('.timeline-preview').hidden")
    assert page.eval("!performance.getEntriesByType('resource').some(r => /\\/(history|timeline)\\?/.test(r.name))")
    key(page, 'ArrowDown')
    assert page.eval("document.activeElement.matches('.timeline-mark.group')")
    key(page, 'ArrowUp')
    assert page.eval(f"document.activeElement === {ICON} && {ICON}.getAttribute('aria-expanded') === 'true'")
    assert page.eval(VALUES) == ['1,000', '64', '936', '937–1,000']
    page.eval('clearSession()')
    page.wait_for("document.querySelector('.timeline').hidden && document.querySelector('.timeline-preview').hidden")
