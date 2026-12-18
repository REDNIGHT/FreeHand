"""A checkout hint is a read, including while another conversation is running."""
import time
from pathlib import Path

import pytest

from fakes import call
from freehand import session, vcs
from test_web_model_worktree import (checkout_call, chrome_page as page_fixture, client as hg_client, git_repo,
                                     model as fake_model, project as git_client, repo as hg_repo)
from test_web_workbench import start
from test_workbench import create, git, post

client = hg_client
repo = hg_repo
project = git_client
model = fake_model
chrome_page = page_fixture


def open_tab(page, server, sid, tab):
    start(page, server, sid)
    page.wait_for('view.stream?.readyState === 1')
    page.eval(f"freehandWorkbench.open('git', {{tab: '{tab}'}})")
    page.wait_for(f"freehandPanels.gitTab() === '{tab}' && !!document.querySelector('.wb-tabs .on')", timeout=30)
    page.eval('''window.streamBefore = view.stream; input.value = 'unchanged draft';
        window.reads = []; window.refreshed = 0;
        window.readSnapshot = freehandPanels.read;
        freehandPanels.read = params => { reads.push(params.tab); return readSnapshot(params); };
        addEventListener('freehand-checkout-refreshed', () => refreshed++);''')


def assert_stable(page):
    assert page.eval("streamBefore === view.stream && input.value === 'unchanged draft'")
    assert not page.exceptions


@pytest.mark.parametrize('kind', ['git', 'hg'])
def test_model_create_without_switch_and_remove(request, kind, chrome_page):
    page = chrome_page
    server = request.getfixturevalue('project' if kind == 'git' else 'client')
    responses = request.getfixturevalue('model')
    source = server.hub.cwd
    if kind == 'git':
        git_repo(source)
    sid = create(server)
    c = server.hub.controller(sid)
    open_tab(page, server, sid, 'Worktrees')
    rows = f"document.querySelectorAll('.{kind}-worktree')"
    # Hold the next command until the UI sees the new sibling, not just until idle.
    responses.script[0] = [checkout_call(1, 'create', 'sibling'),
                           call('bash', 2, command='while [ ! -f release ]; do sleep 0.1; done', timeout_s=45)]
    c.send('Create a sibling and stay here')
    try:
        page.wait_for(rows + '.length === 2', timeout=35)
        assert c.busy and c.cwd == source and session.info(c.dir)['cwd'] == str(source)
        assert page.eval(rows + "[0].querySelector('button').textContent") == 'Current'
        assert 'sibling' in page.eval(rows + '[1].textContent')
        assert 'sibling' not in page.eval("document.querySelector('.chip.branch').textContent")
        target = Path(page.eval(rows + "[1].querySelector('.what span').textContent"))
    finally:
        (source / 'release').touch()
        c.worker.join(30)
    assert session.trust(target) is None
    other = create(server)
    assert post(server, 'git', other, action='worktree-remove', path=str(target), confirm=True)[0] == 200
    page.wait_for(rows + '.length === 1', timeout=30)
    assert not target.exists() and c.cwd == source
    assert_stable(page)


def test_same_cwd_bash_updates_files_and_patch_without_resetting_editor(project, model, chrome_page):
    page, root = chrome_page, project.hub.cwd
    git_repo(root)
    for i in range(50):
        (root / f'note{i:02d}').write_text('before')
    sid = create(project)
    open_tab(page, project, sid, 'Changes')
    page.eval('''window.picked = document.querySelector('.git-files [data-path=note20]');
        picked.querySelector('input').click(); picked.querySelector('button').click();
        window.editorBefore = document.querySelector('.git-content .wb-field input');
        editorBefore.value = 'half written'; editorBefore.dispatchEvent(new Event('input'));
        editorBefore.focus(); editorBefore.setSelectionRange(2, 6);
        document.querySelector('.git-files').scrollTop = 200;
        $('drawer-body').scrollTop = 100; window.beforeScroll = $('drawer-body').scrollTop;''')
    page.wait_for("!!document.querySelector('.git-patch')")
    assert 'before' in page.eval("document.querySelector('.git-patch').textContent")
    model.script[0] = [call('bash', 1, command='git switch -c other && echo after > note20 && echo new > extra')]
    c = project.hub.controller(sid)
    c.send('Switch branch in this folder')
    page.wait_for("document.querySelector('.git-branch b').textContent === 'other'", timeout=30)
    page.wait_for("document.querySelector('.git-patch').textContent.includes('after')")
    assert page.eval("document.querySelector('.chip.branch').textContent") == 'other'
    assert page.eval("picked.isConnected && picked.querySelector('input').checked && picked.classList.contains('on')")
    assert page.eval("document.activeElement === editorBefore && editorBefore.value === 'half written' && "
                     "editorBefore.selectionStart === 2 && editorBefore.selectionEnd === 6")
    assert page.eval("$('drawer-body').scrollTop === beforeScroll && !!document.querySelector('[data-path=extra]')")
    assert page.eval("document.querySelector('.git-files').scrollTop") == 200
    assert c.cwd == root and page.eval('reads.every(t => t === "Changes")')
    assert_stable(page)


def test_other_conversation_rename_while_searching_and_latest_history(project, chrome_page, tmp_path):
    root, page = project.hub.cwd, chrome_page
    git_repo(root)
    linked = tmp_path / 'linked'
    git(root, 'worktree', 'add', '-b', 'linked', str(linked))
    sid = create(project)
    session.set_trust(linked, True)
    other = project.hub.create(linked)
    open_tab(page, project, sid, 'Branches')
    page.eval('''document.querySelector('.chip.branch').click();
        window.searchBefore = document.activeElement; searchBefore.value = 'name';
        searchBefore.dispatchEvent(new Event('input'));''')
    git(linked, 'branch', '-m', 'renamed')
    other.emit({'type': 'tool_end', 'name': 'bash'})
    page.wait_for("document.querySelector('.branch-list button')?.title === 'renamed'")
    page.wait_for("document.querySelector('.git-content').textContent.includes('renamed')")
    assert page.eval("document.activeElement === searchBefore && searchBefore.value === 'name'")
    assert 'linked' not in page.eval("document.querySelector('.git-content').textContent")
    page.eval("closeMenus(); document.querySelector('[data-name=History]').click()")
    page.wait_for("!!document.querySelector('.commit-row')")
    page.eval("document.querySelector('.commit-row').click()")
    page.wait_for("document.querySelector('.git-patch').textContent.includes('initial')")
    page.eval("document.querySelector('.commit-row').focus()")
    git(root, 'commit', '--allow-empty', '-m', 'latest revision')
    other.emit({'type': 'idle'})
    page.wait_for("document.querySelector('.commit-row').textContent.includes('latest revision')")
    assert page.eval("document.querySelector('.git-patch').textContent.includes('initial')")
    assert page.eval("document.activeElement.matches('.commit-row') && "
                     "document.activeElement.textContent.includes('initial')")
    assert_stable(page)


def test_hg_other_session_bookmark_and_error_end(client, repo, chrome_page):
    page = chrome_page
    vcs.hg(repo, 'bookmark', 'old')
    sid = create(client)
    other = client.hub.controller(create(client))
    open_tab(page, client, sid, 'Branches')
    page.eval("document.querySelector('.chip.branch').click()")
    vcs.hg(repo, 'bookmark', '-m', 'old', 'fresh')
    other.emit({'type': 'turn_end', 'status': 'error'})
    page.wait_for("document.querySelector('.chip.branch').textContent === 'fresh'", timeout=30)
    assert '● fresh' in page.eval("document.querySelector('.hg-ref').textContent")
    assert 'fresh' in page.eval("document.querySelector('.branch-before').textContent")
    assert 'old' not in page.eval("document.querySelector('.hg-refs').textContent")
    assert_stable(page)


def test_bounded_debounce_final_refresh_and_late_read(project, chrome_page):
    root, page = project.hub.cwd, chrome_page
    git_repo(root)
    sid = create(project)
    open_tab(page, project, sid, 'Worktrees')
    page.eval('''window.tool = () => freehandCheckoutRefresh.live({type: 'tool_end', name: 'bash'});
        for (let i=0; i<40; i++) tool();''')
    time.sleep(.3)
    assert page.eval('reads.length') == 0
    page.wait_for('refreshed === 1')
    assert page.eval('reads.length') == 1
    page.eval('window.burst = setInterval(tool, 160)')
    page.wait_for('reads.length === 2', timeout=4)
    page.eval('''clearInterval(burst); tool();
        freehandCheckoutRefresh.live({type:'turn_end', status:'interrupted'});
        freehandCheckoutRefresh.live({type:'idle'});''')
    page.wait_for('reads.length === 3', timeout=.6)
    page.wait_for('refreshed >= 2')
    page.eval('''window.originalRead = freehandPanels.read;
        freehandPanels.read = async (params) => {
          const result = await originalRead(params);
          await new Promise(resolve => window.releaseRead = resolve);
          return result;
        };
        void freehandPanels.refresh({force:true});''')
    page.wait_for('!!window.releaseRead')
    git(root, 'switch', '-c', 'winner')
    page.eval('''freehandPanels.read = originalRead;
        dispatchEvent(new Event('freehand-checkout-invalidated'));''')
    page.wait_for("document.querySelector('.chip.branch').textContent === 'winner'")
    page.eval('releaseRead()')
    assert page.eval("document.querySelector('.git-branch b').textContent") == 'winner'
    assert 'winner' in page.eval("document.querySelector('.git-worktree').textContent")
    before = page.eval('refreshed')
    page.eval('''freehandPanels.read = async () => {throw new Error('offline')}; freehandPanels.refresh()''')
    assert page.eval('refreshed') == before
    assert page.eval("document.querySelector('.chip.branch').textContent") == 'winner'
    page.eval('freehandPanels.read = originalRead')
    page.wait_for(f'refreshed === {before + 1}')
    assert_stable(page)


def test_picker_focus_ui_create_and_deferred_refresh(project, chrome_page):
    root, page = project.hub.cwd, chrome_page
    git_repo(root)
    sid = create(project)
    open_tab(page, project, sid, 'Worktrees')
    # A delayed HTTP response must not invalidate a view already refreshed by the live notification.
    page.eval("""window.originalApi = api;
        api = async (...args) => {
            const result = await originalApi(...args);
            if (args[1]?.action === 'worktree-add') await new Promise(resolve => window.finishPost = resolve);
            return result;
        };""")
    page.eval("document.querySelector('.git-content > button:last-child').click()")
    page.wait_for('dialog.open')
    page.eval("dialog.querySelector('input').value = 'side'; dialog.querySelector('.ink').click()")
    page.wait_for("document.querySelectorAll('.git-worktree').length === 2")
    page.wait_for('!!window.finishPost')
    page.eval('api = originalApi; finishPost()')
    time.sleep(.25)
    assert page.eval('reads') == ['Worktrees']
    assert page.eval('view.session') == sid and project.hub.controller(sid).cwd == root
    git(root, 'branch', 'while-open')
    page.eval("document.querySelector('.chip.branch').click()")
    page.wait_for("!!document.querySelector('.branch-list [title=while-open]')")
    page.eval('''closeMenus(); document.querySelector('.workspace-menu').click();
        window.held = document.querySelector('.workspace-overview button');
        held.dispatchEvent(new PointerEvent('pointerdown', {bubbles:true}));
        window.done = refreshed;''')
    (root / 'a.txt').write_text('changed')
    git(root, 'switch', '-c', 'after-focus')
    page.eval("""freehandPanels.read = p => readSnapshot(p).then(s => {window.checked = true; return s;});
        dispatchEvent(new Event('focus'))""")
    page.wait_for('window.checked')
    assert page.eval('refreshed === done && held.isConnected')
    page.eval("dispatchEvent(new PointerEvent('pointerup'))")
    page.wait_for("document.querySelector('.git-action')?.title.includes('after-focus')")
    assert page.eval("document.querySelector('.git-branch b').textContent") == 'after-focus'
    assert_stable(page)


def test_stale_repository_and_session_and_replayed_tools(project, chrome_page):
    root, page = project.hub.cwd, chrome_page
    git_repo(root)
    sid, other = create(project), create(project)
    open_tab(page, project, sid, 'Branches')
    page.eval('''freehandPanels.read = async p => {
        freehandPanels.read = readSnapshot;
        return {...await readSnapshot(p), repository:'replaced', branch:'wrong'};
    }; freehandPanels.refresh()''')
    assert page.eval("document.querySelector('.chip.branch').textContent") == 'main'
    page.wait_for('refreshed === 1')
    page.eval('''freehandPanels.read = async p => {
        freehandPanels.read = readSnapshot;
        const result = await readSnapshot(p);
        await new Promise(resolve => window.finishOld = resolve);
        return {...result, branch:'late'};
    }; void freehandPanels.refresh()''')
    page.wait_for('!!window.finishOld')
    page.eval(f"openSession('{other}')")
    page.wait_for("document.querySelector('.chip.branch').checkVisibility() && refreshed === 2")
    page.eval('finishOld()')
    assert page.eval("document.querySelector('.chip.branch').textContent") == 'main'
    page.eval('''reads.length = 0;
        freehandPanels.read = p => { reads.push(p.tab); return readSnapshot(p); };
        const sendEvent = data => view.stream.onmessage({data:JSON.stringify(data)});
        sendEvent({type:'hello', state:view.state, seq:80, resumed:true});
        for (let seq=1; seq<=80; ++seq) sendEvent({type:'tool_end', name:'bash', ok:true, output:'', seq});''')
    page.wait_for('refreshed === 3')
    time.sleep(.9)
    assert page.eval('reads') == ['']
    assert page.eval('view.session') == other and not page.exceptions
