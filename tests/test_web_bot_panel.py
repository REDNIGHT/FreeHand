"""The Bot tab in a real browser: a mode of the open conversation, its modules and the jump to Scheduled tasks."""
import json

from browser_ui import click, review_screenshots
from fakes import say
from freehand import bot_panel, net_skills, server, session
import test_net_skills as net
from test_workspace_context import model as responses
from repl_driver import wait_until
import test_web_workbench as web

model = responses
github = net.github
client = web.client
chrome_page = web.chrome_page
PANEL = "document.querySelector('.workbench[data-section=bot]')"
SWITCH = f"{PANEL}?.querySelector('.bot-switch')"
DUTY = "[data-module=duty] textarea"
MEMORY = "[data-module=memory] textarea"


def bot_tab(page):
    page.eval("freehandPanels.openPanel('files')")
    page.wait_for("!!document.querySelector('.drawer-tabs [data-panel=bot]')")
    page.eval("document.querySelector('.drawer-tabs [data-panel=bot]').click()")
    page.wait_for(f"!!{SWITCH}")


def module_names(page):
    return page.eval(f"[...{PANEL}.querySelectorAll('.bot-module-name')].map(n => n.textContent)")


def type_into(page, selector, text):
    page.eval(f"(() => {{ const a = {PANEL}.querySelector({json.dumps(selector)}); a.value = {json.dumps(text)};"
              "a.dispatchEvent(new Event('input')); })()")


def test_bot_tab_is_a_switch_on_the_conversation_with_isolated_modules(client, chrome_page, isolated_home):
    p = chrome_page
    skill_dir = isolated_home / "skills" / "review"
    skill_dir.mkdir(parents=True)
    body = "---\nname: review\ndescription: 审查一次改动\n---\nSteps\n"
    (skill_dir / "SKILL.md").write_text(body)
    one, two = web.create(client), web.create(client)
    c1, c2 = client.hub.controller(one), client.hub.controller(two)
    session.set_title(c1.dir, "代码审查")
    session.set_title(c2.dir, "代码审查")
    web.start(p, client, one)
    p.eval("window.freehandLanguage('zh')")
    p.eval("$('input').focus(); setInput('已经写好的草稿'); keepDraft()")
    bot_tab(p)
    assert p.eval("document.querySelector('.drawer-tabs [data-panel=bot]').textContent") == "Bot"
    p.wait_for(f"{SWITCH}?.getAttribute('aria-checked') === 'false'")
    assert p.eval(f"{PANEL}.querySelector('.bot-name').textContent") == "代码审查"
    # opening the tab does not turn Bot on: only the short entry is shown
    assert p.eval(f"{PANEL}.querySelectorAll('.bot-module').length") == 0
    hint = p.eval(f"{PANEL}.querySelector('.bot-entry').textContent")
    assert "未开启 Bot 模式" in hint and "每轮会向 AI 提供已保存的职责、记忆和可用技能索引" in hint
    assert client.request(f"/api/sessions/{one}/bot", {"action": "get"})[1]["enabled"] is False
    # Switching on shows the four modules in order and sends nothing.
    p.eval(f"{SWITCH}.click()")
    p.wait_for(f"{SWITCH}.getAttribute('aria-checked') === 'true'")
    assert module_names(p) == ["职责", "记忆", "例行任务"]
    assert p.eval("input.value") == "已经写好的草稿"
    assert c1.agent.meta["model_calls"] == 0 and not c1.busy
    assert p.eval(f"{PANEL}.querySelectorAll('textarea').length") == 2
    assert not p.eval(f"!!{PANEL}.querySelector('.bot-entry,.bot-editor summary')")
    duty = "负责审查本项目的代码改动"
    memory = "第一条记忆\n第二条记忆"
    p.eval(f"{PANEL}.querySelector('{DUTY}').focus()")
    type_into(p, DUTY, "初稿")
    type_into(p, DUTY, duty)
    wait_until(lambda: bot_panel.load(c1.dir)["duty"] == duty)
    assert p.eval(f"document.activeElement === {PANEL}.querySelector('{DUTY}')")
    type_into(p, MEMORY, memory)
    assert p.eval("input.value") == "已经写好的草稿"
    assert c1.agent.meta["model_calls"] == 0
    type_into(p, MEMORY, memory + " 用 /re")
    p.wait_for("!!document.querySelector('.bot-suggestions:not([hidden]) #bot-option-review')")
    p.eval("$('bot-option-review').click()")
    memory += " 用 /review "
    wait_until(lambda: bot_panel.load(c1.dir)["memory"] == memory)
    assert p.eval("input.value") == "已经写好的草稿"
    assert bot_panel.load(c1.dir)["memory"] == memory
    assert (skill_dir / "SKILL.md").read_text() == body
    # routine task: not set yet, and the row still jumps to this conversation's own Scheduled tasks tab
    p.wait_for(f"{PANEL}.querySelector('.bot-schedule .bot-module-meta')?.textContent === '未设置'")
    p.eval(f"{PANEL}.querySelector('.bot-schedule').click()")
    p.wait_for("!!document.querySelector('.wake-panel')")
    assert p.eval("document.querySelector('.drawer-tabs .on').dataset.panel") == "scheduler"
    assert p.eval("document.querySelector('.drawer-tabs [data-panel=bot]') !== null")
    # the same-named conversation keeps its own switch and none of this conversation's data
    p.eval(f"void openSession({json.dumps(two)})")
    p.wait_for(f"view.session === {json.dumps(two)}")
    bot_tab(p)
    p.wait_for(f"{SWITCH}?.getAttribute('aria-checked') === 'false'")
    assert module_names(p) == []
    p.eval(f"{SWITCH}.click()")
    p.wait_for(f"{SWITCH}.getAttribute('aria-checked') === 'true'")
    assert p.eval(f"{PANEL}.querySelector('{DUTY}').value") == ""
    assert p.eval(f"{PANEL}.querySelector('{MEMORY}').value") == ""
    type_into(p, MEMORY, "只属于第二条对话")
    assert not p.eval("!!$('bot-skills')")
    # back to the first: its own switch, data and draft; a rename reaches the name beside the switch
    p.eval(f"void openSession({json.dumps(one)})")
    p.wait_for(f"view.session === {json.dumps(one)}")
    bot_tab(p)
    p.wait_for(f"{SWITCH}?.getAttribute('aria-checked') === 'true'")
    assert p.eval(f"{PANEL}.querySelector('{DUTY}').value") == duty
    assert p.eval(f"{PANEL}.querySelector('{MEMORY}').value") == memory
    assert p.eval("input.value") == "已经写好的草稿"
    p.eval("setState({...view.state, title: '代码审查（改）'})")
    p.wait_for(f"{PANEL}.querySelector('.bot-name').textContent === '代码审查（改）'")
    # turning Bot off keeps configuration, draft and conversation; turning it on shows them again
    p.eval(f"{SWITCH}.click()")
    p.wait_for(f"{SWITCH}.getAttribute('aria-checked') === 'false'")
    assert module_names(p) == []
    p.eval("setInput('关闭后的新草稿'); keepDraft()")
    p.eval(f"{SWITCH}.click()")
    p.wait_for(f"{SWITCH}.getAttribute('aria-checked') === 'true'")
    assert p.eval(f"{PANEL}.querySelector('{DUTY}').value") == duty
    assert p.eval(f"{PANEL}.querySelector('{MEMORY}').value") == memory
    assert p.eval("input.value") == "关闭后的新草稿"
    assert p.eval("view.session") == one
    assert sorted(x.name for x in session.sessions_dir().iterdir()) == sorted([one, two])
    wait_until(lambda: bot_panel.load(c2.dir)["memory"] == "只属于第二条对话")
    # a page reload reads the state back from the conversation's own folder, not from page memory
    memory += "\n刷新前补充的一行"
    type_into(p, MEMORY, memory)
    p.eval("window.__beforeReload = 1; location.reload()")
    p.wait_for("typeof view !== 'undefined' && !window.__beforeReload", timeout=20)
    p.eval("window.freehandLanguage('zh')")
    p.eval(f"void openSession({json.dumps(one)})")
    p.wait_for(f"view.session === {json.dumps(one)} && Boolean(view.overview)")
    bot_tab(p)
    p.wait_for(f"{SWITCH}?.getAttribute('aria-checked') === 'true'")
    assert p.eval(f"{PANEL}.querySelector('{DUTY}').value") == duty
    assert p.eval(f"{PANEL}.querySelector('{MEMORY}').value") == memory

    p.eval(f"void openSession({json.dumps(two)})")
    p.wait_for(f"view.session === {json.dumps(two)}")
    bot_tab(p)
    p.wait_for(f"{SWITCH}?.getAttribute('aria-checked') === 'true'")
    assert p.eval(f"{PANEL}.querySelector('{MEMORY}').value") == "只属于第二条对话"
    assert c1.agent.meta["model_calls"] == 0 and c2.agent.meta["model_calls"] == 0
    assert not p.exceptions


def test_memory_preview_cancel_edit_apply_and_failure(client, chrome_page, model, isolated_home):
    base = isolated_home / "skills" / "review"
    base.mkdir(parents=True)
    (base / "SKILL.md").write_text("---\nname: review\ndescription: Review\n---\nBody\n")
    p = chrome_page
    sid = web.create(client)
    folder = client.hub.controller(sid).dir
    client.request(f"/api/sessions/{sid}/bot", {"action": "set-enabled", "enabled": True})
    web.start(p, client, sid)
    p.eval("window.freehandLanguage('zh')")
    bot_tab(p)
    model.script[:] = [[say('已合并重复内容。\n```memory\n简明回复\n```')],
                       [say('```memory\n第二次建议\n```')], [say('invalid')]]
    p.eval("setInput('保留聊天草稿'); keepDraft()")
    type_into(p, MEMORY, "原始记忆")
    review_screenshots(p, 'bot-organize')
    assert p.eval("document.querySelector('.bot-organize').ariaLabel") == 'AI 整理记忆'
    organize = "document.querySelector('.bot-organize').click()"
    p.eval(organize)
    p.wait_for("$('bot-memory').value === '简明回复'")
    p.wait_for("$('log').textContent.includes('已合并重复内容') && !view.state.busy")
    assert p.eval("$('log').textContent.includes('整理 Bot 记忆') && input.value === '保留聊天草稿'")
    assert p.eval("document.querySelector('.bot-memory-row:last-child .bot-hint').textContent") == "预览 · 4 → 4 / 2000"
    p.eval("$('bot-memory').focus()")
    type_into(p, MEMORY, "预览中用 /rev")
    p.wait_for("!!document.querySelector('.bot-suggestions:not([hidden]) #bot-option-review')")
    (base / "SKILL.md").write_text("---\nname: review\ndescription: Updated review\n---\n")
    click(p, '.bot-editor .command-refresh')
    p.wait_for("$('bot-option-review').textContent.includes('Updated review')")
    assert p.eval("document.activeElement === $('bot-memory') && $('bot-memory').value === '预览中用 /rev'")
    p.eval("$('bot-option-review').click()")
    assert p.eval("$('bot-memory').value") == "预览中用 /review "
    p.eval("$('bot-memory').blur(); window.dispatchEvent(new Event('pagehide'))")
    p.eval("document.querySelector('.bot-cancel').click()")
    assert p.eval("$('bot-memory').value") == "原始记忆"
    assert p.eval("document.querySelector('.bot-organize').ariaLabel") == 'AI 整理记忆'
    p.eval(organize)
    p.wait_for("$('bot-memory').value === '第二次建议'")
    assert bot_panel.load(folder)["memory"] == "原始记忆"
    type_into(p, MEMORY, "改" * 2001)
    assert p.eval("document.querySelector('.bot-apply').disabled")
    type_into(p, MEMORY, "确认后的记忆")
    p.eval("document.querySelector('.bot-apply').click()")
    p.wait_for("!document.querySelector('.bot-organize').hidden")
    assert bot_panel.load(folder)["memory"] == "确认后的记忆"
    p.eval(organize)
    p.wait_for("document.querySelector('[data-module=memory] .bot-error').textContent.includes('未找到有效的记忆建议')")
    assert p.eval("$('bot-memory').value") == bot_panel.load(folder)["memory"] == "确认后的记忆"
    assert len(model.requests) == 3 and not p.exceptions


def test_bot_memory_limit_is_visible_without_changing_storage(client, chrome_page, monkeypatch):
    monkeypatch.setattr(bot_panel, "MEMORY_PROMPT_MAX", 3)
    sid = web.create(client)
    client.request(f"/api/sessions/{sid}/bot", {"action": "set-enabled", "enabled": True})
    web.start(chrome_page, client, sid)
    chrome_page.eval("window.freehandLanguage('zh')")
    bot_tab(chrome_page)
    module = f"{PANEL}.querySelector('[data-module=memory]').textContent"
    type_into(chrome_page, MEMORY, "你好🌍")
    assert "3 / 3" in chrome_page.eval(module)
    type_into(chrome_page, MEMORY, "你好🌍！")
    assert "整段记忆不会发送" in chrome_page.eval(module)
    wait_until(lambda: bot_panel.load(client.hub.controller(sid).dir)["memory"] == "你好🌍！")
    type_into(chrome_page, MEMORY, "短")
    assert "整段记忆不会发送" not in chrome_page.eval(module)


def test_memory_completes_commands_and_local_and_network_skills(client, chrome_page, isolated_home, github):
    net_skills.manage(dict(action='add', url=net.URL))
    (isolated_home / 'commands').mkdir(exist_ok=True)
    (isolated_home / 'commands' / 'custom.md').write_text('Custom command')
    for name in ("docs", "review", "test"):
        base = isolated_home / "skills" / name
        base.mkdir(parents=True)
        (base / "SKILL.md").write_text(f"---\nname: {name}\ndescription: A skill\n---\nBody\n")
    p = chrome_page
    sid = web.create(client)
    c = client.hub.controller(sid)
    client.request(f"/api/sessions/{sid}/bot", {"action": "set-enabled", "enabled": True})
    web.start(p, client, sid)
    p.eval("freehandLanguage('zh')")
    bot_tab(p)
    p.eval("$('bot-memory').focus()")

    def key(name):
        p.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": name})
        p.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": name})

    options = "[...document.querySelectorAll('.bot-suggestions:not([hidden]) .k')].map(n => n.textContent)"
    for text in ("https://example.org/", "代码 `/re", "目录 /foo/re", "```\n/re"):
        type_into(p, MEMORY, text)
        assert p.eval(options) == []
    assert "//" in p.eval("$('bot-memory').placeholder")
    type_into(p, MEMORY, "检查时 /docs 和 /")
    p.wait_for(f"{options}.includes('/plan')")
    assert {"/docs", "/review", "/test", "/custom"} <= set(p.eval(options))
    p.wait_for("$('bot-option-plan').querySelector('.command-name')?.textContent === '实施方案'")
    assert p.eval("$('bot-option-test').querySelector('.d').textContent") == 'A skill'
    assert "//web-design" not in p.eval(options) and "/trim" not in p.eval(options)
    (isolated_home / 'commands' / 'custom.md').write_text('Latest custom command')
    click(p, '.bot-editor .command-refresh')
    p.wait_for("$('bot-option-custom').textContent.includes('Latest custom command')")
    review_screenshots(p, 'refresh-bot-memory')
    key("Escape")
    assert p.eval(options) == [] and p.eval("document.activeElement === $('bot-memory')")
    type_into(p, MEMORY, "验证 /fresh-check")
    p.wait_for("!$('memory-options').hidden && !$('memory-options').childElementCount")
    (isolated_home / 'commands/fresh-check.md').write_text('New command')
    click(p, '.bot-editor .command-refresh')
    p.wait_for(f"{options}.includes('/fresh-check')")
    assert p.eval("$('bot-memory').value === '验证 /fresh-check' && document.activeElement === $('bot-memory')")
    key("Tab")
    assert p.eval("$('bot-memory').value") == "验证 /fresh-check "
    type_into(p, MEMORY, "先 /cu")
    p.wait_for(f"{options}.includes('/custom')")
    key("Enter")
    assert p.eval("$('bot-memory').value") == "先 /custom "
    type_into(p, MEMORY, "先 /custom 再 //")
    p.wait_for(f"{options}.includes('//web-design')")
    assert p.eval(options) == ["//web-design"]
    key("Tab")
    assert p.eval("$('bot-memory').value") == "先 /custom 再 //web-design "
    wait_until(lambda: bot_panel.load(c.dir)["memory"] == "先 /custom 再 //web-design ")
    type_into(p, MEMORY, "用 /te，保留后文。")
    p.eval("$('bot-memory').setSelectionRange(5, 5); $('bot-memory').dispatchEvent(new Event('input'))")
    p.wait_for(f"{options}.includes('/test')")
    key("Tab")
    assert p.eval("$('bot-memory').value") == "用 /test，保留后文。"
    wait_until(lambda: bot_panel.load(c.dir)["memory"] == "用 /test，保留后文。")
    type_into(p, MEMORY, "")
    wait_until(lambda: not bot_panel.load(c.dir)["memory"])
    assert not p.eval("input.value") and c.agent.meta["model_calls"] == 0
    assert not p.exceptions


def test_bot_autosave_failure_keeps_text_until_corrected(client, chrome_page, monkeypatch):
    p = chrome_page
    sid = web.create(client)
    folder = client.hub.controller(sid).dir
    client.request(f"/api/sessions/{sid}/bot", {"action": "set-enabled", "enabled": True})
    web.start(p, client, sid)
    p.eval("window.freehandLanguage('zh')")
    bot_tab(p)
    warning = f"{PANEL}.querySelector('[data-module=duty] .bot-error')"
    too_long = "a" * (bot_panel.TEXT_MAX + 1)
    type_into(p, DUTY, too_long)
    p.wait_for(f"{warning}.textContent.includes('未保存')")
    # Even if the service would now accept the failed edit, reopening must not overwrite another window's save.
    monkeypatch.setattr(bot_panel, "TEXT_MAX", len(too_long))
    client.request(f"/api/sessions/{sid}/bot", {"action": "duty", "text": "其他窗口已保存"})
    bot_tab(p)
    assert p.eval(f"{PANEL}.querySelector('{DUTY}').value") == too_long
    assert p.eval(f"{warning}.textContent.includes('未保存')")
    assert bot_panel.load(folder)["duty"] == "其他窗口已保存"
    type_into(p, DUTY, "修正后的职责")
    p.wait_for(f"!{warning}.textContent")
    assert bot_panel.load(folder)["duty"] == "修正后的职责"
    type_into(p, DUTY, "")
    p.eval(f"{SWITCH}.click()")
    p.wait_for(f"{SWITCH}.getAttribute('aria-checked') === 'false'")
    assert bot_panel.load(folder)["duty"] == ""
    assert not p.exceptions


def test_bot_autosave_flushes_latest_edit_after_inflight_write(client, chrome_page):
    p = chrome_page
    sid = web.create(client)
    folder = client.hub.controller(sid).dir
    client.request(f"/api/sessions/{sid}/bot", {"action": "set-enabled", "enabled": True})
    web.start(p, client, sid)
    bot_tab(p)
    p.eval("""(() => {
        const fetch = window.fetch;
        window.fetch = (url, init) => {
            if (String(url).endsWith('/bot') && JSON.parse(init.body).action === 'memory') {
                window.fetch = fetch;
                return new Promise(resolve => { window.resumeSave = () => resolve(fetch(url, init)); });
            }
            return fetch(url, init);
        };
    })()""")
    type_into(p, MEMORY, "first")
    p.wait_for("!!window.resumeSave")
    type_into(p, MEMORY, "last")
    p.eval(f"{SWITCH}.click(); window.resumeSave()")
    p.wait_for(f"{SWITCH}.getAttribute('aria-checked') === 'false'")
    assert bot_panel.load(folder)["memory"] == "last"
    assert not p.exceptions


def test_bot_routine_task_shows_real_state_jumps_and_reflects_changes(client, chrome_page):
    p = chrome_page
    sid = web.create(client)
    web.start(p, client, sid)
    p.eval("window.freehandLanguage('zh')")
    status, saved = client.request("/api/scheduler/save", {
        "session": sid, "revision": None, "kind": "delay", "interval": 600,
        "prompt": "继续检查", "confirm": "conversation"})
    assert status == 200, saved
    bot_tab(p)
    p.wait_for(f"{SWITCH}?.getAttribute('aria-checked') === 'false'")
    p.eval(f"{SWITCH}.click()")
    p.wait_for(f"{SWITCH}.getAttribute('aria-checked') === 'true'")
    p.wait_for(f"{PANEL}.querySelector('.bot-schedule .bot-module-meta')?.textContent === '等待唤醒'")
    assert "下次唤醒" in p.eval(f"{PANEL}.querySelector('.bot-schedule-detail').textContent")
    p.eval(f"{PANEL}.querySelector('.bot-schedule').click()")
    p.wait_for("!!document.querySelector('.wake-panel') && !!document.querySelector('.wake-card')")
    assert "等待唤醒" in p.eval("document.querySelector('.wake-card').textContent")
    # paused in the original Scheduled tasks tab: returning to Bot shows the latest state
    p.eval("[...document.querySelector('.wake-panel').querySelectorAll('button')]"
           ".find(b => b.textContent === '暂停').click()")
    p.wait_for("document.querySelector('.wake-card')?.textContent.includes('已暂停')")
    p.eval("document.querySelector('.drawer-tabs [data-panel=bot]').click()")
    p.wait_for(f"{SWITCH}?.getAttribute('aria-checked') === 'true'")
    p.wait_for(f"{PANEL}.querySelector('.bot-schedule .bot-module-meta')?.textContent === '已暂停'")
    assert p.eval(f"!{PANEL}.querySelector('.bot-schedule-detail')")
    # Bot offers no management: one row, which is the jump to the original tab
    assert p.eval(f"[...{PANEL}.querySelectorAll('.bot-schedule button')].length") == 0
    assert p.eval(f"{PANEL}.querySelector('.bot-schedule').tagName") == "BUTTON"
    # toggling Bot off does not change or pause the plan, and the plain conversation keeps its own schedule
    revision = client.hub.scheduler.store.get(sid)["revision"]
    p.eval(f"{SWITCH}.click()")
    p.wait_for(f"{SWITCH}.getAttribute('aria-checked') === 'false'")
    assert client.hub.scheduler.store.get(sid)["revision"] == revision
    assert client.hub.scheduler.store.get(sid)["state"] == "paused"
    p.eval("document.querySelector('.drawer-tabs [data-panel=scheduler]').click()")
    p.wait_for("document.querySelector('.wake-card')?.textContent.includes('已暂停')")
    # a new plan from the original tab, without Bot, is visible to Bot after switching on again
    p.eval("[...document.querySelector('.wake-panel').querySelectorAll('button')]"
           ".find(b => b.textContent === '编辑').click()")
    p.wait_for("!!document.querySelector('.wake-form')")
    p.eval("document.querySelector('.wake-form').requestSubmit()")
    p.wait_for("document.querySelector('.wake-card')?.textContent.includes('等待唤醒')")
    p.eval("document.querySelector('.drawer-tabs [data-panel=bot]').click()")
    p.wait_for(f"{SWITCH}?.getAttribute('aria-checked') === 'false'")
    p.eval(f"{SWITCH}.click()")
    p.wait_for(f"{SWITCH}.getAttribute('aria-checked') === 'true'")
    p.wait_for(f"{PANEL}.querySelector('.bot-schedule .bot-module-meta')?.textContent === '等待唤醒'")
    assert not p.exceptions


def test_one_time_schedule_shows_completion_not_timestamp_label(client, chrome_page, model):
    p = chrome_page
    sid = web.create(client)
    web.start(p, client, sid)
    p.eval("freehandLanguage('zh')")
    model.script[:] = [[say('已唤醒')]]
    status, saved = client.request('/api/scheduler/save', {
        'session': sid, 'kind': 'delay', 'interval': 600, 'prompt': '单次提醒', 'confirm': 'conversation'})
    assert status == 200, saved
    p.eval("freehandPanels.openPanel('scheduler')")
    p.wait_for("!!document.querySelector('.wake-card')")
    click(p, '.wake-panel button[aria-label=立即唤醒]')
    p.wait_for("log.innerText.includes('已唤醒') && !view.state.busy")
    p.wait_for("!!document.querySelector('.wake-section') && !!document.querySelector('.wake-panel .ink')")
    review_screenshots(p, 'schedule-completed')
    assert p.eval("document.querySelector('.wake-card strong').innerText") == '已完成'
    assert p.eval("document.querySelector('.wake-section .wake-row > span').innerText") == '成功'
    assert len(model.requests) == 1 and not p.exceptions


def test_bot_schedule_unavailable_is_local_and_queue_is_not_running(client, chrome_page, monkeypatch):
    p = chrome_page
    sid = web.create(client)
    web.start(p, client, sid)
    p.eval("window.freehandLanguage('zh')")
    bot_tab(p)
    store = client.hub.scheduler.store
    label = f"{PANEL}.querySelector('.bot-schedule .bot-module-meta')?.textContent"

    def unavailable(sid):
        raise OSError("cannot read plan")

    monkeypatch.setattr(store, "summary", unavailable)
    p.eval(f"{SWITCH}.click()")
    p.wait_for(f"{label} === '暂不可用'")
    assert p.eval(f"{SWITCH}.getAttribute('aria-checked')") == "true"
    type_into(p, DUTY, "继续审查")
    wait_until(lambda: bot_panel.load(client.hub.controller(sid).dir)["duty"] == "继续审查")
    p.eval(f"{PANEL}.querySelector('.bot-schedule').click()")
    p.wait_for("!!document.querySelector('.wake-panel')")
    monkeypatch.setattr(store, "summary", lambda sid: {"state": "active", "active": "queued", "due": None})
    bot_tab(p)
    p.wait_for(f"{label} === '等待对话空闲'")
    assert not p.exceptions


def test_bot_tab_before_a_conversation_only_explains_and_creates_nothing(client, chrome_page):
    p = chrome_page
    p.navigate(server.address(client.httpd, client.hub))
    p.wait_for("Boolean(view.overview && view.overview.version)")
    p.eval("window.freehandLanguage('zh'); freehandWorkbench.open('bot')")
    p.wait_for(f"!!{PANEL}?.querySelector('.panel-empty')")
    assert "尚未开始对话" in p.eval(f"{PANEL}.querySelector('.panel-empty').textContent")
    assert p.eval("view.session") is None and not client.hub.controllers
    assert not p.exceptions


def test_bot_tab_stays_visible_when_the_drawer_is_narrow(client, chrome_page):
    p = chrome_page
    sid = web.create(client)
    web.start(p, client, sid)
    bot_tab(p)
    for width in (1360, 1100, 900, 760):
        p.set_viewport(width, 800)
        p.wait_for("(() => { const b = document.querySelector('.drawer-tabs [data-panel=bot]');"
                   " const r = b.getBoundingClientRect();"
                   " const t = document.querySelector('.drawer-tabs').getBoundingClientRect();"
                   " return r.width > 0 && b.checkVisibility() && r.left >= t.left - 0.5"
                   " && r.right <= t.right + 0.5 && r.bottom <= t.bottom + 0.5; })()")
    assert not p.exceptions
