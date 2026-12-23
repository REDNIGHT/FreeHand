"""Project-relative tasks, versioned alongside the code in each checkout."""
from __future__ import annotations

import contextlib
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
from types import SimpleNamespace
import unicodedata
import uuid

from freehand import checkout_guard, safepath, session

STATUSES = ('todo', 'in_progress', 'pending_confirmation', 'blocked', 'pending_review', 'completed',
            'paused', 'cancelled')
EXECUTION_STATUSES = ('in_progress', 'pending_review', 'pending_confirmation', 'blocked')
PROGRESS = {'status', 'progress', 'summary', 'completed', 'remaining', 'next_step', 'blocker'}
EDIT = {'title', 'description', 'status', 'progress', 'priority', 'value', 'difficulty', 'user_note', 'summary'}
DETAILS = {'references', 'acceptance', 'dependencies', 'expected_benefit', 'plan'}
_ID = re.compile(r'T-(?:[0-9]{4,}|[0-9a-f]{12})')
_ARCHIVE = re.compile(rf'({_ID.pattern})(?:\.[0-9a-f]{{24}})?\.json')
_CONFLICT = re.compile(r'^(?:<{7}|>{7})(?: |$)|^={7}$', re.M)
_lock = threading.Lock()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def title_key(title):
    return digest(''.join(unicodedata.normalize('NFKC', title).casefold().split()))[:24]


def now():
    return datetime.now(timezone.utc).isoformat()


def read(path, default=None):
    require(not path.is_symlink(), f'不支持符号链接：{path.name}')
    if not path.exists():
        return default
    require(path.is_file(), f'不是普通文件：{path.name}')
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except ValueError as exc:
        raise ValueError(f'{path.name} 格式错误：{exc}') from None


def validate(item, *, execution=False):
    if execution:
        require(isinstance(item, dict) and item.keys() <= PROGRESS, '修改字段无效')
        require(item.get('status') in EXECUTION_STATUSES, '执行结果应为进行中、待验收、待确认或已阻塞')
    else:
        require(isinstance(item, dict) and isinstance(item.get('title'), str) and item['title'].strip(),
                '任务名称不能为空')
        require(item.get('status') in STATUSES, '任务状态无效')
    require(item.get('priority') in (None, 'P0', 'P1', 'P2', 'P3'), '任务优先级无效')
    for key in ('progress', 'value', 'difficulty'):
        value = item.get(key)
        low, high = (0, 100) if key == 'progress' else (1, 5)
        require(value is None or type(value) is int and low <= value <= high, f'{key} 应介于 {low} 和 {high} 之间')
    for key in ('references', 'acceptance', 'completed', 'remaining', 'dependencies'):
        values = item.get(key, [])
        require(isinstance(values, list) and all(isinstance(s, str) for s in values),
                f'{key} 应是文本数组')
    for key in ('description', 'user_note', 'summary', 'blocker', 'next_step', 'plan', 'expected_benefit'):
        require(isinstance(item.get(key, ''), str), f'{key} 应为文本')
    for key in ('created_at', 'updated_at', 'completed_at'):
        require(item.get(key) is None or isinstance(item[key], str), f'{key} 应为文本')


def ensure_root(root):
    require(root.resolve() == root and (not root.exists() or root.is_dir()), '任务目录不可用')
    if root.exists():
        safepath.check_within(root, root / 'active' / 'entry')
        safepath.check_within(root, root / 'completed' / 'entry')


def load_task(path, key, *, archived=False):
    try:
        require(not path.is_symlink(), '不支持符号链接')
        require(path.exists(), '文件不存在，请刷新后重试')
        require(path.is_file(), '不是普通文件')
        raw = path.read_text(encoding='utf-8')
        if _CONFLICT.search(raw):
            raise ValueError('包含合并冲突标记，请先解决冲突')
        item = json.loads(raw)
        validate(item)
        require(item.get('id') == key, f'任务编号与文件名不符（应为 {key}）')
        require(not archived or item['status'] == 'completed', '归档任务不是已完成状态')
        if item['status'] == 'completed':
            archive_time(item)
        # Reject non-finite numbers and unpaired surrogates even in user-defined fields before returning a list.
        json.dumps(item, allow_nan=False, ensure_ascii=False).encode()
        return item
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError(f'{path.parent.name}/{path.name}：{exc}') from None


def active_path(root, key):
    require(isinstance(key, str) and _ID.fullmatch(key), '缺少或无效的任务编号')
    return root / 'active' / f'{key}.json'


def load_active(root, key, expected):
    ensure_root(root)
    item = load_task(active_path(root, key), key)
    require(digest(item) == expected, f'{key} 与其他修改冲突，未覆盖现有内容，请保留输入并刷新后重试')
    return item


def archive_entries(root, issues):
    # Count and reserve ids by filename, including independent archives with a title suffix.
    entries = {}
    for path in sorted((root / 'completed').glob('T-*.json')):
        match = _ARCHIVE.fullmatch(path.name)
        if not match:
            issues.append({'file': f'completed/{path.name}', 'reason': '归档文件名无效'})
            continue
        key = match[1]
        if key in entries:
            issues.append({'file': f'completed/{path.name}', 'reason': f'{key} 归档编号重复，请手动核对'})
            entries[key] = None
        elif path.is_symlink() or not path.is_file():
            issues.append({'file': f'completed/{path.name}', 'reason': '不是普通文件或为符号链接'})
            entries[key] = None
        else:
            entries[key] = path
    return entries


def collect(paths, issues, *, archived=False):
    items = {}
    for key, path in paths.items():
        if not path:
            continue
        try:
            require(_ID.fullmatch(key), '任务编号无效')
            items[key] = load_task(path, key, archived=archived)
        except ValueError as exc:
            label = f'{path.parent.name}/{path.name}'
            issues.append({'file': label, 'reason': str(exc).removeprefix(label + '：')})
    return items


def snapshot(rows, files, issues):
    return {'tasks': rows, 'count': sum(bool(p) for p in files.values()), 'issues': issues,
            'versions': {t['id']: digest(t) for t in rows}}


def archive_time(item):
    stamp = item.get('completed_at') or item.get('updated_at') or item.get('created_at')
    if not stamp:
        return datetime.min.replace(tzinfo=timezone.utc)
    value = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def list_archived(root):
    ensure_root(root)
    issues = []
    files = archive_entries(root, issues)
    items = collect(files, issues, archived=True)
    rows = sorted(items.values(), key=archive_time, reverse=True)
    return snapshot(rows, files, issues)


def create_task(root, item):
    # Publishing with a hard link, unlike replace/rename, cannot clobber a newly arrived file.
    target = active_path(root, item['id'])
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f'.{uuid.uuid4().hex}.tmp')
    try:
        tmp.write_text(json.dumps(item, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        os.link(tmp, target)
    except FileExistsError:
        raise ValueError(f'active/{target.name} 已存在，未覆盖') from None
    finally:
        tmp.unlink(missing_ok=True)


def update_task(root, key, patch, *, expected, execution=False):
    if execution:
        validate(patch, execution=True)
    else:
        require(isinstance(patch, dict) and patch and patch.keys() <= EDIT, '修改字段无效')
    item = load_active(root, key, expected)
    updated = dict(item, **patch, updated_at=now())
    validate(updated)
    if 'title' in patch and title_key(updated['title']) != title_key(item['title']):
        board = Board(root)
        require(board.active.get(key) == item, f'{key} 已变化，未覆盖')
        require(title_key(updated['title']) not in board.titles(), '同名任务已存在')
    if updated['status'] == 'completed':
        updated['completed_at'] = item.get('completed_at') or updated['updated_at']
    else:
        updated.pop('completed_at', None)
    session._atomic_write_json(active_path(root, key), updated)
    return updated


def reopen_task(root, key, expected):
    ensure_root(root)
    require(isinstance(key, str) and _ID.fullmatch(key), '缺少或无效的任务编号')
    files = archive_entries(root, [])
    path = files.get(key)
    require(path, f'{key} 归档缺失或重复，请重新展开')
    item = load_task(path, key, archived=True)
    require(digest(item) == expected, f'{key} 归档已变化，未覆盖，请重新展开')
    item.pop('completed_at', None)
    item['status'] = 'todo'
    create_task(root, item)
    path.unlink()
    return item, sum(bool(p) for p in files.values()) - 1


class Board:
    def __init__(self, root):
        self.root = root
        ensure_root(root)
        self.directory = root / 'active'
        self.archive = root / 'completed'
        self.issues = []
        paths = {path.stem: path for path in sorted(self.directory.glob('T-*.json'))}
        self.active = collect(paths, self.issues)
        self.files = archive_entries(root, self.issues)

    @property
    def items(self):
        return list(self.active.values())

    def titles(self):
        return {title_key(t['title']) for t in self.items}

    def refresh(self):
        for key, item in list(self.active.items()):
            source = active_path(self.root, key)
            try:
                require(key not in self.files, f'{key} 已存在于 completed，已保留原文件')
                if item['status'] != 'completed':
                    continue
                self.archive.mkdir(exist_ok=True)
                dest = self.archive / source.name
                require(load_task(source, key) == item, '任务已变更，未归档')
                os.link(source, dest)
                self.files[key] = dest
                source.unlink()
                del self.active[key]
            except (ValueError, OSError) as exc:
                self.issues.append({'file': f'active/{source.name}', 'reason': str(exc)})

    def snapshot(self):
        duplicates = [key for key in self.active if self.files.get(key)]
        return {**snapshot(self.items, self.files, self.issues), 'duplicates': duplicates}

    def add(self, rows, *, discover=False):
        require(isinstance(rows, list), '需要任务数组')
        titles = self.titles()
        if discover and rows:
            # Only explicit AI import needs archived titles. Never keep the archived bodies in the board.
            for key, path in self.files.items():
                if path:
                    with contextlib.suppress(ValueError):
                        titles.add(title_key(load_task(path, key, archived=True)['title']))
        pending = {}
        fields = (EDIT | PROGRESS | DETAILS) - {'user_note'} if discover else EDIT
        for row in rows:
            require(isinstance(row, dict), '任务格式无效')
            if discover and 'id' in row:
                continue  # An AI suggestion can never address an existing task.
            item = {'status': 'todo', **{k: row[k] for k in row.keys() & fields}}
            validate(item)
            title = title_key(item['title'])
            if title in titles:
                require(discover, '同名活动任务已存在')
                continue
            titles.add(title)
            key = 'T-' + uuid.uuid4().hex[:12]
            require(key not in self.active and key not in self.files and key not in pending, '任务编号冲突，请重试')
            pending[key] = dict(item, id=key, created_at=now(), updated_at=now())
        for item in pending.values():
            create_task(self.root, item)
        self.active.update(pending)
        return list(pending.values())


def locked():
    return checkout_guard.exclusive(_lock, session.sessions_dir().parent / 'task-panel.lock', blocking=True)


def state_file(c):
    return safepath.check_within(c.dir, c.dir / '.state' / 'task-panel.json')


def turn_state_file(c_dir):
    return safepath.check_within(c_dir, c_dir / '.state' / 'task-panel-turn.json')


def read_turn_state(c_dir):
    state = read(turn_state_file(c_dir), None)
    return state if isinstance(state, dict) else None


def write_turn_state(c_dir, state):
    session._atomic_write_json(turn_state_file(c_dir), state)


def clear_turn_state(c_dir):
    with contextlib.suppress(OSError):
        turn_state_file(c_dir).unlink(missing_ok=True)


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


def update_execution_cli(c, key, patch):
    with locked():
        root = current_root(c)
        state = read_turn_state(c.dir) or {}
        require(state.get('root') == str(root) and state.get('id') == key,
                '当前对话没有在执行该任务，未更新任务文件')
        item = update_task(root, key, patch, expected=state.get('version'), execution=True)
        write_turn_state(c.dir, {**state, 'version': digest(item), 'written': True})
        return item


def register(sub):
    parser = sub.add_parser('task', help="update a task's execution progress for the current conversation")
    parser.set_defaults(func=command)
    actions = parser.add_subparsers(dest='operation', required=True)
    update = actions.add_parser('update', help='validate and save execution fields of the active task')
    update.add_argument('id', metavar='ID')
    update.add_argument('--json', dest='payload', required=True,
                        help='JSON object with execution fields; "-" reads standard input')


def command(args):
    try:
        raw = sys.stdin.read() if args.payload == '-' else args.payload
        try:
            patch = json.loads(raw)
        except ValueError as exc:
            raise ValueError(f'--json 格式错误：{exc}') from None
        current = os.environ.get('FREEHAND_SESSION')
        info = session.info(Path(current), with_title=False) if current else {}
        require(info.get('cwd'), '没有当前对话，未更新任务文件')
        c = SimpleNamespace(dir=Path(current), cwd=Path(info['cwd']))
        item = update_execution_cli(c, args.id, patch)
        print(f"已更新 {item['id']} 的执行信息")
    except (ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


def api(hub, c, data):
    from freehand.extensions import task_turn

    action = data.get('action')
    with c.folder_lock, locked():
        config = location(c)
        if action == 'binding':
            return config
        require(all(data.get(k) == v for k, v in config.items()),
                '工作树或任务目录已更改，请重新打开面板')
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
        key = data.get('id')
        if action == 'refresh':
            board = Board(root)
            board.refresh()
            last = read(state_file(c), {})
            note = last.get('message', '') if last.get('root') == str(root) else ''
            return {**board.snapshot(), 'message': note}
        if action == 'completed':
            return list_archived(root)
        if action == 'new':
            item = Board(root).add([data.get('item')])[0]
            return {'task': item, 'version': digest(item)}
        if action == 'edit':
            item = update_task(root, key, data.get('item'), expected=data.get('version'))
            return {'task': item, 'version': digest(item)}
        if action == 'reopen':
            item, count = reopen_task(root, key, data.get('version'))
            return {'task': item, 'version': digest(item), 'count': count}
        if action == 'execute':
            item = load_active(root, key, data.get('version'))
            require(item['status'] not in ('completed', 'cancelled'), '请先恢复任务')
        elif action == 'discover':
            item = None
        else:
            raise ValueError('未知任务操作')
    return task_turn.start(hub, c, root, item, bool(item and data.get('child') is True))
