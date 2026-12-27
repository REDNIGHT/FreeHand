"""Bot settings belong to one conversation. Only an explicit organization request starts a turn."""
from __future__ import annotations

from pathlib import Path
import sqlite3

from freehand import session, usercommands
from freehand.extensions import bot_memory
from freehand.workbench import read_json

FILE = 'bot.json'
TEXT_MAX = 4000
MEMORY_MAX = 800_200
MEMORY_PROMPT_MAX = 2_000
SKILL_MAX = 100


def load(folder: Path) -> dict:
    raw = read_json(folder / FILE)
    skills = raw['skills'] if isinstance(raw.get('skills'), list) else []
    return {
        'enabled': raw.get('enabled') is True,
        'duty': raw['duty'] if isinstance(raw.get('duty'), str) else '',
        'memory': raw['memory'] if isinstance(raw.get('memory'), str) else '',
        'skills': [s for s in skills if isinstance(s, str) and usercommands.NAME.fullmatch(s)],
    }


def _text(value, label, limit):
    if not isinstance(value, str):
        raise ValueError(f'{label} must be text.')
    if len(value) > limit:
        raise ValueError(f'{label} is longer than {limit} characters.')
    return value


def _skills(c) -> list[dict]:
    trust = c.agent.cfg.get('project_instructions', True) is not False
    return [{'name': cmd['name'], 'description': cmd['description']}
            for cmd in usercommands.available(c.cwd, trust) if cmd['kind'] == 'skill']


def _skill_names(c, text, previous):
    offered = {s['name'] for s in _skills(c)}
    lines = [line.strip().lower() for line in text.splitlines() if line.strip()]
    if any(not line.startswith('/') or line[1:] not in offered for line in lines):
        raise ValueError('Enter one available /skill per line.')
    names = list(dict.fromkeys(line[1:] for line in lines))
    # Temporarily unavailable skills weren't in the editor, so they weren't deleted by the user.
    names.extend(name for name in previous if name not in offered)
    if len(names) > SKILL_MAX:
        raise ValueError(f'At most {SKILL_MAX} skills per conversation.')
    return names


def _check_memory(config, data):
    if not config['enabled'] or data.get('original') != config['memory']:
        raise ValueError('Bot 已关闭或记忆已变更，请重新打开面板后再整理。')


def operate(c, data: dict, hub) -> dict:
    action = data.get('action')
    if action == 'organize':
        with c.lock:
            c._check_open()
            config = load(c.dir)
            _check_memory(config, data)
            result = bot_memory.start(c, config['memory'], MEMORY_PROMPT_MAX)
        return {'memory': result.result()}

    with c.lock:
        c._check_open()
        config = load(c.dir)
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
        elif action == 'skills':
            text = _text(data.get('text'), 'Skills', SKILL_MAX * 50)
            config['skills'] = _skill_names(c, text, config['skills'])
        elif action != 'get':
            raise ValueError('Unknown Bot action.')

        if action != 'get':
            session._atomic_write_json(c.dir / FILE, config)
        if action not in ('get', 'set-enabled'):
            return {'saved': True}
        title = session.info(c.dir).get('title') or ''
        if not config['enabled']:
            return {'enabled': False, 'title': title}
        offered = _skills(c)
        known = {s['name'] for s in offered}
        config['skills'] = [s for s in config['skills'] if s in known]
        sid = c.dir.name

    # The optional shortcut must not turn a successful settings write into a failed request.
    try:
        schedule = hub.scheduler.store.summary(sid) if hub.scheduler else None
    except (sqlite3.Error, OSError, ValueError):
        schedule = {'unavailable': True}
    return {**config, 'title': title, 'offered': offered, 'schedule': schedule, 'memoryPromptMax': MEMORY_PROMPT_MAX}
