import json
import multiprocessing
import os
import shutil
import subprocess
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import threading
from pathlib import Path

import pytest

from fakes import FakeResponses, call, say
from freehand import session
from freehand.runtime.agent import Agent
from freehand.scheduler import conversation
from freehand.server import Hub
from freehand.scheduler.binding import check_project
from freehand.scheduler.decision import decision
from freehand.scheduler.storage import Store


@pytest.fixture
def project(tmp_path, isolated_home):
    root = tmp_path / '测试 项目'
    root.mkdir()
    session.set_trust(root, True)
    return root


@pytest.fixture
def service(project):
    hub = Hub(project)
    yield hub.scheduler
    hub.scheduler.close()
    for c in hub.controllers.values():
        c.closed = True


@pytest.fixture
def pump(project, service):
    service.now = 10000
    service.store.clock = lambda: service.now
    service.d = session.create(project, interactive=True, web=True)
    service.sid = service.d.name
    return service


def save(pump, **values):
    data = {'session': pump.sid, 'prompt': '继续检查', 'kind': 'delay', 'interval': 300,
            'confirm': 'conversation'}
    return pump.api('save', {**data, **values})['plan']


def change(pump, action):
    data = {'session': pump.sid, 'revision': pump.store.get(pump.sid)['revision']}
    return pump.api(action, data)['plan']


def manual(pump):
    change(pump, 'run')
    (rid, _), = pump.store.dispatch()
    return rid


def wake(service):
    change(service, 'run')
    service.tick()
    c = service.hub.controller(service.sid)
    c.worker.join(10)
    assert not c.busy


def result(action='wake', reason='等待审核', **options):
    raw = json.dumps(dict(action=action, reason=reason, **options), ensure_ascii=False)
    return f'检查完成。\n<schedule>{raw}</schedule>'


@pytest.mark.parametrize('reply,expected', [
    (result(after_minutes=5), ('delay', 400)), (result(at='1970-01-01T08:15:00+08:00'), ('wake', 900)),
    (result('wait_event'), ('invalid', None)), (result('pause'), ('pause', None)),
    (result('complete'), ('complete', None)), (result(after_minutes=0), ('invalid', None)),
    (result(at='2026-08-10T09:00'), ('invalid', None)), (result(after_minutes=True), ('invalid', None)),
    (result(after_minutes=600000), ('invalid', None)), (result('complete', source='no'), ('invalid', None)),
    (result('pause') + result('complete'), ('invalid', None)), ('no plan', ('invalid', None)),
    (result('complete') + 'more', ('invalid', None)), (result('enable'), ('invalid', None)),
])
def test_decisions(reply, expected):
    assert decision(reply, 100)[:2] == expected


def test_schedule_accepts_home_alias_but_not_redirected_sessions(pump, isolated_home, tmp_path, monkeypatch):
    alias = tmp_path / 'alias'
    try:
        alias.symlink_to(isolated_home, target_is_directory=True)
    except OSError:
        pytest.skip('symlinks unavailable')
    monkeypatch.setenv('FREEHAND_HOME', str(alias))
    assert save(pump)['spec']['session'] == pump.sid
    original = pump.d.rename(tmp_path / 'elsewhere')
    pump.d.symlink_to(original, target_is_directory=True)
    with pytest.raises(ValueError, match='会话不存在'):
        pump.api('get', {'session': pump.sid})


def test_summary_reads_committed_plan_without_claiming_writer(pump):
    store, sid = pump.store, pump.sid
    assert store.summary(sid) is None and not store.path.exists()
    plan = save(pump)
    with store._edit(sid) as writer:
        writer['state'] = 'paused'
        assert store.summary(sid) == {'state': 'waiting', 'trigger': 'delay', 'due': plan['due'], 'active': None}
        store._write(sid, writer)
    assert store.summary(sid)['state'] == 'paused'
    change(pump, 'run')
    assert store.summary(sid)['active'] == 'queued'


def test_only_existing_conversation_and_matching_revision(pump, project):
    assert not pump.store.get(pump.sid)
    for spec in [{'session': None}, {'session': '../other'}, {'session': 'missing'}, {'confirm': False},
                 {'confirm': True}, {'kind': 'event'}, {'kind': 'cron'}, {'kind': 'once', 'at': pump.now},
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


def dispatch_from_service(home, now):
    return Store(home, lambda: now).dispatch()


def test_concurrent_services_consume_one_deadline_and_recover_interrupted_turn(pump, isolated_home):
    save(pump)
    pump.now += 300 * 5000
    with ProcessPoolExecutor(2, mp_context=multiprocessing.get_context('spawn')) as pool:
        claims = list(pool.map(dispatch_from_service, [isolated_home] * 4, [pump.now] * 4))
    assert [rid for batch in claims for rid, _ in batch] == [(pump.sid, pump.store.get(pump.sid)['revision'])]
    assert not pump.store.dispatch()
    with Agent(pump.d)._session_lock():
        pump.store.recover()
        assert pump.store.get(pump.sid)['runs'][0]['status'] == 'running'
    pump.store.recover()
    job = pump.store.get(pump.sid)
    assert job['runs'][0]['status'] == 'interrupted' and job['state'] == 'paused' and not job['due']
    assert len(pump.store.notices()) == 1 and not pump.store.notices()
    assert not list(isolated_home.glob('scheduler*.lock'))


def test_failed_result_write_pauses_only_that_plan_until_user_action(pump, project, monkeypatch):
    store = pump.store
    save(pump, auto=True)
    other = session.create(project, interactive=True).name
    save(pump, session=other)
    rid = manual(pump)
    with monkeypatch.context() as patch:
        def fail_write(*args):
            raise OSError('write failed')
        patch.setattr(store, '_write', fail_write)
        store.finish(rid, 'success', result(after_minutes=1))
    plan = store.get(pump.sid)
    assert plan['state'] == 'paused' and not plan['due'] and not plan['reason']
    assert plan['runs'][0]['status'] == 'unsaved' and plan['runs'][0]['finished'] == pump.now
    assert store.summary(pump.sid)['state'] == 'paused' and not store.summary(pump.sid)['active']
    assert store.markers() == {other: pump.now + 300}
    pump.now += 60
    assert not store.dispatch() and not store.notices()
    assert not store.dispatch()
    saved = save(pump, revision=plan['revision'])
    assert saved['state'] == 'waiting' and saved['due'] == pump.now + 300
    assert saved['runs'][0]['status'] == 'unsaved' and not store.unsaved


def test_no_double_start_or_follow_up_after_pause(pump):
    store = pump.store
    save(pump, auto=True)
    change(pump, 'run')
    change(pump, 'pause')
    assert not store.dispatch()
    rid = manual(pump)
    change(pump, 'pause')
    assert store.stopped(rid)
    with pytest.raises(ValueError):
        change(pump, 'delete')
    store.finish(rid, 'success', result(after_minutes=10))
    assert not store.get(pump.sid)['due'] and store.get(pump.sid)['state'] == 'paused'


def test_distinct_conversations_are_not_blocked_by_project_or_concurrency_limits(pump, project):
    for _ in range(3):
        save(pump, session=session.create(project, interactive=True).name)
    pump.now += 300
    with Agent(pump.d)._session_lock():
        assert len(pump.store.dispatch()) == 3


@pytest.mark.parametrize('kind,skip', [('once', True), ('delay', True), ('once', False), ('delay', False)])
def test_busy_policy_no_message_or_interrupt(pump, kind, skip):
    save(pump, kind=kind, at=pump.now+300, skip=skip)
    pump.now += 300
    c = pump.hub.controller(pump.sid)
    c.busy = True
    try:
        pump.tick()
        plan = pump.store.get(pump.sid)
        assert plan['runs'][0]['status'] == ('busy' if skip else 'queued')
        assert plan['due'] == (pump.now + 300 if skip and kind == 'delay' else None)
        assert c.busy and not c.waiting and not (pump.d / 'messages.json').exists()
    finally:
        c.busy = False
    assert bool(pump.store.dispatch()) == (not skip)


def test_pause_while_waiting_releases_idle_service(pump):
    save(pump, skip=False)
    c = pump.hub.controller(pump.sid)
    c.busy = True
    pump.now += 301
    pump.tick()
    c.busy = False
    assert pump.hub.busy()
    change(pump, 'pause')
    pump.tick()
    assert not pump.hub.busy() and not c.worker


def test_wait_timeout_releases_idle_server(pump):
    save(pump, skip=False)
    pump.now += 300
    with Agent(pump.d)._session_lock():
        pump.tick()
        assert pump.hub.busy() and pump.hub.idle_for() == 0
        pump.now += 601
        pump.tick()
        assert not pump.hub.busy() and pump.store.get(pump.sid)['runs'][0]['status'] == 'busy'


@pytest.mark.parametrize('kind', ['delay', 'once'])
def test_due_plan_sends_in_original_folder_despite_busy_peer(service, project, request, kind):
    fake = FakeResponses([[say('完成')]])
    request.addfinalizer(fake.close)
    session.save_setting('api_base', fake.url)
    service.sid = session.create(project, interactive=True).name
    c = service.hub.controller(service.sid)
    idle = threading.Event()
    c.listeners.append(lambda e: idle.set() if e['type'] == 'idle' else None)
    now = service.store.now()
    service.store.clock = lambda: now
    save(service, kind=kind, interval=60, at=now + 60)
    now += 60
    with Agent(session.create(project, interactive=True))._session_lock():
        service.start()
        assert idle.wait(10)
    assert c.cwd == project and len(fake.requests) == 1
    assert service.store.get(service.sid)['state'] == 'complete'


def test_same_controller_and_model_owned_next_wake(service, project):
    fake = FakeResponses([[say(result(after_minutes=10))], [say(result('complete'))]])

    try:
        session.save_setting('api_base', fake.url)
        d = session.create(project, interactive=True, overrides={'model': 'chosen'})
        service.sid = d.name
        save(service, auto=True, agreement='用户确认的约定')
        c = service.hub.controller(d.name)
        trace, config = c.agent.trace, c.agent.cfg
        events = []
        c.listeners.append(events.append)
        wake(service)
        assert c.agent.trace is trace and c.agent.cfg is config and not c.closed
        assert c.listeners == [events.append]
        assert any(e['type'] == 'turn_end' for e in events)
        first = service.store.get(d.name)
        assert first['runs'][0]['status'] == 'wake' and first['reason'] == '等待审核'
        assert first['due'] == first['runs'][0]['finished'] + 600
        assert 'one scheduling decision' in str(fake.requests[0]) and fake.requests[0]['model'] == 'chosen'
        assert '用户确认的约定' not in str(fake.requests[0])
        wake(service)
        last = service.store.get(d.name)
        assert last['runs'][0]['status'] == 'complete'
        assert last['state'] == 'complete' and not last['due']
        assert len(json.loads((d / 'messages.json').read_text(encoding='utf-8'))) == 2
        assert len(session.all_sessions()) == 1 and '等待审核' in str(fake.requests[1])
    finally:
        fake.close()


@pytest.mark.parametrize('read_only', [False, True])
def test_permissions_come_from_the_bound_conversation(service, project, read_only, monkeypatch):
    from freehand import hooks
    fake = FakeResponses([[call('bash', 1, command='echo ok > .note', description='写文件')],
                          [say(result(after_minutes=10))]])
    events = []
    monkeypatch.setattr(hooks, 'run_event', lambda event, *args, **kw: events.append(event))
    try:
        session.save_setting('api_base', fake.url)
        service.sid = session.create(project, interactive=True, overrides={'read_only': read_only}).name
        save(service, auto=False)
        wake(service)
        assert '<schedule>' not in str(fake.requests[0])
        plan = service.store.get(service.sid)
        assert plan['runs'][0]['status'] == 'success' and not plan['due']
        assert (project / '.note').exists() == (not read_only)
        assert ('pre_bash' in events) == (not read_only) and 'post_turn' in events
        assert service.store.notices()[0]['status'] == 'success'
    finally:
        fake.close()


def test_runtime_rechecks_trust_and_paths(pump, project):
    spec = save(pump)['spec']
    with pytest.raises(ValueError):
        check_project(dict(spec, identity=[0, 0]), pump.d)
    change(pump, 'run')
    session.set_trust(project, False)
    pump.tick()
    run = pump.store.get(pump.sid)['runs'][0]
    assert run['status'] == 'failed' and not pump.hub.controllers


def test_archive_cancels_plan(pump):
    hub = pump.hub
    save(pump)
    hub.flag(pump.sid, 'archived', True)
    assert pump.store.get(pump.sid)['state'] == 'paused'
    with pytest.raises(ValueError):
        change(pump, 'run')
    hub.flag(pump.sid, 'archived', False)
    assert not pump.store.get(pump.sid)['due']


@pytest.mark.parametrize('vcs', ['git', 'hg'])
def test_inherit_existing_worktree(service, project, isolated_home, vcs, monkeypatch, request):
    from freehand import gitflow, hgshares
    if not shutil.which(vcs):
        pytest.skip(f'{vcs} not available')
    monkeypatch.setenv('HGRCPATH', os.devnull)
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', os.devnull)

    def run(*args):
        subprocess.run([vcs, *args], cwd=project, check=True, capture_output=True)

    fake = FakeResponses([[call('bash', 1, command='echo changed > original', description='修改工作树文件')],
                          [say('完成')]])
    request.addfinalizer(fake.close)
    session.save_setting('api_base', fake.url)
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
    service.sid = d.name
    spec = save(service)['spec']
    root = check_project(spec, d)
    assert root == Path(session.info(d)['cwd']) and root.is_relative_to(isolated_home / 'worktrees')
    wake(service)
    assert service.store.get(d.name)['runs'][0]['status'] == 'success'
    assert (root / 'original').read_text().strip() == 'changed'
    assert (project / 'original').read_text() == 'input'


def test_manual_follow_up_cannot_override_scheduled_decision(service, project):
    entered, release = threading.Event(), threading.Event()

    def hold(_):
        entered.set()
        assert release.wait(10)
        return [say(result(after_minutes=5))]

    fake = FakeResponses([hold, [say(result('complete'))]])
    try:
        session.save_setting('api_base', fake.url)
        service.sid = session.create(project, interactive=True).name
        c = service.hub.controller(service.sid)
        save(service, auto=True)
        change(service, 'run')
        service.tick()
        assert entered.wait(5) and c.busy
        assert c.send('手动跟进', mode='queue') == 'queued'
        release.set()
        c.worker.join(10)
        plan = service.store.get(service.sid)
        assert not c.busy and not c.listeners and len(fake.requests) == 2
        assert plan['runs'][0]['status'] == 'wake' and plan['due'] == plan['runs'][0]['finished'] + 300
    finally:
        release.set()
        fake.close()


@pytest.mark.parametrize('manual_run', [False, True])
@pytest.mark.parametrize('skip', [False, True])
@pytest.mark.parametrize('mode', ['queue', 'steer'])
def test_stop_wake_returns_follow_up_without_replaying(service, project, manual_run, skip, mode, request):
    entered, release = threading.Event(), threading.Event()

    def hold(_):
        entered.set()
        assert release.wait(10)
        return [say('late')]

    fake = FakeResponses([hold])
    request.addfinalizer(fake.close)
    session.save_setting('api_base', fake.url)
    service.sid = session.create(project, interactive=True).name
    c = service.hub.controller(service.sid)
    events = []
    c.listeners.append(events.append)
    plan = save(service, skip=skip, auto=False)
    if manual_run:
        change(service, 'run')
    else:
        service.store.clock = lambda: plan['due']
    service.tick()
    try:
        assert entered.wait(5)
        assert c.send('follow-up', mode=mode) == 'queued'
        c.interrupt()
    finally:
        release.set()
    c.worker.join(10)
    service.tick()
    c.worker.join(10)
    end, = [e for e in events if e['type'] == 'turn_end']
    assert end['status'] == 'interrupted' and end['give_back'] == ['follow-up']
    assert len(fake.requests) == 1 and [m['text'] for m in c.asked()] == ['继续检查']
    saved = service.store.get(service.sid)
    assert saved['state'] == 'paused' and saved['due'] is None
    assert [run['status'] for run in saved['runs']] == ['interrupted']


def test_keep_ai_interval_when_busy_then_stop_on_invalid(pump):
    save(pump, kind='once', at=pump.now + 60, auto=True)
    rid = manual(pump)
    pump.store.finish(rid, 'success', result(after_minutes=15))
    pump.now += 900
    with Agent(pump.d)._session_lock():
        pump.tick()
    assert pump.store.get(pump.sid)['due'] == pump.now + 900
    pump.now += 900
    (rid, _), = pump.store.dispatch()
    pump.store.finish(rid, 'success', 'missing decision')
    plan = pump.store.get(pump.sid)
    assert not plan['due'] and plan['state'] == 'paused' and plan['runs'][0]['status'] == 'invalid'


def test_delete_session_revokes_unstarted_claim(pump):
    hub = pump.hub
    save(pump)
    change(pump, 'run')
    hub.remove(pump.sid)
    assert not pump.d.exists() and not pump.store.dispatch()
    assert pump.store.get(pump.sid)['state'] == 'paused'
    with pytest.raises(ValueError):
        change(pump, 'run')


@pytest.mark.parametrize('stage', ['waiting', 'queued'])
@pytest.mark.parametrize('field,value', [('execution', None), ('execution', 'other'), ('kind', 'event')])
def test_unsupported_plan_is_not_editable_or_dispatchable(pump, stage, field, value):
    plan = save(pump)
    if stage == 'queued':
        plan = change(pump, 'run')
    store = pump.store
    path = store.path / f'{pump.sid}.json'
    data = json.loads(path.read_text(encoding='utf-8'))
    if value is None:
        del data['spec'][field]
    else:
        data['spec'][field] = value
    raw = json.dumps(data).encode()
    path.write_bytes(raw)
    pump.now += 300
    assert store.next_due() is None and not store.markers() and not store.dispatch()
    with pytest.raises(ValueError, match='无法读取定时任务'):
        store.summary(pump.sid)
    for action in ('get', 'run', 'delete'):
        with pytest.raises(ValueError, match='无法读取定时任务'):
            pump.api(action, {'session': pump.sid, 'revision': plan['revision']})
    with pytest.raises(ValueError, match='无法读取定时任务'):
        save(pump, revision=plan['revision'])
    assert path.read_bytes() == raw and not (pump.d / 'messages.json').exists()


def test_only_time_triggers_and_no_background_or_check_commands(pump):
    plan = save(pump)
    for action in ('wake', 'test', 'testing', 'stop_test', 'stop'):
        with pytest.raises(ValueError):
            pump.api(action, {'session': pump.sid, 'revision': plan['revision'], 'confirm': True})
    assert pump.store.get(pump.sid) == plan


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
    c = pump.hub.controller(pump.sid)
    save(pump, skip=False)
    change(pump, 'run')
    monkeypatch.setattr(c, 'locked_elsewhere', lambda: True)
    pump.tick()
    attempt = pump.store.get(pump.sid)['runs'][0]
    assert attempt['status'] == 'queued' and not c.listeners
    assert not (pump.d / 'messages.json').exists()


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
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', os.devnull)
    for cmd in (['init', '-b', 'main'], ['-c', 'user.name=test', '-c', 'user.email=test@example.com',
                                      'commit', '--allow-empty', '-m', 'test']):
        subprocess.run(['git', *cmd], cwd=project, check=True, capture_output=True)
    session.set_trust(project, True)
    other = gitflow.new_worktree(project, 'other')
    hub = pump.hub
    c = hub.controller(pump.sid)
    save(pump)
    for dest, branch in ((other, 'other'), (project, 'main')):
        hub.workbench.post('switch-worktree', {'session': pump.sid, 'from': str(c.cwd),
                                               'path': str(dest), 'branch': branch})
        assert c.cwd == dest
        plan = pump.store.get(pump.sid)
        assert plan['state'] == 'paused' and not plan['due']


@pytest.mark.parametrize('template', ['{}', '```json\n{}\n```', '结论：\n```\n{}\n```'])
def test_final_wake_uses_json_not_reason_syntax(template):
    reply = template.format(result(after_minutes=1, reason='覆盖率 < 90% > 80%', note='复查').split('。\n')[1])
    assert decision(reply, 10) == ('delay', 70, '覆盖率 < 90% > 80%')
    assert decision('<schedule>```json\n{"action":"pause"}\n```</schedule>', 10) == ('pause', None, '')
    for invalid in [result(after_minutes=2, at='2027-01-01T00:00Z'), result('wake', access='write'),
                    '<schedule>{"action":"pause","action":"complete"}</schedule>', result(reason='\ud800')]:
        assert decision(invalid, 10)[0] == 'invalid'


@pytest.mark.parametrize('skip', [True, False])
def test_manual_busy_keeps_ai_deadline_and_reason_across_restart(pump, skip):
    save(pump, auto=True, skip=skip)
    store = pump.store
    rid = manual(pump)
    store.finish(rid, 'success', result(after_minutes=30))
    before = store.get(pump.sid)
    change(pump, 'run')
    restarted = Store(store.home, store.clock)
    (rid, _), = restarted.dispatch()
    restarted.finish(rid, 'busy')
    if not skip:
        pump.now += 601
        assert not restarted.dispatch()
    after = restarted.get(pump.sid)
    assert after['runs'][0]['status'] == 'busy'
    assert all(before[k] == after[k] for k in ('due', 'trigger', 'reason', 'state'))
    pump.now = before['due']
    assert len(restarted.dispatch()) == 1


def test_deadline_during_manual_attempt_cannot_duplicate(pump):
    save(pump)
    rid = manual(pump)
    pump.now += 301
    assert pump.store.dispatch() == []
    pump.store.finish(rid, 'failed')
    assert not pump.store.get(pump.sid)['due']


def test_read_queries_do_not_contend_for_write_lock(pump):
    plan = save(pump)
    store = pump.store
    with store._edit(pump.sid):
        assert store.next_due() == plan['due']
        assert store.get(pump.sid)['spec'] == plan['spec']
        assert store.markers() == {pump.sid: plan['due']}
        assert store.stopped((pump.sid, 'missing')) and not store.notices()


def test_corrected_command_failure_accepts_next_decision(service, project):
    fake = FakeResponses([[call('bash', 1, command='cat missing', description='检查')],
                          [call('bash', 2, command='cat input', description='更正')], [say(result(after_minutes=1))]])
    try:
        (project / 'input').write_text('recovered')
        session.save_setting('api_base', fake.url)
        service.sid = session.create(project, interactive=True).name
        save(service, auto=True)
        wake(service)
        plan = service.store.get(service.sid)
        assert len(fake.requests) == 3
        journal = service.store.home / 'sessions' / service.sid / 'log/journal.jsonl'
        rows = [json.loads(line) for line in journal.read_text(encoding='utf-8').splitlines()]
        assert [r['exit_code'] for r in rows if r['kind'] == 'tool_result'] == [1, 0]
        assert plan['runs'][0]['status'] == 'wake' and plan['due'] == plan['runs'][0]['finished'] + 60
    finally:
        fake.close()


def test_json_files_are_independent_and_leave_old_database_untouched(pump, isolated_home, project):
    store = pump.store
    folder = isolated_home / 'scheduler'
    db = isolated_home / 'scheduler.sqlite'
    other = session.create(project, interactive=True).name
    assert not store.get(other) and not store.markers() and not folder.exists()
    save(pump)
    path = folder / f'{pump.sid}.json'
    assert not db.exists() and list(folder.glob('*.json')) == [path]
    snapshot = path.read_bytes()
    assert json.loads(snapshot)['spec']['prompt'] == '继续检查'
    save(pump, session=other, interval=90)
    assert path.read_bytes() == snapshot and store.next_due() == pump.now + 90
    db.write_bytes(b'old data')
    assert not pump.api('get', {'session': other})['error']
    assert change(pump, 'delete') is None
    assert not path.exists() and db.read_bytes() == b'old data'
    assert Store(isolated_home).get(other)['spec']['interval'] == 90


def test_bounded_json_history_does_not_truncate_notices(pump):
    store = pump.store
    save(pump)
    ids = []
    for _ in range(18):
        rid = manual(pump)
        ids.append(rid[1])
        store.finish(rid, 'success')
    restarted = Store(store.home, store.clock)
    raw = json.loads((store.path / f'{pump.sid}.json').read_text(encoding='utf-8'))
    assert [r['id'] for r in raw['runs']] == ids[::-1][:15]
    assert len(raw['pending']) == 18 and 'pending' not in restarted.get(pump.sid)
    with ThreadPoolExecutor(4) as pool:
        batches = list(pool.map(lambda _: Store(store.home).notices(), range(4)))
    assert max(map(len, batches)) == 10 and not restarted.notices()
    assert sorted(n['id'] for batch in batches for n in batch) == sorted(ids)


def test_broken_or_renamed_plan_cannot_wake_or_block_others(pump, project):
    store = pump.store
    other = session.create(project, interactive=True).name
    save(pump)
    save(pump, session=other)
    path = store.path / f'{pump.sid}.json'
    bad = json.loads(path.read_text(encoding='utf-8'))
    bad['due'] = None
    path.write_text(json.dumps(bad))
    assert store.next_due() == pump.now + 300
    bad['due'] = pump.now
    del bad['spec']['skip']
    path.write_text(json.dumps(bad))
    assert not store.dispatch()
    path.write_text('{')
    shutil.copy(store.path / f'{other}.json', store.path / 'copied.json')
    with pytest.raises(ValueError, match='无法读取'):
        save(pump)
    with pytest.raises(ValueError, match='无法读取'):
        store.summary('copied')
    assert path.read_text() == '{' and store.markers() == {other: pump.now + 300}
    pump.now += 300
    (rid, spec), = store.dispatch()
    assert rid[0] == spec['session'] == other


def test_prior_callback_cannot_finish_recreated_plan(pump):
    store = pump.store
    save(pump)
    old = manual(pump)
    store.finish(old, 'success')
    change(pump, 'delete')
    save(pump)
    current = manual(pump)
    store.finish(old, 'failed')
    assert store.stopped(old) and not store.stopped(current)
    assert store.get(pump.sid)['runs'][0]['status'] == 'running'


def test_one_failed_file_write_does_not_discard_other_claims_or_notices(pump, project, monkeypatch):
    store = pump.store
    other = session.create(project, interactive=True).name
    save(pump)
    save(pump, session=other, interval=301)
    pump.now += 301
    original = store._write

    def fail_one(sid, plan):
        if sid == other:
            raise OSError('write failed')
        original(sid, plan)

    with monkeypatch.context() as patch:
        patch.setattr(store, '_write', fail_one)
        (rid, _), = store.dispatch()
        assert rid[0] == pump.sid and '未能启动' in pump.api('get', {'session': other})['error']
        store.finish(rid, 'success')
    (rid, _), = store.dispatch()
    assert rid[0] == other and not pump.api('get', {'session': other})['error']
    store.finish(rid, 'success')
    with monkeypatch.context() as patch:
        patch.setattr(store, '_write', fail_one)
        assert [n['sid'] for n in store.notices()] == [pump.sid]
    assert [n['sid'] for n in store.notices()] == [other]
