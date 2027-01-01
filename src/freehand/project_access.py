"""Check sidebar membership without building every project's conversation list."""
from __future__ import annotations

from pathlib import Path

from freehand import session


def listed(hub, folder: Path, hint: object = None) -> bool:
    from freehand.workbench import read_json

    if not folder.is_dir():
        return False
    if folder == hub.cwd:
        return True
    saved = session.load_settings().get('web_projects') or {}
    hidden = set(saved.get('hidden') or []) - {str(hub.cwd)}

    def matches(raw):
        return isinstance(raw, str) and raw not in hidden and Path(raw).resolve() == folder

    if any(matches(path) for path in saved.get('added') or []):
        return True
    if str(folder) in hidden:
        return False
    root = session.sessions_dir()

    def member(d):
        if d.is_symlink() or not d.is_dir():
            return False
        info = read_json(d / 'session.json')
        if not info.get('interactive') or not matches(session.project_path(info)):
            return False
        # Like Hub.listed_sessions, include archived sessions and a first turn still starting up.
        record = session.info(d, with_title=False)
        controller = hub.controllers.get(d.name)
        starting = controller and (controller.busy or controller.wait_message)
        return bool(record.get('id') == d.name and record.get('interactive') and matches(session.project_path(record))
                    and (session.sidebar_visible(record) or starting))

    # The browser can suggest where to look first, never which project to authorize.
    if isinstance(hint, str) and hint not in ('', '.', '..') and Path(hint).name == hint and '\0' not in hint:
        if member(root / hint):
            return True
    return root.is_dir() and any(member(d) for d in root.iterdir())
