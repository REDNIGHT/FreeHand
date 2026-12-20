"""The real UI is the only unlock surface. Chrome and the repositories use disposable directories."""
import pytest

from browser_ui import click, key, review_screenshots
from freehand import gitflow, session
from freehand.vcs import hg
from test_checkout_lock import level, state
from test_gitflow import repo as git_repo
from test_mercurial import client as hg_client, repo as hg_repo
from test_web_e2e import chrome_page as chrome
from test_web_workbench import start
from test_workbench import client as git_client, create, git

chrome_page = chrome
client = git_client
mercurial = hg_client
repo = hg_repo
BUTTON = '#checkout-lock'
OFF = "!!document.querySelector('#checkout-lock[data-level=none]:enabled:not([hidden])')"
TREE = "!!document.querySelector('#checkout-lock[data-level=worktree]:enabled')"
ALL = "!!document.querySelector('#checkout-lock[data-level=all]:enabled')"
BADGES = "[...document.querySelectorAll('#checkout-bar .checkout-badge')].map(b=>b.closest('button').className)"
SHAPE = "document.querySelector('#checkout-lock svg path').getAttribute('d')"


def test_new_task_locks_worktree_and_branch_by_default(client, chrome_page):
    root = client.hub.cwd
    git_repo(root)
    parent = create(client)
    name = 'history-autoload'
    base = git(root, 'rev-parse', 'HEAD').strip()
    tree = gitflow.new_worktree(root, name, base, prefer_name=True)
    child = session.create(tree, interactive=True, web=True, worktree_task=True,
                           metadata={'tree_parent': parent, 'title': name},
                           worktree={'project': root, 'branch': name, 'base': base})
    start(chrome_page, client, child.name)
    chrome_page.wait_for(ALL)
    chrome_page.wait_for(f"{BADGES}.length === 2")
    assert chrome_page.eval(BADGES) == ['chip worktree', 'chip branch']
    assert state(client, parent)['level'] == 'none'
    review_screenshots(chrome_page, 'new-task-full-lock')


def test_checkout_keyboard_drift_settings_and_occupancy(client, chrome_page):
    page, root = chrome_page, client.hub.cwd
    git_repo(root)
    sid = create(client)
    start(page, client, sid)
    page.wait_for(OFF)
    assert page.eval("!!document.querySelector('#checkout-bar > #checkout-lock + .worktree + .branch')")
    assert not page.eval("!!document.querySelector('#composer .branch')")
    assert page.eval("document.querySelector('#checkout-bar .worktree').title") == str(root)
    assert not page.eval(BADGES)
    shapes = [page.eval(SHAPE)]
    page.set_viewport(500, 700)
    tree_width = page.eval("$('checkout-bar').offsetWidth")
    model_width = page.eval("$('model').offsetWidth")
    for width in (320, 390, 1120):
        page.set_viewport(width, 700)
        assert page.eval("""(() => {
            const r = s => document.querySelector(s).getBoundingClientRect();
            const bar = r('#checkout-bar'), lock = r('#checkout-lock'), model = r('#model');
            const tree = r('.chip.worktree'), branch = r('.chip.branch');
            return r('#composer-tools').top === r('#composer').bottom && lock.left === bar.left
              && lock.left === r('#composer').left && lock.right < tree.left && tree.right < branch.left
              && lock.top === tree.top && lock.top === branch.top && !$('checkout-lock').textContent
              && branch.right < model.left && model.top === lock.top
              && model.right === r('#composer').right && model.right <= innerWidth && model.bottom <= innerHeight;
        })()""")
    assert page.eval("$('checkout-bar').offsetWidth") == tree_width
    assert page.eval("$('model').offsetWidth") > model_width
    page.eval("window.invalidations = 0; addEventListener('freehand-checkout-invalidated', () => invalidations++)")
    page.eval("$('attach').focus()")
    for target in ('#input', '#send', BUTTON, '.chip.worktree', '.chip.branch', '#model'):
        key(page, 'Tab')
        assert page.eval(f"document.activeElement.matches('{target}')")
    for _ in range(3):
        key(page, 'Tab', modifiers=8)
    assert page.eval("document.activeElement === $('checkout-lock')")
    key(page, 'Enter')
    page.wait_for(TREE)
    shapes.append(page.eval(SHAPE))
    assert page.eval(BADGES) == ['chip worktree']
    click(page, BUTTON)
    page.wait_for(ALL)
    shapes.append(page.eval(SHAPE))
    assert len(set(shapes)) == 3 and page.eval(BADGES) == ['chip worktree', 'chip branch']
    assert state(client, sid)['target']['branch'] == 'main'
    page.eval("freehandPanels.openPanel('git', {worktrees:true})")
    page.wait_for("!!document.querySelector('.git-worktree .checkout-users .held')")
    assert page.eval("document.querySelector('.checkout-users .held').title").endswith(sid)
    click(page, '.wb-tabs [data-name=Branches]')
    page.wait_for("!!document.querySelector('.git-content [data-checkout-action]:disabled')")
    git(root, 'switch', '-c', 'outside')
    page.eval("dispatchEvent(new Event('freehand-checkout-refreshed')); freehandCheckoutLock.refresh()")
    page.wait_for("!document.querySelector('#checkout-drift').hidden")
    page.wait_for("document.querySelector('.chip.branch').textContent === 'outside'")
    text = page.eval("document.querySelector('#checkout-drift').textContent")
    assert 'outside' in text and 'main' in text and page.eval('invalidations') == 2
    click(page, '#checkout-drift button:last-child')
    page.wait_for("document.querySelector('#checkout-drift').hidden")
    assert state(client, sid)['target']['branch'] == 'outside'
    click(page, BUTTON)
    page.wait_for(OFF)
    page.eval("freehandWorkbench.open('appearance')")
    page.wait_for("!!document.querySelector('#checkout-auto:enabled')")
    assert page.eval("document.querySelector('#checkout-auto').selectedOptions[0].text") == (
        'Unlocked (tasks: fully locked)')
    page.eval("document.querySelector('#checkout-auto').scrollIntoView({block: 'center'})")
    review_screenshots(page, 'task-lock-default')
    page.eval("document.querySelector('#checkout-auto').focus()")
    page.call('Input.dispatchKeyEvent', {'type': 'char', 'text': 'f'})
    page.wait_for("document.querySelector('#checkout-auto:enabled')?.value === 'all'")
    assert client.request('/api/checkout-lock')[1]['level'] == 'all'
    assert not page.exceptions


def test_hg_lock_bookmark_drift_and_manual_release(mercurial, repo, chrome_page):
    page = chrome_page
    hg(repo, 'bookmark', 'active')
    sid = create(mercurial)
    # Exercise the slower summary response deterministically, without timing a click against a moving target.
    page.call('Page.addScriptToEvaluateOnNewDocument', {'source': """
      const originalFetch = window.fetch;
      const summaryGate = new Promise(resolve => { window.showBranch = resolve; });
      window.fetch = async (...args) => {
        if (String(args[0]).includes('/workbench/git-summary')) await summaryGate;
        return originalFetch(...args);
      };
    """})
    start(page, mercurial, sid)
    page.wait_for("!!document.querySelector('#checkout-lock[data-level=none]')", 35)
    assert page.eval("document.querySelector('#checkout-lock').hidden")
    page.eval('showBranch()')
    page.wait_for(OFF, 35)
    assert page.eval("document.querySelector('#checkout-bar .branch').textContent.includes('active')")
    page.eval("freehandLanguage('zh')")
    click(page, BUTTON)
    page.wait_for(TREE, 35)
    click(page, BUTTON)
    page.wait_for(ALL, 35)
    assert '解除锁定' in page.eval("document.querySelector('#checkout-lock').getAttribute('aria-label')")
    page.eval("freehandPanels.openPanel('git', {worktrees:true})")
    page.wait_for("!!document.querySelector('.hg-worktree .checkout-users .held')", 35)
    hg(repo, 'bookmark', '--inactive')
    page.eval("dispatchEvent(new Event('focus'))")
    page.wait_for("!document.querySelector('#checkout-drift').hidden", 35)
    assert 'active' in page.eval("document.querySelector('#checkout-drift').textContent")
    click(page, BUTTON)
    page.wait_for(OFF, 35)
    assert not state(mercurial, sid)['target'] and not page.exceptions


def test_dual_picker_draft_private_locks_and_cancel(client, chrome_page, tmp_path):
    page, main = chrome_page, client.hub.cwd
    git_repo(main)
    tree = tmp_path / ('linked 中文' * 9)
    git(main, 'branch', 'local')
    git(main, 'worktree', 'add', '-b', 'feature', str(tree))
    sid, other = create(client), create(client)
    level(client, other, 'worktree')
    start(page, client, sid)
    page.wait_for(OFF)
    assert not page.eval(BADGES)
    click(page, '#input')
    page.call('Input.insertText', {'text': 'Draft 保留'})
    click(page, BUTTON)
    page.wait_for(TREE)
    click(page, '.chip.worktree')
    page.wait_for("!!document.querySelector('.worktrees-menu .other-tree:disabled')")
    assert 'locked' in page.eval("document.querySelector('.worktrees-menu').textContent")
    page.call('Input.insertText', {'text': 'feature'})
    assert page.eval("!!document.querySelector('.worktrees-menu .other-tree:disabled')")
    key(page, 'Enter')
    assert page.eval('!dialog.open')
    key(page, 'Escape')
    click(page, '.chip.branch')
    page.wait_for("!!document.querySelector('#branch-list button[title=local]')")
    click(page, '#branch-list button[title=local]')
    page.wait_for("document.querySelector('.chip.branch').textContent === 'local'")
    assert not state(client, sid)['drift']
    level(client, other, 'all')
    page.eval('freehandCheckoutLock.refresh()')
    assert page.eval(BADGES) == ['chip worktree'] and page.eval(TREE)
    click(page, '.chip.branch')
    page.wait_for("!!document.querySelector('#branch-list button:enabled')")
    assert not page.eval("!!document.querySelector('.branch-after')")
    key(page, 'Escape')
    click(page, BUTTON)
    page.wait_for(ALL)
    click(page, BUTTON)
    page.wait_for(OFF)
    assert not page.eval(BADGES)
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
    page.wait_for(OFF)
    assert page.eval('view.state.cwd') == str(tree)
    assert page.eval("document.querySelector('.chip.worktree').title") == str(tree)
    assert page.eval("document.querySelector('.chip.worktree .checkout-label').scrollWidth > "
                     "document.querySelector('.chip.worktree .checkout-label').clientWidth")
    assert page.eval('input.value') == 'Draft 保留' and not page.eval(BADGES)
    assert not page.exceptions


def test_browser_downgrade_detached_failure_and_no_repo(client, chrome_page):
    page, main = chrome_page, client.hub.cwd
    sid = create(client)
    start(page, client, sid)
    page.eval('freehandPanels.refresh({pr:false})')
    assert not page.eval("document.querySelector('#checkout-bar').offsetHeight")
    git_repo(main)
    page.eval('freehandPanels.refresh({pr:false})')
    page.wait_for(OFF)
    click(page, BUTTON)
    page.wait_for(TREE)
    click(page, BUTTON)
    page.wait_for(ALL)
    git(main, 'switch', '--detach')
    page.eval("dispatchEvent(new Event('freehand-checkout-refreshed'))")
    page.wait_for("!document.querySelector('#checkout-drift').hidden")
    click(page, '#checkout-drift button:last-child')
    page.wait_for(TREE)
    click(page, BUTTON)
    page.wait_for("document.querySelector('#notice').textContent.includes('Detached HEAD supports')")
    page.wait_for(TREE)
    assert state(client, sid)['level'] == 'worktree' and not page.exceptions
    click(page, '#checkout-drift button')
    page.wait_for(OFF)


def test_switch_hg_share_and_bookmark_from_bottom_bar(mercurial, repo, chrome_page):
    from test_hgshares import share
    page = chrome_page
    target = share(mercurial, branch='task-bookmark').cwd
    hg(target, 'bookmark', 'second')
    sid = create(mercurial)
    start(page, mercurial, sid)
    page.wait_for(OFF, 35)
    page.eval("input.value = 'Keep me'")
    click(page, '.chip.worktree')
    page.wait_for("!!document.querySelector('.worktrees-menu .other-tree')", 35)
    click(page, '.worktrees-menu .other-tree')
    page.wait_for('dialog.open')
    click(page, 'dialog .ink')
    page.wait_for("document.querySelector('.chip.branch .ref-bookmark')?.textContent === 'second'", 35)
    assert page.eval('view.state.cwd') == str(target)
    assert page.eval("document.querySelector('.chip.worktree').title") == str(target)
    page.wait_for(OFF, 35)
    click(page, BUTTON)
    page.wait_for(TREE, 35)
    click(page, '.chip.branch')
    page.wait_for("!!document.querySelector('#branch-list button[title=task-bookmark]')", 35)
    click(page, '#branch-list button[title=task-bookmark]')
    page.wait_for("document.querySelector('.chip.branch .ref-bookmark')?.textContent === 'task-bookmark'", 35)
    assert page.eval('input.value') == 'Keep me' and not state(mercurial, sid)['drift']
    assert not page.exceptions


def test_pending_branch_dialog_keeps_busy_but_ignores_peer_lock(client, chrome_page):
    page = chrome_page
    git_repo(client.hub.cwd)
    sid, other = create(client), create(client)
    start(page, client, sid)
    page.wait_for(OFF)
    page.eval("freehandWorkbench.open('git')")
    page.wait_for("!!document.querySelector('.wb-tabs [data-name=Branches]')")
    click(page, '.wb-tabs [data-name=Branches]')
    create_branch = '.git-content > button[data-checkout-action]'
    page.wait_for(f"!!document.querySelector('{create_branch}')")
    click(page, create_branch)
    page.wait_for('dialog.open')
    page.eval('freehandCheckoutLock.refresh()')
    assert page.eval(f"document.querySelector('{create_branch}').disabled")
    level(client, other, 'all')
    page.eval('freehandCheckoutLock.refresh()')
    assert not page.eval("freehandCheckoutLock.reason('switch')")
    assert page.eval(f"document.querySelector('{create_branch}').disabled")
    key(page, 'Escape')
    page.wait_for('!dialog.open')
    page.wait_for(f"!document.querySelector('{create_branch}').disabled")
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
    page.set_viewport(1440, 840)
    start(page, server, ids[0])
    page.eval("document.documentElement.style.setProperty('--drawer-width', '800px')")
    page.eval("freehandLanguage('zh')")
    page.eval("freehandPanels.openPanel('git', {worktrees:true})")
    selector = f'.{vcs}-worktree .checkout-users'
    page.wait_for(f"document.querySelectorAll('{selector} a').length === 3", timeout=30)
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
