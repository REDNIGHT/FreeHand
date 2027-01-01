"""Rebind a flow and its whole conversation subtree without moving files or branches."""
from __future__ import annotations

from contextlib import ExitStack
import json
from pathlib import Path

from freehand import checkout_draft, conversation_branch, conversation_tree, hgshares, session, workbench
from freehand.control_events import ControlError
from freehand.snapshots import Snapshots
from freehand.workbench import WorkbenchError, require

BUSY = 'A child conversation is busy. 子对话正在运行或被占用，不能切换工作树。'
BOUND = 'This worktree already has a flow. 该工作树已有流。'


def available(tree, fid, choices):
    bound = {n['flow']['worktree'] for key, n in tree.empty_nodes.items() if key != fid and 'flow' in n}
    return [w for w in choices['worktrees'] if w['path'] not in bound and not w.get('bare') and not w.get('prunable')]


def members(tree, fid):
    # Folded, archived and temporarily promoted rows still belong to their original parent.
    parents = {**tree.parents, **tree.promoted}
    folders = session.sessions_dir()
    present = set()
    if folders.is_dir():
        for folder in folders.iterdir():
            if not (folder / 'session.json').is_file():
                continue
            sid = folder.name
            present.add(sid)
            if sid not in parents:
                # Ordinary conversations before their first message aren't in all_sessions yet.
                info = session.info(folder, with_title=False)
                if info.get('interactive') and isinstance(info.get('tree_parent'), str):
                    parents[sid] = info['tree_parent']
    children = {}
    for sid, parent in parents.items():
        children.setdefault(parent, []).append(sid)
    stack = [fid]
    result = []
    while stack:
        for sid in children.get(stack.pop(), []):
            require('flow' not in tree.empty_nodes.get(sid, {}),
                    'Move nested flows out first. 请先移出嵌套的流。', 409)
            stack.append(sid)
            if sid in present:
                result.append(sid)
    return sorted(result)


def restore_files(files):
    for path, original in files.items():
        if original is None:
            path.unlink(missing_ok=True)
        elif workbench.read_json(path) != original:
            session._atomic_write_json(path, original)


def _restore(c, cwd, snaps, files):
    restore_files(files)
    if c.cwd != cwd:
        c._use_workdir(cwd, snaps)


def _restore_plan(store, sid, original, paused):
    # A later edit or wake belongs to the scheduler, not to this checkout switch.
    with store._edit(sid) as current:
        if current and current == paused and current['state'] == 'paused' and current['spec'] == original['spec']:
            store._write(sid, original)


def check_target(root, target, kind):
    require(target.resolve() == target and target.is_dir(), checkout_draft.STALE, 409)
    require(session.trust(root) is True and session.trust(target) in (None, True),
            'Trust this project first. 请先信任该项目。', 403)
    if kind == 'git':
        require(target == root or workbench.same_repository(root, target), checkout_draft.STALE, 409)


def rebind_restored(folder, info, config, flow, undo):
    source, target = Path(info['cwd']), Path(flow['worktree'])
    saved = conversation_branch.read(folder, source)
    if source == target and saved.get('branch') == flow['branch']:
        return
    root = Path(session.project_path(info))
    check_target(root, target, flow['vcs'])
    if flow['vcs'] == 'hg':
        require(hgshares.main_root(target) == hgshares.main_root(root), checkout_draft.STALE, 409)
    conversation_branch.check_flow(flow, target, conversation_branch.current(target))
    Snapshots(folder, source).bind_workdir()
    info['cwd'] = config['workdir'] = str(target)
    if target == root:
        info.pop('worktree', None)
    else:
        info['worktree'] = {'branch': flow['branch'], 'base': ''}
    conversation_branch.save(folder, target, flow['branch'], moved_from=source)
    undo.callback(restore_files, {folder / conversation_branch.FILE: saved or None})


def switch(hub, tree, fid, flow, root, choices, data):
    source = flow['worktree']
    require(source == data.get('source') and flow['vcs'] == choices['vcs'], checkout_draft.STALE, 409)
    row = next((w for w in choices['worktrees'] if w['path'] == data.get('target')), None)
    require(row and row['path'] != source and row['identity'] == data.get('identity'), checkout_draft.STALE, 409)
    require(row in available(tree, fid, choices), BOUND, 409)
    target = Path(row['path'])
    check_target(root, target, flow['vcs'])
    ids = members(tree, fid)
    changed = []

    def publish(layout):
        require(layout.revision == tree.revision and members(layout, fid) == ids, checkout_draft.STALE, 409)
        layout.empty_nodes[fid]['flow'].update(worktree=str(target), branch=row['branch'])
        layout.dirty = True

    with ExitStack() as locks:
        # Lock every member before the first write. This includes already-bound and archived conversations.
        for sid in ids:
            c = hub.controller(sid)
            try:
                locks.enter_context(c.lock_for_removal())
                require(not c.wait_message, 'Withdraw /wait before switching. 请先撤回等待消息：'
                        f'{tree.nodes.get(sid, {}).get("title") or sid}', 409)
                locks.enter_context(c.session_lock())
            except ControlError as exc:
                raise WorkbenchError(f'{BUSY} {tree.nodes.get(sid, {}).get("title") or sid}', 409) from exc
            info = session.info(c.dir, with_title=False)
            require(session.project_path(info) == str(root) and info.get('cwd') == str(c.cwd),
                    checkout_draft.STALE, 409)
            hub.workbench._check_switch(c)
            if c.cwd != target:
                changed.append(c)

        def apply(_source, _target, branch):
            # A controller's normal switch emits immediately. Publish only after the tree write succeeds.
            with ExitStack() as undo:
                store = hub.scheduler.store
                for c in changed:
                    sid = c.dir.name
                    plan = store._read(sid)
                    if plan:
                        # The normal pause checks that this is still the plan we can restore.
                        store.change(sid, 'pause', plan['revision'])
                        undo.callback(_restore_plan, store, sid, plan, store._read(sid))
                for c in changed:
                    files = {}
                    for name in ('session.json', 'config.json', conversation_branch.FILE):
                        path = c.dir / name
                        if name == conversation_branch.FILE and not path.exists():
                            files[path] = None
                        else:
                            files[path] = json.loads(path.read_text(encoding='utf-8'))
                            require(isinstance(files[path], dict), f'Invalid {name}. 无法读取对话配置。', 409)
                    undo.callback(_restore, c, c.cwd, c.snaps, files)
                    c._move_workdir(c.cwd, target, branch)
                conversation_tree.layout(edit=publish)
                undo.pop_all()

        if flow['vcs'] == 'hg':
            hgshares.switch(apply, Path(source), Path(source), row)
        else:
            apply(Path(source), target, row['branch'])
        for c in changed:
            c.emit({'type': 'worktree', 'state': c.state()})
