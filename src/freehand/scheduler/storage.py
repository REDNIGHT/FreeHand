"""One atomic JSON snapshot per conversation, with a short lock for read-modify-write only."""
from __future__ import annotations

import contextlib
import json
import re
import time
import uuid
from pathlib import Path

from freehand import session, workbench
from freehand.runtime import osutil

from .decision import decision


def require(value, message):
    if not value:
        raise ValueError(message)


def check_sid(sid):
    require(isinstance(sid, str) and re.fullmatch('[a-zA-Z0-9_-]+', sid), '会话编号无效')


def revision():
    return uuid.uuid4().hex


def active(plan):
    if plan and plan['runs'] and plan['runs'][0]['finished'] is None:
        return plan['runs'][0]


def _validate_plan(sid, plan):
    # Copying a file to another conversation must not transfer its permission to send.
    spec = plan['spec']
    if spec['session'] != sid or spec['execution'] != 'conversation':
        raise ValueError
    if spec['kind'] not in ('delay', 'once') or type(spec['auto']) is not bool or type(spec['skip']) is not bool:
        raise ValueError
    if not isinstance(spec['prompt'], str) or not spec['prompt'].strip() or not isinstance(spec['agreement'], str):
        raise ValueError

    # The next wake can differ from the original trigger after an AI decision.
    state, trigger, due = plan['state'], plan['trigger'], plan['due']
    if state not in ('waiting', 'paused', 'complete', 'active') or not trigger:
        raise ValueError
    if state == 'waiting' and (trigger not in ('delay', 'once') or due is None):
        raise ValueError
    if due is not None and type(due) is not int:
        raise ValueError
    if trigger == 'delay':
        interval = spec.get('next_interval', spec.get('interval'))
        if type(interval) is not int or interval < 60:
            raise ValueError

    if not isinstance(plan['pending'], list) or any(not isinstance(item, dict) for item in plan['pending']):
        raise ValueError
    if not isinstance(plan['runs'], list) or not isinstance(plan['revision'], str) or not plan['revision']:
        raise ValueError
    # Pausing changes the revision without interrupting a turn already in progress.
    run = active(plan)
    if run:
        if state not in ('active', 'paused') or run['status'] not in ('queued', 'running'):
            raise ValueError
        if not isinstance(run['id'], str) or type(run['queued']) is not int or not run['kind']:
            raise ValueError
    if state == 'active' and (not run or run['id'] != plan['revision']):
        raise ValueError


class Store:
    def __init__(self, home: Path, clock=time.time):
        self.home = home.resolve()
        self.path = self.home / 'scheduler'
        self.clock = clock
        self.unsaved = {}
        self.failed_claims = set()
        self.waiting = False

    def now(self):
        return int(self.clock())

    def _file(self, sid):
        check_sid(sid)
        path = self.path / f'{sid}.json'
        require(not osutil.is_link(self.path) and not osutil.is_link(path), '定时任务路径无效')
        return path

    def _read(self, sid):
        path = self._file(sid)
        try:
            plan = json.loads(osutil.read_text(path))
            _validate_plan(sid, plan)
            run = active(plan)
            if run and run['id'] in self.unsaved:
                run.update(status='unsaved', finished=self.unsaved[run['id']])
                plan.update(state='paused', due=None, reason='')
            return plan
        except FileNotFoundError:
            return None
        except (KeyError, TypeError, ValueError, OSError, RecursionError):
            raise ValueError(f'无法读取定时任务 {path.name}，请检查文件格式和权限') from None

    @contextlib.contextmanager
    def _edit(self, sid):
        # The JSON inode changes on replace. All writers lock a stable sibling, never the plan itself.
        path = self._file(sid)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (self.path / '.write.lock').open('a') as lock:
            osutil.lock(lock)
            yield self._read(sid)

    def _write(self, sid, plan):
        session._atomic_write_json(self._file(sid), plan)

    def _plans(self):
        if not self.path.exists():
            return
        require(not osutil.is_link(self.path), '定时任务目录无效')
        for path in self.path.glob('*.json'):
            try:
                plan = self._read(path.stem)
            except (OSError, ValueError):
                # Opening that conversation reports the error. Other conversations can still wake.
                continue
            if plan:
                yield path.stem, plan

    def get(self, sid):
        plan = self._read(sid)
        if plan:
            plan['sid'] = sid
            del plan['pending']
        return plan

    def summary(self, sid):
        plan = self.get(sid)
        if plan:
            run = active(plan)
            return dict(state=plan['state'], due=plan['due'], trigger=plan['trigger'], active=run and run['status'])

    def markers(self):
        return {sid: p['due'] for sid, p in self._plans() if p['due'] is not None}

    def _deadlines(self):
        for sid, plan in self._plans():
            run = active(plan)
            if run and run['status'] == 'queued':
                yield run['queued'], sid
            elif plan['state'] == 'waiting':
                yield plan['due'], sid

    def next_due(self):
        return min((due for due, _ in self._deadlines()), default=None)

    def notices(self):
        notices = []
        for sid, snapshot in self._plans():
            if not snapshot['pending']:
                continue
            try:
                with self._edit(sid) as plan:
                    if not plan or not plan['pending']:
                        continue
                    batch = plan['pending'][:10 - len(notices)]
                    del plan['pending'][:len(batch)]
                    self._write(sid, plan)
                    notices.extend(dict(item, sid=sid) for item in batch)
            except (OSError, ValueError):
                # Leave these notifications pending without losing another file's acknowledged batch.
                continue
            if len(notices) == 10:
                break
        return notices

    def change(self, sid, action, expected, spec=None):
        with self._edit(sid) as plan:
            if action != 'revoke':
                require((plan['revision'] if plan else None) == expected, '计划已变更，请刷新后重试')
            run = active(plan)
            if action in ('pause', 'revoke'):
                if not plan:
                    return
                plan.update(revision=revision(), state='paused', due=None, reason='')
                if run and run['status'] == 'queued':
                    run.update(status='skip', finished=self.now())
            elif run:
                raise ValueError('当前计划正在执行')
            elif action == 'save':
                due = spec['at'] if spec['kind'] == 'once' else self.now() + spec['interval']
                require(due > self.now(), '请选择未来的时间')
                plan = plan or dict(runs=[], pending=[])
                plan.update(revision=revision(), spec=spec, due=due, trigger=spec['kind'],
                            reason='', state='waiting')
            elif action == 'delete' and plan:
                self._file(sid).unlink()
            elif action == 'run' and plan:
                self.enqueue(plan, 'manual', self.now())
            else:
                raise ValueError('操作无效')
            if action != 'delete':
                self._write(sid, plan)
            self.failed_claims.discard(sid)
            for item in plan['runs']:
                self.unsaved.pop(item['id'], None)

    def revoke(self, sid):
        if self._file(sid).exists():
            self.change(sid, 'revoke', None)

    def enqueue(self, plan, kind, now):
        token = revision()
        # A busy manual attempt can still use the original deadline.
        due = plan['due'] if kind == 'manual' and plan['state'] == 'waiting' else None
        plan.update(revision=token, due=due, state='active')
        run = dict(id=token, kind=kind, queued=now, started=None, finished=None, status='queued', reason='')
        plan['runs'] = [run, *plan['runs'][:14]]

    def recover(self):
        for sid, plan in self._plans():
            run = active(plan)
            if run and run['status'] == 'running' and not workbench.locked(session.sessions_dir() / sid):
                self.finish((sid, run['id']), 'interrupted')

    def dispatch(self):
        now, picked = self.now(), []
        self.waiting = False
        for due, sid in sorted(self._deadlines()):
            if due > now:
                break
            try:
                claim = self._claim(sid, now)
            except (OSError, ValueError):
                # Other claims are already durable and must still be sent.
                self.failed_claims.add(sid)
                continue
            self.failed_claims.discard(sid)
            if claim:
                picked.append(claim)
        return picked

    def _claim(self, sid, now):
        # Recheck under the lock: the scan is a hint, never permission to send.
        with self._edit(sid) as plan:
            if not plan:
                return
            if plan['state'] == 'waiting' and plan['due'] <= now:
                self.enqueue(plan, plan['trigger'], now)
            run = active(plan)
            if plan['state'] != 'active' or not run or run['status'] != 'queued':
                return
            if not 0 <= now - run['queued'] <= 600:
                self.end(plan, run, 'busy')
            else:
                run.update(status='running', started=now)
            self._write(sid, plan)
            if run['status'] == 'running':
                return (sid, run['id']), plan['spec']

    def stopped(self, rid):
        sid, token = rid
        plan = self._read(sid)
        return not active(plan) or plan['revision'] != token

    def end(self, plan, run, status, reply=''):
        now, spec = self.now(), plan['spec']
        due, trigger, reason = None, run['kind'], ''
        if run['id'] == plan['revision']:
            if status == 'busy' and not spec['skip'] and 0 <= now - run['queued'] < 600:
                self.waiting = True
                run.update(status='queued', started=None)
                return
            if status == 'busy' and trigger == 'manual' and plan['due'] is not None:
                due, trigger, reason = plan['due'], plan['trigger'], plan['reason']
            elif status == 'busy' and trigger == 'delay':
                due = now + spec.get('next_interval', spec.get('interval'))
            elif status == 'success' and spec['auto']:
                status, due, reason = decision(reply, now)
                trigger = 'once'
                if status == 'delay':
                    spec['next_interval'] = due - now
                    trigger, status = 'delay', 'wake'
            if due:
                state = 'waiting'
            elif status in ('complete', 'success'):
                state = 'complete'
            else:
                state = 'paused'
            plan.update(revision=revision(), due=due, trigger=trigger, state=state, reason=reason)
        run.update(finished=now, status=status, reason=reason)
        if status not in ('busy', 'skip', 'stopped'):
            plan['pending'].append(dict(id=run['id'], status=status))

    def finish(self, rid, status, reply=''):
        sid, token = rid
        try:
            with self._edit(sid) as plan:
                run = active(plan)
                if run and run['id'] == token:
                    self.end(plan, run, status, reply)
                    self._write(sid, plan)
        except (OSError, ValueError):
            # Controller listeners cannot propagate a write error. Never replay an unsaved turn.
            self.unsaved[token] = self.now()
