"""Plan and commit a prefix removal from display history, never from the model transcript."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import threading
import time
import uuid
from typing import BinaryIO, Iterator

from freehand import export, session, usercommands
from freehand.extensions import trim_model
from freehand.runtime.agent import SessionBusy


class Refused(Exception):
    pass


TRIM_COMMAND = re.compile(r'^/trim(?:\s|$)', re.I)
PICTURE = re.compile(r'[0-9]{4}\.(?:jpg|png|gif|webp)')
OUTPUT = re.compile(r't[0-9]{3,}_c[0-9]+\.txt')
REFERENCE = re.compile(rb'(?:images/([0-9]{4}\.(?:jpg|png|gif|webp))|outputs/(t[0-9]{3,}_c[0-9]+\.txt))')
CHANGED = '对话或关联文件已变化，未执行。请重新输入 /trim 分析。'


@dataclass
class Turn:
    offset: int
    image_start: int
    question: str
    last: float
    outputs: int = 0
    output_bytes: int = 0
    reply: str = ''


@dataclass
class Inventory:
    turns: list[Turn]
    pictures: dict[Path, tuple]
    outputs: dict[Path, tuple[int, tuple]]
    rewinds: list[tuple[int, int, dict]]
    skipped: int
    version: tuple


@dataclass(frozen=True)
class Selection:
    remove: int
    images: bool
    outputs: bool


@dataclass(frozen=True)
class Manifest:
    version: tuple
    choice: Selection
    keep: int
    files: dict[Path, tuple]
    checked: dict[Path, tuple]
    pictures: dict[Path, tuple]
    skipped: int
    saved: int
    offset: int


def stamp(path: Path) -> tuple:
    try:
        st = path.lstat()
    except FileNotFoundError:
        return ()
    if stat.S_ISLNK(st.st_mode):
        raise Refused('会话文件是符号链接，无法安全裁剪。')
    if not stat.S_ISREG(st.st_mode):
        raise Refused('会话文件类型异常，无法安全裁剪。')
    return st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size


def version(d: Path) -> tuple:
    for folder in (d, d / 'log', d / 'log/outputs', d / 'images', d / '.state'):
        if folder.is_symlink():
            raise Refused('会话目录是符号链接，无法安全裁剪。')
    return tuple(stamp(d / name) for name in ('log/journal.jsonl', 'messages.json', 'transcript.json'))


def count(n: object) -> int:
    if type(n) is not int or n < 0:
        raise Refused('历史计数异常，无法安全裁剪。')
    return n


def picture_stamps(d: Path) -> dict[Path, tuple]:
    pictures = {p: stamp(p) for p in export.stored_images(d)}
    if any(not PICTURE.fullmatch(p.name) or not st for p, st in pictures.items()):
        raise Refused('附件与历史记录无法一一对应，未裁剪。')
    return pictures


def scan(d: Path) -> Inventory:
    before = version(d)
    if not before[0]:
        raise Refused('还没有可裁剪的历史。')
    turns: list[Turn] = []
    outputs = {}
    rewinds = []
    images = skipped = 0
    offset = 0
    with (d / 'log/journal.jsonl').open('rb') as stream:
        for line in stream:
            event = json.loads(line)
            if not line.endswith(b'\n') or not isinstance(event, dict) or not event.get('kind'):
                raise Refused('历史不完整，无法安全裁剪。')
            kind = event['kind']
            if kind == 'rewind':
                n = count(event.get('users'))
                if n > len(turns):
                    raise Refused('历史回退位置异常，无法安全裁剪。')
                del turns[n:]
                rewinds.append((offset, len(line), event))
            elif kind == 'history_trim':
                if offset:
                    raise Refused('历史图片位置异常，无法安全裁剪。')
                images = skipped = count(event.get('skipped'))
            elif kind == 'user':
                if not event.get('queued') and not event.get('context_only'):
                    question = export.user_text(str(event.get('text') or ''))
                    turns.append(Turn(offset, images, ' '.join(question[:180].split()), 0))
                images += count(event.get('images', 0))
            elif kind == 'tool_result' and event.get('output'):
                if turns:
                    turns[-1].outputs += 1
                if event.get('tool') == 'bash':
                    path = Path(str(event['output']))
                    if path.parent == d / 'log/outputs' and OUTPUT.fullmatch(path.name) and (info := stamp(path)):
                        outputs.setdefault(path, (offset, info))
                        if turns:
                            turns[-1].output_bytes += info[-1]
            if turns:
                if kind == 'assistant':
                    turns[-1].reply = ' '.join(str(event.get('text') or '')[-100:].split())
                ts = float(event.get('ts') or 0)
                if math.isfinite(ts):
                    turns[-1].last = max(turns[-1].last, ts)
            offset += len(line)
    stamps = picture_stamps(d)
    pictures = list(stamps)
    # The journal counts original slots, including deleted files; the inventory indexes files still present.
    prefix = sum(int(p.stem) <= skipped for p in pictures)
    if (len(pictures) - prefix != images - skipped
            or any(int(p.stem) != n for n, p in enumerate(pictures[prefix:], skipped + 1))):
        raise Refused('附件与历史记录无法一一对应，未裁剪。')
    if before != version(d):
        raise Refused(CHANGED)
    for turn in turns:
        turn.image_start -= skipped - prefix
    return Inventory(turns, stamps, outputs, rewinds, prefix, before)


def sources(d: Path):
    yield d
    for parent in (session.sessions_dir(), session.sessions_dir().parent / 'trash'):
        if parent.is_dir():
            yield from (p for p in parent.iterdir() if p != d and not p.is_symlink() and p.is_dir())


def _referenced_names(stream: BinaryIO, session_id: bytes | None) -> Iterator[str]:
    # Keep the path and its session prefix together even when a read splits the filename.
    tail = b''
    while block := stream.read(256 * 1024):
        data = tail + block
        tail = data[-512:]
        if session_id and session_id not in data:
            continue
        for match in REFERENCE.finditer(data):
            if session_id and session_id not in data[max(0, match.start() - 128):match.start()]:
                continue
            yield (match[1] or match[2]).decode()


def protect(candidates: dict[Path, tuple], d: Path, offset: int, checked: dict[Path, tuple]) -> None:
    """Forks copy journals, but their output paths can still point into this session (even in trash)."""
    names = {p.name: p for p in candidates}
    session_id = d.name.encode() + b'/'
    for folder in sources(d):
        journal = folder / 'log/journal.jsonl'
        paths = [journal, folder / 'transcript.json', folder / '.state/transcript.last_good.json']
        paths.extend((folder / 'log/outputs').glob('compaction-*.json'))
        for path in paths:
            if not candidates:
                return
            if not path.is_file() or path.is_symlink():
                continue
            info = stamp(path)
            if checked.get(path) == info:
                continue
            with path.open('rb') as stream:
                if folder == d and path == journal:
                    stream.seek(offset)
                for name in _referenced_names(stream, None if folder == d else session_id):
                    if name in names:
                        candidates.pop(names[name], None)
            checked[path] = info


def records(d: Path, keep: int, total: int) -> bytes | None:
    path = d / 'messages.json'
    if not path.exists():
        return None
    rows = json.loads(path.read_bytes())
    if not isinstance(rows, list) or len(rows) > total or not all(isinstance(row, dict) for row in rows):
        raise Refused('回退记录与对话轮次不匹配，未裁剪。')
    # Checkpoints are aligned to the newest turns. Their transcript item offsets must not shift.
    return json.dumps(rows[-keep:], ensure_ascii=False).encode()


def line_for(event: dict) -> bytes:
    return (json.dumps(event, ensure_ascii=False) + '\n').encode()


def header(skipped: int) -> bytes:
    return line_for({'kind': 'history_trim', 'skipped': skipped}) if skipped else b''


def rewind_line(event: dict, removed: int) -> bytes:
    return line_for({**event, 'users': count(event['users'] - removed)})


def rewrite(journal: Path, plan: Manifest, target: BinaryIO) -> None:
    with journal.open('rb') as stream:
        stream.seek(plan.offset)
        target.write(header(plan.skipped))
        for line in stream:
            if b'rewind' in line:
                event = json.loads(line)
                if event['kind'] == 'rewind':
                    line = rewind_line(event, plan.choice.remove)
            target.write(line)


def prepare(d: Path, inventory: Inventory, choice: Selection) -> Manifest:
    n = choice.remove
    if not 0 < n < len(inventory.turns) or version(d) != inventory.version:
        raise Refused(CHANGED)
    cut = inventory.turns[n]
    keep = len(inventory.turns) - n
    pictures = list(inventory.pictures)
    files = {p: inventory.pictures[p] for p in pictures[inventory.skipped:cut.image_start]} if choice.images else {}
    if choice.outputs:
        files.update((p, st) for p, (at, st) in inventory.outputs.items() if at < cut.offset)
    checked = {}
    protect(files, d, cut.offset, checked)
    if any(stamp(p) != st for p, st in files.items()):
        raise Refused(CHANGED)
    # An empty tail will get the next number after the highest surviving file (export.store_image).
    if cut.image_start < len(pictures):
        skipped = int(pictures[cut.image_start].stem) - 1
    else:
        skipped = max((int(p.stem) for p in pictures if p not in files), default=0)
    saved = cut.offset - len(header(skipped))
    for at, length, event in inventory.rewinds:
        if at >= cut.offset:
            saved += length - len(rewind_line(event, n))
    messages = inventory.version[1]
    if messages:
        saved += messages[-1] - len(records(d, keep, len(inventory.turns)) or b'')
    saved += sum(st[-1] for st in files.values())
    return Manifest(version=inventory.version, choice=choice, keep=keep, files=files, checked=checked,
                    pictures=inventory.pictures, skipped=skipped, saved=saved, offset=cut.offset)


def commit(d: Path, plan: Manifest) -> bool:
    """Called under the session lock. Return False if committed but backup disposal needs attention."""
    from freehand.extensions import history

    if version(d) != plan.version or picture_stamps(d) != plan.pictures:
        raise Refused(CHANGED)
    journal = d / 'log/journal.jsonl'
    messages = d / 'messages.json'
    rows = records(d, plan.keep, plan.keep + plan.choice.remove)
    stage = Path(tempfile.mkdtemp(dir=d, prefix='.trim-'))
    backups: dict[Path, Path] = {}
    try:
        with (stage / 'journal').open('wb') as stream:
            rewrite(journal, plan, stream)
        replacements = {journal: stage / 'journal'}
        if rows is not None:
            (stage / 'records').write_bytes(rows)
            replacements[messages] = stage / 'records'
        candidates = plan.files.copy()
        protect(candidates, d, plan.offset, plan.checked)
        if (candidates != plan.files or version(d) != plan.version
                or any(stamp(p) != st for p, st in plan.files.items())):
            raise Refused(CHANGED)
        for path, new in replacements.items():
            new.chmod(0o600)
            backup = stage / path.name
            os.link(path, backup)
            backups[path] = backup
            os.replace(new, path)
        for path in plan.files:
            backup = stage / path.name
            os.replace(path, backup)
            backups[path] = backup
        after = scan(d)
        retained = {p: st for p, st in plan.pictures.items() if p not in plan.files}
        if (len(after.turns) != plan.keep or after.pictures != retained
                or after.skipped != sum(int(p.stem) <= plan.skipped for p in retained)
                or (rows is not None and messages.read_bytes() != rows) or version(d)[2] != plan.version[2]
                or len(history.history_index(d).turns) != plan.keep):
            raise Refused('裁剪后完整性检查未通过，已回滚。')
        history.history_page(d)
    except BaseException as exc:
        try:
            for path, backup in reversed(backups.items()):
                os.replace(backup, path)
        except OSError:
            raise Refused(f'自动恢复未完成，请停止操作并检查会话备份 {stage.name}。') from None
        shutil.rmtree(stage)
        if isinstance(exc, Exception) and backups:
            raise Refused('裁剪或验证失败，已回滚，原有历史已恢复。') from None
        raise
    try:
        shutil.rmtree(stage)
    except OSError:
        return False
    return True


CONFIRM = '确认裁剪'
CANCEL = '取消裁剪'
BUSY = '请等当前对话和文件检查点处理完毕后再输入 /trim。'
EXPIRED = '没有匹配的待确认方案，请重新输入 /trim。'
INTERACTIVE = '请在对话中单独输入 /trim，分析后需由用户确认。'


def builtin(text: str, cwd: Path, project: bool) -> bool:
    if not TRIM_COMMAND.match(text):
        return False
    return any(c['name'] == 'trim' and c['kind'] == 'builtin' for c in usercommands.available(cwd, project))


def limit(intent: str, inventory: Inventory, now: float) -> int:
    turns = inventory.turns
    maximum = max(0, len(turns) - 1)
    match = re.match(r'^(\d+)([dD]?)(?=\s|$)', intent)
    if match:
        amount = int(match[1])
        if not amount:
            raise Refused('请指定正数，或只输入 /trim 让 AI 判断。')
        if match[2]:
            cutoff = now - amount * 86400
            for i, turn in enumerate(turns):
                if not turn.last or turn.last >= cutoff:
                    return min(i, maximum)
        else:
            return max(0, len(turns) - amount)
    return maximum


def review_input(inv: Inventory, intent: str) -> tuple[str, str]:
    template = Path(__file__).with_name('trim.md').read_text(encoding='utf-8')
    prompt = usercommands._without_front_matter(template).strip()
    now = time.time()
    if len(intent) > 2000:
        raise Refused('裁剪要求过长，请简要描述后重试。')
    maximum = limit(intent, inv, now)
    size = len(inv.turns)
    if not maximum:
        raise Refused('没有可裁剪的历史：需保留最近一轮和指定范围内的对话。')
    data = {'intent': intent, 'turns': size, 'max_remove': maximum, 'journal_bytes': inv.version[0][-1],
            'image_bytes': sum(st[-1] for st in inv.pictures.values()),
            'output_bytes': sum(turn.output_bytes for turn in inv.turns)}

    def payload() -> str:
        return json.dumps({**data, 'sample': [sample[i] for i in sorted(sample)]}, ensure_ascii=False,
                          separators=(',', ':'))

    sample: dict[int, list] = {}
    budget = trim_model.INPUT_BYTES - len(prompt.encode())
    if budget - len(payload().encode()) < 1024:
        raise Refused('裁剪要求过长，请简要描述后重试。')
    # Spend the budget first on both sides of the retention boundary and the current task, then fill in gaps.
    priority = [maximum - 1, maximum, size - 1, 0, size - 2]
    # Visit the middle, then quarters, etc. so a tight budget never samples just the start of a long chat.
    for parts in (2, 4, 8, 16, 32):
        priority.extend(i * (size - 1) // parts for i in range(1, parts, 2))
    for i in dict.fromkeys(priority):
        if not 0 <= i < size:
            continue
        turn = inv.turns[i]
        stop = inv.turns[i + 1].image_start if i + 1 < size else len(inv.pictures)
        age = round((now - turn.last) / 86400, 2) if turn.last else None
        fields = [i + 1, age, stop - turn.image_start, turn.outputs, turn.output_bytes]
        sample[i] = [*fields, turn.question[:80], turn.reply[-40:]]
        if len(payload().encode()) > budget:
            del sample[i]
    if not {maximum - 1, maximum, size - 1} <= sample.keys():
        raise Refused('输入预算不足以核对保留范围，请缩短裁剪要求。')
    return prompt, payload()


def review(cfg: dict, inv: Inventory, intent: str) -> tuple[Selection, str]:
    prompt, text = review_input(inv, intent)
    try:
        answer = trim_model.analyze(cfg, prompt, text)
    except Exception:  # Provider errors can include private request details. Never retry with the main agent.
        raise Refused('独立分析失败，未裁剪。请检查模型连接后重试。') from None
    if not isinstance(answer, dict) or not isinstance(answer.get('reason'), str):
        raise Refused('未收到有效的分析结果，未裁剪。')
    reason = ' '.join(answer['reason'].split())[:300]
    if not reason:
        raise Refused('AI 未提供裁剪理由，未裁剪。')
    choice = Selection(answer.get('remove'), answer.get('images'), answer.get('outputs'))
    if type(choice.remove) is int and not choice.remove:
        raise Refused('AI 建议不裁剪：' + reason)
    validate(choice, intent, inv)
    return choice, reason


def validate(choice: Selection, intent: str, prior: Inventory) -> None:
    if type(choice.images) is not bool or type(choice.outputs) is not bool:
        raise Refused('请明确图片和工具输出的处理方式。')
    if type(choice.remove) is not int or not 0 < choice.remove <= limit(intent, prior, time.time()):
        raise Refused('建议超出可裁剪范围，未裁剪。')


def space(size: int) -> str:
    if size >= 1024 * 1024:
        return f'{size / (1024 * 1024):.2f} MiB'
    return f'{size:,} 字节'


def stats(plan: Manifest) -> str:
    images = sum(p.parent.name == 'images' for p in plan.files)
    return (f'裁剪最早 {plan.choice.remove} 轮，保留最近 {plan.keep} 轮；'
            f'清理图片副本 {images} 个、工具输出 {len(plan.files) - images} 个')


def preview_text(plan: Manifest, reason: str) -> str:
    return (f'裁剪预览 · 预计释放 {space(plan.saved)}\nAI 分析：{reason}\n'
            f'拟{stats(plan)}。\n'
            '确认后不可撤销。不会删除原始文件或修改模型上下文。\n'
            '回复「确认裁剪」执行，或「取消裁剪」放弃。调整方案请重新输入 /trim。')


def completion_text(plan: Manifest, cleaned: bool) -> str:
    suffix = f'，释放 {space(plan.saved)}。' if cleaned else '。临时备份未清除，空间尚未完全释放。'
    return '已' + stats(plan) + suffix


class Dialogue:
    def __init__(self):
        self.lock = threading.Lock()
        self.pending: Manifest | None = None
        self.key = ''

    def preview(self, plan: Manifest, reason: str) -> dict:
        self.key = uuid.uuid4().hex
        self.pending = plan
        return {'plan': self.key, 'text': preview_text(plan, reason)}

    def send(self, agent, text: str, key: str, access) -> dict:
        if not self.lock.acquire(blocking=False):
            return {'text': '当前裁剪操作尚未结束。'}
        try:
            if TRIM_COMMAND.match(text):
                self.pending = None
                with access():
                    cfg = dict(agent.cfg)
                    inv = scan(agent.h)
                # The network wait must not hold either the controller lock or the cross-process session lock.
                choice, reason = review(cfg, inv, text[5:].strip())
                with access():
                    return self.preview(prepare(agent.h, inv, choice), reason)
            if text not in (CONFIRM, CANCEL) or self.pending is None or key != self.key:
                raise Refused(EXPIRED)
            plan, self.pending = self.pending, None
            if text == CANCEL:
                return {'text': '已取消裁剪，未删除任何内容。'}
            with access():
                cleaned = commit(agent.h, plan)
                return {'text': completion_text(plan, cleaned), 'done': True}
        except Refused as exc:
            return {'text': str(exc)}
        except SessionBusy:
            return {'text': BUSY}
        except (OSError, ValueError, TypeError, OverflowError):
            return {'text': '会话文件异常，无法安全裁剪。请检查历史记录后重试。'}
        finally:
            self.lock.release()


def web(controller, data: dict) -> dict:
    @contextmanager
    def access():
        with controller.lock:
            ready = controller._last_snap
            if (controller.busy or controller.closed or controller.waiting or controller.shell_proc is not None
                    or controller.elsewhere or (ready is not None and not ready.is_set())):
                raise Refused(BUSY)
            with controller.session_lock():
                yield

    from freehand.extensions.history import history_page

    text = str(data.get('text', '')).strip()
    if text not in (CONFIRM, CANCEL):
        project = controller.agent.cfg.get('project_instructions', True) is not False
        if not builtin(text, controller.cwd, project):
            return {'text': INTERACTIVE}
    if text != CONFIRM:
        return controller.trim_dialog.send(controller.agent, text, data.get('plan'), access)
    with controller.lock:
        result = controller.trim_dialog.send(controller.agent, text, data.get('plan'), access)
        if result.get('done'):
            controller.mine()
            controller.invalidate_suggestion()
            page = history_page(controller.dir)
            controller.emit({'type': 'external', **page, 'state': controller.state(), 'trimmed': result['text']})
    return result


def terminal(app, text: str) -> None:
    @contextmanager
    def access():
        with app.queue_lock:
            if app.busy or app.queued or (app._last_snap and not app._last_snap.is_set()):
                raise Refused(BUSY)
            with app.agent._session_lock():
                yield

    app.renderer.command(text)
    if text.lower().startswith('/trim'):
        app.say('正在独立分析历史和文件占用…', 'dim')
    elif text == CONFIRM:
        app.say('正在复核方案并验证裁剪结果…', 'dim')
    result = app.trim_dialog.send(app.agent, text, app.trim_dialog.key, access)
    if result.get('done'):
        app.redraw_conversation()
    app.say(result['text'])
