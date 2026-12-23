import json
import os
import plistlib
import shutil
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
import time
import threading
from pathlib import Path

import pytest

from fakes import FakeResponses, call, say
from freehand import scheduler, session
from freehand.runtime.agent import Agent
from freehand.scheduler import conversation, probe, storage, worker
from freehand.scheduler.binding import check_project, validate
from freehand.scheduler.decision import decision
from freehand.scheduler.files import Files
from freehand.scheduler.launchd import Wake
from freehand.scheduler.storage import Store


@pytest.fixture
def project(tmp_path, isolated_home):
    root = tmp_path / 'project'
    root.mkdir()
    session.set_trust(root, True)
    return root


def test_snapshot_and_conflict(project, tmp_path):
    (tmp_path / 'outside').write_text('outside')
    (project / 'link').symlink_to(tmp_path)
    os.link(tmp_path / 'outside', project / 'alias')
    (project / 'file').write_text('before')
    for name in ('.env', 'auth.json', 'credentials', 'test.key', 'id_rsa'):
        (project / name).touch()
    (tmp_path / 'copy').mkdir()
    source, copy = Files(project, True), Files(tmp_path / 'copy', False)
    before = source.snapshot(copy.root)
    assert list(before) == [Path('file')]
    source.seen = before.copy()
    (copy.root / 'file').write_text('AI')
    (project / 'file').write_text('user')
    with pytest.raises(PermissionError):
        source.apply(copy, before)
    assert (project / 'file').read_text() == 'user'
    (project / 'file').unlink()
    (project / 'file').symlink_to(tmp_path / 'outside')
    with pytest.raises((PermissionError, ValueError, OSError)):
        source.apply(copy, before)
    assert (tmp_path / 'outside').read_text() == 'outside'


def test_launch_agent_mock_only(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'darwin')
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    home = tmp_path / 'data'
    home.mkdir()
    wake = Wake(home)
    calls = []
    monkeypatch.setattr(wake, 'launchctl', lambda *args: calls.append(args) or 0)
    wake.change('enable')
    data = plistlib.loads(wake.path.read_bytes())
    assert data['StartInterval'] == 60 and data['ProgramArguments'][-1] == 'wake'
    assert data['EnvironmentVariables']['FREEHAND_HOME'] == str(home)
    assert Wake(tmp_path).label != wake.label and calls[-1][0] == 'bootstrap'
    wake.change('disable')
    assert calls[-1][0] == 'bootout' and wake.state() == 'disabled' and not wake.path.exists()
    wake.change('remove')
    assert wake.state() == 'absent'


def test_failed_login_registration_is_not_reported_enabled(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'darwin')
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    wake = Wake(tmp_path)
    monkeypatch.setattr(wake, 'launchctl', lambda *args: 1)
    with pytest.raises(ValueError, match='启用失败'):
        wake.change('enable')
    assert not wake.path.exists() and wake.state() == 'absent'


@pytest.fixture
def pump(project):
    service = scheduler.Scheduler()
    service.now = 10000
    service.store.clock = lambda: service.now
    service.d = session.create(project, interactive=True, web=True)
    service.sid = service.d.name
    return service


def save(pump, **values):
    data = {'session': pump.sid, 'prompt': '继续检查', 'kind': 'delay', 'interval': 300,
            'confirm': True, 'sandbox': True}
    return pump.api('save', {**data, **values})['plan']


def change(pump, action):
    data = {'session': pump.sid, 'revision': pump.store.get(pump.sid)['revision']}
    return pump.api(action, data)['plan']


def idle(_):
    return False


def manual(pump):
    change(pump, 'run')
    rid, = pump.store.dispatch(idle)
    return rid


def result(action='wake', reason='等待审核', **options):
    raw = json.dumps(dict(action=action, reason=reason, **options), ensure_ascii=False)
    return f'检查完成。\n<schedule>{raw}</schedule>'


@pytest.mark.parametrize('reply,expected', [
    (result(after_minutes=5), ('delay', 400)), (result(at='1970-01-01T08:15:00+08:00'), ('wake', 900)),
    (result('wait_event'), ('wait_event', 160)), (result('pause'), ('pause', None)),
    (result('complete'), ('complete', None)), (result(after_minutes=0), ('invalid', None)),
    (result(at='2026-08-10T09:00'), ('invalid', None)), (result(after_minutes=True), ('invalid', None)),
    (result(after_minutes=600000), ('invalid', None)), (result('complete', source='no'), ('invalid', None)),
    (result('pause') + result('complete'), ('invalid', None)), ('no plan', ('invalid', None)),
    (result('wait_event') + 'more', ('invalid', None)), (result('enable'), ('invalid', None)),
])
def test_decisions(reply, expected):
    assert decision(reply, 100, 60)[:2] == expected
    assert decision(result('wait_event'), 100, None)[0] == 'invalid'


def test_summary_reads_committed_plan_without_claiming_writer(tmp_path):
    store = Store(tmp_path)
    assert store.summary('test') is None and not store.path.exists()
    store.change('test', 'save', None, {'kind': 'event', 'interval': 120})
    plan = store.get('test')
    with store.transaction() as writer:
        store.pause(writer, 'test')
        assert store.summary('test') == {'state': 'waiting', 'trigger': 'event', 'due': plan['due'], 'active': None}
    assert store.summary('test')['state'] == 'paused'
    store.change('test', 'run', store.get('test')['revision'])
    assert store.summary('test')['active'] == 'queued'


def test_only_existing_conversation_and_matching_revision(pump, project):
    assert not pump.store.get(pump.sid)
    for spec in [{'session': None}, {'session': '../other'}, {'session': 'missing'}, {'confirm': False},
                 {'sandbox': False}, {'kind': 'cron'}, {'kind': 'once', 'at': pump.now},
                 {'interval': 2}, {'skip': 'false'}]:
        with pytest.raises(ValueError):
            save(pump, **spec)
    job = save(pump, model='another', project='elsewhere')
    assert job['spec']['skip'] and job['spec']['project'] == str(project) and 'model' not in job['spec']
    with pytest.raises(ValueError, match='刷新'):
        save(pump)
    new = save(pump, revision=job['revision'], prompt='另一个目标')
    assert new['spec']['prompt'] == '另一个目标'
    with pytest.raises(ValueError, match='刷新'):
        pump.api('delete', {'session': pump.sid, 'revision': job['revision']})
    assert change(pump, 'delete') is None and pump.d.is_dir()


def test_concurrent_restart_sleep_and_budget(pump, isolated_home):
    save(pump)
    pump.now += 300 * 5000
    with ThreadPoolExecutor(5) as pool:
        claims = list(pool.map(lambda _: Store(isolated_home, lambda: pump.now).dispatch(idle), range(12)))
    assert sum(claims, []) == [1]
    assert pump.store.begin(1) and not pump.store.begin(1)
    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(lambda _: pump.store.charge(1), range(33))) == storage.BUDGET
    assert not pump.store.dispatch(idle)
    job = pump.store.get(pump.sid)
    assert job['runs'][0]['status'] == 'interrupted' and job['state'] == 'paused' and not job['due']
    assert len(pump.store.notices()) == 1 and not pump.store.notices()
    change(pump, 'delete')
    assert save(pump)['used'] == storage.BUDGET
    change(pump, 'run')
    assert not pump.store.dispatch(idle)
    assert pump.store.get(pump.sid)['runs'][0]['status'] == 'budget'
    pump.now += 86400
    assert not pump.store.get(pump.sid)['used']
    assert not Store(isolated_home / 'other').get(pump.sid)


def test_no_double_start_or_follow_up_after_pause(pump):
    store = pump.store
    save(pump, auto=True)
    rid = manual(pump)
    change(pump, 'pause')
    assert not store.begin(rid)
    rid = manual(pump)
    assert store.begin(rid)
    change(pump, 'pause')
    assert store.stopped(rid)
    with pytest.raises(ValueError):
        change(pump, 'delete')
    store.finish(rid, 'success', result(after_minutes=10))
    assert not store.get(pump.sid)['due'] and store.get(pump.sid)['state'] == 'paused'
    rid = manual(pump)
    pump.now += 100
    assert not store.begin(rid) and not store.dispatch(idle)
    assert store.get(pump.sid)['runs'][0]['status'] == 'interrupted'


def test_concurrency_and_project_overlap(pump, tmp_path):
    ids = [pump.sid]
    save(pump, access='write')
    for i in range(3):
        root = tmp_path / str(i)
        root.mkdir()
        session.set_trust(root, True)
        sid = session.create(root if i else tmp_path / 'project', interactive=True).name
        save(pump, session=sid)
        ids.append(sid)
    pump.now += 300
    assert len(pump.store.dispatch(idle)) == 2
    assert sorted(pump.store.get(s)['runs'][0]['status'] for s in ids) == ['busy', 'queued', 'start', 'start']


@pytest.mark.parametrize('kind,skip', [('once', True), ('delay', True), ('once', False), ('delay', False)])
def test_busy_policy_no_message_or_interrupt(pump, kind, skip):
    save(pump, kind=kind, at=pump.now+300, skip=skip)
    pump.now += 300
    with Agent(pump.d)._session_lock():
        assert not pump.store.dispatch(pump.busy)
        plan = pump.store.get(pump.sid)
        assert plan['runs'][0]['status'] == ('busy' if skip else 'queued')
        assert plan['due'] == (pump.now + 300 if skip and kind == 'delay' else None)
        if not skip:
            rid, = pump.store.dispatch(idle)  # a terminal won the race between claim and session lock
            worker.run(pump.store, rid, *pump.store.begin(rid))
            assert pump.store.get(pump.sid)['runs'][0]['status'] == 'queued'
        assert not (pump.d / 'messages.json').exists()
    assert pump.store.dispatch(pump.busy) == ([] if skip else [rid])


def test_wait_timeout_releases_idle_server(pump, project):
    from freehand.server import Hub
    hub = Hub(project)
    hub.scheduler = pump
    save(pump, skip=False, access='write')
    pump.store.dispatch(pump.busy)
    assert not hub.busy()
    with Agent(session.create(project, interactive=True))._session_lock():
        pump.now += 300
        pump.store.dispatch(pump.busy)
        assert hub.busy() and hub.idle_for() == 0
        pump.now += 601
        pump.store.dispatch(pump.busy)
        assert not hub.busy() and pump.store.get(pump.sid)['runs'][0]['status'] == 'busy'


def test_web_takes_over_after_login_dispatcher_exits(pump, monkeypatch):
    login = scheduler.Scheduler()
    login.store.clock = pump.store.clock
    entered, release = threading.Event(), threading.Event()
    checked = threading.Event()

    def hold():
        entered.set()
        release.wait(10)
        return None

    def busy(_):
        checked.set()
        return True

    save(pump)
    monkeypatch.setattr(login.store, 'next_due', hold)
    monkeypatch.setattr(pump, 'busy', busy)
    pump.now += 300
    with ThreadPoolExecutor(1) as pool:
        login_wake = pool.submit(login.loop, wake=True)
        try:
            assert entered.wait(5)
            pump.start()
            assert not checked.wait(0.2)
            release.set()
            login_wake.result(timeout=5)
            assert checked.wait(6)
        finally:
            release.set()
            pump.close()
    assert [run['status'] for run in pump.store.get(pump.sid)['runs']] == ['busy']


def test_web_and_login_wake_handoff_during_turn(project, isolated_home):
    entered, release = threading.Event(), threading.Event()

    def hold(_):
        entered.set()
        assert release.wait(15)
        return [say('done')]

    fake = FakeResponses([hold, [say('again')]])
    web = scheduler.Scheduler()
    try:
        session.save_setting('api_base', fake.url)
        web.sid = session.create(project, interactive=True).name
        save(web)
        change(web, 'run')
        web.start()
        assert entered.wait(10)
        scheduler.main('wake')
        web.close()
        # The worker outlives the Web dispatcher. A login wake must not report it as interrupted.
        scheduler.main('wake')
        assert web.store.get(web.sid)['runs'][0]['status'] == 'running'
        assert len(fake.requests) == 1
        release.set()
        child, = web.children.values()
        assert child.wait(timeout=10) == 0
        change(web, 'run')
        scheduler.main('wake')
        assert [r['status'] for r in web.store.get(web.sid)['runs']] == ['success', 'success']
        assert len(fake.requests) == 2
        assert not list(isolated_home.glob('schedule-*.lock'))
    finally:
        release.set()
        web.close()
        for child in web.children.values():
            child.wait(timeout=10)
        fake.close()


def test_mock_wake_process_and_model_owned_next_wake(project, isolated_home):
    fake = FakeResponses([[say(result(after_minutes=10))], [say(result('complete'))]])
    try:
        session.save_setting('api_base', fake.url)
        service = scheduler.Scheduler()
        d = session.create(project, interactive=True, overrides={'model': 'chosen'})
        service.sid = d.name
        save(service, auto=True, agreement='用户确认的约定')
        change(service, 'run')
        scheduler.main('wake')
        first = service.store.get(d.name)
        assert first['runs'][0]['status'] == 'wake' and first['reason'] == '等待审核'
        assert first['due'] == first['runs'][0]['finished'] + 600
        assert '用户确认的约定' in str(fake.requests[0]) and fake.requests[0]['model'] == 'chosen'
        change(service, 'run')
        scheduler.main('wake')
        last = service.store.get(d.name)
        assert last['state'] == 'complete' and not last['due'] and last['used'] == 2
        assert len(json.loads((d / 'messages.json').read_text())) == 2
        assert len(session.all_sessions()) == 1 and '等待审核' in str(fake.requests[1])
    finally:
        fake.close()


@pytest.mark.skipif(sys.platform != 'darwin', reason='macOS sandbox')
@pytest.mark.parametrize('access,expected', [('read', 'denied'), ('write', 'success')])
def test_no_autonomy_without_authorization_and_file_access(project, access, expected):
    fake = FakeResponses([[call('bash', 1, command='echo ok > note', description='写文件')],
                          [say(result(after_minutes=10))]])
    try:
        session.save_setting('api_base', fake.url)
        service = scheduler.Scheduler()
        service.sid = session.create(project, interactive=True).name
        save(service, access=access, auto=False)
        scheduler.main(manual(service))
        plan = service.store.get(service.sid)
        assert plan['runs'][0]['status'] == expected and not plan['due']
        assert (project / 'note').exists() == (access == 'write')
        assert service.store.notices()[0]['status'] == expected
    finally:
        fake.close()


def test_runtime_rechecks_trust_and_paths(pump, project, tmp_path):
    path = tmp_path / 'other'
    path.write_text('outside')
    link = project / 'AGENTS.md'
    link.symlink_to(path)
    with pytest.raises(ValueError, match='符号链接'):
        save(pump)
    link.unlink()
    spec = save(pump)['spec']
    with pytest.raises(ValueError):
        check_project(dict(spec, identity=[0, 0]))
    rid = manual(pump)
    session.set_trust(project, False)
    worker.run(pump.store, rid, *pump.store.begin(rid))
    run = pump.store.get(pump.sid)['runs'][0]
    assert run['status'] == 'failed' and not run['calls']


def test_archive_cancels_plan(pump, project):
    from freehand.server import Hub
    hub = Hub(project)
    save(pump)
    try:
        hub.flag(pump.sid, 'archived', True)
        assert pump.store.get(pump.sid)['state'] == 'paused'
        with pytest.raises(ValueError):
            change(pump, 'run')
        hub.flag(pump.sid, 'archived', False)
        assert not pump.store.get(pump.sid)['due']
    finally:
        for c in hub.controllers.values():
            c.closed = True


@pytest.mark.parametrize('vcs', ['git', 'hg'])
def test_inherit_existing_worktree(project, isolated_home, vcs, monkeypatch):
    from freehand import gitflow, hgshares
    if not shutil.which(vcs):
        pytest.skip(f'{vcs} not available')
    monkeypatch.setenv('HGRCPATH', os.devnull)
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', os.devnull)

    def run(*args):
        subprocess.run([vcs, *args], cwd=project, check=True, capture_output=True)

    run('init')
    session.set_trust(project, True)
    (project / 'original').write_text('input')
    run('add', 'original')
    if vcs == 'git':
        run('-c', 'user.email=test@example.com', '-c', 'user.name=Test', 'commit', '-m', 'initial')
        folder = gitflow.new_worktree(project, 'new')
        d = session.create(folder, interactive=True, worktree={'project': project, 'branch': 'new'})
    else:
        run('commit', '-m', 'initial', '-u', 'test')
        d = hgshares.bind(project, {'vcs': 'hg', 'branch': 'new'})
    spec = validate(d.name, {'kind': 'delay', 'confirm': True, 'sandbox': True, 'interval': 100, 'prompt': 'check'})
    root = check_project(spec)
    assert root == Path(session.info(d)['cwd']) and root.is_relative_to(isolated_home / 'worktrees')
    (root / 'original').write_text('changed')
    assert (project / 'original').read_text() == 'input'


def test_timeout_cancels_only_owned_turn(pump, monkeypatch):
    save(pump)
    rid = manual(pump)
    cancelled = threading.Event()

    class Owned:
        def interrupt(self):
            cancelled.set()

    def wait(store, rid, spec, expired, on_open):
        on_open(Owned())
        assert cancelled.wait(3)
        raise TimeoutError

    monkeypatch.setattr(pump.store, 'timeout', 0.1)
    monkeypatch.setattr(conversation, 'continue_session', wait)
    worker.run(pump.store, rid, *pump.store.begin(rid))
    assert cancelled.is_set() and pump.store.get(pump.sid)['runs'][0]['status'] == 'timeout'


@pytest.mark.parametrize('response', [False, None])
def test_unknown_or_rejected_request_never_replayed(response):
    from unittest.mock import Mock
    charge = Mock(return_value=True)
    trace = Mock()
    meter = conversation.RequestMeter(trace, charge)
    number = meter.request({}, 'input', 1)
    if response is not None:
        meter.response(number, response)
    with pytest.raises(RuntimeError):
        meter.request({}, 'input', 1)
    assert charge.call_count == trace.request.call_count == 1 and meter.failure == 'unknown'


mac = pytest.mark.skipif(sys.platform != 'darwin', reason='macOS Seatbelt only')
CHECK = 'from pathlib import Path\nif Path("done").exists(): print("TRIGGER")'


@mac
def test_event_polling_does_not_spend_until_triggered(pump, project, monkeypatch):
    plan = save(pump, kind='event', interval=60, source=CHECK, auto=True)
    assert plan['source'] == CHECK and (pump.d / 'scheduler/check.py').read_text() == CHECK
    assert not (project / 'check.py').exists()
    turns = []

    def execute(store, rid, spec, expired, on_open):
        turns.append(session.sessions_dir() / spec['session'])
        return 'success', result('wait_event')

    monkeypatch.setattr(conversation, 'continue_session', execute)
    pump.now += 60
    with Agent(pump.d)._session_lock():
        pump.store.dispatch(pump.busy)
    assert pump.store.get(pump.sid)['runs'][0]['status'] == 'busy'
    for condition in (False, True):
        if condition:
            (project / 'done').touch()
        pump.now += 60
        rid, = pump.store.dispatch(idle)
        spec, kind = pump.store.begin(rid)
        worker.run(pump.store, rid, spec, kind)
        job = pump.store.get(pump.sid)
        assert job['due'] == pump.now + 60 and job['checks'] == 1 + int(condition)
        assert job['runs'][0]['status'] == ('wait_event' if condition else 'waiting')
        assert turns == ([pump.d] if condition else [])
    (pump.d / 'scheduler/check.py').write_text('print("TRIGGER")')
    assert pump.api('get', {'session': pump.sid})['plan']['changed']
    pump.now += 60
    rid, = pump.store.dispatch(idle)
    worker.run(pump.store, rid, *pump.store.begin(rid))
    job = pump.store.get(pump.sid)
    assert job['runs'][0]['status'] == 'check_error' and job['state'] == 'paused' and turns == [pump.d]


@mac
def test_script_sandbox_and_non_waking_test_button(pump, project, tmp_path):
    (project / 'done').touch()
    (tmp_path / 'outside').touch()
    for source, expected in [(CHECK, 'triggered'), ('print("WAIT")', 'waiting'), ('print("maybe")', 'check_error'),
                             ('open("done").read()', 'check_error'), ('open("write", "w")', 'check_error'),
                             ('import os; os.stat("../outside")', 'check_error'), ('1/0', 'check_error'),
                             ('import os; os.fork()', 'check_error'), ('print("X"*9000)', 'check_error')]:
        data = pump.api('test', dict(session=pump.sid, source=source, confirm=True))
        assert data['result'] == expected
    assert not pump.store.get(pump.sid) and not (project / 'write').exists()
    assert not (pump.d / 'messages.json').exists()


@mac
def test_script_running_pid_stop_and_timeout(pump, project, monkeypatch):
    script = 'import time; time.sleep(15)'
    save(pump, kind='event', source=script, interval=60)
    pump.now += 60
    rid, = pump.store.dispatch(idle)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(worker.run, pump.store, rid, *pump.store.begin(rid))
        for _ in range(80):
            plan = pump.api('get', {'session': pump.sid})['plan']
            if plan['runs'][0]['pid']:
                break
            time.sleep(0.05)
        assert plan['runs'][0]['pid'] and plan['source'] == script and plan['checks'] == 1
        change(pump, 'stop')
        future.result(timeout=3)
    assert pump.store.get(pump.sid)['runs'][0]['status'] == 'stopped'
    monkeypatch.setattr(probe, 'LIMIT', 0.2)
    assert probe.probe(project, script, idle, lambda: False) == 'check_timeout'


def test_keep_ai_interval_when_busy_then_stop_on_invalid(pump):
    save(pump, kind='once', at=pump.now + 60, auto=True)
    rid = manual(pump)
    pump.store.begin(rid)
    pump.store.finish(rid, 'success', result(after_minutes=15))
    pump.now += 900
    with Agent(pump.d)._session_lock():
        pump.store.dispatch(pump.busy)
    assert pump.store.get(pump.sid)['due'] == pump.now + 900
    pump.now += 900
    rid, = pump.store.dispatch(idle)
    pump.store.begin(rid)
    pump.store.finish(rid, 'success', 'missing decision')
    plan = pump.store.get(pump.sid)
    assert not plan['due'] and plan['state'] == 'paused' and plan['runs'][0]['status'] == 'invalid'


def test_delete_session_revokes_unstarted_claim(pump, project):
    from freehand.server import Hub
    hub = Hub(project)
    save(pump)
    rid = manual(pump)
    hub.remove(pump.sid)
    assert not pump.d.exists() and not pump.store.begin(rid)
    assert pump.store.get(pump.sid)['state'] == 'paused'
    with pytest.raises(ValueError):
        change(pump, 'run')


@pytest.mark.skipif(sys.platform != 'darwin', reason='macOS sandbox')
def test_native_conversation_budget_and_isolation(pump, project, monkeypatch):
    from freehand.control import Controller

    fake = FakeResponses([[call('bash', 1, command='cat input', description='读文件')], [say('ok')]])
    (project / 'input').write_text('project data')
    original_path = os.environ['PATH']
    original_send = Controller.send
    observed = []

    def record(controller, text, *args, **kwargs):
        observed.append((controller.dir, type(controller.agent), text))
        return original_send(controller, text, *args, **kwargs)

    monkeypatch.setattr(Controller, 'send', record)
    try:
        session.save_setting('api_base', fake.url)
        pump.d = session.create(project, interactive=True)
        pump.sid = pump.d.name
        config = (pump.d / 'config.json').read_bytes()
        session.save_setting('scheduler', {'daily_calls': 1, 'timeout_s': 90})
        pump.store = Store(pump.store.home, lambda: pump.now)
        assert pump.store.timeout == 90
        save(pump, auto=True)
        rid = manual(pump)
        worker.run(pump.store, rid, *pump.store.begin(rid))
        plan = pump.store.get(pump.sid)
        assert plan['runs'][0]['status'] == 'budget' and not plan['due']
        assert len(fake.requests) == plan['used'] == 1
        assert (pump.d / 'config.json').read_bytes() == config and os.environ['PATH'] == original_path
        assert 'project data' in (pump.d / 'transcript.json').read_text()
        ordinary = Controller(pump.d, project)
        try:
            assert observed == [(pump.d, type(ordinary.agent), '继续检查')]
            ordinary.titling = True
            assert not isinstance(ordinary.agent.trace, conversation.RequestMeter)
            assert ordinary.send('手动继续') == 'started'
            ordinary.worker.join(10)
            assert not ordinary.busy and len(fake.requests) == 2
            assert '手动继续' in str(fake.requests[1]) and pump.store.get(pump.sid)['used'] == 1
        finally:
            ordinary.closed = True
    finally:
        fake.close()


def command(project, policy, command):
    return subprocess.run(['bash', '-lc', command], cwd=project, env=policy['set'],
                          start_new_session=True, capture_output=True, timeout=20)


@pytest.mark.skipif(sys.platform != 'darwin', reason='macOS sandbox')
def test_native_sandbox_readonly_and_skill(project, isolated_home, monkeypatch):
    from freehand.scheduler.commands import command_path
    monkeypatch.setenv('PRIVATE_MARKER', 'private')
    target = project / 'note'
    target.write_text('before')
    skill = project / '.agents' / 'skills' / 'review'
    skill.mkdir(parents=True)
    (skill / 'SKILL.md').write_text('check notes')
    (project / 'test_read.py').write_text('import unittest\nclass T(unittest.TestCase):\n def test_run(self): pass')
    with command_path(isolated_home, {'access': 'read', 'project': str(project)}) as policy:
        test = command(project, policy, 'set -e; cat .agents/skills/review/SKILL.md | tr a-z A-Z; '
                       'python3 -m unittest discover; test -z "$PRIVATE_MARKER$FREEHAND_SESSION"')
        assert test.returncode == 0 and b'CHECK NOTES' in test.stdout and b'Ran 1 test' in test.stdout
        background = command(project, policy, 'sleep 10 & echo $!')
        assert background.returncode == 0
        for _ in range(50):
            try:
                os.kill(int(background.stdout), 0)
            except ProcessLookupError:
                break
            time.sleep(0.02)
        else:
            pytest.fail('Job still running after Bash exited')
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen()
            connect = f'python3 -c "import socket; socket.create_connection({listener.getsockname()!r}, 1)"'
            denied = command(project, policy, connect)
            assert denied.returncode == 77 and b'Operation not permitted' in denied.stdout
        for cmd in ['echo wrong > note', f'cat "{target}"', 'echo changed > "$GIT_DIR/HEAD"']:
            child = command(project, policy, cmd)
            assert child.returncode == 77, child.stdout
        assert target.read_text() == 'before'
        shim = Path(os.environ['PATH']) / 'bash'
        shim.unlink()
        assert not shutil.which('bash') and not shutil.which('sh')
    assert not shim.parent.exists()


@pytest.mark.skipif(sys.platform != 'darwin', reason='macOS sandbox')
def test_native_text_edits_git_queries_and_concurrent_changes(project, isolated_home):
    from freehand.scheduler.commands import command_path
    target = project / 'note'
    target.write_text('before')
    (project / 'binary').write_bytes(b'\0')
    with command_path(isolated_home, {'access': 'write', 'project': str(project)}) as policy:
        assert command(project, policy, 'echo no > binary').returncode == 77
        assert (project / 'binary').read_bytes() == b'\0'
        assert command(project, policy, 'echo changed | tr a-z A-Z > note').returncode == 0
        assert target.read_text() == 'CHANGED\n'
        query = command(project, policy, 'git diff; git status --short')
        assert b'+CHANGED' in query.stdout and b'M note' in query.stdout
        assert not (project / '.git').exists()
        assert command(project, policy, 'echo no > note; false').returncode == 1
        assert command(project, policy, 'rm note').returncode == 77
        assert target.read_text() == 'CHANGED\n'
        target.write_text('edited elsewhere')
        assert command(project, policy, 'echo new > note').returncode == 77
        assert target.read_text() == 'edited elsewhere'


def test_no_unsandboxed_fallback(project, monkeypatch):
    from freehand.scheduler import commands
    monkeypatch.chdir(project)
    monkeypatch.setenv('WAKE_LEDGER', str(project.parent / 'ledger'))
    monkeypatch.setenv('WAKE_ROOT', str(project))
    monkeypatch.setenv('WAKE_ACCESS', 'write')
    monkeypatch.setenv('WAKE_COMMAND', 'touch escaped')
    monkeypatch.setattr(sys, 'platform', 'linux')
    assert commands.execute() == 77 and not (project / 'escaped').exists()


def test_unapproved_plan_pauses_before_sending(pump):
    save(pump)
    rid = manual(pump)
    spec, kind = pump.store.begin(rid)
    del spec['sandbox']
    worker.run(pump.store, rid, spec, kind)
    plan = pump.store.get(pump.sid)
    assert not plan['used'] and plan['runs'][0]['status'] == 'authorize' and plan['state'] == 'paused'


def test_reject_configured_shell_hooks_before_open(pump, monkeypatch):
    from freehand import hooks
    save(pump)
    rid = manual(pump)
    ran = []
    monkeypatch.setattr(hooks, 'configured', lambda event: [{'command': 'unused'}] if event == 'post_turn' else [])
    monkeypatch.setattr(hooks, 'run_event', lambda *a, **kw: ran.append(True))
    worker.run(pump.store, rid, *pump.store.begin(rid))
    plan = pump.store.get(pump.sid)
    assert not ran and not plan['used'] and plan['state'] == 'paused'
    assert plan['runs'][0]['status'] == 'hooks'
    assert not (pump.d / 'messages.json').exists()


def test_only_accept_final_reply_from_one_native_turn(tmp_path):
    journal = tmp_path / 'journal.jsonl'

    def add(kind, text):
        with journal.open('a') as log:
            print(json.dumps(dict(kind=kind, text=text)), file=log)

    add('assistant', result('pause'))
    offset = journal.stat().st_size
    add('user', 'wake')
    add('assistant', result('pause'))
    add('tool_result', result('pause'))
    assert not conversation.final_reply(journal, offset)
    add('assistant', result('complete'))
    assert conversation.final_reply(journal, offset) == result('complete')
    add('user', 'another turn')
    add('assistant', result(after_minutes=6))
    assert not conversation.final_reply(journal, offset)


def test_native_send_racing_another_window_requeues(pump, monkeypatch):
    from freehand.control import Controller

    save(pump, skip=False)
    rid = manual(pump)
    lock_checks = iter([False, True])
    monkeypatch.setattr(Controller, 'locked_elsewhere', lambda self: next(lock_checks))
    worker.run(pump.store, rid, *pump.store.begin(rid))
    attempt = pump.store.get(pump.sid)['runs'][0]
    assert attempt['status'] == 'queued' and not attempt['calls']
    assert not (pump.d / 'messages.json').exists()


@pytest.mark.skipif(sys.platform != 'darwin', reason='macOS sandbox')
def test_empty_reply_does_not_replay_after_a_write(project):
    fake = FakeResponses([[call('bash', 1, command='echo data > note', description='写入')], [], [say('unexpected')]])
    try:
        session.save_setting('api_base', fake.url)
        service = scheduler.Scheduler()
        service.sid = session.create(project, interactive=True).name
        save(service, access='write', auto=True)
        scheduler.main(manual(service))
        plan = service.store.get(service.sid)
        assert (project / 'note').read_text() == 'data\n'
        assert plan['runs'][0]['status'] == 'unknown' and plan['state'] == 'paused'
        assert len(fake.requests) == plan['used'] == 2 and not plan['due']
    finally:
        fake.close()


def test_conversation_cli_archive_revokes_wake(pump, monkeypatch):
    from freehand import cli
    monkeypatch.setenv('FREEHAND_SESSION', str(pump.d))
    save(pump)
    assert cli.main(['conversation', 'archive', pump.sid]) == 0
    assert cli.main(['conversation', 'unarchive', pump.sid]) == 0
    plan = pump.store.get(pump.sid)
    assert plan['state'] == 'paused' and not plan['due']


def test_switch_away_and_back_does_not_restore_wake(pump, project, monkeypatch):
    from freehand import gitflow
    from freehand.server import Hub
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', os.devnull)
    for cmd in (['init', '-b', 'main'], ['-c', 'user.name=test', '-c', 'user.email=test@example.com',
                                      'commit', '--allow-empty', '-m', 'test']):
        subprocess.run(['git', *cmd], cwd=project, check=True, capture_output=True)
    session.set_trust(project, True)
    other = gitflow.new_worktree(project, 'other')
    hub = Hub(project)
    c = hub.controller(pump.sid)
    try:
        save(pump)
        for dest, branch in ((other, 'other'), (project, 'main')):
            hub.workbench.post('switch-worktree', {'session': pump.sid, 'from': str(c.cwd),
                                                   'path': str(dest), 'branch': branch})
            assert c.cwd == dest
            plan = pump.store.get(pump.sid)
            assert plan['state'] == 'paused' and not plan['due']
    finally:
        c.closed = True


@pytest.mark.parametrize('template', ['{}', '```json\n{}\n```', '结论：\n```\n{}\n```'])
def test_final_wake_uses_json_not_reason_syntax(template):
    reply = template.format(result(after_minutes=1, reason='覆盖率 < 90% > 80%', note='复查').split('。\n')[1])
    assert decision(reply, 10, None) == ('delay', 70, '覆盖率 < 90% > 80%')
    assert decision('<schedule>```json\n{"action":"pause"}\n```</schedule>', 10, None) == ('pause', None, '')
    for invalid in [result(after_minutes=2, at='2027-01-01T00:00Z'), result('wake', access='write'),
                    '<schedule>{"action":"pause","action":"complete"}</schedule>', result(reason='\ud800')]:
        assert decision(invalid, 10, None)[0] == 'invalid'


@pytest.mark.parametrize('skip', [True, False])
def test_manual_busy_keeps_ai_deadline_and_reason_across_restart(pump, skip):
    save(pump, auto=True, skip=skip)
    store = pump.store
    rid = manual(pump)
    store.begin(rid)
    store.finish(rid, 'success', result(after_minutes=30))
    before = store.get(pump.sid)
    change(pump, 'run')
    restarted = Store(store.home, store.clock)
    assert not restarted.dispatch(lambda spec: True)
    if not skip:
        pump.now += 601
        assert not restarted.dispatch(idle)
    after = restarted.get(pump.sid)
    assert after['runs'][0]['status'] == 'busy'
    assert all(before[k] == after[k] for k in ('due', 'trigger', 'reason', 'state'))
    pump.now = before['due']
    assert len(restarted.dispatch(idle)) == 1


def test_deadline_during_manual_attempt_cannot_duplicate(pump):
    save(pump)
    rid = manual(pump)
    assert pump.store.begin(rid)
    pump.now += 301
    assert pump.store.dispatch(idle, {rid}) == []
    pump.store.finish(rid, 'unknown')
    assert not pump.store.get(pump.sid)['due']


def test_two_readers_share_project_even_with_another_locked_session(pump, project):
    save(pump)
    sid = session.create(project, interactive=True).name
    save(pump, session=sid)
    pump.now += 301
    with Agent(session.create(project, interactive=True))._session_lock():
        assert len(pump.store.dispatch(pump.busy)) == 2


def test_read_queries_do_not_contend_for_write_lock(pump):
    plan = save(pump)
    store = pump.store
    with store.transaction():
        assert store.next_due() == plan['due']
        assert store.get(pump.sid)['spec'] == plan['spec']
        assert store.markers() == {pump.sid: plan['due']}
        assert store.stopped(99) and not store.notices()


@pytest.mark.skipif(sys.platform != 'darwin', reason='macOS sandbox')
def test_corrected_command_failure_accepts_next_decision(project):
    fake = FakeResponses([[call('bash', 1, command='cat missing', description='检查')],
                          [call('bash', 2, command='cat input', description='更正')], [say(result(after_minutes=1))]])
    try:
        (project / 'input').write_text('recovered')
        session.save_setting('api_base', fake.url)
        service = scheduler.Scheduler()
        service.sid = session.create(project, interactive=True).name
        save(service, auto=True)
        scheduler.main(manual(service))
        plan = service.store.get(service.sid)
        assert plan['used'] == len(fake.requests) == 3
        journal = service.store.home / 'sessions' / service.sid / 'log/journal.jsonl'
        rows = [json.loads(line) for line in journal.read_text().splitlines()]
        assert [r['exit_code'] for r in rows if r['kind'] == 'tool_result'] == [1, 0]
        assert plan['runs'][0]['status'] == 'wake' and plan['due'] == plan['runs'][0]['finished'] + 60
    finally:
        fake.close()
