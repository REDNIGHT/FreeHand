"""Shared application boundary for choosing a reversible transcript prefix in both interfaces."""
from __future__ import annotations

from typing import Any


def user_item_text(item: Any) -> str:
    """The text of a message the person sent (any provider's format); "" for other items."""
    if not isinstance(item, dict) or item.get("role") != "user":
        return ""
    content = item.get("content")
    if isinstance(content, str):
        return content
    return " ".join(str(b.get("text", "")) for b in content or [] if isinstance(b, dict))


def cut_point(agent: Any, record: dict[str, Any] | None, text: str, nth: int) -> int | None:
    items, snippet = agent.items, text.strip()[:200]
    found = [i for i, item in enumerate(items) if snippet and snippet in user_item_text(item)]
    if record is not None:
        at = int(record.get("items") or 0)
        if any(at <= i <= at + 2 for i in found) and agent.valid_pairs(items[:at]):
            return at
    if not found:
        return None
    cut = found[min(nth, len(found) - 1)]
    return cut if agent.valid_pairs(items[:cut]) else None
