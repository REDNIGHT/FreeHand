"""Rebind a flow and its whole conversation subtree without moving files or branches."""
from __future__ import annotations

from contextlib import ExitStack
import json
from pathlib import Path

from freehand import checkout_draft, conversation_branch, conversation_tree, hgshares, session, workbench
from freehand.control_events import ControlError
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


def _restore(c, cwd, snaps, files):
    for path, original in files.items():
        if original is None:
            path.unlink(missing_ok=True)
        elif workbench.read_json(path) != original:
            session._atomic_write_json(path, original)
    if c.cwd != cwd:
        c._use_workdir(cwd, snaps)


def switch(hub, tree, fid, flow, root, choices, data):
    source = flow['worktree']
    require(source == data.get('source') and flow['vcs'] == choices['vcs'], checkout_draft.STALE, 409)
    row = next((w for w in choices['worktrees'] if w['path'] == data.get('target')), None)
    require(row and row['path'] != source and row['identity'] == data.get('identity')
            and row['node'] == data.get('node') and row['branch'] == data.get('branch'), checkout_draft.STALE, 409)
    require(row in available(tree, fid, choices), BOUND, 409)
    target = Path(row['path'])
    require(target.resolve() == target and target.is_dir(), checkout_draft.STALE, 409)
    require(session.trust(root) is True and session.trust(target) in (None, True),
            'Trust this project first. 请先信任该项目。', 403)
    if flow['vcs'] == 'git':
        require(target == root or workbench.same_repository(root, target), checkout_draft.STALE, 409)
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
                locks.enter_context(c.session_lock())
            except ControlError as exc:
                raise WorkbenchError(f'{BUSY} {tree.nodes.get(sid, {}).get("title") or sid}', 409) from exc
            info = session.info(c.dir, with_title=False)
            require(session.project_path(info) == str(root) and info.get('cwd') == str(c.cwd),
                    checkout_draft.STALE, 409)
            hub.workbench._check_switch(c)
            if c.cwd != target:
                changed.append(c)

        def apply(*_):
            # A controller's normal switch emits immediately. Publish only after the tree write succeeds.
            with ExitStack() as undo:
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
                    c._move_workdir(c.cwd, target, row.get('bookmark') or row['branch'])
                conversation_tree.layout(edit=publish)
                undo.pop_all()

        if flow['vcs'] == 'hg':
            hgshares.switch(apply, Path(source), Path(source), dict(path=str(target), branch=row['branch'],
                            snapshot_node=row['node'], snapshot_bookmark=row.get('bookmark')))
        else:
            apply()
        for c in changed:
            hub.scheduler.revoke(c.dir.name)
            c.emit({'type': 'worktree', 'state': c.state()})
