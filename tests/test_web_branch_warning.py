"""Compare the actual branch with the displayed label without changing either checkout or draft."""
import pytest

from browser_ui import click, review_screenshots
from freehand.vcs import hg
from test_gitflow import repo as git_repo
from test_mercurial import client as hg_client, repo as source
from test_web_e2e import chrome_page as browser
from test_web_workbench import start
from test_workbench import client as git_client, create, git

chrome_page = browser
client = git_client
mercurial = hg_client
repo = source
CHIP = "document.querySelector('#checkout-bar .branch')"
WARNING = f"!!{CHIP}.querySelector('.branch-warning')"


@pytest.mark.parametrize('kind', ['git', 'hg'])
def test_external_branch_warning_and_return(request, chrome_page, kind):
    page = chrome_page
    server = request.getfixturevalue('client' if kind == 'git' else 'mercurial')
    root = server.hub.cwd
    if kind == 'git':
        git_repo(root)
    original = 'main' if kind == 'git' else 'default'
    start(page, server, create(server))
    page.wait_for(f"{CHIP}.textContent === '{original}' && !$('checkout-lock').hidden", 35)
    page.eval("freehandLanguage('zh'); input.value = '保留草稿'")
    assert not page.eval(WARNING)
    before = page.eval("$('checkout-bar').offsetWidth")
    if kind == 'git':
        git(root, 'switch', '-c', 'feature/current')
    else:
        hg(root, 'branch', 'feature/current')
    page.eval("dispatchEvent(new Event('focus'))")
    page.wait_for(WARNING)
    assert page.eval(f"{CHIP}.textContent") == original and page.eval("$('checkout-bar').offsetWidth") == before
    assert page.eval(f"{CHIP}.querySelector('.branch-warning').getBoundingClientRect().width") == 16
    title = page.eval(f"{CHIP}.title")
    assert '分支不一致' in title and 'feature/current' in title and original in title
    assert page.eval(f"{CHIP}.getAttribute('aria-label')") == title
    review_screenshots(page, 'branch-warning-' + kind)
    if kind == 'git':
        git(root, 'switch', 'main')
    else:
        hg(root, 'branch', '--clean')
    page.eval("input.dispatchEvent(new Event('focus'))")
    page.wait_for('!' + WARNING)
    assert 'feature/current' not in page.eval(f"{CHIP}.title")
    assert page.eval('input.value') == '保留草稿' and not page.exceptions


def test_detached_warning_is_cleared_by_menu_and_stale_response_ignored(client, chrome_page):
    page, root = chrome_page, client.hub.cwd
    git_repo(root)
    start(page, client, create(client))
    page.wait_for(f"{CHIP}.textContent === 'main' && !$('checkout-lock').hidden")
    git(root, 'switch', '--detach')
    page.eval("dispatchEvent(new Event('focus'))")
    page.wait_for(WARNING)
    assert 'Detached HEAD' in page.eval(f"{CHIP}.title")
    click(page, '#checkout-bar .branch')
    page.wait_for(f"{CHIP}.textContent === 'Detached HEAD' && !{WARNING}")
    git(root, 'switch', '-c', 'delayed')
    page.eval('''closeMenus(); window.read = api; window.pending = null;
        api = async (url, ...args) => {
          const data = await read(url, ...args);
          if (url.includes('picker=current')) await new Promise(done => window.pending = done);
          return data;
        }; dispatchEvent(new Event('focus'))''')
    page.wait_for("!!window.pending")
    git(root, 'switch', 'main')
    page.eval('freehandPanels.refresh({pr:false})')
    page.wait_for(f"{CHIP}.textContent === 'main'")
    page.eval('pending(); new Promise(resolve => requestAnimationFrame(() => resolve(true)))')
    assert not page.eval(WARNING) and not page.exceptions
