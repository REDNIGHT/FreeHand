"""One checkout request owned by a live web turn. Never replay a switch from a receipt on disk."""
from __future__ import annotations

import http.client
import json
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from urllib.error import HTTPError

from freehand import checkout_draft, conversation_branch, daemon, git_worktrees, hgflow, hgshares, merge_target, session
from freehand.vcs import hg
from freehand.commands import worktree
from freehand.commands.worktree import HandoffError, check
from freehand.runtime import auth
from freehand.workbench import WorkbenchError, git, read_json, require


ROUTE = 'worktree-after-turn'
STALE = 'The checkout changed. Review it before switching. 工作位置已变化，未切换。'


def request(server: dict, parent: str, source: Path, task: str, args) -> None:
    data = dict(session=parent, expected_cwd=str(source), name=args.name, base=args.base,
                from_main=not Path.cwd().resolve().is_relative_to(source), bookmark=args.bookmark,
                mainline=args.mainline)
    try:
        reply = daemon._call(server, '/api/workbench/' + ROUTE, data, timeout=180)
    except HTTPError as exc:
        try:
            error = json.loads(exc.read(4096))
        except (OSError, ValueError, http.client.HTTPException):
            error = None
        if isinstance(error, dict) and error.get('code') == 'handoff':
            raise HandoffError(error['error']) from None
        raise HandoffError('Switch refused. Check the running conversation and checkout.') from None
    except (OSError, ValueError, http.client.HTTPException):
        reply = None
    check(isinstance(reply, dict) and reply.get('task') == task,
          f'Switch unconfirmed. Check worktree status {task} before retrying.')


def position(cwd: Path, kind: str) -> tuple:
    if kind == 'hg':
        here = hgflow.current(cwd)
        return here['branch'], here['bookmark'] or '', here['node']
    return git(cwd, 'branch', '--show-current').strip(), '', git(cwd, 'rev-parse', 'HEAD').strip()


def source_matches(source: Path, kind: str, original: tuple) -> bool:
    # Forward commits in the original checkout do not invalidate a separate checkout already pinned to its base.
    branch, mark, tip = position(source, kind)
    old_branch, old_mark, base = original
    if (branch, mark) != (old_branch, old_mark):
        return False
    if tip == base:
        return True
    if not branch:
        return False
    if kind == 'hg':
        return bool(hg(source, 'log', '-r', f'id("{base}") and ancestors(id("{tip}"))', '-T', '{node}'))
    return git(source, 'merge-base', base, tip).strip() == base


def active(c, source: Path) -> bool:
    return (c.checkout_turn is not None and c.busy and not c.closed and not c.stopping and not c.elsewhere
            and c.cwd == source and not c.waiting and not c.deferred and c.shell_proc is None
            and c.pending_checkout is None)


def queue(bench, c, cwd: Path, data: dict) -> dict:
    """The service, not a path supplied by a caller, creates the checkout it will later bind."""
    with c.lock:
        check(active(c, cwd), 'Use an active web/desktop turn without queued messages or pending switches.')
        check(str(cwd) == data.get('expected_cwd'), STALE)
        turn = c.checkout_turn
    try:
        bench._check_switch(c)
    except WorkbenchError:
        raise HandoffError('Close this conversation’s open terminals before switching.') from None
    root, source, kind, sid = worktree.origin(cwd, str(c.dir))
    state = auth.home().resolve() / 'worktree-tasks'
    require(source == cwd and not state.is_symlink() and not state.parent.is_relative_to(root), STALE, 409)
    name, ref, bookmark = data.get('name'), data.get('base'), data.get('bookmark')
    require(worktree.valid_name(name) and type(bookmark) is bool and (not bookmark or kind == 'hg'), 'Invalid name.')
    require(ref is None or (isinstance(ref, str) and ref.strip()), 'Invalid starting revision.')
    worktree.check_ref(root, kind, name, bookmark)
    target = data.get('mainline')
    require(target is None or isinstance(target, str), 'Invalid mainline.')
    selection = worktree.mainline(root, kind, name, target)
    previous = read_json(c.dir / merge_target.FILE)
    identity = checkout_draft._identity(source, kind)
    require(identity, STALE, 409)
    original = position(source, kind)
    base = worktree.revision(root if data.get('from_main') else source, kind, ref) if ref else original[2]
    check(base and base != '0' * 40, 'Make an initial commit first.')
    conversation_branch.check_send(c)
    task = worktree.request_id(root, name, sid, switch=True)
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
        pending = Pending(path, record, source, identity, original, branch, selection, previous)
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
    identity: str
    original: tuple
    branch: str
    selection: dict | None
    previous: dict

    def switch(self, c) -> None:
        job = self.record
        tree, root, kind = Path(job['tree']), Path(job['main']), job['vcs']
        check(c.cwd == self.source and session.trust(root) is True
              and session.project_path(session.info(c.dir)) == str(root)
              and checkout_draft._identity(self.source, kind) == self.identity
              and source_matches(self.source, kind, self.original), 'Source checkout or branch changed. 原工作位置已变化。')
        conversation_branch.check_send(c)
        if kind == 'git':
            git_worktrees.verified(root, tree)
        else:
            hgshares.verified(root, tree, read_json(hgshares.registry(root)))
        check(position(tree, kind) == (self.branch, job.get('bookmark') or '', job['base']),
              'New checkout revision or branch changed. 新副本版本或分支已变化。')
        if self.selection is not None:
            current = read_json(c.dir / merge_target.FILE)
            keys = ('hg', 'hgRef') if kind == 'hg' else ('target',)
            check(all(current.get(k) == self.previous.get(k) for k in keys),
                  'Mainline selection changed. 主线选择已变化。')
            if kind == 'hg':
                # The new Share itself may now have the same named branch. Recheck the resolved path, not its name.
                ref = self.selection['hg']
                target = ref.get('path', '')
            else:
                target = self.selection['target']
            check(worktree.mainline(root, kind, job['name'], target) == self.selection, STALE)
        move = partial(c._switch_locked, selection=self.selection)
        c.workbench._switch(c, self.source, {'path': str(tree), 'branch': self.branch}, move=move)

    def finish(self, c, success: bool) -> str | None:
        # Never strand the controller in a busy state if the checkout disappeared or the turn was stopped.
        problem = None
        if success:
            try:
                self.switch(c)
            except HandoffError as exc:
                problem = str(exc)
            except Exception:
                problem = 'Worktree switch failed. Check the checkout and mainline. 切换失败，请核对工作树与主线。'
        else:
            problem = 'Worktree switch cancelled. 工作树切换已取消。'
        if problem:
            problem += f" Checkout: {self.record['tree']}"
        phase = 'switched' if c.cwd == Path(self.record['tree']) else 'switch_failed' if success else 'switch_cancelled'
        try:
            session._atomic_write_json(self.path, dict(self.record, phase=phase))
        except OSError:
            return 'Check the working folder. The switch receipt could not be saved.'
        return problem
