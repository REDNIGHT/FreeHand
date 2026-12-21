"""Explicit only: uv run pytest -qs tests/button_perf.py --require-browser. See docs/button-perf.md."""
from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass
import json
from math import ceil
import os
from pathlib import Path
from statistics import mean
import sys
import threading

import pytest

from browser_ui import click, review_screenshots
from fakes import FakeResponses
from freehand import conversation_tree, session, ui
from test_gitflow import many_branches
from test_server import Client
import test_web_e2e as e2e
from test_web_e2e_more import _listed
from test_web_workbench import start
from test_workbench import create, git


chrome_page = e2e.chrome_page
PROBE = Path(__file__).with_name('button_probe.js').read_text(encoding='utf-8')


@dataclass(frozen=True)
class Button:
    name: str
    selector: str
    done: str
    first: str = ''
    right: bool = False


def measure(page, button):
    def check(condition):
        return '({q, visible, ready}) => ' + condition if condition else 'null'

    event = 'contextmenu' if button.right else 'click'
    arm = f'({PROBE})({json.dumps(button.selector)}, {event!r}, {check(button.first)}, {check(button.done)})'
    if not page.eval(arm):
        return dict(first=None, done=None, error='点击前终点已满足')
    click(page, button.selector, button="right" if button.right else "left")
    return page.eval('window.buttonSample')


def stats(values):
    values = sorted(v for v in values if v is not None)
    if not values:
        return '0 / — / — / —'
    p95 = values[ceil(len(values) * .95) - 1]
    return f'{len(values)} / {mean(values):.1f} / {p95:.1f} / {values[-1]:.1f}'


def report(samples):
    lines = ['# Freehand 按钮耗时（ms）', '',
             '各列：样本数 / 平均 / P95 / 最大。— 表示未观测到。', '',
             '| 按钮 | 首次可见反馈 | 完成可用 | 失败/尝试 | 说明 |', '|---|---|---|---|---|']
    failures = []
    for button, rows in samples.items():
        errors = [(i, r['error']) for i, r in enumerate(rows, 1) if r['error']]
        failures.extend(f'- {button.name} 第 {i} 轮：{error}' for i, error in errors)
        first = stats(r['first'] for r in rows)
        done = stats(r['done'] for r in rows)
        same = sum(r['first'] == r['done'] for r in rows if r['done'] is not None)
        missed = sum(r['first'] is None for r in rows if r['done'] is not None)
        note = f'同帧 {same}，未见独立反馈 {missed}' if button.first else '同一终点'
        lines.append(f'| {button.name} | {first} | {done} | {len(errors)}/{len(rows)} | {note} |')
    return '\n'.join([*lines, '', *failures, ''])


def history(cwd, text, parent=None):
    folder = session.create(cwd, interactive=True, web=True, metadata=conversation_tree.parent_metadata(parent))
    _listed(folder, text, 1700000000)
    output = folder / 'log' / 'outputs' / 't001_c1.txt'
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text('$ echo button-output\nbutton-output')
    args = {'command': 'echo button-output', 'description': 'Show sample output'}
    events = [dict(kind='user', text=text), dict(kind='tool_call', tool='bash', args=json.dumps(args)),
              dict(kind='tool_result', tool='bash', output=str(output), exit_code=0),
              dict(kind='assistant', text='Finished')]
    with (folder / 'log' / 'journal.jsonl').open('w') as stream:
        for i, event in enumerate(events):
            stream.write(json.dumps(dict(event, ts=1700000000 + i)) + '\n')
    return folder.name


def ignore_disconnects(server):
    # Both navigations and Stop deliberately close sockets before the server finishes writing.
    original = server.handle_error

    def handle(request, address):
        if not isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError)):
            original(request, address)

    server.handle_error = handle


@contextmanager
def scenario(root, patch, branches):
    root.mkdir()
    patch.setenv('HOME', str(root))
    patch.setenv('FREEHAND_HOME', str(root / 'home'))
    patch.setenv('SHELL', '/bin/bash')
    patch.setenv('XDG_CONFIG_HOME', str(root / 'config'))
    for key in ('BASH_ENV', 'ENV', 'PROMPT_COMMAND'):
        patch.delenv(key, raising=False)
    patch.setenv('PYTHONPATH', str(Path(__file__).resolve().parents[1] / 'src'))
    patch.setenv('GIT_CONFIG_GLOBAL', os.devnull)
    (root / '.bashrc').write_text("PS1='button-ready> '\n")
    patch.setattr(ui, 'models_now', lambda cfg: ['button-model'])
    arrived, release = threading.Event(), threading.Event()

    def pending(_body):
        arrived.set()
        release.wait(60)
        return []

    with closing(FakeResponses([pending])) as fake, closing(Client(root / 'project')) as client:
        ignore_disconnects(fake.httpd)
        ignore_disconnects(client.httpd)
        session.save_setting('api_base', fake.url)
        session.save_setting('web_theme', 'dark')
        cwd = client.hub.cwd
        session.set_trust(cwd, True)
        many_branches(cwd, count=branches - 1)  # main plus the requested feature branches
        linked = root / 'linked'
        git(cwd, 'worktree', 'add', str(linked), 'main')
        session.set_trust(linked, True)
        (cwd / 'change.txt').write_text('change')
        other = root / 'other-project'
        other.mkdir()
        session.set_trust(other, True)
        assert client.request('/api/projects', {'path': str(other)})[0] == 200
        try:
            source = history(cwd, 'Source')
            yield client, source, history(cwd, 'Target', source), create(client), arrived
        finally:
            release.set()


NEW = Button('新建会话', '#new', "ready('.welcome .where') && !view.session && ready('#input')")
SWITCH = Button('切换会话', '#project-list .row:not(.current)',
                "visible('.you .text') && q('.you .text').textContent === 'Target' && ready('#input')",
                "visible('#project-list .row.current') && q('#project-list .row.current').innerText.includes('Target')")
SETTINGS = Button('打开设置', '#settings', "ready('#dialog .pane .switch')", "visible('#dialog[open].settings')")
MODEL = Button('打开模型选择', '#model', "ready('.model-list button[title=button-model]')",
               "visible('.pop.models')")
HIDE = Button('收起侧边栏', '#hide-side', "!visible('#side') && ready('#menu')")
SHOW = Button('展开侧边栏', '#menu',
              "ready('#hide-side') && !q('#side').getAnimations().length", "visible('#side')")
PROJECT = Button('切换项目', '.projects-menu [title$="/other-project"]',
                 "ready('.where') && q('.where b').textContent === 'other-project' && !view.opening && ready('#input')",
                 "!q('.projects-menu')")
GIT = Button('打开 Git 面板', '.drawer-tabs [data-panel=git]',
             "ready('.git-files .file-name') && q('.git-files .file-name').textContent.includes('change.txt')",
             "visible('.drawer-tabs [data-panel=git].on')")
TOOL = Button('展开工具执行详情', '[data-kind=tool] > summary',
              "visible('.tool-output') && q('.tool-output').textContent.includes('button-output')",
              "visible('[data-kind=tool][open] > summary')")
COPY = Button('复制消息', '.you [aria-label=Copy]', "visible('.you .copied') && window.copiedText === 'Source'")
TERM = Button('打开终端', '.workspace-overview .overview-terminal',
              "visible('.term-tab.on') && visible('.terminal-screen') && "
              "q('.terminal-screen').textContent.includes('button-ready>') && q('.term-input:focus')",
              "visible('#termdock')")
THEME = Button('切换主题', '.seg [title=Light]', "ready('.seg [title=Light].on') && visible('dialog.settings')",
               "document.documentElement.dataset.theme === 'light' && visible('dialog.settings')")
SEND = Button('发送消息', '#send:not(.stop)',
              "visible('.you .text') && q('.you .text').textContent === 'Button message'",
              "visible('#input') && !q('#input').value")
STOP = Button('停止生成', '#send.stop',
              "ready('#send:not(.stop)') && !view.state.busy && visible('.receipt') && "
              "q('.receipt').textContent.includes('Stopped')", "visible('#send.stopping:disabled')")
BUTTONS = (NEW, SWITCH, SETTINGS, MODEL, HIDE, SHOW, PROJECT, GIT, TOOL, COPY, TERM, THEME, SEND, STOP)


WORKTREES = Button('打开工作树选择', '.chip.worktree',
                   "ready('.worktrees-menu .other-tree[title$=linked]') && ready('.worktrees-menu input')",
                   "visible('.worktrees-menu')")
BRANCHES = Button('打开分支选择', '.chip.branch',
                  "ready('.branches-menu .branch-list button') && ready('.branches-menu input')",
                  "visible('.branches-menu')")
TARGETS = Button('打开合并目标', '.merge-target',
                 "ready('.targets-menu .branch-list button') && ready('.targets-menu input')",
                 "visible('.targets-menu')")
PICK_TARGET = Button('选择合并目标', '.targets-menu button[title="feature/001"]',
                     "ready('.merge-target') && q('.merge-target').textContent === 'feature/001'",
                     "!q('.targets-menu')")
LOCK = Button('开启分支锁', '#checkout-lock[aria-pressed=false]:enabled',
              "ready('#checkout-lock[aria-pressed=true]')", "visible('#checkout-lock[aria-pressed=true]')")
UNLOCK = Button('关闭分支锁', '#checkout-lock[aria-pressed=true]:enabled',
                "ready('#checkout-lock[aria-pressed=false]')", "visible('#checkout-lock[aria-pressed=false]')")
PICK_MODEL = Button('选择模型', '.model-list button[title=button-model]',
                    "ready('.model-list button.current[title=button-model]') && modelNow() === 'button-model'")
EFFORT = Button('切换推理强度', '.efforts button[aria-pressed=false]',
                "ready('.efforts button.on') && q('.efforts button.on').textContent === window.nextEffort "
                "&& effortNow() !== window.oldEffort")
PICKERS = (WORKTREES, BRANCHES, TARGETS)
COMPOSER = (*PICKERS, PICK_TARGET, LOCK, UNLOCK, EFFORT, PICK_MODEL)


# Title selectors are stable across tree redraws, unlike references to previously rendered rows.
PARENT = '.tree-row[title=Source]'
CHILD = '.tree-row[title=Target]'
HEAD = '#tree-groups .proj.here .proj-head'
OPEN_TREE = Button('切换到对话树', '#tree-view', f"ready('{CHILD} .name')", "visible('#tree-view[aria-pressed=true]')")
OPEN_LIST = Button('切回对话列表', '#list-view', "ready('#project-list .row.current .name')",
                   "visible('#list-view[aria-pressed=true]')")
FOLD_PROJECT = Button('树·收起项目', HEAD,
                      f"visible('{HEAD}[aria-expanded=false]') && !visible('{PARENT}')")
EXPAND_PROJECT = Button('树·展开项目', HEAD, f"ready('{PARENT} .name')", f"visible('{HEAD}[aria-expanded=true]')")
FOLD = Button('树·收起子对话', PARENT + ' .tree-fold',
              f"visible('{PARENT}[aria-expanded=false]') && !visible('{CHILD}')")
EXPAND = Button('树·展开子对话', PARENT + ' .tree-fold',
                f"ready('{CHILD} .name')", f"visible('{PARENT}[aria-expanded=true]')")
TREE_SWITCH = Button('树·打开子对话', CHILD + ' .name', SWITCH.done, f"visible('{CHILD}.current')")
DRAFT = "ready('.welcome .where') && ready('#input') && !view.session"
PLUS = Button('树·新建子对话', PARENT + ' .tree-new', DRAFT + f" && view.newParent === q('{PARENT}').dataset.sid")
PROJECT_PLUS = Button('树·项目新建对话', HEAD + ' .tools button:last-child', DRAFT + ' && !view.opening',
                      "visible('.welcome')")
ADD_PROJECT = Button('树·添加项目', '#tree-add', "ready('#dialog[open] input')", "visible('#dialog[open]')")
PROJECT_MENU = Button('树·项目更多菜单', HEAD + ' .tools button:first-child',
                      "ready('.pop button') && q('.pop').textContent.includes('New conversation here')",
                      "visible('.pop')")
PROJECT_RIGHT = Button('树·项目右键菜单', HEAD, PROJECT_MENU.done, PROJECT_MENU.first, right=True)
MORE = Button('树·对话更多菜单', CHILD + ' .x',
              "ready('.pop button.danger') && q('.pop').textContent.includes('New child conversation')",
              "visible('.pop')")
RIGHT = Button('树·对话右键菜单', CHILD, MORE.done, MORE.first, right=True)
MENU_CHILD = Button('右键·新建子对话', '.pop button:first-of-type',
                    DRAFT + f" && view.newParent === q('{CHILD}').dataset.sid", "!q('.pop')")
RENAME = Button('右键·打开重命名', '.pop button:nth-last-of-type(3)',
                "ready('#dialog[open] input') && q('#dialog input').value === 'Target'", "!q('.pop')")
DELETE = Button('右键·打开删除确认', '.pop button.danger',
                "ready('#dialog[open] button.danger') && q('.tree-cleanup') && "
                "!q('.tree-cleanup').textContent.includes('Checking')", "!q('.pop')")
UNREAD = Button('右键·标记未读', '.pop button:nth-of-type(2)',
                f"visible('{CHILD} .checkCircle')", "!q('.pop')")
ARCHIVE = Button('右键·归档', '.pop button:nth-last-of-type(2)',
                 f"!q('{CHILD}') && visible('{PARENT}') && ready('#toasts button')", "!q('.pop')")
MENU_ITEMS = {MENU_CHILD: 'New child conversation', RENAME: 'Rename', DELETE: 'Delete',
              UNREAD: 'Mark as unread', ARCHIVE: 'Archive'}
TREE = (OPEN_TREE, OPEN_LIST, FOLD_PROJECT, EXPAND_PROJECT, FOLD, EXPAND, TREE_SWITCH, PLUS,
        PROJECT_PLUS, ADD_PROJECT, PROJECT_MENU, PROJECT_RIGHT, MORE, RIGHT, *MENU_ITEMS)
GROUPS = {'all': (*BUTTONS, *COMPOSER, *TREE), 'tree': TREE, 'composer': (MODEL, *COMPOSER), 'pickers': PICKERS}


def prepare_tree(page, button):
    if button == OPEN_TREE:
        if page.eval('view.tree'):
            click(page, '#list-view')
        return
    if not page.eval('view.tree'):
        click(page, '#tree-view')
    page.wait_for(f"document.querySelector('{HEAD}')?.checkVisibility()")
    for control, expanding in ((HEAD, EXPAND_PROJECT), (PARENT + ' .tree-fold', EXPAND)):
        page.wait_for(f"document.querySelector('{control}')?.checkVisibility()")
        expanded = page.eval(f"document.querySelector('{control}').ariaExpanded === 'true'")
        want_open = button != expanding
        if expanded != want_open:
            click(page, control)
        if button == expanding:
            return
    if button in MENU_ITEMS:
        click(page, CHILD, button='right')
        assert page.eval(f"document.querySelector('{button.selector}')?.textContent") == MENU_ITEMS[button]
    elif button in (PLUS, MORE, PROJECT_MENU, PROJECT_PLUS):
        row = PARENT if button == PLUS else CHILD if button == MORE else HEAD
        page.eval(f"document.querySelector('{row}').focus()")


def settle(page):
    # A new menu may still be at opacity zero or moving under the pointer.
    page.eval("""Promise.all(document.getAnimations().filter(a => a.playState === 'running'
        && a.effect?.getComputedTiming().endTime <= 1000).map(a => a.finished.catch(() => {}))).then(() => true)""")


def prepare(page, button, client, source, target, empty, arrived):
    if button == STOP:
        # The UI rejects accidental double clicks immediately after a send.
        if not arrived.wait(10):
            raise AssertionError('模拟服务未收到待停止的请求')
        page.wait_for("view.state.busy && Date.now() - view.sentAt >= 700")
        return
    start(page, client, empty if button == SEND else source)
    page.wait_for('Boolean(view.stream && view.overview?.ready && freehandPanels.summary()?.repo)')
    settle(page)
    if button in TREE:
        prepare_tree(page, button)
    elif button in (LOCK, UNLOCK):
        page.wait_for("document.querySelector('#checkout-lock:enabled')?.checkVisibility()")
        if not page.eval(f"!!document.querySelector('{button.selector}')"):
            click(page, '#checkout-lock')
    elif button == PICK_TARGET:
        click(page, TARGETS.selector)
    elif button in (PICK_MODEL, EFFORT):
        click(page, MODEL.selector)
        page.wait_for("!view.modelsLoading && !!document.querySelector('.model-list button[title=button-model]')")
        if button == EFFORT:
            page.eval(f"window.nextEffort = document.querySelector('{button.selector}').textContent; "
                      "window.oldEffort = effortNow()")
    elif button == SWITCH:
        page.wait_for(f"document.querySelector('{button.selector} [data-menu]')?.dataset.menu === 'session:{target}'")
    elif button == SHOW:
        if page.eval("!$('side').inert"):
            click(page, '#hide-side')
    elif button == PROJECT:
        click(page, '#new')
        settle(page)
        click(page, '.welcome .where')
    elif button == GIT:
        click(page, '.panel-toggle')
    elif button == TOOL:
        click(page, '.turn > summary')
    elif button == COPY:
        # Keep the host clipboard untouched, including when permissions differ across platforms.
        page.eval("void Object.defineProperty(navigator, 'clipboard', "
                  "{value: {writeText: async text => { window.copiedText = text; }}})")
    elif button == TERM:
        click(page, '.workspace-menu')
    elif button == THEME:
        click(page, '#settings')
        page.wait_for("!!document.querySelector('#dialog .pane .switch')")
        click(page, '#dialog [data-tab=appearance]')
    elif button == SEND:
        page.eval("setInput('Button message')")
    page.wait_for(f'document.querySelector({json.dumps(button.selector)})?.checkVisibility()')
    settle(page)


def test_probe(chrome_page):
    # Distinct frames without relying on a particular refresh rate, CDP latency or timer resolution.
    page = chrome_page
    page.eval("""document.body.innerHTML = '<button>Start</button><p hidden>Done</p>';
        document.querySelector('button').onclick = event => {
          event.target.textContent = 'Started';
          requestAnimationFrame(() => document.querySelector('p').hidden = false);
        }""")
    button = Button('Example', 'button', "visible('p')", "q('button').textContent === 'Started'")
    row = measure(page, button)
    assert not row['error'] and 0 <= row['first'] < row['done']
    assert measure(page, button) == dict(first=None, done=None, error='点击前终点已满足')
    page.eval("document.querySelector('p').hidden = true")
    row = measure(page, Button('Example', 'button', "visible('p')", "visible('aside')"))
    assert not row['error'] and row['first'] is None and row['done'] is not None


def test_right_click_probe(chrome_page):
    page = chrome_page
    page.eval("""document.body.innerHTML = '<button>Row</button><menu hidden>Actions</menu>';
        document.querySelector('button').oncontextmenu = event => {
          event.preventDefault();
          if (event.isTrusted && event.button === 2) document.querySelector('menu').hidden = false;
        }""")
    click(page, 'button')
    row = measure(page, Button('Context menu', 'button', "visible('menu')", right=True))
    assert not row['error'] and row['first'] == row['done'] and row['done'] >= 0


def test_buttons(chrome_page, tmp_path, monkeypatch):
    count = int(os.environ.get('FREEHAND_BUTTON_SAMPLES', '3'))
    if count < 1:
        pytest.fail('FREEHAND_BUTTON_SAMPLES must be positive')
    page = chrome_page
    group = os.environ.get('FREEHAND_BUTTON_GROUP', 'all')
    branches = int(os.environ.get('FREEHAND_BUTTON_BRANCHES', '10'))
    if group not in GROUPS or branches < 3:
        pytest.fail('Choose all/tree/composer/pickers and at least three local branches')
    samples = {button: [] for button in GROUPS[group]}
    for i in range(count):
        with monkeypatch.context() as patch, scenario(tmp_path / str(i), patch, branches) as scene:
            for button in samples:
                stage = '准备'
                try:
                    prepare(page, button, *scene)
                    stage = '点击或观测'
                    row = measure(page, button)
                except (AssertionError, RuntimeError) as exc:
                    # Never include page content, URLs or CDP payloads in a report.
                    error = f'{stage}失败（{button.selector}，{type(exc).__name__}）'
                    row = dict(first=None, done=None, error=error)
                samples[button].append(row)
                if i == 0 and not row['error'] and button in (GIT, RIGHT, BRANCHES):
                    review_screenshots(page, {GIT: 'button-perf-git', RIGHT: 'tree-menu', BRANCHES: 'branches'}[button])
            page.call('Page.navigate', {'url': 'about:blank'})
    text = report(samples) + f'\n分组：{group}；本地分支：{branches}；工作树：2。\n'
    if group in ('all', 'composer'):
        text += '未计时：附件按钮的原生文件选择器，在无头 Chrome 中没有可验证的可见终点。\n'
    path = Path(os.environ.get('FREEHAND_BUTTON_REPORT', tmp_path / 'buttons.md'))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    print(f'\n{text}\n报告：{path}')
    if any(r['error'] for rows in samples.values() for r in rows):
        pytest.fail('部分操作未完成，见按钮报告', pytrace=False)
