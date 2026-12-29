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
    first._save_config({"context_window": 128000, "compaction_percent": None, "compaction": {"reserve_tokens": 8000}})
    second._save_config({"context_window": None, "compaction_percent": None, "compaction": {}})
    defaults = session.read_settings().get("compaction")
    web.start(page, client, one)
    page.eval("freehandLanguage('zh'); freehandPanels.openPanel('files')")
    page.wait_for("document.querySelector('.drawer-tabs [data-panel=sessionInfo]')?.textContent === '对话'")
    assert page.eval("getComputedStyle(document.querySelector('.drawer-tabs [data-panel=preview] + "
                     "[data-panel=sessionInfo]'), '::before').width") == '1px'
    page.eval("document.querySelector('.drawer-tabs [data-panel=sessionInfo]').click()")
    page.wait_for(f"{PANEL}?.textContent.includes('日常杂事')")
    page.eval(f"window.infoBox = {PANEL}")
    assert page.eval("infoBox.querySelector('.switch').getAttribute('aria-checked')") == 'false'
    assert '兜底阈值120,000 tokens' in page.eval('infoBox.textContent')
    page.eval("infoBox.querySelector('.switch').click(); const inputLimit = infoBox.querySelector('input');"
              "inputLimit.value = '32000'; inputLimit.dispatchEvent(new Event('input')); setState({...view.state,"
              "context_tokens: 16000})")
    page.wait_for("infoBox.textContent.includes('12.5%')")
    page.wait_for("$('context-usage').position === 0.125")
    assert page.eval("$('context-usage').title.includes('12.5%')")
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
    assert first.agent.cfg['compaction_percent'] == 37.5
    assert session.read_settings().get('compaction') == defaults
    assert first.agent.meta['model_calls'] == 0
    page.eval(f"void openSession({json.dumps(two)})")
    page.wait_for(f"view.session === {json.dumps(two)} && view.state?.id === view.session")
    page.eval("freehandPanels.openPanel('sessionInfo')")
    page.wait_for(f"{PANEL}?.textContent.includes('超限时尝试')")
    assert page.eval(f"{PANEL}.querySelector('input').value") == ''
    assert page.eval(f"{PANEL}.querySelector('.threshold-fields input:last-of-type').disabled")
    assert page.eval("$('context-usage').hidden")
    assert '日常杂事' not in page.eval(f'{PANEL}.textContent')
    assert not page.exceptions


def test_info_model_threshold_is_capped_and_preserves_other_budgets(client, chrome_page):
    page = chrome_page
    sid = web.create(client)
    c = client.hub.controller(sid)
    key = f"{c.state()['provider']}/{c.state()['model']}"
    c._save_config({'context_window': 100000, 'compaction_percent': None, 'compaction': {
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


def test_context_usage_pins_to_main_panel_edges(client, chrome_page):
    page = chrome_page
    sid = web.create(client)
    # Both the initial response and the live stream must report the same usage.
    controller = client.hub.controller(sid)
    controller._save_config({"context_window": 100000})
    controller.agent.meta["last_context_tokens"] = 40000
    web.start(page, client, sid)
    pinned = """(() => {
        const bar = $('context-usage'), r = bar.getBoundingClientRect();
        const main = document.querySelector('main').getBoundingClientRect();
        return bar.position === 0.4 && r.height === 2 && r.left === main.left && r.right === main.right
            && r.bottom === main.bottom;
    })()"""
    page.wait_for(pinned)
    page.eval("freehandPanels.openPanel('sessionInfo')")
    page.wait_for(f"!!{PANEL}")
    page.wait_for(pinned)
    page.set_viewport(920, 720)
    page.wait_for(pinned)
    assert not page.exceptions


def test_info_percent_tracks_model_window_until_tokens_are_edited(client, chrome_page, monkeypatch):
    windows = {"small": 100000, "large": 200000}
    monkeypatch.setattr(session, 'context_window', lambda model, **kwargs: windows.get(model))
    session.save_setting('model', 'small')
    sid = web.create(client)
    c = client.hub.controller(sid)
    assert c.state()['compaction_status']['limit'] == 80000
    c.configure('model', 'large')
    assert c.state()['compaction_status']['limit'] == 160000
    c.configure('model', 'unknown')
    assert c.state()['compaction_status']['limit'] is None
    c.configure('model', 'small')
    assert c.state()['compaction_status']['limit'] == 80000
    web.start(chrome_page, client, sid)
    chrome_page.eval("freehandPanels.openPanel('sessionInfo')")
    chrome_page.wait_for(f"{PANEL}?.querySelector('input')?.value === '80000'")
    assert chrome_page.eval(f"{PANEL}.querySelector('input + input').value") == '80'
    chrome_page.eval(f"const fixed = {PANEL}.querySelector('input'); fixed.value = '55000';"
                     "fixed.dispatchEvent(new Event('input')); fixed.form.requestSubmit()")
    chrome_page.wait_for("view.state.compaction.threshold_tokens === 55000")
    c.configure('model', 'large')
    assert c.state()['compaction_status']['limit'] == 55000
    assert not chrome_page.exceptions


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


def test_picker_slider_changes_session_not_defaults_and_syncs_drawer(client, chrome_page, monkeypatch):
    from browser_ui import review_screenshots
    from freehand import ui
    page = chrome_page
    monkeypatch.setattr(ui, 'models_now', lambda cfg: [cfg['model']])
    sid = web.create(client)
    c = client.hub.controller(sid)
    c._save_config(dict(context_window=500000))
    defaults = session.read_settings().get('compaction')
    web.start(page, client, sid)
    page.eval("freehandLanguage('zh'); freehandPanels.openPanel('sessionInfo'); pickModelAndEffort()")
    page.wait_for("!!document.querySelector('.compact-slider input:not(:disabled)')")
    page.eval("window.range = document.querySelector('.compact-slider input'); range.value = 75;"
              "range.dispatchEvent(new Event('input'))")
    assert page.eval("range.parentNode.textContent.includes('375,000 / 500,000 tokens')")
    assert c.state()['compaction']['threshold_percent'] == 80
    page.eval("range.dispatchEvent(new Event('change'))")
    page.wait_for("document.querySelector('.threshold-fields input:last-of-type')?.value === '75'")
    assert c.state()['compaction']['threshold_percent'] == 75
    page.eval("closeMenus(); closeDrawer(); pickModelAndEffort()")
    page.wait_for("!view.modelsLoading && document.querySelector('.compact-slider input')?.value === '75'")
    review_screenshots(page, 'model-compression')
    assert not page.exceptions and session.read_settings().get('compaction') == defaults


def test_picker_slider_before_first_message_and_after_model_switch(client, chrome_page, monkeypatch):
    from freehand import ui
    page = chrome_page
    monkeypatch.setattr(ui, 'models_now', lambda cfg: ['small', 'large'])
    monkeypatch.setattr(session, 'context_window', lambda model, **kw: {'small': 100000, 'large': 200000}.get(model))
    session.save_setting('model', 'small')
    defaults = session.read_settings().get('compaction')
    web.start(page, client, web.create(client))
    page.eval('newConversation()')
    page.wait_for('!view.session && !view.state')
    page.eval('pickModelAndEffort()')
    page.wait_for("!!document.querySelector('.compact-slider input:not(:disabled)')")
    page.eval("window.range = document.querySelector('.compact-slider input'); range.value = 60;"
              "range.dispatchEvent(new Event('change'))")
    assert page.eval('!view.session && view.next.compactPercent === 60')
    page.wait_for("!!document.querySelector('.model-list button[title=large]')")
    page.eval("document.querySelector('.model-list button[title=large]').click()")
    page.wait_for("range.parentNode.textContent.includes('120,000 / 200,000 tokens')")
    page.eval('closeMenus(); ensureSession()')
    page.wait_for('view.state?.compaction.threshold_percent === 60')
    assert page.eval('view.state.compaction_status.threshold_tokens') == 120000
    assert not page.exceptions and session.read_settings().get('compaction') == defaults


def test_picker_slider_follows_disabled_and_pending_settings(client, chrome_page, monkeypatch):
    from freehand import ui
    page = chrome_page
    monkeypatch.setattr(ui, 'models_now', lambda cfg: [cfg['model']])
    sid = web.create(client)
    c = client.hub.controller(sid)
    c._save_config(dict(context_window=100000, compaction_percent=None,
                        compaction=dict(enabled=False, threshold_tokens=45000, reserve_tokens=10000)))
    web.start(page, client, sid)
    page.eval('pickModelAndEffort()')
    page.wait_for("!!document.querySelector('.compact-slider input:disabled')")
    assert page.eval("document.querySelector('.compact-slider input').value") == '45'
    page.eval('closeMenus()')
    c.configure('session_compaction', dict(enabled=True, threshold_tokens=45000, reserve_tokens=10000))
    c.busy = True
    try:
        web.start(page, client, sid)
        page.wait_for('view.state?.busy && view.state.compaction.enabled')
        page.eval('pickModelAndEffort()')
        page.eval("const bar = document.querySelector('.compact-slider input'); bar.value = 95;"
                  "bar.dispatchEvent(new Event('input')); bar.dispatchEvent(new Event('change'))")
        page.wait_for('view.state.pending.session_compaction?.threshold_percent === 95')
        assert page.eval("document.querySelector('.compact-slider').textContent.includes('90,000 / 100,000')")
        assert c.state()['compaction']['threshold_tokens'] == 45000
    finally:
        c.busy = False
    assert not c.apply_pending() and c.state()['compaction']['threshold_percent'] == 95
    assert not page.exceptions


def test_reopened_astra_recovers_unknown_window_and_allows_slider_drag(client, chrome_page, monkeypatch):
    from browser_ui import review_screenshots
    from freehand import ui
    page = chrome_page
    monkeypatch.setattr(ui, 'models_now', lambda cfg: [cfg['model']])
    folder = session.create(client.hub.cwd, interactive=True, web=True,
                            overrides={'model': 'gpt-6.3-astra', 'context_window': None})
    session.set_title(folder, '上下文窗口测试')
    config = folder / 'config.json'
    before = config.read_bytes()
    assert json.loads(before)['context_window'] is None
    web.start(page, client, folder.name)
    page.set_viewport(1440, 960)
    page.eval("freehandLanguage('zh'); freehandPanels.openPanel('sessionInfo'); pickModelAndEffort()")
    page.wait_for("!view.modelsLoading && "
                  "document.querySelector('.compact-slider input:not(:disabled)')?.value === '80'")
    page.wait_for("document.querySelector('.threshold-fields input:last-of-type:not(:disabled)')?.value === '80'")
    assert page.eval('view.state.context_window === 1000000 && view.state.compaction_status.limit === 800000')
    assert config.read_bytes() == before
    review_screenshots(page, 'astra-window')
    x, y, width = page.eval("(() => {const r = document.querySelector('.compact-slider input').getBoundingClientRect();"
                            "return [r.left, r.top + r.height / 2, r.width]})()")
    for event, value in [('mousePressed', 80), ('mouseMoved', 70), ('mouseMoved', 60), ('mouseReleased', 60)]:
        page.call('Input.dispatchMouseEvent', dict(type=event, button='left', buttons=int(event != 'mouseReleased'),
                  x=x + 8 + (width - 16) * (value - 1) / 99, y=y, clickCount=1))
    page.wait_for('view.state.compaction.threshold_percent === 60')
    assert page.eval("document.querySelector('.threshold-fields input').value") == '600000'
    assert not page.exceptions
