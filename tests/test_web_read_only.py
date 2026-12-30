"""Exercise the composer against a temporary project and a scripted model."""
import json

from browser_ui import click, key, review_screenshots
from freehand.extensions import read_only
import test_web_e2e as e2e
from test_web_workbench import start
import test_workbench as wb
from test_workspace_context import model as responses

client = wb.client
chrome_page = e2e.chrome_page
model = responses


def existing_session(client):
    sid = wb.create(client)
    c = client.hub.controller(sid)
    c.agent.journal('user', text='已发送的消息')
    c.mine()
    return sid


def test_first_message_toggle_and_session_switch(client, chrome_page, model):
    page = chrome_page
    other = wb.create(client)
    start(page, client, other)
    page.eval('freehandLanguage("zh")')
    page.wait_for("!!document.querySelector('#log > .welcome') && !$('model').hidden")
    assert not page.eval("$('read-only').offsetWidth")
    review_screenshots(page, 'empty-conversation')
    page.eval(f'openFolder({json.dumps(str(client.hub.cwd))})')
    page.wait_for("!view.session && !$('model').hidden")
    assert page.eval("!$('read-only').offsetWidth && $('read-only').dataset.mode === 'normal'")
    review_screenshots(page, 'new-conversation')
    click(page, '#input')
    page.call('Input.insertText', {'text': '请阅读代码，分析项目结构。'})
    click(page, '#send')
    page.wait_for("view.state?.model_calls && !view.sending && !$('read-only').disabled")
    assert read_only.PROMPT not in model.requests[0]['instructions']
    assert page.eval("$('read-only').offsetWidth > 0 && $('read-only').dataset.mode === 'normal'")
    page.wait_for("$('read-only').title === '正常模式'")
    assert page.eval("$('read-only').querySelector('path').getAttribute('d') === ICONS.pencil")
    review_screenshots(page, 'created-conversation')
    click(page, '#read-only')
    click(page, '.input-modes .read_only')
    page.wait_for("view.state.read_only && !$('read-only').disabled")
    sid = page.eval('view.session')
    page.wait_for("$('read-only').title === '只读模式'")
    assert page.eval("$('read-only').querySelector('path').getAttribute('d') === ICONS.pencilOff")
    assert page.eval("$('read-only').dataset.mode === 'read_only'")
    review_screenshots(page, 'read-only')
    start(page, client, other)
    assert page.eval("$('read-only').dataset.mode === 'normal'")
    start(page, client, sid)
    assert page.eval("$('read-only').dataset.mode === 'read_only'")
    click(page, '#read-only')
    click(page, '.input-modes .normal')
    page.wait_for("!view.state.read_only && !$('read-only').disabled")
    assert not client.hub.controller(sid).state()['read_only']
    assert not page.exceptions


def test_welcome_keeps_an_active_mode_accessible_until_reset(client, chrome_page, model):
    sid = wb.create(client)
    client.hub.controller(sid).configure('input_locked', True)
    page = chrome_page
    start(page, client, sid)
    page.wait_for("!!document.querySelector('#log > .welcome') && !$('model').hidden && $('send').disabled")
    assert not page.eval('input.disabled')
    click(page, '#read-only')
    click(page, '.input-modes .read_only')
    page.wait_for("view.state.read_only && !$('read-only').disabled")
    click(page, '#read-only')
    click(page, '.input-modes .normal')
    page.wait_for("!view.state.read_only && !input.disabled && !$('read-only').offsetWidth")
    assert not model.requests and not page.exceptions


def test_send_lock_keeps_draft_and_attachments_editable(client, chrome_page, model):
    page = chrome_page
    sid = existing_session(client)
    start(page, client, sid)
    page.eval('freehandLanguage("zh")')
    click(page, '#input')
    page.call('Input.insertText', {'text': '保留这份草稿'})
    click(page, '#read-only')
    page.wait_for("document.querySelector('.input-modes .normal').ariaChecked === 'true'")
    assert page.eval("document.querySelectorAll('.input-modes button').length") == 3
    review_screenshots(page, 'mode-menu')
    click(page, '.input-modes .input_locked')
    page.wait_for("view.state.input_locked && !view.savingMode && $('read-only').title === '禁止发送'")
    assert page.eval("!input.disabled && !$('attach').disabled && $('send').disabled && !view.state.read_only")
    click(page, '#input')
    page.call('Input.insertText', {'text': '，继续编辑'})
    key(page, 'Enter')
    key(page, 'Enter', modifiers=4)
    assert page.eval("input.value === '保留这份草稿，继续编辑' && !view.sending && $('send').disabled")
    assert page.eval("$('read-only').querySelector('path').getAttribute('d') === ICONS.keyboardOff")
    page.eval("const dt = new DataTransfer(); dt.items.add(new File(['a'], 'a.txt', {type:'text/plain'})); "
              "document.dispatchEvent(new DragEvent('drop', {dataTransfer:dt})); send('queue')")
    page.wait_for("view.files.length === 1 && !pendingAttachments().length")
    assert page.eval("!view.sending && $('send').disabled && !$('thumbs').inert")
    review_screenshots(page, 'sending-disabled')
    click(page, '#thumbs button[aria-label]')
    page.wait_for("!view.files.length")
    start(page, client, sid)
    page.wait_for("view.state.input_locked && !input.disabled && $('send').disabled")
    click(page, '#read-only')
    click(page, '.input-modes .read_only')
    page.wait_for("view.state.read_only && !view.state.input_locked && !$('input').disabled")
    assert page.eval("input.value === '保留这份草稿，继续编辑' && !$('attach').disabled && !$('send').disabled")
    assert not model.requests and not page.exceptions


def test_scheduler_panel_and_empty_input_follow_mode(client, chrome_page, model):
    page = chrome_page
    sid = existing_session(client)
    client.hub.scheduler.api('save', {'session': sid, 'prompt': '检查', 'kind': 'delay', 'interval': 300,
                                      'confirm': 'conversation'})
    start(page, client, sid)
    page.eval('freehandLanguage("zh"); freehandPanels.openPanel("scheduler")')
    page.wait_for("document.querySelector('.wake-panel')?.textContent.includes('立即唤醒')")
    click(page, '#read-only')
    click(page, '.input-modes .input_locked')
    page.wait_for("document.querySelector('.wake-panel')?.textContent.includes('定时任务已禁用')")
    assert not page.eval("document.querySelector('.wake-panel').textContent.includes('立即唤醒')")
    page.wait_for("input.placeholder.includes('禁止发送')")
    review_screenshots(page, 'locked-scheduler')
    start(page, client, sid)
    page.wait_for("!input.disabled && view.state.input_locked && $('send').disabled")
    page.eval('freehandLanguage("en")')
    page.wait_for("input.placeholder.includes('Sending disabled')")
    page.eval('freehandLanguage("zh")')
    page.wait_for("input.placeholder.includes('禁止发送')")
    click(page, '#read-only')
    click(page, '.input-modes .normal')
    page.wait_for("!input.disabled && !input.placeholder.includes('禁止发送')")
    assert client.hub.scheduler.store.get(sid)['state'] == 'paused'
    assert not model.requests and not page.exceptions


def test_busy_and_failed_save(client, chrome_page):
    page = chrome_page
    start(page, client, existing_session(client))
    assert page.eval("setState({...view.state, busy: true}); $('read-only').disabled")
    page.eval('setState({...view.state, busy: false}); const originalApi = api; api = async (path, body) => {'
              'if (body?.key === "read_only") throw new Error("save failed"); return originalApi(path, body); }')
    click(page, '#read-only')
    click(page, '.input-modes .read_only')
    page.wait_for("$('notice').textContent.includes('save failed')")
    assert page.eval("$('read-only').dataset.mode === 'normal' && !$('read-only').disabled")
    assert not page.exceptions
