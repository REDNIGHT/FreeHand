"""The desktop/web Mercurial panel, in an isolated Chromium profile."""
from test_mercurial import client as hg_client, repo as hg_repo
from test_web_e2e import chrome_page as page_fixture
from test_web_workbench import start
from test_workbench import create

client = hg_client
repo = hg_repo
chrome_page = page_fixture


def test_hg_composer_and_panel(client, repo, chrome_page):
    (repo / 'code').write_text('edited\n')
    page = chrome_page
    start(page, client, create(client))
    page.wait_for("document.querySelector('.chip.branch')?.textContent.includes('Hg · default')")
    page.eval("document.querySelector('.chip.branch').click()")
    page.wait_for("document.querySelector('.pop')?.textContent.includes('Hg')")
    page.eval("[...document.querySelectorAll('.pop button')].find(b=>b.textContent.includes('Hg')).click()")
    page.wait_for("document.querySelector('.git-files .file-name')?.textContent.includes('code')")
    assert page.eval("document.querySelector('[data-panel=git]').textContent") == 'Hg'
    page.eval("document.querySelector('.git-files .file-name').click()")
    page.wait_for("document.querySelector('.git-patch').textContent.includes('edited')")
    page.eval("document.querySelector('[data-name=History]').click()")
    page.wait_for("document.querySelector('.commit-row')?.textContent.includes('initial')")
    assert not page.eval("document.querySelector('.git-content').textContent.includes('Stage')")
    page.eval("document.querySelector('[data-name=Graph]').click()")
    page.wait_for("document.querySelector('.vcs-graph')?.textContent.includes('initial')")
    page.eval("document.querySelector('[data-name=Overview]').click()")
    page.wait_for("document.querySelector('.git-content').textContent.includes('Integrated')")
    page.eval("document.querySelector('.chip.branch').click()")
    page.eval("[...document.querySelectorAll('.pop button')].find(b=>b.textContent.includes('Remote sync')).click()")
    page.wait_for("document.querySelector('.git-content')?.textContent.includes('Add path')", timeout=30)
    assert not page.exceptions


def test_share_menu_binds_isolated_conversation(client, repo, chrome_page):
    import json
    page = chrome_page
    start(page, client, create(client))
    page.eval(f'openFolder({json.dumps(str(repo))})')
    page.wait_for("!view.session && freehandPanels.summary()?.vcs === 'hg'", timeout=30)
    page.eval("document.querySelector('.chip.branch').click()")
    page.eval("[...document.querySelectorAll('.pop button')].find(b=>b.textContent.includes('Hg Share')).click()")
    page.wait_for("document.querySelector('dialog[open] form input')?.value.length === 40")
    page.eval("document.querySelector('dialog[open] form').requestSubmit()")
    page.wait_for("document.querySelectorAll('dialog[open] .choices button').length === 3")
    page.eval("document.querySelectorAll('dialog[open] .choices button')[1].click()")
    page.wait_for("view.nextWorktree?.mode === 'folder'")
    assert page.eval('ensureSession()')
    sid = page.eval('view.session')
    folder = client.hub.controller(sid).cwd
    assert folder != repo and (folder / '.hg/sharedpath').exists()
    page.eval("freehandWorkbench.open('git')")
    page.eval("document.querySelector('[data-name=Worktrees]').click()")
    page.wait_for("document.querySelector('.git-content').textContent.includes('Hg Share')")
    assert str(repo) in page.eval("document.querySelector('.git-content').textContent")


def test_manage_and_switch_share(client, repo, chrome_page):
    import json
    from test_hgshares import share
    sid = create(client)
    folder = share(client, branch='review').cwd
    page = chrome_page
    start(page, client, sid)
    page.eval("freehandWorkbench.open('git')")
    for name, label in [('Branches', 'default'), ('Shelves', 'No shelves'), ('Remotes', 'Add path')]:
        page.eval(f"document.querySelector('[data-name={name}]').click()")
        page.wait_for(f"document.querySelector('.git-content').textContent.includes('{label}')", timeout=30)
    page.eval("input.value = 'Keep this draft'")
    page.eval("freehandPanels.refresh({pr:false})")
    page.eval("document.querySelector('.chip.branch').click()")
    page.eval("[...document.querySelectorAll('.pop button')].find(b=>b.textContent.includes('Share ·')).click()")
    page.wait_for('dialog.open')
    assert str(folder) in page.eval('dialog.textContent')
    page.eval("dialog.querySelector('.ink').click()")
    page.wait_for(f'view.state.cwd === {json.dumps(str(folder))}', timeout=30)
    assert page.eval('view.session') == sid and page.eval('input.value') == 'Keep this draft'
    assert not page.exceptions
