"""Shared memory follows the flow ID, not the current checkout or selected chat."""
import json
from pathlib import Path

from browser_ui import click, key, review_screenshots
from freehand import bot_panel, conversation_tree, net_skills, session
from freehand.extensions import flow_memory, project_memory
from repl_driver import wait_until
import test_net_skills as net
import test_workflow as workflow
from test_web_workflow import chrome_page as browser, show
from test_workbench import create

board = workflow.board
chrome_page = browser
github = net.github


def memory(board, action='get', status=200, **data):
    request = dict(path=board.path, flow=board.flow, action=action) | data
    code, result = board.client.request(board.url + '/memory', request)
    assert code == status, result
    return result


def test_memory_stays_with_the_flow_not_the_checkout(board, tmp_path):
    sid = board.create()
    empty = {'enabled': False, 'memory': '', 'memoryPromptMax': 2000}
    assert memory(board) == empty
    memory(board, 'set-enabled', enabled='yes', status=400)
    memory(board, 'memory', text='保留队首顺序')
    memory(board, 'set-enabled', enabled=True)
    assert '保留队首顺序' not in str(board.flows())
    tree = conversation_tree.layout()
    conversation_tree.layout(node=dict(action='rename', project=board.path, id=board.flow,
                                       title='改名', revision=tree.revision))
    board.client.hub.flag(sid, 'archived', True)
    board.post('switch', **workflow.switch_target(board, tmp_path / 'next'))
    board.client.hub.flag(sid, 'archived', False)
    assert memory(board) == dict(empty, enabled=True, memory='保留队首顺序')
    c = board.client.hub.controller(sid)
    c.send('恢复对话')
    wait_until(lambda: not c.busy)
    assert '保留队首顺序' in board.fake.requests[-1]['instructions']
    previous = board.flow
    source, = [w for w in board.post('options')['worktrees'] if w['path'] == str(c.cwd)]
    board.post('delete')
    assert not flow_memory.path(previous).exists()
    board.flow = board.post('add', source=source['path'], identity=source['identity'], node=source['node'])['id']
    assert board.flow != previous and memory(board) == empty
    memory(board, 'memory', flow=previous, text='late edit', status=409)
    c.send('普通对话')
    wait_until(lambda: not c.busy)
    assert '<flow_memory>' not in board.fake.requests[-1]['instructions']


def test_manual_only_skill_does_not_redirect_memory_to_packaged_command(board, isolated_home):
    hub = board.client.hub
    sid = board.create()
    board.post('pin', id=sid)
    c = hub.controller(sid)
    text = 'Use /commit'
    project_memory.save(board.path, dict(action='memory', text=text))
    project_memory.save(board.path, dict(action='set-enabled', enabled=True))
    memory(board, 'memory', text=text)
    memory(board, 'set-enabled', enabled=True)
    session._atomic_write_json(c.dir / bot_panel.FILE, dict(enabled=True, memory=text))
    skill = c.cwd / '.agents/skills/check/SKILL.md'
    skill.parent.mkdir(parents=True)

    def check(kind, path):
        matches = [item['kind'] for item in memory(board, 'references', prefix='/')['items']
                   if item['name'] == 'commit']
        assert matches == ([kind] if kind else [])
        assert c.turn('Check notes', [])
        c._wait_snapshot()
        prompt = board.fake.requests[-1]['instructions']
        for tag in ('project_memory', 'flow_memory', 'bot'):
            payload = json.loads(prompt.split(f'\n</{tag}>')[0].splitlines()[-1])
            assert payload['memory'] == text
            refs = [(r['kind'], r['path']) for r in payload.get('references', [])]
            assert refs == ([(kind, str(path))] if kind else [])

    for disabled in (False, True, False):
        skill.write_text(f'---\nname: commit\ndisable-model-invocation: {disabled}\n---\n')
        assert str(skill) in hub.expand(c, '/commit')
        check(None if disabled else 'skill', skill)
    command = isolated_home / 'commands/commit.md'
    command.parent.mkdir(exist_ok=True)
    command.write_text('Use my command')
    check('file', command)
    command.unlink()
    skill.unlink()
    check('builtin', Path(session.__file__).parent / 'commands/commit.md')


def test_flow_memory_scope_order_and_live_turns(board, github):
    net_skills.manage(dict(action='add', url=net.URL))
    hub = board.client.hub
    manager = board.create()
    board.post('pin', id=manager)
    c = hub.controller(manager)
    project_memory.save(board.path, dict(action='memory', text='项目约定'))
    project_memory.save(board.path, dict(action='set-enabled', enabled=True))
    session._atomic_write_json(c.dir / bot_panel.FILE, dict(enabled=True, memory='对话偏好'))
    text = '流约定 </flow_memory> /review //web-design `/docs` /review //net-review'
    memory(board, 'memory', text=text)

    def ask(sid):
        target = hub.controller(sid)
        target.send('检查当前约定')
        wait_until(lambda: not target.busy)
        assert '<flow_memory>' not in target.agent.prompt
        request = board.fake.requests[-1]
        assert '流约定' not in str(request['input'])
        return request['instructions']

    assert '<flow_memory>' not in ask(manager)
    memory(board, 'set-enabled', enabled=True)
    prompt = ask(manager)
    assert prompt.index('<project_memory>') < prompt.index('<flow_memory>') < prompt.index('<bot>')
    assert prompt.count('</flow_memory>') == 1 and '置顶管理对话' in prompt
    data = json.loads(prompt.split('\n</flow_memory>')[0].splitlines()[-1])
    assert data['memory'] == text and [r['name'] for r in data['references']] == ['/review', '//web-design']
    assert 'Private text' not in prompt and '流约定' not in (c.dir / 'transcript.json').read_text(encoding='utf-8')
    other = board.post('add', directory='docs', branch='docs', **board.source)['id']
    for sid in (board.post('create', flow=other)['id'], create(board.client)):
        prompt = ask(sid)
        assert '项目约定' in prompt and '<flow_memory>' not in prompt
    task = board.create()
    assert '流约定' in ask(task)
    board.queue(task)
    memory(board, 'memory', text='新' * 2000)
    board.post('start')
    wait_until(lambda: not board.state()['active'])
    assert board.task(task)['stage'] == 'done' and '新' * 2000 in board.fake.requests[-1]['instructions']
    memory(board, 'memory', text='新' * 2001)
    assert '<flow_memory>' not in ask(task) and len(memory(board)['memory']) == 2001
    memory(board, 'memory', text='新约定')
    memory(board, 'set-enabled', enabled=False)
    assert '<flow_memory>' not in ask(manager) and memory(board)['memory'] == '新约定'


def test_flow_memory_cannot_overwrite_invalid_data_or_access_another_project(board, tmp_path):
    other = tmp_path / 'other'
    other.mkdir()
    board.client.hub.list_project(other, True)
    memory(board, 'memory', path=str(other), text='invalid', status=409)
    memory(board, 'memory', text='note')
    file = flow_memory.path(board.flow)
    for raw in ('{', '{"enabled":1,"memory":"note"}'):
        file.write_text(raw, encoding='utf-8')
        memory(board, status=409)
        memory(board, 'memory', text='replacement', status=409)
        assert file.read_text(encoding='utf-8') == raw


def test_flow_editor_uses_selected_checkout_and_survives_board_updates(board, chrome_page, github):
    net_skills.manage(dict(action='add', url=net.URL))
    page = chrome_page
    side = board.post('add', directory='搜索', branch='feature/search', **board.source)['id']
    root = Path(board.flows()[1]['worktree'])
    skill = root / '.agents/skills/search-check/SKILL.md'
    skill.parent.mkdir(parents=True)
    skill.write_text('---\nname: search-check\ndescription: Search checks\n---\nContent', encoding='utf-8')
    for title, stage in [('流管理', 'pin'), ('关键词高亮', 'prep'), ('优化搜索排序', 'queued'), ('搜索框样式', 'done')]:
        sid = board.post('create', flow=side)['id']
        session.set_title(board.client.hub.controller(sid).dir, title)
        if stage == 'pin':
            board.post('pin', flow=side, id=sid)
        elif stage != 'prep':
            board.post('move', flow=side, id=sid, stage=stage)
    current = show(board, page)
    page.eval("setInput('保留聊天草稿')")
    toggle = '.wf-info .flow-memory .bot-switch'
    area = "$('bot-flow-memory')"

    def select(fid):
        click(page, f'.wf-lane[data-flow="{fid}"]')
        page.wait_for(f"document.querySelector('.flow-memory .bot-editor')?.dataset.owner === '{fid}'")

    def enter(text):
        page.call('Input.insertText', {'text': text})

    select(side)
    assert page.eval(f"!{area}.checkVisibility() && document.querySelector('{toggle}').ariaLabel === '流记忆'")
    click(page, toggle)
    page.wait_for(f'{area}.checkVisibility()')
    click(page, '#bot-flow-memory')
    enter('本流负责搜索体验。\n验证时使用 /search-ch')
    page.wait_for("!!document.querySelector('#flow-memory-options:not([hidden]) #bot-option-search-check')")
    skill.write_text('---\nname: search-check\ndescription: 流工作树搜索检查\n---\nContent', encoding='utf-8')
    click(page, '.flow-memory .command-refresh')
    page.wait_for("$('bot-option-search-check').textContent.includes('流工作树搜索检查')")
    assert page.eval(f"document.activeElement === {area} && {area}.value.endsWith('/search-ch')")
    review_screenshots(page, 'refresh-flow-memory')
    key(page, 'Enter')
    enter('检查空结果与键盘操作。\n设计时参考 //web-')
    page.wait_for("!!document.querySelector('#flow-memory-options:not([hidden]) #bot-option-web-design')")
    key(page, 'Tab')
    text = page.eval(f'{area}.value')
    assert '/search-check ' in text and text.endswith('//web-design ')
    wait_until(lambda: flow_memory.read(side)['memory'] == text)
    page.eval(f"window.editedMemory = {area}; window.oldHeading = document.querySelector('.wf-info h2');"
              "document.querySelector('#workflow [aria-label=刷新流]').click()")
    page.wait_for("!window.oldHeading.isConnected")
    assert page.eval("window.editedMemory.isConnected && document.activeElement === window.editedMemory")
    review_screenshots(page, 'flow-memory')
    enter('好' * 2001)
    page.wait_for("!!document.querySelector('.flow-memory .bot-error:not(:empty)')")
    click(page, toggle)
    page.wait_for(f'!{area}.checkVisibility()')
    assert flow_memory.read(side) == dict(enabled=False, memory=text + '好' * 2001)
    click(page, toggle)
    page.wait_for(f'{area}.checkVisibility()')
    page.eval(f'{area}.select()')
    enter('仅在搜索流生效')
    select(board.flow)
    assert page.eval(f"!{area}.checkVisibility() && !{area}.value")
    select(side)
    assert page.eval(f"{area}.value === '仅在搜索流生效' && $('input').value === '保留聊天草稿'")
    assert page.eval('view.session') == current
    click(page, '#tree-view')
    node = f'.tree-empty[data-sid="{side}"] .name'
    page.wait_for(f"!!document.querySelector('{node}')")
    click(page, node)
    page.wait_for(f"view.projectView?.nodeId === '{side}' && {area}?.value === '仅在搜索流生效'")
    assert not page.exceptions and not board.fake.requests
