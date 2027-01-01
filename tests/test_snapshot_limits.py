"""Bound individual files and manually reclaim unused snapshots without expiring live undo history."""
import os
import time

import pytest

from freehand import cli, session, snapshots
from freehand.snapshots import Snapshots


@pytest.fixture()
def store(tmp_path, isolated_home):
    work = tmp_path / 'work'
    work.mkdir()
    return Snapshots(session.create(work, interactive=True), work)


def finish(store, start):
    diff = store.diff(start)
    store.finish(start, diff['to'])
    return diff


def test_index_updates_read_once_and_preserve_other_worktrees(store, monkeypatch, tmp_path):
    other = {'commit': 'other', 'workdir': str(tmp_path / 'elsewhere')}
    session._atomic_write_json(store.index, [other])
    reads = []
    read = snapshots.osutil.read_text

    def count(path):
        if path == store.index:
            reads.append(path)
        return read(path)

    monkeypatch.setattr(snapshots.osutil, 'read_text', count)
    start = store.checkpoint('sample')
    assert start and len(reads) == 1
    store.finish(start, start)
    assert len(reads) == 2
    assert store.preview_restore_to(start) == [] and len(reads) == 3
    assert store.drop(start) and len(reads) == 4
    assert store._all_entries() == [other]


def test_undo_keeps_another_checkout_record_published_during_restore(store, tmp_path, monkeypatch):
    start = store.checkpoint('first')
    store.finish(start, start)
    other = {'commit': 'new', 'workdir': str(tmp_path / 'different')}
    apply = store._apply

    def publish(*args, **kwargs):
        result = apply(*args, **kwargs)
        session._atomic_write_json(store.index, store._all_entries() + [other])
        return result

    monkeypatch.setattr(store, '_apply', publish)
    assert store.undo(expected=start)
    assert store._all_entries() == [other]


def test_downloads_are_excluded_but_an_ordinary_document_is_saved(store):
    assert snapshots.MAX_FILE_BYTES == 10 * 1024**2
    for name in ['demo.part', 'test.crdownload', 'sample.DOWNLOAD']:
        (store.workdir / name).touch()
    (store.workdir / 'data.csv').write_bytes(b'a' * 1_500_000)
    (store.workdir / 'exact').write_bytes(b'a' * snapshots.MAX_FILE_BYTES)
    (store.workdir / 'large').write_bytes(b'b' * (snapshots.MAX_FILE_BYTES + 1))
    start = store.checkpoint('initial')
    assert store._git('ls-tree', '--name-only', start).splitlines() == ['data.csv', 'exact']
    assert not store.changes_since(start)

def test_growing_file_is_not_a_deletion_even_when_forced(store, monkeypatch):
    monkeypatch.setattr(snapshots, "MAX_FILE_BYTES", 10)
    movie, note = store.workdir / "video.bin", store.workdir / "note"
    movie.touch()
    note.write_text("before")
    start = store.checkpoint("download")
    movie.write_bytes(b"x" * 11)
    note.write_text("after")
    diff = finish(store, start)
    assert [f["path"] for f in diff["files"]] == ["note"] and "video.bin" not in diff["patch"]
    assert not store._git("ls-tree", diff["to"], "--", "video.bin")
    movie.write_bytes(b"y" * 20)
    assert store.restore_paths(start, ["video.bin"]) == []
    assert store.undo(require_end=True, force=True)[1] == [("M", "note")]
    assert movie.read_bytes() == b"y" * 20 and note.read_text() == "before"


def test_no_new_snapshot_when_disk_space_is_low(store, monkeypatch):
    monkeypatch.setattr(snapshots, "MIN_FREE_BYTES", 10**18)
    assert store.checkpoint("low space") is None and "disk" in store.disabled
    monkeypatch.setattr(snapshots, "MIN_FREE_BYTES", 0)
    assert store.checkpoint("ok")


def test_grown_after_turn_is_safe_even_in_force_and_single_file_restore(store, monkeypatch):
    monkeypatch.setattr(snapshots, "MAX_FILE_BYTES", 12)
    path = store.workdir / "notes.txt"
    path.write_bytes(b"original")
    start = store.checkpoint("edit")
    path.write_bytes(b"new")
    finish(store, start)
    path.write_bytes(b"later changes" * 10)
    assert store.restore_paths(start, [path.name]) == []
    assert store.undo(require_end=True, force=True)[1] == []
    assert path.read_bytes() == b"later changes" * 10


def test_manual_gc_keeps_live_and_trashed_boundaries_and_never_touches_project(store, isolated_home, capsys):
    work = store.workdir
    path = work / 'save.txt'
    path.write_bytes(os.urandom(2048))
    gone = store.checkpoint('unused')
    oid = store._git('rev-parse', gone + ':save.txt').strip()
    old = int(time.time() - 40 * 86400)
    for item in (store.git_dir / 'objects').glob('??/*'):
        os.utime(item, (old, old))
    path.write_text('first')
    live = store.checkpoint('live')
    path.write_text('second')
    end = finish(store, live)['to']
    other = Snapshots(session.create(work, interactive=True), work)
    path.write_text('third')
    kept = other.checkpoint('trash')
    trash = isolated_home / 'trash'
    trash.mkdir(exist_ok=True)
    other.index.parent.rename(trash / 'trashed')
    assert store.drop(gone)
    directory = store.git_dir / 'objects' / 'ff'
    directory.mkdir(exist_ok=True)
    stale, recent = directory / 'tmp_obj_stale', directory / 'tmp_obj_recent'
    stale.write_bytes(b'a')
    recent.touch()
    os.utime(stale, (old, old))
    lock = store.git_dir / 'index.lock'
    lock.touch()
    assert cli.main(['gc', '--snapshots']) == 0
    assert stale.exists() and lock.exists() and store.index.exists()
    assert 'preview only' in capsys.readouterr().out
    lock.unlink()
    with pytest.MonkeyPatch.context() as patch:
        future = time.time() + 31 * 86400
        patch.setattr(time, 'time', lambda: future)
        os.utime(recent, (future, future))
        assert cli.main(['gc', '--snapshots', '--dry-run', '--yes']) == 0
        assert '1 unused snapshot references' in capsys.readouterr().out and stale.exists()
        assert store._git('cat-file', '-t', oid).strip() == 'blob'
        assert cli.main(['gc', '--snapshots', '--yes']) == 0
        assert 'skipped' not in capsys.readouterr().out
    assert not stale.exists() and recent.exists() and (trash / 'trashed').exists()
    assert not store._git('cat-file', '-t', oid, check=False).strip()
    for commit, body in [(live, 'first'), (end, 'second'), (kept, 'third')]:
        assert store._git('show', commit + ':save.txt') == body
    assert path.read_text() == 'third'
    assert store.entries()[0]['commit'] == live


def test_manual_gc_skips_busy_and_unreadable_stores(store, capsys):
    start = store.checkpoint('still needed')
    with store._locked():
        assert cli.main(['gc', '--snapshots', '--yes']) == 0
        assert 'busy' in capsys.readouterr().out
    store.index.write_text('{')
    assert cli.main(['gc', '--snapshots', '--yes']) == 0
    assert 'skipped' in capsys.readouterr().out
    assert store.index.read_text() == '{' and store._git('rev-parse', snapshots.PIN + start).strip() == start


def test_over_a_hundred_idle_checkpoints_survive_manual_gc(store, monkeypatch):
    start = store.checkpoint('first')
    old = time.time() - 40 * 86400
    store._save([dict(store.entries()[0], time=old, label=str(i)) for i in range(105)])
    future = time.time() + 31 * 86400
    monkeypatch.setattr(time, 'time', lambda: future)
    assert cli.main(['gc', '--snapshots', '--yes']) == 0
    assert len(store.entries()) == 105 and store.has_checkpoint(start)
    assert store._git('rev-parse', snapshots.PIN + start).strip() == start


def test_large_turn_does_not_lose_its_checkpoint(store):
    for i in range(11):
        with (store.workdir / f'asset-{i}').open('wb') as stream:
            stream.write(bytes([i]))
            stream.truncate(snapshots.MAX_FILE_BYTES)
    start = store.checkpoint('110 MiB before compression')
    assert start and store.has_checkpoint(start)
    assert len(store._git('ls-tree', '--name-only', start).splitlines()) == 11


def test_manual_gc_preserves_older_branch_and_put_back_handles(store, monkeypatch):
    path = store.workdir / 'a.txt'
    path.write_text('version one')
    start = store.checkpoint('edit')
    store._git('commit', '--no-verify', '-qm', 'earlier snapshot chain')
    older = store._git('rev-parse', 'HEAD')
    path.write_text('model edit')
    finish(store, start)
    path.write_text('user edit')
    store.undo(require_end=True, force=True)
    before, paths = store.overwritten
    assert path.read_text() == 'version one'
    future = time.time() + 31 * 86400
    with monkeypatch.context() as clock:
        clock.setattr(time, 'time', lambda: future)
        assert cli.main(['gc', '--snapshots', '--yes']) == 0
    assert store._git('rev-parse', 'HEAD') == older
    assert store._git('show', before + ':a.txt') == 'user edit'
    store.restore_paths(before, paths)
    assert path.read_text() == 'user edit'


@pytest.mark.parametrize('force', [False, True])
def test_private_state_inside_project_is_never_snapshotted_or_restored(tmp_path, isolated_home, force):
    session.set_trust(tmp_path, True)
    store = Snapshots(session.create(tmp_path, interactive=True), tmp_path)
    private = isolated_home / 'settings.txt'
    private.write_bytes(b'before\r\n')
    relative = private.relative_to(tmp_path).as_posix()
    # A previously tracked file and a project negation must not bypass the private boundary.
    store._git('init', '-q')
    store._git('add', '--', relative)
    store._git('commit', '-qm', 'previous index')
    (tmp_path / '.gitignore').write_text(f'!{isolated_home.name}/**\n')
    note = tmp_path / 'note'
    note.write_bytes(b'original\r\n')
    start = store.checkpoint('edit')
    assert set(store._git('ls-tree', '-r', '--name-only', start).splitlines()) == {'.gitignore', 'note'}
    private.write_bytes(b'new preference\n')
    skill = isolated_home / 'skills' / 'new' / 'SKILL.md'
    skill.parent.mkdir(parents=True)
    skill.write_bytes(b'personal skill\n')
    note.write_bytes(b'changed\n')
    added = tmp_path / 'new'
    added.write_bytes(b'project')
    diff = finish(store, start)
    assert [f['path'] for f in diff['files']] == ['new', 'note']
    assert isolated_home.name not in diff['patch']
    assert [f['path'] for f in store.preview_restore_to(start)] == ['new', 'note']
    assert store.restore_paths('HEAD', [relative]) == []
    if force:
        note.write_bytes(b'another change')
    assert store.restore_to(start, require_end=True, force=force) == [('A', 'new'), ('M', 'note')]
    assert private.read_bytes() == b'new preference\n' and skill.read_bytes() == b'personal skill\n'
    assert note.read_bytes() == b'original\r\n' and not added.exists()


def test_instance_root_cannot_be_the_snapshot_work_tree(isolated_home):
    isolated_home.mkdir(exist_ok=True)
    store = Snapshots(session.create(isolated_home, interactive=True), isolated_home)
    assert store.disabled and not store.checkpoint('private') and not store.git_dir.exists()


@pytest.mark.parametrize('variant', ['growing', 'negated'])
def test_git_only_receives_bounded_file_contents(store, monkeypatch, variant):
    path = store.workdir / 'asset.bin'
    path.write_bytes(b'tiny')
    large = b'x' * (snapshots.MAX_FILE_BYTES + 1)
    run = store._git

    def grow_at_add(*args, **kwargs):
        if args[0] == 'add':
            path.write_bytes(large)
        return run(*args, **kwargs)

    if variant == 'growing':
        monkeypatch.setattr(store, '_git', grow_at_add)
    else:
        (store.workdir / '.gitignore').write_text('!asset.bin\n')
        path.write_bytes(large)
    start = store.checkpoint('import')
    assert start and path.read_bytes() == large
    monkeypatch.setattr(store, '_git', run)
    (store.workdir / 'note').write_text('new')
    assert [f['path'] for f in finish(store, start)['files']] == ['note']
    rows = run('cat-file', '--batch-all-objects', '--batch-check=%(objecttype) %(objectsize)')
    blobs = [int(size) for kind, size in map(str.split, rows.splitlines()) if kind == 'blob']
    assert max(blobs) <= snapshots.MAX_FILE_BYTES
    assert store.undo(force=True)[1] == [('A', 'note')]
    assert path.read_bytes() == large and not (store.workdir / 'note').exists()


@pytest.mark.parametrize('name', ['pending.part', 'ignored', 'large'])
def test_unfinished_undo_never_clears_unlisted_files(store, name):
    paper = store.workdir / 'paper.md'
    saved = store.workdir / 'saved.md'
    (store.workdir / '.gitignore').write_text('ignored\n')
    paper.write_bytes(b'first')
    start = store.checkpoint('move paper')
    paper.rename(saved)
    paper.mkdir()
    blocker = paper / name
    original = b'x' * (snapshots.MAX_FILE_BYTES + 1) if name == 'large' else b'unrelated download'
    blocker.write_bytes(original)
    before = store.index.read_bytes()
    assert store.changes_since(start) == [('D', 'paper.md'), ('A', 'saved.md')]
    with pytest.raises(snapshots.SnapshotBlocked):
        store.undo(force=True)
    assert blocker.read_bytes() == original and saved.read_bytes() == b'first'
    assert store.index.read_bytes() == before
