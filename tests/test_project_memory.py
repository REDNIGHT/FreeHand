"""Project notes share user settings, not a session, checkout or source file."""
import json

from browser_ui import click, key, review_screenshots
from freehand import bot_panel, net_skills, session
from freehand.extensions import project_memory
from repl_driver import wait_until
import test_net_skills as net
from test_web_project_panel import select
import test_web_workbench as web
from test_workbench import create, get, post

client = web.client
chrome_page = web.chrome_page
model = net.model
github = net.github


def test_memory_is_global_config_scoped_to_a_listed_project(client, tmp_path):
    folder = str(client.hub.cwd)
    before = session.read_settings()
    assert get(client, 'project-info', folder=folder)[1]['memory'] == {
        'enabled': False, 'memory': '', 'memoryPromptMax': 2000}
    assert post(client, 'project-memory', folder=str(tmp_path), action='memory', text='outside')[0] == 404
    assert post(client, 'project-memory', folder=folder, action='set-enabled', enabled='yes')[0] == 400
    assert post(client, 'project-memory', folder=folder, action='memory', text='Notes')[0] == 200
    assert post(client, 'project-memory', folder=folder, action='set-enabled', enabled=True)[0] == 200
    assert session.read_settings() == dict(before, project_memory={folder: {'enabled': True, 'memory': 'Notes'}})
    assert not (client.hub.cwd / 'AGENTS.md').exists()
    assert 'project_memory' not in session.new_config(client.hub.cwd, interactive=True)


def test_project_memory_turns_and_references(client, model, github, isolated_home, tmp_path):
    root = client.hub.cwd
    folder = str(root)
    c = client.hub.controller(create(client))
    lib, = net_skills.manage(dict(action='add', url=net.URL))['libraries']
    skill = root / '.agents/skills/local/SKILL.md'
    skill.parent.mkdir(parents=True)
    skill.write_text('---\nname: local\ndescription: Check work\n---\nHidden body')
    manual = isolated_home / 'skills/manual/SKILL.md'
    manual.parent.mkdir(parents=True)
    manual.write_text('---\nname: manual\ndisable-model-invocation: true\n---\nManual')
    commands = isolated_home / 'commands'
    commands.mkdir(exist_ok=True)
    (commands / 'custom.md').write_text('---\ndescription: Custom\n---\nHidden template')
    memory = ('Project only </project_memory> /local /review。 /custom /manual //web-design， //net-review '
              '`/docs` /review https://web-design /local/file')
    project_memory.save(folder, dict(action='memory', text=memory))
    assert not project_memory.prompt_suffix(c)
    project_memory.save(folder, dict(action='set-enabled', enabled=True))
    (c.dir / bot_panel.FILE).write_text(json.dumps(dict(enabled=True, memory='Bot only')))
    original = c.agent.prompt
    assert c.turn('Check notes', [])
    c._wait_snapshot()
    prompt = model.requests[-1]['instructions']
    assert 'Bot only' in prompt and prompt.count('</project_memory>') == 1
    assert 'Hidden body' not in prompt and 'Hidden template' not in prompt
    assert c.agent.prompt == original and 'Project only' not in json.dumps(model.requests[-1]['input'])
    assert 'Project only' not in (c.agent.h / 'transcript.json').read_text()
    data = json.loads(prompt.split('\n</project_memory>')[0].splitlines()[-1])
    assert data['memory'] == memory
    assert [s['name'] for s in data['references']] == ['/local', '/review', '/custom', '//web-design']
    assert all(s['description'] and s['path'] for s in data['references'])
    other = tmp_path / 'second'
    other.mkdir()
    checkout = session.create(other, web=True, interactive=True, worktree={'project': folder, 'branch': 'topic'})
    assert 'Project only' in project_memory.prompt_suffix(client.hub.controller(checkout.name))
    for sid in (session.create(other, web=True, interactive=True).name, create(client, no_project=True)):
        assert not project_memory.prompt_suffix(client.hub.controller(sid))
    net_skills.manage(dict(action='activate', id=lib['id'], enabled=False))
    c.agent.cfg['project_instructions'] = False
    assert c.turn('Again', [])
    c._wait_snapshot()
    second = model.requests[-1]['instructions']
    refs = json.loads(second.split('\n</project_memory>')[0].splitlines()[-1])['references']
    assert {s['name'] for s in refs} == {'/custom', '/review'}
    project_memory.save(folder, dict(action='memory', text='好' * 2000))
    assert '好' * 2000 in project_memory.prompt_suffix(c)
    project_memory.save(folder, dict(action='memory', text='好' * 2001))
    assert not project_memory.prompt_suffix(c) and len(project_memory.read(folder)['memory']) == 2001
    project_memory.save(folder, dict(action='memory', text='New notes'))
    project_memory.save(folder, dict(action='set-enabled', enabled=False))
    assert not project_memory.prompt_suffix(c) and project_memory.read(folder)['memory'] == 'New notes'


def test_project_editor_and_completion(client, chrome_page, github, isolated_home):
    net_skills.manage(dict(action='add', url=net.URL))
    local = isolated_home / 'skills/ego-browser/SKILL.md'
    local.parent.mkdir(parents=True)
    local.write_text('---\nname: ego-browser\ndescription: Browser testing\n---\nTest')
    p = chrome_page
    folder = str(client.hub.cwd)
    sid = create(client)
    web.start(p, client, sid)
    p.eval("setInput('unfinished'); keepDraft()")
    select(p)
    toggle = '.project-memory .bot-switch'
    area = '#bot-project-memory'
    options = "[...document.querySelectorAll('.bot-suggestions:not([hidden]) .k')].map(n => n.textContent)"
    assert not p.eval("$('bot-project-memory').checkVisibility()")
    click(p, toggle)
    p.wait_for("$('bot-project-memory').checkVisibility()")
    placeholder = "$('bot-project-memory').matches(':placeholder-shown')"
    assert p.eval(placeholder) and p.eval("$('bot-project-memory').placeholder") == '输入 / 引用命令和技能，// 引用网络技能'
    assert '输入 /' not in p.eval("document.querySelector('.project-memory').innerText")
    review_screenshots(p, 'project-memory-empty')
    click(p, area)

    def enter(text):
        p.call('Input.insertText', {'text': text})

    enter('本项目使用原生 JavaScript，界面文案使用中文。\n界面验收使用 /ego')
    p.wait_for(f"{options}.includes('/ego-browser')")
    local.write_text('---\nname: ego-browser\ndescription: 新版浏览器检查\n---\nTest', encoding='utf-8')
    click(p, '.project-memory .command-refresh')
    p.wait_for("$('bot-option-ego-browser').textContent.includes('新版浏览器检查')")
    assert p.eval(f"document.activeElement === $('bot-project-memory') && drafts['{sid}'] === 'unfinished'")
    review_screenshots(p, 'refresh-project-memory')
    assert not p.eval(placeholder)
    assert p.eval("$('project-memory-options').getBoundingClientRect().bottom <= "
                  "$('bot-project-memory').getBoundingClientRect().top")
    key(p, 'Tab')
    enter('\n完成后用 /rev')
    p.wait_for(f"{options}.includes('/review')")
    key(p, 'Enter')
    enter('\n设计时参考 //')
    p.wait_for(f"{options}.includes('//web-design')")
    assert p.eval(options) == ['//web-design']
    review_screenshots(p, 'project-memory-network')
    key(p, 'Enter')
    memory = p.eval("$('bot-project-memory').value")
    assert '/review ' in memory and '/ego-browser ' in memory and memory.endswith('//web-design ')
    wait_until(lambda: project_memory.read(folder)['memory'] == memory)
    review_screenshots(p, 'project-memory')
    enter('文' * 2001)
    p.wait_for("!!document.querySelector('.project-memory .bot-error:not(:empty)')")
    click(p, toggle)
    p.wait_for("!$('bot-project-memory').checkVisibility()")
    assert len(project_memory.read(folder)['memory']) > 2000
    click(p, '.project-panel .project-memory .bot-switch')
    p.wait_for("$('bot-project-memory').checkVisibility()")
    p.eval("$('bot-project-memory').select()")
    p.call('Input.dispatchKeyEvent', {'type': 'keyDown', 'key': 'Backspace', 'windowsVirtualKeyCode': 8})
    assert p.eval("$('bot-project-memory').value === ''") and p.eval(placeholder)
    enter('新内容')
    click(p, toggle)
    p.wait_for("!$('bot-project-memory').checkVisibility()")
    assert project_memory.read(folder)['memory'] == '新内容'
    click(p, toggle)
    p.wait_for("$('bot-project-memory').checkVisibility()")
    p.eval("$('bot-project-memory').select()")
    enter('立即刷新')
    click(p, '#drawer-tools .refresh')
    p.wait_for("$('bot-project-memory')?.value === '立即刷新'")
    assert project_memory.read(folder)['memory'] == '立即刷新'
    assert client.hub.controller(sid).agent.meta['model_calls'] == 0 and not p.exceptions


def test_reset_notification_serializes_with_memory_save(client, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor, wait
    import threading

    project = str(client.hub.cwd)
    session.save_setting('notify', 'system')
    saving, resume = threading.Event(), threading.Event()
    write = session.write_settings

    def delayed(data):
        if 'notify' not in data and not saving.is_set():
            saving.set()
            assert resume.wait(10)
        write(data)

    monkeypatch.setattr(session, 'write_settings', delayed)
    with ThreadPoolExecutor(2) as pool:
        reset = pool.submit(client.request, '/api/settings', {'key': 'notify', 'value': None})
        assert saving.wait(5)
        update = pool.submit(post, client, 'project-memory', folder=project, action='memory', text='latest')
        # Only the unprotected reset lets another writer commit before its own stale configuration.
        wait([update], timeout=0.5)
        resume.set()
        assert reset.result()[0] == update.result()[0] == 200
    assert project_memory.read(project)['memory'] == 'latest'
    assert 'notify' not in session.read_settings()
