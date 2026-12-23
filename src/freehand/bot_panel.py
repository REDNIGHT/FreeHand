"""A Bot tab on an existing conversation: Bot is a mode of that conversation, never a separate assistant.

Everything is kept in the conversation's own folder (`bot.json`) and recognised by its session ID, so two
conversations with the same name never share state. Nothing here sends a message, calls a model or touches a schedule.
"""
from __future__ import annotations

import re
import threading
from pathlib import Path

from freehand import session
from freehand.workbench import read_json

FILE = 'bot.json'
TEXT_MAX = 4000
# Leave room for all 200 legacy entries and the newlines between them.
MEMORY_MAX = 200 * (TEXT_MAX + 1)
SKILL_MAX = 100
NAME = re.compile(r'[a-z0-9][a-z0-9_-]{0,39}')
_lock = threading.Lock()


def blank() -> dict:
    return {'enabled': False, 'duty': '', 'memory': '', 'skills': []}


def load(folder: Path) -> dict:
    """Missing or malformed data is an ordinary conversation with nothing set."""
    raw = read_json(folder / FILE)
    data = blank()
    if type(raw.get('enabled')) is bool:
        data['enabled'] = raw['enabled']
    if isinstance(raw.get('duty'), str):
        data['duty'] = raw['duty']
    if isinstance(raw.get('memory'), str):
        data['memory'] = raw['memory']
    elif isinstance(raw.get('memories'), list):
        data['memory'] = '\n'.join(m['text'] for m in raw['memories']
                                  if isinstance(m, dict) and isinstance(m.get('text'), str))
    data['skills'] = [s for s in raw.get('skills', []) if isinstance(s, str) and NAME.fullmatch(s)]
    return data


def _text(value, label, limit):
    if not isinstance(value, str):
        raise ValueError(f'{label} must be text.')
    if len(value) > limit:
        raise ValueError(f'{label} is longer than {limit} characters.')
    return value


def _edit(folder: Path, change) -> dict:
    with _lock:
        data = load(folder)
        change(data)
        session._atomic_write_json(folder / FILE, data)
        return data


def operate(c, data: dict, hub=None) -> dict:
    """One explicit user action on this conversation's Bot settings. The session is open: the caller checked it."""
    action = data.get('action')
    with c.lock:
        c._check_open()
        if action == 'get':
            return payload(c, hub)
        if action == 'set-enabled':
            if type(data.get('enabled')) is not bool:
                raise ValueError('Choose whether Bot mode is on.')
            enabled = data['enabled']
            _edit(c.dir, lambda d: d.update(enabled=enabled))
        elif action in ('duty', 'memory'):
            label, limit = ('Duties', TEXT_MAX) if action == 'duty' else ('Memory', MEMORY_MAX)
            text = _text(data.get('text'), label, limit)
            _edit(c.dir, lambda d: d.update({action: text}))
            return {'saved': True}  # Autosave doesn't need to rediscover skills or read the schedule.
        elif action == 'skills':
            text = _text(data.get('text'), 'Skills', SKILL_MAX * 50)
            offered = {s['name'] for s in _skills(c)}
            lines = [line.strip().lower() for line in text.splitlines() if line.strip()]
            if any(not line.startswith('/') or line[1:] not in offered for line in lines):
                raise ValueError('Enter one available /skill per line.')
            names = list(dict.fromkeys(line[1:] for line in lines))

            def replace(d):
                # A removed or temporarily untrusted skill wasn't in the editor, so it wasn't deleted by the user.
                hidden = [name for name in d['skills'] if name not in offered]
                if len(names) + len(hidden) > SKILL_MAX:
                    raise ValueError(f'At most {SKILL_MAX} skills per conversation.')
                d['skills'] = names + hidden

            _edit(c.dir, replace)
            return {'saved': True}
        else:
            raise ValueError('Unknown Bot action.')
    return payload(c, hub)


def _skills(c) -> list[dict]:
    """The skills this conversation can already invoke, as `/name`: same discovery the composer uses, never modified."""
    trust = c.agent.cfg.get('project_instructions', True) is not False
    from freehand import usercommands
    return [{'name': cmd['name'], 'description': cmd['description']}
            for cmd in usercommands.available(c.cwd, trust, ()) if cmd['kind'] == 'skill']


def schedule(c, hub) -> dict:
    """Read-only summary of this conversation's own wake plan. Bot never starts, pauses or changes it."""
    plan = hub.scheduler.store.get(c.dir.name) if hub.scheduler else None
    if not plan:
        return {'configured': False}
    latest = plan['runs'][0] if plan.get('runs') else None
    running = bool(latest and not latest.get('finished'))
    return {'configured': True, 'state': plan.get('state') or '', 'due': plan.get('due'),
            'trigger': plan.get('trigger') or plan.get('spec', {}).get('kind') or '',
            'kind': plan.get('spec', {}).get('kind') or '', 'paused': plan.get('state') == 'paused',
            'running': running, 'reason': plan.get('reason') or '',
            'lastStatus': latest.get('status') if latest else ''}


def payload(c, hub=None) -> dict:
    """Everything the Bot tab shows for one conversation, read fresh from its folder."""
    data = load(c.dir)
    info = session.info(c.dir)
    offered = _skills(c)
    known = {s['name'] for s in offered}
    return {'session': info.get('id') or c.dir.name, 'title': info.get('title') or '',
            'enabled': data['enabled'], 'duty': data['duty'], 'memory': data['memory'],
            # Unavailable skills stay on disk but are not editable.
            'skills': [s for s in data['skills'] if s in known],
            'offered': offered,
            **({'schedule': schedule(c, hub)} if hub is not None else {})}
