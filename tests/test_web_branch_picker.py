"""The composer's complete branch list is searchable without sending a message or changing worktree semantics."""
from __future__ import annotations

import json

import pytest

from browser_ui import click, key, review_screenshots
from test_gitflow import many_branches, repo
import test_web_e2e as e2e
import test_workbench as wb
from test_web_workbench import start

client = wb.client
chrome_page = e2e.chrome_page
CHIP = "#composer .chip.branch"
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
    open_picker(page)
    assert page.eval("[...document.querySelectorAll('.branch-list button')].map(b => b.title)") == branches[1:]
    assert page.eval("document.activeElement.matches('.branches-menu input')")
    assert in_view(page)
    assert page.eval("(() => { const l = document.querySelector('.branch-list'); "
                     "return l.scrollHeight > l.clientHeight; })()")
    review_screenshots(page, "branches-switch" if existing else "branches-worktree")
    key(page, "ArrowUp")
    assert page.eval("document.activeElement.title") == "main"
    key(page, "Home")
    assert page.eval("document.activeElement.title") == "feature/001"
    key(page, "End")
    assert page.eval("document.activeElement.title") == "main"
    search(page, "URE/20")
    assert page.eval("[...document.querySelectorAll('.branch-list button')].map(b => b.title)") == branches[200:205]
    search(page, "")
    assert page.eval("document.querySelectorAll('.branch-list button').length") == 205
    search(page, "no-such-branch")
    assert page.eval("document.querySelector('.branch-list').textContent") == "No branches match"
    key(page, "Enter")
    assert page.eval("Boolean(document.querySelector('.branches-menu')) && !dialog.open")
    assert wb.git(cwd, "branch", "--show-current").strip() == "feature/000"
    search(page, " MAiN ")
    assert page.eval("[...document.querySelectorAll('.branch-list button')].map(b => b.title)") == ["main"]
    assert in_view(page)
    # Confirming an IME candidate must not switch branches or open the worktree dialog.
    page.eval("document.activeElement.dispatchEvent(new KeyboardEvent('keydown', "
              "{key:'Enter', keyCode:229, bubbles:true}))")
    assert page.eval("Boolean(document.querySelector('.branches-menu')) && !dialog.open")
    if existing:
        click(page, ".branch-list button")
    else:
        key(page, "Enter")
    if existing:
        page.wait_for("document.querySelector('#composer .chip.branch').textContent === 'main'")
        assert wb.git(cwd, "branch", "--show-current").strip() == "main"
    else:
        page.wait_for("dialog.open")
        assert "from main" in page.eval("dialog.textContent")
        page.eval("dialog.querySelector('input').select()")
        page.call("Input.insertText", {"text": "freehand/from-main"})
        key(page, "Enter")
        page.wait_for("view.nextWorktree?.base === 'main' && !dialog.open")
        assert page.eval("freehandNewSession()") == {"worktree": {"branch": "freehand/from-main", "base": "main"}}
        assert wb.git(cwd, "branch", "--show-current").strip() == "feature/000"
        open_picker(page)
        click(page, ".branch-before button")  # The Local action remains available after choosing a worktree.
        assert page.eval("freehandNewSession()") == {}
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
    assert page.eval("document.querySelectorAll('.branch-list button').length") == 205
    assert page.eval("document.querySelector('.branches-menu input').value") == ""
    click(page, CHIP)
    assert page.eval("!document.querySelector('.pop')")
    open_picker(page)
    click(page, "#input")
    assert page.eval("!document.querySelector('.pop') && document.activeElement === input")
    open_picker(page)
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
            open_picker(page)
            assert in_view(page)
            key(page, "ArrowUp")
            assert page.eval("document.activeElement.title") == "main"
            search(page, "main")
            assert in_view(page)
            review_screenshots(page, f"branches-{existing}-{width}")
            key(page, "Escape")
    assert not page.exceptions


def test_only_current_branch_still_offers_actions_and_localized_search(client, chrome_page):
    page = chrome_page
    repo(client.hub.cwd)
    start(page, client, wb.create(client))
    page.eval("freehandPanels.refresh({pr:false})")
    page.eval("document.documentElement.lang = 'zh-CN'")
    open_picker(page)
    assert page.eval("document.querySelector('.branches-menu input').placeholder") == "搜索分支"
    assert page.eval("document.querySelector('.branch-list').textContent") == "没有其他分支"
    key(page, "ArrowDown")
    key(page, "Enter")
    assert page.eval("Boolean(document.querySelector('.branches-menu')) && !dialog.open")
    assert page.eval("document.querySelector('.branch-after').textContent") == "新建分支…打开 Git 面板"
    click(page, ".branch-after button")
    page.wait_for("dialog.open")
    assert "新建分支" in page.eval("dialog.textContent")
    assert not page.exceptions


def test_switch_existing_worktree_keeps_conversation_and_draft(client, chrome_page, tmp_path):
    cwd, page = client.hub.cwd, chrome_page
    repo(cwd)
    target = tmp_path / "linked 中文"
    wb.git(cwd, "worktree", "add", "-b", "feature/native", str(target))
    (target / "new-folder-only").write_text("here")
    sid = wb.create(client)
    start(page, client, sid)
    page.eval("freehandPanels.refresh({pr:false})")
    page.eval("freehandWorkbench.open('files')")
    page.wait_for("document.querySelector('.file-tree')?.textContent.includes('a.txt')")
    click(page, "#input")
    page.call("Input.insertText", {"text": "A draft"})
    open_picker(page)
    assert page.eval("document.querySelector('.branch-path').title") == str(cwd)
    search(page, "feature/native")
    assert page.eval("[...document.querySelectorAll('.branch-list button')].map(b => b.title)") == ["feature/native"]
    page.eval("document.documentElement.style.setProperty('--drawer-width', '340px')")
    click(page, ".branch-after button:last-child")
    page.wait_for("Boolean(document.querySelector('.wb-tabs [data-name=Worktrees]'))")
    click(page, ".wb-tabs [data-name=Worktrees]")
    page.wait_for("document.querySelectorAll('.git-worktree').length === 2")
    assert page.eval("""[...document.querySelectorAll('.git-worktree')].map(row =>
        [...row.querySelectorAll('button')].map(b => [b.textContent, b.disabled]))""") == [
        [["Current", True], ["Open project", False], ["Remove", True]],
        [["Switch", False], ["Open project", False], ["Remove", False]],
    ]
    assert page.eval("""[...document.querySelectorAll('.git-worktree')].every(row => {
        const rects = [...row.children].map(n => n.getBoundingClientRect());
        return rects.every(r => r.width > 0 && Math.abs(r.top + r.height / 2 - rects[0].top - rects[0].height / 2) < 1)
          && row.scrollWidth <= row.clientWidth;
    })""")
    click(page, ".git-worktree button:first-of-type:not(:disabled)")
    page.wait_for("dialog.open")
    assert str(target) in page.eval("dialog.textContent")
    click(page, "dialog[open] .ink")
    page.wait_for("document.querySelector('.chip.branch').textContent.includes('feature/native')")
    page.wait_for("document.querySelector('.wb-tabs .on')?.dataset.name === 'Worktrees'")
    page.wait_for("document.querySelector('.git-worktree button:disabled')?.closest('.card')"
                  "?.textContent.includes('feature/native')")
    open_picker(page)
    assert page.eval("document.querySelector('.branch-path').title") == str(target)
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


def test_branch_picker_follows_worktree_created_by_a_turn(client, chrome_page, tmp_path, monkeypatch):
    from fakes import FakeResponses, call, say
    from freehand import session
    page, cwd = chrome_page, client.hub.cwd
    repo(cwd)
    target = tmp_path / 'login'
    server = FakeResponses([[call('bash', 1, command='git worktree add -b feature/login ../login', timeout_s=10)],
                            [say('Created the worktree.')]])
    try:
        session.save_setting('api_base', server.url)
        monkeypatch.setattr(session, 'auto_titles', lambda: False)
        sid = wb.create(client)
        start(page, client, sid)
        page.eval('freehandPanels.refresh({pr:false})')
        open_picker(page)
        search(page, 'login')
        assert client.request(f'/api/sessions/{sid}/message', {'text': 'Create a login worktree'})[0] == 200
        page.wait_for("freehandPanels.summary()?.branches.includes('feature/login') && !view.state.busy")
        assert page.eval("document.querySelector('.branch-list button')?.title") == 'feature/login'
        assert page.eval('view.state.cwd') == str(cwd)
        click(page, '.branch-list button')
        page.wait_for('dialog.open')
        assert str(target) in page.eval('dialog.textContent')
        click(page, 'dialog[open] .ink')
        page.wait_for("document.querySelector('.chip.branch').textContent.includes('feature/login')")
        assert page.eval('view.state.cwd') == str(target)
        assert wb.git(cwd, 'branch', '--show-current').strip() == 'main'
        assert not page.exceptions
    finally:
        server.close()


def test_occupied_branch_prompts_instead_of_checking_out_twice(client, chrome_page, tmp_path):
    page, cwd = chrome_page, client.hub.cwd
    repo(cwd)
    target = tmp_path / 'linked 中文'
    start(page, client, wb.create(client))
    page.eval('freehandPanels.refresh({pr:false})')
    wb.git(cwd, 'branch', 'feature/linked')
    open_picker(page)
    page.wait_for("document.querySelector('.branch-list button')?.title === 'feature/linked'")
    # Even the freshly opened menu can become stale before the person picks a branch.
    wb.git(cwd, 'worktree', 'add', str(target), 'feature/linked')
    click(page, '.branch-list button')
    page.wait_for('dialog.open || !!document.querySelector("#notice")?.textContent', timeout=5)
    assert page.eval('dialog.open'), page.eval('document.querySelector("#notice")?.textContent')
    assert str(target) in page.eval('dialog.textContent')
    key(page, 'Escape')
    assert page.eval('view.state.cwd') == str(cwd)
    assert not page.exceptions
