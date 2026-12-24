"""Exercise the composer against a temporary project and a scripted model."""
import json

from browser_ui import click, review_screenshots
from freehand.extensions import read_only
import test_web_e2e as e2e
from test_web_workbench import start
import test_workbench as wb
from test_workspace_context import model as responses

client = wb.client
chrome_page = e2e.chrome_page
model = responses


def test_first_message_toggle_and_session_switch(client, chrome_page, model):
    page = chrome_page
    other = wb.create(client)
    start(page, client, other)
    page.eval('freehandLanguage("zh")')
    page.eval(f'openFolder({json.dumps(str(client.hub.cwd))})')
    page.wait_for("!view.session && !$('model').hidden")
    assert page.eval("!$('read-only').offsetWidth && $('read-only').ariaPressed === 'false'")
    review_screenshots(page, 'new-conversation')
    click(page, '#input')
    page.call('Input.insertText', {'text': '请阅读代码，分析项目结构。'})
    click(page, '#send')
    page.wait_for("view.state?.model_calls && !view.sending && !$('read-only').disabled")
    assert read_only.PROMPT not in model.requests[0]['instructions']
    assert page.eval("$('read-only').offsetWidth > 0 && $('read-only').ariaPressed === 'false'")
    page.wait_for("$('read-only').title === '只读模式：已关闭'")
    assert page.eval("$('read-only').querySelector('path').getAttribute('d') === ICONS.pencil")
    review_screenshots(page, 'created-conversation')
    click(page, '#read-only')
    page.wait_for("view.state.read_only && !$('read-only').disabled")
    sid = page.eval('view.session')
    page.wait_for("$('read-only').title === '只读模式：已开启'")
    assert page.eval("$('read-only').querySelector('path').getAttribute('d') === ICONS.pencilOff")
    assert page.eval("$('read-only').ariaPressed === 'true'")
    review_screenshots(page, 'read-only')
    start(page, client, other)
    assert page.eval("$('read-only').ariaPressed === 'false'")
    start(page, client, sid)
    assert page.eval("$('read-only').ariaPressed === 'true'")
    click(page, '#read-only')
    page.wait_for("!view.state.read_only && !$('read-only').disabled")
    assert not client.hub.controller(sid).state()['read_only']
    assert not page.exceptions


def test_busy_and_failed_save(client, chrome_page):
    page = chrome_page
    start(page, client, wb.create(client))
    assert page.eval("setState({...view.state, busy: true}); $('read-only').disabled")
    page.eval('setState({...view.state, busy: false}); const originalApi = api; api = async (path, body) => {'
              'if (body?.key === "read_only") throw new Error("save failed"); return originalApi(path, body); }')
    click(page, '#read-only')
    page.wait_for("$('notice').textContent.includes('save failed')")
    assert page.eval("$('read-only').ariaPressed === 'false' && !$('read-only').disabled")
    assert not page.exceptions
