"""Checkout pins are tested with local, disposable repositories and an isolated service."""
import json
import shlex
import threading

import pytest

from fakes import call
from freehand import checkout_lock as pins, gitflow, hgflow, session, tree_delete
from freehand.vcs import hg
from freehand.workbench import WorkbenchError
from test_gitflow import repo as git_repo, switch
from test_mercurial import client as hg_client, repo as hg_repo
from test_workbench import client as git_client, create, get, git, post

from test_workspace_context import model as fake_model, send_turn

model = fake_model
client = git_client
mercurial = hg_client
repo = hg_repo


def state(client, sid):
    status, result = client.request('/api/checkout-lock?session=' + sid)
    assert status == 200, result
    return result


def write(client, **data):
    return client.request('/api/checkout-lock', data, headers={'Origin': client.base, 'Sec-Fetch-Site': 'same-origin'})


def change(client, sid, action='lock', *, status=200, before=None):
    version = (before or state(client, sid))['version']
    code, result = write(client, session=sid, action=action, version=version)
    assert status == code, result
    return result


@pytest.fixture
def main(client):
    git_repo(client.hub.cwd)
    return client.hub.cwd


def test_private_lock_stale_window_and_independent_worktree(client, main):
    sid, other = create(client), create(client)
    target = gitflow.new_worktree(main, 'feature/native')
    assert not state(client, sid)['target']
    assert client.request('/api/checkout-lock', {'auto': True})[0] == 403
    first = change(client, sid)
    assert first['target']['branch'] == 'main'
    assert post(client, 'git', sid, action='branch', branch='no')[0] == 409
    assert post(client, 'git', other, action='branch', branch='peer')[0] == 200
    assert state(client, sid)['drift'] and not state(client, other)['drift']
    assert state(client, sid)['target'] == first['target']
    assert switch(client, sid, main, target)[0] == 409
    assert switch(client, other, main, target)[0] == 200
    assert post(client, 'git', other, action='branch', branch='ok')[0] == 200
    assert git(target, 'branch', '--show-current').strip() == 'ok'
    assert not state(client, other)['target']
    change(client, sid, 'unlock')
    change(client, sid)
    change(client, sid, 'unlock', before=first, status=409)
    assert get(client, 'git', other)[1]['occupancy'][str(main)]['users'][0]['id'] == sid
    change(client, sid, 'unlock')
    assert post(client, 'git', sid, action='branch', branch='allowed')[0] == 200


def test_malformed_peer_record_never_blocks_other_sessions(client, main):
    owner, peer = create(client), create(client)
    folder = client.hub.controller(owner).dir
    (folder / pins.FILE).write_text('invalid', encoding='utf-8')
    with pytest.raises(WorkbenchError, match='Cannot verify'):
        pins.check(main, folder)
    assert post(client, 'git', peer, action='branch', branch='independent')[0] == 200
    assert change(client, peer)['target']['branch'] == 'independent'
    users = get(client, 'git', peer)[1]['occupancy'][str(main)]['users']
    assert {user['id'] for user in users} == {owner, peer}


def test_auto_children_archive_and_restore(client, main):
    assert client.request('/api/checkout-lock')[1] == {'level': 'none', 'task': 'worktree'}
    assert write(client, level='all') == (200, {'level': 'all', 'task': 'all'})
    c = client.hub.create(main)
    sid = c.dir.name
    assert state(client, sid)['target']
    assert 'checkout' not in json.loads((c.dir / 'config.json').read_text())
    child = session.create(main, interactive=True, metadata={'tree_parent': sid})
    assert not pins.pinned(child)
    session.set_flag(c.dir, 'archived', True)
    assert not state(client, child.name)['target'] and state(client, sid)['level'] == 'all'
    client.hub.remove(sid)
    assert not pins.pinned(session.sessions_dir() / sid)
    git(main, 'switch', '-c', 'elsewhere')
    assert post(client, 'restore', id=sid)[0] == 200
    restored = state(client, sid)
    assert restored['pending'] and restored['drift'] and restored['target']['branch'] == 'main'
    assert change(client, sid, 'relock')['target']['branch'] == 'elsewhere'
    client.hub.remove(sid)
    assert post(client, 'restore', id=sid)[0] == 200
    assert not state(client, sid)['drift'] and pins.pinned(c.dir)


def test_git_detached_replaced_repository_and_external_change(client, main):
    sid = create(client)
    git(main, 'switch', '--detach')
    assert 'Detached' in change(client, sid, status=409)['error']
    git(main, 'switch', 'main')
    before = state(client, sid)
    git(main, 'switch', '-c', 'external')
    change(client, sid, status=409, before=before)
    change(client, sid)
    git(main, 'commit', '--allow-empty', '-m', 'ok')
    assert not state(client, sid)['drift']
    main.rename(main.with_name('original'))
    main.mkdir()
    git_repo(main)
    git(main, 'switch', '-c', 'external')
    client.hub.controllers.pop(sid)
    assert state(client, sid)['drift']
    assert post(client, 'git', sid, action='commit-all', message='no')[0] == 409
    assert not change(client, sid, 'relock')['drift']


def test_concurrent_switch_and_lock(client, main, monkeypatch):
    from freehand import workbench
    sid, other = create(client), create(client)
    before = state(client, sid)
    entered, release = threading.Event(), threading.Event()
    original = workbench.git

    def delay(cwd, *args, **kwargs):
        if args[0] == 'switch':
            entered.set()
            assert release.wait(10)
        return original(cwd, *args, **kwargs)

    monkeypatch.setattr(workbench, 'git', delay)
    result = []
    worker = threading.Thread(target=lambda: result.append(post(client, 'git', other, action='branch', branch='new')))
    worker.start()
    try:
        assert entered.wait(10)
        assert not state(client, sid)['target']
    finally:
        release.set()
        worker.join(10)
    assert result[0][0] == 200
    change(client, sid, status=409, before=before)
    assert not pins.pinned(session.sessions_dir() / sid)


def test_lock_survives_failed_trash_and_blocks_cleanup(client, main, monkeypatch):
    c = client.hub.create(main, {'branch': 'locked'})
    sid = c.dir.name
    consent = tree_delete.preview(client.hub, sid)['confirmation']
    change(client, sid)
    assert 'confirmation' not in tree_delete.preview(client.hub, sid)
    with pytest.raises(WorkbenchError, match='locked'):
        tree_delete.remove(client.hub, c, consent)
    with monkeypatch.context() as patch:
        def fail(*args):
            raise OSError('disk')
        patch.setattr('freehand.server.shutil.move', fail)
        with pytest.raises(OSError):
            client.hub.remove(sid)
    assert pins.pinned(c.dir) and c.cwd.exists()
    client.hub.remove(sid)
    assert not c.dir.exists() and c.cwd.exists()


def bash(c, cmd):
    c.agent.meta['turn'] += 1
    return c.agent.tool_bash({'command': cmd}, 1)


def test_native_commands_keep_user_hooks_without_parsing_other_checkout(client, main):
    owner = client.hub.create(main)
    peer = client.hub.create(main, {'branch': 'sibling'})
    calls = []
    peer.agent.pre_bash_hook = lambda cmd: calls.append(cmd)
    peer.agent.post_bash_hook = lambda cmd, rc, dt: calls.append(rc)
    change(client, owner.dir.name)
    cmd = f'git -C {shlex.quote(str(main))} switch -c peer'
    assert '[exit 0,' in bash(peer, cmd)
    assert calls == [cmd, 0]
    assert state(client, owner.dir.name)['drift'] and not state(client, peer.dir.name)['drift']
    assert '[exit 0,' in bash(peer, 'git branch -m peer renamed')
    assert git(main, 'branch', '--show-current').strip() == 'renamed'


def test_hg_named_branch_active_bookmark_and_commit(mercurial, repo):
    client = mercurial
    hg(repo, 'bookmark', 'topic')
    sid, other = create(client), create(client)
    c = client.hub.controller(sid)
    here = hgflow.current(repo)
    assert change(client, sid)['target']['bookmark'] == 'topic'
    for action in ('branch-create', 'bookmark-create', 'bookmark-deactivate', 'bookmark-activate', 'bookmark-rename'):
        code, _ = post(client, 'git', sid, action=action, old='topic', name='no', node=here['node'], confirm=True)
        assert code == 409
    (repo / 'code').write_text('edited')
    assert post(client, 'git', sid, action='commit', message='edit')[0] == 200
    assert not state(client, sid)['drift']
    assert '[exit 0,' in bash(client.hub.controller(other), 'hg bookmark --inactive')
    assert state(client, sid)['drift']
    change(client, sid, 'relock')
    hg(repo, 'branch', 'pending')
    assert state(client, sid)['drift']
    change(client, sid, 'unlock')
    assert '[exit 0,' in bash(c, 'hg branch allowed')


def test_native_model_switch_does_not_change_the_saved_pin(client, main, model):
    c = client.hub.create(main)
    before = change(client, c.dir.name)
    model.script[0] = [call('bash', 1, command='git switch -c native'), call('bash', 2, command='touch after')]
    send_turn(c, 'switch branches')
    assert git(main, 'branch', '--show-current').strip() == 'native'
    assert (main / 'after').exists() and c.cwd == main
    status = state(client, c.dir.name)
    assert status['drift'] and status['target'] == before['target']


def test_can_enter_peer_tree_without_overriding_official_deletion_check(client, main):
    c = client.hub.create(main, {'branch': 'held'})
    sid = create(client)
    change(client, c.dir.name)
    source = client.hub.controller(sid)
    assert post(client, 'git', sid, action='worktree-remove', path=str(c.cwd), confirm=True)[0] == 409
    git(c.cwd, 'switch', '-c', 'outside')
    assert switch(client, sid, main, c.cwd, 'outside')[0] == 200
    assert source.cwd == c.cwd and state(client, c.dir.name)['drift']
    assert not state(client, sid)['drift']


def test_hg_bound_share_remains_protected_from_ui_removal(mercurial, repo):
    from test_hgshares import share
    client = mercurial
    sid = create(client)
    c = share(client, branch='pinned')
    change(client, c.dir.name)
    assert post(client, 'git', sid, action='worktree-remove', path=str(c.cwd), confirm=True)[0] == 409
    assert c.cwd.exists() and state(client, c.dir.name)['target']['bookmark'] == 'pinned'
    assert 'confirmation' not in tree_delete.preview(client.hub, c.dir.name)


def level(client, sid, value, status=200, before=None):
    code, result = write(client, session=sid, action='set', level=value,
                         version=(before or state(client, sid))['version'])
    assert code == status, result
    if code == 200:
        assert result['level'] == value
    return result


def test_worktree_lock_independent_levels_and_detached(client, main):
    sid, peer, free = create(client), create(client), create(client)
    c = client.hub.controller(sid)
    tree = gitflow.new_worktree(main, 'feature/native')
    first = level(client, sid, 'worktree')
    assert 'branch' not in first['target'] and first['level'] == 'worktree'
    assert switch(client, sid, main, tree)[0] == 409
    assert post(client, 'git', peer, action='branch', branch='other')[0] == 200
    assert '[exit 0,' in bash(c, 'git branch -m renamed && git switch --detach')
    assert 'Detached' in level(client, sid, 'all', 409)['error']
    assert state(client, sid)['level'] == 'worktree' and pins.matches(c.dir, main)
    assert '[exit 0,' in bash(c, 'git switch renamed')
    assert level(client, sid, 'all')['target']['branch'] == 'renamed'
    level(client, peer, 'all')
    level(client, sid, 'worktree')
    assert '[exit 0,' in bash(c, 'git branch -m renamed-again')
    assert post(client, 'git', free, action='switch', branch='main')[0] == 200
    assert state(client, peer)['drift'] and not state(client, sid)['drift']
    assert switch(client, free, main, tree)[0] == 200
    assert not level(client, sid, 'none')['target']
    assert not level(client, peer, 'worktree')['drift']


def test_legacy_lock_defaults_reopen_and_drift_downgrade(client, main):
    from freehand.runtime import auth
    defaults = auth.home() / 'checkout-defaults.json'
    for value in (False, True):
        defaults.write_text(json.dumps({'auto': value}))
        expected = 'all' if value else 'none'
        assert pins.default_level(task=True) == pins.default_level() == expected
    sid = create(client)
    folder = client.hub.controller(sid).dir
    record = json.loads((folder / pins.FILE).read_text())
    del record['level']
    (folder / pins.FILE).write_text(json.dumps(record))
    assert write(client, level='none')[1]['task'] == 'none'
    assert not pins.pinned(client.hub.create(main).dir)
    client.hub.controllers.pop(sid)
    old = state(client, sid)
    assert old['level'] == 'all'
    git(main, 'switch', '-c', 'external')
    level(client, sid, 'worktree', 409, before=old)
    assert state(client, sid)['drift']
    assert not level(client, sid, 'worktree')['drift']
    client.hub.remove(sid)
    git(main, 'switch', 'main')
    assert post(client, 'restore', id=sid)[0] == 200
    assert pins.matches(folder, main) and not state(client, sid)['drift']
    level(client, sid, 'all')
    main.rename(main.with_name('original'))
    main.mkdir()
    git_repo(main)
    assert not state(client, sid)['canDowngrade']
    level(client, sid, 'worktree', 409)
    assert state(client, sid)['drift']
    assert not change(client, sid, 'relock')['drift']


def test_worktree_hg_bookmarks_and_named_branch(mercurial, repo):
    client = mercurial
    sid, peer = create(client), create(client)
    c = client.hub.controller(sid)
    level(client, sid, 'worktree')
    assert '[exit 0,' in bash(c, 'hg bookmark active && hg book -m active new')
    here = hgflow.current(repo)
    assert post(client, 'git', peer, action='bookmark-deactivate', old='new', node=here['node'], confirm=True)[0] == 200
    assert '[exit 0,' in bash(c, 'hg branch feature')
    assert not state(client, sid)['drift']
    assert level(client, peer, 'all')['target']['branch'] == 'feature'
    assert '[exit 0,' in bash(c, 'hg up new')
    assert state(client, peer)['drift'] and not state(client, sid)['drift']
    assert not level(client, peer, 'worktree')['drift']


def test_bisect_log_is_read_only_under_full_lock(client, main):
    git(main, 'commit', '--allow-empty', '-m', 'middle')
    git(main, 'commit', '--allow-empty', '-m', 'last')
    git(main, 'bisect', 'start', '--no-checkout', 'HEAD', 'HEAD~2')
    c = client.hub.create(main)
    level(client, c.dir.name, 'all')
    assert '[exit 0,' in bash(c, 'git bisect log')
    assert not state(client, c.dir.name)['drift']


def test_native_unshare_from_subdirectory_only_marks_owner_drift(mercurial, repo):
    from test_hgshares import share
    held = share(mercurial, branch='held')
    child = held.cwd / 'subdir'
    child.mkdir()
    level(mercurial, held.dir.name, 'worktree')
    other = mercurial.hub.create(repo)
    command = f'hg --config extensions.share= --cwd {shlex.quote(str(child))} unshare'
    assert '[exit 0,' in bash(other, command)
    assert not (held.cwd / '.hg/sharedpath').exists() and state(mercurial, held.dir.name)['drift']
