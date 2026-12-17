"""Only this adapter needs to know the runtime configuration and request trace contract of a scheduled turn."""
from __future__ import annotations

import contextlib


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


@contextlib.contextmanager
def turn_policy(controller, cwd, environment, charge):
    """Limit configuration and tracing overrides to this worker. Never write a scheduler setting to config.json."""
    agent = controller.agent
    settings, trace = agent.cfg, agent.trace
    if settings.get('workdir') != str(cwd) or settings.get('project_instructions') is False:
        raise ValueError('会话工作目录或信任已变更')
    meter = RequestMeter(trace, charge)
    agent.cfg = dict(settings, shell_environment_policy=environment, request_max_retries=0, stream_max_retries=0,
                     unbounded_connection_retries=False, mid_turn_steering=False, cache_keepalive_s=0)
    agent.trace = meter
    try:
        yield meter
    finally:
        agent.cfg, agent.trace = settings, trace
