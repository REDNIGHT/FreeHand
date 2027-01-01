"""The single adapter between the scheduler and the native conversation controller."""
from __future__ import annotations

import json

from freehand.control import ControlError

from .binding import check_project, directory


def final_reply(journal, offset):
    # Streaming events omit replies from non-streaming providers. Read only the turn just sent, not older decisions.
    reply = ''
    users = 0
    with journal.open('rb') as stream:
        stream.seek(offset)
        for line in stream:
            event = json.loads(line)
            if event['kind'] == 'user':
                users += 1
            if event['kind'] in ('tool_call', 'tool_result'):
                reply = ''
            if event['kind'] == 'assistant':
                reply = event['text']
    return reply if users == 1 else ''


def send(hub, rid, spec):
    store = hub.scheduler.store
    cwd = check_project(spec, directory(spec['session']))
    c = hub.controller(spec['session'])
    journal = c.dir / 'log' / 'journal.jsonl'

    def observe(event):
        # A manual follow-up can run before idle. Only the first turn belongs to this plan.
        if event['type'] not in ('turn_end', 'idle'):
            return
        c.listeners.remove(observe)
        status, reply = 'failed', ''
        # Only a session-lock error returns the wake itself. Stop returns undelivered follow-ups.
        if event.get('status') == 'error' and event.get('not_sent'):
            status = 'busy'
        elif event.get('status') in ('replied', 'done'):
            status = 'success'
            if spec['auto']:
                try:
                    reply = final_reply(journal, offset)
                except (OSError, ValueError):
                    status = 'failed'
        elif event.get('status') == 'interrupted':
            status = 'interrupted'
        store.finish(rid, status, reply)
        hub.scheduler.changed.set()

    with c.lock:
        if store.stopped(rid) or c.cwd != cwd:
            store.finish(rid, 'stopped')
            return
        if c.busy or c.elsewhere or c.shell_proc is not None or c.wait_message:
            store.finish(rid, 'busy')
            return
        c.check_input()
        message = spec['prompt']
        if spec['agreement']:
            message += '\n\n' + spec['agreement']
        offset = journal.stat().st_size if spec['auto'] and journal.exists() else 0
        c.listeners.append(observe)
        try:
            c.send(message, unattended=True)
        except Exception as exc:
            c.listeners.remove(observe)
            if isinstance(exc, ControlError) and c.elsewhere:
                store.finish(rid, 'busy')
                return
            raise
