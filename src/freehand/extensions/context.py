"""Interactive conversations add their tree hint once, without probing the checkout on later turns."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from freehand import session
from freehand.runtime.agent import Agent


class InteractiveAgent(Agent):
    # Only submit knows when the session lock and early cancellation checks have succeeded. Tie
    # application checkpoints to the journal entry shared by both interactive interfaces.
    turn_recorded: Callable[[], None] | None = None

    def journal(self, kind: str, **fields: Any) -> None:
        super().journal(kind, **fields)
        if self.turn_recorded and (kind == "turn_resume" or
                                   kind == "user" and not fields.get("queued") and not fields.get("context_only")):
            callback, self.turn_recorded = self.turn_recorded, None
            callback()


def interactive_context(agent: Any, cwd: Path, *, fresh: bool, project: bool,
                        mcp_names: list[str] | None = None) -> str:
    if not fresh:
        return ""
    from freehand import conversation_tree
    return session.context_block(cwd, project=project, mcp_names=mcp_names,
                                 workdir=Path(agent.cfg.get("workdir") or cwd),
                                 hints=(conversation_tree.context_hint(),))
