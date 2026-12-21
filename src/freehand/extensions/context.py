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
    if not checkout_lock.state(agent.h)['locked']:
        yield
        return
    branch = vcs.workspace(cwd).get('branch')
    name = ': ' + json.dumps(branch, ensure_ascii=False) if branch else ''
    note = f'[harness] Branch locked for this turn{name}. Never switch branches, even if the user asks.'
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
