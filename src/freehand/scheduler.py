"""The Web server and an optional login agent pump the same queue. Each turn owns its own process."""
from __future__ import annotations

import contextlib
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

from freehand import schedule_probe, session, workbench
from freehand.runtime import auth, pylaunch
from freehand.schedule_store import Store, overlaps, require
from freehand.schedule_wake import Wake, command


@contextlib.contextmanager
def lease(home, job):
    import fcntl
    with (home / ('schedule-' + job + '.lock')).open('a') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


class Scheduler:
    def __init__(self, hub=None):
        self.hub = hub
        self.store = Store(auth.home())
        self.wake = Wake(self.store.home)
        self.stop = threading.Event()
        self.changed = threading.Event()
        self.children = {}
        self.testing = {}
        self.test_lock = threading.Lock()
        self.waiting = False
        self.thread = None
        self.error = ''

    def start(self):
        self.thread = threading.Thread(target=self.loop, daemon=True, name='freehand-scheduler')
        self.thread.start()

    def close(self):
        self.stop.set()
        self.changed.set()
        if self.thread:
            self.thread.join(timeout=2)

    def loop(self):
        while not self.stop.is_set():
            self.changed.clear()
            try:
                self.tick()
                self.error = ''
            except (OSError, ValueError, sqlite3.Error):
                self.error = '定时调度失败，请检查数据目录、时区与磁盘空间'
            self.changed.wait(3)

    def alive(self, job):
        with lease(self.store.home, job) as acquired:
            return not acquired

    def busy(self, spec):
        sid = spec['session']
        project = Path(spec['project'])
        if self.hub:
            for c in list(self.hub.controllers.values()):
                if (c.busy or c.shell_proc is not None or c.waiting or c.deferred) and (
                        c.dir.name == sid or overlaps(project, Path(c.agent.cfg.get('workdir') or c.cwd))):
                    return True
        # A launch agent has no Hub. Only read metadata for locked sessions, including CLI sessions.
        for folder in session.sessions_dir().glob('*'):
            if folder.is_symlink() or not workbench.locked(folder):
                continue
            cwd = workbench.read_json(folder / 'config.json').get('workdir')
            if folder.name == sid or not isinstance(cwd, str) or not cwd or overlaps(project, Path(cwd)):
                return True
        return False

    def tick(self):
        if not self.store.path.is_file():
            self.waiting = False
            return
        # A worker losing the session lock may have requeued its claim. Recover only expired starts and lost leases.
        for rid, child in list(self.children.items()):
            if child.poll() is not None:
                del self.children[rid]
        for rid in self.store.dispatch(self.alive, self.busy):
            env = pylaunch.child_env()
            env['FREEHAND_HOME'] = str(self.store.home)
            if not getattr(sys, 'frozen', False):
                env['PYTHONPATH'] = os.pathsep.join(filter(None, [str(Path(__file__).resolve().parents[1]),
                                                                  env.get('PYTHONPATH')]))
            try:
                self.children[rid] = subprocess.Popen(command(str(rid)), cwd=self.store.home, env=env,
                                                      stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                                      stderr=subprocess.DEVNULL, start_new_session=True)
            except OSError:
                self.store.finish(rid, 'failed')
        self.waiting = self.store.waiting

    def test(self, sid, root, source):
        test = {'pid': None, 'started': time.time(), 'stop': threading.Event()}
        with self.test_lock:
            require(sid not in self.testing and len(self.testing) < 2, '检测程序正在运行')
            self.testing[sid] = test
        try:
            return schedule_probe.probe(root, source, lambda pid: test.update(pid=pid), test['stop'].is_set)
        finally:
            with self.test_lock:
                del self.testing[sid]

    def api(self, action, data):
        from freehand.schedule_turn import binding, check_project, directory, validate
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
                write = lambda: schedule_probe.save(d, data['source'])
            self.store.change(sid, action, token, spec, write)
            self.changed.set()
        elif action != 'get':
            require(action in ('pause', 'stop', 'run', 'delete') and token, '请选择当前会话的计划')
            if action == 'run':
                plan = self.store.get(sid)
                require(plan and plan['revision'] == token, '计划已变更，请刷新')
                check_project(plan['spec'])
            self.store.change(sid, action, token)
            self.changed.set()
        plan = self.store.get(sid)
        if plan and plan['spec']['kind'] == 'event':
            try:
                plan['source'] = schedule_probe.approved(d, plan['spec']['digest'])
            except (ValueError, OSError):
                plan['changed'] = True
        return {'plan': plan, 'wake': self.wake.state(), 'error': self.error}


def main(action):
    scheduler = Scheduler()
    store = scheduler.store
    if action == 'wake':
        while store.path.is_file():
            scheduler.tick()
            if not scheduler.waiting and not scheduler.children:
                break
            time.sleep(3)
        return 0
    rid = int(action)
    with store.transaction() as db:
        row = db.execute("SELECT sid FROM attempts WHERE id=? AND status='start'", (rid,)).fetchone()
    if row:
        with lease(store.home, row['sid']) as acquired:
            if acquired and (entry := store.begin(rid)):
                from freehand.schedule_turn import run
                run(store, rid, *entry)
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1]))
