"""Waterfall uses real checkout and session storage, and a local scripted model."""
from pathlib import Path
import runpy
import threading
from urllib.parse import urlencode

import pytest

from fakes import FakeResponses, say
from freehand import conversation_tree, session, vcs, waterfall, workbench
from repl_driver import wait_until
from test_gitflow import repo
from test_mercurial import repo as mercurial
from test_server import Client
from test_workbench import create

hg_repo = mercurial


class Board:
    def __init__(self, client):
        self.client = client
        self.path = str(client.hub.cwd)
        self.url = '/api/waterfall/flows'
        self.flow = ''
        source = self.post('options')['worktrees'][0]
        self.source = dict(source=source['path'], identity=source['identity'], node=source['node'])
        self.flow = self.post('add', **self.source)['id']

    def post(self, action, status=200, **kw):
        code, result = self.client.request(f'{self.url}/{action}', {'path': self.path, 'flow': self.flow, **kw})
        assert code == status, result
        return result

    def flows(self):
        code, result = self.client.request(self.url + '?' + urlencode({'path': self.path}))
        assert code == 200, result
        return result['flows']

    def state(self):
        return self.client.hub.waterfall.snapshot(self.path, commits=False)['flows'][0]

    def create(self):
        return self.post('create')['id']

    def config(self, sid):
        return workbench.read_json(session.sessions_dir() / sid / 'config.json')

    def task(self, sid):
        return waterfall.load_task(session.sessions_dir() / sid)

    def queue(self, sid):
        self.post('move', id=sid, stage='queued')


@pytest.fixture
def board(tmp_path):
    client = Client(tmp_path / 'project')
    fake = FakeResponses([[say('done')], [say('next')]])
    try:
        session.save_setting('api_base', fake.url)
        session.set_trust(client.hub.cwd, True)
        repo(client.hub.cwd)
        board = Board(client)
        board.fake = fake
        yield board
    finally:
        client.close()
        fake.close()


def test_create_board_and_flow(board):
    board.post('add', status=409, **board.source)
    other = board.post('add', directory='test-flow', branch='side', **board.source)['id']
    main, side = board.flows()
    assert main['history'][0]['message'] == 'initial'
    assert side['id'] == other and side['branch'] == 'side'
    assert Path(side['worktree']).is_dir()
    sid = board.create()
    assert board.config(sid)['read_only']
    assert board.flows()[0]['rows'][0]['id'] == sid
    assert conversation_tree.layout().parents[sid] == board.flow
    board.post('delete', flow=other)
    assert len(board.flows()) == 1 and Path(side['worktree']).is_dir()


def test_order_and_automatic_execution(board):
    a, b = board.create(), board.create()
    assert board.state()['order'] == [a, b]
    board.queue(a)
    board.queue(b)
    board.post('move', id=b, stage='queued', anchor=a)
    board.post('edit', id=b, run='chosen')
    assert board.config(b)['read_only'] and not board.fake.requests
    assert board.state()['order'] == [b, a]
    board.post('start')
    wait_until(lambda: not board.state()['active'], timeout=5)
    assert len(board.fake.requests) == 2
    assert 'chosen' in str(board.fake.requests[0]) and waterfall.RUN.splitlines()[0] in str(board.fake.requests[1])
    assert not board.config(a).get('read_only')
    assert all(r['stage'] == 'done' and r['commit'] for r in board.state()['rows'])


def test_pause_and_manual_turn(board):
    release = threading.Event()
    board.fake.script[0] = lambda body: release.wait(5) and [say('slow')]
    a, b = board.create(), board.create()
    board.queue(a)
    board.queue(b)
    try:
        board.post('start')
        wait_until(lambda: board.fake.requests)
        board.post('pause')
        assert board.state()['held']
    finally:
        release.set()
    c = board.client.hub.controller(a)
    wait_until(lambda: not c.busy and board.task(a)['stage'] == 'stopped')
    c.send('manual')
    wait_until(lambda: not c.busy)
    assert board.state()['held'] and len(board.fake.requests) == 2
    board.post('start')
    wait_until(lambda: not board.state()['active'])
    assert [r['stage'] for r in board.state()['rows']] == ['stopped', 'done']


def test_busy_can_queue_but_cannot_start(board):
    release = threading.Event()
    board.fake.script[0] = lambda body: release.wait(10) and [say('ready')]
    sid = board.create()
    c = board.client.hub.controller(sid)
    try:
        c.send('manual')
        wait_until(lambda: board.fake.requests)
        board.queue(sid)
        board.post('start', status=409)
        assert board.task(sid)['stage'] == 'prep' and c.state()['waterfall_stage'] == 'queued'
        assert board.state()['rows'][0]['stage'] == 'queued'
    finally:
        release.set()
    wait_until(lambda: not c.busy and board.task(sid)['stage'] == 'queued', timeout=5)
    assert len(board.fake.requests) == 1 and not board.state()['active']
    board.post('move', id=sid, stage='done')
    board.post('move', id=sid, stage='prep')
    assert board.config(sid)['read_only']
    board.post('move', id=sid, stage='running', status=400)


def test_restart_holds_running_flow(board):
    sid = board.create()
    c = board.client.hub.controller(sid)
    with c.session_lock():
        session._atomic_write_json(c.dir / waterfall.FILE, {**board.task(sid), 'stage': 'running'})
    board.client.hub.waterfall.recover()
    assert board.state()['held'] and board.state()['rows'][0]['stage'] == 'stopped'
    assert not board.fake.requests


def test_delete_worktree_checks_occupancy_and_cleanliness(board):
    other = board.post('add', directory='clean', branch='side', **board.source)['id']
    preview = board.post('preview', flow=other)
    target = Path(preview['path'])
    assert 'confirmation' in preview, preview
    confirmation = preview['confirmation']
    dirty = target / 'keep'
    dirty.write_text('change')
    board.post('delete', flow=other, confirmation=confirmation, status=409)
    assert dirty.is_file()
    dirty.unlink()
    board.post('delete', flow=other, confirmation=confirmation)
    assert not target.exists()
    other = board.post('add', directory='occupied', branch='another', **board.source)['id']
    sid = board.post('create', flow=other)['id']
    preview = board.post('preview', flow=other)
    assert preview['occupants'][0]['id'] == sid and 'confirmation' not in preview
    board.post('delete', flow=other)
    assert conversation_tree.layout().parents[sid] == ''


def test_archive_restore_and_reject_cross_stage_sort(board):
    a, b = board.create(), board.create()
    board.queue(b)
    board.post('move', id=b, stage='queued', anchor=a, status=409)
    board.client.hub.flag(b, 'archived', True)
    assert [r['id'] for r in board.state()['rows']] == [a]
    board.post('move', id=b, stage='prep')
    board.client.hub.flag(b, 'archived', False)
    assert [r['stage'] for r in board.state()['rows']] == ['prep', 'prep']


def test_hg_board(hg_repo):
    client = Client(hg_repo)
    try:
        session.set_trust(hg_repo, True)
        vcs.hg(hg_repo, 'bookmark', 'start')
        (hg_repo / 'code').write_text('second')
        vcs.hg(hg_repo, 'commit', '-m', 'latest')
        board = Board(client)
        board.post('add', directory='review', branch='review', mode='branch', alsoBookmark='tip-review', **board.source)
        main, share = board.flows()
        assert [c['message'] for c in main['history']] == ['latest', 'initial']
        assert main['history'][0]['node'] == board.source['node']
        assert share['branch'] == 'review'
        sid = board.post('create', flow=share['id'])['id']
        assert board.config(sid)['workdir'] == share['worktree']
        board.post('delete')
        target = next(w for w in board.post('switch-options', flow=share['id'])['worktrees'] if w['main'])
        board.post('switch', flow=share['id'], source=share['worktree'], target=target['path'],
                   identity=target['identity'], node=target['node'], branch=target['branch'])
        assert board.config(sid)['workdir'] == main['worktree']
    finally:
        client.close()


def test_interrupted_turn_stops_only_its_flow(board, tmp_path):
    change = switch_target(board, tmp_path / 'next')
    release = threading.Event()
    board.fake.script[0] = lambda body: release.wait(10) and [say('interrupted')]
    a, b = board.create(), board.create()
    board.queue(a)
    board.queue(b)
    try:
        board.post('start')
        wait_until(lambda: board.fake.requests)
        board.post('switch', **change, status=409)
        assert board.state()['active'] and board.config(a)['workdir'] == board.path
        board.client.hub.controller(a).interrupt()
    finally:
        release.set()
    wait_until(lambda: not board.state()['active'])
    assert board.state()['held'] and len(board.fake.requests) == 1
    assert [r['stage'] for r in board.state()['rows']] == ['queued', 'stopped']
    assert not board.task(a)['commit']
    other = board.post('add', directory='independent', branch='independent', **board.source)['id']
    c = board.post('create', flow=other, merge=True)['id']
    board.post('move', flow=other, id=c, stage='queued')
    board.post('start', flow=other)
    wait_until(lambda: board.task(c)['stage'] == 'done')
    assert '合并' in str(board.fake.requests[-1]) and board.state()['held']


def test_deleting_flow_releases_queued_child(board):
    sid = board.create()
    board.queue(sid)
    board.post('delete')
    assert conversation_tree.layout().parents[sid] == ''
    assert not (session.sessions_dir() / sid / waterfall.FILE).exists()
    assert not board.client.hub.controller(sid).state()['waterfall_stage']
    assert not board.fake.requests


def test_restore_ordinary_archive_to_its_checkout(board):
    sid = create(board.client)
    c = board.client.hub.controller(sid)
    c.send('existing conversation')
    wait_until(lambda: not c.busy)
    board.client.hub.flag(sid, 'archived', True)
    other = board.post('add', directory='another', branch='another', **board.source)['id']
    board.post('move', flow=other, id=sid, stage='prep', status=409)
    board.post('move', id=sid, stage='prep')
    board.client.hub.flag(sid, 'archived', False)
    assert board.state()['rows'][0]['stage'] == 'prep' and board.config(sid)['read_only']
    assert conversation_tree.layout().parents[sid] == board.flow


def test_archive_hidden_without_matching_flow(board):
    other = board.post('add', directory='other', branch='other', **board.source)['id']
    sid = board.post('create', flow=other)['id']
    board.client.hub.flag(sid, 'archived', True)
    main, side = board.flows()
    assert not main['archived'] and [row['id'] for row in side['archived']] == [sid]
    board.post('delete', flow=other)
    assert not board.state()['archived']
    code, archived = board.client.request('/api/archived?' + urlencode({'path': board.path}))
    assert code == 200 and [row['id'] for row in archived['hits']] == [sid]


def switch_target(board, target):
    from test_workbench import git
    git(board.path, 'worktree', 'add', '-b', 'next', str(target))
    rows = board.post('switch-options')['worktrees']
    row = next(w for w in rows if w['path'] == str(target))
    return dict(source=board.path, target=str(target), identity=row['identity'], node=row['node'], branch=row['branch'])


def test_switch_whole_flow(board, tmp_path):
    hub = board.client.hub
    prep, queued, done, archived = [board.create() for _ in range(4)]
    board.queue(queued)
    board.post('move', id=done, stage='done')
    hub.flag(archived, 'archived', True)
    inner = conversation_tree.layout(node=dict(action='create', parent=board.flow, project=board.path,
                                               revision=conversation_tree.layout().revision)).created_id
    plain = hub.create(hub.cwd, parent=inner).dir.name
    nested = hub.create(hub.cwd, parent=plain).dir.name
    hidden = hub.create(hub.cwd, parent=archived).dir.name
    other = hub.create(hub.cwd).dir.name
    dest = tmp_path / 'next'
    change = switch_target(board, dest)
    ids = [prep, queued, done, archived, plain, nested, hidden]
    original = [board.task(s) for s in ids]
    hub.controller(nested).busy = True
    try:
        board.post('switch', **change, status=409)
        assert all(board.config(s)['workdir'] == board.path for s in ids)
    finally:
        hub.controller(nested).busy = False
    board.post('switch', **change)
    flow = board.state()
    assert flow['worktree'] == str(dest) and flow['branch'] == 'next' and flow['title'] == 'project'
    assert all(hub.controller(s).cwd == dest and board.config(s)['workdir'] == str(dest) for s in ids)
    assert [board.task(s) for s in ids] == original
    assert session.info(hub.controller(archived).dir)['archived']
    assert board.config(other)['workdir'] == board.path and not board.fake.requests
    board.post('switch', **change, status=409)


def test_switch_failure_restores_members(board, tmp_path, monkeypatch):
    ids = [board.create(), board.create()]
    change = switch_target(board, tmp_path / 'next')
    write = session._atomic_write_json

    def fail_layout(path, value):
        if path.name == 'conversation-tree.json':
            raise OSError('write failed')
        write(path, value)

    with monkeypatch.context() as patch:
        patch.setattr(session, '_atomic_write_json', fail_layout)
        with pytest.raises(OSError, match='write failed'):
            board.client.hub.waterfall.action('switch', dict(path=board.path, flow=board.flow, **change))
    assert board.state()['worktree'] == board.path
    for sid in ids:
        c = board.client.hub.controller(sid)
        assert c.cwd == c.snaps.workdir == Path(board.path)
        assert session.info(c.dir)['cwd'] == board.config(sid)['workdir'] == board.path
        assert workbench.read_json(c.dir / 'checkout.json')['branch'] == 'main'


def test_switch_rejects_stale_or_already_bound_target(board, tmp_path):
    sid = board.create()
    change = switch_target(board, tmp_path / 'next')
    board.post('switch', **dict(change, identity='changed'), status=409)
    board.post('add', source=change['target'], identity=change['identity'], node=change['node'])
    assert [w['path'] for w in board.post('switch-options')['worktrees']] == [board.path]
    board.post('switch', **change, status=409)
    assert board.config(sid)['workdir'] == board.path


def test_flow_tab_only_returns_selected_task_without_history(board, monkeypatch):
    def info(sid):
        return board.client.request(f'/api/sessions/{sid}/flow')

    first, second = board.create(), board.create()
    board.queue(first)
    board.queue(second)
    monkeypatch.setattr(waterfall, 'history', lambda f: pytest.fail('unexpected history query'))
    board.post('edit', id=second, run='本对话执行消息')
    status, detail = info(second)
    assert status == 200 and detail == dict(flow=board.flow, title=board.state()['title'], stage='queued',
                                             run='本对话执行消息', position=2,
                                             queued_at=board.task(second)['queued_at'])
    board.post('move', id=first, stage='prep')
    assert info(second)[1]['position'] == 1 and 'position' not in info(first)[1]
    assert info(create(board.client))[0] == 409


def test_edit_only_writes_the_task_file(board):
    sid = board.create()
    folder = session.sessions_dir() / sid
    assert not (session.sessions_dir() / create(board.client) / waterfall.FILE).exists()
    config = folder / 'config.json'
    before = config.stat().st_ino, config.read_bytes()
    board.post('edit', id=sid, run='只修改流任务')
    assert (config.stat().st_ino, config.read_bytes()) == before
    assert 'waterfall' not in board.config(sid)
    assert board.task(sid) == dict(stage='prep', queued_at=None, run='只修改流任务', commit='')
    task = folder / waterfall.FILE
    task.write_text('{', encoding='utf-8')
    result = board.post('edit', id=sid, run='不可覆盖', status=409)
    assert waterfall.FILE in result['error'] and task.read_text() == '{'


def test_offline_task_split_requires_explicit_action(board):
    split = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'scripts' / 'split_waterfall.py'))['split']
    sid = board.create()
    folder = session.sessions_dir() / sid
    config = board.config(sid)
    task = dict(stage='done', queued_at=None, run='原执行消息', commit='abcdef')
    session._atomic_write_json(folder / 'config.json', {**config, 'waterfall': task})
    with pytest.raises(workbench.WorkbenchError, match='split_waterfall'):
        waterfall.load_task(folder, board.config(sid))
    with pytest.raises(ValueError, match='未覆盖'):
        split(folder)
    assert board.config(sid)['waterfall'] == task and board.task(sid)['stage'] == 'prep'
    (folder / waterfall.FILE).unlink()
    with pytest.raises(workbench.WorkbenchError, match='split_waterfall'):
        board.state()
    assert not (folder / waterfall.FILE).exists()
    assert split(folder) and not split(folder)
    assert board.task(sid) == task and board.config(sid) == config
