"""Check workflow checkout bindings and restore trashed tasks."""
from __future__ import annotations

from pathlib import Path

from freehand import checkout_draft, conversation_branch, hgshares, session, workbench
from freehand.snapshots import Snapshots
from freehand.workbench import require


def restore_files(files):
    for path, original in files.items():
        if original is None:
            path.unlink(missing_ok=True)
        elif workbench.read_json(path) != original:
            session._atomic_write_json(path, original)


def check_target(root, target, kind):
    require(target.resolve() == target and target.is_dir(), checkout_draft.STALE, 409)
    require(session.trust(root) is True and session.trust(target) in (None, True),
            'Trust this project first. 请先信任该项目。', 403)
    if kind == 'git':
        require(target == root or workbench.same_repository(root, target), checkout_draft.STALE, 409)


def check_binding(root, target, flow):
    check_target(root, target, flow['vcs'])
    if flow['vcs'] == 'hg':
        require(hgshares.main_root(target) == hgshares.main_root(root), checkout_draft.STALE, 409)
    conversation_branch.check_flow(flow, target, conversation_branch.current(target))


def rebind_restored(folder, info, config, flow, undo):
    source, target = Path(info['cwd']), Path(flow['worktree'])
    saved = conversation_branch.read(folder, source)
    if source == target and saved.get('branch') == flow['branch']:
        return
    root = Path(session.project_path(info))
    check_binding(root, target, flow)
    Snapshots(folder, source).bind_workdir()
    info['cwd'] = config['workdir'] = str(target)
    if target == root:
        info.pop('worktree', None)
    else:
        info['worktree'] = {'branch': flow['branch'], 'base': ''}
    conversation_branch.save(folder, target, flow['branch'], moved_from=source)
    undo.callback(restore_files, {folder / conversation_branch.FILE: saved or None})
