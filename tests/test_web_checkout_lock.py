"""The real UI is the only unlock surface. Chrome and the repositories use disposable directories."""
from browser_ui import click, key
from freehand.vcs import hg
from test_checkout_lock import state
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
ON = "document.querySelector('#checkout-lock[aria-pressed=true]') !== null"
OFF = "document.querySelector('#checkout-lock[aria-pressed=false]:not([hidden])') !== null"


def test_checkout_keyboard_drift_settings_and_occupancy(client, chrome_page):
    page, root = chrome_page, client.hub.cwd
    git_repo(root)
    sid = create(client)
    start(page, client, sid)
    page.wait_for(OFF)
    page.wait_for("!!document.querySelector('#composer .branch:not([hidden]) + #checkout-lock svg')")
    page.eval("window.invalidations = 0; addEventListener('freehand-checkout-invalidated', () => invalidations++)")
    page.eval("document.querySelector('#checkout-lock').focus()")
    key(page, 'Enter')
    page.wait_for(ON)
    assert state(client, sid)['target']['branch'] == 'main'
    page.eval("freehandPanels.openPanel('git', {worktrees:true})")
    page.wait_for("!!document.querySelector('.git-worktree .checkout-users .held')")
    assert page.eval("document.querySelector('.checkout-users .held').title").endswith(sid)
    git(root, 'switch', '-c', 'outside')
    page.eval("dispatchEvent(new Event('freehand-checkout-refreshed'))")
    page.wait_for("!document.querySelector('#checkout-drift').hidden")
    text = page.eval("document.querySelector('#checkout-drift').textContent")
    assert 'outside' in text and 'main' in text and page.eval('invalidations') == 1
    click(page, '#checkout-drift button:last-child')
    page.wait_for("document.querySelector('#checkout-drift').hidden")
    assert state(client, sid)['target']['branch'] == 'outside'
    click(page, BUTTON)
    page.wait_for(OFF)
    page.eval("freehandWorkbench.open('appearance')")
    page.wait_for("!!document.querySelector('#checkout-auto:enabled')")
    click(page, '#checkout-auto')
    page.wait_for("!!document.querySelector('#checkout-auto:checked:enabled')")
    assert client.request('/api/checkout-lock')[1]['auto']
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
    page.wait_for("!!document.querySelector('#checkout-lock[aria-pressed=false]')", 35)
    assert page.eval("document.querySelector('#checkout-lock').hidden")
    page.eval('showBranch()')
    page.wait_for(OFF, 35)
    assert page.eval("document.querySelector('#composer .branch').textContent.includes('active')")
    page.eval("freehandLanguage('zh')")
    click(page, BUTTON)
    page.wait_for(ON, 35)
    assert '解锁' in page.eval("document.querySelector('#checkout-lock').getAttribute('aria-label')")
    page.eval("freehandPanels.openPanel('git', {worktrees:true})")
    page.wait_for("!!document.querySelector('.hg-worktree .checkout-users .held')", 35)
    hg(repo, 'bookmark', '--inactive')
    page.eval("dispatchEvent(new Event('focus'))")
    page.wait_for("!document.querySelector('#checkout-drift').hidden", 35)
    assert 'active' in page.eval("document.querySelector('#checkout-drift').textContent")
    click(page, BUTTON)
    page.wait_for(OFF, 35)
    assert not state(mercurial, sid)['target'] and not page.exceptions
