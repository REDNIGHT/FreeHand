"""Sent questions and timeline arrivals in Chrome, using only synthetic conversations."""
from __future__ import annotations

import re

from browser_ui import click, key
import test_web_timeline as timeline

page = timeline.page


def luminance(rgb):
    def linear(value):
        c = int(value) / 255
        return c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4

    r, g, b = map(linear, re.findall(r'\d+', rgb))
    return .2126 * r + .7152 * g + .0722 * b


def test_sent_body_contrast_follows_system_and_overrides_without_restyling_neighbors(page):
    events = timeline.work_history()
    timeline.draw(page, events[:2] + events[-2:])
    for system, choice, dark in [('light', 'system', False), ('light', 'dark', True),
                                 ('dark', 'system', True), ('dark', 'light', False)]:
        media = [{'name': 'prefers-color-scheme', 'value': system},
                 {'name': 'prefers-reduced-motion', 'value': 'reduce'}]
        page.call('Emulation.setEmulatedMedia', {'features': media})
        page.eval(f"applyTheme('{choice}')")
        bg, ink, edge, left, right, paper = page.eval("""(() => {
          const card = getComputedStyle(log.querySelector('.you'));
          const text = getComputedStyle(log.querySelector('.you > .text'));
          return [card.backgroundColor, text.color, card.borderTopColor, card.borderLeftColor, card.borderRightColor,
                  getComputedStyle(document.body).backgroundColor];
        })()""")
        assert bg == ('rgb(41, 36, 53)' if dark else 'rgb(241, 237, 255)')
        assert bg != paper and left == right != edge != bg
        high, low = sorted((luminance(bg), luminance(ink)), reverse=True)
        assert (high + .05) / (low + .05) >= 7
        assert page.eval("""(() => {
          // Disabling the link itself can trigger an asynchronous refetch on re-enable.
          const sheet = document.querySelector('link[href="/user-message.css"]').sheet;
          const neighbors = () => ['.say', '.step pre', '#composer', '#input'].map(selector => {
            const s = getComputedStyle(document.querySelector(selector));
            return [s.backgroundColor, s.color, s.fontSize, s.fontWeight, s.padding, s.borderLeft].join();
          }).join();
          const before = neighbors();
          sheet.disabled = true;
          const without = neighbors();
          sheet.disabled = false;
          return before === without;
        })()""")


def test_full_width_multiline_code_and_queued_caption_fit_the_reading_column(page):
    text = '不截断\n\n```python\n    x = "' + 'word' * 800 + '"\n```\n\n结束'
    timeline.draw(page, [{'type': 'user', 'n': 0, 'text': text},
                         {'type': 'user', 'queued': True, 'text': text + '\n\n/data/notes.txt'},
                         {'type': 'assistant', 'text': 'Done'}])
    assert page.eval("[...log.querySelectorAll('.you > .text')].map(n => n.textContent)") == [text, text]
    for width in [1440, 390, 320]:
        page.set_viewport(width, 820)
        assert page.eval("""(() => {
          const column = log.querySelector('.say').getBoundingClientRect();
          const queued = log.querySelector('.you.queued'), label = queued.querySelector('.tag');
          const caption = queued.querySelector('.text');
          if (!label.checkVisibility() || getComputedStyle(label).fontWeight !== '400'
              || getComputedStyle(caption).borderTopStyle !== 'dashed') return false;
          return log.scrollWidth <= log.clientWidth && document.documentElement.scrollWidth <= innerWidth
            && [log.querySelector('.you'), caption].every(card => {
              const r = card.getBoundingClientRect(), s = getComputedStyle(card);
              const body = card.matches('.text') ? card : card.querySelector('.text'), t = getComputedStyle(body);
              return Math.abs(r.left - column.left) < 1 && Math.abs(r.width - column.width) < 1
                && s.borderRadius === '14px' && s.borderLeftWidth === '3px' && s.paddingTop === '14px'
                && s.borderLeft === s.borderRight && s.borderRightStyle === 'solid'
                && t.fontSize === '15.5px' && t.fontWeight === '500' && t.textAlign === 'left'
                && t.whiteSpace === 'pre-wrap' && body.clientHeight > 600
                && body.scrollHeight <= body.clientHeight && body.scrollWidth <= body.clientWidth;
            });
        })()""")


def test_attachment_caption_landing_and_pointer_and_keyboard_actions(page):
    image = 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7'
    message = '核对附件\n\n/data/table.xlsx'
    timeline.draw(page, [{'type': 'user', 'n': 0, 'pics': [image], 'text': message}])
    page.wait_for("log.querySelector('.pics img').naturalWidth === 1")
    click(page, '.timeline-mark')
    assert page.eval("log.querySelector('.timeline-landing') === log.querySelector('.you > .text')")
    assert page.eval("getComputedStyle(log.querySelector('.sent-file')).fontSize === '13px'")
    click(page, '.you .pics img')
    page.wait_for("dialog.open && dialog.classList.contains('picture')")
    key(page, 'Escape')
    timeline.hover(page, '.you > .text')
    page.wait_for("getComputedStyle(log.querySelector('.acts')).opacity === '1'")
    timeline.hover(page, '#input')
    page.eval("copy = text => { window.copied = text; }; log.querySelector('.sent-file').focus()")
    key(page, 'Tab')
    assert page.eval("document.activeElement.matches('.acts [title=Copy]') && "
                     "getComputedStyle(log.querySelector('.acts')).opacity === '1'")
    key(page, 'Enter')
    assert page.eval('window.copied') == message
    key(page, 'Tab')
    assert page.eval("document.activeElement.matches('.acts .back:enabled')")


def test_only_arriving_question_lights_up_and_fades_without_moving_or_loading_more(page, tmp_path):
    motion = {'name': 'prefers-reduced-motion', 'value': 'no-preference'}
    page.call('Emulation.setEmulatedMedia', {'features': [motion]})
    timeline.paged_chat(page, tmp_path, 30, image=True)
    page.eval('performance.clearResourceTimings()')
    click(page, '.timeline-mark:first-child')
    page.wait_for('!!log.timelinePage.glide && log.scrollTop > 0')
    assert page.eval("!log.querySelector('.timeline-landing')")
    page.wait_for("!!log.querySelector('.you.timeline-landing[data-n=\"0\"]') && !log.timelinePage.glide")
    assert page.eval("""(() => {
      const cards = log.querySelectorAll('.you');
      const lit = getComputedStyle(cards[0]), normal = getComputedStyle(cards[1]);
      return log.scrollTop === 0 && log.querySelectorAll('.timeline-landing').length === 1
        && lit.backgroundColor !== normal.backgroundColor && lit.boxShadow !== 'none' && lit.opacity === '1';
    })()""")
    page.wait_for("log.querySelector('.md-img')?.naturalWidth === 1")
    position = """[log.scrollTop, log.scrollHeight, ...['.you', '.say'].map(s => {
      const r = log.querySelector(s).getBoundingClientRect(); return [r.top, r.height];
    })]"""
    before = page.eval(position)
    page.wait_for("!log.querySelector('.timeline-landing')", timeout=3)
    assert page.eval(position) == before
    assert page.eval("""(() => {
      const [first, next] = log.querySelectorAll('.you');
      return log.scrollTop === 0 && getComputedStyle(first).boxShadow === 'none'
        && getComputedStyle(first).backgroundColor === getComputedStyle(next).backgroundColor
        && performance.getEntriesByType('resource').filter(r => r.name.includes('/history?')).length === 1;
    })()""")


def test_reduced_motion_highlight_clears_on_scroll_retarget_and_session_change(page):
    timeline.draw(page, timeline.history(8))
    click(page, '.timeline-mark:first-child')
    page.wait_for("log.scrollTop === 0 && !!log.querySelector('.timeline-landing')")
    click(page, '.timeline-mark[data-start="2"]')
    assert page.eval("[...log.querySelectorAll('.timeline-landing')].map(n => n.dataset.n)") == ['2']
    timeline.wheel(page, 100)
    page.wait_for("!log.querySelector('.timeline-landing')")
    click(page, '.timeline-mark:first-child')
    assert page.eval("""(() => {
      const old = log.querySelector('.timeline-landing');
      clearSession();
      return old && !old.matches('.timeline-landing') && !log.querySelector('.timeline-landing');
    })()""")
