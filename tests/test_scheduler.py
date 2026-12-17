import json
import os
import plistlib
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pytest

from fakes import FakeResponses, call, say
from freehand import scheduler, session
from freehand.runtime import providers
from freehand.runtime.agent import Agent, ModelError
from freehand.schedule_files import Files
from freehand.schedule_store import Store, validate
from freehand.schedule_time import Schedule
from freehand.schedule_turn import ScheduledTurn, check_project, conversation
from freehand.schedule_wake import Wake


def stamp(value):
    return int(datetime.fromisoformat(value).replace(tzinfo=timezone.utc).timestamp())


@pytest.mark.parametrize('spec,now,expected', [
    ({'kind': 'once', 'time': '2026-07-03T08:00'}, '2026-07-01', '2026-07-03T12:00'),
    ({'kind': 'daily', 'time': '02:30'}, '2026-03-08T06:59', '2026-03-09T06:30'),
    ({'kind': 'daily', 'time': '01:30'}, '2026-11-01T04:00', '2026-11-01T05:30'),
    ({'kind': 'daily', 'time': '01:30'}, '2026-11-01T05:30', '2026-11-02T06:30'),
    ({'kind': 'monthly', 'time': '09:00', 'day': 31}, '2026-04-01', '2026-05-31T13:00'),
    ({'kind': 'weekly', 'time': '00:00', 'day': 7}, '2026-04-01', '2026-04-05T04:00'),
    ({'kind': 'cron', 'cron': '*/15 9-11 * 4,7 1-5'}, '2026-04-01T13:13', '2026-04-01T13:15'),
    ({'kind': 'cron', 'cron': '0 10 1 * 0'}, '2026-04-02', '2026-04-05T14:00'),
    ({'kind': 'hours', 'every': 2}, '2026-03-08T06:00', '2026-03-08T08:00'),
])
def test_calendar(spec, now, expected):
    rule = Schedule(dict(spec, zone='America/New_York'))
    first = rule.first(stamp(now))
    assert first == stamp(expected)
    assert rule.advance(first, first)[0] == first


@pytest.mark.parametrize('cron', ['0 0 31 2 *', '*/0 * * * *', '5 24 * * *', '0 * *', '0 0 * * 8'])
def test_invalid_calendar(cron):
    with pytest.raises(ValueError):
        Schedule(dict(zone='UTC', kind='cron', cron=cron)).first(100000)


@pytest.fixture
def project(tmp_path, isolated_home):
    root = tmp_path / 'project'
    root.mkdir()
    session.set_trust(root, True)
    return root


def spec(root, **kwargs):
    return dict({'project': str(root), 'name': '日报', 'prompt': '写日报', 'kind': 'minutes', 'every': 5,
                 'zone': 'Asia/Shanghai'}, **kwargs)


def idle(_):
    return False


def test_dispatch_restart_concurrent_budget(project, isolated_home):
    now = 1200
    store = Store(isolated_home, lambda: now)
    key = store.change('save', {'spec': spec(project, budget=2, missed='latest'), 'enabled': True}, check_project)
    now += 300 * 5000 + 186
    with ThreadPoolExecutor(6) as pool:
        claims = list(pool.map(lambda _: Store(isolated_home, lambda: now).dispatch(idle, idle), range(12)))
    assert sum(claims, []) == [1]
    assert store.jobs()[0]['due'] == now + 114
    assert store.history(key)[0]['slot'] == now - 186
    assert store.begin(1) and not store.begin(1)
    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(lambda _: store.charge(1), range(4))) == 2
    assert not store.dispatch(idle, idle)
    assert store.history(key)[0]['status'] == 'interrupted'
    now += 114
    assert not store.dispatch(idle, idle)
    assert store.history(key)[0]['status'] == 'budget'
    now += 86400
    assert store.dispatch(idle, idle)
    assert store.jobs()[0]['used'] == 0
    assert len(store.notices()) == 2 and store.notices() == []
    assert Store(project).jobs() == []


def test_concurrency_cap_busy_and_pause(tmp_path, project, isolated_home):
    now = 60
    store = Store(isolated_home, lambda: now)
    for i in range(4):
        store.change('save', {'spec': spec(project if i < 2 else tmp_path / str(i)), 'enabled': True}, idle)
    now += 300
    assert len(store.dispatch(idle, idle)) == 2
    assert sorted(j['last']['status'] for j in store.jobs()) == ['busy', 'queued', 'start', 'start']
    queued = next(j for j in store.jobs() if j['last']['status'] == 'queued')
    store.change('pause', queued, idle)
    assert store.history(queued['id'])[0]['status'] == 'skip'
    with pytest.raises(ValueError):
        store.change('delete', queued, idle)


def test_once_and_missed(project, isolated_home):
    now = stamp('2026-01-01T00:00')
    store = Store(isolated_home, lambda: now)
    for missed in ['skip', 'latest']:
        store.change('save', {'spec': spec(project, kind='once', time='2026-01-01T08:01', missed=missed),
                              'enabled': True}, check_project)
    now += 3600
    assert store.dispatch(idle, idle) == [2]
    assert not any(j['due'] for j in store.jobs())
    assert store.jobs()[1]['last']['status'] == 'skip'
    assert not store.dispatch(idle, idle)
    with pytest.raises(ValueError):
        store.change('enable', store.jobs()[0], idle)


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


def test_revoke_trust_protect_session(project, tmp_path):
    other = tmp_path / 'other'
    other.mkdir()
    d = session.create(other, interactive=True)
    with pytest.raises(ValueError):
        check_project(validate(spec(project, session=d.name)))
    with pytest.raises(ValueError):
        check_project(validate(spec(project, session='../other')))
    session.set_trust(project, False)
    with pytest.raises(ValueError):
        check_project(validate(spec(project)))


def test_busy_session_waits_without_touching_it(project, isolated_home):
    d = session.create(project, interactive=True)
    s = scheduler.Scheduler()
    store = s.store
    key = store.change('save', {'spec': spec(project, session=d.name, busy='wait')}, check_project)
    store.change('run', store.jobs()[0], check_project)
    with Agent(d)._session_lock():
        assert not store.dispatch(s.alive, s.busy)
        rid, = store.dispatch(idle, idle)  # a terminal wins the lock after the scheduler checked
        scheduler.main(rid)
        assert store.history(key)[0]['status'] == 'queued'
        assert not (d / 'messages.json').exists()
    assert store.dispatch(s.alive, s.busy) == [rid]


def test_mock_wake_process_skill_and_resume(project, isolated_home):
    skill = isolated_home / 'skills/report/SKILL.md'
    skill.parent.mkdir(parents=True)
    skill.write_text('---\nname: report\ndescription: report\n---\nreport body')
    fake = FakeResponses([[call('bash', 1, command=f'cat {skill}', description='查看说明')], [say('好')],
                          [call('bash', 2, command='echo ok > note', description='写文件')], [say('完成')]])
    try:
        session.save_setting('api_base', fake.url)
        store = scheduler.Scheduler().store
        key = store.change('save', {'spec': spec(project, skill='report', model='fake')}, check_project)
        assert not store.jobs()[0]['due']
        store.change('run', store.jobs()[0], check_project)
        scheduler.main('wake')
        first = store.history(key)[0]
        assert first['status'] == 'success' and first['calls'] == 2, first
        assert 'report body' in str(fake.requests[1])
        revised = dict(store.jobs()[0], spec=spec(project, session=first['session'], access='write', model='new'))
        store.change('save', revised, check_project)
        store.change('run', store.jobs()[0], check_project)
        scheduler.main('wake')
        assert store.history(key)[0]['status'] == 'success'
        assert (project / 'note').read_text() == 'ok\n'
        d = session.sessions_dir() / first['session']
        assert len(json.loads((d / 'messages.json').read_text())) == 2
        assert fake.requests[2]['model'] == 'new' and json.loads((d / 'config.json').read_text())['model'] == 'fake'
        journal = next(d.rglob('journal.jsonl'))
        events = [json.loads(line) for line in journal.read_text().splitlines()]
        assert [e['exit_code'] for e in events if e['kind'] == 'tool_result'] == [0, 0]
    finally:
        fake.close()


@pytest.mark.parametrize('mode,charges', [('rejected', [False, True, True]), ('written', [False]),
                                          ('unknown', [False]), ('empty', [])])
def test_retry_only_rejected_before_writes(monkeypatch, project, mode, charges):
    d = session.create(project, interactive=True)
    charged = []
    turn = ScheduledTurn(d, validate(spec(project, retries=2)), lambda retry: not charged.append(retry))
    turn.files = Files(project, True)
    turn.start()
    monkeypatch.setattr(turn, '_sleep', lambda delay: None)

    def rejected(*_):
        if mode == 'unknown':
            raise TimeoutError
        raise providers.HTTPStatusError(429, 'rejected')

    monkeypatch.setattr(turn.provider, 'send', rejected)
    if mode == 'written':
        turn.files.execute('echo ok > output')
    if mode == 'empty':
        turn.observe('retry', layer='empty')
    for _ in range(2):
        with pytest.raises(ModelError):
            turn._send_request(None, 'auto')
    assert charged == charges
    if mode in ('unknown', 'empty'):
        assert turn.failure == 'unknown'


@pytest.mark.parametrize('vcs', ['git', 'hg'])
def test_isolation(project, isolated_home, vcs, monkeypatch):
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
        hook = project / '.git/hooks/post-checkout'
        hook.write_text(f'#!/bin/sh\ntouch "{project}/called"\n')
        hook.chmod(0o755)
    else:
        run('commit', '-m', 'initial', '-u', 'test')
    task = validate(spec(project, workspace='isolated', model='chosen'))
    d = conversation(check_project(task), task)
    assert json.loads((d / 'config.json').read_text())['model'] == 'chosen'
    folder = Path(session.info(d)['cwd'])
    assert folder.is_relative_to(isolated_home / 'worktrees')
    assert (folder / 'original').read_text() == 'input' and not (project / 'called').exists()
    (folder / 'original').write_text('changed')
    assert (project / 'original').read_text() == 'input'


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


def test_timeout_cancels_only_owned_turn(project, isolated_home, monkeypatch):
    import threading
    from freehand import schedule_turn
    from freehand.runtime.agent import Cancelled

    store = Store(isolated_home)
    key = store.change('save', {'spec': spec(project)}, check_project)
    store.change('run', store.jobs()[0], check_project)
    rid, = store.dispatch(idle, idle)
    _, config = store.begin(rid)
    config['timeout'] = 0.1
    cancelled = threading.Event()

    def wait(self):
        assert cancelled.wait(3)
        raise Cancelled

    monkeypatch.setattr(ScheduledTurn, 'execute', wait)
    monkeypatch.setattr(ScheduledTurn, 'cancel', lambda self: cancelled.set())
    schedule_turn.run(store, rid, config)
    assert cancelled.is_set() and store.history(key)[0]['status'] == 'timeout'
    assert store.dispatch(idle, idle) == []


def test_actual_budget_denial_and_deletion(project, isolated_home):
    fake = FakeResponses([[call('bash', 1, command='pwd', description='工作目录')], [say('over budget')]])
    try:
        session.save_setting('api_base', fake.url)
        store = Store(isolated_home)
        key = store.change('save', {'spec': spec(project, budget=1)}, check_project)
        store.change('run', store.jobs()[0], check_project)
        rid, = store.dispatch(idle, idle)
        scheduler.main(rid)
        assert len(fake.requests) == 1 and store.history(key)[0]['status'] == 'budget'
        directory = session.sessions_dir() / store.history(key)[0]['session']
        store.change('delete', store.jobs()[0], idle)
        assert not store.history(key) and not store.jobs() and directory.exists()
    finally:
        fake.close()


def test_pause_cancels_only_unstarted_claim(project, isolated_home):
    store = Store(isolated_home)
    key = store.change('save', {'spec': spec(project), 'enabled': True}, check_project)
    store.change('run', store.jobs()[0], idle)
    rid, = store.dispatch(idle, idle)
    store.change('pause', store.jobs()[0], idle)
    assert not store.begin(rid)
    assert store.history(key)[0]['status'] == 'skip'
    store.change('enable', store.jobs()[0], idle)
    store.change('run', store.jobs()[0], idle)
    rid, = store.dispatch(idle, idle)
    assert store.begin(rid)
    store.change('pause', store.jobs()[0], idle)
    assert store.history(key)[0]['status'] == 'running'
    with pytest.raises(ValueError):
        store.change('delete', store.jobs()[0], idle)
    store.finish(rid, 'success')
    assert store.history(key)[0]['status'] == 'success' and not store.jobs()[0]['due']


def test_no_unattended_access_through_instructions(project, tmp_path):
    other = tmp_path / 'other.txt'
    other.write_text('outside')
    link = project / 'AGENTS.md'
    link.symlink_to(other)
    with pytest.raises(ValueError, match='符号链接'):
        check_project(validate(spec(project)))
    link.unlink()
    skill = project / '.agents/skills/report/SKILL.md'
    skill.parent.mkdir(parents=True)
    skill.symlink_to(other)
    with pytest.raises(ValueError, match='符号链接'):
        check_project(validate(spec(project, skill='report')))


def test_long_offline_latest_and_backwards_clock(project, isolated_home):
    now = stamp('2026-04-01')
    store = Store(isolated_home, lambda: now)
    data = spec(project, kind='monthly', day=2, time='08:00', missed='latest')
    key = store.change('save', {'spec': data, 'enabled': True}, check_project)
    now = stamp('2026-07-05')
    assert store.dispatch(idle, idle) == []
    assert store.history(key)[0]['status'] == 'skip'
    now = stamp('2026-07-02')
    assert store.dispatch(idle, idle) == []
    assert len(store.history(key)) == 1 and store.jobs()[0]['due'] == stamp('2026-08-02')


def test_failed_login_registration_is_not_reported_enabled(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'darwin')
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    wake = Wake(tmp_path)
    monkeypatch.setattr(wake, 'launchctl', lambda *args: 1)
    with pytest.raises(ValueError, match='启用失败'):
        wake.change('enable')
    assert not wake.path.exists() and wake.state() == 'absent'


def test_wake_respects_another_session_and_queue_timeout(project, isolated_home):
    now = 100
    sub = project / 'client'
    sub.mkdir()
    d = session.create(sub, interactive=True)
    pump = scheduler.Scheduler()
    store = pump.store
    store.clock = lambda: now
    key = store.change('save', {'spec': spec(project, busy='wait', timeout=20)}, check_project)
    store.change('run', store.jobs()[0], check_project)
    with Agent(d)._session_lock():
        pump.tick()
        assert pump.waiting and not pump.children and store.history(key)[0]['status'] == 'queued'
        now += 21
        pump.tick()
        assert not pump.waiting and store.history(key)[0]['status'] == 'busy'
    assert not store.dispatch(pump.alive, pump.busy)


def test_no_hidden_second_provider_request(project, monkeypatch):
    turn = ScheduledTurn(session.create(project, interactive=True), validate(spec(project)), lambda _: True)
    turn.start()
    monkeypatch.setattr(Agent, 'sending', lambda *_: None)
    turn.sending({}, 'input')
    with pytest.raises(ModelError):
        turn.sending({}, 'input')


def test_readonly_enforced_in_agent(project, isolated_home):
    fake = FakeResponses([[call('bash', 1, command='echo no > file', description='写文件')], [say('拒绝')]])
    try:
        session.save_setting('api_base', fake.url)
        store = Store(isolated_home)
        key = store.change('save', {'spec': spec(project)}, check_project)
        store.change('run', store.jobs()[0], check_project)
        rid, = store.dispatch(idle, idle)
        scheduler.main(rid)
        assert store.history(key)[0]['status'] == 'denied' and not (project / 'file').exists()
        assert 'Denied' in str(fake.requests[1])
        assert store.notices()[0]['status'] == 'denied' and not store.notices()
    finally:
        fake.close()


def test_idle_server_waits_for_queue_but_not_future_schedules(project):
    from freehand.server import Hub

    hub = Hub(project)
    store = hub.scheduler.store
    now = 200
    store.clock = lambda: now
    store.change('save', {'spec': spec(project, busy='wait'), 'enabled': True}, check_project)
    hub.scheduler.tick()
    assert not hub.busy()
    now += 300
    with Agent(session.create(project, interactive=True))._session_lock():
        hub.scheduler.tick()
        assert hub.busy() and hub.idle_for() == 0
        store.change('pause', store.jobs()[0], idle)
        hub.scheduler.tick()
        assert not hub.busy()


def test_lost_start_never_replays_or_claims_late(project, isolated_home):
    now = 100
    store = Store(isolated_home, lambda: now)
    key = store.change('save', {'spec': spec(project)}, check_project)
    store.change('run', store.jobs()[0], idle)
    rid, = store.dispatch(idle, idle)
    now += 100
    restarted = Store(isolated_home, lambda: now)
    assert not restarted.begin(rid) and not restarted.dispatch(idle, idle)
    assert store.history(key)[0]['status'] == 'interrupted' and not store.begin(rid)


def test_runtime_revoked_trust_never_creates_a_session(project, isolated_home):
    store = Store(isolated_home)
    key = store.change('save', {'spec': spec(project)}, check_project)
    store.change('run', store.jobs()[0], idle)
    rid, = store.dispatch(idle, idle)
    session.set_trust(project, False)
    scheduler.main(rid)
    run = store.history(key)[0]
    assert run['status'] == 'failed' and not run['session'] and run['calls'] == 0
