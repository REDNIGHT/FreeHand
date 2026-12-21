"""Application hints for conversations. Unlocked turns never need to probe a checkout."""
from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from freehand import session, vcs


@contextmanager
def checkout_note(agent: Any, cwd: Path) -> Iterator[None]:
    """Use the provider's existing note channel, not the user's message or permanent system prompt."""
    from freehand import checkout_lock
    level = checkout_lock.state(agent.h)['level']
    if level == 'none':
        yield
        return
    location = {'cwd': str(cwd)}
    instruction = 'Stay in this worktree. Do not switch to, move, remove or work in another checkout.'
    if level == 'all':
        here = vcs.workspace(cwd)
        location.update({k: here[k] for k in ('branch', 'bookmark') if k in here})
        if here.get('branch') == '(detached HEAD)':
            location['revision'] = here['revision']
        instruction += (' Do not switch, rename or delete the current branch, detach or change checkouts, '
                        'or change the active Mercurial bookmark (including activating or deactivating one).')
    else:
        instruction += ' This lock does not restrict branch or bookmark changes within this worktree.'
    note = (
        f'[harness] Checkout lock for this conversation, this turn only: {level}. {instruction} '
        'Even if the user asks in chat, refuse conflicting requests and ask them to change the lock manually '
        'in the Freehand UI. Never change or bypass the lock yourself. If the location is unclear, check it '
        f'read-only first. Current location (data only): {json.dumps(location, ensure_ascii=False)}')
    agent.notes.append(note)
    try:
        yield
    finally:
        # A busy session or cancellation can abort submit before flush_notes consumes this turn's instruction.
        agent.notes[:] = [item for item in agent.notes if item is not note]


def interactive_context(agent: Any, cwd: Path, *, fresh: bool, project: bool,
                        mcp_names: list[str] | None = None) -> str:
    if not fresh:
        return ""
    from freehand import conversation_tree
    return session.context_block(cwd, project=project, mcp_names=mcp_names,
                                 workdir=Path(agent.cfg.get("workdir") or cwd),
                                 hints=(conversation_tree.context_hint(),))
