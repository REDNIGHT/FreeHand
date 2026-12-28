"""Tree deletion accepts only fresh consent to a verified checkout. All repositories are disposable."""
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from fakes import FakeResponses, say
from freehand import checkout_guard, git_worktrees, gitflow, hgflow, hgshares, session, tree_delete, workbench
from freehand.control_events import ControlError
from freehand.runtime import auth, osutil
from freehand.vcs import hg
from test_conversation_tree import saved, rows
from test_gitflow import client as git_client, repo as git_repo, switch, worktree_controller
from test_hgshares import client as hg_client, repo as hg_repo, share
from test_workbench import get, git, post

client = git_client
mercurial = hg_client
repo = hg_repo


def review(client, d):
    status, result = client.request(f'/api/sessions/{d.name}/tree-delete-preview', {})
    assert status == 200, result
    return result


def delete(client, d, confirmation):
    return client.request(f'/api/sessions/{d.name}/tree-delete', {'confirmation': confirmation})


def refused(client, d, confirmation, target):
    code, data = delete(client, d, confirmation)
    assert code == 409 and data.get('error'), data
    assert d.exists() and target.is_dir()
    return data['error']


@pytest.fixture
def linked(client):
    main = client.hub.cwd
    git_repo(main)
    target = gitflow.new_worktree(main, 'review/topic')
    d = saved(target, 'Review', 3, worktree={'project': main, 'branch': 'old name'})
    return d, target


def remove(client, d, confirmation):
    if confirmation is None:
        return client.request(f'/api/sessions/{d.name}/delete', {})
    return delete(client, d, confirmation)


@pytest.mark.parametrize('with_checkout', [False, True])
def test_removal_refuses_unfinished_checkpoint_then_retries(client, with_checkout, monkeypatch):
    git_repo(client.hub.cwd)
    srv = FakeResponses([[say('Text only')]])
    started, release = threading.Event(), threading.Event()
    try:
        session.save_setting('api_base', srv.url)
        c = worktree_controller(client, 'pending')
        d, target = c.dir, c.cwd
        consent = review(client, d)['confirmation'] if with_checkout else None
        other = client.hub.create(client.hub.cwd)
        checkpoint = c.snaps.checkpoint

        def slow(label):
            started.set()
            assert release.wait(15)
            return checkpoint(label)

        monkeypatch.setattr(c.snaps, 'checkpoint', slow)
        c.send('Question')
        assert started.wait(5)
        c.worker.join(5)
        assert not c.busy and not c._last_snap.is_set() and c.messages()[0]['commit'] is None
        with ThreadPoolExecutor(2) as pool:
            try:
                code, data = pool.submit(remove, client, d, consent).result(timeout=2)
                assert code == 409 and 'checkpoint' in data['error'] and 'try again' in data['error']
                assert d.exists() and target.exists() and not c.closed and not workbench.locked(d)
                # Another conversation must be able to use the workbench before this checkpoint completes.
                assert pool.submit(remove, client, other.dir, None).result(timeout=2) == (200, {'ok': True})
            finally:
                release.set()
        assert c._last_snap.wait(5)
        assert c.messages()[0]['commit'] == c.snaps.entries()[0]['commit'] is not None
        assert remove(client, d, consent) == (200, {'ok': True})
        assert not d.exists() and target.exists() != with_checkout
    finally:
        release.set()
        srv.close()


@pytest.mark.parametrize('with_checkout', [False, True])
def test_removal_does_not_queue_behind_a_busy_resource(client, linked, with_checkout):
    d, target = linked
    c = client.hub.controller(d.name)
    consent = review(client, d)['confirmation'] if with_checkout else None
    locks = [client.hub.workbench.lock, c.folder_lock, c.lock]
    if with_checkout:
        locks.append(checkout_guard.binding(target))
    with ThreadPoolExecutor(1) as pool:
        for lock in locks:
            with lock:
                code, data = pool.submit(remove, client, d, consent).result(timeout=2)
                assert code == 409 and 'try again' in data['error'], data
                assert d.is_dir() and target.is_dir() and not c.closed and not workbench.locked(d)
        c.shell_proc = []
        try:
            assert remove(client, d, consent)[0] == 409
        finally:
            c.shell_proc = None
    assert remove(client, d, consent) == (200, {'ok': True})
    assert not d.exists() and target.exists() != with_checkout


@pytest.mark.parametrize('with_checkout', [False, True])
def test_removal_excludes_send_and_switch_even_with_a_cached_controller(client, linked, with_checkout, monkeypatch):
    d, target = linked
    hub = client.hub
    c = hub.controller(d.name)
    consent = review(client, d)['confirmation'] if with_checkout else None
    entered, release = threading.Event(), threading.Event()
    trash = hub.trash

    def pause(controller):
        entered.set()
        assert release.wait(5)
        trash(controller)

    monkeypatch.setattr(hub, 'trash', pause)
    with ThreadPoolExecutor(3) as pool:
        deleting = pool.submit(remove, client, d, consent)
        try:
            assert entered.wait(5)
            sending = pool.submit(c.send, 'Not delivered')
            switching = pool.submit(c.switch_worktree, target, hub.cwd, 'main')
            assert c.folder_lock.locked() and not c.lock.acquire(blocking=False)
        finally:
            release.set()
        assert deleting.result() == (200, {'ok': True})
        for request in (sending, switching):
            with pytest.raises(ControlError, match='closed'):
                request.result()
    assert not d.exists() and target.exists() != with_checkout


@pytest.mark.skipif(not osutil.can_lock(), reason='Requires file locking')
def test_busy_binding_file_lock_rejects_cleanup_but_not_plain_delete(client, linked):
    d, target = linked
    consent = review(client, d)['confirmation']
    with ThreadPoolExecutor(1) as pool, (auth.home() / 'checkout-bindings.lock').open('a+') as stream:
        osutil.lock(stream)
        code, data = pool.submit(delete, client, d, consent).result(timeout=2)
        assert code == 409 and 'try again' in data['error']
        assert d.exists() and target.exists()
        assert pool.submit(remove, client, d, None).result(timeout=2) == (200, {'ok': True})
    assert not d.exists() and target.exists()


@pytest.mark.skipif(not osutil.can_lock(), reason='Requires file locking')
def test_other_process_checkpoint_prevents_checkout_removal(client, linked):
    d, target = linked
    consent = review(client, d)['confirmation']
    with session.checkpointing(d), ThreadPoolExecutor(1) as pool:
        code, reply = pool.submit(delete, client, d, consent).result(timeout=2)
        assert code == 409 and 'checkpoint' in reply['error']
        assert d.is_dir() and target.is_dir() and not workbench.locked(d)
    assert delete(client, d, consent) == (200, {'ok': True})
    assert not d.exists() and not target.exists()


def test_hg_removal_rejects_pending_snapshot_and_busy_registry_then_retries(mercurial, repo):
    c = share(mercurial, branch='pending')
    d, target = c.dir, c.cwd
    consent = review(mercurial, d)['confirmation']
    c._last_snap = threading.Event()
    with ThreadPoolExecutor(1) as pool:
        try:
            code, data = pool.submit(delete, mercurial, d, consent).result(timeout=2)
            assert code == 409 and 'checkpoint' in data['error']
        finally:
            c._last_snap.set()
        with hgshares.writing(target):
            code, data = pool.submit(delete, mercurial, d, consent).result(timeout=5)
            assert code == 409 and 'try again' in data['error']
            assert d.exists() and target.exists() and not c.closed and not workbench.locked(d)
    assert delete(mercurial, d, consent) == (200, {'ok': True})
    assert not d.exists() and not target.exists()


def test_git_confirmed_deletion_preserves_branch_and_promotes_only_direct_children(client, linked):
    d, target = linked
    main = client.hub.cwd
    child = saved(main, 'Child', 2, d.name)
    grandchild = saved(main, 'Grandchild', 1, child.name)
    assert rows()[-1] == ('Grandchild', child.name, 2)
    data = review(client, d)
    assert d.name not in client.hub.controllers
    assert data['branch'] == 'review/topic' and data['path'] == str(target) and not data['occupants']
    assert delete(client, d, data['confirmation']) == (200, {'ok': True})
    assert not d.exists() and (auth.home() / 'trash' / d.name).is_dir()
    assert child.is_dir() and grandchild.is_dir() and (main / 'a.txt').is_file()
    assert not target.exists() and not git_worktrees.receipt(target).exists()
    assert git(main, 'rev-parse', 'review/topic') == git(main, 'rev-parse', 'main')
    assert rows() == [('Child', '', 0), ('Grandchild', child.name, 1)]


def test_all_occupants_even_empty_archived_hidden_and_nested(client, linked, tmp_path):
    d, target = linked
    consent = review(client, d)['confirmation']
    inside = target / 'sub'
    inside.mkdir()
    alias = tmp_path / 'alias'
    alias.symlink_to(inside, target_is_directory=True)
    archived = saved(alias, 'Archived', 2)
    session.set_flag(archived, 'archived', True)
    empty = session.create(target, interactive=True)
    running = saved(target, 'Running', 1)
    other = saved(client.hub.cwd, 'Other', 4, d.name, worktree={'project': client.hub.cwd, 'branch': 'review/topic'})
    silent = session.create(client.hub.cwd, interactive=False)
    cfg = silent / 'config.json'
    session._atomic_write_json(cfg, dict(workbench.read_json(cfg), workdir=str(inside)))
    c = client.hub.controller(running.name)
    c.busy = True
    try:
        data = review(client, d)
        assert 'confirmation' not in data and data['reason'] == tree_delete.OCCUPIED
        users = {u['id']: u for u in data['occupants']}
        assert set(users) == {archived.name, running.name, empty.name, silent.name}
        assert users[archived.name]['archived'] and users[archived.name]['title'] == 'Archived'
        assert users[running.name]['status'] == 'running' and users[empty.name]['status'] == 'idle'
        assert refused(client, d, consent, target) == tree_delete.OCCUPIED
    finally:
        c.busy = False
    assert client.request(f'/api/sessions/{d.name}/delete', {})[0] == 200
    assert all(path.exists() for path in (archived, running, silent, other, target))


def test_checkout_switch_and_stale_consent(client, linked):
    d, target = linked
    consent = review(client, d)['confirmation']
    another = gitflow.new_worktree(client.hub.cwd, 'second')
    assert switch(client, d.name, target, another, 'second')[0] == 200
    assert refused(client, d, consent, target) == tree_delete.CHANGED
    assert another.is_dir() and review(client, d)['path'] == str(another)
    refreshed = review(client, d)['confirmation']
    git(another, 'switch', '-c', 'different')
    assert refused(client, d, refreshed, another) == tree_delete.CHANGED
    assert switch(client, d.name, another, client.hub.cwd, 'main')[0] == 200
    assert review(client, d) == {}
    assert refused(client, d, consent, target) == tree_delete.CHANGED


@pytest.mark.parametrize('change', ['modified', 'untracked', 'staged', 'hidden', 'locked', 'detached'])
def test_dirty_or_uncertain_git_refuses_both_before_and_after_review(client, linked, change):
    d, target = linked
    consent = review(client, d)['confirmation']
    if change == 'detached':
        git(target, 'switch', '--detach')
    elif change == 'locked':
        git(client.hub.cwd, 'worktree', 'lock', str(target))
    elif change == 'untracked':
        (target / 'new').write_text('keep')
    else:
        if change == 'hidden':
            git(target, 'update-index', '--assume-unchanged', 'a.txt')
        (target / 'a.txt').write_text('keep')
        if change == 'staged':
            git(target, 'add', 'a.txt')
    data = review(client, d)
    assert 'confirmation' not in data and data['reason']
    assert refused(client, d, consent, target) == data['reason']


def test_external_git_needs_its_own_confirmation_and_preserves_branch(client, linked):
    d, target = linked
    main = client.hub.cwd
    outside = main.with_name('project-checkout-config')
    git(main, 'worktree', 'add', '-b', 'checkout-config', str(outside))
    hint = {'project': main, 'branch': 'checkout-config'}
    external = saved(outside, 'External', 2, worktree=hint)
    primary = saved(main, 'Main', 1, worktree=hint)
    assert review(client, primary) == {}
    consent = review(client, d)['confirmation']
    for folder, checkout in ((external, outside), (primary, main)):
        refused(client, folder, consent, checkout)
    refused(client, d, None, target)
    assert not git_worktrees.receipt(outside).exists()
    data = review(client, external)
    assert data['path'] == str(outside) and data['branch'] == 'checkout-config'
    assert delete(client, external, data['confirmation']) == (200, {'ok': True})
    assert not outside.exists() and not external.exists() and main.is_dir() and target.is_dir()
    assert git(main, 'rev-parse', 'checkout-config') == git(main, 'rev-parse', 'main')


@pytest.mark.skipif(not osutil.can_lock(), reason='Requires cross-process file locking')
def test_session_lock_blocks_removal_even_after_precheck_then_allows_retry(client, linked, monkeypatch):
    d, target = linked
    consent = review(client, d)['confirmation']
    c = client.hub.controller(d.name)
    with c.session_lock():
        assert review(client, d)['reason'] == tree_delete.BUSY
        assert 'working in another process' in refused(client, d, consent, target)
        # Simulate a successful probe followed by another process winning the exclusive lock.
        with monkeypatch.context() as patch:
            patch.setattr(c, 'locked_elsewhere', lambda: False)
            assert delete(client, d, consent) == (409, {'error': tree_delete.BUSY, 'code': 'workbench'})
            assert d.is_dir() and target.is_dir() and not c.closed
    assert delete(client, d, consent) == (200, {'ok': True})
    assert not d.exists() and not target.exists()


def test_terminal_and_operation_failure_never_fall_back_and_release_session_lock(client, linked, monkeypatch):
    d, target = linked
    consent = review(client, d)['confirmation']
    c = client.hub.controller(d.name)
    bench = client.hub.workbench
    bench.terminals['test'] = SimpleNamespace(owner=d.name, cwd=target, process=SimpleNamespace(poll=lambda: None))
    try:
        assert review(client, d)['reason'] == tree_delete.TERMINALS
        refused(client, d, consent, target)
    finally:
        bench.terminals.clear()

    def fail(*args, **kwargs):
        if osutil.can_lock():
            assert workbench.locked(d)
        raise workbench.WorkbenchError('Simulated refusal', 409)

    with monkeypatch.context() as patch:
        patch.setattr(bench, 'remove_git_worktree', fail)
        assert refused(client, d, consent, target) == 'Simulated refusal'
    assert not c.closed and not workbench.locked(d)
    assert delete(client, d, consent) == (200, {'ok': True})
    assert not d.exists() and not target.exists()


def test_hg_occupied_then_dirty_then_trashed_with_bookmark(mercurial, repo, system_trash):
    (repo / '.hgignore').write_text('syntax: glob\n*.local\n')
    hg(repo, 'add', '.hgignore')
    hg(repo, 'commit', '-m', 'ignore')
    hg(repo, 'bookmark', 'original')
    c = share(mercurial, branch='topic')
    target, d = c.cwd, c.dir
    (target / 'notes.local').write_text('ignored')
    (target / 'code').write_text('not merged')
    hg(target, 'commit', '-m', 'topic only')
    node = hgflow.current(target)['node']
    data = review(mercurial, d)
    assert data['bookmark'] == 'topic' and data['path'] == str(target)
    occupant = share(mercurial, path=str(target))
    session.set_flag(occupant.dir, 'archived', True)
    assert review(mercurial, d)['occupants'][0]['archived']
    refused(mercurial, d, data['confirmation'], target)
    mercurial.hub.remove(occupant.dir.name)
    (target / 'loose').write_text('keep')
    assert 'untracked' in review(mercurial, d)['reason']
    refused(mercurial, d, data['confirmation'], target)
    (target / 'loose').unlink()
    assert delete(mercurial, d, review(mercurial, d)['confirmation'])[0] == 200
    assert not d.exists() and not target.exists()
    trashed = system_trash / target.name
    assert (trashed / 'notes.local').read_text() == 'ignored'
    assert hg(repo, 'cat', '-r', node, 'code') == 'not merged'
    assert (repo / 'code').read_text() == 'initial\n'
    assert hgflow.current(trashed)['bookmark'] == 'topic' and hgflow.current(repo)['bookmark'] == 'original'
    assert str(target) not in workbench.read_json(hgshares.registry(repo))


def test_hg_external_needs_both_trust_decisions_and_fresh_consent(mercurial, repo, tmp_path, system_trash):
    other = tmp_path / 'native'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(other))
    d = session.create(other, interactive=True)
    main = session.create(repo, interactive=True)
    assert review(mercurial, main) == {}
    assert 'confirmation' not in review(mercurial, d)
    session.set_trust(other, True)
    consent = review(mercurial, d)['confirmation']
    for folder in (repo, other):
        session.set_trust(folder, False)
        assert 'confirmation' not in review(mercurial, d)
        refused(mercurial, d, consent, other)
        session.set_trust(folder, True)
    other.rename(tmp_path / 'original')
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(other))
    assert refused(mercurial, d, consent, other) == tree_delete.CHANGED
    assert delete(mercurial, d, review(mercurial, d)['confirmation']) == (200, {'ok': True})
    assert not d.exists() and not other.exists() and (system_trash / other.name / 'code').exists()
    assert (repo / 'code').exists() and not hgshares.registry(repo).exists()


@pytest.mark.parametrize('external', [False, True])
def test_creation_cannot_enter_between_occupancy_check_and_removal(client, linked, monkeypatch, external):
    from concurrent.futures import TimeoutError

    d, target = linked
    if external:
        main = client.hub.cwd
        outside = main.with_name('external')
        git(main, 'worktree', 'add', '-b', 'external', str(outside))
        assert switch(client, d.name, target, outside, 'external')[0] == 200
        target = outside
    consent = review(client, d)['confirmation']
    bench = client.hub.workbench
    remove = bench.remove_git_worktree
    entered, release = threading.Event(), threading.Event()

    def held(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return remove(*args, **kwargs)

    monkeypatch.setattr(bench, 'remove_git_worktree', held)
    with ThreadPoolExecutor(2) as pool:
        deleting = pool.submit(delete, client, d, consent)
        assert entered.wait(5)
        creating = pool.submit(session.create, target, interactive=True)
        try:
            with pytest.raises(TimeoutError):
                creating.result(timeout=.2)
        finally:
            release.set()
        assert deleting.result()[0] == 200
        with pytest.raises(session.SettingsError):
            creating.result()
    assert not target.exists() and not list(session.sessions_dir().iterdir())


def test_replaced_git_checkout_at_same_path_is_not_the_confirmed_one(client, linked):
    import shutil

    d, target = linked
    consent = review(client, d)['confirmation']
    original = target.with_name('original')
    target.rename(original)
    shutil.copytree(original, target)
    assert review(client, d)['confirmation'] != consent
    assert refused(client, d, consent, target) == tree_delete.CHANGED
    assert (original / 'a.txt').is_file()


def test_subfolder_in_managed_checkout_without_metadata(client, linked):
    d, target = linked
    inside = target / 'module'
    inside.mkdir()
    sub = saved(inside, 'Module', 1)
    data = review(client, sub)
    assert data['path'] == str(target) and [u['id'] for u in data['occupants']] == [d.name]
    assert switch(client, d.name, target, client.hub.cwd, 'main')[0] == 200
    assert review(client, sub)['confirmation']
    other = saved(client.hub.cwd, 'Broken', 2)
    (other / 'config.json').write_text('{')
    assert review(client, sub)['reason'] == tree_delete.UNKNOWN


@pytest.mark.parametrize('ignored', [True, False])
def test_git_rechecks_new_files_against_ignore_rules_before_removal(client, linked, monkeypatch, ignored):
    d, target = linked
    (client.hub.cwd / '.git/info/exclude').write_text('*.pyc\n')
    (target / 'first.pyc').write_text('cache')
    late = target / ('second.pyc' if ignored else 'scratch')
    consent = review(client, d)['confirmation']
    bench = client.hub.workbench
    idle = bench.idle_folder

    def late_write(*args, **kwargs):
        idle(*args, **kwargs)
        late.write_text('keep')

    monkeypatch.setattr(bench, 'idle_folder', late_write)
    if ignored:
        assert delete(client, d, consent) == (200, {'ok': True})
        assert not target.exists() and not d.exists()
    else:
        assert refused(client, d, consent, target) == git_worktrees.DIRTY
        assert late.read_text() == 'keep'


def test_manual_git_removal_does_not_require_a_creation_receipt(client):
    main = client.hub.cwd
    git_repo(main)
    (auth.home() / 'git-worktrees').write_text('unavailable')
    target = gitflow.new_worktree(main, 'unregistered')
    d = saved(target, 'Review', 2)
    assert delete(client, d, review(client, d)['confirmation']) == (200, {'ok': True})
    assert not target.exists() and not d.exists()


def cleanup_preview(client, c, target):
    return get(client, 'worktree-cleanup-preview', c.dir.name, cwd=c.cwd, path=target)


def test_ai_cleanup_preview_uses_head_time_and_checks_occupants(client, monkeypatch, tmp_path):
    root = client.hub.cwd
    git_repo(root)
    with monkeypatch.context() as env:
        env.setenv('GIT_COMMITTER_DATE', '2000-01-01T00:00:00Z')
        git(root, 'commit', '--allow-empty', '-m', 'old')
    old = gitflow.new_worktree(root, 'old')
    git(root, 'commit', '--allow-empty', '-m', 'fresh')
    fresh = gitflow.new_worktree(root, 'fresh')
    external = tmp_path / 'external'
    git(root, 'worktree', 'add', '-b', 'external', str(external), 'old')
    c = client.hub.create(root)
    assert cleanup_preview(client, c, root)[0] == 409
    assert cleanup_preview(client, c, external)[1]['reason'] == git_worktrees.NOT_MANAGED
    data = cleanup_preview(client, c, fresh)[1]
    assert data['reason'] == tree_delete.RECENT and 'confirmation' not in data
    code, data = cleanup_preview(client, c, old)
    assert code == 200 and data['confirmation'] and data['committed'] == 946684800
    assert data['node'] == git(old, 'rev-parse', 'HEAD').strip()
    dirty = old / 'pending'
    dirty.write_text('keep')
    assert cleanup_preview(client, c, old)[1]['reason'] == git_worktrees.DIRTY
    dirty.unlink()
    archived = session.create(old, interactive=True)
    session.set_flag(archived, 'archived', True)
    data = cleanup_preview(client, c, old)[1]
    assert data['reason'] == tree_delete.OCCUPIED and data['occupants'][0]['id'] == archived.name
    assert all(path.is_dir() for path in (root, old, fresh, external))


def test_external_hg_share_manual_only(mercurial, repo, tmp_path):
    target = tmp_path / 'external'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(target))
    session.set_trust(target, True)
    c = mercurial.hub.create(repo)
    assert post(mercurial, 'git', c.dir.name, action='worktree-register', path=str(target))[0] == 200
    for data in (tree_delete.preview(mercurial.hub, 'flow', flow=target), cleanup_preview(mercurial, c, target)[1]):
        assert 'confirmation' not in data and 'Freehand-created' in data['reason']
    d = session.create(target, interactive=True)
    assert review(mercurial, d)['confirmation'] and target.is_dir()


def test_ai_cleanup_trashes_hg_share_from_busy_sibling_and_rechecks_revision(mercurial, repo, system_trash):
    for n in ('one', 'two'):
        (repo / 'code').write_text(n)
        hg(repo, 'commit', '-m', n, '--date', '2000-01-01 00:00 +0000')
    c = share(mercurial, branch='keep')
    main = mercurial.hub.create(repo)
    code, data = post(mercurial, 'git', main.dir.name, action='worktree-add', mode='folder', base='1')
    assert code == 200, data
    target = Path(data['share'])
    params = dict(action='worktree-remove', path=str(target), confirm=True, expected_cwd=str(c.cwd))
    c.busy = True
    try:
        code, preview = cleanup_preview(mercurial, c, target)
        assert code == 200 and preview['confirmation'] and preview['committed'] == 946684800
        hgflow.update(target, '2')
        assert post(mercurial, 'git', c.dir.name, **params, cleanup_confirmation=preview['confirmation'])[0] == 409
        assert target.is_dir()
        updated = cleanup_preview(mercurial, c, target)[1]
        assert updated['node'] != preview['node']
        code, result = post(mercurial, 'git', c.dir.name, **params, cleanup_confirmation=updated['confirmation'])
        assert code == 200, result
    finally:
        c.busy = False
    assert result == {'trashed': True}
    trashed = system_trash / target.name
    assert (trashed / 'code').read_text() == 'two'
    assert not target.exists() and c.dir.is_dir() and c.cwd.is_dir()
    assert hg(repo, 'log', '-r', updated['node'], '-T', '{desc}') == 'two'
    assert str(target) not in workbench.read_json(hgshares.registry(repo))
