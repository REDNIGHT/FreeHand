"""Conversation and composer share a responsive, persisted width in an isolated browser."""

import test_web_timeline as timeline

page = timeline.page


def appearance(page):
    page.eval("void freehandWorkbench.open('appearance')")
    page.wait_for("!!document.querySelector('dialog.settings select[aria-label=\"Conversation width\"]')")
    page.eval("""window.picker = document.querySelector('select[aria-label="Conversation width"]');
        window.choose = value => { picker.value = value; picker.dispatchEvent(new Event('change')); }; true""")


def measure(page):
    timeline.next_paint(page)
    widths = page.eval("""[log.querySelector('.you'), log.querySelector('.say'),
        $('composer'), $('composer-row'), $('composer-tools')]
        .map(n => [n.getBoundingClientRect().left, n.getBoundingClientRect().width])""")
    assert all(pair == widths[0] for pair in widths), widths
    return widths[0][1]


def test_width_choices_apply_immediately_and_survive_reload(page):
    page.call('Emulation.setFocusEmulationEnabled', {'enabled': True})
    page.set_viewport(1800, 960)
    timeline.draw(page, timeline.history(6))
    assert measure(page) == 1080
    appearance(page)
    assert page.eval('picker.value') == '1080'
    for width in (680, 760, 900, 1080, 1280):
        page.eval(f"choose('{width}')")
        assert measure(page) == width
        assert page.eval('view.stuck && fromBottom() < 2')
    page.eval("choose('full')")
    full = measure(page)
    assert full > 1280
    # Reserve the same right gutter as a non-overlay scrollbar, even on macOS.
    page.eval("log.style.borderRight = '14px solid transparent'")
    assert measure(page) == full - 14
    page.eval("log.style.borderRight = ''")
    page.eval("""choose('custom'); window.custom = document.querySelector('input[aria-label="Custom width (px)"]');
        window.resizeToWidth = value => { custom.value = value; custom.dispatchEvent(new Event('input')); };
        resizeToWidth('952')""")
    assert measure(page) == 952
    for invalid in ('', '1', '900.5', '5000'):
        page.eval(f"resizeToWidth('{invalid}')")
        assert measure(page) == 952
    page.eval('picker.focus()')
    assert page.eval('custom.value') == '952'
    page.eval('freehandStorage.flush()')
    page.call('Page.reload')
    page.wait_for("document.readyState === 'complete' && !!window.freehandWorkbench && !window.picker")
    timeline.draw(page, timeline.history(6))
    assert measure(page) == 952
    appearance(page)
    assert page.eval('picker.value') == 'custom'
    page.eval("choose('1080')")
    assert measure(page) == 1080


def test_width_reflow_keeps_reading_position_and_fits_narrow_panels(page):
    page.set_viewport(1600, 950)
    events = timeline.history(3)
    events[4]['text'] = ' '.join(f'word{i}' for i in range(1600))
    timeline.draw(page, events)
    page.eval("log.scrollTop = Math.round(log.scrollHeight / 2)")
    page.wait_for('!view.stuck && !!panelReading?.range')
    page.eval("window.line = panelReading.range.cloneRange(); window.y = line.getBoundingClientRect().top; true")
    appearance(page)
    page.eval("choose('680')")
    assert measure(page) == 680
    assert abs(page.eval('line.getBoundingClientRect().top - y')) < 2
    page.eval("choose('1080'); document.querySelector('.settings-close').click()")
    page.wait_for('!dialog.open')
    assert measure(page) == 1080
    assert abs(page.eval('line.getBoundingClientRect().top - y')) < 2
    page.eval("openDrawer('test', 'Details', [], [el('p', '', 'Read only')])")
    assert measure(page) < 1080
    page.eval('closeDrawer()')
    page.set_viewport(390, 760)
    assert 0 < measure(page) < 390
    assert page.eval('document.documentElement.scrollWidth <= innerWidth && log.scrollWidth === log.clientWidth')
    appearance(page)
    page.eval("choose('custom')")
    assert page.eval("document.querySelector('.settings-page').scrollWidth <= "
                     "document.querySelector('.settings-page').clientWidth")


def test_width_in_chinese_rewraps_draft_without_losing_text(page):
    page.set_viewport(1720, 960)
    timeline.draw(page, timeline.history(4))
    page.eval("freehandLanguage('zh'); $('input').value = '多行草稿测试'.repeat(32); grow(); "
              "window.initialHeight = $('input').clientHeight; void freehandWorkbench.open('appearance')")
    page.wait_for("!!document.querySelector('select[aria-label=\"对话区域宽度\"]')")
    page.eval("""window.widthPicker = document.querySelector('select[aria-label="对话区域宽度"]');
        widthPicker.value = '680'; widthPicker.dispatchEvent(new Event('change'))""")
    assert measure(page) == 680
    assert page.eval("$('input').clientHeight > initialHeight && $('input').value === '多行草稿测试'.repeat(32)")
    assert page.eval("view.stuck && fromBottom() < 2")
