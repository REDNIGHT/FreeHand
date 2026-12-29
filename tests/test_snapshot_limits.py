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
