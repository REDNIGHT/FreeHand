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
    match = re.search(r'<schedule>\s*(\{[^<>]{1,1500}\})\s*</schedule>\s*\Z', reply, re.S)
    if not match or reply.count('<schedule>') != 1:
        return 'invalid', None, ''
    try:
        data = json.loads(match[1], object_pairs_hook=unique_keys)
        action = data['action']
        reason = data['reason']
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500:
            raise ValueError
        keys = data.keys() - {'action', 'reason'}
        if not keys and action in ('complete', 'pause'):
            return action, None, reason
        if not keys and action == 'wait_event' and event:
            return action, now + event, reason
        if action != 'wake':
            raise ValueError
        if keys == {'after_minutes'} and type(data['after_minutes']) is int:
            due = now + data['after_minutes'] * 60
        elif keys == {'at'}:
            at = datetime.fromisoformat(data['at'].replace('Z', '+00:00'))
            if not at.tzinfo:
                raise ValueError
            due = int(at.timestamp())
        else:
            raise ValueError
        if now + 300 <= due <= now + 366 * 86400:
            return ('delay' if 'after_minutes' in keys else action), due, reason
    except (TypeError, KeyError, AttributeError, ValueError, OverflowError, RecursionError):
        pass
    return 'invalid', None, ''
