"""Per-conversation display coordinates, independent of the model history and the server's port."""
from __future__ import annotations

import json
from pathlib import Path

from freehand import session
from freehand.control_events import ControlError


_FILE = 'reading-position.json'
_FIELDS = {'turn', 'at', 'block', 'offset', 'top', 'line', 'total', 'tail'}


def _valid(value: object) -> bool:
    return (isinstance(value, dict) and value.keys() == _FIELDS
            and all(type(n) is int and abs(n) <= 2**53 - 1 for n in value.values())
            and 0 <= value['turn'] < value['total'] and value['offset'] >= -1)


def load(folder: Path) -> dict:
    try:
        value = json.loads((folder / _FILE).read_text(encoding='utf-8'))
        if _valid(value):
            return {'reading': value}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        pass
    return {'reading_error': 'Could not read the saved reading position.'}


def save(folder: Path, data: dict) -> dict:
    if data.keys() == {'bottom'} and data['bottom'] is True:
        (folder / _FILE).unlink(missing_ok=True)
    elif _valid(data):
        session._atomic_write_json(folder / _FILE, data)
    else:
        raise ControlError('Invalid reading position.')
    return {'ok': True}
