"""One in-memory, conditional follow-up per web conversation, independent of the running turn's inbox."""
from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass
from typing import Any

from freehand import session, workbench
from freehand.control_events import ControlError

COMMAND = {"name": "wait", "kind": "builtin", "description": "等待引用的对话全部空闲后执行"}
CHECK_SECONDS = 5


def allowed(c):
    if c is None or not c.workflow_stage:
        return True
    return c.workflow_stage == "prep" and bool(session._header(c.dir).get("flow_pinned_at"))


@dataclass
class Message:
    targets: list[str]
    text: str
    images: list[tuple[str, bytes]]
    entry: dict[str, Any]


class Waits:
    def __init__(self, controllers):
        self.controllers = controllers
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.running = False

    def _check_cycle(self, sid, targets):
        todo, seen = list(targets), set()
        while todo:
            target = todo.pop()
            if target == sid:
                raise ControlError("对话之间不能循环等待。")
            if target not in seen:
                seen.add(target)
                other = self.controllers.get(target)
                pending = other and other.wait_message
                if pending:
                    todo.extend(pending.targets)

    def _busy(self, targets, external):
        busy = []
        for sid in targets:
            if sid not in external:
                path = session.sessions_dir() / sid
                if not (path / "session.json").is_file():
                    raise ControlError("引用的对话已不存在，已停止等待。请撤回后修改。")
                external[sid] = workbench.locked(path)
            other = self.controllers.get(sid)
            if external[sid] or (other and (other.busy or other.wait_message)):
                busy.append(sid)
        return busy

    @staticmethod
    def _ready(c, busy):
        return not busy and not c.busy and not c.elsewhere and not c.locked_elsewhere()

    def submit(self, c, targets, text, images, display):
        # Serialize graph changes, and hold only the sender's lock to make idle-check + send indivisible.
        with self.lock, c.lock:
            c._check_open()
            c.check_input()
            if not allowed(c):
                raise ControlError("工作流内仅置顶对话可使用 /wait。")
            if not targets:
                raise ControlError("请添加要等待的对话引用。")
            if c.dir.name in targets:
                raise ControlError("不能等待当前对话自身。")
            targets = list(dict.fromkeys(targets))
            if c.wait_message:
                raise ControlError("当前对话已有等待消息，请先撤回。")
            self._check_cycle(c.dir.name, targets)
            busy = self._busy(targets, {})
            if self._ready(c, busy):
                return c.send(text, images, display=display)
            entry = {**display, "id": uuid.uuid4().hex, "mode": "wait", "busy": busy,
                     "images": c.queue_images(images)}
            c.wait_message = Message(targets, text, images, entry)
            c.emit({"type": "queue_changed", "state": c.state()})
            if not self.running:
                self.running = True
                threading.Thread(target=self._run, name="freehand-wait", daemon=True).start()
            return "queued"

    def _poll(self, c, external):
        with c.lock:
            msg = c.wait_message
            if not msg or c.closed or msg.entry.get("error"):
                return False
            try:
                busy = self._busy(msg.targets, external)
                if self._ready(c, busy):
                    display = {key: msg.entry[key] for key in ("text", "command")}
                    c.send(msg.text, msg.images, display=display, queue_id=msg.entry["id"])
                    c.wait_message = None
                    return False
                if busy == msg.entry["busy"]:
                    return True
                msg.entry = {**msg.entry, "busy": busy}
            except (ControlError, OSError, session.SettingsError) as exc:
                # Keep the original message withdrawable even when this page is not open.
                msg.entry = {**msg.entry, "error": str(exc)}
            c.emit({"type": "queue_changed", "state": c.state()})
            return "error" not in msg.entry

    def _run(self):
        while not self.stop.wait(CHECK_SECONDS):
            with self.lock:
                external = {}
                self.running = False
                for c in self.controllers.copy().values():
                    if c.wait_message and self._poll(c, external):
                        self.running = True
                if not self.running:
                    return
