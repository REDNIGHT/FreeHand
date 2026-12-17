"""Web requests and short-lived probe previews; no dispatch or model calls."""
import threading
import time
from pathlib import Path

from . import probe
from .binding import binding, check_project, directory, validate
from .launchd import Wake
from .storage import require


class Endpoint:
    def __init__(self, engine):
        self.engine = engine
        self.store = engine.store
        self.wake = Wake(self.store.home)
        self.testing = {}
        self.test_lock = threading.Lock()

    def test(self, sid, root, source):
        test = {'pid': None, 'started': time.time(), 'stop': threading.Event()}
        with self.test_lock:
            require(sid not in self.testing and len(self.testing) < 2, '检测程序正在运行')
            self.testing[sid] = test
        try:
            return probe.probe(root, source, lambda pid: test.update(pid=pid), test['stop'].is_set)
        finally:
            with self.test_lock:
                del self.testing[sid]

    def handle(self, action, data):
        if action == 'notices':
            return {'notices': self.store.notices(), 'markers': self.store.markers()}
        sid, token = data.get('session'), data.get('revision')
        d = directory(sid)
        if action == 'wake':
            require(data.get('confirm') is True, '请确认修改登录启动项')
            self.wake.change(data.get('mode'))
        elif action == 'test':
            require(data.get('confirm') is True, '请确认测试脚本')
            return {'result': self.test(sid, Path(binding(sid)['project']), data.get('source'))}
        elif action in ('testing', 'stop_test'):
            with self.test_lock:
                test = self.testing.get(sid)
                if test and action == 'stop_test':
                    test['stop'].set()
                return {'pid': test['pid'], 'started': test['started']} if test else {}
        elif action == 'save':
            spec = validate(sid, data)
            write = None
            if spec['kind'] == 'event':
                write = lambda: probe.save(d, data['source'])
            self.store.change(sid, action, token, spec, write)
            self.engine.changed.set()
        elif action != 'get':
            require(action in ('pause', 'stop', 'run', 'delete') and token, '请选择当前会话的计划')
            if action == 'run':
                plan = self.store.get(sid)
                require(plan and plan['revision'] == token, '计划已变更，请刷新')
                check_project(plan['spec'])
            self.store.change(sid, action, token)
            self.engine.changed.set()
        plan = self.store.get(sid)
        if plan and plan['spec']['kind'] == 'event':
            try:
                plan['source'] = probe.approved(d, plan['spec']['digest'])
            except (ValueError, OSError):
                plan['changed'] = True
        return {'plan': plan, 'wake': self.wake.state(), 'error': self.engine.error}
