"""Checkout menus and worktree conversation links in isolated Chrome."""
import pytest

from browser_ui import save_worktrees
from browser_ui import click, key, review_screenshots
from freehand import session
from freehand.vcs import hg
from test_gitflow import repo as git_repo
from test_mercurial import client as hg_client, repo as hg_repo
from test_web_e2e import chrome_page as chrome
from test_web_workbench import start
from test_workbench import client as git_client, create, git

chrome_page = chrome
client = git_client
mercurial = hg_client
repo = hg_repo


def test_refresh_at_right_of_all_checkout_menus(client, chrome_page, tmp_path):
    page, main = chrome_page, client.hub.cwd
    git_repo(main)
    git(main, 'worktree', 'add', '-b', 'feature', str(tmp_path / 'feature-worktree'))
    sid = create(client)
    save_worktrees(client)
    start(page, client, sid)
    page.eval('freehandLanguage("zh")')
    for chip in ('worktree', 'branch', 'merge-target'):
        page.wait_for(f"document.querySelector('.chip.{chip}')?.checkVisibility()")
        click(page, f'.chip.{chip}')
        page.wait_for("!!document.querySelector('.checkout-current :is(.tree-refresh,.ref-refresh):enabled')")
        assert page.eval("""(() => {
          const heading = document.querySelector('.checkout-current');
          const right = el => el.getBoundingClientRect().right;
          const edge = right(document.querySelector('.checkout-menu input[type=search]'));
          const inset = parseFloat(getComputedStyle(heading).paddingRight);
          return Math.abs(edge - right(heading.lastElementChild) - inset) < 1;
        })()"""), chip
        review_screenshots(page, f'checkout-refresh-{chip}')
        key(page, 'Escape')
    assert not page.exceptions


def test_checkout_shortcuts_preserve_selection_and_search(client, chrome_page, tmp_path, monkeypatch):
    from freehand import workbench
    from test_web_timeline import hover
    page, main = chrome_page, client.hub.cwd
    git_repo(main)
    other = tmp_path / '登录界面'
    git(main, 'worktree', 'add', '-b', 'feature/login', str(other))
    sid = create(client)
    save_worktrees(client)
    opened = []
    monkeypatch.setattr(workbench.os, 'startfile', opened.append, raising=False)
    run = workbench.run

    def launch(cwd, args, *a, **kw):
        if args[0] in ('/usr/bin/open', 'xdg-open'):
            return opened.append(args[1])
        return run(cwd, args, *a, **kw)

    monkeypatch.setattr(workbench, 'run', launch)
    start(page, client, sid)
    page.eval('freehandLanguage("zh"); navigator.clipboard.writeText = async value => { window.copied = value; }')
    for chip, expected in [('worktree', str(other)), ('branch', 'feature/login'), ('merge-target', 'feature/login')]:
        page.wait_for(f"document.querySelector('.chip.{chip}')?.checkVisibility()")
        click(page, f'.chip.{chip}')
        page.wait_for("!!document.querySelector('.checkout-current :is(.tree-refresh,.ref-refresh):enabled')")
        row = '.checkout-list [role=menuitem]'
        if chip == 'merge-target':
            assert page.eval("!document.querySelector('.no-mainline').closest('.checkout-option')")
        hover(page, '.checkout-current' if chip == 'worktree' else '.checkout-current .picker-ref')
        assert page.eval("""(() => {
            const head = document.querySelector('.checkout-current');
            const tools = head.querySelector('.checkout-tools').getBoundingClientRect();
            const next = head.querySelector('.tree-count, .ref-refresh').getBoundingClientRect();
            return next.left >= tools.right && next.left - tools.right <= 6;
        })()""")
        review_screenshots(page, 'shortcuts-header-' + chip)
        click(page, '.checkout-current .checkout-tools button:last-child')
        assert page.eval('window.copied') == (str(main) if chip == 'worktree' else 'main')
        query = 'login'
        page.call('Input.insertText', {'text': query})
        page.wait_for(f"!!document.querySelector('{row}')")
        assert page.eval(f"document.querySelector('{row}').title") == expected
        width = page.eval("document.querySelector('.checkout-menu').offsetWidth")
        hover(page, row)
        controls = row + ' + .checkout-tools'
        page.wait_for(f"getComputedStyle(document.querySelector('{controls}')).opacity === '1'")
        assert page.eval("document.querySelector('.checkout-menu').offsetWidth") == width
        assert page.eval("""(() => {
            const row = document.querySelector('.checkout-option');
            const tools = row.querySelector('.checkout-tools').getBoundingClientRect();
            const tail = row.querySelector('.tree-count, [role=menuitem] > .i')?.getBoundingClientRect();
            const end = row.getBoundingClientRect().right;
            if (tail) return tail.left >= tools.right && tail.left - tools.right <= 6 && end - tail.right <= 11;
            const refresh = document.querySelector('.checkout-current .ref-refresh').getBoundingClientRect();
            return Math.abs(tools.right - refresh.right) < 1;
        })()"""), chip
        review_screenshots(page, 'shortcuts-' + chip)
        click(page, controls + ' button:last-child')
        page.wait_for(f"!!document.querySelector('{controls} .copied')")
        assert page.eval('window.copied') == expected
        if chip == 'worktree':
            click(page, controls + ' button:first-child')
            page.wait_for("performance.getEntriesByType('resource').some(e => e.name.endsWith('/open-folder'))")
            assert opened == [str(other)]
        assert page.eval('document.activeElement.value') == query
        assert page.eval('!dialog.open') and page.eval('view.state.cwd') == str(main)
        key(page, 'Escape')
    assert git(main, 'branch', '--show-current').strip() == 'main' and not page.exceptions


def test_dual_picker_draft_and_cancel(client, chrome_page, tmp_path):
    page, main = chrome_page, client.hub.cwd
    git_repo(main)
    tree = tmp_path / ('linked 中文' * 9)
    git(main, 'branch', 'local')
    git(main, 'worktree', 'add', '-b', 'feature', str(tree))
    sid = create(client)
    save_worktrees(client)
    start(page, client, sid)
    page.wait_for("document.querySelector('.chip.branch').textContent === 'main'")
    assert page.eval("[...$('checkout-bar').children].every(b => b.classList.contains('chip'))")
    click(page, '#input')
    page.call('Input.insertText', {'text': 'Draft 保留'})
    click(page, '.chip.worktree')
    page.wait_for("!!document.querySelector('.worktrees-menu .other-tree:enabled')")
    assert not page.eval("!!document.querySelector('.worktrees-menu .hg-discover')")
    page.call('Input.insertText', {'text': 'feature'})
    key(page, 'Enter')
    page.wait_for('dialog.open')
    key(page, 'Escape')
    page.wait_for('!dialog.open')
    click(page, '.chip.branch')
    page.wait_for("!!document.querySelector('#branch-list button[title=local]')")
    click(page, '#branch-list button[title=local]')
    page.wait_for("document.querySelector('.chip.branch').textContent === 'local'")
    click(page, '.chip.branch')
    page.wait_for("!!document.querySelector('#branch-list button:enabled')")
    assert not page.eval("!!document.querySelector('.branch-after')")
    assert page.eval("document.querySelector('.branches-menu .ref-heading .ref-name').textContent") == 'local'
    assert not page.eval("!!document.querySelector('.branches-menu .ref-heading > svg')")
    review_screenshots(page, 'checkout-menus-git')
    key(page, 'Escape')
    for cancel in (True, False):
        click(page, '.chip.worktree')
        page.wait_for("!!document.querySelector('.worktrees-menu .other-tree')")
        click(page, '.worktrees-menu .other-tree')
        page.wait_for('dialog.open')
        if cancel:
            key(page, 'Escape')
            page.wait_for('!dialog.open')
            assert page.eval('view.state.cwd') == str(main)
        else:
            click(page, 'dialog .ink')
    page.wait_for("document.querySelector('.chip.branch').textContent === 'feature'")
    assert page.eval('view.state.cwd') == str(tree)
    assert page.eval("document.querySelector('.chip.worktree').title").startswith(str(tree))
    assert page.eval("document.querySelector('.chip.worktree .checkout-label').scrollWidth > "
                     "document.querySelector('.chip.worktree .checkout-label').clientWidth")
    assert page.eval('input.value') == 'Draft 保留'
    assert not page.exceptions


def test_collect_hg_share_from_worktree_menu(mercurial, repo, chrome_page, tmp_path):
    target = tmp_path / 'external'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(target))
    page = chrome_page
    start(page, mercurial, create(mercurial))
    page.eval("freehandLanguage('zh')")
    page.wait_for("document.querySelector('.chip.worktree')?.checkVisibility()", 35)
    click(page, '.chip.worktree')
    page.wait_for("!!document.querySelector('.worktrees-menu .hg-discover + .tree-refresh')")
    page.call('Input.insertText', {'text': 'external'})
    click(page, '.worktrees-menu .hg-discover')
    page.wait_for("!!document.querySelector('.worktrees-menu .other-tree') && "
                  "!!document.querySelector('.worktrees-menu .hg-discover:enabled')", 35)
    assert page.eval("document.querySelector('.worktrees-menu .other-tree').title") == str(target)
    assert page.eval("document.querySelector('.worktrees-menu input').value") == 'external'
    review_screenshots(page, 'checkout-menus-hg-collect')
    assert not page.exceptions


def test_failed_snapshot_row_can_be_selected_again(mercurial, repo, chrome_page, monkeypatch):
    from freehand import worktree_snapshot
    from test_hgshares import share
    target = share(mercurial, branch='review').cwd
    sid = create(mercurial)
    info = worktree_snapshot._hg_info

    def unavailable(main, records, row):
        if row['path'] == str(target):
            raise OSError('temporary error')
        return info(main, records, row)

    with monkeypatch.context() as patch:
        patch.setattr(worktree_snapshot, '_hg_info', unavailable)
        save_worktrees(mercurial)
    page = chrome_page
    start(page, mercurial, sid)
    page.wait_for("document.querySelector('.chip.worktree')?.checkVisibility()", 35)
    page.eval('freehandLanguage("zh")')
    page.eval("freehandWorkbench.open('git', {worktrees:true})")
    page.wait_for("document.querySelectorAll('.hg-worktree').length === 2")
    assert page.eval("[...document.querySelectorAll('.hg-worktree')].some(w => w.textContent.includes('更新失败') && "
                     "[...w.querySelectorAll('button:enabled')].some(b => b.title === '切换工作树'))")
    click(page, '.chip.worktree')
    page.wait_for("!!document.querySelector('.worktrees-menu .other-tree:enabled')")
    review_screenshots(page, 'worktree-retry')
    click(page, '.worktrees-menu .other-tree')
    page.wait_for('dialog.open')
    click(page, 'dialog .ink')
    page.wait_for("document.querySelector('.chip.branch .ref-bookmark')?.textContent === 'review'", 35)
    assert page.eval('view.state.cwd') == str(target)
    page.eval(f'openFolder({str(repo)!r})')
    page.wait_for("!!document.querySelector('.draft-message:empty')", 35)
    click(page, '.draft-trees .draft-option[title*="/review-"]')
    page.wait_for("document.querySelector('.draft-summary [name=bookmark]')?.value === 'review'", 35)
    assert page.eval('freehandNewSession(true)')['worktree']['path'] == str(target)
    assert not page.exceptions


def test_switch_hg_share_and_bookmark_from_bottom_bar(mercurial, repo, chrome_page):
    from test_hgshares import share
    page = chrome_page
    target = share(mercurial, branch='task-bookmark').cwd
    sid = create(mercurial)
    save_worktrees(mercurial)
    hg(target, 'bookmark', 'second')
    (target / 'code').write_text('after the refresh')
    hg(target, 'commit', '-m', 'new revision')
    start(page, mercurial, sid)
    page.wait_for("document.querySelector('.chip.branch').textContent.includes('default')", 35)
    page.eval("input.value = 'Keep me'")
    click(page, '.chip.worktree')
    page.wait_for("!!document.querySelector('.worktrees-menu .other-tree')", 35)
    click(page, '.worktrees-menu .other-tree')
    page.wait_for('dialog.open')
    click(page, 'dialog .ink')
    page.wait_for("document.querySelector('.chip.branch .ref-bookmark')?.textContent === 'second'", 35)
    assert page.eval('view.state.cwd') == str(target)
    assert page.eval("document.querySelector('.chip.worktree').title") == str(target)
    click(page, '.chip.branch')
    page.wait_for("!!document.querySelector('#branch-list button[title=task-bookmark]')", 35)
    assert page.eval("document.querySelector('.branches-menu .ref-heading .ref-bookmark').textContent") == 'second'
    assert not page.eval("!!document.querySelector('.branches-menu .ref-heading > svg')")
    click(page, '#branch-list button[title=task-bookmark]')
    page.wait_for("document.querySelector('.chip.branch .ref-bookmark')?.textContent === 'task-bookmark'", 35)
    assert page.eval('input.value') == 'Keep me'
    assert not page.exceptions


@pytest.mark.parametrize('vcs', ['git', 'hg'])
def test_worktree_conversation_tags_wrap_and_open(request, chrome_page, vcs):
    server = request.getfixturevalue('client' if vcs == 'git' else 'mercurial')
    if vcs == 'git':
        git_repo(server.hub.cwd)
    page = chrome_page
    ids = [create(server) for _ in range(3)]
    for sid, title in zip(ids, ['Review', 'Login', 'Long title ' * 4]):
        session.set_title(server.hub.controller(sid).dir, title)
    archived = session.create(server.hub.cwd, interactive=True)
    session.set_title(archived, 'Archived review')
    session.set_flag(archived, 'archived', True)
    page.set_viewport(1440, 840)
    save_worktrees(server)
    start(page, server, ids[0])
    page.eval("document.documentElement.style.setProperty('--drawer-width', '800px')")
    page.eval("freehandLanguage('zh')")
    page.eval("freehandPanels.openPanel('git', {worktrees:true})")
    selector = f'.{vcs}-worktree .checkout-users'
    page.wait_for(f"!!document.querySelector('{selector} a')", timeout=30)
    assert page.eval(f"document.querySelectorAll('{selector} a').length") == 3
    assert 'Archived review' not in page.eval(f"document.querySelector('{selector}').textContent")
    review_screenshots(page, f'active-conversations-{vcs}')
    assert page.eval(f"""(() => {{
        const tags = [...document.querySelectorAll('{selector} a')];
        const labels = document.querySelectorAll('{selector} .checkout-label');
        if (labels.length !== 1 || labels[0].textContent !== '占用：') return false;
        if (tags.some(t => t.offsetLeft < labels[0].offsetLeft + labels[0].offsetWidth)) return false;
        const [a, b] = tags.filter(t => !t.textContent.includes('Long title'));
        if (![a, b].some(t => t.textContent === 'Login')) return false;
        return a.offsetTop === b.offsetTop && a.offsetLeft !== b.offsetLeft && tags.every(t =>
          getComputedStyle(t).borderStyle === 'solid' && t.getBoundingClientRect().width > 0);
    }})()""")
    page.eval("document.documentElement.style.setProperty('--drawer-width', '340px')")
    assert page.eval(f"""(() => {{
        const list = document.querySelector('{selector} .checkout-tags');
        return list.scrollWidth <= list.clientWidth && new Set([...list.children].map(t => t.offsetTop)).size > 1;
    }})()""")
    click(page, f'{selector} a[href="#{ids[1]}"]')
    page.wait_for(f"view.session === '{ids[1]}'")
    assert not page.exceptions


def test_branch_menu_auto_commit_checkbox(client, chrome_page):
    from freehand import conversation_branch

    page, root = chrome_page, client.hub.cwd
    git_repo(root)
    git(root, 'branch', 'another')
    sid = create(client)
    c = client.hub.controller(sid)
    start(page, client, sid)
    page.eval('freehandLanguage("zh")')
    page.wait_for("document.querySelector('.chip.branch')?.checkVisibility()")
    head = git(root, 'rev-parse', 'HEAD')
    check = '.branches-menu .ai-commit-option input'
    click(page, '.chip.branch')
    page.wait_for(f"!!document.querySelector('{check}:enabled')")
    assert page.eval(f"document.querySelector('{check}').getAttribute('aria-label')") == 'AI 自动提交'
    assert not page.eval(f"document.querySelector('{check}').checked")
    click(page, check)
    page.wait_for("!!document.querySelector('.chip.branch .ai-commit-mark')")
    assert conversation_branch.read(c.dir)['aiCommit'] == [str(root), 'main', '']
    assert not conversation_branch.merge_prefs(c.dir).get('aiMerge')
    assert git(root, 'rev-parse', 'HEAD') == head and c.agent.meta['model_calls'] == 0
    key(page, 'Escape')
    click(page, '.chip.branch')
    page.wait_for(f"document.querySelector('{check}')?.checked")
    review_screenshots(page, 'branch-ai-commit')
    click(page, check)
    page.wait_for("!document.querySelector('.chip.branch .ai-commit-mark')")
    assert 'aiCommit' not in conversation_branch.read(c.dir)
    assert not page.exceptions


def test_auto_worktree_option_is_local_to_the_current_conversation(client, chrome_page):
    from freehand import conversation_branch

    page, root = chrome_page, client.hub.cwd
    git_repo(root)
    sid = create(client)
    c = client.hub.controller(sid)
    start(page, client, sid)
    page.eval('freehandLanguage("zh")')
    page.wait_for("document.querySelector('.chip.worktree')?.checkVisibility()")
    tree = '.chip.worktree'
    check = '.worktrees-menu .ai-worktree-option input'
    star = '.chip.worktree .ai-worktree-mark'
    commit = '.branches-menu .ai-commit-option input'
    click(page, tree)
    page.wait_for(f"!!document.querySelector('{check}:disabled')")
    assert page.eval(f"document.querySelector('{check}').parentElement.title") == '请先在分支菜单中开启「AI 自动提交」。'
    review_screenshots(page, 'worktree-needs-commit')
    key(page, 'Escape')
    click(page, '.chip.branch')
    page.wait_for(f"!!document.querySelector('{commit}:enabled')")
    click(page, commit)
    page.wait_for("!!document.querySelector('.chip.branch .ai-commit-mark')")
    key(page, 'Escape')
    click(page, tree)
    page.wait_for(f"!!document.querySelector('{check}:enabled')")
    assert page.eval(f"document.querySelector('{check}').getAttribute('aria-label')") == 'AI 独立工作树开发'
    assert not page.eval(f"document.querySelector('{check}').checked")
    click(page, check)
    page.wait_for(f"!!document.querySelector('{star}')")
    assert conversation_branch.read(c.dir)['aiWorktree'] == [str(root), 'main', '']
    key(page, 'Escape')
    click(page, tree)
    page.wait_for(f"document.querySelector('{check}')?.checked")
    review_screenshots(page, 'ai-worktree')
    key(page, 'Escape')
    page.set_viewport(390, 740)
    assert page.eval(f"document.querySelector('{star}').checkVisibility()")
    click(page, tree)
    page.wait_for(f"document.querySelector('{check}')?.checked")
    assert page.eval(f"document.querySelector('{check}').getBoundingClientRect().bottom <= innerHeight")
    key(page, 'Escape')
    click(page, '.chip.branch')
    page.wait_for(f"document.querySelector('{commit}')?.checked")
    click(page, commit)
    page.wait_for(f"!document.querySelector('{star}, .ai-commit-mark')")
    key(page, 'Escape')
    click(page, tree)
    page.wait_for(f"!!document.querySelector('{check}:disabled:not(:checked)')")
    assert 'aiWorktree' not in conversation_branch.read(c.dir)
    assert c.agent.meta['model_calls'] == 0 and not page.exceptions
