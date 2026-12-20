"""Refresh on navigation and at end of turn, not on each command or window focus."""
import shlex
import time

from fakes import call
from freehand import session
from freehand.vcs import hg
from test_web_e2e import chrome_page as browser
from test_web_workbench import start
from test_workbench import create, git
from test_workspace_context import (client as hg_client, git_repo, model as fake_model,
                                    project as git_client, repo as source)

chrome_page = browser
project = git_client
client = hg_client
repo = source
model = fake_model


def watch(page, server, sid, tab):
    start(page, server, sid)
    page.wait_for('view.stream?.readyState === 1 && !!freehandPanels.summary()', timeout=30)
    page.eval(f"freehandWorkbench.open('git', {{tab: '{tab}', worktrees: {str(tab == 'Worktrees').lower()}}})")
    page.wait_for('!!document.querySelector(".wb-tabs .on")', timeout=30)
    page.eval('''window.original = api; window.reads = []; window.before = view.stream; input.value = 'draft';
        api = (url, data) => {
          if (!data && url.startsWith('/api/workbench/git-summary?')) reads.push(new URL(url, location).search);
          return original(url, data);
        }''')


def test_native_worktree_add_reads_once_after_turn(project, model, chrome_page, tmp_path):
    page, root = chrome_page, project.hub.cwd
    git_repo(root)
    sid = create(project)
    c = project.hub.controller(sid)
    watch(page, project, sid, 'Worktrees')
    target = tmp_path / 'side'
    model.script[0] = [call('bash', 1, command=f'git worktree add -b side {shlex.quote(str(target))}'),
                       call('bash', 2, command='while [ ! -f release ]; do sleep 0.1; done', timeout_s=30)]
    c.send('Create only')
    try:
        page.wait_for("view.state.busy && log.textContent.includes('while [')")
        page.eval("dispatchEvent(new Event('focus'))")
        time.sleep(.9)
        assert page.eval('reads.length') == 0
    finally:
        (root / 'release').touch()
        c.worker.join(25)
    page.wait_for("!view.state.busy && document.querySelectorAll('.git-worktree').length === 2")
    assert page.eval('reads.length') == 1
    assert page.eval("document.querySelector('.chip.branch').textContent") == 'main'
    assert page.eval("view.stream === before && input.value === 'draft'")
    assert session.trust(target) is None and c.cwd == root
    assert session.info(c.dir)['cwd'] == str(root)
    git(root, 'worktree', 'remove', str(target))
    page.eval("document.querySelector('.chip.worktree').click()")
    page.wait_for("!!document.querySelector('.worktrees-menu') && !document.querySelector('.other-tree')")
    assert not page.exceptions


def test_branch_menu_and_history_read_on_open(project, chrome_page):
    page, root = chrome_page, project.hub.cwd
    git_repo(root)
    watch(page, project, create(project), 'Changes')
    git(root, 'switch', '-c', 'new-branch')
    git(root, 'commit', '--allow-empty', '-m', 'latest revision')
    page.eval("document.querySelector('.chip.branch').click()")
    page.wait_for("document.querySelector('.branch-before')?.textContent.includes('new-branch')")
    assert page.eval("document.querySelector('.chip.branch').textContent") == 'new-branch'
    page.eval("closeMenus(); document.querySelector('[data-name=History]').click()")
    page.wait_for("document.querySelector('.commit-row')?.textContent.includes('latest revision')")
    assert page.eval("view.stream === before && input.value === 'draft'")
    assert not page.exceptions


def test_commit_input_and_selection_survive_same_folder_turn(project, chrome_page, model):
    page, root = chrome_page, project.hub.cwd
    git_repo(root)
    (root / 'a.txt').write_text('changed')
    sid = create(project)
    watch(page, project, sid, 'Changes')
    page.eval('''document.querySelector('.git-files input').click();
        window.editor = document.querySelector('.git-content .wb-field input');
        editor.value = 'not submitted'; editor.focus(); editor.setSelectionRange(2, 5);''')
    model.script[0] = [call('bash', 1, command='git switch -c topic && echo extra > new-file')]
    project.hub.controller(sid).send('Edit here')
    page.wait_for("document.querySelector('.git-branch b')?.textContent === 'topic'")
    assert page.eval("!!document.querySelector('[data-path=new-file]')")
    assert page.eval("document.querySelector('.git-files input').checked")
    assert page.eval("editor === document.activeElement && editor.value === 'not submitted' "
                     "&& editor.selectionEnd === 5")
    assert not page.exceptions


def test_hg_same_directory_bookmark_after_failed_command(client, repo, chrome_page, model):
    page, sid = chrome_page, create(client)
    hg(repo, 'bookmark', 'old')
    watch(page, client, sid, 'Branches')
    model.script[0] = [call('bash', 1, command='hg bookmark -m old renamed && false')]
    client.hub.controller(sid).send('Rename')
    page.wait_for("document.querySelector('.hg-ref')?.textContent.includes('● renamed')", timeout=40)
    assert page.eval("document.querySelector('.chip.branch .checkout-label').textContent") == 'default'
    assert page.eval("document.querySelector('.chip.branch .ref-bookmark').textContent") == 'renamed'
    assert page.eval("view.stream === before && input.value === 'draft'") and not page.exceptions


def test_out_of_order_tabs_and_failed_read_keep_active_view(project, chrome_page):
    page, root = chrome_page, project.hub.cwd
    git_repo(root)
    watch(page, project, create(project), 'Changes')
    page.eval('''api = async (url, data) => {
          const result = await original(url, data);
          if (url.includes('tab=History')) await new Promise(resolve => window.finish = resolve);
          return result;
        };
        document.querySelector('[data-name=History]').click()''')
    page.wait_for('!!window.finish')
    git(root, 'branch', '-m', 'renamed')
    page.eval("document.querySelector('[data-name=Branches]').click()")
    page.wait_for("document.querySelector('.git-branch b').textContent === 'renamed'")
    page.eval('finish()')
    assert page.eval("document.querySelector('.wb-tabs .on').dataset.name") == 'Branches'
    assert page.eval("document.querySelector('.chip.branch').textContent") == 'renamed'
    page.eval('''api = async () => {throw new Error('offline')}; freehandPanels.refresh()''')
    assert page.eval("document.querySelector('.git-content').textContent.includes('● renamed')")
    assert not page.exceptions


def test_create_from_workbench_keeps_session_and_reads_once(project, chrome_page):
    page, root = chrome_page, project.hub.cwd
    git_repo(root)
    sid = create(project)
    watch(page, project, sid, 'Worktrees')
    page.eval("document.querySelector('.git-content > button:last-child').click()")
    page.wait_for('dialog.open')
    page.eval("dialog.querySelector('input').value = 'side'; dialog.querySelector('.ink').click()")
    page.wait_for("document.querySelectorAll('.git-worktree').length === 2")
    assert page.eval('reads.length') == 1
    assert page.eval('view.session') == sid and page.eval('view.state.cwd') == str(root)
    assert page.eval("view.stream === before && input.value === 'draft'")
    assert page.eval("document.querySelector('.chip.branch').textContent") == 'main'
    assert not page.exceptions


def test_bottom_menus_do_not_wait_for_or_replace_worktree_panel_read(project, chrome_page, tmp_path):
    page, root = chrome_page, project.hub.cwd
    git_repo(root)
    watch(page, project, create(project), 'Worktrees')
    git(root, 'worktree', 'add', '-b', 'new-tree', str(tmp_path / 'other'))
    page.eval('''(() => {
      const read = api;
      window.menuReads = [];
      const wait = new Promise(done => window.finishPanel = done);
      api = async (url, ...args) => {
        if (url.startsWith('/api/workbench/git-summary?')) await wait;
        if (url.startsWith('/api/workbench/checkout-picker?')) menuReads.push(new URL(url, location).search);
        return read(url, ...args);
      };
      window.panelRead = freehandPanels.refresh();
    })()''')
    try:
        page.eval("document.querySelector('.chip.worktree').click()")
        page.wait_for("!!document.querySelector('.worktrees-menu .other-tree')")
        page.eval("closeMenus(); document.querySelector('.chip.branch').click()")
        page.wait_for('!!document.querySelector(\'.branch-list button[title="new-tree"]\')')
        assert page.eval('menuReads.length === 2 && menuReads.every(s => !s.includes("tab="))')
        assert page.eval("document.querySelectorAll('.git-worktree').length") == 1
    finally:
        page.eval('finishPanel(); panelRead.then(() => true)')
    assert page.eval("document.querySelectorAll('.git-worktree').length") == 2
    assert page.eval("reads.length === 1 && input.value === 'draft' && view.stream === before")
    assert not page.exceptions


def test_late_bottom_menu_read_cannot_reopen_after_next_menu_closed(project, chrome_page):
    page, root = chrome_page, project.hub.cwd
    git_repo(root)
    watch(page, project, create(project), 'Changes')
    page.eval("""(() => {
      const read = api;
      api = async (url, ...args) => {
        if (url.includes('/checkout-picker?') && url.includes('picker=trees')) {
          const data = await read(url, ...args);
          await new Promise(done => window.releaseMenu = done);
          return data;
        }
        return read(url, ...args);
      };
      document.querySelector('.chip.worktree').click();
    })()""")
    page.wait_for('!!window.releaseMenu')
    page.eval("document.querySelector('.chip.branch').click()")
    page.wait_for("!!document.querySelector('.branches-menu')")
    page.eval('closeMenus(); releaseMenu(); new Promise(done => requestAnimationFrame(() => done(true)))')
    assert page.eval("!document.querySelector('.pop') && !reads.length")
    assert not page.exceptions
