"""Bot settings belong to one conversation. Only an explicit organization request starts a turn."""
from __future__ import annotations

import json
from pathlib import Path

from freehand import session
from freehand.extensions import bot_memory
from freehand.workbench import read_json

FILE = 'bot.json'
TEXT_MAX = 4000
MEMORY_MAX = 800_200
MEMORY_PROMPT_MAX = 2_000


def load(folder: Path) -> dict:
    return _config(read_json(folder / FILE))


def _read_for_panel(folder: Path) -> dict:
    # Background summaries can omit an unavailable Bot, but the editor must not replace it with defaults.
    path = folder / FILE
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise ValueError(f'Cannot read file: {path}') from None
    if (not isinstance(raw, dict) or not isinstance(raw.get('enabled', False), bool)
            or any(not isinstance(raw.get(key, ''), str) for key in ('duty', 'memory'))):
        raise ValueError(f'Cannot read file: {path}')
    return raw


def _config(raw: dict) -> dict:
    return {
        'enabled': raw.get('enabled') is True,
        'duty': raw['duty'] if isinstance(raw.get('duty'), str) else '',
        'memory': raw['memory'] if isinstance(raw.get('memory'), str) else '',
    }


def _text(value, label, limit):
    if not isinstance(value, str):
        raise ValueError(f'{label} must be text.')
    if len(value) > limit:
        raise ValueError(f'{label} is longer than {limit} characters.')
    return value


def _check_memory(config, data):
    if not config['enabled'] or data.get('original') != config['memory']:
        raise ValueError('Bot 已关闭或记忆已变更，请重新打开面板后再整理。')


def operate(c, data: dict, hub) -> dict:
    action = data.get('action')
    if action == 'organize':
        with c.lock:
            c._check_open()
            c.check_input()
            config = _config(_read_for_panel(c.dir))
            _check_memory(config, data)
            result = bot_memory.start(c, config['memory'], MEMORY_PROMPT_MAX)
        return {'memory': result.result()}

    with c.lock:
        c._check_open()
        raw = _read_for_panel(c.dir)
        config = _config(raw)
        if action == 'set-enabled':
            if type(data.get('enabled')) is not bool:
                raise ValueError('Choose whether Bot mode is on.')
            config['enabled'] = data['enabled']
        elif action == 'apply-memory':
            _check_memory(config, data)
            config['memory'] = _text(data.get('text'), 'Memory', MEMORY_PROMPT_MAX)
        elif action in ('duty', 'memory'):
            label, limit = ('Duties', TEXT_MAX) if action == 'duty' else ('Memory', MEMORY_MAX)
            config[action] = _text(data.get('text'), label, limit)
        elif action != 'get':
            raise ValueError('Unknown Bot action.')

        if action != 'get':
            session._atomic_write_json(c.dir / FILE, {**raw, **config})
        if action not in ('get', 'set-enabled'):
            return {'saved': True}
        title = session.info(c.dir).get('title') or ''
        if not config['enabled']:
            return {'enabled': False, 'title': title}
        if raw.get('skills'):
            config['notice'] = '独立技能列表已停用，原数据保留在 bot.json。请在记忆中使用 /技能名 引用。'
        sid = c.dir.name

    # The optional shortcut must not turn a successful settings write into a failed request.
    try:
        schedule = hub.scheduler.store.summary(sid) if hub.scheduler else None
    except (OSError, ValueError):
        schedule = {'unavailable': True}
    return {**config, 'title': title, 'schedule': schedule, 'memoryPromptMax': MEMORY_PROMPT_MAX}
