"""The task tab loads files only on demand; running a task needs an explicit destination confirmation."""

import json

from fakes import FakeResponses, say
from freehand import session, task_panel
import test_web_workbench as web
import test_workbench as wb

client = web.client
chrome_page = web.chrome_page


def test_task_panel_manual_only_and_child_confirmation(client, chrome_page, tmp_path):
    p = chrome_page
    fake = FakeResponses([[say('{"tasks":[{"title":"New item"}]}')],
                          [say('{"status":"in_progress","progress":60}')]])
    try:
        session.save_setting('api_base', fake.url)
        sid = web.create(client)
        board = task_panel.Board(client.hub.cwd / 'plan')
        board.add([{'title': 'First'}, {'title': 'Done', 'status': 'completed'}])
        key = board.items[0]['id']
        web.start(p, client, sid)
        p.eval('window.freehandLanguage("zh"); freehandPanels.openPanel("files")')
        p.eval('document.querySelector("[data-panel=taskPanel]").click()')
        root = "document.querySelector('[data-section=taskPanel]')"
        p.wait_for(f"!!{root}?.querySelector('input')")
        p.eval(f"window.tp={root};window.qp=s=>tp.querySelector(s);window.taskCalls=[];"
               "window.origFetch=window.fetch;window.fetch=(url,init)=>{if(String(url).endsWith('/task-panel'))"
               "taskCalls.push(JSON.parse(init.body).action);return origFetch(url,init)};void 0")
        assert p.eval("qp('button').textContent") == '选择'
        assert p.eval("qp('input').value") == '.tasks'
        p.eval("qp('input').value='plan';qp('input').dispatchEvent(new Event('input'));"
               "qp('button').click()")
        p.wait_for("!!qp('.tp-refresh') && taskCalls.length && qp('input').title.endsWith('/plan')")
        assert p.eval("Array.from(tp.firstChild.querySelectorAll('button'), b => b.textContent)") == ['选择', '打开']
        assert p.eval('taskCalls') == ['bind']
        p.eval("qp('.tp-refresh').click()")
        p.wait_for("qp('.tp-archive summary')?.textContent.includes('(1)')")
        assert p.eval('taskCalls') == ['bind', 'refresh']
        p.eval("qp('.tp-archive summary').click()")
        p.wait_for("!!qp('.tp-archive .tp-card')")
        p.eval("qp('.tp-archive summary').click()")
        p.wait_for("!qp('.tp-archive .tp-card')")
        p.eval("qp('.tp-card .btn').click(); qp('textarea:last-of-type').value='description';"
               "qp('.tp-edit select').value='paused';qp('form').requestSubmit()")
        p.wait_for("qp('.tp-state')?.textContent==='已暂停'")
        p.eval("qp('.tp-send').click()")
        p.wait_for("!view.state.busy && $('log').textContent.includes('New item')")
        assert p.eval("tp.querySelectorAll('.tp-card').length") == 1
        p.eval("qp('.tp-refresh').click()")
        p.wait_for("tp.querySelectorAll('.tp-card').length===2")
        assert p.eval('taskCalls') == ['bind', 'refresh', 'completed', 'edit', 'discover', 'refresh']
        p.eval(f"qp('[data-task={key}] .tp-run').click()")
        p.wait_for("$('dialog').open && !!document.querySelector('.tp-child input')")
        assert not p.eval("document.querySelector('.tp-child input').checked")
        p.eval("document.querySelector('.tp-child input').click(); $('dialog').querySelector('.row button').click()")
        p.wait_for(f"!$('dialog').open && !qp('[data-task={key}] .tp-run').disabled")
        assert len(session.all_sessions()) == 1 and 'execute' not in p.eval('taskCalls')
        p.eval(f"qp('[data-task={key}] .tp-run').click()")
        p.wait_for("$('dialog').open")
        assert not p.eval("document.querySelector('.tp-child input').checked")
        p.eval("document.querySelector('.tp-child input').click(); $('dialog').querySelector('.ink').click()")
        p.wait_for(f"view.session && view.session !== '{sid}' && !view.state.busy "
                   "&& $('log').textContent.includes('60')")
        assert task_panel.Board(board.root).active[key]['progress'] == 60
        assert not p.exceptions
    finally:
        fake.close()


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
    task_panel.Board(target / '.tasks').update(key, {'title': 'Feature task'})
    (target / 'code').write_text('v2')
    wb.git(target, 'add', '.')
    wb.git(target, 'commit', '-m', 'code and task')
    sid = web.create(client)
    web.start(p, client, sid)
    p.eval("freehandPanels.openPanel('taskPanel')")
    p.wait_for("!!document.querySelector('.tp-refresh')")
    p.eval("document.querySelector('.tp-refresh').click()")
    p.wait_for("document.querySelector('.tp-card strong')?.textContent === 'Shared task'")
    code, response = wb.post(client, 'switch-worktree', sid, branch='feature', path=str(target),
                             **{'from': str(source)})
    assert code == 200, response
    p.eval(f"setState({json.dumps(response['state'])})")
    p.wait_for("document.querySelector('.tp-hint')?.textContent.includes('feature')")
    assert not p.eval("!!document.querySelector('.tp-card')")
    p.eval("document.querySelector('.tp-refresh').click()")
    p.wait_for("document.querySelector('.tp-card strong')?.textContent === 'Feature task'")
    assert task_panel.Board(source / '.tasks').active[key]['title'] == 'Shared task'
    assert not p.exceptions
