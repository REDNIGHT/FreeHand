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
from freehand import session, ui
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


def measure(page, button):
    def check(condition):
        return '({q, visible, ready}) => ' + condition if condition else 'null'

    arm = f'({PROBE})({json.dumps(button.selector)}, {check(button.first)}, {check(button.done)})'
    if not page.eval(arm):
        return dict(first=None, done=None, error='点击前终点已满足')
    click(page, button.selector)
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


def history(cwd, text):
    folder = session.create(cwd, interactive=True, web=True)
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
def scenario(root, patch):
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
        git(cwd, 'init', '-b', 'main')
        git(cwd, 'commit', '--allow-empty', '-m', 'initial')
        (cwd / 'change.txt').write_text('change')
        other = root / 'other-project'
        other.mkdir()
        session.set_trust(other, True)
        assert client.request('/api/projects', {'path': str(other)})[0] == 200
        try:
            yield client, history(cwd, 'Source'), history(cwd, 'Target'), create(client), arrived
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
    if button == SWITCH:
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


def test_buttons(chrome_page, tmp_path, monkeypatch):
    count = int(os.environ.get('FREEHAND_BUTTON_SAMPLES', '3'))
    if count < 1:
        pytest.fail('FREEHAND_BUTTON_SAMPLES must be positive')
    page = chrome_page
    samples = {button: [] for button in BUTTONS}
    for i in range(count):
        with monkeypatch.context() as patch, scenario(tmp_path / str(i), patch) as scene:
            for button in BUTTONS:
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
                if button == GIT and i == 0 and not row['error']:
                    review_screenshots(page, 'button-perf-git')
            page.call('Page.navigate', {'url': 'about:blank'})
    text = report(samples)
    path = Path(os.environ.get('FREEHAND_BUTTON_REPORT', tmp_path / 'buttons.md'))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    print(f'\n{text}\n报告：{path}')
    if any(r['error'] for rows in samples.values() for r in rows):
        pytest.fail('部分操作未完成，见按钮报告', pytrace=False)
