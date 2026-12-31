"""Shared transcript preparation and rewind boundaries for the desktop and terminal."""
from __future__ import annotations

from typing import Any

from ..runtime import providers


def user_item_text(item: Any) -> str:
    """The text of a message the person sent (any provider's format); "" for other items."""
    if not isinstance(item, dict) or item.get("role") != "user":
        return ""
    content = item.get("content")
    if isinstance(content, str):
        return content
    return " ".join(str(b.get("text", "")) for b in content or [] if isinstance(b, dict))


def sync_transcript(agent: Any) -> None:
    agent.sync()
    agent.load_transcript_if_edited(when="between turns")


def _paired(items: list[dict[str, Any]]) -> bool:
    # An ID can be reused after a result, but that result cannot answer the next call too.
    pending: set[str] = set()
    for item in items:
        kind = item.get("type")
        if kind not in ("function_call", "function_call_output"):
            continue
        key = item.get("call_id")
        if not isinstance(key, str) or not key:
            return False
        if kind == "function_call":
            if key in pending:
                return False
            pending.add(key)
        elif key in pending:
            pending.remove(key)
        else:
            return False
    return not pending


def _can_cut(agent: Any, cut: int) -> bool:
    if agent.provider.name != providers.RESPONSES or _paired(agent.items[:cut]):
        return True
    if not agent.edited_pending:
        return False
    # Removing only new user messages and harness notes leaves the provisional edit for the API to judge.
    removed = [item for item in agent.items[cut:] if item.get("role") != "developer"]
    return (bool(removed) and removed == agent._edit_tail[-len(removed):]
            and all(item.get("role") == "user" for item in removed))


def cut_point(agent: Any, record: dict[str, Any] | None, text: str, nth: int) -> int | None:
    items, snippet = agent.items, text.strip()[:200]
    found = [i for i, item in enumerate(items) if snippet and snippet in user_item_text(item)]
    if record is not None:
        at = int(record.get("items") or 0)
        if any(at <= i <= at + 2 for i in found) and _can_cut(agent, at):
            return at
    if not found:
        return None
    cut = found[min(nth, len(found) - 1)]
    return cut if _can_cut(agent, cut) else None


def _base_user_count(agent: Any) -> int:
    """User messages in the provisional edit, excluding those added since it was made."""
    if not agent.edited_pending:
        return 0
    return (sum(item.get("role") == "user" for item in agent.items)
            - sum(item.get("role") == "user" for item in agent._edit_tail))


def apply(agent: Any, cut: int) -> None:
    if not _can_cut(agent, cut):
        raise ValueError("Rewinding here would split a tool call from its result.")
    before = _base_user_count(agent)
    agent.cut_items(cut)
    # cut_items also drops new messages from the recovery tail. An older cut invalidates the checkpoint itself.
    if _base_user_count(agent) < before:
        agent.edited_pending = False
        agent._edit_tail.clear()
    agent.context_est = None
    agent.save_transcript()
