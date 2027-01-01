"""Refresh on navigation and at end of turn, not on each command or window focus."""
import shlex
import time

from browser_ui import click, refresh_worktrees, review_screenshots, save_worktrees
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


def test_native_worktree_add_requires_manual_refresh_after_turn(project, model, chrome_page, tmp_path):
    page, root = chrome_page, project.hub.cwd
    git_repo(root)
    sid = create(project)
    c = project.hub.controller(sid)
    watch(page, project, sid, 'Worktrees')
    refresh_worktrees(page)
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
    page.wait_for("!view.state.busy && document.querySelectorAll('.git-worktree').length === 1")
    refresh_worktrees(page)
    assert page.eval("document.querySelectorAll('.git-worktree').length") == 2
    assert page.eval('reads.length') == 0
    assert page.eval("document.querySelector('.chip.branch').textContent") == 'main'
    assert page.eval("view.stream === before && input.value === 'draft'")
    assert session.trust(target) is None and c.cwd == root
    assert session.info(c.dir)['cwd'] == str(root)
    git(root, 'worktree', 'remove', str(target))
    page.eval("document.querySelector('.chip.worktree').click()")
    page.wait_for("!!document.querySelector('.worktrees-menu .other-tree')")
    refresh_worktrees(page, '.worktrees-menu .tree-refresh')
    assert not page.eval("!!document.querySelector('.other-tree')")
    assert not page.exceptions


def test_branch_menu_and_history_read_on_open(project, chrome_page):
    page, root = chrome_page, project.hub.cwd
    git_repo(root)
    watch(page, project, create(project), 'Changes')
    git(root, 'switch', '-c', 'new-branch')
    git(root, 'commit', '--allow-empty', '-m', 'latest revision')
    page.eval("document.querySelector('.chip.branch').click()")
    page.wait_for("document.querySelector('.branch-before')?.textContent.includes('new-branch')")
    assert page.eval("document.querySelector('.chip.branch').textContent") == 'main'
    assert page.eval("!!document.querySelector('.chip.branch .branch-warning')")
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
    page.wait_for("document.querySelector('.hg-ref[aria-current] code')?.textContent === 'renamed'", timeout=40)
    assert page.eval("document.querySelector('.chip.branch .checkout-label').textContent") == 'default'
    assert page.eval("document.querySelector('.chip.branch .ref-bookmark').textContent") == 'renamed'
    assert page.eval("document.querySelector('.branch-tools .refresh:last-child').checkVisibility()")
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
    assert page.eval("document.querySelector('.chip.branch').textContent") == 'main'
    assert page.eval("!!document.querySelector('.chip.branch .branch-warning')")
    page.eval('''api = async () => {throw new Error('offline')}; freehandPanels.refresh()''')
    assert page.eval("document.querySelector('.checkout-ref[aria-current] code').textContent === 'renamed'")
    assert not page.exceptions


def test_create_from_workbench_keeps_snapshot_until_refresh(project, chrome_page):
    page, root = chrome_page, project.hub.cwd
    git_repo(root)
    sid = create(project)
    watch(page, project, sid, 'Worktrees')
    page.eval("document.querySelector('.worktree-tools .worktree-new').click()")
    page.wait_for('dialog.open')
    page.eval("$('share-directory').select()")
    page.call('Input.insertText', {'text': 'side'})
    assert page.eval("$('share-branch').value") == 'side'
    page.eval("dialog.querySelector('.ink').click()")
    page.wait_for("!!document.querySelector('.worktree-tools .worktree-new:enabled') && !dialog.open")
    assert page.eval("document.querySelectorAll('.git-worktree').length") == 0
    refresh_worktrees(page)
    assert page.eval("document.querySelectorAll('.git-worktree').length") == 2
    assert page.eval('reads.length') == 0
    assert page.eval('view.session') == sid and page.eval('view.state.cwd') == str(root)
    assert page.eval("view.stream === before && input.value === 'draft'")
    assert page.eval("document.querySelector('.chip.branch').textContent") == 'main'
    assert not page.exceptions


def test_bottom_menus_do_not_wait_for_or_replace_worktree_panel_read(project, chrome_page, tmp_path):
    page, root = chrome_page, project.hub.cwd
    git_repo(root)
    git(root, 'worktree', 'add', '-b', 'new-tree', str(tmp_path / 'other'))
    save_worktrees(project)
    watch(page, project, create(project), 'Worktrees')
    page.eval('''(() => {
      const read = api;
      window.menuReads = [];
      const wait = new Promise(done => window.finishPanel = done);
      api = async (url, ...args) => {
        if (url.includes('/worktree-snapshot?') && !window.panelHeld) { window.panelHeld = true; await wait; }
        if (url.startsWith('/api/workbench/checkout-picker?')) menuReads.push(new URL(url, location).search);
        return read(url, ...args);
      };
      window.panelRead = freehandPanels.refresh();
    })()''')
    try:
        page.wait_for('window.panelHeld')
        page.eval("document.querySelector('.chip.worktree').click()")
        page.wait_for("!!document.querySelector('.worktrees-menu .other-tree')")
        page.eval("closeMenus(); document.querySelector('.chip.branch').click()")
        page.wait_for('!!document.querySelector(\'.branch-list button[title="new-tree"]\')')
        assert page.eval('menuReads.length === 1 && menuReads.every(s => !s.includes("tab="))')
        assert page.eval("document.querySelectorAll('.git-worktree').length") == 2
    finally:
        page.eval('finishPanel(); panelRead.then(() => true)')
    assert page.eval("document.querySelectorAll('.git-worktree').length") == 2
    assert page.eval("reads.length === 0 && input.value === 'draft' && view.stream === before")
    assert not page.exceptions


def test_late_bottom_menu_read_cannot_reopen_after_next_menu_closed(project, chrome_page):
    page, root = chrome_page, project.hub.cwd
    git_repo(root)
    watch(page, project, create(project), 'Changes')
    page.eval("""(() => {
      const read = api;
      api = async (url, ...args) => {
        if (url.includes('/worktree-snapshot?')) {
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


def hover_branch(page, name):
    x, y = page.eval(f"""(() => {{
      const r = document.querySelector('[data-branch={name}] .vcs-title').getBoundingClientRect();
      return [r.x + 5, r.y + 5];
    }})()""")
    page.call('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': x, 'y': y})
    page.wait_for(f"getComputedStyle(document.querySelector('[data-branch={name}] button')).opacity === '1'")


def test_branch_page_reads_without_scripts_and_refreshes_actions_on_demand(project, chrome_page):
    page, root = chrome_page, project.hub.cwd
    git_repo(root)
    sid = create(project)
    # Keep scripts uncached so an accidental dependency on them is observable even after startup.
    page.call('Page.addScriptToEvaluateOnNewDocument', {'source': '''
        const realFetch = window.fetch;
        window.fetch = (url, ...args) => String(url).includes('/workbench/scripts?')
          ? Promise.reject(new Error('scripts unavailable')) : realFetch(url, ...args);
    '''})
    start(page, project, sid)
    page.wait_for('freehandPanels.summary()?.branch === "main" && !freehandPanels.summary().preview')
    page.eval('''window.headBefore = freehandPanels.summary(); window.reads = [];
        const read = api;
        api = (url, ...args) => {
          if (url.includes('/workbench/scripts?') || url.includes('/workbench/git-summary?')) reads.push(url);
          return read(url, ...args);
        };
        freehandWorkbench.open('git', {tab:'Branches'})''')
    page.wait_for("document.querySelector('.branch-new:enabled')?.ariaLabel === 'New branch'")
    git(root, 'branch', 'second')
    assert page.eval("!document.querySelector('#drawer-tools .refresh')")
    click(page, '.branch-tools .refresh:last-child')
    page.wait_for("document.querySelectorAll('.checkout-ref').length === 2")
    assert page.eval("!!document.querySelector('[data-branch=main] .ref-current')")
    assert page.eval("document.querySelectorAll('[data-branch=main] button').length") == 1
    page.eval("navigator.clipboard.writeText = async text => { window.copied = text; }")
    hover_branch(page, 'main')
    click(page, '[data-branch=main] .ref-copy')
    page.wait_for("window.copied === 'main' && !!document.querySelector('[data-branch=main] .ref-copy.copied')")
    review_screenshots(page, 'git-branch-copied')
    page.call('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': 0, 'y': 0})
    page.wait_for("getComputedStyle(document.querySelector('[data-branch=second] button')).opacity === '0'")
    hover_branch(page, 'second')
    assert page.eval("getComputedStyle(document.querySelector('[data-branch=main] .ref-copy')).opacity === '0'")
    assert page.eval("[...document.querySelectorAll('[data-branch=second] button')].every(b => b.title && b.ariaLabel)")
    assert page.eval("!!document.querySelector('[data-branch=second] .ref-remove:last-child')")
    review_screenshots(page, 'git-branch-hover')
    click(page, '[data-branch=second] .ref-copy')
    page.wait_for("window.copied === 'second'")
    click(page, '[data-branch=second] .ref-remove')
    assert 'second' in page.eval('dialog.innerText')
    page.eval('dialog.close()')
    click(page, '.branch-tools input')
    page.call('Input.insertText', {'text': 'second'})
    click(page, '.branch-new')
    page.wait_for('dialog.open')
    page.eval("dialog.querySelector('input').value = 'created'; dialog.querySelector('.ink').click()")
    page.wait_for("!!document.querySelector('[data-branch=created]:not([hidden])')")
    assert 'Branch created: created' in page.eval("$('toasts').innerText")
    assert git(root, 'rev-parse', 'refs/heads/created') == git(root, 'rev-parse', 'HEAD')
    assert git(root, 'branch', '--show-current').strip() == 'main'
    assert page.eval("document.querySelector('.chip.branch').textContent") == 'main'
    assert not page.eval("document.querySelector('.chip.branch .branch-warning')")
    assert page.eval('reads.length === 3 && reads.every(url => url.includes("tab=Branches"))')
    assert page.eval('headBefore === freehandPanels.summary()')
    page.eval("document.querySelector('.workspace-menu').click()")
    page.wait_for("!!document.querySelector('.workspace-overview')")
    assert page.eval("freehandPanels.summary().branch === 'main' && !!freehandPanels.summary().quick")
    assert page.eval("document.querySelector('.wb-tabs .on').dataset.name") == 'Branches'
    assert not page.exceptions


def test_git_branch_toolbar_filters_and_only_drafts_ai_cleanup(project, chrome_page):
    from freehand import conversation_branch

    page, root = chrome_page, project.hub.cwd
    git_repo(root)
    git(root, 'branch', 'topic/recent')
    git(root, 'branch', 'release/test')
    sid = create(project)
    c = project.hub.controller(sid)
    conversation_branch.save_merge(c.dir, {'target': 'release/test'})
    watch(page, project, sid, 'Branches')
    page.eval("freehandLanguage('zh')")
    page.wait_for("document.querySelector('.branch-tools input')?.placeholder === '搜索' && "
                  "document.querySelector('.branch-mainline span')?.textContent.includes('release/test')")
    assert page.eval("[...document.querySelectorAll('.branch-tools button.icon')].map(b => b.ariaLabel)") == [
        '新建分支', 'AI清理', '刷新本地分支']
    assert page.eval("document.querySelector('.branch-tools .refresh').title") == '刷新本地分支'
    assert page.eval('''(() => {
      const nodes = document.querySelectorAll('.branch-tools input, .branch-tools button');
      const center = node => { const r = node.getBoundingClientRect(); return r.top + r.height / 2; };
      return nodes.length === 5 && nodes[0].matches('.branch-mainline')
        && [...nodes].every(node => Math.abs(center(node) - center(nodes[0])) < 1);
    })()''')
    review_screenshots(page, 'git-branches-toolbar')
    click(page, '.branch-tools input')
    page.call('Input.insertText', {'text': 'TOPIC/'})
    assert page.eval("[...document.querySelectorAll('.branch-rows .wb-row:not([hidden])')]"
                     ".map(row => row.dataset.branch)") == ['topic/recent']
    assert page.eval("view.stream === before")
    click(page, '.branch-cleanup')
    page.wait_for("input.value.includes('本地分支及最后提交时间')")
    assert page.eval('document.activeElement === input && !dialog.open')
    draft = page.eval('input.value')
    assert draft.startswith('draft\n\n') and '主线："release/test"' in draft
    assert '至少 7 天没有新提交' in draft and '不按分支创建时间算' in draft
    assert '本轮只做只读分析' in draft and '另发一条消息确认具体分支' in draft
    assert '"topic/recent"' in draft and '"release/test"' in draft
    assert c.agent.meta['model_calls'] == 0
    assert git(root, 'branch', '--list', 'topic/recent').strip() == 'topic/recent'
    assert not page.exceptions


def test_late_branch_read_cannot_replace_a_refresh_tab_or_session(project, chrome_page):
    page, root = chrome_page, project.hub.cwd
    git_repo(root)
    sid, other = create(project), create(project)
    watch(page, project, sid, 'Branches')
    page.eval('''window.delayBranch = () => {
        window.releaseBranch = null;
        api = async (url, ...args) => {
          const result = await original(url, ...args);
          if (url.includes('tab=Branches')) {
            api = original;
            await new Promise(resolve => window.releaseBranch = resolve);
          }
          return result;
        };
        window.pendingBranch = freehandPanels.refresh();
    }''')
    for next_view in ('Branches', 'History', 'session'):
        page.eval('delayBranch()')
        page.wait_for('!!window.releaseBranch')
        git(root, 'branch', '-m', next_view)
        if next_view == 'session':
            page.eval(f"openSession('{other}')")
            page.eval("freehandWorkbench.open('git', {tab:'Branches'})")
        else:
            page.eval(f"document.querySelector('[data-name={next_view}]').click()")
        page.wait_for(f"document.querySelector('.git-branch b')?.textContent === '{next_view}'")
        page.eval('releaseBranch(); pendingBranch.then(() => true)')
        assert page.eval("document.querySelector('.chip.branch').textContent") == 'main'
        assert page.eval("!!document.querySelector('.chip.branch .branch-warning')")
        assert page.eval("document.querySelector('.git-branch b').textContent") == next_view
        if next_view == 'History':
            assert page.eval("!!document.querySelector('.commit-row')")
            page.eval("document.querySelector('[data-name=Branches]').click()")
            page.wait_for("!!document.querySelector('.checkout-ref')")
    assert page.eval('view.session') == other and not page.exceptions


def test_git_merge_checks_the_target_shown_before_confirmation(project, chrome_page):
    page, root = chrome_page, project.hub.cwd
    git_repo(root)
    git(root, 'branch', 'release')
    git(root, 'switch', '-c', 'topic')
    git(root, 'commit', '--allow-empty', '-m', 'new work')
    git(root, 'switch', 'main')
    before = git(root, 'show-ref', '--heads')
    watch(page, project, create(project), 'Branches')
    hover_branch(page, 'topic')
    click(page, '[data-branch=topic] .ref-merge')
    assert 'Merge topic into main?' in page.eval('dialog.innerText')
    git(root, 'switch', 'release')  # Same commit, different branch.
    click(page, 'dialog .danger')
    page.wait_for("$('notice').textContent.includes('Checkout changed')")
    assert git(root, 'show-ref', '--heads') == before
    assert not page.exceptions


def test_git_worktree_live_source_and_stale_confirmation(project, chrome_page):
    page, root = chrome_page, project.hub.cwd
    git_repo(root)
    save_worktrees(project)
    watch(page, project, create(project), 'Worktrees')
    git(root, 'switch', '-c', 'feature/demo')
    git(root, 'commit', '--allow-empty', '-m', 'live source')
    node = git(root, 'rev-parse', 'HEAD').strip()
    click(page, '.worktree-new')
    page.wait_for('dialog.open')
    assert f'feature/demo · {node[:12]}' in page.eval('dialog.innerText')
    git(root, 'commit', '--allow-empty', '-m', 'changed during confirmation')
    click(page, '.worktree-form .ink')
    page.wait_for("dialog.querySelector('.wb-error')?.innerText.includes('Checkout changed')")
    assert git(root, 'worktree', 'list', '--porcelain').count('worktree ') == 1
    assert not page.exceptions


def test_git_branch_actions_disambiguate_tags_and_load_push_target_on_click(project, chrome_page, monkeypatch):
    from freehand import gitflow
    page, root = chrome_page, project.hub.cwd
    git_repo(root)
    git(root, 'tag', 'topic')
    git(root, 'switch', '-c', 'topic')
    git(root, 'commit', '--allow-empty', '-m', 'on branch only')
    git(root, 'switch', 'main')
    git(root, 'remote', 'add', 'origin', 'https://example.invalid/test')
    monkeypatch.setattr(gitflow, 'pull_request', lambda *_: None)
    watch(page, project, create(project), 'Branches')
    page.eval('''window.refreshed = false;
        addEventListener('freehand-checkout-refreshed', () => window.refreshed = true, {once:true})''')
    hover_branch(page, 'topic')
    click(page, '[data-branch=topic] .ref-merge')
    assert 'Merge topic into main?' in page.eval('dialog.innerText')
    click(page, 'dialog .danger')
    page.wait_for('window.refreshed && reads.length === 1')
    assert git(root, 'log', '-1', '--format=%s').strip() == 'on branch only'
    assert page.eval("reads[0].includes('tab=Branches')")
    page.eval("document.querySelector('.git-options').click()")
    page.eval("[...document.querySelectorAll('.pop button')].find(b => b.innerText === 'Push').click()")
    page.wait_for('dialog.open')
    assert 'Push: origin/main' in page.eval('dialog.innerText')
    assert 'https://example.invalid/test' in page.eval('dialog.innerText')
    assert page.eval("reads.length === 2 && reads[1].includes('tab=Remotes') && reads[1].includes('pr=0')")
    page.eval('dialog.close()')
    assert not page.exceptions


def test_quick_commit_push_checks_the_displayed_address(project, chrome_page, tmp_path):
    page, root = chrome_page, project.hub.cwd
    reviewed, other = tmp_path / 'reviewed.git', tmp_path / 'other.git'
    git_repo(root, reviewed)
    git(root, 'init', '--bare', str(other))
    sid = create(project)
    (root / 'a.txt').write_text('for reviewed')
    before = git(root, 'show-ref')
    watch(page, project, sid, 'Changes')

    def confirm():
        click(page, '.workspace-menu')
        page.wait_for("!!document.querySelector('.git-action')")
        click(page, '.git-action')
        page.wait_for("dialog.open && !!dialog.querySelector('input')")
        click(page, 'dialog .ink')
        page.wait_for("dialog.open && dialog.innerText.includes('origin/main')")
        assert 'reviewed.git' in page.eval('dialog.innerText')

    confirm()
    review_screenshots(page, 'git-quick-push')
    git(root, 'remote', 'set-url', 'origin', str(other))
    click(page, 'dialog .ink')
    page.wait_for("$('notice').textContent.includes('Remote target changed')")
    assert git(root, 'show-ref') == before and git(root, 'status', '--porcelain') == ' M a.txt\n'
    assert not git(other, 'for-each-ref')
    git(root, 'remote', 'set-url', 'origin', str(reviewed))
    confirm()
    click(page, 'dialog .ink')
    page.wait_for("document.querySelector('.toast-message')?.textContent.includes('Committed and pushed')")
    assert git(reviewed, 'show', 'main:a.txt') == 'for reviewed'
    assert not git(other, 'for-each-ref') and not page.exceptions


def test_panel_commit_keeps_the_checkout_shown_before_a_refresh(project, chrome_page):
    page, root = chrome_page, project.hub.cwd
    git_repo(root)
    git(root, 'branch', 'other')
    (root / 'a.txt').write_text('reviewed')
    git(root, 'add', 'a.txt')
    before = git(root, 'show-ref')
    watch(page, project, create(project), 'Changes')
    page.eval("document.querySelector('.git-message input').value = 'reviewed'")
    click(page, '.git-commit button')
    page.wait_for('dialog.open')
    git(root, 'switch', 'other')
    page.eval('freehandPanels.refresh({pr:false}).then(() => true)')
    assert page.eval("document.querySelector('.git-branch b').textContent") == 'other'
    click(page, 'dialog .ink')
    page.wait_for("$('notice').textContent.includes('Checkout changed')")
    assert git(root, 'show-ref') == before and git(root, 'diff', '--cached', '--name-only') == 'a.txt\n'
    assert not page.exceptions
