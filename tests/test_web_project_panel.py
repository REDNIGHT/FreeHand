"""The tree's project selection never borrows a conversation for a project action."""
from browser_ui import click, key, refresh_worktrees, review_screenshots
from freehand import server, session
from freehand.vcs import hg
from test_conversation_tree import saved
from test_gitflow import repo as git_repo
from test_mercurial import client as mercury, repo as hg_repo
from test_web_e2e import chrome_page as browser
from test_web_workbench import start
from test_workbench import client as project, get, git, post

client = project
hg_client = mercury
repo = hg_repo
chrome_page = browser
head = '#tree-groups .proj-head'


def select(page):
    page.set_viewport(1400, 820)
    page.eval("freehandLanguage('zh'); $('tree-view').click()")
    page.wait_for(f"!!document.querySelector('{head} .name')")
    click(page, head + ' .name')
    page.wait_for("!!document.querySelector('.project-info')")
    assert page.eval("!view.session && !$('log').children.length && !$('dock').checkVisibility()")


def test_select_project_and_return_to_conversation(client, chrome_page):
    root = client.hub.cwd
    git_repo(root)
    other = root.parent / 'review'
    git(root, 'worktree', 'add', '-b', 'feature/native', str(other))
    sid = saved(root, '整理项目文档', 2).name
    saved(other, '审核分支', 1, worktree={'project': root, 'branch': 'feature/native'})
    scripts = [{'name': '单元测试', 'command': 'python -m pytest'}]
    assert post(client, 'scripts', folder=str(root), items=scripts)[0] == 200
    page = chrome_page
    start(page, client, sid)
    page.eval("setInput('unfinished'); keepDraft()")
    select(page)
    assert page.eval("[...document.querySelectorAll('.drawer-tabs button')].map(t => t.dataset.panel)") == [
        'project', 'projectTrees', 'projectBranches', 'projectSkills']
    assert page.eval("document.querySelector('.drawer-tabs [data-panel=project]').textContent") == '项目'
    assert page.eval("document.querySelector('.project-scripts code').textContent") == 'python -m pytest'
    click(page, '.project-heading button')
    page.eval("document.querySelector('.script-row input').select()")
    page.call('Input.insertText', {'text': '运行单元测试'})
    click(page, 'dialog .primary')
    page.wait_for("document.querySelector('.project-scripts b').textContent === '运行单元测试'")
    page.eval("document.querySelector('.project-sources input').value='docs；notes';"
              "document.querySelector('.project-sources').requestSubmit()")
    page.wait_for("document.querySelector('.project-sources input').value === 'docs;notes'")
    _, binding = client.request(f'/api/sessions/{sid}/task-panel', {'action': 'binding'})
    assert binding['directories'] == ['docs', 'notes']
    page.wait_for("!$('toasts').childElementCount")
    review_screenshots(page, 'project-settings')
    click(page, '[data-panel=projectBranches]')
    page.wait_for("document.querySelector('.project-refs')?.textContent.includes('feature/native')")
    assert page.eval("!document.querySelector('#drawer-tools .refresh')")
    review_screenshots(page, 'project-branches')
    git(root, 'branch', 'feature/added')
    click(page, '.project-panel .wb-filter + .refresh')
    page.wait_for("document.querySelector('.project-refs')?.textContent.includes('feature/added')")
    page.eval("const q=document.querySelector('.project-panel input'); q.value='main'; q.oninput()")
    assert page.eval("document.querySelectorAll('.project-refs code').length") == 1
    assert not page.eval("!!document.querySelector('.project-refs button')")
    click(page, '[data-panel=projectTrees]')
    refresh_worktrees(page)
    page.wait_for("document.querySelectorAll('.git-worktree').length === 2")
    assert not page.eval("!!document.querySelector('.project-panel .wb-tabs, .git-heading')")
    assert page.eval("document.querySelectorAll('.git-worktree button').length") == 4
    assert '（1）' in page.eval("document.querySelector('.git-worktree .checkout-label').textContent")
    review_screenshots(page, 'project-worktrees')
    click(page, '#drawer-close')
    click(page, '#log')
    page.wait_for("view.drawer === 'project' && !!document.querySelector('.project-info')")
    click(page, head + ' .fold-mark')
    page.wait_for("!!view.projectView && document.querySelector('#tree-groups .tree-children').hidden")
    click(page, head + ' .fold-mark')
    page.wait_for(f"""document.querySelector('.tree-row[data-sid="{sid}"]')?.checkVisibility()""")
    click(page, f'.tree-row[data-sid="{sid}"]')
    page.wait_for("!!view.session && !view.projectView && input.value === 'unfinished' && $('dock').checkVisibility()")
    click(page, '.panel-toggle')
    page.wait_for("!!document.querySelector('[data-panel=bot]')")
    assert not page.exceptions


def test_project_alias_updates_the_open_tree_panel_without_changing_its_folder_or_draft(client, chrome_page):
    root = client.hub.cwd
    sid = saved(root, '项目说明', 1).name
    page = chrome_page
    start(page, client, sid)
    page.eval("setInput('keep my draft'); keepDraft()")
    select(page)
    page.eval("document.querySelector('.project-sources input').value = 'notes;drafts'")
    page.eval(f"document.querySelector('{head}').focus()")
    key(page, 'F2')
    page.wait_for(f"document.activeElement.matches('{head} input')")
    page.call('Input.insertText', {'text': 'Atlas · 项目别名'})
    key(page, 'Enter')
    page.wait_for(f"document.querySelector('{head} .name').textContent === 'Atlas · 项目别名'")
    assert page.eval("[$('title').textContent,document.querySelector('.project-info dd').textContent]") == [
        'Atlas · 项目别名', 'Atlas · 项目别名']
    assert page.eval("[view.projectView.path, view.cwd]") == [str(root), str(root)]
    assert page.eval("document.querySelector('.project-sources input').value") == 'notes;drafts'
    review_screenshots(page, 'tree-project-alias')
    page.eval(f"openSession('{sid}')")
    assert page.eval("[draftText(),$('crumb').textContent]") == ['keep my draft', 'Atlas · 项目别名']
    assert not page.exceptions


def test_select_empty_nodes_without_project_or_conversation_tabs(client, chrome_page):
    page = chrome_page
    sid = saved(client.hub.cwd, '需求分析', 1).name
    start(page, client, sid)
    page.eval("setInput('unfinished'); keepDraft()")
    select(page)
    for count in (1, 2):
        click(page, '.tree-add-empty')
        page.wait_for(f"document.querySelectorAll('.tree-empty').length === {count}")
    first, second = page.eval("[...document.querySelectorAll('.tree-empty')].map(n => n.dataset.sid)")
    click(page, f'.tree-empty[data-sid="{first}"] .name')
    page.wait_for("view.drawer === 'emptyNode'")
    assert page.eval("!view.session && !$('log').children.length && !$('dock').checkVisibility()")
    assert page.eval("!$('drawer').hidden && !$('drawer-body').childNodes.length && !$('drawer-title').textContent")
    assert page.eval("!document.querySelector('.drawer-tabs button, #drawer-tools button')")
    assert page.eval("document.querySelector('.tree-empty.current').dataset.sid") == first
    review_screenshots(page, 'empty-node')
    click(page, '#drawer-close')
    click(page, '#log')
    page.wait_for("view.drawer === 'emptyNode'")
    click(page, '#drawer-close')
    click(page, '.tree-empty.current')
    page.wait_for("view.drawer === 'emptyNode'")
    page.eval(f"document.querySelector('.tree-empty[data-sid={second}]').focus()")
    key(page, 'Enter')
    page.eval('loadOverview()')
    assert page.eval("[...document.querySelectorAll('.tree-row.current')].map(n => n.dataset.sid)") == [second]
    click(page, head + ' .name')
    page.wait_for("!!document.querySelector('.project-info') && !document.querySelector('.tree-empty.current')")
    click(page, '.tree-empty')
    click(page, f'.tree-row[data-sid="{sid}"]')
    page.wait_for("!!view.session && !view.projectView && input.value === 'unfinished' && $('dock').checkVisibility()")
    click(page, '.panel-toggle')
    page.wait_for("!!document.querySelector('[data-panel=bot]')")
    assert len(session.all_sessions()) == 1 and not page.exceptions


def test_blank_project_and_new_draft(client, chrome_page):
    page = chrome_page
    page.navigate(server.address(client.httpd, client.hub))
    page.wait_for('!!view.overview && !!view.cwd')
    page.eval("setInput('draft'); keepDraft()")
    select(page)
    assert page.eval("document.querySelectorAll('.drawer-tabs button').length") == 2
    click(page, '#project-init')
    click(page, '.init-form .ink')
    page.wait_for("!!document.querySelector('[data-panel=projectTrees]')")
    assert (client.hub.cwd / '.git').is_dir()
    page.eval(f"document.querySelector('{head} .tree-add-empty + button').click()")
    page.wait_for("!view.projectView && input.value === 'draft' && $('dock').checkVisibility()")
    assert not list(session.sessions_dir().glob('*/session.json'))
    assert not page.exceptions


def test_hg_project(hg_client, repo, chrome_page):
    hg(repo, 'bookmark', 'testing')
    page = chrome_page
    page.navigate(server.address(hg_client.httpd, hg_client.hub))
    page.wait_for('!!view.overview && !!view.cwd')
    select(page)
    click(page, '[data-panel=projectBranches]')
    page.wait_for("document.querySelector('.project-refs')?.textContent.includes('testing')")
    assert str(repo) in page.eval("document.querySelector('.project-refs').textContent")
    click(page, '[data-panel=projectTrees]')
    refresh_worktrees(page)
    page.wait_for("!!document.querySelector('.hg-worktree')")
    assert not list(session.sessions_dir().glob('*/session.json'))
    assert not page.exceptions


def test_project_worktree_management_without_session(client, chrome_page):
    root = client.hub.cwd
    git_repo(root)
    page = chrome_page
    page.navigate(server.address(client.httpd, client.hub))
    page.wait_for('!!view.overview && !!view.cwd')
    select(page)
    click(page, '[data-panel=projectTrees]')
    refresh_worktrees(page)
    click(page, '.worktree-new')
    click(page, '.worktree-form .ink')
    page.wait_for('!dialog.open')
    refresh_worktrees(page)
    page.wait_for("document.querySelectorAll('.git-worktree').length === 2")
    click(page, '.git-worktree .danger:not(:disabled)')
    click(page, 'dialog input[type=checkbox]')
    click(page, 'dialog button.danger')
    page.wait_for("document.querySelectorAll('.git-worktree').length === 1")
    assert git(root, 'worktree', 'list', '--porcelain').count('worktree ') == 1
    assert not list(session.sessions_dir().glob('*/session.json'))
    assert not page.exceptions


def test_project_agents_preview_edit_and_refresh(client, chrome_page):
    page = chrome_page
    git_repo(client.hub.cwd)
    path = client.hub.cwd / 'AGENTS.md'
    page.navigate(server.address(client.httpd, client.hub))
    page.wait_for('!!view.overview && !!view.cwd')
    select(page)
    section = "document.querySelector('.project-agents')"
    assert '暂无 AGENTS.md' in page.eval(f'{section}.innerText')
    click(page, '.project-agents .btn')
    rules = '# 项目开发规范\n\n- 修改前阅读项目文档。\n- 提交前运行 `pytest`。\n'
    page.call('Input.insertText', {'text': rules})
    click(page, '.project-agents .ink')
    page.wait_for(f"{section}.querySelector('h1')?.textContent === '项目开发规范'")
    assert path.read_bytes().decode() == rules
    assert page.eval(f"{section}.querySelector('li code').textContent") == 'pytest'
    page.eval("navigator.clipboard.writeText = async text => { window.copied = text; }")
    click(page, '.project-agents .icon')
    assert page.eval('window.copied') == rules
    click(page, '.project-agents .btn')
    assert page.eval(f"{section}.querySelector('textarea').value") == rules
    page.call('Input.insertText', {'text': '待取消'})
    click(page, '.project-agents .btn:not(.ink)')
    assert path.read_bytes().decode() == rules
    click(page, '.project-agents .btn')
    review_screenshots(page, 'project-agents-edit')
    page.eval("document.querySelector('.project-agents textarea').value = ''")
    click(page, '.project-agents .ink')
    page.wait_for(f"{section}.innerText.includes('暂无内容')")
    assert path.read_bytes() == b''
    path.write_text(rules + '\n## 代码风格\n\n优先复用现有实现，保持改动简洁。', encoding='utf-8')
    click(page, '#drawer-tools .refresh')
    page.wait_for(f"{section}?.querySelector('h2')?.textContent === '代码风格'")
    review_screenshots(page, 'project-agents')
    assert not page.exceptions


def test_project_agents_preserve_external_changes_and_unreadable_files(client, tmp_path):
    path = client.hub.cwd / 'AGENTS.md'
    args = dict(folder=str(path.parent), previous=None, text='updated\n')
    assert post(client, 'project-agents', folder=str(tmp_path), previous=None, text='other')[0] == 404
    path.write_bytes(b'new\r\n')
    assert post(client, 'project-agents', **args)[0] == 409
    assert path.read_bytes() == b'new\r\n'
    args['previous'] = 'new\r\n'
    assert post(client, 'project-agents', **args)[0] == 200
    assert path.read_bytes() == b'updated\r\n'
    path.write_bytes(b'\xff')
    info = get(client, 'project-info', folder=args['folder'])[1]
    assert info['agents_error'] and 'agents' not in info
    assert post(client, 'project-agents', **args)[0] == 400
    assert path.read_bytes() == b'\xff'


def test_project_scope(client, tmp_path):
    folder = str(client.hub.cwd)
    assert get(client, 'project-info', folder=str(tmp_path))[0] == 404
    assert post(client, 'git', folder=folder, expected_cwd=folder, action='fetch')[0] == 409
    data = dict(folder=folder, directories=[], directory='docs')
    assert post(client, 'project-sources', **data)[0] == 200
    assert post(client, 'project-sources', **data)[0] == 400
    assert get(client, 'project-info', folder=folder)[1]['directories'] == ['docs']
