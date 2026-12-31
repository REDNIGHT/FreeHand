"""The composer's complete branch list is searchable without sending a message or changing worktree semantics."""
from __future__ import annotations

import json

import pytest

from browser_ui import click_worktree, hover_worktree, save_worktrees
from browser_ui import click, key, review_screenshots
from test_gitflow import many_branches, repo
import test_web_e2e as e2e
import test_workbench as wb
from test_web_checkout_draft import edit
from test_web_workbench import start

client = wb.client
chrome_page = e2e.chrome_page
CHIP = "#checkout-bar .chip.branch"
SEARCH = ".branches-menu input[type=search]"


def search(page, text):
    click(page, SEARCH)
    page.eval(f"document.querySelector({json.dumps(SEARCH)}).select()")
    page.call("Input.insertText", {"text": text})


def open_picker(page):
    click(page, CHIP)
    page.wait_for("Boolean(document.querySelector('.pop'))")


def in_view(page):
    return page.eval("(() => { const r = document.querySelector('.pop').getBoundingClientRect(); "
                     "return r.left >= 8 && r.top >= 8 && r.right <= innerWidth - 8 "
                     "&& r.bottom <= innerHeight - 8; })()")


@pytest.mark.parametrize("existing", [False, True], ids=["new-worktree", "switch"])
def test_all_branches_can_be_searched_and_main_selected(client, chrome_page, existing):
    cwd, page = client.hub.cwd, chrome_page
    branches = many_branches(cwd)
    sid = wb.create(client)
    start(page, client, sid)
    if not existing:
        page.eval(f"openFolder({json.dumps(str(cwd))})")
        page.wait_for("!view.session && Boolean(view.cwd)")
    page.eval("freehandPanels.refresh({pr:false})")
    click(page, "#input")
    page.call("Input.insertText", {"text": "Keep this draft"})
    if not existing:
        page.wait_for("!!document.querySelector('.draft-summary')")
        edit(page, 'target', '')
        names = "[...document.querySelectorAll('.draft-target')].map(b => b.title)"
        assert page.eval(names) == [*branches, 'No mainline']
        page.call('Input.insertText', {'text': ' MaIN '})
        assert page.eval(names) == ['main']
        key(page, 'Enter')
        assert page.eval('freehandNewSession(true)')['worktree']['target'] == 'main'
        assert page.eval('freehandNewSession(true)')['worktree']['action'] == 'use'
        assert wb.git(cwd, 'branch', '--show-current').strip() == 'feature/000'
        assert page.eval('input.value') == 'Keep this draft' and not page.exceptions
        return
    open_picker(page)
    names = "[...document.querySelectorAll('.branch-list [role=menuitem]')].map(b => b.title)"
    assert page.eval(names) == branches[1:]
    assert page.eval("document.activeElement.matches('.branches-menu input')")
    assert page.eval("[...document.querySelectorAll('.branch-list [role=menuitem]')].every(b => "
                     "b.textContent === b.title && b.querySelector('.ref-branch svg'))")
    assert page.eval("!!document.querySelector('.checkout-current .ref-branch svg')")
    heading = "document.querySelector('.branches-menu > :first-child .checkout-current')"
    assert page.eval(heading + '.textContent').startswith('feature/000')
    assert page.eval(heading + ".querySelectorAll('.ref-heading > svg').length") == 0
    assert in_view(page)
    assert page.eval("(() => { const l = document.querySelector('.branch-list'); "
                     "return l.scrollHeight > l.clientHeight; })()")
    review_screenshots(page, "branches-switch")
    key(page, "ArrowUp")
    assert page.eval("document.activeElement.title") == "main"
    key(page, "Home")
    assert page.eval("document.activeElement.title") == "feature/001"
    key(page, "End")
    assert page.eval("document.activeElement.title") == "main"
    key(page, "ArrowDown")
    assert page.eval("document.activeElement.title") == "feature/001"
    key(page, "ArrowUp")
    assert page.eval("document.activeElement.title") == "main"
    search(page, "URE/20")
    assert page.eval(names) == branches[200:205]
    search(page, "")
    assert page.eval("document.querySelectorAll('.branch-list [role=menuitem]').length") == 205
    search(page, "no-such-branch")
    assert page.eval(heading + '.textContent').startswith('feature/000')
    assert page.eval(heading + ".querySelectorAll('.ref-heading > svg').length") == 0
    assert page.eval("document.querySelector('.branch-list').textContent") == "No branches match"
    key(page, "Enter")
    assert page.eval("Boolean(document.querySelector('.branches-menu')) && !dialog.open")
    assert wb.git(cwd, "branch", "--show-current").strip() == "feature/000"
    search(page, " MAiN ")
    assert page.eval(names) == ["main"]
    assert in_view(page)
    # Confirming an IME candidate must not switch branches or open the worktree dialog.
    page.eval("document.activeElement.dispatchEvent(new KeyboardEvent('keydown', "
              "{key:'Enter', keyCode:229, bubbles:true}))")
    assert page.eval("Boolean(document.querySelector('.branches-menu')) && !dialog.open")
    click(page, ".branch-list button")
    page.wait_for("document.querySelector('#checkout-bar .chip.branch').textContent === 'main'")
    assert wb.git(cwd, "branch", "--show-current").strip() == "main"
    assert page.eval("input.value") == "Keep this draft"
    assert client.hub.controller(sid).agent.meta["model_calls"] == 0
    assert not page.exceptions


def test_branch_picker_dismissal_search_reset_and_small_viewports(client, chrome_page):
    page = chrome_page
    many_branches(client.hub.cwd)
    start(page, client, wb.create(client))
    page.eval("freehandPanels.refresh({pr:false})")
    open_picker(page)
    search(page, "main")
    key(page, "Escape")
    assert page.eval("!document.querySelector('.pop') && document.activeElement.matches('.chip.branch')")
    open_picker(page)
    assert page.eval("document.querySelectorAll('.branch-list [role=menuitem]').length") == 205
    assert page.eval("document.querySelector('.branches-menu input').value") == ""
    click(page, CHIP)
    assert page.eval("!document.querySelector('.pop')")
    open_picker(page)
    click(page, "#input")
    assert page.eval("!document.querySelector('.pop') && document.activeElement === input")
    open_picker(page)
    key(page, "Tab", 8)
    assert page.eval("document.activeElement.matches('.ref-refresh')")
    key(page, "Tab", 8)
    assert page.eval("document.activeElement.matches('.checkout-tools button')")
    key(page, "Tab", 8)
    assert page.eval("!document.querySelector('.pop')")
    open_picker(page)
    page.set_viewport(390, 600)
    assert page.eval("!document.querySelector('.pop')")
    for existing in (True, False):
        if not existing:
            page.eval(f"openFolder({json.dumps(str(client.hub.cwd))})")
            page.eval("freehandPanels.refresh({pr:false})")
        for width, height in ((390, 600), (640, 360)):
            page.set_viewport(width, height)
            if existing:
                open_picker(page)
            else:
                page.wait_for("!!document.querySelector('.draft-summary')")
                edit(page, 'target', 'main')
                key(page, 'ArrowUp')
                assert page.eval("document.activeElement.title") == 'main'
                assert page.eval("document.querySelector('.draft-options').getBoundingClientRect().right <= innerWidth")
                review_screenshots(page, f"branches-{existing}-{width}")
                continue
            assert in_view(page)
            key(page, "ArrowUp")
            assert page.eval("document.activeElement.title") == "main"
            search(page, "main")
            assert in_view(page)
            review_screenshots(page, f"branches-{existing}-{width}")
            key(page, "Escape")
    assert not page.exceptions


def test_only_current_branch_shows_localized_search_without_extra_actions(client, chrome_page):
    page = chrome_page
    repo(client.hub.cwd)
    start(page, client, wb.create(client))
    page.eval("freehandPanels.refresh({pr:false})")
    page.eval("document.documentElement.lang = 'zh-CN'")
    open_picker(page)
    assert page.eval("document.querySelector('.branches-menu input').placeholder") == "搜索分支"
    assert page.eval("document.querySelector('.branch-list').textContent") == "没有其他分支"
    assert page.eval("document.querySelector('.branches-menu > :first-child .checkout-current').innerText") == 'main'
    key(page, "ArrowDown")
    key(page, "Enter")
    assert page.eval("Boolean(document.querySelector('.branches-menu')) && !dialog.open")
    assert not page.eval("document.querySelector('.branches-menu button:not(.ref-refresh, .checkout-tools button), "
                         ".branch-path')")
    assert str(client.hub.cwd) not in page.eval("document.querySelector('.branches-menu').textContent")
    assert not page.exceptions


def test_worktree_search_single_line_paths_and_keyboard(client, chrome_page, tmp_path, isolated_home):
    cwd, page = client.hub.cwd, chrome_page
    repo(cwd)
    target = isolated_home / ("parent path " * 6) / "Login 空格"
    target.parent.mkdir()
    wb.git(cwd, "worktree", "add", "-b", "feature/signin", str(target))
    other = tmp_path / ("长名称 " * 18 + "end")
    wb.git(cwd, "worktree", "add", "-b", "other", str(other))
    sid = wb.create(client)
    save_worktrees(client)
    start(page, client, sid)
    page.set_viewport(1800, 800)
    page.wait_for("document.querySelector('.chip.worktree')?.checkVisibility()")
    click(page, '.chip.worktree')
    page.wait_for("document.activeElement.matches('.worktrees-menu input[type=search]')")
    current = "document.querySelector('.worktrees-menu > :first-child .checkout-current .tree-path')"
    assert page.eval(current + '.textContent') == str(cwd)
    paths = page.eval("[...document.querySelectorAll('.worktree-list .tree-path')].map(p => p.textContent)")
    assert set(paths) == {str(target), str(other)}
    assert page.eval("""(() => {
        const menu = document.querySelector('.worktrees-menu'), list = menu.querySelector('.worktree-list');
        const widest = Math.max(...[...menu.querySelectorAll('.tree-path')].map(p => p.offsetWidth));
        const tools = list.querySelector('.checkout-tools').offsetWidth;
        return widest > 420 && menu.offsetWidth >= widest && menu.offsetWidth < widest + tools + 100
          && list.scrollWidth <= list.clientWidth && menu.querySelector('.checkout-current').scrollLeft === 0;
    })()""")
    assert in_view(page)
    key(page, 'Escape')
    page.set_viewport(320, 600)
    click(page, '.chip.worktree')
    page.wait_for("document.activeElement.matches('.worktrees-menu input[type=search]')")
    assert page.eval('document.activeElement.placeholder') == 'Search worktrees'
    assert in_view(page)
    assert page.eval(current + '.title') == str(cwd)
    assert page.eval(current + '.textContent') == str(cwd)
    assert page.eval("document.querySelector('.checkout-current .tree-count').textContent") == '1'
    assert page.eval("document.querySelectorAll('.worktree-list [role=menuitem]').length") == 2
    assert not page.eval("[...document.querySelectorAll('.worktree-list [role=menuitem]')].some(b => b.title === "
                         + json.dumps(str(cwd)) + ")")
    assert 'Manage worktrees' not in page.eval("document.querySelector('.worktrees-menu').textContent")
    assert page.eval("""[...document.querySelectorAll('.worktree-list .tree-path')].every(path => {
        const line = parseFloat(getComputedStyle(path).lineHeight) || 21;
        return path.offsetHeight <= line + 1 && path.scrollWidth <= path.clientWidth && path.clientWidth > 0
          && getComputedStyle(path).textOverflow !== 'ellipsis';
    })""")
    assert page.eval("""(() => {
        const list = document.querySelector('.worktree-list');
        const tools = list.querySelector('.checkout-tools').getBoundingClientRect();
        if (tools.right > list.getBoundingClientRect().right) return false;
        list.scrollLeft = list.scrollWidth;
        return list.scrollLeft > 0 && [...list.querySelectorAll('.tree-path')].every(p =>
          p.getBoundingClientRect().right <= list.getBoundingClientRect().right);
    })()""")
    page.call('Input.insertText', {'text': 'not-there'})
    assert page.eval(current + '.title') == str(cwd)
    assert page.eval("document.querySelector('.worktree-list').textContent") == 'No worktrees match'
    key(page, 'Enter')
    assert page.eval("!dialog.open && document.activeElement.matches('.worktrees-menu input')")
    page.eval('document.activeElement.select()')
    page.call('Input.insertText', {'text': ' SIGNIN '})
    assert page.eval("[...document.querySelectorAll('.other-tree')].map(b => b.title)") == [str(target)]
    page.eval('document.activeElement.select()')
    page.call('Input.insertText', {'text': 'login 空格'})
    page.eval("document.activeElement.dispatchEvent(new KeyboardEvent('keydown', "
              "{key:'Enter', keyCode:229, bubbles:true}))")
    assert in_view(page) and not page.eval('dialog.open')
    key(page, 'ArrowDown')
    assert page.eval('document.activeElement.title') == str(target)
    key(page, 'Enter')
    page.wait_for('dialog.open')
    assert str(target) in page.eval('dialog.textContent')
    key(page, 'Escape')
    page.wait_for('!dialog.open')
    assert page.eval('view.state.cwd') == str(cwd)
    page.eval("freehandLanguage('zh')")
    click(page, '.chip.worktree')
    page.wait_for("document.activeElement.placeholder === '搜索工作树'")
    assert page.eval('document.activeElement.value') == ''
    key(page, 'Escape')
    assert page.eval("document.activeElement.matches('.chip.worktree')")
    assert not page.exceptions


def test_switch_existing_worktree_keeps_conversation_and_draft(client, chrome_page, tmp_path):
    cwd, page = client.hub.cwd, chrome_page
    repo(cwd)
    target = tmp_path / "linked 中文"
    wb.git(cwd, "worktree", "add", "-b", "feature/native", str(target))
    (target / "new-folder-only").write_text("here")
    sid = wb.create(client)
    save_worktrees(client)
    start(page, client, sid)
    page.eval("freehandPanels.refresh({pr:false})")
    page.eval("freehandWorkbench.open('files')")
    page.wait_for("document.querySelector('.file-tree')?.textContent.includes('a.txt')")
    click(page, "#input")
    page.call("Input.insertText", {"text": "A draft"})
    open_picker(page)
    assert not page.eval("!!document.querySelector('.branch-path, .branch-after')")
    assert str(cwd) not in page.eval("document.querySelector('.branches-menu').textContent")
    search(page, "feature/native")
    assert page.eval("[...document.querySelectorAll('.branch-list [role=menuitem]')].map(b => b.title)") == [
        "feature/native"]
    page.eval("document.documentElement.style.setProperty('--drawer-width', '340px')")
    key(page, "Escape")
    page.eval("freehandWorkbench.open('git')")
    page.wait_for("Boolean(document.querySelector('.wb-tabs [data-name=Worktrees]'))")
    click(page, ".wb-tabs [data-name=Worktrees]")
    page.wait_for("document.querySelectorAll('.git-worktree').length === 2")
    assert page.eval("""[...document.querySelectorAll('.git-worktree')].map(row =>
        [...row.querySelectorAll('button')].map(b => [b.title, b.disabled]))""") == [
        [["Open project", False], ["Remove", True]],
        [["Switch worktree", False], ["Open project", False], ["Remove", False]],
    ]
    assert page.eval("!!document.querySelector('.git-worktree[aria-current=true] .ref-current')")
    assert page.eval("document.querySelector('.tree-switch path').getAttribute('d') === ICONS.switchRef")
    page.call('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': 5, 'y': 5})
    page.wait_for("getComputedStyle(document.querySelector('.tree-switch')).opacity === '0'")
    hover_worktree(page, '.tree-switch')
    assert page.eval("""[...document.querySelectorAll('.git-worktree')].every(row => {
        const rects = [...row.children].map(n => n.getBoundingClientRect());
        return rects.every(r => r.width > 0 && Math.abs(r.top + r.height / 2 - rects[0].top - rects[0].height / 2) < 1)
          && row.scrollWidth <= row.clientWidth;
    })""")
    review_screenshots(page, 'git-worktree-icons')
    click(page, '.tree-switch')
    page.wait_for("dialog.open")
    assert str(target) in page.eval("dialog.textContent")
    page.eval(r"""window.switchReads = []; window.originalApi = api;
        api = (url, data) => {
          if (!data && url.startsWith("/api/workbench/git-summary")) switchReads.push(url);
          return originalApi(url, data);
        };""")
    click(page, "dialog[open] .ink")
    page.wait_for("document.querySelector('.chip.branch').textContent.includes('feature/native')")
    page.wait_for("document.querySelector('.wb-tabs .on')?.dataset.name === 'Worktrees'")
    page.wait_for("document.querySelector('.git-worktree[aria-current=true]')"
                  "?.textContent.includes('feature/native')")
    assert page.eval("switchReads.map(url => new URL(url, location).pathname)") == ['/api/workbench/git-summary']
    review_screenshots(page, "manual-worktree")
    open_picker(page)
    assert str(target) not in page.eval("document.querySelector('.branches-menu').textContent")
    assert page.eval("document.querySelector('.chip.worktree').title") == str(target)
    key(page, "Escape")
    page.eval("freehandWorkbench.open('files')")
    page.wait_for("document.querySelector('.file-tree')?.textContent.includes('new-folder-only')")
    assert page.eval("view.session") == sid
    assert page.eval("view.state.cwd") == str(target)
    assert page.eval("input.value") == "A draft"
    assert wb.git(cwd, "branch", "--show-current").strip() == "main"
    # A switch from a second tab reaches the original window without reopening the conversation.
    result, state = wb.post(client, "switch-worktree", sid, path=str(cwd), branch="main", **{"from": str(target)})
    assert result == 200, state
    page.wait_for("document.querySelector('.chip.branch').textContent.includes('main')")
    page.wait_for("document.querySelector('.file-tree')?.textContent.includes('a.txt')")
    assert "new-folder-only" not in page.eval("document.querySelector('.file-tree').textContent")
    assert page.eval("input.value") == "A draft"
    assert not page.exceptions


def test_switch_explains_unsupported_git_without_changing_folder(client, chrome_page, tmp_path, monkeypatch):
    import os
    import shlex
    import shutil
    import subprocess
    cwd, page = client.hub.cwd, chrome_page
    repo(cwd)
    wb.git(cwd, 'worktree', 'add', '-b', 'login', str(tmp_path / 'linked'))
    sid = wb.create(client)
    save_worktrees(client)
    start(page, client, sid)
    page.eval("freehandLanguage('zh')")
    # An older Git can list checkouts for the panel but rejects NUL framing when switching.
    binary = tmp_path / 'old git' / 'git'
    binary.parent.mkdir()
    binary.write_text(f'''#!/bin/sh
case "$*" in
    --version) echo 'git version 2.24.3 (Apple Git-128)' ;;
    *'worktree list --porcelain -z') echo "error: unknown switch 'z'" >&2; exit 129 ;;
    *) exec {shlex.quote(shutil.which('git'))} "$@" ;;
esac
''')
    binary.chmod(0o755)
    # Keep the host's first-launch check outside the worktree query's two-second deadline.
    assert 'Apple Git-128' in subprocess.check_output([binary, '--version'], text=True, timeout=15)
    monkeypatch.setenv('PATH', str(binary.parent) + os.pathsep + os.environ['PATH'])
    page.eval("freehandWorkbench.open('git', {worktrees:true})")
    page.wait_for("document.querySelector('.git-worktree .tree-open')?.title === '打开项目'")
    click_worktree(page, '.git-worktree .tree-switch')
    page.wait_for('dialog.open')
    click(page, 'dialog[open] .ink')
    page.wait_for("document.querySelector('#notice').textContent.includes('升级 Git')")
    message = page.eval("document.querySelector('#notice').textContent")
    assert '2.24.3 (Apple Git-128)' in message and str(binary) in message
    assert 'PATH' in message and 'unknown switch' not in message
    assert page.eval('view.state.cwd') == str(cwd) and client.hub.controller(sid).cwd == cwd
    assert not page.exceptions


def test_branch_names_are_not_translated_as_controls(client, chrome_page):
    cwd, page = client.hub.cwd, chrome_page
    repo(cwd)
    wb.git(cwd, 'checkout', '-b', 'Copy')
    wb.git(cwd, 'branch', 'Settings')
    start(page, client, wb.create(client))
    page.eval('freehandPanels.refresh({pr:false})')
    open_picker(page)
    page.eval("freehandLanguage('fr')")
    page.wait_for("document.documentElement.lang === 'fr'")
    assert page.eval(f"document.querySelector('{CHIP}').textContent") == 'Copy'
    assert 'Settings' in page.eval("[...document.querySelectorAll('.branch-list [role=menuitem]')].map(b => b.title)")
