"""Adapter for one scheduled session turn. No scheduler state or permissions in the interactive Agent."""
from __future__ import annotations

import contextlib
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path

from freehand import gitflow, hgshares, session, usercommands, vcs
from freehand.runtime import auth, providers
from freehand.runtime.agent import Agent, Cancelled, ModelError, SessionBusy
from freehand.schedule_files import DENIED, Files
from freehand.schedule_store import require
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


def skill_file(cwd, name):
    if not name:
        return None
    entry = next((s for s in usercommands.available(cwd) if s['kind'] == 'skill' and s['name'] == name), None)
    require(entry, 'Skill 不存在或已变更')
    path = Path(entry['path'])
    require(path.resolve() == path and path.parent.parent in session.skill_dirs(cwd), 'Skill 路径不可用')
    return path


def check_project(spec):
    root = Path(spec['project'])
    home = auth.home().resolve()
    require(root.is_absolute() and root.is_dir() and root.resolve() == root and not home.is_relative_to(root)
            and not root.is_relative_to(home), '请选择独立于 FreeHand 数据目录的有效项目')
    require(session.trust(root) is True, '请先在会话中明确设置信任此项目')
    check_instructions(root)
    if spec['workspace'] == 'isolated':
        require((vcs.hg_root(root) or session.git_root(root)) == root, '请选择 Git 或 Hg 仓库根目录')
    if spec['session']:
        sid = spec['session']
        require(re.fullmatch('[a-zA-Z0-9_-]+', sid), '会话编号无效')
        d = session.sessions_dir() / sid
        info = session.info(d) if not d.is_symlink() else {}
        require(d.resolve() == d and info.get('interactive') and info.get('cwd') == str(root)
                and session.project_path(info) == str(root)
                and not info.get('archived') and not (d / session.TRASHED_AT).exists(), '会话不属于指定项目或已归档')
    skill_file(root, spec['skill'])
    return root


def conversation(root, spec):
    if spec['session']:
        return session.sessions_dir() / spec['session']
    overrides = {'model': spec['model']} if spec['model'] else None
    info = None
    cwd = root
    if spec['workspace'] == 'isolated':
        branch = 'schedule-' + uuid.uuid4().hex[:12]
        if vcs.hg_root(root):
            return hgshares.bind(root, {'vcs': 'hg', 'branch': branch}, overrides=overrides)
        cwd = gitflow.new_worktree(root, branch, unattended=True)
        info = {'project': root, 'branch': branch}
    return session.create(cwd, interactive=True, worktree=info, web=True, overrides=overrides)


class ScheduledTurn(Agent):
    def __init__(self, directory, spec, charge):
        super().__init__(directory)
        self.spec = spec
        self.charge = charge
        self.log_to_stderr = False
        self.held = False
        self.retries = 0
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

    def load_config(self):
        super().load_config()
        if self.spec['model'] and self.cfg.get('model') != self.spec['model']:
            model = self.spec['model']
            if self.cfg.get('gateway'):
                route = session.gateway_route(model, self.cfg['gateway'])
                require(route.get('provider') == self.cfg['provider'], '继续会话时不能更改服务协议')
                self.cfg.update(route)
            self.cfg.update(session.model_changes(self.cfg, model), model=model)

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
        # Only a definitive rate rejection, before any writes, is replayable. Never retry the whole turn.
        retry = False
        while True:
            self._check_cancel()
            if self.stop_requests:
                raise ModelError(403, 'No automatic replay of scheduled requests')
            if not self.charge(retry):
                self.failure = 'budget'
                raise ModelError(403, 'Daily scheduler call budget reached')
            self.sent = False
            try:
                return super()._send_once(token, kind)
            except providers.HTTPStatusError as exc:
                if (exc.status != 429 or self.files.changed or self._response_started
                        or self.retries >= self.spec['retries']):
                    self.stop_requests = True
                    raise ModelError(exc.status, exc.body) from None
                retry = True
                self.retries += 1
                self._sleep(max(2 ** self.retries, exc.retry_after or 0))
            except (Cancelled, ModelError):
                raise
            except Exception:
                self.stop_requests = True
                self.failure = 'unknown'
                raise ModelError(0, 'Scheduled request outcome unknown') from None

    def execute(self):
        with self._session_lock():
            root = check_project(self.spec)
            cwd = Path(session.info(self.h)['cwd'])
            if self.spec['workspace'] == 'current':
                require(cwd == root, '会话目录已改变')
            else:
                require(cwd.is_relative_to(auth.home().resolve() / 'worktrees') and cwd.resolve() == cwd,
                        '隔离工作目录无效')
            check_instructions(cwd)
            resumed = self.start()
            require(self.cfg.get('workdir') == str(cwd) and self.cfg.get('project_instructions') is not False,
                    '会话目录或信任状态已改变')
            skill = self.spec['skill']
            self.files = Files(cwd, self.spec['access'] == 'write', skill_file(cwd, skill))
            text = self.spec['prompt']
            if skill:
                text = usercommands.expand(cwd, f'/{skill} {text}')
                require(text, 'Skill 已不可用')
            context = session.turn_context(self, cwd, fresh=not resumed or not self.items)
            commit = Snapshots(self.h, cwd).checkpoint(text[:80]) if self.files.writable else None
            messages = self.h / 'messages.json'
            records = json.loads(messages.read_text(encoding='utf-8')) if messages.exists() else []
            records.append({'items': len(self.items), 'commit': commit, 'text': text[:4000], 'time': time.time()})
            session._atomic_write_json(messages, records)
            status, _ = self.submit(context + text, clear_cancel=False)
            return self.failure or ('success' if status in ('replied', 'done') else 'failed')


def run(store, rid, spec):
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

    soft = threading.Timer(spec['timeout'], timeout)
    hard = threading.Timer(spec['timeout'] + 5, force_stop)
    soft.daemon = hard.daemon = True
    soft.start()
    hard.start()
    status = 'failed'
    try:
        root = check_project(spec)
        d = conversation(root, spec)
        with store.transaction() as db:
            db.execute('UPDATE runs SET session=? WHERE id=?', (d.name, rid))
        agent = ScheduledTurn(d, spec, lambda retry: store.charge(rid, retry))
        if not expired.is_set():
            status = agent.execute()
    except SessionBusy:
        status = 'busy'
        if spec['busy'] == 'wait' and not expired.is_set():
            with store.transaction() as db:
                db.execute("UPDATE runs SET status='queued',started=NULL WHERE id=?", (rid,))
            return
    except Exception:
        # Provider exceptions can contain private request data. Details belong only to the session.
        status = 'failed'
    finally:
        soft.cancel()
        hard.cancel()
    store.finish(rid, 'timeout' if expired.is_set() else status)
