"""A Bot tab on an existing conversation: Bot is a mode of that conversation, never a separate assistant.

Everything is kept in the conversation's own folder (`bot.json`) and recognised by its session ID, so two
conversations with the same name never share state. Nothing here sends a message, calls a model or touches a schedule.
"""
from __future__ import annotations

import re
import threading
import uuid
from pathlib import Path

from freehand import session
from freehand.workbench import read_json

FILE = 'bot.json'
TEXT_MAX = 4000
MEMORY_MAX = 200
SKILL_MAX = 100
NAME = re.compile(r'[a-z0-9][a-z0-9_-]{0,39}')
_lock = threading.Lock()


def blank() -> dict:
    return {'enabled': False, 'duty': '', 'memories': [], 'skills': []}


def load(folder: Path) -> dict:
    """Missing or malformed data is an ordinary conversation with nothing set."""
    raw = read_json(folder / FILE)
    data = blank()
    if type(raw.get('enabled')) is bool:
        data['enabled'] = raw['enabled']
    if isinstance(raw.get('duty'), str):
        data['duty'] = raw['duty']
    data['memories'] = [{'id': m['id'], 'text': m['text']} for m in raw.get('memories', [])
                        if isinstance(m, dict) and isinstance(m.get('id'), str) and isinstance(m.get('text'), str)]
    data['skills'] = [s for s in raw.get('skills', []) if isinstance(s, str) and NAME.fullmatch(s)]
    return data


def _text(value, label):
    if not isinstance(value, str):
        raise ValueError(f'{label} must be text.')
    value = value.strip()
    if len(value) > TEXT_MAX:
        raise ValueError(f'{label} is longer than {TEXT_MAX} characters.')
    return value


def _edit(folder: Path, change) -> dict:
    with _lock:
        data = load(folder)
        change(data)
        session._atomic_write_json(folder / FILE, data)
        return data


def _find(data: dict, key) -> dict:
    item = next((m for m in data['memories'] if m['id'] == key), None)
    if item is None:
        raise ValueError('That memory is no longer there. Refresh.')
    return item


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
        elif action == 'duty':
            text = _text(data.get('text', ''), 'Duties')
            _edit(c.dir, lambda d: d.update(duty=text))
        elif action == 'memory-add':
            text = _text(data.get('text'), 'Memory')
            if not text:
                raise ValueError('Write what to remember.')
            def add(d):
                if len(d['memories']) >= MEMORY_MAX:
                    raise ValueError(f'At most {MEMORY_MAX} memories per conversation.')
                d['memories'].append({'id': uuid.uuid4().hex, 'text': text})
            _edit(c.dir, add)
        elif action == 'memory-edit':
            key, text = data.get('id'), _text(data.get('text'), 'Memory')
            if not text:
                raise ValueError('Write what to remember.')
            _edit(c.dir, lambda d: _find(d, key).update(text=text))
        elif action == 'memory-delete':
            key = data.get('id')
            _edit(c.dir, lambda d: d['memories'].remove(_find(d, key)))
        elif action == 'skill-pin':
            name = str(data.get('name') or '').lower()
            if not NAME.fullmatch(name):
                raise ValueError('Unknown skill.')
            offered = {s['name'].lower() for s in _skills(c)}
            if name not in offered:
                raise ValueError('That skill is not offered in this conversation.')
            def pin(d):
                if name not in d['skills']:
                    if len(d['skills']) >= SKILL_MAX:
                        raise ValueError(f'At most {SKILL_MAX} pinned skills per conversation.')
                    d['skills'].append(name)
            _edit(c.dir, pin)
        elif action == 'skill-unpin':
            name = str(data.get('name') or '').lower()
            _edit(c.dir, lambda d: d['skills'].remove(name) if name in d['skills'] else None)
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
            'enabled': data['enabled'], 'duty': data['duty'], 'memories': data['memories'],
            # A pinned skill no longer offered (deleted, or the project is not trusted) is kept but not shown as pinned.
            'skills': [s for s in data['skills'] if s in known],
            'offered': offered,
            **({'schedule': schedule(c, hub)} if hub is not None else {})}
