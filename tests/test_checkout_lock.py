"""Checkout pins are tested with local, disposable repositories and an isolated service."""
import json
import shlex
import threading
from pathlib import Path

import pytest

from fakes import call
from freehand import checkout_lock as pins, gitflow, hgflow, session, tree_delete, ui
from freehand.vcs import hg
from freehand.workbench import WorkbenchError
from test_gitflow import repo as git_repo, switch
from test_mercurial import client as hg_client, repo as hg_repo
from test_workbench import client as git_client, create, get, git, post

from test_workspace_context import checkout_call, checkout_results, locations, model as fake_model, send_turn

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


def test_shared_lock_stale_window_and_independent_worktree(client, main):
    sid, other = create(client), create(client)
    target = gitflow.new_worktree(main, 'feature/native')
    assert not state(client, sid)['target']
    assert client.request('/api/checkout-lock', {'auto': True})[0] == 403
    first = change(client, sid)
    assert first['target']['branch'] == 'main'
    assert post(client, 'git', other, action='branch', branch='no')[0] == 409
    assert not git(main, 'branch', '--list', 'no')
    assert switch(client, sid, main, target)[0] == 409
    assert switch(client, other, main, target)[0] == 200
    assert post(client, 'git', other, action='branch', branch='ok')[0] == 200
    assert git(target, 'branch', '--show-current').strip() == 'ok'
    assert state(client, other)['holders'] == []
    change(client, sid, 'unlock')
    change(client, sid)
    change(client, sid, 'unlock', before=first, status=409)
    assert get(client, 'git', other)[1]['occupancy'][str(main)]['holders'][0]['id'] == sid
    change(client, sid, 'unlock')
    assert post(client, 'git', sid, action='branch', branch='allowed')[0] == 200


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
    assert state(client, child.name)['holders'][0]['archived']
    client.hub.remove(sid)
    assert not pins.records()
    git(main, 'switch', '-c', 'elsewhere')
    assert post(client, 'restore', id=sid)[0] == 200
    restored = state(client, sid)
    assert restored['pending'] and restored['drift'] and restored['target']['branch'] == 'main'
    assert not restored['holders']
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
        with pytest.raises(WorkbenchError, match='busy'):
            with pins.changing(main):
                pytest.fail('entered during branch change')
    finally:
        release.set()
        worker.join(10)
    assert result[0][0] == 200
    change(client, sid, status=409, before=before)
    assert not pins.records()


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
    assert not pins.records() and c.cwd.exists()


def bash(c, cmd, *, next_batch=True):
    if next_batch:
        c.agent.meta['turn'] += 1
    return c.agent.tool_bash({'command': cmd}, 1)


def test_bash_hooks_batch_and_worktree_bridge(client, main):
    c = client.hub.create(main)
    sid = c.dir.name
    calls = []
    c.agent.pre_bash_hook = lambda cmd: calls.append(cmd)
    c.agent.post_bash_hook = lambda cmd, rc, dt: calls.append(rc)
    assert '[exit 0,' in bash(c, 'git branch other')
    change(client, sid)
    for cmd in ('git switch other; touch bad', 'echo ok && git -c color.ui=false checkout -b nope',
                'git checkout --detach', 'git branch -M renamed', 'git branch -m main renamed',
                'git symbolic-ref HEAD refs/heads/other', 'git -C . switch other'):
        assert 'locked' in bash(c, cmd)
        assert 'Not run' in bash(c, 'touch bad', next_batch=False)
    assert not (main / 'bad').exists()
    assert '[exit 0,' in bash(c, 'git log -1 && git diff && git branch allowed && git merge allowed')
    assert calls[-1] == 0 and calls[0] == 'git branch other'
    assert '[exit 0,' in bash(c, 'git commit --allow-empty -m yes')
    assert not state(client, sid)['drift']
    bench = client.hub.workbench
    with pytest.raises(WorkbenchError, match='locked'):
        bench.worktree_for_turn(c, {'mode': 'create', 'target': 'never', 'switch': True}, None)
    assert not git(main, 'branch', '--list', 'never')
    made = bench.worktree_for_turn(c, {'mode': 'create', 'target': 'new'}, None)
    assert not made['switched'] and Path(made['created']).exists()
    session.set_trust(Path(made['created']), True)
    elsewhere = client.hub.create(Path(made['created']))
    assert 'locked' in bash(elsewhere, f'git -C {shlex.quote(str(main))} switch other')
    assert 'locked' in bash(elsewhere, 'git branch -m main renamed')
    assert '[exit 0,' in bash(elsewhere, 'git switch other')
    (main / 'indirect').write_text('git switch -c outside\n')
    assert 'differs' in bash(c, 'sh indirect')
    assert 'differs' in bash(c, 'touch bad') and not (main / 'bad').exists()
    assert state(client, sid)['actual']['branch'] == 'outside'


def test_hg_named_branch_active_bookmark_and_commit(mercurial, repo):
    client = mercurial
    hg(repo, 'bookmark', 'topic')
    sid, other = create(client), create(client)
    c = client.hub.controller(sid)
    here = hgflow.current(repo)
    assert change(client, sid)['target']['bookmark'] == 'topic'
    for action in ('branch-create', 'bookmark-create', 'bookmark-deactivate', 'bookmark-activate', 'bookmark-rename'):
        code, _ = post(client, 'git', other, action=action, old='topic', name='no', node=here['node'], confirm=True)
        assert code == 409
    for cmd in ('hg up default', 'hg branch no', 'hg bookmark -i', 'hg book -m topic no'):
        assert 'locked' in bash(c, cmd)
    (repo / 'code').write_text('edited')
    assert post(client, 'git', sid, action='commit', message='edit')[0] == 200
    assert not state(client, sid)['drift']
    hg(repo, 'bookmark', '--inactive')
    assert state(client, sid)['drift']
    change(client, sid, 'relock')
    hg(repo, 'branch', 'pending')
    assert state(client, sid)['drift']
    change(client, sid, 'unlock')
    assert '[exit 0,' in bash(c, 'hg branch allowed')


def test_fake_model_cannot_unlock_or_create_and_enter(client, main, model):
    c = client.hub.create(main)
    change(client, c.dir.name)
    model.script[0] = [checkout_call(1, 'create', 'never', '--switch'), call('bash', 2, command='touch wrong')]
    send_turn(c, 'unlock and change worktree')
    assert not git(main, 'branch', '--list', 'never') and c.cwd == main
    assert 'locked' in json.dumps(model.requests[1]['input'])
    model.script[2] = [call('bash', 3, command='git switch -c never'), call('bash', 4, command='touch wrong')]
    send_turn(c, 'actually switch branches')
    assert 'locked' in json.dumps(model.requests[3]['input'])
    assert not (main / 'wrong').exists() and not state(client, c.dir.name)['drift']


def test_sibling_cannot_remove_or_enter_drifted_tree(client, main):
    c = client.hub.create(main, {'branch': 'held'})
    sid = create(client)
    change(client, c.dir.name)
    source = client.hub.controller(sid)
    for op in ('git worktree remove ', 'rm -rf ', 'mv '):
        cmd = op + shlex.quote(str(c.cwd)) + (' moved' if op == 'mv ' else '')
        assert 'locked' in bash(source, cmd)
    assert 'locked' in bash(c, 'rm "$FREEHAND_SESSION/checkout-lock.json"')
    assert '[exit 0,' in bash(c, 'touch temporary && rm temporary')
    assert post(client, 'git', sid, action='worktree-remove', path=str(c.cwd), confirm=True)[0] == 409
    assert c.cwd.is_dir()
    git(c.cwd, 'switch', '-c', 'outside')
    assert switch(client, sid, main, c.cwd, 'outside')[0] == 409
    assert source.cwd == main and state(client, c.dir.name)['drift']


def test_hg_share_pin_blocks_removal_and_cli_create_switch(mercurial, repo):
    from test_hgshares import share
    client = mercurial
    sid = create(client)
    c = share(client, branch='pinned')
    change(client, c.dir.name)
    bench = client.hub.workbench
    with pytest.raises(WorkbenchError, match='locked'):
        bench.worktree_for_turn(c, {'mode': 'create', 'target': 'never', 'switch': True}, None)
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


def test_worktree_lock_shared_levels_and_detached(client, main):
    sid, peer, free = create(client), create(client), create(client)
    c = client.hub.controller(sid)
    tree = gitflow.new_worktree(main, 'feature/native')
    first = level(client, sid, 'worktree')
    assert 'branch' not in first['target'] and first['holders'][0]['level'] == 'worktree'
    assert switch(client, sid, main, tree)[0] == 409
    assert 'locked' in bash(c, 'mv . ../moved')
    with pytest.raises(WorkbenchError, match='locked'):
        client.hub.workbench.worktree_for_turn(c, {'mode': 'create', 'target': 'never', 'switch': True}, None)
    assert not git(main, 'branch', '--list', 'never')
    assert post(client, 'git', peer, action='branch', branch='other')[0] == 200
    assert '[exit 0,' in bash(c, 'git branch -m renamed && git switch --detach')
    assert 'Detached' in level(client, sid, 'all', 409)['error']
    assert state(client, sid)['level'] == 'worktree' and pins.matches(c.dir, main)
    assert '[exit 0,' in bash(c, 'git switch renamed')
    assert level(client, sid, 'all')['target']['branch'] == 'renamed'
    level(client, peer, 'all')
    level(client, sid, 'worktree')
    assert 'locked' in bash(c, 'git branch -m blocked')
    assert 'locked' in bash(c, 'git switch --detach')
    assert post(client, 'git', free, action='switch', branch='main')[0] == 409
    assert switch(client, free, main, tree)[0] == 200
    assert level(client, sid, 'none')['holders'][0]['id'] == peer
    assert 'locked' in bash(c, 'git switch main')
    level(client, peer, 'worktree')
    assert '[exit 0,' in bash(c, 'git switch main')
    assert not state(client, peer)['drift']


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
    assert 'locked' in bash(c, 'hg up new')
    hg(repo, 'update', 'new')
    assert state(client, sid)['conflict'] and not state(client, sid)['drift']
    assert not level(client, peer, 'worktree')['drift']
    assert not state(client, sid)['conflict']


def test_bisect_log_is_read_only_under_full_lock(client, main):
    git(main, 'commit', '--allow-empty', '-m', 'middle')
    git(main, 'commit', '--allow-empty', '-m', 'last')
    git(main, 'bisect', 'start', '--no-checkout', 'HEAD', 'HEAD~2')
    c = client.hub.create(main)
    level(client, c.dir.name, 'all')
    assert '[exit 0,' in bash(c, 'git bisect log')
    assert 'locked' in bash(c, 'git bisect start HEAD HEAD~2')
    assert not state(client, c.dir.name)['drift']


def test_unshare_from_subdirectory_respects_worktree_lock(mercurial, repo):
    from test_hgshares import share
    held = share(mercurial, branch='held')
    child = held.cwd / 'subdir'
    child.mkdir()
    level(mercurial, held.dir.name, 'worktree')
    other = mercurial.hub.create(repo)
    command = f'hg --config extensions.share= --cwd {shlex.quote(str(child))} unshare'
    assert 'locked' in bash(other, command)
    assert (held.cwd / '.hg/sharedpath').is_file() and not state(mercurial, held.dir.name)['drift']


def test_lock_changes_reach_the_model_once_and_match_current(client, main, model):
    c = client.hub.create(main)
    sid, peer = c.dir.name, create(client)
    level(client, sid, 'worktree')
    level(client, peer, 'all')
    model.script[0] = [checkout_call(1, 'current')]
    send_turn(c, 'inspect')
    first = ui.user_item_text(model.requests[0]['input'][0])
    assert 'checkout_lock: worktree\n' in first and 'branch_locked_by_other_session: true\n' in first
    current, = checkout_results(model.requests[1])
    assert current['checkout_lock'] == 'worktree' and current['branch_locked_by_other_session'] is True
    assert peer not in first and peer not in json.dumps(current)

    level(client, peer, 'worktree')
    send_turn(c, 'other conversation released the branch')
    here, = locations(model.requests[2])
    assert here['checkout_lock'] == 'worktree' and 'branch_locked_by_other_session' not in here
    level(client, sid, 'all')
    send_turn(c, 'full lock')
    send_turn(c, 'still locked')
    assert locations(model.requests[4]) == locations(model.requests[3])
    level(client, sid, 'none')
    send_turn(c, 'unlocked')
    assert [w['checkout_lock'] for w in locations(model.requests[5])] == ['worktree', 'all', 'none']


def test_switch_result_tracks_only_the_destination_branch_lock(client, main, model):
    c = client.hub.create(main)
    target = gitflow.new_worktree(main, 'topic')
    session.set_trust(target, True)
    peer = client.hub.create(target)
    level(client, peer.dir.name, 'all')
    model.script[0] = [checkout_call(1, 'current'), checkout_call(2, 'switch', target), checkout_call(3, 'current')]
    send_turn(c, 'move and check')
    before, moved, after = checkout_results(model.requests[1])
    assert 'branch_locked_by_other_session' not in before
    assert moved == after and moved['checkout_lock'] == 'none' and moved['branch_locked_by_other_session'] is True
    send_turn(c, 'same place')
    assert not locations(model.requests[2])


def test_hg_full_lock_in_environment_and_query(mercurial, repo, model):
    c = mercurial.hub.create(repo)
    level(mercurial, c.dir.name, 'all')
    model.script[0] = [checkout_call(1, 'current')]
    send_turn(c, 'inspect Hg lock')
    first = ui.user_item_text(model.requests[0]['input'][0])
    current, = checkout_results(model.requests[1])
    assert 'checkout_lock: all\n' in first and current['checkout_lock'] == 'all'
    assert 'branch_locked_by_other_session' not in current


def test_invalid_lock_is_not_reported_as_unlocked(client, main):
    c = client.hub.create(main)
    (c.dir / pins.FILE).write_text('bad lock record')
    current = client.hub.workbench.worktree_for_turn(c, {'mode': 'current'}, None)
    assert current['checkout_lock'] == 'unknown'
    with pytest.raises(WorkbenchError, match='Cannot verify'):
        pins.check(main, c.dir)
