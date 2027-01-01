"""Task workspace operations, including the actual web send path with offline model replies."""
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
import threading

import pytest

from fakes import FakeResponses, call, say
from freehand import session, task_panel as panel
import test_workbench as wb
from repl_driver import wait_until

client = wb.client


def test_task_files_with_windows_reparse_tags_are_not_loaded(tmp_path, monkeypatch):
    from freehand.runtime import osutil

    board = panel.Board(tmp_path)
    board.add([{'title': 'linked'}, {'title': 'ordinary'}])
    linked = next(board.directory.glob('linked-*.json'))
    monkeypatch.setattr(osutil, 'is_link', lambda path: path == linked)
    board = panel.Board(tmp_path)
    assert [task['title'] for task in board.items] == ['ordinary']
    assert linked.name in board.issues[0]['file'] and linked.is_file()


def test_archive_link_failure_keeps_the_active_task(tmp_path, monkeypatch):
    board = panel.Board(tmp_path)
    board.add([{'title': 'finished', 'status': 'completed'}])
    source = next(board.directory.glob('*.json'))
    before = source.read_bytes()

    def unsupported(*args):
        raise OSError('Hard links unavailable')

    monkeypatch.setattr(os, 'link', unsupported)
    board.refresh()
    assert source.read_bytes() == before and not (board.archive / source.name).exists()
    assert 'Hard links unavailable' in board.issues[0]['reason']


def test_refresh_and_lazy_archive(tmp_path, monkeypatch):
    board = panel.Board(tmp_path)
    board.add([{'title': 'First', 'status': 'completed', 'progress': 100},
               {'title': 'Second', 'status': 'pending_review', 'progress': 100}])
    key = board.items[0]['id']
    board.refresh()
    snapshot = board.snapshot()
    assert snapshot['count'] == 1 and [t['title'] for t in snapshot['tasks']] == ['Second']
    path = next(board.archive.iterdir())
    assert path.name == f'First-{key[2:10]}.json'
    with monkeypatch.context() as m:
        read = Path.read_text

        def no_archive(self, *args, **kwargs):
            assert self.parent != board.archive
            return read(self, *args, **kwargs)

        m.setattr(Path, 'read_text', no_archive)
        board = panel.Board(tmp_path)
        board.refresh()
        assert board.snapshot() == snapshot
    added = board.add([{'title': 'FIRST'}, {'title': 'Se cond'}, {'title': 'Third'}], discover=True)
    assert [t['title'] for t in added] == ['Third']
    item = panel.list_archived(tmp_path)['tasks'][0]
    with pytest.raises(ValueError):
        panel.reopen_task(tmp_path, key, 'changed')
    panel.reopen_task(tmp_path, key, panel.digest(item))
    assert not path.exists()
    assert panel.Board(tmp_path).active[key] == dict(item, status='todo')


def test_unsupported_filenames_are_reported_and_never_migrated(tmp_path):
    item = {'id': 'T-abcdef012345', 'title': 'Done', 'status': 'completed'}
    old = ['active/T-abcdef012345.json', 'completed/T-abcdef012345.000000000000000000000000.json']
    raw = json.dumps(item)
    for name in old:
        path = tmp_path / name
        path.parent.mkdir()
        path.write_text(raw)
    board = panel.Board(tmp_path)
    board.refresh()
    assert not board.items and not board.files
    assert {i['file'] for i in board.issues} == set(old)
    assert not panel.list_archived(tmp_path)['tasks']
    with pytest.raises(ValueError):
        panel.update_task(tmp_path, item['id'], {'status': 'todo'}, expected=panel.digest(item))
    assert all((tmp_path / name).read_text() == raw for name in old)


def test_duplicate_archive_target_is_untouched(tmp_path):
    item = panel.Board(tmp_path).add([{'title': 'Done', 'status': 'completed'}])[0]
    name = panel.task_name(item)
    (tmp_path / 'completed').mkdir()
    target = tmp_path / 'completed' / name
    target.write_text('keep')
    board = panel.Board(tmp_path)
    board.refresh()
    assert board.snapshot()['duplicates'] == [item['id']]
    assert (tmp_path / 'active' / name).exists() and target.read_text() == 'keep'


def test_invalid_or_unrelated_sources_untouched(tmp_path):
    root = tmp_path / 'tasks'
    active = root / 'active'
    archive = root / 'completed'
    active.mkdir(parents=True)
    archive.mkdir()
    good = {'id': 'T-000000000001', 'title': 'Good', 'status': 'todo'}
    mismatch = {'id': 'T-deadbeef0000', 'title': 'Wrong id', 'status': 'todo'}
    broken = {'title': 'no id'}
    (active / panel.task_name(good)).write_text(json.dumps(good))
    (active / 'T-000000000002.json').write_text(json.dumps(mismatch))
    (active / 'T-000000000003.json').write_text('{oops')
    (active / 'T-000000000004.json').write_text('<<<<<<< HEAD\n{"id":"T-000000000004"}\n=======\n{}\n>>>>>>> other\n')
    (active / 'T-000000000005.json').write_text(json.dumps(broken))
    (active / 'T-000000000006.json').write_text(json.dumps({'id': 'T-000000000006', 'title': 'Bad status',
                                                           'status': 'nope'}))
    unrelated = root / 'notes.txt'
    unrelated.write_text('keep')
    board = panel.Board(root)
    assert [t['id'] for t in board.items] == ['T-000000000001']
    assert {i['file'] for i in board.issues} == {'active/T-000000000002.json', 'active/T-000000000003.json',
                                                 'active/T-000000000004.json', 'active/T-000000000005.json',
                                                 'active/T-000000000006.json'}
    reasons = {i['file']: i['reason'] for i in board.issues}
    assert '合并冲突' in reasons['active/T-000000000004.json']
    assert '编号' in reasons['active/T-000000000002.json']
    # No automatic delete or overwrite; unrelated files untouched.
    assert (active / 'T-000000000003.json').read_text() == '{oops'
    assert unrelated.read_text() == 'keep'
    panel.update_task(root, good['id'], {'title': 'Still editable'}, expected=panel.digest(good))
    assert panel.Board(root).active['T-000000000001']['title'] == 'Still editable'
    archive.rmdir()
    elsewhere = tmp_path / 'outside'
    elsewhere.mkdir()
    try:
        (root / 'completed').symlink_to(elsewhere, target_is_directory=True)
    except OSError:
        pytest.skip('symlinks unavailable')
    with pytest.raises(OSError):
        panel.Board(root)


def test_archive_sort(tmp_path):
    root = tmp_path / 'tasks'
    (root / 'completed').mkdir(parents=True)
    rows = [
        ('T-000000000001', '2026-01-01T00:00:00+00:00'),
        ('T-000000000002', '2026-03-01T00:00:00+00:00'),
        ('T-000000000003', '2026-03-01T04:00:00+08:00'),
    ]
    for key, stamp in rows:
        data = {'id': key, 'title': f'Task {key}', 'status': 'completed', 'updated_at': stamp}
        (root / 'completed' / panel.task_name(data)).write_text(json.dumps(data))
    listed = panel.list_archived(root)
    assert [t['id'] for t in listed['tasks']] == ['T-000000000002', 'T-000000000003', 'T-000000000001']
    assert listed['count'] == 3


def test_completed_at_is_recorded_on_completion(tmp_path):
    root = tmp_path / 'tasks'
    item = panel.Board(root).add([{'title': 'Finish me'}])[0]
    updated, _ = panel.update_task(root, item['id'], {'status': 'completed'}, expected=panel.digest(item))
    assert updated.get('completed_at') and updated.get('updated_at')
    assert item.get('completed_at') is None
    item, _ = panel.update_task(root, item['id'], {'status': 'todo'}, expected=panel.digest(updated))
    archived, _ = panel.update_task(root, item['id'], {'status': 'completed'}, expected=panel.digest(item))
    listed = panel.list_archived(root)
    assert listed['tasks'] == []
    panel.Board(root).refresh()
    assert panel.list_archived(root)['tasks'][0]['id'] == item['id']
    assert archived.get('completed_at')


def endpoint(client, sid):
    def request(action, status=200, **extra):
        code, result = client.request(f'/api/sessions/{sid}/task-panel', {'action': action, **extra})
        assert code == status, result
        return result
    return request


def seed(*, cwd, item, **_):
    task = panel.Board(Path(cwd) / '.tasks').add([item])[0]
    return {'task': task, 'version': panel.digest(task), 'filename': panel.task_name(task)}


def test_project_relative_folder_and_per_task_version(client, tmp_path):
    a, b = [endpoint(client, wb.create(client)) for _ in range(2)]
    original = a('binding')
    assert original == {'directories': [], 'cwd': str(client.hub.cwd)}
    for invalid in ('../outside', '.git/tasks', '.hg', '.', '.tasks', '.tasks/active', str(tmp_path)):
        a('bind', 409, directory=invalid, **original)
    args = a('bind', directory=' docs/tasks;待办；docs/tasks;; ', picked=str(client.hub.cwd / 'plans'), **original)
    assert args['directories'] == ['docs/tasks', '待办', 'plans'] and b('binding') == args
    a('new', 409, item={'title': 'removed'}, **args)
    a('discover', 409, **args)
    a('refresh', **args)
    assert not (client.hub.cwd / 'docs').exists()
    first = seed(item={'title': 'hello'}, **args)
    second = seed(item={'title': 'other'}, **args)
    key, other = first['task']['id'], second['task']['id']
    assert (client.hub.cwd / '.tasks/active' / first['filename']).is_file()
    # Editing a task only needs that task's version; another task changing does not block it.
    older = first['version']
    a('edit', id=other, version=second['version'], item={'title': 'other changed'}, **args)
    edited = a('edit', id=key, version=older, item={'status': 'completed'}, **args)
    assert edited['task']['status'] == 'completed' and edited['task'].get('completed_at')
    # A stale version of the same task is a conflict and does not overwrite.
    a('edit', 409, id=key, version=older, item={'title': 'stale'}, **args)
    data = b('refresh', **args)
    assert data['count'] == 1 and [t['id'] for t in data['tasks']] == [other]
    archive = a('completed', **args)
    opened = b('reopen', id=key, version=archive['versions'][key], **args)
    assert opened['task']['status'] == 'todo' and opened['task'].get('completed_at') is None
    assert opened['count'] == 0
    assert a('bind', directory='', **args) == original
    b('discover', 409, **args)
    assert len(b('refresh', **original)['tasks']) == 2
    assert not (client.hub.cwd / 'docs').exists()


def test_corrupt_task_isolated_in_api(client, tmp_path):
    sid = wb.create(client)
    req = endpoint(client, sid)
    args = req('bind', directory='docs/tasks', **req('binding'))
    first = seed(item={'title': 'Good'}, **args)
    broken = client.hub.cwd / '.tasks/active/T-000000000999.json'
    broken.write_text('{broken')
    data = req('refresh', **args)
    assert [t['title'] for t in data['tasks']] == ['Good']
    assert any(i['file'] == 'active/T-000000000999.json' for i in data['issues'])
    assert broken.read_text() == '{broken'
    edited = req('edit', id=first['task']['id'], version=first['version'], item={'title': 'Edited'}, **args)
    assert edited['task']['title'] == 'Edited'
    req('edit', 409, id=first['task']['id'], version=first['version'], item={'title': 'Stale'}, **args)


def update_command(key, **fields):
    return f'{session.own_command()} task update {key} --json {shlex.quote(json.dumps(fields))}'


def test_ai_incremental_merge_and_child_turn(client, tmp_path):
    fake = FakeResponses([[say('```json\n{"tasks":[{"title":"Old","status":"completed"},'
                               '{"id":"T-0001","title":"Override"},{"title":"New"}]}\n```')],
                          lambda _: [call('bash', 1, command=update)], [say('实施完成，等待验收。')],
                          [say('{"status":"in_progress","progress":99}')]])
    try:
        session.save_setting('api_base', fake.url)
        work = tmp_path / 'worktree'
        work.mkdir()
        sid = session.create(work, interactive=True, web=True, worktree={'project': client.hub.cwd}).name
        req = endpoint(client, sid)
        (work / '待办').mkdir()
        (work / 'docs').mkdir()
        args = req('bind', directory='待办;docs;missing', **req('binding'))
        old = seed(**args,
                  item={'title': 'Old', 'user_note': 'mine', 'status': 'paused', 'progress': 33})['task']
        assert req('discover', **args)['missing'] == ['missing']
        parent = client.hub.controller(sid)
        wait_until(lambda: not parent.busy, what='candidate merge')
        prompt = json.dumps(fake.requests[0], ensure_ascii=False)
        assert '待办' in prompt and 'docs' in prompt and '不分主次' in prompt
        data = req('refresh', **args)
        by_name = {t['title']: t for t in data['tasks']}
        assert len(data['tasks']) == 2 and by_name['Old'] == old, data
        key = by_name['New']['id']
        update = update_command(key, status='pending_review', progress=100)
        child = req('execute', id=key, version=data['versions'][key], child=True, **args)['session']
        assert child != sid and endpoint(client, child)('binding') == args
        c = client.hub.controller(child)
        wait_until(lambda: not c.busy, what='child reply')
        assert session.info(c.dir)['title'] == 'New'
        assert session.info(c.dir)['tree_parent'] == sid
        assert c.cwd == work and c.cwd != client.hub.cwd
        data = req('refresh', **args)
        assert panel.Board(work / '.tasks').active[key]['status'] == 'pending_review', data
        assert old in data['tasks'] and not (client.hub.cwd / '.tasks').exists()
        assert req('execute', id=old['id'], version=data['versions'][old['id']], **args)['session'] == sid
        wait_until(lambda: not parent.busy, what='rejected reply')
        final = req('refresh', **args)
        assert data['tasks'] == final['tasks']  # Even valid JSON in a reply is not an update.
        assert panel.read_turn_state(parent.dir) is None and panel.read_turn_state(c.dir) is None
    finally:
        fake.close()


def test_user_edit_during_execution_wins(client, tmp_path):
    resume = threading.Event()

    def reply(_request):
        resume.wait(10)
        command = update_command(key, status='pending_review')
        return [call('bash', 1, command=command)]

    fake = FakeResponses([reply, [say('进度更新发生冲突。')]])
    try:
        session.save_setting('api_base', fake.url)
        sid = wb.create(client)
        req = endpoint(client, sid)
        args = req('binding')
        data = seed(item={'title': 'Work'}, **args)
        key, version = data['task']['id'], data['version']
        req('execute', id=key, version=version, **args)
        wait_until(lambda: bool(fake.requests), what='model call')
        req('execute', 409, id=key, version=version, **args)
        edited = req('edit', id=key, version=version, item={'status': 'paused', 'user_note': 'wait'}, **args)
        assert edited['version'] != version
        resume.set()
        wait_until(lambda: not client.hub.controller(sid).busy, what='execution result')
        data = req('refresh', **args)
        assert '未覆盖' in json.dumps(fake.requests[1], ensure_ascii=False)
        assert data['tasks'][0]['status'] == 'paused' and data['tasks'][0]['user_note'] == 'wait'
    finally:
        resume.set()
        fake.close()


@pytest.mark.parametrize('updated', [False, True])
def test_task_update_cannot_outlive_crashed_execution(client, updated):
    release = threading.Event()
    fake = FakeResponses([])
    try:
        session.save_setting('api_base', fake.url)
        root = client.hub.cwd
        folder = session.create(root, interactive=True, web=True)
        created = seed(cwd=root, item={'title': 'Ship', 'progress': 10})
        key = created['task']['id']
        if updated:
            command = update_command(key, status='in_progress', progress=25)
            fake.script.append([call('bash', 1, command=command)])
        fake.script.append(lambda _: release.wait(45) and [say('late')])
        # Stop only this disposable service, while it owns the native session lock and the task marker.
        program = """
from pathlib import Path
import sys
from freehand import server, task_panel
hub = server.Hub(Path.cwd())
c = hub.controller(sys.argv[1])
task_panel.api(hub, c, dict(action='execute', id=sys.argv[2], version=sys.argv[3], cwd=str(c.cwd), directories=[]))
c.worker.join(45)
"""
        with subprocess.Popen([sys.executable, '-c', program, folder.name, key, created['version']], cwd=root) as proc:
            try:
                wait_until(lambda: len(fake.requests) == len(fake.script) or proc.poll() is not None)
                assert proc.poll() is None and panel.read_turn_state(folder)['id'] == key
            finally:
                proc.kill()
        release.set()
        ordinary = client.hub.controller(folder.name)
        command = update_command(key, status='in_progress', progress=87)
        fake.script.extend([[call('bash', 2, command=command)], [say('done')]])
        ordinary.send('Normal follow-up')
        ordinary.worker.join(20)
        assert not ordinary.busy and len(fake.requests) == len(fake.script)
        assert '没有在执行该任务' in json.dumps(fake.requests[-1]['input'], ensure_ascii=False)
        assert panel.Board(root / '.tasks').active[key]['progress'] == (25 if updated else 10)
    finally:
        release.set()
        fake.close()


def test_cli_update_uses_app_validation(client, request):
    release = threading.Event()
    fake = FakeResponses([lambda _: release.wait(45) and [say('done')]])
    session.save_setting('api_base', fake.url)
    sid = wb.create(client)
    req = endpoint(client, sid)
    args = req('bind', directory='docs/tasks', **req('binding'))
    created = seed(item={'title': 'Ship', 'user_note': 'keep me', 'progress': 10}, **args)
    key = created['task']['id']
    c = client.hub.controller(sid)
    env = {**os.environ, 'FREEHAND_SESSION': str(c.dir)}
    cwd = client.hub.cwd

    def finish():
        release.set()
        c.worker.join(10)
        fake.close()

    req('execute', id=key, version=created['version'], **args)
    request.addfinalizer(finish)
    wait_until(lambda: bool(fake.requests))
    other_service = wb.Client(cwd)
    try:
        endpoint(other_service, sid)('execute', 409, id=key, version=created['version'], **args)
        assert panel.read_turn_state(c.dir)['id'] == key
    finally:
        other_service.close()
    # A valid pre-commit update through the same application-layer write path.
    out = subprocess.run([sys.executable, '-m', 'freehand', 'task', 'update', key, '--json',
                          json.dumps({'status': 'in_progress', 'progress': 40, 'next_step': 'commit'})],
                         cwd=cwd, env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    stored = panel.Board(cwd / '.tasks').active[key]
    assert stored['progress'] == 40 and stored['user_note'] == 'keep me'
    assert stored['status'] == 'in_progress'
    rejected = subprocess.run([sys.executable, '-m', 'freehand', 'task', 'update', key, '--json',
                               json.dumps({'user_note': 'hacked', 'status': 'in_progress'})],
                              cwd=cwd, env=env, capture_output=True, text=True)
    assert rejected.returncode == 1 and '修改字段无效' in rejected.stderr
    # A manual edit after the pre-commit update still causes a conflict, never an overwrite.
    latest = req('refresh', **args)['versions'][key]
    req('edit', id=key, version=latest, item={'user_note': 'manual'}, **args)
    stale = subprocess.run([sys.executable, '-m', 'freehand', 'task', 'update', key, '--json',
                            json.dumps({'status': 'pending_review'})], cwd=cwd, env=env,
                           capture_output=True, text=True)
    assert stale.returncode == 1 and '冲突' in stale.stderr
    assert panel.Board(cwd / '.tasks').active[key]['user_note'] == 'manual'
    # Without an active task turn, the CLI refuses to touch another task.
    other = seed(item={'title': 'Other'}, **args)['task']['id']
    refused = subprocess.run([sys.executable, '-m', 'freehand', 'task', 'update', other, '--json',
                              json.dumps({'status': 'in_progress'})], cwd=cwd, env=env,
                             capture_output=True, text=True)
    assert refused.returncode == 1


@pytest.mark.parametrize('reply', ['完成，已提交。', '```json\n{"status":"in_progress","progress":1}\n```'])
def test_cli_commit_is_final_regardless_of_reply(client, reply):
    cwd = client.hub.cwd
    wb.git(cwd, 'init', '-b', 'main')
    wb.git(cwd, 'config', 'user.name', 'Test')
    wb.git(cwd, 'config', 'user.email', 'test@example.invalid')
    board = panel.Board(cwd / '.tasks')
    board.add([{'title': 'Ship', 'user_note': 'keep me', 'progress': 10}])
    key = board.items[0]['id']
    filename = board.names[key]
    wb.git(cwd, 'add', '.tasks')
    wb.git(cwd, 'commit', '-m', 'initial')
    update = update_command(key, status='pending_review', progress=90, summary='pre-commit')
    command = f'{update} && printf code > src.txt && git add src.txt .tasks/active/{filename} && git commit -m work'
    fake = FakeResponses([[call('bash', 1, command=command)], [say(reply)]])
    try:
        session.save_setting('api_base', fake.url)
        sid = wb.create(client)
        req = endpoint(client, sid)
        args = req('binding')
        version = req('refresh', **args)['versions'][key]
        req('execute', id=key, version=version, **args)
        wait_until(lambda: not client.hub.controller(sid).busy, what='git precommit turn')
    finally:
        fake.close()
    stored = json.loads(wb.git(cwd, 'show', f'HEAD:.tasks/active/{filename}'))
    message = json.dumps(fake.requests[0], ensure_ascii=False)
    assert f'task update {key}' in message and '在提交代码之前' in message
    assert '无论是否提交' in message and '回复末尾' not in message and '附单个 JSON' not in message
    assert f'active/{filename}' in message.replace('\\\\', '/')
    assert stored['status'] == 'pending_review' and stored['progress'] == 90 and stored['user_note'] == 'keep me'
    assert wb.git(cwd, 'status', '--porcelain').strip() == '', 'turn end dirtied the committed task file'
    after = req('refresh', **args)
    assert after['tasks'] == [stored] and not after['message']
    assert panel.read_turn_state(client.hub.controller(sid).dir) is None
    assert panel.Board(cwd / '.tasks').active[key]['status'] == 'pending_review'


def test_single_target_io_and_opaque_archives(client, monkeypatch):
    req = endpoint(client, wb.create(client))
    args = req('binding')
    root = client.hub.cwd / '.tasks'
    first, other, done = panel.Board(root).add([{'title': 'Target'}, {'title': 'Other'},
                                               {'title': 'Archived', 'status': 'completed'}])
    old = {root / 'tasks.json': b'{broken', root / 'tasks.json.bak': b'backup'}
    for path, content in old.items():
        path.write_bytes(content)
    key = first['id']
    version = panel.digest(first)
    (root / 'active' / panel.task_name(other)).write_text('{broken')
    archived = root / 'completed' / panel.task_name(done)
    read = Path.read_text
    reads = []

    def track(path, *args, **kwargs):
        if root in path.parents:
            reads.append(path)
        return read(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'read_text', track)
    req('edit', 409, id=key, item={'progress': 10}, **args)
    reads.clear()
    result = req('edit', id=key, filename=panel.task_name(first), version=version, item={'progress': 20}, **args)
    assert set(result) == {'task', 'version', 'filename'} and reads == [root / 'active' / panel.task_name(first)]
    req('refresh', **args)
    assert archived.exists()
    # An active collision must never trigger an archive read, overwrite, or automatic deletion.
    source = root / 'active' / archived.name
    source.write_bytes(archived.read_bytes())
    report = req('refresh', **args)
    assert any(i['file'] == f'active/{source.name}' for i in report['issues'])
    assert source.read_bytes() == archived.read_bytes()
    seed(item={'title': 'Independent'}, **args)
    assert archived not in reads and not old.keys() & set(reads)
    assert all(path.read_bytes() == content for path, content in old.items())
    req('reopen', 409, id=done['id'], version=panel.digest(done), **args)
    assert source.read_bytes() == archived.read_bytes()
    source.unlink()
    archived.write_text(json.dumps(dict(done, summary='changed')))
    req('reopen', 409, id=done['id'], version=panel.digest(done), **args)
    assert not source.exists() and 'changed' in archived.read_text()


def test_execution_does_not_reconcile_or_parse_final_reply(client, monkeypatch):
    from freehand.extensions import task_turn

    monkeypatch.setattr(task_turn, '_discovery_tasks', lambda _: pytest.fail('execution read the final reply'))

    def manual(_request):
        item = json.loads(path.read_text())
        item['user_note'] = 'manual'
        path.write_text(json.dumps(item))
        return [say('{"status":"pending_review","progress":100}')]

    fake = FakeResponses([lambda _: [call('bash', 1, command=command)], manual,
                          lambda _: [call('bash', 2, command=command)], [say('bad result')]])
    try:
        session.save_setting('api_base', fake.url)
        sid = wb.create(client)
        req = endpoint(client, sid)
        args = req('binding')
        start = seed(item={'title': 'Ship'}, **args)
        key = start['task']['id']
        path = client.hub.cwd / '.tasks' / 'active' / start['filename']
        (path.parent / 'T-0001.json').write_text('{broken')
        command = update_command(key, status='in_progress', progress=60)
        for _ in range(2):
            req('execute', id=key, version=panel.digest(json.loads(path.read_text())), **args)
            wait_until(lambda: not client.hub.controller(sid).busy, what='execution end')
            assert not req('refresh', **args)['message']
            stored = json.loads(path.read_text())
            assert stored['progress'] == 60 and stored['user_note'] == 'manual'
            assert panel.read_turn_state(client.hub.controller(sid).dir) is None
    finally:
        fake.close()


def test_named_files_keep_identity_and_archive_without_overwrite(client):
    req = endpoint(client, wb.create(client))
    args = req('binding')
    root = client.hub.cwd / '.tasks'
    created = seed(item={'title': '计划 / 设计:优化?'}, **args)
    key = created['task']['id']
    name = created['filename']
    assert name == f'计划 - 设计-优化--{key[2:10]}.json'
    original = root / 'active' / name
    assert 'filename' not in json.loads(original.read_text())
    target = original.with_name(f'新标题-{key[2:10]}.json')
    target.write_text('{corrupt')
    edit = dict(id=key, version=created['version'], item={'title': '新标题', 'status': 'completed'})
    req('edit', 409, filename='../' + name, **edit, **args)
    req('edit', 409, filename=name, **edit, **args)
    assert original.exists() and target.read_text() == '{corrupt'
    target.unlink()
    changed = req('edit', filename=name, **edit, **args)
    assert changed['filename'] == target.name and changed['task']['id'] == key
    assert not original.exists() and target.exists()
    req('refresh', **args)
    assert not target.exists() and (root / 'completed' / target.name).exists()
    archived = req('completed', **args)
    assert archived['filenames'][key] == target.name
    req('reopen', id=key, filename=target.name, version=archived['versions'][key], **args)
    assert target.exists() and not (root / 'completed' / target.name).exists()
    assert json.loads(target.read_text())['id'] == key


def test_active_file_and_long_titles(tmp_path):
    active = tmp_path / 'active'
    active.mkdir()
    old = {'title': 'Existing', 'id': 'T-00000001abcd', 'status': 'todo'}
    path = active / panel.task_name(old)
    path.write_text(json.dumps(old))
    updated, name = panel.update_task(tmp_path, old['id'], {'progress': 5}, expected=panel.digest(old))
    assert path.is_file() and name == path.name
    title = '开发计划' * 100
    _, changed = panel.update_task(tmp_path, old['id'], {'title': title}, expected=panel.digest(updated))
    assert not path.exists() and len(changed.encode()) <= 255 and changed.endswith('-00000001.json')
    assert panel.Board(tmp_path).active[old['id']]['title'] == title


def test_sources_cannot_redirect_storage_or_expose_internal_folders(client, tmp_path):
    sid = wb.create(client)
    req = endpoint(client, sid)
    config = panel.settings_file(client.hub.controller(sid))
    session._atomic_write_json(config, 'prior')
    old = client.hub.cwd / 'prior'
    old.mkdir()
    (old / 'requirements.md').write_text('keep')
    assert '路径列表' in str(req('binding', 409))
    assert panel.read(config) == 'prior'
    config.unlink()
    args = req('binding')
    assert not req('refresh', **args)['tasks']
    for invalid in ('.TASKS', 'docs;.tasks/active', 'docs;../outside', 'docs/.git', '.hg'):
        req('bind', 409, directory=invalid, **args)
    req('bind', 409, directory='', picked=str(tmp_path), **args)
    req('bind', directory='docs;specs', **args)
    assert (old / 'requirements.md').read_text() == 'keep'
    assert not (client.hub.cwd / '.tasks').exists()
    assert req('binding') == {'cwd': str(client.hub.cwd), 'directories': ['docs', 'specs']}


def test_normal_conversation_creates_task_via_cli(client):
    payload = {'title': '整理工作记录', 'priority': 'P1', 'references': ['待办/工作.md'], 'difficulty': 2}
    command = f'{session.own_command()} task create --json {shlex.quote(json.dumps(payload))}'
    fake = FakeResponses([[call('bash', 1, command=command)], [say('已创建任务。')]])
    try:
        session.save_setting('api_base', fake.url)
        sid = wb.create(client)
        req = endpoint(client, sid)
        args = req('binding')
        req('discover', 409, **args)
        status, _ = client.request(f'/api/sessions/{sid}/message', {'text': '请记一项任务，不开发。'})
        assert status == 200
        wait_until(lambda: not client.hub.controller(sid).busy, what='create task from conversation')
        data = req('refresh', **args)
        task, = data['tasks']
        assert all(task[k] == v for k, v in payload.items())
        assert task['created_at'] and task['updated_at'] and task['status'] == 'todo'
        assert data['filenames'][task['id']] == f"整理工作记录-{task['id'][2:10]}.json"
        env = {**os.environ, 'FREEHAND_SESSION': str(client.hub.controller(sid).dir)}
        duplicate = subprocess.run([sys.executable, '-m', 'freehand', 'task', 'create', '--json', '-'],
                                   input=json.dumps(payload), env=env, cwd=client.hub.cwd,
                                   capture_output=True, text=True)
        assert duplicate.returncode == 1 and '同名任务' in duplicate.stderr
        assert req('refresh', **args)['tasks'] == [task]
    finally:
        fake.close()


@pytest.mark.parametrize('same_id', [True, False])
def test_renamed_archive_candidate_is_not_overwritten_or_read_on_refresh(tmp_path, monkeypatch, same_id):
    first = {'id': 'T-a83f21bc0001', 'title': 'Old name', 'status': 'completed'}
    changed = dict(first, title='New name', id=first['id'] if same_id else 'T-a83f21bc0002')
    archive = tmp_path / 'completed' / panel.task_name(first)
    archive.parent.mkdir()
    archive.write_text(json.dumps(first))
    panel.create_task(tmp_path, changed)
    active = tmp_path / 'active' / panel.task_name(changed)
    read = Path.read_text

    def active_only(path, *args, **kwargs):
        assert path.parent != archive.parent
        return read(path, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(Path, 'read_text', active_only)
        board = panel.Board(tmp_path)
        board.refresh()
        report = board.snapshot()
    assert report['count'] == 1 and report['tasks'] == [changed]
    assert report['issues'][0]['file'] == f'active/{active.name}'
    assert '短编号' in report['issues'][0]['reason'] and archive.name in report['issues'][0]['reason']
    assert json.loads(active.read_text()) == changed and json.loads(archive.read_text()) == first
    assert panel.list_archived(tmp_path)['tasks'] == [first]


def test_discovery_reports_partial_publication_and_retry_skips_saved_tasks(client, monkeypatch):
    rows = [{'title': name} for name in ('First', 'Second', 'Third')]
    reply = json.dumps({'tasks': rows})
    fake = FakeResponses([[say(reply)], [say(reply)]])
    try:
        session.save_setting('api_base', fake.url)
        sid = wb.create(client)
        req = endpoint(client, sid)
        (client.hub.cwd / 'docs').mkdir()
        args = req('bind', directory='docs', **req('binding'))
        controller = client.hub.controller(sid)
        original = panel.create_task

        def fail_second(root, task):
            if task['title'] == 'Second':
                raise OSError('disk full')
            original(root, task)

        with monkeypatch.context() as m:
            m.setattr(panel, 'create_task', fail_second)
            req('discover', **args)
            wait_until(lambda: not controller.busy, what='interrupted import')
        result = req('refresh', **args)
        assert [task['title'] for task in result['tasks']] == ['First']
        note = result['message']
        assert '未导入 AI 结果' not in note
        assert all(part in note for part in ('新增 1 项', '失败 1 项', '未处理 1 项', 'Second', 'disk full'))
        req('discover', **args)
        wait_until(lambda: not controller.busy, what='retry import')
        retried = req('refresh', **args)
        assert '新增 2 项' in retried['message'] and result['tasks'][0] in retried['tasks']
        assert sorted(task['title'] for task in retried['tasks']) == ['First', 'Second', 'Third']
    finally:
        fake.close()
