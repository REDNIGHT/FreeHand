"""The single adapter between the scheduler and the native conversation controller."""
from __future__ import annotations

import contextlib
import fcntl
import json

from freehand import hooks
from freehand.control import ControlError, Controller

from .binding import check_instructions, check_project, directory
from .commands import command_path
from .storage import require


class RequestMeter:
    """Decorate the existing pre-send trace, without recording another copy of a request or its credentials."""
    def __init__(self, trace, charge):
        self.trace = trace
        self.charge = charge
        self.pending = False
        self.failure = ''

    def request(self, *args, **kwargs):
        # Provider fallbacks may call request twice before a single response. Never replay a disputed send.
        if self.pending or self.failure:
            self.failure = self.failure or 'unknown'
            raise RuntimeError('Unattended request replay disabled')
        if not self.charge():
            self.failure = 'budget'
            raise RuntimeError('Daily scheduler call budget reached')
        self.pending = True
        return self.trace.request(*args, **kwargs)

    def response(self, number, ok, **fields):
        self.pending = False
        if not ok:
            self.failure = 'unknown'
        return self.trace.response(number, ok, **fields)

    def note(self, *args, **kwargs):
        return self.trace.note(*args, **kwargs)

    def edit(self, *args, **kwargs):
        return self.trace.edit(*args, **kwargs)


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


def send(controller, message, meter, expired):
    outcome = {}

    def observe(event):
        if event['type'] == 'turn_end':
            outcome.update(event)
        elif event['type'] == 'tool_end' and not event.get('ok'):
            outcome['denied'] = True
        elif event['type'] == 'retry':
            meter.failure = 'unknown'
            controller.interrupt()

    controller.listeners.append(observe)
    journal = controller.dir / 'log' / 'journal.jsonl'
    with controller.lock:
        if controller.busy or controller.locked_elsewhere():
            return 'busy', ''
        if expired.is_set():
            return 'timeout', ''
        offset = journal.stat().st_size if journal.exists() else 0
        try:
            controller.send(message)
        except ControlError:
            if controller.elsewhere:  # another window took the lock between the check and send()
                return 'busy', ''
            raise
    controller.worker.join()
    if meter.failure:
        return meter.failure, ''
    if outcome.get('not_sent'):
        return 'busy', ''
    if outcome.get('denied'):
        return 'denied', ''
    if outcome.get('status') not in ('replied', 'done'):
        return 'failed', ''
    return 'success', final_reply(journal, offset)


@contextlib.contextmanager
def turn_policy(agent, cwd, environment, charge):
    """Scope both public integration points to this worker. Never write a scheduler setting to config.json."""
    settings, trace = agent.cfg, agent.trace
    require(settings.get('workdir') == str(cwd) and settings.get('project_instructions') is not False,
            '会话工作目录或信任已变更')
    meter = RequestMeter(trace, charge)
    agent.cfg = dict(settings, shell_environment_policy=environment, request_max_retries=0, stream_max_retries=0,
                     unbounded_connection_retries=False, mid_turn_steering=False, cache_keepalive_s=0)
    agent.trace = meter
    try:
        yield meter
    finally:
        agent.cfg, agent.trace = settings, trace


def continue_session(store, rid, spec, expired, on_open):
    cwd = check_project(spec)
    check_instructions(cwd)
    folder = directory(spec['session'])
    # Interactive hooks execute arbitrary commands outside the tool boundary. Don't silently bypass policy hooks.
    require(not any(hooks.configured(event) for event in hooks.EVENTS), '无人值守执行不支持交互式 Shell 钩子')
    with command_path(store.home, spec) as environment:
        # Opening a controller can repair the transcript. Guard that separately; send() owns its normal turn lock.
        state = folder / '.state'
        state.mkdir(exist_ok=True)
        with (state / 'session.lock').open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return 'busy', ''
            controller = Controller(folder, cwd)
        try:
            on_open(controller)
            controller.titling = True  # no unmetered auto-title request for a background wake
            message = spec['prompt']
            if spec['agreement']:
                message += '\n\n' + spec['agreement']
            if store.stopped(rid):
                return 'stopped', ''
            with turn_policy(controller.agent, cwd, environment, lambda: store.charge(rid)) as meter:
                return send(controller, message, meter, expired)
        finally:
            controller.closed = True
