"""One dispatcher per data directory. Web stays available; a login wake only drains pending work."""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path

from freehand import session, workbench
from freehand.runtime import auth, pylaunch

from .api import Endpoint
from .launchd import command
from .storage import Store, overlaps


class Scheduler:
    def __init__(self, hub=None):
        self.hub = hub
        self.store = Store(auth.home())
        self.stop = threading.Event()
        self.changed = threading.Event()
        self.children = {}
        self.endpoint = Endpoint(self)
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

    def loop(self, *, wake=False):
        import fcntl
        while not self.stop.is_set():
            self.changed.clear()
            if not self.store.path.is_file():
                if wake:
                    return
                self.changed.wait(30)
                continue
            try:
                with (self.store.home / 'scheduler.lock').open('a') as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return self.serve(lock.fileno(), wake)
            except BlockingIOError:
                if wake:
                    return
            except OSError:
                if wake:
                    raise
                self.error = '无法打开调度锁，请检查数据目录'
            self.changed.wait(3)

    def serve(self, fd, wake):
        while not self.stop.is_set():
            self.changed.clear()
            delay = 3
            try:
                due = self.store.next_due()
                if self.active or (due is not None and due <= self.store.now()):
                    self.tick(fd)
                else:
                    # Local edits signal changed; the cap covers edits from another process and clock jumps.
                    delay = min(30, max(1, due - self.store.now())) if due is not None else 30
                self.error = ''
            except (OSError, ValueError, sqlite3.Error):
                if wake:
                    raise
                self.error = '定时调度失败，请检查数据目录、时区与磁盘空间'
            if wake and not self.active:
                return
            self.changed.wait(delay)

    def busy(self, spec):
        sid = spec['session']
        project = Path(spec['project'])
        writing = spec['access'] == 'write'
        if self.hub:
            for c in list(self.hub.controllers.values()):
                if (c.busy or c.shell_proc is not None or c.waiting or c.deferred) and (
                        c.dir.name == sid or writing and overlaps(project, c.cwd)):
                    return True
        # A launch agent has no Hub. Only read metadata for locked sessions, including CLI sessions.
        if not writing:
            return workbench.locked(session.sessions_dir() / sid)
        for folder in session.sessions_dir().glob('*'):
            if folder.is_symlink() or not workbench.locked(folder):
                continue
            cwd = workbench.read_json(folder / 'config.json').get('workdir')
            if folder.name == sid or not isinstance(cwd, str) or not cwd or overlaps(project, Path(cwd)):
                return True
        return False

    def tick(self, fd):
        self.children = {rid: p for rid, p in self.children.items() if p.poll() is None}
        for rid in self.store.dispatch(self.busy, self.children):
            env = pylaunch.child_env()
            env['FREEHAND_HOME'] = str(self.store.home)
            if not getattr(sys, 'frozen', False):
                env['PYTHONPATH'] = os.pathsep.join(filter(None, [str(Path(__file__).resolve().parents[2]),
                                                                  env.get('PYTHONPATH')]))
            try:
                # On dispatcher exit, the same flock survives until its last worker exits. No per-session leases.
                self.children[rid] = subprocess.Popen(
                    command(str(rid)), cwd=self.store.home, env=env, pass_fds=(fd,), start_new_session=True,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                self.store.finish(rid, 'failed')

    @property
    def active(self):
        return self.store.waiting or bool(self.children)

    def revoke(self, sid):
        self.store.revoke(sid)

    def api(self, action, data):
        return self.endpoint.handle(action, data)


def main(action):
    if action == 'files':
        from .commands import execute
        return execute()
    if action == 'wake':
        Scheduler().loop(wake=True)
    else:
        store = Store(auth.home())
        rid = int(action)
        if entry := store.begin(rid):
            from .worker import run
            run(store, rid, *entry)
    return 0
