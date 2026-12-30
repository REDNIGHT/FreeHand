"""Keep shared notes out of the conversation tree and its frequent queue and sidebar updates."""
import json
from pathlib import Path
import re

from freehand import bot_panel, session
from freehand.extensions import project_memory
from freehand.runtime import auth


def path(fid: str) -> Path:
    if not re.fullmatch(r'empty-[0-9a-f]{32}', fid):
        raise session.SettingsError('Invalid flow ID.')
    return auth.home() / 'flow-memory' / f'{fid}.json'


def read(fid: str) -> dict:
    try:
        entry = json.loads(path(fid).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {'enabled': False, 'memory': ''}
    except (OSError, ValueError) as exc:
        raise session.SettingsError(f'Cannot read flow memory: {exc}') from exc
    return project_memory.validate(entry, 'flow memory')


def operate(fid: str, project: Path, flow: dict, data: dict) -> dict:
    if data.get('action') == 'references':
        return project_memory.suggestions(Path(flow['worktree']), None, data.get('prefix'), project=project)
    if data.get('action') == 'get':
        return dict(read(fid), memoryPromptMax=bot_panel.MEMORY_PROMPT_MAX)
    with session._settings_lock():
        entry = read(fid)
        project_memory.update(entry, data)
        session._atomic_write_json(path(fid), entry)
    return {'enabled': entry['enabled']}


def prompt_suffix(c, fid: str | None) -> str:
    return project_memory.memory_prompt(c, read(fid), 'flow_memory', '流') if fid else ''
