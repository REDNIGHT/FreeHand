import json
import os
import plistlib
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
import time
import threading
from pathlib import Path

import pytest

from fakes import FakeResponses, call, say
from freehand import schedule_probe, schedule_store, schedule_turn, scheduler, session
from freehand.runtime import providers
from freehand.runtime.agent import Agent, ModelError
from freehand.schedule_files import Files
from freehand.schedule_store import Store
from freehand.schedule_time import decision
from freehand.schedule_turn import ScheduledTurn, check_project, validate
from freehand.schedule_wake import Wake


@pytest.fixture
def project(tmp_path, isolated_home):
    root = tmp_path / 'project'
    root.mkdir()
    session.set_trust(root, True)
    return root


def test_permissions(project, tmp_path):
    (tmp_path / 'outside').write_text('outside')
    (project / 'link').symlink_to(tmp_path)
    os.link(tmp_path / 'outside', project / 'alias')
    (project / 'file').write_text('before')
    read, write = Files(project, False), Files(project, True)
    for command in ['git push', 'hg merge', 'cat ../outside', 'cat link/outside', 'cat alias', 'cat .git/config',
                    'echo x > link/outside', 'echo x > .git/hooks/post-checkout', 'bash -c whoami', 'rm file']:
        with pytest.raises((ValueError, OSError)):
            write.execute(command)
    assert read.execute('cat file') == 'before'
    with pytest.raises(PermissionError):
        read.execute('echo data > file')
    with pytest.raises(PermissionError):
        write.execute('echo data > file')
    write.execute('cat file')
    (project / 'file').write_text('user')
    with pytest.raises(PermissionError):
        write.execute('echo data > file')
    assert read.execute('cat file') == 'user'
    write.execute("cat > note <<'END'\nhello\nEND")
    assert read.execute('cat note') == 'hello\n'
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
    data = {'session': pump.sid, 'prompt': '继续检查', 'kind': 'delay', 'interval': 300, 'confirm': True}
    return pump.api('save', {**data, **values})['plan']


def change(pump, action):
    data = {'session': pump.sid, 'revision': pump.store.get(pump.sid)['revision']}
    return pump.api(action, data)['plan']


def idle(_):
    return False


def manual(pump):
    change(pump, 'run')
    rid, = pump.store.dispatch(idle, idle)
    return rid


def result(action='wake', **options):
    raw = json.dumps(dict(action=action, reason='等待审核', **options), ensure_ascii=False)
    return f'检查完成。\n<schedule>{raw}</schedule>'


@pytest.mark.parametrize('reply,expected', [
    (result(after_minutes=5), ('delay', 400)), (result(at='1970-01-01T08:15:00+08:00'), ('wake', 900)),
    (result('wait_event'), ('wait_event', 160)), (result('pause'), ('pause', None)),
    (result('complete'), ('complete', None)), (result(after_minutes=4), ('invalid', None)),
    (result(at='2026-08-10T09:00'), ('invalid', None)), (result(after_minutes=True), ('invalid', None)),
    (result(after_minutes=600000), ('invalid', None)), (result('complete', source='no'), ('invalid', None)),
    (result('pause') + result('complete'), ('invalid', None)), ('no plan', ('invalid', None)),
    (result('wait_event') + 'more', ('invalid', None)), (result('enable'), ('invalid', None)),
])
def test_decisions(reply, expected):
    assert decision(reply, 100, 60)[:2] == expected
    assert decision(result('wait_event'), 100, None)[0] == 'invalid'


def test_only_existing_conversation_and_matching_revision(pump, project):
    assert not pump.store.get(pump.sid)
    for spec in [{'session': None}, {'session': '../other'}, {'session': 'missing'}, {'confirm': False},
                 {'kind': 'cron'}, {'kind': 'once', 'at': pump.now}, {'interval': 2}, {'skip': 'false'}]:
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
        claims = list(pool.map(lambda _: Store(isolated_home, lambda: pump.now).dispatch(idle, idle), range(12)))
    assert sum(claims, []) == [1]
    assert pump.store.begin(1) and not pump.store.begin(1)
    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(lambda _: pump.store.charge(1), range(33))) == schedule_store.BUDGET
    assert not pump.store.dispatch(idle, idle)
    job = pump.store.get(pump.sid)
    assert job['runs'][0]['status'] == 'interrupted' and job['state'] == 'paused' and not job['due']
    assert len(pump.store.notices()) == 1 and not pump.store.notices()
    change(pump, 'delete')
    assert save(pump)['used'] == schedule_store.BUDGET
    change(pump, 'run')
    assert not pump.store.dispatch(idle, idle)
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
    assert not store.begin(rid) and not store.dispatch(idle, idle)
    assert store.get(pump.sid)['runs'][0]['status'] == 'interrupted'


def test_concurrency_and_project_overlap(pump, tmp_path):
    ids = [pump.sid]
    save(pump)
    for i in range(3):
        root = tmp_path / str(i)
        root.mkdir()
        session.set_trust(root, True)
        sid = session.create(root if i else tmp_path / 'project', interactive=True).name
        save(pump, session=sid)
        ids.append(sid)
    pump.now += 300
    assert len(pump.store.dispatch(idle, idle)) == 2
    assert sorted(pump.store.get(s)['runs'][0]['status'] for s in ids) == ['busy', 'queued', 'start', 'start']


@pytest.mark.parametrize('kind,skip', [('once', True), ('delay', True), ('once', False), ('delay', False)])
def test_busy_policy_no_message_or_interrupt(pump, kind, skip):
    save(pump, kind=kind, at=pump.now+300, skip=skip)
    pump.now += 300
    with Agent(pump.d)._session_lock():
        pump.tick()
        assert not pump.children
        plan = pump.store.get(pump.sid)
        assert plan['runs'][0]['status'] == ('busy' if skip else 'queued')
        assert plan['due'] == (pump.now + 300 if skip and kind == 'delay' else None)
        if not skip:
            rid, = pump.store.dispatch(idle, idle)  # a terminal won the race between claim and session lock
            schedule_turn.run(pump.store, rid, *pump.store.begin(rid))
            assert pump.store.get(pump.sid)['runs'][0]['status'] == 'queued'
        assert not (pump.d / 'messages.json').exists()
    assert pump.store.dispatch(pump.alive, pump.busy) == ([] if skip else [rid])


def test_wait_timeout_releases_idle_server(pump, project):
    from freehand.server import Hub
    hub = Hub(project)
    hub.scheduler = pump
    save(pump, skip=False)
    pump.tick()
    assert not hub.busy()
    with Agent(session.create(project, interactive=True))._session_lock():
        pump.now += 300
        pump.tick()
        assert hub.busy() and hub.idle_for() == 0
        pump.now += 601
        pump.tick()
        assert not hub.busy() and pump.store.get(pump.sid)['runs'][0]['status'] == 'busy'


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
    schedule_turn.run(pump.store, rid, *pump.store.begin(rid))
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
    spec = validate(d.name, {'kind': 'delay', 'confirm': True, 'interval': 100, 'prompt': 'check'})
    root = check_project(spec)
    assert root == Path(session.info(d)['cwd']) and root.is_relative_to(isolated_home / 'worktrees')
    (root / 'original').write_text('changed')
    assert (project / 'original').read_text() == 'input'


def test_timeout_cancels_only_owned_turn(pump, monkeypatch):
    save(pump)
    rid = manual(pump)
    cancelled = threading.Event()

    def wait(self):
        assert cancelled.wait(3)
        raise TimeoutError

    monkeypatch.setattr(schedule_turn, 'TIMEOUT', 0.1)
    monkeypatch.setattr(ScheduledTurn, 'execute', wait)
    monkeypatch.setattr(ScheduledTurn, 'cancel', lambda self: cancelled.set())
    schedule_turn.run(pump.store, rid, *pump.store.begin(rid))
    assert cancelled.is_set() and pump.store.get(pump.sid)['runs'][0]['status'] == 'timeout'


def test_unknown_or_rejected_request_never_replayed(pump, monkeypatch):
    spec = save(pump)['spec']
    for error in [providers.HTTPStatusError(429, 'rejected'), TimeoutError()]:
        calls = []
        turn = ScheduledTurn(pump.d, spec, lambda: not calls.append(1))
        turn.start()

        def rejected(*_):
            raise error

        monkeypatch.setattr(turn.provider, 'send', rejected)
        for _ in range(2):
            with pytest.raises(ModelError):
                turn._send_request(None, 'auto')
        assert calls == [1]


mac = pytest.mark.skipif(sys.platform != 'darwin', reason='macOS Seatbelt only')
CHECK = 'from pathlib import Path\nif Path("done").exists(): print("TRIGGER")'


@mac
def test_event_polling_does_not_spend_until_triggered(pump, project, monkeypatch):
    plan = save(pump, kind='event', interval=60, source=CHECK, auto=True)
    assert plan['source'] == CHECK and (pump.d / 'scheduler/check.py').read_text() == CHECK
    assert not (project / 'check.py').exists()
    turns = []

    def execute(self):
        turns.append(self.h)
        return 'success', result('wait_event')

    monkeypatch.setattr(ScheduledTurn, 'execute', execute)
    pump.now += 60
    with Agent(pump.d)._session_lock():
        pump.tick()
    assert pump.store.get(pump.sid)['runs'][0]['status'] == 'busy'
    for condition in (False, True):
        if condition:
            (project / 'done').touch()
        pump.now += 60
        rid, = pump.store.dispatch(idle, idle)
        spec, kind = pump.store.begin(rid)
        schedule_turn.run(pump.store, rid, spec, kind)
        job = pump.store.get(pump.sid)
        assert job['due'] == pump.now + 60 and job['checks'] == 1 + int(condition)
        assert job['runs'][0]['status'] == ('wait_event' if condition else 'waiting')
        assert turns == ([pump.d] if condition else [])
    (pump.d / 'scheduler/check.py').write_text('print("TRIGGER")')
    assert pump.api('get', {'session': pump.sid})['plan']['changed']
    pump.now += 60
    rid, = pump.store.dispatch(idle, idle)
    schedule_turn.run(pump.store, rid, *pump.store.begin(rid))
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
    rid, = pump.store.dispatch(idle, idle)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(schedule_turn.run, pump.store, rid, *pump.store.begin(rid))
        for _ in range(80):
            plan = pump.api('get', {'session': pump.sid})['plan']
            if plan['runs'][0]['pid']:
                break
            time.sleep(0.05)
        assert plan['runs'][0]['pid'] and plan['source'] == script and plan['checks'] == 1
        change(pump, 'stop')
        future.result(timeout=3)
    assert pump.store.get(pump.sid)['runs'][0]['status'] == 'stopped'
    monkeypatch.setattr(schedule_probe, 'LIMIT', 0.2)
    assert schedule_probe.probe(project, script, idle, lambda: False) == 'check_timeout'


def test_keep_ai_interval_when_busy_then_stop_on_invalid(pump):
    save(pump, kind='once', at=pump.now + 60, auto=True)
    rid = manual(pump)
    pump.store.begin(rid)
    pump.store.finish(rid, 'success', result(after_minutes=15))
    pump.now += 900
    with Agent(pump.d)._session_lock():
        pump.tick()
    assert pump.store.get(pump.sid)['due'] == pump.now + 900
    pump.now += 900
    rid, = pump.store.dispatch(idle, idle)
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
