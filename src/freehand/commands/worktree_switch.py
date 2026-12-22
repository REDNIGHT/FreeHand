"""One checkout request owned by a live web turn. Never replay a switch from a receipt on disk."""
from __future__ import annotations

import http.client
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from urllib.error import HTTPError

from freehand import conversation_branch, daemon, git_worktrees, hgflow, hgshares, merge_target, session
from freehand.commands import worktree
from freehand.runtime import auth
from freehand.workbench import git, read_json, require


ROUTE = 'worktree-after-turn'
STALE = 'The checkout changed. Review it before switching. 工作位置已变化，未切换。'


def request(server: dict, record: dict, source: Path, mainline: str | None) -> None:
    data = dict(session=record['parent'], expected_cwd=str(source), name=record['name'], base=record['base'],
                bookmark=bool(record.get('bookmark')), mainline=mainline)
    try:
        reply = daemon._call(server, '/api/workbench/' + ROUTE, data, timeout=180)
    except HTTPError as exc:
        raise worktree.HandoffError('Switch request refused. Use an active web/desktop conversation with no '
                                    'queued messages or open terminals.') from exc
    except (OSError, ValueError, http.client.HTTPException):
        reply = None
    worktree.check(isinstance(reply, dict) and reply.get('task') == record['id'],
                   f"Switch unconfirmed. Check worktree status {record['id']} before retrying.")


def position(cwd: Path, kind: str) -> tuple:
    if kind == 'hg':
        here = hgflow.current(cwd)
        return here['branch'], here['bookmark'] or '', here['node']
    return git(cwd, 'branch', '--show-current').strip(), '', git(cwd, 'rev-parse', 'HEAD').strip()


def active(c, source: Path) -> bool:
    return (c.checkout_turn is not None and c.busy and not c.closed and not c.stopping and not c.elsewhere
            and c.cwd == source and not c.waiting and not c.deferred and c.shell_proc is None
            and c.pending_checkout is None)


def queue(bench, c, cwd: Path, data: dict) -> dict:
    """The service, not a path supplied by a caller, creates the checkout it will later bind."""
    with c.lock:
        require(active(c, cwd) and str(cwd) == data.get('expected_cwd'), 'Choose an active, unqueued turn.', 409)
        turn = c.checkout_turn
    bench._check_switch(c)
    root, source, kind, sid = worktree.origin(cwd, str(c.dir))
    state = auth.home().resolve() / 'worktree-tasks'
    require(source == cwd and not state.is_symlink() and not state.parent.is_relative_to(root), STALE, 409)
    name, base, bookmark = data.get('name'), data.get('base'), data.get('bookmark')
    require(worktree.valid_name(name) and type(bookmark) is bool and (not bookmark or kind == 'hg'), 'Invalid name.')
    require(isinstance(base, str) and len(base) in (40, 64) and all(ch in '0123456789abcdef' for ch in base), STALE)
    require(worktree.revision(root, source, kind, name, base, bookmark=bookmark) == base, STALE, 409)
    target = data.get('mainline')
    require(target is None or isinstance(target, str), 'Invalid mainline.')
    selection = worktree.mainline(root, kind, name, target)
    previous = read_json(c.dir / merge_target.FILE)
    original = position(source, kind)
    conversation_branch.check_send(c)
    task = worktree.task_id(root, name)
    path = state / (task + '.json')
    record = dict(id=task, name=name, main=str(root), base=base, vcs=kind, sid=sid, phase='creating', child=False)
    if kind == 'hg':
        record['bookmark'] = name if bookmark else None
    if target is not None:
        record['mainline'] = target
    worktree.claim(path, record)
    try:
        if kind == 'hg':
            spec = dict(mode='bookmark' if bookmark else 'folder', branch=name, base=base)
            with hgshares.writing(root) as (main, records):
                tree = hgshares.create(root, main, records, spec, prefer_name=True)
        else:
            tree = worktree.git_checkout(root, name, base)
        record['tree'] = str(tree)
        branch, mark, tip = position(tree, kind)
        require(tip == base and mark == (name if bookmark else '') and (kind == 'hg' or branch == name), STALE)
        pending = Pending(path, record, source, original, branch, selection, previous)
        with c.lock:
            require(active(c, cwd) and c.checkout_turn is turn, STALE, 409)
            session._atomic_write_json(path, dict(record, phase='switch_pending'))
            c.pending_checkout = pending
        return {'task': task}
    except Exception:
        session._atomic_write_json(path, dict(record, phase='switch_failed'))
        raise


@dataclass
class Pending:
    path: Path
    record: dict
    source: Path
    original: tuple
    branch: str
    selection: dict | None
    previous: dict

    def switch(self, c) -> None:
        job = self.record
        tree, root, kind = Path(job['tree']), Path(job['main']), job['vcs']
        require(c.cwd == self.source and session.trust(root) is True and session.project_path(session.info(c.dir))
                == str(root) and position(self.source, kind) == self.original, STALE, 409)
        conversation_branch.check_send(c)
        if kind == 'git':
            git_worktrees.verified(root, tree)
        else:
            hgshares.verified(root, tree, read_json(hgshares.registry(root)))
        require(position(tree, kind) == (self.branch, job.get('bookmark') or '', job['base']), STALE, 409)
        if self.selection is not None:
            require(read_json(c.dir / merge_target.FILE) == self.previous, STALE, 409)
            if kind == 'hg':
                # The new Share itself may now have the same named branch. Recheck the resolved path, not its name.
                ref = self.selection['hg']
                target = ref.get('path', '')
            else:
                target = self.selection['target']
            require(worktree.mainline(root, kind, job['name'], target) == self.selection, STALE, 409)
        move = partial(c._switch_locked, selection=self.selection)
        c.workbench._switch(c, self.source, {'path': str(tree), 'branch': self.branch}, move=move)

    def finish(self, c, success: bool) -> str | None:
        # Never strand the controller in a busy state if the checkout disappeared or the turn was stopped.
        problem = None
        if success:
            try:
                self.switch(c)
            except Exception:
                problem = 'Worktree switch failed. Check the checkout and mainline. 切换失败，请核对工作树与主线。'
        else:
            problem = 'Worktree switch cancelled. 工作树切换已取消，保留新副本。'
        phase = 'switched' if c.cwd == Path(self.record['tree']) else 'switch_failed' if success else 'switch_cancelled'
        try:
            session._atomic_write_json(self.path, dict(self.record, phase=phase))
        except OSError:
            return 'Check the working folder. The switch receipt could not be saved.'
        return problem
