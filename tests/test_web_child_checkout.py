"""New child conversations can select an existing checkout without creating one."""
from browser_ui import click, review_screenshots, save_worktrees
from freehand import conversation_branch, merge_target, session
from test_gitflow import client as git_client, repo as git_repo
from test_web_checkout_draft import edit, fields
from test_web_e2e import chrome_page as browser
from test_web_hg_draft import send
from test_web_workbench import start
from test_workbench import create, git
from test_workspace_context import model as responses

client = git_client
chrome_page = browser
model = responses


def test_child_selects_existing_checkout(client, tmp_path, model, chrome_page):
    root, page = client.hub.cwd, chrome_page
    git_repo(root)
    parent = create(client)
    other = tmp_path / 'other'
    git(root, 'worktree', 'add', '-b', 'topic', str(other))
    save_worktrees(client)
    before = git(root, 'worktree', 'list')
    start(page, client, parent)
    page.eval('newFromCurrent()')
    page.wait_for("!!document.querySelector('.draft-trees [data-key$=\"/other\"]')")
    assert not page.eval("document.querySelector('.draft-header button:not(.tree-refresh)')")
    click(page, '.draft-trees [data-key$="/other"]')
    child = send(page, client)
    assert child.cwd == other and session.info(child.dir)['tree_parent'] == parent
    assert git(root, 'worktree', 'list') == before and len(model.requests) == 1


def test_child_uses_paired_names_mainline_and_parent_commit(client, tmp_path, model, chrome_page):
    from test_gitflow import switch
    root, page = client.hub.cwd, chrome_page
    git_repo(root)
    parent = create(client)
    folder = tmp_path / 'login'
    git(root, 'worktree', 'add', '-b', 'feature/login', str(folder))
    git(root, 'worktree', 'add', '-b', 'occupied', str(tmp_path / 'login-01'))
    git(root, 'branch', 'feature/login-02')
    git(root, 'branch', 'local-dev')
    assert switch(client, parent, root, folder, 'feature/login')[0] == 200
    conversation_branch.save_merge(client.hub.controller(parent).dir, {'target': 'local-dev'})
    before = git(root, 'worktree', 'list')
    save_worktrees(client)
    start(page, client, parent)
    page.set_viewport(1480, 900)
    page.eval("freehandLanguage('zh'); newFromCurrent()")
    page.wait_for("!!document.querySelector('.draft-summary input')")
    assert fields(page) == ['', 'login-03', 'feature/login-03', 'feature/login']
    assert not page.eval("document.querySelector('.draft-trees .draft-option[aria-pressed=true]')")
    assert page.eval("[...document.querySelectorAll('.draft-summary small')].map(b=>b.textContent)") == ['新建', '新建', '']
    assert git(root, 'worktree', 'list') == before and not model.requests
    review_screenshots(page, 'child-checkout-inputs')
    edit(page, 'prefix', 'fix')
    assert fields(page) == ['fix', 'login-03', 'login-03', 'feature/login']
    assert page.eval('freehandNewSession(true)')['worktree']['directory'] == 'fix/login-03'
    edit(page, 'directory', 'login-ui')
    assert fields(page) == ['fix', 'login-ui', 'login-ui', 'feature/login']
    edit(page, 'branch', 'custom/example')
    edit(page, 'directory', 'component')
    assert fields(page) == ['custom', 'component', 'example', 'feature/login']
    edit(page, 'directory', 'login-03')
    edit(page, 'branch', 'feature/login-03')
    git(folder, 'commit', '--allow-empty', '-m', 'parent advanced after opening the draft')
    child = send(page, client)
    assert child.cwd.name == 'login-03' and session.info(child.dir)['tree_parent'] == parent
    assert git(child.cwd, 'branch', '--show-current').strip() == 'feature/login-03'
    assert git(child.cwd, 'rev-parse', 'HEAD') == git(folder, 'rev-parse', 'HEAD')
    assert merge_target.choices(child, child.cwd)['target'] == 'feature/login'


def test_create_empty_child_keeps_parent_and_allows_auto_title(client, chrome_page, model, monkeypatch):
    monkeypatch.setattr(session, 'auto_titles', lambda: True)
    page = chrome_page
    git_repo(client.hub.cwd)
    parent = create(client)
    start(page, client, parent)
    page.eval("freehandLanguage('zh'); newFromCurrent()")
    page.wait_for("!!document.querySelector('.draft-summary input')")
    _, directory, branch, target = fields(page)
    click(page, '#create-session')
    page.wait_for("view.session && !view.sending && $('title').textContent === '未命名对话'")
    page.wait_for("$('side').innerText.includes('未命名对话')")
    child = client.hub.controller(page.eval('view.session'))
    info = session.info(child.dir)
    assert info['tree_parent'] == parent and not info['title'] and not model.requests
    assert child.cwd.name == directory and git(child.cwd, 'branch', '--show-current').strip() == branch
    assert merge_target.choices(child, child.cwd)['target'] == target == 'main'
    start(page, client, child.dir.name)
    page.wait_for("$('side').querySelector('.current .name')?.innerText === "
                  "freehandI18n.translate('Untitled conversation')")
    click(page, '#title')
    click(page, '#input')
    assert not model.requests and not session.info(child.dir)['title']
    assert send(page, client) is child
    page.wait_for("$('title').textContent === 'OK'")
    assert len(model.requests) == 2 and session.info(child.dir)['title'] == 'OK'


def test_child_does_not_adopt_newly_occupied_suggestion(client, tmp_path, model, chrome_page):
    root, page = client.hub.cwd, chrome_page
    git_repo(root)
    start(page, client, create(client))
    page.eval('newFromCurrent()')
    page.wait_for("!!document.querySelector('.draft-summary input')")
    names = fields(page)
    git(root, 'worktree', 'add', '-b', 'unrelated', str(tmp_path / names[1]))
    page.eval("setInput('Keep this'); grow()")
    for button in ('#create-session', '#send'):
        click(page, button)
        page.wait_for("!view.sending && !$('notice').hidden")
        assert 'name in use' in page.eval("$('notice').innerText")
        assert not page.eval('view.session') and page.eval('input.value') == 'Keep this'
        assert fields(page) == names and not model.requests
    assert not git(root, 'branch', '--list', names[2])


def test_missing_parent_checkout_still_allows_manual_selection(client, tmp_path, chrome_page, model):
    from test_gitflow import switch
    root, page = client.hub.cwd, chrome_page
    git_repo(root)
    parent = create(client)
    previous = tmp_path / 'previous'
    git(root, 'worktree', 'add', '-b', 'previous', str(previous))
    assert switch(client, parent, root, previous, 'previous')[0] == 200
    start(page, client, parent)
    git(root, 'worktree', 'move', str(previous), str(tmp_path / 'moved'))
    page.eval("freehandLanguage('zh'); newFromCurrent()")
    page.wait_for("!!document.querySelector('.draft-trees .draft-option')")
    assert page.eval("document.querySelector('.toast-message')?.textContent.includes('请手动选择工作树')")
    review_screenshots(page, 'child-checkout-manual')
    click(page, '.draft-trees .draft-option')
    child = send(page, client)
    assert child.cwd == root and session.info(child.dir)['tree_parent'] == parent
    assert len(model.requests) == 1
