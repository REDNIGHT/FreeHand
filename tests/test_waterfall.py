"""Waterfall uses real checkout and session storage, and a local scripted model."""
from pathlib import Path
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
    wait_until(lambda: not c.busy and board.config(a)['waterfall']['stage'] == 'stopped')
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
        assert board.state()['rows'][0]['stage'] == 'queued'
    finally:
        release.set()
    wait_until(lambda: not c.busy and board.config(sid)['waterfall']['stage'] == 'queued', timeout=5)
    assert len(board.fake.requests) == 1 and not board.state()['active']
    board.post('move', id=sid, stage='done')
    board.post('move', id=sid, stage='prep')
    assert board.config(sid)['read_only']
    board.post('move', id=sid, stage='running', status=400)


def test_restart_holds_running_flow(board):
    sid = board.create()
    c = board.client.hub.controller(sid)
    with c.session_lock():
        c._save_config({'waterfall': {**board.config(sid)['waterfall'], 'stage': 'running'}})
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
    finally:
        client.close()


def test_interrupted_turn_stops_only_its_flow(board):
    release = threading.Event()
    board.fake.script[0] = lambda body: release.wait(10) and [say('interrupted')]
    a, b = board.create(), board.create()
    board.queue(a)
    board.queue(b)
    try:
        board.post('start')
        wait_until(lambda: board.fake.requests)
        board.client.hub.controller(a).interrupt()
    finally:
        release.set()
    wait_until(lambda: not board.state()['active'])
    assert board.state()['held'] and len(board.fake.requests) == 1
    assert [r['stage'] for r in board.state()['rows']] == ['queued', 'stopped']
    assert not board.config(a)['waterfall']['commit']
    other = board.post('add', directory='independent', branch='independent', **board.source)['id']
    c = board.post('create', flow=other, merge=True)['id']
    board.post('move', flow=other, id=c, stage='queued')
    board.post('start', flow=other)
    wait_until(lambda: board.config(c)['waterfall']['stage'] == 'done')
    assert '合并' in str(board.fake.requests[-1]) and board.state()['held']


def test_deleting_flow_releases_queued_child(board):
    sid = board.create()
    board.queue(sid)
    board.post('delete')
    assert conversation_tree.layout().parents[sid] == ''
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
