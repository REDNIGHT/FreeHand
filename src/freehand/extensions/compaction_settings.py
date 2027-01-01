"""Resolve percentage inputs once; conversations store only native token budgets."""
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
    return native


def edit(cfg: dict, pending: dict, changes: Any, threshold_model: str | None) -> dict:
    """Merge the drawer's field edits or the picker's conversation-wide threshold into the latest budget."""
    changes = validate(changes)
    saved = pending.get("session_compaction", pending.get("compaction", cfg.get("compaction"))) or {}
    value = {**saved, **changes}
    overrides = {model: dict(fields) for model, fields in saved.get("model_overrides", {}).items()}
    for model, fields in changes.get("model_overrides", {}).items():
        overrides.setdefault(model, {}).update(fields)
    if "threshold_percent" in changes:
        value.pop("threshold_tokens", None)
    elif "threshold_tokens" in changes:
        value.pop("threshold_percent", None)
    if isinstance(threshold_model, str) and ("threshold_percent" in changes or "threshold_tokens" in changes):
        overrides.get(threshold_model, {}).pop("threshold_tokens", None)
    if overrides:
        value["model_overrides"] = overrides
    if changes.get("enabled"):
        model = f"{cfg.get('provider') or 'openai-responses'}/{cfg['model']}"
        local = overrides.get(model, {})
        target = local if "threshold_tokens" in local else value
        if target.get("threshold_tokens") is None and "threshold_percent" not in target:
            from freehand import session
            native = for_window(defaults(session.read_settings()), cfg.get("context_window"))
            initial = compaction.settings({**cfg, "compaction": native})["threshold_tokens"]
            if initial is not None:
                target["threshold_tokens"] = initial
    return value
