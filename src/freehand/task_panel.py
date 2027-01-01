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

from freehand import checkout_guard, safepath, session, workbench
from freehand.runtime import osutil

STATUSES = ('todo', 'in_progress', 'pending_confirmation', 'blocked', 'pending_review', 'completed',
            'paused', 'cancelled')
EXECUTION_STATUSES = ('in_progress', 'pending_review', 'pending_confirmation', 'blocked')
PROGRESS = {'status', 'progress', 'summary', 'completed', 'remaining', 'next_step', 'blocker'}
EDIT = {'title', 'description', 'status', 'progress', 'priority', 'value', 'difficulty', 'user_note', 'summary'}
DETAILS = {'references', 'acceptance', 'dependencies', 'expected_benefit', 'plan'}
_ID = re.compile(r'T-[0-9a-f]{12}')
_NAMED = re.compile(r'(.+)-([0-9a-f]{8})\.json')
_CONFLICT = re.compile(r'^(?:<{7}|>{7})(?: |$)|^={7}$', re.M)
_lock = threading.Lock()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def title_key(title):
    return ''.join(unicodedata.normalize('NFKC', title).casefold().split())


def title_hint(title):
    text = unicodedata.normalize('NFKC', title).casefold()
    return re.sub(r'[<>:"/\\|?*\x00-\x1f.\s-]', '', text) or '任务'


def now():
    return datetime.now(timezone.utc).isoformat()


def read(path, default=None):
    require(not osutil.is_link(path), f'不支持符号链接：{path.name}')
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


def short_id(key):
    return key[2:10]


def task_name(item):
    # Leave room for the suffix even on filesystems with a byte limit per component.
    title = unicodedata.normalize('NFC', item['title'])
    title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '-', title).strip(' .') or '任务'
    if len(title.encode()) > 200:
        title = title.encode()[:197].decode('utf-8', 'ignore') + '…'
    return f"{title}-{short_id(item['id'])}.json"


def matches_id(name, key):
    named = _NAMED.fullmatch(name)
    return bool(named and named[2] == short_id(key))


def load_task(path, key=None, *, archived=False):
    try:
        require(not osutil.is_link(path), '不支持符号链接')
        require(path.exists(), '文件已移动或存在修改冲突，请刷新后重试')
        require(path.is_file(), '不是普通文件')
        raw = path.read_text(encoding='utf-8')
        if _CONFLICT.search(raw):
            raise ValueError('包含合并冲突标记，请先解决冲突')
        item = json.loads(raw)
        validate(item)
        actual = item.get('id')
        require(isinstance(actual, str) and _ID.fullmatch(actual) and (not key or actual == key)
                and matches_id(path.name, actual), '任务编号与文件名不符')
        require(not archived or item['status'] == 'completed', '归档任务不是已完成状态')
        if item['status'] == 'completed':
            archive_time(item)
        # Reject non-finite numbers and unpaired surrogates even in user-defined fields before returning a list.
        json.dumps(item, allow_nan=False, ensure_ascii=False).encode()
        return item
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError(f'{path.parent.name}/{path.name}：{exc}') from None


def active_path(root, key, filename=None):
    require(isinstance(key, str) and _ID.fullmatch(key), '缺少或无效的任务编号')
    directory = root / 'active'
    if filename is None:
        # Command-line callers without a list snapshot may only have the id. Never read unrelated JSON.
        choices = list(directory.glob(f'*-{short_id(key)}.json'))
        require(len(choices) == 1, '任务文件已变更或存在重名，请刷新后重试')
        return choices[0]
    require(isinstance(filename, str) and Path(filename).name == filename and matches_id(filename, key),
            '任务文件名无效')
    return directory / filename


def load_active(root, key, expected, filename=None):
    ensure_root(root)
    path = active_path(root, key, filename)
    item = load_task(path, key)
    require(digest(item) == expected, '任务与其他修改冲突，未覆盖现有内容，请保留输入并刷新后重试')
    return path, item


def archive_entries(root, issues):
    # Named archives expose only a prefix. Never use it as the task's identity.
    entries = {}
    for path in sorted((root / 'completed').glob('*.json')):
        if not _NAMED.fullmatch(path.name):
            issues.append({'file': f'completed/{path.name}', 'reason': '归档文件名无效，须为任务名称-8位短编号.json'})
        elif osutil.is_link(path) or not path.is_file():
            issues.append({'file': f'completed/{path.name}', 'reason': '不是普通文件或为符号链接'})
        else:
            entries[path.name] = path
    return entries


def collect(paths, issues, *, archived=False):
    items, names, duplicates = {}, {}, set()
    for path in paths:
        try:
            item = load_task(path, archived=archived)
            key = item['id']
            if key in names:
                duplicates.add(key)
                raise ValueError(f'与 {names[key]} 的任务编号重复，请手动核对')
            items[key], names[key] = item, path.name
        except ValueError as exc:
            label = f'{path.parent.name}/{path.name}'
            issues.append({'file': label, 'reason': str(exc).removeprefix(label + '：')})
    for key in duplicates:
        del items[key], names[key]
    return items, names


def snapshot(rows, files, issues, names):
    return {'tasks': rows, 'count': len(files), 'issues': issues,
            'filenames': names, 'versions': {t['id']: digest(t) for t in rows}}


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
    items, names = collect(files.values(), issues, archived=True)
    rows = sorted(items.values(), key=archive_time, reverse=True)
    return snapshot(rows, files, issues, names)


def create_task(root, item, filename=None):
    # Publishing with a hard link, unlike replace/rename, cannot clobber a newly arrived file.
    target = active_path(root, item['id'], filename or task_name(item))
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f'.{uuid.uuid4().hex}.tmp')
    try:
        tmp.write_text(json.dumps(item, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        os.link(tmp, target)
    except FileExistsError:
        raise ValueError(f'active/{target.name} 已存在，未覆盖') from None
    finally:
        tmp.unlink(missing_ok=True)


def update_task(root, key, patch, *, expected, execution=False, filename=None):
    if execution:
        validate(patch, execution=True)
    else:
        require(isinstance(patch, dict) and patch and patch.keys() <= EDIT, '修改字段无效')
    source, item = load_active(root, key, expected, filename)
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
    name = task_name(updated) if item['title'] != updated['title'] else source.name
    if name == source.name:
        session._atomic_write_json(source, updated)
    else:
        target = source.with_name(name)
        if (name.casefold() == source.name.casefold() and target.is_file() and not osutil.is_link(target)
                and source.samefile(target)):
            source.rename(target)
            session._atomic_write_json(target, updated)
        else:
            create_task(root, updated, name)
            source.unlink()
    return updated, name


def reopen_task(root, key, expected, filename=None):
    ensure_root(root)
    require(isinstance(key, str) and _ID.fullmatch(key), '缺少或无效的任务编号')
    files = archive_entries(root, [])
    if filename is None:
        candidates = [p for p in files.values() if matches_id(p.name, key)]
        path = candidates[0] if len(candidates) == 1 else None
    else:
        path = files.get(filename) if isinstance(filename, str) else None
    require(path, '归档缺失或重复，请重新展开')
    item = load_task(path, key, archived=True)
    require(digest(item) == expected, '归档已变化，未覆盖，请重新展开')
    item.pop('completed_at', None)
    item['status'] = 'todo'
    name = path.name
    for other in (root / 'active').glob('*.json'):
        if other.name != name and matches_id(other.name, key):
            require(load_task(other)['id'] != key, '同编号任务已存在，未覆盖')
    create_task(root, item, name)
    path.unlink()
    return item, name, len(files) - 1


class ImportWriteError(ValueError):
    """An individual publication failed; earlier files in this batch are already visible."""


def draft_item(item, filename):
    return dict(id=item['id'], title=item['title'], priority=item.get('priority'), filename=filename)


class Board:
    def __init__(self, root):
        self.root = root
        ensure_root(root)
        self.directory = root / 'active'
        self.archive = root / 'completed'
        self.issues = []
        self.active, self.names = collect(sorted(self.directory.glob('*.json')), self.issues)
        self.files = archive_entries(root, self.issues)
        self.suspects = set()

    @property
    def items(self):
        return list(self.active.values())

    def titles(self):
        return {title_key(t['title']) for t in self.items}

    def refresh(self):
        # A rename in a different checkout can leave two titles for one id. Do not open archives to decide.
        named = {m[2]: name for name in self.files if (m := _NAMED.fullmatch(name))}
        for key, item in list(self.active.items()):
            source = self.directory / self.names[key]
            try:
                require(source.name not in self.files, '归档已存在，已保留原文件')
                if item['status'] != 'completed':
                    continue
                other = named.get(short_id(key))
                if other:
                    self.suspects.add(key)
                    raise ValueError(f'与 completed/{other} 短编号相同，未归档，请核对两份文件的完整编号')
                self.archive.mkdir(exist_ok=True)
                dest = self.archive / source.name
                require(load_task(source, key) == item, '任务已变更，未归档')
                os.link(source, dest)
                self.files[dest.name] = dest
                source.unlink()
                del self.names[key]
                del self.active[key]
            except (ValueError, OSError) as exc:
                self.issues.append({'file': f'active/{source.name}', 'reason': str(exc)})

    def snapshot(self):
        duplicates = [k for k, name in self.names.items()
                      if k in self.suspects or name in self.files]
        return {**snapshot(self.items, self.files, self.issues, self.names), 'duplicates': duplicates}

    def workflow_summary(self):
        unfinished = [item for key, item in self.active.items()
                      if item['status'] not in ('completed', 'cancelled') and self.names[key] not in self.files]
        first = min((item for item in unfinished if item['status'] == 'todo'), default=None,
                    key=lambda item: (item.get('priority') or 'Z', item.get('created_at') or ''))
        todo = draft_item(first, self.names[first['id']]) if first else None
        return {'count': len(unfinished), 'todo': todo}

    def _matching_archive_titles(self, rows):
        # Filenames are only a prefilter: sanitizing or truncating a title can lose information.
        candidates = {title_hint(row['title']) for row in rows
                      if isinstance(row, dict) and isinstance(row.get('title'), str)}
        if not candidates:
            return
        for path in self.files.values():
            title = _NAMED.fullmatch(path.name)[1]
            if not title.endswith('…') and title_hint(title) not in candidates:
                continue
            with contextlib.suppress(ValueError):
                yield title_key(load_task(path, archived=True)['title'])

    def add(self, rows, *, discover=False):
        require(isinstance(rows, list), '需要任务数组')
        titles = self.titles()
        titles.update(self._matching_archive_titles(rows))
        pending = {}
        fields = EDIT | PROGRESS | DETAILS
        if discover:
            fields.discard('user_note')
        for row in rows:
            require(isinstance(row, dict), '任务格式无效')
            if discover and 'id' in row:
                continue  # An AI suggestion can never address an existing task.
            require('id' not in row, '编号由应用生成')
            item = {'status': 'todo', **{k: row[k] for k in row.keys() & fields}}
            validate(item)
            for ref in item.get('references', []):
                path = Path(ref)
                require(path.parts and not path.anchor and '..' not in path.parts, '关联资料须使用工作树相对路径')
            title = title_key(item['title'])
            if title in titles:
                require(discover, '同名任务已存在')
                continue
            titles.add(title)
            key = 'T-' + uuid.uuid4().hex[:12]
            require(key not in self.active and key not in pending, '任务编号冲突，请重试')
            pending[key] = dict(item, id=key, created_at=now(), updated_at=now())
        for saved, (key, item) in enumerate(pending.items()):
            try:
                create_task(self.root, item)
            except (ValueError, OSError) as exc:
                if not discover:
                    raise
                remaining = len(pending) - saved - 1
                raise ImportWriteError(f'上次整理新增 {saved} 项，写入失败 1 项，未处理 {remaining} 项。'
                                       f'失败任务「{item["title"]}」：{exc}') from exc
            self.active[key] = item
            self.names[key] = task_name(item)
        return list(pending.values())


def locked():
    return checkout_guard.exclusive(_lock, session.sessions_dir().parent / 'task-panel.lock', blocking=True)


def state_file(folder):
    return safepath.check_within(folder, folder / '.state' / 'task-panel.json')


def turn_state_file(c_dir):
    return safepath.check_within(c_dir, c_dir / '.state' / 'task-panel-turn.json')


def read_turn_state(c_dir):
    state = read(turn_state_file(c_dir), None)
    return state if isinstance(state, dict) else None


def write_turn_state(c_dir, state):
    session._atomic_write_json(turn_state_file(c_dir), state)


def turn_lock(c_dir):
    # The version file is replaced after every progress update. The lock must stay on the same file.
    path = turn_state_file(c_dir).with_suffix('.lock')
    require(not osutil.is_link(path), f'不支持符号链接：{path.name}')
    return path.open('a+')


@contextlib.contextmanager
def execution(c_dir, state):
    with turn_lock(c_dir) as owner:
        try:
            osutil.lock(owner, blocking=False)
        except BlockingIOError:
            raise ValueError('请等待当前对话空闲') from None
        write_turn_state(c_dir, state)
        try:
            yield
        finally:
            with contextlib.suppress(OSError):
                turn_state_file(c_dir).unlink(missing_ok=True)


def executing(c_dir):
    # A later ordinary turn also holds the native session lock, but never the panel execution lock.
    if workbench.locked(c_dir):
        with turn_lock(c_dir) as probe:
            try:
                osutil.lock(probe, exclusive=False, blocking=False)
            except BlockingIOError:
                return True
    return False


def settings_file(c):
    info = session._header(c.dir)
    if c.workflow_stage:
        return flow_settings(info['tree_parent'])
    return project_settings(session.project_path(info) or str(c.cwd))


def flow_settings(fid):
    return project_settings('flow:' + fid)


def project_settings(project):
    return session.sessions_dir().parent / 'task-folders' / f'{digest(project)}.json'


def location(cwd, settings, update=None):
    sources = read(settings, [])
    require(isinstance(sources, list) and all(isinstance(s, str) for s in sources),
            '项目资料目录配置无效，应为路径列表，未修改原配置')
    if update is not None:
        require(update.get('directories') == sources, '资料目录已更改，请重新打开面板')
        sources = source_directories(cwd, update.get('directory'), update.get('picked'))
        session._atomic_write_json(settings, sources)
    return {'directories': sources, 'cwd': str(cwd)}


def folder(cwd, raw, *, picker=False):
    require(isinstance(raw, str) and raw.strip(), '请输入工作树内的相对路径')
    base = cwd.resolve(strict=True)
    path = Path(raw)
    if path.is_absolute():  # Native folder pickers return an absolute path.
        require(picker and path.is_relative_to(base), '请选择当前工作树内的目录')
        path = path.relative_to(base)
    require(path.parts and not path.anchor and not any(part.lower() in ('..', '.git', '.hg') for part in path.parts),
            '请选择当前工作树内的普通子目录')
    root = safepath.check_within(base, base / path / 'entry').parent
    return root


def current_root(c):
    return folder(c.cwd, '.tasks')


def workflow_summary(cwd: Path) -> dict | None:
    # A read-only count must not run Board.refresh(), which archives completed files.
    try:
        return Board(folder(cwd, '.tasks')).workflow_summary()
    except (OSError, ValueError):
        return None  # One unavailable checkout must not hide the other flows' counts.


def source_directory(cwd, raw, *, picker=False):
    relative = folder(cwd, raw, picker=picker).relative_to(cwd.resolve())
    require(relative.parts[0].casefold() != '.tasks', '任务数据目录不能作为资料目录')
    return relative.as_posix()


def source_directories(cwd, text, picked=None):
    require(isinstance(text, str), '资料目录配置无效')
    paths = [source_directory(cwd, part.strip()) for part in re.split('[;；]', text) if part.strip()]
    if picked:
        require(isinstance(picked, str) and not re.search('[;；]', picked), '资料目录名不能含分号')
        paths.append(source_directory(cwd, picked, picker=True))
    return list(dict.fromkeys(paths))


def update_execution_cli(c, key, patch):
    with locked():
        root = current_root(c)
        state = read_turn_state(c.dir) or {}
        require(state.get('root') == str(root) and state.get('id') == key and executing(c.dir),
                '当前对话没有在执行该任务，未更新任务文件')
        item, _ = update_task(root, key, patch, expected=state.get('version'), execution=True,
                              filename=state.get('filename'))
        write_turn_state(c.dir, {**state, 'version': digest(item)})
        return item


def register(sub):
    parser = sub.add_parser('task', help="create or update a task in the current checkout")
    parser.set_defaults(func=command)
    actions = parser.add_subparsers(dest='operation', required=True)
    create = actions.add_parser('create', help='create a task for an explicit request in this conversation')
    create.add_argument('--json', dest='payload', required=True,
                        help='task object with title and optional fields; "-" reads standard input')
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
        if args.operation == 'create':
            with locked():
                item = Board(current_root(c)).add([patch])[0]
            print(f"已创建任务：{item['title']}")
            return 0
        item = update_execution_cli(c, args.id, patch)
        print(f"已更新 {item['title']} 的执行信息")
    except (ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


def listing(root, folder, *, refresh):
    board = Board(root)
    if refresh:
        board.refresh()
    last = read(state_file(folder), {}) if folder else {}
    note = last.get('message', '') if last.get('root') == str(root) else ''
    return {**board.snapshot(), 'message': note, 'workflow': board.workflow_summary()}


def selected_task(root, data):
    path, item = load_active(root, data.get('id'), data.get('version'), data.get('filename'))
    require(item['status'] not in ('completed', 'cancelled'), '请先恢复任务')
    return path, item


def files(cwd, settings, data, *, report_dir, flow=False):
    """File operations always use the checkout resolved by the caller, never the visible chat's folder."""
    action = data.get('action')
    if action == 'binding':
        binding = location(cwd, settings)
        if flow:
            # Right-clicking a flow previews its list without archiving completed tasks.
            binding['board'] = listing(folder(cwd, '.tasks'), report_dir, refresh=False)
        return binding
    require(data.get('cwd') == str(cwd), '工作树已更改，请重新打开面板')
    if action == 'bind':
        return location(cwd, settings, data)
    root = folder(cwd, '.tasks')
    if action == 'open':
        root.mkdir(parents=True, exist_ok=True)
        if sys.platform == 'win32':
            os.startfile(str(root))
        else:
            subprocess.Popen(['/usr/bin/open' if sys.platform == 'darwin' else 'xdg-open', str(root)])
        return {}
    if action == 'refresh':
        return listing(root, report_dir, refresh=True)
    if action == 'completed':
        return list_archived(root)
    key, version, filename = data.get('id'), data.get('version'), data.get('filename')
    if action == 'edit':
        item, name = update_task(root, key, data.get('item'), expected=version, filename=filename)
        return {'task': item, 'version': digest(item), 'filename': name}
    if action == 'reopen':
        item, name, count = reopen_task(root, key, version, filename)
        return {'task': item, 'version': digest(item), 'filename': name, 'count': count}
    if action == 'arrange' and flow:
        path, item = selected_task(root, data)
        return draft_item(item, path.name)
    raise ValueError('未知任务操作')


def api(hub, c, data):
    from freehand.extensions import task_turn

    action = data.get('action')
    with c.folder_lock, locked():
        if action not in ('discover', 'execute'):
            return files(c.cwd, settings_file(c), data, report_dir=c.dir)
        require(data.get('cwd') == str(c.cwd), '工作树已更改，请重新打开面板')
        sources = location(c.cwd, settings_file(c))['directories']
        require(data.get('directories') == sources, '资料目录已更改，请重新打开面板')
        require(action != 'discover' or sources, '请先选择资料目录')
        root = current_root(c)
        task_path = item = None
        if action == 'execute':
            task_path, item = selected_task(root, data)
        available, missing = [], []
        for path in sources:
            try:
                valid = source_directory(c.cwd, path) == path and (c.cwd / path).is_dir()
            except (ValueError, OSError):
                valid = False
            (available if valid else missing).append(path)
        require(item or available, '没有可用的资料目录：' + '；'.join(missing))
    result = task_turn.start(hub, c, root, item, bool(item and data.get('child') is True), task_path, available)
    return {**result, 'missing': missing}
