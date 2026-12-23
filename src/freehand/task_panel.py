"""Project-relative tasks, versioned alongside the code in each checkout."""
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
import uuid

from freehand import checkout_guard, safepath, session

STATUSES = ('todo', 'in_progress', 'pending_confirmation', 'blocked', 'pending_review', 'completed',
            'paused', 'cancelled')
PROGRESS = {'status', 'progress', 'summary', 'completed', 'remaining', 'next_step', 'blocker'}
EDIT = {'title', 'description', 'status', 'progress', 'priority', 'value', 'difficulty', 'user_note', 'summary'}
DETAILS = {'references', 'acceptance', 'dependencies', 'expected_benefit', 'plan'}
_ID = re.compile(r'T-(?:[0-9]{4,}|[0-9a-f]{12})')
_ARCHIVE = re.compile(rf'({_ID.pattern})\.([0-9a-f]{{24}})\.json')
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
    return datetime.now(timezone.utc).isoformat()


class Board:
    def __init__(self, root):
        self.root = root
        require(root.resolve() == root and (not root.exists() or root.is_dir()), '任务目录不可用')
        self.directory = root / 'active'
        self.archive = root / 'completed'
        self.active = {}
        self.files = {}
        if root.exists():
            safepath.check_within(root, self.directory / 'entry')
            safepath.check_within(root, self.archive / 'entry')
        if self.directory.exists():
            for path in sorted(self.directory.glob('T-*.json')):
                item = read(path)
                validate(item)
                require(_ID.fullmatch(path.stem) and item.get('id') == path.stem, f'{path.name} 与任务编号不符')
                self.active[path.stem] = item
        self.titles = {title_key(t['title']) for t in self.items}
        # The title digest lets discovery skip archived names without reading any archived task.
        if self.archive.exists():
            for path in self.archive.iterdir():
                match = _ARCHIVE.fullmatch(path.name)
                if match:
                    key, title = match.groups()
                    require(key not in self.files and not path.is_symlink() and path.is_file(), '归档文件重复或无效')
                    self.files[key] = path
                    self.titles.add(title)

    @property
    def items(self):
        return list(self.active.values())

    def save(self, item):
        key = item['id']
        session._atomic_write_json(self.directory / f'{key}.json', item)
        self.active[key] = item

    def migrate(self):
        # Only a manual refresh may split a v1 list. Identical files allow retry after interruption.
        path = self.root / 'tasks.json'
        if not path.exists():
            return
        doc = read(path)
        require(isinstance(doc, dict) and doc.get('version') == 1 and isinstance(doc.get('tasks'), list),
                'tasks.json 不是版本 1 的任务列表，未修改文件')
        backup = self.root / 'tasks.json.bak'
        require(not backup.exists() and not backup.is_symlink(), '请先移开已有的 tasks.json.bak')
        keys = set()
        for item in doc['tasks']:
            validate(item)
            key = item.get('id')
            require(_ID.fullmatch(str(key)) and key not in keys, '任务编号无效或重复')
            require(key not in self.active or self.active[key] == item, f'{key} 已存在不同内容，未迁移')
            keys.add(key)
        for item in doc['tasks']:
            if item['id'] not in self.active:
                self.save(item)
        path.rename(backup)

    def snapshot(self):
        return {'tasks': self.items, 'count': len(self.files), 'revision': digest(self.active)}

    def add(self, rows, *, discover=False):
        require(isinstance(rows, list), '需要任务数组')
        pending = {}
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
            key = 'T-' + uuid.uuid4().hex[:12]
            require(key not in self.active and key not in self.files and key not in pending, '任务编号冲突，请重试')
            pending[key] = dict(item, id=key, created_at=now(), updated_at=now())
        for item in pending.values():
            self.save(item)

    def update(self, key, patch, *, execution=False):
        item = self.active[key]
        fields = PROGRESS if execution else EDIT
        require(isinstance(patch, dict) and patch and patch.keys() <= fields, '修改字段无效')
        if execution:
            require(patch.get('status') in ('in_progress', 'pending_review', 'pending_confirmation', 'blocked'),
                    '执行结果应为进行中、待验收、待确认或已阻塞')
        if 'title' in patch and title_key(str(patch['title'])) != title_key(item['title']):
            require(title_key(str(patch['title'])) not in self.titles, '同名任务已存在')
        item = dict(item, **patch, updated_at=now())
        validate(item)
        self.save(item)

    def archived(self, key):
        item = read(self.files[key])
        validate(item)
        require(item.get('id') == key and item['status'] == 'completed', '归档任务与编号不符')
        return item

    def refresh(self):
        self.migrate()
        for item in self.items:
            if item['status'] != 'completed':
                continue
            key = item['id']
            source = self.directory / f'{key}.json'
            if key in self.files:
                require(self.archived(key) == item, f'{key} 归档内容冲突，已保留原文件')
                source.unlink()
            else:
                self.archive.mkdir(exist_ok=True)
                path = self.archive / f"{key}.{title_key(item['title'])}.json"
                source.rename(path)
                self.files[key] = path
            del self.active[key]

    def reopen(self, key, expected):
        require(key in self.files, '任务已移出归档，请刷新')
        item = self.archived(key)
        require(digest(item) == expected, '归档已变化，请重新展开')
        restored = dict(item, status='todo')
        if key in self.active:
            require(self.active[key] == restored, '同编号任务已存在')
        else:
            self.save(restored)
        self.files.pop(key).unlink()


def locked():
    return checkout_guard.exclusive(_lock, session.sessions_dir().parent / 'task-panel.lock', blocking=True)


def state_file(c):
    return safepath.check_within(c.dir, c.dir / '.state' / 'task-panel.json')


def settings_file(c):
    project = session.project_path(session.info(c.dir)) or str(c.cwd)
    return session.sessions_dir().parent / 'task-folders' / f'{digest(project)}.json'


def location(c):
    relative = read(settings_file(c), '.tasks')
    require(isinstance(relative, str) and not Path(relative).is_absolute(), '项目任务路径无效')
    return {'path': relative, 'cwd': str(c.cwd)}


def folder(c, raw):
    require(isinstance(raw, str) and raw.strip(), '请输入工作树内的相对路径')
    base = c.cwd.resolve(strict=True)
    path = Path(raw)
    if path.is_absolute():  # Native folder pickers return an absolute path.
        require(path.is_relative_to(base), '请选择当前工作树内的目录')
        path = path.relative_to(base)
    require(path.parts and not path.anchor and not any(part.lower() in ('..', '.git', '.hg') for part in path.parts),
            '请选择当前工作树内的普通子目录')
    root = safepath.check_within(base, base / path / 'entry').parent
    return root


def current_root(c):
    return folder(c, location(c)['path'])


def api(hub, c, data):
    from freehand.extensions import task_turn

    action = data.get('action')
    with c.folder_lock, locked():
        config = location(c)
        if action == 'binding':
            return config
        require(all(data.get(k) == v for k, v in config.items()), '工作树或任务目录已更改，请重新打开面板')
        if action == 'bind':
            target = folder(c, data.get('directory'))
            relative = target.relative_to(c.cwd.resolve()).as_posix()
            session._atomic_write_json(settings_file(c), relative)
            return location(c)
        root = folder(c, config['path'])
        if action == 'open':
            root.mkdir(parents=True, exist_ok=True)
            if sys.platform == 'win32':
                os.startfile(str(root))
            else:
                subprocess.Popen(['/usr/bin/open' if sys.platform == 'darwin' else 'xdg-open', str(root)])
            return {}
        board = Board(root)
        key = data.get('id')
        if action == 'refresh':
            board.refresh()
            last = read(state_file(c), {})
            note = last.get('message', '') if last.get('root') == str(root) else ''
            return {**board.snapshot(), 'message': note}
        require(not (root / 'tasks.json').exists(), '请先手动刷新，迁移旧版任务列表')
        if action == 'completed':
            rows = [board.archived(k) for k in sorted(board.files, reverse=True)]
            return {'tasks': rows, 'versions': {t['id']: digest(t) for t in rows}}
        if action != 'discover':
            require(data.get('revision') == digest(board.active), '任务已变化，请刷新后重试')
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
