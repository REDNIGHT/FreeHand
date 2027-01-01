"""The tree's project selection never borrows a conversation for a project action."""
from browser_ui import click, click_worktree, key, refresh_worktrees, review_screenshots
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
        'project', 'projectTrees', 'projectBranches', 'projectRemotes', 'projectCommits']
    assert page.eval("document.querySelector('.drawer-tabs [data-panel=project]').ariaLabel") == '项目'
    assert page.eval("""[...document.querySelectorAll('.drawer-tabs button, .project-panel .btn')].every(b =>
        b.title && b.title === b.ariaLabel && b.querySelector('svg.i')?.checkVisibility() && b.offsetWidth <= 28
        && b.querySelector('.sr')?.offsetWidth === 1)""")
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
    page.wait_for("document.querySelector('.project-panel .branch-tools .refresh')?.ariaLabel === '刷新本地分支'")
    page.eval("document.querySelector('.project-refs .ref-copy').focus()")
    review_screenshots(page, 'project-branches')
    git(root, 'branch', 'feature/added')
    click(page, '.project-panel .wb-filter + .refresh')
    page.wait_for("document.querySelector('.project-refs')?.textContent.includes('feature/added')")
    page.eval("const q=document.querySelector('.project-panel input'); q.value='main'; q.oninput()")
    click(page, '.project-panel .wb-filter + .refresh')
    page.wait_for("!!document.querySelector('.project-refs code')")
    assert page.eval("document.querySelector('.project-panel .wb-filter').value") == 'main'
    assert page.eval("document.querySelectorAll('.project-refs code').length") == 1
    assert page.eval("document.querySelectorAll('.project-refs button').length") == 1
    page.eval("navigator.clipboard.writeText = async text => { window.copied = text; }")
    page.eval("document.querySelector('.project-refs .ref-copy').focus()")
    key(page, 'Enter')
    page.wait_for("window.copied === 'main'")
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
    assert page.eval("document.querySelectorAll('.drawer-tabs button').length") == 1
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
    page.eval("const filter = document.querySelector('.project-panel .wb-filter'); "
              "filter.value = ' TEST '; filter.oninput()")
    assert page.eval("[...document.querySelectorAll('.project-refs code')].map(n => n.textContent)") == ['testing']
    assert page.eval("document.querySelectorAll('.project-refs h3').length") == 1
    page.eval("navigator.clipboard.writeText = async text => { window.copied = text; }")
    page.eval("document.querySelector('.project-refs .ref-copy').focus()")
    review_screenshots(page, 'project-hg-bookmark-copy')
    click(page, '.project-refs .ref-copy')
    page.wait_for("window.copied === 'testing'")
    click(page, '[data-panel=projectTrees]')
    refresh_worktrees(page)
    page.wait_for("!!document.querySelector('.hg-worktree')")
    assert not list(session.sessions_dir().glob('*/session.json'))
    assert not page.exceptions


def assert_project_remote_controls(page):
    assert not page.eval("!!document.querySelector('.project-panel .git-branch, .remote-preview, .remote-divider')")
    assert page.eval("""[...document.querySelectorAll('.remote-entry[data-name=origin] button')]
        .map(b => b.classList[1])""") == ['remote-edit', 'remote-copy', 'remote-remove']


def test_project_remotes_without_conversation(client, chrome_page):
    from test_remote_choices import git_remotes
    from test_web_remote_choices import hover

    root, page = client.hub.cwd, chrome_page
    git_repo(root)
    git_remotes(root)
    page.navigate(server.address(client.httpd, client.hub))
    page.wait_for('!!view.overview && !!view.cwd')
    select(page)
    click(page, '[data-panel=projectRemotes]')
    page.wait_for("document.querySelectorAll('.project-panel .remote-entry').length === 2")
    hover(page, 'origin')
    assert_project_remote_controls(page)
    review_screenshots(page, 'project-remotes')
    click(page, '[data-name=origin] .remote-edit')
    page.wait_for('dialog.open')
    assert page.eval("dialog.textContent.includes('所有分支和工作树')")
    review_screenshots(page, 'remote-edit-warning')
    page.eval("dialog.querySelector('input').value='https://code.example.org/other/Repo.git'")
    click(page, 'dialog[open] .ink')
    page.wait_for("document.querySelector('[data-name=origin] .remote-address')?.textContent.includes('other/Repo')")
    click(page, '[data-panel=projectBranches]')
    click(page, '[data-panel=projectRemotes]')
    page.wait_for("document.querySelector('[data-name=origin] .remote-address')?.textContent.includes('other/Repo')")
    assert git(root, 'remote', 'get-url', 'origin').strip() == 'https://code.example.org/other/Repo.git'
    assert not list(session.sessions_dir().glob('*/session.json')) and not page.exceptions


def test_hg_project_remotes_without_conversation(hg_client, repo, tmp_path, chrome_page):
    from test_remote_choices import hg_remotes
    from test_web_remote_choices import hover

    page = chrome_page
    hg_remotes(repo, tmp_path)
    hg(repo, 'bookmark', 'stable')
    page.navigate(server.address(hg_client.httpd, hg_client.hub))
    page.wait_for('!!view.overview && !!view.cwd')
    select(page)
    click(page, '[data-panel=projectRemotes]')
    page.wait_for("document.querySelectorAll('.project-panel .remote-entry').length === 2", 30)
    hover(page, 'origin')
    assert_project_remote_controls(page)
    review_screenshots(page, 'project-remotes-hg')
    click(page, '[data-name=origin] .remote-remove')
    page.wait_for('dialog.open')
    assert page.eval("dialog.textContent.includes('所有分支和工作树')")
    review_screenshots(page, 'remote-delete-warning')
    key(page, 'Escape')
    assert page.eval("document.querySelectorAll('.remote-entry').length") == 2
    hover(page, 'origin')
    click(page, '[data-name=origin] .remote-remove')
    page.wait_for('dialog.open')
    click(page, 'dialog[open] button.danger')
    page.wait_for("document.querySelectorAll('.project-panel .remote-entry').length === 1", 30)
    assert page.eval("document.querySelector('.remote-alias').textContent") == 'fork'
    assert not list(session.sessions_dir().glob('*/session.json')) and not page.exceptions


def test_project_worktree_management_without_session(client, chrome_page):
    from freehand import checkout_guard

    root = client.hub.cwd
    git_repo(root)
    page = chrome_page
    page.navigate(server.address(client.httpd, client.hub))
    page.wait_for('!!view.overview && !!view.cwd')
    select(page)
    click(page, '[data-panel=projectTrees]')
    refresh_worktrees(page)
    click(page, '.worktree-new')
    page.wait_for('dialog.open')
    assert page.eval("$('share-branch').value") == root.name + '-01'
    click(page, '.worktree-form .ink')
    page.wait_for('!dialog.open')
    click(page, '.worktree-new')
    page.wait_for('dialog.open')
    assert page.eval("$('share-branch').value") == root.name + '-02'
    click(page, '.worktree-form .btn:not(.ink)')
    refresh_worktrees(page)
    page.wait_for("document.querySelectorAll('.git-worktree').length === 2")
    click_worktree(page, '.git-worktree .danger:not(:disabled)')
    assert page.eval("!dialog.querySelector('input') && dialog.innerText.includes('保留分支和提交历史')")
    page.wait_for("!$('toasts').childElementCount")
    review_screenshots(page, 'project-remove-confirm')
    click(page, 'dialog button.danger')
    page.wait_for("document.querySelectorAll('.git-worktree').length === 1")
    assert git(root, 'worktree', 'list', '--porcelain').count('worktree ') == 1
    assert '工作树已移除' in page.eval("$('toasts').innerText")
    review_screenshots(page, 'project-remove-success')
    click(page, '[data-panel=project]')
    page.wait_for("!!document.querySelector('.project-info')")
    click(page, '[data-panel=projectTrees]')
    page.wait_for("document.querySelectorAll('.git-worktree').length === 1")
    refresh_worktrees(page)
    assert page.eval("document.querySelectorAll('.git-worktree').length") == 1
    click(page, '.worktree-new')
    page.wait_for('dialog.open')
    assert page.eval("$('share-branch').value") == root.name + '-02'  # The branch survives removal.
    click(page, '.worktree-form .btn:not(.ink)')
    (checkout_guard.worktree_base(root, 'git') / (root.name + '-02')).mkdir()
    click(page, '.worktree-new')
    page.wait_for('dialog.open')
    assert page.eval("$('share-directory').value") == root.name + '-03'
    assert not list(session.sessions_dir().glob('*/session.json'))
    assert not page.exceptions


def test_reopened_worktree_panel_receives_pending_removal(client, chrome_page, monkeypatch, tmp_path):
    import threading

    root, page = client.hub.cwd, chrome_page
    git_repo(root)
    target = tmp_path / 'side'
    git(root, 'worktree', 'add', '-b', 'topic', str(target))
    page.navigate(server.address(client.httpd, client.hub))
    page.wait_for('!!view.overview && !!view.cwd')
    select(page)
    click(page, '[data-panel=projectTrees]')
    refresh_worktrees(page)
    removing, finish = threading.Event(), threading.Event()
    remove = client.hub.workbench.remove_git_worktree

    def delayed(*args, **kwargs):
        removing.set()
        assert finish.wait(20)
        return remove(*args, **kwargs)

    monkeypatch.setattr(client.hub.workbench, 'remove_git_worktree', delayed)
    click_worktree(page, '.git-worktree .danger:enabled')
    click(page, 'dialog .danger')
    try:
        assert removing.wait(5)
        click(page, '[data-panel=projectBranches]')
        page.wait_for("!!document.querySelector('.project-refs code')")
        click(page, '[data-panel=projectTrees]')
        page.wait_for("document.querySelectorAll('.git-worktree').length === 2")
    finally:
        finish.set()
    page.wait_for("document.querySelectorAll('.git-worktree').length === 1")
    assert not target.exists() and not page.exceptions


def test_project_trust_and_additional_folders(client, chrome_page):
    root, page = client.hub.cwd, chrome_page
    git_repo(root)
    reference = root.parent / 'reference'
    reference.mkdir()
    page.navigate(server.address(client.httpd, client.hub))
    page.wait_for('!!view.overview && !!view.cwd')
    select(page)
    trust = "document.querySelector('.project-info dd:last-child')?.textContent"
    assert page.eval(trust) == '已信任'
    edit = '.project-heading:has(+ .project-folders) button'
    folders = "document.querySelector('.project-folders')?.innerText"
    assert page.eval(folders) == '没有额外文件夹。'
    page.eval("document.querySelector('.project-sources input').value = 'docs'")
    click(page, edit)
    page.wait_for("!!dialog.querySelector('.choices button')")
    click(page, 'dialog .choices button')
    page.wait_for("!!dialog.querySelector('form input')")
    page.eval("dialog.querySelector('form input').select()")
    page.call('Input.insertText', {'text': '../reference'})
    click(page, 'dialog form .ink')
    page.wait_for(f"{folders}?.includes('reference')")
    assert page.eval(folders) == str(reference)
    assert page.eval("document.querySelector('.project-sources input').value") == 'docs'
    assert session.additional_directories(root) == [reference]
    click(page, '#drawer-tools .refresh')
    page.wait_for(f"{folders}?.includes('reference') && !$('toasts').childElementCount")
    review_screenshots(page, 'project-trust-folders')
    click(page, edit)
    page.wait_for("dialog.querySelectorAll('.choices button').length === 2")
    click(page, 'dialog .choices button:last-child')
    page.wait_for(f"{folders} === '没有额外文件夹。'")
    assert session.additional_directories(root) == [] and reference.is_dir()
    assert session.trust(root) is True
    session.set_trust(root, False)
    click(page, '#drawer-tools .refresh')
    page.wait_for(f"{trust} === '未信任'")
    session.save_setting('projects', {})
    click(page, '#drawer-tools .refresh')
    page.wait_for(f"{trust} === '未设置'")
    assert not page.exceptions


def test_project_hides_global_settings_and_loads_rules_on_demand(client, chrome_page):
    root, page = client.hub.cwd, chrome_page
    git_repo(root)
    assert 'preferences' not in get(client, 'project-info', folder=str(root))[1]
    page.navigate(server.address(client.httpd, client.hub))
    page.wait_for('!!view.overview && !!view.cwd')
    select(page)
    assert 'config.json' not in page.eval("document.querySelector('.project-panel').innerText")
    assert page.eval("!!document.querySelector('.project-memory')")
    requests = "performance.getEntriesByType('resource').filter(e => e.name.includes('/workbench/project-agents'))"
    assert page.eval(f'{requests}.length') == 0
    review_screenshots(page, 'project-collapsed')
    (root / 'AGENTS.md').write_text('# 项目规范\n\n只修改与当前任务相关的文件。', encoding='utf-8')
    expand_rules(page)
    assert page.eval("document.querySelector('.project-agents h1').textContent") == '项目规范'
    assert page.eval(f'{requests}.length') == 1
    page.eval("document.querySelector('.project-agents').scrollIntoView({block: 'end'})")
    review_screenshots(page, 'project-expanded')
    assert not page.exceptions


def expand_rules(page):
    page.wait_for("!!document.querySelector('.rule-toggle')")
    assert page.eval("!document.querySelector('.rule-tools') && "
                     "!document.querySelector('.project-agents').checkVisibility()")
    click(page, '.rule-toggle')
    page.wait_for("!!document.querySelector('.rule-tools')")


def test_project_agents_preview_edit_and_refresh(client, chrome_page):
    page = chrome_page
    git_repo(client.hub.cwd)
    path = client.hub.cwd / 'AGENTS.md'
    page.navigate(server.address(client.httpd, client.hub))
    page.wait_for('!!view.overview && !!view.cwd')
    select(page)
    expand_rules(page)
    section = "document.querySelector('.project-agents')"
    assert '暂无 AI 项目规则' in page.eval(f'{section}.innerText')
    click(page, '.project-agents .btn')
    rules = '# 项目开发规范\n\n- 修改前阅读项目文档。\n- 提交前运行 `pytest`。\n'
    page.call('Input.insertText', {'text': rules})
    click(page, '.project-agents .ink')
    page.wait_for(f"{section}.querySelector('h1')?.textContent === '项目开发规范'")
    assert path.read_bytes().decode() == rules
    assert page.eval(f"{section}.querySelector('li code').textContent") == 'pytest'
    page.eval("navigator.clipboard.writeText = async text => { window.copied = text; }")
    click(page, '.project-agents .rule-copy')
    assert page.eval('window.copied') == rules
    click(page, '.project-agents .btn')
    assert page.eval(f"{section}.querySelector('textarea').value") == rules
    page.call('Input.insertText', {'text': '待取消'})
    click(page, '.rule-toggle')
    assert not page.eval(f'{section}.checkVisibility()')
    click(page, '.rule-toggle')
    assert '待取消' in page.eval(f"{section}.querySelector('textarea').value")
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
    args = dict(folder=str(path.parent), name='AGENTS.md', previous=None, text='updated\n')
    assert post(client, 'project-agents', folder=str(tmp_path), previous=None, text='other')[0] == 404
    path.write_bytes(b'new\r\n')
    assert post(client, 'project-agents', **args)[0] == 409
    assert path.read_bytes() == b'new\r\n'
    args['previous'] = 'new\r\n'
    assert post(client, 'project-agents', **args)[0] == 200
    assert path.read_bytes() == b'updated\r\n'
    path.write_bytes(b'\xff')
    info = get(client, 'project-info', folder=args['folder'])[1]
    assert 'rules' not in info
    rules = get(client, 'project-agents', folder=args['folder'])[1]
    assert rules['error'] and 'text' not in rules
    assert get(client, 'project-agents', folder=args['folder'], name='AGENTS.md')[0] == 400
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


def choose_rule(page, name):
    page.eval(f"""(() => {{ const s = document.querySelector('.rule-tools select');
        s.value = '{name}'; s.dispatchEvent(new Event('change')); }})()""")


def test_project_rule_refresh_after_conflict_keeps_draft_until_discard(client, chrome_page):
    page = chrome_page
    path = client.hub.cwd / 'AGENTS.md'
    path.write_bytes(b'original\r\n')
    page.navigate(server.address(client.httpd, client.hub))
    page.wait_for('!!view.overview && !!view.cwd')
    select(page)
    expand_rules(page)
    click(page, '.project-agents .btn')
    page.eval("document.querySelector('.project-agents textarea').select()")
    page.call('Input.insertText', {'text': 'local draft'})
    path.write_bytes(b'external change\r\n')
    click(page, '.project-agents .ink')
    page.wait_for("document.body.innerText.includes('AGENTS.md changed')")
    click(page, '#drawer-tools .refresh')
    page.wait_for("!!document.querySelector('dialog[open] .danger')")
    review_screenshots(page, 'rules-discard')
    click(page, 'dialog .btn:not(.danger)')
    assert page.eval("document.querySelector('.project-agents textarea').value") == 'local draft'
    assert path.read_bytes() == b'external change\r\n'
    click(page, '#drawer-tools .refresh')
    click(page, 'dialog .danger')
    page.wait_for("document.querySelector('.project-agents')?.innerText.includes('external change')")
    assert path.read_bytes() == b'external change\r\n' and not page.exceptions


def test_project_rule_conflict_is_visible(client, chrome_page):
    page, root = chrome_page, client.hub.cwd
    target = root / 'AGENTS.md'
    target.write_text('original')
    (root / 'CLAUDE.md').write_text('source')
    start(page, client, saved(root, '规则冲突', 1).name)
    select(page)
    expand_rules(page)
    choose_rule(page, 'CLAUDE.md')
    page.wait_for("!!document.querySelector('.rule-import')")
    click(page, '.rule-import')
    page.wait_for("!!document.querySelector('dialog[open] .danger')")
    target.write_text('external edit')
    click(page, 'dialog .danger')
    page.wait_for("document.body.textContent.includes('AGENTS.md changed')")
    review_screenshots(page, 'project-rule-conflict')
    assert page.eval("document.body.innerText.includes('AGENTS.md changed') && !$('dock').checkVisibility()")
    assert target.read_text() == 'external edit' and not page.exceptions


def test_rule_import_confirmation_and_current_conversation(client, chrome_page):
    root = client.hub.cwd
    git_repo(root)
    target, source = root / 'AGENTS.md', root / 'CLAUDE.md'
    target.write_bytes(b'# Original\r\n')
    raw = '# 开发规范\n\n- 提交前运行 `pytest`。\n- 只修改当前任务相关的文件。\n'.encode()
    source.write_bytes(raw)
    sid = saved(root, '整理项目规则', 1).name
    page = chrome_page
    start(page, client, sid)
    page.eval("setInput('请用中文回复。'); keepDraft()")
    select(page)
    expand_rules(page)
    choose_rule(page, 'CLAUDE.md')
    page.wait_for("!!document.querySelector('.rule-import')")
    page.eval("document.querySelector('.project-agents').scrollIntoView({block: 'end'})")
    assert page.eval("""[...document.querySelectorAll('.rule-tools button')].every(b =>
        b.title && b.ariaLabel && b.querySelector('svg.i')?.checkVisibility() && b.offsetWidth <= 28)""")
    review_screenshots(page, 'rules-import')
    click(page, '.rule-import')
    assert '覆盖 AGENTS.md' in page.eval("document.querySelector('dialog h2').innerText")
    click(page, 'dialog .row .btn:not(.danger)')
    assert target.read_bytes() == b'# Original\r\n'
    click(page, '.rule-import')
    review_screenshots(page, 'rules-confirm')
    click(page, 'dialog .danger')
    page.wait_for("document.querySelector('.rule-tools select').value === 'AGENTS.md'")
    assert target.read_bytes() == source.read_bytes() == raw
    review_screenshots(page, 'project-organize')
    assert page.eval("document.querySelector('.rule-ai').title") == 'AI 整理规则'
    choose_rule(page, 'CLAUDE.md')
    page.wait_for("!!document.querySelector('.rule-import')")
    click(page, '.rule-ai')
    page.wait_for(f"view.session === '{sid}' && input.value.includes('CLAUDE.md')")
    assert page.eval("input.value.startsWith('请用中文回复。\\n\\n') && input.value.includes('等我确认')")
    assert page.eval('drafts[view.session] === input.value && !view.working')
    review_screenshots(page, 'rules-draft')
    assert not page.exceptions


def test_rule_create_switch_and_new_draft(client, chrome_page):
    root = client.hub.cwd
    (root / 'GEMINI.md').write_text('# Gemini', encoding='utf-8')
    page = chrome_page
    page.navigate(server.address(client.httpd, client.hub))
    page.wait_for('!!view.overview && !!view.cwd')
    page.eval("setInput('已有草稿'); keepDraft()")
    select(page)
    expand_rules(page)
    assert page.eval("document.querySelector('.rule-tools select').value") == 'GEMINI.md'
    click(page, '.rule-new')
    page.eval("[...dialog.querySelectorAll('.choices button')].find(b => b.textContent.includes('.cursor/')).click()")
    page.wait_for('!!dialog.querySelector("input")')
    page.eval("dialog.querySelector('input').value = 'review'")
    click(page, 'dialog .ink')
    raw = '---\nglobs: *.py\n---\n# Review\n'
    page.call('Input.insertText', {'text': raw})
    choose_rule(page, 'GEMINI.md')
    click(page, 'dialog .row .btn:not(.danger)')
    assert page.eval("document.querySelector('.project-agents textarea').value") == raw
    click(page, '.rule-tools .ink')
    page.wait_for("!!document.querySelector('.rule-meta')")
    assert (root / '.cursor/rules/review.mdc').read_bytes() == raw.encode()
    assert page.eval("document.querySelector('.project-agents h1').textContent") == 'Review'
    choose_rule(page, 'GEMINI.md')
    page.wait_for("document.querySelector('.project-agents h1')?.textContent === 'Gemini'")
    click(page, '.rule-import')
    click(page, 'dialog .ink')
    page.wait_for("document.querySelector('.rule-tools select').value === 'AGENTS.md'")
    assert (root / 'AGENTS.md').read_bytes() == b'# Gemini'
    click(page, '.rule-ai')
    page.wait_for("!view.projectView && input.value.includes('AGENTS.md')")
    assert page.eval("!view.session && input.value.startsWith('已有草稿') && drafts[draftKey()] === input.value")
    assert not page.exceptions


def test_rule_catalog_scope_and_import_conflicts(client):
    root = client.hub.cwd
    folder = str(root)
    paths = ['AGENTS.md', 'CLAUDE.md', 'GEMINI.md', 'AGENTS.override.md', '.claude/CLAUDE.md', 'CLAUDE.local.md',
             '.github/copilot-instructions.md', '.claude/rules/test.md', '.cursor/rules/review.mdc',
             '.github/instructions/doc.instructions.md']
    for name in paths + ['sub/AGENTS.md', '.cursor/rules/other.md', '.github/instructions/readme.md']:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(name, encoding='utf-8')
    rules = get(client, 'project-agents', folder=folder)[1]
    assert rules['files'] == paths
    for name in ['unknown.md', 'sub/AGENTS.md', '.cursor/rules/../escape.mdc', '.claude/rules/..\\escape.md']:
        assert post(client, 'project-agents', folder=folder, name=name, previous=None, text='x')[0] == 400
        assert get(client, 'project-agents', folder=folder, name=name)[0] == 400
    data = dict(folder=folder, name='AGENTS.md', source='CLAUDE.md', previous='AGENTS.md', text='outdated')
    assert post(client, 'project-agents', **data)[0] == 409
    data.update(text='CLAUDE.md', previous='outdated')
    assert post(client, 'project-agents', **data)[0] == 409
    assert (root / 'AGENTS.md').read_bytes() == b'AGENTS.md'


def test_rule_link_stays_outside_catalog_and_cannot_be_written(client, tmp_path):
    root = client.hub.cwd
    (root / '.claude').symlink_to(tmp_path, target_is_directory=True)
    (tmp_path / 'CLAUDE.md').write_bytes(b'private')
    assert not get(client, 'project-agents', folder=str(root))[1]['files']
    name = '.claude/rules/new.md'
    assert post(client, 'project-agents', folder=str(root), name=name, previous=None, text='rule')[0] == 400
    assert not (tmp_path / 'rules').exists()


def test_rule_ai_does_not_reuse_another_projects_conversation(client, chrome_page, tmp_path):
    other = tmp_path / 'other'
    other.mkdir()
    (other / 'CLAUDE.md').write_bytes(b'# Instructions')
    saved(other, 'Other', 1)
    sid = saved(client.hub.cwd, 'Current', 2).name
    page = chrome_page
    start(page, client, sid)
    page.eval("setInput('original'); keepDraft(); $('tree-view').click()")
    page.wait_for("view.overview?.projects.some(p => p.name === 'other')")
    page.eval("freehandProject.select(view.overview.projects.find(p => p.name === 'other'))")
    expand_rules(page)
    page.wait_for("!!document.querySelector('.rule-ai')")
    click(page, '.rule-ai')
    page.wait_for("!view.projectView && input.value.includes('CLAUDE.md')")
    assert page.eval('view.cwd') == str(other)
    assert page.eval(f"!view.session && !input.value.includes('original') && drafts['{sid}'] === 'original'")
    assert not page.exceptions


def test_unload_project_keeps_project_page_and_restores_tree_and_draft(client, chrome_page):
    root = client.hub.cwd
    other = root.parent / 'Atlas'
    other.mkdir()
    saved(other, '整理文档', 1)
    parent = saved(root, '设计讨论', 3)
    child = saved(root, '界面调整', 2, parent.name)
    page = chrome_page
    page.set_viewport(1560, 820)
    start(page, client, child.name)
    page.eval("freehandLanguage('zh'); setInput('保留的草稿'); $('tree-view').click()")
    page.wait_for("document.querySelectorAll('.tree-row').length === 3")
    review_screenshots(page, 'project-loaded')
    page.eval("document.querySelector('#tree-groups .proj-head .tools [data-menu]').click()")
    page.wait_for("[...document.querySelectorAll('.pop button')].some(b => b.textContent === '卸载项目')")
    review_screenshots(page, 'project-unload-menu')
    page.eval("[...document.querySelectorAll('.pop button')].find(b => b.textContent === '卸载项目').click()")
    page.wait_for("!view.session && !view.cwd && document.querySelectorAll('#tree-groups .tree-row').length === 1")
    assert not page.eval("!!document.querySelector('#tree-groups .unloaded[aria-expanded], .unloaded .tree-add-empty')")
    page.call('Page.reload')
    page.wait_for("!!document.querySelector('#tree-groups .load-project')")
    page.eval("freehandLanguage('zh')")
    click(page, '#tree-groups .unloaded .name')
    page.wait_for("!!document.querySelector('.project-info')")
    assert page.eval('view.overview.projects[0].unloaded && !view.session')
    page.wait_for("document.querySelector('.load-project').innerText === '未加载'")
    review_screenshots(page, 'project-unloaded')
    x, y, width = page.eval("""(() => {
      const r = document.querySelector('.load-project').getBoundingClientRect();
      return [r.x + r.width / 2, r.y + r.height / 2, r.width];
    })()""")
    page.call('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': x, 'y': y})
    page.wait_for("document.querySelector('.load-project').innerText === '加载'")
    assert page.eval("document.querySelector('.load-project').getBoundingClientRect().width") == width
    review_screenshots(page, 'project-load-hover')
    page.call('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': 0, 'y': 0})
    page.wait_for("document.querySelector('.load-project').innerText === '未加载'")
    page.eval("$('workflow-view').click()")
    page.wait_for("$('wf-projects').children.length === 1 && $('wf-projects').textContent === 'Atlas'")
    page.eval("$('list-view').click()")
    page.wait_for("document.querySelector('#projects .load-project')?.checkVisibility()")
    page.eval("view.folded.add(view.overview.projects[0].path)")
    click(page, '#projects .load-project')
    page.wait_for('!view.overview.unloaded.length')
    assert '设计讨论' in page.eval("$('project-list').innerText")
    page.eval("$('tree-view').click()")
    row = f'#tree-groups .tree-children .tree-children [data-sid="{child.name}"]'
    page.wait_for(f"!!document.querySelector('{row}')")
    click(page, row)
    page.wait_for(f"view.session === '{child.name}' && draftText() === '保留的草稿'")


def test_reload_unfolds_project_but_not_children_and_can_retry(client, chrome_page):
    root, page = client.hub.cwd, chrome_page
    parent = saved(root, '设计讨论', 2)
    saved(root, '界面调整', 1, parent.name)
    start(page, client, parent.name)
    page.eval("freehandLanguage('zh'); $('tree-view').click()")
    page.wait_for("!!document.querySelector('.tree-fold')")
    click(page, '.tree-fold')
    click(page, head + ' .fold-mark')
    click(page, head + ' [data-menu]')
    page.wait_for("[...document.querySelectorAll('.pop button')].some(b => b.innerText === '卸载项目')")
    page.eval("[...document.querySelectorAll('.pop button')].find(b => b.innerText === '卸载项目').click()")
    page.wait_for("!!document.querySelector('#tree-groups .load-project')")
    assert '项目已卸载：project' in page.eval("$('toasts').innerText")
    page.eval("""const original = api; window.attempts = 0;
      api = async (path, body, signal) => {
        if (path === '/api/projects/load' && ++attempts === 1) {
          await new Promise(resolve => window.finishLoad = resolve);
          throw new Error('load interrupted');
        }
        return original(path, body, signal);
      }""")
    click(page, '#tree-groups .load-project')
    page.eval('drawSessions()')
    page.wait_for("document.querySelector('.load-project:disabled')?.innerText === '加载中…'")
    page.eval("document.querySelector('.load-project').click()")
    assert page.eval('attempts') == 1
    page.eval('finishLoad()')
    page.wait_for("$('notice').innerText.includes('load interrupted') && "
                  "!!document.querySelector('.load-project:enabled')")
    click(page, '#tree-groups .load-project')
    page.wait_for("$('toasts').innerText.includes('项目已加载：project')")
    assert page.eval("document.querySelector('.tree-row').checkVisibility()")
    assert page.eval("!document.querySelector('.tree-row + .tree-children .tree-row').checkVisibility()")
    assert page.eval('attempts === 2 && !view.session') and not page.exceptions


def test_unloaded_project_skips_restore_but_opens_from_search(client, chrome_page):
    folder = saved(client.hub.cwd, 'Design notes', 1)
    client.hub.set_project_loaded(str(client.hub.cwd), False)
    page = chrome_page
    page.navigate(server.address(client.httpd, client.hub) + '#' + folder.name)
    page.wait_for("!location.hash && !!document.querySelector('#projects .load-project')")
    assert folder.name not in client.hub.controllers
    page.eval("search(true); find.value = 'Design notes'; find.dispatchEvent(new Event('input'))")
    page.wait_for("!!document.querySelector('#session-search .row')")
    click(page, '#session-search .row')
    page.wait_for(f"view.session === '{folder.name}' && !view.overview.unloaded.length")
    assert not session.unloaded_projects()


def test_project_commit_stats_are_on_demand_and_independent_of_conversations(client, chrome_page, monkeypatch):
    from datetime import datetime, timedelta
    from freehand import commit_stats

    root = client.hub.cwd
    git_repo(root)
    client.hub.set_project_loaded(str(root), False)
    calls = []

    def commits(cwd, start, end):
        calls.append(cwd)
        for i in range(168):
            stamp = int((datetime.now() - timedelta(days=i)).timestamp())
            if start <= stamp <= end:
                for j in range((i * 7 + i // 4 * 3 + 5) % 13):
                    yield stamp, j % 4 == 0

    monkeypatch.setattr(commit_stats, '_commits', commits)
    page = chrome_page
    page.navigate(server.address(client.httpd, client.hub))
    page.wait_for('!!view.overview && !view.cwd')
    select(page)
    assert not calls
    click(page, '[data-panel=projectCommits]')
    page.wait_for("!!document.querySelector('.commit-plot')")
    summary = "[...document.querySelectorAll('.project-panel > .commit-numbers strong')].map(n => n.textContent)"
    initial = page.eval(summary)
    assert initial[0] == '5' and len(initial) == 3
    assert page.eval("[...document.querySelectorAll('.commit-units button')].map(b => b.textContent)") == ['天', '周']
    assert page.eval("document.querySelector('.commit-range button:last-child').disabled")
    checked = "document.querySelector('.commit-filter input').checked"
    total = "Number(document.querySelector('.commit-trend strong').textContent)"
    assert not page.eval(checked)
    all_commits = page.eval(total)
    counts = [(i * 7 + i // 4 * 3 + 5) % 13 for i in range(30)]
    stats = "[...document.querySelectorAll('.commit-trend strong')].map(node => node.textContent)"
    assert page.eval(stats) == [str(sum(counts)), f'{sum(counts) / len(counts):.1f}', str(max(counts))]
    review_screenshots(page, 'commit-stats-day')
    click(page, '.commit-filter')
    assert page.eval(summary)[0] == '3' and page.eval(total) < all_commits
    review_screenshots(page, 'commit-stats-exclude-merges')
    click(page, '.commit-filter input')
    assert page.eval(summary) == initial and page.eval(total) == all_commits
    click(page, '.commit-units button:last-child')
    page.wait_for("document.querySelector('.commit-trend').textContent.includes('周均提交')")
    assert calls == [root]
    week = page.eval("document.querySelector('.commit-range span').textContent")
    click(page, '.commit-plot svg')
    page.wait_for("document.querySelector('.commit-tip')?.checkVisibility()")
    assert ' – ' in page.eval("document.querySelector('.commit-tip').textContent")
    review_screenshots(page, 'commit-stats-week')
    click(page, '.commit-range button')
    page.wait_for("!document.querySelector('.commit-range button:last-child').disabled")
    prior = page.eval("document.querySelector('.commit-range span').textContent")
    assert prior != week and page.eval(summary) == initial
    prior_total = page.eval(total)
    click(page, '.commit-filter')
    assert page.eval("document.querySelector('.commit-range span').textContent") == prior
    assert page.eval(summary)[0] == '3' and page.eval(total) < prior_total
    assert calls == [root] * 2
    click(page, '.commit-range button:last-child')
    click(page, '#drawer-tools .refresh')
    page.wait_for("!document.querySelector('#drawer-tools .refresh').disabled")
    assert page.eval("document.querySelector('.commit-range span').textContent") == week
    assert calls == [root] * 3 and page.eval(checked)
    page.call('Page.reload')
    page.wait_for(f"!!document.querySelector('{head} .name')")
    click(page, head + ' .name')
    page.wait_for("!!document.querySelector('[data-panel=projectCommits]')")
    click(page, '[data-panel=projectCommits]')
    page.wait_for("!!document.querySelector('.commit-filter')")
    assert page.eval(checked) and page.eval(summary)[0] == '3'
    assert str(root) in session.unloaded_projects() and not client.hub.controllers and not page.exceptions


def test_delayed_project_load_cannot_replace_a_newer_conversation(client, chrome_page, tmp_path):
    root, page = client.hub.cwd, chrome_page
    other = tmp_path / 'other'
    other.mkdir()
    saved(root, 'First', 1)
    target = saved(other, 'Second', 2)
    client.hub.set_project_loaded(str(root), False)
    page.navigate(server.address(client.httpd, client.hub))
    page.wait_for("!view.cwd && !!document.querySelector('.load-project')")
    page.eval("""const real = api;
        api = async (...args) => {
          const data = await real(...args);
          if (args[0] === '/api/projects/load') await new Promise(go => window.loaded = go);
          return data;
        };
        const opening = openFolder(view.overview.unloaded[0]);""")
    page.wait_for('!!window.loaded')
    click(page, '#project-list .row .name')
    page.wait_for(f"view.session === '{target.name}' && view.cwd === {str(other)!r}")
    page.eval("setInput('Only for Second'); loaded(); opening.then(() => true)")
    assert page.eval('[view.session, view.cwd, draftText()]') == [target.name, str(other), 'Only for Second']


def test_search_opens_a_project_unloaded_after_the_last_overview(client, chrome_page, tmp_path):
    root, page = client.hub.cwd, chrome_page
    other = tmp_path / 'other'
    other.mkdir()
    target = saved(other, 'Find me', 2)
    start(page, client, saved(root, 'Current', 1).name)
    client.hub.set_project_loaded(str(other), False)
    page.eval("search(true); find.value = 'Find me'; find.dispatchEvent(new Event('input'))")
    page.wait_for("view.found?.q === 'find me'")
    assert page.eval('!view.overview.unloaded.length')
    click(page, '#session-search .row:not(.project)')
    page.wait_for(f"view.session === '{target.name}' && view.cwd === {str(other)!r}")
    assert not session.unloaded_projects()
    page.call('Page.reload')
    page.wait_for(f"typeof view !== 'undefined' && view.session === '{target.name}' && !!view.stream")


def test_unloaded_button_stays_under_the_pointer_when_the_project_menu_appears(client, chrome_page):
    page, root = chrome_page, client.hub.cwd
    saved(root, 'Unloaded', 1)
    client.hub.set_project_loaded(str(root), False)
    page.navigate(server.address(client.httpd, client.hub))
    page.wait_for("!view.cwd && !!document.querySelector('.load-project')")
    page.eval("$('tree-view').click()")
    page.wait_for("!!document.querySelector('#tree-groups .load-project')")
    page.call('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': 700, 'y': 250})
    x, y = page.eval("""(() => {
        const r = document.querySelector('.load-project').getBoundingClientRect();
        return [r.x + r.width / 2, r.y + r.height / 2];
    })()""")
    # The click helper re-aims when hover moves a button. Click the original point instead.
    page.call('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': x, 'y': y})
    assert page.eval(f"!!document.elementFromPoint({x}, {y}).closest('.load-project')")
    for kind in ('mousePressed', 'mouseReleased'):
        page.call('Input.dispatchMouseEvent', {'type': kind, 'x': x, 'y': y, 'button': 'left', 'clickCount': 1})
    page.wait_for("!view.overview.unloaded.length && !!document.querySelector('.tree-row')")
