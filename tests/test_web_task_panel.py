"""The task tab loads files only on demand; task actions keep unsaved input and run only after confirmation."""

import json
import threading

from browser_ui import review_screenshots
from fakes import FakeResponses, call, say
from freehand import control, session, task_panel
from test_task_panel import update_command
from test_workspace_context import model as responses
import test_web_workbench as web
import test_workbench as wb

client = web.client
chrome_page = web.chrome_page
model = responses


def open_task_panel(p, sid, client):
    web.start(p, client, sid)
    p.eval('window.freehandLanguage("zh")')
    p.eval('document.querySelector("[data-panel=taskPanel]").click()')
    p.wait_for("!!document.querySelector('[data-section=taskPanel] .tp-refresh')")
    p.eval("window.tp=document.querySelector('[data-section=taskPanel]');window.qp=s=>tp.querySelector(s);"
           "window.taskBodies=[];window.origFetch=window.fetch;window.fetch=(url,init)=>{"
           "if(String(url).endsWith('/task-panel'))taskBodies.push(JSON.parse(init.body));"
           "return origFetch(url,init)};void 0")


def test_task_location_uses_server_path_style(client, chrome_page):
    p = chrome_page
    open_task_panel(p, web.create(client), client)
    p.eval("""window.fetch = (url, init) => String(url).endsWith('/task-panel')
        ? Promise.resolve(Response.json({cwd: view.state.cwd, directories: []})) : origFetch(url, init);
        window.taskLocation = async cwd => {
          view.state.cwd = cwd;
          await freehandTaskPanel.open(tp, view.session);
          return qp('.tp-location').title;
        }; void 0""")
    for cwd, sep in [(r'C:\中文 项目', '\\'), ('/tmp/demo', '/')]:
        assert p.eval(f'taskLocation({json.dumps(cwd)})').splitlines()[-1] == f'{cwd}{sep}.tasks{sep}'


def test_task_panel_manual_only_and_child_confirmation(client, chrome_page, tmp_path):
    p = chrome_page
    fake = FakeResponses([[say('{"tasks":[{"title":"New item"}]}')],
                          lambda _: [call('bash', 1, command=update)], [say('已记录进度 60%。')]])
    try:
        session.save_setting('api_base', fake.url)
        sid = web.create(client)
        board = task_panel.Board(client.hub.cwd / '.tasks')
        board.add([{'title': 'Earlier'}, {'title': 'Done', 'status': 'completed'}])
        key = board.items[0]['id']
        update = update_command(key, status='in_progress', progress=60)
        open_task_panel(p, sid, client)
        assert p.eval("qp('.tp-location').textContent") == '.tasks/'
        assert p.eval("qp('.tp-folders input').previousElementSibling.textContent") == '任务目录'
        assert p.eval("qp('.tp-folders input').getAttribute('aria-label')") == '任务目录'
        assert '请先选择任务目录' in p.eval("qp('.tp-send').title")
        assert p.eval("qp('input').value") == '' and p.eval("qp('.tp-send').disabled")
        (client.hub.cwd / 'plan').mkdir()
        p.eval("qp('input').value='plan';qp('.tp-folders .tp-row:last-child button').click()")
        p.wait_for("!qp('.tp-send').disabled && qp('input').title==='plan'")
        assert '新建' not in p.eval("tp.textContent")
        assert p.eval("taskBodies.map(b => b.action)") == ['bind']
        p.eval("qp('.tp-refresh').click()")
        p.wait_for("qp('.tp-archive summary')?.textContent.includes('(1)')")
        assert p.eval("taskBodies.map(b => b.action)") == ['bind', 'refresh']
        p.eval("qp('.tp-archive summary').click()")
        p.wait_for("!!qp('.tp-archive .tp-card')")
        p.eval("qp('.tp-archive summary').click()")
        p.wait_for("!qp('.tp-archive .tp-card')")
        p.eval("qp('.tp-card .btn').click(); qp('textarea:last-of-type').value='description';"
               "qp('.tp-edit select').value='paused';qp('form.tp-edit').requestSubmit()")
        p.wait_for("qp('.tp-state')?.textContent==='已暂停'")
        p.eval("qp('.tp-send').click()")
        p.wait_for("!view.state.busy && $('log').textContent.includes('New item')")
        assert p.eval("tp.querySelectorAll('.tp-card').length") == 1
        p.eval("qp('.tp-refresh').click()")
        p.wait_for("tp.querySelectorAll('.tp-card').length===2")
        assert [b['action'] for b in p.eval('taskBodies')] == ['bind', 'refresh', 'completed', 'edit', 'discover',
                                                               'refresh']
        p.eval(f"qp('[data-task={key}] .tp-run').click()")
        p.wait_for("$('dialog').open && !!document.querySelector('.tp-child input')")
        assert not p.eval("document.querySelector('.tp-child input').checked")
        assert p.eval("freehandLanguage('zh'); $('dialog').querySelector('p').textContent") == 'Earlier'
        review_screenshots(p, 'task-title-confirm')
        assert key not in p.eval("$('dialog').textContent")
        p.eval("document.querySelector('.tp-child input').click(); $('dialog').querySelector('.row button').click()")
        p.wait_for(f"!$('dialog').open && !qp('[data-task={key}] .tp-run').disabled")
        assert len(session.all_sessions()) == 1 and not any(b['action'] == 'execute' for b in p.eval('taskBodies'))
        p.eval(f"qp('[data-task={key}] .tp-run').click()")
        p.wait_for("$('dialog').open")
        assert not p.eval("document.querySelector('.tp-child input').checked")
        assert key not in p.eval("$('dialog').textContent")
        p.eval("document.querySelector('.tp-child input').click(); $('dialog').querySelector('.ink').click()")
        p.wait_for(f"view.session && view.session !== '{sid}' && !view.state.busy "
                   "&& $('log').textContent.includes('已记录进度 60%')")
        assert task_panel.Board(board.root).active[key]['progress'] == 60
        assert not p.exceptions
    finally:
        fake.close()


def test_task_send_buttons_follow_input_mode_while_open(client, chrome_page, model):
    from test_web_read_only import existing_session

    p = chrome_page
    sid = existing_session(client)
    task_panel.Board(client.hub.cwd / '.tasks').add([{'title': 'Check'}])
    open_task_panel(p, sid, client)
    p.eval("qp('input').value='docs'; qp('.tp-folders .tp-row:last-child button').click()")
    p.wait_for("!qp('.tp-send').disabled")
    p.eval("qp('.tp-refresh').click()")
    p.wait_for("!!qp('.tp-run')")
    p.eval("chooseInputMode(view.session, 'input_locked')")
    assert p.eval("qp('.tp-run').disabled && qp('.tp-send').disabled && !qp('.tp-card .btn').disabled")
    assert p.eval("!$('input').disabled && !qp('.tp-refresh').disabled")
    p.eval("chooseInputMode(view.session, 'read_only')")
    assert p.eval("!qp('.tp-run').disabled && !qp('.tp-send').disabled")
    assert not model.requests and not p.exceptions


def test_child_opened_before_first_journal_entry(client, chrome_page, monkeypatch, model):
    page = chrome_page
    ready = threading.Event()
    turn = control.Controller.turn

    def wait_for_open(*args):
        ready.wait(10)
        return turn(*args)

    monkeypatch.setattr(control.Controller, 'turn', wait_for_open)
    model.script[:] = [[say('已回复任务')]]
    sid = web.create(client)
    task_panel.Board(client.hub.cwd / '.tasks').add([{'title': '检查任务', 'status': 'blocked'}])
    open_task_panel(page, sid, client)
    page.eval("qp('.tp-refresh').click()")
    page.wait_for("!!qp('.tp-run')")
    page.eval("qp('.tp-run').click()")
    page.wait_for("!!document.querySelector('.tp-child input')")
    page.eval("document.querySelector('.tp-child input').click(); $('dialog').querySelector('.ink').click()")
    try:
        page.wait_for(f"view.session !== '{sid}' && view.state?.busy && view.stream?.readyState === 1")
    finally:
        ready.set()
    page.wait_for("!view.state.busy && log.innerText.includes('已回复任务')")
    review_screenshots(page, 'task-child')
    assert page.eval("[...log.querySelectorAll('.you')].map(n => n.innerText.includes('检查任务'))") == [True]
    assert page.eval("document.querySelectorAll('.timeline-mark').length === 1 && !log.querySelector('.turn.live')")
    assert len(model.requests) == 1 and not page.exceptions


def test_git_versioned_tasks_switch_clears_list_until_refresh(client, chrome_page, tmp_path):
    p = chrome_page
    source = client.hub.cwd
    target = tmp_path / 'feature'
    wb.git(source, 'init', '-b', 'main')
    board = task_panel.Board(source / '.tasks')
    board.add([{'title': 'Shared task'}])
    key = board.items[0]['id']
    wb.git(source, 'add', '.tasks')
    wb.git(source, 'commit', '-m', 'initial')
    wb.git(source, 'worktree', 'add', '-b', 'feature', str(target))
    task_panel.update_task(target / '.tasks', key, {'title': 'Feature task'},
                           expected=task_panel.digest(board.items[0]))
    (target / 'code').write_text('v2')
    wb.git(target, 'add', '.')
    wb.git(target, 'commit', '-m', 'code and task')
    sid = web.create(client)
    open_task_panel(p, sid, client)
    p.eval("document.querySelector('.tp-refresh').click()")
    p.wait_for("document.querySelector('.tp-card strong')?.textContent === 'Shared task'")
    # A response already on the wire cannot repaint the panel after switching checkout.
    p.eval("window.fetch=async (...args)=>{const r=await origFetch(...args);"
           "if(String(args[0]).endsWith('/task-panel') && JSON.parse(args[1].body).action==='refresh')"
           "await new Promise(resolve=>window.releaseRefresh=resolve);return r};qp('.tp-refresh').click()")
    p.wait_for("!!window.releaseRefresh")
    code, response = wb.post(client, 'switch-worktree', sid, branch='feature', path=str(target),
                             **{'from': str(source)})
    assert code == 200, response
    p.eval(f"setState({json.dumps(response['state'])})")
    p.wait_for("document.querySelector('.tp-location')?.title.includes('feature')")
    assert not p.eval("!!document.querySelector('[data-section=taskPanel] .tp-card')")
    p.eval("window.fetch=origFetch;document.querySelector('[data-section=taskPanel] .tp-refresh').click()")
    p.wait_for("document.querySelector('.tp-card strong')?.textContent === 'Feature task'")
    p.eval("releaseRefresh();void 0")
    p.wait_for("!document.querySelector('[data-section=taskPanel]').inert")
    assert p.eval("document.querySelector('.tp-card strong').textContent") == 'Feature task'
    assert task_panel.Board(source / '.tasks').active[key]['title'] == 'Shared task'
    assert not p.exceptions


def test_unsaved_edit_survives_filter_and_requires_confirmation(client, chrome_page, tmp_path):
    p = chrome_page
    sid = web.create(client)
    board = task_panel.Board(client.hub.cwd / '.tasks')
    first = board.add([{'title': 'Alpha'}, {'title': 'Beta', 'status': 'pending_review'}])[0]
    open_task_panel(p, sid, client)
    p.eval("qp('.tp-refresh').click()")
    p.wait_for("tp.querySelectorAll('.tp-card').length===2")
    p.eval(f"qp('.tp-card[data-task={first['id']}] .btn').click()")
    p.wait_for("!!tp.querySelector('[data-task] form.tp-edit')")
    p.eval("tp.querySelector('form.tp-edit input').value='Unsaved title';"
           "tp.querySelector('form.tp-edit input').dispatchEvent(new Event('input'))")
    # Search and sort repaint the list while the open editor keeps its unsaved text.
    p.eval("qp('input[type=search]').value='Beta'; qp('input[type=search]').dispatchEvent(new Event('input'))")
    assert p.eval("tp.querySelector('form.tp-edit input')?.value") == 'Unsaved title'
    p.eval("qp('input[type=search]').value=''; qp('input[type=search]').dispatchEvent(new Event('input'))")
    # Refresh asks before discarding; cancelling keeps the edit and does not send refresh.
    before = p.eval("taskBodies.filter(b => b.action === 'refresh').length")
    p.eval("qp('.tp-refresh').click()")
    p.wait_for("$('dialog').open")
    assert '未保存' in p.eval("$('dialog').textContent")
    p.eval("$('dialog').querySelectorAll('.row button')[0].click()")
    p.wait_for("!$('dialog').open")
    assert p.eval("tp.querySelector('form.tp-edit input')?.value") == 'Unsaved title'
    assert p.eval("taskBodies.filter(b => b.action === 'refresh').length") == before
    # Switching panel tab asks too and stays on the task panel when cancelled.
    p.eval("document.querySelector('.drawer-tabs [data-panel=files]').click()")
    p.wait_for("$('dialog').open")
    p.eval("$('dialog').querySelectorAll('.row button')[0].click()")
    p.wait_for("!$('dialog').open")
    assert p.eval("tp.querySelector('form.tp-edit input')?.value") == 'Unsaved title'
    # Closing the drawer asks too.
    p.eval("$('drawer-close').click()")
    p.wait_for("$('dialog').open")
    p.eval("$('dialog').querySelectorAll('.row button')[0].click()")
    p.wait_for("!$('dialog').open")
    assert p.eval("tp.querySelector('form.tp-edit input')?.value") == 'Unsaved title'
    # Cancel button of the editor closes without saving, no prompt needed.
    p.eval("tp.querySelector('form.tp-edit .tp-row .btn').click()")
    p.wait_for("!tp.querySelector('form.tp-edit')")
    assert task_panel.Board(board.root).active[first['id']]['title'] == 'Alpha'
    assert not p.exceptions


def test_sources_preserve_edit_and_creation_time_sort(client, chrome_page):
    p = chrome_page
    sid = web.create(client)
    root = client.hub.cwd / '.tasks'
    board = task_panel.Board(root)
    first, second = board.add([{'title': 'Earlier', 'priority': 'P0'}, {'title': 'Later', 'priority': 'P1'}])
    for item, created, updated in ((first, '2025', '2027'), (second, '2026', '2026')):
        item.update(created_at=created + '-01-23T10:30:00Z', updated_at=updated + '-02-23T10:30:00Z')
        (root / 'active' / board.names[item['id']]).write_text(json.dumps(item))
    open_task_panel(p, sid, client)
    p.eval("qp('.tp-refresh').click()")
    p.wait_for("!!qp('.tp-time')")
    assert first['id'] not in p.eval('tp.textContent') and '新建' not in p.eval('tp.textContent')
    assert p.eval("qp('.tp-time').textContent.startsWith('02-')")
    assert '2025' in p.eval("qp('.tp-time').title") and '2027' in p.eval("qp('.tp-time').title")
    assert p.eval("[...qp('select[aria-label=排序]').options].map(o=>o.text)") == ['优先级', '创建时间', '最近更新', '高价值低难度']
    p.eval("qp('.tp-card button').click();qp('form input').value='draft';"
           "qp('input').value=' docs;待办；docs; ';qp('input').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter'}))")
    p.wait_for("qp('input').value==='docs;待办' && !qp('input').disabled")
    p.eval("window.sortBy=v=>{const s=qp('select[aria-label=排序]');s.value=v;s.dispatchEvent(new Event('change'))};"
           "sortBy('created')")
    assert p.eval("qp('.tp-card strong').textContent") == 'Later'
    assert p.eval("qp('.tp-time').textContent.startsWith('01-')")
    p.eval("sortBy('time')")
    p.eval("freehandLanguage('zh')")
    assert p.eval("qp('.tp-card strong').textContent") == 'Earlier'
    assert p.eval("qp('.tp-card strong').title") == 'Earlier'
    review_screenshots(p, 'task-title-list')
    assert p.eval("qp('form input').value") == 'draft'
    p.eval("qp('input').value='';qp('input').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter'}))")
    p.wait_for("qp('.tp-send').disabled && !qp('input').disabled")
    assert p.eval("taskBodies.map(b=>b.action)") == ['refresh', 'bind', 'bind']
    assert p.eval("qp('form input').value") == 'draft'
    assert not p.exceptions


def test_status_actions_completion_rate_and_archive_order(client, chrome_page, tmp_path):
    p = chrome_page
    sid = web.create(client)
    root = client.hub.cwd / '.tasks'
    board = task_panel.Board(root)
    board.add([{'title': 'Cancel me', 'status': 'cancelled'},
               {'title': 'Blocked', 'status': 'blocked'},
               {'title': 'Need input', 'status': 'pending_confirmation'},
               {'title': 'Review', 'status': 'pending_review'}])
    by_title = {t['title']: t['id'] for t in board.items}
    (root / 'completed').mkdir(exist_ok=True)
    (root / 'completed' / 'Old done-00000000.json').write_text(json.dumps(
        {'id': 'T-000000000101', 'title': 'Old done', 'status': 'completed',
         'completed_at': '2025-01-01T00:00:00+00:00', 'updated_at': '2025-01-01T00:00:00+00:00'}))
    (root / 'completed' / 'New done-00000000.json').write_text(json.dumps(
        {'id': 'T-000000000102', 'title': 'New done', 'status': 'completed',
         'completed_at': '2026-01-01T00:00:00+00:00', 'updated_at': '2026-01-01T00:00:00+00:00'}))
    open_task_panel(p, sid, client)
    p.eval("qp('.tp-refresh').click()")
    p.wait_for("tp.querySelectorAll('.tp-list:not(.tp-archive .tp-list) > .tp-card').length===4")
    # Completion rate counts archived done plus active non-cancelled tasks: 2 of 5.
    assert p.eval("qp('strong').textContent") == '完成率 2 / 5'
    labels = p.eval("""Object.fromEntries([...tp.querySelectorAll('.tp-card')].map(c => [
        c.querySelector('strong').textContent, [...c.querySelectorAll('.btn')].map(b => b.textContent)]))""")
    assert '恢复' in labels['Cancel me']
    assert '处理阻塞' in labels['Blocked']
    assert '处理' in labels['Need input']
    assert '继续开发' in labels['Review'] and '验收' in labels['Review']
    # The active status filter does not offer completed.
    assert 'completed' not in p.eval("[...qp('select[aria-label=状态]').options].map(o => o.value)")
    # Restore cancelled -> todo, no message sent.
    p.eval("Array.from(qp('.tp-card[data-status=cancelled]').querySelectorAll('.btn'))"
           ".find(b => b.textContent==='恢复').click()")
    p.wait_for("!!qp('.tp-card[data-status=todo]')")
    assert p.eval("view.state.busy") is False
    assert not any(b['action'] in ('execute', 'discover') for b in p.eval('taskBodies'))
    # Accept pending_review -> completed status change only, no message sent.
    p.eval("qp('.tp-card[data-status=pending_review] .tp-accept').click()")
    p.wait_for("$('dialog').open")
    p.eval("$('dialog').querySelector('.ink').click()")
    p.wait_for("!qp('.tp-card[data-status=pending_review]')")
    assert task_panel.Board(root).active[by_title['Review']]['status'] == 'completed'
    assert p.eval("qp('strong').textContent") == '完成率 3 / 6'
    assert p.eval("qp('progress').value") == 50
    assert not any(b['action'] == 'execute' for b in p.eval('taskBodies'))
    # The hint explains completed active tasks are in the archive.
    assert '归档' in p.eval("tp.textContent")
    # Expand archive: loaded lazily and ordered by completed time desc.
    p.eval("qp('.tp-archive > summary').click()")
    p.wait_for("tp.querySelectorAll('.tp-archive .tp-card').length===2")
    titles = p.eval("[...tp.querySelectorAll('.tp-archive .tp-card strong')].map(x => x.textContent)")
    assert titles.index('New done') < titles.index('Old done')
    # Reopen from archive restores without sending a message.
    p.eval("Array.from(tp.querySelectorAll('.tp-archive .tp-card')).find(c => c.querySelector('strong').textContent"
           "==='Old done').querySelector('.btn').click()")
    p.wait_for("!!Array.from(tp.querySelectorAll('.tp-list:not(.tp-archive .tp-list) > .tp-card')).find("
               "c => c.querySelector('strong').textContent==='Old done')")
    assert task_panel.Board(root).active['T-000000000101']['status'] == 'todo'
    assert not p.exceptions


def test_narrow_panel_preserves_task_actions_and_full_expanded_title(client, chrome_page):
    page = chrome_page
    title = '检查跨窗口的阅读位置和草稿恢复' * 5
    task_panel.Board(client.hub.cwd / '.tasks').add([{'title': title, 'status': 'pending_review'}])
    page.set_viewport(1080, 820)
    open_task_panel(page, web.create(client), client)
    page.eval("qp('.tp-refresh').click()")
    page.wait_for("!!qp('.tp-accept')")
    for width in (415, 340):
        page.eval(f"$('app').style.setProperty('--drawer-width', '{width}px')")
        assert page.eval("""(() => {
          const card = qp('.tp-card'), name = card.querySelector('strong');
          const field = qp('.tp-folders input'), row = field.parentElement;
          const buttons = [...row.querySelectorAll('button')];
          return card.scrollWidth <= card.clientWidth && name.scrollWidth > name.clientWidth &&
            qp('.tp-accept').getBoundingClientRect().right <= card.getBoundingClientRect().right &&
            buttons.length === 3 && buttons[1] === qp('.tp-send') && buttons[2] === qp('.tp-refresh') &&
            buttons.every(b => Math.abs(b.offsetTop - field.offsetTop) <= 1 &&
              Math.abs(b.offsetHeight - field.offsetHeight) <= 1) &&
            row.scrollWidth <= row.clientWidth &&
            Math.abs(buttons[2].getBoundingClientRect().right - row.getBoundingClientRect().right) <= 1 &&
            getComputedStyle(qp('select')).backgroundImage !== 'none';
        })()"""), width
    page.eval("qp('.tp-card summary').click()")
    assert page.eval("qp('.tp-card strong').scrollWidth <= qp('.tp-card strong').clientWidth")
    assert page.eval("qp('.tp-card strong').textContent") == title
    assert not page.exceptions


def test_corrupt_task_file_shown_and_other_tasks_still_work(client, chrome_page, tmp_path):
    p = chrome_page
    sid = web.create(client)
    root = client.hub.cwd / '.tasks'
    board = task_panel.Board(root)
    good = board.add([{'title': 'Fine'}])[0]
    board.archive.mkdir()
    invalid = board.archive / 'Invalid-00000007.json'
    invalid.write_text('{bad archive')
    broken = root / 'active' / 'T-000000000999.json'
    broken.write_text('<<<<<<< HEAD\n{broken\n=======\n{}\n>>>>>>> x\n')
    open_task_panel(p, sid, client)
    p.eval("qp('.tp-refresh').click()")
    p.wait_for("!!tp.querySelector('.tp-card')")
    assert 'T-000000000999' in p.eval("tp.querySelector('.tp-issue')?.textContent")
    review_screenshots(p, 'task-panel')
    assert broken.read_text().startswith('<<<<<<<')
    p.eval(f"qp('.tp-card[data-task={good['id']}] .btn').click()")
    p.wait_for("!!tp.querySelector('form.tp-edit')")
    p.eval("tp.querySelector('form.tp-edit input').value='Fixed';qp('form.tp-edit').requestSubmit()")
    p.wait_for("qp('.tp-card strong')?.textContent==='Fixed'")
    assert task_panel.Board(root).active[good['id']]['title'] == 'Fixed'
    assert p.eval("qp('strong').textContent") == '完成率 1 / 2'
    p.eval("qp('.tp-archive summary').click()")
    p.wait_for("!!qp('.tp-archive .tp-issue')")
    assert invalid.name in p.eval("qp('.tp-archive .tp-issue').textContent")
    assert p.eval("qp('strong').textContent") == '完成率 0 / 1'
    assert invalid.read_text() == '{bad archive'
    review_screenshots(p, 'task-panel')
    assert broken.read_text().startswith('<<<<<<<')
    assert not p.exceptions


def test_filtered_edit_save_keeps_other_editor_and_stale_input(client, chrome_page):
    p = chrome_page
    sid = web.create(client)
    root = client.hub.cwd / '.tasks'
    first, second = task_panel.Board(root).add([{'title': 'A'}, {'title': 'B'}])
    open_task_panel(p, sid, client)
    p.eval("qp('.tp-refresh').click()")
    p.wait_for("tp.querySelectorAll('.tp-card').length===2")
    p.eval(f"window.a=qp('[data-task={first['id']}]');window.b=qp('[data-task={second['id']}]');"
           "for(const c of [a,b]){c.querySelector('.btn').click();"
           "c.querySelector('form input').value+=' draft'};"
           "qp('select[aria-label=排序]').value='time';qp('select[aria-label=排序]').dispatchEvent(new Event('change'));"
           "qp('select[aria-label=状态]').value='blocked';qp('select[aria-label=状态]').dispatchEvent(new Event('change'));"
           "a.querySelector('form select').value='blocked';a.querySelector('form').requestSubmit()")
    p.wait_for("qp('.tp-card[data-status=blocked] strong')?.textContent==='A draft'")
    assert p.eval("b.isConnected && b.querySelector('form input').value") == 'B draft'
    task_panel.update_task(root, second['id'], {'title': 'Manual'}, expected=task_panel.digest(second))
    p.eval("b.querySelector('form').requestSubmit()")
    p.wait_for("document.body.textContent.includes('冲突') && !b.querySelector('form').inert")
    assert p.eval("b.querySelector('form input').value") == 'B draft'
    assert task_panel.Board(root).active[second['id']]['title'] == 'Manual'
    assert not p.exceptions


def test_cancelled_only_and_default_run(client, chrome_page):
    p = chrome_page
    fake = FakeResponses([lambda _: [call('bash', 1, command=update)], [say('已更新任务进度，等待验收。')]])
    try:
        session.save_setting('api_base', fake.url)
        sid = web.create(client)
        board = task_panel.Board(client.hub.cwd / '.tasks')
        item = board.add([{'title': 'Resume', 'status': 'cancelled'}])[0]
        update = update_command(item['id'], status='pending_review', progress=100)
        open_task_panel(p, sid, client)
        p.eval("qp('.tp-refresh').click()")
        p.wait_for("!!qp('.tp-card')")
        assert p.eval("qp('strong').textContent") == '完成率 —'
        assert not p.eval("qp('.tp-run')")
        p.eval("qp('.tp-card .btn:last-child').click()")
        p.wait_for("!!qp('.tp-run')")
        p.eval("qp('.tp-run').click()")
        p.wait_for("$('dialog').open")
        p.eval("$('dialog').querySelector('.ink').click()")
        p.wait_for("!view.state.busy && $('log').textContent.includes('已更新任务进度，等待验收。')")
        assert p.eval('view.session') == sid and len(session.all_sessions()) == 1
        assert task_panel.Board(board.root).active[item['id']]['progress'] == 100
        p.eval("qp('.tp-refresh').click()")
        p.wait_for("qp('.tp-state')?.textContent==='待验收'")
        review_screenshots(p, 'task-cli-only')
        assert not p.exceptions
    finally:
        fake.close()
