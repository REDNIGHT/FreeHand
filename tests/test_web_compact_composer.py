"""Measure the actual bordered form and its neighbours in Chrome, not just their DOM order."""
import pytest

from browser_ui import click, key, review_screenshots
from test_gitflow import repo, worktree_controller
import test_web_e2e as e2e
import test_workbench as wb
from test_web_workbench import start

client = wb.client
chrome_page = e2e.chrome_page


def check_row(page, lines):
    layout = page.eval("""(() => {
      const r = id => $(id).getBoundingClientRect();
      const box = r('composer'), field = r('input'), plus = r('attach'), send = r('send');
      return {line: parseFloat(getComputedStyle(input).lineHeight), height: box.height,
        border: parseFloat(getComputedStyle($('composer')).borderLeftWidth),
        inside: field.left > box.left && field.right < box.right && field.bottom <= box.bottom,
        gaps: [box.left - plus.right, send.left - box.right],
        bottom: [box.bottom - plus.bottom, box.bottom - send.bottom],
        fits: plus.left >= 0 && send.right <= innerWidth && box.bottom <= innerHeight,
        modelBelow: r('model').top >= box.bottom && r('model').right === box.right
          && (r('read-only').right < r('model').left || r('read-only').bottom <= r('model').top)
          && r('model').bottom <= innerHeight};
    })()""")
    assert layout['border'] and layout['inside'] and layout['fits'] and layout['modelBelow'], layout
    left, right = layout['gaps']
    assert 0 < left == right <= 8, layout
    plus, send = layout['bottom']
    assert 0 <= plus == send <= 8, layout
    assert lines * layout['line'] <= layout['height'] <= lines * layout['line'] + 22, layout
    return layout['height']


@pytest.mark.parametrize('width', [1280, 320])
def test_compact_row_grows_scrolls_and_submits_from_outside_the_border(client, chrome_page, width):
    page, root = chrome_page, client.hub.cwd
    repo(root)
    controller = worktree_controller(client, 'feature/composer')
    assert controller.cwd != root and wb.git(controller.cwd, 'branch', '--show-current').strip() == 'feature/composer'
    controller.agent.journal('user', text='检查对话输入区')
    controller.agent.journal('assistant', text='已切换到独立工作树。')
    controller.mine()
    start(page, client, controller.dir.name)
    page.set_viewport(width, 720)
    page.wait_for("document.querySelector('.merge-target:not([hidden])') && "
                  "document.querySelector('.chip.branch').textContent "
                  "=== 'feature/composer'")
    if width == 320:
        for chip, menu in (('.worktree', '.worktrees-menu'), ('.branch', '.branches-menu')):
            click(page, '#checkout-bar ' + chip)
            page.wait_for(f"!!document.querySelector('{menu}')")
            key(page, 'Escape')
            page.wait_for(f"!document.querySelector('{menu}')")
    page.eval("freehandLanguage('zh')")
    click(page, '#input')
    single = check_row(page, 1)
    assert page.eval("getComputedStyle($('read-only'), '::before').width === '1px'")
    page.call('Input.insertText', {'text': '检查输入框的布局'})
    assert check_row(page, 1) == single
    review_screenshots(page, f'composer-single-{width}')
    key(page, 'Enter', modifiers=8)
    check_row(page, 2)
    page.call('Input.insertText', {'text': '保留工作树与分支\n确认换行和发送'})
    check_row(page, 3)
    review_screenshots(page, f'composer-multi-{width}')
    page.call('Input.insertText', {'text': '换行' * 800})
    assert page.eval('Math.abs(input.clientHeight - innerHeight * .4) <= 1 && input.scrollHeight > input.clientHeight')
    assert page.eval('input.scrollTop = input.scrollHeight; input.scrollTop > 0')
    page.eval('input.select()')
    page.call('Input.insertText', {'text': '短消息'})
    assert check_row(page, 1) == single
    page.call('Input.insertText', {'text': '\n第二行'})
    check_row(page, 2)
    page.eval("window.sent = []; const originalApi = api; api = async (path, body) => path.endsWith('/message') "
              "? (sent.push(body.text), {result:'queued'}) : originalApi(path, body)")
    click(page, '#send')
    page.wait_for("sent.length === 1 && !view.sending && !input.value")
    assert page.eval('sent') == ['短消息\n第二行']
    assert check_row(page, 1) == single
    assert controller.agent.meta['model_calls'] == 0 and not page.exceptions

    page.eval("freehandLanguage('en'); document.querySelector('#model .effort').textContent = 'Extra high'")
    # Stress all labels together; keep read-only beside the mainline even when the model wraps.
    assert page.eval("""(() => {
      const tools = $('composer-tools');
      tools.querySelectorAll('.checkout-label, .name, .source').forEach(n => n.append('很长的名称'.repeat(20)));
      const [tree, branch, arrows, target, readOnly, model] = [...tools.querySelectorAll('button')]
        .map(n => n.getBoundingClientRect());
      const gap = tools.clientWidth <= 420 ? 6 : 12;
      return tree.left === $('composer').getBoundingClientRect().left
        && branch.left - tree.right === gap && arrows.left - branch.right === gap
        && target.left === arrows.right
        && readOnly.left - target.right === gap && branch.top === target.top && target.top === readOnly.top
        && $('read-only').firstChild.getBoundingClientRect().left - readOnly.left === (tools.clientWidth <= 360 ? 2 : 7)
        && getComputedStyle($('read-only'), '::before').left === `${-gap / 2}px`
        && (readOnly.right < model.left || readOnly.bottom <= model.top)
        && model.bottom <= innerHeight
        && model.right === $('composer').getBoundingClientRect().right
        && [...tools.querySelectorAll('button, .effort')].every(n => n.clientWidth && n.scrollWidth <= n.clientWidth)
        && [...tools.querySelectorAll('button > .i')].every(n => n.getBoundingClientRect().right <= innerWidth)
        && tools.scrollWidth <= tools.clientWidth && document.documentElement.scrollWidth <= innerWidth;
    })()""")
    # A single very long label must not push the other button's arrow past its hit area.
    page.eval("document.querySelector('.branch .checkout-label').textContent = 'a'")
    assert page.eval("[...$('checkout-bar').querySelectorAll('.chip')].every(n => n.scrollWidth <= n.clientWidth)")
    page.eval("$('model').hidden = true")
    assert page.eval("$('composer-tools').scrollWidth <= $('composer-tools').clientWidth "
                     "&& document.querySelector('.merge-target').getBoundingClientRect().right <= "
                     "$('composer').getBoundingClientRect().right")


def test_no_repo_keeps_model_menu_and_reflows_wrapped_text(client, chrome_page, monkeypatch):
    monkeypatch.setattr('freehand.ui.models_now', lambda cfg: ['gpt-sol'])
    page = chrome_page
    start(page, client, wb.create(client))
    page.eval('freehandPanels.refresh({pr:false})')
    page.set_viewport(1280, 720)
    click(page, '#input')
    page.call('Input.insertText', {'text': 'wrap this line ' * 5})
    single = check_row(page, 1)
    page.set_viewport(320, 720)
    assert page.eval('input.clientHeight >= input.scrollHeight && input.clientHeight > 2 * '
                     'parseFloat(getComputedStyle(input).lineHeight)')
    assert not page.eval("$('checkout-bar').offsetHeight")
    assert page.eval("getComputedStyle($('read-only'), '::before').content === 'none'")
    assert page.eval("$('model').getBoundingClientRect().top >= $('composer').getBoundingClientRect().bottom")
    click(page, '#model')
    page.wait_for("document.activeElement.matches('.pop.models input[type=search]')")
    key(page, 'Escape')
    page.set_viewport(1280, 720)
    assert check_row(page, 1) == single
    page.eval("$('model').hidden = true")
    assert page.eval("$('composer-tools').offsetHeight === 0")
    assert not page.exceptions


def test_outside_attach_opens_the_file_input_and_paste_keeps_the_draft(client, chrome_page):
    page = chrome_page
    start(page, client, wb.create(client))
    page.set_viewport(320, 720)
    page.eval("window.opens = 0; $('file').addEventListener('click', e => { e.preventDefault(); opens++; })")
    click(page, '#attach')
    assert page.eval('opens') == 1
    click(page, '#input')
    page.call('Input.insertText', {'text': '保留草稿'})
    page.eval("const files = new DataTransfer(); files.items.add(new File(['notes'], 'notes.txt', "
              "{type:'text/plain'})); input.dispatchEvent(new ClipboardEvent('paste', "
              "{clipboardData:files, bubbles:true, cancelable:true}))")
    page.wait_for("$('thumbs').textContent.includes('notes.txt') && !pendingAttachments().length")
    assert page.eval("input.value === '保留草稿' && $('thumbs').scrollWidth <= $('thumbs').clientWidth")
    assert not page.exceptions


def test_model_uses_available_toolbar_space_before_truncating(client, chrome_page):
    page = chrome_page
    repo(client.hub.cwd)
    c = client.hub.controller(wb.create(client))
    c.agent.journal('user', text='检查工具栏')
    c.mine()
    start(page, client, c.dir.name)
    page.wait_for("!!document.querySelector('#checkout-bar .branch:not([hidden])') && !$('model').hidden")
    page.eval("""const chip = $('model');
      chip.querySelector('.name').textContent = 'Example Model With A Long Reasoning Variant Name';
      let source = chip.querySelector('.source');
      if (!source) { source = el('span', 'source'); chip.querySelector('.name').after(source); }
      source.textContent = 'Example Connection › Extended Provider'; true""")
    for width in (1680, 390, 1680):
        page.set_viewport(width, 800)
        layout = page.eval("""(() => {
          const bar = $('composer-tools'), chip = $('model');
          const readOnly = $('read-only').getBoundingClientRect();
          const fits = n => n.clientWidth > 0 && n.scrollWidth <= n.clientWidth;
          return {full: [...chip.querySelectorAll('.name, .source')].every(fits),
            aligned: chip.getBoundingClientRect().right === $('composer').getBoundingClientRect().right,
            separate: $('checkout-bar').getBoundingClientRect().right < readOnly.left,
            fits: fits(bar) && fits(chip) && fits(chip.querySelector('.effort'))};
        })()""")
        assert layout == dict(full=width == 1680, aligned=True, separate=True, fits=True)
