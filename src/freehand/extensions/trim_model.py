"""One isolated, tool-free request. No session transcript, hooks, retries or shared transport."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import threading

from freehand.runtime import providers
from freehand.runtime.agent import Agent
from freehand.runtime.compaction import SummaryRequest

TIMEOUT_S = 45
# Reserve framing headroom below 5K for byte-level tokenizers. Count actual UTF-8, including JSON escapes.
INPUT_BYTES = 4608


def analyze(cfg: dict, prompt: str, text: str, *, input_bytes: int = INPUT_BYTES, output_tokens: int = 1024) -> dict:
    if len(prompt.encode()) + len(text.encode()) > input_bytes:
        raise ValueError('analysis input too large')
    with tempfile.TemporaryDirectory(prefix='freehand-trim-') as td:
        # Both the disposable agent and its sibling call trace must disappear with this directory.
        agent = Agent(Path(td) / 'request')
        agent.log_to_stderr = False
        agent.provider = providers.get(cfg.get('provider'))
        agent.cfg.update(cfg, workdir=td, status_line=False, progress_updates=False, request_extra={},
                         reasoning_effort='low', reasoning_summary=None, mid_turn_steering=False,
                         max_output_tokens=None if agent.provider.name == providers.COPILOT else output_tokens,
                         stream_idle_timeout_ms=TIMEOUT_S * 1000)
        request = SummaryRequest(agent)
        request.prompt = prompt
        request.items = [agent.provider.user([{'type': 'input_text', 'text': text}])]
        agent._summary_request = request
        timer = threading.Timer(TIMEOUT_S, agent.cancel)
        timer.daemon = True
        timer.start()
        try:
            credentials = agent.credentials()
            agent._check_cancel()
            response = agent._send_once(*credentials)
            agent._check_cancel()
            _, calls, reply = agent.provider.digest(response, False)
            if calls or response.get('status') != 'completed' or response.get('refusal'):
                raise ValueError('incomplete analysis')
            return json.loads(reply)
        finally:
            timer.cancel()
            if hasattr(agent.provider, 'close'):
                agent.provider.close()
