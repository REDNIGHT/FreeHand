"""One task folder per conversation. Only a manual refresh moves completed records out of the active file."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import unicodedata

from freehand import checkout_guard, safepath, session

STATUSES = ('todo', 'in_progress', 'pending_confirmation', 'blocked', 'pending_review', 'completed',
            'paused', 'cancelled')
PROGRESS = {'status', 'progress', 'summary', 'completed', 'remaining', 'next_step', 'blocker'}
EDIT = {'title', 'description', 'status', 'progress', 'priority', 'value', 'difficulty', 'user_note', 'summary'}
DETAILS = {'references', 'acceptance', 'dependencies', 'expected_benefit', 'plan'}
_ARCHIVE = re.compile(r'(T-\d{4,})\.([0-9a-f]{24})\.json')
_lock = threading.Lock()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def title_key(title):
    return digest(''.join(unicodedata.normalize('NFKC', title).casefold().split()))[:24]


def read(path, default=None):
    require(not path.is_symlink(), f'不支持符号链接：{path.name}')
    if not path.exists():
        return default
    require(path.is_file(), f'不是普通文件：{path.name}')
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except ValueError as exc:
        raise ValueError(f'{path.name} 格式错误：{exc}') from None


def validate(item):
    require(isinstance(item, dict) and isinstance(item.get('title'), str) and item['title'].strip(), '任务名称不能为空')
    require(item.get('status') in STATUSES, '任务状态无效')
    require(item.get('priority') in (None, 'P0', 'P1', 'P2', 'P3'), '任务优先级无效')
    for key in ('progress', 'value', 'difficulty'):
        value = item.get(key)
        low, high = (0, 100) if key == 'progress' else (1, 5)
        require(value is None or type(value) is int and low <= value <= high, f'{key} 应介于 {low} 和 {high} 之间')
    for key in ('references', 'acceptance', 'completed', 'remaining', 'dependencies'):
        values = item.get(key, [])
        require(isinstance(values, list) and all(isinstance(s, str) for s in values), f'{key} 应是文本数组')
    for key in ('description', 'user_note', 'summary', 'blocker', 'next_step', 'plan', 'expected_benefit'):
        require(isinstance(item.get(key, ''), str), f'{key} 应为文本')


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


class Board:
    def __init__(self, root):
        self.root = root
        require(root.is_dir() and root.resolve() == root, '任务目录已移动，请重新绑定')
        self.path = root / 'tasks.json'
        self.archive = root / 'completed'
        safepath.check_within(root, self.archive / 'entry')
        self.doc = read(self.path, {'version': 1, 'tasks': []})
        require(isinstance(self.doc, dict) and self.doc.get('version') == 1
                and isinstance(self.doc.get('tasks'), list), 'tasks.json 不是版本 1 的任务列表，未修改文件')
        self.items = self.doc['tasks']
        self.active = {}
        for item in self.items:
            validate(item)
            key = item.get('id')
            require(re.fullmatch(r'T-\d{4,}', str(key)) and key not in self.active, '任务编号无效或重复')
            self.active[key] = item
        # A filename carries just enough for deduplication; no archive payloads on a collapsed list.
        self.files = {}
        self.titles = {title_key(t['title']) for t in self.items}
        if self.archive.exists():
            for path in self.archive.iterdir():
                match = _ARCHIVE.fullmatch(path.name)
                if match:
                    key, title = match.groups()
                    require(key not in self.files and not path.is_symlink() and path.is_file(), '归档文件重复或无效')
                    self.files[key] = path
                    self.titles.add(title)

    def save(self):
        session._atomic_write_json(self.path, self.doc)

    def snapshot(self):
        return {'tasks': self.items, 'count': len(self.files), 'revision': digest(self.doc)}

    def add(self, rows, *, discover=False):
        require(isinstance(rows, list), '需要任务数组')
        number = max((int(k[2:]) for k in self.active.keys() | self.files.keys()), default=0)
        for row in rows:
            require(isinstance(row, dict), '任务格式无效')
            if discover and 'id' in row:
                continue  # An AI suggestion can never address an existing task.
            fields = (EDIT | PROGRESS | DETAILS) - {'user_note'} if discover else EDIT
            item = {'status': 'todo', **{k: row[k] for k in row.keys() & fields}}
            validate(item)
            title = title_key(item['title'])
            if title in self.titles:
                require(discover, '同名任务已存在（含已完成）')
                continue
            self.titles.add(title)
            number += 1
            key = f'T-{number:04d}'
            self.active[key] = dict(item, id=key, created_at=now(), updated_at=now())
            self.items.append(self.active[key])
        self.save()

    def update(self, key, patch, *, execution=False):
        item = self.active[key]
        fields = PROGRESS if execution else EDIT
        require(isinstance(patch, dict) and patch and patch.keys() <= fields, '修改字段无效')
        if execution:
            require(patch.get('status') in ('in_progress', 'pending_review', 'pending_confirmation', 'blocked'),
                    '执行结果应为进行中、待验收、待确认或已阻塞')
        if 'title' in patch and title_key(str(patch['title'])) != title_key(item['title']):
            require(title_key(str(patch['title'])) not in self.titles, '同名任务已存在')
        item.update(patch, updated_at=now())
        validate(item)
        self.save()

    def archived(self, key):
        item = read(self.files[key])
        validate(item)
        require(item.get('id') == key and item['status'] == 'completed', '归档任务与编号不符')
        return item

    def refresh(self):
        keep = []
        for item in self.items:
            key = item['id']
            if item['status'] != 'completed':
                keep.append(item)
                continue
            if key in self.files:
                # A failed active-file replacement may leave an identical copy; never overwrite a conflict.
                require(self.archived(key) == item, f'{key} 归档内容冲突，已保留原文件')
            else:
                path = self.archive / f"{key}.{title_key(item['title'])}.json"
                session._atomic_write_json(path, item)
                self.files[key] = path
        if len(keep) != len(self.items):
            self.active = {item['id']: item for item in keep}
            self.items[:] = keep
            self.save()

    def reopen(self, key, expected):
        require(key in self.files, '任务已移出归档，请刷新')
        item = self.archived(key)
        require(digest(item) == expected, '归档已变化，请重新展开')
        restored = dict(item, status='todo')
        if key in self.active:
            require(self.active[key] == restored, '同编号任务已存在')
        else:
            self.active[key] = restored
            self.items.append(restored)
            self.save()
        self.files.pop(key).unlink()


def locked():
    return checkout_guard.exclusive(_lock, session.sessions_dir().parent / 'task-panel.lock', blocking=True)


def state_file(c):
    return safepath.check_within(c.dir, c.dir / '.state' / 'task-panel.json')


def binding(c):
    data = read(state_file(c), {})
    require(isinstance(data, dict) and isinstance(data.get('path', ''), str), '任务绑定无效')
    return data


def bind(c, path):
    session._atomic_write_json(state_file(c), {'path': path})
    return {'path': path}


def api(hub, c, data):
    from freehand.extensions import task_turn

    action = data.get('action')
    with locked():
        config = binding(c)
        path = config.get('path', '')
        if action == 'binding':
            return {'path': path}
        require(path == data.get('path'), '任务目录已更改，请重新打开面板')
        if action == 'bind':
            raw = data.get('directory')
            require(isinstance(raw, str) and (not raw or Path(raw).expanduser().is_absolute()), '请输入绝对目录路径')
            return bind(c, str(hub.folder(raw)) if raw else '')
        require(path, '请先绑定任务目录')
        root = Path(path)
        if action == 'open':
            require(root.is_dir() and root.resolve() == root, '请重新选择任务目录')
            if sys.platform == 'win32':
                os.startfile(str(root))
            else:
                subprocess.Popen(['/usr/bin/open' if sys.platform == 'darwin' else 'xdg-open', str(root)])
            return {}
        board = Board(root)
        key = data.get('id')
        if action == 'refresh':
            board.refresh()
            return {**board.snapshot(), 'message': config.get('message', '')}
        if action == 'completed':
            rows = [board.archived(k) for k in sorted(board.files, reverse=True)]
            return {'tasks': rows, 'versions': {t['id']: digest(t) for t in rows}}
        if action != 'discover':
            require(data.get('revision') == digest(board.doc), '任务已变化，请刷新后重试')
        if action in ('edit', 'reopen', 'execute'):
            require(isinstance(key, str), '缺少任务编号')
        if action == 'new':
            board.add([data.get('item')])
        elif action == 'reopen':
            board.reopen(key, data.get('version'))
        elif action == 'edit':
            require(key in board.active, '任务不存在')
            board.update(key, data.get('item'))
        elif action in ('discover', 'execute'):
            if action == 'execute':
                require(key in board.active and board.active[key]['status'] != 'completed', '请先重新打开任务')
            else:
                key = None
            item = board.active.get(key)
        else:
            raise ValueError('未知任务操作')
        if action not in ('discover', 'execute'):
            return board.snapshot()
    return task_turn.start(hub, c, root, item, bool(item and data.get('child') is True))
