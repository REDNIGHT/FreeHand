"""The optional cleanup belongs only to the tree confirmation. Real Chrome, local server, no model calls."""
from __future__ import annotations


from browser_ui import review_screenshots
from fakes import FakeResponses
from freehand import gitflow, session
from test_conversation_tree import saved
from test_gitflow import repo as git_repo
from test_workbench import git
from test_mercurial import repo as hg_repo
import test_web_e2e_more as e2e

page = e2e.page
repo = hg_repo
CHECK = "dialog.querySelector('.tree-cleanup input')"
CANCEL = "dialog.querySelector('.row .btn:not(.danger)').click()"
DELETE = "dialog.querySelector('.row .danger').click()"


def start(tmp_path):
    main = tmp_path / 'Project'
    main.mkdir()
    git_repo(main)
    target = gitflow.new_worktree(main, 'feature/search')
    d = saved(target, '搜索面板优化', 30, worktree={'project': main, 'branch': 'feature/search'})
    return main, target, d


def ask(page, d, *, linked=True):
    page.eval(f'''document.querySelector('.tree-row[data-sid="{d.name}"]').dispatchEvent(
      new MouseEvent('contextmenu', {{bubbles: true, cancelable: true}}))''')
    page.eval("[...document.querySelectorAll('.pop button')].at(-1).click()")
    page.wait_for("dialog.open && !!dialog.querySelector('.tree-cleanup')")
    if linked:
        page.wait_for(f'!!{CHECK}')
    else:
        page.wait_for("dialog.querySelector('.tree-cleanup').childElementCount === 0")
    assert page.eval("document.querySelectorAll('dialog[open]').length") == 1


def tree(page, d):
    page.eval("$('tree-view').click()")
    page.wait_for(f'''!!document.querySelector('.tree-row[data-sid="{d.name}"]')''')


def test_tree_only_cancel_default_and_children_survive(tmp_path, page):
    main, target, d = start(tmp_path)
    (main / '.git/info/exclude').write_text('*.pyc\n')
    (target / 'cache.pyc').write_text('cache')
    child = saved(main, 'Child', 22, d.name)
    model = FakeResponses([])
    httpd, _ = e2e.serve(main, model.url, page)
    try:
        page.eval(f"void deleteSession('{d.name}', 'List')")
        page.wait_for('dialog.open')
        assert not page.eval("Boolean(dialog.querySelector('.tree-cleanup'))")
        page.eval(CANCEL)
        tree(page, d)
        ask(page, child, linked=False)
        assert not page.eval(f'Boolean({CHECK})')
        page.eval(CANCEL)
        ask(page, d)
        assert page.eval(f'!{CHECK}.checked && !{CHECK}.disabled')
        text = page.eval('dialog.innerText')
        assert 'feature/search' in text and str(target) in text and 'moved up one level' in text
        assert 'Git-ignored files will be deleted' in text
        page.eval(f'{CHECK}.click(); freehandLanguage("zh")')
        page.wait_for("dialog.innerText.includes('Git 忽略的文件会随工作树一起删除。')")
        review_screenshots(page, 'git-ignored-cleanup')
        page.eval(CANCEL)
        page.eval('freehandLanguage("en")')
        assert d.exists() and target.is_dir()
        ask(page, d)
        assert not page.eval(f'{CHECK}.checked')
        page.eval(DELETE)
        page.wait_for(f"view.overview.projects[0].sessions.length === 1 && "
                      f"view.overview.projects[0].sessions[0].id === '{child.name}'")
        assert not page.eval('view.overview.projects[0].sessions[0].parent')
        assert child.exists() and target.is_dir() and not d.exists()
        assert not page.exceptions
    finally:
        e2e.stop(httpd, model)


def test_confirm_external_git_checkout(tmp_path, page):
    main, target = tmp_path / 'Project', tmp_path / 'Project-checkout-config'
    main.mkdir()
    git_repo(main)
    git(main, 'worktree', 'add', '-b', 'checkout-config', str(target))
    d = saved(target, '对话json', 1, worktree={'project': main, 'branch': 'checkout-config'})
    model = FakeResponses([])
    httpd, _ = e2e.serve(main, model.url, page)
    try:
        tree(page, d)
        ask(page, d)
        assert page.eval(f'!{CHECK}.disabled && !{CHECK}.checked')
        assert str(target) in page.eval('dialog.innerText')
        page.eval(f'{CHECK}.click(); freehandLanguage("zh")')
        page.wait_for("dialog.innerText.includes('同时删除关联的工作树')")
        review_screenshots(page, 'external-git-cleanup')
        page.eval(DELETE)
        page.wait_for("[...document.querySelectorAll('.toast')].some(t => t.innerText.includes('工作树已删除'))")
        assert main.is_dir() and not target.exists() and not d.exists() and not page.exceptions
    finally:
        e2e.stop(httpd, model)


def test_occupants_scroll_jump_archived_and_recheck(tmp_path, page):
    main, target, d = start(tmp_path)
    titles = ['检索接口联调', '交互细节复核', '搜索空状态', '无障碍检查', '整理变更记录', '移动端适配',
              '历史结果排序', '快捷键检查', '搜索框样式', '初版交互草稿']
    occupants = [saved(target, title, i + 1, d.name, worktree={'project': main, 'branch': 'feature/search'})
                 for i, title in enumerate(titles)]
    archived = occupants[-1]
    session.set_flag(archived, 'archived', True)
    model = FakeResponses([])
    httpd, hub = e2e.serve(main, model.url, page)
    active = hub.controller(occupants[0].name)
    active.busy = True
    try:
        tree(page, d)
        page.eval(f'''document.querySelector('.tree-row[data-sid="{d.name}"]').focus()''')
        e2e.key(page, 'ArrowLeft', 'ArrowLeft', 37)
        page.eval("freehandLanguage('zh')")
        ask(page, d)
        page.wait_for("dialog.innerText.includes('同时删除关联的工作树') && dialog.innerText.includes('已归档')")
        assert page.eval(f'{CHECK}.disabled && !{CHECK}.checked')
        assert page.eval("dialog.querySelector('.tree-usage span').textContent") == str(len(titles))
        assert page.eval('''(() => {
          const list = dialog.querySelector('.tree-occupants');
          return list.scrollHeight > list.clientHeight && getComputedStyle(list).overflowY === 'auto';
        })()''')
        names = page.eval("[...dialog.querySelectorAll('.tree-occupants .raw')].map(n => n.textContent)")
        assert sorted(names) == sorted(titles)
        assert all(s in page.eval('dialog.innerText') for s in ['运行中', '空闲', '已归档'])
        page.eval("dialog.querySelector('.tree-occupants button:last-child').click()")
        page.wait_for(f"!dialog.open && view.session === '{archived.name}' && view.state?.archived")
        assert all(folder.exists() for folder in [d, target, *occupants])
        ask(page, d)
        active.busy = False
        for folder in occupants:
            hub.remove(folder.name)
        page.eval("dialog.querySelector('.tree-usage button').click()")
        page.wait_for(f'!!{CHECK} && !{CHECK}.disabled')
        assert not page.eval(f'{CHECK}.checked')
        page.eval(f'{CHECK}.click(); {DELETE}')
        page.wait_for("[...document.querySelectorAll('.toast')].some(t => t.innerText.includes('工作树已删除'))")
        assert not d.exists() and not target.exists() and main.exists()
        assert not page.exceptions
    finally:
        active.busy = False
        e2e.stop(httpd, model)


def test_checked_change_is_reported_not_downgraded(tmp_path, page):
    main, target, d = start(tmp_path)
    model = FakeResponses([])
    httpd, _ = e2e.serve(main, model.url, page)
    try:
        tree(page, d)
        ask(page, d)
        page.eval(f'{CHECK}.click()')
        (target / 'pending').write_text('untracked')
        page.eval(DELETE)
        page.wait_for("$('notice').innerText.includes('untracked')")
        assert d.exists() and target.exists() and page.eval('!view.deleting')
        ask(page, d)
        assert page.eval(f'{CHECK}.disabled') and 'untracked' in page.eval('dialog.innerText')
        assert not page.exceptions
    finally:
        e2e.stop(httpd, model)


def test_delete_trusted_external_share_with_conversation(repo, page, system_trash):
    from freehand.vcs import hg
    target = repo.with_name('external-share')
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(target))
    session.set_trust(repo, True)
    session.set_trust(target, True)
    d = saved(target, '外部工作树', 1, worktree={'project': repo, 'branch': 'default'})
    model = FakeResponses([])
    httpd, _ = e2e.serve(repo, model.url, page)
    try:
        page.eval("freehandLanguage('zh')")
        tree(page, d)
        ask(page, d)
        assert page.eval(f'!{CHECK}.disabled && !{CHECK}.checked')
        page.wait_for("dialog.innerText.includes('系统废纸篓')")
        page.eval(f'{CHECK}.click()')
        review_screenshots(page, 'external-hg-conversation')
        page.eval(DELETE)
        page.wait_for("[...document.querySelectorAll('.toast')].some(t => t.innerText.includes('工作树已删除'))")
        assert (system_trash / target.name / 'code').exists() and (repo / 'code').exists()
        assert not d.exists() and not target.exists() and not page.exceptions
    finally:
        e2e.stop(httpd, model)


def test_hg_unmerged_commit_in_another_share_allows_cleanup(repo, page):
    from pathlib import Path
    from freehand import hgshares
    from freehand.vcs import hg
    session.set_trust(repo, True)
    d = hgshares.bind(repo, {'vcs': 'hg', 'branch': 'docs'})
    session.set_title(d, '文档整理')
    (d / 'messages.json').write_text('[{"time":3}]')
    other = repo.parent / 'other'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(other))
    (other / 'code').write_text('unrelated')
    hg(other, 'commit', '-m', 'unrelated')
    model = FakeResponses([])
    httpd, _ = e2e.serve(repo, model.url, page)
    try:
        page.eval("freehandLanguage('zh')")
        tree(page, d)
        ask(page, d)
        assert page.eval(f'!{CHECK}.disabled && !{CHECK}.checked')
        page.eval(f'{CHECK}.click()')
        assert page.eval(f'{CHECK}.checked')
        review_screenshots(page, 'hg-share-cleanup')
        page.eval(CANCEL)
        assert d.exists() and Path(session.info(d)['cwd']).is_dir() and not page.exceptions
    finally:
        e2e.stop(httpd, model)


def test_hg_bookmark_and_occupied_conversation_only(repo, page):
    from freehand import hgshares
    session.set_trust(repo, True)
    d = hgshares.bind(repo, {'vcs': 'hg', 'branch': 'docs'})
    session.set_title(d, 'Docs')
    (d / 'messages.json').write_text('[{"time":3}]')
    target = session.info(d)['cwd']
    other = hgshares.bind(repo, {'vcs': 'hg', 'path': target})
    session.set_title(other, 'Review notes')
    model = FakeResponses([])
    httpd, hub = e2e.serve(repo, model.url, page)
    try:
        tree(page, d)
        ask(page, d)
        assert page.eval(f'{CHECK}.disabled && !{CHECK}.checked')
        text = page.eval('dialog.innerText')
        assert 'Hg bookmark' in text and 'docs' in text and target in text and 'Review notes' in text
        page.eval(DELETE)
        page.wait_for("Boolean(document.querySelector('.toast button'))")
        assert not d.exists() and other.is_dir() and hub.controller(other.name).cwd.is_dir()
        assert not page.exceptions
    finally:
        e2e.stop(httpd, model)
