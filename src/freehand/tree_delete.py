"""Optional checkout removal for the conversation tree, independent of sidebar visibility and ordering."""
from __future__ import annotations

import contextlib
import hashlib
import json
import time
from pathlib import Path

from freehand import checkout_guard, conversation_tree, git_worktrees, hgshares, session, vcs, workbench
from freehand.control_events import ControlError
from freehand.workbench import WorkbenchError, read_json, require

CHANGED = 'The conversation or worktree changed. Review it again before deleting.'
UNKNOWN = 'Cannot safely verify the worktree and its conversations.'
OCCUPIED = 'Switch or delete the other conversations before removing this worktree.'
BUSY = 'Wait for the conversation, shell commands and checkpoints to finish.'
TERMINALS = 'Close integrated terminals in this worktree first.'
RECENT = 'The latest commit is less than seven days old or its date is unavailable.'


def _within(raw, target: Path) -> bool:
    path = Path(raw).expanduser()
    require(path.is_absolute(), UNKNOWN, 409)
    return checkout_guard.within(path.resolve(), target)


def occupants(hub, target: Path, sid: str, users: list[dict]) -> None:
    # all_sessions() intentionally omits conversations with no messages. Check both saved locations and live
    # controllers: another process can have switched a session while this window still has its old cwd.
    controllers = hub.controllers.copy()
    uncertain = False
    for folder in session.sessions_dir().iterdir() if session.sessions_dir().exists() else ():
        if folder.name == sid:
            continue
        if folder.is_symlink():
            uncertain = True
            continue
        if not folder.is_dir():
            continue
        info = read_json(folder / 'session.json')
        cfg = read_json(folder / 'config.json')
        if not info.get('cwd') or not cfg.get('workdir'):
            uncertain = True
        c = controllers.get(folder.name)
        paths = [info.get('cwd'), cfg.get('workdir')]
        if c:
            paths.extend((c.cwd, c.agent.cfg.get('workdir')))
        for path in paths:
            try:
                if path and _within(path, target):
                    break
            except (OSError, ValueError, TypeError, RuntimeError):
                uncertain = True
        else:
            continue
        running = c and (c.busy or c.elsewhere or c.shell_proc is not None)
        state = {'path': folder, 'meta': read_json(folder / '.state/meta.json')}
        users.append({'id': folder.name, 'title': info.get('title') or session.first_user_text(folder) or folder.name,
                      'status': 'running' if running else conversation_tree.status(state),
                      'archived': bool(info.get('archived'))})
    users.sort(key=lambda u: (u['archived'], u['status'] != 'running', u['title'], u['id']))
    require(not users, OCCUPIED, 409)
    require(not uncertain, UNKNOWN, 409)


def _idle(hub, sid: str, target: Path, cwd: Path, *, locked: bool) -> None:
    c = hub.controllers.get(sid)
    if c:
        require(c.cwd.resolve() == cwd and Path(c.agent.cfg['workdir']).resolve() == cwd, CHANGED, 409)
        require(not (c.busy or c.closed or c.elsewhere or c.waiting or c.deferred or c.shell_proc is not None)
                and (c._last_snap is None or c._last_snap.is_set()), BUSY, 409)
    if not locked:
        require(not workbench.locked(session.sessions_dir() / sid), BUSY, 409)
    for t in list(hub.workbench.terminals.values()):
        require(t.process.poll() is not None or (t.owner != sid and not _within(t.cwd, target)), TERMINALS, 409)


def _checkout(hub, sid: str, result: dict, *, locked: bool, flow: Path | None = None) -> dict | None:
    if flow is not None:
        cwd = flow.resolve(strict=True)
        require(cwd == flow, CHANGED, 409)
        info = {'cwd': str(cwd)}
    else:
        folder = session.sessions_dir() / sid
        require(not folder.is_symlink(), UNKNOWN, 409)
        info = read_json(folder / 'session.json')
        cfg = read_json(folder / 'config.json')
        require(info.get('id') == sid and info.get('interactive') and Path(info['cwd']).is_absolute()
                and Path(cfg['workdir']).is_absolute(), UNKNOWN, 409)
        cwd = Path(cfg['workdir']).resolve(strict=True)
    here = vcs.workspace(cwd)
    if not here.get('worktree'):
        require(not info.get('worktree'), UNKNOWN, 409)
        return None
    if here.get('main_worktree') == here['worktree']:
        return None
    target = Path(here['worktree'])
    require(flow is None or target == flow, CHANGED, 409)
    result.update(path=str(target), vcs=here['vcs'], branch=here.get('branch'), bookmark=here.get('bookmark'))
    if not locked:
        occupants(hub, target, sid, result.setdefault('occupants', []))
    require(here.get('main_worktree') and cwd.is_relative_to(target) and Path(info['cwd']).resolve() == cwd,
            CHANGED, 409)
    if here['vcs'] == 'git':
        require(here.get('branch') and here['branch'] != '(detached HEAD)',
                'Switch to a branch before removing this worktree.', 409)
    _idle(hub, sid if flow is None else '', target, cwd, locked=locked or flow is not None)
    return here


def _consent(sid: str, here: dict, identity, revision) -> str:
    # Consent covers the live checkout, not a session hint or a client-supplied path.
    key = json.dumps([sid, here, identity, revision], sort_keys=True)
    return hashlib.sha256(key.encode()).hexdigest()


def _stale(committed) -> bool:
    return type(committed) is int and committed <= time.time() - 7 * 24 * 60 * 60


def preview(hub, sid: str, *, flow: Path | None = None, cleanup: bool = False) -> dict:
    require(sid and Path(sid).name == sid and sid not in ('.', '..'), UNKNOWN, 409)
    result = {}
    try:
        here = _checkout(hub, sid, result, locked=False, flow=flow)
        if not here:
            return result
        main, target = Path(here['main_worktree']), Path(here['worktree'])
        if here['vcs'] == 'git':
            identity = git_worktrees.verified(main, target, managed=flow is not None)
            revision = git_worktrees.check_clean(target, identity)
        else:
            main = hgshares.main_root(target)
            records = read_json(hgshares.registry(main))
            identity = hgshares.identity(target)
            revision = hgshares.check_removal(hub.workbench, main, target, records, exclude=sid,
                                              managed=flow is not None)
        if cleanup:
            if here['vcs'] == 'git':
                stamp = workbench.read_git(target, 'log', '-1', '--format=%ct', revision, '--', names=[]).strip()
                result.update(node=revision, committed=int(stamp) if stamp.isdigit() else None)
            else:
                result.update(node=revision['node'], committed=revision['committed'])
            require(_stale(result['committed']), RECENT, 409)
        result['confirmation'] = _consent(sid, here, identity, revision)
    except (ControlError, WorkbenchError) as exc:
        result['reason'] = str(exc)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        result['reason'] = UNKNOWN
    return result


def _cleanup_target(cwd: Path, raw: object) -> tuple[Path, bool]:
    """Scope the existing preview/removal checks to a sibling of the requesting conversation."""
    require(isinstance(raw, str) and raw, UNKNOWN, 409)
    target = Path(raw)
    require(target.is_absolute() and target == target.resolve() and target.is_dir()
            and not checkout_guard.within(cwd, target), CHANGED, 409)
    if root := vcs.hg_root(cwd):
        main = hgshares.main_root(root)
        require(session.trust(main) is True, 'Trust the main working folder first.', 403)
        hgshares.verified(main, target, read_json(hgshares.registry(main)))
        return target, True
    rows = workbench.registered_worktrees(cwd, snapshot=True)
    require(any(row['path'] == str(target) for row in rows[1:]), CHANGED, 409)
    return target, False


def cleanup_preview(hub, c, cwd: Path, raw: object) -> dict:
    target, _ = _cleanup_target(cwd, raw)
    return preview(hub, c.dir.name, flow=target, cleanup=True)


def retire_confirmed_share(hub, c, cwd: Path, data: dict) -> dict:
    target, hg = _cleanup_target(cwd, data.get('path'))
    confirmation = data.get('cleanup_confirmation')
    require(hg and data.get('confirm') is True and isinstance(confirmation, str) and confirmation, CHANGED, 409)
    try:
        return _remove_checkout(hub, c.dir.name, confirmation, flow=target, cleanup=True)
    except checkout_guard.Busy:
        raise WorkbenchError('The worktree is busy. Please try again shortly.', 409) from None


def _remove_checkout(hub, sid: str, confirmation: str, *, flow: Path | None = None,
                     cleanup: bool = False) -> dict:
    here = _checkout(hub, sid, {}, locked=True, flow=flow)
    require(here, CHANGED, 409)
    main, target = Path(here['main_worktree']), Path(here['worktree'])
    if here['vcs'] == 'git':
        def verify() -> None:
            # The ordinary workbench checks may scan a long session history. Recheck *after* those reads:
            # Git itself would still remove a clean checkout switched to a different branch.
            require(_checkout(hub, sid, {}, locked=True, flow=flow) == here, CHANGED, 409)
            identity = git_worktrees.verified(main, target, managed=flow is not None)
            revision = git_worktrees.check_clean(target, identity)
            require(_consent(sid, here, identity, revision) == confirmation, CHANGED, 409)

        with checkout_guard.binding(target, blocking=False):
            occupants(hub, target, sid, [])
            hub.workbench.remove_git_worktree(main, target, exclude=sid, verify=verify)
            with contextlib.suppress(OSError):  # A stale receipt cannot authorize a replacement directory.
                git_worktrees.receipt(target).unlink(missing_ok=True)
        return {}
    else:
        with (hgshares.writing(target, blocking=False) as (root, records),
              checkout_guard.binding(target, blocking=False)):
            occupants(hub, target, sid, [])
            identity = hgshares.identity(target)
            revision = hgshares.check_removal(hub.workbench, root, target, records, exclude=sid,
                                              managed=flow is not None)
            require(not cleanup or _stale(revision['committed']), RECENT, 409)
            require(_consent(sid, here, identity, revision) == confirmation, CHANGED, 409)
            return hgshares.retire(hub.workbench, root, target, records, exclude=sid, expected=identity,
                                   managed=flow is not None)


def remove(hub, c, confirmation) -> None:
    require(isinstance(confirmation, str) and confirmation, CHANGED, 409)
    with c.lock_for_removal():
        hub.check_removal(c)
        try:
            with c.session_lock(busy_error=WorkbenchError(BUSY, 409)):
                _remove_checkout(hub, c.dir.name, confirmation)
                try:
                    hub.trash(c)
                except Exception as exc:
                    raise WorkbenchError('Worktree removed, but moving the conversation to trash failed.', 409) from exc
        except checkout_guard.Busy:
            raise WorkbenchError('The worktree is busy. Please try again shortly.', 409) from None
        except WorkbenchError:
            raise
        except (OSError, ValueError, KeyError, TypeError, RuntimeError):
            raise WorkbenchError(UNKNOWN, 409) from None
