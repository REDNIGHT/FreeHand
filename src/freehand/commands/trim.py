"""Interactive /trim. The model can propose or refuse, never confirm, choose a path or change the transcript."""
from __future__ import annotations

from contextlib import contextmanager
import re
import threading
import time
import uuid

from freehand.commands import trim_history as storage
from freehand.extensions import trim_model
from freehand.runtime.agent import SessionBusy

CONFIRM = '确认裁剪'
CANCEL = '取消裁剪'
BUSY = '请等当前对话和文件检查点处理完毕后再输入 /trim。'
EXPIRED = '没有匹配的待确认方案，请重新输入 /trim。'


def limit(intent: str, inventory: storage.Inventory, now: float) -> int:
    turns = inventory.turns
    maximum = len(turns) - 1
    match = re.match(r'^(\d+)([dD]?)(?=\s|$)', intent)
    if match:
        amount = int(match[1])
        if not amount:
            raise storage.Refused('请指定正数，或只输入 /trim 让 AI 判断。')
        if match[2]:
            cutoff = now - amount * 86400
            for i, turn in enumerate(turns):
                if not turn.last or turn.last >= cutoff:
                    return min(i, maximum)
        else:
            return max(0, len(turns) - amount)
    return maximum


def assess(cfg: dict, intent: str, inv: storage.Inventory) -> tuple[storage.Selection, str]:
    if len(inv.turns) < 2:
        raise storage.Refused('至少需要保留最近一轮，没有可裁剪的历史。')
    now = time.time()
    maximum = limit(intent, inv, now)
    if len(intent) > 2000:
        raise storage.Refused('裁剪要求过长，请简要描述后重试。')
    size = len(inv.turns)
    # Bound the independent request even for multi-year histories. Include the proposed boundary and live tail.
    sample = {i * (size - 1) // 39 for i in range(40)} | set(range(max(0, size - 8), size))
    sample.update(range(max(0, maximum - 3), min(size, maximum + 3)))
    summaries = []
    for i in sorted(sample):
        turn = inv.turns[i]
        stop = inv.turns[i + 1].image_start if i + 1 < size else len(inv.pictures)
        summaries.append({'n': i + 1, 'age_days': round((now - turn.last) / 86400, 2) if turn.last else None,
                          'question': turn.question, 'last_reply': turn.reply, 'images': stop - turn.image_start,
                          'outputs': turn.outputs, 'output_bytes': turn.output_bytes})
    request = {'intent': intent, 'turns': size, 'max_remove': maximum, 'journal_bytes': inv.version[0][-1],
               'image_bytes': sum(p.stat().st_size for p in inv.pictures),
               'output_bytes': sum(turn.output_bytes for turn in inv.turns), 'sample': summaries}
    try:
        answer = trim_model.analyze(cfg, request)
    except Exception:  # Provider errors can contain private request data.
        raise storage.Refused('AI 分析失败，未裁剪。请检查模型连接后重试。') from None
    if not isinstance(answer, dict) or not isinstance(answer.get('reason'), str):
        raise storage.Refused('AI 未提供有效的裁剪理由，未裁剪。')
    reason = ' '.join(answer['reason'].split())[:300]
    remove = answer.get('remove')
    if maximum == 0 and remove != 0:
        raise storage.Refused('指定的保留范围已覆盖全部历史，没有可裁剪的轮次。')
    if type(remove) is not int or not reason or not 0 <= remove <= maximum:
        raise storage.Refused('AI 方案无效或超出保留范围，未裁剪。')
    if not remove:
        raise storage.Refused('AI 建议不裁剪：' + reason)
    if any(type(answer.get(key)) is not bool for key in ('images', 'outputs')):
        raise storage.Refused('AI 未明确文件清理范围，未裁剪。')
    return storage.Selection(remove, answer['images'], answer['outputs']), reason


def space(size: int) -> str:
    if size >= 1024 * 1024:
        return f'{size / (1024 * 1024):.2f} MiB'
    return f'{size:,} 字节'


def stats(plan: storage.Manifest) -> str:
    images = sum(p.parent.name == 'images' for p in plan.files)
    return (f'裁剪最早 {plan.choice.remove} 轮，保留最近 {plan.keep} 轮；'
            f'清理图片副本 {images} 个、工具输出 {len(plan.files) - images} 个')


class Dialogue:
    def __init__(self):
        self.lock = threading.Lock()
        self.pending: storage.Manifest | None = None
        self.key = ''

    def send(self, agent, text: str, key: str, access) -> dict:
        if not self.lock.acquire(blocking=False):
            return {'text': '当前裁剪操作尚未结束。'}
        try:
            if text in (CONFIRM, CANCEL):
                if self.pending is None or key != self.key:
                    raise storage.Refused(EXPIRED)
                plan, self.pending = self.pending, None
                if text == CANCEL:
                    return {'text': '已取消裁剪，未删除任何内容。'}
                with access():
                    cleaned = storage.commit(agent.h, plan)
                    suffix = f'，释放 {space(plan.saved)}。' if cleaned else '。临时备份未清除，空间尚未完全释放。'
                    return {'text': '已' + stats(plan) + suffix, 'done': True}
            if not re.match(r'^/trim(?:\s|$)', text):
                raise storage.Refused(EXPIRED)
            self.pending = None
            with access():
                inventory = storage.scan(agent.h)
                cfg = dict(agent.cfg)
            choice, reason = assess(cfg, text[5:].strip(), inventory)
            with access():
                plan = storage.prepare(agent.h, inventory, choice)
            self.key = uuid.uuid4().hex
            self.pending = plan
            return {'plan': self.key, 'text': f'AI 分析：{reason}\n拟{stats(plan)}，预计释放 {space(plan.saved)}。\n'
                    '操作不可撤销，不改模型上下文和原始文件。回复「确认裁剪」执行，或「取消裁剪」。'
                    '调整方案请重新输入 /trim。'}
        except storage.Refused as exc:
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
                raise storage.Refused(BUSY)
            with controller.session_lock():
                yield

    from freehand.extensions.history import history_page

    text = str(data.get('text', '')).strip()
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
                raise storage.Refused(BUSY)
            with app.agent._session_lock():
                yield

    app.renderer.command(text)
    if text.startswith('/trim'):
        app.say('正在分析历史和关联文件…', 'dim')
    elif text == CONFIRM:
        app.say('正在复核方案并验证裁剪结果…', 'dim')
    result = app.trim_dialog.send(app.agent, text, app.trim_dialog.key, access)
    if result.get('done'):
        app.redraw_conversation()
    app.say(result['text'])
