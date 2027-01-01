"""The conversation drawer shows the runtime budgets and changes only the open conversation."""
import json

import pytest

from browser_ui import click, key as press, review_screenshots
from freehand import session
import test_web_workbench as web

client = web.client
chrome_page = web.chrome_page
PANEL = "document.querySelector('#drawer-body .session-info')"


def test_budget_units_fit_narrow_drawer(client, chrome_page):
    page = chrome_page
    page.set_viewport(1080, 820)
    web.start(page, client, web.create(client))
    page.eval("freehandLanguage('en'); $('app').style.setProperty('--drawer-width', '340px'); "
              "freehandPanels.openPanel('sessionInfo')")
    page.wait_for("!!document.querySelector('.session-info input[name=keep_recent_tokens]')")
    assert page.eval("""(() => {
      const units = [...document.querySelectorAll('.session-info .window-field')];
      const right = units[0].querySelector('input').getBoundingClientRect().right;
      return units.length === 3 && units.every(unit => unit.scrollWidth <= unit.clientWidth &&
        Math.abs(unit.querySelector('input').getBoundingClientRect().right - right) < 1);
    })()""")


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
    assert page.eval("getComputedStyle(document.querySelector('.drawer-tabs [data-panel=preview] + "
                     "[data-panel=sessionInfo]'), '::before').width") == '1px'
    page.eval("document.querySelector('.drawer-tabs [data-panel=sessionInfo]').click()")
    page.wait_for(f"{PANEL}?.textContent.includes('日常杂事')")
    page.eval(f"window.infoBox = {PANEL}")
    assert page.eval("infoBox.querySelector('.switch').getAttribute('aria-checked')") == 'false'
    assert '兜底阈值120,000 tokens' in page.eval('infoBox.textContent')
    assert not page.eval("infoBox.querySelector('.btn')")
    click(page, '.session-info .switch')
    page.wait_for('view.state.compaction.enabled')
    page.wait_for("infoBox.querySelector('.threshold-fields input').value === '102400'")
    assert page.eval("infoBox.querySelector('.threshold-fields input + input').value") == '80'
    assert first.state()['compaction_status']['limit'] == 102400
    review_screenshots(page, 'enable-compaction')
    click(page, '.threshold-fields input')
    page.eval('document.activeElement.select()')
    page.call('Input.insertText', {'text': '32000'})
    page.eval('setState({...view.state, context_tokens: 16000})')
    page.wait_for("infoBox.textContent.includes('12.5%')")
    page.wait_for("$('context-usage').position === 0.125")
    assert page.eval("$('context-usage').title.includes('12.5%')")
    assert page.eval("document.activeElement.value") == '32000'
    assert page.eval("infoBox.querySelector('.threshold-fields input + input').value") == '25'
    assert first.state()['compaction']['threshold_tokens'] == 102400
    click(page, '.threshold-fields input + input')
    page.wait_for('view.state.compaction.threshold_tokens === 32000')
    page.eval('document.activeElement.select()')
    page.call('Input.insertText', {'text': '37.5'})
    assert page.eval("infoBox.querySelector('.threshold-fields input').value") == '48000'
    press(page, 'Enter')
    page.wait_for("infoBox.textContent.includes('实际触发阈值48,000 tokens')")
    assert json.loads((first.dir / 'config.json').read_text())['compaction'] == {
        'enabled': True, 'threshold_tokens': 48000, 'reserve_tokens': 8000}
    assert 'compaction_percent' not in json.loads((first.dir / 'config.json').read_text())
    click(page, '.session-info .switch')
    page.wait_for('!view.state.compaction.enabled')
    click(page, '.session-info .switch')
    page.wait_for('view.state.compaction.enabled')
    assert first.state()['compaction']['threshold_tokens'] == 48000
    assert session.read_settings().get('compaction') == defaults
    assert first.agent.meta['model_calls'] == 0
    page.eval(f"void openSession({json.dumps(two)})")
    page.wait_for(f"view.session === {json.dumps(two)} && view.state?.id === view.session")
    page.eval("freehandPanels.openPanel('sessionInfo')")
    page.wait_for(f"{PANEL}?.textContent.includes('超限时尝试')")
    assert page.eval(f"{PANEL}.querySelector('.threshold-fields input').value") == ''
    assert page.eval(f"{PANEL}.querySelector('.threshold-fields input').placeholder") == '超限时尝试'
    assert page.eval(f"{PANEL}.querySelectorAll('.threshold-fields input:not([hidden])').length") == 1
    assert page.eval("$('context-usage').hidden")
    assert '日常杂事' not in page.eval(f'{PANEL}.textContent')
    assert not page.exceptions


@pytest.mark.parametrize('window,default,expected', [
    (200000, {'threshold_percent': 62.5}, 125000),
    (None, {'threshold_tokens': 42000}, 42000),
    (None, {'threshold_percent': 80}, None),
    (200000, {'threshold_tokens': None}, None),
])
def test_enabling_compaction_seeds_only_missing_model_threshold(client, chrome_page, window, default, expected):
    page = chrome_page
    sid = web.create(client)
    c = client.hub.controller(sid)
    key = f"{c.state()['provider']}/{c.state()['model']}"
    c._save_config({'context_window': window, 'compaction': {
        'enabled': False, 'threshold_tokens': 30000, 'reserve_tokens': 9000,
        'model_overrides': {key: {'threshold_tokens': None, 'keep_recent_tokens': 7500}}}})
    session.save_setting('compaction', {**default, 'reserve_tokens': 1234})
    web.start(page, client, sid)
    page.eval("freehandPanels.openPanel('sessionInfo')")
    page.wait_for(f"{PANEL}?.querySelector('.switch')?.getAttribute('aria-checked') === 'false'")
    click(page, '.session-info .switch')
    page.wait_for('view.state.compaction.enabled')
    saved = json.loads((c.dir / 'config.json').read_text())['compaction']
    assert saved == {'enabled': True, 'threshold_tokens': 30000, 'reserve_tokens': 9000,
                     'model_overrides': {key: {'threshold_tokens': expected, 'keep_recent_tokens': 7500}}}
    assert session.read_settings()['compaction'] == {**default, 'reserve_tokens': 1234}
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
    assert page.eval(f"{PANEL}.querySelector('.threshold-fields input').value") == '120000'
    assert page.eval(f"{PANEL}.querySelector('.threshold-fields input:last-of-type').value") == '120'
    for code, label in [('es', 'Umbral del modelo actual (tokens)'), ('pl', 'Próg bieżącego modelu (tokeny)'),
                        ('pt-BR', 'Limite do modelo atual (tokens)')]:
        page.eval(f"freehandLanguage('{code}')")
        assert page.eval("document.querySelector('.threshold-fields input').ariaLabel") == label
        assert page.eval("document.querySelector('.info-row:has(.threshold-fields) > span').innerText") == label
    click(page, '.threshold-fields input')
    page.eval('document.activeElement.select()')
    page.call('Input.dispatchKeyEvent', {'type': 'keyDown', 'key': 'Backspace', 'windowsVirtualKeyCode': 8})
    page.call('Input.dispatchKeyEvent', {'type': 'keyUp', 'key': 'Backspace', 'windowsVirtualKeyCode': 8})
    press(page, 'Enter')
    page.wait_for("view.state.compaction_status.threshold_tokens === null")
    page.wait_for(f"{PANEL}.querySelector('.threshold-fields input').value === '83616'")
    assert page.eval(f"{PANEL}.querySelector('.threshold-fields input + input').value") == '83.62'
    saved = c.agent.cfg['compaction']
    assert saved['model_overrides'][key] == {'threshold_tokens': None, 'keep_recent_tokens': 9000}
    assert saved['threshold_tokens'] == 30000
    assert not page.exceptions


def test_automatic_threshold_tracks_headroom_without_saving_a_fixed_limit(client, chrome_page, monkeypatch):
    from freehand import ui
    page = chrome_page
    monkeypatch.setattr(ui, 'models_now', lambda cfg: [cfg['model']])
    sid = web.create(client)
    c = client.hub.controller(sid)
    c._save_config({'context_window': 1000000, 'compaction': {'enabled': True, 'threshold_tokens': None}})
    session.set_title(c.dir, '自动压缩')
    web.start(page, client, sid)
    page.set_viewport(1440, 960)
    page.eval("freehandLanguage('zh'); freehandPanels.openPanel('sessionInfo'); pickModelAndEffort()")
    page.wait_for("!view.modelsLoading && document.querySelector('.compact-slider b')?.textContent === '98.36%'")
    page.wait_for("document.querySelector('.threshold-fields input')?.value === '983616'")
    assert page.eval("document.querySelector('.threshold-fields input + input').value") == '98.36'
    review_screenshots(page, 'automatic-threshold')
    click(page, '.session-info input[name=reserve_tokens]')
    page.eval('document.activeElement.select()')
    page.call('Input.insertText', {'text': '30000'})
    press(page, 'Enter')
    page.wait_for("document.querySelector('.threshold-fields input').value === '970000'")
    assert page.eval("document.querySelector('.threshold-fields input + input').value") == '97'
    assert json.loads((c.dir / 'config.json').read_text())['compaction']['threshold_tokens'] is None
    assert not page.exceptions


def test_compaction_budgets_are_editable_for_this_conversation_only(client, chrome_page):
    page = chrome_page
    sid, other = web.create(client), web.create(client)
    c = client.hub.controller(sid)
    session.set_title(c.dir, '压缩设置')
    defaults = session.read_settings().get('compaction')
    untouched = client.hub.controller(other).state()['compaction']
    key = f"{c.state()['provider']}/{c.state()['model']}"
    c._save_config({'context_window': 100000, 'compaction': {
        'enabled': True, 'threshold_tokens': 95000, 'keep_recent_tokens': 25000,
        'model_overrides': {key: {'keep_recent_tokens': 9000}, 'other/model': {'reserve_tokens': 5000}}}})
    web.start(page, client, sid)
    page.set_viewport(1440, 960)
    page.eval("freehandLanguage('zh'); freehandPanels.openPanel('sessionInfo')")
    page.wait_for(f"{PANEL}?.textContent.includes('83,616 tokens')")
    reserve = '.session-info input[name=reserve_tokens]'
    recent = '.session-info input[name=keep_recent_tokens]'
    for field, initial, new in [(reserve, '16384', '12000'), (recent, '9000', '0')]:
        click(page, field)
        assert page.eval('document.activeElement.value') == initial
        page.eval('document.activeElement.select()')
        page.call('Input.insertText', {'text': new})
    press(page, 'Enter')
    page.wait_for('view.state.compaction_status.keep_recent_tokens === 0')
    page.wait_for(f"{PANEL}?.textContent.includes('88,000 tokens')")
    assert c.state()['compaction_status']['keep_recent_tokens'] == 0
    saved = json.loads((c.dir / 'config.json').read_text())['compaction']
    assert saved == {'enabled': True, 'threshold_tokens': 95000, 'reserve_tokens': 12000, 'keep_recent_tokens': 25000,
                     'model_overrides': {key: {'keep_recent_tokens': 0}, 'other/model': {'reserve_tokens': 5000}}}
    assert session.read_settings().get('compaction') == defaults
    assert client.hub.controller(other).state()['compaction'] == untouched
    review_screenshots(page, 'conversation-budgets')
    for field in (reserve, recent):
        assert page.eval(f"['', '-1', '1.5'].every(n => {{ const f = document.querySelector('{field}');"
                         "f.value = n; return !f.checkValidity(); })")
    assert not page.exceptions


def test_drawer_autosaves_in_order_while_a_response_is_delayed(client, chrome_page):
    page = chrome_page
    sid = web.create(client)
    c = client.hub.controller(sid)
    c.busy = True
    try:
        web.start(page, client, sid)
        page.eval("freehandPanels.openPanel('sessionInfo')")
        page.wait_for(f"{PANEL}?.querySelector('.switch')?.getAttribute('aria-checked') === 'true'")
        page.eval("""const originalApi = api;
          const gate = new Promise(resolve => window.releaseSave = resolve);
          window.saveCalls = 0;
          api = async (path, data, ...args) => {
            const delay = data?.key === 'session_compaction' && ++window.saveCalls === 1;
            const result = await originalApi(path, data, ...args);
            if (delay) await gate;
            return result;
          };""")
        for name, value in [('reserve_tokens', '5000'), ('keep_recent_tokens', '8000')]:
            click(page, f'.session-info input[name={name}]')
            page.eval('document.activeElement.select()')
            page.call('Input.insertText', {'text': value})
        click(page, '.session-info .switch')
        page.wait_for('window.saveCalls === 1')
        page.eval('window.releaseSave()')
        page.wait_for('view.state.pending.session_compaction?.enabled === false')
        pending = c.pending['session_compaction']
        assert pending['reserve_tokens'] == 5000 and pending['keep_recent_tokens'] == 8000
        assert c.state()['compaction_status']['enabled'] and page.eval('window.saveCalls') == 3
    finally:
        c.busy = False
    assert c.apply_pending() is None and c.state()['compaction'] == pending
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


def test_info_percent_is_derived_from_fixed_tokens_after_a_model_switch(client, chrome_page, monkeypatch):
    windows = {"small": 100000, "large": 200000}
    monkeypatch.setattr(session, 'context_window', lambda model, **kwargs: windows.get(model))
    session.save_setting('model', 'small')
    sid = web.create(client)
    c = client.hub.controller(sid)
    assert c.state()['compaction_status']['limit'] == 80000
    c.configure('model', 'large')
    assert c.state()['compaction_status']['limit'] == 80000
    c.configure('model', 'unknown')
    assert c.state()['compaction_status']['limit'] == 80000
    c.configure('model', 'large')
    assert c.state()['compaction_status']['limit'] == 80000
    web.start(chrome_page, client, sid)
    chrome_page.eval("freehandLanguage('zh'); freehandPanels.openPanel('sessionInfo')")
    chrome_page.wait_for(f"{PANEL}?.querySelector('.threshold-fields input')?.value === '80000'")
    assert chrome_page.eval(f"{PANEL}.querySelector('input + input').value") == '40'
    review_screenshots(chrome_page, 'fixed-after-model-change')
    click(chrome_page, '.threshold-fields input')
    chrome_page.eval('document.activeElement.select()')
    chrome_page.call('Input.insertText', {'text': '55000'})
    press(chrome_page, 'Enter')
    chrome_page.wait_for("view.state.compaction.threshold_tokens === 55000")
    c.configure('model', 'small')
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
    assert page.eval("""(() => {
        const row = range.parentNode.querySelector('.info-row');
        const detail = row.querySelector('.sub'), percent = row.querySelector('b').getBoundingClientRect();
        const count = detail.getBoundingClientRect();
        return detail.textContent === '375,000 / 500,000 tokens' && count.right < percent.left
            && count.top < percent.bottom && count.bottom > percent.top
            && getComputedStyle(row).alignItems === 'baseline';
    })()""")
    assert c.state()['compaction']['threshold_tokens'] == 400000
    page.eval("range.dispatchEvent(new Event('change'))")
    page.wait_for("document.querySelector('.threshold-fields input:last-of-type')?.value === '75'")
    saved = json.loads((c.dir / 'config.json').read_text())
    assert saved['compaction'] == {'enabled': True, 'threshold_tokens': 375000}
    assert 'compaction_percent' not in saved
    page.eval("closeMenus(); closeDrawer(); pickModelAndEffort()")
    page.wait_for("!view.modelsLoading && document.querySelector('.compact-slider input')?.value === '75'")
    review_screenshots(page, 'model-compression')
    assert not page.exceptions and session.read_settings().get('compaction') == defaults


@pytest.mark.parametrize('picked', [False, True])
def test_picker_slider_before_first_message_and_after_model_switch(client, chrome_page, monkeypatch, picked):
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
    page.eval("window.range = document.querySelector('.compact-slider input')")
    if picked:
        page.eval("range.value = 60; range.dispatchEvent(new Event('change'))")
        assert page.eval('!view.session && view.next.compactThreshold.threshold_percent === 60')
    page.wait_for("!!document.querySelector('.model-list button[title=large]')")
    page.eval("document.querySelector('.model-list button[title=large]').click()")
    expected = 120000 if picked else 160000
    page.wait_for(f"range.parentNode.textContent.includes('{expected:,} / 200,000 tokens')")
    page.eval('closeMenus(); ensureSession()')
    page.wait_for(f'view.state?.compaction.threshold_tokens === {expected}')
    assert page.eval('view.state.compaction_status.threshold_tokens') == expected
    assert not page.exceptions and session.read_settings().get('compaction') == defaults


def test_picker_slider_follows_disabled_and_pending_settings(client, chrome_page, monkeypatch):
    from freehand import ui
    page = chrome_page
    monkeypatch.setattr(ui, 'models_now', lambda cfg: [cfg['model']])
    sid = web.create(client)
    c = client.hub.controller(sid)
    c._save_config(dict(context_window=100000,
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
    assert not c.apply_pending() and c.state()['compaction']['threshold_tokens'] == 95000
    assert not page.exceptions


def test_reopened_astra_recovers_unknown_window_and_allows_slider_drag(client, chrome_page, monkeypatch):
    from freehand import ui
    page = chrome_page
    monkeypatch.setattr(ui, 'models_now', lambda cfg: [cfg['model']])
    folder = session.create(client.hub.cwd, interactive=True, web=True,
                            overrides={'model': 'gpt-6.3-astra', 'context_window': None})
    session.set_title(folder, '上下文窗口测试')
    config = folder / 'config.json'
    before = config.read_bytes()
    assert json.loads(before)['context_window'] is None
    assert json.loads(before)['compaction']['threshold_tokens'] is None
    c = client.hub.controller(folder.name)
    assert c.state()["context_window"] == 1000000
    assert config.read_bytes() == before
    c.configure("session_compaction", {"enabled": True, "threshold_tokens": 800000})
    web.start(page, client, folder.name)
    page.set_viewport(1440, 960)
    page.eval("freehandLanguage('zh'); freehandPanels.openPanel('sessionInfo'); pickModelAndEffort()")
    page.wait_for("!view.modelsLoading && "
                  "document.querySelector('.compact-slider input:not(:disabled)')?.value === '80'")
    page.wait_for("document.querySelector('.threshold-fields input:last-of-type:not(:disabled)')?.value === '80'")
    assert page.eval('view.state.context_window === 1000000 && view.state.compaction_status.limit === 800000')
    review_screenshots(page, 'astra-window')
    x, y, width = page.eval("(() => {const r = document.querySelector('.compact-slider input').getBoundingClientRect();"
                            "return [r.left, r.top + r.height / 2, r.width]})()")
    for event, value in [('mousePressed', 80), ('mouseMoved', 70), ('mouseMoved', 60), ('mouseReleased', 60)]:
        page.call('Input.dispatchMouseEvent', dict(type=event, button='left', buttons=int(event != 'mouseReleased'),
                  x=x + 8 + (width - 16) * (value - 1) / 99, y=y, clickCount=1))
    page.wait_for('view.state.compaction.threshold_tokens === 600000')
    assert page.eval("document.querySelector('.threshold-fields input').value") == '600000'
    assert not page.exceptions


def test_unknown_window_fixed_threshold_and_manual_window(client, chrome_page, monkeypatch):
    from freehand import ui
    page = chrome_page
    monkeypatch.setattr(ui, 'models_now', lambda cfg: [cfg['model']])
    session.save_setting('model', 'private-chat')
    sid = web.create(client)
    c = client.hub.controller(sid)
    session.set_title(c.dir, '自定义模型')
    defaults = session.read_settings()
    web.start(page, client, sid)
    page.set_viewport(1440, 960)
    page.eval("freehandLanguage('zh'); freehandPanels.openPanel('sessionInfo'); pickModelAndEffort()")
    fixed = '.compact-slider input[type=number]'
    size = '.window-field input'
    page.wait_for(f"document.querySelector('{fixed}')?.checkVisibility() && !view.modelsLoading")
    assert not page.eval("document.querySelector('.compact-slider').textContent.includes('%')")
    assert page.eval("document.querySelectorAll('.threshold-fields input:not([hidden])').length") == 1
    assert page.eval(f"document.querySelector('{fixed}').placeholder") == '超限时尝试'
    click(page, fixed)
    page.call('Input.insertText', {'text': '150000'})
    press(page, 'Enter')
    page.wait_for('view.state.compaction_status.limit === 150000')
    page.wait_for("document.querySelector('.threshold-fields input').value === '150000'")
    review_screenshots(page, 'fixed-tokens')
    click(page, size)
    page.call('Input.insertText', {'text': '500000'})
    press(page, 'Enter')
    page.wait_for('view.state.context_window === 500000')
    page.wait_for("document.querySelector('.threshold-fields input + input')?.value === '30'")
    page.eval('pickModelAndEffort()')
    page.wait_for("!view.modelsLoading && "
                  "document.querySelector('.compact-slider input[type=range]')?.checkVisibility()")
    assert page.eval("document.querySelector('.compact-slider input[type=range]').value") == '30'
    review_screenshots(page, 'manual-window')
    click(page, size)
    page.eval('document.activeElement.select()')
    page.call('Input.dispatchKeyEvent', {'type': 'keyDown', 'key': 'Backspace', 'windowsVirtualKeyCode': 8})
    page.call('Input.dispatchKeyEvent', {'type': 'keyUp', 'key': 'Backspace', 'windowsVirtualKeyCode': 8})
    press(page, 'Enter')
    page.wait_for('view.state.context_window === null && view.state.compaction_status.limit === 150000')
    assert c.state()['compaction']['threshold_tokens'] == 150000
    assert session.read_settings() == defaults and not page.exceptions


def test_unknown_draft_saves_tokens_on_outside_click(client, chrome_page, monkeypatch):
    from freehand import ui
    page = chrome_page
    monkeypatch.setattr(ui, 'models_now', lambda cfg: [cfg['model']])
    session.save_setting('model', 'private-chat')
    defaults = session.read_settings().get('compaction')
    web.start(page, client, web.create(client))
    page.eval('newConversation()')
    page.wait_for('!view.session && !view.state')
    page.eval('pickModelAndEffort()')
    fixed = '.compact-slider input[type=number]'
    page.wait_for(f"document.querySelector('{fixed}')?.checkVisibility() && !view.modelsLoading")
    click(page, fixed)
    page.call('Input.insertText', {'text': '60000'})
    click(page, '#input')
    assert page.eval('!view.session && view.next?.compactThreshold?.threshold_tokens === 60000')
    page.eval('ensureSession()')
    page.wait_for('view.state?.compaction_status.limit === 60000')
    assert session.read_settings().get('compaction') == defaults and not page.exceptions


@pytest.mark.parametrize('threshold_first', [True, False])
def test_compaction_edits_from_two_tabs_keep_other_fields(client, chrome_page, threshold_first):
    from repl_driver import wait_until

    page = chrome_page
    sid = web.create(client)
    c = client.hub.controller(sid)
    c.agent.journal('user', text='Export report')
    c.mine()
    c._save_config({'context_window': 240000, 'compaction': {'enabled': True, 'threshold_tokens': 192000}})
    defaults = session.read_settings().get('compaction')
    web.start(page, client, sid)
    page.call('Runtime.evaluate', {'expression': f"window.other = open('/#{sid}'); void 0", 'userGesture': True})
    page.wait_for("other.document.readyState === 'complete' && !!other.document.querySelector('.you[data-n]')")
    page.eval("freehandPanels.openPanel('sessionInfo'); other.freehandPanels.openPanel('sessionInfo'); void 0")
    page.wait_for("[window, other].every(w => w.document.querySelector('.threshold-fields input')?.value === '192000')")
    edits = [('window', '.threshold-fields input', 'threshold_tokens', 97531),
             ('other', '.session-info input[name=reserve_tokens]', 'reserve_tokens', 3456)]
    for tab, selector, name, value in (edits if threshold_first else reversed(edits)):
        page.eval(f"""{{const field = {tab}.document.querySelector('{selector}');
            field.value = {value}; field.dispatchEvent(new Event('change'));}}""")
        wait_until(lambda: c.state()['compaction'].get(name) == value)
    expected = {'enabled': True, 'threshold_tokens': 97531, 'reserve_tokens': 3456}
    assert json.loads((c.dir / 'config.json').read_text())['compaction'] == expected
    page.eval('other.close()')
    page.call('Page.reload')
    page.wait_for(f"typeof view !== 'undefined' && view.state?.id === '{sid}'")
    assert page.eval('view.state.compaction') == expected
    page.eval("freehandPanels.openPanel('sessionInfo')")
    page.wait_for("document.querySelector('.session-info input[name=reserve_tokens]')?.value === '3456'")
    assert page.eval("document.querySelector('.threshold-fields input').value") == '97531'
    review_screenshots(page, 'compaction-two-tabs')
    assert not page.exceptions and session.read_settings().get('compaction') == defaults


def test_pending_model_budget_edits_keep_the_latest_fields_when_slider_removes_override(client):
    sid = web.create(client)
    c = client.hub.controller(sid)
    model = f"{c.state()['provider']}/{c.state()['model']}"
    c._save_config({'context_window': 100000, 'compaction': {
        'enabled': True, 'threshold_tokens': 30000,
        'model_overrides': {model: {'threshold_tokens': 20000, 'keep_recent_tokens': 7000}}}})

    def change(value, **extra):
        body = dict(key='session_compaction', value=value, **extra)
        status, result = client.request(f'/api/sessions/{sid}/config', body)
        assert status == 200, result

    c.busy = True
    try:
        change({'model_overrides': {model: {'keep_recent_tokens': 6000}}})
        change({'threshold_percent': 68}, threshold_model=model)
        change({'reserve_tokens': 3000})
        change({'reserve_tokens': 4000})
        assert c.agent.cfg['compaction']['threshold_tokens'] == 30000
    finally:
        c.busy = False
    assert c.apply_pending() is None
    assert c.agent.cfg['compaction'] == {'enabled': True, 'threshold_tokens': 68000, 'reserve_tokens': 4000,
                                         'model_overrides': {model: {'keep_recent_tokens': 6000}}}


def test_localized_thresholds_fit_and_label_the_saved_token_count(client, chrome_page):
    page = chrome_page
    sid = web.create(client)
    controller = client.hub.controller(sid)
    controller._save_config({'context_window': 120000, 'compaction': {'enabled': True, 'threshold_tokens': 96000}})
    web.start(page, client, sid)
    page.eval("freehandPanels.openPanel('sessionInfo')")
    page.wait_for("!!document.querySelector('.threshold-fields input')")
    page.set_viewport(320, 700)
    labels = {'es': 'Umbral de activación (tokens)', 'pl': 'Próg wyzwalania (tokeny)',
              'pt-BR': 'Limite de acionamento (tokens)'}
    for code in page.eval('[...freehandI18n.languages.keys()]'):
        page.eval(f"freehandLanguage('{code}')")
        expected = labels.get(code) or page.eval("freehandI18n.tr('Trigger threshold (tokens)')")
        assert page.eval("""(() => {
            const input = document.querySelector('.threshold-fields input');
            return [input.ariaLabel, input.parentElement.previousElementSibling.innerText, input.value];
        })()""") == [expected, expected, '96000'], code
        assert page.eval("""(() => {
            const drawer = $('drawer-body'), toggle = drawer.querySelector('.session-info .switch');
            return drawer.scrollWidth === drawer.clientWidth && toggle.getBoundingClientRect().right + 14 <=
                toggle.closest('.info-box').getBoundingClientRect().right;
        })()"""), code
    page.eval("freehandLanguage('es')")
    click(page, '.threshold-fields input + input')
    page.eval('document.activeElement.select()')
    page.call('Input.insertText', {'text': '41'})
    press(page, 'Enter')
    page.wait_for('view.state.compaction.threshold_tokens === 49200')
    assert controller.state()['compaction']['threshold_tokens'] == 49200
    assert not page.exceptions
