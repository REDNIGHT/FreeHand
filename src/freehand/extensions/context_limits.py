"""Context window limits for a conversation, scoped to the selected connection and model."""
from __future__ import annotations

from typing import Any, Callable

from freehand.runtime import providers

Lookup = Callable[[str], int | None]


def _window_key(config: dict[str, Any], model: str) -> str:
    return f"{config.get('connection_id') or 'current'}/{model}"


def resolve(config: dict[str, Any], model: str, lookup: Lookup) -> int | None:
    """Use the conversation override, then the connection's model and default limits, then the catalog."""
    manual = (config.get("session_windows") or {}).get(_window_key(config, model))
    options = (config.get("model_options") or {}).get(model) or {}
    defaults = config.get("model_defaults") or {}
    window = manual or options.get("context_window") or defaults.get("context_window")
    # Copilot auto is a router, not the unrelated model named "auto" in a shared catalog.
    if window or (config.get("provider") == providers.COPILOT and model == "auto"):
        return window
    return lookup(model)


def set_window(config: dict[str, Any], value: int | None, lookup: Lookup) -> dict[str, Any]:
    """A conversation override must not replace the connection's model options or its automatic limits."""
    model = config["model"]
    windows = dict(config.get("session_windows") or {})
    key = _window_key(config, model)
    if value is None:
        windows.pop(key, None)
    else:
        windows[key] = value
    window = resolve({**config, "session_windows": windows}, model, lookup)
    return {"session_windows": windows, "context_window": window}


def fill_missing_window(config: dict[str, Any], lookup: Lookup) -> None:
    """Resolve a previously unknown window in memory without reapplying unrelated model defaults."""
    model = config.get("model")
    if config.get("context_window") is not None or not model:
        return
    window = resolve(config, model, lookup)
    if window:
        config["context_window"] = window


def apply_override(config: dict[str, Any], changes: dict[str, Any], removed: list[str]) -> None:
    """Restore the destination's conversation override when switching connections."""
    window = (config.get("session_windows") or {}).get(_window_key(changes, changes["model"]))
    if window:
        changes["context_window"] = window
        if "context_window" in removed:
            removed.remove("context_window")
