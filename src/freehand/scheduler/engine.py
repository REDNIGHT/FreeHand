"""Schedule messages on the same controllers as the local Web service."""
from __future__ import annotations

import sqlite3
import threading

from freehand.runtime import auth

from .api import handle
from .conversation import send
from .storage import Store


class Scheduler:
    def __init__(self, hub):
        self.hub = hub
        self.store = Store(auth.home())
        self.stop = threading.Event()
        self.changed = threading.Event()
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
        starting = True
        while not self.stop.is_set():
            self.changed.clear()
            delay = 3
            try:
                if starting:
                    self.store.recover()
                    starting = False
                due = self.store.next_due()
                if self.active or (due is not None and due <= self.store.now()):
                    self.tick()
                else:
                    # Local edits signal changed; the cap covers another service's edits and clock jumps.
                    delay = min(30, max(1, due - self.store.now())) if due is not None else 30
                self.error = ''
            except (OSError, ValueError, sqlite3.Error):
                self.error = '定时调度失败，请检查数据目录、时区与磁盘空间'
            self.changed.wait(delay)

    def tick(self):
        for rid, spec in self.store.dispatch():
            try:
                send(self.hub, rid, spec)
            except Exception:
                # A failed send belongs to this plan only. Controller errors may include private details.
                self.store.finish(rid, 'failed')

    @property
    def active(self):
        # Running turns are already counted by Hub.busy().
        return self.store.waiting

    def revoke(self, sid):
        self.store.revoke(sid)

    def api(self, action, data):
        return handle(self, action, data)
