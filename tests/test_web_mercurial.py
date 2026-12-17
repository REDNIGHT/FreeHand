"""The desktop/web Mercurial panel, in an isolated Chromium profile."""
from test_mercurial import client as hg_client, repo as hg_repo
from test_web_e2e import chrome_page as page_fixture
from test_web_workbench import start
from test_workbench import create

from freehand.vcs import hg

client = hg_client
repo = hg_repo
chrome_page = page_fixture


def test_hg_composer_and_panel(client, repo, chrome_page):
    (repo / 'code').write_text('edited\n')
    page = chrome_page
    start(page, client, create(client))
    page.wait_for("document.querySelector('.chip.branch')?.textContent.trim() === 'default'")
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
    assert page.eval("[...document.querySelectorAll('.hg-tabs button')].map(b => b.dataset.name)") == [
        'Changes', 'History', 'Branches', 'Remotes', 'Worktrees']
    assert page.eval("document.querySelector('.hg-revision').title") == str(repo)
    assert page.eval("document.querySelector('.hg-revision b').textContent") == 'default'
    assert page.eval("document.querySelector('.hg-revision .git-sync').textContent").startswith('0:')
    assert page.eval("document.querySelector('.hg-tabs').previousElementSibling.matches('.hg-revision')")
    assert not page.eval("!!document.querySelector('.workbench .git-options, .hg-revision button')")
    page.eval("document.querySelector('[data-name=Remotes]').click()")
    page.wait_for("document.querySelector('.git-content')?.textContent.includes('Add path')", timeout=30)
    assert not page.exceptions


def test_native_hg_conflict_has_no_review_controls(client, repo, chrome_page):
    (repo / 'code').write_text('incoming\n')
    hg(repo, 'commit', '-m', 'side')
    hg(repo, 'update', '-r', '0')
    (repo / 'code').write_text('local\n')
    hg(repo, 'commit', '-m', 'local')
    hg(repo, 'merge', '-r', '1', '--tool', 'internal:merge', allowed=(1,))
    page = chrome_page
    start(page, client, create(client))
    page.eval("freehandWorkbench.open('git')")
    page.wait_for("!!document.querySelector('.git-files .file-name')")
    assert not page.eval("document.querySelector('.git-content').textContent.includes('Review conflicts')")
    assert not page.eval("!!document.querySelector('.git-options, .vcs-conflict')")
    page.eval("document.querySelector('[data-name=Branches]').click()")
    page.wait_for("!!document.querySelector('.hg-create-refs')")
    page.eval("document.querySelector('.hg-create-refs button').click()")
    page.wait_for("document.querySelector('#toasts').innerText.includes('Finish the merge first')")
    assert not page.eval('dialog.open')
    assert 'U code' in hg(repo, 'resolve', '--list')
    assert not page.exceptions


def test_share_menu_binds_isolated_conversation(client, repo, chrome_page):
    import json
    page = chrome_page
    start(page, client, create(client))
    page.eval(f'openFolder({json.dumps(str(repo))})')
    page.wait_for("!view.session && freehandPanels.summary()?.vcs === 'hg'", timeout=30)
    page.eval("document.querySelector('.chip.branch').click()")
    page.eval("[...document.querySelectorAll('.pop button')].find(b=>b.textContent.includes('Hg Share')).click()")
    page.wait_for("!!document.querySelector('dialog[open] .hg-share-form')")
    assert 'Created when the conversation starts' in page.eval('dialog.innerText')
    page.eval("dialog.querySelector('select').value='folder';dialog.querySelector('select').onchange()")
    assert page.eval("dialog.querySelector('[name=name]').disabled")
    page.eval("dialog.querySelector('.ink').click()")
    page.wait_for("view.nextWorktree?.mode === 'folder'")
    assert page.eval('ensureSession()')
    sid = page.eval('view.session')
    folder = client.hub.controller(sid).cwd
    assert folder != repo and (folder / '.hg/sharedpath').exists()
    page.eval("freehandWorkbench.open('git')")
    page.eval("document.querySelector('[data-name=Worktrees]').click()")
    page.wait_for("document.querySelector('.git-content').textContent.includes('Hg Share')")
    assert str(repo) in page.eval("document.querySelector('.git-content').textContent")


def test_hg_branch_menu_switches_bookmark_in_place(client, repo, chrome_page):
    hg(repo, 'bookmark', 'first')
    hg(repo, 'bookmark', 'second')
    sid = create(client)
    page = chrome_page
    start(page, client, sid)
    page.wait_for("document.querySelector('.chip.branch')?.textContent.trim() === 'second'")
    page.eval("document.querySelector('.chip.branch').click()")
    page.wait_for("!!document.querySelector('#branch-list button[title=first]')")
    page.eval("document.querySelector('#branch-list button[title=first]').click()")
    page.wait_for("document.querySelector('.chip.branch')?.textContent.trim() === 'first'")
    assert page.eval('view.session') == sid and page.eval('view.state.cwd') == str(repo)
    page.eval("freehandWorkbench.open('git')")
    page.eval("document.querySelector('[data-name=Branches]').click()")
    page.wait_for("document.querySelector('.vcs-pane')?.textContent.includes('default')", timeout=30)
    assert page.eval("""(() => {
        const pane = document.querySelector('.vcs-pane');
        const lines = [...pane.querySelectorAll('.hg-ref')];
        const actions = pane.lastElementChild;
        return !pane.querySelector('.card') && lines.length === 3 &&
            lines.every(r => r.querySelector('code').title.includes('0:') && !r.innerText.includes('0:') &&
                getComputedStyle(r).flexWrap === 'nowrap' && r.scrollWidth <= r.clientWidth) &&
            actions.getBoundingClientRect().top >= lines[2].getBoundingClientRect().bottom &&
            [...actions.querySelectorAll('button')].map(b => b.textContent);
    })()""") == ['Create & switch branch…', 'Create & switch bookmark…']
    assert page.eval("""[...document.querySelectorAll('.hg-ref')].map(r =>
        [...r.querySelectorAll('button')].map(b => b.innerText))""") == [
            ['Rename…', 'Deactivate'], ['Switch', 'Rename…', 'Delete…'], ['Close']]
    page.eval("document.querySelector('.hg-create-refs button:last-child').click()")
    page.eval("dialog.querySelector('input').value = 'my/bookmark'; dialog.querySelector('.ink').click()")
    page.wait_for("document.querySelector('.chip.branch')?.textContent.trim() === 'my/bookmark'", timeout=30)
    assert 'my/bookmark' in hg(repo, 'bookmarks')
    assert not page.exceptions


def test_manage_and_switch_share(client, repo, chrome_page):
    import json
    from test_hgshares import share
    sid = create(client)
    bookmark = 'review-' + 'longname' * 5
    folder = share(client, branch=bookmark).cwd
    page = chrome_page
    start(page, client, sid)
    page.eval("freehandWorkbench.open('git')")
    for name, label in [('Branches', 'default'), ('Remotes', 'Add path')]:
        page.eval(f"document.querySelector('[data-name={name}]').click()")
        page.wait_for(f"document.querySelector('.git-content').textContent.includes('{label}')", timeout=30)
    page.eval("input.value = 'Keep this draft'")
    page.eval("freehandPanels.refresh({pr:false})")
    page.eval("document.querySelector('.chip.branch').click()")
    assert page.eval("document.querySelector('.hg-location').title") == str(repo)
    assert not page.eval("document.querySelector('.pop').textContent.includes('Share')")
    page.eval("document.querySelector('.chip.branch').click()")
    page.eval("document.querySelector('.workbench').style.width = '300px'")
    assert page.eval("""(() => {
        const tabs = document.querySelector('.wb-tabs');
        return tabs.scrollWidth <= tabs.clientWidth;
    })()""")
    page.eval("document.querySelector('[data-name=Worktrees]').click()")
    assert page.eval("""[...document.querySelectorAll('.hg-worktree')].map(r =>
        [...r.querySelectorAll('button')].map(b => b.textContent))""") == [
            ['Current', 'Open project'], ['Switch', 'Open project', 'Remove']]
    assert page.eval("""[...document.querySelectorAll('.hg-worktree')].every(r => {
        const mid = e => e.offsetTop + e.offsetHeight / 2;
        return r.scrollWidth <= r.clientWidth && [...r.children].every(e => Math.abs(mid(e)-mid(r.firstChild)) < 2);
    })""")
    assert page.eval("document.querySelector('.hg-worktree + .hg-worktree .what span').innerText") == str(folder)
    for width in (300, 420, 520):
        page.eval(f"document.querySelector('.workbench').style.width = '{width}px'")
        assert page.eval("document.querySelector('.hg-open .i').getBoundingClientRect().width > 0") == (width == 300)
        assert page.eval("document.querySelector('.hg-open span').offsetWidth > 0") == (width > 300)
        assert page.eval("""[...document.querySelectorAll('.hg-worktree .what > *')].every(e =>
            e.clientWidth > 0 && e.scrollWidth <= e.clientWidth && e.scrollHeight <= e.clientHeight)""")
    page.eval("document.querySelector('.hg-worktree + .hg-worktree .btn').click()")
    page.wait_for('dialog.open')
    assert str(folder) in page.eval('dialog.textContent')
    page.eval("dialog.querySelector('.ink').click()")
    page.wait_for(f'view.state.cwd === {json.dumps(str(folder))}', timeout=30)
    page.wait_for("document.querySelector('.hg-worktree + .hg-worktree .btn')?.disabled", timeout=30)
    page.wait_for(f"document.querySelector('.chip.branch').textContent.includes('{bookmark} · worktree')")
    assert page.eval("document.querySelector('[data-name=Worktrees]').classList.contains('on')")
    page.eval("document.querySelector('.chip.branch').click()")
    assert page.eval("document.querySelector('.hg-location').title") == str(folder)
    assert page.eval("""[...document.querySelectorAll('.hg-revision, .hg-location')].every(e =>
        e.scrollWidth <= e.clientWidth && e.scrollHeight <= e.clientHeight)""")
    assert page.eval('view.session') == sid and page.eval('input.value') == 'Keep this draft'
    assert not page.exceptions


def test_native_shares_in_worktree_list(client, repo, tmp_path, chrome_page):
    from freehand import session
    a, b = tmp_path / 'external-a', tmp_path / 'external-b'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(a))
    hg(repo, '--config', 'extensions.share=', 'share', '--relative', str(repo), str(b))
    session.set_trust(a, True)
    page = chrome_page
    start(page, client, create(client))
    page.eval("freehandWorkbench.open('git')")
    page.eval("document.querySelector('[data-name=Worktrees]').click()")
    rows = "[...document.querySelectorAll('.hg-worktree')]"
    assert page.eval(rows + '.length') == 1
    page.eval("document.querySelector('.hg-discover').click()")
    page.wait_for(rows + '.length === 3', timeout=30)
    assert page.eval(rows + '.map(r => r.querySelector(".what span").textContent)') == list(map(str, (repo, a, b)))
    assert page.eval(rows + '.slice(1).map(r => r.querySelector(".what b").innerText)') == [a.name, b.name]
    assert page.eval(rows + '.map(r => [...r.querySelectorAll(".btn")].map(b => b.textContent))') == [
        ['Current', 'Open project'], ['Switch', 'Open project', 'Remove'], ['Switch', 'Open project', 'Remove']]
    page.eval(rows + '[1].querySelector("button").click()')
    page.wait_for('dialog.open')
    assert str(a) in page.eval('dialog.textContent')
    page.eval("dialog.querySelector('.ink').click()")
    page.wait_for("view.state.cwd.endsWith('/external-a')", timeout=30)
    page.wait_for(rows + '.length === 3', timeout=30)
    assert session.trust(b) is None
    page.eval(rows + '[2].querySelector("button").click()')
    page.wait_for("dialog.open && dialog.textContent.includes('Trust this Hg Share?')")
    assert str(b) in page.eval('dialog.textContent')
    page.eval("dialog.querySelector('.ink').click()")
    page.wait_for("dialog.open && dialog.textContent.includes('Switch worktree?')")
    page.eval("dialog.querySelector('.ink').click()")
    page.wait_for("view.state.cwd.endsWith('/external-b')", timeout=30)
    page.wait_for(rows + '.length === 3', timeout=30)
    assert session.trust(b) is True
    assert set(page.eval(rows + '.map(r => r.querySelector(".what b").innerText.split(" · ")[0])')) == {
        repo.name, a.name, b.name}
    assert not page.exceptions


def test_new_conversation_selects_sibling_without_registry(client, repo, tmp_path, chrome_page):
    import json
    from freehand import hgshares, session
    target = tmp_path / 'sibling-share'
    hg(repo, '--config', 'extensions.share=', 'share', '--relative', str(repo), str(target))
    session.set_trust(target, True)
    page = chrome_page
    start(page, client, create(client))
    page.eval("freehandWorkbench.open('git')")
    page.eval("document.querySelector('[data-name=Worktrees]').click()")
    page.eval("document.querySelector('.hg-discover').click()")
    page.wait_for("document.querySelectorAll('.hg-worktree').length === 2", timeout=30)
    page.eval(f'openFolder({json.dumps(str(repo))})')
    page.wait_for("!view.session && freehandPanels.summary()?.vcs === 'hg'", timeout=30)
    page.eval("document.querySelector('.chip.branch').click()")
    page.eval("[...document.querySelectorAll('.pop button')].find(b=>b.textContent.includes('sibling-share')).click()")
    page.wait_for('view.nextWorktree?.path?.endsWith("/sibling-share")')
    assert page.eval('ensureSession()')
    assert client.hub.controller(page.eval('view.session')).cwd == target
    assert not hgshares.registry(repo).exists()
    assert not page.exceptions


def test_find_shares_refreshes_open_panel_without_registration(client, repo, tmp_path, chrome_page):
    from freehand import hgshares, session
    page = chrome_page
    start(page, client, create(client))
    page.eval("freehandWorkbench.open('git')")
    page.eval("document.querySelector('[data-name=Worktrees]').click()")
    rows = "[...document.querySelectorAll('.hg-worktree')]"
    assert page.eval(rows + '.length') == 1
    buttons = "[...document.querySelectorAll('.git-content > :last-child > button')].map(b => b.textContent)"
    assert page.eval(buttons) == ['Collect worktrees', 'New Hg Share…']
    scan = "document.querySelector('.hg-discover').click()"
    page.eval(scan)
    page.wait_for("document.querySelector('.hg-scan-result')?.textContent.includes('No other Hg Shares')", timeout=30)
    assert str(tmp_path) in page.eval("document.querySelector('.hg-scan-result').textContent")
    group = tmp_path / 'my tasks'
    group.mkdir()
    a, b = tmp_path / 'new-neighbour', group / 'new-nested'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(a))
    hg(repo, '--config', 'extensions.share=', 'share', '--relative', str(repo), str(b))
    page.eval(scan)
    page.wait_for(rows + '.length === 3', timeout=30)
    assert set(page.eval(rows + '.map(r => r.querySelector(".what span").textContent)')) == set(map(str, (repo, a, b)))
    assert '2' in page.eval("document.querySelector('.hg-scan-result').textContent")
    assert page.eval(buttons) == ['Collect worktrees', 'New Hg Share…']
    assert not hgshares.registry(repo).exists() and session.trust(b) is None
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(tmp_path / 'later'))
    page.eval("freehandWorkbench.open('git')")
    page.eval("document.querySelector('[data-name=Worktrees]').click()")
    assert page.eval(rows + '.length') == 3
    page.eval(rows + '[1].querySelector("button").click()')
    page.wait_for("dialog.open && dialog.textContent.includes('Trust this Hg Share?')")
    assert not page.exceptions


def test_remove_discovered_share_from_list(client, repo, tmp_path, chrome_page):
    from freehand import session
    target = tmp_path / 'external'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(target))
    page = chrome_page
    start(page, client, create(client))
    page.eval("freehandWorkbench.open('git')")
    page.eval("document.querySelector('[data-name=Worktrees]').click()")
    scan = "document.querySelector('.hg-discover').click()"
    count = "document.querySelectorAll('.hg-worktree').length"
    page.eval(scan)
    page.wait_for(count + ' === 2', timeout=30)
    assert not page.eval("!!document.querySelector('.hg-worktree [aria-haspopup=menu]')")
    assert page.eval("document.querySelector('.hg-open + .hg-remove').innerText") == 'Remove'
    page.eval("document.querySelector('.hg-open + .hg-remove').click()")
    page.wait_for('dialog.open')
    assert str(target) in page.eval('dialog.textContent') and 'Keep all files' in page.eval('dialog.textContent')
    assert page.eval("dialog.querySelector('input[type=checkbox]').disabled")
    page.eval("dialog.querySelector('.ink').click()")
    page.wait_for(count + ' === 1', timeout=30)
    assert session.trust(target) is None and (target / 'code').is_file()
    page.eval(scan)
    page.wait_for(count + ' === 2', timeout=30)
    assert not page.exceptions


def test_remove_managed_worktree_requires_explicit_delete(client, repo, chrome_page):
    from pathlib import Path
    from test_workbench import post
    sid = create(client)
    status, result = post(client, 'git', sid, action='worktree-add', mode='folder', base='0')
    assert status == 200
    folder = Path(result['share'])
    page = chrome_page
    start(page, client, sid)
    page.eval("freehandWorkbench.open('git')")
    page.eval("document.querySelector('[data-name=Worktrees]').click()")
    count = "document.querySelectorAll('.hg-worktree').length"
    checkbox = "dialog.querySelector('input[type=checkbox]')"
    for delete in (False, True):
        page.wait_for(count + ' === 2', timeout=30)
        page.eval("document.querySelector('.hg-remove').click()")
        page.wait_for('dialog.open')
        assert 'Delete worktree' in page.eval('dialog.textContent')
        assert not page.eval(checkbox + '.checked') and not page.eval(checkbox + '.disabled')
        if delete:
            page.eval(checkbox + '.click()')
        page.eval("dialog.querySelector('.danger').click()")
        page.wait_for(count + ' === 1', timeout=30)
        if not delete:
            assert (folder / 'code').is_file()
            page.eval("document.querySelector('.hg-discover').click()")
    assert not folder.exists() and (repo / 'code').is_file()
    assert not page.exceptions


def test_hg_merge_into_current_branch(client, repo, chrome_page):
    hg(repo, 'branch', 'feature')
    hg(repo, 'bookmark', 'preview')
    (repo / 'code').write_text('incoming\n')
    hg(repo, 'commit', '-m', 'incoming')
    hg(repo, 'update', '-r', '0')
    page = chrome_page
    start(page, client, create(client))
    page.eval("freehandWorkbench.open('git')")
    page.eval("document.querySelector('[data-name=Branches]').click()")
    merges = "[...document.querySelectorAll('.hg-merge')]"
    page.wait_for(merges + '.length === 2', timeout=30)
    assert page.eval(merges + '.map(b => b.title)') == ['preview → default', 'feature → default']
    page.eval("document.querySelector('.workbench').style.width = '300px'")
    assert page.eval("""[...document.querySelectorAll('.hg-ref')].every(r =>
        r.scrollWidth <= r.clientWidth && r.querySelector('code').clientWidth > 0)""")
    page.eval(merges + '[0].click()')
    page.wait_for("dialog.open && dialog.innerText.includes('Bookmark preview')")
    page.eval("dialog.querySelector('.row button').click()")
    assert (repo / 'code').read_text() == 'initial\n'
    page.eval(merges + '[1].click()')
    page.wait_for("dialog.open && dialog.innerText.includes('Branch feature (1:')")
    assert '→ default (0:' in page.eval('dialog.innerText')
    page.eval("dialog.querySelector('.danger').click()")
    page.wait_for("document.querySelector('.git-files')?.innerText.includes('Merge in progress')", timeout=30)
    assert hg(repo, 'parents', '-T', '{branch} ') == 'default feature '
    assert (repo / 'code').read_text() == 'incoming\n'
    assert not page.exceptions


def test_create_hg_share_in_panel_and_retry_name(client, repo, chrome_page):
    from pathlib import Path
    from freehand import hgflow
    page = chrome_page
    start(page, client, create(client))
    page.eval("freehandWorkbench.open('git')")
    page.eval("document.querySelector('[data-name=Worktrees]').click()")
    page.eval("document.querySelector('.hg-discover + button').click()")
    assert page.eval("dialog.querySelector('select').value") == 'bookmark'
    assert page.eval("dialog.querySelector('[name=base]').placeholder").startswith('default · 0:')
    page.eval("dialog.querySelector('[name=name]').value = 'default'; dialog.querySelector('.ink').click()")
    page.wait_for("dialog.open && dialog.querySelector('[role=alert]')?.innerText.includes('already exists')")
    assert page.eval("document.querySelectorAll('.hg-worktree').length") == 1
    page.eval("dialog.querySelector('[name=name]').value = 'feature/login'; dialog.querySelector('.ink').click()")
    page.wait_for("!dialog.open && document.querySelectorAll('.hg-worktree').length === 2", timeout=30)
    target = Path(page.eval("document.querySelector('.hg-worktree + .hg-worktree .what span').textContent"))
    assert (target / '.hg/sharedpath').is_file() and (target / 'code').read_text() == 'initial\n'
    assert hgflow.current(target)['bookmark'] == 'feature/login'
    assert not hgflow.current(repo)['bookmark']
    assert not page.exceptions


def test_create_and_commit_hg_branch_in_panel(client, repo, chrome_page):
    page = chrome_page
    start(page, client, create(client))
    page.eval("freehandWorkbench.open('git')")
    page.eval("document.querySelector('[data-name=Branches]').click()")
    page.wait_for("!!document.querySelector('.hg-create-refs')")
    page.eval("document.querySelector('.hg-create-refs button').click()")
    page.eval("dialog.querySelector('input').value = 'feature/login'; dialog.querySelector('.ink').click()")
    page.wait_for("document.querySelector('.hg-ref code')?.title.includes('Pending first commit')", timeout=30)
    assert page.eval("document.querySelector('.hg-ref').innerText") == '● feature/login'
    assert not page.eval("!!document.querySelector('.hg-ref:first-of-type button')")
    assert 'feature/login' not in hg(repo, 'branches')
    (repo / 'code').write_text('local work')
    for confirm in (False, True):
        page.eval("document.querySelector('.hg-create-refs button').click()")
        page.wait_for("dialog.open && !!dialog.querySelector('input')")
        page.eval("dialog.querySelector('input').value = 'feature/ui'; dialog.querySelector('.ink').click()")
        page.wait_for("dialog.open && dialog.innerText.includes('Replace pending branch name?')")
        assert all(name in page.eval('dialog.innerText') for name in ['feature/login', 'feature/ui'])
        if not confirm:
            page.eval("dialog.querySelector('.row button').click()")
            page.wait_for("!dialog.open && !document.querySelector('.hg-create-refs button').disabled")
            assert hg(repo, 'branch').strip() == 'feature/login'
        else:
            page.eval("dialog.querySelector('.ink').click()")
    page.wait_for("document.querySelector('.hg-ref')?.innerText === '● feature/ui'", timeout=30)
    page.wait_for("document.querySelector('.chip.branch')?.textContent.trim() === 'feature/ui'")
    assert (repo / 'code').read_text() == 'local work'
    page.eval("document.querySelector('[data-name=Changes]').click()")
    page.wait_for("document.querySelector('.git-files')?.innerText.includes('First commit on feature/ui')")
    page.eval("document.querySelector('.wb-field input').value='begin'")
    page.eval("document.querySelector('.git-content > button').click()")
    page.wait_for('dialog.open')
    page.eval("dialog.querySelector('.ink').click()")
    page.wait_for("document.querySelector('.hg-revision .git-sync')?.innerText.startsWith('1:')", timeout=30)
    assert 'feature/ui' in hg(repo, 'branches') and 'feature/login' not in hg(repo, 'branches')
    assert not page.exceptions


def test_create_named_worktree_from_external_share(client, repo, tmp_path, chrome_page):
    import json
    from freehand import hgflow, session
    from test_hgshares import share
    external = tmp_path / 'external'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(external))
    session.set_trust(external, True)
    c = share(client, path=str(external))
    page = chrome_page
    start(page, client, c.dir.name)
    page.eval("freehandWorkbench.open('git')")
    page.eval("document.querySelector('[data-name=Worktrees]').click()")
    page.eval("document.querySelector('.hg-discover + button').click()")
    page.eval("dialog.querySelector('select').value='branch';dialog.querySelector('select').onchange()")
    page.eval("dialog.querySelector('[name=base]').value='default'")
    page.eval("dialog.querySelector('[name=name]').value='feature/ui';dialog.querySelector('.ink').click()")
    page.wait_for("!dialog.open && document.querySelectorAll('.hg-worktree').length === 3", timeout=30)
    target = page.eval("document.querySelectorAll('.hg-worktree')[1].querySelector('.what span').textContent")
    page.eval("document.querySelectorAll('.hg-worktree')[1].querySelector('button').click()")
    page.wait_for("dialog.open && dialog.innerText.includes('Switch worktree?')")
    page.eval("dialog.querySelector('.ink').click()")
    page.wait_for(f'view.state.cwd === {json.dumps(target)}', timeout=30)
    assert hgflow.current(c.cwd)['branch'] == 'feature/ui'
    assert hgflow.current(external)['branch'] == hgflow.current(repo)['branch'] == 'default'
    assert not page.exceptions


def test_close_another_hg_branch(client, repo, chrome_page):
    from freehand import hgflow
    hg(repo, 'branch', 'side')
    hg(repo, 'commit', '-m', 'side')
    hg(repo, 'update', '-r', '0')
    hg(repo, 'bookmark', 'local')
    before = hgflow.current(repo)
    (repo / 'code').write_text('local work')
    page = chrome_page
    start(page, client, create(client))
    page.eval("freehandWorkbench.open('git')")
    page.eval("document.querySelector('[data-name=Branches]').click()")
    page.wait_for("document.querySelectorAll('.hg-close').length === 2", timeout=30)
    row = "[...document.querySelectorAll('.hg-ref')].find(r => r.querySelector('code').innerText.startsWith('side'))"
    assert page.eval(row + ".querySelector('.hg-close').innerText") == 'Close'
    page.eval(row + ".querySelector('.hg-close').click()")
    page.wait_for("dialog.open && dialog.innerText.includes('side (1:')")
    assert 'without switching' in page.eval('dialog.innerText')
    page.eval("dialog.querySelector('.danger').click()")
    page.wait_for(row + "?.innerText.includes('side · closed')", timeout=30)
    assert not page.eval(row + ".querySelector('.hg-close') !== null")
    assert hgflow.current(repo) == before and (repo / 'code').read_text() == 'local work'
    assert not page.exceptions


def test_hg_picker_follows_share_and_bookmark_created_during_conversation(client, repo, chrome_page):
    from pathlib import Path
    from test_web_branch_picker import open_picker, search
    from test_workbench import post
    from browser_ui import click, key

    sid, page = create(client), chrome_page
    start(page, client, sid)
    page.wait_for("freehandPanels.summary()?.branch === 'default'")
    click(page, '#input')
    page.call('Input.insertText', {'text': 'Keep this draft'})
    open_picker(page)
    search(page, 'review')
    hg(repo, 'bookmark', 'review')
    status, result = post(client, 'git', sid, action='worktree-add', mode='bookmark', branch='review')
    assert status == 200, result
    target = Path(result['share'])
    client.hub.controller(sid).emit({'type': 'tool_end', 'name': 'bash', 'ok': True})
    page.wait_for("document.querySelector('.chip.branch').textContent === 'review'")
    page.wait_for("document.querySelector('#branch-list .hg-tree')?.title.includes('review')")
    assert page.eval("document.querySelector('.branch-before').textContent.includes('default · review')")
    assert page.eval('document.activeElement.value') == 'review'
    assert page.eval('view.state.cwd') == str(repo)
    key(page, 'Enter')
    page.wait_for('dialog.open')
    assert str(target) in page.eval('dialog.textContent')
    click(page, 'dialog[open] .ink')
    page.wait_for("document.querySelector('.chip.branch').textContent === 'review · worktree'")
    assert page.eval('view.state.cwd') == str(target)
    assert page.eval('view.session') == sid and page.eval('input.value') == 'Keep this draft'
    assert hg(repo, 'id', '-B').strip() == 'review'
    open_picker(page)
    page.wait_for("!!document.querySelector('#branch-list .hg-tree')")
    click(page, '#branch-list .hg-tree')
    page.wait_for('dialog.open')
    assert str(repo) in page.eval('dialog.textContent')
    click(page, 'dialog[open] .ink')
    page.wait_for("document.querySelector('.chip.branch').textContent === 'review'")
    assert page.eval('view.state.cwd') == str(repo)
    assert not page.exceptions


def test_hg_picker_refreshes_collected_shares_without_scanning(client, repo, tmp_path, chrome_page):
    from test_web_branch_picker import open_picker
    from test_workbench import post
    from browser_ui import click, key
    from freehand import session

    sid, page = create(client), chrome_page
    start(page, client, sid)
    page.wait_for("freehandPanels.summary()?.branch === 'default'")
    target = tmp_path / 'first'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(target))
    assert post(client, 'hg-discover', sid, expected_cwd=str(repo))[0] == 200
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(tmp_path / 'uncollected'))
    hg(repo, 'bookmark', 'external')
    open_picker(page)
    page.wait_for("document.querySelector('.chip.branch').textContent === 'external'")
    page.wait_for("!!document.querySelector('#branch-list .hg-tree')")
    assert page.eval("[...document.querySelectorAll('#branch-list .hg-tree')].map(b => b.title)") == [str(target)]
    click(page, '#branch-list .hg-tree')
    page.wait_for("dialog.open && dialog.textContent.includes('Trust this Hg Share?')")
    key(page, 'Escape')
    assert session.trust(target) is None and client.hub.controller(sid).cwd == repo
    assert not page.exceptions


def test_hg_picker_follows_native_share_created_by_model(client, repo, tmp_path, chrome_page):
    from browser_ui import click
    from fakes import FakeResponses, call, say
    from freehand import hgshares, session
    from test_web_branch_picker import open_picker, search

    page, target = chrome_page, tmp_path / 'login 中文'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(tmp_path / 'other'))
    command = "hg --config extensions.share= share --relative . '../login 中文'"
    server = FakeResponses([[call('bash', 1, command=command, timeout_s=20)], [say('Created the worktree.')]])
    try:
        session.save_setting('api_base', server.url)
        sid = create(client)
        start(page, client, sid)
        page.wait_for("freehandPanels.summary()?.branch === 'default'")
        open_picker(page)
        search(page, 'login')
        assert client.request(f'/api/sessions/{sid}/message', {'text': 'Create a login worktree'})[0] == 200
        page.wait_for("!view.state.busy && !!document.querySelector('#branch-list .hg-tree')", timeout=35)
        assert page.eval('document.activeElement.value') == 'login'
        search(page, '')
        assert page.eval("[...document.querySelectorAll('.hg-tree')].map(b => b.title)") == [str(target)]
        assert not hgshares.registry(repo).exists() and session.trust(target) is None
        assert page.eval('view.state.cwd') == str(repo)
        click(page, '#branch-list .hg-tree')
        page.wait_for("dialog.open && dialog.textContent.includes('Trust this Hg Share?')")
        click(page, 'dialog[open] .ink')
        page.wait_for("dialog.open && dialog.textContent.includes('Switch worktree?')")
        assert str(target) in page.eval('dialog.textContent')
        click(page, 'dialog[open] .ink')
        page.wait_for("document.querySelector('.chip.branch').textContent === 'default · worktree'")
        assert page.eval('view.state.cwd') == str(target)
        assert not page.exceptions
    finally:
        server.close()
