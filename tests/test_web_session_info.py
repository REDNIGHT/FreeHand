"""The conversation drawer shows the runtime budgets and changes only the open conversation."""
import json

from freehand import session
import test_web_workbench as web

client = web.client
chrome_page = web.chrome_page
PANEL = "document.querySelector('#drawer-body .session-info')"


def test_info_threshold_is_local_and_switching_sessions_reloads_it(client, chrome_page):
    page = chrome_page
    one, two = web.create(client), web.create(client)
    first, second = client.hub.controller(one), client.hub.controller(two)
    session.set_title(first.dir, "日常杂事")
    first._save_config({"context_window": 128000, "compaction": {"reserve_tokens": 8000}})
    second._save_config({"context_window": None, "compaction": {}})
    defaults = session.read_settings().get("compaction")
    web.start(page, client, one)
    page.eval("freehandLanguage('zh'); freehandPanels.openPanel('files')")
    page.wait_for("document.querySelector('.drawer-tabs [data-panel=sessionInfo]')?.textContent === '对话'")
    page.eval("document.querySelector('.drawer-tabs [data-panel=sessionInfo]').click()")
    page.wait_for(f"{PANEL}?.textContent.includes('日常杂事')")
    page.eval(f"window.infoBox = {PANEL}")
    assert page.eval("infoBox.querySelector('.switch').getAttribute('aria-checked')") == 'false'
    assert '兜底阈值120,000 tokens' in page.eval('infoBox.textContent')
    page.eval("infoBox.querySelector('.switch').click(); const inputLimit = infoBox.querySelector('input');"
              "inputLimit.value = '32000'; inputLimit.dispatchEvent(new Event('input')); setState({...view.state,"
              "context_tokens: 16000})")
    page.wait_for("infoBox.textContent.includes('12.5%')")
    assert page.eval("infoBox.querySelector('input').value") == '32000'
    page.eval("const percent = infoBox.querySelector('.threshold-fields input:last-of-type')")
    assert page.eval("percent.value") == '25'
    page.eval("percent.value = ''; percent.dispatchEvent(new Event('input'))")
    assert page.eval("inputLimit.value") == ''
    page.eval("percent.value = '37.5'; percent.dispatchEvent(new Event('input'))")
    assert page.eval("inputLimit.value") == '48000'
    page.eval("infoBox.querySelector('.btn').click()")
    page.wait_for("infoBox.textContent.includes('实际触发阈值48,000 tokens')")
    assert json.loads((first.dir / 'config.json').read_text())['compaction'] == {
        'enabled': True, 'threshold_tokens': 48000, 'reserve_tokens': 8000}
    assert session.read_settings().get('compaction') == defaults
    assert first.agent.meta['model_calls'] == 0
    page.eval(f"void openSession({json.dumps(two)})")
    page.wait_for(f"view.session === {json.dumps(two)} && view.state?.id === view.session")
    page.eval("freehandPanels.openPanel('sessionInfo')")
    page.wait_for(f"{PANEL}?.textContent.includes('超限时尝试')")
    assert page.eval(f"{PANEL}.querySelector('input').value") == ''
    assert page.eval(f"{PANEL}.querySelector('.threshold-fields input:last-of-type').disabled")
    assert '日常杂事' not in page.eval(f'{PANEL}.textContent')
    assert not page.exceptions


def test_info_model_threshold_is_capped_and_preserves_other_budgets(client, chrome_page):
    page = chrome_page
    sid = web.create(client)
    c = client.hub.controller(sid)
    key = f"{c.state()['provider']}/{c.state()['model']}"
    c._save_config({'context_window': 100000, 'compaction': {
        'enabled': True, 'threshold_tokens': 30000,
        'model_overrides': {key: {'threshold_tokens': 120000, 'keep_recent_tokens': 9000}}}})
    web.start(page, client, sid)
    page.eval("freehandPanels.openPanel('sessionInfo')")
    page.wait_for(f"{PANEL}?.textContent.includes('83,616 tokens')")
    assert page.eval(f"{PANEL}.querySelector('input').value") == '120000'
    assert page.eval(f"{PANEL}.querySelector('.threshold-fields input:last-of-type').value") == '120'
    page.eval(f"const limit = {PANEL}.querySelector('input'); limit.value = '';"
              "limit.dispatchEvent(new Event('input')); limit.form.requestSubmit()")
    page.wait_for("view.state.compaction_status.threshold_tokens === null")
    saved = c.agent.cfg['compaction']
    assert saved['model_overrides'][key] == {'threshold_tokens': None, 'keep_recent_tokens': 9000}
    assert saved['threshold_tokens'] == 30000
    assert not page.exceptions


def test_info_busy_change_is_applied_to_this_conversation_only(client):
    c = client.hub.controller(web.create(client))
    defaults = session.read_settings().get('compaction')
    c.busy = True
    c.configure('session_compaction', {'enabled': False, 'threshold_tokens': 35000})
    assert c.state()['compaction_status']['enabled']
    c.busy = False
    assert c.apply_pending() is None
    assert not c.state()['compaction_status']['enabled']
    assert c.state()['compaction_status']['threshold_tokens'] == 35000
    assert session.read_settings().get('compaction') == defaults
