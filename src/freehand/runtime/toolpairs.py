"""Responses transcript integrity. No IO, provider imports, or dependency on the application.

Pair by position, not just membership in a set of IDs: the same output cannot answer a call twice.
The agent archives invalid records before removing them. Only unanswered calls get interruption results.
"""
from __future__ import annotations

from typing import Any, Callable


def unmatched(items: list[dict[str, Any]]) -> tuple[set[int], set[int]]:
    """Positions of unanswered calls and unusable items. An output can consume only one earlier call."""
    pending: dict[str, int] = {}
    invalid: set[int] = set()
    for i, item in enumerate(items):
        kind = item.get("type")
        if kind not in ("function_call", "function_call_output"):
            continue
        key = item.get("call_id")
        if not isinstance(key, str) or not key or key in pending and kind == "function_call":
            invalid.add(i)
        elif kind == "function_call":
            pending[key] = i
        elif pending.pop(key, None) is None:
            invalid.add(i)
    return set(pending.values()), invalid


def pair_calls(items: list[dict[str, Any]], text: str, result: Callable[[str, str], dict[str, Any]]) -> int:
    """Each output goes after the run of calls and outputs its call belongs to."""
    missing, _ = unmatched(items)
    for i in sorted(missing, reverse=True):
        end = i + 1
        while end < len(items) and items[end].get("type") in ("function_call", "function_call_output"):
            end += 1
        items.insert(end, result(items[i]["call_id"], text))
    return len(missing)
