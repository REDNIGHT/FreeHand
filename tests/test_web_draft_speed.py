"""The composer can be used while the sidebar and worktree statistics are still loading."""
import json

from browser_ui import click, review_screenshots, save_worktrees
from freehand import session, workbench
from test_gitflow import client as project, repo
from test_web_e2e import chrome_page as browser
from test_web_workbench import start
from test_workbench import create, git
from test_workspace_context import model as responses

client = project
chrome_page = browser
model = responses


def test_known_folder_can_send_before_overview_and_activity(client, chrome_page, tmp_path, model):
    page = chrome_page
    folder = tmp_path / 'example'
    folder.mkdir()
    repo(folder)
    git(folder, 'worktree', 'add', '-b', 'review', str(tmp_path / 'review'))
    client.hub.list_project(folder, True)
    session.set_trust(folder, True)
    save_worktrees(client, folder)
    start(page, client, create(client))
    page.set_viewport(1380, 825)
    page.wait_for("view.overview.projects.some(p=>p.name==='example')")
    page.eval('''window.originalFetch = window.fetch;
      window.fetch = async (...args) => {
        const u = new URL(args[0], location.href);
        if (u.pathname === '/api/state' && u.searchParams.get('cwd')?.endsWith('/example') && !window.showSidebar)
          await new Promise(resolve => window.showSidebar = resolve);
        return originalFetch(...args);
      }; freehandLanguage('zh')''')
    page.eval(f'void openFolder({json.dumps(str(folder))})')
    page.wait_for("!!window.showSidebar && !!document.querySelector('.draft-branches')")
    click(page, '.draft-branches [title=review]')
    page.eval("setInput('请检查当前工作目录'); grow()")
    assert page.eval("document.querySelector('.draft-trees [aria-pressed=true]').title.endsWith('/review')")
    review_screenshots(page, 'draft-before-sidebar')
    click(page, '#send')
    page.wait_for('!!view.session && !view.sending && !view.state.busy', timeout=30)
    sid = page.eval('view.session')
    assert client.hub.controller(sid).cwd == tmp_path / 'review'
    page.eval('showSidebar(); window.fetch = originalFetch')
    assert not page.eval("performance.getEntriesByType('resource').some(r=>r.name.includes('picker=draft-activity'))")
    assert page.eval('view.session') == sid and page.eval("$('checkout-draft').hidden")
    assert len(model.requests) == 1 and not page.exceptions


def test_activity_updates_only_tree_rows(client, chrome_page, tmp_path):
    page, folder = chrome_page, client.hub.cwd
    repo(folder)
    git(folder, 'worktree', 'add', '-b', 'feature', str(tmp_path / 'feature'))
    save_worktrees(client)
    start(page, client, create(client))
    page.eval('''const originalFetch = window.fetch;
      window.fetch = async (...args) => {
        if (String(args[0]).endsWith('/worktree-snapshot') && args[1]?.method === 'POST')
          await new Promise(r=>window.showUsers=r);
        return originalFetch(...args);
      }; freehandLanguage('zh')''')
    page.eval(f'void openFolder({json.dumps(str(folder))})')
    page.wait_for("!!document.querySelector('.draft-trees .tree-refresh')")
    click(page, '.draft-trees .tree-refresh')
    page.wait_for('!!window.showUsers')
    click(page, '.draft-branches [title=feature]')
    click(page, '.draft-branches input')
    page.call('Input.insertText', {'text': 'feat'})
    page.eval('showUsers()')
    page.wait_for("document.querySelector('.draft-trees').textContent.includes('1 对话')")
    assert page.eval("document.activeElement.matches('.draft-branches input') && document.activeElement.value==='feat'")
    assert page.eval("document.querySelector('.draft-trees [aria-pressed=true]').title.endsWith('/feature')")
    review_screenshots(page, 'draft-after-activity')
    assert not page.exceptions


def test_first_send_preserves_pending_setup_scripts(client, chrome_page, model):
    page, folder = chrome_page, client.hub.cwd
    repo(folder)
    git(folder, 'branch', 'new-location')
    workbench.save_scripts(str(folder), [{'name': 'Setup', 'command': 'echo setup', 'setup': True}])
    start(page, client, create(client))
    page.eval('''const originalFetch = window.fetch;
      window.fetch = async (...args) => {
        const u = new URL(args[0], location.href);
        if (u.pathname.endsWith('/scripts') && u.searchParams.has('folder')) {
          await new Promise(resolve => window.finishScripts = resolve);
        }
        return originalFetch(...args);
      }; window.calls = [];
      freehandPanels.terminal.start = (command, label) => calls.push([command, label, view.session]);''')
    page.eval(f'void openFolder({json.dumps(str(folder))})')
    page.wait_for("!!window.finishScripts && !!document.querySelector('.draft-branches [title=new-location]')")
    click(page, '.draft-branches [title=new-location]')
    click(page, 'dialog .choices button')
    page.eval("setInput('New worktree'); grow()")
    click(page, '#send')
    page.wait_for('!!view.session && !view.sending && !view.state.busy', timeout=30)
    assert page.eval('calls.length') == 0
    sid = page.eval('view.session')
    assert client.hub.controller(sid).cwd != folder
    page.eval('finishScripts()')
    page.wait_for('calls.length === 1')
    assert page.eval('calls') == [['echo setup', 'Setup', sid]]
    assert len(model.requests) == 1 and not page.exceptions


def test_occupancy_does_not_replace_a_pressed_tree(client, chrome_page, tmp_path):
    page, folder = chrome_page, client.hub.cwd
    repo(folder)
    git(folder, 'worktree', 'add', '-b', 'topic', str(tmp_path / 'topic'))
    save_worktrees(client)
    start(page, client, create(client))
    page.eval('''const originalFetch = window.fetch;
      window.fetch = async (...args) => {
        if (String(args[0]).endsWith('/worktree-snapshot') && args[1]?.method === 'POST')
          await new Promise(r=>window.showUsers=r);
        return originalFetch(...args);
      }''')
    page.eval(f'void openFolder({json.dumps(str(folder))})')
    page.wait_for("!!document.querySelector('.draft-trees .tree-refresh')")
    click(page, '.draft-trees .tree-refresh')
    page.wait_for('!!window.showUsers')
    point = page.eval('''(() => {
      const row = document.querySelector('.draft-trees [title$="/topic"]');
      const rect = row.getBoundingClientRect();
      return {x: rect.x + rect.width / 2, y: rect.y + rect.height / 2, button:'left', clickCount:1};
    })()''')
    page.call('Input.dispatchMouseEvent', {'type': 'mousePressed', **point})
    page.eval('showUsers()')
    page.wait_for("!document.querySelector('.draft-trees .tree-refresh').disabled")
    page.call('Input.dispatchMouseEvent', {'type': 'mouseReleased', **point})
    page.wait_for("document.querySelector('.draft-trees').textContent.includes('1 chats')")
    page.wait_for("document.querySelector('.draft-trees [aria-pressed=true]').title.endsWith('/topic')")
    assert not page.exceptions


def test_tree_does_not_render_old_rows_while_overview_is_pending(client, chrome_page):
    from test_no_project import record
    page = chrome_page
    repo(client.hub.cwd)
    sid = create(client)
    record(client.hub.controller(sid).dir, 'Tree row')
    start(page, client, sid)
    page.eval('view.tree = true; loadOverview()')
    page.wait_for("!!document.querySelector('.tree-row.current')")
    page.eval('''window.previous = document.querySelector('.tree-row.current');
      const originalFetch = window.fetch;
      window.fetch = async (...args) => {
        if (String(args[0]).startsWith('/api/state?') && !window.resumeOverview)
          await new Promise(resolve => window.resumeOverview = resolve);
        return originalFetch(...args);
      }; void openFolder(view.cwd)''')
    page.wait_for("!!window.resumeOverview && !!document.querySelector('.draft-branches .draft-option')")
    assert page.eval("previous.isConnected && !previous.matches('.current,[aria-current]')")
    assert page.eval("previous.closest('.proj').classList.contains('here')")
    page.eval('resumeOverview()')
    page.wait_for('!previous.isConnected')
    assert not page.exceptions
