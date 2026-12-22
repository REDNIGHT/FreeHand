"""A child only inherits a checkout suggestion when the person explicitly creates one."""
from browser_ui import click, key, review_screenshots, save_worktrees
from freehand import hgflow, hgshares, session
from freehand.vcs import hg
from test_gitflow import client as git_client, repo as git_repo, switch
from test_mercurial import client as hg_client, repo as hg_repo
from test_web_e2e import chrome_page as browser
from test_web_hg_draft import send
from test_web_workbench import start
from test_workbench import create, git
from test_workspace_context import model as responses

client = git_client
mercurial = hg_client
repo = hg_repo
chrome_page = browser
model = responses


def open_child(page, client, parent):
    start(page, client, parent)
    page.set_viewport(1380, 825)
    page.eval("freehandLanguage('zh'); newFromCurrent()")
    page.wait_for("!!document.querySelector('.draft-trees .draft-add:enabled')", timeout=30)
    assert not page.eval("performance.getEntriesByType('resource').some(r=>r.name.includes('child-source'))")
    click(page, '.draft-trees .draft-add')
    page.wait_for("dialog.open && document.activeElement?.name === 'directory'", timeout=30)
    return page.eval('''(() => {
      const d = document.activeElement;
      return [d.value, d.value.slice(d.selectionStart,d.selectionEnd),dialog.querySelector('[name=branch]').value];
    })()''')


def test_child_names_and_parent_commit(client, tmp_path, model, chrome_page):
    root, page = client.hub.cwd, chrome_page
    git_repo(root)
    parent = create(client)
    folder = tmp_path / 'login'
    git(root, 'worktree', 'add', '-b', 'feature/login', str(folder))
    git(root, 'branch', 'feature/login-04')
    assert switch(client, parent, root, folder, 'feature/login')[0] == 200
    (folder / 'a.txt').write_text('parent commit')
    git(folder, 'commit', '-am', 'parent')
    (folder / 'a.txt').write_text('not committed')
    assert open_child(page, client, parent) == ['login-05', '05', 'feature/login-05']
    review_screenshots(page, 'child-git')
    page.call('Input.insertText', {'text': 'ui'})
    assert page.eval("dialog.querySelector('[name=branch]').value") == 'feature/login-ui'
    page.eval("dialog.querySelector('[name=branch]').select()")
    page.call('Input.insertText', {'text': 'custom/ui'})
    page.eval("dialog.querySelector('[name=directory]').select()")
    page.call('Input.insertText', {'text': 'login-panel'})
    assert page.eval("dialog.querySelector('[name=branch]').value") == 'custom/ui'
    key(page, 'Enter')
    page.wait_for("document.querySelector('.draft-summary').title.includes('login-panel')")
    assert not git(root, 'branch', '--list', 'custom/ui') and not model.requests
    child = send(page, client)
    assert child.cwd.name == 'login-panel' and session.info(child.dir)['tree_parent'] == parent
    assert git(child.cwd, 'branch', '--show-current').strip() == 'custom/ui'
    assert (child.cwd / 'a.txt').read_text() == 'parent commit'
    assert (folder / 'a.txt').read_text() == 'not committed'


def test_child_share_inherits_revision_not_bookmark(mercurial, repo, model, chrome_page):
    page = chrome_page
    d = hgshares.bind(repo, {'vcs': 'hg', 'branch': 'login', 'mode': 'bookmark'}, prefer_name=True)
    folder = mercurial.hub.controller(d.name).cwd
    (folder / 'code').write_text('parent')
    hg(folder, 'commit', '-m', 'parent')
    assert open_child(page, mercurial, d.name) == ['login-01', '01', 'default']
    assert page.eval("!dialog.querySelector('select, input[type=checkbox]')")
    assert page.eval("$('share-branch').readOnly && $('share-bookmark').readOnly")
    assert page.eval("$('share-branch').value === 'default' && $('share-bookmark').value === '无书签'")
    review_screenshots(page, 'child-hg')
    click(page, 'dialog [name=with-bookmark]')
    assert page.eval("$('share-bookmark').value") == 'bookmark/login-01'
    click(page, 'dialog [name=without-bookmark]')
    page.eval("$('share-directory').focus()")
    key(page, 'Enter')
    page.wait_for('!dialog.open')
    assert 'default' in page.eval("document.querySelector('.draft-summary').title")
    assert not (folder.parent / 'login-01').exists() and not model.requests
    child = send(page, mercurial)
    assert child.cwd.name == 'login-01' and (child.cwd / 'code').read_text() == 'parent'
    assert not hgflow.current(child.cwd)['bookmark'] and hgflow.current(folder)['bookmark'] == 'login'


def test_child_respects_selected_start_after_cancel(client, tmp_path, model, chrome_page):
    root, page = client.hub.cwd, chrome_page
    git_repo(root)
    parent = create(client)
    other = tmp_path / 'other'
    git(root, 'worktree', 'add', '-b', 'topic', str(other))
    git(other, 'commit', '--allow-empty', '-m', 'selected start')
    save_worktrees(client)
    assert open_child(page, client, parent) == ['project-01', '01', 'project-01']
    click(page, 'dialog .btn:not(.ink)')
    page.wait_for('!dialog.open')
    click(page, '.draft-trees [data-key$="/other"]')
    click(page, '.draft-trees .draft-add')
    page.wait_for("dialog.open && dialog.innerText.includes('topic')")
    click(page, 'dialog .ink')
    child = send(page, client)
    assert git(child.cwd, 'rev-parse', 'HEAD') == git(other, 'rev-parse', 'HEAD')
    assert child.cwd.name == 'project-01' and len(model.requests) == 1
