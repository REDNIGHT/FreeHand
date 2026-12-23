"""One attempt per process: a probe may finish without opening a conversation at all."""
from __future__ import annotations

import os
import threading

from . import conversation, probe
from .binding import check_project, directory


def run(store, rid, spec, kind):
    expired = threading.Event()
    owned = []

    def timeout():
        expired.set()
        if owned:
            owned[0].interrupt()

    def force_stop():
        try:
            store.finish(rid, 'timeout')
        finally:
            os._exit(1)

    soft = threading.Timer(store.timeout, timeout)
    hard = threading.Timer(store.timeout + 5, force_stop)
    soft.daemon = hard.daemon = True
    soft.start()
    hard.start()
    status, reply = 'failed', ''
    try:
        if spec.get('sandbox') is not True:
            status = 'authorize'
            return
        if kind == 'event':
            root = check_project(spec)
            try:
                source = probe.approved(directory(spec['session']), spec['digest'])
                status = probe.probe(root, source, lambda pid: store.checking(rid, pid), lambda: store.stopped(rid))
            except (ValueError, OSError):
                status = 'check_error'
            finally:
                store.checking(rid, None)
            if status != 'triggered':
                return
        if store.stopped(rid):
            status = 'stopped'
        elif not expired.is_set():
            status, reply = conversation.continue_session(store, rid, spec, expired, owned.append)
    except Exception:
        # Provider exceptions can contain private request data. Details belong only to the session.
        status = 'failed'
    finally:
        soft.cancel()
        hard.cancel()
        store.finish(rid, 'timeout' if expired.is_set() else status, reply)
