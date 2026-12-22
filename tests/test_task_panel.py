"""Task workspace operations, including the actual web send path with offline model replies."""
import json
from pathlib import Path
import threading

import pytest

from fakes import FakeResponses, say
from freehand import session, task_panel as panel
import test_workbench as wb
from repl_driver import wait_until

client = wb.client


def test_refresh_and_lazy_archive(tmp_path, monkeypatch):
    board = panel.Board(tmp_path)
    board.add([{'title': 'First', 'status': 'completed', 'progress': 100},
               {'title': 'Second', 'status': 'pending_review', 'progress': 100}])
    key = board.items[0]['id']
    board.refresh()
    snapshot = board.snapshot()
    assert snapshot['count'] == 1 and [t['title'] for t in snapshot['tasks']] == ['Second']
    path = next(board.archive.iterdir())
    with monkeypatch.context() as m:
        read = Path.read_text

        def no_archive(self, *args, **kwargs):
            assert self.parent != board.archive
            return read(self, *args, **kwargs)

        m.setattr(Path, 'read_text', no_archive)
        board = panel.Board(tmp_path)
        board.refresh()
        assert board.snapshot() == snapshot
        board.add([{'title': 'FIRST'}, {'title': 'Se cond'}, {'title': 'Third'}], discover=True)
    assert {t['title'] for t in board.items} == {'Second', 'Third'}
    item = board.archived(key)
    with pytest.raises(ValueError):
        board.reopen(key, 'changed')
    board.reopen(key, panel.digest(item))
    assert not path.exists()
    assert panel.Board(tmp_path).active[key] == dict(item, status='todo')


def test_legacy_migration_and_interrupted_archive(tmp_path, monkeypatch):
    source = tmp_path / 'tasks.json'
    old = {'version': 1, 'tasks': [{'id': 'T-0001', 'title': 'First', 'status': 'completed'},
                                  {'id': 'T-0002', 'title': 'Second', 'status': 'todo'}]}
    source.write_text(json.dumps(old))
    board = panel.Board(tmp_path)
    assert source.exists() and not board.directory.exists()
    with monkeypatch.context() as m:
        rename = Path.rename

        def fail(self, target):
            if self.parent == board.directory:
                raise OSError('readonly')
            return rename(self, target)

        m.setattr(Path, 'rename', fail)
        with pytest.raises(OSError):
            board.refresh()
    assert json.loads((tmp_path / 'tasks.json.bak').read_text()) == old
    board = panel.Board(tmp_path)
    assert board.items == old['tasks']
    board.refresh()
    archive = board.files['T-0001']
    active = board.directory / 'T-0001.json'
    active.write_text(archive.read_text().replace('First', 'Other'))
    with pytest.raises(ValueError, match='冲突'):
        panel.Board(tmp_path).refresh()
    assert 'Other' in active.read_text() and 'First' in archive.read_text()
    active.write_text(archive.read_text())
    panel.Board(tmp_path).refresh()
    assert panel.Board(tmp_path).items == old['tasks'][1:]


def test_invalid_or_unrelated_sources_untouched(tmp_path):
    source = tmp_path / 'tasks.json'
    for raw in ('{oops', '{"tasks": []}', '{"version":1,"tasks":[{"id":"../bad","title":"x","status":"todo"}]}'):
        source.write_text(raw)
        with pytest.raises(ValueError):
            panel.Board(tmp_path).refresh()
        assert source.read_text() == raw
    source.unlink()
    elsewhere = tmp_path / 'outside'
    elsewhere.mkdir()
    try:
        (tmp_path / 'completed').symlink_to(elsewhere, target_is_directory=True)
    except OSError:
        pytest.skip('symlinks unavailable')
    with pytest.raises(OSError):
        panel.Board(tmp_path)


def endpoint(client, sid):
    def request(action, status=200, **extra):
        code, result = client.request(f'/api/sessions/{sid}/task-panel', {'action': action, **extra})
        assert code == status, result
        return result
    return request


def test_project_relative_folder_and_shared_edit_revision(client, tmp_path):
    a, b = [endpoint(client, wb.create(client)) for _ in range(2)]
    original = a('binding')
    assert original == {'path': '.tasks', 'cwd': str(client.hub.cwd)}
    for invalid in ('../outside', '.git/tasks', '.hg', '.', str(tmp_path)):
        a('bind', 409, directory=invalid, **original)
    args = a('bind', directory=str(client.hub.cwd / 'docs' / 'tasks'), **original)
    assert args['path'] == 'docs/tasks' and b('binding') == args
    initial = a('refresh', **args)
    assert not (client.hub.cwd / 'docs').exists()
    data = b('new', revision=initial['revision'], item={'title': 'hello'}, **args)
    key = data['tasks'][0]['id']
    assert (client.hub.cwd / 'docs/tasks/active' / f'{key}.json').is_file()
    a('new', 409, revision=initial['revision'], item={'title': 'hello'}, **args)
    edited = a('edit', revision=data['revision'], id=key, item={'status': 'completed'}, **args)
    assert edited['count'] == 0
    assert b('refresh', **args)['count'] == 1
    archive = a('completed', **args)
    opened = b('reopen', revision=b('refresh', **args)['revision'], id=key, version=archive['versions'][key], **args)
    assert opened['tasks'][0]['status'] == 'todo'
    a('bind', directory='.tasks', **args)
    b('refresh', 409, **args)
    assert not b('refresh', **original)['tasks']
    assert not any((client.hub.cwd / '.tasks').glob('*'))


def test_ai_incremental_merge_and_child_turn(client, tmp_path):
    fake = FakeResponses([[say('```json\n{"tasks":[{"title":"Old","status":"completed"},'
                               '{"id":"T-0001","title":"Override"},{"title":"New"}]}\n```')],
                          [say('Done.\n```json\n{"progress":100,"status":"pending_review"}\n```')],
                          [say('{"status":"completed","user_note":"changed"}')]])
    try:
        session.save_setting('api_base', fake.url)
        work = tmp_path / 'worktree'
        work.mkdir()
        sid = session.create(work, interactive=True, web=True, worktree={'project': client.hub.cwd}).name
        req = endpoint(client, sid)
        args = req('binding')
        old = req('new', revision=req('refresh', **args)['revision'], **args,
                  item={'title': 'Old', 'user_note': 'mine', 'status': 'paused', 'progress': 33})['tasks'][0]
        req('discover', **args)
        parent = client.hub.controller(sid)
        wait_until(lambda: not parent.busy, what='candidate merge')
        data = req('refresh', **args)
        by_name = {t['title']: t for t in data['tasks']}
        assert len(data['tasks']) == 2 and by_name['Old'] == old, data
        key = by_name['New']['id']
        child = req('execute', revision=data['revision'], id=key, child=True, **args)['session']
        assert child != sid and endpoint(client, child)('binding') == args
        c = client.hub.controller(child)
        wait_until(lambda: not c.busy, what='child reply')
        assert session.info(c.dir)['title'] == f'{key} New'
        assert session.info(c.dir)['tree_parent'] == sid
        assert c.cwd == work and c.cwd != client.hub.cwd
        data = req('refresh', **args)
        assert panel.Board(work / '.tasks').active[key]['status'] == 'pending_review', data
        assert old in data['tasks'] and not (client.hub.cwd / '.tasks').exists()
        assert req('execute', revision=data['revision'], id=old['id'], **args)['session'] == sid
        wait_until(lambda: not parent.busy, what='rejected reply')
        final = req('refresh', **args)
        assert '未导入' in final['message'] and data['tasks'] == final['tasks']
    finally:
        fake.close()


def test_user_edit_during_execution_wins(client, tmp_path):
    resume = threading.Event()

    def reply(_request):
        resume.wait(10)
        return [say('{"status":"pending_review","progress":100}')]

    fake = FakeResponses([reply])
    try:
        session.save_setting('api_base', fake.url)
        sid = wb.create(client)
        req = endpoint(client, sid)
        args = req('binding')
        data = req('new', revision=req('refresh', **args)['revision'], item={'title': 'Work'}, **args)
        args.update(id=data['tasks'][0]['id'], revision=data['revision'])
        req('execute', **args)
        wait_until(lambda: bool(fake.requests), what='model call')
        req('execute', 409, **args)
        req('edit', item={'status': 'paused', 'user_note': 'wait'}, **args)
        resume.set()
        wait_until(lambda: not client.hub.controller(sid).busy, what='execution result')
        data = req('refresh', **args)
        assert '未覆盖' in data['message']
        assert data['tasks'][0]['status'] == 'paused' and data['tasks'][0]['user_note'] == 'wait'
    finally:
        resume.set()
        fake.close()
