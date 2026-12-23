"""Bot settings belong to one conversation. They never send messages or modify its schedule."""
from __future__ import annotations

from pathlib import Path

from freehand import session, usercommands
from freehand.workbench import read_json

FILE = 'bot.json'
TEXT_MAX = 4000
MEMORY_MAX = 800_200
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


def operate(c, data: dict, hub) -> dict:
    action = data.get('action')
    with c.lock:
        c._check_open()
        config = load(c.dir)
        if action == 'set-enabled':
            if type(data.get('enabled')) is not bool:
                raise ValueError('Choose whether Bot mode is on.')
            config['enabled'] = data['enabled']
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
        if action in ('duty', 'memory', 'skills'):
            return {'saved': True}
        offered = _skills(c)
        known = {s['name'] for s in offered}
        return {**config, 'title': session.info(c.dir).get('title') or '', 'offered': offered,
                'skills': [s for s in config['skills'] if s in known], 'schedule': schedule(c, hub)}


def schedule(c, hub) -> dict:
    plan = hub.scheduler.store.get(c.dir.name) if hub.scheduler else None
    if not plan:
        return {'configured': False}
    latest = plan['runs'][0] if plan.get('runs') else None
    return {'configured': True, 'due': plan.get('due'), 'paused': plan.get('state') == 'paused',
            'trigger': plan.get('trigger') or plan.get('spec', {}).get('kind') or '',
            'running': bool(latest and not latest.get('finished'))}
