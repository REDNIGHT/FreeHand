"""Parent-initiated, turn-scoped observation. Only the foreground CLI waits, never the service."""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import http.client
import json
import os
from pathlib import Path
import sys
import threading
import time
from urllib.error import HTTPError
import uuid

from freehand import conversation_tree, daemon, session, workbench, workflow
from freehand.commands import worktree
from freehand.workbench import require

POLL_SECONDS = 10
MAX_WATCH_SECONDS = 300
ACTIVE = {'running', 'queued', 'stopping'}
WATCHED = ACTIVE | {'waiting_input'}


@dataclass
class Dispatch:
    project: str
    budget: int | None
    started: float = field(default_factory=lambda: time.monotonic(), init=False)
    paused_at: float | None = field(default=None, init=False)
    members: dict[str, dict] = field(default_factory=dict)
    titles: dict[str, str] = field(default_factory=dict)

    # Activity can change while the parent is blocked. Keep it separate from watch's last observation.
    activity: dict[str, str] = field(default_factory=dict)
    blocked: bool = False
    watching: bool = False
    clock: threading.RLock = field(default_factory=threading.RLock)

    def elapsed(self) -> float:
        with self.clock:
            now = time.monotonic() if self.paused_at is None else self.paused_at
            return now - self.started

    def remaining(self) -> float | None:
        return None if self.budget is None else max(0, self.budget - self.elapsed())

    def sync_wait(self, parent_blocked: bool, *, watching: bool = False) -> bool:
        with self.clock:
            self.blocked, self.watching = parent_blocked, watching
            return self._sync()

    def _sync(self) -> bool:
        states = set(self.activity.values())
        waiting = self.blocked or (self.watching and 'waiting_input' in states)
        pause = waiting and states.isdisjoint(ACTIVE)
        if pause == (self.paused_at is not None):
            return False
        if pause:
            if self.remaining() == 0:
                return False
            self.paused_at = time.monotonic()
        else:
            self.started += time.monotonic() - self.paused_at
            self.paused_at = None
        return True

    def panel(self, key: str) -> dict:
        # Never expose questions or advance the parent's change cursor when a page opens.
        rows = [{'id': sid, 'title': self.titles.get(sid, ''), 'state': item['state']}
                for sid, item in self.members.items()]
        with self.clock:
            return {'id': key, 'elapsed': self.elapsed(), 'paused': self.paused_at is not None,
                    'budget': self.budget, 'members': rows}


def member(sid: str, project: str) -> dict:
    # Poll headers only: session.info also reads message history and may derive a title from the transcript.
    if not isinstance(sid, str) or not sid or Path(sid).name != sid or sid in ('.', '..'):
        return {}
    folder = session.sessions_dir() / sid
    info = {} if folder.is_symlink() else session._header(folder)
    if (info.get('id') == sid and info.get('interactive') and not info.get('archived')
            and session.project_path(info) == project):
        return info
    return {}


def local_state(child, pending):
    if child.stopping:
        return 'stopping'
    if pending and (not child.busy or any(q['wait'] for q in pending)):
        return 'waiting_input'
    if child.busy:
        return 'running'
    return 'queued' if child.wait_message else None


def activity_changed(child):
    if not child.workbench:
        return
    sid = child.dir.name
    state = local_state(child, child.questions.snapshot()) or ('running' if child.elsewhere else 'idle')
    for parent in list(child.workbench.hub.controllers.values()):
        if not parent.dispatches:
            continue
        changed = False
        for run in list(parent.dispatches.values()):
            with run.clock:
                if sid in run.activity:
                    run.activity[sid] = state
                    changed |= run._sync()
        # A dispatch can already hold the parent's lock while sending to this child. Never invert that order.
        if changed and parent.lock.acquire(blocking=False):
            try:
                parent.dispatch_changed()
            finally:
                parent.lock.release()


def snapshot(hub, sid: str) -> dict:
    child = hub.controllers.get(sid)
    if child:
        with child.lock:
            pending = child.questions.snapshot()
            state = local_state(child, pending)
            if pending and not child.stopping:
                # A withdrawn reply may carry a private draft. Only expose the original requests.
                requests = [{k: q[k] for k in ('id', 'wait', 'questions')} for q in pending]
                return {'state': state, 'questions': requests}
            if state:
                return {'state': state}
    path = session.sessions_dir() / sid
    state = conversation_tree.status({'path': path, 'meta': workbench.read_json(path / '.state' / 'meta.json')})
    if state == 'running':
        return {'state': state}
    # A short turn can start and end between polls; 'idle' alone loses that transition.
    marker = workbench.read_json(path / '.state' / 'workbench.json')
    if marker.get('outcome') == 'interrupted':
        state = 'interrupted'
    return {'state': state, 'ended': marker.get('time')}


def send_message(child, text: str) -> str:
    require(isinstance(text, str) and text.strip() and len(text) <= 32000, 'Supply a message on stdin.')
    child.idle()
    require(not child.wait_message and not child.questions.snapshot(),
            'Pending input or queued work. Check the conversation.', 409)
    return child.send(text)


def operate(hub, parent, data: dict) -> dict:
    """Workbench serializes requests; the controller drops all registrations at the end of the turn."""
    op, key = data.get('op'), data.get('id')
    with parent.lock:
        require(parent.busy and parent.checkout_turn is not None and not parent.closed and not parent.stopping
                and not parent.pending_checkout, 'Dispatch requires an active desktop or web turn.', 409)
        require(not parent.agent.cfg.get('read_only'), 'Dispatch is unavailable in read-only mode.', 409)
        parent.check_input()
        if op == 'start':
            info = session._header(parent.dir)
            require(not workflow.is_unpinned_task(parent.dir, info), '工作流内仅置顶对话可发起调度。', 409)
            project = session.project_path(info)
            require(project and session.trust(Path(project)) is True, 'Choose a trusted project.', 409)
            budget = data.get('budget')
            require(budget is None or type(budget) is int and budget > 0, 'Use a positive budget in seconds.')
            key = uuid.uuid4().hex
            parent.dispatches[key] = Dispatch(project, budget)
            parent.dispatch_changed()
            return {'id': key}
        require(isinstance(key, str) and key in parent.dispatches, 'Unknown dispatch for this turn.', 409)
        run = parent.dispatches[key]
        if op == 'finish':
            del parent.dispatches[key]
            parent.dispatch_changed()
            return {'id': key, 'finished': True}

    selected = dict.fromkeys(run.members)
    if op in ('add', 'remove'):
        ids = data.get('targets')
        require(isinstance(ids, list) and ids and all(isinstance(s, str) for s in ids), 'Choose conversations.')
        if op == 'add':
            require(all(s != parent.dir.name and member(s, run.project) for s in ids),
                    'Choose other active conversations in this project.', 409)
            selected.update(dict.fromkeys(ids))
        else:
            for sid in ids:
                selected.pop(sid, None)
    elif op in ('send', 'answer'):
        sid = data.get('target')
        require(isinstance(sid, str) and sid in run.members, 'Not a member of this dispatch.', 409)
        info = member(sid, run.project)
        require(info and session.trust(Path(run.project)) is True, 'Check the project and conversation.', 409)
        child = hub.controller(sid)
        with parent.lock, child.lock:
            child.check_input()
            require(not child.stopping and not child.closed, 'Check the conversation before continuing.', 409)
            require(info['cwd'] == str(child.cwd) == child.agent.cfg.get('workdir') and child.cwd.is_dir(),
                    'Check the conversation’s working directory.', 409)
            require(not parent.stopping and key in parent.dispatches and not parent.waiting,
                    'Review pending input before dispatching.', 409)
            require(run.remaining() != 0, 'Dispatch budget exhausted.', 409)
            if op == 'answer':
                request_id, answers = data.get('request_id'), data.get('answers')
                require(isinstance(answers, list), 'Supply a JSON array of answers on stdin.')
                require(any(q['id'] == request_id for q in child.questions.snapshot()),
                        'This question is no longer pending. Check status before continuing.', 409)
                child.answer(request_id, answers)
                result = 'answered'
            else:
                result = send_message(child, data.get('text'))
            run.members[sid] = {'state': 'running'}
            with run.clock:
                run.activity[sid] = 'running'
                run.sync_wait(False)
            parent.dispatch_changed()
            return {'id': key, 'sid': sid, 'result': result}
    else:
        require(op == 'status', 'Unknown dispatch operation.')

    current, titles = {}, {}
    for sid in selected:
        info = member(sid, run.project)
        titles[sid] = info.get('title') or ''
        current[sid] = snapshot(hub, sid) if info else {'state': 'unavailable'}
    changed = [s for s, value in current.items() if value != run.members.get(s)]
    with parent.lock:
        renamed = titles != run.titles
        run.members, run.titles = current, titles
        watching = data.get('watching') is True and not changed and not parent.waiting
        with run.clock:
            run.activity = {sid: item['state'] for sid, item in current.items()}
            timer_changed = run.sync_wait(any(q['wait'] for q in parent.questions.snapshot()), watching=watching)
        if changed or renamed or timer_changed:
            parent.dispatch_changed()
        return {'id': key, 'members': current, 'changed': changed, 'remaining': run.remaining(),
                'paused': run.paused_at is not None, 'input': bool(parent.waiting)}


def watch(poll, timeout: int) -> dict:
    deadline = time.monotonic() + timeout
    while True:
        # The last poll releases the work clock even when no member changed.
        watching = time.monotonic() < deadline
        result = poll(watching)
        remaining = result['remaining']
        if remaining == 0:
            reason = 'budget'
        elif result['input']:
            reason = 'input'
        elif result['changed']:
            reason = 'changed'
        elif not any(m['state'] in WATCHED for m in result['members'].values()):
            reason = 'inactive'
        elif not watching:
            reason = 'timeout'
        else:
            delay = min(POLL_SECONDS, deadline - time.monotonic())
            if remaining is not None and not result['paused']:
                delay = min(delay, remaining)
            time.sleep(max(0, delay))
            continue
        return dict(result, reason=reason)


def register(sub: argparse._SubParsersAction) -> None:
    parser = sub.add_parser('dispatch', help='follow selected conversations during this desktop or web turn')
    parser.set_defaults(func=command)
    actions = parser.add_subparsers(dest='operation', required=True)
    actions.add_parser('start').add_argument('--budget', type=int, help='remaining work budget in seconds')
    for name in ('add', 'remove', 'status', 'watch', 'send', 'answer', 'finish'):
        action = actions.add_parser(name)
        action.add_argument('id', help='dispatch ID from start')
        if name in ('add', 'remove'):
            action.add_argument('targets', nargs='+', help='conversation IDs')
        elif name == 'send':
            action.add_argument('target', help='idle member to receive the message on stdin')
        elif name == 'answer':
            action.add_argument('target', help='conversation ID of a member with pending questions')
            action.add_argument('request_id', help='pending request ID; supply a JSON array of answers on stdin')
        elif name == 'watch':
            action.add_argument('--timeout', type=int, default=MAX_WATCH_SECONDS,
                                help=f'poll every {POLL_SECONDS} seconds for 1–{MAX_WATCH_SECONDS} seconds '
                                     '(default: %(default)s)')


def command(args: argparse.Namespace) -> int:
    try:
        current = os.environ.get('FREEHAND_SESSION')
        require(current and Path(current).resolve().parent == session.sessions_dir().resolve(),
                'Run from the dispatching conversation.')
        server = worktree.local_service()
        op = args.operation
        body = {'session': Path(current).name, 'op': 'status' if op == 'watch' else op}
        for name in ('id', 'budget', 'targets', 'target', 'request_id'):
            if hasattr(args, name):
                body[name] = getattr(args, name)
        if op == 'send':
            body['text'] = sys.stdin.read(32001)
        elif op == 'answer':
            try:
                body['answers'] = json.loads(sys.stdin.read())
            except ValueError:
                raise workbench.WorkbenchError('Supply a JSON array of answers on stdin.') from None

        def request(watching=False):
            if op == 'watch':
                body['watching'] = watching
            return daemon._call(server, '/api/workbench/dispatch', body, timeout=10)

        if op == 'watch':
            require(1 <= args.timeout <= MAX_WATCH_SECONDS,
                    f'Use a timeout between 1 and {MAX_WATCH_SECONDS} seconds.')
            result = watch(request, args.timeout)
        else:
            result = request()
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except workbench.WorkbenchError as exc:
        print(exc, file=sys.stderr)
    except HTTPError as exc:
        problem = f'Dispatch refused ({exc.code}). Check permissions and the target conversation.'
        try:
            error = json.loads(exc.read(4096))
        except (OSError, ValueError, http.client.HTTPException):
            error = None
        if isinstance(error, dict) and error.get('code') == 'workbench':
            problem = error.get('error') or problem
        print(problem, file=sys.stderr)
    except (OSError, ValueError, http.client.HTTPException):
        print('Dispatch unconfirmed. Check the conversation before retrying; do not resend blindly.', file=sys.stderr)
    return 1
