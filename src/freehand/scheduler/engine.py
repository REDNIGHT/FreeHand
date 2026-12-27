"""One local service dispatches scheduled turns per data directory."""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path

from freehand import session, workbench
from freehand.runtime import auth, osutil, pylaunch

from .api import handle
from .storage import Store, overlaps


class Scheduler:
    def __init__(self, hub=None):
        self.hub = hub
        self.store = Store(auth.home())
        self.stop = threading.Event()
        self.changed = threading.Event()
        self.children = {}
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
            if not self.store.path.is_file():
                self.changed.wait(30)
                continue
            try:
                with (self.store.home / 'scheduler.lock').open('a') as lock:
                    osutil.lock(lock, blocking=False)
                    # Workers can outlive their server. Wait for them without inheriting OS-specific descriptors.
                    with (self.store.home / 'scheduler-workers.lock').open('a') as workers:
                        osutil.lock(workers, blocking=False)
                        self.store.recover()
                    return self.serve()
            except BlockingIOError:
                pass
            except (OSError, ValueError, sqlite3.Error):
                self.error = '无法接管定时任务，请检查数据目录和调度数据库'
            self.changed.wait(3)

    def serve(self):
        while not self.stop.is_set():
            self.changed.clear()
            delay = 3
            try:
                due = self.store.next_due()
                if self.active or (due is not None and due <= self.store.now()):
                    self.tick()
                else:
                    # Local edits signal changed; the cap covers edits from another process and clock jumps.
                    delay = min(30, max(1, due - self.store.now())) if due is not None else 30
                self.error = ''
            except (OSError, ValueError, sqlite3.Error):
                self.error = '定时调度失败，请检查数据目录、时区与磁盘空间'
            self.changed.wait(delay)

    def busy(self, spec):
        sid = spec['session']
        project = Path(spec['project'])
        if self.hub:
            for c in list(self.hub.controllers.values()):
                if (c.busy or c.shell_proc is not None or c.waiting or c.deferred) and (
                        c.dir.name == sid or overlaps(project, c.cwd)):
                    return True
        # Other service instances and CLI sessions are not in this Hub.
        for folder in session.sessions_dir().glob('*'):
            if folder.is_symlink() or not workbench.locked(folder):
                continue
            cwd = workbench.read_json(folder / 'config.json').get('workdir')
            if folder.name == sid or not isinstance(cwd, str) or not cwd or overlaps(project, Path(cwd)):
                return True
        return False

    def tick(self):
        self.children = {rid: p for rid, p in self.children.items() if p.poll() is None}
        for rid in self.store.dispatch(self.busy, self.children):
            env = pylaunch.child_env()
            env['FREEHAND_HOME'] = str(self.store.home)
            if getattr(sys, 'frozen', False):
                command = [sys.executable, '_schedule', str(rid)]
            else:
                command = pylaunch.module_command('freehand.scheduler', str(rid))
                env['PYTHONPATH'] = os.pathsep.join(filter(None, [str(Path(__file__).resolve().parents[2]),
                                                                  env.get('PYTHONPATH')]))
            try:
                self.children[rid] = osutil.popen(
                    command, cwd=self.store.home, env=env,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                self.store.finish(rid, 'failed')

    @property
    def active(self):
        return self.store.waiting or bool(self.children)

    def revoke(self, sid):
        self.store.revoke(sid)

    def api(self, action, data):
        return handle(self, action, data)


def main(action):
    if not str(action).isdecimal():
        return 2
    store = Store(auth.home())
    rid = int(action)
    with (store.home / 'scheduler-workers.lock').open('a') as workers:
        osutil.lock(workers, exclusive=False)
        if spec := store.begin(rid):
            from .worker import run
            run(store, rid, spec)
    return 0
