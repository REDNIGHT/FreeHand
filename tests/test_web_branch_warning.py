"""Compare the actual branch with the displayed label without changing either checkout or draft."""
import pytest

from browser_ui import click, key, review_screenshots
from freehand import conversation_branch
from freehand.vcs import hg
from test_gitflow import repo as git_repo
from test_mercurial import client as hg_client, repo as source
from test_web_e2e import chrome_page as browser
from test_web_workbench import start
from test_workbench import client as git_client, create, git
from test_workspace_context import model as responses

model = responses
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
    page.wait_for(f"{CHIP}.textContent === '{original}'", 35)
    page.eval("freehandLanguage('zh'); input.value = '保留草稿'")
    # The mainline label also changes the bar width when its separate request completes.
    page.wait_for("performance.getEntriesByType('resource').some(r => r.name.includes('picker=targets'))")
    page.eval("document.fonts.ready.then(() => true)")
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
    click(page, '#checkout-bar .branch')
    page.wait_for("!!document.querySelector('.branch-comparison .adopt-branch')")
    assert page.eval("[...document.querySelectorAll('.branch-pair .ref-name')].map(e=>e.textContent)") == [
        original, 'feature/current']
    assert page.eval("[...document.querySelectorAll('.branch-pair > button')].map(e=>e.textContent)") == ['切回', '采用']
    key(page, 'Escape')
    page.wait_for("!document.querySelector('.branches-menu')")
    if kind == 'git':
        git(root, 'switch', 'main')
    else:
        hg(root, 'branch', '--clean')
    page.eval("input.dispatchEvent(new Event('focus'))")
    page.wait_for('!' + WARNING)
    assert 'feature/current' not in page.eval(f"{CHIP}.title")
    assert page.eval('input.value') == '保留草稿' and not page.exceptions


def test_damaged_assignment_is_visible_without_replacing_it(client, chrome_page):
    git_repo(client.hub.cwd)
    sid = create(client)
    path = client.hub.controller(sid).dir / conversation_branch.FILE
    path.write_text('{')
    start(chrome_page, client, sid)
    chrome_page.wait_for(WARNING)
    assert conversation_branch.FILE in chrome_page.eval(f"{CHIP}.title")
    review_screenshots(chrome_page, 'branch-config')
    assert path.read_text() == '{'


def test_detached_warning_survives_menu_and_stale_response_ignored(client, chrome_page):
    page, root = chrome_page, client.hub.cwd
    git_repo(root)
    start(page, client, create(client))
    page.wait_for(f"{CHIP}.textContent === 'main'")
    git(root, 'switch', '--detach')
    page.eval("dispatchEvent(new Event('focus'))")
    page.wait_for(WARNING)
    assert 'Detached HEAD' in page.eval(f"{CHIP}.title")
    click(page, '#checkout-bar .branch')
    page.wait_for("!!document.querySelector('.branches-menu')")
    assert page.eval(f"{CHIP}.textContent === 'main' && {WARNING}")
    assert page.eval("!!document.querySelector('.switch-back') && !document.querySelector('.adopt-branch')")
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
    page.wait_for(f"{CHIP}.textContent === 'main' && !{WARNING}")
    page.eval('pending(); new Promise(resolve => requestAnimationFrame(() => resolve(true)))')
    assert not page.eval(WARNING) and not page.exceptions


def test_mismatch_preserves_draft_and_reopen_until_manual_choice(client, chrome_page, model):
    page, root = chrome_page, client.hub.cwd
    git_repo(root)
    sid = create(client)
    start(page, client, sid)
    page.wait_for(f"{CHIP}.textContent === 'main'")
    git(root, 'branch', 'release')
    git(root, 'branch', 'dev')
    git(root, 'switch', '-c', 'feature/current')
    page.eval("freehandLanguage('zh'); input.value = '保留这条消息'; input.dispatchEvent(new Event('input'))")
    click(page, '#send')
    page.wait_for("$('notice').textContent.includes('feature/current') && !view.sending")
    assert page.eval("input.value") == '保留这条消息' and not model.requests
    page.wait_for(WARNING)
    review_screenshots(page, 'assigned-branch-send')
    page.eval(f"openSession('{sid}')")
    page.wait_for(f"{WARNING} && {CHIP}.textContent === 'main'")
    click(page, '#checkout-bar .branch')
    page.wait_for("!!document.querySelector('.branch-comparison .adopt-branch')")
    assert page.eval("[...document.querySelectorAll('#branch-list [role=menuitem]')].map(b=>b.title).sort()") == [
        'dev', 'release']
    assert page.eval(f"{CHIP}.textContent") == 'main'
    review_screenshots(page, 'assigned-branch-menu')
    page.call('Input.insertText', {'text': 'release'})
    assert page.eval("document.querySelector('#branch-list').textContent") == 'release'
    click(page, '.adopt-branch')
    page.wait_for(f"{CHIP}.textContent === 'feature/current' && !{WARNING}")
    assert git(root, 'branch', '--show-current').strip() == 'feature/current'
    assert page.eval('input.value') == '保留这条消息' and not page.exceptions


def test_selecting_assigned_branch_restores_send_without_reassigning(client, chrome_page, model):
    root, page = client.hub.cwd, chrome_page
    git_repo(root)
    sid = create(client)
    git(root, 'switch', '-c', 'other')
    start(page, client, sid)
    page.wait_for(WARNING)
    assert page.eval(f"{CHIP}.textContent") == 'main'
    page.eval("input.value = 'my draft'; input.dispatchEvent(new Event('input'))")
    click(page, '#send')
    page.wait_for("$('notice').textContent.includes('Branch mismatch') && !view.sending")
    click(page, '#checkout-bar .branch')
    page.wait_for("!!document.querySelector('.branch-comparison .switch-back')")
    click(page, '.branch-comparison .switch-back')
    page.wait_for('!' + WARNING)
    assert git(root, 'branch', '--show-current').strip() == 'main'
    review_screenshots(page, 'branch-restored')
    assert page.eval("$('notice').hidden && input.value === 'my draft'")
    click(page, '#send')
    page.wait_for("!view.sending && !view.state.busy && !input.value")
    assert len(model.requests) == 1 and not page.exceptions


def test_switch_back_error_keeps_assignment_working_copy_and_other_choices(client, chrome_page):
    root, page = client.hub.cwd, chrome_page
    git_repo(root)
    sid = create(client)
    git(root, 'switch', '-c', 'feature/long-' + 'name' * 16)
    actual = git(root, 'branch', '--show-current').strip()
    (root / 'a.txt').write_text('different')
    git(root, 'commit', '-am', 'changed')
    git(root, 'branch', 'other')
    (root / 'a.txt').write_text('keep these edits')
    start(page, client, sid)
    page.wait_for(WARNING)
    page.set_viewport(320, 680)
    click(page, '#checkout-bar .branch')
    page.wait_for("!!document.querySelector('.branch-comparison .switch-back')")
    assert page.eval("[...document.querySelectorAll('.branch-pair button')].every(b => "
                     "b.getBoundingClientRect().right <= innerWidth)")
    review_screenshots(page, 'branch-menu-narrow')
    click(page, '.switch-back')
    page.wait_for("$('notice').textContent.includes('a.txt')")
    assert (root / 'a.txt').read_text() == 'keep these edits'
    assert git(root, 'branch', '--show-current').strip() == actual
    assert page.eval(f"{CHIP}.textContent === 'main' && {WARNING}")
    click(page, '#checkout-bar .branch')
    page.wait_for("!!document.querySelector('#branch-list [title=other]')")
    click(page, '#branch-list [title=other]')
    page.wait_for(f"{CHIP}.textContent === 'other' && !{WARNING}")
    assert git(root, 'branch', '--show-current').strip() == 'other'
    assert not page.exceptions
