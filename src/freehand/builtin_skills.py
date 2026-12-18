"""Package-owned skill files are read-only; switches belong to the current Freehand home."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().with_name('skills')
KEY = 'disabled_builtin_skills'


def disabled(settings: dict) -> set[str]:
    names = settings.get(KEY)
    return {name for name in names if isinstance(name, str)} if isinstance(names, list) else set()


def catalog() -> list[dict]:
    from freehand import session
    off = disabled(session.load_settings())
    items = []
    for path in sorted(ROOT.glob('*/SKILL.md')):
        text = path.read_text(encoding='utf-8')
        name = session.front_matter(text).get('name') or path.parent.name
        items.append({'name': name, 'text': text, 'enabled': name not in off})
    return items


def set_enabled(name: str, enabled: bool) -> None:
    from freehand import session
    if not isinstance(enabled, bool) or not any(row['name'] == name for row in catalog()):
        raise ValueError('Invalid built-in skill or switch.')
    with session._settings_lock():
        settings = session.read_settings()
        off = disabled(settings)
        if enabled:
            off.discard(name)
        else:
            off.add(name)
        settings[KEY] = sorted(off)
        session.write_settings(settings)
