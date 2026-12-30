"""Reopening a cached conversation after another process changed its checkout."""
from contextlib import contextmanager
import json

from browser_ui import refresh_worktrees
from freehand import session
from freehand.vcs import hg
from test_gitflow import linked, repo as git_repo, switch
from test_mercurial import repo as hg_repo, client as hg_client
from test_web_e2e import chrome_page as page_fixture
from test_web_workbench import start
from test_workbench import client as git_client, create, get, git, post

client = git_client
repo = hg_repo
mercurial = hg_client
chrome_page = page_fixture


def saved(c, target, branch=None):
    for filename, key in [('config.json', 'workdir'), ('session.json', 'cwd')]:
        path = c.dir / filename
        record = json.loads(path.read_text())
        record[key] = str(target)
        if key == 'cwd':
            if branch:
                record['worktree'] = {'branch': branch, 'base': ''}
            else:
                record.pop('worktree', None)
        session._atomic_write_json(path, record)


def reopen(client, sid):
    status, result = client.request(f'/api/sessions/{sid}?page=recent')
    assert status == 200, result
    return result['state']['cwd']


def test_reopen_saved_worktree_keeps_agent_listeners_and_history(client):
    root, target, sid = linked(client)
    c = client.hub.controller(sid)
    agent = c.agent
    events = []
    c.listeners.append(events.append)
    saved(c, target, 'feature/native')
    files = [c.dir / name for name in ('config.json', 'session.json', 'transcript.json')]
    stamps = [p.stat().st_mtime_ns for p in files if p.exists()]
    assert reopen(client, sid) == str(target)
    assert c is client.hub.controller(sid) and c.agent is agent
    assert c.snaps.workdir == target and c.agent.cfg['workdir'] == str(target)
    assert c.shell('pwd', share=False)['output'].strip() == str(target)
    assert get(client, 'git-summary', sid, pr=0)[1]['branch'] == 'feature/native'
    assert get(client, 'git', sid)[1]['root'] == str(target)
    assert reopen(client, sid) == str(target)
    assert [e['state']['cwd'] for e in events if e['type'] == 'worktree'] == [str(target)]
    assert [p.stat().st_mtime_ns for p in files if p.exists()] == stamps
    saved(c, root)
    assert reopen(client, sid) == str(root) and c.snaps.workdir == root


def test_reopen_rechecks_binding_after_taking_session_lock(client, monkeypatch):
    root, target, sid = linked(client)
    c = client.hub.controller(sid)
    saved(c, target, 'feature/native')
    lock = c.agent._session_lock

    @contextmanager
    def changed_before_lock():
        # Another process completed a second move after the initial worktree lookup.
        saved(c, root)
        with lock():
            yield

    monkeypatch.setattr(c.agent, '_session_lock', changed_before_lock)
    assert client.request(f'/api/sessions/{sid}')[0] == 409
    assert c.cwd == c.snaps.workdir == root and c.agent.cfg['workdir'] == str(root)
    assert session.info(c.dir)['cwd'] == json.loads((c.dir / 'config.json').read_text())['workdir'] == str(root)


def test_reopen_isolates_legacy_checkpoints(client):
    root, target, sid = linked(client)
    c = client.hub.controller(sid)
    commit = c.snaps.checkpoint('before move')
    assert commit
    legacy, = c.snaps.entries()
    legacy.pop('workdir')
    session._atomic_write_json(c.snaps.index, [legacy])
    saved(c, target, 'feature/native')
    assert reopen(client, sid) == str(target) and not c.snaps.entries()
    assert c.snaps.checkpoint('after move')
    saved(c, root)
    assert reopen(client, sid) == str(root)
    assert [entry['commit'] for entry in c.snaps.entries()] == [commit]


def test_reopen_defers_busy_and_rejects_invalid_or_partial_bindings(client, tmp_path):
    root, target, sid = linked(client)
    c = client.hub.controller(sid)
    saved(c, target, 'feature/native')
    c.busy = True
    assert reopen(client, sid) == str(root)
    c.busy = False
    url = f'/api/sessions/{sid}'
    with c.agent._session_lock():
        assert client.request(url)[0] == 409
    status, term = post(client, 'terminal', sid, action='start')
    assert status == 200 and client.request(url)[0] == 409
    assert post(client, 'terminal', sid, action='close', id=term['id'])[0] == 200
    config = c.dir / 'config.json'
    session._atomic_write_json(config, dict(json.loads(config.read_text()), workdir=str(root)))
    assert client.request(url)[0] == 409
    other = tmp_path / 'other'
    other.mkdir()
    git_repo(other)
    saved(c, other, 'main')
    assert client.request(url)[0] == 409
    assert c.cwd == root and c.agent.cfg['workdir'] == str(root) and c.snaps.workdir == root
    saved(c, target, 'feature/native')
    session.set_trust(target, False)
    assert client.request(url)[0] == 409 and c.cwd == root
    session.set_trust(target, True)
    assert reopen(client, sid) == str(target)


def test_reopen_trusted_native_share(mercurial, repo, tmp_path):
    sid = create(mercurial)
    c = mercurial.hub.controller(sid)
    target = tmp_path / '外部 Share'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(target))
    hg(target, 'branch', '测试')
    saved(c, target, '测试')
    assert mercurial.request(f'/api/sessions/{sid}')[0] == 409
    assert c.cwd == repo and session.trust(target) is None
    session.set_trust(target, True)
    assert reopen(mercurial, sid) == str(target)
    assert get(mercurial, 'git-summary', sid)[1]['branch'] == '测试'
    data = get(mercurial, 'git', sid)[1]
    assert [w['branch'] for w in data['worktrees'] if w['path'] == data['root']] == ['测试']
    saved(c, repo)
    assert reopen(mercurial, sid) == str(repo)


def another_conversation(client):
    sid = create(client)
    client.hub.controller(sid).save_messages([{'time': 2, 'text': 'another'}])
    return sid


def click_checkout(page, sid, folder, branch, vcs, expected=None):
    row = f"document.querySelector('#sessions [data-menu=\"session:{sid}\"]')?.closest('.row')"
    page.wait_for(f'Boolean({row})')
    page.eval(f'{row}.click()')
    page.wait_for(f'view.state?.id === {sid!r} && view.state.cwd === {str(folder)!r}')
    chip = "document.querySelector('.chip.branch')"
    current = f"document.querySelector('.{vcs}-worktree button:disabled')"
    page.wait_for(f"{chip}?.checkVisibility() && {chip}.textContent.includes('{expected or branch}')")
    if expected:
        page.wait_for(f"!!{chip}.querySelector('.branch-warning') && {chip}.title.includes('{branch}')")
    if expected:
        refresh_worktrees(page)
    page.wait_for(f"{current}?.closest('.card')?.textContent.includes('{branch}')")
    assert page.eval(f'{current}.textContent') in ('Current', '当前')
    assert page.eval("document.querySelector('.wb-tabs .on[data-name=Worktrees]').checkVisibility()")


def test_reopen_refreshes_composer_and_visible_worktrees(client, chrome_page):
    root, target, sid = linked(client)
    page = chrome_page
    client.hub.controller(sid).save_messages([{'time': 1, 'text': 'offline'}])
    other = another_conversation(client)
    start(page, client, sid)
    page.eval("freehandPanels.openPanel('git', {worktrees: true})")
    refresh_worktrees(page)
    page.wait_for("document.querySelectorAll('.git-worktree').length === 2")
    page.eval("input.value = 'keep draft'")
    saved(client.hub.controller(sid), target, 'feature/native')
    click_checkout(page, sid, target, 'feature/native', 'git')
    assert page.eval('input.value') == 'keep draft'
    git(target, 'switch', '-c', 'renamed')
    click_checkout(page, sid, target, 'renamed', 'git', 'feature/native')
    click_checkout(page, other, root, 'main', 'git')
    click_checkout(page, sid, target, 'renamed', 'git', 'feature/native')
    page.eval("freehandLanguage('zh')")
    page.wait_for("document.querySelector('.chip.branch').title.includes('实际分支：renamed')")
    assert page.eval('input.value') == 'keep draft'
    assert git(root, 'branch', '--show-current').strip() == 'main'
    assert not page.exceptions


def test_click_reloads_registered_hg_share_in_both_views(mercurial, repo, tmp_path, chrome_page):
    sid = create(mercurial)
    c = mercurial.hub.controller(sid)
    c.save_messages([{'time': 1, 'text': 'offline'}])
    target = tmp_path / 'shared copy'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(target))
    hg(target, 'branch', '网络')
    session.set_trust(target, True)
    assert post(mercurial, 'git', sid, action='worktree-register', path=str(target))[0] == 200
    other = another_conversation(mercurial)
    page = chrome_page
    start(page, mercurial, sid)
    page.eval("freehandPanels.openPanel('git', {worktrees: true})")
    refresh_worktrees(page)
    page.wait_for("document.querySelectorAll('.hg-worktree').length === 2")
    saved(c, target, '网络')
    click_checkout(page, sid, target, '网络', 'hg')
    hg(target, 'branch', '离线')
    click_checkout(page, sid, target, '离线', 'hg', '网络')
    click_checkout(page, other, repo, 'default', 'hg')
    click_checkout(page, sid, target, '离线', 'hg', '网络')
    assert hg(repo, 'branch').strip() == 'default'
    assert not page.exceptions


def test_branch_preview_checks_once_and_ignores_a_late_reply_after_switching(client, chrome_page):
    root, target, sid = linked(client)
    assert switch(client, sid, root, target)[0] == 200
    git(target, 'switch', '-c', 'renamed')
    page, other = chrome_page, another_conversation(client)
    start(page, client, other)
    page.eval("freehandPanels.openPanel('git', {worktrees: true})")
    refresh_worktrees(page)
    # Hold only the live branch response. Neither the saved label nor the panel should wait for it.
    page.eval('''window.checks = []; window.scans = 0;
        const read = api;
        api = async (url, ...args) => {
          if (url.includes('/workbench/git-summary?')) scans++;
          const hold = url.includes('picker=current') && checks.push(view.session) === 1;
          const data = await read(url, ...args);
          if (hold) await new Promise(done => window.releaseCheck = done);
          return data;
        };''')
    page.eval(f"openSession('{sid}')")
    page.wait_for("!!window.releaseCheck && !!document.querySelector('.git-worktree')")
    chip = "document.querySelector('.chip.branch')"
    assert page.eval(f"{chip}.textContent === 'feature/native' && !{chip}.querySelector('.branch-warning')")
    page.eval("freehandLanguage('zh')")
    page.eval('freehandPanels.checkBranch(); true')
    assert page.eval('[checks, scans]') == [[sid], 0]
    page.eval(f"openSession('{other}')")
    page.wait_for(f"{chip}.textContent === 'main' && checks.includes('{other}')")
    page.eval('releaseCheck(); new Promise(done => requestAnimationFrame(() => done(true)))')
    assert page.eval(f"{chip}.textContent === 'main' && !{chip}.querySelector('.branch-warning')")
    assert not page.exceptions
