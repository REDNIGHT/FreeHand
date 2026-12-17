"""Adapter for one scheduled session turn. No scheduler state or permissions in the interactive Agent."""
from __future__ import annotations

import contextlib
import json
import os
import re
import threading
import time
from pathlib import Path

from freehand import schedule_probe, session, usercommands
from freehand.runtime import auth, providers
from freehand.runtime.agent import Agent, Cancelled, ModelError, SessionBusy
from freehand.schedule_files import DENIED, Files
from freehand.schedule_store import TIMEOUT, require
from freehand.snapshots import Snapshots


def check_instructions(cwd):
    # Context and slash-command discovery read the files themselves. Reject redirection before either lookup.
    roots = session.skill_dirs(cwd)
    files = [*session.project_files(cwd), *(root for root in roots if root.exists())]
    for root in roots:
        if root.is_dir():
            files.extend(root.glob('*/SKILL.md'))
    for root in usercommands.command_dirs(cwd):
        if root.is_dir():
            files.extend(root.glob('*.md'))
    for path in files:
        require(path.resolve() == path.absolute(), '项目指令、命令和 Skill 不能通过符号链接加载')
        if path not in roots:
            require(path.is_file() and path.stat().st_nlink == 1, '指令和 Skill 必须是独立的普通文件')


def directory(sid):
    require(isinstance(sid, str) and re.fullmatch('[a-zA-Z0-9_-]+', sid), '会话编号无效')
    d = session.sessions_dir() / sid
    require(d.resolve() == d and d.is_dir() and not (d / session.TRASHED_AT).exists(), '会话不存在')
    return d


def binding(sid):
    d = directory(sid)
    info = session.info(d)
    require(info.get('id') == sid and info.get('interactive') and not info.get('archived') and info.get('cwd')
            and session.project_path(info), '请打开一个未归档的项目对话')
    project = Path(session.project_path(info))
    root = Path(info['cwd'])
    home = auth.home().resolve()
    require(project.resolve() == project and root.resolve() == root and project.is_dir() and root.is_dir()
            and not home.is_relative_to(root) and not project.is_relative_to(home), '项目目录无效')
    if root != project:
        require(info.get('worktree') and (not root.is_relative_to(home) or root.is_relative_to(home / 'worktrees')),
                '无效的工作树')
    require(session.trust(project) is True, '请先在会话中明确设置信任此项目')
    config = json.loads((d / 'config.json').read_text(encoding='utf-8'))
    require(config.get('workdir') == str(root) and config.get('project_instructions') is not False, '会话工作目录或信任已变更')
    stat = root.stat()
    return {'session': sid, 'project': str(root), 'owner': str(project), 'identity': [stat.st_dev, stat.st_ino]}


def check_project(spec):
    current = binding(spec['session'])
    require(all(spec.get(k) == v for k, v in current.items()), '项目或工作树已变更，请重新确认')
    return Path(current['project'])


def validate(sid, data):
    require(data.get('confirm') is True, '请确认启用无人值守执行')
    spec = binding(sid)
    kind = data.get('kind')
    require(kind in ('once', 'delay', 'event'), '触发方式无效')
    prompt = data.get('prompt')
    require(isinstance(prompt, str) and 0 < len(prompt.strip()) <= 12000, '请填写唤醒消息')
    spec.update(kind=kind, prompt=prompt.strip(), skip=data.get('skip', True), auto=data.get('auto', False),
                access=data.get('access', 'read'))
    require(spec['access'] in ('read', 'write') and type(spec['auto']) is bool and type(spec['skip']) is bool,
            '计划选项无效')
    agreement = data.get('agreement', '')
    require(isinstance(agreement, str) and len(agreement) <= 4000, '续行约定过长')
    spec['agreement'] = agreement.strip() if spec['auto'] else ''
    if kind == 'once':
        at = data.get('at')
        require(type(at) is int and 0 < at < 253402300800, '请选择指定时间')
        spec['at'] = at
    else:
        seconds = data.get('interval')
        require(type(seconds) is int and 60 <= seconds <= 366 * 86400, '间隔应在 60 秒到 366 天之间')
        spec['interval'] = seconds
    if kind == 'event':
        spec['digest'] = schedule_probe.digest(data.get('source'))
    check_instructions(Path(spec['project']))
    return spec


class ScheduledTurn(Agent):
    def __init__(self, directory, spec, charge):
        super().__init__(directory)
        self.spec = spec
        self.charge = charge
        self.log_to_stderr = False
        self.held = False
        self.failure = ''
        self.sent = False
        self.stop_requests = False

    @contextlib.contextmanager
    def _session_lock(self):
        # Take the same non-blocking lock before start() can repair a transcript; submit() nests inside it.
        if self.held:
            yield
            return
        with super()._session_lock():
            self.held = True
            try:
                yield
            finally:
                self.held = False

    def tool_bash(self, args, k):
        started = time.monotonic()
        try:
            result = self.files.execute(args['command'])[:30000]
            code = 0
        except (OSError, ValueError):
            self.failure = 'denied'
            result = 'Denied. ' + DENIED + ' Read existing files before replacing them.'
            code = 1
        output = self.out_path(k)
        output.write_text(result, encoding='utf-8')
        self.meta['bash_calls'] += 1
        self.journal('tool_result', tool='bash', exit_code=code, killed=False, duration_s=time.monotonic() - started,
                     chars=len(result), output=str(output))
        return result + f'\n[exit {code}]'

    def sending(self, body, key, cache_points=None):
        # Some providers resubmit with different options inside a single send(). That's not a budgeted retry.
        if self.sent:
            raise ModelError(400, 'Provider resubmission disabled')
        self.sent = True
        super().sending(body, key, cache_points)

    def observe(self, kind, **data):
        if kind == 'retry' and data.get('layer') == 'empty':
            self.failure = 'unknown'
            self.stop_requests = True
        super().observe(kind, **data)

    def _send_request(self, token, kind):
        self._check_cancel()
        if self.stop_requests:
            raise ModelError(403, 'No automatic replay of scheduled requests')
        if not self.charge():
            self.failure = 'budget'
            raise ModelError(403, 'Daily scheduler call budget reached')
        self.sent = False
        try:
            return super()._send_once(token, kind)
        except providers.HTTPStatusError as exc:
            self.stop_requests = True
            raise ModelError(exc.status, exc.body) from None
        except (Cancelled, ModelError):
            raise
        except Exception:
            self.stop_requests = True
            self.failure = 'unknown'
            raise ModelError(0, 'Scheduled request outcome unknown') from None

    def execute(self):
        with self._session_lock():
            cwd = check_project(self.spec)
            check_instructions(cwd)
            resumed = self.start()
            require(self.cfg.get('workdir') == str(cwd) and self.cfg.get('project_instructions') is not False,
                    '会话目录或信任状态已改变')
            self.files = Files(cwd, self.spec['access'] == 'write')
            text = self.spec['prompt']
            if self.spec['agreement']:
                text += '\n\n' + self.spec['agreement']
            context = session.turn_context(self, cwd, fresh=not resumed or not self.items)
            commit = Snapshots(self.h, cwd).checkpoint(text[:80]) if self.files.writable else None
            messages = self.h / 'messages.json'
            records = json.loads(messages.read_text(encoding='utf-8')) if messages.exists() else []
            records.append({'items': len(self.items), 'commit': commit, 'text': text[:4000], 'time': time.time()})
            session._atomic_write_json(messages, records)
            status, reply = self.submit(context + text, clear_cancel=False)
            return self.failure or ('success' if status in ('replied', 'done') else 'failed'), reply


def run(store, rid, spec, kind):
    agent = None
    expired = threading.Event()

    def timeout():
        expired.set()
        if agent:
            agent.cancel()

    def force_stop():
        # This is a dedicated process. A stuck SDK or checkout cannot retain a slot forever.
        try:
            store.finish(rid, 'timeout')
        finally:
            os._exit(1)

    soft = threading.Timer(TIMEOUT, timeout)
    hard = threading.Timer(TIMEOUT + 5, force_stop)
    soft.daemon = hard.daemon = True
    soft.start()
    hard.start()
    status, reply = 'failed', ''
    try:
        root = check_project(spec)
        d = directory(spec['session'])
        if kind == 'event':
            try:
                source = schedule_probe.approved(d, spec['digest'])
                status = schedule_probe.probe(root, source, lambda pid: store.checking(rid, pid),
                                              lambda: store.stopped(rid))
            except (ValueError, OSError):
                status = 'check_error'
            finally:
                store.checking(rid, None)
            if status != 'triggered':
                store.finish(rid, status)
                return
        if store.stopped(rid):
            status = 'stopped'
        elif not expired.is_set():
            agent = ScheduledTurn(d, spec, lambda: store.charge(rid))
            status, reply = agent.execute()
    except SessionBusy:
        status = 'busy'
    except Exception:
        # Provider exceptions can contain private request data. Details belong only to the session.
        status = 'failed'
    finally:
        soft.cancel()
        hard.cancel()
    store.finish(rid, 'timeout' if expired.is_set() else status, reply)
