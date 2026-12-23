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

from freehand import session, workbench
from freehand.runtime import auth, pylaunch

from .api import Endpoint
from .launchd import command
from .storage import Store, overlaps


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
        self.stop = threading.Event()
        self.changed = threading.Event()
        self.children = {}
        self.endpoint = Endpoint(self)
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
            delay = 3
            try:
                due = self.store.next_due()
                if self.children or self.waiting or (due is not None and due <= self.store.now()):
                    self.tick()
                else:
                    # Local edits signal changed; the cap covers edits from another process and clock jumps.
                    delay = min(30, max(1, due - self.store.now())) if due is not None else 30
                self.error = ''
            except (OSError, ValueError, sqlite3.Error):
                self.error = '定时调度失败，请检查数据目录、时区与磁盘空间'
            self.changed.wait(delay)

    def alive(self, job):
        with lease(self.store.home, job) as acquired:
            return not acquired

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
                env['PYTHONPATH'] = os.pathsep.join(filter(None, [str(Path(__file__).resolve().parents[2]),
                                                                  env.get('PYTHONPATH')]))
            try:
                self.children[rid] = subprocess.Popen(command(str(rid)), cwd=self.store.home, env=env,
                                                      stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                                      stderr=subprocess.DEVNULL, start_new_session=True)
            except OSError:
                self.store.finish(rid, 'failed')
        self.waiting = self.store.waiting

    @property
    def active(self):
        return self.waiting or bool(self.children)

    def revoke(self, sid):
        self.store.revoke(sid)

    def api(self, action, data):
        return self.endpoint.handle(action, data)


def main(action):
    if action == 'files':
        from .commands import execute
        return execute()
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
    with store.transaction(write=False) as db:
        row = db.execute("SELECT sid FROM attempts WHERE id=? AND status='start'", (rid,)).fetchone()
    if row:
        with lease(store.home, row['sid']) as acquired:
            if acquired and (entry := store.begin(rid)):
                from .worker import run
                run(store, rid, *entry)
    return 0
