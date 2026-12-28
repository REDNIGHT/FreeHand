"""Keep the percentage in the app; the runtime receives only its native token budget."""
from __future__ import annotations

from typing import Any

from freehand.runtime import compaction


def defaults(settings: dict[str, Any]) -> dict[str, Any]:
    value = {"enabled": True, **(settings.get("compaction") or {})}
    if "threshold_tokens" not in value:
        value.setdefault("threshold_percent", 80)
    return value


def validate(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or "threshold_percent" not in value:
        return compaction.validate(value)
    native = value.copy()
    percent = native.pop("threshold_percent")
    if type(percent) not in (int, float) or not 0 < percent <= 100:
        raise ValueError("compaction.threshold_percent must be greater than 0 and at most 100")
    if "threshold_tokens" in native:
        raise ValueError("Choose either a percentage or a token threshold")
    compaction.validate(native)
    return value


def for_window(value: dict[str, Any], window: int | None) -> dict[str, Any]:
    native = value.copy()
    percent = native.pop("threshold_percent", None)
    if percent is not None:
        native["threshold_tokens"] = max(1, int(window * percent / 100 + 0.5)) if window else None
    return {"compaction": native, "compaction_percent": percent}


def editable(cfg: dict[str, Any]) -> dict[str, Any]:
    value = dict(cfg.get("compaction") or {})
    if cfg.get("compaction_percent") is not None:
        value.pop("threshold_tokens", None)
        value["threshold_percent"] = cfg["compaction_percent"]
    return value


def refit(cfg: dict[str, Any], changes: dict[str, Any]) -> None:
    if cfg.get("compaction_percent") is not None:
        changes.update(for_window(editable(cfg), changes.get("context_window")))
