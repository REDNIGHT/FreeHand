"""Only a successful, explicitly opted-in turn's final answer can request another wake."""
from __future__ import annotations

import json
import re
from datetime import datetime


def unique_keys(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError
    return data


def decision(reply, now, event):
    invalid = 'invalid', None, ''
    if reply.count('<schedule>') != 1 or reply.count('</schedule>') != 1:
        return invalid
    before, _, body = reply.partition('<schedule>')
    raw, _, tail = body.partition('</schedule>')
    if tail.strip() and not (tail.strip() == '```' and re.search(r'(?m)^```(?:json|xml)?\s*\Z', before)):
        return invalid
    # Parse the JSON itself, not a subset of characters: reasons may contain ordinary comparisons.
    fence = re.fullmatch(r'```(?:json)?\s*(.*)\s*```', raw.strip(), re.S)
    try:
        data = json.loads(fence[1] if fence else raw, object_pairs_hook=unique_keys)
        action = data['action']
        reason = data.get('reason', '').strip()[:500]
        reason.encode('utf-8')
        keys = data.keys() - {'action', 'reason', 'note', 'summary', 'description'}
        if not keys and action in ('complete', 'pause'):
            return action, None, reason
        if not keys and action == 'wait_event' and event:
            return action, now + event, reason
        if action != 'wake':
            return invalid
        if keys == {'after_minutes'} and type(data['after_minutes']) is int:
            due = now + data['after_minutes'] * 60
        elif keys == {'at'}:
            at = datetime.fromisoformat(data['at'].replace('Z', '+00:00'))
            if not at.tzinfo:
                return invalid
            due = int(at.timestamp())
        else:
            return invalid
        if now + 60 <= due <= now + 366 * 86400:
            return ('delay' if 'after_minutes' in keys else action), due, reason
    except (TypeError, KeyError, AttributeError, ValueError, OverflowError, RecursionError, OSError):
        pass
    return invalid
