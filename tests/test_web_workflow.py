"""Exercise the workflow from the existing sidebar, without a real provider or checkout."""
from pathlib import Path
import threading

import pytest

from browser_ui import click, key, review_screenshots
from fakes import say
from freehand import session
from test_workflow import board as fixture, delayed_idle as delay_fixture, hg_repo as hg_fixture
from test_web_e2e import chrome_page as browser
from test_web_workbench import start
from test_workbench import create

board = fixture
hg_repo = hg_fixture
delayed_idle = delay_fixture
chrome_page = browser


def show(board, page):
    sid = create(board.client)
    start(page, board.client, sid)
    page.set_viewport(1440, 900)
    page.eval("freehandLanguage('zh'); $('workflow-view').click()")
    page.wait_for("!!document.querySelector('.wf-lane')")
    return sid


def assert_summary_fills(page):
    assert page.eval("""(() => {
        const sections = [...document.querySelectorAll('.wf-track > .wf-area')];
        const color = stage => getComputedStyle(sections.find(s => s.dataset.stage === stage)).backgroundColor;
        const fill = color('prep'), run = color('running');
        const bar = document.querySelector('.wf-bottom');
        const band = getComputedStyle(bar, '::after'), rule = getComputedStyle(bar, '::before');
        const right = bar.getBoundingClientRect().right;
        const last = sections.map(s => [...s.querySelectorAll('.wf-cell')].at(-1));
        return last.every(cell => Math.abs(cell.getBoundingClientRect().right - right) < .1) &&
            run !== fill && run !== color('done') && band.backgroundColor === fill && band.top === '0px' &&
            parseFloat(band.height) === parseFloat(rule.top) + parseFloat(rule.borderTopWidth) / 2 &&
            sections.every(s => ['prep', 'archive', 'versions'].includes(s.dataset.stage) ===
                (getComputedStyle(s).backgroundColor === fill));
    })()""")


def assert_board_controls(page):
    checks = page.eval("""(() => {
        const rect = e => e.getBoundingClientRect();
        const box = selector => rect(document.querySelector(selector));
        const start = box('.wf-area').left;
        const button = box('.wf-archive'), icon = box('.wf-archive svg'), versions = box('.wf-versions');
        const play = box('.wf-control'), glyph = box('.wf-control svg');
        const footer = box('.wf-footer'), add = box('#workflow .side-tools .wf-add'), lane = box('.wf-lane');
        const rule = getComputedStyle(document.querySelector('.wf-bottom'), '::before');
        const ruleCenter = footer.top + parseFloat(rule.top) + parseFloat(rule.borderTopWidth) / 2;
        const projects = $('wf-projects'), project = projects.querySelector('[aria-pressed=true]');
        const projectsBottom = rect(projects).bottom + parseFloat(getComputedStyle(projects).marginBottom);
        const columns = [...document.querySelectorAll('.wf-column')];
        const headers = document.querySelectorAll('.wf-top-cell');
        const controls = document.querySelectorAll('.wf-controls');
        const guides = columns.map(col => rect(col).left + parseFloat(getComputedStyle(col, '::before').left));
        return {
            project_bar: rect(project).top === box('#workflow .side-head').bottom + 2 &&
                rect(project).left === box('#workflow').left && rect(project).right === box('#workflow').right &&
                getComputedStyle(project).boxShadow !== 'none' &&
                project.querySelector('svg path')?.getAttribute('d') === ICONS.folder,
            flow_underline: [...document.querySelectorAll('.wf-lane')].every(button => {
                const active = button.ariaPressed === 'true';
                const line = getComputedStyle(button, '::after');
                return getComputedStyle(button).backgroundColor === 'rgba(0, 0, 0, 0)' &&
                    (active ? line.height === '2px' && line.bottom === '0px' : line.content === 'none');
            }),
            label_gutter: start === rect($('side')).left && box('.wf-cell').left - start === 10,
            add_flow: add.width === 34 && add.height === 34 && add.bottom <= rect(projects).top &&
                add.right <= box('#workflow .side-tools .wf-add + button').left,
            archive_button: button.left === start && button.right <= play.left && button.bottom === footer.bottom &&
                button.width === 16 && icon.width === 14 && icon.left >= button.left && icon.right <= button.right &&
                icon.top >= button.top && icon.bottom <= button.bottom,
            versions_toggle: versions.left === start && versions.bottom + 2 === button.top,
            plus_centered: [...headers].every(header => {
                const button = rect(header.querySelector('.wf-plus')), cell = rect(header);
                return Math.abs(button.top + button.bottom - cell.top - cell.bottom) < 1;
            }),
            header_guides: headers.length === columns.length && columns.every((col, i) => {
                const header = rect(headers[i]), line = getComputedStyle(headers[i], '::before');
                return line.content !== 'none' && line.width === '1px' &&
                    line.backgroundColor === getComputedStyle(col, '::before').backgroundColor &&
                    header.left + parseFloat(line.left) === guides[i] &&
                    header.top + parseFloat(line.top) === projectsBottom &&
                    header.bottom - parseFloat(line.bottom) === rect(col.querySelector('.wf-cell')).top;
            }),
            footer_guides: controls.length === columns.length && columns.every((col, i) => {
                const group = controls[i], line = getComputedStyle(group, '::before');
                const x = rect(group).left + parseFloat(line.left);
                return x === guides[i] && x === rect(col.querySelector('.wf-cell')).left + 6 && x >= button.right &&
                    line.width === '1px' && rect(group).top + parseFloat(line.top) === footer.top &&
                    parseFloat(line.height) === footer.height && [...group.children].every(control =>
                        rect(control).left > x && rect(control).right <= (guides[i + 1] ?? footer.right));
            }),
            playback_rule: rule.borderTopWidth === '1px' && ruleCenter === (glyph.top + glyph.bottom) / 2,
            control_row: play.height === 26 && play.bottom === lane.top && glyph.bottom === lane.top &&
                Math.abs(rect(controls[controls.length - 1]).right - footer.right) < .1,
        };
    })()""")
    for name, passed in checks.items():
        assert passed, name


def assert_conversation_faces(page):
    assert page.eval("""(() => {
        const center = el => { const r = el.getBoundingClientRect(); return r.left + r.width / 2; };
        const columns = [...document.querySelectorAll('.wf-column')];
        const long = document.querySelector('.wf-dot.prep bdi');
        if (!long || long.scrollWidth <= long.clientWidth || getComputedStyle(long).textOverflow !== 'ellipsis' ||
            long.textContent !== '搜索建议与关键词高亮优化') return false;
        const buttons = document.querySelectorAll('.wf-plus');
        return columns.every((column, i) => [...column.querySelectorAll('.wf-dot')].every(dot => {
            const face = dot.querySelector('span');
            if (i === 1) return face.offsetWidth > 90 && face.offsetHeight === 22 &&
                dot.textContent === dot.title && face.contains(dot.querySelector('bdi'));
            return face.offsetWidth === 22 && center(face) === center(buttons[i]);
        }));
    })()""")


def test_task_counts_show_by_lane_and_follow_task_panel(board, chrome_page):
    from freehand import task_panel

    page = chrome_page
    second = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    board.post('add', directory='docs', branch='docs', **board.source)
    sid = board.post('create', flow=second)['id']
    session.set_title(board.client.hub.controller(sid).dir, '审核搜索排序')
    board.post('pin', flow=second, id=sid)
    main, side, docs = [task_panel.Board(Path(f['worktree']) / '.tasks') for f in board.flows()]
    main.add([dict(title=str(i)) for i in range(103)])
    side.add([dict(title='排序规则', status='pending_review', progress=100), dict(title='撤回', status='cancelled')])
    show(board, page)
    click(page, '.wf-dot.pinned')
    resize_board(page, 209)
    counts = "[...document.querySelectorAll('.wf-top-cell')].map(h => h.querySelector('.wf-todos')?.textContent || '')"
    page.wait_for(f"{counts}.join('/') === '99+/1/0'")
    assert page.eval("document.querySelector('.wf-todos').title") == '任务面板：103 项未完成\n右键打开任务面板'
    assert page.eval("""[...document.querySelectorAll('.wf-todos:not([hidden])')].every((n,i) => {
        const box = n.getBoundingClientRect(), header = n.parentElement.getBoundingClientRect();
        const plus = n.previousElementSibling.getBoundingClientRect();
        const center = document.elementFromPoint(plus.x + plus.width / 2, plus.y + plus.height / 2);
        return box.top >= header.top && box.right <= header.right && n.previousElementSibling.contains(center)
            && (i === 1 ? Math.abs(box.left - plus.right - 4) < 1 : box.top < plus.top);
    })""")
    click(page, '.wf-top-cell:nth-child(3) .wf-todos', button='right')
    page.wait_for("!!document.querySelector('.tp-accept')")
    click(page, '.tp-accept')
    page.wait_for("$('dialog').open")
    click(page, '#dialog .ink')
    page.wait_for(f"{counts}.join('/') === '99+/0/0'")
    (side.root.parent / 'plans').mkdir()
    page.eval("document.querySelector('.tp-folders input').value = 'plans';"
              "document.querySelector('.tp-folders .tp-row:last-child button').click()")
    page.wait_for("!document.querySelector('.tp-send').disabled")
    board.fake.script[0] = [say('{"tasks":[{"title":"检查库存"}]}')]
    click(page, '.tp-send')
    page.wait_for(f"{counts}.join('/') === '99+/1/0'")
    # The panel still has its pre-discovery list. Restoring another item must not lose the newly imported task.
    click(page, '.tp-card[data-status=cancelled] .btn:last-child')
    page.wait_for(f"{counts}.join('/') === '99+/2/0'")
    docs.add([dict(title='说明')])
    click(page, '#workflow .side-tools > button:last-child')
    page.wait_for(f"{counts}.join('/') === '99+/2/1'")
    assert len(board.fake.requests) == 1 and not page.exceptions


def test_cross_flow_to_do_appears_on_target_panel_refresh(board, chrome_page):
    page, hub = chrome_page, board.client.hub
    manager = board.create()
    board.post('pin', id=manager)
    parent = hub.controller(manager)
    session.set_title(parent.dir, '项目管理')
    target = board.post('add', directory='搜索', branch='feature/search', **board.source)['id']
    sid = board.post('create', flow=target)['id']
    session.set_title(hub.controller(sid).dir, '搜索功能管理')
    board.post('pin', flow=target, id=sid)
    show(board, page)
    click(page, f'.wf-dot[data-id="{sid}"]')
    page.wait_for(f"view.session === '{sid}'")
    click(page, '.wf-top-cell:last-child .wf-todos', button='right')
    page.wait_for("!!document.querySelector('.tp-refresh')")
    parent.busy = True
    parent.checkout_turn = object()
    try:
        result = hub.workbench.post('flow', dict(session=manager, op='task', task_action='create', target_flow=target,
                                                item=dict(title='优化搜索结果高亮', description='高亮匹配的关键词。',
                                                          priority='P1', acceptance=['支持深色和浅色主题'])))
    finally:
        parent.busy = False
        parent.checkout_turn = None
    assert not page.eval("!!document.querySelector('.tp-card')")
    click(page, '.tp-refresh')
    page.wait_for("document.querySelector('.tp-card[data-status=todo] strong')?.textContent === '优化搜索结果高亮'")
    assert page.eval("document.querySelector('.tp-card').dataset.task") == result['task']['id']
    assert page.eval("document.querySelector('.tp-score').textContent.includes('P1')")
    assert page.eval("[...document.querySelectorAll('.wf-todos')].map(n => n.textContent)") == ['0', '1']
    click(page, '.tp-card summary')
    review_screenshots(page, 'cross-flow-task')
    assert not board.fake.requests and not page.exceptions


def test_todo_badge_opens_first_pin_and_only_appends_a_draft(board, chrome_page, monkeypatch):
    from freehand import task_panel

    page = chrome_page
    task_panel.Board(Path(board.path) / '.tasks').add([dict(title='其他工作树', priority='P0')])
    board.flow = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    older, manager, task = board.create(), board.create(), board.create()
    for sid, title in [(older, '项目计划'), (manager, '管理对话'), (task, '搜索排序')]:
        session.set_title(board.client.hub.controller(sid).dir, title)
    board.post('pin', id=older)
    board.post('pin', id=manager)
    tasks = task_panel.Board(board.client.hub.controller(manager).cwd / '.tasks')
    # Batch imports can create same-priority tasks within one millisecond, in reverse filename order.
    with monkeypatch.context() as patch:
        stamps = iter(f'2026-10-12T11:22:33.12300{i}+00:00' for i in range(4))
        patch.setattr(task_panel, 'now', lambda: next(stamps))
        first, second = tasks.add([dict(title='修复排序', priority='P0'), dict(title='优化高亮', priority='P0')])
    show(board, page)
    badge = '.wf-top-cell:last-child .wf-todos'
    page.wait_for(f"document.querySelector('{badge}').textContent === '2'")
    assert page.eval("document.querySelector('.wf-todos').classList.contains('muted')")
    assert '管理对话' in page.eval(f"document.querySelector('{badge}').title")
    click(page, f'.wf-dot[data-id="{manager}"]')
    page.wait_for(f"view.session === '{manager}'")
    page.call('Input.insertText', {'text': '管理草稿'})
    click(page, '.wf-dot.prep')
    page.wait_for(f"view.session === '{task}'")
    page.call('Input.insertText', {'text': '原对话草稿'})
    click(page, badge, button='right')
    page.wait_for("!!document.querySelector('.tp-card')")
    assert page.eval("document.querySelector('.tp-card').dataset.task") == first['id']
    click(page, badge)
    page.wait_for(f"view.session === '{manager}' && input.value.includes('{first['id']}')")
    draft = page.eval('input.value')
    assert draft.startswith('管理草稿\n\n') and '修复排序' in draft and 'P0' in draft
    assert '.tasks/active/' + tasks.names[first['id']] in draft
    assert second['id'] not in draft and '其他工作树' not in draft
    assert page.eval('document.activeElement === input')
    page.call('Input.insertText', {'text': '（先讨论）'})
    click(page, badge)
    page.wait_for('document.activeElement === input')
    assert page.eval('input.value') == draft + '（先讨论）'
    click(page, '.wf-dot.prep')
    page.wait_for(f"view.session === '{task}' && input.value === '原对话草稿'")
    # The displayed summary can still refer to the previous item when another client changes its state.
    task_panel.update_task(tasks.root, first['id'], {'status': 'in_progress'}, expected=task_panel.digest(first))
    click(page, badge)
    page.wait_for(f"view.session === '{manager}' && input.value.includes('{second['id']}')")
    assert page.eval('input.value').startswith(draft + '（先讨论）')
    task_panel.update_task(tasks.root, second['id'], {'status': 'paused'}, expected=task_panel.digest(second))
    click(page, '#workflow .side-tools > button:last-child')
    page.wait_for(f"document.querySelector('{badge}').classList.contains('muted')")
    assert page.eval(f"document.querySelector('{badge}').textContent") == '2'
    assert not page.eval("!!document.querySelector('.wf-dot.queued,.wf-dot.running')")
    assert not board.fake.requests and not page.exceptions


def test_todo_badge_can_draft_while_pinned_conversation_is_busy(board, chrome_page):
    from freehand import task_panel

    page = chrome_page
    manager = board.create()
    board.post('pin', id=manager)
    task = task_panel.Board(Path(board.path) / '.tasks').add([dict(title='检查库存')])[0]
    release = threading.Event()
    board.fake.script[0] = lambda _: release.wait(20) and [say('已查看')]
    try:
        board.client.hub.controller(manager).send('先检查上一项')
        show(board, page)
        page.wait_for("!!document.querySelector('.wf-todos:not(.muted)')")
        click(page, '.wf-todos')
        page.wait_for(f"view.state?.busy && input.value.includes('{task['id']}')")
        assert page.eval("$('send').classList.contains('stop') && !input.disabled")
    finally:
        release.set()
    page.wait_for('!view.state.busy')
    assert task['id'] in page.eval('input.value') and len(board.fake.requests) == 1
    assert not page.exceptions


def test_background_flow_completion_recounts_only_that_checkout(board, chrome_page, monkeypatch):
    from freehand import task_panel

    page = chrome_page
    other = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    open_task = board.create()
    queued = board.post('create', flow=other)['id']
    board.post('move', flow=other, id=queued, stage='queued')
    root = Path(board.flows()[1]['worktree']) / '.tasks'
    task_panel.Board(root).add([dict(title='商品排序')])
    show(board, page)
    click(page, '.wf-dot.prep')
    page.wait_for(f"view.session === '{open_task}' && "
                  "document.querySelector('.wf-top-cell:last-child .wf-todos')?.textContent === '1'")
    reads, original = [], task_panel.workflow_summary

    def count(cwd):
        reads.append(cwd)
        return original(cwd)

    monkeypatch.setattr(task_panel, 'workflow_summary', count)
    release = threading.Event()
    board.fake.script[0] = lambda _: release.wait(15) and [say('已完成')]
    try:
        click(page, f'.wf-controls:has([data-flow="{other}"]) .wf-control')
        page.wait_for("!!document.querySelector('.wf-dot.running')")
        task_panel.Board(root).add([dict(title='排序回归')])
    finally:
        release.set()
    page.wait_for("!!document.querySelector('.wf-dot.done') && "
                  "document.querySelector('.wf-top-cell:last-child .wf-todos')?.textContent === '2'")
    assert reads == [root.parent] and page.eval('view.session') == open_task
    assert len(board.fake.requests) == 1 and not page.exceptions


def test_right_click_zero_opens_flow_tasks_without_a_conversation_or_manager(board, chrome_page):
    from freehand import task_panel

    page = chrome_page
    side = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    cwd = Path(board.flows()[1]['worktree'])
    sid = show(board, page)
    page.eval("setInput('保留当前对话草稿'); grow()")
    badge = '.wf-top-cell:last-child .wf-todos'
    page.wait_for(f"document.querySelector('{badge}').textContent !== ''", timeout=4)
    assert page.eval(f"document.querySelector('{badge}').textContent") == '0'
    click(page, badge, button='right')
    page.wait_for("!!document.querySelector('.tp-refresh')")
    assert page.eval("[view.session,input.value]") == [sid, '保留当前对话草稿']
    assert page.eval("document.querySelector('.wf-lane[aria-pressed=true]').dataset.flow") == side
    assert page.eval("document.querySelector('.tp-location').title").splitlines()[0].endswith('search')
    assert not (cwd / '.tasks').exists() and not board.flows()[1]['rows']
    click(page, '.tp-folders input')
    page.call('Input.insertText', {'text': 'plans；docs'})
    key(page, 'Enter')
    page.wait_for("document.querySelector('.tp-folders input')?.value==='plans;docs'")
    task_panel.Board(cwd / '.tasks').add([dict(title='审核搜索结果', status='pending_review')])
    click(page, '.tp-refresh')
    page.wait_for("!!document.querySelector('.tp-accept')")
    assert page.eval("!document.querySelector('.tp-run').disabled && document.querySelector('.tp-send').disabled")
    click(page, '.tp-run')
    page.wait_for("$('notice').textContent.includes('请先打开当前工作流中的一个对话')")
    assert page.eval("[view.session,input.value]") == [sid, '保留当前对话草稿']
    click(page, '#notice .close')
    click(page, '.tp-card .btn')
    page.eval("document.querySelector('.tp-edit textarea').value = '未保存说明'")
    click(page, '.drawer-tabs [data-panel=flowInfo]')
    page.wait_for("$('dialog').open")
    key(page, 'Escape')
    page.wait_for("!$('dialog').open")
    assert page.eval("document.querySelector('.tp-edit textarea').value") == '未保存说明'
    click(page, '.tp-edit .tp-row button')
    click(page, '.tp-accept')
    page.wait_for("$('dialog').open")
    click(page, '#dialog .ink')
    page.wait_for(f"document.querySelector('{badge}').textContent === '0'")
    click(page, '.drawer-tabs [data-panel=flowInfo]')
    page.wait_for("document.querySelector('.wf-info h2')?.textContent === 'search'")
    click(page, '.drawer-tabs [data-panel=taskPanel]')
    page.wait_for("document.querySelector('.tp-folders input')?.value==='plans;docs'")
    assert page.eval("[view.session,input.value]") == [sid, '保留当前对话草稿']
    assert not board.fake.requests and not page.exceptions


@pytest.mark.parametrize('pinned', [False, True])
def test_flow_panel_fills_current_conversation_not_first_manager(board, chrome_page, pinned):
    from freehand import task_panel

    page = chrome_page
    other = board.create()
    board.flow = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    sid, manager = board.create(), board.create()
    if pinned:
        board.post('pin', id=sid)
    board.post('pin', id=manager)
    tasks = task_panel.Board(board.client.hub.controller(sid).cwd / '.tasks')
    first, chosen = tasks.add([dict(title='检查排序', priority='P0'), dict(title='商品高亮', priority='P1')])
    show(board, page)
    badge = '.wf-top-cell:last-child .wf-todos'
    for current in (other, sid):
        click(page, f'.wf-dot[data-id="{current}"]')
        page.wait_for(f"view.session === '{current}'")
        page.eval("setInput('原聊天草稿'); grow()")
        click(page, badge, button='right')
        page.wait_for("document.querySelectorAll('.tp-card').length === 2")
        button = f'.tp-card[data-task="{chosen["id"]}"] .tp-run'
        assert page.eval(f"document.querySelector('{button}').textContent") == '执行'
        click(page, button)
        if current == other:
            page.wait_for("$('notice').textContent.includes('请先打开当前工作流中的一个对话')")
            assert page.eval("[view.session,input.value]") == [other, '原聊天草稿']
            click(page, '#notice .close')
    page.wait_for(f"input.value.includes('{chosen['id']}')")
    draft = page.eval('input.value')
    assert draft.startswith('原聊天草稿\n\n') and first['id'] not in draft
    assert '商品高亮' in draft and 'P1' in draft and '待开始' in draft
    assert ('置顶管理对话' if pinned else '只允许分析') in draft
    assert '执行区' in draft and '执行指令' in draft
    assert page.eval("view.session === '" + sid + "' && document.activeElement === input && !$('dialog').open")
    click(page, button)
    page.wait_for('document.activeElement === input')
    assert page.eval('input.value') == draft
    assert tasks.items[1] == task_panel.Board(tasks.root).active[chosen['id']]
    assert not board.fake.requests and not page.exceptions


def test_background_manager_organizes_only_the_open_flow_and_keeps_chat_and_list(board, chrome_page):
    from freehand import task_panel
    from test_workflow_board import flow_panel

    page = chrome_page
    board.flow = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    manager = board.create()
    board.post('pin', id=manager)
    cwd = board.client.hub.controller(manager).cwd
    (cwd / 'plans').mkdir()
    flow_panel(board, 'bind', cwd=str(cwd), directories=[], directory='plans')
    sid = show(board, page)
    page.eval("setInput('原聊天草稿'); grow()")
    badge = '.wf-top-cell:last-child .wf-todos'
    click(page, badge, button='right')
    page.wait_for("document.querySelector('.tp-folders input')?.value==='plans'")
    hold = threading.Event()
    board.fake.script[0] = lambda _: hold.wait(20) and [say('{"tasks":[{"title":"检查价格"}]}')]
    try:
        click(page, '.tp-send')
        page.wait_for(f"view.busyIds?.has('{manager}')")
        assert page.eval("document.querySelector('.tp-send').disabled")
    finally:
        hold.set()
    page.wait_for(f"document.querySelector('{badge}').textContent === '1' && "
                  "!document.querySelector('.tp-send').disabled")
    assert page.eval("[view.session,input.value,!!document.querySelector('.tp-card')]") == [sid, '原聊天草稿', False]
    assert task_panel.Board(cwd / '.tasks').titles() == {'检查价格'}
    click(page, '.tp-refresh')
    page.wait_for("document.querySelector('.tp-card strong')?.textContent === '检查价格'")
    assert '新增 1 项' in page.eval("document.querySelector('.tp-message').textContent")
    assert not (Path(board.path) / '.tasks').exists()
    assert len(board.fake.requests) == 1 and not page.exceptions


def test_restore_from_trash_shows_preparation_without_manual_refresh(board, chrome_page):
    page = chrome_page
    board.flow = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    restored, queued = board.create(), board.create()
    for sid, title in ((restored, '搜索结果高亮'), (queued, '优化搜索排序')):
        session.set_title(board.client.hub.controller(sid).dir, title)
        board.queue(sid)
    board.post('edit', id=restored, run='补充搜索结果高亮测试。')
    board.client.hub.remove(restored)
    show(board, page)
    click(page, f'.wf-lane[data-flow="{board.flow}"]')
    page.eval("void openSettings('trash')")
    page.wait_for("!!document.querySelector('.workbench[data-section=trash] .card button')")
    click(page, '.workbench[data-section=trash] .card button')
    page.wait_for(f"view.state?.id === '{restored}' && view.state.workflow_stage === 'prep'")
    if page.eval("!!document.querySelector('dialog.settings[open]')"):
        key(page, 'Escape')
    page.wait_for(f"!!document.querySelector('.wf-dot.prep[data-id=\"{restored}\"]')", timeout=4)
    assert page.eval(f"document.querySelector('.wf-dot.queued')?.dataset.id === '{queued}' && !$('input').disabled")
    page.eval('freehandPanels.openPanel("flow")')
    page.wait_for("document.querySelector('.wf-message')?.value === '补充搜索结果高亮测试。'")
    review_screenshots(page, 'workflow-trash-prep')
    assert not board.fake.requests and not page.exceptions


def test_workflow_language_switch_keeps_conversation_and_message(board, chrome_page):
    page = chrome_page
    sid = board.create()
    session.set_title(board.client.hub.controller(sid).dir, 'Workflow')
    board.queue(sid)
    show(board, page)
    click(page, '.wf-dot.queued')
    page.wait_for(f"view.session === '{sid}' && view.state.workflow_stage === 'queued'")
    page.eval('freehandPanels.openPanel("flow")')
    page.wait_for("!!document.querySelector('.wf-message')")
    page.eval("window.runText = document.querySelector('.wf-message'); runText.value = 'Queue $1'")
    for lang, workflow, queue, position, message in [
        ('ja', 'ワークフロー', 'キュー', '1 番目', '実行メッセージ'),
        ('fr', 'Flux de travail', 'File', 'Nº 1', 'Message d’exécution'),
        ('zh-TW', '工作流程', '佇列', '第 1 位', '執行訊息'),
        ('en', 'Workflow', 'Queue', '#1', 'Execution message'),
        ('zh', '工作流', '排队', '第 1 位', '执行消息'),
    ]:
        page.eval(f"freehandLanguage('{lang}')")
        assert page.eval("$('workflow-view').title") == workflow
        assert page.eval("document.querySelector('#workflow h2').textContent") == workflow
        assert page.eval("document.querySelector('[data-stage=queued] .wf-label').textContent") == queue
        assert page.eval("document.querySelector('.wf-task dd.queued').textContent") == queue
        assert page.eval("document.querySelector('.wf-task dd.queued + dt + dd').textContent") == position
        assert page.eval("document.querySelector('.wf-dot.queued').title") == 'Workflow'
        assert page.eval("runText.isConnected && runText.value === 'Queue $1'")
        assert page.eval('runText.ariaLabel') == message
        assert page.eval("$('hint').textContent === freehandI18n.tr('Queued, waiting for this flow')")
        if lang in ('ja', 'fr'):
            click(page, '.wf-dot.queued', button='right')
            page.wait_for("!!document.querySelector('.wf-menu')")
            assert page.eval("document.querySelector('.wf-menu').innerText.includes(freehandI18n.tr('Cancel queue'))")
            review_screenshots(page, 'workflow-' + lang)
            key(page, 'Escape')
    assert not board.fake.requests and not page.exceptions


def test_board_and_details(board, chrome_page):
    page = chrome_page
    search = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    docs = board.post('add', directory='docs', branch='docs', **board.source)['id']
    for flow, title, stage in [(board.flow, '组件方案评审', 'prep'), (docs, '教程整理', 'prep'),
                               (search, '搜索建议与关键词高亮优化', 'prep'), (search, '优化搜索排序', 'queued'),
                               (search, '更新使用说明', 'done')]:
        sid = board.post('create', flow=flow)['id']
        session.set_title(board.client.hub.controller(sid).dir, title)
        if stage != 'prep':
            board.post('move', flow=flow, stage=stage, id=sid)
    for flow, title in [(board.flow, '旧版迁移'), (search, '搜索框样式'), (search, '关键词高亮'), (docs, '文档整理')]:
        sid = board.post('create', flow=flow)['id']
        session.set_title(board.client.hub.controller(sid).dir, title)
        board.client.hub.flag(sid, 'archived', True)
    sid = show(board, page)
    page.eval("$('input').value = '继续讨论搜索方案'")
    click(page, f'.wf-lane[data-flow="{search}"]')
    page.wait_for("!!document.querySelector('.wf-info dd')")
    assert page.eval("[view.session, $('input').value]") == [sid, '继续讨论搜索方案']
    assert page.eval("document.querySelector('.wf-info h2').textContent") == 'search'
    assert page.eval("[...document.querySelectorAll('.wf-info dt')].map(e => e.innerText)") == ['工作树', '分支', '主线']
    assert page.eval("[...document.querySelectorAll('.wf-info dd')].map(e => e.innerText)") == [
        board.flows()[1]['worktree'], 'feature/search', 'main']
    page.wait_for("!!document.querySelector('.wf-info .flow-memory .bot-switch')")
    assert page.eval("!document.querySelector('.wf-info button:not(.bot-switch), #drawer-tools button')")
    assert page.eval("[...document.querySelectorAll('.drawer-tabs button')].map(b => b.textContent)") == [
        '流信息', '任务面板']
    assert page.eval("document.querySelectorAll('.wf-lane').length") == 3
    lane = "document.querySelector('.wf-lane[aria-pressed=true]')"
    assert page.eval(f"{lane}.textContent") == 'search'
    assert page.eval(f"{lane}.title") == f"工作树: {board.flows()[1]['worktree']}\n分支: feature/search"
    assert page.eval(f"{lane}.offsetHeight === 24")
    assert page.eval("document.querySelector('.wf-project .i').getBoundingClientRect().width") == 14
    assert page.eval("""[...document.querySelectorAll('.wf-control')].every(b =>
        b.title === '开始' && !b.textContent && b.querySelector('svg').getBoundingClientRect().width === 24 &&
        getComputedStyle(b).backgroundColor === 'rgba(0, 0, 0, 0)')""")
    assert_board_controls(page)
    assert_conversation_faces(page)
    heights = ("[...document.querySelectorAll('.wf-column:first-child .wf-area, .wf-track > .wf-area')]"
               ".map(area => area.offsetHeight)")
    centered = """[...document.querySelectorAll('.wf-label')].every(label => {
        const rect = label.getBoundingClientRect(), area = label.nextElementSibling.getBoundingClientRect();
        const toggle = document.querySelector('.wf-toggle').getBoundingClientRect();
        return rect.height > rect.width && rect.left + rect.right === toggle.left + toggle.right &&
            Math.abs((rect.top + rect.bottom - area.top - area.bottom) / 2) < 1;
    })"""
    assert page.eval(centered)
    original = page.eval(heights)
    prep, queued, running, done = original
    assert queued > 44 and done > 44 and prep == running == 44
    assert page.eval("((v) => v.scrollHeight === v.clientHeight)(document.querySelector('.wf-viewport'))")
    assert page.eval("""(() => {
        const run = document.querySelector('.wf-column [data-stage=running]');
        const fill = getComputedStyle(run, '::before').backgroundColor;
        return fill !== 'rgba(0, 0, 0, 0)' && getComputedStyle(run.querySelector('.wf-label')).backgroundColor !== fill;
    })()""")
    for theme, expected in [('light', 'rgb(255, 255, 255)'), ('dark', 'rgb(25, 25, 29)')]:
        page.eval(f"applyTheme('{theme}')")
        assert page.eval("getComputedStyle(document.querySelector('.wf-column [data-stage=prep]'), "
                         "'::before').backgroundColor") == expected
    review_screenshots(page, 'workflow-details')
    click(page, '.wf-toggle')
    *counts, archive = page.eval(heights)
    assert counts == [44] * 4 and archive > 44
    assert_summary_fills(page)
    assert page.eval("""[...document.querySelectorAll('.wf-track > .wf-area')].every(area => {
        const style = getComputedStyle(area);
        return style.borderTopWidth === '1px' && style.borderBottomWidth === '0px';
    })""")
    assert page.eval(centered)
    assert page.eval("""[...document.querySelectorAll('.wf-cell')].every(cell => {
        const line = getComputedStyle(cell, '::before');
        return line.display !== 'none' && line.width === '1px' &&
            Math.round(parseFloat(line.height)) === cell.clientHeight;
    })""")
    assert page.eval("""[...document.querySelectorAll('[data-stage=archive] .wf-cell')].map(cell =>
        [...cell.querySelectorAll('.wf-dot')].map(b => b.querySelector('span').textContent).sort())""") == [
        ['旧'], ['关键词高亮', '搜索框样式'], ['文']]
    assert page.eval("document.querySelector('.wf-toggle').title") == '收起归档 4'
    assert page.eval("getComputedStyle(document.querySelector('.wf-toggle')).boxShadow !== 'none'")
    assert page.eval("document.querySelectorAll('.wf-lane')[1].ariaPressed") == 'true'
    review_screenshots(page, 'workflow-archive')
    click(page, '.wf-toggle[aria-expanded=true]')
    assert page.eval("!document.querySelector('[data-stage=archive]') && "
                     "document.querySelector('.wf-toggle[aria-expanded=false]').title === '展开归档 4'")
    assert page.eval(heights) == original
    click(page, '.wf-dot.queued')
    page.wait_for("$('input').disabled && $('attach').disabled && $('send').disabled")
    assert page.eval("$('hint').innerText") == '已排队，等待本流执行'
    assert page.eval("view.drawer !== 'flowInfo'")
    assert not board.fake.requests
    click(page, '.wf-dot.queued', button='right')
    page.wait_for("!!document.querySelector('.wf-menu')")
    page.eval("[...document.querySelectorAll('.wf-menu button')].find(b=>b.textContent==='取消排队').click()")
    page.wait_for("!$('input').disabled && !document.querySelector('.wf-dot.queued')")
    assert page.eval("$('read-only').dataset.mode === 'read_only' && $('read-only').disabled")


def resize_board(page, width):
    # Drag the actual sidebar handle. The board width excludes the divider and any vertical scrollbar.
    x, y, current = page.eval("""(() => {
        const handle = document.querySelector('.resize-side').getBoundingClientRect();
        return [handle.left + 2, handle.top + 80, document.querySelector('.wf-frame').clientWidth];
    })()""")
    for kind, dx in [('mousePressed', 0), ('mouseMoved', width - current), ('mouseReleased', width - current)]:
        page.call('Input.dispatchMouseEvent', dict(type=kind, x=x + dx, y=y, button='left', clickCount=1,
                                                   buttons=0 if kind == 'mouseReleased' else 1))
    page.wait_for(f"document.querySelector('.wf-frame').clientWidth === {width}")
    page.eval('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))')


def test_workflow_header_fits_every_language(board, chrome_page):
    page = chrome_page
    show(board, page)
    for width in (263, 209):
        resize_board(page, width)
        for lang in page.eval('[...freehandI18n.languages.keys()]'):
            page.eval(f"freehandLanguage('{lang}')")
            assert page.eval("""(() => {
                const head = document.querySelector('#workflow .side-head');
                const title = head.querySelector('h2');
                const buttons = [...head.querySelectorAll('button')];
                return title.textContent === freehandI18n.tr('Workflow') && title.scrollWidth <= title.clientWidth
                    && title.offsetHeight <= head.clientHeight && head.scrollWidth <= head.clientWidth
                    && buttons.every(b => b.offsetWidth >= 22 && b.scrollWidth <= b.clientWidth);
            })()"""), (width, lang)


def test_project_segments_fill_available_width_and_scroll_when_narrow(board, chrome_page, tmp_path):
    for name in ('客户端', '设计系统', '服务端', '帮助中心'):
        folder = tmp_path / name
        folder.mkdir()
        board.client.hub.list_project(str(folder), True)
    page = chrome_page
    show(board, page)
    page.wait_for("document.querySelectorAll('.wf-project').length === 5")
    assert page.eval("$('wf-projects').scrollWidth > $('wf-projects').clientWidth")

    def widths(width):
        resize_board(page, width)
        left, right, *sizes = page.eval("""(() => {
            const panel = $('workflow').getBoundingClientRect();
            const buttons = [...$('wf-projects').children].map(b => b.getBoundingClientRect());
            return [buttons[0].left - panel.left, panel.right - buttons.at(-1).right, ...buttons.map(b => b.width)];
        })()""")
        assert (left, right) == pytest.approx((0, 0), abs=.1)
        return sizes

    before = widths(560)
    after = widths(660)
    review_screenshots(page, 'workflow-projects')
    assert [a - b for a, b in zip(after, before)] == pytest.approx([20] * 5, abs=.02)


def test_board_expands_selected_then_leftmost_and_shares_spare_width(board, chrome_page):
    page = chrome_page
    flows = [board.flow] + [board.post('add', directory=name, branch=name, **board.source)['id']
                            for name in ('search', 'docs', 'delivery', 'review')]
    tasks = []
    for flow, title in zip(flows, ('组件方案评审', '搜索建议', '更新文档', '发布检查', '代码审查')):
        sid = board.post('create', flow=flow)['id']
        session.set_title(board.client.hub.controller(sid).dir, title)
        tasks.append(sid)
    show(board, page)

    def check(width, wide):
        resize_board(page, width)
        columns = page.eval("""[...document.querySelectorAll('.wf-top-cell')].map((header, i) => {
            const cell = document.querySelectorAll('.wf-column [data-stage=prep] .wf-cell')[i];
            const controls = document.querySelectorAll('.wf-controls')[i];
            return [!!cell.querySelector('.wf-pill'), controls.classList.contains('wf-wide'),
                ...[header, cell, controls].map(node => node.getBoundingClientRect().width)];
        })""")
        assert len(columns) == len(flows)
        icons = page.eval("""[...document.querySelectorAll('.wf-lane')].map(button =>
            button.querySelector('svg path')?.getAttribute('d') === ICONS.treeFlow)""")
        assert icons == [i in wide for i in range(len(flows))]
        spare = max(0, width - 10 - 39 * len(flows) - 81 * len(wide)) / len(flows)
        for i, (face, controls, *widths) in enumerate(columns):
            assert face == controls == (i in wide)
            expected = (120 if face else 39) + spare
            assert widths == pytest.approx([expected] * 3, abs=.02)
        assert page.eval("""[...document.querySelectorAll('.wf-column')].every((col, i) => {
            const center = node => { const r = node.getBoundingClientRect(); return r.left + r.width / 2; };
            const face = center(col.querySelector('.wf-dot > span'));
            return Math.abs(face - center(document.querySelectorAll('.wf-plus')[i])) < .02 &&
                Math.abs(face - center(document.querySelectorAll('.wf-lane')[i])) < .02;
        })""")

    check(285, [])
    check(286, [0])
    click(page, f'.wf-lane[data-flow="{flows[3]}"]')
    page.wait_for("!!document.querySelector('.wf-info dd')")
    check(366, [3])
    check(367, [0, 3])
    check(507, [0, 1, 3])
    review_screenshots(page, 'workflow-width-selected')
    click(page, f'.wf-dot[data-id="{tasks[4]}"]')
    page.wait_for(f"view.session === '{tasks[4]}'")
    check(510, [0, 1, 4])
    check(681, [0, 1, 2, 3, 4])
    review_screenshots(page, 'workflow-width-all')
    check(264, [4])
    assert page.eval("document.querySelector('.wf-viewport').scrollWidth > 264")
    assert page.eval("document.querySelector('.wf-dot[aria-pressed=true]').dataset.id") == tasks[4]
    assert page.eval("""(() => {
        const frame = document.querySelector('.wf-frame').getBoundingClientRect();
        const selected = document.querySelector('.wf-controls.wf-wide').getBoundingClientRect();
        const left = document.querySelector('.wf-viewport').getBoundingClientRect().left;
        return selected.left >= left && selected.right <= left + frame.width;
    })()""")
    assert not board.fake.requests and not page.exceptions


def test_flow_sections_are_independent_and_names_follow_the_first_flow(board, chrome_page):
    page = chrome_page
    other = board.post('add', directory='search', branch='search', **board.source)['id']
    docs = board.post('add', directory='docs', branch='docs', **board.source)['id']
    delivery = board.post('add', directory='delivery', branch='delivery', **board.source)['id']
    for flow, count in [(board.flow, 2), (other, 1), (docs, 0), (delivery, 3)]:
        for i in range(count):
            sid = board.post('create', flow=flow)['id']
            session.set_title(board.client.hub.controller(sid).dir, f'完成事项 {i + 1}')
            board.post('move', flow=flow, id=sid, stage='done')
    first = board.create()
    pinned = board.post('create', flow=other)['id']
    session.set_title(board.client.hub.controller(first).dir, '组件方案评审')
    session.set_title(board.client.hub.controller(pinned).dir, '搜索流管理')
    board.post('pin', flow=other, id=pinned)
    show(board, page)
    resize_board(page, 240)
    click(page, f'.wf-lane[data-flow="{other}"]')
    page.wait_for("!!document.querySelector('.wf-info dd')")

    def layout():
        return page.eval("""[...document.querySelectorAll('.wf-column')].map(column => {
            const origin = column.getBoundingClientRect().top;
            return Object.fromEntries([...column.querySelectorAll('.wf-area')].map(area => {
                const box = area.getBoundingClientRect();
                const name = area.querySelector('.wf-label')?.textContent;
                return [area.dataset.stage, [box.top - origin, box.height, name]];
            }));
        })""")

    main, side, third, fourth = layout()
    assert len({sum(col['done'][:2]) for col in (main, side, third, fourth)}) == 1
    assert side['pinned'][1] == 44
    assert all(col['running'][1] == 44 and col['done'][1] > 44 for col in (main, side, third, fourth))

    def check_visible_layout():
        checks = page.eval("""(() => {
            const rect = e => e.getBoundingClientRect();
            const columns = [...document.querySelectorAll('.wf-column')];
            const ends = columns.map(col => col.querySelector('[data-stage=done]'));
            const guides = columns.map(col => rect(col).left + parseFloat(getComputedStyle(col, '::before').left));
            const right = rect(ends.at(-1)).right;
            const runs = columns.map(col => col.querySelector('[data-stage=running]'));
            const fill = getComputedStyle(document.querySelector('[data-stage=prep]'), '::before').backgroundColor;
            const running = getComputedStyle(runs[0], '::before').backgroundColor;
            const footer = rect(document.querySelector('.wf-footer'));
            const bar = document.querySelector('.wf-bottom');
            const band = getComputedStyle(bar, '::after'), rule = getComputedStyle(bar, '::before');
            const stages = columns.flatMap((col, i) => [...col.querySelectorAll('.wf-area')].map(area => {
                const style = getComputedStyle(area, '::before'), box = rect(area);
                const left = box.left + parseFloat(style.left);
                const top = parseFloat(style.borderTopWidth), bottom = parseFloat(style.borderBottomWidth);
                return {area, style, box, left, top, bottom, start: guides[i], end: guides[i + 1] ?? right};
            }));
            return {
                done_touches_footer: ends.every(area => rect(area).bottom === footer.top),
                done_items_at_bottom: ends.every(area => {
                    const last = area.querySelector('.wf-item:last-child .wf-dot > span');
                    if (!last) return true;
                    const gap = footer.top - rect(last).bottom;
                    return gap >= 0 && gap <= 6;
                }),
                footer_fill_below_rule: band.backgroundColor === fill && band.bottom === '0px' &&
                    parseFloat(band.top) === parseFloat(rule.top) + parseFloat(rule.borderTopWidth) / 2 &&
                    rect(bar).left + parseFloat(band.left) === guides[0] &&
                    Math.abs(guides[0] + parseFloat(band.width) - right) < .1,
                running_reaches_done: runs.every((run, i) =>
                    rect(run).height === 44 && rect(run).bottom === rect(ends[i]).top),
                paint_follows_guides: Math.abs(right - footer.right) < .1 &&
                    stages.every(({style, left, start, end}) => left === start &&
                        left + parseFloat(style.width) === end),
                distinct_fills: new Set([fill, running, 'rgba(0, 0, 0, 0)']).size === 3,
                fill_matches_stage: stages.every(({area, style}) => style.backgroundColor ===
                    ({prep: fill, running}[area.dataset.stage] ?? 'rgba(0, 0, 0, 0)')),
                paint_matches_height: stages.every(({style, box, top, bottom}) =>
                    Math.abs(parseFloat(style.height) + top + bottom - box.height) < 0.01),
                queue_reaches_running: columns.every(col =>
                    rect(col.querySelector('[data-stage=queued]')).bottom ===
                    rect(col.querySelector('[data-stage=running]')).top),
                top_divider_only: stages.every(({top, bottom}) => top === 1 && bottom === 0),
                footer_controls_stay_in_columns: [...document.querySelectorAll('.wf-controls')].every((group, i) => {
                    const cell = rect(ends[i].querySelector('.wf-cell'));
                    const lane = rect(group.querySelector('.wf-lane'));
                    const faces = [...columns[i].querySelectorAll('.wf-dot > span')];
                    return rect(group).left === cell.left && rect(group).right === cell.right &&
                        [...group.children].every(b => rect(b).left >= cell.left && rect(b).right <= cell.right) &&
                        faces.every(face => rect(face).left === lane.left && rect(face).right === lane.right);
                }),
                labels_follow_first_flow: [...columns[0].querySelectorAll('.wf-label')].every(label =>
                    rect(label).left === rect(label.parentElement).left),
            };
        })()""")
        for name, passed in checks.items():
            assert passed, name

    check_visible_layout()
    viewport = "document.querySelector('.wf-viewport')"
    page.eval(f"{viewport}.scrollLeft = {viewport}.scrollWidth")
    assert page.eval(f"{viewport}.scrollLeft > 0")
    check_visible_layout()
    page.eval(f"{viewport}.scrollLeft = 0")
    assert list(main) == ['prep', 'queued', 'running', 'done']
    assert [r[2] for r in main.values()] == ['准备', '排队', '执行中', '结束']
    assert list(side) == ['pinned', 'prep', 'queued', 'running', 'done']
    assert all(r[2] is None for r in side.values())
    assert page.eval("""(() => {
        const body = document.querySelector('.wf-columns').getBoundingClientRect();
        return [...document.querySelectorAll('.wf-column [data-stage=running] .wf-cell')].every(cell => {
            const box = cell.getBoundingClientRect();
            return box.height === 44 && Math.abs(box.top + box.bottom - body.top - body.bottom) < 1;
        });
    })()""")
    assert main['queued'][0] < side['queued'][0]
    assert main['prep'][0] < side['prep'][0]
    titles = ('搜索建议', '关键词高亮', '历史记录', '搜索快捷键', '最近访问', '结果排序', '空结果提示', '搜索范围')
    for title in titles:
        sid = board.post('create', flow=other)['id']
        session.set_title(board.client.hub.controller(sid).dir, title)
    click(page, ".wf-project[aria-pressed=true]")
    page.wait_for("document.querySelectorAll('.wf-dot.prep').length === 9")
    new_main, new_side, new_third, new_fourth = layout()
    assert (new_main, new_third, new_fourth) == (main, third, fourth)
    assert new_side['done'][1] < side['done'][1]
    assert sum(new_side['done'][:2]) == sum(side['done'][:2])
    assert new_side['prep'][1] > side['prep'][1]
    assert new_side['pinned'] == side['pinned']
    end_of_queue = sum(new_side['queued'][:2])
    assert new_side['queued'][0] == new_side['prep'][0] + new_side['prep'][1]
    assert new_side['running'][0] > side['running'][0]
    assert new_side['running'][0] == end_of_queue
    check_visible_layout()
    review_screenshots(page, 'workflow-independent-columns')


@pytest.mark.parametrize('prep_count, queue_count', [(12, 0), (18, 13)])
def test_busy_stage_grows_and_board_scrolls(board, chrome_page, prep_count, queue_count):
    page = chrome_page
    search = board.post('add', directory='search', branch='search', **board.source)['id']
    board.post('add', directory='docs', branch='docs', **board.source)
    board.post('add', directory='delivery', branch='delivery', **board.source)
    titles = ('搜索建议', '历史记录', '关键词高亮', '搜索快捷键', '最近访问', '结果排序', '搜索框样式',
              '空结果提示', '搜索范围', '路径筛选', '全局搜索', '大小写匹配', '语言切换', '拼音匹配',
              '预览缩略图', '自定义分组', '导出记录', '内容去重')
    for title in titles[:prep_count]:
        sid = board.post('create', flow=search)['id']
        session.set_title(board.client.hub.controller(sid).dir, title)
    queue = [board.post('create', flow=search)['id'] for _ in range(queue_count)]
    for i, sid in enumerate(queue):
        session.set_title(board.client.hub.controller(sid).dir, f'排队事项 {i + 1}')
        board.post('move', flow=search, id=sid, stage='queued')
    show(board, page)
    page.set_viewport(1440, 600)
    click(page, f'.wf-lane[data-flow="{search}"]')
    page.wait_for("!!document.querySelector('.wf-info dd')")
    prep, queued, running, done = page.eval("[...document.querySelectorAll('.wf-column:nth-child(2) .wf-area')]"
                                           ".map(a => a.offsetHeight)")
    assert prep > queued >= 44 and done == running == 44
    assert (queued > 44) == bool(queue)
    column = '.wf-column:nth-child(2)'
    assert page.eval(f"document.querySelectorAll('{column} .wf-dot.prep').length") == prep_count
    order = f"[...document.querySelectorAll('{column} .wf-dot.queued')].map(b => b.dataset.id)"
    assert page.eval(order) == queue[::-1]
    assert page.eval("""(() => {
        const viewport = document.querySelector('.wf-viewport');
        const edge = viewport.getBoundingClientRect().right;
        return edge === $('side').getBoundingClientRect().left + $('side').clientWidth &&
            edge === document.querySelector('.resize-side').getBoundingClientRect().left &&
            viewport.scrollHeight > viewport.clientHeight &&
            [...document.querySelectorAll('.wf-area')].every(a => a.scrollHeight <= a.clientHeight);
    })()""")

    def check_execution_rows(scrolled):
        top, bottom, rows = page.eval("""(() => {
            const rect = element => element.getBoundingClientRect();
            return [rect(document.querySelector('.wf-top')).bottom, rect(document.querySelector('.wf-footer')).top,
                [...document.querySelectorAll('.wf-column')].map(column => {
                    const run = rect(column.querySelector('[data-stage=running] .wf-cell'));
                    return [(run.top + run.bottom) / 2, rect(column.querySelector('[data-stage=done]')).bottom];
                })];
        })()""")
        for i, (center, end) in enumerate(rows):
            if i == 1:
                assert center > (top + bottom) / 2
                assert (center < bottom) == scrolled
            else:
                assert abs(center - (top + bottom) / 2) < 1
            if i != 1 or scrolled:
                assert abs(end - bottom) < 1

    check_execution_rows(scrolled=False)
    suffix = '-queue' if queue else ''
    review_screenshots(page, 'workflow-overflow' + suffix)
    controls = ("['.wf-top-cell', '.wf-plus', '.wf-control']"
                ".map(s => document.querySelector(s).getBoundingClientRect().top)")
    before = page.eval(controls)
    page.eval("document.querySelector('.wf-viewport').scrollTop = 10000")
    scroll_top = "document.querySelector('.wf-viewport').scrollTop"
    page.wait_for(f"{scroll_top} > 0")
    offset = page.eval(scroll_top)
    assert all(abs(a - b) < 1 for a, b in zip(before, page.eval(controls)))
    check_execution_rows(scrolled=True)
    if queue:
        assert page.eval(f"""(() => {{
            const lane = document.querySelector('{column}');
            const head = [...lane.querySelectorAll('.wf-dot.queued')].at(-1);
            const run = lane.querySelector('[data-stage=running]').getBoundingClientRect();
            const gap = run.top - head.getBoundingClientRect().bottom;
            return gap >= 0 && gap < head.offsetHeight;
        }})()""")
    review_screenshots(page, 'workflow-scrolled' + suffix)
    click(page, '.wf-toggle')
    assert page.eval(scroll_top) == 0
    click(page, '.wf-toggle')
    assert page.eval(scroll_top) == offset
    assert page.eval(order) == queue[::-1]


def test_start_with_empty_queue_leaves_prep_idle(board, chrome_page):
    sid = board.create()
    page = chrome_page
    show(board, page)
    click(page, '.wf-control')
    page.wait_for("performance.getEntriesByType('resource').some(e => e.name.endsWith('/api/workflow/flows/start'))")
    page.wait_for("!document.querySelector('.wf-control').disabled")
    assert page.eval("document.querySelector('.wf-control').title") == '开始'
    assert not board.state()['active'] and board.task(sid)['stage'] == 'prep'
    assert not board.fake.requests and not page.exceptions


@pytest.mark.parametrize('auto_commit', [True, False])
def test_create_and_execute(board, chrome_page, auto_commit):
    page = chrome_page
    show(board, page)
    lane = f'.wf-lane[data-flow="{board.flow}"]'
    switch = '.wf-info .wf-auto-worktree .bot-switch'
    click(page, lane)
    page.wait_for(f"document.querySelector('{switch}')?.ariaChecked === 'false'")
    page.wait_for("!!document.querySelector('.wf-info .flow-memory')")
    assert page.eval(f"document.querySelector('{switch}').ariaLabel") == 'AI 独立工作树开发'
    assert page.eval("document.querySelector('.wf-auto-worktree .bot-hint').textContent.includes('提交并合回')")
    click(page, switch)
    page.wait_for(f"document.querySelector('{switch}:enabled')?.ariaChecked === 'true'")
    assert board.state()['aiWorktree'] is True
    review_screenshots(page, 'workflow-auto-worktree')
    click(page, '.wf-plus')
    page.wait_for("view.state?.workflow_stage === 'prep' && !!document.querySelector('.wf-dot')")
    if not auto_commit:
        board.post('edit', id=page.eval('view.session'), auto_commit=False)
    click(page, '.wf-dot', button='right')
    page.wait_for("!!document.querySelector('.wf-menu')")
    assert not page.eval("document.querySelector('.wf-menu').textContent.includes('编辑执行消息')")
    page.eval("[...document.querySelectorAll('.wf-menu button')].find(b=>b.textContent==='排队执行').click()")
    page.wait_for("$('input').disabled && !document.querySelector('.wf-control').disabled")
    assert not board.fake.requests
    mark = "document.querySelector('#checkout-bar .branch .ai-commit-mark')"
    tree_mark = "document.querySelector('#checkout-bar .worktree .ai-worktree-mark')"
    assert not page.eval(f'!!{mark} || !!{tree_mark}')
    release = threading.Event()
    board.fake.script[0] = lambda body: release.wait(15) and [say('done')]
    try:
        click(page, '.wf-control')
        page.wait_for("!!document.querySelector('.wf-dot.running') && $('input').disabled")
        page.eval('freehandPanels.openPanel("flow")')
        page.wait_for("document.querySelector('.wf-message')?.readOnly === false")
        page.eval("document.querySelector('.wf-message').select()")
        page.call('Input.insertText', {'text': '下次执行时补充搜索示例'})
        page.wait_for("document.querySelector('.wf-task .wf-save').textContent === ''")
        assert page.eval("$('input').disabled && view.state.workflow_stage === 'running'")
        ring = "getComputedStyle(document.querySelector('.wf-dot.running span'), '::after')"
        assert page.eval(f"{ring}.animationDuration") == '1.5s'
        assert page.eval("""[...document.querySelectorAll('.wf-dot.running span, .wf-dot.running bdi')]
            .every(el => getComputedStyle(el).transform === 'none')""")
        assert page.eval("getComputedStyle(document.querySelector('.wf-control')).fontSize") == '16.5px'
        page.wait_for(f'!!{tree_mark}?.checkVisibility()')
        assert page.eval(f'!!{mark}?.checkVisibility()') is auto_commit
        assert page.eval("document.querySelector('.wf-auto-commit .switch').ariaChecked") == str(auto_commit).lower()
        assert page.eval("document.querySelector('.wf-auto-commit .switch').disabled")
        assert page.eval("document.querySelector('.wf-task .wf-auto-worktree .switch:disabled').ariaChecked") == 'true'
        review_screenshots(page, 'workflow-running' if auto_commit else 'workflow-worktree-only')
        page.call('Emulation.setEmulatedMedia', {
            'features': [{'name': 'prefers-reduced-motion', 'value': 'reduce'}],
        })
        assert page.eval(f"{ring}.animationName") == 'none'
    finally:
        release.set()
    page.wait_for("!!document.querySelector('.wf-dot.done') && !$('input').disabled")
    page.wait_for(f'!{mark} && !{tree_mark}')
    review_screenshots(page, 'workflow-finished')
    assert page.eval("document.querySelector('.wf-message').value === '下次执行时补充搜索示例'")
    assert board.state()['rows'][0]['run'] == '下次执行时补充搜索示例'
    assert len(board.fake.requests) == 1 and '下次执行时补充搜索示例' not in str(board.fake.requests[0])
    click(page, lane)
    page.wait_for(f"document.querySelector('{switch}')?.ariaChecked === 'true'")
    click(page, switch)
    page.wait_for(f"document.querySelector('{switch}:enabled')?.ariaChecked === 'false'")
    assert not board.state()['aiWorktree'] and not page.exceptions


def test_pause_before_idle_notification_continues_with_next_task(board, chrome_page, delayed_idle):
    from repl_driver import wait_until

    hub = board.client.hub
    board.flow = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    a, b = board.create(), board.create()
    for sid, title in [(a, '检查搜索排序'), (b, '检查结果高亮')]:
        session.set_title(hub.controller(sid).dir, title)
        board.post('edit', id=sid, run=title + '。')
        board.queue(sid)
    board.fake.script[:] = [[say('已核对排序规则，结果符合预期。')], [say('已核对高亮显示。')]]
    page = chrome_page
    show(board, page)
    click(page, f'.wf-dot[data-id="{a}"]')
    page.wait_for(f"view.session === '{a}' && $('input').disabled")
    page.eval('freehandPanels.openPanel("flow")')
    button = f'.wf-controls:has(.wf-lane[data-flow="{board.flow}"]) .wf-control'
    click(page, button)
    wait_until(lambda: board.fake.requests and not hub.controller(a).busy)
    page.wait_for("!!document.querySelector('.wf-dot.running') && !view.state.busy")
    click(page, button)
    page.wait_for("!!document.querySelector('.wf-dot.done') && !!document.querySelector('.wf-task dd.done')")
    assert page.eval("!$('input').disabled && !!document.querySelector('.wf-control.held')")
    delayed_idle()
    assert board.task(b)['stage'] == 'queued' and len(board.fake.requests) == 1
    review_screenshots(page, 'workflow-paused-after-reply')
    click(page, button)
    wait_until(lambda: len(board.fake.requests) == 2 and not hub.controller(b).busy)
    assert board.fake.requests[1]['input'][-1]['content'][-1]['text'].endswith('检查结果高亮。')
    delayed_idle()
    page.wait_for("document.querySelectorAll('.wf-dot.done').length === 2 && !$('input').disabled")
    flow = next(f for f in board.flows() if f['id'] == board.flow)
    assert not flow['active'] and not flow['held'] and not page.exceptions


def test_workflow_retry_clears_only_its_own_notice(board, chrome_page):
    page = chrome_page
    sid = board.create()
    board.queue(sid)
    other = board.post('add', directory='other', branch='other', **board.source)['id']
    show(board, page)
    busy = board.client.hub.controller(sid)
    busy.busy = True
    try:
        click(page, '.wf-control')
        page.wait_for("$('notice').textContent.includes('正忙')")
    finally:
        busy.busy = False
    assert not board.fake.requests
    click(page, f'.wf-controls:has([data-flow="{other}"]) .wf-control')
    page.wait_for("document.querySelectorAll('.wf-control:enabled').length === 2")
    assert page.eval("$('notice').textContent.includes('正忙')")
    click(page, '.wf-control')
    page.wait_for("!!document.querySelector('.wf-dot.done')")
    assert page.eval("$('notice').hidden")
    page.eval("notice('其他操作的提示')")
    click(page, '.wf-control')
    page.wait_for("!document.querySelector('.wf-control').disabled")
    assert page.eval("$('notice').textContent === '其他操作的提示'")
    assert len(board.fake.requests) == 1 and not page.exceptions


def test_busy_flow_task_keeps_draft_instead_of_steering_or_queuing(board, chrome_page):
    page = chrome_page
    board.flow = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    sid = board.create()
    c = board.client.hub.controller(sid)
    session.set_title(c.dir, '检查搜索排序')
    release = threading.Event()
    board.fake.script[0] = lambda body: release.wait(30) and [say('已核对排序规则。')]
    show(board, page)
    click(page, f'.wf-dot[data-id="{sid}"]')
    page.wait_for(f"view.session === '{sid}' && view.state.workflow_stage === 'prep'")
    try:
        assert '排队' not in page.eval("$('send').title")
        page.eval("setInput('请核对搜索结果的排序规则。')")
        click(page, '#send')
        page.wait_for('view.state.busy && !input.disabled')
        page.eval('input.focus()')
        page.call('Input.insertText', {'text': '再检查同分时的排序。'})
        for modifier in (0, 2, 4):
            key(page, 'Enter', modifiers=modifier)
            assert page.eval("input.value === '再检查同分时的排序。' && $('send').classList.contains('stop')")
        assert page.eval("!$('send').disabled && $('outbox').hidden && !view.state.stopping")
        review_screenshots(page, 'workflow-busy-draft')
    finally:
        release.set()
    page.wait_for("!view.state.busy && !$('send').classList.contains('stop')")
    assert page.eval('input.value') == '再检查同分时的排序。'
    assert len(board.fake.requests) == 1
    key(page, 'Enter')
    page.wait_for("!view.state.busy && !input.value && log.textContent.includes('next')")
    assert len(board.fake.requests) == 2 and not page.exceptions


def test_pause_allows_queue_messages_and_continue_returns_to_the_same_task(board, chrome_page):
    from repl_driver import wait_until

    page = chrome_page
    flow = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    a, b = [board.post('create', flow=flow)['id'] for _ in range(2)]
    for sid, title in ((a, '优化搜索排序'), (b, '更新搜索说明')):
        session.set_title(board.client.hub.controller(sid).dir, title)
        board.post('move', flow=flow, id=sid, stage='queued')
    board.post('edit', flow=flow, id=a, run='优化搜索排序，并补充测试。')
    show(board, page)
    click(page, f'.wf-dot[data-id="{b}"]')
    page.wait_for(f"view.session === '{b}' && $('input').disabled")
    button = '.wf-controls:has(.wf-lane[data-flow="' + flow + '"]) .wf-control'
    first, second = threading.Event(), threading.Event()
    board.fake.script[:] = [lambda body: first.wait(25) and [say('first')],
                            lambda body: second.wait(25) and [say('second')]]
    try:
        click(page, button)
        page.wait_for("!!document.querySelector('.wf-dot.running')")
        page.wait_for("view.state.workflow_stage === 'queued' && $('input').disabled")
        wait_until(lambda: len(board.fake.requests) == 1)
        click(page, button)
        page.wait_for("!!document.querySelector('.wf-dot.stopped') && !$('input').disabled")
        assert page.eval("document.querySelector('.wf-stop path').getAttribute('d') === ICONS.pause")
        first.set()
        page.wait_for("!$('hint').textContent && !$('attach').disabled")
        review_screenshots(page, 'workflow-queue-paused')
        click(page, f'.wf-dot[data-id="{a}"]')
        page.wait_for(f"view.session === '{a}' && !view.state?.busy && !$('input').disabled")
        page.eval('freehandPanels.openPanel("flow")')
        page.wait_for("!!document.querySelector('.wf-task dd.stopped')")
        page.eval("document.querySelector('.wf-message').select()")
        page.call('Input.insertText', {'text': '下次执行时补充搜索结果分组测试。'})
        page.wait_for("document.querySelector('.wf-task .wf-save').textContent === ''")
        page.eval("setInput('改为按相关性排序，继续处理。')")
        click(page, '#send')
        wait_until(lambda: len(board.fake.requests) == 2)
        page.wait_for("view.state.busy && !!document.querySelector('.wf-control.held')")
        review_screenshots(page, 'workflow-manual-paused')
        click(page, button)
        page.wait_for(f"document.querySelector('.wf-dot.running')?.dataset.id === '{a}' && $('input').disabled")
        assert page.eval(f"document.querySelector('.wf-dot.queued').dataset.id === '{b}'")
        page.wait_for("!!document.querySelector('.wf-task dd.running')")
        assert page.eval("!document.querySelector('.wf-message').readOnly && !view.state.queued.length")
        review_screenshots(page, 'workflow-resumed')
        click(page, f'.wf-dot[data-id="{b}"]')
        page.wait_for(f"view.session === '{b}' && $('input').disabled")
    finally:
        first.set()
        second.set()
    page.wait_for("document.querySelectorAll('.wf-dot.done').length === 2 && !$('input').disabled")
    assert len(board.fake.requests) == 3 and not page.exceptions


def test_done_composer_follows_its_flow_without_losing_the_draft(board, chrome_page):
    page = chrome_page
    board.flow = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    running, done = board.create(), board.create()
    session.set_title(board.client.hub.controller(running).dir, '优化搜索排序')
    session.set_title(board.client.hub.controller(done).dir, '更新搜索说明')
    board.post('move', id=done, stage='done')
    board.queue(running)
    show(board, page)
    click(page, f'.wf-dot[data-id="{done}"]')
    page.wait_for(f"view.session === '{done}' && view.state?.workflow_stage === 'done' && !$('input').disabled")
    page.eval("setInput('补充搜索示例')")
    button = f'.wf-controls:has(.wf-lane[data-flow="{board.flow}"]) .wf-control'
    first, second = threading.Event(), threading.Event()
    board.fake.script[:] = [lambda body: first.wait(20) and [say('first')],
                            lambda body: second.wait(20) and [say('second')]]
    try:
        click(page, button)
        page.wait_for("!!document.querySelector('.wf-dot.running') && $('input').disabled")
        assert page.eval("$('send').disabled && $('attach').disabled && $('hint').innerText.includes('暂停后')")
        review_screenshots(page, 'workflow-done-locked')
        click(page, button)
        page.wait_for("!!document.querySelector('.wf-dot.stopped') && !$('input').disabled")
        first.set()
        assert page.eval("!$('hint').textContent && !$('send').disabled && !$('attach').disabled")
        review_screenshots(page, 'workflow-done-paused')
        page.wait_for("!!document.querySelector('.wf-control.held')")
        click(page, button)
        page.wait_for("!!document.querySelector('.wf-dot.running') && $('input').disabled")
    finally:
        first.set()
        second.set()
    page.wait_for("document.querySelectorAll('.wf-dot.done').length === 2 && !$('input').disabled")
    assert page.eval("$('input').value === '补充搜索示例' && !$('send').disabled && !$('hint').textContent")
    assert not page.exceptions


def test_queue_runs_from_bottom_and_moves_in_screen_order(board, chrome_page):
    from test_web_conversation_tree import drag

    page = chrome_page
    board.flow = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    a, b, c, d = [board.create() for _ in range(4)]
    titles = ('A 优化搜索排序', 'B 关键词高亮', 'C 搜索结果分组', 'D 更新搜索说明')
    for sid, title in zip((a, b, c, d), titles):
        session.set_title(board.client.hub.controller(sid).dir, title)
        board.post('edit', id=sid, run='执行 ' + title[0])
        board.queue(sid)
    order = "[...document.querySelectorAll('.wf-dot.queued')].map(b => b.title[0]).join('')"
    head = f'.wf-dot[data-id="{b}"]'
    tail = f'.wf-dot[data-id="{d}"]'

    def move(label, expected):
        click(page, head, button='right')
        page.eval(f"[...document.querySelectorAll('.wf-menu button')].find(b => b.textContent === '{label}').click()")
        page.wait_for(f"{order} === '{expected}'")

    finish_a = threading.Event()
    board.fake.script[0] = lambda body: finish_a.wait(30) and [say('A 完成')]
    try:
        show(board, page)
        assert page.eval(order) == 'DCBA'
        click(page, '.wf-controls:nth-of-type(2) .wf-control')
        page.wait_for(f"{order} === 'DCB' && document.querySelector('.wf-dot.running')?.title.startsWith('A')")
        click(page, head)
        page.wait_for(f"view.session === '{b}' && view.state.workflow_stage === 'queued'")
        page.eval('freehandPanels.openPanel("flow")')
        page.wait_for("document.querySelector('.wf-task')?.textContent.includes('第 1 位')")
        assert page.eval("""(() => {
            const queued = [...document.querySelectorAll('.wf-dot.queued')].map(el => el.getBoundingClientRect());
            const run = document.querySelector('.wf-dot.running').getBoundingClientRect();
            return queued[0].top < queued[1].top && queued[1].top < queued[2].top &&
                queued[2].bottom < run.top && run.top - queued[2].bottom < queued[2].height;
        })()""")
        review_screenshots(page, 'workflow-queue-bottom')
        move('上移', 'DBC')
        move('下移', 'DCB')
        move('移到队尾', 'BDC')
        move('移到队首', 'DCB')
        assert drag(page, head, tail, .1)
        page.wait_for(f"{order} === 'BDC'")
        assert drag(page, head, f'.wf-dot[data-id="{c}"]', .9)
        page.wait_for(f"{order} === 'DCB'")
    finally:
        finish_a.set()
    page.wait_for("document.querySelectorAll('.wf-dot.done').length === 4")
    sent = [r['input'][-1]['content'][-1]['text'].splitlines()[-1] for r in board.fake.requests]
    assert sent == ['执行 A', '执行 B', '执行 C', '执行 D'] and not page.exceptions


def test_waiting_hourglass_only_on_the_busy_queue_head(board, chrome_page):
    from repl_driver import wait_until

    page = chrome_page
    board.flow = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    a, b, c = [board.create() for _ in range(3)]
    for sid, title in ((a, 'A 搜索排序'), (b, 'B 关键词高亮'), (c, 'C 结果分组')):
        session.set_title(board.client.hub.controller(sid).dir, title)
    board.queue(a)
    first, manual, second = threading.Event(), threading.Event(), threading.Event()
    board.fake.script[:] = [lambda body: first.wait(30) and [say('A 完成')],
                            lambda body: manual.wait(30) and [say('检查完成')],
                            lambda body: second.wait(30) and [say('B 完成')], [say('C 完成')]]
    try:
        board.post('start')
        wait_until(lambda: board.fake.requests)
        board.client.hub.controller(b).send('先检查关键词匹配范围。')
        wait_until(lambda: len(board.fake.requests) == 2)
        board.queue(b)
        board.queue(c)
        show(board, page)
        click(page, f'.wf-dot[data-id="{b}"]')
        page.wait_for(f"view.session === '{b}' && !!document.querySelector('.wf-dot.running')")
        assert not page.eval("!!document.querySelector('.wf-wait')")
        first.set()
        page.wait_for("!!document.querySelector('.wf-dot.done') && !document.querySelector('.wf-dot.running')")
        assert page.eval("[...document.querySelectorAll('.wf-dot:has(.wf-wait)')].map(b => b.dataset.id)") == [b]
        assert page.eval("document.querySelector('.wf-dot.queued:has(.wf-wait)').title").endswith('等待当前对话处理完成')
        assert page.eval("document.querySelector('.wf-wait path').getAttribute('d') === ICONS.hourglass")
        review_screenshots(page, 'workflow-waiting-head')
        manual.set()
        page.wait_for(f"document.querySelector('.wf-dot.running')?.dataset.id === '{b}'")
        assert not page.eval("!!document.querySelector('.wf-wait')")
    finally:
        first.set()
        manual.set()
        second.set()
    page.wait_for("document.querySelectorAll('.wf-dot.done').length === 3")
    assert len(board.fake.requests) == 4 and not page.exceptions


def test_interrupted_queue_marks_d_and_stops_in_front_of_c_and_b(board, chrome_page):
    from repl_driver import wait_until

    page = chrome_page
    board.flow = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    a, d, c, b = [board.create() for _ in range(4)]
    for sid, title in [(a, 'A 优化搜索排序'), (d, 'D 关键词高亮'), (c, 'C 搜索结果分组'), (b, 'B 更新搜索说明')]:
        session.set_title(board.client.hub.controller(sid).dir, title)
    board.queue(a)
    board.post('edit', id=d, run='为搜索结果添加关键词高亮，并验证中英文混合搜索。')
    running, manual = threading.Event(), threading.Event()
    board.fake.script[:] = [lambda body: running.wait(30) and [say('A 已完成')],
                            lambda body: manual.wait(30) and [say('interrupted')], [say('D 已恢复')]]
    controller = board.client.hub.controller(d)
    try:
        board.post('start')
        wait_until(lambda: board.fake.requests)
        controller.send('先检查关键词高亮的匹配范围。')
        wait_until(lambda: len(board.fake.requests) == 2)
        for sid in (d, c, b):
            board.queue(sid)
        show(board, page)
        click(page, f'.wf-dot[data-id="{d}"]')
        page.wait_for(f"view.session === '{d}' && view.state.workflow_stage === 'queued'")
        page.eval('freehandPanels.openPanel("flow")')
        page.wait_for("document.querySelector('.wf-task')?.textContent.includes('第 1 位')")
        assert page.eval("!document.querySelector('.wf-dot.queued .wf-stop')")
        controller.interrupt()
        manual.set()
        page.wait_for("document.querySelector('.wf-task dd.blocked')?.textContent.includes('轮到此项时暂停')")
        badge = f'.wf-dot.queued[data-id="{d}"] .wf-stop path'
        page.wait_for(f"document.querySelector('{badge}')?.getAttribute('d') === ICONS.exclamation")
        assert page.eval(f"document.querySelector('.wf-dot.running').dataset.id === '{a}'")
        review_screenshots(page, 'workflow-queue-interrupted')
    finally:
        running.set()
        manual.set()
    page.wait_for("!!document.querySelector('.wf-control.held') && !$('input').disabled")
    page.wait_for("document.querySelector('.wf-task dd.blocked')?.textContent.includes('正常回复')")
    queue = "[...document.querySelectorAll('.wf-dot.queued')].map(b => b.dataset.id)"
    assert page.eval(queue) == [b, c, d] and len(board.fake.requests) == 2
    assert not page.eval("!!document.querySelector('.wf-dot.running, .wf-dot.stopped')")
    review_screenshots(page, 'workflow-queue-held')
    controller.send('继续检查。')
    page.wait_for("!document.querySelector('.wf-dot.queued .wf-stop, .wf-task dd.blocked')")
    assert page.eval(queue) == [b, c, d] and page.eval("!!document.querySelector('.wf-control.held')")
    assert not page.exceptions


@pytest.mark.parametrize('status, label, detail', [
    ('error', '执行失败', '服务暂时不可用'), ('interrupted', '已中断', '连接中断'),
])
def test_stopped_turn_shows_reason_and_leaves_next_task_queued(board, chrome_page, monkeypatch, status, label, detail):
    page = chrome_page
    flow = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    first, second = (board.post('create', flow=flow)['id'] for _ in range(2))
    for sid, title in [(first, '优化搜索排序'), (second, '更新搜索说明')]:
        session.set_title(board.client.hub.controller(sid).dir, title)
        board.post('move', flow=flow, id=sid, stage='queued')
    controller = board.client.hub.controller(first)

    def fail_turn(*args):
        controller.emit(dict(type='turn_end', status=status, summary=detail))
        return False

    monkeypatch.setattr(controller, 'turn', fail_turn)
    show(board, page)
    click(page, f'.wf-lane[data-flow="{flow}"]')
    click(page, f'.wf-controls:has(.wf-lane[data-flow="{flow}"]) .wf-control')
    page.wait_for("document.querySelector('.wf-dot.stopped .wf-stop path')?.getAttribute('d') === ICONS.exclamation")
    assert page.eval("document.querySelector('.wf-dot.queued').dataset.id") == second
    assert page.eval("document.querySelector('.wf-dot.stopped').title.split('\\n').slice(-2)") == [label, detail]
    click(page, '.wf-dot.stopped')
    page.wait_for("view.state?.workflow_stage === 'stopped'")
    page.eval('freehandPanels.openPanel("flow")')
    page.wait_for(f"document.querySelector('.wf-task')?.textContent.includes('{detail}')")
    assert page.eval("document.querySelector('.wf-task dd.stopped').textContent") == label
    review_screenshots(page, 'workflow-stopped' if status == 'error' else 'workflow-interrupted')
    assert not board.fake.requests and not page.exceptions


def test_pinned_management_area(board, chrome_page):
    page = chrome_page
    other = board.post('add', directory='other', branch='other', **board.source)['id']
    a, b, task = (board.create() for _ in range(3))
    for sid, title in ((a, '流管理'), (b, '任务派发'), (task, '修复登录')):
        session.set_title(board.client.hub.controller(sid).dir, title)
    board.queue(task)
    show(board, page)
    assert not page.eval("document.querySelector('[data-stage=pinned]')")

    def menu(sid):
        click(page, f'.wf-dot[data-id="{sid}"]', button='right')
        return page.eval("[...document.querySelectorAll('.wf-menu button')].map(b => b.textContent)")

    def choose(items, label):
        click(page, f'.wf-menu button:nth-of-type({items.index(label) + 1})')

    queue = menu(task)
    assert '移到队首' in queue and '置顶' not in queue
    for sid in (a, b):
        prep = menu(sid)
        assert '置顶' in prep and '移到本区第一' in prep
        choose(prep, '置顶')
        page.wait_for(f'!!document.querySelector(`.wf-dot.pinned[data-id="{sid}"]`)')
    assert page.eval("[...document.querySelectorAll('.wf-dot.pinned')].map(b => b.dataset.id)") == [b, a]
    assert page.eval("document.querySelector('[data-stage=pinned]').nextElementSibling.dataset.stage") == 'prep'
    assert page.eval(f'!document.querySelector(`[data-stage=pinned] [data-flow="{other}"]`)')
    assert page.eval("!document.querySelector('.wf-dot.prep') && !document.querySelector('.wf-dot.pinned').draggable")
    click(page, f'.wf-dot.pinned[data-id="{a}"]')
    page.wait_for(f"view.session === '{a}' && !$('input').disabled")
    page.eval('freehandPanels.openPanel("flow")')
    page.wait_for("document.querySelector('.wf-task dd.pinned')?.textContent === '置顶'")
    assert page.eval("!document.querySelector('.wf-message').checkVisibility()")
    assert page.eval("!document.querySelector('.wf-auto-commit').checkVisibility()")
    assert page.eval("!document.querySelector('.wf-task .wf-auto-worktree').checkVisibility()")
    assert not page.eval("document.querySelector('.wf-composer textarea')?.checkVisibility()")
    review_screenshots(page, 'workflow-pinned')
    click(page, '.wf-archive')
    assert_summary_fills(page)
    click(page, '.wf-archive')
    for sid in (b, a):
        pinned = menu(sid)
        assert set(pinned) == {'打开', '取消置顶', '归档', '重命名', '删除'}
        choose(pinned, '取消置顶')
        page.wait_for(f'!!document.querySelector(`.wf-dot.prep[data-id="{sid}"]`)')
    assert page.eval("!document.querySelector('[data-stage=pinned]')")
    page.wait_for("document.querySelector('.wf-task dd.prep')?.textContent === '准备'")
    page.wait_for("document.querySelector('.wf-composer textarea')?.checkVisibility()")
    assert not board.fake.requests and not page.exceptions


def test_workflow_pin_controls_commands_and_scheduling_without_reopening(board, chrome_page):
    page, sid = chrome_page, board.create()
    session.set_title(board.client.hub.controller(sid).dir, '管理搜索任务')
    show(board, page)
    click(page, '.wf-dot.prep')
    page.wait_for(f"view.session === '{sid}' && view.commands.some(c => c.name === 'review')")
    commands = "view.commands.filter(c => ['wait', 'dispatch', 'worktree'].includes(c.name)).length"
    assert page.eval(commands) == 0
    page.eval('freehandPanels.openPanel("scheduler")')
    page.wait_for("document.querySelector('.wake-panel')?.innerText.includes('置顶')")
    assert not page.eval("!!document.querySelector('.wake-panel button.ink')")
    board.post('pin', id=sid)
    page.wait_for(f"{commands} === 3 && !!document.querySelector('.wake-panel button.ink')")
    click(page, '.wake-panel button.ink')
    page.eval("document.querySelector('.wake-form textarea').value = '检查结果'")
    page.eval("setInput('/wait 检查结果'); grow()")
    board.post('unpin', id=sid)
    page.wait_for(f"{commands} === 0 && view.commands.some(c => c.name === 'review')")
    assert page.eval("document.querySelector('.wake-form button[type=submit]').disabled")
    assert page.eval("document.querySelector('.wake-form textarea').value") == '检查结果'
    assert page.eval("input.value") == '/wait 检查结果'
    for command in ('/wait 检查结果', '/dispatch 分工', '/worktree 分支'):
        page.eval(f"setInput('{command}'); grow()")
        click(page, '#send')
        page.wait_for(f"$('notice').innerText.includes('{command.split()[0]}') && $('notice').innerText.includes('置顶')")
        assert page.eval('input.value') == command
    assert not board.fake.requests and not page.exceptions


def test_idle_board_follows_another_window_and_background_manager(board, chrome_page):
    page, hub = chrome_page, board.client.hub
    manager, sid = board.create(), board.create()
    board.post('pin', id=manager)
    session.set_title(hub.controller(sid).dir, '确认排序方案')
    show(board, page)
    click(page, '.wf-dot.prep')
    page.wait_for(f"view.session === '{sid}' && view.state?.workflow_stage === 'prep'")
    page.eval("setInput('保留此草稿')")
    board.queue(sid)
    queued = f'document.querySelector(`.wf-dot.queued[data-id="{sid}"]`)'
    page.wait_for(f'view.state.workflow_locked && !!{queued}')
    assert not hub.workflow.active
    review_screenshots(page, 'flow-task-other-window')
    board.post('move', id=sid, stage='prep')
    page.wait_for(f'!view.state.workflow_locked && !{queued}')

    parent = hub.controller(manager)
    parent.busy = True
    parent.checkout_turn = object()
    try:
        task = hub.workbench.post('flow', dict(session=manager, op='create', title='检查结果高亮'))['id']
        page.wait_for(f'!!document.querySelector(`.wf-dot.prep[data-id="{task}"]`)')
        hub.workbench.post('flow', dict(session=manager, op='queue', target=task))
        page.wait_for(f'!!document.querySelector(`.wf-dot.queued[data-id="{task}"]`)')
    finally:
        parent.busy = False
        parent.checkout_turn = None
    session.set_title(hub.controller(task).dir, '调整高亮颜色')
    page.eval("dispatchEvent(new Event('focus'))")
    page.wait_for(f'document.querySelector(`.wf-dot.queued[data-id="{task}"]`)?.title === "调整高亮颜色"')
    assert page.eval(f"view.session === '{sid}' && input.value === '保留此草稿'")
    assert not board.fake.requests and not page.exceptions


def test_other_window_archives_and_restores_without_losing_draft(board, chrome_page):
    page = chrome_page
    sid = board.create()
    show(board, page)
    click(page, '.wf-dot.prep')
    page.wait_for(f"view.session === '{sid}' && !!view.state?.workflow_stage")
    page.eval("setInput('保留未发送的草稿')")
    board.client.hub.flag(sid, 'archived', True)
    page.wait_for("view.state.archived && document.querySelector('.wf-archive').title.endsWith('1')", timeout=4)
    assert page.eval("!document.querySelector('.wf-dot.prep') && input.disabled")
    click(page, '.wf-archive')
    page.wait_for("!!document.querySelector('.wf-dot.archive')")
    board.client.hub.flag(sid, 'archived', False)
    page.wait_for("!view.state.archived && !document.querySelector('.wf-dot.archive')", timeout=4)
    click(page, '.wf-archive')
    page.wait_for(f"document.querySelector('.wf-dot.prep')?.dataset.id === '{sid}'")
    assert page.eval("!input.disabled && input.value === '保留未发送的草稿'")
    assert not board.fake.requests and not page.exceptions


def test_idle_board_follows_peer_rename_delete_and_trash_restore(board, chrome_page):
    page = chrome_page
    sid = board.create()
    current = show(board, page)
    task = f'document.querySelector(`.wf-dot[data-id="{sid}"]`)'
    assert board.client.request(f'/api/sessions/{sid}/title', {'title': '确认新标题'})[0] == 200
    page.wait_for(f"{task}?.title === '确认新标题'", timeout=4)
    assert board.client.request(f'/api/sessions/{sid}/delete', {})[0] == 200
    page.wait_for(f'!{task}', timeout=4)
    assert board.client.request('/api/workbench/restore', {'id': sid})[0] == 200
    page.wait_for(f"{task}?.classList.contains('prep')", timeout=4)
    assert page.eval(f"view.session === '{current}'") and not page.exceptions


@pytest.mark.parametrize('running', [False, True])
def test_other_window_adds_and_removes_flow(board, chrome_page, delayed_idle, running):
    page = chrome_page
    if running:
        board.queue(board.create())
        board.post('start')
    show(board, page)
    other = board.post('add', directory='extra', branch='extra', **board.source)['id']
    lane = f'document.querySelector(`.wf-lane[data-flow="{other}"]`)'
    page.wait_for(f'!!{lane}', timeout=4)
    board.post('delete', flow=other)
    page.wait_for(f'!{lane}', timeout=4)
    if running:
        delayed_idle()
    assert not page.exceptions


def test_pinned_flow_commands_refresh_idle_board_without_switching_tasks(board, chrome_page):
    page, hub = chrome_page, board.client.hub
    manager = board.create()
    session.set_title(hub.controller(manager).dir, '任务管理')
    board.post('pin', id=manager)
    other = board.post('add', directory='docs', branch='docs', **board.source)['id']
    session.set_title(hub.controller(board.post('create', flow=other)['id']).dir, '更新文档')
    show(board, page)
    click(page, '.wf-dot.pinned')
    page.wait_for(f"view.session === '{manager}' && !$('input').disabled")
    started, release = threading.Event(), threading.Event()

    def hold(_):
        started.set()
        release.wait(30)
        return [say('已将「搜索建议」加入本流队尾，尚未启动。')]

    board.fake.script[0] = hold
    try:
        page.eval("setInput('在本流新建「搜索建议」并排队，不要启动。'); $('send').click()")
        assert started.wait(10)
        task = hub.workbench.post('flow', dict(session=manager, op='create', title='搜索建议'))['id']
        page.wait_for(f'document.querySelector(`.wf-dot.prep[data-id="{task}"]`)?.title === "搜索建议"')
        hub.workbench.post('flow', dict(session=manager, op='queue', target=task))
        page.wait_for(f'!!document.querySelector(`.wf-dot.queued[data-id="{task}"]`)')
    finally:
        release.set()
    page.wait_for('!view.state.busy')
    assert page.eval(f"view.session === '{manager}' && view.state.read_only")
    assert len(board.fake.requests) == 1 and not page.exceptions
    review_screenshots(page, 'workflow-manager')


def test_pinned_manager_requeues_starts_and_pauses_on_open_board(board, chrome_page):
    page, hub = chrome_page, board.client.hub
    manager, first, second = (board.create() for _ in range(3))
    for sid, title in zip((manager, first, second), ('任务管理', '复查注册流程', '补充接口测试')):
        session.set_title(hub.controller(sid).dir, title)
    board.post('pin', id=manager)
    board.queue(second)
    show(board, page)
    click(page, '.wf-dot.pinned')
    page.wait_for(f"view.session === '{manager}' && !$('input').disabled")
    managing, running, release = threading.Event(), threading.Event(), threading.Event()

    def hold(event, reply):
        event.set()
        release.wait(30)
        return [say(reply)]

    def command(op, **data):
        hub.workbench.post('flow', dict(session=manager, op=op, **data))

    board.fake.script[:] = [lambda _: hold(managing, '已调整排队顺序，启动后暂停了本流。'),
                            lambda _: hold(running, '检查完成')]
    try:
        page.eval("setInput('把注册流程移到结束区，再改为检查手机号注册并排到队首。启动后暂停本流。'); $('send').click()")
        assert managing.wait(10)
        command('move', target=first, stage='done')
        page.wait_for(f'!!document.querySelector(`.wf-dot.done[data-id="{first}"]`)')
        command('queue', target=first, front=True, run='检查手机号注册')
        page.wait_for(f"[...document.querySelectorAll('.wf-dot.queued')].at(-1)?.dataset.id === '{first}'")
        command('start')
        assert running.wait(10)
        page.wait_for(f"document.querySelector('.wf-dot.running')?.dataset.id === '{first}'")
        command('pause')
        page.wait_for("!!document.querySelector('.wf-dot.stopped') && !!document.querySelector('.wf-control.held')")
    finally:
        release.set()
    page.wait_for('!view.state.busy')
    assert page.eval(f"view.session === '{manager}'")
    assert page.eval("document.querySelector('.wf-dot.queued').dataset.id") == second
    assert not page.exceptions
    review_screenshots(page, 'workflow-manager-paused')


def test_drag_order_and_restore_archive(board, chrome_page):
    from test_web_conversation_tree import drag

    page = chrome_page
    a, b = board.create(), board.create()
    other = board.post('add', directory='other', branch='other', **board.source)['id']
    show(board, page)
    first, second = (f'.wf-dot[data-id="{sid}"]' for sid in (a, b))
    assert drag(page, second, first, .1)
    page.wait_for(f"document.querySelector('.wf-dot').dataset.id === '{b}'")
    assert not drag(page, second, '[data-stage=running] .wf-cell')
    assert drag(page, second, '[data-stage=queued] .wf-cell')
    page.wait_for("!!document.querySelector('.wf-dot.queued')")
    assert drag(page, second, '.wf-toggle')
    page.wait_for("!document.querySelector('.wf-dot.queued') && "
                  "document.querySelector('.wf-toggle').title.endsWith('1')")
    click(page, '.wf-toggle')
    page.wait_for("!!document.querySelector('.wf-dot.archive') && !document.querySelector('.wf-dot.prep')")
    assert not drag(page, second, f'[data-stage=prep] [data-flow="{other}"]')
    assert drag(page, second, '[data-stage=prep] .wf-cell')
    page.wait_for("!document.querySelector('.wf-dot.archive')")
    click(page, '.wf-toggle[aria-expanded=true]')
    assert page.eval("document.querySelectorAll('.wf-dot.prep').length") == 2
    assert not board.fake.requests


def test_flow_archive_requires_idle_then_locks_the_composer(board, chrome_page):
    page = chrome_page
    board.flow = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    done, queued = board.create(), board.create()
    session.set_title(board.client.hub.controller(done).dir, '更新搜索说明')
    session.set_title(board.client.hub.controller(queued).dir, '优化搜索排序')
    board.post('move', id=done, stage='done')
    board.queue(queued)
    show(board, page)
    click(page, '.wf-dot.done')
    page.wait_for(f"view.session === '{done}' && !$('input').disabled")
    release = threading.Event()
    board.fake.script[0] = lambda body: release.wait(20) and [say('已核对搜索说明，示例与实际结果一致。')]

    def archive():
        click(page, '#more')
        page.wait_for("[...document.querySelectorAll('.pop button')].some(b => b.textContent === '归档')")
        page.eval("[...document.querySelectorAll('.pop button')].find(b => b.textContent === '归档').click()")

    try:
        page.eval("setInput('请核对搜索说明中的示例。')")
        click(page, '#send')
        page.wait_for('view.state.busy')
        archive()
        page.wait_for("$('notice').textContent.includes('停止后再归档')")
        assert page.eval("view.state.busy && !view.state.archived && !!document.querySelector('.wf-dot.done')")
        review_screenshots(page, 'workflow-archive-busy')
    finally:
        release.set()
    page.wait_for('!view.state.busy')
    page.eval("setInput('补充排序示例')")
    archive()
    page.wait_for('view.state.archived && view.state.input_locked && !document.querySelector(".wf-dot.done")')
    assert page.eval("$('input').disabled && $('send').disabled && $('attach').disabled && $('read-only').disabled")
    assert page.eval("$('input').value === '补充排序示例' && $('notice').hidden")
    assert len(board.fake.requests) == 1 and not page.exceptions


@pytest.mark.parametrize('stage', ['queued', 'done'])
def test_refresh_after_cli_archive_syncs_open_flow_task(board, chrome_page, monkeypatch, stage):
    from freehand import cli

    page = chrome_page
    board.flow = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    sid = board.create()
    c = board.client.hub.controller(sid)
    session.set_title(c.dir, '更新搜索说明')
    board.post('move', id=sid, stage=stage)
    board.post('edit', id=sid, run='补充搜索结果高亮测试。')
    monkeypatch.setenv('FREEHAND_SESSION', str(c.dir))
    show(board, page)
    click(page, f'.wf-dot.{stage}')
    page.wait_for(f"view.session === '{sid}' && view.state?.workflow_stage === '{stage}'")
    page.eval('freehandPanels.openPanel("flow")')
    page.wait_for(f"!!document.querySelector('.wf-task dd.{stage}')")
    if stage == 'done':
        page.eval("setInput('请补充一个排序示例。')")
    assert cli.main(['conversation', 'archive', sid]) == 0
    refresh = '#workflow .side-tools > button[aria-label=刷新流]'
    if stage == 'queued':
        click(page, '.wf-archive')
        click(page, refresh)
        page.wait_for("!!document.querySelector('.wf-dot.archive')")
        page.wait_for("view.state.archived && !!document.querySelector('.wf-task dd.archive')", timeout=3)
        assert page.eval("$('title').classList.contains('archived') && $('input').disabled && "
                         "$('input').placeholder.includes('取消归档') && $('attach').disabled")
        assert c.agent.cfg['input_locked'] and c.workflow_stage == 'prep'
        review_screenshots(page, 'workflow-cli-archived')
        click(page, '.wf-archive')
    # A complete archive/restore between refreshes must also reset a writable task.
    assert cli.main(['conversation', 'unarchive', sid]) == 0
    click(page, refresh)
    page.wait_for("!!document.querySelector('.wf-dot.prep')")
    page.wait_for("view.state.workflow_stage === 'prep' && !!document.querySelector('.wf-task dd.prep')", timeout=3)
    assert page.eval("view.state.read_only && !view.state.archived && !$('input').disabled && !$('attach').disabled")
    assert page.eval("document.querySelector('.wf-message').value") == '补充搜索结果高亮测试。'
    assert c.workflow_stage == 'prep' and c.agent.cfg['read_only'] and not c.agent.cfg.get('input_locked')
    if stage == 'done':
        assert page.eval("$('input').value") == '请补充一个排序示例。'
    review_screenshots(page, f'workflow-cli-{stage}-restored')
    assert not board.fake.requests and not page.exceptions


def test_session_menu_restores_to_prep_before_the_queue_runs(board, chrome_page):
    page = chrome_page
    board.flow = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    a, b, c = [board.create() for _ in range(3)]
    for sid, title in [(a, 'A 优化搜索排序'), (b, 'B 关键词高亮'), (c, 'C 搜索结果分组')]:
        session.set_title(board.client.hub.controller(sid).dir, title)
        board.queue(sid)
    board.client.hub.flag(a, 'archived', True)
    show(board, page)
    click(page, '.wf-toggle')
    click(page, '.wf-dot.archive')
    page.wait_for(f"view.session === '{a}' && view.state.archived")
    page.eval('freehandPanels.openPanel("flow")')
    page.wait_for("!!document.querySelector('.wf-task dd.archive')")
    assert page.eval("$('input').disabled && $('input').placeholder.includes('取消归档') && $('attach').disabled")
    review_screenshots(page, 'workflow-archive-locked')
    click(page, '#more')
    page.wait_for("[...document.querySelectorAll('.pop button')].some(b=>b.textContent === '取消归档')")
    page.eval("[...document.querySelectorAll('.pop button')].find(b => b.textContent === '取消归档').click()")
    page.wait_for("!view.state.archived && !document.querySelector('.wf-dot.archive')")
    page.wait_for("!!document.querySelector('.wf-task dd.prep') && !$('input').disabled")
    assert page.eval("view.state.read_only && !view.state.input_locked && !$('input').placeholder.includes('取消归档')")
    click(page, '.wf-toggle')
    assert page.eval("document.querySelector('.wf-dot.prep').dataset.id") == a
    assert page.eval("[...document.querySelectorAll('.wf-dot.queued')].map(el => el.dataset.id)") == [c, b]
    review_screenshots(page, 'workflow-unarchived')
    assert not board.fake.requests and not page.exceptions


def test_tree_flow_rejects_ordinary_children(board, chrome_page):
    from freehand import conversation_tree as tree
    from test_conversation_tree import saved
    from test_web_conversation_tree import drop

    page = chrome_page
    flow = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    task = board.post('create', flow=flow)['id']
    session.set_title(board.client.hub.controller(task).dir, '优化搜索排序')
    ordinary = saved(board.client.hub.cwd, '普通对话', 1).name
    empty = tree.layout(node=dict(action='create', project=board.path, revision=tree.layout().revision)).created_id
    show(board, page)
    click(page, '#tree-view')
    node, child, plain, group = (f'.tree-row[data-sid="{sid}"]' for sid in (flow, task, ordinary, empty))
    page.wait_for(f"!!document.querySelector('{child}') && !!document.querySelector('{plain}')")
    assert page.eval(f"!!document.querySelector('{plain} .tree-new')")
    assert page.eval(f"!!document.querySelector('{group} .tree-new-empty')")
    for selector in (node, child):
        assert not page.eval(f"!!document.querySelector('{selector}').querySelector('.tree-new, .tree-new-empty')")
        assert not page.eval(f"document.querySelector('{selector}').draggable")
    assert page.eval(f"document.querySelector('{plain}').draggable")
    assert not drop(page, task, plain)
    assert not drop(page, flow, plain)
    for sid in (ordinary, empty):
        assert not drop(page, sid, node)
        for fraction in (.1, .5, .9):
            assert not drop(page, sid, child, fraction)
    click(page, node + ' .name')
    page.wait_for("document.querySelector('.wf-info h2')?.innerText === 'search'")
    review_screenshots(page, 'workflow-tree')
    click(page, '.drawer-tabs [data-panel=taskPanel]')
    page.wait_for("!!document.querySelector('.tp-refresh')")
    assert page.eval("document.querySelector('.tp-location').title.split('\\n')[0].endsWith('search')")
    assert not page.eval('view.session')
    click(page, child + ' .name', button='right')
    page.wait_for("document.querySelector('.pop')?.innerText.includes('归档')")
    assert '新建子对话' not in page.eval("document.querySelector('.pop').innerText")
    review_screenshots(page, 'workflow-tree-task-menu')
    key(page, 'Escape')
    click(page, child + ' .name')
    page.wait_for(f"view.state?.id === '{task}' && !!view.state.workflow_stage")
    click(page, '#new')
    assert page.eval('!view.session && !view.newParent')
    assert not page.exceptions


def test_bot_organize_button_follows_flow_input_lock(board, chrome_page):
    from test_web_bot_panel import bot_tab, SWITCH, type_into, MEMORY

    page = chrome_page
    board.flow = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    sid = board.create()
    session.set_title(board.client.hub.controller(sid).dir, '检查搜索排序')
    show(board, page)
    click(page, '.wf-dot.prep')
    page.wait_for(f"view.session === '{sid}' && view.state?.workflow_stage === 'prep'")
    bot_tab(page)
    page.eval(f"{SWITCH}.click()")
    page.wait_for("!!document.querySelector('.bot-organize:enabled')")
    board.queue(sid)
    page.wait_for("$('input').disabled && !!document.querySelector('.bot-organize:disabled')", timeout=4)
    click(page, '#workflow .side-tools > button[aria-label=刷新流]')
    page.wait_for("!!document.querySelector('.wf-dot.queued')")
    type_into(page, MEMORY, '优先核对搜索排序规则。')
    assert page.eval("!$('bot-memory').readOnly && !$('bot-duty').disabled")
    review_screenshots(page, 'workflow-bot-queued')
    board.post('move', id=sid, stage='prep')
    page.wait_for("!$('input').disabled && !!document.querySelector('.bot-organize:enabled')")
    assert page.eval("$('bot-memory').value") == '优先核对搜索排序规则。'
    assert not page.exceptions and not board.fake.requests


@pytest.mark.parametrize('stage', ['queued', 'done'])
def test_flow_draft_reports_input_lock_and_works_after_pause_without_manager(board, chrome_page, stage):
    from freehand import task_panel
    from repl_driver import wait_until

    page = chrome_page
    board.flow = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    first, sid = board.create(), board.create()
    session.set_title(board.client.hub.controller(sid).dir, '更新搜索说明')
    board.queue(first)
    c = board.client.hub.controller(sid)
    item = task_panel.Board(c.cwd / '.tasks').add([dict(title='补充搜索示例', priority='P1')])[0]
    show(board, page)
    click(page, f'.wf-dot[data-id="{sid}"]')
    page.wait_for(f"view.session === '{sid}' && view.state?.workflow_stage === 'prep'")
    page.eval("setInput('已有草稿'); grow()")
    board.post('move', id=sid, stage=stage)
    page.wait_for(f"view.state.workflow_stage === '{stage}'")
    click(page, '.wf-top-cell:last-child .wf-todos', button='right')
    page.wait_for("!!document.querySelector('.tp-run')")
    button = f'.wf-controls:has(.wf-lane[data-flow="{board.flow}"]) .wf-control'
    release = threading.Event()
    board.fake.script[0] = lambda body: release.wait(25) and [say('first')]
    try:
        click(page, button)
        wait_until(lambda: board.fake.requests)
        page.wait_for("!!document.querySelector('.wf-dot.running') && $('input').disabled")
        click(page, '.tp-run')
        page.wait_for("$('notice').textContent.includes('禁止输入')")
        assert page.eval("[view.session, input.value]") == [sid, '已有草稿']
        review_screenshots(page, f'workflow-panel-{stage}-locked')
        click(page, '#notice .close')
        click(page, button)
        page.wait_for("!$('input').disabled")
        click(page, '.tp-run')
        page.wait_for(f"input.value.includes('{item['id']}')")
        assert page.eval("input.value.startsWith('已有草稿') && input.value.includes('执行区')")
        assert board.task(sid)['stage'] == stage
    finally:
        release.set()
    assert len(board.fake.requests) == 1 and not page.exceptions


@pytest.mark.parametrize('blocking', [False, True])
def test_queued_question_only_answers_a_blocking_tool(board, chrome_page, blocking):
    from fakes import call
    from test_web_user_input import Finish

    page = chrome_page
    board.flow = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    sid = board.create()
    c = board.client.hub.controller(sid)
    session.set_title(c.dir, '确认排序方案')
    show(board, page)
    click(page, '.wf-dot.prep')
    page.wait_for(f"view.session === '{sid}' && !!view.state?.workflow_stage")
    finish = Finish('排序方案已整理。')
    question = dict(title='按什么排序？', options=['价格', '时间'])
    board.fake.script[:] = [[call('request_user_input', 1, questions=[question], wait=blocking)],
                            finish, [say('已收到回答。')]]
    submit = '.question-actions .btn'
    locked = "[...document.querySelectorAll('.question-actions button')].every(b => b.disabled)"
    try:
        c.send('先确认默认的排序规则。')
        page.wait_for("!!document.querySelector('.answer-choice')")
        click(page, '.answer-choice')
        page.wait_for("document.querySelector('.answer-choice input').checked")
        if not blocking:
            assert page.eval(locked)
            assert '随时可以回答' not in page.eval("$('questions').innerText")
        board.queue(sid)
        page.wait_for('view.state.workflow_locked')
        if blocking:
            assert not page.eval(f"document.querySelector('{submit}').disabled")
            review_screenshots(page, 'flow-question-blocking')
            click(page, submit)
            page.wait_for("$('questions').hidden")
        finish.after_edit(page)
        if not blocking:
            assert page.eval(locked) and len(board.fake.requests) == 2
            review_screenshots(page, 'flow-question-queued')
            board.post('move', id=sid, stage='prep')
            page.wait_for(f"!view.state.workflow_locked && !document.querySelector('{submit}').disabled")
            assert page.eval("document.querySelector('.answer-choice input').checked")
            click(page, submit)
            page.wait_for("$('questions').hidden && document.body.innerText.includes('已收到回答。')")
        assert len(board.fake.requests) == (2 if blocking else 3) and not page.exceptions
    finally:
        finish.release.set()
        if c.busy:
            c.interrupt()


@pytest.mark.parametrize('pinned', [False, True])
def test_flow_conversation_has_no_private_task_tab_or_reply_branch(board, chrome_page, pinned):
    from repl_driver import wait_until

    sid = board.create()
    if pinned:
        board.post('pin', id=sid)
    c = board.client.hub.controller(sid)
    c.send('Plan')
    wait_until(lambda: not c.busy)
    page = chrome_page
    start(page, board.client, sid)
    page.eval("keep('freehand.panelTab', 'taskPanel'); freehandPanels.togglePanel()")
    page.wait_for("!!document.querySelector('.drawer-tabs [data-panel=flow]')")
    assert page.eval("document.querySelector('#log .foot [data-action=copy]').checkVisibility()")
    assert not page.eval("document.querySelector('#log .foot [data-action=branch]').checkVisibility()")
    assert not page.eval("!!document.querySelector('.drawer-tabs [data-panel=taskPanel],.tp-refresh')")
    page.eval("freehandWorkbench.open('taskPanel')")
    assert not page.eval("!!document.querySelector('[data-section=taskPanel]')")
    board.client.hub.flag(sid, 'archived', True)
    page.wait_for('view.state.archived')
    assert not page.eval("!!document.querySelector('.drawer-tabs [data-panel=taskPanel]')")
    assert not page.exceptions


def test_merge_link_and_tree_entry(board, chrome_page, monkeypatch):
    from test_workbench import git

    flow = board.post('add', directory='review', branch='review', **board.source)['id']
    side = board.flows()[1]['worktree']
    start_time = int(git(side, 'log', '-1', '--format=%ct'))
    commits = [(side, 'update tests'), (board.path, 'prepare release'), (side, 'reviewed\n\nreview notes')]
    for i, (cwd, message) in enumerate(commits):
        monkeypatch.setenv('GIT_COMMITTER_DATE', f'{start_time + (i + 1) * 60} +0000')
        git(cwd, 'commit', '--allow-empty', '-m', message)
    # The merge and its second parent share a timestamp, and both lanes include the initial commit.
    git(board.path, 'merge', '--no-ff', 'review', '-m', 'accepted review')
    page = chrome_page
    for _ in range(2):
        board.post('move', id=board.create(), stage='done')
    show(board, page)
    resize_board(page, 240)
    click(page, f'.wf-lane[data-flow="{flow}"]')
    assert page.eval("!document.querySelector('.wf-pin') && document.querySelectorAll('.wf-dot.done').length === 2")
    assert page.eval("document.querySelector('.wf-versions').getBoundingClientRect().bottom < "
                     "document.querySelector('.wf-archive').getBoundingClientRect().top")
    click(page, '.wf-versions')
    page.wait_for("!!document.querySelector('[data-stage=versions] svg path')")
    assert_summary_fills(page)
    assert page.eval("[...document.querySelectorAll('.wf-area')].slice(0, 4).every(a => a.offsetHeight === 44)")
    assert page.eval("!document.querySelector('.wf-dot, .wf-commit:popover-open')")
    assert page.eval("[...document.querySelectorAll('.wf-ref')].map(b => b.innerText)") == [
        'reviewed', 'update tests', 'initial']
    assert page.eval("""(() => {
        const pins = [...document.querySelectorAll('.wf-pin')].sort((a, b) => a.offsetTop - b.offsetTop);
        return pins.map(b => [b.ariaLabel.split('  ')[1], b.offsetTop - pins[0].offsetTop]);
    })()""") == [['accepted review', 0], ['reviewed', 20], ['prepare release', 40], ['update tests', 60],
                ['initial', 80], ['initial', 100]]
    pin_style = """(() => {
        const pin = document.querySelector('.wf-pin[data-merge]'), dot = getComputedStyle(pin, '::before');
        return [dot.width, dot.height, dot.boxShadow, getComputedStyle(pin).outlineStyle];
    })()"""
    assert page.eval(pin_style) == ['9px', '9px', 'none', 'none']
    review_screenshots(page, 'workflow-versions')
    link = "document.querySelector('[data-stage=versions] svg path').getAttribute('d')"
    original = page.eval(link)
    resize_board(page, 249)
    assert page.eval(link) != original
    resize_board(page, 250)
    assert page.eval("document.querySelectorAll('.wf-ref').length === 6")
    assert page.eval("document.querySelectorAll('[data-stage=versions] > svg').length === 1")
    resize_board(page, 240)
    assert page.eval("document.querySelectorAll('.wf-ref').length === 3")
    click(page, '.wf-ref')
    assert page.eval("document.querySelector('.wf-commit-text').textContent") == 'reviewed\n\nreview notes'
    click(page, '.wf-pin[data-merge]')
    page.wait_for("document.querySelector('.wf-commit-text')?.textContent === 'accepted review'")
    revision = git(board.path, 'rev-parse', 'HEAD')[:12]
    assert page.eval("document.querySelector('.wf-commit code').textContent") == revision
    assert page.eval("""(() => {
        const pin = document.querySelector('.wf-pin[data-merge]').getBoundingClientRect();
        const card = document.querySelector('.wf-commit:popover-open').getBoundingClientRect();
        return !document.querySelector('dialog[open]') && card.left >= pin.right && card.left - pin.right < 12 &&
            card.top < pin.top && card.bottom > pin.bottom && card.right < innerWidth;
    })()""")
    assert page.eval(pin_style) == ['11px', '11px', 'none', 'none']
    review_screenshots(page, 'workflow-commit')
    click(page, '.wf-commit-text')
    assert page.eval("!!document.querySelector('.wf-commit:popover-open')")
    click(page, '.wf-pin:not([data-merge])')
    assert page.eval("document.querySelector('.wf-commit-text').textContent") == 'prepare release'
    click(page, '.wf-pin:not([data-merge])')
    assert page.eval("!document.querySelector('.wf-commit:popover-open')")
    click(page, '.wf-pin[data-merge]')
    click(page, '[data-stage=versions] .wf-cell')
    assert page.eval("!document.querySelector('.wf-commit:popover-open')")
    click(page, '.wf-pin[data-merge]')
    click(page, '.wf-commit-text')
    key(page, 'Escape')
    assert page.eval("!document.querySelector('.wf-commit:popover-open') && view.drawer === 'flowInfo'")
    assert page.eval(pin_style) == ['11px', '11px', 'none', 'none']
    click(page, '.wf-archive')
    assert page.eval("!!document.querySelector('[data-stage=archive]') && !document.querySelector('.wf-pin')")
    click(page, '.wf-versions')
    page.wait_for("!!document.querySelector('.wf-pin') && !document.querySelector('[data-stage=archive]')")
    click(page, '.wf-versions[aria-expanded=true]')
    assert page.eval("!document.querySelector('.wf-pin') && document.querySelectorAll('.wf-dot.done').length === 2")
    click(page, '#tree-view')
    node = f'.tree-empty[data-sid="{board.flow}"] .name'
    page.wait_for(f"!!document.querySelector('{node}')")
    click(page, node)
    page.wait_for("document.querySelector('.wf-info h2')?.innerText === 'project'")
    assert page.eval("[...document.querySelectorAll('.drawer-tabs button')].map(b => b.textContent)") == [
        '流信息', '任务面板']
    assert page.eval("[...document.querySelectorAll('.wf-info dd')].map(e => e.innerText)") == [
        board.path, 'main', 'main']


def test_long_commit_card_on_narrow_screen(board, chrome_page):
    from test_workbench import git

    for i in range(8):
        git(board.path, 'commit', '--allow-empty', '-m', f'change {i}')
    git(board.path, 'commit', '--allow-empty', '-m', 'long message', '-m', 'version notes ' * 120)
    page = chrome_page
    show(board, page)
    page.set_viewport(320, 480)
    click(page, '#menu')
    click(page, '.wf-versions')
    page.wait_for("!!document.querySelector('.wf-pin')")
    page.eval("""(() => {
        const pin = document.querySelector('.wf-pin').getBoundingClientRect();
        document.querySelector('.wf-viewport').scrollTop += pin.top + pin.height / 2 - innerHeight / 2;
    })()""")
    click(page, '.wf-pin')
    assert page.eval("""(() => {
        const pin = document.querySelector('.wf-pin').getBoundingClientRect();
        const card = document.querySelector('.wf-commit:popover-open'), rect = card.getBoundingClientRect();
        return Math.abs(pin.top + pin.height / 2 - innerHeight / 2) < 1 &&
            rect.left >= 0 && rect.right <= innerWidth && rect.top >= 0 && rect.bottom <= innerHeight &&
            (rect.top > pin.bottom || rect.bottom < pin.top) && card.scrollHeight > card.clientHeight;
    })()""")


def test_version_panel_updates_after_automatic_turn(board, chrome_page):
    from test_workbench import git

    sid = board.create()
    board.queue(sid)
    release = threading.Event()
    board.fake.script[0] = lambda body: release.wait(15) and [say('done')]
    page = chrome_page
    show(board, page)
    click(page, '.wf-control')
    try:
        page.wait_for("!!document.querySelector('.wf-dot.running')")
        click(page, '.wf-versions')
        page.wait_for("document.querySelectorAll('.wf-pin').length === 1")
        git(board.path, 'commit', '--allow-empty', '-m', 'automatic update')
    finally:
        release.set()
    page.wait_for("document.querySelectorAll('.wf-pin').length === 2")
    click(page, '.wf-pin')
    page.wait_for("document.querySelector('.wf-commit-text')?.textContent === 'automatic update'")
    assert not page.exceptions


def test_add_and_remove_checkout_from_board(board, chrome_page):
    page = chrome_page
    show(board, page)
    resize_board(page, 209)
    page.wait_for("document.querySelector('#workflow .side-tools .wf-add')?.title === '新增流'")
    for language, title in [('zh', '刷新流'), ('en', 'Refresh flows'), ('zh', '刷新流')]:
        page.eval(f"freehandLanguage('{language}')")
        heading = '工作流' if language == 'zh' else 'Workflow'
        assert page.eval("document.querySelector('#workflow h2').textContent") == heading
        assert page.eval(f"""document.querySelector('#workflow [aria-label="{title}"]')?.title""") == title
    assert page.eval("""(() => {
        const tools = document.querySelector('#workflow .side-tools').getBoundingClientRect();
        const title = document.querySelector('#workflow h2');
        return tools.right <= $('side').getBoundingClientRect().right && title.scrollWidth <= title.clientWidth &&
            tools.left >= title.getBoundingClientRect().right;
    })()""")
    click(page, '#workflow .side-tools .wf-add')
    page.wait_for("!!document.querySelector('dialog .choices button')")
    click(page, 'dialog .choices button')
    page.wait_for("!!document.querySelector('.worktree-form')")
    click(page, '.worktree-form .ink')
    page.wait_for("document.querySelectorAll('.wf-lane').length === 2")
    target = board.flows()[1]['worktree']
    click(page, '.wf-lane[aria-pressed=true]', button='right')
    page.wait_for("!!document.querySelector('.wf-menu .danger')")
    click(page, '.wf-menu .danger')
    page.wait_for("!!document.querySelector('.wf-delete input')")
    assert page.eval("!document.querySelector('.wf-delete input').checked")
    click(page, '.wf-delete input')
    click(page, 'dialog .danger')
    page.wait_for("document.querySelectorAll('.wf-lane').length === 1")
    assert not Path(target).exists()


def test_flow_git_panel_locks_only_checkout_writes(board, chrome_page, delayed_idle):
    from repl_driver import wait_until
    from test_workbench import git

    page = chrome_page
    board.flow = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    task, prep = board.create(), board.create()
    root = board.client.hub.controller(task).cwd
    session.set_title(board.client.hub.controller(task).dir, '检查搜索排序')
    session.set_title(board.client.hub.controller(prep).dir, '核对搜索说明')
    (root / 'a.txt').write_text('local change')
    board.queue(task)
    show(board, page)
    click(page, f'.wf-dot[data-id="{prep}"]')
    page.wait_for(f"view.session === '{prep}'")
    page.eval('freehandWorkbench.open("git")')
    page.wait_for("!!document.querySelector('.git-commit button:enabled')")
    click(page, '.git-files input')
    page.eval("document.querySelector('.git-message input').value = '保留提交说明'")
    board.post('start')
    wait_until(lambda: not board.client.hub.controller(task).busy)
    page.wait_for("!!document.querySelector('.git-commit button:disabled')", timeout=4)
    assert page.eval("document.querySelectorAll('.git-selection button:disabled').length === 3")
    hint = "document.querySelector('#drawer .git-content').previousElementSibling.textContent"
    assert page.eval(hint) == '工作流运行中，暂停后可修改此工作树。'
    page.eval("freehandLanguage('ja')")
    assert page.eval(hint) == 'ワークフローの実行中です。このワークツリーを変更するには一時停止してください。'
    review_screenshots(page, 'workflow-checkout-lock-ja')
    page.eval("freehandLanguage('zh')")
    assert page.eval("document.querySelector('.git-message input').value === '保留提交说明'")
    click(page, '.git-files .file-name')
    page.wait_for("document.querySelector('.git-patch')?.textContent.includes('local change')")
    click(page, '#drawer [data-name=Branches]')
    page.wait_for("!!document.querySelector('.ref-merge:disabled')")
    assert page.eval("!!document.querySelector('.branch-tools .refresh:enabled')")
    click(page, '.git-options')
    assert page.eval("document.querySelectorAll('.pop button:disabled').length") == 3
    key(page, 'Escape')
    assert not git(root, 'diff', '--cached', '--name-only')
    delayed_idle()
    page.wait_for("!!document.querySelector('.ref-merge:enabled')", timeout=4)
    assert not page.exceptions


@pytest.mark.parametrize('board', ['git', 'hg'], indirect=True)
def test_conflict_stop_refreshes_open_checkout_without_losing_draft(board, chrome_page, delayed_idle):
    from repl_driver import wait_until
    from test_vcs_review import git_conflict, hg_conflict

    page = chrome_page
    a, b, other = (board.create() for _ in range(3))
    board.queue(a)
    board.queue(b)
    root = board.client.hub.cwd
    is_git = board.state()['vcs'] == 'git'
    (root / 'note.md').write_text('local')
    show(board, page)
    click(page, f'.wf-dot[data-id="{other}"]')
    page.wait_for(f"view.session === '{other}'")
    page.eval('freehandWorkbench.open("git")')
    page.wait_for("document.querySelector('.git-files')?.innerText.includes('note.md')")
    if is_git:
        click(page, '.git-files input')
    page.eval("document.querySelector('.git-content input:not([type=checkbox])').value = '保留提交说明'")
    board.post('start')
    wait_until(lambda: not board.client.hub.controller(a).busy)
    page.wait_for("!!document.querySelector('.workflow-locked')")
    (git_conflict if is_git else hg_conflict)(root)
    delayed_idle()
    page.wait_for("!!document.querySelector('.wf-control.held') && !document.querySelector('.workflow-locked')")
    marker = 'UU' if is_git else 'code'
    page.wait_for(f"document.querySelector('.git-files')?.innerText.includes('{marker}')", timeout=6)
    assert page.eval("document.querySelector('.git-content input:not([type=checkbox])').value === '保留提交说明'")
    if is_git:
        assert page.eval("document.querySelector('.git-files input:checked')?.ariaLabel === 'Select note.md'")
    assert board.task(b)['stage'] == 'queued' and len(board.fake.requests) == 1 and not page.exceptions


def test_git_merge_confirmation_rechecks_active_flow(board, chrome_page, delayed_idle):
    from repl_driver import wait_until
    from test_web_checkout_refresh import hover_branch
    from test_workbench import git

    page, root = chrome_page, board.client.hub.cwd
    git(root, 'switch', '-c', 'topic')
    git(root, 'commit', '--allow-empty', '-m', 'new work')
    git(root, 'switch', 'main')
    task = board.create()
    board.queue(task)
    start(page, board.client, create(board.client))
    page.eval("freehandWorkbench.open('git', {tab:'Branches'})")
    hover_branch(page, 'topic')
    click(page, '[data-branch=topic] .ref-merge')
    page.wait_for('dialog.open')
    board.post('start')
    wait_until(lambda: not board.client.hub.controller(task).busy)
    click(page, 'dialog .danger')
    page.wait_for("$('notice').textContent.includes('工作流')")
    assert git(root, 'rev-parse', 'HEAD').strip() == board.source['node']
    assert page.eval("!!document.querySelector('.ref-merge:disabled')")
    board.post('pause')
    page.wait_for("!!document.querySelector('.ref-merge:enabled')")
    delayed_idle()
    assert not page.exceptions


def test_flow_task_checkout_panel_keeps_inspection_but_not_switches(board, chrome_page):
    from browser_ui import save_worktrees

    page = chrome_page
    flow = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    sid = board.post('create', flow=flow)['id']
    session.set_title(board.client.hub.controller(sid).dir, '检查搜索排序')
    board.post('move', flow=flow, id=sid, stage='queued')
    save_worktrees(board.client)
    show(board, page)
    click(page, '.wf-dot.queued')
    page.wait_for(f"view.session === '{sid}' && view.state?.workflow_locked")
    page.eval('freehandWorkbench.open("git", {worktrees:true})')
    page.wait_for("document.querySelectorAll('.git-worktree').length === 2")
    assert page.eval("!!document.querySelector('.tree-open') && !document.querySelector('.tree-switch')")
    review_screenshots(page, 'flow-task-worktrees')
    click(page, '#drawer [data-name=Branches]')
    page.wait_for("!!document.querySelector('.branch-rows .ref-merge')")
    assert not page.eval("[...document.querySelectorAll('.branch-rows path')].some(p => "
                         "p.getAttribute('d') === ICONS.switchRef)")
    assert not page.exceptions


def test_fixed_flow_worktree_from_board_and_tree(board, chrome_page):
    page = chrome_page
    flow = board.post('add', directory='review', branch='feature/review', **board.source)['id']
    original = board.flows()[1]['worktree']
    sid = board.post('create', flow=flow)['id']
    show(board, page)
    fields = "[...document.querySelectorAll('.wf-info dd')].map(e => e.textContent)"

    def check_info():
        page.wait_for(f"{fields}[1] === 'feature/review'")
        assert page.eval(fields) == [original, 'feature/review', 'main']
        assert not page.eval("!!document.querySelector('.wf-info dd button, .wf-switch')")
        assert page.eval("document.querySelector('.wf-info h2').textContent") == 'review'

    click(page, f'.wf-lane[data-flow="{flow}"]')
    check_info()
    lane = "document.querySelector('.wf-lane[aria-pressed=true]')"
    assert page.eval(f"{lane}.textContent") == 'review'
    assert page.eval(f"{lane}.title") == f"工作树: {original}\n分支: feature/review"
    review_screenshots(page, 'flow-fixed-worktree')
    click(page, '#tree-view')
    selector = f'.tree-empty[data-sid="{flow}"] .name'
    page.wait_for(f"!!document.querySelector('{selector}')")
    click(page, selector)
    check_info()
    assert board.config(sid)['workdir'] == original
    assert not board.fake.requests and not page.exceptions


def test_flow_tab_message_and_live_queue(board, chrome_page):
    page = chrome_page
    first, sid = board.create(), board.create()
    board.queue(first)
    board.queue(sid)
    queued = board.task(sid)['queued_at']
    normal = show(board, page)
    page.eval('freehandPanels.openPanel("files")')
    page.wait_for("!!document.querySelector('.drawer-tabs [data-panel=bot]')")
    assert not page.eval("!!document.querySelector('.drawer-tabs [data-panel=flow]')")
    page.eval(f"openSession('{sid}')")
    page.wait_for(f"view.session === '{sid}' && view.state.workflow_stage === 'queued'")
    page.eval('freehandPanels.openPanel("files")')
    tab = '.drawer-tabs [data-panel=flow]'
    page.wait_for(f"document.querySelector('{tab}')?.previousElementSibling.dataset.panel === 'bot'")
    assert page.eval(f"document.querySelector('{tab}').nextElementSibling === null")
    click(page, tab)
    page.wait_for("document.querySelector('.wf-task')?.textContent.includes('第 2 位')")
    assert page.eval("document.querySelectorAll('.wf-task dt').length") == 4
    switch = '.wf-task .wf-auto-commit [role=switch]'
    checked = f"document.querySelector('{switch}')?.getAttribute('aria-checked')"
    assert page.eval(checked) == 'true'
    assert page.eval(f"document.querySelector('{switch}').ariaLabel") == 'AI 自动提交'
    worktree = '.wf-task .wf-auto-worktree [role=switch]'
    enabled = f"document.querySelector('{worktree}')?.ariaChecked"
    assert page.eval(f"document.querySelector('{worktree}').ariaLabel") == 'AI 独立工作树开发'
    assert page.eval(enabled) == 'false'
    assert page.eval("document.querySelector('.wf-task .wf-auto-worktree').title") == '此设置对本流的所有任务生效。'
    divider = "getComputedStyle(document.querySelector('.wf-task .wf-auto-worktree'))"
    assert page.eval(f"{divider}.borderBottomWidth") == '1px'
    field = "document.querySelector('.wf-message')"
    page.eval(f'{field}.select()')
    page.call('Input.insertText', {'text': '请按已确认的方案执行。\n完成后运行相关测试。'})
    page.wait_for("document.querySelector('.wf-task .wf-save').textContent === ''")
    state = board.task(sid)
    assert state['run'] == '请按已确认的方案执行。\n完成后运行相关测试。' and state['queued_at'] == queued
    assert [r['id'] for r in board.state()['rows']] == [first, sid]
    review_screenshots(page, 'flow-tab')
    click(page, switch)
    page.wait_for(f"{checked} === 'false' && !document.querySelector('{switch}').disabled")
    assert board.task(sid)['auto_commit'] is False
    click(page, worktree)
    page.wait_for(f"{enabled} === 'true' && !document.querySelector('{worktree}').disabled")
    assert board.state()['aiWorktree'] and page.eval(checked) == 'false'
    assert board.task(sid)['auto_commit'] is False and board.task(sid)['run'] == state['run']
    review_screenshots(page, 'flow-tab-worktree-only')
    click(page, '.drawer-tabs [data-panel=files]')
    click(page, tab)
    page.wait_for(f"{enabled} === 'true' && {checked} === 'false'")
    board.post('move', id=sid, stage='queued', anchor=first, after=False)
    page.wait_for("document.querySelector('.wf-task').textContent.includes('第 1 位')")
    board.post('move', id=sid, stage='queued', anchor=first, after=True)
    page.wait_for("document.querySelector('.wf-task').textContent.includes('第 2 位')")
    board.post('move', id=first, stage='prep')
    page.wait_for("document.querySelector('.wf-task').textContent.includes('第 1 位')")
    board.post('move', id=sid, stage='prep')
    page.wait_for("document.querySelectorAll('.wf-task dt').length === 2")
    assert page.eval(checked) == 'false'
    review_screenshots(page, 'flow-auto-commit-off')
    click(page, switch)
    page.wait_for(f"{checked} === 'true' && !document.querySelector('{switch}').disabled")
    assert board.task(sid)['auto_commit'] is True and page.eval(enabled) == 'true'
    click(page, worktree)
    page.wait_for(f"{enabled} === 'false' && !document.querySelector('{worktree}').disabled")
    assert not board.state()['aiWorktree'] and page.eval(checked) == 'true'
    page.eval(f'{field}.select()')
    page.call('Input.insertText', {'text': '离开分页保存'})
    click(page, '.drawer-tabs [data-panel=files]')
    page.eval(f"openSession('{normal}')")
    page.wait_for(f"view.session === '{normal}'")
    assert board.task(sid)['run'] == '离开分页保存'
    assert not board.fake.requests and not page.exceptions


def test_flow_branch_warning(board, chrome_page):
    from test_web_branch_warning import CHIP, WARNING
    from test_workbench import git

    page = chrome_page
    flow = board.post('add', directory='search', branch='feature/search', **board.source)['id']
    sid = board.post('create', flow=flow)['id']
    root = board.flows()[1]['worktree']
    session.set_title(board.client.hub.controller(sid).dir, '优化搜索排序')
    board.post('move', flow=flow, id=sid, stage='queued')
    show(board, page)
    click(page, '.wf-dot.queued')
    page.wait_for(f"{CHIP}?.textContent === 'feature/search' && {CHIP}.matches(':disabled')")
    page.wait_for("performance.getEntriesByType('resource').some(r => r.name.includes('picker=targets'))")
    assert not page.eval(WARNING)
    git(root, 'switch', '-c', 'changed')
    page.eval("dispatchEvent(new Event('focus'))")
    page.wait_for(WARNING)
    title = page.eval(f'{CHIP}.title')
    assert all(word in title for word in ('分支不一致', 'feature/search', 'changed'))
    assert page.eval(f"{CHIP}.matches(':disabled')")
    page.wait_for(f"""(() => {{
        const chip = {CHIP}, icon = chip.querySelector('.branch-warning');
        return getComputedStyle(icon.querySelector('path')).fill === 'rgb(250, 204, 21)' &&
            [icon, icon.parentElement, chip, chip.parentElement].every(el =>
                getComputedStyle(el).filter === 'none' && getComputedStyle(el).opacity === '1') &&
            Number(getComputedStyle(chip.querySelector('.checkout-label')).opacity) < 1;
    }})()""")
    review_screenshots(page, 'workflow-branch-warning')
    click(page, '.wf-dot.queued', button='right')
    page.eval("[...document.querySelectorAll('.wf-menu button')].find(b=>b.textContent==='取消排队').click()")
    page.wait_for("view.state.workflow_stage === 'prep' && !input.disabled")
    page.eval("setInput('请检查搜索结果的排序规则。')")
    click(page, '#send')
    page.wait_for("$('notice').textContent.includes('changed') && !view.sending")
    notice = page.eval("$('notice').textContent")
    assert '恢复流绑定的分支' in notice and 'feature/search' in notice and '选择分支' not in notice
    assert page.eval('input.value') == '请检查搜索结果的排序规则。' and not board.fake.requests
    review_screenshots(page, 'workflow-branch-send-blocked')
    git(root, 'switch', 'feature/search')
    page.eval("dispatchEvent(new Event('focus'))")
    page.wait_for('!' + WARNING)
    click(page, '#send')
    page.wait_for("!view.sending && !view.state.busy && !input.value")
    assert len(board.fake.requests) == 1 and not page.exceptions


def test_flow_locks_composer_controls_until_leaving_flow(board, chrome_page):
    page = chrome_page
    sid = board.create()
    c = board.client.hub.controller(sid)
    c.agent.journal('user', text='查看当前流任务')
    c.mine()
    start(page, board.client, sid)
    page.eval('freehandLanguage("zh")')
    page.wait_for("!!document.querySelector('#checkout-bar .merge-target:not([hidden])') && $('read-only').offsetWidth")
    controls = "[...document.querySelectorAll('#checkout-bar button, #read-only')]"
    for stage in ('prep', 'queued', 'done'):
        if stage != 'prep':
            board.post('move', id=sid, stage=stage)
        page.wait_for(f"view.state.workflow_stage === '{stage}'")
        assert page.eval(f"{controls}.length === 5 && {controls}.every(b => b.matches(':disabled'))")
        assert page.eval(f"{controls}.every(b => Number(getComputedStyle(b).opacity) < 1)")
        page.eval(f"{controls}.forEach(b => b.click())")
        assert not page.eval("document.querySelector('.pop') || $('model').disabled")
    review_screenshots(page, 'flow-disabled-controls')
    board.post('delete')
    page.wait_for("!view.state.workflow_stage && !$('read-only').disabled")
    assert page.eval("[...document.querySelectorAll('#checkout-bar .chip:not(.quick-merge)')]"
                     ".every(b => b.matches(':enabled'))")
    click(page, '#read-only')
    page.wait_for("!!document.querySelector('.input-modes')")
    assert not board.fake.requests and not page.exceptions


def test_tree_types_distinguish_flows_empty_nodes_bots_and_conversations(board, chrome_page):
    from freehand import conversation_tree as tree
    from test_conversation_tree import saved
    from test_web_bot_panel import bot_tab, SWITCH

    def edit(action, **fields):
        return tree.layout(edit=lambda t: t.edit_empty(dict(project=board.path, action=action, **fields)))

    edit('rename', id=board.flow, title='版本发布')
    empty = edit('create').created_id
    edit('rename', id=empty, title='产品规划')
    project = board.client.hub.cwd
    task = board.create()
    session.set_title(board.client.hub.controller(task).dir, '回归测试')
    saved(project, '需求讨论', 3, empty)
    bot = saved(project, '需求助手', 2, empty)
    page = chrome_page
    page.set_viewport(1440, 900)
    start(page, board.client, bot.name)
    page.eval("freehandLanguage('zh'); $('tree-view').click()")
    kinds = ("Object.fromEntries([...document.querySelectorAll('.tree-kind')]"
             ".map(m => [m.parentNode.textContent, m.title]))")
    initial = {'版本发布': '流节点', '回归测试': '对话', '产品规划': '空节点', '需求讨论': '对话', '需求助手': '对话'}
    translated = "!!document.querySelector('.tree-kind[title=流节点]')"
    page.wait_for(translated)
    assert page.eval(kinds) == initial
    bot_tab(page)
    assert page.eval(kinds) == initial
    page.eval(f"{SWITCH}.click()")
    page.wait_for("document.querySelector('.tree-row.current .tree-kind')?.title === 'Bot'")
    assert page.eval(kinds) == {**initial, '需求助手': 'Bot'}
    page.eval("$('drawer-close').click()")
    page.eval('loadOverview()')
    page.wait_for(translated)
    assert page.eval(kinds) == {**initial, '需求助手': 'Bot'}
    assert page.eval('''[...document.querySelectorAll('.tree-kind')].every(m =>
        m.title === m.getAttribute('aria-label') && m.querySelector('svg').getBoundingClientRect().width === 14)''')
    paths = page.eval("[...document.querySelectorAll('.tree-kind path')].map(p => p.getAttribute('d'))")
    assert len(paths) == 5 and len(set(paths)) == 4
    page.wait_for("!document.getElementById('splash')", timeout=10)
    review_screenshots(page, 'tree-node-types')
    bot_tab(page)
    page.eval(f"{SWITCH}.click()")
    page.wait_for("document.querySelector('.tree-row.current .tree-kind')?.title === '对话'")
    assert page.eval(kinds) == initial
    assert not page.exceptions


def test_manager_changes_reach_open_flow_and_conversation_tabs(board, chrome_page):
    page, hub = chrome_page, board.client.hub
    manager = board.create()
    board.post('pin', id=manager)
    parent = hub.controller(manager)
    parent.busy = True
    parent.checkout_turn = object()
    task = hub.workbench.post('flow', dict(session=manager, op='create', title='搜索建议', run='初始执行消息'))['id']
    start(page, board.client, task)
    page.eval("freehandLanguage('zh'); freehandPanels.openPanel('flow')")
    field = "document.querySelector('.wf-message')"
    page.wait_for(f"{field}?.value === '初始执行消息'")
    request = dict(session=manager, op='config', target=task)
    hub.workbench.post('flow', dict(request, run='按照确认的方案实现搜索建议，完成后运行相关测试。'))
    page.wait_for(f"{field}.value.includes('运行相关测试')")
    review_screenshots(page, 'flow-config-message')
    click(page, '[data-panel=sessionInfo]')
    page.wait_for("!!document.querySelector('.threshold-fields')")
    hub.workbench.post('flow', dict(request, compact='75%'))
    page.wait_for("document.querySelector('.threshold-fields input:last-of-type').value === '75'")
    review_screenshots(page, 'flow-config-threshold')
    assert not board.fake.requests and not page.exceptions


def test_empty_flow_task_edits_execution_message_below_composer(board, chrome_page):
    page, sid = chrome_page, board.create()
    session.set_title(board.client.hub.controller(sid).dir, '搜索建议')
    show(board, page)
    assert not page.eval("!!document.querySelector('.wf-composer')")
    click(page, f'.wf-dot[data-id="{sid}"]')
    field = "document.querySelector('.wf-composer textarea')"
    page.wait_for(f"{field}?.checkVisibility() && {field}.value.includes('开始执行')")
    assert page.eval("$('dock').lastElementChild.matches('.wf-composer') && "
                     "$('dock').lastElementChild.getBoundingClientRect().top >= "
                     "$('composer-tools').getBoundingClientRect().bottom")
    page.eval(f"{field}.select()")
    page.call('Input.insertText', {'text': '按确认的方案实现搜索建议。'})
    key(page, 'Enter')
    page.call('Input.insertText', {'text': '完成后运行相关测试。'})
    page.wait_for("document.querySelector('.wf-composer .wf-save').textContent === ''")
    assert not board.fake.requests and board.task(sid)['run'] == '按确认的方案实现搜索建议。\n完成后运行相关测试。'
    page.eval("$('input').focus()")
    review_screenshots(page, 'flow-composer')
    page.eval("freehandPanels.openPanel('flow')")
    drawer = "document.querySelector('.wf-task textarea')"
    page.wait_for(f"{drawer}?.value === {field}.value")
    page.eval(f"{drawer}.select()")
    page.call('Input.insertText', {'text': '只运行测试。'})
    page.wait_for(f"{field}.value === '只运行测试。'")
    page.eval("closeDrawer(); setInput('讨论搜索建议'); $('send').click()")
    page.wait_for("!!view.state.model_calls && !view.state.busy")
    assert not page.eval("!!document.querySelector('.wf-composer textarea')?.checkVisibility()")
    assert '只运行测试' not in str(board.fake.requests[0]['input']) and not page.exceptions


@pytest.mark.parametrize('delay', ['request', 'response'])
def test_execution_message_edits_share_pending_writes_and_dispatch_the_latest(board, chrome_page, delay):
    page, sid, peer = chrome_page, board.create(), board.create()
    start(page, board.client, sid)
    page.set_viewport(1440, 900)
    page.eval("freehandLanguage('zh'); freehandPanels.openPanel('flow')")
    fields = "[...document.querySelectorAll('.wf-composer textarea, .wf-task textarea')].map(t => t.value)"
    page.wait_for(f'{fields}.length === 2')
    page.eval(f"window.delay = '{delay}'")
    page.eval('''const sendFlow = window.fetch, holdEdit = () => new Promise(go => window.releaseEdit = go);
        window.writes = [];
        window.fetch = async (url, options) => {
            if (!String(url).endsWith('/flows/edit')) return sendFlow(url, options);
            const {run} = JSON.parse(options.body);
            writes.push(run);
            if (run === 'old plan' && delay === 'request') await holdEdit();
            const response = await sendFlow(url, options);
            if (run === 'old plan' && delay === 'response') await holdEdit();
            return response;
        }; void 0''')
    for selector, run in [('.wf-composer textarea', 'old plan'), ('.wf-task textarea', 'review only')]:
        click(page, selector)
        page.eval('document.activeElement.select()')
        page.call('Input.insertText', {'text': run})
        page.eval('document.activeElement.blur()')
        page.wait_for('!!window.releaseEdit')
        if run == 'old plan':
            assert page.eval("[...document.querySelectorAll('.wf-save')].map(s => s.textContent)") == ['保存中…'] * 2
    pending = page.eval(f'[{fields}, writes]')
    # Another window saves while this one still has a newer unsent edit.
    board.post('edit', id=sid, run='other window')
    page.eval('releaseEdit()')
    page.wait_for("writes.length === 2 && [...document.querySelectorAll('.wf-save')]"
                  ".every(s => s.textContent === '')")
    assert page.eval(fields) == ['review only'] * 2
    assert pending == [['review only'] * 2, ['old plan']]
    assert board.task(sid)['run'] == 'review only' and board.task(peer)['run'] != 'review only'
    page.eval(f"closeDrawer(); openSession('{peer}')")
    page.wait_for(f"view.session === '{peer}'")
    board.queue(sid)
    page.eval(f"openSession('{sid}')")
    page.wait_for(f"view.session === '{sid}'")
    page.eval("freehandPanels.openPanel('flow')")
    page.wait_for("document.querySelector('.wf-task textarea')?.value === 'review only'")
    board.post('start')
    page.wait_for("!!document.querySelector('.wf-task dd.done')")
    assert len(board.fake.requests) == 1
    assert board.fake.requests[0]['input'][-1]['content'][-1]['text'].endswith('review only')
    assert not page.exceptions


def test_workflow_press_survives_another_tasks_refresh(board, chrome_page):
    page, target, other = chrome_page, board.create(), board.create()
    show(board, page)
    selector = f'.wf-dot[data-id="{target}"]'
    x, y = page.eval(f'''window.opened = [];
        document.addEventListener('click', e => opened.push(e.target.closest('.wf-dot')?.dataset.id), true);
        ((r) => [r.x + r.width/2, r.y + r.height/2])(document.querySelector({selector!r}).getBoundingClientRect())''')
    mouse = dict(x=x, y=y, button='left', clickCount=1)
    page.call('Input.dispatchMouseEvent', dict(mouse, type='mousePressed'))
    board.queue(other)
    page.eval('freehandWorkflow.tasksChanged({project: view.cwd})')
    page.call('Input.dispatchMouseEvent', dict(mouse, type='mouseReleased'))
    assert page.eval('opened') == [target]
    page.wait_for(f"view.session === '{target}' && document.querySelector('.wf-dot.queued')?.dataset.id === '{other}'")
    assert not board.fake.requests and not page.exceptions


def test_workflow_failed_project_load_can_refresh_and_late_failure_is_ignored(board, chrome_page, tmp_path):
    other = tmp_path / 'other'
    other.mkdir()
    board.client.hub.list_project(str(other), True)
    page = chrome_page
    show(board, page)
    page.eval('''const sendFlow = window.fetch;
        window.fetch = async (url, options) => {
            if (!String(url).startsWith('/api/workflow/flows?')) return sendFlow(url, options);
            if (window.hold) await new Promise(go => window.releaseLoad = go);
            return new Response(JSON.stringify({error: 'Synthetic flow read failed'}), {status: 503});
        }; void 0''')
    click(page, '.wf-project[aria-pressed=false]')
    page.wait_for("$('notice').textContent.includes('Synthetic flow read failed')")
    click(page, '#notice .close')
    assert '请求失败' in page.eval("$('wf-board').textContent")
    click(page, '#workflow .side-tools > button:last-child')
    page.wait_for("!!document.querySelector('.wf-empty')")
    page.eval('''window.hold = true;
        window.oldLoad = document.querySelector('.wf-project[aria-pressed=false]').onclick(); void 0''')
    page.wait_for('!!window.releaseLoad')
    click(page, '#workflow .side-tools > button:last-child')
    page.wait_for("!!document.querySelector('.wf-lane')")
    page.eval('releaseLoad(); oldLoad')
    assert page.eval("$('notice').hidden && !!document.querySelector('.wf-lane')")
    assert not page.exceptions


def test_broken_layout_keeps_a_visible_file_error_after_dismissing_notice(board, chrome_page, isolated_home):
    page = chrome_page
    board.queue(board.create())
    show(board, page)
    layout = isolated_home / 'conversation-tree.json'
    original = layout.read_bytes()
    layout.write_bytes(original + b'!')
    click(page, '#workflow .side-tools > button:last-child')
    page.wait_for("!$('notice').hidden")
    click(page, '#notice .close')
    assert page.eval("$('wf-board').textContent") == page.eval("freehandI18n.tr('Cannot read file: ')") + layout.name
    assert page.eval("!document.querySelector('.wf-empty, .wf-control')")
    layout.write_bytes(original)
    click(page, '#workflow .side-tools > button:last-child')
    page.wait_for("!!document.querySelector('.wf-dot.queued')")
    assert not board.fake.requests and not page.exceptions


def test_flow_can_page_from_locked_draft_to_blocking_question(board, chrome_page):
    from fakes import call

    release = threading.Event()

    def follow_up(_):
        release.wait(20)
        return [call('request_user_input', 2, questions=[{'title': '现在导出？', 'options': ['是', '否']}],
                     append=True, wait=True)]

    sid = board.create()
    c = board.client.hub.controller(sid)
    page = chrome_page
    start(page, board.client, sid)
    board.fake.script[:] = [[call('request_user_input', 1, questions=[{'title': '文件名？'}])],
                            follow_up, [say('已确认。')]]
    try:
        c.send('确认导出格式。')
        page.wait_for("view.state?.workflow_stage === 'prep' && !!document.querySelector('.custom-answer')")
        click(page, '.custom-answer')
        page.call('Input.insertText', {'text': 'draft.csv'})
        release.set()
        page.wait_for('view.state.questions.length === 2 && view.state.questions.some(q => q.wait)')
        assert page.eval("document.querySelectorAll('.question-actions button:disabled').length") == 2
        click(page, '.question-pager button:last-child')
        assert page.eval("document.querySelector('.question-title').innerText") == '现在导出？'
        click(page, '.question-body:not([hidden]) .answer-choice')
        review_screenshots(page, 'flow-question-next')
        click(page, '.question-actions .btn')
        page.wait_for("!view.state.busy && view.state.questions.length === 1")
        assert page.eval("document.querySelector('.custom-answer').value") == 'draft.csv'
        assert len(board.fake.requests) == 3 and 'draft.csv' not in str(board.fake.requests)
        assert not page.exceptions
    finally:
        release.set()
        if c.busy:
            c.interrupt()


def test_phone_workflow_heading_never_covers_project_buttons(board, chrome_page):
    page = chrome_page
    show(board, page)
    page.set_viewport(320, 660)
    page.eval("$('menu').click()")
    page.wait_for("$('side').getBoundingClientRect().left === 0")
    for width in (320, 360, 390, 430):
        page.set_viewport(width, 660)
        page.eval("freehandLanguage('ru')")
        assert page.eval("""(() => {
            const title = document.querySelector('#workflow h2'), r = title.getBoundingClientRect();
            const project = document.querySelector('.wf-project'), box = project.getBoundingClientRect();
            return r.bottom <= box.top && r.height <= title.parentElement.clientHeight &&
                title.title === freehandI18n.tr('Workflow') &&
                project.contains(document.elementFromPoint(r.left + 3, box.top + box.height / 2));
        })()"""), width
    assert not page.exceptions


def delay_switch(page, endpoint):
    page.eval(f"window.endpoint = '/flows/{endpoint}'")
    page.eval("""const request = window.fetch;
        window.fetch = async (url, options) => {
            if (String(url).endsWith(endpoint)) await new Promise(done => window.release = done);
            return request(url, options);
        }; void 0""")


@pytest.mark.parametrize('endpoint,field,selector,expected', [
    ('edit', 'auto_commit', '.wf-task .wf-auto-commit .switch', False),
    ('ai-worktree', 'aiWorktree', '.wf-task .wf-auto-worktree .switch', True),
])
def test_pending_flow_switch_survives_panel_refresh(board, chrome_page, endpoint, field, selector, expected):
    page, sid = chrome_page, board.create()
    start(page, board.client, sid)
    page.eval("freehandLanguage('zh'); freehandPanels.openPanel('flow')")
    switch = f"document.querySelector('{selector}')"
    page.wait_for(f"!!{switch}")
    delay_switch(page, endpoint)
    click(page, selector)
    page.wait_for('!!window.release')
    page.eval("freehandLanguage('en')")
    page.wait_for("document.querySelector('.wf-auto-commit .switch').ariaLabel === 'AI auto-commit'")
    pending = page.eval(f"[{switch}.disabled, {switch}.ariaChecked]")
    page.eval('release()')
    assert pending == [True, str(expected).lower()]
    page.wait_for(f"!{switch}.disabled && {switch}.ariaChecked === '{str(expected).lower()}'")
    assert board.client.hub.workflow.task_info(sid)[field] is expected
    assert not board.fake.requests and not page.exceptions


@pytest.mark.parametrize('from_task', [True, False])
def test_worktree_save_follows_the_flow_not_the_original_panel(board, chrome_page, from_task):
    page, sid = chrome_page, board.create()
    show(board, page)
    task = '.wf-task .wf-auto-worktree .switch'
    info = '.wf-info .wf-auto-worktree .bot-switch'

    def open_panel(task_panel):
        if task_panel:
            click(page, '.wf-dot.prep')
            page.wait_for(f"view.session === '{sid}' && view.state?.workflow_stage === 'prep'")
            page.eval("freehandPanels.openPanel('flow')")
        else:
            click(page, f'.wf-lane[data-flow="{board.flow}"]')
        selector = task if task_panel else info
        page.wait_for(f"!!document.querySelector('{selector}')")
        return selector

    source = open_panel(from_task)
    delay_switch(page, 'ai-worktree')
    click(page, source)
    page.wait_for('!!window.release')
    target = open_panel(not from_task)
    switch = f"document.querySelector('{target}')"
    pending = page.eval(f"[{switch}.disabled, {switch}.ariaChecked]")
    page.eval('release()')
    assert pending == [True, 'true']
    page.wait_for(f"{switch}.ariaChecked === 'true' && !{switch}.disabled", timeout=4)
    page.eval("freehandLanguage('en')")
    page.wait_for("document.documentElement.lang === 'en'")
    assert page.eval(f"{switch}.ariaChecked") == 'true'
    assert board.state()['aiWorktree'] and not page.exceptions


def test_failed_flow_switch_restores_the_saved_value_and_can_retry(board, chrome_page):
    page, sid = chrome_page, board.create()
    start(page, board.client, sid)
    page.eval("freehandPanels.openPanel('flow')")
    option = '.wf-task .wf-auto-worktree .switch'
    page.wait_for(f"!!document.querySelector('{option}')")
    page.eval("""const realApi = api; api = async (url, ...args) => {
        if (url.endsWith('/flows/ai-worktree')) { api = realApi; throw new Error('save failed'); }
        return realApi(url, ...args);
    }; void 0""")
    click(page, option)
    page.wait_for("$('notice').textContent.includes('save failed')")
    assert page.eval(f"document.querySelector('{option}:enabled').ariaChecked") == 'false'
    assert not board.state()['aiWorktree']
    click(page, option)
    page.wait_for(f"document.querySelector('{option}:enabled')?.ariaChecked === 'true'")
    assert board.state()['aiWorktree'] and not board.fake.requests and not page.exceptions


def test_late_task_snapshot_does_not_undo_worktree_switch(board, chrome_page):
    page, sid = chrome_page, board.create()
    start(page, board.client, sid)
    page.eval("freehandPanels.openPanel('flow')")
    selector = '.wf-task .wf-auto-worktree .switch'
    toggle = f"document.querySelector('{selector}')"
    page.wait_for(f"{toggle}?.ariaChecked === 'false'")
    page.eval('''const originalApi = api;
        api = async (url, ...args) => {
            const result = await originalApi(url, ...args);
            if (url.endsWith('/flow') && !window.release) await new Promise(go => window.release = go);
            return result;
        };
        document.querySelector('.wf-task').dispatchEvent(new Event('refresh'))''')
    page.wait_for('!!window.release')
    click(page, selector)
    page.wait_for(f"{toggle}.ariaChecked === 'true' && !{toggle}.disabled")
    page.eval('release(); new Promise(done => requestAnimationFrame(() => done(true)))')
    assert page.eval(f'{toggle}.ariaChecked') == 'true'
    assert board.state()['aiWorktree'] and not page.exceptions
