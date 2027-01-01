"""Project workflow lanes: empty tree nodes own ordering; conversations own execution state."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
import json
import queue
import shutil
import threading
import time

from freehand import checkout_draft, checkout_guard, conversation_branch, conversation_tree, gitflow, hgflow, hgshares
from freehand import conflicts, project_access, session, task_panel, tree_delete, vcs, workflow_checkout, workbench
from freehand.extensions import flow_handoff, flow_memory
from freehand.runtime import auth, osutil
from freehand.workbench import WorkbenchError, require

RUN = '''开始执行。请按本对话中已经确认的方案动手实现，不再重新讨论方案。

要求：
- 只实现已确认的方案；遇到方案没覆盖或与现状矛盾的地方，先停下说明，不要自行扩大范围。
- 完成后说明改了什么、怎么验证的；如果有未完成的部分，明确列出。'''
RESUME = '继续执行未完成的任务'
FILE = 'waterfall.json'
MANAGER_COMMANDS = {'wait', 'dispatch', 'worktree'}
STAGES = {'prep': 0, 'queued': 1, 'running': 2, 'stopped': 2, 'done': 3}
STALE = 'Flow changed. Refresh and try again. 流已变化，请刷新后重试。'
ARCHIVE_BUSY = 'Wait for the conversation to finish or stop it before archiving.'


def task_state(row):
    keys = ('stage', 'run', 'auto_commit', 'queued_at', 'stop', 'awaiting_reply', 'started_at')
    return {k: row[k] for k in keys if k in row}


def stage_state(row, stage):
    state = dict(stage=stage, run=row['run'], queued_at=time.time() if stage == 'queued' else None)
    if 'auto_commit' in row:
        state['auto_commit'] = row['auto_commit']
    return state


def task_row(rows, sid):
    row = next((r for r in rows if r['id'] == sid), None)
    require(row, STALE, 409)
    return row


def pin_time(tree, row):
    # Keep pins out of the execution state and its ordering.
    return tree.nodes[row['id']].get('flow_pinned_at', 0) if row['stage'] == 'prep' else 0


def is_unpinned_task(folder, info=None):
    # Scheduled wakes check the saved binding before opening a controller.
    return (folder / FILE).is_file() and not (info or session._header(folder)).get('flow_pinned_at')


def ordered_ids(tree, fid, rows):
    # Keep archived IDs registered even when there is no readable task file to reinsert on restore.
    ids = dict.fromkeys(r['id'] for r in rows)
    for sid in tree.empty_nodes[fid]['flow']['order']:
        if tree.nodes.get(sid, {}).get('archived'):
            ids.setdefault(sid)
    return list(ids)


def load_task(folder):
    try:
        state = json.loads((folder / FILE).read_text(encoding='utf-8'))
    except FileNotFoundError:
        if conversation_tree.registered_archive(session._header(folder)):
            raise WorkbenchError(f'Cannot read {folder / FILE}', 409) from None
        return None
    except (OSError, ValueError, RecursionError) as exc:
        raise WorkbenchError(f'Cannot read {folder / FILE}: {exc}', 409) from exc
    require(isinstance(state, dict) and isinstance(state.get('stage'), str) and state['stage'] in STAGES
            and isinstance(state.get('run'), str) and state['run'].strip() and 'queued_at' in state
            and isinstance(state.get('auto_commit', True), bool)
            and ('started_at' not in state or type(state['started_at']) in (int, float)),
            f'Invalid {FILE}: {folder.name}', 409)
    return task_state(state)


def task_busy(c):
    return c.busy or c.stopping or c.elsewhere or c.wait_message or c.waiting or c.shell_proc is not None


def waiting_for_idle(c):
    # Let Controller.watch observe the release even if the other process writes no journal entry.
    if not c.busy and not c.elsewhere and c.locked_elsewhere():
        c.elsewhere = True
    return c.busy or c.elsewhere


def set_archived(info, on, *, save_task=None):
    if bool(info.get('archived')) == on:
        return
    folder = info['path']
    state = load_task(folder)
    if on:
        if state:
            require(state['stage'] != 'running' and not workbench.locked(folder), ARCHIVE_BUSY, 409)
        if not save_task:
            from freehand.scheduler import revoke
            revoke(folder.name)
    # Clear scheduling state before making a restored conversation visible to advance().
    if state:
        prep = stage_state(state, 'prep')
        if save_task:
            save_task(prep)
        else:
            # The conversation CLI has no live controller to switch input modes.
            path = folder / 'config.json'
            config = workbench.read_json(path)
            require(config, f'Cannot read {path}', 409)
            config.update(read_only=not on, input_locked=on)
            session._atomic_write_json(path, config)
            session._atomic_write_json(folder / FILE, prep)
    session.set_flag(folder, 'archived', on)


def sync_archive(c, info=None):
    # A peer can move a task even when its controller was already open here.
    if not c.workflow_stage or c.busy:
        return
    stage = (load_task(c.dir) or {}).get('stage')
    if not stage:
        return
    if info is None:
        info = workbench.read_json(c.dir / 'session.json')
    if not info:
        return
    archived = bool(info.get('archived'))
    if c.workflow_stage != stage or archived != bool(c.agent.cfg.get('input_locked')):
        c.workflow_stage = stage
        c.agent.cfg.update(input_locked=archived, read_only=not archived and stage in ('prep', 'queued'))
        c.agent.load_prompt()


def sync_read_only(c):
    # A move never changes a turn in progress. A new send can beat the idle notification.
    if not c.workflow_stage or c.agent.cfg.get('input_locked'):
        return True
    readonly = c.workflow_stage in ('prep', 'queued')
    if bool(c.agent.cfg.get('read_only')) != readonly:
        if c.busy or c.elsewhere:
            return False
        c.configure('read_only', readonly)
    return True


def stop_reason(status, detail):
    if status in ('replied', 'done'):
        return None
    reason = 'interrupted' if status in (None, 'interrupted', 'cancelled') else 'failed'
    return dict(reason=reason, detail=detail)


def recorded_stop(c, row):
    # The marker may belong to a previous execution of the same conversation.
    marker = workbench.read_json(c.dir / '.state' / 'workbench.json')
    if row.get('started_at') and marker.get('time', 0) >= row['started_at']:
        return stop_reason(marker.get('outcome'), marker.get('summary', ''))
    return {'reason': 'restart'}


def queue_reply(c, *, pending):
    # Keep this under the controller lock: the next dispatch can start as soon as the turn becomes idle.
    state = load_task(c.dir)
    require(state, STALE, 409)
    if pending:
        state['awaiting_reply'] = True
    else:
        state.pop('awaiting_reply', None)
    session._atomic_write_json(c.dir / FILE, state)


def input_locked(c):
    if c.workflow_stage == 'queued' or (c.workflow_stage == 'done' and c.workbench):
        flow = conversation_tree.task_flow(c.dir.name)
        if c.workflow_stage == 'queued' and not flow['held']:
            return True
        return bool(c.workbench and c.workbench.hub.workflow.uses_worktree(Path(flow['worktree'])))
    return c.workflow_stage == 'running'


def history(flow):
    root = Path(flow['worktree'])
    if flow['vcs'] == 'git':
        return gitflow.history(root)
    return [dict(node=r['node'], parents=[p for p in r['parents'] if p.strip('0')], time=r['date'][0],
                 author=r['user'], message=r['desc']) for r in hgflow.history(root, checkout=True)]


def head(flow):
    root = Path(flow['worktree'])
    if flow['vcs'] == 'hg':
        return hgflow.current(root)['node'].strip() if root.is_dir() else ''
    return gitflow._try(root, 'rev-parse', '--verify', 'HEAD')


def node_for(tree, fid, path):
    tree.require_empty(fid, path)
    node = tree.empty_nodes[fid]
    require('flow' in node, STALE, 409)
    return node


def options(root):
    data = checkout_draft.choices(root)
    require(data.get('repo'), 'Choose a Git or Hg repository. 请选择 Git 或 Hg 仓库。')
    if data['vcs'] == 'hg':
        for row in data['worktrees']:
            if not row.get('unregistered') or row.get('selectable'):
                row.update(hgflow.current(Path(row['path'])))
    data['worktrees'] = [r for r in data['worktrees'] if r.get('identity') and 'node' in r]
    return data


def add(root, data):
    choices = options(root)
    source = next((r for r in choices['worktrees'] if r['path'] == data.get('source')), None)
    require(source and source['identity'] == data.get('identity'), checkout_draft.STALE, 409)
    target = Path(source['path'])
    name = data.get('directory')
    branch = source['branch']
    if name is not None:
        require(checkout_guard.valid_directory(name), 'Choose a single directory name. 请输入单层目录名。')
        require(source['node'] == data.get('node'), checkout_draft.STALE, 409)
        if choices['vcs'] == 'git':
            target = gitflow.new_worktree(root, data.get('branch'), source['node'], directory=name)
            branch = data['branch']
        else:
            with hgshares.writing(target) as (main, records):
                target = hgshares.create(target, main, records, data, directory=name)
            branch = hgflow.current(target)['branch']
    path = str(root)

    def register(tree):
        require(all(n.get('flow', {}).get('worktree') != str(target) for n in tree.empty_nodes.values()),
                'This worktree already has a flow. 该工作树已有流。', 409)
        tree.edit_empty({'project': path, 'action': 'create'})
        node = tree.empty_nodes[tree.created_id]
        node['title'] = target.name
        node['flow'] = dict(worktree=str(target), branch=branch, vcs=choices['vcs'], created=time.time(),
                            held=False, order=[], aiWorktree=False)

    return {'id': conversation_tree.layout(projects=[path], edit=register).created_id}


@contextmanager
def reservation(key, *, shared=False):
    # A stable inode survives JSON replacement; closing the service or exiting releases the claim.
    folder = auth.home() / 'locks'
    folder.mkdir(exist_ok=True)
    name = hashlib.sha256(os.fsencode(os.path.normcase(str(key)))).hexdigest()
    with (folder / f'flow-{name}.lock').open('a+') as stream:
        try:
            osutil.lock(stream, exclusive=not shared, blocking=False)
        except BlockingIOError:
            yield False
        else:
            yield True


@dataclass
class FlowProblem:
    message: str
    source: str


@dataclass
class ActiveFlow:
    worktree: Path
    sid: str | None = None  # The worktree stays in use while waiting for the queue head.
    locks: ExitStack = field(default_factory=ExitStack)


class Workflow:
    def __init__(self, hub):
        self.hub = hub
        self.lock = threading.RLock()
        self.active: dict[str, ActiveFlow] = {}
        self.pending = set()
        # A scheduling error must remain visible even if writing the tree failed.
        self.problems: dict[str, FlowProblem] = {}
        self.listeners = set()

    @contextmanager
    def modifying(self, fid):
        # Take the flow claim before reading the order. Only the owner can edit a live queue.
        with ExitStack() as locks:
            if fid and fid not in self.active:
                require(locks.enter_context(reservation(fid)), STALE, 409)
            yield locks

    def uses_worktree(self, root: Path) -> bool:
        # Workbench callers already hold their own lock; never wait for the scheduler in reverse order.
        if any(run.worktree == root for run in list(self.active.values())):
            return True
        with reservation(root, shared=True) as free:
            return not free

    def release(self, fid):
        run = self.active.pop(fid, None)
        if run:
            run.locks.close()

    def close(self):
        with self.lock:
            for fid in list(self.active):
                self.release(fid)
            self.pending.clear()

    def layout(self, *, background=False, **changes):
        # Explicit edits must never mistake filtered-out tasks for an empty flow.
        unloaded = session.unloaded_projects() if background else {}
        found = self.hub.sidebar_index.read(lambda s: s.get('interactive') and session.project_path(s) not in unloaded)
        return conversation_tree.layout(found, require_flows=True, **changes)

    def recover(self):
        if not (auth.home() / 'conversation-tree.json').is_file():
            return
        with self.lock:
            try:
                tree = self.layout(background=True)
            except WorkbenchError:
                return  # The board reports the unreadable layout; unrelated sessions can still open.
            for fid, node in tree.empty_nodes.items():
                if 'flow' not in node:
                    continue
                try:
                    self.recover_running(tree, fid)
                except WorkbenchError:
                    # snapshot() reports the bad task on this lane until the user repairs it.
                    continue

    def recover_running(self, tree, fid, *, claimed=False):
        rows = self.rows(tree, fid)
        for row in rows:
            if row['stage'] != 'running':
                continue
            c = self.hub.controller(row['id'])
            with c.lock, ExitStack() as locks:
                if waiting_for_idle(c):
                    continue
                # Start already owns the flow. A refresh or restart can race the previous owner's idle callback.
                if not claimed and not locks.enter_context(reservation(fid)):
                    continue
                if load_task(c.dir) == task_state(row):
                    self.finish(tree, fid, rows, row, recorded_stop(c, row), pause=True)
        return rows

    def rows(self, tree, fid, *, include_archived=()):
        flow = tree.empty_nodes[fid]['flow']
        order = {sid: index for index, sid in enumerate(flow['order'])}
        rows = []
        for sid in tree.children.get(fid, []):
            info = tree.nodes.get(sid)
            if sid in tree.empty_nodes:
                continue
            if info and info.get('archived') and sid not in include_archived:
                continue
            state = load_task(info['path']) if info else None
            if state is None:
                # Trash and unloaded projects keep their order. A missing task file in a live session is not trash.
                if sid in order:
                    folder = session.sessions_dir() / sid
                    if info or (folder.is_dir() and not (folder / FILE).is_file()):
                        raise WorkbenchError(f'Cannot read {folder / FILE}', 409)
                continue
            if state.get('awaiting_reply'):
                c = self.hub.controllers.get(sid)
                state['blocked'] = not (c and (c.busy or c.elsewhere) or workbench.locked(info['path']))
            rows.append(dict(id=sid, title=info.get('title') or '', **state))
        return sorted(rows, key=lambda r: (STAGES[r['stage']], order.get(r['id'], len(order)),
                                           tree.nodes[r['id']]['created']))

    def task_info(self, sid):
        with self.lock:
            tree = self.layout()
            fid = tree.parents.get(sid)
            node = tree.empty_nodes.get(fid, {})
            require('flow' in node, STALE, 409)
            archived = tree.nodes[sid].get('archived')
            rows = self.rows(tree, fid, include_archived=(sid,))
            row = task_row(rows, sid)
            stage = 'archive' if archived else 'pinned' if pin_time(tree, row) else row['stage']
            result = dict(flow=fid, title=node['title'], stage=stage, run=row['run'], queued_at=row['queued_at'])
            result['auto_commit'] = row.get('auto_commit', True)
            result['aiWorktree'] = node['flow'].get('aiWorktree') is True
            if stage == 'stopped':
                result['stop'] = row.get('stop')
            if stage == 'queued':
                queue = [r['id'] for r in rows if r['stage'] == 'queued']
                result['position'] = queue.index(sid) + 1
                if row.get('blocked'):
                    result.update(blocked=True, held=node['flow']['held'])
            return result

    def snapshot(self, path, *, refresh=False, current=None):
        with self.lock:
            tree = self.layout(background=True)
            if refresh:
                self.refresh(tree, path)
            flows = []
            for fid, node in tree.empty_nodes.items():
                if node['project'] != path or 'flow' not in node:
                    continue
                active = fid in self.active or self.uses_worktree(Path(node['flow']['worktree']))
                problem = self.problems.get(fid)
                flow = dict(id=fid, title=node['title'], **node['flow'], active=active,
                            problem=problem.message if problem else None, archived=[])
                flow.pop('last_execution', None)
                try:
                    rows = self.rows(tree, fid)
                    if refresh and not active and any(r['stage'] == 'running' for r in rows):
                        self.recover_running(tree, fid)
                        flow.update(held=node['flow']['held'], order=node['flow']['order'])
                        rows = self.rows(tree, fid)
                    if active and not any(r['stage'] == 'running' for r in rows):
                        head = next((r for r in rows if r['stage'] == 'queued'), None)
                        if head and head.get('blocked') is False:
                            head['waiting'] = True
                    rows.sort(key=lambda r: pin_time(tree, r), reverse=True)
                    flow['rows'] = [dict(r, stage='pinned') if pin_time(tree, r) else r for r in rows]
                except WorkbenchError as exc:
                    flow.update(rows=[], problem=str(exc))
                    if tree.parents.get(current) == fid:
                        current = None  # state() would reread the bad task outside this lane's error boundary.
                flow['watching'] = flow['active'] or any(
                    r['stage'] == 'running' or (r['stage'] == 'queued' and (flow['held'] or r.get('blocked') is False))
                    for r in flow['rows'])
                if flow['problem'] and not flow['active']:
                    flow['held'] = True
                registered = set(flow['order'])
                for sid in tree.children.get(fid, []):
                    info = tree.nodes.get(sid)
                    if info and info.get('archived') and (sid in registered or (info['path'] / FILE).is_file()):
                        flow['archived'].append(dict(id=sid, title=info.get('title') or '', stage='archive'))
                flows.append(flow)
        flows.sort(key=lambda f: (f['worktree'] != path, f['created']))
        result = {'flows': flows}
        c = self.hub.controllers.get(current)
        if c and c.workflow_stage:
            try:
                result['state'] = c.state()
            except WorkbenchError:
                # A refresh must still return the live queue if the open archive has become unreadable.
                if not tree.nodes.get(current, {}).get('archived'):
                    raise
        return result

    def updates(self, path):
        # Queued turns can finish before the flow starts or during a manual pause.
        inbox = queue.Queue()
        with self.lock:
            self.listeners.add(inbox)
        try:
            while True:
                data = self.snapshot(path)
                yield data
                if not any(f['watching'] for f in data['flows']):
                    return
                while True:
                    try:
                        if inbox.get(timeout=15) == path:
                            break
                    except queue.Empty:
                        yield None
        finally:
            with self.lock:
                self.listeners.discard(inbox)

    def notify_watchers(self, path):
        with self.lock:
            for inbox in self.listeners:
                inbox.put(path)

    def notify(self, path, tree=None, client=None):
        self.notify_watchers(path)
        # Idle boards use open conversations. Unsent drafts are not necessarily in the tree.
        for sid, c in list(self.hub.controllers.items()):
            if not c.listeners:
                continue
            info = (tree and tree.nodes.get(sid)) or workbench.read_json(c.dir / 'session.json')
            if session.project_path(info) == path:
                c.emit({'type': 'workflow_changed', 'project': path, 'client': client})

    def write_task(self, c, state):
        # A manual turn must not delay persisting a queue entry or edit.
        if state is not None:
            session._atomic_write_json(c.dir / FILE, state)
        c.workflow_stage = state['stage'] if state else None
        self.sync_mode(c)

    def notify_stage(self, c):
        c.emit({'type': 'workflow', 'stage': c.workflow_stage, 'locked': input_locked(c)})

    def save(self, c, state):
        with c.lock:
            self.write_task(c, state)
            self.notify_stage(c)

    def restore(self, source, target, state, client=None):
        metadata, config = source / 'session.json', source / 'config.json'
        info, cfg = workbench.read_json(metadata), workbench.read_json(config)
        require(info.get('cwd') and info['cwd'] == cfg.get('workdir'), checkout_draft.STALE, 409)
        flow = conversation_tree.flow_for_restore(info)
        cwd = Path(flow['worktree'] if flow else info['cwd'])
        task = source / FILE
        # Do not expose the former queue position or paused turn to the next handoff, even briefly.
        with checkout_guard.binding(cwd, restore=True), ExitStack() as undo:
            undo.callback(workflow_checkout.restore_files, {metadata: info.copy(), config: cfg.copy(), task: state})
            info.pop('flow_pinned_at', None)
            info.pop('archived', None)
            cfg['input_locked'] = False
            if flow:
                workflow_checkout.rebind_restored(source, info, cfg, flow, undo)
                cfg['read_only'] = True
                session._atomic_write_json(task, stage_state(state, 'prep'))
            else:
                # Keep the message as history only; a new flow at the same path does not own it.
                info.pop('tree_parent', None)
                info.update(keep_empty=True, waterfall_run=state['run'])
                task.unlink()
            session._atomic_write_json(config, cfg)
            session._atomic_write_json(metadata, info)
            shutil.move(str(source), str(target))
            undo.pop_all()
        self.notify(session.project_path(info), client=client)

    def archive(self, c, on, client=None):
        def save_task(state):
            # Locking input also pauses any scheduled wake, so reject busy turns before changing the mode.
            if on:
                require(not task_busy(c), ARCHIVE_BUSY, 409)
            c.configure('input_locked' if on else 'read_only', True)
            self.save(c, state)

        with self.lock, self.modifying(conversation_tree.task_flow(c.dir.name)['id']):
            with c.lock:
                info = session.info(c.dir, with_title=False)
                set_archived(info, on, save_task=save_task)
            self.notify(session.project_path(info), client=client)

    def sync_mode(self, c):
        self.pending.discard(c)
        if c.closed:
            return
        if c.workflow_stage:
            if not sync_read_only(c):
                self.pending.add(c)
        else:
            if c.agent.cfg.get('input_locked'):
                c.configure('read_only', True)
            with c.session_lock():
                # A promoted conversation may have no messages to keep it visible yet.
                session.set_flag(c.dir, 'keep_empty', True)
                (c.dir / FILE).unlink(missing_ok=True)

    def update_flow(self, path, fid, **changes):
        flow, children = conversation_tree.update_flow(path, fid, **changes)
        self.notify_inputs(fid, children, flow)
        return flow

    def notify_inputs(self, fid, children, flow):
        held = flow['held']
        running = not held and fid in self.active
        problem = self.problems.get(fid)
        conflict = bool(held and fid in self.active and problem and problem.source == 'conflict')
        # Ordinary conversations in this checkout can have the same Git panel open.
        for c in list(self.hub.controllers.values()):
            if c.listeners and Path(c.agent.cfg.get('workdir') or c.cwd).is_relative_to(flow['worktree']):
                c.emit(dict(type='workflow_checkout', root=flow['worktree'], active=running, conflict=conflict))
        for sid in children:
            c = self.hub.controllers.get(sid)
            if not c or not c.listeners:
                continue
            if c.workflow_stage == 'queued':
                c.emit({'type': 'workflow_queue', 'locked': not held})
            elif c.workflow_stage == 'done':
                c.emit({'type': 'workflow', 'stage': 'done', 'locked': running})

    def change(self, tree, fid, rows, row, stage, *, held=None, stop=None, anchor=None, after=False):
        sid = row['id']
        if anchor:
            require(anchor != sid and any(
                r['id'] == anchor and STAGES[r['stage']] == STAGES[stage] for r in rows), STALE, 409)
        # A handoff uses these rows again to select the new head.
        pos = rows.index(row)
        rows.pop(pos)
        if anchor:
            pos = next(i for i, r in enumerate(rows) if r['id'] == anchor) + int(after)
        elif STAGES[row['stage']] != STAGES[stage] or tree.nodes[sid].get('archived'):
            pos = sum(STAGES[r['stage']] <= STAGES[stage] for r in rows)
        rows.insert(pos, dict(row, stage=stage))
        self.publish(tree, fid, row, stage, held=held, stop=stop, order=ordered_ids(tree, fid, rows))

    def publish(self, tree, fid, row, stage, *, held, stop, order=None):
        sid = row['id']
        node = tree.empty_nodes[fid]
        changes = dict(held=held, order=order)
        if row['stage'] == stage:
            node['flow'] = self.update_flow(node['project'], fid, **changes)
            return

        state = stage_state(row, stage)
        if stop:
            state['stop'] = stop
        c = self.hub.controller(sid)
        with c.lock:
            if stage == 'running':
                state['started_at'] = c.asked_at if c.busy else time.time()
                changes['starting'] = sid
            if row['stage'] == 'running' and stage == 'done':
                changes['last_execution'] = flow_handoff.completed(c)
            if stage == 'queued':
                require(not (c.stopping or c.elsewhere or c.locked_elsewhere() or c.wait_message
                             or c.shell_proc is not None),
                        'Wait until idle. 仅空闲或正在处理对话时可以排队。', 409)
                if c.busy:
                    state['awaiting_reply'] = True
            # The command may already have replaced row['run']. Roll back the actual saved task, not the request.
            original = load_task(c.dir)
            require(original and original['stage'] == row['stage'], STALE, 409)
            try:
                self.write_task(c, state)
                node['flow'] = self.update_flow(node['project'], fid, **changes)
            except Exception:
                try:
                    self.save(c, original)
                except Exception as exc:
                    self.fail(node['project'], fid, exc)
                    raise
                raise
            # update_flow already notified open completed tasks of the final, unlocked state on pause.
            if stage != 'done' or not held:
                self.notify_stage(c)

    def move(self, tree, fid, rows, row, stage, *, anchor=None, after=False):
        self.change(tree, fid, rows, row, stage, anchor=anchor, after=after)
        active = self.active.get(fid)
        if active and active.sid is None and 'queued' in (row['stage'], stage):
            try:
                self.advance(tree, fid, rows)
            except Exception as exc:
                if fid in self.active:
                    self.fail(tree.empty_nodes[fid]['project'], fid, exc)

    def create(self, path, fid, flow, data, *, session_options=None, run=RUN):
        root = Path(path)
        choices = checkout_draft.choices(root)
        target = next((w for w in choices['worktrees'] if w['path'] == flow['worktree']), None)
        require(target, checkout_draft.STALE, 409)
        cwd = Path(target['path'])
        conversation_branch.check_flow(flow, cwd, conversation_branch.current(cwd))
        binding = dict(action='use', path=target['path'], identity=target['identity'], cwd=path,
                       vcs=flow['vcs'], target='')
        c = self.hub.create(root, binding, parent=fid, flow_task=True, session_options=session_options)
        if data.get('merge'):
            session.set_title(c.dir, '合并对话')
            run = '请按本对话中已确认的来源、目标与冲突处理方案执行合并。若尚未确认，请先停下说明。不要推送。'
        self.save(c, dict(stage='prep', queued_at=None, run=run))

        def register(tree):
            node = node_for(tree, fid, path)
            node['flow']['order'] = ordered_ids(tree, fid, self.rows(tree, fid))
            tree.dirty = True

        self.layout(edit=register)
        return {'id': c.dir.name}

    def ready(self, member, *, start, resuming):
        sid = member['id']
        c = self.hub.controllers.get(sid)
        if not c:
            if not workbench.locked(session.sessions_dir() / sid):
                return True
            c = self.hub.controller(sid)
        with c.lock:
            sync_archive(c)
            sync_read_only(c)
            if member['stage'] in ('prep', 'done') and c.agent.cfg.get('read_only'):
                return True
            busy = f"Conversation busy. 对话正忙，请稍后再试：{member['title'] or sid}"
            require(not c.wait_message and c.shell_proc is None, busy, 409)
            if resuming and c.busy:
                return True
            if waiting_for_idle(c) or c.waiting:
                require(not start, busy, 409)
                return False
            return True

    def advance(self, tree, fid, rows, *, start=False):
        node = tree.empty_nodes[fid]
        path, flow = node['project'], node['flow']
        if not start and (flow['held'] or fid not in self.active):
            return
        visible = [r for r in rows if not tree.nodes[r['id']].get('archived')]
        if start:
            require(not any(r['stage'] == 'running' for r in visible),
                    'Wait for the previous run to finish. 请等待上次执行结束后再启动。', 409)
        row = next((r for r in visible if r['stage'] == 'stopped'), None)
        if not row:
            row = next((r for r in visible if r['stage'] == 'queued'), None)
        if not row:
            if flow['held']:
                flow = self.update_flow(path, fid, held=False)
            self.release(fid)
            self.notify_inputs(fid, tree.children.get(fid, []), flow)
            return
        resuming = row['stage'] == 'stopped'
        # Starting checks the whole flow; an automatic handoff only waits for the next task.
        for member in visible if start else (row,):
            if not self.ready(member, start=start, resuming=resuming and member is row):
                self.active[fid].sid = None
                return
        sid = row['id']
        c = self.hub.controller(sid)
        # Never skip an interrupted head. It may have gone idle since the initial queue snapshot.
        original = load_task(c.dir)
        require(original and original['stage'] == row['stage'], STALE, 409)
        if original.get('awaiting_reply'):
            if not flow['held']:
                self.update_flow(path, fid, held=True)
            self.release(fid)
            require(not start, 'Resolve this interrupted task first. 请先处理已中断的排队对话：'
                    f"{row['title'] or sid}", 409)
            return
        # The checkout is reserved across both checks. Do not hold the controller during repository queries.
        unresolved = False
        try:
            conversation_branch.check_send(c, flow=flow)
            unresolved = hgflow.unresolved(c.cwd) if flow['vcs'] == 'hg' else conflicts.unresolved(c.cwd)
            require(not unresolved,
                    'Unresolved merge conflicts. 请先解决当前工作树中的合并冲突，再继续工作流。', 409)
        except Exception as exc:
            self.fail(path, fid, exc, source='conflict' if unresolved else 'checkout')
            raise
        with c.lock:
            require(not c.stopping, 'Wait for the turn to stop. 请等待当前回合停止后再继续。', 409)
            require((resuming or not c.busy) and not c.elsewhere, 'Conversation busy. 对话正忙。', 409)
            try:
                self.change(tree, fid, rows, row, 'running', held=False)
                if not c.busy:
                    handoff = flow_handoff.snapshot(visible, sid, flow.get('last_execution'))
                    if node['flow'].get('aiWorktree') is True:
                        handoff['aiWorktree'] = True
                    c.send(RESUME if resuming else row['run'], unattended=True, flow_handoff=handoff,
                           flow_auto_commit=row.get('auto_commit', True))
            except Exception as exc:
                # A failed change already rolled back. Only undo a published dispatch that failed to send.
                try:
                    if c.workflow_stage == 'running':
                        self.save(c, original)
                finally:
                    if fid in self.active:
                        self.fail(path, fid, exc, order=flow['order'])
                raise
            self.active[fid].sid = sid

    def finish(self, tree, fid, rows, row, stop, *, pause=False):
        queued = any(r['stage'] == 'queued' for r in rows)
        held = bool(stop) or (pause and queued)
        if row['stage'] == 'running':
            stage = 'stopped' if stop else 'done'
            self.change(tree, fid, rows, row, stage, held=held, stop=stop)
            if fid not in self.active:
                return
        elif held:
            self.update_flow(tree.empty_nodes[fid]['project'], fid, held=True)
        if held or not queued:
            self.release(fid)
            if not held:
                self.notify_inputs(fid, tree.children.get(fid, []), tree.empty_nodes[fid]['flow'])
        else:
            self.active[fid].sid = None

    def settle(self, tree, fid, sid, *, pause=False):
        """Consume only the current turn. A pause or a refresh must not dispatch its successor."""
        c = self.hub.controller(sid)
        with c.lock:
            if not pause and waiting_for_idle(c):
                return None
            result = c.last_turn
            interrupt = pause and c.busy and not result
            if interrupt:
                c.interrupt()

        try:
            rows = self.rows(tree, fid)
        except WorkbenchError:
            # snapshot() reports the damaged file until repaired. Never publish a partial order.
            self.active[fid].sid = None
            rows = None
            try:
                state = load_task(c.dir)
            except WorkbenchError:
                state = None
            row = dict(id=sid, **state) if state else None
        else:
            row = task_row(rows, sid)

        if interrupt:
            stop = {'reason': 'paused'}
        elif result:
            stop = stop_reason(result.get('status'), result.get('summary', ''))
        else:
            stop = recorded_stop(c, row) if row else None
        if rows is None:
            # Settle a readable current task even when the next one is broken.
            path = tree.empty_nodes[fid]['project']
            if row and row['stage'] == 'running':
                self.publish(tree, fid, row, 'stopped' if stop else 'done', held=True, stop=stop)
            else:
                self.update_flow(path, fid, held=True)
            self.release(fid)
            self.notify_watchers(path)
            return None
        self.finish(tree, fid, rows, row, stop, pause=pause)
        return rows

    def settle_before_removal(self, sid):
        # lock_for_removal holds the board and idle conversation until the move to trash completes.
        tree = self.layout()
        fid = tree.parents.get(sid)
        require(fid in self.active and self.active[fid].sid == sid, STALE, 409)
        self.settle(tree, fid, sid)
        self.notify_watchers(tree.empty_nodes[fid]['project'])

    def on_idle(self, c, info):
        """Recheck the current task and head, not the queue as it was when the turn started."""
        fid, path = info['tree_parent'], session.project_path(info)
        with self.lock:
            try:
                if c in self.pending:
                    with c.lock:
                        self.sync_mode(c)
                changed = False
                if fid not in self.active and c.workflow_stage == 'running' and not c.closed:
                    # Startup deferred this task while another process held its session.
                    self.recover_running(self.layout(background=True), fid)
                    changed = True
                elif fid in self.active and self.active[fid].sid in (None, c.dir.name):
                    tree = self.layout(background=True)
                    sid = self.active[fid].sid
                    rows = self.settle(tree, fid, sid) if sid else self.rows(tree, fid)
                    if rows is not None:
                        self.advance(tree, fid, rows)
                        changed = True
                if not c.closed and c.workflow_stage == 'queued':
                    c.emit({'type': 'workflow_queue', 'locked': input_locked(c)})
                    changed = True
                if changed:
                    self.notify_watchers(path)
            except Exception as exc:
                if fid in self.active:
                    self.fail(path, fid, exc)

    def refresh(self, tree, path):
        # A manual refresh may beat the idle callback. Settle now but leave dispatch to the callback.
        for c in list(self.pending):
            if session.project_path(tree.nodes.get(c.dir.name, {})) != path:
                continue
            with c.lock:
                try:
                    self.sync_mode(c)
                except Exception as exc:
                    self.fail(path, tree.parents[c.dir.name], exc)
        for fid, run in list(self.active.items()):
            if run.sid and tree.empty_nodes.get(fid, {}).get('project') == path:
                try:
                    if self.settle(tree, fid, run.sid) is not None:
                        self.notify_watchers(path)
                except Exception as exc:
                    self.fail(path, fid, exc)

    def fail(self, path, fid, exc, *, order=None, source='dispatch'):
        run = self.active.get(fid)
        problem = FlowProblem(str(exc) or type(exc).__name__, source)
        self.problems[fid] = problem
        try:
            self.update_flow(path, fid, held=True, order=order)
        except Exception as error:
            problem.message += f'\n{error}'
        if run and run.sid:
            try:
                c = self.hub.controller(run.sid)
                state = load_task(c.dir)
                if state and state['stage'] == 'running':
                    state.pop('started_at', None)
                    state.update(stage='stopped', stop=dict(reason='failed', detail=problem.message))
                    self.save(c, state)
            except Exception as error:
                problem.message += f'\n{error}'
        self.release(fid)
        self.notify_watchers(path)

    def task_action(self, tree, fid, action, data):
        sid = data.get('id')
        rows = self.rows(tree, fid, include_archived=(sid,))
        row = task_row(rows, sid)
        require(row['stage'] != 'running' or action == 'edit', STALE, 409)
        if action in ('pin', 'unpin'):
            require(row['stage'] == 'prep' and not tree.nodes[sid].get('archived'),
                    'Only prep conversations can be pinned. 只能置顶准备区的对话。', 409)
            c = self.hub.controller(sid)
            with c.lock:
                require(action == 'pin' or not c.wait_message, '请先撤回 /wait 等待消息，再取消置顶。', 409)
                if action == 'unpin':
                    self.hub.scheduler.revoke(sid)
                require(session.set_flow_pin(c.dir, action == 'pin'), STALE, 409)
                c.emit({'type': 'flags', 'state': c.state()})
        elif action == 'edit':
            require(not pin_time(tree, row), 'Pinned conversations do not run. 置顶对话不参与执行。', 409)
            c = self.hub.controller(sid)
            with c.lock:
                state = load_task(c.dir)
                require(state, STALE, 409)
                if 'auto_commit' in data:
                    require(state['stage'] != 'running', STALE, 409)
                    require(isinstance(data['auto_commit'], bool), 'auto_commit must be true or false.')
                    state['auto_commit'] = data['auto_commit']
                else:
                    run = data.get('run')
                    require(isinstance(run, str) and run.strip(), 'Enter a message. 请填写执行消息。')
                    state['run'] = run.strip()
                self.save(c, state)
        elif action == 'move':
            anchor = data.get('anchor')
            require(not pin_time(tree, row) and not (isinstance(anchor, str)
                    and tree.nodes.get(anchor, {}).get('flow_pinned_at')),
                    'Unpin the conversation before moving it. 请先取消置顶再移动。', 409)
            stage = data.get('stage')
            require(not anchor or row['stage'] == stage, STALE, 409)
            require(stage == 'prep' or not tree.nodes[sid].get('archived'), STALE, 409)
            require(stage in ('prep', 'queued', 'done') or (stage == 'stopped' and anchor),
                    'Invalid stage. 不能移到执行中。')
            self.move(tree, fid, rows, row, stage, anchor=anchor, after=data.get('after') is True)

    def delete_flow(self, tree, fid, path, flow, confirmation):
        require(fid not in self.active, 'Pause this flow first. 请先暂停本流。', 409)
        children = self.rows(tree, fid, include_archived=tree.nodes)
        with self.hub.workbench.lock, ExitStack() as locks:
            # Check every task before detaching any, and keep new sends out until the tree is updated.
            controllers = []
            for child in children:
                c = self.hub.controller(child['id'])
                locks.enter_context(c.lock)
                require(not task_busy(c) and not c.locked_elsewhere(),
                        f"对话正忙，请等待完成或停止后再删除流：{child['title'] or child['id']}", 409)
                controllers.append(c)
            if confirmation:
                tree_delete._remove_checkout(self.hub, fid, confirmation, flow=Path(flow['worktree']))
            self.layout(node=dict(project=path, id=fid, action='delete', revision=tree.revision))
            self.problems.pop(fid, None)
            for c in controllers:
                self.save(c, None)
            flow_memory.path(fid).unlink(missing_ok=True)
            task_panel.flow_settings(fid).unlink(missing_ok=True)

    def control(self, tree, fid, action, locks, client=None):
        node = tree.empty_nodes[fid]
        path, flow = node['project'], node['flow']
        if action == 'pause':
            require(fid in self.active, STALE, 409)
            sid = self.active[fid].sid
            if sid:
                self.settle(tree, fid, sid, pause=True)
            else:
                self.update_flow(path, fid, held=True)
                self.release(fid)
            return
        require(fid not in self.active, 'Already running. 本流已在运行。', 409)
        # Hold both claims through handoff and waiting, not just while a single session is busy.
        checkout = Path(flow['worktree'])
        require(locks.enter_context(reservation(checkout)), 'The worktree is busy. Please try again shortly.', 409)
        rows = self.recover_running(tree, fid, claimed=True)
        self.active[fid] = ActiveFlow(checkout, locks=locks.pop_all())
        try:
            self.advance(tree, fid, rows, start=True)
        except Exception:
            if fid in self.active:
                self.release(fid)
                self.notify_inputs(fid, tree.children.get(fid, []), flow)
            self.notify(path, tree, client)
            raise
        self.problems.pop(fid, None)

    def panel(self, project, fid, data):
        action = data.get('action')
        sid = data.get('manager')
        path = str(project)
        flow = conversation_tree.project_flows(path).get(fid)
        require(flow, STALE, 409)
        cwd = Path(flow['worktree'])
        workflow_checkout.check_target(project, cwd, flow['vcs'])
        if action == 'discover':
            # Recheck the displayed recipient: a different conversation may have been pinned since opening.
            with self.lock:
                tree = self.layout()
                node_for(tree, fid, path)
                manager = max(self.rows(tree, fid), key=lambda row: pin_time(tree, row), default=None)
                require(manager and pin_time(tree, manager) and manager['id'] == sid, STALE, 409)
                c = self.hub.controller(sid)
                require(c.cwd == cwd, STALE, 409)
                return task_panel.discover(c, data)
        if action == 'draft':
            current = data.get('session')
            require(current and current in flow['order'], 'Open a conversation in this workflow first.', 409)
            c = self.hub.controller(current)
            with c.lock:
                require(c.workflow_stage and c.cwd == cwd and session._header(c.dir).get('tree_parent') == fid,
                        'Open a conversation in this workflow first.', 409)
                c.check_input()
        report_dir = None
        if action in ('binding', 'refresh') and sid and sid in flow['order']:
            info = conversation_tree.member(sid, path)
            if info.get('tree_parent') == fid and info.get('flow_pinned_at'):
                report_dir = info['path']
        with task_panel.locked():
            return task_panel.files(cwd, task_panel.flow_settings(fid), data, flow=True, report_dir=report_dir)

    def action(self, action, data):
        root = self.hub.folder(data.get('path'))
        require(project_access.listed(self.hub, root), 'Choose a listed project. 请选择项目。')
        path = str(root)
        if action == 'refresh':
            return self.snapshot(path, refresh=True, current=data.get('session'))
        if action == 'options':
            return options(root)
        if action == 'task-counts':
            ids = data.get('flows')
            require(isinstance(ids, list), STALE)
            bindings = conversation_tree.project_flows(path)
            return {fid: task_panel.workflow_summary(Path(flow['worktree']))
                    for fid, flow in bindings.items() if fid in ids}
        if action == 'task-panel':
            try:
                return self.panel(root, data.get('flow'), data)
            except WorkbenchError:
                raise
            except (ValueError, OSError) as exc:
                raise WorkbenchError(str(exc), 409) from None
        if action == 'versions':
            heads = data.get('heads')
            require(isinstance(heads, dict), STALE)
            tree = self.layout()
            changes = {}
            for fid, previous in heads.items():
                flow = node_for(tree, fid, path)['flow']
                try:
                    if not previous or previous != head(flow):
                        changes[fid] = dict(history=history(flow))
                except (OSError, WorkbenchError, vcs.HgError) as exc:
                    changes[fid] = dict(history=[], error=str(exc))
            return changes
        if action == 'add':
            require(session.trust(root) is True, 'Trust this project first. 请先信任该项目。', 409)
            with self.hub.workbench.lock:
                result = add(root, data)
            self.notify(path, client=data.get('client'))
            return result
        fid = data.get('flow')
        with self.lock, self.modifying(None if action in ('memory', 'preview') else fid) as locks:
            tree = self.layout()
            flow = node_for(tree, fid, path)['flow']
            if action == 'memory':
                return flow_memory.operate(fid, root, flow, data)
            if action == 'preview':
                return tree_delete.preview(self.hub, fid, flow=Path(flow['worktree']))
            result = {'ok': True}
            if action == 'ai-worktree':
                enabled = data.get('enabled')
                require(isinstance(enabled, bool), 'enabled must be true or false.')
                conversation_tree.update_flow(path, fid, ai_worktree=enabled)
            elif action == 'create':
                result = self.create(path, fid, flow, data)
            elif action == 'delete':
                self.delete_flow(tree, fid, path, flow, data.get('confirmation'))
            elif action in ('start', 'pause'):
                self.control(tree, fid, action, locks, data.get('client'))
            elif action in ('pin', 'unpin', 'edit', 'move'):
                self.task_action(tree, fid, action, data)
            else:
                raise WorkbenchError('Unknown workflow action.')
            if action == 'edit':
                self.notify_watchers(path)
            else:
                self.notify(path, tree, data.get('client'))
            return result
