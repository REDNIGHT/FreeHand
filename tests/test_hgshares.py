"""Hg Share isolation, integration and ownership checks. No remote endpoints."""
import ctypes
from pathlib import Path
from subprocess import CalledProcessError
from types import SimpleNamespace

import pytest

from freehand import hg_trash_windows, hgflow, hgshares, session, workbench
from freehand.snapshots import Snapshots
from freehand.vcs import hg
from test_mercurial import client as hg_client, repo as hg_repo
from test_workbench import create, get, post

repo = hg_repo
client = hg_client


def share(client, **options):
    folder = hgshares.bind(client.hub.cwd, {'vcs': 'hg', **options})
    c = client.hub.controller(folder.name)
    assert session.project_path(session.info(c.dir)) == str(client.hub.cwd)
    return c


def test_isolated_shares(client, repo):
    main = create(client)
    hg(repo, 'bookmark', 'origin')
    a = share(client, branch='task', base='origin')
    b = share(client, branch='task', base='default')
    assert a.cwd != b.cwd and a.cwd.parent.name == 'hg'
    assert hgflow.current(a.cwd)['bookmark'] == hgflow.current(b.cwd)['bookmark'] == 'task'
    assert hgflow.current(repo)['bookmark'] == 'origin'
    assert a.snaps.git_dir != b.snaps.git_dir
    for c in (a, b):
        (c.cwd / 'code').write_text(c.dir.name)
    assert (repo / 'code').read_text() == 'initial\n'
    assert (a.cwd / 'code').read_text() != (b.cwd / 'code').read_text()
    assert post(client, 'git', a.dir.name, action='commit', message='one')[0] == 200
    node = hgflow.current(a.cwd)['node']
    assert node != hgflow.current(b.cwd)['node']
    assert hg(b.cwd, 'log', '-r', node, '-T', '{desc}') == 'one'
    snap = Snapshots(b.dir, b.cwd)
    start = snap.checkpoint('edit')
    (b.cwd / 'code').write_text('new')
    snap.restore(start)
    assert (b.cwd / 'code').read_text() == b.dir.name
    assert (a.cwd / 'code').read_text() == a.dir.name
    data = get(client, 'git', main)[1]
    assert len(data['worktrees']) == 3
    assert share(client, path=str(a.cwd)).cwd == a.cwd
    merge = {'action': 'merge-back', 'path': str(a.cwd), 'commit': node, 'confirm': True}
    (repo / 'unknown').write_text('keep')
    assert post(client, 'git', main, **merge)[0] == 409
    (repo / 'unknown').unlink()
    assert post(client, 'git', main, **merge)[1] == {'result': 'fast-forward'}
    assert (repo / 'code').read_text() == a.dir.name
    assert post(client, 'git', b.dir.name, action='commit', message='two')[0] == 200
    merge.update(path=str(b.cwd), commit=hgflow.current(b.cwd)['node'])
    result = post(client, 'git', main, **merge)[1]
    assert result == {'result': 'conflict', 'unresolved': ['code']}
    assert hgflow.current(repo)['merging']


def test_clean_removal_with_ignored_files(client, repo, system_trash):
    (repo / '.hgignore').write_text('syntax: glob\n*.local\n')
    hg(repo, 'add', '.hgignore')
    hg(repo, 'commit', '-m', 'ignore')
    sid = create(client)
    status, result = post(client, 'git', sid, action='worktree-add', mode='folder', base='1')
    assert status == 200, result
    folder = Path(result['share'])
    (folder / 'notes.local').write_text('keep')
    assert not hgflow.current(folder)['bookmark']
    args = {'action': 'worktree-remove', 'path': str(folder)}
    assert post(client, 'git', sid, **args)[0] != 200
    args['confirm'] = True
    (folder / 'other').write_text('must stay')
    assert post(client, 'git', sid, **args)[0] == 409
    (folder / 'other').unlink()
    status, result = post(client, 'git', sid, **args)
    assert status == 200, result
    assert result == {'trashed': True}
    assert not folder.exists() and (system_trash / folder.name / 'notes.local').read_text() == 'keep'
    assert (repo / 'code').is_file()


def test_windows_rejects_permanent_delete_even_after_recycle_attempt(monkeypatch):
    # Drive the actual IFileOperationProgressSink callbacks without touching a real Recycle Bin.
    if not hasattr(ctypes, 'WINFUNCTYPE'):
        monkeypatch.setattr(ctypes, 'WINFUNCTYPE', ctypes.CFUNCTYPE, raising=False)
    sink = hg_trash_windows._progress_sink()
    hg_trash_windows._call(sink, 11, 0x80, None)
    with pytest.raises(OSError, match='80004004'):
        hg_trash_windows._call(sink, 11, 0, None)


@pytest.mark.parametrize('platform, failure', [
    ('darwin', 'missing'), ('linux', 'missing'), ('win32', 'error'), ('linux', 'error'), ('darwin', 'error'),
    ('win32', 'unchanged'),
])
def test_trash_failure_keeps_share_and_registration(client, repo, monkeypatch, platform, failure):
    monkeypatch.setattr(hgshares, 'sys', SimpleNamespace(platform=platform))

    def refuse(args, **kwargs):
        if platform == 'win32':
            assert args == target
            if failure == 'unchanged':
                return
            raise OSError('Recycle Bin unavailable')
        command = ['/usr/bin/trash', '-s'] if platform == 'darwin' else ['gio', 'trash', '--']
        assert args == [*command, str(target)] and kwargs['check']
        if failure == 'missing':
            raise FileNotFoundError(args[0])
        raise CalledProcessError(1, args)

    monkeypatch.setattr(hgshares, 'run_trash', refuse)
    monkeypatch.setattr('freehand.hg_trash_windows.recycle', refuse)
    sid = create(client)
    code, data = post(client, 'git', sid, action='worktree-add', branch='keep', base='0')
    assert code == 200, data
    target = Path(data['share'])
    index = hgshares.registry(repo)
    before = index.read_bytes()
    code, error = post(client, 'git', sid, action='worktree-remove', path=str(target), confirm=True)
    assert code == 409, error
    if failure == 'missing':
        assert ('requires macOS 15' if platform == 'darwin' else 'requires gio') in error['error']
    else:
        assert 'Could not move the Hg Share' in error['error']
    assert (target / 'code').read_text() == 'initial\n' and index.read_bytes() == before
    assert hgflow.current(target)['bookmark'] == 'keep'


def test_external_share_trust_and_forget(client, repo, tmp_path):
    other = tmp_path / 'outside'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(other))
    sid = create(client)
    path = str(other)
    assert post(client, 'git', sid, action='worktree-register', path=path)[0] == 403
    session.set_trust(other, False)
    assert len(find_shares(client, sid, repo)) == 2
    assert post(client, 'git', sid, action='worktree-register', path=path)[0] == 200
    c = share(client, path=path)
    assert not c.agent.cfg['project_instructions']
    client.hub.remove(c.dir.name)
    assert post(client, 'git', sid, action='worktree-remove', path=path, confirm=True)[0] != 200
    assert post(client, 'git', sid, action='worktree-dismiss', path=path, confirm=True)[0] != 200
    assert post(client, 'git', sid, action='worktree-forget', path=path, confirm=True)[0] == 200
    assert len(get(client, 'git-summary', folder=str(repo))[1]['worktrees']) == 1
    assert (other / 'code').exists()
    with pytest.raises(workbench.WorkbenchError) as err:
        share(client, path=path)
    assert err.value.status == 409


def test_remove_registered_external_share_requires_live_trust_and_idle(client, repo, tmp_path, system_trash):
    target = tmp_path / 'external'
    hg(repo, '--config', 'extensions.share=', 'share', '--relative', str(repo), str(target))
    session.set_trust(target, True)
    sid = create(client)
    assert post(client, 'git', sid, action='worktree-register', path=str(target))[0] == 200
    args = dict(action='worktree-remove', path=str(target), confirm=True)
    session.set_trust(target, False)
    assert post(client, 'git', sid, **args)[0] != 200
    session.set_trust(target, True)
    occupied = session.create(target, interactive=True)
    assert post(client, 'git', sid, **args)[0] == 409
    client.hub.remove(occupied.name)
    (target / 'code').write_text('keep edits')
    assert post(client, 'git', sid, **args)[0] == 409
    hg(target, 'revert', '--no-backup', 'code')
    assert post(client, 'git', sid, **args) == (200, {'trashed': True})
    assert (system_trash / target.name / 'code').exists() and (repo / 'code').exists()
    assert str(target) not in workbench.read_json(hgshares.registry(repo))


def test_no_remove_while_active_dirty_or_replaced(client, repo):
    sid = create(client)
    c = share(client, mode='folder')
    folder = c.cwd

    def refused(reason):
        status, response = post(client, 'git', sid, action='worktree-remove', path=str(folder), confirm=True)
        assert status == 409 and reason in response['error'], response
        assert folder.is_dir()

    refused('active conversations')
    client.hub.remove(c.dir.name)
    assert folder.exists()
    (folder / 'code').write_text('keep')
    refused('pending')
    hg(folder, 'revert', '--no-backup', 'code')
    original = folder.rename(folder.with_name('moved'))
    folder.symlink_to(original, target_is_directory=True)
    refused('replaced')
    assert (original / 'code').read_text() == 'initial\n'


def test_remove_clean_share_after_switching_away_from_unmerged_commit(client, repo, system_trash):
    sid = create(client)
    c = share(client, branch='topic')
    folder = c.cwd
    client.hub.remove(c.dir.name)
    (folder / 'code').write_text('independent')
    hg(folder, 'commit', '-m', 'independent')
    node = hgflow.current(folder)['node']
    hg(folder, 'update', '--check', '-r', '0')
    status, result = post(client, 'git', sid, action='worktree-remove', path=str(folder), confirm=True)
    assert status == 200, result
    assert not folder.exists() and (repo / 'code').read_text() == 'initial\n'
    assert hg(repo, 'cat', '-r', node, 'code') == 'independent'


def test_explicit_branch_and_divergent_merge(client, repo):
    main = create(client)
    c = share(client, mode='branch', branch='feature')
    assert hgflow.current(c.cwd)['branch'] == 'feature'
    (c.cwd / 'code').write_text('feature')
    hg(c.cwd, 'commit', '-m', 'first')
    (repo / 'other').write_text('main')
    hg(repo, 'add', 'other')
    hg(repo, 'commit', '-m', 'second')
    request = {'action': 'merge-back', 'path': str(c.cwd), 'commit': hgflow.current(c.cwd)['node']}
    assert post(client, 'git', main, **request)[0] != 200
    status, result = post(client, 'git', main, confirm=True, **request)
    assert status == 200 and result['result'] == 'diverged', result
    assert hgflow.current(repo)['merging'] and (repo / 'code').read_text() == 'feature'


def test_running_task_and_nested_terminal_block_removal(client, repo, monkeypatch):
    from types import SimpleNamespace
    sid = create(client)
    c = share(client, mode='folder')
    folder = c.cwd
    args = {'action': 'worktree-remove', 'path': str(folder), 'confirm': True}
    with monkeypatch.context() as m:
        m.setattr(c, 'busy', True)
        status, response = post(client, 'git', sid, **args)
        assert status == 409 and 'model' in response['error']
    client.hub.remove(c.dir.name)
    sub = folder / 'sub'
    sub.mkdir()
    with monkeypatch.context() as m:
        terminal = SimpleNamespace(cwd=sub, process=SimpleNamespace(poll=lambda: None))
        m.setitem(client.hub.workbench.terminals, 'nested', terminal)
        status, response = post(client, 'git', sid, **args)
        assert status == 409 and 'terminals' in response['error']
    assert folder.is_dir()


def find_shares(client, sid, repo):
    status, result = post(client, 'hg-discover', sid, expected_cwd=str(repo))
    assert status == 200, result
    return result['worktrees']


def test_native_shares_discovered_without_granting_access(client, repo, tmp_path):
    from freehand import hgshares
    sid = create(client)
    a = tmp_path / 'native-one'
    b = tmp_path / 'native-two'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(a))
    hg(repo, '--config', 'extensions.share=', 'share', '--relative', str(repo), str(b))
    (tmp_path / 'alias').symlink_to(a, target_is_directory=True)
    other = tmp_path / 'other'
    hg(repo, 'init', str(other))
    hg(repo, '--config', 'extensions.share=', 'share', '-U', str(other), str(tmp_path / 'other-copy'))
    rows = find_shares(client, sid, repo)
    assert [w['path'] for w in rows] == list(map(str, (repo, a, b)))
    for w in rows[1:]:
        assert w['unregistered'] and not w['managed'] and 'changes' not in w
    assert not hgshares.registry(repo).exists()
    assert post(client, 'switch-worktree', sid, **{'from': str(repo), 'path': str(a)})[0] == 409
    assert post(client, 'git', sid, action='worktree-register', path=str(a))[0] == 403
    session.set_trust(a, True)
    hg(a, 'bookmark', 'review')
    rows = get(client, 'git', sid)[1]['worktrees']
    assert rows[1]['branch'] == 'default' and rows[1]['bookmark'] == 'review'
    assert 'branch' not in rows[2] and 'bookmark' not in rows[2]
    here = hgshares.locations(a, hgflow.status(a))
    assert not here.get('main')
    assert {w['path'] for w in here['worktrees']} == {str(repo), str(a), str(b)}
    assert all('changes' not in w for w in here['worktrees'] if w['path'] != str(a))
    assert post(client, 'git', sid, action='worktree-register', path=str(a))[0] == 200
    assert post(client, 'switch-worktree', sid, **{'from': str(repo), 'path': str(a)})[0] == 200
    rows = get(client, 'git', sid)[1]['worktrees']
    assert [w['path'] for w in rows] == list(map(str, (repo, a, b)))
    assert rows[1]['rev'] == 0 and not rows[1]['managed'] and rows[2]['unregistered']


def test_discover_known_and_managed_folders_without_registry(client, repo, tmp_path):
    from freehand import hgshares
    from freehand.runtime import auth
    nested = tmp_path / 'separate' / 'external'
    nested.parent.mkdir()
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(nested))
    second = nested.parent / 'also-external'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(second))
    session.set_trust(nested, True)
    folder = auth.home() / 'worktrees/hg/old-share'
    folder.parent.mkdir(parents=True)
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(folder))
    status = hgflow.status(repo)
    assert [w['path'] for w in hgshares.locations(repo, status)['worktrees']] == [str(repo)]
    rows = find_shares(client, create(client), repo)
    assert {w['path'] for w in rows} == {str(repo), str(nested), str(second), str(folder)}
    assert [w['path'] for w in hgshares.locations(repo)['worktrees']] == [str(repo)]
    session.set_trust(repo, False)
    assert [w['path'] for w in hgshares.locations(repo, status)['worktrees']] == [str(repo)]
    assert all(w['unregistered'] and not w['managed'] for w in rows[1:])
    assert not hgshares.registry(repo).exists()


def test_select_native_siblings_only_listed_after_search(client, repo, tmp_path):
    from freehand import hgshares
    sid = create(client)
    a, b = tmp_path / 'sibling-a', tmp_path / 'sibling-b'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(a))
    hg(repo, '--config', 'extensions.share=', 'share', '--relative', str(repo), str(b))
    session.set_trust(a, True)
    assert [w['path'] for w in get(client, 'git-summary', folder=str(repo))[1]['worktrees']] == [str(repo)]
    find_shares(client, sid, repo)
    summary = get(client, 'git-summary', folder=str(repo))[1]
    assert [w['path'] for w in summary['worktrees']] == list(map(str, (repo, a, b)))
    assert summary['worktrees'][1]['selectable'] and summary['worktrees'][2]['needsTrust']
    assert share(client, path=str(a)).cwd == a
    with pytest.raises(workbench.WorkbenchError) as err:
        share(client, path=str(b))
    assert err.value.status == 409

    def move(src, dst):
        return post(client, 'switch-worktree', sid, **{'from': str(src), 'path': str(dst)})[0]

    assert move(repo, a) == 200
    assert move(a, b) == 409
    session.set_trust(b, True)
    assert move(a, b) == 200
    assert move(b, repo) == 200
    assert not hgshares.registry(repo).exists()
    assert post(client, 'git', sid, action='worktree-remove', path=str(a), confirm=True)[0] != 200
    assert (a / 'code').is_file()
    hg(repo, 'init', str(tmp_path / 'different'))
    b.rename(tmp_path / 'moved')
    hg(repo, '--config', 'extensions.share=', 'share', '-U', str(tmp_path / 'different'), str(b))
    assert move(repo, b) == 409


def test_shares_in_neighbouring_worktree_group(client, repo, tmp_path):
    group = tmp_path / (repo.name + '-worktrees')
    group.mkdir()
    target = group / 'one'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(target))
    rows = find_shares(client, create(client), repo)
    assert [w['path'] for w in rows] == list(map(str, (repo, target)))


def test_native_sharedpath_spelling(client, repo, tmp_path):
    from freehand import hgshares
    share_path = tmp_path / 'native'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(share_path))
    pointer = share_path / '.hg/sharedpath'
    pointer.write_bytes(pointer.read_bytes() + b'\n')
    assert hgshares.main_root(share_path) == repo
    sid = create(client)
    assert str(share_path) in {w['path'] for w in find_shares(client, sid, repo)}
    session.set_trust(share_path, True)
    alias = repo.with_name(repo.name.upper())
    if alias.exists() and alias.samefile(repo):
        pointer.write_text(str(alias / '.hg'))
        assert str(share_path) in {w['path'] for w in get(client, 'git', sid)[1]['worktrees']}
        assert hgshares.main_root(share_path) == repo
    for src, dst in ((repo, share_path), (share_path, repo)):
        assert post(client, 'switch-worktree', sid, **{'from': str(src), 'path': str(dst)})[0] == 200


def test_find_shares_remembers_only_matching_paths_without_granting_access(client, repo, tmp_path):
    from freehand import hgshares
    sid = create(client)
    group = tmp_path / 'parallel tasks'
    group.mkdir()
    a, b = group / 'first', group / 'second'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(a))
    hg(repo, '--config', 'extensions.share=', 'share', '--relative', str(repo), str(b))
    (group / 'alias').symlink_to(a, target_is_directory=True)
    other = tmp_path / 'other'
    hg(repo, 'init', str(other))
    hg(repo, '--config', 'extensions.share=', 'share', '-U', str(other), str(group / 'unrelated'))
    hidden = group / 'deeper'
    hidden.mkdir()
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(hidden / 'too-deep'))
    (tmp_path / 'shortcut').symlink_to(hidden, target_is_directory=True)

    def paths():
        return [w['path'] for w in get(client, 'git-summary', folder=str(repo))[1]['worktrees']]

    assert paths() == [str(repo)]
    assert post(client, 'hg-discover', sid, expected_cwd=str(group))[0] == 409
    session.set_trust(repo, False)
    assert post(client, 'hg-discover', sid, expected_cwd=str(repo))[0] == 403
    session.set_trust(repo, True)
    for _ in range(2):
        status, result = post(client, 'hg-discover', sid, expected_cwd=str(repo))
        assert status == 200, result
        assert result['scan']['parents'] == [str(tmp_path)]
        assert result['scan']['other'] == 2
        assert [w['path'] for w in result['worktrees']] == paths() == list(map(str, (repo, a, b)))
        assert all(w['needsTrust'] and not w['managed'] for w in result['worktrees'][1:])
    assert not hgshares.registry(repo).exists()
    assert session.trust(a) is None and session.trust(b) is None
    assert post(client, 'switch-worktree', sid, **{'from': str(repo), 'path': str(a)})[0] == 409
    b.rename(hidden / 'moved')
    hg(repo, '--config', 'extensions.share=', 'share', '-U', str(other), str(b))
    assert paths() == [str(repo), str(a)]
    session.set_trust(a, True)
    assert post(client, 'switch-worktree', sid, **{'from': str(repo), 'path': str(a)})[0] == 200
    status, result = post(client, 'hg-discover', sid, expected_cwd=str(a))
    # From the Share, the deeper group is now an immediate neighbour.
    assert status == 200 and result['scan']['parents'] == sorted(map(str, (tmp_path, group)))
    assert {w['path'] for w in result['worktrees']} == {str(a), str(repo), str(hidden / 'too-deep')}
    assert set(paths()) == {str(a), str(repo), str(hidden / 'too-deep')}


def test_dismiss_discovered_share_only_forgets_saved_path(client, repo, tmp_path):
    from freehand import hgshares
    sid = create(client)
    target = tmp_path / 'external'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(target))
    (target / 'code').write_text('local edits')
    session.set_trust(target, True)
    assert len(find_shares(client, sid, repo)) == 2
    args = {'action': 'worktree-dismiss', 'path': str(target)}
    assert post(client, 'git', sid, **args)[0] == 400
    assert post(client, 'git', sid, action='worktree-dismiss', path=str(repo), confirm=True)[0] == 400
    assert post(client, 'git', sid, **args, confirm=True)[0] == 200
    assert post(client, 'git', sid, **args, confirm=True)[0] == 409
    assert [w['path'] for w in get(client, 'git-summary', folder=str(repo))[1]['worktrees']] == [str(repo)]
    assert not hgshares.registry(repo).exists()
    assert session.trust(target) is True and (target / 'code').read_text() == 'local edits'
    assert len(find_shares(client, sid, repo)) == 2


def test_hide_managed_share_preserves_files_and_ownership(client, repo):
    sid = create(client)
    status, result = post(client, 'git', sid, action='worktree-add', mode='folder', base='0')
    assert status == 200
    target = Path(result['share'])
    (target / 'code').write_text('keep local edits')
    args = {'action': 'worktree-hide', 'path': str(target)}
    assert post(client, 'git', sid, **args)[0] == 400
    assert post(client, 'git', sid, **args, confirm=True)[0] == 200
    assert [w['path'] for w in get(client, 'git-summary', folder=str(repo))[1]['worktrees']] == [str(repo)]
    rows = find_shares(client, sid, repo)
    assert len(rows) == 2 and rows[1]['managed'] and rows[1]['path'] == str(target)
    assert post(client, 'git', sid, action='worktree-remove', path=str(target), confirm=True)[0] == 409
    assert (target / 'code').read_text() == 'keep local edits'


def test_create_share_from_trusted_native_share_only(client, repo, tmp_path):
    from freehand import hgshares
    external = tmp_path / 'native'
    hg(repo, '--config', 'extensions.share=', 'share', '--relative', str(repo), str(external))
    session.set_trust(external, True)
    c = share(client, path=str(external))
    hg(external, 'bookmark', 'start')
    args = dict(action='worktree-add', mode='bookmark', base='start', branch='feature/中文 名称')
    session.set_trust(repo, False)
    assert not hgshares.locations(external, include_saved=True)['can_create']
    assert post(client, 'git', c.dir.name, **args)[0] != 200
    session.set_trust(repo, True)
    assert get(client, 'git', c.dir.name)[1]['can_create']
    status, result = post(client, 'git', c.dir.name, **args)
    assert status == 200, result
    folder = Path(result['share'])
    assert hgflow.current(folder)['bookmark'] == args['branch']
    assert hgflow.current(external)['bookmark'] == 'start'
    assert [w['path'] for w in get(client, 'git', c.dir.name)[1]['worktrees'] if w['managed']] == [str(folder)]
    assert str(external) not in hgshares.read_json(hgshares.registry(repo))
    assert post(client, 'switch-worktree', c.dir.name, **{'from': str(external), 'path': str(folder)})[0] == 200


def test_failed_creation_leaves_no_share_or_registry(client, repo, monkeypatch):
    from freehand import hgshares
    from freehand.runtime import auth
    from freehand.vcs import HgError
    sid = create(client)
    parent = auth.home() / 'worktrees/hg'
    for mode, name in [('bookmark', 'default'), ('branch', 'default'), ('branch', 'tip')]:
        assert post(client, 'git', sid, action='worktree-add', mode=mode, branch=name)[0] in (400, 409)

    def fail_name(root, *args, **kwargs):
        if args[0] == 'bookmark':
            raise HgError('Cannot set bookmark')
        return hg(root, *args, **kwargs)

    monkeypatch.setattr(hgshares, 'hg', fail_name)
    assert post(client, 'git', sid, action='worktree-add', mode='bookmark', branch='test')[0] != 200
    assert not hgshares.registry(repo).exists() and not list(parent.iterdir())
    assert (repo / 'code').read_text() == 'initial\n'


def test_hg_discovery_excludes_windows_junctions(tmp_path, monkeypatch):
    from freehand import vcs
    from freehand.runtime import osutil

    main, share = tmp_path / '主仓库', tmp_path / 'Share 目录'
    meta = share / '.hg'
    (main / '.hg').mkdir(parents=True)
    meta.mkdir(parents=True)
    (meta / 'requires').write_bytes(b'shared\n')
    (meta / 'sharedpath').write_text(str(main / '.hg'), encoding='utf-8')
    assert vcs.hg_root(share) == share and hgshares._points_to(share, main)
    # Windows junctions are not reported by Path.is_symlink().
    monkeypatch.setattr(osutil, 'is_link', lambda path: path == meta)
    assert vcs.hg_root(share) is None
    assert not hgshares._points_to(share, main)


def test_unreadable_registry_blocks_creation_and_listing(client, repo, monkeypatch):
    sid = create(client)
    first = share(client, branch='private').cwd
    path = hgshares.registry(repo)
    original = path.read_bytes()
    for damaged in (original.rstrip()[:-1], b'[]', b'{"/bad": {}}', b'\xff'):
        path.write_bytes(damaged)
        code, error = post(client, 'git', sid, action='worktree-add', mode='folder', directory='second')
        assert code == 409 and path.name in str(error)
        assert path.read_bytes() == damaged and not (first.parent / 'second').exists()
        with pytest.raises(workbench.WorkbenchError, match=path.name):
            hgshares.locations(repo, scan=True)
    path.write_bytes(original)
    read = hgshares.osutil.read_text

    def deny(file):
        if file == path:
            raise PermissionError
        return read(file)

    with monkeypatch.context() as patch:
        patch.setattr(hgshares.osutil, 'read_text', deny)
        assert post(client, 'git', sid, action='worktree-add', mode='folder', directory='second')[0] == 409
    assert path.read_bytes() == original and hgflow.current(first)['bookmark'] == 'private'
    assert post(client, 'git', sid, action='worktree-add', mode='folder', directory='second')[0] == 200
    assert len(hgshares.locations(repo)['worktrees']) == 3
