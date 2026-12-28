"""Mercurial integration, always using disposable repositories and no user config."""
import shutil
from pathlib import Path

import pytest

from freehand import session, vcs
from freehand.snapshots import SnapshotError, Snapshots
from freehand.vcs import hg


@pytest.fixture
def repo(tmp_path, monkeypatch):
    if not shutil.which('hg'):
        pytest.skip('Mercurial not installed')
    monkeypatch.setenv('HGRCPATH', '')
    monkeypatch.setenv('HGUSER', 'Tester <test@example.org>')
    monkeypatch.setenv('FREEHAND_HOME', str(tmp_path / 'home'))
    root = tmp_path / 'source'
    root.mkdir()
    hg(root, 'init')
    (root / 'code').write_text('initial\n')
    hg(root, 'add', 'code')
    hg(root, 'commit', '-m', 'initial')
    return root


def test_discovery(repo, monkeypatch):
    child = repo / 'child'
    child.mkdir()
    assert vcs.hg_root(child) == repo and session.project_key(child) == str(repo)
    assert not vcs.hg_root(repo.parent)
    (child / '.git').mkdir()
    assert not vcs.hg_root(child)
    monkeypatch.setenv('PATH', '')
    with pytest.raises(vcs.HgError, match='Install hg'):
        hg(repo, 'status')


def test_warm_index_obeys_new_hg_ignores_at_send(repo, tmp_path):
    from freehand import snapshots
    session.set_trust(repo, True)
    (repo / 'notes.local').write_text('draft')
    snapshots.warm_async(repo).join(10)
    d = tmp_path / 'session'
    d.mkdir()
    snaps = Snapshots(d, repo)
    assert (snaps.git_dir / 'warm-index').exists()
    (repo / '.hgignore').write_text('syntax: glob\n*.local\n')
    assert snaps.checkpoint('first')
    assert set(snaps._git('ls-files').splitlines()) == {'code', '.hgignore'}
    assert (repo / 'notes.local').read_text() == 'draft'


@pytest.mark.parametrize('warm', [False, True])
def test_large_hg_first_snapshot_packs_blobs_and_restores_the_send_time_tree(repo, tmp_path, warm):
    from freehand import snapshots

    session.set_trust(repo, True)
    snaps = Snapshots(session.create(repo, interactive=True), repo)
    for i in range(300):
        (repo / f'item-{i}').write_bytes(f'line {i}\r\n'.encode())
    (repo / '.hgignore').write_text('syntax: glob\n*.local\ncode\n')
    (repo / 'private.local').write_text('ignored')
    (repo / 'large').write_bytes(b'x' * (snapshots.MAX_FILE_BYTES + 1))
    data = repo / '数据 1.bin'
    data.write_bytes(b'\x00before')
    if warm:
        snapshots.warm_async(repo).join(15)
        assert (snaps.git_dir / 'warm-index').is_file() and not snaps.entries()
    data.write_bytes(b'\x00at send\xff')
    commit = snaps.checkpoint('first')
    assert commit, snaps.disabled
    counts = dict(line.split(': ', 1) for line in snaps._git('count-objects', '-v').splitlines())
    assert int(counts['in-pack']) >= 300
    assert not snaps._git('config', '--local', '--get', 'core.bigFileThreshold', check=False)
    paths = set(snaps._git('ls-tree', '-r', '-z', '--name-only', commit).split('\0')[:-1])
    assert paths == {'code', '.hgignore', data.name, *(f'item-{i}' for i in range(300))}
    data.unlink()
    (repo / 'item-42').write_bytes(b'edit')
    (repo / 'private.local').write_text('still mine')
    snaps.finish(commit, snaps.diff(commit, max_chars=0)['to'])
    snaps.undo(require_end=True)
    assert data.read_bytes() == b'\x00at send\xff'
    assert (repo / 'item-42').read_bytes() == b'line 42\r\n'
    assert (repo / 'private.local').read_text() == 'still mine'


def test_hg_snapshots(repo, tmp_path):
    d = tmp_path / 'session'
    d.mkdir()
    snaps = Snapshots(d, repo)
    nested = repo / 'nested'
    nested.mkdir()
    hg(nested, 'init')
    for folder in [repo, nested]:
        (folder / '.hgignore').write_text('syntax: glob\ncode\n*.local\n')
        (folder / 'x.local').write_text('untouched')
    start = snaps.checkpoint('edit')
    assert start, snaps.disabled
    assert set(snaps._git('ls-files').splitlines()) == {'code', '.hgignore', 'nested/.hgignore'}
    (repo / 'code').write_text('modified')
    hg(repo, 'commit', '-m', 'changed')
    node = hg(repo, 'id', '-i')
    snaps.finish(start, snaps._commit('end'))
    assert snaps.undo(require_end=True)[1] == [('M', 'code')]
    assert (repo / 'code').read_text() == 'initial\n'
    assert hg(repo, 'id', '-i').strip().rstrip('+') == node.strip()
    assert 'M code' in hg(repo, 'status').splitlines()


def test_legacy_metadata_never_restored(repo, tmp_path):
    d = tmp_path / 'session'
    d.mkdir()
    snaps = Snapshots(d, repo)
    snaps.checkpoint('start')
    meta = repo / '.hg' / 'test'
    meta.write_text('old')
    snaps._git('add', '-f', '.hg/test')
    snaps._git('commit', '-qm', 'legacy')
    old = snaps._git('rev-parse', 'HEAD').strip()
    meta.write_text('new')
    assert not snaps.diff(old)['patch']
    assert not snaps.restore(old)
    assert meta.read_text() == 'new' and '.hg/test' not in snaps._git('ls-files')
    protected = Snapshots(d, repo / '.hg')
    assert protected.disabled
    with pytest.raises(SnapshotError):
        protected.restore(old)
    with pytest.raises(SnapshotError):
        snaps._check_restore([('A', '.hg/test')])
    with pytest.raises(SnapshotError):
        outer = Snapshots(d, tmp_path)
        outer._check_restore([('D', Path(repo).name)])


@pytest.fixture
def client(repo):
    from test_server import Client
    c = Client(repo)
    session.set_trust(repo, True)
    yield c
    c.close()


def test_hg_workbench(repo, client):
    from test_workbench import create, get, post
    hg(repo, 'bookmark', 'start')
    summary = get(client, 'git-summary', folder=str(repo))[1]
    assert summary['vcs'] == 'hg' and summary['branch'] == 'default' and summary['bookmark'] == 'start'
    sid = create(client)
    assert summary['cwd'] == get(client, 'git', sid)[1]['cwd'] == str(repo)
    assert post(client, 'git', sid, action='switch', branch='0', expected_cwd=str(repo.parent))[0] == 409
    (repo / 'extra').write_text('additional\n')
    (repo / 'code').write_text('changed\n')
    assert '+changed' in get(client, 'git-diff', sid, path='code')[1]['patch']
    assert get(client, 'git-diff', sid, path='../outside')[0] != 200
    assert post(client, 'git', sid, action='switch', branch='start')[0] == 200
    assert post(client, 'git', sid, action='stage', paths=['extra'])[0] != 200
    assert post(client, 'git', sid, action='add', paths=['extra'])[0] == 200
    assert post(client, 'git', sid, action='commit', message='updates')[0] == 200
    data = get(client, 'git', sid)[1]
    assert data['files'] == [] and data['history'][0]['desc'] == 'updates' and data['rev'] == 1
    assert '+additional' in get(client, 'git-commit', sid, commit=data['node'])[1]['patch']
    assert post(client, 'git', sid, action='switch', branch='0')[0] == 200
    assert (repo / 'code').read_text() == 'initial\n'
    assert post(client, 'git', sid, action='switch', branch='start')[0] == 200
    assert (repo / 'extra').exists()


@pytest.mark.parametrize('bookmark', [False, True])
def test_switch_keeps_nonconflicting_edits_and_refuses_overwrites(repo, client, bookmark):
    from freehand import hgflow
    from test_workbench import create, post

    hg(repo, 'branch', 'topic')
    (repo / 'new').write_text('in topic')
    hg(repo, 'add', 'new')
    hg(repo, 'commit', '-m', 'new file')
    node = hgflow.current(repo)['node']
    hg(repo, 'bookmark', 'review')
    hg(repo, 'update', '-r', '0')
    sid = create(client)
    args = (dict(action='bookmark-activate', old='review', node=node, confirm=True) if bookmark
            else dict(action='switch', branch='topic'))
    (repo / 'code').write_text('local tracked change')
    (repo / 'extra').write_text('local untracked')
    (repo / 'new').write_text('must not overwrite')
    assert post(client, 'git', sid, **args)[0] in (400, 409)
    assert (repo / 'new').read_text() == 'must not overwrite' and hgflow.current(repo)['branch'] == 'default'
    (repo / 'new').unlink()
    status, result = post(client, 'git', sid, **args)
    assert status == 200, result
    assert hgflow.current(repo)['node'] == node
    assert (repo / 'code').read_text() == 'local tracked change'
    assert (repo / 'extra').read_text() == 'local untracked' and (repo / 'new').read_text() == 'in topic'
    (repo / 'new').write_text('tracked conflict')
    assert post(client, 'git', sid, action='switch', branch='0')[0] in (400, 409)
    assert hgflow.current(repo)['node'] == node and (repo / 'new').read_text() == 'tracked conflict'


def test_export_keeps_files_not_mercurial_metadata(repo, client, tmp_path):
    from test_workbench import create, post
    sid = create(client)
    target = tmp_path / 'export'
    assert post(client, 'save-as', sid, path='.', destination=str(target))[0] == 200
    assert (target / 'code').read_text() == 'initial\n' and not (target / '.hg').exists()
    workspace = create(client, no_project=True)
    cwd = client.hub.controller(workspace).cwd
    (cwd / '.hg').mkdir()
    (cwd / '.hg/sharedpath').write_text(str(repo / '.hg'))
    moved = tmp_path / 'moved'
    assert post(client, 'promote', workspace, move=True, confirm=True, destination=str(moved))[0] == 400
    assert (cwd / '.hg/sharedpath').exists() and not moved.exists()


def test_undo_preserves_existing_hg_ignored_files_when_the_rules_change(repo, tmp_path):
    folder = tmp_path / 'session'
    folder.mkdir()
    snaps = Snapshots(folder, repo)
    (repo / '.hgignore').write_text('syntax: glob\n*.local\n')
    (repo / 'personal.local').write_text('mine')
    commit = snaps.checkpoint('change rules')
    (repo / '.hgignore').write_text('')
    (repo / 'new.local').write_text('added')
    snaps.finish(commit, snaps.diff(commit, max_chars=0)['to'])
    assert {p for _, p in snaps.changes_since(commit)} == {'.hgignore', 'new.local'}
    snaps.undo(require_end=True)
    assert (repo / 'personal.local').read_text() == 'mine' and not (repo / 'new.local').exists()
    assert (repo / '.hgignore').read_text() == 'syntax: glob\n*.local\n'
