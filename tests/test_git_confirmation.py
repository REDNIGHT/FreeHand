"""A stale confirmation must not stage, commit or publish work to another checkout or destination."""
from pathlib import Path
import subprocess

import pytest

from freehand import session, workbench
from test_gitflow import client as git_client, linked, repo, switch
from test_mainline_push import operation
from test_merge_target import commit, status
from test_server import Client
from test_workbench import create, get, git, git_review, post

client = git_client


@pytest.mark.parametrize('action', ['merge', 'merge-back', 'pull'])
def test_merge_preserves_ignored_files_and_retry(client, tmp_path, action):
    main = client.hub.cwd
    repo(main, tmp_path / 'origin.git' if action == 'pull' else None)
    (main / '.gitignore').write_text('settings.local\ncache\n')
    git(main, 'add', '.gitignore')
    git(main, 'commit', '-m', 'ignore settings')
    source = tmp_path / 'source'
    git(main, 'worktree', 'add', '-b', 'topic', str(source))
    (source / 'settings.local').write_bytes(b'incoming')
    git(source, 'add', '-f', 'settings.local')
    git(source, 'commit', '-m', 'default settings')
    incoming = git(source, 'rev-parse', 'HEAD').strip()
    if action == 'pull':
        git(source, 'push', 'origin', 'topic:main')
    elif action == 'merge':
        git(main, 'commit', '--allow-empty', '-m', 'diverge')
    session.set_trust(source, True)
    sid = client.hub.create(source if action == 'merge-back' else main).dir.name
    args = git_review(client, sid, 'Branches' if action == 'merge' else 'Changes')
    if action == 'merge':
        args.update(branch='refs/heads/topic', source_node=incoming)
    before = git(main, 'rev-parse', 'HEAD')
    local = main / 'settings.local'
    local.write_bytes(b'LOCAL\0ONLY')
    (main / 'cache').write_bytes(b'untouched')
    code, _ = post(client, 'git', sid, action=action, **args)
    assert local.read_bytes() == b'LOCAL\0ONLY' and git(main, 'rev-parse', 'HEAD') == before
    assert code == 409 and git(source, 'rev-parse', 'HEAD').strip() == incoming
    local.unlink()
    code, result = post(client, 'git', sid, action=action, **args)
    assert code == 200, result
    assert local.read_bytes() == b'incoming' and (main / 'cache').read_bytes() == b'untouched'
    assert git(main, 'rev-parse', 'HEAD' if action == 'pull' else 'HEAD^2').strip() == incoming


@pytest.mark.parametrize('drift', ['branch', 'node', 'root', 'remote'])
def test_combo_rechecks_before_staging(client, tmp_path, drift):
    root, remote = client.hub.cwd, tmp_path / 'origin.git'
    repo(root, remote)
    sid = create(client)
    git(root, 'branch', 'other')
    (root / 'a.txt').write_text('reviewed')
    args = git_review(client, sid)
    if drift == 'branch':
        git(root, 'switch', 'other')
    elif drift == 'node':
        git(root, 'commit', '--allow-empty', '-m', 'peer')
    elif drift == 'root':
        args['expected_root'] = str(tmp_path)
    else:
        git(root, 'init', '--bare', str(tmp_path / 'changed.git'))
        git(root, 'remote', 'set-url', 'origin', str(tmp_path / 'changed.git'))
    (root / 'extra').write_bytes(b'not reviewed')
    before = git(root, 'show-ref'), git(root, 'status', '--porcelain'), git(remote, 'show-ref')
    code, _ = post(client, 'git', sid, action='commit-push', message='for main', **args)
    assert (git(root, 'show-ref'), git(root, 'status', '--porcelain'), git(remote, 'show-ref')) == before
    assert code == 409 and not git(root, 'diff', '--cached', '--name-only')


def test_git_writes_reject_another_services_rebinding(client):
    root, tree, sid = linked(client)
    (root / 'a.txt').write_text('staged')
    git(root, 'add', 'a.txt')
    (root / 'a.txt').write_text('edited')
    args = git_review(client, sid)
    peer = Client(root)
    try:
        assert switch(peer, sid, root, tree)[0] == 200
        before = git(root, 'show-ref'), git(root, 'status', '--porcelain')
        for action in ('discard', 'stage', 'unstage', 'commit'):
            code, _ = post(client, 'git', sid, action=action, message='stale', paths=['a.txt'], **args)
            assert code == 409 and (root / 'a.txt').read_text() == 'edited'
            assert (git(root, 'show-ref'), git(root, 'status', '--porcelain')) == before
        assert session.info(client.hub.controller(sid).dir)['cwd'] == str(tree)
    finally:
        peer.close()


def test_checkout_checks_skip_idle_metadata_but_find_busy_workdir_overrides(client, tmp_path, monkeypatch):
    root = client.hub.cwd
    sub = root / 'sub'
    sub.mkdir()
    other = tmp_path / 'separate'
    other.mkdir()
    folder = session.create(other, interactive=False)
    config = folder / 'config.json'
    session._atomic_write_json(config, dict(workbench.read_json(config), workdir=str(sub)))
    reads = []
    read = session.osutil.read_text

    def record(path):
        if folder in path.parents:
            reads.append(path.name)
        return read(path)

    bench = client.hub.workbench
    monkeypatch.setattr(session.osutil, 'read_text', record)
    bench.idle_folder(root, tree_action='merge')
    assert not reads
    with session.locked(folder), pytest.raises(workbench.WorkbenchError, match='working in this folder'):
        bench.idle_folder(root, tree_action='merge')
    assert set(reads) == {'session.json', 'config.json'}
    with pytest.raises(workbench.WorkbenchError, match='Trash'):
        bench.idle_folder(root, tree_action='remove')


def test_remote_settings_do_not_require_idle_subfolders_but_commits_do(client):
    root = client.hub.cwd
    repo(root)
    sub = root / 'sub'
    sub.mkdir()
    owner = client.hub.create(sub)
    sid = create(client)
    with owner.session_lock():
        code, _ = post(client, 'git', folder=str(root), expected_cwd=str(root), action='remote-add',
                       name='other', url='https://example.invalid/bare.git', confirm=True)
        assert code == 200 and git(root, 'remote').strip() == 'other'
        (root / 'a.txt').write_text('work')
        assert post(client, 'git', sid, action='commit-all', message='blocked', **git_review(client, sid))[0] == 409
    assert git(root, 'status', '--porcelain') == ' M a.txt\n'


def test_root_occupation_blocks_subfolder_writes(client):
    root = client.hub.cwd
    repo(root)
    git(root, 'branch', 'other')
    sub = root / 'sub'
    sub.mkdir()
    owner = client.hub.controller(create(client))
    sid = client.hub.create(sub).dir.name
    args = git_review(client, sid)
    (root / 'a.txt').write_text('in progress')
    before = git(root, 'rev-parse', 'HEAD')
    with owner.session_lock():
        assert post(client, 'git', sid, action='commit-all', message='from sub', **args)[0] == 409
        assert post(client, 'git', sid, action='switch', branch='other', **args)[0] == 409
    assert git(root, 'rev-parse', 'HEAD') == before and git(root, 'branch', '--show-current').strip() == 'main'
    assert git(root, 'status', '--porcelain') == ' M a.txt\n'
    assert post(client, 'git', sid, action='commit-all', message='from sub', **args)[0] == 200


@pytest.mark.parametrize('action', ['push-auto', 'push'])
def test_ordinary_push_rejects_changed_address(client, tmp_path, action):
    root, original, other = client.hub.cwd, tmp_path / 'A.git', tmp_path / 'B.git'
    repo(root, original)
    git(root, 'init', '--bare', str(other))
    sid = create(client)
    before = git(original, 'show-ref')
    commit(root, 'local')
    args = git_review(client, sid)
    git(root, 'remote', 'set-url', 'origin', str(other))
    code, _ = post(client, 'git', sid, action=action, **args)
    assert not git(other, 'for-each-ref') and git(original, 'show-ref') == before
    assert code == 409


@pytest.mark.parametrize('mainline', [False, True])
@pytest.mark.parametrize('extra', [False, True])
def test_push_cannot_be_redirected_at_execution(client, tmp_path, monkeypatch, mainline, extra):
    root, original, other = client.hub.cwd, tmp_path / 'A.git', tmp_path / 'B.git'
    repo(root, original)
    git(root, 'init', '--bare', str(other))
    c = client.hub.controller(create(client))
    commit(root, 'approved')
    args = git_review(client, c.dir.name)
    if mainline:
        state = status(client, c)
        plan = operation(client, c, state, 'push-info')[1]
        preview = operation(client, c, state, 'push-preview', plan=plan, confirm=True)[1]['preview']
    head = git(root, 'rev-parse', 'HEAD')
    run = subprocess.run
    changed = False

    def redirect(argv, **kw):
        nonlocal changed
        if not changed and 'push' in argv and '--' in argv and Path(kw['cwd']) == root:
            changed = True
            if extra:
                git(root, 'remote', 'set-url', '--push', 'origin', str(original))
                git(root, 'remote', 'set-url', '--add', '--push', 'origin', str(other))
            else:
                git(root, 'remote', 'set-url', 'origin', str(other))
        return run(argv, **kw)

    monkeypatch.setattr(subprocess, 'run', redirect)
    if mainline:
        code, result = operation(client, c, state, 'push', plan=plan, confirm=True, preview=preview)
    else:
        code, result = post(client, 'git', c.dir.name, action='push-auto', **args)
    assert changed and not git(other, 'for-each-ref')
    assert code == 200 and git(original, 'rev-parse', 'main') == head, result


def test_push_tracks_configured_fetch_mapping(client, tmp_path):
    root, remote = client.hub.cwd, tmp_path / 'remote.git'
    repo(root, remote)
    sid = create(client)
    git(root, 'config', 'remote.origin.fetch', '+refs/heads/*:refs/remotes/custom/*')
    git(root, 'fetch', 'origin')
    initial = git(root, 'rev-parse', 'origin/main')
    commit(root, 'reviewed')
    code, result = post(client, 'git', sid, action='push', **git_review(client, sid))
    assert code == 200, result
    assert git(root, 'rev-parse', '@{upstream}') == git(remote, 'rev-parse', 'main')
    assert git(root, 'rev-parse', 'origin/main') == initial


def test_initial_panel_push_uses_the_reviewed_remote(client, tmp_path):
    root = client.hub.cwd
    repo(root)
    for name in ('a', 'b'):
        git(root, 'init', '--bare', str(tmp_path / name))
        git(root, 'remote', 'add', name, str(tmp_path / name))
    sid = create(client)
    args = git_review(client, sid)
    result = get(client, 'git-summary', sid, cwd=root, tab='Remotes')[1]
    selected = next(r for r in result['remotePanel']['items'] if r['name'] == 'b')
    args.update(upstream='b', expect='b/main', endpoint=selected['pushEndpoint'])
    assert post(client, 'git', sid, action='push', **args)[0] == 200
    assert git(root, 'rev-parse', '--abbrev-ref', '@{upstream}').strip() == 'b/main'
    assert not git(tmp_path / 'a', 'for-each-ref')
    assert git(tmp_path / 'b', 'rev-parse', 'main') == git(root, 'rev-parse', 'HEAD')


def test_explicit_push_url_does_not_apply_push_instead_of_twice(client, tmp_path):
    root, original, other = client.hub.cwd, tmp_path / 'A.git', tmp_path / 'B.git'
    repo(root, original)
    git(root, 'init', '--bare', str(other))
    git(root, 'config', f'url.{other}.pushInsteadOf', str(original))
    git(root, 'remote', 'set-url', '--push', 'origin', str(original))
    sid = create(client)
    commit(root, 'reviewed')
    assert git(root, 'remote', 'get-url', '--push', 'origin').strip() == str(original)
    code, result = post(client, 'git', sid, action='push-auto', **git_review(client, sid))
    assert code == 200, result
    assert not git(other, 'for-each-ref') and git(original, 'rev-parse', 'main') == git(root, 'rev-parse', 'HEAD')


def test_multiple_destinations_or_missing_confirmation_block_initial_commit(client, tmp_path):
    root, original, other = client.hub.cwd, tmp_path / 'A.git', tmp_path / 'B.git'
    repo(root, original)
    git(root, 'init', '--bare', str(other))
    sid = create(client)
    (root / 'a.txt').write_text('reviewed')
    initial = git(root, 'rev-parse', 'HEAD')
    args = dict(git_review(client, sid), action='commit-push', message='reviewed')
    for field in ('expected_cwd', 'expected_root', 'expected_node', 'expected_branch', 'endpoint', 'expect'):
        incomplete = args.copy()
        del incomplete[field]
        assert post(client, 'git', sid, **incomplete)[0] == 409
    git(root, 'remote', 'set-url', '--push', 'origin', str(original))
    git(root, 'remote', 'set-url', '--push', '--add', 'origin', str(other))
    assert post(client, 'git', sid, **args)[0] == 409
    assert git(root, 'rev-parse', 'HEAD') == initial == git(original, 'rev-parse', 'main')
    assert not git(other, 'for-each-ref') and git(root, 'status', '--porcelain') == ' M a.txt\n'


def test_pull_uses_the_confirmed_upstream_not_the_push_remote(client, tmp_path):
    root, origin, fork = client.hub.cwd, tmp_path / 'origin.git', tmp_path / 'fork.git'
    repo(root, origin)
    git(root, 'init', '--bare', str(fork))
    git(root, 'remote', 'add', 'fork', str(fork))
    git(root, 'config', 'branch.main.pushRemote', 'fork')
    git(root, 'push', 'fork', 'main')
    peer = tmp_path / 'peer'
    git(root, 'worktree', 'add', '-b', 'topic', str(peer))
    commit(peer, 'from upstream')
    git(peer, 'push', 'origin', 'topic:main')
    commit(peer, 'not chosen')
    git(peer, 'push', 'fork', 'topic:main')
    sid = create(client)
    initial = git(root, 'rev-parse', 'HEAD')
    args = git_review(client, sid)
    git(root, 'config', 'branch.main.remote', 'fork')
    assert post(client, 'git', sid, action='pull', **args)[0] == 409
    assert git(root, 'rev-parse', 'HEAD') == initial
    git(root, 'config', 'branch.main.remote', 'origin')
    assert post(client, 'git', sid, action='pull', **args)[0] == 200
    assert (root / 'a.txt').read_text() == 'from upstream'


def test_git_panel_rejects_staging_after_switch(client):
    root = client.hub.cwd
    repo(root)
    sid = create(client)
    (root / 'a.txt').write_text('pending')
    args = git_review(client, sid)
    git(root, 'switch', '-c', 'other')
    assert post(client, 'git', sid, action='stage', paths=['a.txt'], **args)[0] == 409
    assert git(root, 'status', '--porcelain') == ' M a.txt\n'


def test_mainline_detects_an_extra_destination_during_the_remote_check(client, tmp_path, monkeypatch):
    from freehand import mainline_push

    root, approved, extra = client.hub.cwd, tmp_path / 'A.git', tmp_path / 'B.git'
    repo(root, approved)
    git(root, 'init', '--bare', str(extra))
    c = client.hub.controller(create(client))
    commit(root, 'reviewed')
    state = status(client, c)
    plan = operation(client, c, state, 'push-info')[1]
    preview = operation(client, c, state, 'push-preview', plan=plan, confirm=True)[1]['preview']
    remote_tip = mainline_push._remote_tip

    def change(*args):
        tip = remote_tip(*args)
        git(root, 'remote', 'set-url', '--push', 'origin', str(approved))
        git(root, 'remote', 'set-url', '--add', '--push', 'origin', str(extra))
        return tip

    monkeypatch.setattr(mainline_push, '_remote_tip', change)
    assert operation(client, c, state, 'push', plan=plan, confirm=True, preview=preview)[0] == 409
    assert git(approved, 'rev-parse', 'main').strip() == preview and not git(extra, 'for-each-ref')


def test_unborn_branch_cannot_send_a_delete_refspec(client, tmp_path):
    root, remote, seed = client.hub.cwd, tmp_path / 'origin.git', tmp_path / 'seed'
    seed.mkdir()
    repo(seed, remote)
    git(remote, 'branch', 'stable', 'main')
    git(remote, 'symbolic-ref', 'HEAD', 'refs/heads/stable')
    initial = git(remote, 'show-ref')
    git(root, 'init', '-b', 'main')
    git(root, 'remote', 'add', 'origin', str(remote))
    sid = create(client)
    args = git_review(client, sid)
    assert args['expected_node'] == ''
    code, _ = post(client, 'git', sid, action='push', **args)
    assert git(remote, 'for-each-ref', '--format=%(objectname) %(refname)') == initial
    assert code == 409
