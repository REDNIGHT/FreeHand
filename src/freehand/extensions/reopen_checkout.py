"""Follow an externally saved checkout in a cached web conversation without saving a new binding."""
from __future__ import annotations

import json
from functools import partial
from pathlib import Path

from freehand import checkout_lock, session, vcs
from freehand.control_events import ControlError
from freehand.snapshots import Snapshots
from freehand.workbench import Workbench, listed_worktrees, read_json, require, same_repository


def refresh_checkout(bench: Workbench, c) -> None:
    # Another Freehand process can move an idle session without appending anything to its journal.
    saved = read_json(c.dir / "session.json").get("cwd")
    if not isinstance(saved, str) or saved == str(c.cwd) or c.busy or c.elsewhere:
        return
    # Do not follow an edited saved path over a pin. Keep the conversation accessible for manual recovery.
    if checkout_lock.pinned(c.dir) and not checkout_lock.matches(c.dir, Path(saved)):
        return
    with bench.lock:
        if saved == str(c.cwd):
            return
        bench._check_switch(c)
        target = Path(saved)
        require(target.is_absolute() and target.is_dir() and target == target.resolve(),
                "The saved working folder is missing or has changed.", 409)
        source = c.cwd.resolve()
        resume = partial(c.switch_worktree, saved=True)
        if root := vcs.hg_root(source):
            from freehand import hgshares
            hgshares.switch(resume, source, root, {"path": saved})
        else:
            row = next((w for w in listed_worktrees(source) if w["worktree"] == saved), None)
            require(row and "bare" not in row and "prunable" not in row and same_repository(source, target),
                    "The saved working folder is not a worktree of this repository.", 409)
            resume(source, target, "")


def resume_workdir(c, source: Path, target: Path) -> None:
    # Re-read the pair under the session lock. Never write stale configuration back on a page load.
    if checkout_lock.pinned(c.dir):
        checkout_lock.check(target, c.dir)
    info = session.info(c.dir)
    cfg = json.loads((c.dir / "config.json").read_text(encoding="utf-8"))
    if (not isinstance(cfg, dict) or info.get("cwd") != str(target) or cfg.get("workdir") != str(target)
            or c.cwd.resolve() != source or c.snaps.workdir.resolve() != source
            or c.agent.cfg.get("workdir") != str(source)):
        raise ControlError("The saved working folder changed. Reopen the conversation.")
    trusted = c.agent.cfg.get("project_instructions", True) is not False
    if ((cfg.get("project_instructions", True) is not False) != trusted
            or session.trust(target) not in (None, trusted)):
        raise ControlError("Use a new conversation for working folders with different trust decisions.")
    c.snaps.bind_workdir()
    c._use_workdir(target, Snapshots(c.dir, target))
