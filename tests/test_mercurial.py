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
    assert Snapshots(d, repo / '.hg').disabled
    with pytest.raises(SnapshotError):
        snaps._check_restore([('A', '.hg/test')])
    with pytest.raises(SnapshotError):
        outer = Snapshots(d, tmp_path)
        outer._check_restore([('D', Path(repo).name)])
