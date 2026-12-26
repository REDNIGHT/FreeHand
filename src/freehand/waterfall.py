"""Project waterfall lanes: empty tree nodes own ordering; conversations own execution state."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import queue
import threading
import time

from freehand import checkout_draft, checkout_guard, conversation_tree, gitflow, hgflow, hgshares
from freehand import project_access, session, tree_delete, vcs, waterfall_checkout, workbench
from freehand.runtime import auth
from freehand.workbench import WorkbenchError, require

RUN = '''开始执行。请按本对话中已经确认的方案动手实现，不再重新讨论方案。

要求：
- 只实现已确认的方案；遇到方案没覆盖或与现状矛盾的地方，先停下说明，不要自行扩大范围。
- 完成后说明改了什么、怎么验证的；如果有未完成的部分，明确列出。'''
FILE = 'waterfall.json'
STAGES = {'prep': 0, 'queued': 1, 'running': 2, 'stopped': 2, 'done': 3}
STALE = 'Flow changed. Refresh and try again. 流已变化，请刷新后重试。'


def task_state(row):
    return {k: row[k] for k in ('stage', 'run', 'queued_at', 'stop') if k in row}


def load_task(folder):
    try:
        state = json.loads((folder / FILE).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise WorkbenchError(f'Cannot read {folder / FILE}: {exc}', 409) from exc
    require(isinstance(state, dict) and isinstance(state.get('stage'), str) and state['stage'] in STAGES
            and isinstance(state.get('run'), str) and 'queued_at' in state,
            f'Invalid waterfall.json: {folder.name}', 409)
    return task_state(state)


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
                            held=False, order=[])

    return {'id': conversation_tree.layout(projects=[path], edit=register).created_id}


class Waterfall:
    def __init__(self, hub):
        self.hub = hub
        self.lock = threading.RLock()
        self.events = ThreadPoolExecutor(max_workers=1, thread_name_prefix='waterfall')
        self.active = {}  # Flow -> scheduler-owned conversation, or None while waiting for a manual turn.
        self.pending = {}
        self.problems = {}  # A scheduling error must remain visible even if writing the tree failed.
        self.listeners = set()
        if (auth.home() / 'conversation-tree.json').is_file():
            self.recover()

    def close(self):
        self.events.shutdown(wait=True)

    def recover(self):
        tree = conversation_tree.layout()
        for fid, node in tree.empty_nodes.items():
            if 'flow' not in node:
                continue
            for row in self.rows(tree, fid, archived=True):
                if row['stage'] == 'running':
                    c = self.hub.controller(row['id'])
                    if not c.locked_elsewhere():
                        self.change(node['project'], fid, row, 'stopped', held=True, stop={'reason': 'restart'})

    def rows(self, tree, fid, *, archived=False):
        flow = tree.empty_nodes[fid]['flow']
        order = {sid: index for index, sid in enumerate(flow['order'])}
        rows = []
        for sid in tree.children.get(fid, []):
            info = tree.nodes.get(sid)
            if not info or sid in tree.empty_nodes or (info.get('archived') and not archived):
                continue
            state = self.pending[sid] if sid in self.pending else load_task(info['path'])
            if state is None:
                continue
            rows.append(dict(id=sid, title=info.get('title') or '', **state))
        return sorted(rows, key=lambda r: (STAGES[r['stage']], order.get(r['id'], len(order)),
                                           tree.nodes[r['id']]['created']))

    def task_info(self, sid):
        with self.lock:
            tree = conversation_tree.layout()
            fid = tree.parents.get(sid)
            node = tree.empty_nodes.get(fid, {})
            require('flow' in node, STALE, 409)
            archived = tree.nodes[sid].get('archived')
            rows = self.rows(tree, fid, archived=archived)
            row = next((r for r in rows if r['id'] == sid), None)
            require(row, STALE, 409)
            stage = 'archive' if archived else row['stage']
            result = dict(flow=fid, title=node['title'], stage=stage, run=row['run'], queued_at=row['queued_at'])
            if stage == 'stopped':
                result['stop'] = row.get('stop')
            if stage == 'queued':
                queue = [r['id'] for r in rows if r['stage'] == 'queued']
                result['position'] = queue.index(sid) + 1
            return result

    def snapshot(self, path):
        with self.lock:
            tree = conversation_tree.layout()
            flows = []
            for fid, node in tree.empty_nodes.items():
                if node['project'] != path or 'flow' not in node:
                    continue
                flow = dict(id=fid, title=node['title'], **node['flow'], active=fid in self.active,
                            problem=self.problems.get(fid), archived=[])
                try:
                    flow['rows'] = self.rows(tree, fid)
                except WorkbenchError as exc:
                    flow.update(rows=[], problem=str(exc))
                if flow['problem'] and not flow['active']:
                    flow['held'] = True
                flows.append(flow)
        archives = {f['worktree']: f['archived'] for f in flows}
        for info in tree.nodes.values():
            if info.get('archived') and session.project_path(info) == path and info.get('cwd') in archives:
                archives[info['cwd']].append(dict(id=info['id'], title=info.get('title') or '', stage='archive'))
        flows.sort(key=lambda f: (f['worktree'] != path, f['created']))
        return {'flows': flows}

    def updates(self, path):
        # Only send execution transitions. Reading the checkout history is an explicit panel action.
        inbox = queue.Queue()
        with self.lock:
            self.listeners.add(inbox)
        try:
            while True:
                data = self.snapshot(path)
                yield data
                if not any(f['active'] for f in data['flows']):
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

    def notify(self, path):
        for inbox in self.listeners:
            inbox.put(path)

    def save(self, c, state):
        sid = c.dir.name
        stage = state['stage'] if state else None
        with c.lock:
            if c.busy or c.elsewhere:
                # The running agent holds the session lock. Register now, persist at its idle boundary.
                if sid not in self.pending:
                    self.on_idle(c, self.flush, sid)
                self.pending[sid] = state
            else:
                with c.session_lock():
                    if state is None:
                        # A promoted conversation may have no messages to keep it visible yet.
                        session.set_flag(c.dir, 'keep_empty', True)
                        (c.dir / FILE).unlink(missing_ok=True)
                    else:
                        session._atomic_write_json(c.dir / FILE, state)
                self.pending.pop(sid, None)
                readonly = stage in ('prep', 'queued')
                if stage and bool(c.agent.cfg.get('read_only')) != readonly:
                    c.configure('read_only', readonly)
            c.waterfall_stage = stage
            c.emit({'type': 'waterfall', 'stage': stage})

    def flush(self, sid, result):
        with self.lock:
            if sid not in self.pending:
                return
            state = self.pending.pop(sid)
            try:
                self.save(self.hub.controller(sid), state)
            except Exception as exc:
                tree = conversation_tree.layout()
                fid = tree.parents.get(sid)
                if 'flow' not in tree.empty_nodes.get(fid, {}):
                    raise
                self.pending[sid] = state
                self.fail(tree.empty_nodes[fid]['project'], fid, exc)

    def change(self, path, fid, row, stage, *, held=None, stop=None, anchor=None, after=False):
        sid = row['id']
        tree = conversation_tree.layout()
        node_for(tree, fid, path)
        rows = self.rows(tree, fid, archived=True)
        if anchor:
            require(stage == row['stage'] and anchor != sid and any(
                r['id'] == anchor and STAGES[r['stage']] == STAGES[stage] for r in rows), STALE, 409)
        elif row['stage'] != stage:
            state = dict(stage=stage, run=row['run'], queued_at=time.time() if stage == 'queued' else None)
            if stop:
                state['stop'] = stop
            self.save(self.hub.controller(sid), state)
        ids = [r['id'] for r in rows if r['id'] != sid]
        if anchor:
            pos = ids.index(anchor) + int(after)
        elif STAGES.get(row['stage']) == STAGES[stage] and not tree.nodes[sid].get('archived'):
            pos = next(i for i, item in enumerate(rows) if item['id'] == sid)
        else:
            pos = sum(r['id'] != sid and STAGES[r['stage']] <= STAGES[stage] for r in rows)
        ids.insert(pos, sid)

        def update(layout):
            saved = node_for(layout, fid, path)['flow']
            saved['order'] = ids
            if held is not None:
                saved['held'] = held
            layout.dirty = True

        conversation_tree.layout(edit=update)
        for other in rows:
            if other['stage'] == 'queued' and (anchor or other['id'] != sid):
                c = self.hub.controllers.get(other['id'])
                if c and c.listeners:
                    c.emit({'type': 'waterfall_queue'})

    def create(self, path, fid, flow, data):
        root = Path(path)
        choices = checkout_draft.choices(root)
        target = next((w for w in choices['worktrees'] if w['path'] == flow['worktree']), None)
        require(target, checkout_draft.STALE, 409)
        binding = dict(action='use', path=target['path'], identity=target['identity'], cwd=path,
                       vcs=flow['vcs'], target='')
        c = self.hub.create(root, binding, parent=fid, flow_task=True)
        run = RUN
        if data.get('merge'):
            session.set_title(c.dir, '合并对话')
            run = '请按本对话中已确认的来源、目标与冲突处理方案执行合并。若尚未确认，请先停下说明。不要推送。'
        self.change(path, fid, dict(id=c.dir.name, stage=None, queued_at=None, run=run), 'prep')
        return {'id': c.dir.name}

    def on_idle(self, c, callback, *args):
        # Listeners can run inside Controller.lock. Do not acquire another lock on the turn thread.
        result = {}

        def listen(event):
            if event['type'] == 'turn_end' and not result:
                result.update(status=event.get('status'), summary=str(event.get('summary') or '')[:300])
            if event['type'] == 'idle' or (event['type'] == 'external' and event['done']):
                c.listeners.remove(listen)
                self.events.submit(callback, *args, result)

        c.listeners.append(listen)
        return listen

    def advance(self, path, fid, *, start=False):
        tree = conversation_tree.layout()
        flow = node_for(tree, fid, path)['flow']
        rows = self.rows(tree, fid)
        if not start and (flow['held'] or fid not in self.active):
            return
        row = next((r for r in rows if r['stage'] == 'queued'), None)
        if not row:
            self.active.pop(fid, None)
            if flow['held']:
                self.hold(path, fid, False)
            return
        for member in rows:
            sid = member['id']
            c = self.hub.controllers.get(sid)
            if not c and workbench.locked(session.sessions_dir() / sid):
                c = self.hub.controller(sid)
            if c:
                with c.lock:
                    if c.busy or c.elsewhere or c.waiting:
                        require(not start, 'Conversation busy. Wait and start again. 本流有对话正忙，请稍后再点。', 409)
                        self.active[fid] = None
                        self.on_idle(c, self.settle, path, fid, None)
                        return
        sid = row['id']
        c = self.hub.controller(sid)
        with c.lock:
            require(not c.busy and not c.elsewhere, 'Conversation busy. 对话正忙。', 409)
            listener = None
            try:
                self.change(path, fid, row, 'running', held=False)
                listener = self.on_idle(c, self.settle, path, fid, sid)
                c.send(row['run'])
            except Exception as exc:
                if listener:
                    c.listeners.remove(listener)
                # No turn started. Keep the original position, queue timestamp and message for a manual retry.
                try:
                    self.save(c, task_state(row))
                finally:
                    self.fail(path, fid, exc, order=flow['order'])
                raise
            self.active[fid] = sid

    def settle(self, path, fid, sid, result):
        with self.lock:
            if fid not in self.active or self.active[fid] != sid:
                return
            try:
                if sid:
                    tree = conversation_tree.layout()
                    flow = node_for(tree, fid, path)['flow']
                    row = next((r for r in self.rows(tree, fid, archived=True) if r['id'] == sid), None)
                    require(row, STALE, 409)
                    status = result.get('status')
                    if flow['held'] or status not in ('replied', 'done'):
                        reason = 'interrupted' if status in (None, 'interrupted', 'cancelled') else 'failed'
                        stop = dict(reason='paused' if flow['held'] else reason, detail=result.get('summary', ''))
                        self.change(path, fid, row, 'stopped', held=True, stop=stop)
                        del self.active[fid]
                        return
                    self.change(path, fid, row, 'done')
                self.advance(path, fid)
            except Exception as exc:
                if fid in self.active:
                    self.fail(path, fid, exc)
            finally:
                self.notify(path)

    def fail(self, path, fid, exc, *, order=None):
        sid = self.active.pop(fid, None)
        self.problems[fid] = str(exc) or type(exc).__name__
        try:
            self.hold(path, fid, True, order=order)
        except Exception as error:
            self.problems[fid] += f'\n{error}'
        if sid:
            try:
                c = self.hub.controller(sid)
                state = load_task(c.dir)
                if state and state['stage'] == 'running':
                    state.update(stage='stopped', stop=dict(reason='failed', detail=self.problems[fid]))
                    self.save(c, state)
            except Exception as error:
                self.problems[fid] += f'\n{error}'
        self.notify(path)

    def hold(self, path, fid, held, *, order=None):
        def update(tree):
            flow = node_for(tree, fid, path)['flow']
            flow['held'] = held
            if order is not None:
                flow['order'] = order
            tree.dirty = True
        conversation_tree.layout(edit=update)

    def action(self, action, data):
        root = self.hub.folder(data.get('path'))
        require(project_access.listed(self.hub, root), 'Choose a listed project. 请选择项目。')
        path = str(root)
        if action == 'options':
            return options(root)
        if action == 'versions':
            heads = data.get('heads')
            require(isinstance(heads, dict), STALE)
            tree = conversation_tree.layout()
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
                return add(root, data)
        with self.lock:
            fid = data.get('flow')
            tree = conversation_tree.layout()
            flow = node_for(tree, fid, path)['flow']
            if action == 'create':
                return self.create(path, fid, flow, data)
            if action == 'preview':
                return tree_delete.preview(self.hub, fid, flow=Path(flow['worktree']))
            if action in ('switch-options', 'switch'):
                require(fid not in self.active, waterfall_checkout.BUSY, 409)
                with self.hub.workbench.lock:
                    choices = options(root)
                    if action == 'switch-options':
                        return {'worktrees': waterfall_checkout.available(tree, fid, choices)}
                    waterfall_checkout.switch(self.hub, tree, fid, flow, root, choices, data)
            elif action == 'delete':
                require(fid not in self.active, 'Pause this flow first. 请先暂停本流。', 409)
                if data.get('confirmation'):
                    with self.hub.workbench.lock:
                        tree_delete._remove_checkout(self.hub, fid, data['confirmation'], flow=Path(flow['worktree']))
                children = self.rows(tree, fid, archived=True)
                conversation_tree.layout(node=dict(project=path, id=fid, action='delete', revision=tree.revision))
                self.problems.pop(fid, None)
                # Promoted children are ordinary conversations. Keep their read-only setting, not the queue lock.
                for child in children:
                    self.save(self.hub.controller(child['id']), None)
            elif action == 'start':
                require(fid not in self.active, 'Already running. 本流已在运行。', 409)
                self.advance(path, fid, start=True)
                self.problems.pop(fid, None)
            elif action == 'pause':
                require(fid in self.active, STALE, 409)
                self.hold(path, fid, True)
                sid = self.active.pop(fid)
                if sid:
                    c = self.hub.controller(sid)
                    c.interrupt()
                    row = next(r for r in self.rows(tree, fid, archived=True) if r['id'] == sid)
                    self.change(path, fid, row, 'stopped', held=True, stop={'reason': 'paused'})
            else:
                sid = data.get('id')
                row = next((r for r in self.rows(tree, fid, archived=True) if r['id'] == sid), None)
                if (not row and action == 'move' and data.get('stage') == 'prep'
                        and tree.nodes.get(sid, {}).get('archived')):
                    require(tree.nodes[sid]['cwd'] == flow['worktree'],
                            'Choose the matching worktree. 请拖回对话所在的工作树。', 409)
                    # Ordinary archived conversations have no stage or flow parent yet. Keep their checkout.
                    conversation_tree.layout(edit=lambda t: t.move(sid, fid, 'inside', path, restore=True))
                    row = dict(id=sid, stage=None, queued_at=None, run=RUN)
                require(row and row['stage'] != 'running', STALE, 409)
                if action == 'edit':
                    run = data.get('run')
                    require(isinstance(run, str) and run.strip(), 'Enter a message. 请填写执行消息。')
                    self.save(self.hub.controller(sid), dict(task_state(row), run=run.strip()))
                elif action == 'move':
                    stage = data.get('stage')
                    require(stage in ('prep', 'queued', 'done') or (stage == 'stopped' and data.get('anchor')),
                            'Invalid stage. 不能移到执行中。')
                    self.change(path, fid, row, stage, anchor=data.get('anchor'), after=data.get('after') is True)
                else:
                    raise WorkbenchError('Unknown waterfall action.')
            self.notify(path)
            return {'ok': True}
