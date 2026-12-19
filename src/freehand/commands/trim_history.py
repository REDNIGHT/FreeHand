"""Plan and commit a prefix removal from display history, never from the model transcript."""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import BinaryIO

from freehand import export, session


class Refused(Exception):
    pass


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
    pictures: list[Path]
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
    skipped: int
    saved: int
    offset: int


def stamp(path: Path) -> tuple:
    if path.is_symlink():
        raise Refused('会话文件是符号链接，无法安全裁剪。')
    if not path.exists():
        return ()
    if not path.is_file():
        raise Refused('会话文件类型异常，无法安全裁剪。')
    st = path.stat()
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


def scan(d: Path) -> Inventory:
    before = version(d)
    if not before[0]:
        raise Refused('还没有可裁剪的历史。')
    turns: list[Turn] = []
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
            elif kind == 'history_trim':
                if offset:
                    raise Refused('历史图片位置异常，无法安全裁剪。')
                images = skipped = count(event.get('skipped'))
            elif kind == 'user':
                if not event.get('queued') and not event.get('context_only'):
                    question = export.user_text(str(event.get('text') or ''))
                    turns.append(Turn(offset, images, ' '.join(question[:180].split()), 0))
                images += count(event.get('images', 0))
            if turns:
                if kind == 'assistant':
                    turns[-1].reply = ' '.join(str(event.get('text') or '')[-100:].split())
                if kind == 'tool_result' and event.get('output'):
                    turns[-1].outputs += 1
                    output = local_output(d, event)
                    if output:
                        turns[-1].output_bytes += output.stat().st_size
                ts = float(event.get('ts') or 0)
                if math.isfinite(ts):
                    turns[-1].last = max(turns[-1].last, ts)
            offset += len(line)
    pictures = export.stored_images(d)
    if len(pictures) != images or any(not PICTURE.fullmatch(p.name) or not stamp(p) for p in pictures):
        raise Refused('附件与历史记录无法一一对应，未裁剪。')
    if before != version(d):
        raise Refused(CHANGED)
    return Inventory(turns, pictures, skipped, before)


def local_output(d: Path, event: dict) -> Path | None:
    if event.get('tool') == 'bash':
        path = Path(str(event.get('output') or ''))
        if path.parent == d / 'log/outputs' and OUTPUT.fullmatch(path.name) and stamp(path):
            return path
    return None


def sources(d: Path):
    yield d
    for parent in (session.sessions_dir(), session.sessions_dir().parent / 'trash'):
        if parent.is_dir():
            yield from (p for p in parent.iterdir() if p != d and not p.is_symlink() and p.is_dir())


def protect(candidates: set[Path], d: Path, offset: int) -> None:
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
            with path.open('rb') as stream:
                if folder == d and path == journal:
                    stream.seek(offset)
                tail = b''
                while block := stream.read(256 * 1024):
                    data = tail + block
                    tail = data[-512:]
                    if folder != d and session_id not in data:
                        continue
                    for match in REFERENCE.finditer(data):
                        if folder != d and session_id not in data[max(0, match.start() - 128):match.start()]:
                            continue
                        name = (match[1] or match[2]).decode()
                        if name in names:
                            candidates.discard(names[name])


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


def rewrite(d: Path, offset: int, removed: int, skipped: int, target: BinaryIO | None = None) -> int:
    size = 0
    with (d / 'log/journal.jsonl').open('rb') as stream:
        stream.seek(offset)
        if skipped:
            header = line_for({'kind': 'history_trim', 'skipped': skipped})
            size += len(header)
            if target:
                target.write(header)
        for line in stream:
            if b'rewind' in line:
                event = json.loads(line)
                if event['kind'] == 'rewind':
                    event['users'] = count(event['users'] - removed)
                    line = line_for(event)
            size += len(line)
            if target:
                target.write(line)
    return size


def prepare(d: Path, inventory: Inventory, choice: Selection) -> Manifest:
    n = choice.remove
    if not 0 < n < len(inventory.turns) or version(d) != inventory.version:
        raise Refused(CHANGED)
    cut = inventory.turns[n]
    keep = len(inventory.turns) - n
    candidates = set(inventory.pictures[inventory.skipped:cut.image_start]) if choice.images else set()
    if choice.outputs:
        with (d / 'log/journal.jsonl').open('rb') as stream:
            while stream.tell() < cut.offset:
                event = json.loads(stream.readline())
                if event['kind'] == 'tool_result' and (path := local_output(d, event)):
                    candidates.add(path)
    protect(candidates, d, cut.offset)
    files = {p: stamp(p) for p in candidates}
    if any(not st for st in files.values()):
        raise Refused(CHANGED)
    skipped = cut.image_start - sum(p.parent == d / 'images' for p in files)
    sizes = inventory.version
    saved = sizes[0][-1] - rewrite(d, cut.offset, n, skipped)
    if sizes[1]:
        saved += sizes[1][-1] - len(records(d, keep, len(inventory.turns)) or b'')
    saved += sum(st[-1] for st in files.values())
    return Manifest(inventory.version, choice, keep, files, skipped, saved, cut.offset)


def commit(d: Path, expected: Manifest) -> bool:
    """Called under the session lock. Return False if committed but backup disposal needs attention."""
    from freehand.extensions import history

    inventory = scan(d)
    plan = prepare(d, inventory, expected.choice)
    if plan != expected:
        raise Refused(CHANGED)
    journal = d / 'log/journal.jsonl'
    messages = d / 'messages.json'
    rows = records(d, plan.keep, len(inventory.turns))
    stage = Path(tempfile.mkdtemp(dir=d, prefix='.trim-'))
    backups: dict[Path, Path] = {}
    try:
        with (stage / 'journal').open('wb') as stream:
            rewrite(d, plan.offset, plan.choice.remove, plan.skipped, stream)
        replacements = {journal: stage / 'journal'}
        if rows is not None:
            (stage / 'records').write_bytes(rows)
            replacements[messages] = stage / 'records'
        if version(d) != plan.version or any(stamp(p) != st for p, st in plan.files.items()):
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
        start = inventory.turns[plan.choice.remove].image_start
        if (len(after.turns) != plan.keep or after.pictures[after.skipped:] != inventory.pictures[start:]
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
