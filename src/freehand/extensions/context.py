"""Application-provided checkout and conversation hints; the runtime does not depend on these integrations."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from freehand import checkout_lock, session, vcs


def session_workspace(cwd: Path, folder: Path | None) -> dict[str, str | bool]:
    """Report effective checkout restrictions without exposing other conversations or lock records."""
    here: dict[str, str | bool] = dict(vcs.workspace(cwd))
    if folder is None or 'worktree' not in here:
        return here
    try:
        rows = checkout_lock.records()
        level = rows.get(folder.name, {}).get('level', 'none')
        protected = checkout_lock.check(cwd, folder, rows=rows)
    except (OSError, ValueError):
        # An unreadable or drifting lock must not look like permission to switch.
        here['checkout_lock'] = 'unknown'
        return here
    here['checkout_lock'] = level
    if protected and level != 'all':
        here['branch_locked_by_other_session'] = True
    return here


def interactive_context(agent: Any, cwd: Path, *, fresh: bool, project: bool,
                        mcp_names: list[str] | None = None, worktree: bool = False) -> str:
    # Only interactive conversations belong to the tree. Never repeat this hint when resuming a session.
    from freehand import conversation_tree
    hint = conversation_tree.context_hint() if fresh else ""
    return turn_context(agent, cwd, fresh=fresh, project=project, mcp_names=mcp_names,
                        worktree=worktree, initial_hint=hint)


def turn_context(agent: Any, cwd: Path, *, fresh: bool, project: bool = True,
                 mcp_names: list[str] | None = None, worktree: bool = False, initial_hint: str = "") -> str:
    """Report where commands run without changing which folder was trusted for project instructions."""
    here = session_workspace(Path(agent.cfg.get("workdir") or cwd), getattr(agent, "h", None))
    previous = agent.meta.get("workspace")
    if not isinstance(previous, dict):
        previous = None
    # A temporarily unavailable VCS is not a checkout change. Never reuse old data for another folder.
    if not fresh and previous and previous.get("cwd") == here["cwd"] and "branch" not in here:
        if "branch" in previous and ("vcs" not in here or previous.get("worktree") == here.get("worktree")):
            return ""
    agent.meta["workspace"] = here
    hint = ""
    if worktree and here.get("vcs"):
        command = session.own_command() + " worktree"
        version = f"{command}:2"
        if fresh or agent.meta.get("worktree_cli") != version:
            hint = (f"Use standalone Bash calls: `{command} current` or `{command} list` to inspect checkouts, "
                    f"`{command} switch PATH` to enter an existing Git worktree or Hg Share (unique names also work), "
                    f"or `{command} create NAME [--base REV]` to create one. Add `--switch` only when asked to "
                    "work there. Check the result before editing. Shell cd does not move the conversation.")
            agent.meta["worktree_cli"] = version
    if fresh:
        return session.context_block(cwd, project=project, mcp_names=mcp_names, workspace=here,
                                     hints=(hint, initial_hint))
    if hint:
        agent.notes.append("[harness] " + hint)
    if previous == here or (not previous and "vcs" not in here):
        return ""
    # A harness note stays out of the user's message, history, and rewind labels.
    changed = {key: value for key, value in (previous or {}).items() if here.get(key) != value}
    note = f"Workspace changed. Previous: {json.dumps(changed, ensure_ascii=False)}. " if changed else ""
    agent.notes.append(f"[harness] {note}Current workspace: {json.dumps(here, ensure_ascii=False)}")
    return ""
