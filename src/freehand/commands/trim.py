"""Plan and commit a prefix removal from display history, never from the model transcript."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import threading
import time
import uuid
from typing import BinaryIO

from freehand import export, session, usercommands
from freehand.extensions import trim_model
from freehand.runtime.agent import SessionBusy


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


CONFIRM = '确认裁剪'
CANCEL = '取消裁剪'
BUSY = '请等当前对话和文件检查点处理完毕后再输入 /trim。'
EXPIRED = '没有匹配的待确认方案，请重新输入 /trim。'
INTERACTIVE = '请在对话中单独输入 /trim，分析后需由用户确认。'


def builtin(text: str, cwd: Path, project: bool) -> bool:
    if not re.match(r'^/trim(?:\s|$)', text, re.I):
        return False
    return any(c['name'] == 'trim' and c['kind'] == 'builtin' for c in usercommands.available(cwd, project))


# Legacy inspect/propose helpers are scoped to an already expanded old-format command. New reviews are in memory.
REQUEST = '请评估当前对话的历史裁剪需求。'
PROPOSAL = '.state/trim-proposal.json'


def request(d: Path, inventory: Inventory) -> tuple[str, Inventory, list]:
    if len(inventory.turns) < 2:
        raise Refused('还没有可裁剪的旧对话。')
    # The command is an ordinary message. Its own turn never counts towards a retention target.
    current = inventory.turns[-1]
    with (d / 'log/journal.jsonl').open('rb') as stream:
        stream.seek(current.offset)
        event = json.loads(stream.readline())
    text = export.user_text(event['text'])
    body, marker, args = text.partition('\n裁剪意图：')
    if not marker or not body.startswith(REQUEST):
        raise Refused('请在当前对话中使用 /trim。')
    prior = Inventory(inventory.turns[:-1], inventory.pictures[:current.image_start], inventory.skipped,
                      inventory.version)
    if len(args) > 2000:
        raise Refused('裁剪要求过长，请简要描述后重试。')
    # Tool calls append to this journal before the reply. A new request, fork or rewrite must not inherit the offer.
    identity = [d.name, inventory.version[0][0], current.offset, event.get('ts')]
    return args.strip(), prior, identity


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
            'image_bytes': sum(p.stat().st_size for p in inv.pictures),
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


def inspect(d: Path) -> dict:
    intent, prior, _ = request(d, scan(d))
    _, text = review_input(prior, intent)
    return json.loads(text)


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


def propose(d: Path, choice: Selection) -> dict:
    intent, prior, identity = request(d, scan(d))
    path = d / PROPOSAL
    # A failed revision must not leave the earlier choice available for confirmation.
    if stamp(path):
        path.unlink()
    validate(choice, intent, prior)
    data = {'request': identity, 'remove': choice.remove, 'images': choice.images, 'outputs': choice.outputs}
    session._atomic_write_json(path, data)
    return {'status': 'proposed', 'remove': choice.remove, 'message': '已提交建议，尚未删除。回合结束后由用户确认。'}


def register(sub: argparse._SubParsersAction) -> None:
    parser = sub.add_parser('trim', help='inspect display history or propose a trim for user review')
    actions = parser.add_subparsers(dest='operation', required=True)
    actions.add_parser('inspect', help='read history samples and retention limits')
    plan = actions.add_parser('propose', help='submit a proposal; never confirms or deletes')
    plan.add_argument('--remove', type=int, required=True, help='number of oldest whole turns to remove')
    plan.add_argument('--images', choices=['keep', 'clean'], required=True)
    plan.add_argument('--outputs', choices=['keep', 'clean'], required=True)
    parser.set_defaults(func=command)


def command(args: argparse.Namespace) -> int:
    try:
        current = os.environ.get('FREEHAND_SESSION')
        if not current or Path(current).resolve().parent != session.sessions_dir().resolve():
            raise Refused('请在当前 Freehand 对话中运行 /trim。')
        d = Path(current)
        if args.operation == 'inspect':
            result = inspect(d)
        else:
            result = propose(d, Selection(args.remove, args.images == 'clean', args.outputs == 'clean'))
        print(json.dumps(result, ensure_ascii=False))
    except Refused as exc:
        print(exc, file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        print('无法核对对话历史或提交建议，未裁剪。', file=sys.stderr)
        return 1
    return 0


def space(size: int) -> str:
    if size >= 1024 * 1024:
        return f'{size / (1024 * 1024):.2f} MiB'
    return f'{size:,} 字节'


def stats(plan: Manifest, analysis_turn: bool = False) -> str:
    images = sum(p.parent.name == 'images' for p in plan.files)
    return (f'裁剪最早 {plan.choice.remove} 轮，保留最近 {plan.keep - analysis_turn} 轮；'
            f'清理图片副本 {images} 个、工具输出 {len(plan.files) - images} 个')


class Dialogue:
    def __init__(self):
        self.lock = threading.Lock()
        self.pending: Manifest | None = None
        self.key = ''
        self.analysis_turn = False

    def preview(self, plan: Manifest, reason: str = '', *, analysis_turn: bool = False) -> dict:
        self.key = uuid.uuid4().hex
        self.pending = plan
        self.analysis_turn = analysis_turn
        note = f'AI 分析：{reason}\n' if reason else ''
        text = (f'裁剪预览 · 预计释放 {space(plan.saved)}\n{note}'
                f'拟{stats(plan, self.analysis_turn)}。\n'
                '确认后不可撤销。不会删除原始文件或修改模型上下文。\n'
                '回复「确认裁剪」执行，或「取消裁剪」放弃。调整方案请重新输入 /trim。')
        return {'plan': self.key, 'text': text}

    def offer(self, d: Path, asked: str) -> dict | None:
        if not asked.startswith(REQUEST):
            return None
        with self.lock:
            self.pending = None
            path = d / PROPOSAL
            try:
                if not path.exists():
                    return None
                inventory = scan(d)
                intent, prior, identity = request(d, inventory)
                if not stamp(path) or path.stat().st_size > 4096:
                    raise Refused('无法核对裁剪建议，未裁剪。')
                raw = path.read_bytes()
                path.unlink()
                proposal = json.loads(raw)
                if not isinstance(proposal, dict) or proposal.get('request') != identity:
                    return None
                choice = Selection(proposal['remove'], proposal['images'], proposal['outputs'])
                validate(choice, intent, prior)
                plan = prepare(d, inventory, choice)
            except Refused as exc:
                return {'text': str(exc)}
            except (OSError, ValueError, TypeError, KeyError, OverflowError):
                return {'text': '无法核对裁剪方案，未裁剪。'}
            return self.preview(plan, analysis_turn=True)

    def send(self, agent, text: str, key: str, access) -> dict:
        if not self.lock.acquire(blocking=False):
            return {'text': '当前裁剪操作尚未结束。'}
        try:
            if re.match(r'^/trim(?:\s|$)', text, re.I):
                self.pending = None
                with access():
                    cfg = dict(agent.cfg)
                    inv = scan(agent.h)
                # The network wait must not hold either the controller lock or the cross-process session lock.
                choice, reason = review(cfg, inv, text[5:].strip())
                with access():
                    return self.preview(prepare(agent.h, inv, choice), reason)
            if text in (CONFIRM, CANCEL):
                if self.pending is None or key != self.key:
                    raise Refused(EXPIRED)
                plan, self.pending = self.pending, None
                if text == CANCEL:
                    return {'text': '已取消裁剪，未删除任何内容。'}
                with access():
                    cleaned = commit(agent.h, plan)
                    suffix = f'，释放 {space(plan.saved)}。' if cleaned else '。临时备份未清除，空间尚未完全释放。'
                    return {'text': '已' + stats(plan, self.analysis_turn) + suffix, 'done': True}
            raise Refused(EXPIRED)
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
