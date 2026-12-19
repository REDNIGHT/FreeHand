"""Interactive conversations add their tree hint once, without probing the checkout on later turns."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from freehand import session


def interactive_context(agent: Any, cwd: Path, *, fresh: bool, project: bool,
                        mcp_names: list[str] | None = None) -> str:
    if not fresh:
        return ""
    from freehand import conversation_tree
    return session.context_block(cwd, project=project, mcp_names=mcp_names,
                                 workdir=Path(agent.cfg.get("workdir") or cwd),
                                 hints=(conversation_tree.context_hint(),))
