"""The desktop/web Mercurial panel, in an isolated Chromium profile."""
from browser_ui import refresh_worktrees, review_screenshots
from browser_ui import check_checkout_times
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
    page.wait_for("!!document.querySelector('.branches-menu input')")
    assert 'Open the Hg panel' not in page.eval("document.querySelector('.pop').textContent")
    assert page.eval("document.querySelector('.branches-menu .checkout-current').textContent") == 'default'
    assert page.eval("!!document.querySelector('.checkout-current .ref-branch svg')")
    assert not page.eval("document.querySelector('.checkout-current .ref-bookmark, .branch-after')")
    page.eval("closeMenus(); freehandWorkbench.open('git')")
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
    page.wait_for("document.querySelector('.git-content')?.textContent.includes('Remotes · Not set')", timeout=30)
    assert not page.eval("document.querySelector('.git-content').textContent.includes('Add path')")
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
    page.wait_for("!!document.querySelector('.hg-set-branch')")
    page.eval("document.querySelector('.hg-set-branch').click()")
    page.wait_for("document.querySelector('#toasts').innerText.includes('Finish the merge first')")
    assert not page.eval('dialog.open')
    assert 'U code' in hg(repo, 'resolve', '--list')
    assert not page.exceptions


def test_share_menu_binds_existing_conversation_folder(client, repo, chrome_page):
    import json
    from browser_ui import click, save_worktrees
    from test_hgshares import share
    page = chrome_page
    existing = share(client, mode='folder').cwd
    save_worktrees(client)
    start(page, client, create(client))
    page.eval(f'openFolder({json.dumps(str(repo))})')
    page.wait_for("!view.session && freehandPanels.summary()?.vcs === 'hg'", timeout=30)
    assert page.eval("document.querySelector('.draft-summary [name=target]').checkVisibility()")
    click(page, '.draft-trees .draft-option:last-child')
    assert page.eval('ensureSession(true)')
    sid = page.eval('view.session')
    folder = client.hub.controller(sid).cwd
    assert folder == existing and (folder / '.hg/sharedpath').exists()
    page.eval("freehandWorkbench.open('git')")
    page.eval("document.querySelector('[data-name=Worktrees]').click()")
    page.wait_for("!!document.querySelector('.hg-discover')", timeout=30)
    refresh_worktrees(page)
    page.wait_for("!!document.querySelector('.hg-worktree .what[title^=\"Hg Share\"]')")
    selected = "document.querySelector('.hg-worktree .what[title^=\"Hg Share\"]')"
    assert page.eval(selected + '.title').endswith('\n' + str(folder))
    assert page.eval(selected + ".closest('.hg-worktree').getAttribute('aria-current')") == 'true'
    assert str(repo) in page.eval("document.querySelector('.git-content').textContent")


def test_hg_picker_searches_distinct_bookmarks_and_branches(client, repo, chrome_page):
    from browser_ui import click, key
    hg(repo, 'branch', 'release')
    (repo / 'code').write_text('release\n')
    hg(repo, 'commit', '-m', 'release')
    hg(repo, 'update', 'default')
    hg(repo, 'bookmark', 'review')
    hg(repo, 'bookmark', 'local')
    page = chrome_page
    start(page, client, create(client))
    page.wait_for("document.querySelector('.chip.branch .ref-bookmark')?.textContent === 'local'")
    page.eval("freehandLanguage('zh')")
    click(page, '.chip.branch')
    page.wait_for("document.activeElement.placeholder === '搜索分支或书签'")
    assert page.eval("[...document.querySelectorAll('.checkout-current .picker-ref')].map(e => e.textContent)") == [
        'default', 'local']
    names = "[...document.querySelectorAll('.branch-list [role=menuitem]')].map(e => e.textContent)"
    assert page.eval(names) == ['review', 'release']
    page.eval('navigator.clipboard.writeText = async value => { window.copied = value; }')
    for index, name in enumerate(['default', 'local']):
        page.eval(f"document.querySelectorAll('.ref-heading .checkout-tools button')[{index}].focus()")
        key(page, 'Enter')
        assert page.eval('window.copied') == name
    click(page, '.branches-menu input')
    key(page, 'ArrowDown')
    key(page, 'Tab')
    assert page.eval("document.activeElement.matches('.checkout-tools button')")
    key(page, 'Enter')
    assert page.eval('window.copied') == 'review'
    click(page, '.branches-menu input')
    assert page.eval("""(() => {
        const path = cls => document.querySelector('#branch-list .' + cls + ' svg path').getAttribute('d');
        return path('ref-bookmark') !== path('ref-branch');
    })()""")
    page.call('Input.insertText', {'text': 'VIEW'})
    assert page.eval("document.querySelector('#branch-list').textContent") == 'review'
    page.eval('document.activeElement.select()')
    page.call('Input.insertText', {'text': 'LEASE'})
    assert page.eval("document.querySelector('#branch-list').textContent") == 'release'
    key(page, 'Enter')
    page.wait_for("document.querySelector('.chip.branch .checkout-label').textContent === 'release'", timeout=30)
    assert not page.eval("document.querySelector('.chip.branch .ref-bookmark')")
    assert hg(repo, 'branch').strip() == 'release'
    assert not page.exceptions


def test_hg_branch_menu_switches_bookmark_in_place(client, repo, chrome_page):
    hg(repo, 'bookmark', 'first')
    hg(repo, 'bookmark', 'second')
    sid = create(client)
    page = chrome_page
    start(page, client, sid)
    page.wait_for("document.querySelector('.chip.branch .ref-bookmark')?.textContent === 'second'")
    assert page.eval("document.querySelector('.chip.branch .checkout-label').textContent") == 'default'
    page.eval("document.querySelector('.chip.branch').click()")
    page.wait_for("!!document.querySelector('#branch-list button[title=first]')")
    page.eval("document.querySelector('#branch-list button[title=first]').click()")
    page.wait_for("document.querySelector('.chip.branch .ref-bookmark')?.textContent === 'first'")
    assert page.eval('view.session') == sid and page.eval('view.state.cwd') == str(repo)
    page.eval("freehandWorkbench.open('git')")
    page.eval("document.querySelector('[data-name=Branches]').click()")
    page.wait_for("document.querySelector('.vcs-pane')?.textContent.includes('default')", timeout=30)
    times = page.eval("[...document.querySelectorAll('.hg-ref time')].map(t => t.title)")
    assert len(times) == 3 and 'Bookmark target commit' in times[0] and 'Branch tip commit' in times[-1]
    check_checkout_times(page)
    assert page.eval("""(() => {
        const pane = document.querySelector('.vcs-pane');
        const lines = [...pane.querySelectorAll('.hg-ref')];
        const heading = pane.querySelector('.hg-named-heading');
        return !pane.querySelector('.card') && lines.length === 3 &&
            lines.every(r => r.querySelector('code').title.includes('0:') && !r.innerText.includes('0:') &&
                r.querySelector('.vcs-tools').getBoundingClientRect().bottom <= r.querySelector('time')
                    .getBoundingClientRect().top && r.scrollWidth <= r.clientWidth) &&
            heading.getBoundingClientRect().bottom <= lines[2].getBoundingClientRect().top &&
            heading.querySelector('button').textContent === 'New branch';
    })()""")
    assert page.eval("""[...document.querySelectorAll('.hg-ref')].map(r =>
        [...r.querySelectorAll('button')].map(b => b.getAttribute('aria-label')))""") == [
            ['Copy', 'Rename…', 'Deactivate'], ['Copy', 'Switch', 'Rename…', 'Delete…'], ['Copy', 'Close branch']]
    page.eval("navigator.clipboard.writeText = async text => { window.copied = text; }")
    page.eval("document.querySelector('[data-ref-name=second] .ref-copy').focus()")
    review_screenshots(page, 'hg-bookmark-copy')
    page.eval("document.querySelector('[data-ref-name=second] .ref-copy').click()")
    page.wait_for("window.copied === 'second'")
    page.eval("document.querySelector('.branch-tools button').click()")
    page.wait_for('dialog.open')
    page.eval("dialog.querySelector('input').value = 'my/bookmark'; dialog.querySelector('.ink').click()")
    page.wait_for("!!document.querySelector('[data-ref-name=\"my/bookmark\"]')", timeout=30)
    assert page.eval("document.querySelector('.chip.branch .ref-bookmark')?.textContent === 'first'")
    assert '*first' in hg(repo, 'bookmarks', '-T', '{if(active,"*","")}{bookmark}\n').splitlines()
    assert 'my/bookmark' in hg(repo, 'bookmarks', '-T', '{if(active,"*","")}{bookmark}\n').splitlines()
    assert not page.exceptions


def test_hg_branch_toolbar_filters_and_only_drafts_ai_cleanup(client, repo, chrome_page):
    from browser_ui import click
    from freehand import conversation_branch, hgflow

    page = chrome_page
    hg(repo, 'branch', 'old-feature')
    hg(repo, 'commit', '--date', '2020-01-02 00:00 +0000', '-m', 'old branch')
    hg(repo, 'bookmark', '--inactive', 'old-review')
    hg(repo, 'update', '-r', '0')
    hg(repo, 'bookmark', 'active-review')
    sid = create(client)
    c = client.hub.controller(sid)
    conversation_branch.save_merge(c.dir, {'hgRef': {'kind': 'branch', 'name': 'default', 'path': str(repo)}})
    start(page, client, sid)
    page.eval("freehandLanguage('zh'); freehandWorkbench.open('git', {tab: 'Branches'})")
    page.wait_for("document.querySelector('.branch-tools input')?.placeholder === '搜索' && "
                  "document.querySelector('.branch-mainline span')?.textContent.includes('default')")
    assert page.eval("[...document.querySelectorAll('.branch-tools button.icon')].map(b => b.innerText)") == [
        '新建书签', 'AI清理', '刷新']
    assert page.eval("document.querySelector('.branch-new').title") == '新建书签'
    assert page.eval("document.querySelector('.hg-set-branch').textContent") == '新建分支'
    assert page.eval("""['.branch-new', '.hg-set-branch'].every(selector => {
      const b = document.querySelector(selector);
      return b.ariaLabel === b.innerText && b.querySelector('path').getAttribute('d') === ICONS.plus;
    })""")
    assert page.eval('''(() => {
      const nodes = [...document.querySelectorAll('.branch-tools input, .branch-tools button')];
      const center = node => { const r = node.getBoundingClientRect(); return r.top + r.height / 2; };
      return nodes.length === 4 && nodes.every(node => Math.abs(center(node) - center(nodes[0])) < 1)
        && document.querySelector('.branch-mainline').getBoundingClientRect().bottom < center(nodes[0]);
    })()''')
    page.eval("document.querySelector('[data-ref-name=old-feature] .hg-close').focus()")
    page.wait_for("getComputedStyle(document.querySelector('[data-ref-name=old-feature] .hg-close')).opacity === '1'")
    review_screenshots(page, 'hg-branches-toolbar')
    page.eval("document.querySelector('.workbench').style.width = '300px'")
    assert page.eval("""['.branch-tools', '.hg-named-heading'].every(selector => {
      const row = document.querySelector(selector);
      return row.scrollWidth <= row.clientWidth && row.querySelector('button span').offsetWidth > 0;
    })""")
    review_screenshots(page, 'hg-branches-compact')
    page.eval("document.querySelector('.workbench').style.width = ''")
    click(page, '.branch-tools input')
    page.call('Input.insertText', {'text': 'OLD-'})
    visible = "[...document.querySelectorAll('.hg-ref:not([hidden])')].map(row => row.dataset.refName)"
    assert page.eval(visible) == ['old-review', 'old-feature']
    hg(repo, 'bookmark', '--inactive', 'old-copy')
    click(page, '.branch-tools .refresh')
    page.wait_for("!!document.querySelector('[data-ref-name=old-copy]:not([hidden])')")
    assert page.eval(visible) == ['old-copy', 'old-review', 'old-feature']
    before = hgflow.branch_view(repo)
    page.eval("setInput('draft'); keepDraft()")
    click(page, '.branch-cleanup')
    page.wait_for("input.value.includes('命名分支（快照，请实时复核）')")
    draft = page.eval('input.value')
    assert draft.startswith('draft\n\n') and '"branch":"default"' in draft
    assert all(part in draft for part in ('建议删除的书签', '建议关闭的命名分支', '至少 7 天没有新提交',
                                          '本轮只读分析', '另发一条消息确认', '取消激活并删除', '关闭提交'))
    assert all(name in draft for name in ('"old-review"', '"old-feature"', '"active-review"', '2020-01-02'))
    assert page.eval('document.activeElement === input && !dialog.open')
    assert c.agent.meta['model_calls'] == 0 and hgflow.branch_view(repo) == before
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
    for name, label in [('Branches', 'default'), ('Remotes', 'Remotes · Not set')]:
        page.eval(f"document.querySelector('[data-name={name}]').click()")
        page.wait_for(f"document.querySelector('.git-content').textContent.includes('{label}')", timeout=30)
    page.eval("input.value = 'Keep this draft'")
    page.eval("freehandPanels.refresh({pr:false})")
    page.eval("document.querySelector('.chip.branch').click()")
    page.wait_for("!!document.querySelector('.branches-menu input')")
    assert str(repo) not in page.eval("document.querySelector('.branches-menu').textContent")
    assert not page.eval("document.querySelector('.pop').textContent.includes('Share')")
    page.eval("document.querySelector('.chip.branch').click()")
    page.eval("document.querySelector('.workbench').style.width = '300px'")
    assert page.eval("""(() => {
        const tabs = document.querySelector('.wb-tabs');
        return tabs.scrollWidth <= tabs.clientWidth;
    })()""")
    page.eval("document.querySelector('[data-name=Worktrees]').click()")
    page.wait_for("!!document.querySelector('.hg-discover')", timeout=30)
    refresh_worktrees(page)
    assert page.eval("""[...document.querySelectorAll('.hg-worktree')].map(r =>
        [...r.querySelectorAll('button')].map(b => b.title))""") == [
            ['Open project'], ['Switch worktree', 'Open project', 'Remove']]
    assert page.eval("""[...document.querySelectorAll('.hg-worktree')].every(r => {
        const mid = e => e.offsetTop + e.offsetHeight / 2;
        return r.scrollWidth <= r.clientWidth && [...r.children].every(e => Math.abs(mid(e)-mid(r.firstChild)) < 2);
    })""")
    assert page.eval("document.querySelector('.hg-worktree + .hg-worktree .what span').innerText") == str(folder)
    title = page.eval("document.querySelector('.hg-worktree + .hg-worktree .what b').innerText")
    assert title == f'default · {bookmark}'
    page.eval("document.querySelector('.worktree-tools input').focus()")
    page.call('Input.insertText', {'text': 'REVIEW-'})
    assert page.eval("document.querySelectorAll('.hg-worktree:not([hidden])').length") == 1
    assert page.eval("document.querySelector('.hg-worktree:not([hidden]) .what span').textContent") == str(folder)
    page.eval("document.activeElement.value = ''; document.activeElement.dispatchEvent(new Event('input'))")
    for width in (300, 420, 520):
        page.eval(f"document.querySelector('.workbench').style.width = '{width}px'")
        assert page.eval("document.querySelector('.hg-discover span').checkVisibility()") == (width > 300)
        assert page.eval("""(() => {
            const bar = document.querySelector('.worktree-tools');
            return bar.scrollWidth <= bar.clientWidth && [...bar.querySelectorAll('button')].every(b =>
                b.checkVisibility() && b.title && b.offsetTop === bar.querySelector('.refresh').offsetTop);
        })()""")
        page.eval("document.querySelector('.tree-switch').focus()")
        assert page.eval("document.querySelector('.tree-open .i').getBoundingClientRect().width > 0")
        assert page.eval("document.querySelector('.tree-switch path').getAttribute('d') === ICONS.switchRef")
        page.wait_for("getComputedStyle(document.querySelector('.tree-switch')).opacity === '1'")
        if width == 300:
            review_screenshots(page, 'hg-worktree-icons')
        assert page.eval("""[...document.querySelectorAll('.hg-worktree .what > *')].every(e =>
            e.clientWidth > 0 && e.scrollWidth <= e.clientWidth && e.scrollHeight <= e.clientHeight)""")
    page.eval("document.querySelector('.hg-worktree + .hg-worktree .tree-switch').click()")
    page.wait_for('dialog.open')
    assert str(folder) in page.eval('dialog.textContent')
    page.eval("dialog.querySelector('.ink').click()")
    page.wait_for(f'view.state.cwd === {json.dumps(str(folder))}', timeout=30)
    page.wait_for("!!document.querySelector('.hg-worktree[aria-current=true] .ref-current')", timeout=30)
    assert page.eval("document.querySelector('.hg-worktree .what span').textContent") == str(folder)
    assert 'Checked-out commit' in page.eval("document.querySelector('.hg-worktree time').title")
    check_checkout_times(page)
    page.wait_for(f"document.querySelector('.chip.branch .ref-bookmark')?.textContent === '{bookmark}'")
    assert page.eval("document.querySelector('[data-name=Worktrees]').classList.contains('on')")
    page.eval("document.querySelector('.chip.branch').click()")
    page.wait_for("!!document.querySelector('.branches-menu input')")
    assert str(folder) not in page.eval("document.querySelector('.branches-menu').textContent")
    assert page.eval("document.querySelector('.chip.worktree').title") == str(folder)
    assert page.eval("""[...document.querySelectorAll('.hg-revision')].every(e =>
        e.scrollWidth <= e.clientWidth && e.scrollHeight <= e.clientHeight)""")
    assert page.eval('view.session') == sid and page.eval('input.value') == 'Keep this draft'
    assert not page.exceptions


def test_hg_worktrees_follow_checked_out_commits_not_edits_or_bookmarks(client, repo, chrome_page):
    from test_hgshares import share
    first = share(client, branch='first').cwd
    second = share(client, branch='second').cwd
    for path, stamp in [(first, 1700000000), (second, 1700000100)]:
        (path / 'code').write_text(path.name)
        hg(path, 'commit', '-m', path.name, '-d', f'{stamp} 0')
    page = chrome_page
    start(page, client, create(client))
    page.eval("freehandWorkbench.open('git', {worktrees:true})")
    refresh_worktrees(page)
    rows = "[...document.querySelectorAll('.hg-worktree .what > span')].map(r => r.textContent)"
    times = "[...document.querySelectorAll('.hg-worktree time')].map(t => t.dataset.stamp)"
    expected = [str(repo), str(second), str(first)]
    assert page.eval(rows) == expected
    stamps = page.eval(times)
    assert stamps[1:] == ['1700000100', '1700000000']
    (first / 'code').write_text('unsaved changes')
    hg(first, 'bookmark', 'renamed')
    refresh_worktrees(page)
    assert page.eval(rows) == expected and page.eval(times) == stamps
    assert 'renamed' in page.eval("document.querySelectorAll('.hg-worktree .what b')[2].textContent")
    hg(first, 'commit', '-m', 'latest', '-d', '1700000200 0')
    refresh_worktrees(page)
    assert page.eval(rows) == [str(repo), str(first), str(second)]
    assert page.eval(times)[1] == '1700000200'
    assert not page.exceptions


def test_native_shares_in_worktree_list(client, repo, tmp_path, chrome_page):
    from freehand import session
    a, b = tmp_path / 'external-a', tmp_path / 'external-b'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(a))
    hg(repo, '--config', 'extensions.share=', 'share', '--relative', str(repo), str(b))
    hg(a, 'branch', 'release')
    hg(a, 'bookmark', 'login')
    session.set_trust(a, True)
    page = chrome_page
    start(page, client, create(client))
    page.eval("freehandWorkbench.open('git')")
    page.eval("document.querySelector('[data-name=Worktrees]').click()")
    page.wait_for("!!document.querySelector('.hg-discover')", timeout=30)
    refresh_worktrees(page)
    rows = "[...document.querySelectorAll('.hg-worktree')]"
    assert page.eval(rows + '.length') == 1
    refresh_worktrees(page, '.hg-discover')
    page.wait_for(rows + '.length === 3', timeout=30)
    assert page.eval(rows + '.map(r => r.querySelector(".what span").textContent)') == list(map(str, (repo, a, b)))
    assert page.eval(rows + '.slice(1).map(r => r.querySelector(".what b").innerText)') == [
        'release · login', 'Branch unavailable']
    labels = '.map(r => [...r.querySelectorAll("button:not([title^=Register])")].map(b => b.title))'
    assert page.eval(rows + labels) == [
        ['Open project'], ['Switch worktree', 'Open project', 'Remove'],
        ['Switch worktree', 'Open project', 'Remove from list']]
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
    assert 'Branch unavailable' in page.eval(rows + '[0].textContent')
    refresh_worktrees(page)
    branches = page.eval(rows + '.map(r => r.querySelector(".what b").innerText.split(" · ")[0])')
    assert sorted(branches) == ['default', 'default', 'release']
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
    page.wait_for("!!document.querySelector('.hg-discover')", timeout=30)
    refresh_worktrees(page, '.hg-discover')
    page.wait_for("document.querySelectorAll('.hg-worktree').length === 2", timeout=30)
    page.eval(f'openFolder({json.dumps(str(repo))})')
    page.wait_for("!view.session && freehandPanels.summary()?.vcs === 'hg'", timeout=30)
    page.wait_for("!!document.querySelector('.draft-summary [name=directory]')", timeout=30)
    assert page.eval("document.querySelector('.draft-option[aria-pressed=true]').title") == str(repo)
    page.eval("document.querySelector('.draft-summary [name=directory]').select()")
    page.call('Input.insertText', {'text': 'SIBLING-share'})
    assert page.eval("[...document.querySelectorAll('.draft-trees .draft-option')].map(b=>b.title)") == [str(target)]
    page.eval("document.querySelector('.draft-trees .draft-option').click()")
    assert page.eval('freehandNewSession(true)')['worktree']['path'] == str(target)
    assert page.eval('ensureSession(true)')
    assert client.hub.controller(page.eval('view.session')).cwd == target
    assert not hgshares.registry(repo).exists()
    assert not page.exceptions


def test_find_shares_refreshes_open_panel_without_registration(client, repo, tmp_path, chrome_page):
    from freehand import hgshares, session
    page = chrome_page
    start(page, client, create(client))
    page.eval("freehandWorkbench.open('git')")
    page.eval("document.querySelector('[data-name=Worktrees]').click()")
    page.wait_for("!!document.querySelector('.hg-discover')", timeout=30)
    refresh_worktrees(page)
    rows = "[...document.querySelectorAll('.hg-worktree')]"
    assert page.eval(rows + '.length') == 1
    buttons = "[...document.querySelectorAll('.worktree-tools button')].map(b => b.getAttribute('aria-label'))"
    assert page.eval(buttons) == ['Collect worktrees', 'New Hg Share…', 'AI Cleanup', 'Refresh']
    refresh_worktrees(page, '.hg-discover')
    page.wait_for("document.querySelector('.hg-scan-result')?.textContent.includes('No other Hg Shares')", timeout=30)
    assert str(tmp_path) in page.eval("document.querySelector('.hg-scan-result').textContent")
    group = tmp_path / 'my tasks'
    group.mkdir()
    a, b = tmp_path / 'new-neighbour', group / 'new-nested'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(a))
    hg(repo, '--config', 'extensions.share=', 'share', '--relative', str(repo), str(b))
    session.set_trust(a, True)
    peer = session.create(a, interactive=True, web=True)
    session.set_title(peer, 'Share conversation')
    refresh_worktrees(page, '.hg-discover')
    page.wait_for(rows + '.length === 3', timeout=30)
    assert page.eval(rows + '.map(r => r.querySelector(".what span").textContent)') == list(map(str, (repo, a, b)))
    user = f"""document.querySelector('.hg-worktree .checkout-users a[href="#{peer.name}"]')"""
    assert page.eval(f'{user}?.textContent') == 'Share conversation'
    assert page.eval(f'{user}.closest(".hg-worktree").querySelector(".what span").textContent') == str(a)
    assert '2' in page.eval("document.querySelector('.hg-scan-result').textContent")
    assert page.eval(buttons) == ['Collect worktrees', 'New Hg Share…', 'AI Cleanup', 'Refresh']
    assert not hgshares.registry(repo).exists() and session.trust(b) is None
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(tmp_path / 'later'))
    page.eval("freehandWorkbench.open('git')")
    page.eval("document.querySelector('[data-name=Worktrees]').click()")
    page.wait_for("!!document.querySelector('.hg-discover')", timeout=30)
    assert page.eval(rows + '.length') == 3
    page.eval(rows + '.find(r => r.querySelector(".what span").textContent.endsWith("new-nested"))'
              + '.querySelector("button").click()')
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
    page.wait_for("!!document.querySelector('.hg-discover')", timeout=30)
    count = "document.querySelectorAll('.hg-worktree').length"
    refresh_worktrees(page, '.hg-discover')
    page.wait_for(count + ' === 2', timeout=30)
    assert not page.eval("!!document.querySelector('.hg-worktree [aria-haspopup=menu]')")
    assert page.eval("document.querySelector('.hg-remove').title") == 'Remove from list'
    assert page.eval("document.querySelector('.hg-remove path').getAttribute('d') === ICONS.close")
    page.eval("document.querySelector('.hg-remove').click()")
    page.wait_for('dialog.open')
    assert str(target) in page.eval('dialog.textContent') and 'Keep all files' in page.eval('dialog.textContent')
    assert page.eval("!dialog.querySelector('input[type=checkbox]')")
    page.eval("dialog.querySelector('.ink').click()")
    page.wait_for(count + ' === 1', timeout=30)
    assert session.trust(target) is None and (target / 'code').is_file()
    refresh_worktrees(page, '.hg-discover')
    page.wait_for(count + ' === 2', timeout=30)
    assert not page.exceptions


def test_trash_trusted_external_share_from_panel(client, repo, tmp_path, chrome_page, system_trash):
    from freehand import hgshares, session, workbench
    target = tmp_path / 'native-share'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(target))
    session.set_trust(target, True)
    page = chrome_page
    start(page, client, create(client))
    page.eval("freehandLanguage('zh'); freehandWorkbench.open('git', {worktrees:true})")
    page.wait_for("!!document.querySelector('.hg-discover')", timeout=30)
    refresh_worktrees(page, '.hg-discover')
    page.eval("document.querySelector('.hg-remove').click()")
    page.wait_for('dialog.open')
    assert page.eval("!dialog.querySelector('input[type=checkbox]')")
    assert str(target) in page.eval('dialog.innerText') and '系统废纸篓' in page.eval('dialog.innerText')
    review_screenshots(page, 'external-hg-panel')
    page.eval("dialog.querySelector('.danger').click()")
    page.wait_for("document.querySelectorAll('.hg-worktree').length === 1", timeout=30)
    assert (system_trash / target.name / 'code').exists() and not target.exists()
    assert not hgshares.registry(repo).exists() and not page.exceptions
    assert str(target) not in workbench.read_json(hgshares.registry(repo).with_suffix('.discovered.json'))


def test_remove_managed_worktree_single_confirmation(client, repo, chrome_page):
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
    page.wait_for("!!document.querySelector('.hg-discover')", timeout=30)
    refresh_worktrees(page)
    count = "document.querySelectorAll('.hg-worktree').length"
    page.wait_for(count + ' === 2', timeout=30)
    page.eval("document.querySelector('.hg-remove').click()")
    page.wait_for('dialog.open')
    assert 'system Trash' in page.eval('dialog.textContent')
    assert page.eval("!dialog.querySelector('input[type=checkbox]')")
    page.eval("dialog.querySelector('.danger').click()")
    page.wait_for(count + ' === 1', timeout=30)
    assert 'Share moved to the system Trash' in page.eval("$('toasts').innerText")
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
    assert page.eval("""[...document.querySelectorAll('.hg-merge')].every(button => {
        const last = button.parentElement.lastElementChild;
        return last.matches('.ref-remove, .hg-close') && last.querySelector('path').getAttribute('d') === ICONS.trash;
    })""")
    page.eval("document.querySelector('[data-ref-name=preview] .ref-remove').focus()")
    review_screenshots(page, 'hg-bookmark-trash')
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
    page.wait_for("!!document.querySelector('.hg-discover')", timeout=30)
    refresh_worktrees(page)
    page.eval("document.querySelector('.hg-discover + button').click()")
    assert page.eval("!dialog.querySelector('select') && !dialog.querySelector(':checked')")
    page.eval("dialog.querySelector('[name=with-bookmark]').click()")
    assert page.eval("dialog.querySelector('[name=base]').placeholder").startswith('default · 0:')
    page.eval("dialog.querySelector('[name=bookmark]').value = 'default'; dialog.querySelector('.ink').click()")
    page.wait_for("dialog.open && dialog.querySelector('[role=alert]')?.innerText.includes('already exists')")
    assert page.eval("document.querySelectorAll('.hg-worktree').length") == 1
    page.eval("dialog.querySelector('[name=bookmark]').value = 'feature/login'; dialog.querySelector('.ink').click()")
    page.wait_for('!dialog.open', timeout=30)
    refresh_worktrees(page)
    page.wait_for("document.querySelectorAll('.hg-worktree').length === 2", timeout=30)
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
    page.wait_for("!!document.querySelector('.hg-set-branch')")
    page.eval("document.querySelector('.hg-set-branch').click()")
    page.eval("dialog.querySelector('input').value = 'feature/login'; dialog.querySelector('.ink').click()")
    page.wait_for("document.querySelector('.hg-ref code')?.title.includes('Pending first commit')", timeout=30)
    assert page.eval("document.querySelector('.hg-ref[aria-current] code').innerText") == 'feature/login'
    assert not page.eval("!!document.querySelector('.hg-ref[aria-current] button:not(.ref-copy)')")
    assert 'feature/login' not in hg(repo, 'branches')
    (repo / 'code').write_text('local work')
    for confirm in (False, True):
        page.eval("document.querySelector('.hg-set-branch').click()")
        page.wait_for("dialog.open && !!dialog.querySelector('input')")
        page.eval("dialog.querySelector('input').value = 'feature/ui'; dialog.querySelector('.ink').click()")
        page.wait_for("dialog.open && dialog.innerText.includes('Replace pending branch name?')")
        assert all(name in page.eval('dialog.innerText') for name in ['feature/login', 'feature/ui'])
        if not confirm:
            page.eval("dialog.querySelector('.row button').click()")
            page.wait_for("!dialog.open && !document.querySelector('.hg-set-branch').disabled")
            assert hg(repo, 'branch').strip() == 'feature/login'
        else:
            page.eval("dialog.querySelector('.ink').click()")
    page.wait_for("document.querySelector('.hg-ref[aria-current] code')?.innerText === 'feature/ui'", timeout=30)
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
    page.wait_for("!!document.querySelector('.hg-discover')", timeout=30)
    refresh_worktrees(page)
    page.eval("document.querySelector('.hg-discover + button').click()")
    page.eval("dialog.querySelector('[name=with-branch]').click()")
    page.eval("dialog.querySelector('[name=base]').value='default'")
    page.eval("dialog.querySelector('[name=branch]').value='feature/ui';dialog.querySelector('.ink').click()")
    page.wait_for('!dialog.open', timeout=30)
    refresh_worktrees(page)
    page.wait_for("document.querySelectorAll('.hg-worktree').length === 3", timeout=30)
    entry = "[...document.querySelectorAll('.hg-worktree')].find(r => r.textContent.includes('feature/ui'))"
    target = page.eval(entry + ".querySelector('.what span').textContent")
    page.eval(entry + ".querySelector('button').click()")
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
    assert page.eval(row + ".querySelector('.hg-close').title") == 'Close branch'
    page.eval(row + ".querySelector('.hg-close').click()")
    page.wait_for("dialog.open && dialog.innerText.includes('side (1:')")
    assert 'without switching' in page.eval('dialog.innerText')
    page.eval("dialog.querySelector('.danger').click()")
    page.wait_for(row + "?.innerText.includes('side · closed')", timeout=30)
    assert not page.eval(row + ".querySelector('.hg-close') !== null")
    page.eval("navigator.clipboard.writeText = async text => { window.copied = text; }")
    page.eval(row + ".querySelector('.ref-copy').click()")
    page.wait_for("window.copied === 'side'")
    assert hgflow.current(repo) == before and (repo / 'code').read_text() == 'local work'
    assert not page.exceptions
